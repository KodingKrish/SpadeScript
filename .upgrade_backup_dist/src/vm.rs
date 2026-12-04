use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::bytecode::{Chunk, CmpKind, CompiledModule, Constant, OpCode};
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::stdlib::{BuiltinKind, core_builtins, random_int_inclusive, stdlib_math_constants, stdlib_module_exports};
use std::cell::RefCell;
use std::cmp::Ordering;
use std::collections::{HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, Write};
use std::path::PathBuf;
use std::rc::{Rc, Weak};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

const MAX_CALL_DEPTH: usize = 1024;

#[derive(Default)]
struct GcHeap {
    lists: Vec<Weak<RefCell<Vec<Value>>>>,
    dics: Vec<Weak<RefCell<Vec<(String, Value)>>>>,
    objects: Vec<Weak<RefCell<ObjectInstance>>>,
    namespaces: Vec<Weak<RefCell<NamespaceData>>>,
    alloc_since_gc: usize,
    threshold: usize,
}

impl GcHeap {
    fn new() -> Self {
        Self { lists: Vec::new(), dics: Vec::new(), objects: Vec::new(), namespaces: Vec::new(), alloc_since_gc: 0, threshold: 4096 }
    }
    fn alloc_list(&mut self, items: Vec<Value>) -> Value {
        let rc = Rc::new(RefCell::new(items));
        self.lists.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::List(rc)
    }
    fn alloc_dic(&mut self, entries: Vec<(String, Value)>) -> Value {
        let rc = Rc::new(RefCell::new(entries));
        self.dics.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::Dic(rc)
    }
    fn alloc_object(&mut self, inst: ObjectInstance) -> Value {
        let rc = Rc::new(RefCell::new(inst));
        self.objects.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::Object(rc)
    }
    fn alloc_namespace(&mut self, ns: NamespaceData) -> Rc<RefCell<NamespaceData>> {
        let rc = Rc::new(RefCell::new(ns));
        self.namespaces.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        rc
    }
    fn should_collect(&self) -> bool { self.alloc_since_gc >= self.threshold }
}

fn mark_value(val: &Value, marked: &mut HashSet<usize>) {
    match val {
        Value::List(l) => {
            let ptr = Rc::as_ptr(l) as usize;
            if marked.insert(ptr) { for item in l.borrow().iter() { mark_value(item, marked); } }
        }
        Value::Dic(d) => {
            let ptr = Rc::as_ptr(d) as usize;
            if marked.insert(ptr) { for (_, v) in d.borrow().iter() { mark_value(v, marked); } }
        }
        Value::Object(o) => {
            let ptr = Rc::as_ptr(o) as usize;
            if marked.insert(ptr) { for v in o.borrow().fields.values() { mark_value(v, marked); } }
        }
        Value::Namespace(ns) => {
            let ptr = Rc::as_ptr(ns) as usize;
            if marked.insert(ptr) { for v in ns.borrow().members.values() { mark_value(v, marked); } }
        }
        Value::BoundMethod(bm) => mark_value(&bm.0, marked),
        _ => {}
    }
}

#[derive(Debug, Clone)]
pub struct ObjectInstance { pub class_idx: usize, pub fields: HashMap<String, Value> }
#[derive(Debug, Clone)]
pub struct NamespaceData { pub members: HashMap<String, Value>, pub callable_func: Option<usize> }
#[derive(Debug, Clone)]
pub enum MethodTarget { UserFunc(usize), Builtin(BuiltinKind) }

#[derive(Debug, Clone)]
pub enum SendValue {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    List(Vec<SendValue>), Dic(Vec<(String, SendValue)>),
    Function(usize), Class(usize), Set(usize), Event(usize), Builtin(BuiltinKind),
}

impl SendValue {
    pub fn into_value(self) -> Value {
        match self {
            SendValue::Int(i) => Value::Int(i), SendValue::Float(f) => Value::Float(f),
            SendValue::Str(s) => Value::Str(Rc::new(s)), SendValue::Bool(b) => Value::Bool(b),
            SendValue::Null => Value::Null, SendValue::Raw(r) => Value::Raw(Rc::new(r)),
            SendValue::List(v) => Value::List(Rc::new(RefCell::new(v.into_iter().map(SendValue::into_value).collect()))),
            SendValue::Dic(d) => Value::Dic(Rc::new(RefCell::new(d.into_iter().map(|(k, v)| (k, v.into_value())).collect()))),
            SendValue::Function(i) => Value::Function(i), SendValue::Class(i) => Value::Class(i),
            SendValue::Set(i) => Value::Set(i), SendValue::Event(i) => Value::Event(i),
            SendValue::Builtin(b) => Value::Builtin(b),
        }
    }
}

pub type TaskHandle = Rc<RefCell<Option<JoinHandle<Result<SendValue, SpadeError>>>>>;

// Compact 16-byte Value (every heap variant is behind an 8-byte Rc)
#[derive(Debug, Clone)]
pub enum Value {
    Int(i64),
    Float(f64),
    Str(Rc<String>),
    Bool(bool),
    Null,
    Raw(Rc<Vec<u8>>),
    List(Rc<RefCell<Vec<Value>>>),
    Dic(Rc<RefCell<Vec<(String, Value)>>>),
    Object(Rc<RefCell<ObjectInstance>>),
    Namespace(Rc<RefCell<NamespaceData>>),
    Function(usize),
    Class(usize),
    Set(usize),
    Event(usize),
    Builtin(BuiltinKind),
    BoundMethod(Rc<(Value, MethodTarget)>),
    Task(TaskHandle),
}

impl Value {
    pub fn type_name(&self) -> &'static str {
        match self {
            Value::Int(_) => "int", Value::Float(_) => "float", Value::Str(_) => "str",
            Value::Bool(_) => "bool", Value::Null => "null", Value::Raw(_) => "raw",
            Value::List(_) => "list", Value::Dic(_) => "dic", Value::Object(_) => "object",
            Value::Namespace(_) => "namespace", Value::Function(_) => "function",
            Value::Class(_) => "class", Value::Set(_) => "set", Value::Event(_) => "event",
            Value::Builtin(_) => "builtin", Value::BoundMethod(_) => "method",
            Value::Task(_) => "task",
        }
    }
    pub fn matches_type(&self, ty: ValueType) -> bool {
        matches!((self, ty),
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool))
    }
    #[inline]
    pub fn is_truthy(&self) -> bool {
        match self {
            Value::Bool(b) => *b, Value::Int(i) => *i != 0, Value::Float(f) => *f != 0.0,
            Value::Str(s) => !s.is_empty(), Value::Raw(r) => !r.is_empty(),
            Value::List(l) => !l.borrow().is_empty(), Value::Dic(d) => !d.borrow().is_empty(),
            Value::Null => false, _ => true,
        }
    }
    pub fn to_spade_string(&self) -> String {
        let mut vis = HashSet::new();
        self.to_spade_string_vis(&mut vis)
    }
    fn to_spade_string_vis(&self, vis: &mut HashSet<usize>) -> String {
        match self {
            Value::Int(i) => i.to_string(), Value::Float(f) => f.to_string(), Value::Str(s) => (**s).clone(),
            Value::Bool(b) => if *b { "True".into() } else { "False".into() },
            Value::Null => "null".into(), Value::Raw(b) => format!("raw({} bytes)", b.len()),
            Value::List(items) => {
                let ptr = Rc::as_ptr(items) as usize;
                if !vis.insert(ptr) { return "[...]".into(); }
                let p: Vec<String> = items.borrow().iter().map(|v| match v { Value::Str(s) => format!("{:?}", s.as_str()), o => o.to_spade_string_vis(vis) }).collect();
                vis.remove(&ptr);
                format!("[{}]", p.join(", "))
            }
            Value::Dic(entries) => {
                let ptr = Rc::as_ptr(entries) as usize;
                if !vis.insert(ptr) { return "{...}".into(); }
                let p: Vec<String> = entries.borrow().iter().map(|(k, v)| {
                    let vs = match v { Value::Str(s) => format!("{:?}", s.as_str()), o => o.to_spade_string_vis(vis) };
                    format!("{k:?}: {vs}")
                }).collect();
                vis.remove(&ptr);
                format!("{{{}}}", p.join(", "))
            }
            Value::Object(o) => format!("<object class#{}>", o.borrow().class_idx),
            Value::Namespace(_) => "<namespace>".into(), Value::Function(i) => format!("<function#{i}>"),
            Value::Class(i) => format!("<class#{i}>"), Value::Set(i) => format!("<set#{i}>"),
            Value::Event(i) => format!("<event#{i}>"), Value::Builtin(b) => format!("<builtin {b:?}>"),
            Value::BoundMethod(_) => "<bound method>".into(),
            Value::Task(_) => "<branch task>".into(),
        }
    }
    pub fn spade_eq(&self, other: &Value) -> bool {
        let mut vis = HashSet::new();
        self.spade_eq_vis(other, &mut vis)
    }
    fn spade_eq_vis(&self, other: &Value, vis: &mut HashSet<(usize, usize)>) -> bool {
        match (self, other) {
            (Value::Int(a), Value::Int(b)) => a == b, (Value::Float(a), Value::Float(b)) => a == b,
            (Value::Int(a), Value::Float(b)) => (*a as f64) == *b, (Value::Float(a), Value::Int(b)) => *a == (*b as f64),
            (Value::Str(a), Value::Str(b)) => Rc::ptr_eq(a, b) || **a == **b,
            (Value::Bool(a), Value::Bool(b)) => a == b,
            (Value::Null, Value::Null) => true,
            (Value::Raw(a), Value::Raw(b)) => Rc::ptr_eq(a, b) || **a == **b,
            (Value::List(a), Value::List(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let (ab, bb) = (a.borrow(), b.borrow());
                let eq = ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|(x, y)| x.spade_eq_vis(y, vis));
                vis.remove(&pair);
                eq
            }
            (Value::Dic(a), Value::Dic(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let (ab, bb) = (a.borrow(), b.borrow());
                let eq = ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|((ka, va), (kb, vb))| ka == kb && va.spade_eq_vis(vb, vis));
                vis.remove(&pair);
                eq
            }
            _ => false,
        }
    }
    pub fn to_send(&self) -> Result<SendValue, SpadeError> {
        let mut vis = HashSet::new();
        self.to_send_vis(&mut vis)
    }
    fn to_send_vis(&self, vis: &mut HashSet<usize>) -> Result<SendValue, SpadeError> {
        Ok(match self {
            Value::Int(i) => SendValue::Int(*i), Value::Float(f) => SendValue::Float(*f),
            Value::Str(s) => SendValue::Str((**s).clone()), Value::Bool(b) => SendValue::Bool(*b),
            Value::Null => SendValue::Null, Value::Raw(r) => SendValue::Raw((**r).clone()),
            Value::Function(i) => SendValue::Function(*i), Value::Class(i) => SendValue::Class(*i),
            Value::Set(i) => SendValue::Set(*i), Value::Event(i) => SendValue::Event(*i),
            Value::Builtin(b) => SendValue::Builtin(b.clone()),
            Value::List(l) => {
                let ptr = Rc::as_ptr(l) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic list across branch thread")); }
                let out = l.borrow().iter().map(|v| v.to_send_vis(vis)).collect::<Result<Vec<_>, _>>()?;
                vis.remove(&ptr);
                SendValue::List(out)
            }
            Value::Dic(d) => {
                let ptr = Rc::as_ptr(d) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic dic across branch thread")); }
                let out = d.borrow().iter().map(|(k, v)| Ok((k.clone(), v.to_send_vis(vis)?))).collect::<Result<Vec<_>, SpadeError>>()?;
                vis.remove(&ptr);
                SendValue::Dic(out)
            }
            other => return Err(SpadeError::runtime(format!("Cannot transfer {} across branch thread", other.type_name()))),
        })
    }
}

