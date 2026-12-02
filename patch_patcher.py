#!/usr/bin/env python3
import ast
import subprocess
import sys
from pathlib import Path

p = Path("MasterUpgradePatcher.py")
src = p.read_text(encoding="utf-8")

def sub_once(text: str, old: str, new: str, label: str) -> str:
    if new in text:
        return text
    if old not in text:
        raise RuntimeError(f"Could not find target block for '{label}' in MasterUpgradePatcher.py")
    return text.replace(old, new, 1)

# 1) Add BuiltinKind::Gc to STDLIB_RS
src = sub_once(
    src,
    '    Write, Input, Pause, Wait, Seconds, Len, TypeOf,\n    Branch, Join, BranchEvent, Cores,',
    '    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,\n    Branch, Join, BranchEvent, Cores,',
    "stdlib_enum",
)
src = sub_once(
    src,
    '        ("typeof".to_string(), BuiltinKind::TypeOf),\n        ("branch".to_string(), BuiltinKind::Branch),',
    '        ("typeof".to_string(), BuiltinKind::TypeOf), ("gc".to_string(), BuiltinKind::Gc),\n        ("branch".to_string(), BuiltinKind::Branch),',
    "stdlib_map",
)

# 2) Fix unused `Path` import and add `Weak` in VM_RS
src = sub_once(
    src,
    "use std::path::{Path, PathBuf};\nuse std::rc::Rc;",
    "use std::path::PathBuf;\nuse std::rc::{Rc, Weak};",
    "vm_imports",
)

# 3) Add GcHeap cycle collector struct right after MAX_CALL_DEPTH
gc_struct = '''const MAX_CALL_DEPTH: usize = 1024;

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
    fn should_collect(&self) -> bool {
        self.alloc_since_gc >= self.threshold
    }
}

fn mark_value(val: &Value, marked: &mut HashSet<usize>) {
    match val {
        Value::List(l) => {
            let ptr = Rc::as_ptr(l) as usize;
            if marked.insert(ptr) {
                for item in l.borrow().iter() { mark_value(item, marked); }
            }
        }
        Value::Dic(d) => {
            let ptr = Rc::as_ptr(d) as usize;
            if marked.insert(ptr) {
                for (_, v) in d.borrow().iter() { mark_value(v, marked); }
            }
        }
        Value::Object(o) => {
            let ptr = Rc::as_ptr(o) as usize;
            if marked.insert(ptr) {
                for v in o.borrow().fields.values() { mark_value(v, marked); }
            }
        }
        Value::Namespace(ns) => {
            let ptr = Rc::as_ptr(ns) as usize;
            if marked.insert(ptr) {
                for v in ns.borrow().members.values() { mark_value(v, marked); }
            }
        }
        Value::BoundMethod { receiver, .. } => mark_value(receiver, marked),
        _ => {}
    }
}'''

src = sub_once(src, "const MAX_CALL_DEPTH: usize = 1024;", gc_struct, "vm_gc_struct")

# 4) Add `gc: GcHeap` field to Vm and initialize it
src = sub_once(
    src,
    "    base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>, scope_pool: Vec<BlockScope>,\n}",
    "    base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>, scope_pool: Vec<BlockScope>, gc: GcHeap,\n}",
    "vm_field_gc",
)
src = sub_once(
    src,
    "            base_dir, active_imports, scope_pool: Vec::with_capacity(16),\n        }",
    "            base_dir, active_imports, scope_pool: Vec::with_capacity(16), gc: GcHeap::new(),\n        }",
    "vm_init_gc",
)

# 5) Add collect_gc() and automatic trigger in run_until_depth
collect_gc_methods = '''    fn collect_gc(&mut self) -> usize {
        self.gc.lists.retain(|w| w.strong_count() > 0);
        self.gc.dics.retain(|w| w.strong_count() > 0);
        self.gc.objects.retain(|w| w.strong_count() > 0);
        self.gc.namespaces.retain(|w| w.strong_count() > 0);

        let mut marked = HashSet::new();
        for v in &self.stack { mark_value(v, &mut marked); }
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
                if marked.insert(ptr) {
                    for v in ns.borrow().members.values() { mark_value(v, &mut marked); }
                }
            }
        }

        let mut broken = 0usize;
        let dead_lists: Vec<_> = self.gc.lists.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_dics: Vec<_> = self.gc.dics.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_objs: Vec<_> = self.gc.objects.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_nss: Vec<_> = self.gc.namespaces.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();

        broken += dead_lists.len() + dead_dics.len() + dead_objs.len() + dead_nss.len();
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

    fn take_scope'''

