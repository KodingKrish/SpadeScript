// ============================================================================
// Core Rules of SpadeScript (see src/lib.rs):
//   1. Simple when you want it, complex when you want it (Never Need)
//   2. Set and forget
//   3. Simplicity, understanding, and flexibility matter more
//   4. Fits everywhere, light, yet EXTREMELY fast
//   5. More forgiving than HTML
// ============================================================================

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
use std::io::{self, BufRead, BufReader, IsTerminal, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::rc::{Rc, Weak};
use std::sync::atomic::{AtomicBool, Ordering as AtomOrd};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;
#[cfg(not(target_arch = "wasm32"))]
use std::time::Instant;

#[derive(Clone, Copy)]
struct TimerStamp(
    #[cfg(not(target_arch = "wasm32"))] Instant,
    #[cfg(target_arch = "wasm32")] f64,
);
impl TimerStamp {
    fn now() -> Self {
        #[cfg(not(target_arch = "wasm32"))]
        { Self(Instant::now()) }
        #[cfg(target_arch = "wasm32")]
        { Self(crate::wasm_bridge::host_now_ms() / 1000.0) }
    }
    fn elapsed_secs(self) -> f64 {
        #[cfg(not(target_arch = "wasm32"))]
        { self.0.elapsed().as_secs_f64() }
        #[cfg(target_arch = "wasm32")]
        { ((crate::wasm_bridge::host_now_ms() / 1000.0) - self.0).max(0.0) }
    }
}

const MAX_CALL_DEPTH: usize = 256;

#[derive(Debug, Clone)]
pub enum ListData {
    Ints(Vec<i64>),
    Mixed(Vec<Value>),
}

impl ListData {
    pub fn from_values(items: Vec<Value>) -> Self {
        if items.iter().all(|v| matches!(v, Value::Int(_))) {
            let mut ints = Vec::with_capacity(items.len());
            for v in items {
                if let Value::Int(x) = v { ints.push(x); }
            }
            ListData::Ints(ints)
        } else {
            ListData::Mixed(items)
        }
    }

    #[inline]
    pub fn len(&self) -> usize {
        match self { ListData::Ints(v) => v.len(), ListData::Mixed(v) => v.len() }
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    pub fn resolve_idx(len: usize, idx: i64) -> Result<usize, SpadeError> {
        let r = if idx < 0 { (len as i64) + idx } else { idx };
        if r < 0 || (r as usize) >= len {
            return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
        }
        Ok(r as usize)
    }

    #[inline]
    pub fn get_checked(&self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => Ok(Value::Int(v[Self::resolve_idx(v.len(), idx)?])),
            ListData::Mixed(v) => Ok(v[Self::resolve_idx(v.len(), idx)?].clone()),
        }
    }

    #[inline]
    pub fn set_checked(&mut self, idx: i64, val: Value) -> Result<(), SpadeError> {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => {
                let u = Self::resolve_idx(v.len(), idx)?;
                v[u] = x;
                Ok(())
            }
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                this.set_checked(idx, non_int)
            }
            (ListData::Mixed(v), val) => {
                let u = Self::resolve_idx(v.len(), idx)?;
                v[u] = val;
                Ok(())
            }
        }
    }

    #[inline]
    pub fn push(&mut self, val: Value) {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => v.push(x),
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                if let ListData::Mixed(v) = this { v.push(non_int); }
            }
            (ListData::Mixed(v), val) => v.push(val),
        }
    }

    pub fn pop(&mut self) -> Option<Value> {
        match self {
            ListData::Ints(v) => v.pop().map(Value::Int),
            ListData::Mixed(v) => v.pop(),
        }
    }

    pub fn remove_checked(&mut self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime("List remove out of bounds"));
                }
                Ok(Value::Int(v.remove(idx as usize)))
            }
            ListData::Mixed(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime("List remove out of bounds"));
                }
                Ok(v.remove(idx as usize))
            }
        }
    }

    pub fn clear(&mut self) {
        match self {
            ListData::Ints(v) => v.clear(),
            ListData::Mixed(v) => v.clear(),
        }
    }

    pub fn sort(&mut self) {
        match self {
            ListData::Ints(v) => v.sort_unstable(),
            ListData::Mixed(v) => v.sort_by(cmp_values_for_sort),
        }
    }

    pub fn find_pos_eq(&self, val: &Value) -> Option<usize> {
        match self {
            ListData::Ints(v) => v.iter().position(|&x| Value::Int(x).spade_eq(val)),
            ListData::Mixed(v) => v.iter().position(|x| x.spade_eq(val)),
        }
    }

    pub fn slice_cloned(&self, skip_n: usize, take_n: usize) -> Vec<Value> {
        match self {
            ListData::Ints(v) => v.iter().skip(skip_n).take(take_n).map(|&x| Value::Int(x)).collect(),
            ListData::Mixed(v) => v.iter().skip(skip_n).take(take_n).cloned().collect(),
        }
    }

    pub fn to_vec_cloned(&self) -> Vec<Value> {
        match self {
            ListData::Ints(v) => v.iter().map(|&x| Value::Int(x)).collect(),
            ListData::Mixed(v) => v.clone(),
        }
    }

    #[inline]
    pub fn get_raw(&self, idx: usize) -> Value {
        match self {
            ListData::Ints(v) => Value::Int(v[idx]),
            ListData::Mixed(v) => v[idx].clone(),
        }
    }

    pub fn insert_at(&mut self, idx: usize, val: Value) {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => v.insert(idx, x),
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                if let ListData::Mixed(v) = this { v.insert(idx, non_int); }
            }
            (ListData::Mixed(v), val) => v.insert(idx, val),
        }
    }

    pub fn remove_raw(&mut self, idx: usize) -> Value {
        match self {
            ListData::Ints(v) => Value::Int(v.remove(idx)),
            ListData::Mixed(v) => v.remove(idx),
        }
    }

    pub fn remove_eq(&mut self, val: &Value) -> Option<Value> {
        if let Some(pos) = self.find_pos_eq(val) {
            Some(self.remove_raw(pos))
        } else {
            None
        }
    }

    pub fn as_mixed_mut(&mut self) -> &mut Vec<Value> {
        self.promote_to_mixed();
        match self {
            ListData::Mixed(v) => v,
            ListData::Ints(_) => unreachable!(),
        }
    }

    fn promote_to_mixed(&mut self) {
        if let ListData::Ints(ints) = self {
            let mixed: Vec<Value> = ints.iter().map(|&x| Value::Int(x)).collect();
            *self = ListData::Mixed(mixed);
        }
    }
}

pub enum HostRef<'a, H: HostIo> {
    Borrowed(&'a mut H),
    Owned(H),
}

impl<'a, H: HostIo> HostRef<'a, H> {
    #[inline]
    pub fn get(&self) -> &H {
        match self { HostRef::Borrowed(h) => h, HostRef::Owned(h) => h }
    }
    #[inline]
    pub fn get_mut(&mut self) -> &mut H {
        match self { HostRef::Borrowed(h) => h, HostRef::Owned(h) => h }
    }
}


struct ShellEntry {
    child: Child,
    stdin: Option<ChildStdin>,
    output: Arc<Mutex<String>>,
}

struct ApiServerState {
    passkey: String,
    vars: HashMap<String, String>,
    stop_flag: Arc<AtomicBool>,
    bound_port: u16,
}

#[derive(Default)]
struct GcHeap {
    lists: Vec<Weak<RefCell<ListData>>>,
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
        let rc = Rc::new(RefCell::new(ListData::from_values(items)));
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
            if marked.insert(ptr)
                && let ListData::Mixed(items) = &*l.borrow()
            {
                for item in items.iter() { mark_value(item, marked); }
            }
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
            if marked.insert(ptr) {
                let b = ns.borrow();
                for v in b.members.values() { mark_value(v, marked); }
                if let Some((rv, _)) = &b.callable_method { mark_value(rv, marked); }
            }
        }
        Value::BoundMethod(bm) => mark_value(&bm.0, marked),
        _ => {}
    }
}

#[derive(Debug, Clone)]
pub struct ObjectInstance { pub class_idx: usize, pub fields: HashMap<String, Value> }
#[derive(Debug, Clone)]
pub struct NamespaceData {
    pub members: HashMap<String, Value>,
    pub callable_func: Option<usize>,
    pub callable_method: Option<(Box<Value>, BuiltinKind)>,
}
impl NamespaceData {
    fn plain(members: HashMap<String, Value>, callable_func: Option<usize>) -> Self {
        Self { members, callable_func, callable_method: None }
    }
}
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
            SendValue::List(v) => Value::List(Rc::new(RefCell::new(ListData::from_values(v.into_iter().map(SendValue::into_value).collect())))),
            SendValue::Dic(d) => Value::Dic(Rc::new(RefCell::new(d.into_iter().map(|(k, v)| (k, v.into_value())).collect()))),
            SendValue::Function(i) => Value::Function(i), SendValue::Class(i) => Value::Class(i),
            SendValue::Set(i) => Value::Set(i), SendValue::Event(i) => Value::Event(i),
            SendValue::Builtin(b) => Value::Builtin(b),
        }
    }
}

pub type TaskHandle = Rc<RefCell<Option<JoinHandle<Result<SendValue, SpadeError>>>>>;

#[derive(Debug, Clone)]
pub enum Value {
    Int(i64), Float(f64), Str(Rc<String>), Bool(bool), Null, Raw(Rc<Vec<u8>>),
    List(Rc<RefCell<ListData>>), Dic(Rc<RefCell<Vec<(String, Value)>>>),
    Object(Rc<RefCell<ObjectInstance>>), Namespace(Rc<RefCell<NamespaceData>>),
    Function(usize), Class(usize), Set(usize), Event(usize), Builtin(BuiltinKind),
    BoundMethod(Rc<(Value, MethodTarget)>), Task(TaskHandle), Range(i64, i64),
    NativeCallable(Rc<String>), NativeNamespace(Rc<String>),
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
            Value::Task(_) => "task", Value::Range(_, _) => "range", Value::NativeCallable(_) => "native_fn", Value::NativeNamespace(_) => "native_ns",
        }
    }
    pub fn matches_type(&self, ty: &ValueType) -> bool {
        match (self, ty) {
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool) => true,
            (Value::Null, ValueType::Custom(_)) => true,
            (val, ValueType::Custom(custom_name)) => {
                if custom_name == "Vector2" {
                    matches!(val, Value::List(l) if l.borrow().len() == 2)
                } else if custom_name == "Vector3" {
                    matches!(val, Value::List(l) if l.borrow().len() == 3)
                } else if custom_name == "Callable" {
                    matches!(val, Value::Function(_) | Value::Builtin(_) | Value::BoundMethod(_) | Value::NativeCallable(_))
                } else if let Value::Namespace(ns) = val {
                    let b = ns.borrow();
                    if let Some(Value::Str(t)) = b.members.get("__type").or_else(|| b.members.get("__class")) {
                        t.as_str() == custom_name.as_str()
                    } else {
                        true
                    }
                } else {
                    true
                }
            }
            _ => false,
        }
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
                let p: Vec<String> = match &*items.borrow() {
                    ListData::Ints(v) => v.iter().map(|x| x.to_string()).collect(),
                    ListData::Mixed(v) => v.iter().map(|val| match val { Value::Str(s) => format!("{:?}", s.as_str()), o => o.to_spade_string_vis(vis) }).collect(),
                };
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
            Value::Range(a, b) => format!("<from {a} to {b}>"),
            Value::NativeCallable(n) => format!("<native {n}>"),
            Value::NativeNamespace(n) => format!("<ns {n}>"),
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
            (Value::Range(a1, a2), Value::Range(b1, b2)) => a1 == b1 && a2 == b2,
            (Value::List(a), Value::List(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let eq = match (&*a.borrow(), &*b.borrow()) {
                    (ListData::Ints(x), ListData::Ints(y)) => x == y,
                    (ListData::Mixed(x), ListData::Mixed(y)) => x.len() == y.len() && x.iter().zip(y.iter()).all(|(l, r)| l.spade_eq_vis(r, vis)),
                    (x, y) => x.len() == y.len() && (0..x.len()).all(|i| match (x.get_checked(i as i64), y.get_checked(i as i64)) {
                        (Ok(lx), Ok(ly)) => lx.spade_eq_vis(&ly, vis),
                        _ => false,
                    }),
                };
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
                let out = match &*l.borrow() {
                    ListData::Ints(v) => v.iter().map(|&x| SendValue::Int(x)).collect(),
                    ListData::Mixed(v) => v.iter().map(|x| x.to_send_vis(vis)).collect::<Result<Vec<_>, _>>()?,
                };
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
    fn has_native(&self) -> bool { false }
    fn call_native(&mut self, _name: &str, _args: &[Value]) -> Option<Result<Value, SpadeError>> { None }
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
    fn remove(&mut self, name: &str) -> Option<VarSlot> {
        if let Some(pos) = self.vars.iter().rposition(|(k, _)| k == name) { Some(self.vars.remove(pos).1) } else { None }
    }
}

#[derive(Debug, Clone)] enum LabelEntry { Alias(String), Namespace(Rc<RefCell<NamespaceData>>) }
const NUM_PROF_BUCKETS: usize = 22;
const PROF_SAMPLE_MASK: u64 = 31;
const PROF_SAMPLE_MULT: u64 = 32;

const PROF_BUCKET_NAMES: [&str; NUM_PROF_BUCKETS] = [
    "LoadConst/Push",
    "LoadVar",
    "StoreVar",
    "LoadLocal",
    "StoreLocal/Decl",
    "IncLocal",
    "GetLocalList",
    "GetLocalListOff",
    "SetLocalListOff",
    "SetIndex",
    "Add/Sub/Mul",
    "Div/Mod",
    "Cmp (Eq/Lt/..)",
    "Bool (And/Or/Not/Neg)",
    "Jump/JumpIfFalse",
    "CmpJumpF (fused)",
    "Call1 (idx/fn)",
    "Call0/2/N",
    "Return/Halt",
    "Cold/Other",
    "BinLI/LL (fused)",
    "Pop",
];

#[inline]
fn fast_op_bucket(fop: FastOp) -> (usize, bool) {
    match fop {
        FastOp::PushInt(_) | FastOp::PushFloat(_) | FastOp::PushBool(_) | FastOp::PushNull => (0, false),
        FastOp::LoadVar(_) => (1, false),
        FastOp::LoadLocal(_) => (3, false),
        FastOp::StoreLocal(_) => (4, false),
        FastOp::IncLocal { .. } => (5, false),
        FastOp::GetLocalList { .. } => (6, true),
        FastOp::GetLocalListOff { .. } => (7, true),
        FastOp::SetLocalListOff { .. } => (8, true),
        FastOp::SetIndex => (9, true),
        FastOp::BinOp(FastBinOp::Add | FastBinOp::Sub | FastBinOp::Mul) => (10, false),
        FastOp::BinOp(FastBinOp::Div | FastBinOp::Mod) => (11, false),
        FastOp::BinOp(_) => (12, false),
        FastOp::And | FastOp::Or | FastOp::Not | FastOp::Neg => (13, false),
        FastOp::BinLI { .. } | FastOp::BinLL { .. } | FastOp::BinLIStore { .. } | FastOp::BinLLStore { .. } => (20, false),
        FastOp::CmpLIJumpF { .. } | FastOp::CmpLLJumpF { .. } => (15, false),
        FastOp::Jump(_) | FastOp::JumpIfFalse(_) => (14, false),
        FastOp::Call1 => (16, false),
        FastOp::Pop => (21, false),
        FastOp::Orig(_) => (19, false),
    }
}

fn profile_classify(op: &OpCode) -> (usize, bool, Option<&str>) {
    match op {
        OpCode::LoadConst(_) => (0, false, None),
        OpCode::LoadVar(n) => (1, false, Some(n.as_str())),
        OpCode::StoreVar(n) => (2, false, Some(n.as_str())),
        OpCode::LoadLocal(_) => (3, false, None),
        OpCode::DeclareLocal { .. } | OpCode::StoreLocal(_) | OpCode::LockLocal(_) => (4, false, None),
        OpCode::IncLocal(_, _) => (5, false, None),
        OpCode::GetLocalList(_, _) => (6, false, None),
        OpCode::GetLocalListOffset(_, _, _) => (7, false, None),
        OpCode::SetLocalListOffset(_, _, _) => (8, false, None),
        OpCode::SetIndex => (9, false, None),
        OpCode::Add | OpCode::Sub | OpCode::Mul => (10, false, None),
        OpCode::Div | OpCode::Mod => (11, false, None),
        OpCode::Eq | OpCode::Neq | OpCode::Lt | OpCode::Gt | OpCode::Lte | OpCode::Gte => (12, false, None),
        OpCode::And | OpCode::Or | OpCode::Not | OpCode::Neg => (13, false, None),
        OpCode::Jump(_) | OpCode::JumpIfFalse(_) => (14, false, None),
        OpCode::CmpLocalJumpFalse { .. } => (15, false, None),
        OpCode::Call1 => (16, false, None),
        OpCode::Call0 | OpCode::Call2 | OpCode::Call { .. } => (17, false, None),
        OpCode::Return(_) | OpCode::Halt => (18, false, None),
        OpCode::Pop => (21, false, None),
        _ => (19, true, None),
    }
}

fn prof_json_esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c => o.push(c),
        }
    }
    o
}

struct ProfileSection {
    name: String,
    wall_ns: u64,
    fast_ops: u64,
    orig_ops: u64,
    unlowered_ops: u64,
    cold_ops: u64,
    fn_calls: u64,
    builtin_calls: u64,
    builtin_ns: u64,
    var_cache_hits: u64,
    var_cache_misses: u64,
    list_ops: u64,
    gc_runs: u64,
    gc_ns: u64,
    top_fn: String,
    top_fn_ns: u64,
    top_op: String,
    top_op_cnt: u64,
    top_var: String,
    top_var_hits: u64,
}

struct VmProfile {
    enabled: bool,
    load_ns: u64,
    clock_overhead_ns: u64,
    #[cfg(not(target_arch = "wasm32"))]
    run_start: Option<Instant>,
    #[cfg(not(target_arch = "wasm32"))]
    last_section_t: Option<Instant>,
    #[cfg(not(target_arch = "wasm32"))]
    active_slice_t0: Option<Instant>,
    #[cfg_attr(target_arch = "wasm32", allow(dead_code))]
    active_slice_fid: usize,
    total_wall_ns: u64,
    total_ops: u64,
    fast_ops: u64,
    orig_ops: u64,
    unlowered_ops: u64,
    cold_ops: u64,
    sample_ns: u64,
    op_counts: [u64; NUM_PROF_BUCKETS],
    op_ns: [u64; NUM_PROF_BUCKETS],
    line_stats: HashMap<usize, (u64, u64)>,
    var_counts: HashMap<String, u64>,
    var_cache_hits: u64,
    var_cache_misses: u64,
    total_fn_calls: u64,
    fn_calls: Vec<u64>,
    fn_self_ns: Vec<u64>,
    fn_ops: Vec<u64>,
    slice_sub_ns: u64,
    builtin_calls: u64,
    builtin_ns: u64,
    builtin_stats: HashMap<String, (u64, u64)>,
    gc_runs: u64,
    gc_freed: u64,
    gc_ns: u64,
    list_ops: u64,
    // Snapshot baselines for per-SS_METRIC deltas
    snap_fast_ops: u64,
    snap_orig_ops: u64,
    snap_unlowered_ops: u64,
    snap_cold_ops: u64,
    snap_fn_calls: u64,
    snap_builtin_calls: u64,
    snap_builtin_ns: u64,
    snap_var_hits: u64,
    snap_var_misses: u64,
    snap_list_ops: u64,
    snap_gc_runs: u64,
    snap_gc_ns: u64,
    snap_op_counts: [u64; NUM_PROF_BUCKETS],
    snap_fn_self_ns: Vec<u64>,
    snap_var_counts: HashMap<String, u64>,
    sections: Vec<ProfileSection>,
}

