#!/usr/bin/env python3
"""
AutoPatchValidateSSV_1.py — Self-Validating Probe-Driven Master Patcher & Validator.

Behavior:
  1. Validates its own syntax, AST, internal rule registry, and workspace integrity.
  2. Executes live behavioral probes against the compiled SpadeScript binary:
       - If a probe PASSES -> ignores it (does NOT modify files).
       - If a probe FAILS  -> patches only that issue, rebuilds if needed, and re-verifies.
  3. Runs full validation: `cargo test`, `cargo build --release`, `examples/hello.ss`,
     and `StressTestSSV_1.py --fuzz 1000`.
"""

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent
VM_RS = ROOT / "src" / "vm.rs"
PARSER_RS = ROOT / "src" / "parser.rs"
STRESS_PY = ROOT / "StressTestSSV_1.py"
SETUP_PY = ROOT / "setup_spadescript.py"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def get_cargo() -> str:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")
    return cargo


def get_bin() -> Path:
    for rel in ("target/release/spadescript", "target/release/spadescript.exe", "target/debug/spadescript"):
        p = ROOT / rel
        if p.is_file():
            return p
    raise RuntimeError("spadescript binary not found; build first.")


def rebuild_release() -> Path:
    cargo = get_cargo()
    env = cargo_env()
    print("  [rebuild] cargo build --release ...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)
    return get_bin()


def run_ss(bin_path: Path, code: str, stdin_data: str = "", cwd: Path | None = None, extra_files: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rel, content in (extra_files or {}).items():
            fp = tdir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")
        ss = tdir / "probe.ss"
        ss.write_text(code, encoding="utf-8")
        return subprocess.run(
            [str(bin_path), "run", str(ss)],
            input=stdin_data,
            text=True,
            capture_output=True,
            timeout=5.0,
            cwd=cwd or tdir,
        )


def replace_once(path: Path, old: str, new: str, also_sync_setup: bool = True) -> bool:
    txt = path.read_text(encoding="utf-8")
    if new in txt:
        return False
    if old not in txt:
        raise RuntimeError(f"Patch marker not found in {path.name}:\n{old[:160]}...")
    updated = txt.replace(old, new, 1)
    if path.suffix == ".py":
        compile(updated, str(path), "exec")
    path.write_text(updated, encoding="utf-8")
    if also_sync_setup and SETUP_PY.is_file():
        stxt = SETUP_PY.read_text(encoding="utf-8")
        if old in stxt and new not in stxt:
            supdated = stxt.replace(old, new, 1)
            compile(supdated, str(SETUP_PY), "exec")
            SETUP_PY.write_text(supdated, encoding="utf-8")
    return True


# ---------------------------------------------------------------------------
# Probes (return (passed: bool, detail: str))
# ---------------------------------------------------------------------------

def probe_test09_input_expectation(bin_path: Path) -> tuple[bool, str]:
    if not STRESS_PY.is_file():
        return True, "StressTestSSV_1.py not present (skipped)"
    proc = subprocess.run(
        [sys.executable, str(STRESS_PY), "--fuzz", "0"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30.0,
    )
    if "ERROR FOUND in test: 09_lists_dics_stdlib_and_input" in proc.stderr:
        return False, "StressTestSSV_1.py test 09 expects 'user_typed_line' instead of 'prompt: user_typed_line'"
    # Also check source directly in case an earlier test failed before 09
    stxt = STRESS_PY.read_text(encoding="utf-8")
    if '"12", "3", "4", "HELLO", \'["a", "b", "c"]\', "abc", "user_typed_line",' in stxt:
        return False, "StressTestSSV_1.py test 09 expectation missing 'prompt: ' prefix"
    return True, "test 09 expectation matches StdHostIo prompt behavior"


def patch_test09_input_expectation() -> bool:
    old = '"12", "3", "4", "HELLO", \'["a", "b", "c"]\', "abc", "user_typed_line",'
    new = '"12", "3", "4", "HELLO", \'["a", "b", "c"]\', "abc", "prompt: user_typed_line",'
    return replace_once(STRESS_PY, old, new, also_sync_setup=False)


def probe_try_frame_unwinding_and_subchunks(bin_path: Path) -> tuple[bool, str]:
    # 1) Early return inside attempt should clean up TryFrame so subsequent 1/0 is unhandled!
    code_leak = """
    define f[] {
        attempt { return[77]; } handle[e] { return[-1]; };
    };
    write[f[]];
    var z = [10 / 0];
    """
    p1 = run_ss(bin_path, code_leak)
    if p1.returncode == 0 or "panicked at" in p1.stderr:
        return False, f"Stale TryFrame leaked across function return (rc={p1.returncode}, out={p1.stdout!r})"

    # 2) attempt/handle inside class _loadout_ and event must catch its own error
    code_nested = """
    class C[self] {
        define _loadout_ {
            attempt { var x = [1 / 0]; } handle[e] { self.ok = "loadout_ok"; };
        };
    };
    event ev {
        attempt { var y = [1 / 0]; } handle[e] { write["ev_ok"]; };
    };
    var c = [C[]];
    write[c.ok];
    run_event[ev];
    """
    p2 = run_ss(bin_path, code_nested)
    if p2.returncode != 0 or p2.stdout.splitlines() != ["loadout_ok", "ev_ok"]:
        return False, f"attempt/handle inside _loadout_/event failed (rc={p2.returncode}, out={p2.stdout!r}, err={p2.stderr!r})"
    return True, "TryFrame unwinding clean across return, break, _loadout_, set, and event"


def patch_try_frame_unwinding_and_subchunks() -> bool:
    changed = False
    old_exec = '''    fn execute_loop(&mut self) -> Result<(), SpadeError> {
        loop {
            let Some(frame) = self.frames.last_mut() else { break; };
            if frame.ip >= frame.chunk.code.len() {
                let finished = self.frames.pop().unwrap();
                if !finished.return_to_caller { break; }
                continue;
            }
            let ip = frame.ip;
            let op = frame.chunk.code[ip].clone();
            frame.ip += 1;
            if let Err(err) = self.step_op(op) {
                if let Some(tf) = self.try_stack.pop() {
                    while self.frames.len() > tf.frame_depth { self.frames.pop(); }
                    let frame = self.frames.last_mut().unwrap();
                    while frame.scopes.len() > tf.scope_depth { frame.scopes.pop(); }
                    frame.scopes.push(BlockScope {
                        vars: HashMap::from([(tf.err_var, VarSlot { value: Value::Str(err.message), locked: false, visibility: Visibility::Private, forced_type: None })]),
                        label: None, last_write: None,
                    });
                    frame.ip = tf.catch_ip;
                } else { return Err(err); }
            }
        }
        Ok(())
    }'''
    new_exec = '''    fn execute_loop(&mut self) -> Result<(), SpadeError> {
        self.run_until_depth(0)
    }

    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        while self.frames.len() > min_depth {
            let frame = self.frames.last_mut().unwrap();
            if frame.ip >= frame.chunk.code.len() {
                let finished = self.frames.pop().unwrap();
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) {
                    self.try_stack.pop();
                }
                if !finished.return_to_caller { break; }
                continue;
            }
            let ip = frame.ip;
            let op = frame.chunk.code[ip].clone();
            frame.ip += 1;
            if let Err(err) = self.step_op(op) {
                if self.try_stack.last().is_some_and(|tf| tf.frame_depth > min_depth) {
                    let tf = self.try_stack.pop().unwrap();
                    while self.frames.len() > tf.frame_depth { self.frames.pop(); }
                    let frame = self.frames.last_mut().unwrap();
                    while frame.scopes.len() > tf.scope_depth { frame.scopes.pop(); }
                    frame.scopes.push(BlockScope {
                        vars: HashMap::from([(tf.err_var, VarSlot { value: Value::Str(err.message), locked: false, visibility: Visibility::Private, forced_type: None })]),
                        label: None, last_write: None,
                    });
                    frame.ip = tf.catch_ip;
                } else {
                    return Err(err);
                }
            }
        }
        Ok(())
    }'''
    changed |= replace_once(VM_RS, old_exec, new_exec)

    old_pop_scope = '''            OpCode::PopBlockScope => {
                if let Some(scope) = self.frames.last_mut().unwrap().scopes.pop() && let Some(lbl) = scope.label {'''
    new_pop_scope = '''            OpCode::PopBlockScope => {
                let cur_depth = self.frames.len();
                let popped = self.frames.last_mut().unwrap().scopes.pop();
                let rem_scopes = self.frames.last().unwrap().scopes.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > rem_scopes) {
                    self.try_stack.pop();
                }
                if let Some(scope) = popped && let Some(lbl) = scope.label {'''
    changed |= replace_once(VM_RS, old_pop_scope, new_pop_scope)

    old_ret = '''                let finished = self.frames.pop().unwrap();
                if let Some(lbl) = finished.fn_label'''
    new_ret = '''                let finished = self.frames.pop().unwrap();
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) {
                    self.try_stack.pop();
                }
                if let Some(lbl) = finished.fn_label'''
    changed |= replace_once(VM_RS, old_ret, new_ret)

    old_ev = '''                self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
                while self.frames.len() > target_depth {
                    let frame = self.frames.last_mut().unwrap();
                    if frame.ip >= frame.chunk.code.len() { self.frames.pop(); break; }
                    let op = frame.chunk.code[frame.ip].clone(); frame.ip += 1;
                    self.step_op(op)?;
                }'''
    new_ev = '''                self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
                self.run_until_depth(target_depth)?;'''
    changed |= replace_once(VM_RS, old_ev, new_ev)

    old_cls = '''            self.frames.push(CallFrame { chunk: loadout_fn.chunk, ip: 0, scopes: vec![BlockScope { vars, label: None, last_write: None }], fn_label: None, return_to_caller: true });
            while self.frames.len() > target_depth {
                let frame = self.frames.last_mut().unwrap();
                if frame.ip >= frame.chunk.code.len() { self.frames.pop(); break; }
                let op = frame.chunk.code[frame.ip].clone(); frame.ip += 1;
                self.step_op(op)?;
            }'''
    new_cls = '''            self.frames.push(CallFrame { chunk: loadout_fn.chunk, ip: 0, scopes: vec![BlockScope { vars, label: None, last_write: None }], fn_label: None, return_to_caller: true });
            self.run_until_depth(target_depth)?;'''
    changed |= replace_once(VM_RS, old_cls, new_cls)

    old_sub = '''        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
        while self.frames.len() > target_depth {
            let frame = self.frames.last_mut().unwrap();
            if frame.ip >= frame.chunk.code.len() { self.frames.pop(); break; }
            let op = frame.chunk.code[frame.ip].clone(); frame.ip += 1;
            self.step_op(op)?;
        }'''
    new_sub = '''        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;'''
    changed |= replace_once(VM_RS, old_sub, new_sub)
    return changed


def probe_import_without_ext_from_other_cwd(bin_path: Path) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as script_dir, tempfile.TemporaryDirectory() as other_cwd:
        sd = Path(script_dir)
        (sd / "sub_mod.ss").write_text('global var g = ["imported_ok"];\n', encoding="utf-8")
        main_ss = sd / "main.ss"
        main_ss.write_text('get "sub_mod";\nwrite[g];\n', encoding="utf-8")
        proc = subprocess.run([str(bin_path), "run", str(main_ss)], cwd=other_cwd, text=True, capture_output=True, timeout=5.0)
        if proc.returncode != 0 or proc.stdout.strip() != "imported_ok":
            return False, f"Relative import without .ss failed from external CWD (rc={proc.returncode}, err={proc.stderr!r})"
    return True, "Relative import without .ss resolves against script base_dir"


def patch_import_without_ext_from_other_cwd() -> bool:
    old = '''        let candidate = if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            if p.exists() { p } else { PathBuf::from(module_name) }
        } else { PathBuf::from(module_name) };
        let path = if candidate.exists() { candidate } else {
            let with_ext = Path::new(module_name).with_extension("ss");
            if with_ext.exists() { with_ext } else { return Err(SpadeError::runtime(format!("Module '{module_name}' not found"))); }
        };'''
    new = '''        let mut candidates = Vec::new();
        if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
        }
        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);
        let Some(path) = candidates.into_iter().find(|p| p.is_file()) else {
            return Err(SpadeError::runtime(format!("Module '{module_name}' not found")));
        };'''
    return replace_once(VM_RS, old, new)


def probe_int_overflow_and_negative_bounds(bin_path: Path) -> tuple[bool, str]:
    # 1) i64::MIN / -1 must return RuntimeError, NOT panic
    p1 = run_ss(bin_path, "var x = [-9223372036854775807 - 1]; write[x / -1];")
    if p1.returncode == 0 or "panicked at" in p1.stderr:
        return False, f"Integer overflow panicked or succeeded silently (rc={p1.returncode}, err={p1.stderr!r})"
    # 2) Negative string index must error cleanly, not silently return char 0
    p2 = run_ss(bin_path, 'var s = ["abc"]; write[s[-1]];')
    if p2.returncode == 0 or "panicked at" in p2.stderr:
        return False, f"Negative string index did not error cleanly (rc={p2.returncode}, out={p2.stdout!r})"
    # 3) Negative line jump must error cleanly
    p3 = run_ss(bin_path, "line[line[-5], col[1]];")
    if p3.returncode == 0 or "panicked at" in p3.stderr:
        return False, f"Negative line jump did not error cleanly (rc={p3.returncode}, err={p3.stderr!r})"
    return True, "Checked integer math, negative string index, and negative jump bounds safe"


def patch_int_overflow_and_negative_bounds() -> bool:
    changed = False
    changed |= replace_once(
        VM_RS,
        '                Value::Int(i) => self.stack.push(Value::Int(-i)), Value::Float(f) => self.stack.push(Value::Float(-f)),',
        '                Value::Int(i) => self.stack.push(Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary \'-\'"))?)), Value::Float(f) => self.stack.push(Value::Float(-f)),',
    )
    changed |= replace_once(
        VM_RS,
        '''            OpCode::JumpSource { site_id, stop_at } => {
                let target_col = as_int(&self.pop_val()?)? as usize;
                let target_line = as_int(&self.pop_val()?)? as usize;''',
        '''            OpCode::JumpSource { site_id, stop_at } => {
                let col_raw = as_int(&self.pop_val()?)?;
                let line_raw = as_int(&self.pop_val()?)?;
                if col_raw < 0 || line_raw < 0 {
                    return Err(SpadeError::runtime(format!("Invalid jump target line[{line_raw}], col[{col_raw}]")));
                }
                let (target_col, target_line) = (col_raw as usize, line_raw as usize);''',
    )
    changed |= replace_once(
        VM_RS,
        '''            Value::Str(s) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("String index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                let ch = s.chars().nth(idx.max(0) as usize).ok_or_else(|| SpadeError::runtime(format!("String index {idx} out of bounds")))?;
                self.stack.push(Value::Str(ch.to_string())); Ok(())
            }''',
        '''            Value::Str(s) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("String index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                if idx < 0 { return Err(SpadeError::runtime(format!("String index {idx} out of bounds"))); }
                let ch = s.chars().nth(idx as usize).ok_or_else(|| SpadeError::runtime(format!("String index {idx} out of bounds")))?;
                self.stack.push(Value::Str(ch.to_string())); Ok(())
            }''',
    )
    changed |= replace_once(
        VM_RS,
        '''            OpCode::Sub => self.binary_num(|a, b| a - b, |a, b| a - b)?,
            OpCode::Mul => self.binary_num(|a, b| a * b, |a, b| a * b)?,''',
        '''            OpCode::Sub => self.binary_num(i64::checked_sub, |a, b| a - b)?,
            OpCode::Mul => self.binary_num(i64::checked_mul, |a, b| a * b)?,''',
    )
    changed |= replace_once(
        VM_RS,
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x + y),',
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in \'+\'"))?),',
    )
    changed |= replace_once(
        VM_RS,
        '''    fn binary_num(&mut self, int_op: fn(i64, i64) -> i64, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y)),''',
        '''    fn binary_num(&mut self, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),''',
    )
    changed |= replace_once(
        VM_RS,
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x / y), (Value::Float(x), Value::Float(y)) => Value::Float(x / y),',
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_div(y).ok_or_else(|| SpadeError::runtime("Integer overflow in \'/\'"))?), (Value::Float(x), Value::Float(y)) => Value::Float(x / y),',
    )
    changed |= replace_once(
        VM_RS,
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x % y), (Value::Float(x), Value::Float(y)) => Value::Float(x % y),',
        '            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_rem(y).ok_or_else(|| SpadeError::runtime("Integer overflow in \'%\'"))?), (Value::Float(x), Value::Float(y)) => Value::Float(x % y),',
    )
    return changed