pub trait HostIo {
    fn write_line(&mut self, text: &str);
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError>;
    fn pause(&mut self);
    fn query_key(&self, _key: &str, _query: &str) -> bool { false }
    fn query_mouse(&self, _axis: &str) -> i64 { 0 }
}

pub struct StdHostIo;
impl HostIo for StdHostIo {
    fn write_line(&mut self, text: &str) { println!("{text}"); }
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError> {
        print!("{prompt}");
        io::stdout().flush().map_err(|e| SpadeError::runtime(format!("stdout flush failed: {e}")))?;
        let mut line = String::new();
        io::stdin().lock().read_line(&mut line).map_err(|e| SpadeError::runtime(format!("stdin read failed: {e}")))?;
        while line.ends_with('\n') || line.ends_with('\r') { line.pop(); }
        Ok(line)
    }
    fn pause(&mut self) {
        print!("Press Enter to continue..."); let _ = io::stdout().flush();
        let mut buf = String::new(); let _ = io::stdin().lock().read_line(&mut buf);
    }
}

struct WorkerHostIo;
impl HostIo for WorkerHostIo {
    fn write_line(&mut self, text: &str) { println!("{text}"); }
    fn read_line(&mut self, _prompt: &str) -> Result<String, SpadeError> {
        Err(SpadeError::runtime("input[] is not supported inside a background branch thread"))
    }
    fn pause(&mut self) {}
}

pub struct BufferHostIo {
    pub output: Vec<String>, pub inputs: Vec<String>, input_cursor: usize,
    pub key_states: HashMap<(String, String), bool>, pub mouse_pos: (i64, i64), pub pause_count: usize,
}
impl BufferHostIo {
    pub fn new(inputs: Vec<String>) -> Self {
        Self { output: Vec::new(), inputs, input_cursor: 0, key_states: HashMap::new(), mouse_pos: (0, 0), pause_count: 0 }
    }
}
impl HostIo for BufferHostIo {
    fn write_line(&mut self, text: &str) { self.output.push(text.to_string()); }
    fn read_line(&mut self, _prompt: &str) -> Result<String, SpadeError> {
        if self.input_cursor < self.inputs.len() { let v = self.inputs[self.input_cursor].clone(); self.input_cursor += 1; Ok(v) }
        else { Ok(String::new()) }
    }
    fn pause(&mut self) { self.pause_count += 1; }
    fn query_key(&self, key: &str, query: &str) -> bool { self.key_states.get(&(key.to_string(), query.to_string())).copied().unwrap_or(false) }
    fn query_mouse(&self, axis: &str) -> i64 { match axis { "x" | "X" => self.mouse_pos.0, "y" | "Y" => self.mouse_pos.1, _ => 0 } }
}

#[derive(Debug, Clone)] struct VarSlot { value: Value, locked: bool, visibility: Visibility, forced_type: Option<ValueType> }
#[derive(Debug, Clone)] struct BlockScope { vars: Vec<(String, VarSlot)>, label: Option<String>, last_write: Option<Value> }
impl BlockScope {
    fn new(label: Option<String>) -> Self { Self { vars: Vec::new(), label, last_write: None } }
    fn get(&self, name: &str) -> Option<&VarSlot> { self.vars.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v) }
    fn get_mut(&mut self, name: &str) -> Option<&mut VarSlot> { self.vars.iter_mut().rev().find(|(k, _)| k == name).map(|(_, v)| v) }
    fn insert(&mut self, name: String, slot: VarSlot) {
        if let Some((_, existing)) = self.vars.iter_mut().rev().find(|(k, _)| k == &name) { *existing = slot; }
        else { self.vars.push((name, slot)); }
    }
}

#[derive(Debug, Clone)] enum LabelEntry { Alias(String), Namespace(Rc<RefCell<NamespaceData>>) }
#[derive(Debug, Clone)] struct CallFrame { chunk: Arc<Chunk>, ip: usize, local_base: usize, local_len: usize, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool }
#[derive(Debug, Clone)] struct TryFrame { frame_depth: usize, scope_depth: usize, catch_ip: usize, err_var: String }

pub struct Vm<'a, H: HostIo> {
    module: Arc<CompiledModule>, host: &'a mut H, stack: Vec<Value>, local_stack: Vec<VarSlot>,
    frames: Vec<CallFrame>, try_stack: Vec<TryFrame>, public_vars: HashMap<String, VarSlot>,
    global_vars: HashMap<String, VarSlot>, labels: HashMap<String, LabelEntry>,
    builtins: HashMap<String, BuiltinKind>, timers: HashMap<String, Instant>,
    jump_counts: HashMap<usize, usize>, rng_state: u64, base_dir: Option<PathBuf>,
    active_imports: HashSet<PathBuf>, scope_pool: Vec<BlockScope>, gc: GcHeap,
}