impl VmProfile {
    fn new(enabled: bool) -> Self {
        #[cfg(not(target_arch = "wasm32"))]
        let clock_overhead_ns = if enabled {
            let mut best = u64::MAX;
            for _ in 0..64 {
                let t0 = Instant::now();
                let dt = t0.elapsed().as_nanos() as u64;
                if dt < best { best = dt; }
            }
            best
        } else {
            0
        };
        #[cfg(target_arch = "wasm32")]
        let clock_overhead_ns = 0u64;

        Self {
            enabled,
            load_ns: 0,
            clock_overhead_ns,
            #[cfg(not(target_arch = "wasm32"))]
            run_start: None,
            #[cfg(not(target_arch = "wasm32"))]
            last_section_t: None,
            #[cfg(not(target_arch = "wasm32"))]
            active_slice_t0: None,
            active_slice_fid: 0,
            total_wall_ns: 0,
            total_ops: 0,
            fast_ops: 0,
            orig_ops: 0,
            unlowered_ops: 0,
            cold_ops: 0,
            sample_ns: 0,
            op_counts: [0; NUM_PROF_BUCKETS],
            op_ns: [0; NUM_PROF_BUCKETS],
            line_stats: HashMap::new(),
            var_counts: HashMap::new(),
            var_cache_hits: 0,
            var_cache_misses: 0,
            total_fn_calls: 0,
            fn_calls: Vec::new(),
            fn_self_ns: Vec::new(),
            fn_ops: Vec::new(),
            slice_sub_ns: 0,
            builtin_calls: 0,
            builtin_ns: 0,
            builtin_stats: HashMap::new(),
            gc_runs: 0,
            gc_freed: 0,
            gc_ns: 0,
            list_ops: 0,
            snap_fast_ops: 0,
            snap_orig_ops: 0,
            snap_unlowered_ops: 0,
            snap_cold_ops: 0,
            snap_fn_calls: 0,
            snap_builtin_calls: 0,
            snap_builtin_ns: 0,
            snap_var_hits: 0,
            snap_var_misses: 0,
            snap_list_ops: 0,
            snap_gc_runs: 0,
            snap_gc_ns: 0,
            snap_op_counts: [0; NUM_PROF_BUCKETS],
            snap_fn_self_ns: Vec::new(),
            snap_var_counts: HashMap::new(),
            sections: Vec::new(),
        }
    }

    fn start_run(&mut self) {
        if !self.enabled { return; }
        #[cfg(not(target_arch = "wasm32"))]
        {
            let now = Instant::now();
            self.run_start = Some(now);
            self.last_section_t = Some(now);
        }
    }

    #[inline]
    fn ensure_fn_slot(&mut self, fid: usize) {
        if fid >= self.fn_calls.len() {
            let new_len = fid + 1;
            self.fn_calls.resize(new_len, 0);
            self.fn_self_ns.resize(new_len, 0);
            self.fn_ops.resize(new_len, 0);
        }
    }

    #[inline]
    fn record_fn_call(&mut self, fn_idx: usize) {
        let fid = fn_idx + 1;
        self.ensure_fn_slot(fid);
        self.fn_calls[fid] += 1;
        self.total_fn_calls += 1;
    }

    #[inline]
    #[cfg_attr(target_arch = "wasm32", allow(dead_code))]
    fn add_fn_self_ns(&mut self, fid: usize, dt_ns: u64) {
        self.ensure_fn_slot(fid);
        self.fn_self_ns[fid] += dt_ns;
    }

    #[inline]
    fn record_fast_op(&mut self, fid: usize, bucket: usize, is_list: bool, sampled: bool, line: usize, dt_adj_ns: u64) {
        self.total_ops += 1;
        self.fast_ops += 1;
        self.op_counts[bucket] += 1;
        if is_list { self.list_ops += 1; }
        self.ensure_fn_slot(fid);
        self.fn_ops[fid] += 1;
        if sampled {
            let scaled = dt_adj_ns.saturating_mul(PROF_SAMPLE_MULT);
            self.sample_ns += scaled;
            self.op_ns[bucket] += scaled;
            if line > 0 {
                let e = self.line_stats.entry(line).or_insert((0, 0));
                e.0 += PROF_SAMPLE_MULT;
                e.1 += scaled;
            }
        }
    }

    #[inline]
    fn record_orig_op(&mut self, fid: usize, bucket: usize, is_cold: bool, sampled: bool, line: usize, dt_adj_ns: u64) {
        self.total_ops += 1;
        self.orig_ops += 1;
        if is_cold { self.cold_ops += 1; }
        self.op_counts[bucket] += 1;
        self.ensure_fn_slot(fid);
        self.fn_ops[fid] += 1;
        if sampled {
            let scaled = dt_adj_ns.saturating_mul(PROF_SAMPLE_MULT);
            self.sample_ns += scaled;
            self.op_ns[bucket] += scaled;
            if line > 0 {
                let e = self.line_stats.entry(line).or_insert((0, 0));
                e.0 += PROF_SAMPLE_MULT;
                e.1 += scaled;
            }
        }
    }

    #[inline]
    fn record_unlowered_op(&mut self, fid: usize, bucket: usize, is_cold: bool, sampled: bool, line: usize, dt_adj_ns: u64) {
        self.total_ops += 1;
        self.unlowered_ops += 1;
        if is_cold { self.cold_ops += 1; }
        self.op_counts[bucket] += 1;
        self.ensure_fn_slot(fid);
        self.fn_ops[fid] += 1;
        if sampled {
            let scaled = dt_adj_ns.saturating_mul(PROF_SAMPLE_MULT);
            self.sample_ns += scaled;
            self.op_ns[bucket] += scaled;
            if line > 0 {
                let e = self.line_stats.entry(line).or_insert((0, 0));
                e.0 += PROF_SAMPLE_MULT;
                e.1 += scaled;
            }
        }
    }

    #[inline]
    fn record_var(&mut self, name: &str, cache_hit: bool) {
        if cache_hit { self.var_cache_hits += 1; } else { self.var_cache_misses += 1; }
        if let Some(c) = self.var_counts.get_mut(name) {
            *c += 1;
        } else {
            self.var_counts.insert(name.to_string(), 1);
        }
    }

    #[inline]
    #[cfg_attr(target_arch = "wasm32", allow(dead_code))]
    fn record_builtin(&mut self, name: &str, dt_ns: u64) {
        self.builtin_calls += 1;
        self.builtin_ns += dt_ns;
        self.slice_sub_ns += dt_ns;
        if let Some(e) = self.builtin_stats.get_mut(name) {
            e.0 += 1;
            e.1 += dt_ns;
        } else {
            self.builtin_stats.insert(name.to_string(), (1, dt_ns));
        }
    }

    #[inline]
    #[cfg_attr(target_arch = "wasm32", allow(dead_code))]
    fn record_gc(&mut self, freed: usize, dt_ns: u64) {
        self.gc_runs += 1;
        self.gc_freed += freed as u64;
        self.gc_ns += dt_ns;
        self.slice_sub_ns += dt_ns;
    }

    fn finish_section(&mut self, name: &str, module: &CompiledModule) {
        #[cfg(not(target_arch = "wasm32"))]
        let wall_ns = {
            let now = Instant::now();
            if let Some(st0) = self.active_slice_t0 {
                let sdt = now.duration_since(st0).as_nanos() as u64;
                let self_dt = sdt.saturating_sub(self.slice_sub_ns);
                self.add_fn_self_ns(self.active_slice_fid, self_dt);
                self.active_slice_t0 = Some(now);
                self.slice_sub_ns = 0;
            }
            let dt = self.last_section_t.map(|s| now.duration_since(s).as_nanos() as u64).unwrap_or(0);
            self.last_section_t = Some(now);
            dt
        };
        #[cfg(target_arch = "wasm32")]
        let wall_ns = 0u64;

        if self.snap_fn_self_ns.len() < self.fn_self_ns.len() {
            self.snap_fn_self_ns.resize(self.fn_self_ns.len(), 0);
        }
        let mut top_fn = String::new();
        let mut top_fn_ns = 0u64;
        for i in 0..self.fn_self_ns.len() {
            let d = self.fn_self_ns[i].saturating_sub(self.snap_fn_self_ns[i]);
            if d > top_fn_ns {
                top_fn_ns = d;
                top_fn = if i == 0 {
                    "<top_level>".to_string()
                } else {
                    module.functions.get(i - 1).map(|f| f.name.clone()).unwrap_or_else(|| format!("fn#{i}"))
                };
            }
            self.snap_fn_self_ns[i] = self.fn_self_ns[i];
        }

        let mut top_op = String::new();
        let mut top_op_cnt = 0u64;
        for b in 0..NUM_PROF_BUCKETS {
            let d = self.op_counts[b].saturating_sub(self.snap_op_counts[b]);
            if d > top_op_cnt {
                top_op_cnt = d;
                top_op = PROF_BUCKET_NAMES[b].to_string();
            }
            self.snap_op_counts[b] = self.op_counts[b];
        }

        let mut top_var = String::new();
        let mut top_var_hits = 0u64;
        for (k, &v) in &self.var_counts {
            let prev = self.snap_var_counts.get(k).copied().unwrap_or(0);
            let d = v.saturating_sub(prev);
            if d > top_var_hits {
                top_var_hits = d;
                top_var = k.clone();
            }
        }
        self.snap_var_counts = self.var_counts.clone();

        self.sections.push(ProfileSection {
            name: name.to_string(),
            wall_ns,
            fast_ops: self.fast_ops - self.snap_fast_ops,
            orig_ops: self.orig_ops - self.snap_orig_ops,
            unlowered_ops: self.unlowered_ops - self.snap_unlowered_ops,
            cold_ops: self.cold_ops - self.snap_cold_ops,
            fn_calls: self.total_fn_calls - self.snap_fn_calls,
            builtin_calls: self.builtin_calls - self.snap_builtin_calls,
            builtin_ns: self.builtin_ns - self.snap_builtin_ns,
            var_cache_hits: self.var_cache_hits - self.snap_var_hits,
            var_cache_misses: self.var_cache_misses - self.snap_var_misses,
            list_ops: self.list_ops - self.snap_list_ops,
            gc_runs: self.gc_runs - self.snap_gc_runs,
            gc_ns: self.gc_ns - self.snap_gc_ns,
            top_fn,
            top_fn_ns,
            top_op,
            top_op_cnt,
            top_var,
            top_var_hits,
        });

        self.snap_fast_ops = self.fast_ops;
        self.snap_orig_ops = self.orig_ops;
        self.snap_unlowered_ops = self.unlowered_ops;
        self.snap_cold_ops = self.cold_ops;
        self.snap_fn_calls = self.total_fn_calls;
        self.snap_builtin_calls = self.builtin_calls;
        self.snap_builtin_ns = self.builtin_ns;
        self.snap_var_hits = self.var_cache_hits;
        self.snap_var_misses = self.var_cache_misses;
        self.snap_list_ops = self.list_ops;
        self.snap_gc_runs = self.gc_runs;
        self.snap_gc_ns = self.gc_ns;
    }

    fn emit_report(&mut self, module: &CompiledModule) {
        #[cfg(not(target_arch = "wasm32"))]
        if let Some(s) = self.run_start {
            self.total_wall_ns = s.elapsed().as_nanos() as u64;
        }

        let mut ops: Vec<(usize, u64, u64)> = (0..NUM_PROF_BUCKETS)
            .filter(|&i| self.op_counts[i] > 0)
            .map(|i| (i, self.op_counts[i], self.op_ns[i]))
            .collect();
        ops.sort_by(|a, b| b.1.cmp(&a.1).then(b.2.cmp(&a.2)));

        let mut lines: Vec<(usize, u64, u64)> = self.line_stats.iter().map(|(&l, &(c, ns))| (l, c, ns)).collect();
        lines.sort_by(|a, b| b.2.cmp(&a.2).then(b.1.cmp(&a.1)));

        let mut vars: Vec<(String, u64)> = self.var_counts.iter().map(|(k, &v)| (k.clone(), v)).collect();
        vars.sort_by(|a, b| b.1.cmp(&a.1));

        let mut funcs: Vec<(String, u64, u64, u64)> = Vec::new();
        for i in 0..self.fn_self_ns.len() {
            let calls = self.fn_calls[i];
            let fops = self.fn_ops[i];
            let ns = self.fn_self_ns[i];
            if calls == 0 && fops == 0 && ns == 0 { continue; }
            let name = if i == 0 {
                "<top_level>".to_string()
            } else {
                module.functions.get(i - 1).map(|f| f.name.clone()).unwrap_or_else(|| format!("fn#{}", i - 1))
            };
            funcs.push((name, calls, fops, ns));
        }
        funcs.sort_by(|a, b| b.3.cmp(&a.3).then(b.2.cmp(&a.2)));

        let mut builtins: Vec<(String, u64, u64)> = self.builtin_stats.iter().map(|(k, &(c, ns))| (k.clone(), c, ns)).collect();
        builtins.sort_by(|a, b| b.2.cmp(&a.2).then(b.1.cmp(&a.1)));

        let tot_ops = self.total_ops.max(1);
        let fast_pct = (self.fast_ops as f64) * 100.0 / (tot_ops as f64);
        let orig_pct = (self.orig_ops as f64) * 100.0 / (tot_ops as f64);
        let cold_pct = (self.cold_ops as f64) * 100.0 / (tot_ops as f64);

        eprintln!(
            "=== SPADESCRIPT VM PROFILE (load={:.2}ms, vm={:.2}ms, ops={}, fast={:.1}%, orig={:.1}%, cold={:.2}%) ===",
            self.load_ns as f64 / 1e6,
            self.total_wall_ns as f64 / 1e6,
            self.total_ops,
            fast_pct, orig_pct, cold_pct
        );
        eprintln!(
            "  Calls: {} user | {} builtins ({:.2}ms) | GC: {} runs, {} freed ({:.2}ms) | VarCache: {} hits / {} misses",
            self.total_fn_calls, self.builtin_calls, self.builtin_ns as f64 / 1e6,
            self.gc_runs, self.gc_freed, self.gc_ns as f64 / 1e6,
            self.var_cache_hits, self.var_cache_misses
        );

        let ops_json: Vec<String> = ops.iter().map(|(i, c, ns)| {
            format!("{{\"op\":\"{}\",\"count\":{},\"ns\":{}}}", PROF_BUCKET_NAMES[*i], c, ns)
        }).collect();
        let lines_json: Vec<String> = lines.iter().take(12).map(|(l, c, ns)| {
            format!("{{\"line\":{},\"count\":{},\"ns\":{}}}", l, c, ns)
        }).collect();
        let vars_json: Vec<String> = vars.iter().take(12).map(|(k, c)| {
            format!("{{\"name\":\"{}\",\"count\":{}}}", prof_json_esc(k), c)
        }).collect();
        let funcs_json: Vec<String> = funcs.iter().take(15).map(|(name, calls, fops, ns)| {
            format!(
                "{{\"name\":\"{}\",\"calls\":{},\"ops\":{},\"self_ns\":{}}}",
                prof_json_esc(name), calls, fops, ns
            )
        }).collect();
        let builtins_json: Vec<String> = builtins.iter().take(10).map(|(name, calls, ns)| {
            format!("{{\"name\":\"{}\",\"calls\":{},\"ns\":{}}}", prof_json_esc(name), calls, ns)
        }).collect();
        let sections_json: Vec<String> = self.sections.iter().map(|s| {
            format!(
                "{{\"name\":\"{}\",\"wall_ns\":{},\"fast_ops\":{},\"orig_ops\":{},\"unlowered_ops\":{},\"cold_ops\":{},\"fn_calls\":{},\"builtin_calls\":{},\"builtin_ns\":{},\"var_cache_hits\":{},\"var_cache_misses\":{},\"list_ops\":{},\"gc_runs\":{},\"gc_ns\":{},\"top_fn\":\"{}\",\"top_fn_ns\":{},\"top_op\":\"{}\",\"top_op_cnt\":{},\"top_var\":\"{}\",\"top_var_hits\":{}}}",
                prof_json_esc(&s.name), s.wall_ns, s.fast_ops, s.orig_ops, s.unlowered_ops, s.cold_ops,
                s.fn_calls, s.builtin_calls, s.builtin_ns, s.var_cache_hits, s.var_cache_misses,
                s.list_ops, s.gc_runs, s.gc_ns,
                prof_json_esc(&s.top_fn), s.top_fn_ns,
                prof_json_esc(&s.top_op), s.top_op_cnt,
                prof_json_esc(&s.top_var), s.top_var_hits
            )
        }).collect();

        eprintln!(
            "SPADE_PROFILE_JSON={{\"load_ns\":{},\"wall_ns\":{},\"clock_overhead_ns\":{},\"total_ops\":{},\"fast_ops\":{},\"orig_ops\":{},\"unlowered_ops\":{},\"cold_ops\":{},\"total_ns\":{},\"fn_calls\":{},\"builtin_calls\":{},\"builtin_ns\":{},\"var_cache_hits\":{},\"var_cache_misses\":{},\"list_ops\":{},\"gc_runs\":{},\"gc_freed\":{},\"gc_ns\":{},\"ops\":[{}],\"funcs\":[{}],\"builtins\":[{}],\"lines\":[{}],\"vars\":[{}],\"sections\":[{}]}}",
            self.load_ns, self.total_wall_ns, self.clock_overhead_ns,
            self.total_ops, self.fast_ops, self.orig_ops, self.unlowered_ops, self.cold_ops, self.sample_ns,
            self.total_fn_calls, self.builtin_calls, self.builtin_ns,
            self.var_cache_hits, self.var_cache_misses, self.list_ops,
            self.gc_runs, self.gc_freed, self.gc_ns,
            ops_json.join(","), funcs_json.join(","), builtins_json.join(","),
            lines_json.join(","), vars_json.join(","), sections_json.join(",")
        );
    }
}

#[derive(Debug, Clone)] struct CallFrame { chunk: Arc<Chunk>, ip: usize, local_base: usize, local_len: usize, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool, var_cache: Vec<usize>, fn_idx: Option<usize> }
#[derive(Debug, Clone)] struct TryFrame { frame_depth: usize, scope_depth: usize, catch_ip: usize, err_var: String }


#[derive(Clone, Copy)]
#[repr(u8)]
enum FastBinOp { Add = 0, Sub = 1, Mul = 2, Div = 3, Mod = 4, Eq = 5, Neq = 6, Lt = 7, Gt = 8, Lte = 9, Gte = 10 }

fn opcode_to_fast_bin(op: &OpCode) -> Option<FastBinOp> {
    Some(match op {
        OpCode::Add => FastBinOp::Add, OpCode::Sub => FastBinOp::Sub, OpCode::Mul => FastBinOp::Mul,
        OpCode::Div => FastBinOp::Div, OpCode::Mod => FastBinOp::Mod,
        OpCode::Eq => FastBinOp::Eq, OpCode::Neq => FastBinOp::Neq,
        OpCode::Lt => FastBinOp::Lt, OpCode::Gt => FastBinOp::Gt,
        OpCode::Lte => FastBinOp::Lte, OpCode::Gte => FastBinOp::Gte,
        _ => return None,
    })
}

fn opcode_to_cmp(op: &OpCode) -> Option<CmpKind> {
    Some(match op {
        OpCode::Lt => CmpKind::Lt, OpCode::Gt => CmpKind::Gt,
        OpCode::Lte => CmpKind::Lte, OpCode::Gte => CmpKind::Gte,
        OpCode::Eq => CmpKind::Eq, OpCode::Neq => CmpKind::Neq,
        _ => return None,
    })
}

#[derive(Clone)]
enum VarIc {
    None,
    Func(usize),
    Builtin(BuiltinKind),
}

