#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_ext"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def restore() -> None:
    if not BACKUP.is_dir():
        return
    for rel in ("Cargo.toml", "src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        elif d.is_file():
            d.unlink()
        if s.is_dir():
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)
    print("[FAILSAFE] Restored original workspace from .upgrade_backup_ext/")


def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


def patch_codegen_c() -> None:
    cp = ROOT / "src" / "codegen_c.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1) Fix ss_strlen_tab stale-length cache hazard in ss_str()
    sub_once(
        cp,
        """static void ss_set_str_len(const char *ptr, size_t len);
static inline SSVal ss_str(const char *s) {
    size_t n = strlen(s);
    char *copy = (char *)malloc(n + 1);
    memcpy(copy, s, n + 1);
    return ss_str_take(copy);
}""",
        """static void ss_set_str_len(const char *ptr, size_t len);
static inline SSVal ss_str(const char *s) {
    size_t n = strlen(s);
    char *copy = (char *)malloc(n + 1);
    memcpy(copy, s, n + 1);
    ss_set_str_len(copy, n);
    return ss_str_take(copy);
}""",
        "cg_ss_str_len",
    )

    # 2) Update flatten_imports for GetImport { module, alias, .. }
    sub_once(
        cp,
        'if let Stmt::GetImport { module, .. } = s {',
        'if let Stmt::GetImport { module, alias, .. } = s {\n                if alias.is_some() || module == "godot" || module == "godot.ss" { return Err(SpadeError::compile("Use VM for aliased/godot imports", None)); }',
        "cg_get_import",
    )

    # 3) Update EventDecl, ProgramInit, Random, and TypeOf in codegen_c.rs
    sub_once(
        cp,
        "Stmt::EventDecl { name, body, .. } => {",
        "Stmt::EventDecl { visibility: _, name, body, .. } => {",
        "cg_event_decl",
    )
    sub_once(
        cp,
        "init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, label, span });",
        "init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, subfunctions: Vec::new(), label, span });",
        "cg_prog_init",
    )
    sub_once(
        cp,
        'Expr::Random { min, max, .. } => format!("ss_random({}, {})", self.emit_expr(min)?, self.emit_expr(max)?),',
        'Expr::Random { min, max, seed, .. } => {\n                if seed.is_some() { return Err(SpadeError::compile("Seeded random uses VM", Some(expr.span()))); }\n                format!("ss_random({}, {})", self.emit_expr(min)?, self.emit_expr(max)?)\n            }',
        "cg_random_seed",
    )
    # Handle subfunctions non-empty guard in emit_fn_def
    sub_once(
        cp,
        "    fn emit_fn_def(&mut self, d: &FnDecl) -> Result<(), SpadeError> {",
        '    fn emit_fn_def(&mut self, d: &FnDecl) -> Result<(), SpadeError> {\n        if !d.subfunctions.is_empty() { return Err(SpadeError::compile("Subfunctions use VM", Some(d.span))); }',
        "cg_subfn_guard",
    )


