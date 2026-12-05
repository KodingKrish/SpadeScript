#!/usr/bin/env python3
"""
patch_hoisting.py — Patches SpadeScript Rust sources for order-independent
function/class/set/event/NodeFig hoisting across all scopes.
Designed to live in ~/SpadeScript/archive/patches/ and auto-locate the repo root.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def find_project_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "compiler.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root (Cargo.toml + src/compiler.rs)")


ROOT = find_project_root()
BACKUP = ROOT / ".upgrade_backup_hoisting"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("src", "tests"):
        s = ROOT / rel
        if s.is_dir():
            shutil.copytree(s, BACKUP / rel)


def restore() -> None:
    for rel in ("src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


def patch_compiler() -> None:
    ast_txt = (ROOT / "src" / "ast.rs").read_text(encoding="utf-8")
    has_nodefig = "NodeFigDecl" in ast_txt

    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "fn compile_stmt_list(" in txt:
        print("  [skip] src/compiler.rs already has compile_stmt_list")
        return

    nodefig_arm = "\n                | Stmt::NodeFigDecl(_)" if has_nodefig else ""
    helpers = f"""    fn is_hoisted_decl(stmt: &Stmt) -> bool {{
        matches!(
            stmt,
            Stmt::DefineFn(_)
                | Stmt::ClassDecl {{ .. }}
                | Stmt::SetDecl {{ .. }}
                | Stmt::EventDecl {{ .. }}{nodefig_arm}
        )
    }}

    fn compile_stmt_list(&mut self, stmts: &[Stmt], chunk: &mut Chunk) -> Result<(), SpadeError> {{
        for stmt in stmts {{
            if Self::is_hoisted_decl(stmt) {{
                self.compile_stmt(stmt, chunk)?;
            }}
        }}
        for stmt in stmts {{
            if !Self::is_hoisted_decl(stmt) {{
                self.compile_stmt(stmt, chunk)?;
            }}
        }}
        Ok(())
    }}