#[derive(Clone, Copy)]
enum FastOp {
    PushInt(i64),
    PushFloat(f64),
    PushBool(bool),
    PushNull,
    LoadVar(u32),
    LoadLocal(u32),
    StoreLocal(u32),
    IncLocal { slot: u32, delta: i64 },
    GetLocalList { arr: u32, idx: u32 },
    GetLocalListOff { arr: u32, idx: u32, delta: i64 },
    SetLocalListOff { arr: u32, idx: u32, delta: i64 },
    SetIndex,
    BinOp(FastBinOp),
    And,
    Or,
    Not,
    Neg,
    BinLI { slot: u32, op: FastBinOp, imm: i64 },
    BinLL { a: u32, b: u32, op: FastBinOp },
    BinLIStore { dst: u32, slot: u32, op: FastBinOp, imm: i64 },
    BinLLStore { dst: u32, a: u32, b: u32, op: FastBinOp },
    CmpLIJumpF { slot: u32, cmp: CmpKind, target: u32, imm: i64 },
    CmpLLJumpF { a: u32, b: u32, cmp: CmpKind, target: u32 },
    Jump(u32),
    JumpIfFalse(u32),
    Call1,
    Pop,
    Orig(u32),
}

struct FastChunk {
    ops: Vec<FastOp>,
    orig_ips: Vec<usize>,
    orig_to_fast: Vec<usize>,
    var_ic: RefCell<Vec<VarIc>>,
}

fn lower_fast_chunk(chunk: &Chunk) -> Option<Rc<FastChunk>> {
    let code = &chunk.code;
    let n = code.len();
    if n == 0 { return None; }
    let mut targets = vec![false; n + 1];
    for op in code {
        match op {
            OpCode::PushTry { .. } | OpCode::JumpSource { .. } => return None,
            OpCode::Jump(t) | OpCode::JumpIfFalse(t) | OpCode::CmpLocalJumpFalse { target: t, .. } => {
                if *t <= n { targets[*t] = true; } else { return None; }
            }
            _ => {}
        }
    }

    let const_int = |idx: usize| -> Option<i64> {
        match chunk.constants.get(idx)? { Constant::Int(v) => Some(*v), _ => None }
    };

    let mut ops = Vec::with_capacity(n);
    let mut orig_ips = Vec::with_capacity(n);
    let mut orig_to_fast = vec![usize::MAX; n + 1];
    let mut i = 0usize;
    while i < n {
        orig_to_fast[i] = ops.len();
        let no_mid = |end_excl: usize| -> bool {
            end_excl <= n && (i + 1..end_excl).all(|k| !targets[k])
        };

        // 4-op: LoadLocal(a), LoadConst(Int(c)), Cmp, JumpIfFalse(t)
        if i + 3 < n && no_mid(i + 4)
            && let OpCode::LoadLocal(a) = code[i]
            && let OpCode::LoadConst(ci) = code[i + 1]
            && let Some(imm) = const_int(ci)
            && let Some(cmp) = opcode_to_cmp(&code[i + 2])
            && let OpCode::JumpIfFalse(tgt) = code[i + 3]
        {
            ops.push(FastOp::CmpLIJumpF { slot: a as u32, cmp, target: tgt as u32, imm });
            orig_ips.push(i);
            i += 4;
            continue;
        }

        // 4-op: LoadLocal(a), LoadConst(Int(c)), ArithOp, StoreLocal(dst)
        if i + 3 < n && no_mid(i + 4)
            && let OpCode::LoadLocal(a) = code[i]
            && let OpCode::LoadConst(ci) = code[i + 1]
            && let Some(imm) = const_int(ci)
            && let Some(bop) = opcode_to_fast_bin(&code[i + 2])
            && let OpCode::StoreLocal(dst) = code[i + 3]
        {
            ops.push(FastOp::BinLIStore { dst: dst as u32, slot: a as u32, op: bop, imm });
            orig_ips.push(i);
            i += 4;
            continue;
        }

        // 4-op: LoadLocal(a), LoadLocal(b), ArithOp, StoreLocal(dst)
        if i + 3 < n && no_mid(i + 4)
            && let OpCode::LoadLocal(a) = code[i]
            && let OpCode::LoadLocal(b) = code[i + 1]
            && let Some(bop) = opcode_to_fast_bin(&code[i + 2])
            && let OpCode::StoreLocal(dst) = code[i + 3]
        {
            ops.push(FastOp::BinLLStore { dst: dst as u32, a: a as u32, b: b as u32, op: bop });
            orig_ips.push(i);
            i += 4;
            continue;
        }

        // 3-op: LoadLocal(a), LoadConst(Int(c)), BinOp
        if i + 2 < n && no_mid(i + 3)
            && let OpCode::LoadLocal(a) = code[i]
            && let OpCode::LoadConst(ci) = code[i + 1]
            && let Some(imm) = const_int(ci)
            && let Some(bop) = opcode_to_fast_bin(&code[i + 2])
        {
            ops.push(FastOp::BinLI { slot: a as u32, op: bop, imm });
            orig_ips.push(i);
            i += 3;
            continue;
        }

        // 3-op: LoadLocal(a), LoadLocal(b), BinOp
        if i + 2 < n && no_mid(i + 3)
            && let OpCode::LoadLocal(a) = code[i]
            && let OpCode::LoadLocal(b) = code[i + 1]
            && let Some(bop) = opcode_to_fast_bin(&code[i + 2])
        {
            ops.push(FastOp::BinLL { a: a as u32, b: b as u32, op: bop });
            orig_ips.push(i);
            i += 3;
            continue;
        }

        let fop = match &code[i] {
            OpCode::LoadConst(ci) => match chunk.constants.get(*ci)? {
                Constant::Int(v) => FastOp::PushInt(*v),
                Constant::Float(v) => FastOp::PushFloat(*v),
                Constant::Bool(v) => FastOp::PushBool(*v),
                Constant::Null => FastOp::PushNull,
                _ => FastOp::Orig(i as u32),
            },
            OpCode::LoadVar(_) => FastOp::LoadVar(i as u32),
            OpCode::LoadLocal(s) => FastOp::LoadLocal(*s as u32),
            OpCode::StoreLocal(s) => FastOp::StoreLocal(*s as u32),
            OpCode::IncLocal(s, d) => FastOp::IncLocal { slot: *s as u32, delta: *d },
            OpCode::GetLocalList(a, b) => FastOp::GetLocalList { arr: *a as u32, idx: *b as u32 },
            OpCode::GetLocalListOffset(a, b, d) => FastOp::GetLocalListOff { arr: *a as u32, idx: *b as u32, delta: *d },
            OpCode::SetLocalListOffset(a, b, d) => FastOp::SetLocalListOff { arr: *a as u32, idx: *b as u32, delta: *d },
            OpCode::SetIndex => FastOp::SetIndex,
            OpCode::Add => FastOp::BinOp(FastBinOp::Add),
            OpCode::Sub => FastOp::BinOp(FastBinOp::Sub),
            OpCode::Mul => FastOp::BinOp(FastBinOp::Mul),
            OpCode::Div => FastOp::BinOp(FastBinOp::Div),
            OpCode::Mod => FastOp::BinOp(FastBinOp::Mod),
            OpCode::Eq => FastOp::BinOp(FastBinOp::Eq),
            OpCode::Neq => FastOp::BinOp(FastBinOp::Neq),
            OpCode::Lt => FastOp::BinOp(FastBinOp::Lt),
            OpCode::Gt => FastOp::BinOp(FastBinOp::Gt),
            OpCode::Lte => FastOp::BinOp(FastBinOp::Lte),
            OpCode::Gte => FastOp::BinOp(FastBinOp::Gte),
            OpCode::And => FastOp::And,
            OpCode::Or => FastOp::Or,
            OpCode::Not => FastOp::Not,
            OpCode::Neg => FastOp::Neg,
            OpCode::Jump(tgt) => FastOp::Jump(*tgt as u32),
            OpCode::JumpIfFalse(tgt) => FastOp::JumpIfFalse(*tgt as u32),
            OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => FastOp::CmpLLJumpF {
                a: *a_slot as u32, b: *b_slot as u32, cmp: *cmp, target: *target as u32,
            },
            OpCode::Call1 => FastOp::Call1,
            OpCode::Pop => FastOp::Pop,
            _ => FastOp::Orig(i as u32),
        };
        ops.push(fop);
        orig_ips.push(i);
        i += 1;
    }
    orig_to_fast[n] = ops.len();

    // Patch all jump targets from orig_ip -> fast_ip
    for fop in &mut ops {
        match fop {
            FastOp::Jump(tgt) | FastOp::JumpIfFalse(tgt)
            | FastOp::CmpLIJumpF { target: tgt, .. } | FastOp::CmpLLJumpF { target: tgt, .. } => {
                let mapped = orig_to_fast[*tgt as usize];
                if mapped == usize::MAX { return None; }
                *tgt = mapped as u32;
            }
            _ => {}
        }
    }

    Some(Rc::new(FastChunk { ops, orig_ips, orig_to_fast, var_ic: RefCell::new(Vec::new()) }))
}