def patch_ffi() -> None:
    fp = ROOT / "src" / "ffi.rs"
    if not fp.is_file():
        return
    txt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "catch_unwind" in txt:
        return

    sub_once(
        fp,
        "use std::ptr;",
        "use std::panic::{AssertUnwindSafe, catch_unwind};\nuse std::ptr;",
        "ffi_import_panic",
    )

    for fn_header, err_ret in [
        ("pub unsafe extern \"C\" fn ss_load_source(handle: *mut SsHandle, src: *const c_char) -> c_int {", "-1"),
        ("pub unsafe extern \"C\" fn ss_load_ssbc(handle: *mut SsHandle, bytes: *const u8, len: usize) -> c_int {", "-1"),
        ("pub unsafe extern \"C\" fn ss_run_loaded(handle: *mut SsHandle) -> c_int {", "-1"),
        ("pub unsafe extern \"C\" fn ss_eval_captured(handle: *mut SsHandle, src: *const c_char) -> c_int {", "-1"),
        ("pub unsafe extern \"C\" fn ss_emit_c_alloc(handle: *mut SsHandle, src: *const c_char) -> *mut c_char {", "ptr::null_mut()"),
    ]:
        txt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
        idx = txt.find(fn_header)
        if idx == -1:
            continue
        body_start = idx + len(fn_header)
        depth = 1
        i = body_start
        while i < len(txt) and depth > 0:
            if txt[i] == "{":
                depth += 1
            elif txt[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        if depth == 0:
            inner = txt[body_start:i]
            wrapped = (
                f"\n    let res = catch_unwind(AssertUnwindSafe(|| -> { 'c_int' if err_ret == '-1' else '*mut c_char' } {{{inner}    }}));\n"
                f"    match res {{\n"
                f"        Ok(v) => v,\n"
                f"        Err(_) => {{\n"
                f"            if !handle.is_null() {{ unsafe {{ (*handle).set_error(\"Internal Rust panic caught at FFI boundary\"); }} }}\n"
                f"            {err_ret}\n"
                f"        }}\n"
                f"    }}\n"
            )
            txt = txt[:body_start] + wrapped + txt[i:]
            fp.write_text(txt, encoding="utf-8")


def patch_main() -> None:
    mp = ROOT / "src" / "main.rs"
    txt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1) Remove duplicate lang_docs block in build arm and use safe docs root helper
    dup_block = """                    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                    if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                        eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                    }
                let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                    eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                }"""
    if dup_block in txt:
        txt = txt.replace(
            dup_block,
            """                let root = docs_project_root();
                if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(&root, Some(&input_path)) {
                    eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                }""",
            1,
        )

    txt = txt.replace('let root = Path::new(env!("CARGO_MANIFEST_DIR"));', "let root = docs_project_root();")
    txt = txt.replace("sync_language_docs_on_compile(root,", "sync_language_docs_on_compile(&root,")

    if "fn docs_project_root()" not in txt:
        txt = txt.replace(
            "fn color_banners()",
            """fn docs_project_root() -> PathBuf {
    let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
    if manifest.is_dir() { manifest.to_path_buf() } else { env::current_dir().unwrap_or_else(|_| PathBuf::from(".")) }
}

fn color_banners()""",
            1,
        )

    # 2) Ensure try_auto_native_run falls back cleanly on new VM-only features
    txt = txt.replace(
        'if src.contains("lock ") || src.contains("file[") { return None; }',
        'for kw in ["lock ", "file[", "terminal.", "api ", "api.", "NodeFig", "bracket ", "declare[", "subfunction", ".color[", ".list", ".dic", ".var", "<find ", "<separate ", "<random from ", "<type of ", "warn[", "error["] {\n        if src.contains(kw) { return None; }\n    }',
        1,
    )
    mp.write_text(txt, encoding="utf-8")