impl<'a, H: HostIo> Vm<'a, H> {
    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self::from_shared(Arc::new(module), host, base_dir, HashSet::new())
    }

    fn from_shared(module: Arc<CompiledModule>, host: &'a mut H, base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>) -> Self {
        Self {
            module, host, stack: Vec::with_capacity(256), local_stack: Vec::with_capacity(256),
            frames: Vec::with_capacity(64), try_stack: Vec::new(), public_vars: HashMap::new(),
            global_vars: HashMap::new(), labels: HashMap::new(), builtins: core_builtins(),
            timers: HashMap::new(), jump_counts: HashMap::new(), rng_state: 0, base_dir,
            active_imports, scope_pool: Vec::with_capacity(16), gc: GcHeap::new(),
        }
    }

    fn collect_gc(&mut self) -> usize {
        self.gc.lists.retain(|w| w.strong_count() > 0);
        self.gc.dics.retain(|w| w.strong_count() > 0);
        self.gc.objects.retain(|w| w.strong_count() > 0);
        self.gc.namespaces.retain(|w| w.strong_count() > 0);

        let mut marked = HashSet::new();
        for v in &self.stack { mark_value(v, &mut marked); }
        for slot in &self.local_stack { mark_value(&slot.value, &mut marked); }
        for f in &self.frames {
            for s in &f.scopes {
                for (_, slot) in &s.vars { mark_value(&slot.value, &mut marked); }
                if let Some(lw) = &s.last_write { mark_value(lw, &mut marked); }
            }
        }
        for slot in self.public_vars.values() { mark_value(&slot.value, &mut marked); }
        for slot in self.global_vars.values() { mark_value(&slot.value, &mut marked); }
        for entry in self.labels.values() {
            if let LabelEntry::Namespace(ns) = entry {
                let ptr = Rc::as_ptr(ns) as usize;
                if marked.insert(ptr) { for v in ns.borrow().members.values() { mark_value(v, &mut marked); } }
            }
        }

        let dead_lists: Vec<_> = self.gc.lists.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_dics: Vec<_> = self.gc.dics.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_objs: Vec<_> = self.gc.objects.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_nss: Vec<_> = self.gc.namespaces.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();

        let broken = dead_lists.len() + dead_dics.len() + dead_objs.len() + dead_nss.len();
        for rc in dead_lists { let d = std::mem::take(&mut *rc.borrow_mut()); drop(d); }
        for rc in dead_dics { let d = std::mem::take(&mut *rc.borrow_mut()); drop(d); }
        for rc in dead_objs { let d = std::mem::take(&mut rc.borrow_mut().fields); drop(d); }
        for rc in dead_nss { let d = std::mem::take(&mut rc.borrow_mut().members); drop(d); }

        self.gc.lists.retain(|w| w.strong_count() > 0);
        self.gc.dics.retain(|w| w.strong_count() > 0);
        self.gc.objects.retain(|w| w.strong_count() > 0);
        self.gc.namespaces.retain(|w| w.strong_count() > 0);

        let live = self.gc.lists.len() + self.gc.dics.len() + self.gc.objects.len() + self.gc.namespaces.len();
        self.gc.alloc_since_gc = 0;
        self.gc.threshold = (live.saturating_mul(2)).max(4096);
        broken
    }

    fn take_scope(&mut self, label: Option<String>) -> BlockScope {
        if let Some(mut s) = self.scope_pool.pop() {
            s.vars.clear(); s.label = label; s.last_write = None; s
        } else { BlockScope::new(label) }
    }
    fn recycle_scope(&mut self, mut s: BlockScope) {
        if self.scope_pool.len() < 64 { s.vars.clear(); s.label = None; s.last_write = None; self.scope_pool.push(s); }
    }

    pub fn run(&mut self) -> Result<(), SpadeError> {
        let top_chunk = Arc::clone(&self.module.top_level);
        let root_scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk: top_chunk, ip: 0, local_base: 0, local_len: 0, scopes: vec![root_scope], fn_label: None, return_to_caller: false });
        self.execute_loop()?;
        if let Some(entry_idx) = self.module.entry_func {
            self.invoke_function(entry_idx, Vec::new(), Vec::new())?;
            self.execute_loop()?;
            let _ = self.stack.pop();
        }
        Ok(())
    }

    fn execute_loop(&mut self) -> Result<(), SpadeError> { self.run_until_depth(0) }

    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        while self.frames.len() > min_depth {
            let frame_idx = self.frames.len() - 1;
            let chunk = Arc::clone(&self.frames[frame_idx].chunk);
            let code = &chunk.code;
            let code_len = code.len();
            let mut ip = self.frames[frame_idx].ip;
            let lbase = self.frames[frame_idx].local_base;
            let llen = self.frames[frame_idx].local_len;

            let loop_res: Result<(), SpadeError> = (|| {
                loop {
                    if ip >= code_len {
                        self.frames[frame_idx].ip = ip;
                        return Ok(());
                    }
                    let op = &code[ip];
                    ip += 1;
                    match op {
                        OpCode::LoadConst(idx) => {
                            let c = chunk.constants.get(*idx).ok_or_else(|| SpadeError::runtime("Constant OOB"))?;
                            let val = match c {
                                Constant::Int(v) => Value::Int(*v), Constant::Float(v) => Value::Float(*v),
                                Constant::Str(s) => Value::Str(Rc::new(s.clone())), Constant::Bool(b) => Value::Bool(*b),
                                Constant::Null => Value::Null, Constant::Raw(r) => Value::Raw(Rc::new(r.clone())),
                                Constant::FuncRef(i) => Value::Function(*i), Constant::ClassRef(i) => Value::Class(*i),
                                Constant::EventRef(i) => Value::Event(*i), Constant::SetRef(i) => Value::Set(*i),
                            };
                            self.stack.push(val);
                        }
                        OpCode::LoadLocal(slot) => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let val = self.local_stack[lbase + *slot].value.clone();
                            self.stack.push(val);
                        }
                        OpCode::DeclareLocal { slot, locked, forced_type } => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let value = self.pop_val()?;
                            if let Some(ft) = forced_type && !value.matches_type(*ft) {
                                return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                            }
                            let s = &mut self.local_stack[lbase + *slot];
                            s.value = value; s.locked = *locked; s.forced_type = *forced_type;
                        }
                        OpCode::StoreLocal(slot) => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let value = self.pop_val()?;
                            assign_slot("<local>", &mut self.local_stack[lbase + *slot], value)?;
                        }
                        OpCode::LockLocal(slot) => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            self.local_stack[lbase + *slot].locked = true;
                        }
                        OpCode::IncLocal(slot, delta) => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let s = &mut self.local_stack[lbase + *slot];
                            if !s.locked && (s.forced_type.is_none() || s.forced_type == Some(ValueType::Int))
                                && let Value::Int(v) = s.value
                            {
                                s.value = Value::Int(v.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?);
                            } else {
                                let cur = s.value.clone();
                                self.binary_add_vals(cur, Value::Int(*delta))?;
                                let new_val = self.pop_val()?;
                                assign_slot("<local>", &mut self.local_stack[lbase + *slot], new_val)?;
                            }
                        }
                        OpCode::GetLocalList(arr_slot, idx_slot) => {
                            if *arr_slot >= llen || *idx_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let fallback = {
                                let a = &self.local_stack[lbase + *arr_slot].value;
                                let b = &self.local_stack[lbase + *idx_slot].value;
                                if let (Value::List(list), Value::Int(idx)) = (a, b) {
                                    let l = list.borrow();
                                    if *idx < 0 || (*idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[*idx as usize].clone());
                                    None
                                } else {
                                    Some((a.clone(), b.clone()))
                                }
                            };
                            if let Some((callee, arg0)) = fallback {
                                self.frames[frame_idx].ip = ip;
                                match callee {
                                    Value::Function(fn_idx) => { self.invoke_fn_slice(fn_idx, &[arg0])?; return Ok(()); }
                                    other => {
                                        self.invoke_value(other, vec![arg0], Vec::new())?;
                                        if self.frames.len() != frame_idx + 1 { return Ok(()); }
                                    }
                                }
                            }
                        }
                        OpCode::GetLocalListOffset(arr_slot, idx_slot, delta) => {
                            if *arr_slot >= llen || *idx_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let fallback = {
                                let a = &self.local_stack[lbase + *arr_slot].value;
                                let b = &self.local_stack[lbase + *idx_slot].value;
                                if let (Value::List(list), Value::Int(base_idx)) = (a, b) {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                    None
                                } else {
                                    Some((a.clone(), b.clone()))
                                }
                            };
                            if let Some((callee, bval)) = fallback {
                                self.binary_add_vals(bval, Value::Int(*delta))?;
                                let arg0 = self.pop_val()?;
                                self.frames[frame_idx].ip = ip;
                                match callee {
                                    Value::Function(fn_idx) => { self.invoke_fn_slice(fn_idx, &[arg0])?; return Ok(()); }
                                    other => {
                                        self.invoke_value(other, vec![arg0], Vec::new())?;
                                        if self.frames.len() != frame_idx + 1 { return Ok(()); }
                                    }
                                }
                            }
                        }
                        OpCode::SetLocalListOffset(arr_slot, idx_slot, delta) => {
                            if *arr_slot >= llen || *idx_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let val = self.pop_val()?;
                            let a = &self.local_stack[lbase + *arr_slot].value;
                            let b = &self.local_stack[lbase + *idx_slot].value;
                            match (a, b) {
                                (Value::List(list), Value::Int(base_idx)) => {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let mut l = list.borrow_mut();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    l[idx as usize] = val;
                                }
                                (Value::Dic(dic), key) => {
                                    let dic_rc = Rc::clone(dic);
                                    let kc = key.clone();
                                    let ks = if *delta == 0 { kc.to_spade_string() } else {
                                        self.binary_add_vals(kc, Value::Int(*delta))?;
                                        self.pop_val()?.to_spade_string()
                                    };
                                    let mut d = dic_rc.borrow_mut();
                                    if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                                }
                                (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                            }
                        }
                        OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => {
                            if *a_slot >= llen || *b_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let a = &self.local_stack[lbase + *a_slot].value;
                            let b = &self.local_stack[lbase + *b_slot].value;
                            let cond = match (a, b) {
                                (Value::Int(x), Value::Int(y)) => match cmp {
                                    CmpKind::Lt => x < y, CmpKind::Gt => x > y,
                                    CmpKind::Lte => x <= y, CmpKind::Gte => x >= y,
                                    CmpKind::Eq => x == y, CmpKind::Neq => x != y,
                                },
                                (Value::Float(x), Value::Float(y)) => match cmp {
                                    CmpKind::Lt => x < y, CmpKind::Gt => x > y,
                                    CmpKind::Lte => x <= y, CmpKind::Gte => x >= y,
                                    CmpKind::Eq => x == y, CmpKind::Neq => x != y,
                                },
                                (Value::Int(x), Value::Float(y)) => {
                                    let xf = *x as f64;
                                    match cmp { CmpKind::Lt => xf < *y, CmpKind::Gt => xf > *y, CmpKind::Lte => xf <= *y, CmpKind::Gte => xf >= *y, CmpKind::Eq => xf == *y, CmpKind::Neq => xf != *y }
                                }
                                (Value::Float(x), Value::Int(y)) => {
                                    let yf = *y as f64;
                                    match cmp { CmpKind::Lt => *x < yf, CmpKind::Gt => *x > yf, CmpKind::Lte => *x <= yf, CmpKind::Gte => *x >= yf, CmpKind::Eq => *x == yf, CmpKind::Neq => *x != yf }
                                }
                                _ => match cmp {
                                    CmpKind::Eq => a.spade_eq(b),
                                    CmpKind::Neq => !a.spade_eq(b),
                                    _ => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", a.type_name(), b.type_name()))),
                                },
                            };
                            if !cond {
                                if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                                ip = *target;
                            }
                        }
                        OpCode::SetIndex => {
                            let val = self.pop_val()?; let idx = self.pop_val()?; let obj = self.pop_val()?;
                            match (obj, idx) {
                                (Value::List(list), Value::Int(i)) => {
                                    let mut l = list.borrow_mut();
                                    if i < 0 || (i as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {i} out of bounds"))); }
                                    l[i as usize] = val;
                                }
                                (Value::Dic(dic), key) => {
                                    let ks = key.to_spade_string(); let mut d = dic.borrow_mut();
                                    if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                                }
                                (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                            }
                        }
                        OpCode::Add => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_add_vals(a, b)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Sub => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_sub(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '-'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_sub, |x, y| x - y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Mul => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_mul(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_mul, |x, y| x * y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Eq => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x == y)),
                            (Some(b), Some(a)) => self.stack.push(Value::Bool(a.spade_eq(&b))),
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Neq => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x != y)),
                            (Some(b), Some(a)) => self.stack.push(Value::Bool(!a.spade_eq(&b))),
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Lt => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x < y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x < y, |x, y| x < y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Gt => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x > y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x > y, |x, y| x > y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Lte => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x <= y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x <= y, |x, y| x <= y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Gte => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x >= y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x >= y, |x, y| x >= y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Jump(target) => {
                            if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                            ip = *target;
                        }
                        OpCode::JumpIfFalse(target) => {
                            let cond = self.pop_val()?;
                            let truthy = match &cond { Value::Bool(b) => *b, Value::Int(i) => *i != 0, _ => cond.is_truthy() };
                            if !truthy {
                                if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                                ip = *target;
                            }
                        }
                        OpCode::Pop => { self.stack.pop(); }
                        OpCode::Call1 => {
                            let a0 = self.pop_val()?;
                            let callee = self.pop_val()?;
                            match (callee, a0) {
                                (Value::List(list), Value::Int(idx)) => {
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                }
                                (Value::Function(fn_idx), arg0) => {
                                    self.frames[frame_idx].ip = ip;
                                    self.invoke_fn_slice(fn_idx, &[arg0])?;
                                    return Ok(());
                                }
                                (other, arg0) => {
                                    self.frames[frame_idx].ip = ip;
                                    self.invoke_value(other, vec![arg0], Vec::new())?;
                                    if self.frames.len() != frame_idx + 1 { return Ok(()); }
                                }
                            }
                        }
                        OpCode::Call0 | OpCode::Call2 | OpCode::Call { .. } => {
                            self.frames[frame_idx].ip = ip;
                            self.step_call(op)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(()); }
                        }
                        OpCode::Return(ret_type) => {
                            self.frames[frame_idx].ip = ip;
                            self.exec_return(*ret_type)?;
                            return Ok(());
                        }
                        OpCode::Halt => {
                            self.frames[frame_idx].ip = ip;
                            if let Some(mut f) = self.frames.pop() {
                                self.local_stack.truncate(f.local_base);
                                for s in f.scopes.drain(..) { self.recycle_scope(s); }
                            }
                            return Ok(());
                        }
                        _ => {
                            self.frames[frame_idx].ip = ip;
                            self.step_cold(op, &chunk)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(()); }
                            ip = self.frames[frame_idx].ip;
                        }
                    }
                }
            })();

            if let Err(err) = loop_res {
                if self.try_stack.last().is_some_and(|tf| tf.frame_depth > min_depth) {
                    let tf = self.try_stack.pop().unwrap();
                    while self.frames.len() > tf.frame_depth {
                        let mut popped = self.frames.pop().unwrap();
                        self.local_stack.truncate(popped.local_base);
                        for s in popped.scopes.drain(..) { self.recycle_scope(s); }
                    }
                    let cur_len = self.frames.last().unwrap().scopes.len();
                    for _ in tf.scope_depth..cur_len {
                        let s = self.frames.last_mut().unwrap().scopes.pop().unwrap();
                        self.recycle_scope(s);
                    }
                    let catch_len = self.frames.last().unwrap().chunk.code.len();
                    if tf.catch_ip > catch_len { return Err(SpadeError::runtime("Corrupted catch_ip in bytecode")); }
                    let mut err_scope = self.take_scope(None);
                    err_scope.insert(tf.err_var, VarSlot { value: Value::Str(Rc::new(err.message)), locked: false, visibility: Visibility::Private, forced_type: None });
                    let frame = self.frames.last_mut().unwrap();
                    frame.scopes.push(err_scope);
                    frame.ip = tf.catch_ip;
                } else { return Err(err); }
            } else if self.frames.len() == frame_idx + 1 && self.frames[frame_idx].ip >= code_len {
                let mut finished = self.frames.pop().unwrap();
                self.local_stack.truncate(finished.local_base);
                for s in finished.scopes.drain(..) { self.recycle_scope(s); }
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
                if !finished.return_to_caller { break; }
            }
        }
        Ok(())
    }

    #[inline(never)]
    fn step_call(&mut self, op: &OpCode) -> Result<(), SpadeError> {
        match op {
            OpCode::Call0 => {
                let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[])?,
                    other => self.invoke_value(other, Vec::new(), Vec::new())?,
                }
            }
            OpCode::Call2 => {
                let a1 = self.pop_val()?; let a0 = self.pop_val()?; let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[a0, a1])?,
                    other => self.invoke_value(other, vec![a0, a1], Vec::new())?,
                }
            }
            OpCode::Call { pos_argc, named_keys } => {
                if self.stack.len() < named_keys.len() + *pos_argc + 1 {
                    return Err(SpadeError::runtime("VM stack underflow in Call"));
                }
                let ns = self.stack.len() - named_keys.len();
                let nvals: Vec<Value> = self.stack.drain(ns..).collect();
                let named: Vec<(String, Value)> = named_keys.iter().cloned().zip(nvals).collect();
                let ps = self.stack.len() - *pos_argc;
                let pos_args: Vec<Value> = self.stack.drain(ps..).collect();
                let callee = self.pop_val()?;
                self.invoke_value(callee, pos_args, named)?;
            }
            _ => {}
        }
        Ok(())
    }

    #[inline(never)]
    fn exec_return(&mut self, ret_type: Option<ValueType>) -> Result<(), SpadeError> {
        let mut val = self.pop_val()?;
        if let Some(rt) = ret_type && !val.matches_type(rt) { val = cast_value(val, rt)?; }
        let mut finished = self.frames.pop().unwrap();
        self.local_stack.truncate(finished.local_base);
        let new_depth = self.frames.len();
        while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
        if let Some(lbl) = finished.fn_label.take()
            && let Some(LabelEntry::Namespace(ns)) = self.labels.get(&lbl)
            && let Some(root_scope) = finished.scopes.first()
        {
            let mut map = ns.borrow_mut();
            for (k, slot) in &root_scope.vars {
                if slot.visibility == Visibility::Private { map.members.insert(k.clone(), slot.value.clone()); }
            }
        }
        let to_caller = finished.return_to_caller;
        for s in finished.scopes.drain(..) { self.recycle_scope(s); }
        if to_caller { self.stack.push(val); } else { self.frames.clear(); }
        Ok(())
    }

    #[cold]
    #[inline(never)]
    fn step_cold(&mut self, op: &OpCode, chunk: &Chunk) -> Result<(), SpadeError> {
        match op {
            OpCode::MakeList(n) => {
                if self.stack.len() < *n { return Err(SpadeError::runtime("VM stack underflow in MakeList")); }
                let start = self.stack.len() - *n;
                let items: Vec<Value> = self.stack.drain(start..).collect();
                let v = self.gc.alloc_list(items); self.stack.push(v);
                if self.gc.should_collect() { self.collect_gc(); }
            }
            OpCode::MakeDic(n) => {
                let need = n.saturating_mul(2);
                if self.stack.len() < need { return Err(SpadeError::runtime("VM stack underflow in MakeDic")); }
                let start = self.stack.len() - need;
                let raw: Vec<Value> = self.stack.drain(start..).collect();
                let mut entries = Vec::with_capacity(*n);
                for pair in raw.chunks_exact(2) { entries.push((pair[0].to_spade_string(), pair[1].clone())); }
                let v = self.gc.alloc_dic(entries); self.stack.push(v);
                if self.gc.should_collect() { self.collect_gc(); }
            }
            OpCode::BuildFString(n) => {
                if self.stack.len() < *n { return Err(SpadeError::runtime("VM stack underflow in BuildFString")); }
                let start = self.stack.len() - *n;
                let mut out = String::new();
                for p in self.stack.drain(start..) { out.push_str(&p.to_spade_string()); }
                self.stack.push(Value::Str(Rc::new(out)));
            }
            OpCode::LoadVar(name) => { let val = self.resolve_var(name)?; self.stack.push(val); }
            OpCode::DeclareVar { name, visibility, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(*ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch for '{name}': expected {ft:?}, got {}", value.type_name())));
                }
                self.declare_var_slot(name.clone(), VarSlot { value, locked: *locked, visibility: *visibility, forced_type: *forced_type });
            }
            OpCode::StoreVar(name) => { let val = self.pop_val()?; self.store_var(name, val)?; }
            OpCode::LockVar(name) => self.lock_var(name)?,
            OpCode::BindLabelAlias { label, target } => {
                if let Value::Function(fn_idx) = self.resolve_var(target)? {
                    let ns = self.gc.alloc_namespace(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) });
                    self.labels.insert(label.clone(), LabelEntry::Namespace(ns));
                } else {
                    self.labels.insert(label.clone(), LabelEntry::Alias(target.clone()));
                }
            }
            OpCode::PrepopulateLabelMembers { label, keys } => {
                if self.stack.len() < keys.len() { return Err(SpadeError::runtime("VM stack underflow")); }
                let start = self.stack.len() - keys.len();
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                if let Some(LabelEntry::Namespace(ns)) = self.labels.get(label) {
                    let mut map = ns.borrow_mut();
                    for (k, v) in keys.iter().zip(vals.into_iter()) { map.members.insert(k.clone(), v); }
                }
            }
            OpCode::PushBlockScope { label } => {
                let s = self.take_scope(label.clone());
                self.frames.last_mut().unwrap().scopes.push(s);
            }
            OpCode::PopBlockScope => {
                let cur_depth = self.frames.len();
                let popped = self.frames.last_mut().unwrap().scopes.pop();
                let rem_scopes = self.frames.last().unwrap().scopes.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > rem_scopes) {
                    self.try_stack.pop();
                }
                if let Some(mut scope) = popped {
                    if let Some(lbl) = scope.label.take() {
                        let mut members = HashMap::new();
                        for (k, slot) in scope.vars.drain(..) { members.insert(k, slot.value); }
                        if let Some(w) = scope.last_write.take() { members.entry("write".to_string()).or_insert(w); }
                        let ns = self.gc.alloc_namespace(NamespaceData { members, callable_func: None });
                        self.labels.insert(lbl, LabelEntry::Namespace(ns));
                    }
                    self.recycle_scope(scope);
                }
            }
            OpCode::GetField(field) => { let obj = self.pop_val()?; let v = self.get_field(obj, field)?; self.stack.push(v); }
            OpCode::SetField(field) => {
                let val = self.pop_val()?; let obj = self.pop_val()?;
                match obj {
                    Value::Object(inst) => { inst.borrow_mut().fields.insert(field.clone(), val); }
                    Value::Dic(entries) => {
                        let mut d = entries.borrow_mut();
                        if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == field) { *ex = val; } else { d.push((field.clone(), val)); }
                    }
                    Value::Namespace(ns) => { ns.borrow_mut().members.insert(field.clone(), val); }
                    other => return Err(SpadeError::runtime(format!("Cannot set field '{field}' on {}", other.type_name()))),
                }
            }
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
            OpCode::And => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() && b.is_truthy())); }
            OpCode::Or => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() || b.is_truthy())); }
            OpCode::Not => { let a = self.pop_val()?; self.stack.push(Value::Bool(!a.is_truthy())); }
            OpCode::Neg => match self.pop_val()? {
                Value::Int(i) => self.stack.push(Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?)),
                Value::Float(f) => self.stack.push(Value::Float(-f)),
                o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
            },
            OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, *target)?); }
            OpCode::FileOp(keys) => {
                if self.stack.len() < keys.len() { return Err(SpadeError::runtime("VM stack underflow in FileOp")); }
                let start = self.stack.len() - keys.len();
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                let res = self.exec_file_op(keys, vals)?;
                self.stack.push(res);
            }
            OpCode::Random => {
                let max = as_int(&self.pop_val()?)?; let min = as_int(&self.pop_val()?)?;
                self.stack.push(Value::Int(random_int_inclusive(&mut self.rng_state, min, max)?));
            }
            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                self.stack.push(Value::Float(self.timers.get(&id).map(|t| t.elapsed().as_secs_f64()).unwrap_or(0.0)));
            }
            OpCode::TimerCmd(action) => {
                let id = self.pop_val()?.to_spade_string();
                match action.as_str() {
                    "start" => { self.timers.insert(id, Instant::now()); }
                    "clear" | "reset" | "stop" => { self.timers.remove(&id); }
                    other => return Err(SpadeError::runtime(format!("Unknown timer action '{other}'"))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::KeyQuery(query) => { let key = self.pop_val()?.to_spade_string(); let r = self.host.query_key(&key, query); self.stack.push(Value::Bool(r)); }
            OpCode::MouseQuery(axis) => { let v = self.host.query_mouse(axis); self.stack.push(Value::Int(v)); }
            OpCode::JumpSource { site_id, stop_at } => {
                let col_raw = as_int(&self.pop_val()?)?;
                let line_raw = as_int(&self.pop_val()?)?;
                if col_raw < 0 || line_raw < 0 {
                    return Err(SpadeError::runtime(format!("Invalid jump target line[{line_raw}], col[{col_raw}]")));
                }
                let (target_col, target_line) = (col_raw as usize, line_raw as usize);
                let count = self.jump_counts.get(site_id).copied().unwrap_or(0);
                if stop_at.is_some_and(|limit| count >= limit) {
                    self.jump_counts.insert(*site_id, 0);
                } else {
                    self.jump_counts.insert(*site_id, count + 1);
                    if let Some(sp) = chunk.source_map.iter()
                        .find(|sp| sp.line > target_line || (sp.line == target_line && sp.col >= target_col))
                        .or_else(|| chunk.source_map.iter().find(|sp| sp.line >= target_line))
                    {
                        let target_ip = sp.ip;
                        let cur_depth = self.frames.len();
                        while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > 1) {
                            self.try_stack.pop();
                        }
                        let cur_scopes = self.frames.last().unwrap().scopes.len();
                        for _ in 1..cur_scopes {
                            let s = self.frames.last_mut().unwrap().scopes.pop().unwrap();
                            self.recycle_scope(s);
                        }
                        self.frames.last_mut().unwrap().ip = target_ip;
                    } else {
                        return Err(SpadeError::runtime(format!("line[{target_line}], col[{target_col}] target not found")));
                    }
                }
            }
            OpCode::PushTry { catch_ip, err_var } => {
                let f = self.frames.len(); let s = self.frames.last().unwrap().scopes.len();
                self.try_stack.push(TryFrame { frame_depth: f, scope_depth: s, catch_ip: *catch_ip, err_var: err_var.clone() });
            }
            OpCode::PopTry => { self.try_stack.pop(); }
            OpCode::Import(m) => self.exec_import(m)?,
            OpCode::RunEvent(ev_name) => {
                let Value::Event(ev_idx) = self.resolve_var(ev_name)? else {
                    return Err(SpadeError::runtime(format!("'{ev_name}' is not an event")));
                };
                self.invoke_event(ev_idx)?;
            }
            _ => {}
        }
        Ok(())
    }

    #[inline]
    fn pop_val(&mut self) -> Result<Value, SpadeError> { self.stack.pop().ok_or_else(|| SpadeError::runtime("VM stack underflow")) }

    fn declare_var_slot(&mut self, name: String, slot: VarSlot) {
        match slot.visibility {
            Visibility::Global => { self.global_vars.insert(name, slot); }
            Visibility::Public => { self.public_vars.insert(name, slot); }
            Visibility::Private => { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().insert(name, slot); }
            Visibility::Default => {
                let is_top_level = self.frames.len() == 1 && self.frames.last().unwrap().scopes.len() == 1;
                if is_top_level { self.public_vars.insert(name, slot); }
                else { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().insert(name, slot); }
            }
        }
    }

    fn resolve_var(&self, name: &str) -> Result<Value, SpadeError> {
        if let Some(frame) = self.frames.last() {
            for scope in frame.scopes.iter().rev() {
                if let Some(slot) = scope.get(name) { return Ok(slot.value.clone()); }
            }
        }
        if let Some(slot) = self.public_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(slot) = self.global_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(lbl) = self.labels.get(name) {
            return match lbl { LabelEntry::Alias(t) => self.resolve_var(t), LabelEntry::Namespace(ns) => Ok(Value::Namespace(Rc::clone(ns))) };
        }
        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }
        Err(SpadeError::runtime(format!("Undefined identifier '{name}'")))
    }

    fn store_var(&mut self, name: &str, value: Value) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.get_mut(name) { return assign_slot(name, slot, value); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(slot) = self.global_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(LabelEntry::Alias(target)) = self.labels.get(name).cloned() { return self.store_var(&target, value); }
        Err(SpadeError::runtime(format!("Cannot assign to undeclared variable '{name}'")))
    }

    fn lock_var(&mut self, name: &str) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.get_mut(name) { slot.locked = true; return Ok(()); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        if let Some(slot) = self.global_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        Err(SpadeError::runtime(format!("Cannot lock undeclared variable '{name}'")))
    }

    fn get_field(&self, obj: Value, field: &str) -> Result<Value, SpadeError> {
        match obj {
            Value::Namespace(ns) => ns.borrow().members.get(field).cloned().ok_or_else(|| SpadeError::runtime(format!("Namespace has no member '{field}'"))),
            Value::Object(ref inst) => {
                let b = inst.borrow();
                if let Some(v) = b.fields.get(field) { return Ok(v.clone()); }
                let cls = self.module.classes.get(b.class_idx).ok_or_else(|| SpadeError::runtime("Invalid class index"))?;
                if let Some((_, fn_idx)) = cls.methods.iter().find(|(m, _)| m == field) {
                    return Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::UserFunc(*fn_idx)))));
                }
                Err(SpadeError::runtime(format!("Class '{}' has no field/method '{field}'", cls.name)))
            }
            Value::List(_) => {
                let kind = match field {
                    "add" | "append" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,
                    "remove" => BuiltinKind::ListRemove, "clear" => BuiltinKind::ListClear,
                    "sort" => BuiltinKind::ListSort,
                    "len" | "length" => BuiltinKind::Len,
                    _ => return Err(SpadeError::runtime(format!("List has no method '{field}'"))),
                };
                Ok(Value::BoundMethod(Rc::new((obj, MethodTarget::Builtin(kind)))))
            }
            Value::Dic(ref d) => match field {
                "keys" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicKeys))))),
                "has" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicHas))))),
                _ => d.borrow().iter().find(|(k, _)| k == field).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Dic has no key '{field}'"))),
            },
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),
        }
    }

    fn invoke_value(&mut self, callee: Value, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        match callee {
            Value::Function(fn_idx) => self.invoke_function(fn_idx, pos_args, named_args),
            Value::Namespace(ns) => match ns.borrow().callable_func {
                Some(idx) => self.invoke_function(idx, pos_args, named_args),
                None => Err(SpadeError::runtime("Namespace label is not callable")),
            },
            Value::Class(cls_idx) => self.instantiate_class(cls_idx, pos_args),
            Value::Set(set_idx) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("set[key] expects 1 argument")); }
                let res = self.invoke_set(set_idx, pos_args.into_iter().next().unwrap())?;
                self.stack.push(res); Ok(())
            }
            Value::Builtin(kind) => { let r = self.invoke_builtin(kind, None, pos_args)?; self.stack.push(r); Ok(()) }
            Value::BoundMethod(bm) => match &bm.1 {
                MethodTarget::Builtin(kind) => { let r = self.invoke_builtin(kind.clone(), Some(bm.0.clone()), pos_args)?; self.stack.push(r); Ok(()) }
                MethodTarget::UserFunc(fn_idx) => {
                    let mut all = vec![bm.0.clone()]; all.extend(pos_args);
                    self.invoke_function(*fn_idx, all, named_args)
                }
            },
            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?; let l = list.borrow();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {idx} out of bounds"))); }
                self.stack.push(l[idx as usize].clone()); Ok(())
            }
            Value::Dic(dic) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("Dic lookup expects 1 key")); }
                let key = pos_args[0].to_spade_string();
                let val = dic.borrow().iter().find(|(k, _)| k == &key).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Key '{key}' not found in dic")))?;
                self.stack.push(val); Ok(())
            }
            Value::Str(s) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("String index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                if idx < 0 { return Err(SpadeError::runtime(format!("String index {idx} out of bounds"))); }
                let ch = s.chars().nth(idx as usize).ok_or_else(|| SpadeError::runtime(format!("String index {idx} out of bounds")))?;
                self.stack.push(Value::Str(Rc::new(ch.to_string()))); Ok(())
            }
            other => Err(SpadeError::runtime(format!("{} is not callable or indexable", other.type_name()))),
        }
    }

    fn invoke_fn_slice(&mut self, fn_idx: usize, args: &[Value]) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        if proto.num_locals > 0 && proto.label.is_none() {
            let base = self.local_stack.len();
            self.local_stack.resize(base + proto.num_locals, VarSlot { value: Value::Null, locked: false, visibility: Visibility::Private, forced_type: None });
            for (i, val) in args.iter().take(proto.params.len()).enumerate() {
                self.local_stack[base + i].value = val.clone();
            }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: base, local_len: proto.num_locals, scopes: vec![scope], fn_label, return_to_caller: true });
            return Ok(());
        }
        self.recycle_scope(scope);
        self.invoke_function(fn_idx, args.to_vec(), Vec::new())
    }

    fn invoke_function(&mut self, fn_idx: usize, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let mut scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        let num_locals = proto.num_locals;
        if num_locals > 0 && proto.label.is_none() {
            let base = self.local_stack.len();
            self.local_stack.resize(base + num_locals, VarSlot { value: Value::Null, locked: false, visibility: Visibility::Private, forced_type: None });
            if named_args.is_empty() {
                for (i, val) in pos_args.into_iter().take(proto.params.len()).enumerate() {
                    self.local_stack[base + i].value = val;
                }
            } else {
                let mut pos_iter = pos_args.into_iter();
                let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
                for (i, param) in proto.params.iter().enumerate() {
                    self.local_stack[base + i].value = match param {
                        ParamSpec::Positional(_) => pos_iter.next().unwrap_or(Value::Null),
                        ParamSpec::NamedAlias { external_key, .. } => named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null),
                    };
                }
            }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: base, local_len: num_locals, scopes: vec![scope], fn_label, return_to_caller: true });
        } else {
            let mut pos_iter = pos_args.into_iter();
            let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
            for param in &proto.params {
                match param {
                    ParamSpec::Positional(name) => {
                        scope.insert(name.clone(), VarSlot { value: pos_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
                    }
                    ParamSpec::NamedAlias { external_key, local_name } => {
                        let val = named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null);
                        scope.insert(local_name.clone(), VarSlot { value: val, locked: false, visibility: Visibility::Private, forced_type: None });
                    }
                }
            }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label, return_to_caller: true });
        }
        Ok(())
    }

    fn invoke_event(&mut self, ev_idx: usize) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let chunk = Arc::clone(&self.module.events.get(ev_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid event index #{ev_idx}")))?.chunk);
        let target_depth = self.frames.len();
        let scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;
        let _ = self.stack.pop();
        Ok(())
    }

    fn instantiate_class(&mut self, cls_idx: usize, pos_args: Vec<Value>) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let cls = self.module.classes.get(cls_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid class index #{cls_idx}")))?.clone();
        let obj = self.gc.alloc_object(ObjectInstance { class_idx: cls_idx, fields: HashMap::new() });
        if let Some((_, loadout_idx)) = cls.methods.iter().find(|(m, _)| m == "_loadout_") {
            let loadout_fn = self.module.functions.get(*loadout_idx).ok_or_else(|| SpadeError::runtime("Invalid _loadout_ method index"))?;
            let chunk = Arc::clone(&loadout_fn.chunk);
            let mut scope = self.take_scope(None);
            scope.insert("self".to_string(), VarSlot { value: obj.clone(), locked: false, visibility: Visibility::Private, forced_type: None });
            let mut arg_iter = pos_args.into_iter();
            for p in &cls.params {
                if p == "self" { continue; }
                scope.insert(p.clone(), VarSlot { value: arg_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
            }
            let target_depth = self.frames.len();
            self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
            self.run_until_depth(target_depth)?;
            let _ = self.stack.pop();
        }
        self.stack.push(obj); Ok(())
    }

    fn invoke_set(&mut self, set_idx: usize, key: Value) -> Result<Value, SpadeError> {
        let set_proto = self.module.sets.get(set_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid set index #{set_idx}")))?.clone();
        for (i, expr_chunk) in set_proto.case_exprs.into_iter().enumerate() {
            if self.eval_subchunk(expr_chunk)?.spade_eq(&key) {
                let _ = self.eval_subchunk(set_proto.case_bodies[i].clone())?;
                return Ok(key);
            }
        }
        Ok(Value::Null)
    }

    fn eval_subchunk(&mut self, chunk: Arc<Chunk>) -> Result<Value, SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let target_depth = self.frames.len();
        let scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;
        Ok(self.stack.pop().unwrap_or(Value::Null))
    }

    fn spawn_branch_task(&mut self, callee: Value, args: Vec<Value>) -> Result<Value, SpadeError> {
        enum BranchTarget { Fn(usize), Ev(usize) }
        let target = match callee {
            Value::Function(idx) => BranchTarget::Fn(idx),
            Value::Event(idx) => BranchTarget::Ev(idx),
            Value::Namespace(ns) => match ns.borrow().callable_func {
                Some(idx) => BranchTarget::Fn(idx),
                None => return Err(SpadeError::runtime("Namespace label is not callable in branch[]")),
            },
            other => return Err(SpadeError::runtime(format!("branch[] expects function or event, got {}", other.type_name()))),
        };
        let send_args = args.iter().map(Value::to_send).collect::<Result<Vec<_>, _>>()?;
        let pub_snap: Vec<(String, SendValue, bool, Option<ValueType>)> = self.public_vars.iter()
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type)))
            .collect();
        let glob_snap: Vec<(String, SendValue, bool, Option<ValueType>)> = self.global_vars.iter()
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type)))
            .collect();
        let shared_mod = Arc::clone(&self.module);
        let base_dir = self.base_dir.clone();

        let handle = thread::spawn(move || -> Result<SendValue, SpadeError> {
            let mut host = WorkerHostIo;
            let mut wvm = Vm::from_shared(shared_mod, &mut host, base_dir, HashSet::new());
            for (k, sv, locked, ft) in pub_snap {
                wvm.public_vars.insert(k, VarSlot { value: sv.into_value(), locked, visibility: Visibility::Public, forced_type: ft });
            }
            for (k, sv, locked, ft) in glob_snap {
                wvm.global_vars.insert(k, VarSlot { value: sv.into_value(), locked, visibility: Visibility::Global, forced_type: ft });
            }
            match target {
                BranchTarget::Fn(fn_idx) => {
                    let vargs = send_args.into_iter().map(SendValue::into_value).collect();
                    wvm.invoke_function(fn_idx, vargs, Vec::new())?;
                    wvm.execute_loop()?;
                    wvm.stack.pop().unwrap_or(Value::Null).to_send()
                }
                BranchTarget::Ev(ev_idx) => { wvm.invoke_event(ev_idx)?; Ok(SendValue::Null) }
            }
        });
        Ok(Value::Task(Rc::new(RefCell::new(Some(handle)))))
    }

    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>) -> Result<Value, SpadeError> {
        match kind {
            BuiltinKind::Write => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                self.host.write_line(&text);
                let out_val = if args.len() == 1 { args.into_iter().next().unwrap() } else { Value::Str(Rc::new(text)) };
                if let Some(frame) = self.frames.last_mut() && let Some(scope) = frame.scopes.last_mut() { scope.last_write = Some(out_val.clone()); }
                Ok(out_val)
            }
            BuiltinKind::Input => Ok(Value::Str(Rc::new(self.host.read_line(&args.first().map(|v| v.to_spade_string()).unwrap_or_default())?))),
            BuiltinKind::Pause => { self.host.pause(); Ok(Value::Null) }
            BuiltinKind::Seconds => Ok(Value::Float(args.first().map(as_float).transpose()?.unwrap_or(0.0))),
            BuiltinKind::Wait => {
                let secs = args.first().map(as_float).transpose()?.unwrap_or(0.0);
                if secs > 0.0 { thread::sleep(Duration::from_secs_f64(secs)); }
                Ok(Value::Null)
            }
            BuiltinKind::Len => {
                let target = receiver.or_else(|| args.into_iter().next()).unwrap_or(Value::Null);
                let len = match target {
                    Value::Str(s) => s.chars().count() as i64, Value::List(l) => l.borrow().len() as i64,
                    Value::Dic(d) => d.borrow().len() as i64, Value::Raw(r) => r.len() as i64,
                    other => return Err(SpadeError::runtime(format!("len[] not supported for {}", other.type_name()))),
                };
                Ok(Value::Int(len))
            }
            BuiltinKind::TypeOf => Ok(Value::Str(Rc::new(args.first().cloned().unwrap_or(Value::Null).type_name().to_string()))),
            BuiltinKind::Gc => Ok(Value::Int(self.collect_gc() as i64)),
            BuiltinKind::Branch => {
                let mut it = args.into_iter();
                let callee = it.next().ok_or_else(|| SpadeError::runtime("branch[] requires a function or event argument"))?;
                self.spawn_branch_task(callee, it.collect())
            }
            BuiltinKind::BranchEvent => {
                let target = args.into_iter().next().ok_or_else(|| SpadeError::runtime("branch_event[] requires an event"))?;
                let ev_val = match target { Value::Str(name) => self.resolve_var(&name)?, other => other };
                self.spawn_branch_task(ev_val, Vec::new())
            }
            BuiltinKind::Join => {
                let Some(Value::Task(handle_rc)) = args.into_iter().next() else {
                    return Err(SpadeError::runtime("join[] expects a branch task handle"));
                };
                let Some(handle) = handle_rc.borrow_mut().take() else {
                    return Err(SpadeError::runtime("Task has already been joined"));
                };
                let res = handle.join().map_err(|_| SpadeError::runtime("Worker branch thread panicked"))??;
                Ok(res.into_value())
            }
            BuiltinKind::Cores => Ok(Value::Int(thread::available_parallelism().map(|n| n.get() as i64).unwrap_or(1))),
            BuiltinKind::ListAdd => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                for item in args { list.borrow_mut().push(item); }
                Ok(Value::List(list))
            }
            BuiltinKind::ListPop => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                Ok(list.borrow_mut().pop().unwrap_or(Value::Null))
            }
            BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                let mut l = list.borrow_mut();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime("List remove out of bounds")); }
                Ok(l.remove(idx as usize))
            }
            BuiltinKind::ListClear => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().clear(); Ok(Value::Null)
            }
            BuiltinKind::ListSort => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().sort_by(cmp_values_for_sort);
                Ok(Value::List(list))
            }
            BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(dic.borrow().iter().map(|(k, _)| Value::Str(Rc::new(k.clone()))).collect()))))
            }
            BuiltinKind::DicHas => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let key = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(dic.borrow().iter().any(|(k, _)| k == &key)))
            }
            BuiltinKind::MathSqrt => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sqrt())),
            BuiltinKind::MathAbs => match args.first().unwrap_or(&Value::Int(0)) {
                Value::Int(i) => Ok(Value::Int(i.checked_abs().ok_or_else(|| SpadeError::runtime("Integer overflow in abs"))?)),
                Value::Float(f) => Ok(Value::Float(f.abs())),
                o => Err(SpadeError::runtime(format!("abs expects number, got {}", o.type_name()))),
            },
            BuiltinKind::MathPow => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.powf(as_float(args.get(1).unwrap_or(&Value::Int(1)))?))),
            BuiltinKind::MathFloor => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.floor() as i64)),
            BuiltinKind::MathCeil => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.ceil() as i64)),
            BuiltinKind::MathSin => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sin())),
            BuiltinKind::MathCos => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.cos())),
            BuiltinKind::StrUpper => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase()))),
            BuiltinKind::StrLower => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase()))),
            BuiltinKind::StrTrim => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string()))),
            BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());
                Ok(Value::List(Rc::new(RefCell::new(s.split(&sep).map(|p| Value::Str(Rc::new(p.to_string()))).collect()))))
            }
        }
    }

    fn exec_file_op(&mut self, keys: &[String], vals: Vec<Value>) -> Result<Value, SpadeError> {
        let (mut mode, mut path, mut raw, mut content) = (String::from("r"), None, false, None);
        for (k, v) in keys.iter().zip(vals.into_iter()) {
            match k.as_str() {
                "m" | "mode" => mode = v.to_spade_string(),
                "p" | "path" => path = Some(v.to_spade_string()),
                "raw" => raw = v.is_truthy(),
                "w" | "write" | "content" => content = Some(v),
                other => return Err(SpadeError::runtime(format!("Unknown file[...] option '{other}'"))),
            }
        }
        let path = path.ok_or_else(|| SpadeError::runtime("file[...] requires 'path' or 'p'"))?;
        match mode.as_str() {
            "r" | "read" => if raw {
                Ok(Value::Raw(Rc::new(fs::read(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?)))
            } else {
                Ok(Value::Str(Rc::new(fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?)))
            },
            "w" | "write" => {
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => fs::write(&path, &**b).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                        other => fs::write(&path, other.to_spade_string()).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                    }
                } else {
                    OpenOptions::new().write(true).create(true).truncate(true).open(&path)
                        .map_err(|e| SpadeError::runtime(format!("Failed to create '{path}': {e}")))?;
                }
                Ok(Value::Bool(true))
            }
            "a" | "append" => {
                let mut f = OpenOptions::new().create(true).append(true).open(&path)
                    .map_err(|e| SpadeError::runtime(format!("Failed to open '{path}': {e}")))?;
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => f.write_all(&b).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                        other => f.write_all(other.to_spade_string().as_bytes()).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                    }
                }
                Ok(Value::Bool(true))
            }
            other => Err(SpadeError::runtime(format!("Unsupported file mode '{other}'"))),
        }
    }

    fn exec_import(&mut self, module_name: &str) -> Result<(), SpadeError> {
        if let Some(exports) = stdlib_module_exports(module_name) {
            let mut members = HashMap::new();
            for (fn_name, kind) in exports {
                members.insert(fn_name.to_string(), Value::Builtin(kind.clone()));
                self.public_vars.insert(fn_name.to_string(), VarSlot { value: Value::Builtin(kind), locked: false, visibility: Visibility::Public, forced_type: None });
            }
            for (cname, cval) in stdlib_math_constants(module_name) {
                members.insert(cname.to_string(), Value::Float(cval));
                self.public_vars.insert(cname.to_string(), VarSlot { value: Value::Float(cval), locked: true, visibility: Visibility::Public, forced_type: Some(ValueType::Float) });
            }
            if let Some(short) = module_name.split('.').next_back() {
                self.labels.insert(short.to_string(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members, callable_func: None }))));
            }
            return Ok(());
        }
        let mut candidates = Vec::new();
        if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
        }
        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);
        if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {
            let lib_dir = exe_dir.join("libraries");
            let p = lib_dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
            let dotted = lib_dir.join(module_name.replace(".", "/"));
            candidates.push(dotted.with_extension("ss"));
            candidates.push(dotted);
        }
        let Some(path) = candidates.into_iter().find(|p| p.is_file()) else {
            return Err(SpadeError::runtime(format!("Module '{module_name}' not found")));
        };
        let canon = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
        if self.active_imports.contains(&canon) {
            return Err(SpadeError::runtime(format!("Cyclic 'get' import detected for '{}'", path.display())));
        }
        let mut next_imports = self.active_imports.clone();
        next_imports.insert(canon);

        let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
        let program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        let imported_mod = Compiler::new().compile(&program)?;
        let mut sub_vm = Vm::from_shared(Arc::new(imported_mod), self.host, path.parent().map(|p| p.to_path_buf()), next_imports);
        sub_vm.run()?;

        let fn_off = self.module.functions.len();
        let cls_off = self.module.classes.len();
        let set_off = self.module.sets.len();
        let ev_off = self.module.events.len();

        let mut im = (*sub_vm.module).clone();
        rebase_module(&mut im, fn_off, cls_off, set_off, ev_off);
        let target_mod = Arc::make_mut(&mut self.module);
        target_mod.functions.extend(im.functions);
        target_mod.classes.extend(im.classes);
        target_mod.sets.extend(im.sets);
        target_mod.events.extend(im.events);

        for (k, mut slot) in sub_vm.global_vars {
            rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
            self.global_vars.insert(k, slot);
        }
        Ok(())
    }

    fn binary_add_vals(&mut self, a: Value, b: Value) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x + y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 + y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x + y as f64),
            (Value::Str(x), o) => Value::Str(Rc::new(format!("{x}{}", o.to_spade_string()))),
            (o, Value::Str(y)) => Value::Str(Rc::new(format!("{}{y}", o.to_spade_string()))),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot add {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_num_vals(&mut self, a: Value, b: Value, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(float_op(x, y)),
            (Value::Int(x), Value::Float(y)) => Value::Float(float_op(x as f64, y)),
            (Value::Float(x), Value::Int(y)) => Value::Float(float_op(x, y as f64)),
            (x, y) => return Err(SpadeError::runtime(format!("Numeric op invalid on {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_cmp_vals(&mut self, a: Value, b: Value, int_cmp: fn(i64, i64) -> bool, float_cmp: fn(f64, f64) -> bool) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => int_cmp(x, y), (Value::Float(x), Value::Float(y)) => float_cmp(x, y),
            (Value::Int(x), Value::Float(y)) => float_cmp(x as f64, y), (Value::Float(x), Value::Int(y)) => float_cmp(x, y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(Value::Bool(res)); Ok(())
    }

    fn binary_div(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Division by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_div(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '/'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x / y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 / y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x / y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot divide {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_mod(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Modulo by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_rem(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '%'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x % y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 % y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x % y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot modulo {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }
}

fn cmp_values_for_sort(a: &Value, b: &Value) -> Ordering {
    match (a, b) {
        (Value::Int(x), Value::Int(y)) => x.cmp(y),
        (Value::Float(x), Value::Float(y)) => x.partial_cmp(y).unwrap_or(Ordering::Equal),
        (Value::Int(x), Value::Float(y)) => (*x as f64).partial_cmp(y).unwrap_or(Ordering::Equal),
        (Value::Float(x), Value::Int(y)) => x.partial_cmp(&(*y as f64)).unwrap_or(Ordering::Equal),
        (Value::Str(x), Value::Str(y)) => x.cmp(y),
        _ => a.to_spade_string().cmp(&b.to_spade_string()),
    }
}

fn rebase_chunk(chunk: &mut Chunk, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    for c in &mut chunk.constants {
        match c {
            Constant::FuncRef(i) => *i += fn_off, Constant::ClassRef(i) => *i += cls_off,
            Constant::SetRef(i) => *i += set_off, Constant::EventRef(i) => *i += ev_off,
            _ => {}
        }
    }
}

fn rebase_module(m: &mut CompiledModule, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    rebase_chunk(Arc::make_mut(&mut m.top_level), fn_off, cls_off, set_off, ev_off);
    for f in &mut m.functions { rebase_chunk(Arc::make_mut(&mut f.chunk), fn_off, cls_off, set_off, ev_off); }
    for c in &mut m.classes { for (_, idx) in &mut c.methods { *idx += fn_off; } }
    for s in &mut m.sets {
        for ce in &mut s.case_exprs { rebase_chunk(Arc::make_mut(ce), fn_off, cls_off, set_off, ev_off); }
        for cb in &mut s.case_bodies { rebase_chunk(Arc::make_mut(cb), fn_off, cls_off, set_off, ev_off); }
    }
    for e in &mut m.events { rebase_chunk(Arc::make_mut(&mut e.chunk), fn_off, cls_off, set_off, ev_off); }
}

fn rebase_value(val: &mut Value, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    match val {
        Value::Function(i) => *i += fn_off, Value::Class(i) => *i += cls_off,
        Value::Set(i) => *i += set_off, Value::Event(i) => *i += ev_off,
        Value::Object(inst) => {
            let mut b = inst.borrow_mut(); b.class_idx += cls_off;
            for v in b.fields.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::List(l) => for v in l.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Dic(d) => for (_, v) in d.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Namespace(ns) => {
            let mut n = ns.borrow_mut();
            if let Some(i) = &mut n.callable_func { *i += fn_off; }
            for v in n.members.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::BoundMethod(bm) => {
            if let Some(inner) = Rc::get_mut(bm) {
                rebase_value(&mut inner.0, fn_off, cls_off, set_off, ev_off);
                if let MethodTarget::UserFunc(i) = &mut inner.1 { *i += fn_off; }
            }
        }
        _ => {}
    }
}

fn assign_slot(name: &str, slot: &mut VarSlot, value: Value) -> Result<(), SpadeError> {
    if slot.locked { return Err(SpadeError::runtime(format!("Cannot modify locked variable '{name}'"))); }
    if let Some(ft) = slot.forced_type && !value.matches_type(ft) {
        return Err(SpadeError::runtime(format!("Type mismatch assigning '{name}': expected {ft:?}, got {}", value.type_name())));
    }
    slot.value = value; Ok(())
}

fn as_int(val: &Value) -> Result<i64, SpadeError> {
    match val { Value::Int(i) => Ok(*i), Value::Float(f) => Ok(*f as i64), Value::Bool(b) => Ok(i64::from(*b)), o => Err(SpadeError::runtime(format!("Expected int, got {}", o.type_name()))) }
}
fn as_float(val: &Value) -> Result<f64, SpadeError> {
    match val { Value::Float(f) => Ok(*f), Value::Int(i) => Ok(*i as f64), o => Err(SpadeError::runtime(format!("Expected float/int, got {}", o.type_name()))) }
}

fn cast_value(val: Value, target: ValueType) -> Result<Value, SpadeError> {
    Ok(match target {
        ValueType::Str => Value::Str(Rc::new(val.to_spade_string())),
        ValueType::Int => match val {
            Value::Int(i) => Value::Int(i), Value::Float(f) => Value::Int(f as i64), Value::Bool(b) => Value::Int(i64::from(b)),
            Value::Str(s) => Value::Int(s.trim().parse::<i64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to int")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to int", o.type_name()))),
        },
        ValueType::Float => match val {
            Value::Float(f) => Value::Float(f), Value::Int(i) => Value::Float(i as f64),
            Value::Str(s) => Value::Float(s.trim().parse::<f64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to float")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to float", o.type_name()))),
        },
        ValueType::Bool => Value::Bool(val.is_truthy()),
        ValueType::Raw => match val { Value::Raw(r) => Value::Raw(r), Value::Str(s) => Value::Raw(Rc::new(s.as_bytes().to_vec())), o => return Err(SpadeError::runtime(format!("Cannot cast {} to raw", o.type_name()))) },
        ValueType::Null => Value::Null,
        ValueType::List => match val {
            Value::List(l) => Value::List(l),
            Value::Str(s) => Value::List(Rc::new(RefCell::new(s.chars().map(|c| Value::Str(Rc::new(c.to_string()))).collect()))),
            o => Value::List(Rc::new(RefCell::new(vec![o]))),
        },
        ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!("Cannot cast {} to dic", o.type_name()))) },
    })
}
