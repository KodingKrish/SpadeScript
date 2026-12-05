#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_gamedev_3fixes.py")
txt = p.read_text(encoding="utf-8")

# 1) Add extra ListData helper methods (find_pos_eq, slice_cloned, to_vec_cloned, get_raw, insert_at, remove_raw, remove_eq, as_mixed_mut)
old_promote = """    fn promote_to_mixed(&mut self) {
        if let ListData::Ints(ints) = self {
            let mixed: Vec<Value> = ints.iter().map(|&x| Value::Int(x)).collect();
            *self = ListData::Mixed(mixed);
        }
    }"""

new_promote = """    pub fn find_pos_eq(&self, val: &Value) -> Option<usize> {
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
    }"""

if old_promote not in txt:
    raise RuntimeError("Could not find promote_to_mixed in patch_gamedev_3fixes.py")
txt = txt.replace(old_promote, new_promote, 1)

# 2) Inject updates for the 13 extra List call sites in src/vm.rs right before `vp.write_text`
anchor = '    vp.write_text(txt, encoding="utf-8")'
extra_vm_fixes = r'''    # Extra ListData compatibility patches for extended list/splice/callable_method sites
    txt = txt.replace(
        "l.borrow().iter().position(|x| x.spade_eq(val))",
        "l.borrow().find_pos_eq(val)",
    )
    txt = txt.replace(
        "l.borrow().iter().skip((start - 1) as usize).take((end - start + 1) as usize).cloned().collect()",
        "l.borrow().slice_cloned((start - 1) as usize, (end - start + 1) as usize)",
    )
    txt = txt.replace(
        "vec.splice(s0..e0, std::iter::once(new_v));",
        "vec.as_mixed_mut().splice(s0..e0, std::iter::once(new_v));",
    )
    txt = txt.replace(
        "if let Some(pos) = vec.iter().position(|x| x.spade_eq(&old)) { vec[pos] = new_v; }",
        "{ let m = vec.as_mixed_mut(); if let Some(pos) = m.iter().position(|x| x.spade_eq(&old)) { m[pos] = new_v; } }",
    )
    txt = txt.replace(
        "Ok(l[(*i - 1) as usize].clone())",
        "Ok(l.get_raw((*i - 1) as usize))",
    )
    txt = txt.replace(
        "l.iter().position(|x| x.spade_eq(other))",
        "l.find_pos_eq(other)",
    )
    txt = txt.replace(
        "l.insert(idx0, item);",
        "l.insert_at(idx0, item);",
    )
    txt = txt.replace(
        "Ok(l.remove((i - 1) as usize))",
        "Ok(l.remove_raw((i - 1) as usize))",
    )
    txt = txt.replace(
        "if let Some(pos) = l.iter().position(|x| x.spade_eq(&other)) { Ok(l.remove(pos)) } else { Ok(Value::Null) }",
        "Ok(l.remove_eq(&other).unwrap_or(Value::Null))",
    )
    txt = txt.replace(
        "for item in l.borrow().iter() {",
        "for item in l.borrow().to_vec_cloned() {",
    )
    # Fix `callable_method: Some((Box::new(Value::List(pos)), BuiltinKind::ListAdd))` where `pos` was Vec<Value>
    txt = re.sub(
        r"(let\s+(?:mut\s+)?pos\s*=\s*Rc::new\(RefCell::new\()(Vec::new\(\)|vec!\[.*?\])(\)\);)(.*?)Value::List\(pos\)",
        r"\1ListData::from_values(\2)\3Value::List(pos)",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    txt = txt.replace(
        "callable_method: Some((Box::new(Value::List(pos)), BuiltinKind::ListAdd)),",
        "callable_method: Some((Box::new(Value::List(Rc::clone(&pos))), BuiltinKind::ListAdd)),",
    )
    # Fallback if `pos` was still Rc<RefCell<Vec<Value>>> (e.g. initialized without `let pos = Rc::new(...)`)
    if "let pos = Rc::new(RefCell::new(ListData::" not in txt:
        txt = txt.replace(
            "Value::List(Rc::clone(&pos))",
            "Value::List(Rc::new(RefCell::new(ListData::from_values(pos.borrow().clone()))))",
        )

'''

if "Extra ListData compatibility patches" not in txt:
    if anchor not in txt:
        raise RuntimeError("Could not find vp.write_text anchor in patch_gamedev_3fixes.py")
    txt = txt.replace(anchor, extra_vm_fixes + anchor, 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] Updated patch_gamedev_3fixes.py cleanly. Running it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