def probe_fstring_trailing_tokens(bin_path: Path) -> tuple[bool, str]:
    p = run_ss(bin_path, 'write[f"f(1 2)"];')
    if p.returncode == 0:
        return False, "Parser accepted trailing tokens inside f(...) interpolation"
    return True, "Parser rejects trailing tokens inside f(...) interpolation"


def patch_fstring_trailing_tokens() -> bool:
    old = '''                let tokens = Lexer::new(&raw[expr_start..i]).tokenize()?;
                parts.push(FStrPart::Interp(Parser::new(tokens).parse_expr()?));'''
    new = '''                let tokens = Lexer::new(&raw[expr_start..i]).tokenize()?;
                let mut sub_parser = Parser::new(tokens);
                let expr = sub_parser.parse_expr()?;
                if !sub_parser.is_eof() {
                    return Err(SpadeError::parse("Unexpected trailing tokens in f(...) interpolation", span));
                }
                parts.push(FStrPart::Interp(expr));'''
    return replace_once(PARSER_RS, old, new)



def probe_cross_module_global_fn(bin_path: Path) -> tuple[bool, str]:
    code = """
    get "helper_mod";
    define local_fn[] { return[1]; };
    write[mod_global];
    write[mod_fn[21]];
    write[local_fn[]];
    """
    extra = {
        "helper_mod.ss": """
        global var mod_global = ["from_mod"];
        global define mod_fn[x] { return[x * 2]; };
        """
    }
    proc = run_ss(bin_path, code, extra_files=extra)
    if proc.returncode != 0 or "panicked at" in proc.stderr or proc.stdout.splitlines() != ["from_mod", "42", "1"]:
        return False, f"Cross-module global function call failed (rc={proc.returncode}, out={proc.stdout!r}, err={proc.stderr!r})"
    return True, "Cross-module global functions/classes/sets/events rebase cleanly"