src = sub_once(src, "    fn take_scope", collect_gc_methods, "vm_collect_gc")

src = sub_once(
    src,
    "            self.frames.last_mut().unwrap().ip = ip + 1;\n            let op = &chunk.code[ip];\n            if let Err(err) = self.step_op(op, &chunk) {",
    "            self.frames.last_mut().unwrap().ip = ip + 1;\n            let op = &chunk.code[ip];\n            let step_res = self.step_op(op, &chunk);\n            if min_depth == 0 && step_res.is_ok() && self.gc.should_collect() { self.collect_gc(); }\n            if let Err(err) = step_res {",
    "vm_auto_gc_safepoint",
)

# 6) Route allocations through self.gc
src = sub_once(src, "self.stack.push(Value::List(Rc::new(RefCell::new(items))));", "let v = self.gc.alloc_list(items); self.stack.push(v);", "gc_makelist")
src = sub_once(src, "self.stack.push(Value::Dic(Rc::new(RefCell::new(entries))));", "let v = self.gc.alloc_dic(entries); self.stack.push(v);", "gc_makedic")
src = sub_once(src, "self.labels.insert(label.clone(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) }))));", "let ns = self.gc.alloc_namespace(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) }); self.labels.insert(label.clone(), LabelEntry::Namespace(ns));", "gc_bind_ns")
src = sub_once(src, "self.labels.insert(lbl, LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members, callable_func: None }))));", "let ns = self.gc.alloc_namespace(NamespaceData { members, callable_func: None }); self.labels.insert(lbl, LabelEntry::Namespace(ns));", "gc_pop_ns")
src = sub_once(src, "let obj = Value::Object(Rc::new(RefCell::new(ObjectInstance { class_idx: cls_idx, fields: HashMap::new() })));", "let obj = self.gc.alloc_object(ObjectInstance { class_idx: cls_idx, fields: HashMap::new() });", "gc_obj")
src = sub_once(src, "BuiltinKind::TypeOf => Ok(Value::Str(args.first().cloned().unwrap_or(Value::Null).type_name().to_string())),", "BuiltinKind::TypeOf => Ok(Value::Str(args.first().cloned().unwrap_or(Value::Null).type_name().to_string())),\n            BuiltinKind::Gc => Ok(Value::Int(self.collect_gc() as i64)),", "gc_builtin")

# 7) Fix E0502 in invoke_function: take_scope BEFORE borrowing self.module.functions
src = sub_once(
    src,
    '''        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        let mut scope = self.take_scope(None);''',
    '''        let mut scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();''',
    "fix_invoke_fn_e0502",
)

# 8) Add GC cycle test to MULTICORE_TEST_ADDITION
src = sub_once(
    src,
    '    assert_eq!(host.output, vec!["True", "55", "144", "caught_worker_err"]);\n}',
    '''    assert_eq!(host.output, vec!["True", "55", "144", "caught_worker_err"]);
}

#[test]
fn test_gc_breaks_cycles() {
    let src = r#"
        loop[50] {
            var a[list] = [];
            var b[list] = [];
            a.add[b];
            b.add[a];
        };
        var freed = [gc[]];
        write[freed >= 50];
    "#;
    let host = run_source_captured(src, vec![], None).expect("gc test failed");
    assert_eq!(host.output, vec!["True"]);
}''',
    "add_gc_test",
)

# 9) Fix Failsafe 2 so it ONLY checks count allocations (not idx/ip/line/col/pos_argc)
old_fs2 = '''    btxt = btxt.replace("r.read_u64()? as usize", "r.read_checked(1)?")
    btxt = btxt.replace("self.read_u64()? as usize", "self.read_checked(1)?")'''
new_fs2 = '''    for varname in ("fn_len", "p_len", "cls_len", "m_len", "set_len", "n", "ev_len", "c_len", "op_len", "sm_len"):
        btxt = btxt.replace(f"let {varname} = r.read_u64()? as usize;", f"let {varname} = r.read_checked(1)?;")
    btxt = btxt.replace("let len = self.read_u64()? as usize;", "let len = self.read_checked(1)?;")
    btxt = btxt.replace("let l = r.read_u64()? as usize;", "let l = r.read_checked(1)?;")'''
src = sub_once(src, old_fs2, new_fs2, "fix_failsafe2_counts")

ast.parse(src, filename=str(p))
compile(src, str(p), "exec")
p.write_text(src, encoding="utf-8")
print("Patched MasterUpgradePatcher.py cleanly (syntax & AST verified). Running it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