#[inline(always)]
fn eval_fast_bin_int(x: i64, y: i64, op: FastBinOp) -> Result<Value, SpadeError> {
    Ok(match op {
        FastBinOp::Add => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
        FastBinOp::Sub => Value::Int(x.checked_sub(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '-'"))?),
        FastBinOp::Mul => Value::Int(x.checked_mul(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?),
        FastBinOp::Div => {
            if y == 0 { return Err(SpadeError::runtime("Division by zero")); }
            Value::Int(x.checked_div(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '/'"))?)
        }
        FastBinOp::Mod => {
            if y == 0 { return Err(SpadeError::runtime("Modulo by zero")); }
            Value::Int(x.checked_rem(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '%'"))?)
        }
        FastBinOp::Eq => Value::Bool(x == y),
        FastBinOp::Neq => Value::Bool(x != y),
        FastBinOp::Lt => Value::Bool(x < y),
        FastBinOp::Gt => Value::Bool(x > y),
        FastBinOp::Lte => Value::Bool(x <= y),
        FastBinOp::Gte => Value::Bool(x >= y),
    })
}

#[inline(always)]
fn eval_cmp_vals(a: &Value, b: &Value, cmp: CmpKind) -> Result<bool, SpadeError> {
    Ok(match (a, b) {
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
    })
}

pub struct Vm<'a, H: HostIo> {
    module: Arc<CompiledModule>, host: HostRef<'a, H>, stack: Vec<Value>, local_stack: Vec<VarSlot>,
    frames: Vec<CallFrame>, try_stack: Vec<TryFrame>, public_vars: HashMap<String, VarSlot>,
    global_vars: HashMap<String, VarSlot>, labels: HashMap<String, LabelEntry>,
    builtins: HashMap<String, BuiltinKind>, timers: HashMap<String, TimerStamp>, timer_offsets: HashMap<String, f64>,
    jump_counts: HashMap<usize, usize>, rng_state: u64, base_dir: Option<PathBuf>,
    active_imports: HashSet<PathBuf>, scope_pool: Vec<BlockScope>, gc: GcHeap,
    terminal_lines: Vec<String>, window_size: (i64, i64),
    shells: HashMap<i64, ShellEntry>, current_shell: i64,
    api_namespaces: HashMap<String, Rc<RefCell<NamespaceData>>>,
    api_state: Arc<Mutex<ApiServerState>>,
    pending_block_ev: Option<usize>,
    has_api_vars: bool,
    profile: VmProfile,
    fast_chunks: HashMap<usize, Option<Rc<FastChunk>>>,
}

fn count_chunk_locals(chunk: &Chunk) -> usize {
    let mut max_s = 0usize;
    let mut bump = |s: usize| { if s + 1 > max_s { max_s = s + 1; } };
    for op in &chunk.code {
        match op {
            OpCode::LoadLocal(s) | OpCode::DeclareLocal { slot: s, .. }
            | OpCode::StoreLocal(s) | OpCode::LockLocal(s) | OpCode::IncLocal(s, _) => bump(*s),
            OpCode::GetLocalList(a, b) | OpCode::GetLocalListOffset(a, b, _)
            | OpCode::SetLocalListOffset(a, b, _) => { bump(*a); bump(*b); }
            OpCode::CmpLocalJumpFalse { a_slot, b_slot, .. } => { bump(*a_slot); bump(*b_slot); }
            _ => {}
        }
    }
    max_s
}

impl<'a, H: HostIo> Vm<'a, H> {
    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self::from_shared(Arc::new(module), HostRef::Borrowed(host), base_dir, HashSet::new())
    }

    pub fn new_owned(module: CompiledModule, host: H, base_dir: Option<PathBuf>) -> Vm<'static, H> {
        Vm::from_shared(Arc::new(module), HostRef::Owned(host), base_dir, HashSet::new())
    }

    pub fn host_mut(&mut self) -> &mut H { self.host.get_mut() }
    pub fn set_profile_load_ns(&mut self, ns: u64) { self.profile.load_ns = ns; }

    pub fn init_program(&mut self) -> Result<(), SpadeError> { self.run() }

    pub fn call_by_name(&mut self, name: &str, args: Vec<Value>) -> Result<Value, SpadeError> {
        let callee = self.resolve_var(name)?;
        let target_depth = self.frames.len();
        self.invoke_value(callee, args, Vec::new())?;
        if self.frames.len() > target_depth {
            self.run_until_depth(target_depth)?;
        }
        Ok(self.stack.pop().unwrap_or(Value::Null))
    }

    pub fn trigger_event(&mut self, name: &str) -> Result<(), SpadeError> {
        let Value::Event(ev_idx) = self.resolve_var(name)? else {
            return Err(SpadeError::runtime(format!("'{name}' is not an event")));
        };
        self.invoke_event(ev_idx)
    }

    pub fn set_global_value(&mut self, name: &str, value: Value) {
        if let Some(slot) = self.public_vars.get_mut(name) { slot.value = value; return; }
        if let Some(slot) = self.global_vars.get_mut(name) { slot.value = value; return; }
        self.public_vars.insert(name.to_string(), VarSlot { value, locked: false, visibility: Visibility::Public, forced_type: None });
    }

    pub fn get_global_value(&self, name: &str) -> Option<Value> {
        self.public_vars.get(name).or_else(|| self.global_vars.get(name)).map(|s| s.value.clone())
    }

    fn from_shared(module: Arc<CompiledModule>, host: HostRef<'a, H>, base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>) -> Self {
        Self {
            module, host, stack: Vec::with_capacity(256), local_stack: Vec::with_capacity(256),
            frames: Vec::with_capacity(64), try_stack: Vec::new(), public_vars: HashMap::new(),
            global_vars: HashMap::new(),
            labels: {
                let mut m: HashMap<String, LabelEntry> = HashMap::new();
                let mut ss_members = HashMap::new();
                ss_members.insert("load".to_string(), Value::Builtin(BuiltinKind::SpadeScriptLoad));
                m.insert(
                    "SpadeScript".to_string(),
                    LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData::plain(ss_members, None)))),
                );
                m
            },
            builtins: core_builtins(),
            timers: HashMap::new(), timer_offsets: HashMap::new(), jump_counts: HashMap::new(), rng_state: 0, base_dir,
            active_imports, scope_pool: Vec::with_capacity(16), gc: GcHeap::new(),
            terminal_lines: Vec::new(), window_size: (800, 600),
            shells: HashMap::new(), current_shell: 1,
            api_namespaces: HashMap::new(),
            api_state: Arc::new(Mutex::new(ApiServerState {
                passkey: String::new(), vars: HashMap::new(),
                stop_flag: Arc::new(AtomicBool::new(false)), bound_port: 0,
            })),
            pending_block_ev: None,
            has_api_vars: false,
            profile: VmProfile::new({
                #[cfg(not(target_arch = "wasm32"))]
                { std::env::var_os("SPADE_PROFILE").is_some() }
                #[cfg(target_arch = "wasm32")]
                { false }
            }),
            fast_chunks: HashMap::new(),
        }
    }

    fn record_output(&mut self, text: &str) {
        if self.profile.enabled && text.starts_with("SS_METRIC|") {
            let mname = text.split('|').nth(1).unwrap_or("?");
            self.profile.finish_section(mname, &self.module);
        }
        self.host.get_mut().write_line(text);
        for line in text.split('\n') { self.terminal_lines.push(line.to_string()); }
    }

    fn collect_gc(&mut self) -> usize {
        #[cfg(not(target_arch = "wasm32"))]
        let gc_t0 = if self.profile.enabled { Some(Instant::now()) } else { None };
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
        for ns in self.api_namespaces.values() {
            let ptr = Rc::as_ptr(ns) as usize;
            if marked.insert(ptr) { for v in ns.borrow().members.values() { mark_value(v, &mut marked); } }
        }

        let dead_lists: Vec<_> = self.gc.lists.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_dics: Vec<_> = self.gc.dics.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_objs: Vec<_> = self.gc.objects.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_nss: Vec<_> = self.gc.namespaces.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();

        let broken = dead_lists.len() + dead_dics.len() + dead_objs.len() + dead_nss.len();
        for rc in dead_lists { let d = std::mem::replace(&mut *rc.borrow_mut(), ListData::Ints(Vec::new())); drop(d); }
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
        #[cfg(not(target_arch = "wasm32"))]
        if let Some(t0) = gc_t0 {
            self.profile.record_gc(broken, t0.elapsed().as_nanos() as u64);
        }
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
        let top_locals = count_chunk_locals(&top_chunk);
        self.local_stack.clear();
        if top_locals > 0 {
            self.local_stack.resize(top_locals, VarSlot { value: Value::Null, locked: false, visibility: Visibility::Private, forced_type: None });
        }
        let root_scope = self.take_scope(None);
        self.profile.start_run();
        self.frames.push(CallFrame { chunk: top_chunk, ip: 0, local_base: 0, local_len: top_locals, scopes: vec![root_scope], fn_label: None, return_to_caller: false, var_cache: vec![usize::MAX; self.module.top_level.code.len()], fn_idx: None });
        let res = self.execute_loop();
        if res.is_ok() && let Some(entry_idx) = self.module.entry_func {
            self.invoke_function(entry_idx, Vec::new(), Vec::new())?;
            let r2 = self.execute_loop();
            let _ = self.stack.pop();
            self.cleanup_background();
            if self.profile.enabled { self.profile.emit_report(&self.module); }
            return r2;
        }
        self.cleanup_background();
        if self.profile.enabled { self.profile.emit_report(&self.module); }
        res
    }

    fn cleanup_background(&mut self) {
        if let Ok(st) = self.api_state.lock() { st.stop_flag.store(true, AtomOrd::Relaxed); }
        for (_, mut sh) in self.shells.drain() {
            drop(sh.stdin.take());
            let _ = sh.child.kill();
            let _ = sh.child.wait();
        }
    }

    fn execute_loop(&mut self) -> Result<(), SpadeError> { self.run_until_depth(0) }

    #[inline(never)]
    fn get_fast_chunk(&mut self, chunk: &Arc<Chunk>) -> Option<Rc<FastChunk>> {
        let key = Arc::as_ptr(chunk) as usize;
        if let Some(cached) = self.fast_chunks.get(&key) {
            return cached.clone();
        }
        let fc = lower_fast_chunk(chunk);
        self.fast_chunks.insert(key, fc.clone());
        fc
    }

    fn exec_fast_bin_fallback(&mut self, a: Value, b: Value, op: FastBinOp) -> Result<(), SpadeError> {
        match op {
            FastBinOp::Add => self.binary_add_vals(a, b),
            FastBinOp::Sub => self.binary_num_vals(a, b, i64::checked_sub, |x, y| x - y),
            FastBinOp::Mul => match (a, b) {
                (Value::Str(s), Value::Int(n)) | (Value::Int(n), Value::Str(s)) => {
                    self.stack.push(Value::Str(Rc::new(s.repeat(n.max(0) as usize)))); Ok(())
                }
                (x, y) => self.binary_num_vals(x, y, i64::checked_mul, |u, v| u * v),
            },
            FastBinOp::Div => { self.stack.push(a); self.stack.push(b); self.binary_div() }
            FastBinOp::Mod => { self.stack.push(a); self.stack.push(b); self.binary_mod() }
            FastBinOp::Eq => { self.stack.push(Value::Bool(a.spade_eq(&b))); Ok(()) }
            FastBinOp::Neq => { self.stack.push(Value::Bool(!a.spade_eq(&b))); Ok(()) }
            FastBinOp::Lt => self.binary_cmp_vals(a, b, |x, y| x < y, |x, y| x < y),
            FastBinOp::Gt => self.binary_cmp_vals(a, b, |x, y| x > y, |x, y| x > y),
            FastBinOp::Lte => self.binary_cmp_vals(a, b, |x, y| x <= y, |x, y| x <= y),
            FastBinOp::Gte => self.binary_cmp_vals(a, b, |x, y| x >= y, |x, y| x >= y),
        }
    }

    #[inline(always)]
    fn run_fast_chunk_loop<const PROFILED: bool>(
        &mut self,
        fc: &FastChunk,
        chunk: &Arc<Chunk>,
        ip: &mut usize,
        frame_idx: usize,
        lbase: usize,
        llen: usize,
        code_len: usize,
        fn_id: usize,
    ) -> Result<(), SpadeError> {
        let code = &chunk.code;
        let fops = &fc.ops;
        let flen = fops.len();
        let mut fip = fc.orig_to_fast.get(*ip).copied().unwrap_or(usize::MAX);
        if fip == usize::MAX {
            return Ok(());
        }
        loop {
            if fip >= flen {
                *ip = code_len;
                self.frames[frame_idx].ip = code_len;
                return Ok(());
            }
            let fop = fops[fip];
            let cur_fip = fip;
            fip += 1;
            let (p_bucket, p_is_list, p_sample, p_line) = if PROFILED {
                let (b, il) = fast_op_bucket(fop);
                let ds = (self.profile.total_ops & PROF_SAMPLE_MASK) == 0;
                let ln = if ds {
                    chunk.source_map.get(fc.orig_ips[cur_fip]).map(|sp| sp.line).unwrap_or(0)
                } else {
                    0
                };
                (b, il, ds, ln)
            } else {
                (0, false, false, 0)
            };
            #[cfg(not(target_arch = "wasm32"))]
            let p_t0 = if PROFILED && p_sample { Some(Instant::now()) } else { None };
            let mut is_orig = false;
            match fop {
                FastOp::PushInt(v) => self.stack.push(Value::Int(v)),
                FastOp::PushFloat(v) => self.stack.push(Value::Float(v)),
                FastOp::PushBool(v) => self.stack.push(Value::Bool(v)),
                FastOp::PushNull => self.stack.push(Value::Null),
                FastOp::LoadVar(oip_u) => {
                    let oip = oip_u as usize;
                    let name = match &code[oip] {
                        OpCode::LoadVar(n) => n,
                        _ => unreachable!(),
                    };
                    let can_cache_global = self.public_vars.is_empty()
                        && self.global_vars.is_empty()
                        && self.labels.len() == 1
                        && self.api_namespaces.is_empty();
                    let mut hit_val: Option<Value> = None;
                    if can_cache_global {
                        let cached = fc.var_ic.borrow().get(oip).cloned().unwrap_or(VarIc::None);
                        match cached {
                            VarIc::Func(fi) => {
                                if !self.frames.iter().any(|f| f.scopes.iter().any(|s| !s.vars.is_empty() && s.vars.iter().any(|(k, _)| k == name))) {
                                    hit_val = Some(Value::Function(fi));
                                }
                            }
                            VarIc::Builtin(kind) => {
                                if !self.frames.iter().any(|f| f.scopes.iter().any(|s| !s.vars.is_empty() && s.vars.iter().any(|(k, _)| k == name))) {
                                    hit_val = Some(Value::Builtin(kind));
                                }
                            }
                            VarIc::None => {}
                        }
                    }
                    if let Some(v) = hit_val {
                        if PROFILED { self.profile.record_var(name, true); }
                        self.stack.push(v);
                    } else {
                        is_orig = true;
                        *ip = oip + 1;
                        let done = self.step_one(&code[oip], chunk, ip, frame_idx, lbase, llen, code_len)?;
                        if can_cache_global && !done
                            && let Some(top) = self.stack.last()
                            && !self.frames.iter().any(|f| f.scopes.iter().any(|s| !s.vars.is_empty() && s.vars.iter().any(|(k, _)| k == name)))
                        {
                            let entry = match top {
                                Value::Function(fi) => VarIc::Func(*fi),
                                Value::Builtin(kind) => VarIc::Builtin(kind.clone()),
                                _ => VarIc::None,
                            };
                            if !matches!(entry, VarIc::None) {
                                let mut ic = fc.var_ic.borrow_mut();
                                if ic.len() <= oip { ic.resize(code_len, VarIc::None); }
                                ic[oip] = entry;
                            }
                        }
                        if PROFILED {
                            #[cfg(not(target_arch = "wasm32"))]
                            let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                            #[cfg(target_arch = "wasm32")]
                            let dt_adj = 0u64;
                            self.profile.record_orig_op(fn_id, 1, false, p_sample, p_line, dt_adj);
                        }
                        if done { return Ok(()); }
                        let mapped = fc.orig_to_fast.get(*ip).copied().unwrap_or(usize::MAX);
                        if mapped != usize::MAX { fip = mapped; }
                    }
                }
                FastOp::LoadLocal(s) => {
                    let val = self.local_stack[lbase + s as usize].value.clone();
                    self.stack.push(val);
                }
                FastOp::StoreLocal(s) => {
                    let val = self.pop_val()?;
                    assign_slot("<local>", &mut self.local_stack[lbase + s as usize], val)?;
                }
                FastOp::IncLocal { slot, delta } => {
                    let st = &mut self.local_stack[lbase + slot as usize];
                    if !st.locked && (st.forced_type.is_none() || st.forced_type == Some(ValueType::Int))
                        && let Value::Int(v) = st.value
                    {
                        st.value = Value::Int(v.checked_add(delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?);
                    } else {
                        let cur = st.value.clone();
                        self.binary_add_vals(cur, Value::Int(delta))?;
                        let nv = self.pop_val()?;
                        assign_slot("<local>", &mut self.local_stack[lbase + slot as usize], nv)?;
                    }
                }
                FastOp::GetLocalList { arr, idx } => {
                    let fb = {
                        let a = &self.local_stack[lbase + arr as usize].value;
                        let b = &self.local_stack[lbase + idx as usize].value;
                        if let (Value::List(list), Value::Int(ix)) = (a, b) {
                            let val = list.borrow().get_checked(*ix)?;
                            self.stack.push(val);
                            None
                        } else { Some((a.clone(), b.clone())) }
                    };
                    if let Some((callee, arg0)) = fb {
                        let oip = fc.orig_ips[cur_fip] + 1;
                        *ip = oip; self.frames[frame_idx].ip = oip;
                        if PROFILED {
                            #[cfg(not(target_arch = "wasm32"))]
                            let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                            #[cfg(target_arch = "wasm32")]
                            let dt_adj = 0u64;
                            self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
                        }
                        match callee {
                            Value::Function(fi) => { self.invoke_fn_slice(fi, &[arg0])?; return Ok(()); }
                            other => { self.invoke_value(other, vec![arg0], Vec::new())?; if self.frames.len() != frame_idx + 1 { return Ok(()); } }
                        }
                        continue;
                    }
                }
                FastOp::GetLocalListOff { arr, idx, delta } => {
                    let fb = {
                        let a = &self.local_stack[lbase + arr as usize].value;
                        let b = &self.local_stack[lbase + idx as usize].value;
                        if let (Value::List(list), Value::Int(bi)) = (a, b) {
                            let ix = bi.checked_add(delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                            let val = list.borrow().get_checked(ix)?;
                            self.stack.push(val);
                            None
                        } else { Some((a.clone(), b.clone())) }
                    };
                    if let Some((callee, bval)) = fb {
                        self.binary_add_vals(bval, Value::Int(delta))?;
                        let arg0 = self.pop_val()?;
                        let oip = fc.orig_ips[cur_fip] + 1;
                        *ip = oip; self.frames[frame_idx].ip = oip;
                        if PROFILED {
                            #[cfg(not(target_arch = "wasm32"))]
                            let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                            #[cfg(target_arch = "wasm32")]
                            let dt_adj = 0u64;
                            self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
                        }
                        match callee {
                            Value::Function(fi) => { self.invoke_fn_slice(fi, &[arg0])?; return Ok(()); }
                            other => { self.invoke_value(other, vec![arg0], Vec::new())?; if self.frames.len() != frame_idx + 1 { return Ok(()); } }
                        }
                        continue;
                    }
                }
                FastOp::SetLocalListOff { arr, idx, delta } => {
                    let val = self.pop_val()?;
                    let a = &self.local_stack[lbase + arr as usize].value;
                    let b = &self.local_stack[lbase + idx as usize].value;
                    match (a, b) {
                        (Value::List(list), Value::Int(bi)) => {
                            let ix = bi.checked_add(delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                            list.borrow_mut().set_checked(ix, val)?;
                        }
                        _ => {
                            let oip = fc.orig_ips[cur_fip];
                            *ip = oip + 1;
                            self.stack.push(val);
                            let done = self.step_one(&code[oip], chunk, ip, frame_idx, lbase, llen, code_len)?;
                            if PROFILED {
                                #[cfg(not(target_arch = "wasm32"))]
                                let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                                #[cfg(target_arch = "wasm32")]
                                let dt_adj = 0u64;
                                self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
                            }
                            if done { return Ok(()); }
                            continue;
                        }
                    }
                }
                FastOp::BinLI { slot, op, imm } => {
                    if let Value::Int(x) = self.local_stack[lbase + slot as usize].value {
                        self.stack.push(eval_fast_bin_int(x, imm, op)?);
                    } else {
                        let a = self.local_stack[lbase + slot as usize].value.clone();
                        self.exec_fast_bin_fallback(a, Value::Int(imm), op)?;
                    }
                }
                FastOp::BinLL { a, b, op } => {
                    let va = &self.local_stack[lbase + a as usize].value;
                    let vb = &self.local_stack[lbase + b as usize].value;
                    match (va, vb) {
                        (Value::Int(x), Value::Int(y)) => self.stack.push(eval_fast_bin_int(*x, *y, op)?),
                        (Value::Float(x), Value::Float(y)) => {
                            let r = match op {
                                FastBinOp::Add => Value::Float(x + y),
                                FastBinOp::Sub => Value::Float(x - y),
                                FastBinOp::Mul => Value::Float(x * y),
                                FastBinOp::Div => Value::Float(x / y),
                                FastBinOp::Mod => Value::Float(x % y),
                                FastBinOp::Eq => Value::Bool(x == y),
                                FastBinOp::Neq => Value::Bool(x != y),
                                FastBinOp::Lt => Value::Bool(x < y),
                                FastBinOp::Gt => Value::Bool(x > y),
                                FastBinOp::Lte => Value::Bool(x <= y),
                                FastBinOp::Gte => Value::Bool(x >= y),
                            };
                            self.stack.push(r);
                        }
                        _ => {
                            let ca = va.clone(); let cb = vb.clone();
                            self.exec_fast_bin_fallback(ca, cb, op)?;
                        }
                    }
                }
                FastOp::BinLIStore { dst, slot, op, imm } => {
                    let val = if let Value::Int(x) = self.local_stack[lbase + slot as usize].value {
                        eval_fast_bin_int(x, imm, op)?
                    } else {
                        let a = self.local_stack[lbase + slot as usize].value.clone();
                        self.exec_fast_bin_fallback(a, Value::Int(imm), op)?;
                        self.pop_val()?
                    };
                    assign_slot("<local>", &mut self.local_stack[lbase + dst as usize], val)?;
                }
                FastOp::BinLLStore { dst, a, b, op } => {
                    let va = &self.local_stack[lbase + a as usize].value;
                    let vb = &self.local_stack[lbase + b as usize].value;
                    let val = match (va, vb) {
                        (Value::Int(x), Value::Int(y)) => eval_fast_bin_int(*x, *y, op)?,
                        (Value::Float(x), Value::Float(y)) => match op {
                            FastBinOp::Add => Value::Float(x + y),
                            FastBinOp::Sub => Value::Float(x - y),
                            FastBinOp::Mul => Value::Float(x * y),
                            FastBinOp::Div => Value::Float(x / y),
                            FastBinOp::Mod => Value::Float(x % y),
                            FastBinOp::Eq => Value::Bool(x == y),
                            FastBinOp::Neq => Value::Bool(x != y),
                            FastBinOp::Lt => Value::Bool(x < y),
                            FastBinOp::Gt => Value::Bool(x > y),
                            FastBinOp::Lte => Value::Bool(x <= y),
                            FastBinOp::Gte => Value::Bool(x >= y),
                        },
                        _ => {
                            let ca = va.clone(); let cb = vb.clone();
                            self.exec_fast_bin_fallback(ca, cb, op)?;
                            self.pop_val()?
                        }
                    };
                    assign_slot("<local>", &mut self.local_stack[lbase + dst as usize], val)?;
                }
                FastOp::CmpLIJumpF { slot, cmp, target, imm } => {
                    let a = &self.local_stack[lbase + slot as usize].value;
                    let cond = if let Value::Int(x) = a {
                        match cmp {
                            CmpKind::Lt => *x < imm, CmpKind::Gt => *x > imm,
                            CmpKind::Lte => *x <= imm, CmpKind::Gte => *x >= imm,
                            CmpKind::Eq => *x == imm, CmpKind::Neq => *x != imm,
                        }
                    } else {
                        eval_cmp_vals(a, &Value::Int(imm), cmp)?
                    };
                    if !cond { fip = target as usize; }
                }
                FastOp::CmpLLJumpF { a, b, cmp, target } => {
                    let va = &self.local_stack[lbase + a as usize].value;
                    let vb = &self.local_stack[lbase + b as usize].value;
                    if !eval_cmp_vals(va, vb, cmp)? { fip = target as usize; }
                }
                FastOp::Jump(tgt) => { fip = tgt as usize; }
                FastOp::JumpIfFalse(tgt) => {
                    let cond = self.pop_val()?;
                    let truthy = match &cond { Value::Bool(b) => *b, Value::Int(i) => *i != 0, _ => cond.is_truthy() };
                    if !truthy { fip = tgt as usize; }
                }
                FastOp::SetIndex => {
                    let val = self.pop_val()?; let idx = self.pop_val()?; let obj = self.pop_val()?;
                    match (obj, idx) {
                        (Value::List(list), Value::Int(i)) => {
                            list.borrow_mut().set_checked(i, val)?;
                        }
                        (Value::Dic(dic), key) => {
                            let ks = key.to_spade_string(); let mut d = dic.borrow_mut();
                            if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                        }
                        (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                    }
                }
                FastOp::BinOp(bop) => {
                    let slen = self.stack.len();
                    if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                    match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                        (Value::Int(x), Value::Int(y)) => {
                            let r = eval_fast_bin_int(*x, *y, bop)?;
                            self.stack[slen - 2] = r;
                            self.stack.pop();
                        }
                        (Value::Float(x), Value::Float(y)) => {
                            let r = match bop {
                                FastBinOp::Add => Value::Float(x + y),
                                FastBinOp::Sub => Value::Float(x - y),
                                FastBinOp::Mul => Value::Float(x * y),
                                FastBinOp::Div => Value::Float(x / y),
                                FastBinOp::Mod => Value::Float(x % y),
                                FastBinOp::Eq => Value::Bool(x == y),
                                FastBinOp::Neq => Value::Bool(x != y),
                                FastBinOp::Lt => Value::Bool(x < y),
                                FastBinOp::Gt => Value::Bool(x > y),
                                FastBinOp::Lte => Value::Bool(x <= y),
                                FastBinOp::Gte => Value::Bool(x >= y),
                            };
                            self.stack[slen - 2] = r;
                            self.stack.pop();
                        }
                        _ => {
                            let b = self.stack.pop().unwrap();
                            let a = self.stack.pop().unwrap();
                            self.exec_fast_bin_fallback(a, b, bop)?;
                        }
                    }
                }
                FastOp::And => {
                    let slen = self.stack.len();
                    if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                    let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                        (Value::Bool(x), Value::Bool(y)) => *x && *y,
                        (a, b) => a.is_truthy() && b.is_truthy(),
                    };
                    self.stack[slen - 2] = Value::Bool(r);
                    self.stack.pop();
                }
                FastOp::Or => {
                    let slen = self.stack.len();
                    if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                    let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                        (Value::Bool(x), Value::Bool(y)) => *x || *y,
                        (a, b) => a.is_truthy() || b.is_truthy(),
                    };
                    self.stack[slen - 2] = Value::Bool(r);
                    self.stack.pop();
                }
                FastOp::Not => {
                    let Some(top) = self.stack.last_mut() else { return Err(SpadeError::runtime("VM stack underflow")); };
                    let r = match &*top { Value::Bool(b) => !*b, o => !o.is_truthy() };
                    *top = Value::Bool(r);
                }
                FastOp::Neg => {
                    let Some(top) = self.stack.last_mut() else { return Err(SpadeError::runtime("VM stack underflow")); };
                    match top {
                        Value::Int(i) => *top = Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?),
                        Value::Float(f) => *top = Value::Float(-*f),
                        o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
                    }
                }
                FastOp::Call1 => {
                    let a0 = self.pop_val()?;
                    let callee = self.pop_val()?;
                    match (callee, a0) {
                        (Value::List(list), Value::Int(idx)) => {
                            let val = list.borrow().get_checked(idx)?;
                            self.stack.push(val);
                            if PROFILED { self.profile.list_ops += 1; }
                        }
                        (Value::Function(fi), arg0) => {
                            let oip = fc.orig_ips[cur_fip] + 1;
                            *ip = oip; self.frames[frame_idx].ip = oip;
                            if PROFILED {
                                #[cfg(not(target_arch = "wasm32"))]
                                let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                                #[cfg(target_arch = "wasm32")]
                                let dt_adj = 0u64;
                                self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
                            }
                            self.invoke_fn_slice(fi, &[arg0])?;
                            return Ok(());
                        }
                        (other, arg0) => {
                            let oip = fc.orig_ips[cur_fip] + 1;
                            *ip = oip; self.frames[frame_idx].ip = oip;
                            if PROFILED {
                                #[cfg(not(target_arch = "wasm32"))]
                                let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                                #[cfg(target_arch = "wasm32")]
                                let dt_adj = 0u64;
                                self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
                            }
                            self.invoke_value(other, vec![arg0], Vec::new())?;
                            if self.frames.len() != frame_idx + 1 { return Ok(()); }
                            continue;
                        }
                    }
                }
                FastOp::Pop => { self.stack.pop(); }
                FastOp::Orig(oip_u) => {
                    is_orig = true;
                    let oip = oip_u as usize;
                    *ip = oip + 1;
                    if PROFILED {
                        let op = &code[oip];
                        let (ob, is_cold, _) = profile_classify(op);
                        let done = self.step_one(op, chunk, ip, frame_idx, lbase, llen, code_len)?;
                        #[cfg(not(target_arch = "wasm32"))]
                        let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                        #[cfg(target_arch = "wasm32")]
                        let dt_adj = 0u64;
                        self.profile.record_orig_op(fn_id, ob, is_cold, p_sample, p_line, dt_adj);
                        if done { return Ok(()); }
                    } else if self.step_one(&code[oip], chunk, ip, frame_idx, lbase, llen, code_len)? {
                        return Ok(());
                    }
                    let mapped = fc.orig_to_fast.get(*ip).copied().unwrap_or(usize::MAX);
                    if mapped != usize::MAX { fip = mapped; }
                }
            }
            if PROFILED && !is_orig {
                #[cfg(not(target_arch = "wasm32"))]
                let dt_adj = p_t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                #[cfg(target_arch = "wasm32")]
                let dt_adj = 0u64;
                self.profile.record_fast_op(fn_id, p_bucket, p_is_list, p_sample, p_line, dt_adj);
            }
        }
    }

    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        let saved_sub = self.profile.slice_sub_ns;
        while self.frames.len() > min_depth {
            let frame_idx = self.frames.len() - 1;
            let chunk = Arc::clone(&self.frames[frame_idx].chunk);
            let code = &chunk.code;
            let code_len = code.len();
            let mut ip = self.frames[frame_idx].ip;
            let lbase = self.frames[frame_idx].local_base;
            let llen = self.frames[frame_idx].local_len;
            let fn_id = self.frames[frame_idx].fn_idx.map(|i| i + 1).unwrap_or(0);

            let opt_fc = self.get_fast_chunk(&chunk);
            let is_profiled = self.profile.enabled;
            #[cfg(not(target_arch = "wasm32"))]
            let slice_t0 = if is_profiled {
                let now = Instant::now();
                self.profile.active_slice_t0 = Some(now);
                self.profile.active_slice_fid = fn_id;
                Some(now)
            } else {
                None
            };
            if is_profiled {
                self.profile.slice_sub_ns = 0;
            }

            let loop_res: Result<(), SpadeError> = (|| {
                if let Some(fc) = opt_fc {
                    if is_profiled {
                        self.run_fast_chunk_loop::<true>(&fc, &chunk, &mut ip, frame_idx, lbase, llen, code_len, fn_id)?;
                    } else {
                        self.run_fast_chunk_loop::<false>(&fc, &chunk, &mut ip, frame_idx, lbase, llen, code_len, fn_id)?;
                    }
                    if self.frames.len() != frame_idx + 1 || ip >= code_len {
                        return Ok(());
                    }
                    if fc.orig_to_fast.get(ip).copied().unwrap_or(usize::MAX) != usize::MAX {
                        return Ok(());
                    }
                }
                if !is_profiled {
                    loop {
                        if ip >= code_len {
                            self.frames[frame_idx].ip = ip;
                            return Ok(());
                        }
                        let op = &code[ip];
                        ip += 1;
                        if self.step_one(op, &chunk, &mut ip, frame_idx, lbase, llen, code_len)? {
                            return Ok(());
                        }
                    }
                } else {
                    loop {
                        if ip >= code_len {
                            self.frames[frame_idx].ip = ip;
                            return Ok(());
                        }
                        let op_ip = ip;
                        let op = &code[ip];
                        ip += 1;
                        let (b_idx, is_cold, _) = profile_classify(op);
                        let do_s = (self.profile.total_ops & PROF_SAMPLE_MASK) == 0;
                        let line = if do_s { chunk.source_map.get(op_ip).map(|sp| sp.line).unwrap_or(0) } else { 0 };
                        #[cfg(not(target_arch = "wasm32"))]
                        let t0 = if do_s { Some(Instant::now()) } else { None };
                        let done = self.step_one(op, &chunk, &mut ip, frame_idx, lbase, llen, code_len)?;
                        #[cfg(not(target_arch = "wasm32"))]
                        let dt_adj = t0.map(|s| (s.elapsed().as_nanos() as u64).saturating_sub(self.profile.clock_overhead_ns)).unwrap_or(0);
                        #[cfg(target_arch = "wasm32")]
                        let dt_adj = 0u64;
                        self.profile.record_unlowered_op(fn_id, b_idx, is_cold, do_s, line, dt_adj);
                        if done {
                            return Ok(());
                        }
                    }
                }
            })();

            #[cfg(not(target_arch = "wasm32"))]
            if slice_t0.is_some() {
                if let Some(st0) = self.profile.active_slice_t0.take() {
                    let slice_dt = st0.elapsed().as_nanos() as u64;
                    let self_dt = slice_dt.saturating_sub(self.profile.slice_sub_ns);
                    self.profile.add_fn_self_ns(fn_id, self_dt);
                }
            }

            if let Err(mut err) = loop_res {
                if err.span.is_none()
                    && let Some(sp) = chunk.source_map.get(ip.saturating_sub(1))
                    && sp.line > 0
                {
                    err.span = Some(crate::span::Span::new(sp.line, sp.col, 0, 1));
                }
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
                } else {
                    self.profile.slice_sub_ns = saved_sub;
                    return Err(err);
                }
            } else if self.frames.len() == frame_idx + 1 && self.frames[frame_idx].ip >= code_len {
                let mut finished = self.frames.pop().unwrap();
                self.local_stack.truncate(finished.local_base);
                for s in finished.scopes.drain(..) { self.recycle_scope(s); }
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
                if !finished.return_to_caller { break; }
            }
        }
        self.profile.slice_sub_ns = saved_sub;
        Ok(())
    }

    #[inline(never)]
    fn step_call(&mut self, op: &OpCode) -> Result<(), SpadeError> {
        match op {
            OpCode::Call0 => {
                let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[])?,
                    Value::Namespace(_) | Value::Class(_) | Value::Builtin(_) | Value::BoundMethod(_) => {
                        self.invoke_value(callee, Vec::new(), Vec::new())?;
                    }
                    scalar => self.stack.push(scalar),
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
    fn exec_return(&mut self, ret_type: Option<&ValueType>) -> Result<(), SpadeError> {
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
    #[inline(always)]
    fn step_one(
        &mut self,
        op: &OpCode,
        chunk: &Arc<Chunk>,
        ip: &mut usize,
        frame_idx: usize,
        lbase: usize,
        llen: usize,
        code_len: usize,
    ) -> Result<bool, SpadeError> {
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
                        OpCode::LoadVar(name) => {
                            if frame_idx == 0 && self.frames[0].scopes.len() == 1 {
                                let ci = *ip - 1;
                                let cached = self.frames[0].var_cache.get(ci).copied().unwrap_or(usize::MAX);
                                let vars = &self.frames[0].scopes[0].vars;
                                if cached != usize::MAX
                                    && let Some((k, slot)) = vars.get(cached)
                                    && k == name
                                {
                                    if self.profile.enabled { self.profile.record_var(name, true); }
                                    self.stack.push(slot.value.clone());
                                    return Ok(false);
                                }
                                if cached != usize::MAX && (cached & (1usize << (usize::BITS - 1))) != 0 && vars.is_empty() {
                                    if self.profile.enabled { self.profile.record_var(name, true); }
                                    self.stack.push(Value::Function(cached & !(1usize << (usize::BITS - 1))));
                                    return Ok(false);
                                }
                                if let Some(pos) = vars.iter().rposition(|(k, _)| k == name) {
                                    let val = vars[pos].1.value.clone();
                                    if ci < self.frames[0].var_cache.len() {
                                        self.frames[0].var_cache[ci] = pos;
                                    }
                                    if self.profile.enabled { self.profile.record_var(name, true); }
                                    self.stack.push(val);
                                    return Ok(false);
                                }
                            }
                            if self.profile.enabled { self.profile.record_var(name, false); }
                            let val = self.resolve_var(name)?;
                            if frame_idx == 0 && self.frames[0].scopes.len() == 1 && self.frames[0].scopes[0].vars.is_empty()
                                && let Value::Function(fi) = val
                            {
                                let ci = *ip - 1;
                                if ci < self.frames[0].var_cache.len() {
                                    self.frames[0].var_cache[ci] = fi | (1usize << (usize::BITS - 1));
                                }
                            }
                            self.stack.push(val);
                        }
                        OpCode::StoreVar(name) => {
                            let val = self.pop_val()?;
                            if frame_idx == 0 && !self.has_api_vars && self.frames[0].scopes.len() == 1 {
                                let ci = *ip - 1;
                                let cached = self.frames[0].var_cache.get(ci).copied().unwrap_or(usize::MAX);
                                let f0 = &mut self.frames[0];
                                let vars = &mut f0.scopes[0].vars;
                                if cached != usize::MAX
                                    && let Some((k, slot)) = vars.get_mut(cached)
                                    && k == name
                                {
                                    assign_slot(name, slot, val)?;
                                    if self.profile.enabled { self.profile.record_var(name, true); }
                                    return Ok(false);
                                }
                                if let Some(pos) = vars.iter().rposition(|(k, _)| k == name) {
                                    if ci < f0.var_cache.len() {
                                        f0.var_cache[ci] = pos;
                                    }
                                    assign_slot(name, &mut vars[pos].1, val)?;
                                    if self.profile.enabled { self.profile.record_var(name, true); }
                                    return Ok(false);
                                }
                            }
                            if self.profile.enabled { self.profile.record_var(name, false); }
                            if self.has_api_vars && let Ok(mut st) = self.api_state.lock() && st.vars.contains_key(name) {
                                st.vars.insert(name.clone(), val.to_spade_string());
                            }
                            self.store_var(name, val)?;
                        }
                        OpCode::LoadLocal(slot) => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let val = self.local_stack[lbase + *slot].value.clone();
                            self.stack.push(val);
                        }
                        OpCode::DeclareLocal { slot, locked, forced_type } => {
                            if *slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let value = self.pop_val()?;
                            if let Some(ft) = forced_type && !value.matches_type(ft) {
                                return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                            }
                            let s = &mut self.local_stack[lbase + *slot];
                            s.value = value; s.locked = *locked; s.forced_type = forced_type.clone();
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
                                    let val = list.borrow().get_checked(*idx)?;
                                    self.stack.push(val);
                                    None
                                } else { Some((a.clone(), b.clone())) }
                            };
                            if let Some((callee, arg0)) = fallback {
                                self.frames[frame_idx].ip = *ip;
                                match callee {
                                    Value::Function(fn_idx) => { self.invoke_fn_slice(fn_idx, &[arg0])?; return Ok(true); }
                                    other => {
                                        self.invoke_value(other, vec![arg0], Vec::new())?;
                                        if self.frames.len() != frame_idx + 1 { return Ok(true); }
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
                                    let val = list.borrow().get_checked(idx)?;
                                    self.stack.push(val);
                                    None
                                } else { Some((a.clone(), b.clone())) }
                            };
                            if let Some((callee, bval)) = fallback {
                                self.binary_add_vals(bval, Value::Int(*delta))?;
                                let arg0 = self.pop_val()?;
                                self.frames[frame_idx].ip = *ip;
                                match callee {
                                    Value::Function(fn_idx) => { self.invoke_fn_slice(fn_idx, &[arg0])?; return Ok(true); }
                                    other => {
                                        self.invoke_value(other, vec![arg0], Vec::new())?;
                                        if self.frames.len() != frame_idx + 1 { return Ok(true); }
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
                                    list.borrow_mut().set_checked(idx, val)?;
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
                                *ip = *target;
                            }
                        }
                        OpCode::SetIndex => {
                            if self.profile.enabled { self.profile.list_ops += 1; }
                            let val = self.pop_val()?; let idx = self.pop_val()?; let obj = self.pop_val()?;
                            match (obj, idx) {
                                (Value::List(list), Value::Int(i)) => {
                                    list.borrow_mut().set_checked(i, val)?;
                                }
                                (Value::Dic(dic), key) => {
                                    let ks = key.to_spade_string(); let mut d = dic.borrow_mut();
                                    if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                                }
                                (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                            }
                        }
                        OpCode::Add => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => {
                                    let r = x.checked_add(*y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?;
                                    self.stack[slen - 2] = Value::Int(r);
                                    self.stack.pop();
                                }
                                (Value::Float(x), Value::Float(y)) => {
                                    let r = *x + *y;
                                    self.stack[slen - 2] = Value::Float(r);
                                    self.stack.pop();
                                }
                                _ => {
                                    let b = self.stack.pop().unwrap();
                                    let a = self.stack.pop().unwrap();
                                    self.binary_add_vals(a, b)?;
                                }
                            }
                        }
                        OpCode::Sub => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => {
                                    let r = x.checked_sub(*y).ok_or_else(|| SpadeError::runtime("Integer overflow in '-'"))?;
                                    self.stack[slen - 2] = Value::Int(r);
                                    self.stack.pop();
                                }
                                (Value::Float(x), Value::Float(y)) => {
                                    let r = *x - *y;
                                    self.stack[slen - 2] = Value::Float(r);
                                    self.stack.pop();
                                }
                                _ => {
                                    let b = self.stack.pop().unwrap();
                                    let a = self.stack.pop().unwrap();
                                    self.binary_num_vals(a, b, i64::checked_sub, |x, y| x - y)?;
                                }
                            }
                        }
                        OpCode::Mul => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => {
                                    let r = x.checked_mul(*y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?;
                                    self.stack[slen - 2] = Value::Int(r);
                                    self.stack.pop();
                                }
                                (Value::Float(x), Value::Float(y)) => {
                                    let r = *x * *y;
                                    self.stack[slen - 2] = Value::Float(r);
                                    self.stack.pop();
                                }
                                _ => {
                                    let b = self.stack.pop().unwrap();
                                    let a = self.stack.pop().unwrap();
                                    match (a, b) {
                                        (Value::Str(s), Value::Int(n)) | (Value::Int(n), Value::Str(s)) => {
                                            self.stack.push(Value::Str(Rc::new(s.repeat(n.max(0) as usize))));
                                        }
                                        (a, b) => self.binary_num_vals(a, b, i64::checked_mul, |x, y| x * y)?,
                                    }
                                }
                            }
                        }
                        OpCode::Div => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => {
                                    if *y == 0 { return Err(SpadeError::runtime("Division by zero")); }
                                    let r = x.checked_div(*y).ok_or_else(|| SpadeError::runtime("Integer overflow in '/'"))?;
                                    self.stack[slen - 2] = Value::Int(r);
                                    self.stack.pop();
                                }
                                (Value::Float(x), Value::Float(y)) => {
                                    let r = *x / *y;
                                    self.stack[slen - 2] = Value::Float(r);
                                    self.stack.pop();
                                }
                                _ => self.binary_div()?,
                            }
                        }
                        OpCode::Mod => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => {
                                    if *y == 0 { return Err(SpadeError::runtime("Modulo by zero")); }
                                    let r = x.checked_rem(*y).ok_or_else(|| SpadeError::runtime("Integer overflow in '%'"))?;
                                    self.stack[slen - 2] = Value::Int(r);
                                    self.stack.pop();
                                }
                                (Value::Float(x), Value::Float(y)) => {
                                    let r = *x % *y;
                                    self.stack[slen - 2] = Value::Float(r);
                                    self.stack.pop();
                                }
                                _ => self.binary_mod()?,
                            }
                        }
                        OpCode::And => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Bool(x), Value::Bool(y)) => *x && *y,
                                (a, b) => a.is_truthy() && b.is_truthy(),
                            };
                            self.stack[slen - 2] = Value::Bool(r);
                            self.stack.pop();
                        }
                        OpCode::Or => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Bool(x), Value::Bool(y)) => *x || *y,
                                (a, b) => a.is_truthy() || b.is_truthy(),
                            };
                            self.stack[slen - 2] = Value::Bool(r);
                            self.stack.pop();
                        }
                        OpCode::Not => {
                            let Some(top) = self.stack.last_mut() else { return Err(SpadeError::runtime("VM stack underflow")); };
                            let r = match &*top { Value::Bool(b) => !*b, o => !o.is_truthy() };
                            *top = Value::Bool(r);
                        }
                        OpCode::Neg => {
                            let Some(top) = self.stack.last_mut() else { return Err(SpadeError::runtime("VM stack underflow")); };
                            match top {
                                Value::Int(i) => *top = Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?),
                                Value::Float(f) => *top = Value::Float(-*f),
                                o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
                            }
                        }
                        OpCode::Eq => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => *x == *y,
                                (Value::Float(x), Value::Float(y)) => *x == *y,
                                (a, b) => a.spade_eq(b),
                            };
                            self.stack[slen - 2] = Value::Bool(r);
                            self.stack.pop();
                        }
                        OpCode::Neq => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            let r = match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => *x != *y,
                                (Value::Float(x), Value::Float(y)) => *x != *y,
                                (a, b) => !a.spade_eq(b),
                            };
                            self.stack[slen - 2] = Value::Bool(r);
                            self.stack.pop();
                        }
                        OpCode::Lt => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => { let r = *x < *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                (Value::Float(x), Value::Float(y)) => { let r = *x < *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                _ => { let b = self.stack.pop().unwrap(); let a = self.stack.pop().unwrap(); self.binary_cmp_vals(a, b, |x, y| x < y, |x, y| x < y)?; }
                            }
                        }
                        OpCode::Gt => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => { let r = *x > *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                (Value::Float(x), Value::Float(y)) => { let r = *x > *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                _ => { let b = self.stack.pop().unwrap(); let a = self.stack.pop().unwrap(); self.binary_cmp_vals(a, b, |x, y| x > y, |x, y| x > y)?; }
                            }
                        }
                        OpCode::Lte => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => { let r = *x <= *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                (Value::Float(x), Value::Float(y)) => { let r = *x <= *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                _ => { let b = self.stack.pop().unwrap(); let a = self.stack.pop().unwrap(); self.binary_cmp_vals(a, b, |x, y| x <= y, |x, y| x <= y)?; }
                            }
                        }
                        OpCode::Gte => {
                            let slen = self.stack.len();
                            if slen < 2 { return Err(SpadeError::runtime("VM stack underflow")); }
                            match (&self.stack[slen - 2], &self.stack[slen - 1]) {
                                (Value::Int(x), Value::Int(y)) => { let r = *x >= *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                (Value::Float(x), Value::Float(y)) => { let r = *x >= *y; self.stack[slen - 2] = Value::Bool(r); self.stack.pop(); }
                                _ => { let b = self.stack.pop().unwrap(); let a = self.stack.pop().unwrap(); self.binary_cmp_vals(a, b, |x, y| x >= y, |x, y| x >= y)?; }
                            }
                        }
                        OpCode::Jump(target) => {
                            if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                            *ip = *target;
                        }
                        OpCode::JumpIfFalse(target) => {
                            let cond = self.pop_val()?;
                            let truthy = match &cond { Value::Bool(b) => *b, Value::Int(i) => *i != 0, _ => cond.is_truthy() };
                            if !truthy {
                                if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                                *ip = *target;
                            }
                        }
                        OpCode::Pop => { self.stack.pop(); }
                        OpCode::Call1 => {
                            let a0 = self.pop_val()?;
                            let callee = self.pop_val()?;
                            match (callee, a0) {
                                (Value::List(list), Value::Int(idx)) => {
                                    let val = list.borrow().get_checked(idx)?;
                                    self.stack.push(val);
                                }
                                (Value::Function(fn_idx), arg0) => {
                                    self.frames[frame_idx].ip = *ip;
                                    self.invoke_fn_slice(fn_idx, &[arg0])?;
                                    return Ok(true);
                                }
                                (other, arg0) => {
                                    self.frames[frame_idx].ip = *ip;
                                    self.invoke_value(other, vec![arg0], Vec::new())?;
                                    if self.frames.len() != frame_idx + 1 { return Ok(true); }
                                }
                            }
                        }
                        OpCode::Call0 | OpCode::Call2 | OpCode::Call { .. } => {
                            self.frames[frame_idx].ip = *ip;
                            self.step_call(op)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(true); }
                        }
                        OpCode::Return(ret_type) => {
                            self.frames[frame_idx].ip = *ip;
                            self.exec_return(ret_type.as_ref())?;
                            return Ok(true);
                        }
                        OpCode::Halt => {
                            self.frames[frame_idx].ip = *ip;
                            if let Some(mut f) = self.frames.pop() {
                                self.local_stack.truncate(f.local_base);
                                for s in f.scopes.drain(..) { self.recycle_scope(s); }
                            }
                            return Ok(true);
                        }
                        _ => {
                            self.frames[frame_idx].ip = *ip;
                            self.step_cold(op, &chunk)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(true); }
                            *ip = self.frames[frame_idx].ip;
                        }
        }
        Ok(false)
    }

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
                if let Some(ft) = forced_type && !value.matches_type(ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch for '{name}': expected {ft:?}, got {}", value.type_name())));
                }
                if *visibility == Visibility::Global {
                    self.has_api_vars = true;
                    if let Ok(mut st) = self.api_state.lock() {
                        st.vars.insert(name.clone(), value.to_spade_string());
                    }
                }
                self.declare_var_slot(name.clone(), VarSlot { value, locked: *locked, visibility: *visibility, forced_type: forced_type.clone() });
            }
            OpCode::StoreVar(name) => {
                let val = self.pop_val()?;
                if self.has_api_vars && let Ok(mut st) = self.api_state.lock() && st.vars.contains_key(name) {
                    st.vars.insert(name.clone(), val.to_spade_string());
                }
                self.store_var(name, val)?;
            }
            OpCode::LockVar(name) => self.lock_var(name)?,
            OpCode::BindLabelAlias { label, target } => {
                if let Value::Function(fn_idx) = self.resolve_var(target)? {
                    let ns = self.gc.alloc_namespace(NamespaceData::plain(HashMap::new(), Some(fn_idx)));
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
                        let ns = self.gc.alloc_namespace(NamespaceData::plain(members, None));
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
            OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, target)?); }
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
            OpCode::RandomRange { has_seed } => {
                let seed_opt = if *has_seed { Some(as_int(&self.pop_val()?)?) } else { None };
                let max_val = self.pop_val()?; let min_val = self.pop_val()?;
                if let Some(sv) = seed_opt { self.rng_state = (sv as u64) ^ 0x9E37_79B9_7F4A_7C15; }
                match (&min_val, &max_val) {
                    (Value::Str(a), Value::Str(b)) => {
                        let ca = a.chars().next().unwrap_or('a') as i64;
                        let cb = b.chars().next().unwrap_or('z') as i64;
                        let (lo, hi) = if ca <= cb { (ca, cb) } else { (cb, ca) };
                        let r = random_int_inclusive(&mut self.rng_state, lo, hi)?;
                        let ch = char::from_u32(r as u32).unwrap_or('a');
                        self.stack.push(Value::Str(Rc::new(ch.to_string())));
                    }
                    _ => {
                        let min = as_int(&min_val)?; let max = as_int(&max_val)?;
                        self.stack.push(Value::Int(random_int_inclusive(&mut self.rng_state, min, max)?));
                    }
                }
            }
            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                let off = self.timer_offsets.get(&id).copied().unwrap_or(0.0);
                let el = self.timers.get(&id).map(|t| t.elapsed_secs()).unwrap_or(0.0);
                self.stack.push(Value::Float(off + el));
            }
            OpCode::TimerCmd(action) => {
                let id = self.pop_val()?.to_spade_string();
                match action.as_str() {
                    "start" => { self.timers.insert(id, TimerStamp::now()); }
                    "clear" | "reset" | "stop" => { self.timers.remove(&id); self.timer_offsets.remove(&id); }
                    other => return Err(SpadeError::runtime(format!("Unknown timer action '{other}'"))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::KeyQuery(query) => { let key = self.pop_val()?.to_spade_string(); let r = self.host.get().query_key(&key, query); self.stack.push(Value::Bool(r)); }
            OpCode::MouseQuery(axis) => { let v = self.host.get().query_mouse(axis); self.stack.push(Value::Int(v)); }
            OpCode::SubfunctionName => {
                let sf = self.resolve_var("subfunction").unwrap_or(Value::Null);
                self.stack.push(sf);
            }
            OpCode::LoadLabelRoot => {
                let mut members = HashMap::new();
                for (k, entry) in &self.labels {
                    let v = match entry { LabelEntry::Namespace(ns) => Value::Namespace(Rc::clone(ns)), LabelEntry::Alias(t) => self.resolve_var(t).unwrap_or(Value::Null) };
                    members.insert(k.clone(), v);
                }
                for (k, slot) in &self.public_vars { members.entry(k.clone()).or_insert_with(|| slot.value.clone()); }
                for (k, slot) in &self.global_vars { members.entry(k.clone()).or_insert_with(|| slot.value.clone()); }
                let ns = self.gc.alloc_namespace(NamespaceData::plain(members, None));
                self.stack.push(Value::Namespace(ns));
            }
            OpCode::LoadApiRoot => {
                let mut members = HashMap::new();
                for (k, ns) in &self.api_namespaces {
                    members.insert(k.clone(), Value::Namespace(Rc::clone(ns)));
                }
                let cur_ns = self.gc.alloc_namespace(NamespaceData::plain(
                    HashMap::from([
                        ("passkey".into(), Value::Builtin(BuiltinKind::ApiPasskey)),
                        ("serve".into(), Value::Builtin(BuiltinKind::ApiServe)),
                        ("stop".into(), Value::Builtin(BuiltinKind::ApiStop)),
                    ]),
                    None,
                ));
                members.insert("current".into(), Value::Namespace(cur_ns));
                let root_ns = self.gc.alloc_namespace(NamespaceData::plain(members, None));
                self.stack.push(Value::Namespace(root_ns));
            }
            OpCode::ApiConnect { target, alias } => self.exec_api_connect(target, alias.as_deref())?,
            OpCode::DeclareRename { old_name, new_name } => self.exec_declare_rename(old_name, new_name)?,
            OpCode::FindOp => {
                let hay = self.pop_val()?;
                let needle = self.pop_val()?;
                let pos = match (&hay, &needle) {
                    (Value::Str(s), Value::Str(n)) => s.find(n.as_str()).map(|bidx| s[..bidx].chars().count() as i64 + 1).unwrap_or(-1),
                    (Value::Str(s), other) => {
                        let ns = other.to_spade_string();
                        s.find(&ns).map(|bidx| s[..bidx].chars().count() as i64 + 1).unwrap_or(-1)
                    }
                    (Value::List(l), val) => l.borrow().find_pos_eq(val).map(|i| i as i64 + 1).unwrap_or(-1),
                    (other, _) => return Err(SpadeError::runtime(format!("Cannot use 'find ... in' on {}", other.type_name()))),
                };
                self.stack.push(Value::Int(pos));
            }
            OpCode::SeparateOp => {
                let end = as_int(&self.pop_val()?)?;
                let start = as_int(&self.pop_val()?)?;
                let target = self.pop_val()?;
                if start < 1 || end < start { return Err(SpadeError::runtime(format!("Invalid range {start} to {end}"))); }
                match target {
                    Value::Str(s) => {
                        let sub: String = s.chars().skip((start - 1) as usize).take((end - start + 1) as usize).collect();
                        self.stack.push(Value::Str(Rc::new(sub)));
                    }
                    Value::List(l) => {
                        let slice: Vec<Value> = l.borrow().slice_cloned((start - 1) as usize, (end - start + 1) as usize);
                        self.stack.push(self.gc.alloc_list(slice));
                    }
                    other => return Err(SpadeError::runtime(format!("Cannot separate {}", other.type_name()))),
                }
            }
            OpCode::MakeRange => {
                let end = as_int(&self.pop_val()?)?;
                let start = as_int(&self.pop_val()?)?;
                self.stack.push(Value::Range(start, end));
            }
            OpCode::TypeOfOp => {
                let v = self.pop_val()?;
                self.stack.push(Value::Str(Rc::new(v.type_name().to_string())));
            }
            OpCode::WriteColored => {
                let col_v = self.pop_val()?;
                let msg_v = self.pop_val()?;
                let msg = msg_v.to_spade_string();
                let ansi = color_to_ansi(&col_v);
                let formatted = if ansi.is_empty() { msg.clone() } else { format!("{ansi}{msg}\x1b[0m") };
                self.record_output(&formatted);
                if let Some(frame) = self.frames.last_mut() && let Some(scope) = frame.scopes.last_mut() {
                    scope.last_write = Some(Value::Str(Rc::new(msg.clone())));
                }
                self.stack.push(Value::Str(Rc::new(msg)));
            }
            OpCode::VarInsert(vname) => {
                let ins = self.pop_val()?;
                let cur = self.resolve_var(vname)?;
                match cur {
                    Value::Str(s) => {
                        let updated = Value::Str(Rc::new(format!("{s}{}", ins.to_spade_string())));
                        self.store_var(vname, updated)?;
                    }
                    Value::List(l) => l.borrow_mut().push(ins),
                    other => return Err(SpadeError::runtime(format!("var.insert not supported on {}", other.type_name()))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::VarOverwrite(vname) => {
                let new_v = self.pop_val()?;
                let pat_v = self.pop_val()?;
                let cur = self.resolve_var(vname)?;
                match (cur, pat_v) {
                    (Value::Str(s), Value::Range(start, end)) => {
                        if start < 1 || end < start { return Err(SpadeError::runtime(format!("Invalid range {start} to {end}"))); }
                        let chars: Vec<char> = s.chars().collect();
                        let s0 = ((start - 1) as usize).min(chars.len());
                        let e0 = (end as usize).min(chars.len());
                        let mut out: String = chars[..s0].iter().collect();
                        out.push_str(&new_v.to_spade_string());
                        out.extend(chars[e0..].iter());
                        self.store_var(vname, Value::Str(Rc::new(out)))?;
                    }
                    (Value::Str(s), old) => {
                        let old_s = old.to_spade_string();
                        let new_s = new_v.to_spade_string();
                        let out = if old_s.is_empty() { new_s } else { s.replacen(&old_s, &new_s, 1) };
                        self.store_var(vname, Value::Str(Rc::new(out)))?;
                    }
                    (Value::List(l), Value::Range(start, end)) => {
                        if start < 1 || end < start { return Err(SpadeError::runtime(format!("Invalid range {start} to {end}"))); }
                        let mut vec = l.borrow_mut();
                        let s0 = ((start - 1) as usize).min(vec.len());
                        let e0 = (end as usize).min(vec.len());
                        vec.as_mixed_mut().splice(s0..e0, std::iter::once(new_v));
                    }
                    (Value::List(l), old) => {
                        let mut vec = l.borrow_mut();
                        { let m = vec.as_mixed_mut(); if let Some(pos) = m.iter().position(|x| x.spade_eq(&old)) { m[pos] = new_v; } }
                    }
                    (other, _) => return Err(SpadeError::runtime(format!("var.overwrite not supported on {}", other.type_name()))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::AttachBlock { ev_idx } => {
                self.pending_block_ev = Some(*ev_idx);
            }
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
                        .filter(|sp| sp.line > target_line || (sp.line == target_line && sp.col >= target_col))
                        .min_by_key(|sp| (sp.line, sp.col, sp.ip))
                        .or_else(|| chunk.source_map.iter().filter(|sp| sp.line >= target_line).min_by_key(|sp| (sp.line, sp.col, sp.ip)))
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
            OpCode::Pow => {
                let b = self.pop_val()?; let a = self.pop_val()?;
                let res = match (a, b) {
                    (Value::Int(x), Value::Int(y)) if y >= 0 => Value::Int(x.saturating_pow(y as u32)),
                    (x, y) => Value::Float(as_float(&x)?.powf(as_float(&y)?)),
                };
                self.stack.push(res);
            }
            OpCode::In | OpCode::NotIn => {
                let col = self.pop_val()?; let item = self.pop_val()?;
                let found = match col {
                    Value::List(l) => l.borrow().find_pos_eq(&item).is_some(),
                    Value::Dic(d) => { let k = item.to_spade_string(); d.borrow().iter().any(|(dk, _)| dk == &k) }
                    Value::Str(s) => s.contains(&item.to_spade_string()),
                    other => return Err(SpadeError::runtime(format!("'in' not supported for {}", other.type_name()))),
                };
                self.stack.push(Value::Bool(if matches!(op, OpCode::NotIn) { !found } else { found }));
            }
            OpCode::GetFieldSafe(field) => {
                let obj = self.pop_val()?;
                if matches!(obj, Value::Null) { self.stack.push(Value::Null); }
                else { let v = self.get_field(obj, field)?; self.stack.push(v); }
            }
            OpCode::Assert => {
                let msg = self.pop_val()?.to_spade_string();
                let cond = self.pop_val()?;
                if !cond.is_truthy() { return Err(SpadeError::runtime(format!("Assertion failed: {msg}"))); }
            }
            OpCode::Dbg { line, col } => {
                let val = self.pop_val()?;
                let msg = format!("[line {line}:{col}] dbg = {}", val.to_spade_string());
                self.record_output(&msg);
                self.stack.push(val);
            }
            OpCode::Import(m) => self.exec_import(m, None)?,
            OpCode::ImportAs { module, alias } => self.exec_import(module, alias.as_deref())?,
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
        if let Some(ns) = self.api_namespaces.get(name) { return Ok(Value::Namespace(Rc::clone(ns))); }
        if name == "timer" {
            return Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("set".into(), Value::Builtin(BuiltinKind::TimerSet)), ("clear".into(), Value::Builtin(BuiltinKind::TimerClear))]),
                None,
            )))));
        }
        if name == "terminal" {
            let get_shell_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalGetCurrentShell))]), None,
            )));
            let get_close_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalGetCloseShell))]), None,
            )));
            let get_out_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalGetOutputShell))]), None,
            )));
            let get_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([
                    ("WindowSize".into(), Value::Builtin(BuiltinKind::TerminalGetWindowSize)),
                    ("LineLength".into(), Value::Builtin(BuiltinKind::TerminalGetLineLength)),
                    ("LineText".into(), Value::Builtin(BuiltinKind::TerminalGetLineText)),
                    ("current".into(), Value::Namespace(get_shell_ns)),
                    ("close".into(), Value::Namespace(get_close_ns)),
                    ("output".into(), Value::Namespace(get_out_ns)),
                ]),
                None,
            )));
            let set_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("WindowSize".into(), Value::Builtin(BuiltinKind::TerminalSetWindowSize))]), None,
            )));
            let run_ns = Rc::new(RefCell::new(NamespaceData {
                members: HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalRunShell))]),
                callable_func: None,
                callable_method: Some((Box::new(Value::Null), BuiltinKind::TerminalRun)),
            }));
            let close_cur_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalCloseCurrentShell))]), None,
            )));
            let close_ns = Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([("current".into(), Value::Namespace(close_cur_ns))]), None,
            )));
            let cmd_ns = Rc::new(RefCell::new(NamespaceData {
                members: HashMap::from([("shell".into(), Value::Builtin(BuiltinKind::TerminalCommandShell))]),
                callable_func: None,
                callable_method: Some((Box::new(Value::Null), BuiltinKind::TerminalCommand)),
            }));
            return Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData::plain(
                HashMap::from([
                    ("file".into(), Value::Builtin(BuiltinKind::TerminalFile)),
                    ("command".into(), Value::Namespace(cmd_ns)),
                    ("run".into(), Value::Namespace(run_ns)),
                    ("get".into(), Value::Namespace(get_ns)),
                    ("set".into(), Value::Namespace(set_ns)),
                    ("close".into(), Value::Namespace(close_ns)),
                ]),
                None,
            )))));
        }
        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }
        if let Some(c) = crate::commands::lookup_command(name) { return Ok(Value::Builtin(BuiltinKind::Custom(c.name))); }
        let ns_members = crate::commands::namespace_members(name);
        if !ns_members.is_empty() {
            let mut map = HashMap::new();
            for (m, full) in ns_members { map.insert(m.to_string(), Value::Builtin(BuiltinKind::Custom(full))); }
            return Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData::plain(map, None)))));
        }
        if self.host.get().has_native() {
            if name.starts_with("__native_") { return Ok(Value::NativeCallable(Rc::new(name.to_string()))); }
            if name == "GD" || name == "Godot" { return Ok(Value::NativeNamespace(Rc::new(name.to_string()))); }
        }
        Err(SpadeError::runtime(format!("Undefined identifier '{name}'")))
    }

    fn exec_declare_rename(&mut self, old_name: &str, new_name: &str) -> Result<(), SpadeError> {
        let mut found: Option<VarSlot> = None;
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.remove(old_name) { found = Some(slot); break; }
            }
        }
        if found.is_none() { found = self.public_vars.remove(old_name); }
        if found.is_none() { found = self.global_vars.remove(old_name); }
        let slot = found.ok_or_else(|| SpadeError::runtime(format!("declare[]: '{old_name}' is not defined")))?;
        self.declare_var_slot(new_name.to_string(), slot);
        Ok(())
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
            Value::Namespace(ns) => {
                let b = ns.borrow();
                if let Some(v) = b.members.get(field) {
                    return Ok(v.clone());
                }
                if let Some(Value::Int(lib_id)) = b.members.get("__plugin_lib_id") {
                    return Ok(Value::BoundMethod(Rc::new((
                        Value::List(Rc::new(RefCell::new(ListData::Mixed(vec![
                            Value::Int(*lib_id),
                            Value::Str(Rc::new(field.to_string())),
                        ])))),
                        MethodTarget::Builtin(BuiltinKind::Custom("plugin.call_direct")),
                    ))));
                }
                Err(SpadeError::runtime(format!("Namespace has no member '{field}'")))
            }
            Value::Object(ref inst) => {
                let b = inst.borrow();
                if let Some(v) = b.fields.get(field) { return Ok(v.clone()); }
                let cls = self.module.classes.get(b.class_idx).ok_or_else(|| SpadeError::runtime("Invalid class index"))?;
                if let Some((_, fn_idx)) = cls.methods.iter().find(|(m, _)| m == field) {
                    return Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::UserFunc(*fn_idx)))));
                }
                Err(SpadeError::runtime(format!("Class '{}' has no field/method '{field}'", cls.name)))
            }
            Value::NativeNamespace(ns) => Ok(Value::NativeCallable(Rc::new(format!("{ns}.{field}")))),
            Value::List(ref list_rc) => {
                if matches!(field, "Count" | "count") {
                    return Ok(Value::Int(list_rc.borrow().len() as i64));
                }
                if field.len() >= 2 && field.len() <= 3 && field.chars().all(|c| matches!(c, 'x' | 'y' | 'z' | 'X' | 'Y' | 'Z')) {
                    let ld = list_rc.borrow();
                    let mut out = Vec::with_capacity(field.len());
                    for ch in field.chars() {
                        let idx = match ch { 'x' | 'X' => 0, 'y' | 'Y' => 1, _ => 2 };
                        out.push(ld.get_checked(idx)?);
                    }
                    return Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(out)))));
                }
                if field == "list" {
                    let members = HashMap::from([
                        ("add".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::ListAdd))))),
                        ("append".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::ListAdd))))),
                        ("insert".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::List1BasedInsert))))),
                        ("remove".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::List1BasedRemove))))),
                        ("pop".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::ListPop))))),
                        ("clear".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::ListClear))))),
                        ("sort".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::ListSort))))),
                        ("len".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::Len))))),
                    ]);
                    return Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData {
                        members,
                        callable_func: None,
                        callable_method: Some((Box::new(obj), BuiltinKind::List1BasedGet)),
                    }))));
                }
                let kind = match field {
                    "add" | "append" | "Add" | "Append" | "Push" | "push" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,
                    "Contains" | "contains" => BuiltinKind::ListContains,
                    "RemoveAt" | "remove_at" => BuiltinKind::ListRemove,
                    "Sort" => BuiltinKind::ListSort, "Clear" => BuiltinKind::ListClear, "Len" => BuiltinKind::Len,
                    "remove" => BuiltinKind::ListRemove, "clear" => BuiltinKind::ListClear,
                    "sort" => BuiltinKind::ListSort, "len" | "length" => BuiltinKind::Len,
                    "insert" => BuiltinKind::List1BasedInsert,
                    "Filter" | "filter" => BuiltinKind::ListFilter,
                    "Map" | "map" => BuiltinKind::ListMap,
                    _ => {
                    let custom_cmd = format!("list.{field}");
                    if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                        return Ok(Value::BoundMethod(Rc::new((
                            obj,
                            MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                        ))));
                    }
                    return Err(SpadeError::runtime(format!("List has no method '{field}'")));
                }
                };
                Ok(Value::BoundMethod(Rc::new((obj, MethodTarget::Builtin(kind)))))
            }
            Value::Dic(ref d) => match field {
                "dic" => {
                    let members = HashMap::from([
                        ("add".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicAdd))))),
                        ("remove".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicRemove))))),
                        ("overwrite".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicOverwrite))))),
                        ("order".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicOrder))))),
                        ("keys".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicKeys))))),
                        ("has".into(), Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicHas))))),
                    ]);
                    Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData {
                        members,
                        callable_func: None,
                        callable_method: Some((Box::new(obj), BuiltinKind::Dic1BasedGet)),
                    }))))
                }
                "keys" | "Keys" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicKeys))))),
                "values" | "Values" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicValues))))),
                "remove" | "Remove" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicRemove))))),
                "ContainsKey" | "contains_key" | "Has" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicHas))))),
                "Count" | "count" => Ok(Value::Int(d.borrow().len() as i64)),
                "has" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicHas))))),
                _ => {
                if let Some((_, v)) = d.borrow().iter().find(|(k, _)| k == field) {
                    return Ok(v.clone());
                }
                let custom_cmd = format!("dic.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Dic has no key '{field}'")))
            }
            },
            Value::Str(ref s) => match field {
                "Count" | "count" => Ok(Value::Int(s.chars().count() as i64)),
                "Len" | "len" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::Len))))),
                "Split" | "split" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrSplit))))),
                "Trim" | "trim" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrTrim))))),
                "Contains" | "contains" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrContains))))),
                "Replace" | "replace" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrReplace))))),
                "ToInt" | "to_int" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrToInt))))),
                "ToFloat" | "to_float" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrToFloat))))),
                "Upper" | "upper" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrUpper))))),
                "Lower" | "lower" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrLower))))),
                _ => {
                let custom_cmd = format!("str.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Str has no method '{field}'")))
            }
            },
                        Value::Int(_) => {
                let custom_cmd = format!("int.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Int has no method '{field}'")))
            }
            Value::Float(_) => {
                let custom_cmd = format!("float.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Float has no method '{field}'")))
            }
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),
        }
    }

    fn invoke_value(&mut self, callee: Value, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        let attached_ev = self.pending_block_ev.take();
        match callee {
            Value::Function(fn_idx) => {
                if let Some(ev_idx) = attached_ev {
                    self.invoke_function(fn_idx, pos_args, named_args)?;
                    let _ = ev_idx;
                    return Ok(());
                }
                self.invoke_function(fn_idx, pos_args, named_args)
            }
            Value::Namespace(ns) => {
                let (fn_idx, cm) = {
                    let b = ns.borrow();
                    (b.callable_func, b.callable_method.clone())
                };
                if let Some((recv, kind)) = cm {
                    #[cfg(not(target_arch = "wasm32"))]
                    let bname = if self.profile.enabled { Some(format!("{kind:?}")) } else { None };
                    #[cfg(not(target_arch = "wasm32"))]
                    let bt0 = if self.profile.enabled { Some(Instant::now()) } else { None };
                    let r = self.invoke_builtin(kind, Some(*recv), pos_args, named_args)?;
                    #[cfg(not(target_arch = "wasm32"))]
                    if let (Some(t0), Some(nm)) = (bt0, bname.as_deref()) {
                        self.profile.record_builtin(nm, t0.elapsed().as_nanos() as u64);
                    }
                    self.stack.push(r);
                    return Ok(());
                }
                if let Some(idx) = fn_idx {
                    return self.invoke_function(idx, pos_args, named_args);
                }
                if let Some(ev_idx) = attached_ev {
                    self.invoke_event(ev_idx)?;
                    self.stack.push(Value::Null);
                    return Ok(());
                }
                Err(SpadeError::runtime("Namespace label is not callable"))
            }
            Value::Class(cls_idx) => self.instantiate_class(cls_idx, pos_args),
            Value::Set(set_idx) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("set[key] expects 1 argument")); }
                let res = self.invoke_set(set_idx, pos_args.into_iter().next().unwrap())?;
                self.stack.push(res); Ok(())
            }
            Value::NativeCallable(cname) => {
                if let Some(res) = self.host.get_mut().call_native(&cname, &pos_args) {
                    let v = res?;
                    self.stack.push(v);
                    Ok(())
                } else {
                    Err(SpadeError::runtime(format!("Native function '{cname}' has no registered host handler")))
                }
            }
            Value::Builtin(kind) => {
                #[cfg(not(target_arch = "wasm32"))]
                    let bname = if self.profile.enabled { Some(format!("{kind:?}")) } else { None };
                #[cfg(not(target_arch = "wasm32"))]
                let bt0 = if self.profile.enabled { Some(Instant::now()) } else { None };
                let r = self.invoke_builtin(kind, None, pos_args, named_args)?;
                #[cfg(not(target_arch = "wasm32"))]
                if let (Some(t0), Some(nm)) = (bt0, bname.as_deref()) {
                    self.profile.record_builtin(nm, t0.elapsed().as_nanos() as u64);
                }
                if let Some(ev_idx) = attached_ev { self.invoke_event(ev_idx)?; }
                self.stack.push(r); Ok(())
            }
            Value::BoundMethod(bm) => match &bm.1 {
                MethodTarget::Builtin(kind) => {
                    #[cfg(not(target_arch = "wasm32"))]
                    let bname = if self.profile.enabled { Some(format!("{kind:?}")) } else { None };
                    #[cfg(not(target_arch = "wasm32"))]
                    let bt0 = if self.profile.enabled { Some(Instant::now()) } else { None };
                    let r = self.invoke_builtin(kind.clone(), Some(bm.0.clone()), pos_args, named_args)?;
                    #[cfg(not(target_arch = "wasm32"))]
                    if let (Some(t0), Some(nm)) = (bt0, bname.as_deref()) {
                        self.profile.record_builtin(nm, t0.elapsed().as_nanos() as u64);
                    }
                    if let Some(ev_idx) = attached_ev { self.invoke_event(ev_idx)?; }
                    self.stack.push(r); Ok(())
                }
                MethodTarget::UserFunc(fn_idx) => {
                    let mut all = vec![bm.0.clone()]; all.extend(pos_args);
                    self.invoke_function(*fn_idx, all, named_args)
                }
            },
            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                let val = list.borrow().get_checked(idx)?;
                self.stack.push(val); Ok(())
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
            if self.profile.enabled { self.profile.record_fn_call(fn_idx); }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: base, local_len: proto.num_locals, scopes: vec![scope], fn_label, return_to_caller: true, var_cache: Vec::new(), fn_idx: Some(fn_idx) });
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
            if self.profile.enabled { self.profile.record_fn_call(fn_idx); }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: base, local_len: num_locals, scopes: vec![scope], fn_label, return_to_caller: true, var_cache: Vec::new(), fn_idx: Some(fn_idx) });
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
            if self.profile.enabled { self.profile.record_fn_call(fn_idx); }
            self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label, return_to_caller: true, var_cache: Vec::new(), fn_idx: Some(fn_idx) });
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
        self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true, var_cache: Vec::new(), fn_idx: None });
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
            self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true, var_cache: Vec::new(), fn_idx: None });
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
        self.frames.push(CallFrame { chunk, ip: 0, local_base: self.local_stack.len(), local_len: 0, scopes: vec![scope], fn_label: None, return_to_caller: true, var_cache: Vec::new(), fn_idx: None });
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
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type.clone())))
            .collect();
        let glob_snap: Vec<(String, SendValue, bool, Option<ValueType>)> = self.global_vars.iter()
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type.clone())))
            .collect();
        let shared_mod = Arc::clone(&self.module);
        let base_dir = self.base_dir.clone();

        let handle = thread::spawn(move || -> Result<SendValue, SpadeError> {
            let mut host = WorkerHostIo;
            let mut wvm = Vm::from_shared(shared_mod, HostRef::Borrowed(&mut host), base_dir, HashSet::new());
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

    fn ensure_shell_started(&mut self, id: i64) -> Result<(), SpadeError> {
        if self.shells.contains_key(&id) { return Ok(()); }
        let mut cmd = if cfg!(windows) { Command::new("cmd") } else { Command::new("sh") };
        let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped())
            .spawn()
            .map_err(|e| SpadeError::runtime(format!("Failed to start shell #{id}: {e}")))?;
        let stdin = child.stdin.take();
        let stdout = child.stdout.take();
        let out_buf = Arc::new(Mutex::new(String::new()));
        if let Some(out) = stdout {
            let buf_c = Arc::clone(&out_buf);
            thread::spawn(move || {
                let mut reader = BufReader::new(out);
                let mut line = String::new();
                while reader.read_line(&mut line).unwrap_or(0) > 0 {
                    if let Ok(mut g) = buf_c.lock() { g.push_str(&line); }
                    line.clear();
                }
            });
        }
        self.shells.insert(id, ShellEntry { child, stdin, output: out_buf });
        Ok(())
    }

    fn start_api_server(&mut self, port: u16) -> Result<u16, SpadeError> {
        let listener = TcpListener::bind(("127.0.0.1", port))
            .map_err(|e| SpadeError::runtime(format!("api.current.serve[{port}] failed: {e}")))?;
        let actual_port = listener.local_addr().map(|a| a.port()).unwrap_or(port);
        let _ = listener.set_nonblocking(true);
        let state = Arc::clone(&self.api_state);
        if let Ok(mut st) = state.lock() {
            st.bound_port = actual_port;
            st.stop_flag.store(false, AtomOrd::Relaxed);
        }
        thread::spawn(move || {
            loop {
                let stop = state.lock().map(|s| s.stop_flag.load(AtomOrd::Relaxed)).unwrap_or(true);
                if stop { break; }
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        let st_c = Arc::clone(&state);
                        let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
                        let mut reader = BufReader::new(stream.try_clone().unwrap());
                        let mut line = String::new();
                        if reader.read_line(&mut line).unwrap_or(0) > 0 {
                            let req = line.trim();
                            let (expected_pk, vars_snap) = {
                                let g = st_c.lock().unwrap();
                                (g.passkey.clone(), g.vars.clone())
                            };
                            let authed = if expected_pk.is_empty() { true } else {
                                req.strip_prefix("AUTH ").is_some_and(|pk| pk == expected_pk)
                            };
                            if !authed && !expected_pk.is_empty() && !req.starts_with("PING") {
                                let _ = stream.write_all(b"ERR AUTH\n");
                            } else {
                                let mut cmd_line = String::new();
                                if req.starts_with("AUTH ") {
                                    let _ = reader.read_line(&mut cmd_line);
                                } else {
                                    cmd_line = req.to_string();
                                }
                                let c = cmd_line.trim();
                                if c == "VARS" {
                                    let mut resp = String::from("OK\n");
                                    for (k, v) in vars_snap {
                                        resp.push_str(&format!("{k}={}\n", v.replace('\n', "\\n")));
                                    }
                                    resp.push_str("END\n");
                                    let _ = stream.write_all(resp.as_bytes());
                                } else {
                                    let _ = stream.write_all(b"OK\nEND\n");
                                }
                            }
                        }
                    }
                    Err(ref e) if e.kind() == io::ErrorKind::WouldBlock => thread::sleep(Duration::from_millis(10)),
                    Err(_) => break,
                }
            }
        });
        Ok(actual_port)
    }

    fn exec_api_connect(&mut self, target: &str, alias: Option<&str>) -> Result<(), SpadeError> {
        let addr_str = if target.contains(':') { target.to_string() } else {
            let env_key = format!("SPADE_API_{}", target.to_uppercase());
            if let Ok(v) = std::env::var(&env_key) { v } else {
                return Err(SpadeError::runtime(format!("API server '{target}' is not running (no host:port or {env_key})")));
            }
        };
        let addr: SocketAddr = addr_str.parse()
            .map_err(|e| SpadeError::runtime(format!("Invalid API address '{addr_str}': {e}")))?;
        let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(1200))
            .map_err(|e| SpadeError::runtime(format!("Refusing compile/run: API server '{addr_str}' is offline ({e})")))?;
        let _ = stream.set_read_timeout(Some(Duration::from_millis(1200)));
        let pk = self.api_state.lock().map(|s| s.passkey.clone()).unwrap_or_default();
        let req = if pk.is_empty() { "VARS\n".to_string() } else { format!("AUTH {pk}\nVARS\n") };
        stream.write_all(req.as_bytes()).map_err(|e| SpadeError::runtime(format!("API send error: {e}")))?;
        let mut body = String::new();
        let _ = stream.read_to_string(&mut body);
        let mut lines = body.lines();
        let first = lines.next().unwrap_or("");
        if first != "OK" {
            return Err(SpadeError::runtime(format!("API server '{addr_str}' rejected request: {first}")));
        }
        let mut members = HashMap::new();
        for l in lines {
            if l == "END" { break; }
            if let Some((k, v)) = l.split_once('=') {
                let unesc = v.replace("\\n", "\n");
                let val = if let Ok(iv) = unesc.parse::<i64>() { Value::Int(iv) }
                          else if let Ok(fv) = unesc.parse::<f64>() { Value::Float(fv) }
                          else { Value::Str(Rc::new(unesc)) };
                members.insert(k.to_string(), val);
            }
        }
        let ns = self.gc.alloc_namespace(NamespaceData::plain(members, None));
        let key = alias.unwrap_or(target).to_string();
        self.api_namespaces.insert(key.clone(), Rc::clone(&ns));
        self.public_vars.insert(key, VarSlot { value: Value::Namespace(ns), locked: false, visibility: Visibility::Public, forced_type: None });
        Ok(())
    }

    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
        match kind {
            BuiltinKind::Custom(cmd_name) => crate::commands::dispatch_command(cmd_name, receiver, args, named),
            BuiltinKind::Write => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                self.record_output(&text);
                let out_val = if args.len() == 1 { args.into_iter().next().unwrap() } else { Value::Str(Rc::new(text)) };
                if let Some(frame) = self.frames.last_mut() && let Some(scope) = frame.scopes.last_mut() { scope.last_write = Some(out_val.clone()); }
                Ok(out_val)
            }
            BuiltinKind::Warn => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                let line = if io::stderr().is_terminal() { format!("\x1b[1;33mwarning\x1b[0m: {text}") } else { format!("warning: {text}") };
                self.record_output(&line);
                Ok(Value::Str(Rc::new(text)))
            }
            BuiltinKind::ErrorFn => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                Err(SpadeError::runtime(text))
            }
            BuiltinKind::Color => Ok(Value::Null),
            BuiltinKind::Input => Ok(Value::Str(Rc::new(self.host.get_mut().read_line(&args.first().map(|v| v.to_spade_string()).unwrap_or_default())?))),
            BuiltinKind::Pause => { self.host.get_mut().pause(); Ok(Value::Null) }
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
            BuiltinKind::TimerSet => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let id = nmap.remove("name").or_else(|| args.first().cloned()).map(|v| v.to_spade_string()).unwrap_or_else(|| "1".into());
                let off = nmap.remove("set").or_else(|| args.get(1).cloned()).map(|v| as_float(&v)).transpose()?.unwrap_or(0.0);
                self.timer_offsets.insert(id.clone(), off);
                self.timers.insert(id, TimerStamp::now());
                Ok(Value::Null)
            }
            BuiltinKind::TimerClear => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let id = nmap.remove("name").or_else(|| args.first().cloned()).map(|v| v.to_spade_string()).unwrap_or_else(|| "1".into());
                self.timers.remove(&id); self.timer_offsets.remove(&id);
                Ok(Value::Null)
            }
            BuiltinKind::TerminalFile => {
                let (mut keys, mut vals) = (Vec::with_capacity(named.len()), Vec::with_capacity(named.len()));
                for (k, v) in named { keys.push(k); vals.push(v); }
                self.exec_file_op(&keys, vals)
            }
            BuiltinKind::TerminalCommand => {
                if args.is_empty() && named.is_empty() { return Ok(Value::Null); }
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let cmd_str = args.first().map(|v| v.to_spade_string()).or_else(|| nmap.remove("command").map(|v| v.to_spade_string()))
                    .ok_or_else(|| SpadeError::runtime("terminal.command[...] requires a command string"))?;
                let ret_out = nmap.get("return_output").is_some_and(|v| v.is_truthy());
                let output = if cfg!(windows) { Command::new("cmd").args(["/C", &cmd_str]).output() } else { Command::new("sh").args(["-c", &cmd_str]).output() }
                    .map_err(|e| SpadeError::runtime(format!("Command failed: {e}")))?;
                if ret_out { Ok(Value::Str(Rc::new(String::from_utf8_lossy(&output.stdout).trim_end_matches(&['\r', '\n'][..]).to_string()))) }
                else { Ok(Value::Int(output.status.code().unwrap_or(0) as i64)) }
            }
            BuiltinKind::TerminalRun => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let path = nmap.remove("path").or_else(|| args.first().cloned()).map(|v| v.to_spade_string())
                    .ok_or_else(|| SpadeError::runtime("terminal.run requires path"))?;
                let raw_args = nmap.remove("arguments").or_else(|| nmap.remove("aruguments")).or_else(|| args.get(1).cloned()).map(|v| v.to_spade_string()).unwrap_or_default();
                let mut cmd = Command::new(&path);
                if !raw_args.is_empty() { for a in raw_args.split_whitespace() { cmd.arg(a); } }
                let out = cmd.output().map_err(|e| SpadeError::runtime(format!("Failed to run '{path}': {e}")))?;
                Ok(Value::Str(Rc::new(String::from_utf8_lossy(&out.stdout).to_string())))
            }
            BuiltinKind::TerminalGetWindowSize => Ok(Value::Str(Rc::new(format!("{}x{}", self.window_size.0, self.window_size.1)))),
            BuiltinKind::TerminalSetWindowSize => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let h = nmap.remove("height").or_else(|| args.first().cloned()).map(|v| as_int(&v)).transpose()?.unwrap_or(self.window_size.0);
                let w = nmap.remove("width").or_else(|| args.get(1).cloned()).map(|v| as_int(&v)).transpose()?.unwrap_or(self.window_size.1);
                self.window_size = (h, w);
                Ok(Value::Null)
            }
            BuiltinKind::TerminalGetLineLength => {
                let idx = args.first().map(as_int).transpose()?.unwrap_or(1);
                let len = if idx >= 1 && (idx as usize) <= self.terminal_lines.len() {
                    self.terminal_lines[(idx - 1) as usize].chars().count() as i64
                } else { 0 };
                Ok(Value::Int(len))
            }
            BuiltinKind::TerminalGetLineText => {
                let idx = args.first().map(as_int).transpose()?.unwrap_or(1);
                let txt = if idx >= 1 && (idx as usize) <= self.terminal_lines.len() {
                    self.terminal_lines[(idx - 1) as usize].clone()
                } else { String::new() };
                Ok(Value::Str(Rc::new(txt)))
            }
            BuiltinKind::TerminalGetCurrentShell => {
                if let Some(a0) = args.first() {
                    let id = as_int(a0)?;
                    self.ensure_shell_started(id)?;
                    self.current_shell = id;
                }
                Ok(Value::Int(self.current_shell))
            }
            BuiltinKind::TerminalRunShell => {
                let id = args.first().map(as_int).transpose()?.unwrap_or(self.current_shell);
                self.ensure_shell_started(id)?;
                self.current_shell = id;
                Ok(Value::Int(id))
            }
            BuiltinKind::TerminalCloseCurrentShell => {
                let id = self.current_shell;
                if let Some(mut sh) = self.shells.remove(&id) { drop(sh.stdin.take()); let _ = sh.child.kill(); let _ = sh.child.wait(); }
                Ok(Value::Null)
            }
            BuiltinKind::TerminalGetCloseShell => {
                let id = args.first().map(as_int).transpose()?.unwrap_or(self.current_shell);
                if let Some(mut sh) = self.shells.remove(&id) { drop(sh.stdin.take()); let _ = sh.child.kill(); let _ = sh.child.wait(); }
                Ok(Value::Null)
            }
            BuiltinKind::TerminalCommandShell => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let id = nmap.remove("shell").map(|v| as_int(&v)).transpose()?.unwrap_or(self.current_shell);
                let cmd_str = args.first().map(|v| v.to_spade_string())
                    .ok_or_else(|| SpadeError::runtime("terminal.command.shell requires a command string"))?;
                self.ensure_shell_started(id)?;
                if let Some(sh) = self.shells.get_mut(&id) && let Some(stdin) = sh.stdin.as_mut() {
                    stdin.write_all(cmd_str.as_bytes()).map_err(|e| SpadeError::runtime(format!("Shell write failed: {e}")))?;
                    stdin.write_all(b"\n").map_err(|e| SpadeError::runtime(format!("Shell write failed: {e}")))?;
                    let _ = stdin.flush();
                }
                Ok(Value::Null)
            }
            BuiltinKind::TerminalGetOutputShell => {
                let id = args.first().map(as_int).transpose()?.unwrap_or(self.current_shell);
                thread::sleep(Duration::from_millis(60));
                let out = self.shells.get(&id).and_then(|sh| sh.output.lock().ok().map(|mut g| std::mem::take(&mut *g))).unwrap_or_default();
                Ok(Value::Str(Rc::new(out.trim_end_matches(&['\r', '\n'][..]).to_string())))
            }
            BuiltinKind::ApiPasskey => {
                let pk = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                if let Ok(mut st) = self.api_state.lock() { st.passkey = pk; }
                Ok(Value::Null)
            }
            BuiltinKind::ApiServe => {
                let port = args.first().map(as_int).transpose()?.unwrap_or(0) as u16;
                let bound = self.start_api_server(port)?;
                Ok(Value::Int(bound as i64))
            }
            BuiltinKind::ApiStop => {
                if let Ok(st) = self.api_state.lock() { st.stop_flag.store(true, AtomOrd::Relaxed); }
                Ok(Value::Null)
            }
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
                {
                    let mut l = list.borrow_mut();
                    for item in args { l.push(item); }
                }
                Ok(Value::List(list))
            }
            BuiltinKind::List1BasedGet => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let arg = args.first().ok_or_else(|| SpadeError::runtime("list[...] expects 1 argument"))?;
                let l = list.borrow();
                match arg {
                    Value::Int(i) => {
                        if *i < 1 || (*i as usize) > l.len() { return Err(SpadeError::runtime(format!("1-based list index {i} out of bounds"))); }
                        Ok(l.get_raw((*i - 1) as usize))
                    }
                    other => {
                        let idx = l.find_pos_eq(other).map(|p| p as i64 + 1).unwrap_or(-1);
                        Ok(Value::Int(idx))
                    }
                }
            }
            BuiltinKind::List1BasedInsert => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let item = args.into_iter().next().unwrap_or(Value::Null);
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let mut l = list.borrow_mut();
                if let Some(at_v) = nmap.remove("at") {
                    let at = as_int(&at_v)?;
                    let idx0 = if at <= 1 { 0 } else if (at as usize - 1) >= l.len() { l.len() } else { (at - 1) as usize };
                    l.insert_at(idx0, item);
                } else {
                    l.push(item);
                }
                Ok(Value::Null)
            }
            BuiltinKind::List1BasedRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let arg = args.into_iter().next().unwrap_or(Value::Null);
                let mut l = list.borrow_mut();
                match arg {
                    Value::Int(i) => {
                        if i < 1 || (i as usize) > l.len() { return Err(SpadeError::runtime(format!("1-based remove index {i} out of bounds"))); }
                        Ok(l.remove_raw((i - 1) as usize))
                    }
                    other => {
                        Ok(l.remove_eq(&other).unwrap_or(Value::Null))
                    }
                }
            }
            BuiltinKind::ListPop => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                Ok(list.borrow_mut().pop().unwrap_or(Value::Null))
            }
            BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                list.borrow_mut().remove_checked(idx)
            }
            BuiltinKind::ListClear => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().clear(); Ok(Value::Null)
            }
            BuiltinKind::ListContains => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let target = args.first().cloned().unwrap_or(Value::Null);
                Ok(Value::Bool(list.borrow().find_pos_eq(&target).is_some()))
            }
            BuiltinKind::DicValues => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(dic.borrow().iter().map(|(_, v)| v.clone()).collect())))))
            }
            BuiltinKind::StrContains => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let sub = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(s.contains(&sub)))
            }
            BuiltinKind::StrReplace => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let old = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let new_s = args.get(1).map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Str(Rc::new(s.replace(&old, &new_s))))
            }
            BuiltinKind::StrToInt => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let v = s.trim().parse::<i64>().map_err(|_| SpadeError::runtime(format!("Cannot parse '{s}' as int")))?;
                Ok(Value::Int(v))
            }
            BuiltinKind::StrToFloat => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let v = s.trim().parse::<f64>().map_err(|_| SpadeError::runtime(format!("Cannot parse '{s}' as float")))?;
                Ok(Value::Float(v))
            }
            BuiltinKind::ListFilter => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let pred = args.into_iter().next().ok_or_else(|| SpadeError::runtime("Filter expects a predicate function"))?;
                let items = list.borrow().to_vec_cloned();
                let mut kept = Vec::new();
                for item in items {
                    let depth_before = self.frames.len();
                    match &pred {
                        Value::Function(fn_idx) => self.invoke_fn_slice(*fn_idx, std::slice::from_ref(&item))?,
                        other => self.invoke_value(other.clone(), vec![item.clone()], Vec::new())?,
                    }
                    self.run_until_depth(depth_before)?;
                    let res = self.stack.pop().unwrap_or(Value::Null);
                    if res.is_truthy() {
                        kept.push(item);
                    }
                }
                Ok(self.gc.alloc_list(kept))
            }
            BuiltinKind::ListMap => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let mapper = args.into_iter().next().ok_or_else(|| SpadeError::runtime("Map expects a function"))?;
                let items = list.borrow().to_vec_cloned();
                let mut mapped = Vec::new();
                for item in items {
                    let depth_before = self.frames.len();
                    match &mapper {
                        Value::Function(fn_idx) => self.invoke_fn_slice(*fn_idx, &[item])?,
                        other => self.invoke_value(other.clone(), vec![item], Vec::new())?,
                    }
                    self.run_until_depth(depth_before)?;
                    mapped.push(self.stack.pop().unwrap_or(Value::Null));
                }
                Ok(self.gc.alloc_list(mapped))
            }
            BuiltinKind::ListSort => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().sort();
                Ok(Value::List(list))
            }
            BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(dic.borrow().iter().map(|(k, _)| Value::Str(Rc::new(k.clone()))).collect())))))
            }
            BuiltinKind::DicHas => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let key = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(dic.borrow().iter().any(|(k, _)| k == &key)))
            }
            BuiltinKind::Dic1BasedGet => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let arg = args.first().ok_or_else(|| SpadeError::runtime("dic[...] expects 1 key or value"))?;
                let d = dic.borrow();
                if let Value::Int(i) = arg {
                    if *i < 1 || (*i as usize) > d.len() { return Err(SpadeError::runtime(format!("1-based dic index {i} out of bounds"))); }
                    return Ok(d[(*i - 1) as usize].1.clone());
                }
                let s = arg.to_spade_string();
                if let Some((_, v)) = d.iter().find(|(k, _)| k == &s) { return Ok(v.clone()); }
                if let Some((k, _)) = d.iter().find(|(_, v)| v.spade_eq(arg)) { return Ok(Value::Str(Rc::new(k.clone()))); }
                Err(SpadeError::runtime(format!("Key/value '{s}' not found in dic")))
            }
            BuiltinKind::DicAdd => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                if let Some(Value::Dic(other)) = args.first() {
                    let mut d = dic.borrow_mut();
                    for (k, v) in other.borrow().iter() {
                        if let Some((_, ex)) = d.iter_mut().find(|(ek, _)| ek == k) { *ex = v.clone(); }
                        else { d.push((k.clone(), v.clone())); }
                    }
                }
                Ok(Value::Null)
            }
            BuiltinKind::DicRemove => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let mut d = dic.borrow_mut();
                match args.first() {
                    Some(Value::Dic(other)) => {
                        for (rk, _) in other.borrow().iter() { d.retain(|(k, _)| k != rk); }
                    }
                    Some(k) => {
                        let ks = k.to_spade_string();
                        d.retain(|(ek, _)| ek != &ks);
                    }
                    None => {}
                }
                Ok(Value::Null)
            }
            BuiltinKind::DicOverwrite => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let mut d = dic.borrow_mut();
                if let (Some(Value::Dic(old_d)), Some(Value::Dic(new_d))) = (args.first(), args.get(1)) {
                    for (ok, _) in old_d.borrow().iter() { d.retain(|(k, _)| k != ok); }
                    for (nk, nv) in new_d.borrow().iter() {
                        if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == nk) { *ex = nv.clone(); }
                        else { d.push((nk.clone(), nv.clone())); }
                    }
                }
                Ok(Value::Null)
            }
            BuiltinKind::DicOrder => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let k = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let pos = dic.borrow().iter().position(|(ek, _)| ek == &k).map(|i| i as i64 + 1).unwrap_or(-1);
                Ok(Value::Int(pos))
            }
            BuiltinKind::GodotPrint => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                self.record_output(&text);
                Ok(Value::Null)
            }
            BuiltinKind::SpadeScriptLoad => {
                let mut targets: Vec<String> = Vec::new();
                for a in &args {
                    match a {
                        Value::List(l) => {
                            for item in l.borrow().to_vec_cloned() {
                                targets.push(item.to_spade_string());
                            }
                        }
                        other => targets.push(other.to_spade_string()),
                    }
                }
                let cache_dir = std::env::temp_dir().join("spadescript_cache");
                let _ = fs::create_dir_all(&cache_dir);
                let mut warmed = 0i64;
                for target in &targets {
                    if target.is_empty() {
                        continue;
                    }
                    let mut p = PathBuf::from(target);
                    if p.is_relative()
                        && let Some(ref base) = self.base_dir
                    {
                        let candidate = base.join(&p);
                        if candidate.exists() {
                            p = candidate;
                        }
                    }
                    if p.is_file()
                        && let Ok(src) = fs::read_to_string(&p)
                    {
                        let mut h: u64 = 0xcbf29ce484222325;
                        for &b in src.as_bytes() {
                            h ^= b as u64;
                            h = h.wrapping_mul(0x100000001b3);
                        }
                        let key = format!("{h:016x}");
                        let bin = cache_dir.join(if cfg!(windows) {
                            format!("ss_{key}.exe")
                        } else {
                            format!("ss_{key}")
                        });
                        let fail_marker = cache_dir.join(format!("ss_{key}.fail"));
                        if !bin.is_file() && !fail_marker.is_file() {
                            let _ = crate::codegen_c::build_native_executable(&p, &bin).or_else(|_| {
                                fs::write(&fail_marker, b"")
                            });
                        }
                        warmed += 1;
                    }
                }
                let payload = if targets.is_empty() {
                    "SPADESCRIPT_WAIT_WARM:all".to_string()
                } else {
                    format!("SPADESCRIPT_WAIT_WARM:{}", targets.join(","))
                };
                self.record_output(&payload);
                Ok(Value::Int(warmed))
            }
            BuiltinKind::GodotGetNode => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let name = nmap.remove("name").or_else(|| args.first().cloned()).map(|v| v.to_spade_string()).unwrap_or_else(|| "Node".into());
                let pos = Rc::new(RefCell::new(ListData::from_values(vec![Value::Int(0), Value::Int(0)])));
                let pos_fn = Rc::new(RefCell::new(NamespaceData {
                    members: HashMap::new(),
                    callable_func: None,
                    callable_method: Some((Box::new(Value::List(pos)), BuiltinKind::ListAdd)),
                }));
                let ns = self.gc.alloc_namespace(NamespaceData::plain(
                    HashMap::from([("name".into(), Value::Str(Rc::new(name))), ("position".into(), Value::Namespace(pos_fn))]),
                    None,
                ));
                Ok(Value::Namespace(ns))
            }
            BuiltinKind::GodotVector2 => {
                let x = args.first().cloned().unwrap_or(Value::Int(0));
                let y = args.get(1).cloned().unwrap_or(Value::Int(0));
                Ok(self.gc.alloc_list(vec![x, y]))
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
            BuiltinKind::StrUpper => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase()))),
            BuiltinKind::StrLower => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase()))),
            BuiltinKind::StrTrim => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string()))),
            BuiltinKind::StrSplit => {
                let (s, sep) = if let Some(rec) = receiver {
                    (rec.to_spade_string(), args.first().map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string()))
                } else {
                    (args.first().map(|v| v.to_spade_string()).unwrap_or_default(), args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string()))
                };
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(s.split(&sep).map(|p| Value::Str(Rc::new(p.to_string()))).collect())))))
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

    fn exec_import(&mut self, module_name: &str, alias: Option<&str>) -> Result<(), SpadeError> {
        let mut base_cands = Vec::new();
        if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            base_cands.push(p.with_extension("ss"));
            base_cands.push(p);
        }
        let mut fallback_cands = Vec::new();
        if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {
            let lib_dir = exe_dir.join("libraries");
            let p = lib_dir.join(module_name);
            fallback_cands.push(p.with_extension("ss"));
            fallback_cands.push(p);
            let dotted = lib_dir.join(module_name.replace(".", "/"));
            fallback_cands.push(dotted.with_extension("ss"));
            fallback_cands.push(dotted);
        }
        let raw = PathBuf::from(module_name);
        fallback_cands.push(raw.with_extension("ss"));
        fallback_cands.push(raw);

        let chosen_path = base_cands.into_iter().find(|p| p.is_file());
        if chosen_path.is_none() && let Some(exports) = stdlib_module_exports(module_name) {
            let mut members = HashMap::new();
            for (fn_name, kind) in exports {
                members.insert(fn_name.to_string(), Value::Builtin(kind.clone()));
                if alias.is_none() {
                    self.public_vars.insert(fn_name.to_string(), VarSlot { value: Value::Builtin(kind), locked: false, visibility: Visibility::Public, forced_type: None });
                }
            }
            for (cname, cval) in stdlib_math_constants(module_name) {
                members.insert(cname.to_string(), Value::Float(cval));
                if alias.is_none() {
                    self.public_vars.insert(cname.to_string(), VarSlot { value: Value::Float(cval), locked: true, visibility: Visibility::Public, forced_type: Some(ValueType::Float) });
                }
            }
            let ns_name = alias.unwrap_or_else(|| module_name.split('.').next_back().unwrap_or(module_name));
            self.labels.insert(ns_name.to_string(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData::plain(members, None)))));
            return Ok(());
        }

        if let Some(path) = chosen_path.or_else(|| fallback_cands.into_iter().find(|p| p.is_file())) {
            let canon = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
            if self.active_imports.contains(&canon) {
                return Err(SpadeError::runtime(format!("Cyclic 'get' import detected for '{}'", path.display())));
            }
            let mut next_imports = self.active_imports.clone();
            next_imports.insert(canon);

            let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
            let mut program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        crate::desugar::desugar_program(&mut program)?;
            let imported_mod = Compiler::new().compile(&program)?;
            let mut sub_vm = Vm::from_shared(Arc::new(imported_mod), HostRef::Borrowed(self.host.get_mut()), path.parent().map(|p| p.to_path_buf()), next_imports);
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

            let mut ns_members = HashMap::new();
            for (k, mut slot) in sub_vm.global_vars {
                rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
                ns_members.insert(k.clone(), slot.value.clone());
                self.global_vars.insert(k, slot);
            }
            for (k, mut slot) in sub_vm.public_vars {
                rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
                ns_members.entry(k).or_insert(slot.value);
            }
            if let Some(al) = alias {
                let ns = self.gc.alloc_namespace(NamespaceData::plain(ns_members, None));
                self.labels.insert(al.to_string(), LabelEntry::Namespace(ns));
            }
            return Ok(());
        }

        if let Some(exports) = stdlib_module_exports(module_name) {
            let mut members = HashMap::new();
            for (fn_name, kind) in exports {
                members.insert(fn_name.to_string(), Value::Builtin(kind.clone()));
                if alias.is_none() {
                    self.public_vars.insert(fn_name.to_string(), VarSlot { value: Value::Builtin(kind), locked: false, visibility: Visibility::Public, forced_type: None });
                }
            }
            for (cname, cval) in stdlib_math_constants(module_name) {
                members.insert(cname.to_string(), Value::Float(cval));
                if alias.is_none() {
                    self.public_vars.insert(cname.to_string(), VarSlot { value: Value::Float(cval), locked: true, visibility: Visibility::Public, forced_type: Some(ValueType::Float) });
                }
            }
            let ns_name = alias.unwrap_or_else(|| module_name.split('.').next_back().unwrap_or(module_name));
            self.labels.insert(ns_name.to_string(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData::plain(members, None)))));
            return Ok(());
        }

        Err(SpadeError::runtime(format!("Module '{module_name}' not found")))
    }

    fn binary_add_vals(&mut self, a: Value, b: Value) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x + y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 + y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x + y as f64),
            (Value::Str(x), o) => Value::Str(Rc::new(format!("{x}{}", o.to_spade_string()))),
            (Value::List(a), Value::List(b)) => {
                let mut combined = a.borrow().to_vec_cloned();
                combined.extend(b.borrow().to_vec_cloned());
                Value::List(Rc::new(RefCell::new(ListData::from_values(combined))))
            }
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