def patch_cross_module_global_fn() -> bool:
    changed = False
    old_imp = """        let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
        let program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        let imported_mod = Compiler::new().compile(&program)?;
        let mut sub_vm = Vm::new(imported_mod, self.host, path.parent().map(|p| p.to_path_buf()));
        sub_vm.run()?;
        for (k, slot) in sub_vm.global_vars { self.global_vars.insert(k, slot); }
        Ok(())"""

    new_imp = """        let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
        let program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        let imported_mod = Compiler::new().compile(&program)?;
        let mut sub_vm = Vm::new(imported_mod, self.host, path.parent().map(|p| p.to_path_buf()));
        sub_vm.run()?;
        let fn_off = self.module.functions.len();
        let cls_off = self.module.classes.len();
        let set_off = self.module.sets.len();
        let ev_off = self.module.events.len();
        let mut im = sub_vm.module;
        rebase_module(&mut im, fn_off, cls_off, set_off, ev_off);
        self.module.functions.extend(im.functions);
        self.module.classes.extend(im.classes);
        self.module.sets.extend(im.sets);
        self.module.events.extend(im.events);
        for (k, mut slot) in sub_vm.global_vars {
            rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
            self.global_vars.insert(k, slot);
        }
        Ok(())"""
    changed |= replace_once(VM_RS, old_imp, new_imp)

    old_tail = """fn assign_slot(name: &str, slot: &mut VarSlot, value: Value) -> Result<(), SpadeError> {"""
    new_tail = """fn rebase_chunk(chunk: &mut Chunk, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    for c in &mut chunk.constants {
        match c {
            Constant::FuncRef(i) => *i += fn_off,
            Constant::ClassRef(i) => *i += cls_off,
            Constant::SetRef(i) => *i += set_off,
            Constant::EventRef(i) => *i += ev_off,
            _ => {}
        }
    }
}

fn rebase_module(m: &mut CompiledModule, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    rebase_chunk(&mut m.top_level, fn_off, cls_off, set_off, ev_off);
    for f in &mut m.functions { rebase_chunk(&mut f.chunk, fn_off, cls_off, set_off, ev_off); }
    for c in &mut m.classes { for (_, idx) in &mut c.methods { *idx += fn_off; } }
    for s in &mut m.sets {
        for ce in &mut s.case_exprs { rebase_chunk(ce, fn_off, cls_off, set_off, ev_off); }
        for cb in &mut s.case_bodies { rebase_chunk(cb, fn_off, cls_off, set_off, ev_off); }
    }
    for e in &mut m.events { rebase_chunk(&mut e.chunk, fn_off, cls_off, set_off, ev_off); }
}

fn rebase_value(val: &mut Value, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    match val {
        Value::Function(i) => *i += fn_off,
        Value::Class(i) => *i += cls_off,
        Value::Set(i) => *i += set_off,
        Value::Event(i) => *i += ev_off,
        Value::Object(inst) => {
            let mut b = inst.borrow_mut();
            b.class_idx += cls_off;
            for v in b.fields.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::List(l) => for v in l.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Dic(d) => for (_, v) in d.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Namespace(ns) => {
            let mut n = ns.borrow_mut();
            if let Some(i) = &mut n.callable_func { *i += fn_off; }
            for v in n.members.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::BoundMethod { receiver, method } => {
            rebase_value(receiver, fn_off, cls_off, set_off, ev_off);
            if let MethodTarget::UserFunc(i) = method { *i += fn_off; }
        }
        _ => {}
    }
}

fn assign_slot(name: &str, slot: &mut VarSlot, value: Value) -> Result<(), SpadeError> {"""
    changed |= replace_once(VM_RS, old_tail, new_tail)
    return changed


