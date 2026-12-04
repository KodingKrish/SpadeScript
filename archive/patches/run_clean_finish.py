#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


# 1) Re-run steps 1, 2, and 3 to ensure lexer, ast, stdlib, bytecode, parser, compiler, and vm are up-to-date
for step in ("step1_lex_ast_stdlib_bc.py", "step2_parser_compiler.py", "step3_vm.py"):
    p = ROOT / step
    if p.is_file():
        print(f">>> Running {step} ...")
        res = subprocess.run([sys.executable, str(p)], cwd=ROOT)
        if res.returncode != 0:
            sys.exit(res.returncode)

# 2) Idempotently patch src/codegen_c.rs
cp = ROOT / "src" / "codegen_c.rs"
ctxt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")

# Ensure ss_set_str_len forward declaration exists before ss_str
if "static void ss_set_str_len(const char *ptr, size_t len);" not in ctxt:
    ctxt = ctxt.replace(
        "static inline SSVal ss_str(const char *s) {",
        "static void ss_set_str_len(const char *ptr, size_t len);\nstatic inline SSVal ss_str(const char *s) {",
        1,
    )

# Ensure ss_str records the string length in the cache table
if "ss_set_str_len(copy, n);" not in ctxt:
    ctxt = ctxt.replace(
        "    memcpy(copy, s, n + 1);\n    return ss_str_take(copy);",
        "    memcpy(copy, s, n + 1);\n    ss_set_str_len(copy, n);\n    return ss_str_take(copy);",
        1,
    )

# Ensure GetImport handles alias and godot modules
if "Use VM for aliased/godot imports" not in ctxt:
    ctxt = ctxt.replace(
        "if let Stmt::GetImport { module, .. } = s {",
        'if let Stmt::GetImport { module, alias, .. } = s {\n                if alias.is_some() || module == "godot" || module == "godot.ss" { return Err(SpadeError::compile("Use VM for aliased/godot imports", None)); }',
        1,
    )

# Ensure EventDecl handles visibility
ctxt = ctxt.replace(
    "Stmt::EventDecl { name, body, .. } => {",
    "Stmt::EventDecl { visibility: _, name, body, .. } => {",
)

# Ensure ProgramInit includes subfunctions
ctxt = ctxt.replace(
    "init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, label, span });",
    "init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, subfunctions: Vec::new(), label, span });",
)

# Ensure emit_fn_def guards against subfunctions in AOT mode
if "!d.subfunctions.is_empty()" not in ctxt:
    ctxt = ctxt.replace(
        "    fn emit_fn_def(&mut self, d: &FnDecl) -> Result<(), SpadeError> {",
        '    fn emit_fn_def(&mut self, d: &FnDecl) -> Result<(), SpadeError> {\n        if !d.subfunctions.is_empty() { return Err(SpadeError::compile("Subfunctions use VM", Some(d.span))); }',
        1,
    )

cp.write_text(ctxt, encoding="utf-8")
print("  [ok] src/codegen_c.rs verified and patched")

# 3) Compile and test
env = cargo_env()
cargo = shutil.which("cargo", path=env.get("PATH"))
if not cargo:
    raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

print("\n>>> Running cargo test ...")
subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

print("\n>>> Running cargo build --release ...")
subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

# Keep dist/linux binary up-to-date
rel_bin = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
dist_lin = ROOT / "dist" / "linux" / "spadescript"
if dist_lin.parent.is_dir() and rel_bin.is_file():
    shutil.copy2(rel_bin, dist_lin)
    os.chmod(dist_lin, 0o755)
    print(f"  [sync] Updated {dist_lin}")

print("\n=== SUCCESS: All sources compiled and tested cleanly! ===")
