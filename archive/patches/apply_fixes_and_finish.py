#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def replace_all_req(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Anchor not found in {path.name}: {label}")
    path.write_text(txt.replace(old, new), encoding="utf-8")
    print(f"  [patched] {path.name}: {label}")


# 1) Fix Step 2 (compiler.rs): always push Positional args before Named args
old_arg_loop = """                for arg in args {
                    match arg {
                        CallArg::Positional(e) => { self.compile_expr(e, chunk)?; pos_argc += 1; }
                        CallArg::Named { key, value } => { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                    }
                }"""
new_arg_loop = """                for arg in args {
                    if let CallArg::Positional(e) = arg { self.compile_expr(e, chunk)?; pos_argc += 1; }
                }
                for arg in args {
                    if let CallArg::Named { key, value } = arg { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                }"""
replace_all_req(ROOT / "step2_parser_compiler.py", old_arg_loop, new_arg_loop, "positional_before_named")

# 2) Fix Step 3 (vm.rs): check stdlib_module_exports before CWD fallback
old_imp = """        let mut candidates = Vec::new();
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

        if let Some(path) = candidates.into_iter().find(|p| p.is_file()) {"""

new_imp = """        let mut base_cands = Vec::new();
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

        if let Some(path) = chosen_path.or_else(|| fallback_cands.into_iter().find(|p| p.is_file())) {"""
replace_all_req(ROOT / "step3_vm.py", old_imp, new_imp, "stdlib_before_cwd")

# 3) Fix Step 4 (codegen_c.rs): forward-declare ss_set_str_len above ss_str
replace_all_req(
    ROOT / "step4_codegen_ffi_main_tests.py",
    '        """static inline SSVal ss_str(const char *s) {',
    '        """static void ss_set_str_len(const char *ptr, size_t len);\nstatic inline SSVal ss_str(const char *s) {',
    "forward_decl_ss_set_str_len",
)

for script in (
    "step1_lex_ast_stdlib_bc.py",
    "step2_parser_compiler.py",
    "step3_vm.py",
    "step4_codegen_ffi_main_tests.py",
):
    print(f"\n>>> Running {script} ...")
    rc = subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT).returncode
    if rc != 0:
        sys.exit(rc)

sys.exit(0)