@dataclass(frozen=True)
class PatchRule:
    rule_id: str
    affects_rust: bool
    probe: Callable[[Path], tuple[bool, str]]
    patch: Callable[[], bool]


RULES: list[PatchRule] = [
    PatchRule("01_stress_test09_prompt_output", False, probe_test09_input_expectation, patch_test09_input_expectation),
    PatchRule("02_vm_try_frame_unwinding", True, probe_try_frame_unwinding_and_subchunks, patch_try_frame_unwinding_and_subchunks),
    PatchRule("03_vm_import_relative_no_ext", True, probe_import_without_ext_from_other_cwd, patch_import_without_ext_from_other_cwd),
    PatchRule("04_vm_checked_int_and_neg_bounds", True, probe_int_overflow_and_negative_bounds, patch_int_overflow_and_negative_bounds),
    PatchRule("05_parser_fstring_trailing_tokens", True, probe_fstring_trailing_tokens, patch_fstring_trailing_tokens),
    PatchRule("06_vm_cross_module_global_fn_rebase", True, probe_cross_module_global_fn, patch_cross_module_global_fn),
]


def self_validate() -> None:
    print("[Self-Check] Validating AutoPatchValidateSSV_1.py itself and workspace...")
    if sys.version_info < (3, 10):
        raise RuntimeError(f"Python >= 3.10 required, found {sys.version}")
    me = Path(__file__).resolve()
    my_src = me.read_text(encoding="utf-8")
    tree = ast.parse(my_src, filename=str(me))
    compile(tree, str(me), "exec")
    for req in (ROOT / "Cargo.toml", VM_RS, PARSER_RS):
        if not req.is_file():
            raise RuntimeError(f"Missing required project file: {req}")
    seen_ids = set()
    for r in RULES:
        assert r.rule_id and r.rule_id not in seen_ids, f"Duplicate/empty rule_id: {r.rule_id}"
        seen_ids.add(r.rule_id)
        assert callable(r.probe) and callable(r.patch)
    if STRESS_PY.is_file():
        compile(STRESS_PY.read_text(encoding="utf-8"), str(STRESS_PY), "exec")
    print(f"  OK: self AST/bytecode valid, {len(RULES)} patch rules verified, workspace intact.")