fn color_to_ansi(val: &Value) -> String {
    match val {
        Value::Int(n) => format!("\x1b[38;5;{}m", (*n).clamp(0, 255)),
        Value::Str(s) => {
            let low = s.trim().to_ascii_lowercase();
            match low.as_str() {
                "red" => "\x1b[31m".into(), "green" => "\x1b[32m".into(), "yellow" => "\x1b[33m".into(),
                "blue" => "\x1b[34m".into(), "magenta" | "purple" => "\x1b[35m".into(), "cyan" => "\x1b[36m".into(),
                "white" => "\x1b[37m".into(), "black" => "\x1b[30m".into(),
                hex if hex.starts_with('#') && hex.len() == 7 => {
                    if let (Ok(r), Ok(g), Ok(b)) = (u8::from_str_radix(&hex[1..3], 16), u8::from_str_radix(&hex[3..5], 16), u8::from_str_radix(&hex[5..7], 16)) {
                        format!("\x1b[38;2;{r};{g};{b}m")
                    } else { String::new() }
                }
                other => if let Ok(n) = other.parse::<i64>() { format!("\x1b[38;5;{}m", n.clamp(0, 255)) } else { String::new() }
            }
        }
        _ => String::new(),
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
        Value::List(l) => if let ListData::Mixed(items) = &mut *l.borrow_mut() {
            for v in items.iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        },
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
    if let Some(ft) = &slot.forced_type && !value.matches_type(ft) {
        return Err(SpadeError::runtime(format!("Type mismatch assigning '{name}': expected {}, got {}", ft.name(), value.type_name())));
    }
    slot.value = value; Ok(())
}

fn as_int(val: &Value) -> Result<i64, SpadeError> {
    match val { Value::Int(i) => Ok(*i), Value::Float(f) => Ok(*f as i64), Value::Bool(b) => Ok(i64::from(*b)), o => Err(SpadeError::runtime(format!("Expected int, got {}", o.type_name()))) }
}
fn as_float(val: &Value) -> Result<f64, SpadeError> {
    match val { Value::Float(f) => Ok(*f), Value::Int(i) => Ok(*i as f64), o => Err(SpadeError::runtime(format!("Expected float/int, got {}", o.type_name()))) }
}

fn cast_value(val: Value, target: &ValueType) -> Result<Value, SpadeError> {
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
            Value::Str(s) => Value::List(Rc::new(RefCell::new(ListData::Mixed(s.chars().map(|c| Value::Str(Rc::new(c.to_string()))).collect())))),
            o => Value::List(Rc::new(RefCell::new(ListData::from_values(vec![o])))),
        },
        ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!("Cannot cast {} to dic", o.type_name()))) },
        ValueType::Custom(_) => if val.matches_type(target) { val } else { return Err(SpadeError::runtime(format!("Cannot cast {} to {}", val.type_name(), target.name()))); },
    })
}