EXTENDED_TESTS = r"""
#[test]
fn test_extended_spec_features() {
    let src = r#"
        # IDE Hashcode comment line should be ignored
        # BlockCode[x:50, y:-27 | type: "If_Else_Bracket"]

        // Units & dynamic brackets
        var arr_dyn[] = ["item1", "item2", "item3"];
        write[arr_dyn.list[1]];
        write[arr_dyn.list["item2"]];
        arr_dyn.list.add["mango"];
        arr_dyn.list.insert["apple" | at: 2];
        write[arr_dyn.list[2]];
        arr_dyn.list.remove["item3"];
        write[len[arr_dyn]];

        // Dictionary helpers
        var potato[] = { "fruit": "mango", "veg": "beans", "food": "pizza" };
        write[potato.dic["fruit"]];
        write[potato.dic["mango"]];
        write[potato.dic.order["veg"]];
        potato.dic.add[{"poles": "north"}];
        potato.dic.overwrite[{"veg": "beans"} | {"a": "b"}];
        write[potato.dic["a"]];
        potato.dic.remove[{"a": "b"}];
        write[potato.dic.has["a"]];

        // Helper operators: find, random from..to..seed, separate, var.insert/overwrite, type
        var cat[] = ["meow kitty cat"];
        write[<find "w" in cat>];
        write[<separate cat 6 to 10>];
        var r1 = [<random from 0 to 128 | seed: 398427>];
        var r2 = [<random from 0 to 128 | seed: 398427>];
        write[r1 == r2];

        var egg[] = ["manuscript"];
        egg.var.insert[" is cool"];
        egg.var.overwrite["manuscript" | "cats"];
        egg.var.overwrite[<from 1 to 4> | "kits"];
        write[egg];
        write[<type of egg>];
        write[type[egg]];

        // declare[], warn[], error[], .color[]
        define old_fn[v] { return[v + 1]; };
        declare[old_fn[] | name: "hai"];
        write[hai[41]];
        attempt { write[old_fn[1]]; } handle[e] { write["old_gone"]; };
        warn["heads_up"];
        attempt { error["boom"]; } handle[e] { write[e]; };
        write["hello"].color["red"];

        // custom bracket + godot alias
        bracket make custom[] {
            custom[a, b, c] {
                write[<a> + <b> + <c>];
            }
        };
        custom[10, 20, 30];

        get godot.ss as GD;
        GD._Ready[] { GD.print["godot_ready_ok"]; };
        var node[] = [GD.GetNode[name: "e" | node: "Sprite2D"]];
        write[node.name];

        // Subfunctions & NodeFig
        define kitty[a | subfunction: []] { write[f"main:f(a)"]; }
        subfunction["gogo"]; { write[f"sub:f(<subfunction>):f(a)"]; };
        kitty[1];
        kitty[2 | subfunction: "gogo"];

        NodeFig CustomNode input[a, b] output[c]
        {
            [MathNode | mode: "addition" | input1:a, input2:b | output = label[] | (label: "MathNode1")];
            [MathNode | mode: "multiply" | input1:9, input2:MathNode1.output | output = Answer | (label: "MathNode2")];
            [var | name: "something" | type; int | (label: "Answer")];
            [CustomNode[9, 8] | output: c = [Answer]];
        };
        write[CustomNode[9, 8].output[c];];
    "#;

    let host = run_source_captured(src, vec![], None).expect("extended spec test failed");
    assert_eq!(host.output[0..14], vec![
        "item1", "2", "apple", "4",
        "mango", "fruit", "2", "b", "False",
        "4", "kitty", "True",
        "kits is cool", "str",
    ]);
    assert_eq!(host.output[14..18], vec!["str", "42", "old_gone", "warning: heads_up"]);
    assert_eq!(host.output[18], "boom");
    assert!(host.output[19].contains("\x1b[31mhello"));
    assert_eq!(host.output[20..], vec![
        "60", "godot_ready_ok", "e", "main:1", "sub:gogo:2", "153",
    ]);
}

#[test]
fn test_extended_terminal_and_live_api() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let handle = std::thread::spawn(move || {
        if let Ok((mut stream, _)) = listener.accept() {
            use std::io::{BufRead, BufReader, Write};
            let mut r = BufReader::new(stream.try_clone().unwrap());
            let mut l1 = String::new();
            let mut l2 = String::new();
            let _ = r.read_line(&mut l1);
            if l1.starts_with("AUTH ") {
                let _ = r.read_line(&mut l2);
            }
            let _ = stream.write_all(b"OK\nvariable=hello_from_api\nscore=9001\nEND\n");
        }
    });

    let src = format!(r#"
        write["first_line"];
        write[terminal.get.LineLength[1]];
        write[terminal.get.LineText[1]];
        terminal.set.WindowSize[height: 50px | width: 127px];
        write[terminal.get.WindowSize[]];

        terminal.run.shell[2];
        terminal.command.shell[shell: 2 | "echo shell_ok"];
        write[terminal.get.output.shell[2]];
        terminal.get.close.shell[2];

        api.current.passkey["password"];
        api 127.0.0.1:{port} as "GD";
        write[api.GD.variable];
        write[GD.score];

        attempt {{
            api 127.0.0.1:1 as "Offline";
        }} handle[err] {{
            write["offline_refused"];
        }};
    "#);

    let host = run_source_captured(&src, vec![], None).expect("terminal + api test failed");
    let _ = handle.join();
    assert_eq!(
        host.output,
        vec!["first_line", "10", "first_line", "50x127", "shell_ok", "hello_from_api", "9001", "offline_refused"]
    );
}
"""


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    ttxt = tp.read_text(encoding="utf-8")
    if "fn test_extended_spec_features" not in ttxt:
        tp.write_text(ttxt.rstrip() + "\n" + EXTENDED_TESTS.lstrip("\n"), encoding="utf-8")


def main() -> int:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

    try:
        print("[1/5] Patching src/codegen_c.rs, src/ffi.rs, src/main.rs, tests/spadescript_tests.rs...")
        patch_codegen_c()
        patch_ffi()
        patch_main()
        patch_tests()

        print("[2/5] Running cargo test...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("[3/5] Running cargo build --release...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        # Keep dist/linux binary up-to-date if present
        rel_bin = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and rel_bin.is_file():
            shutil.copy2(rel_bin, dist_lin)
            os.chmod(dist_lin, 0o755)
            print(f"  [sync] Updated {dist_lin}")

        if (ROOT / "RunAllSSV_1.py").is_file():
            print("[4/5] Running RunAllSSV_1.py...")
            subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT, check=True)

        if (ROOT / "StressTestWeirdSyntax_3.py").is_file():
            print("[5/5] Running StressTestWeirdSyntax_3.py...")
            subprocess.run([sys.executable, str(ROOT / "StressTestWeirdSyntax_3.py")], cwd=ROOT, check=True)

        print("\n=== PART 4/4 COMPLETE: ALL NEW LANGUAGE FEATURES BUILT & VERIFIED ===")
        return 0
    except Exception as exc:
        print(f"\n[ERROR] Part 4 failed: {exc}", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