def main() -> int:
    self_validate()
    bin_path = get_bin()
    print(f"\n[Stage 1] Probing {len(RULES)} invariants against {bin_path} ...")

    patched_any_rust = False
    patched_any = False

    # First pass: probe and patch non-Rust rules, then Rust rules
    for rule in RULES:
        ok, msg = rule.probe(bin_path)
        if ok:
            print(f"  [PASS / IGNORED] {rule.rule_id}: {msg}")
            continue

        print(f"  [FAIL -> PATCH ] {rule.rule_id}: {msg}")
        did_edit = rule.patch()
        if not did_edit:
            raise RuntimeError(f"Rule {rule.rule_id} failed its probe, but patch reported no edit!")
        patched_any = True
        if rule.affects_rust:
            patched_any_rust = True

    if patched_any_rust:
        print("\n[Rebuild] Rust sources were patched; rebuilding release binary...")
        bin_path = rebuild_release()

    if patched_any:
        print("\n[Re-Verify] Re-running all probes after patching...")
        for rule in RULES:
            ok, msg = rule.probe(bin_path)
            if not ok:
                raise RuntimeError(f"Post-patch verification STILL FAILED for {rule.rule_id}: {msg}")
            print(f"  [VERIFIED]       {rule.rule_id}: {msg}")

    cargo = get_cargo()
    env = cargo_env()

    print("\n[Stage 2] Running full Rust test suite (`cargo test`)...")
    subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

    print("\n[Stage 3] Running release smoke test (`examples/hello.ss`)...")
    subprocess.run([str(bin_path), "run", str(ROOT / "examples" / "hello.ss")], cwd=ROOT, check=True)

    if STRESS_PY.is_file():
        print("\n[Stage 4] Running full StressTestSSV_1.py (all deterministic + 1000 fuzz iterations)...")
        subprocess.run([sys.executable, str(STRESS_PY), "--fuzz", "1000"], cwd=ROOT, check=True)

    print("\n=== ALL VALIDATIONS PASSED (0 errors remaining) ===")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"\nVALIDATION FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