"""

    anchor = "    pub fn compile(mut self, program: &Program) -> Result<CompiledModule, SpadeError> {"
    if anchor not in txt:
        raise RuntimeError("Missing Compiler::compile anchor in src/compiler.rs")

    # 1) Replace top-level loop in compile()
    txt, n_top = re.subn(
        r"for stmt in &program\.statements \{\s*self\.compile_stmt\(stmt, &mut top_level\)\?;\s*\}",
        "self.compile_stmt_list(&program.statements, &mut top_level)?;",
        txt,
        count=1,
    )
    if n_top != 1:
        raise RuntimeError("Could not patch top-level loop in Compiler::compile")

    # 2) Inject helper methods right after compile() opening or before compile()
    txt = txt.replace(anchor, helpers + "\n" + anchor, 1)

    # 3) Route block / fn / set / event / attempt statement loops through compile_stmt_list
    txt = re.sub(
        r"for s in stmts \{\s*self\.compile_stmt\(s, chunk\)\?;\s*\}",
        "self.compile_stmt_list(stmts, chunk)?;",
        txt,
    )
    txt = re.sub(
        r"for s in &decl\.body \{\s*self\.compile_stmt\(s, &mut fn_chunk\)\?;\s*\}",
        "self.compile_stmt_list(&decl.body, &mut fn_chunk)?;",
        txt,
    )
    txt = re.sub(
        r"for s in (body|eb|try_body|handle_body) \{\s*self\.compile_stmt\(s, chunk\)\?;\s*\}",
        r"self.compile_stmt_list(\1, chunk)?;",
        txt,
    )
    txt = re.sub(
        r"for s in body \{\s*self\.compile_stmt\(s, &mut (bc|b_chunk|ev_chunk)\)\?;\s*\}",
        r"self.compile_stmt_list(body, &mut \1)?;",
        txt,
    )

    cp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/compiler.rs: added 2-pass declaration hoisting (compile_stmt_list)")


def patch_vm_source_map_jump() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "min_by_key(|sp| (sp.line, sp.col, sp.ip))" in txt:
        print("  [skip] src/vm.rs JumpSource already uses min_by_key")
        return

    pat = re.compile(
        r"""if let Some\(sp\) = (chunk|frame\.chunk)\.source_map\.iter\(\)\s*"""
        r"""\.find\(\|sp\| sp\.line > target_line \|\| \(sp\.line == target_line && sp\.col >= target_col\)\)\s*"""
        r"""\.or_else\(\|\| \1\.source_map\.iter\(\)\.find\(\|sp\| sp\.line >= target_line\)\)""",
        re.DOTALL,
    )
    repl = (
        r"if let Some(sp) = \1.source_map.iter()\n"
        r"                        .filter(|sp| sp.line > target_line || (sp.line == target_line && sp.col >= target_col))\n"
        r"                        .min_by_key(|sp| (sp.line, sp.col, sp.ip))\n"
        r"                        .or_else(|| \1.source_map.iter().filter(|sp| sp.line >= target_line).min_by_key(|sp| (sp.line, sp.col, sp.ip)))"
    )
    txt, n = pat.subn(repl, txt, count=1)
    if n == 1:
        vp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/vm.rs: updated JumpSource to ignore hoisted line order")
    else:
        print("  [warn] src/vm.rs JumpSource pattern not matched (skipped)")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    if not tp.is_file():
        return
    txt = tp.read_text(encoding="utf-8")
    if "fn test_function_hoisting_order_independent" in txt:
        print("  [skip] tests/spadescript_tests.rs already has hoisting test")
        return

    hoist_test = r'''
#[test]
fn test_function_hoisting_order_independent() {
    let src = r#"
        // Call functions, classes, sets, and events BEFORE their definitions
        mango[];
        write[is_even[6]];
        write[is_odd[5]];

        var b = [HoistedBox[21]];
        write[b.dbl[]];
        hoisted_set[2];
        run_event[hoisted_ev];

        define mango[] {
            write["hello world"];
        };

        define is_even[n] {
            if[n = 0] then { return[True]; };
            return[is_odd[n - 1]];
        };

        define is_odd[n] {
            if[n = 0] then { return[False]; };
            return[is_even[n - 1]];
        };

        class HoistedBox[v, self] {
            define _loadout_ { self.v = v };
            define dbl[self] { return[self.v * 2] };
        };

        set["hoisted_set"] {
            case[2] { write["set_ok"]; };
        };

        event hoisted_ev {
            write["ev_ok"];
        };

        program initalize[] {
            nested_bottom[];
            define nested_bottom[] {
                write["nested_ok"];
            };
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("hoisting test failed");
    assert_eq!(
        host.output,
        vec!["hello world", "True", "True", "42", "set_ok", "ev_ok", "nested_ok"]
    );
}
'''
    tp.write_text(txt.rstrip() + "\n" + hoist_test.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_function_hoisting_order_independent")


def verify_and_build() -> None:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

    print("\n[1/4] Running cargo test ...")
    subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

    print("\n[2/4] Building release binary (cargo build --release) ...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

    exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    dist_lin = ROOT / "dist" / "linux" / "spadescript"
    if dist_lin.parent.is_dir() and exe.is_file():
        shutil.copy2(exe, dist_lin)
        os.chmod(dist_lin, 0o755)
        print(f"  [ok]   Updated {dist_lin}")

    print("\n[3/4] Live smoke test (calling mango[] before define mango[]) ...")
    with tempfile.TemporaryDirectory() as tmp:
        ss = Path(tmp) / "hoist_demo.ss"
        ssbc = Path(tmp) / "hoist_demo.ssbc"
        ss.write_text('mango[];\n\ndefine mango[] {\n    write["hello world"];\n};\n', encoding="utf-8")

        p_vm = subprocess.run([str(exe), "run", str(ss)], env={**env, "SPADE_VM": "1"}, text=True, capture_output=True, check=True)
        assert p_vm.stdout.strip() == "hello world", f"VM output mismatch: {p_vm.stdout!r}"

        subprocess.run([str(exe), "compile", str(ss), "-o", str(ssbc)], env=env, text=True, capture_output=True, check=True)
        p_bc = subprocess.run([str(exe), "run", str(ssbc)], env=env, text=True, capture_output=True, check=True)
        assert p_bc.stdout.strip() == "hello world", f".ssbc output mismatch: {p_bc.stdout!r}"
        print(f"  [PASS] Output verified (.ss & .ssbc): {p_vm.stdout.strip()!r}")

    if (ROOT / "RunAllSSV_1.py").is_file():
        print("\n[4/4] Running RunAllSSV_1.py ...")
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT, env=env, check=True)
    else:
        print("\n[4/4] RunAllSSV_1.py not found (skipped).")


def main() -> int:
    print(f"[Info] Patcher location : {Path(__file__).resolve()}")
    print(f"[Info] SpadeScript root : {ROOT}")
    backup()
    try:
        patch_compiler()
        patch_vm_source_map_jump()
        patch_tests()
        verify_and_build()
        print("\n=== HOISTING PATCH & VERIFICATION COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Patch failed: {exc}\nRolling back src/ and tests/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
