#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path

p = Path("AutoPatchValidateSSV_1.py")
src = p.read_text(encoding="utf-8")

rule06_funcs = r'''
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
'''

if "probe_cross_module_global_fn" not in src:
    anchor = "@dataclass(frozen=True)\nclass PatchRule:"
    rule_line = '    PatchRule("06_vm_cross_module_global_fn_rebase", True, probe_cross_module_global_fn, patch_cross_module_global_fn),\n]'
    assert anchor in src, "Anchor not found in AutoPatchValidateSSV_1.py"
    src = src.replace(anchor, rule06_funcs + "\n\n" + anchor, 1)
    src = src.replace("    PatchRule(\"05_parser_fstring_trailing_tokens\", True, probe_fstring_trailing_tokens, patch_fstring_trailing_tokens),\n]",
                      "    PatchRule(\"05_parser_fstring_trailing_tokens\", True, probe_fstring_trailing_tokens, patch_fstring_trailing_tokens),\n" + rule_line, 1)
    compile(src, str(p), "exec")
    p.write_text(src, encoding="utf-8")
    print("Added Rule 06 to AutoPatchValidateSSV_1.py.")

sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
