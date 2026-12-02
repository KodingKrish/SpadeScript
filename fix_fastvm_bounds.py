#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VM_RS = ROOT / "src" / "vm.rs"
BC_RS = ROOT / "src" / "bytecode.rs"

def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8")
    if new in txt:
        print(f"  [skip] {path.name}: {label} already patched")
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name} ({label})")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")
    print(f"  [ok]   {path.name}: {label}")

# 1) Bounds-check num_locals in src/bytecode.rs against OOM on corrupted .ssbc
sub_once(
    BC_RS,
    "            let label = r.read_opt_str()?;\n            let num_locals = r.read_usize()?;",
    "            let label = r.read_opt_str()?;\n            let num_locals = r.read_usize()?;\n            if num_locals > 65_536 { return Err(SpadeError::compile(\"Corrupted bytecode: num_locals exceeds limit\", None)); }",
    "cap_num_locals",
)

# 2) Bounds-check LoadLocal / DeclareLocal / StoreLocal / LockLocal in src/vm.rs
old_locals = """            OpCode::LoadLocal(slot) => {
                let val = self.frames.last().unwrap().locals[*slot].value.clone();
                self.stack.push(val);
            }
            OpCode::DeclareLocal { slot, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(*ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                }
                let s = &mut self.frames.last_mut().unwrap().locals[*slot];
                s.value = value; s.locked = *locked; s.forced_type = *forced_type;
            }
            OpCode::StoreLocal(slot) => {
                let value = self.pop_val()?;
                let s = &mut self.frames.last_mut().unwrap().locals[*slot];
                assign_slot("<local>", s, value)?;
            }
            OpCode::LockLocal(slot) => {
                self.frames.last_mut().unwrap().locals[*slot].locked = true;
            }"""

new_locals = """            OpCode::LoadLocal(slot) => {
                let val = self.frames.last().unwrap().locals.get(*slot)
                    .ok_or_else(|| SpadeError::runtime(format!("Local slot {slot} out of bounds")))?
                    .value.clone();
                self.stack.push(val);
            }
            OpCode::DeclareLocal { slot, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(*ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                }
                let s = self.frames.last_mut().unwrap().locals.get_mut(*slot)
                    .ok_or_else(|| SpadeError::runtime(format!("Local slot {slot} out of bounds")))?;
                s.value = value; s.locked = *locked; s.forced_type = *forced_type;
            }
            OpCode::StoreLocal(slot) => {
                let value = self.pop_val()?;
                let s = self.frames.last_mut().unwrap().locals.get_mut(*slot)
                    .ok_or_else(|| SpadeError::runtime(format!("Local slot {slot} out of bounds")))?;
                assign_slot("<local>", s, value)?;
            }
            OpCode::LockLocal(slot) => {
                let s = self.frames.last_mut().unwrap().locals.get_mut(*slot)
                    .ok_or_else(|| SpadeError::runtime(format!("Local slot {slot} out of bounds")))?;
                s.locked = true;
            }"""

sub_once(VM_RS, old_locals, new_locals, "bounds_check_locals")

# 3) Clean up the 2 compiler warnings in src/vm.rs
sub_once(
    VM_RS,
    "    fn invoke_fn_slice(&mut self, fn_idx: usize, args: &[Value]) -> Result<(), SpadeError> {\n        if self.frames.len() >= MAX_CALL_DEPTH {\n            return Err(SpadeError::runtime(format!(\"Maximum call depth ({MAX_CALL_DEPTH}) exceeded\")));\n        }\n        let mut scope = self.take_scope(None);",
    "    fn invoke_fn_slice(&mut self, fn_idx: usize, args: &[Value]) -> Result<(), SpadeError> {\n        if self.frames.len() >= MAX_CALL_DEPTH {\n            return Err(SpadeError::runtime(format!(\"Maximum call depth ({MAX_CALL_DEPTH}) exceeded\")));\n        }\n        let scope = self.take_scope(None);",
    "unused_mut_scope",
)

dead_methods = """    fn binary_add(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x + y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 + y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x + y as f64),
            (Value::Str(x), o) => Value::Str(format!("{x}{}", o.to_spade_string())),
            (o, Value::Str(y)) => Value::Str(format!("{}{y}", o.to_spade_string())),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot add {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_num(&mut self, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(float_op(x, y)),
            (Value::Int(x), Value::Float(y)) => Value::Float(float_op(x as f64, y)),
            (Value::Float(x), Value::Int(y)) => Value::Float(float_op(x, y as f64)),
            (x, y) => return Err(SpadeError::runtime(format!("Numeric op invalid on {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

"""
sub_once(VM_RS, dead_methods, "", "remove_dead_add_num")

dead_cmp = """    fn binary_cmp(&mut self, int_cmp: fn(i64, i64) -> bool, float_cmp: fn(f64, f64) -> bool) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => int_cmp(x, y), (Value::Float(x), Value::Float(y)) => float_cmp(x, y),
            (Value::Int(x), Value::Float(y)) => float_cmp(x as f64, y), (Value::Float(x), Value::Int(y)) => float_cmp(x, y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(Value::Bool(res)); Ok(())
    }
"""
sub_once(VM_RS, dead_cmp, "", "remove_dead_cmp")

print("\nRunning RunAllSSV_1.py...")
sys.exit(subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT).returncode)
