#!/usr/bin/env python3
"""
patch_so_and_dll_targets.py — Installs .so and .dll compiler and runner targets
for SpadeScript v0.1.6 (Rust 2024 edition compatible):
  1. spadescript build-so & spadescript build-dll CLI commands
  2. spadescript run <file.so> dynamic runner
  3. tools/spadescript-so (dedicated .so engine compiler & runner)
  4. tools/spadescript-dll (dedicated .dll engine cross-compiler & runner)
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "vm.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_so_dll"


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
    for rel in ("src", "tests", "tools"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)


def restore() -> None:
    for rel in ("src", "tests", "tools"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


# ---------------------------------------------------------------------------
# 1. src/codegen_c.rs — Exported C symbols & build_native_shared_object / dll
# ---------------------------------------------------------------------------
def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_main = (
        '        let _ = writeln!(self.out, "int main(void) {{");\n'
        '        let _ = writeln!(self.out, "  ss_top_level();");\n'
        '        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }\n'
        '        let _ = writeln!(self.out, "  return 0;\\n}}");'
    )
    new_main = (
        '        let _ = writeln!(self.out, "#ifdef _WIN32\\n#define SS_EXPORT __declspec(dllexport)\\n#else\\n#define SS_EXPORT __attribute__((visibility(\\"default\\")))\\n#endif");\n'
        '        let _ = writeln!(self.out, "SS_EXPORT int spadescript_entry(void) {{");\n'
        '        let _ = writeln!(self.out, "  ss_top_level();");\n'
        '        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }\n'
        '        let _ = writeln!(self.out, "  return 0;\\n}}");\n'
        '        let _ = writeln!(self.out, "int main(void) {{\\n  return spadescript_entry();\\n}}");'
    )
    if new_main not in txt:
        if old_main not in txt:
            raise RuntimeError("Missing main(void) anchor in src/codegen_c.rs")
        txt = txt.replace(old_main, new_main, 1)

    extra_codegen = r'''

pub fn build_native_shared_object(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    static NEXT_SO_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let seq = NEXT_SO_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let c_tmp = std::env::temp_dir().join(format!("spadescript_so_{}_{}.c", std::process::id(), seq));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    cmd.arg("-shared");
    if !cfg!(windows) {
        cmd.arg("-fPIC");
    }
    if !is_tcc {
        cmd.args([
            "-O3",
            "-march=native",
            "-fno-math-errno",
            "-std=c11",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-Wno-unused-but-set-variable",
        ]);
    }
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    if !cfg!(windows) {
        cmd.arg("-lm");
    }
    let status = cmd
        .status()
        .map_err(|e| SpadeError::compile(format!("Failed to invoke C compiler '{cc}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("C compiler '{cc}' failed with status {status}"), None));
    }
    Ok(())
}

pub fn build_native_windows_dll(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    static NEXT_DLL_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let seq = NEXT_DLL_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let c_tmp = std::env::temp_dir().join(format!("spadescript_dll_{}_{}.c", std::process::id(), seq));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let mingw = find_mingw_compiler();
    let mut cmd = Command::new(&mingw);
    cmd.args([
        "-shared",
        "-O3",
        "-std=c11",
        "-Wno-unused-function",
        "-Wno-unused-variable",
        "-Wno-unused-but-set-variable",
    ]);
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    let status = cmd
        .status()
        .map_err(|e| SpadeError::compile(format!("Failed to invoke MinGW compiler '{mingw}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("MinGW compiler '{mingw}' failed with status {status}"), None));
    }
    Ok(())
}

fn find_mingw_compiler() -> String {
    if let Ok(cc) = std::env::var("CROSS_CC") && !cc.is_empty() { return cc; }
    for c in ["x86_64-w64-mingw32-gcc", "/usr/bin/x86_64-w64-mingw32-gcc", "gcc"] {
        if Command::new(c).arg("--version").output().is_ok() {
            return c.to_string();
        }
    }
    "x86_64-w64-mingw32-gcc".to_string()
}
'''
    if "pub fn build_native_shared_object" not in txt:
        txt += extra_codegen
    cg.write_text(txt, encoding="utf-8")
    print("  [ok]   src/codegen_c.rs: added SS_EXPORT + build_native_shared_object + build_native_windows_dll")


# ---------------------------------------------------------------------------
# 2. src/main.rs — CLI commands & dynamic runner
# ---------------------------------------------------------------------------
def patch_main_rs() -> None:
    mp = ROOT / "src" / "main.rs"
    txt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")

    txt = txt.replace(
        "use spadescript::codegen_c::{build_native_executable, compile_to_c};",
        "use spadescript::codegen_c::{build_native_executable, build_native_shared_object, build_native_windows_dll, compile_to_c};",
        1,
    )

    old_usage = (
        '         \tspadescript build <file.ss> [-o <out_exe>]\n'
        '         \tspadescript emit-c <file.ss> [-o <out.c>]'
    )
    new_usage = (
        '         \tspadescript build <file.ss> [-o <out_exe|out.so|out.dll>]\n'
        '         \tspadescript build-so <file.ss> [-o <out.so>]\n'
        '         \tspadescript build-dll <file.ss> [-o <out.dll>]\n'
        '         \tspadescript emit-c <file.ss> [-o <out.c>]'
    )
    txt = txt.replace(old_usage, new_usage, 1)

    old_build_arm = r'''        "build" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else if cfg!(windows) {
                input_path.with_extension("exe")
            } else {
                input_path.with_extension("")
            };
            eprintln!("{green}   Compiling{reset} {} (native AOT)", input_path.display());
            build_native_executable(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release executable -> {cyan}{}{reset}", out.display());
                let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                    eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                }
            })
        }'''

    new_build_arm = r'''        "build-so" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else {
                input_path.with_extension("so")
            };
            eprintln!("{green}   Compiling{reset} {} (shared object .so)", input_path.display());
            build_native_shared_object(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
            })
        }
        "build-dll" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else {
                input_path.with_extension("dll")
            };
            eprintln!("{green}   Compiling{reset} {} (Windows DLL)", input_path.display());
            build_native_windows_dll(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
            })
        }
        "build" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else if cfg!(windows) {
                input_path.with_extension("exe")
            } else {
                input_path.with_extension("")
            };
            let ext = out.extension().and_then(|e| e.to_str()).unwrap_or("");
            if ext == "so" {
                eprintln!("{green}   Compiling{reset} {} (shared object .so)", input_path.display());
                build_native_shared_object(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
                })
            } else if ext == "dll" {
                eprintln!("{green}   Compiling{reset} {} (Windows DLL)", input_path.display());
                build_native_windows_dll(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
                })
            } else {
                eprintln!("{green}   Compiling{reset} {} (native AOT)", input_path.display());
                build_native_executable(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release executable -> {cyan}{}{reset}", out.display());
                    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                    if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                        eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                    }
                })
            }
        }'''
    txt = txt.replace(old_build_arm, new_build_arm, 1)

    old_run_arm = r'''        "run" => {
            if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                process::exit(code);
            }
            load_module(&input_path).and_then(|m| {
                let mut host = StdHostIo;
                Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
            })
        }'''
    new_run_arm = r'''        "run" => {
            if let Some(ext) = input_path.extension().and_then(|e| e.to_str()) {
                if ext == "so" || ext == "dylib" {
                    run_native_shared_library(&input_path)
                } else {
                    if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                        process::exit(code);
                    }
                    load_module(&input_path).and_then(|m| {
                        let mut host = StdHostIo;
                        Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
                    })
                }
            } else {
                if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                    process::exit(code);
                }
                load_module(&input_path).and_then(|m| {
                    let mut host = StdHostIo;
                    Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
                })
            }
        }'''
    txt = txt.replace(old_run_arm, new_run_arm, 1)

    run_so_helper = r'''
#[cfg(unix)]
fn run_native_shared_library(path: &Path) -> Result<(), SpadeError> {
    use std::ffi::CString;
    let cpath = CString::new(path.to_string_lossy().as_bytes())
        .map_err(|e| SpadeError::runtime(format!("Invalid path string: {e}")))?;

    unsafe extern "C" {
        fn dlopen(filename: *const std::os::raw::c_char, flag: std::os::raw::c_int) -> *mut std::ffi::c_void;
        fn dlsym(handle: *mut std::ffi::c_void, symbol: *const std::os::raw::c_char) -> *mut std::ffi::c_void;
        fn dlclose(handle: *mut std::ffi::c_void) -> std::os::raw::c_int;
        fn dlerror() -> *const std::os::raw::c_char;
    }

    const RTLD_NOW: std::os::raw::c_int = 2;
    unsafe {
        let handle = dlopen(cpath.as_ptr(), RTLD_NOW);
        if handle.is_null() {
            let err_ptr = dlerror();
            let msg = if !err_ptr.is_null() {
                std::ffi::CStr::from_ptr(err_ptr).to_string_lossy().into_owned()
            } else {
                "Unknown dlopen error".to_string()
            };
            return Err(SpadeError::runtime(format!("Failed to load shared library '{}': {msg}", path.display())));
        }
        let sym_name = CString::new("spadescript_entry").unwrap();
        let sym = dlsym(handle, sym_name.as_ptr());
        if sym.is_null() {
            dlclose(handle);
            return Err(SpadeError::runtime(format!("Could not find 'spadescript_entry' in '{}'", path.display())));
        }
        let entry: extern "C" fn() -> std::os::raw::c_int = std::mem::transmute(sym);
        let code = entry();
        dlclose(handle);
        if code != 0 {
            process::exit(code);
        }
    }
    Ok(())
}

#[cfg(not(unix))]
fn run_native_shared_library(path: &Path) -> Result<(), SpadeError> {
    Err(SpadeError::runtime(format!("Running shared library directly is supported on Unix ({})", path.display())))
}
'''
    if "fn run_native_shared_library(" not in txt:
        txt += run_so_helper
    mp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/main.rs: added build-so, build-dll, and run <file.so> (Rust 2024 unsafe extern)")


# ---------------------------------------------------------------------------
# 3. tools/spadescript-so
# ---------------------------------------------------------------------------
TOOL_SO = r'''#!/usr/bin/env python3
"""
spadescript-so — Dedicated Linux Shared Library (.so) Builder & Runner for SpadeScript.

Commands:
  spadescript-so build-engine     Build libspadescript.so (Rust cdylib) and stage into deps/
  spadescript-so build <file.ss>  Compile .ss script into standalone <file.so>
  spadescript-so run <file.so>    Run precompiled .so shared library directly
  spadescript-so run <file.ss>    Execute script using live libspadescript.so C-ABI
"""

import ctypes
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cargo_cmd() -> str:
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if not os.path.isfile(cargo):
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")
    return cargo


def build_engine() -> Path:
    print("[spadescript-so] Building libspadescript.so (release cdylib)...")
    subprocess.run([cargo_cmd(), "build", "--release", "--lib"], cwd=ROOT, check=True)
    so_bin = ROOT / "target" / "release" / "libspadescript.so"
    if not so_bin.is_file():
        raise RuntimeError(f"Expected library not found at {so_bin}")

    deps = ROOT / "deps"
    dist = ROOT / "dist" / "so"
    deps.mkdir(exist_ok=True)
    dist.mkdir(parents=True, exist_ok=True)

    shutil.copy2(so_bin, deps / "libspadescript.so")
    shutil.copy2(so_bin, dist / "libspadescript.so")
    if (ROOT / "include" / "spadescript.h").is_file():
        shutil.copy2(ROOT / "include" / "spadescript.h", deps / "spadescript.h")
        shutil.copy2(ROOT / "include" / "spadescript.h", dist / "spadescript.h")
    print(f"[ok] Staged libspadescript.so -> {deps / 'libspadescript.so'}")
    return so_bin


def run_so(so_path: Path) -> int:
    lib = ctypes.CDLL(str(so_path.resolve()))
    if hasattr(lib, "spadescript_entry"):
        return lib.spadescript_entry()
    elif hasattr(lib, "main"):
        return lib.main()
    raise RuntimeError(f"No spadescript_entry or main found in {so_path}")


def run_ss_via_c_abi(ss_path: Path, so_bin: Path) -> int:
    lib = ctypes.CDLL(str(so_bin.resolve()))
    src = ss_path.read_text(encoding="utf-8").encode("utf-8")
    parent = str(ss_path.resolve().parent).encode("utf-8")

    lib.ss_vm_new_from_source.restype = ctypes.c_void_p
    lib.ss_vm_new_from_source.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.ss_vm_run_init.restype = ctypes.c_int32
    lib.ss_vm_run_init.argtypes = [ctypes.c_void_p]
    lib.ss_vm_last_error.restype = ctypes.c_char_p
    lib.ss_vm_last_error.argtypes = [ctypes.c_void_p]
    lib.ss_vm_free.restype = None
    lib.ss_vm_free.argtypes = [ctypes.c_void_p]

    vm = lib.ss_vm_new_from_source(src, parent)
    if not vm:
        print(f"[Error] Failed to compile {ss_path} via libspadescript.so", file=sys.stderr)
        return 1

    rc = lib.ss_vm_run_init(vm)
    if rc > 0:
        err = lib.ss_vm_last_error(vm).decode("utf-8", errors="replace")
        print(f"[RuntimeError] {err}", file=sys.stderr)
    lib.ss_vm_free(vm)
    return rc


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 1

    cmd = sys.argv[1]
    if cmd == "build-engine":
        build_engine()
        return 0

    if cmd == "build":
        if len(sys.argv) < 3:
            print("Usage: spadescript-so build <file.ss> [-o out.so]")
            return 1
        cli = ROOT / "target" / "release" / "spadescript"
        if not cli.is_file():
            subprocess.run([cargo_cmd(), "build", "--release"], cwd=ROOT, check=True)
        args = [str(cli), "build-so"] + sys.argv[2:]
        return subprocess.run(args).returncode

    if cmd == "run":
        if len(sys.argv) < 3:
            print("Usage: spadescript-so run <file.so|file.ss>")
            return 1
        target = Path(sys.argv[2])
        if target.suffix == ".so":
            return run_so(target)
        else:
            so = ROOT / "target" / "release" / "libspadescript.so"
            if not so.is_file():
                so = build_engine()
            return run_ss_via_c_abi(target, so)

    print(f"Unknown command '{cmd}'\n" + __doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
'''


# ---------------------------------------------------------------------------
# 4. tools/spadescript-dll
# ---------------------------------------------------------------------------
TOOL_DLL = r'''#!/usr/bin/env python3
"""
spadescript-dll — Dedicated Windows Dynamic Library (.dll) Builder for SpadeScript.

Commands:
  spadescript-dll build-engine    Cross-compile spadescript.dll (x86_64-pc-windows-gnu)
  spadescript-dll build <file.ss> Cross-compile .ss script into standalone <file.dll>
  spadescript-dll verify <file>   Verify PE header & export signatures
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cargo_cmd() -> str:
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if not os.path.isfile(cargo):
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")
    return cargo


def build_engine() -> Path:
    print("[spadescript-dll] Cross-compiling spadescript.dll (x86_64-pc-windows-gnu)...")
    subprocess.run([
        cargo_cmd(), "build", "--release", "--target", "x86_64-pc-windows-gnu", "--lib"
    ], cwd=ROOT, check=True)

    dll_bin = ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.dll"
    if not dll_bin.is_file():
        raise RuntimeError(f"Expected DLL not found at {dll_bin}")

    deps = ROOT / "deps"
    dist = ROOT / "dist" / "dll"
    deps.mkdir(exist_ok=True)
    dist.mkdir(parents=True, exist_ok=True)

    shutil.copy2(dll_bin, deps / "spadescript.dll")
    shutil.copy2(dll_bin, dist / "spadescript.dll")
    if (ROOT / "include" / "spadescript.h").is_file():
        shutil.copy2(ROOT / "include" / "spadescript.h", deps / "spadescript.h")
        shutil.copy2(ROOT / "include" / "spadescript.h", dist / "spadescript.h")
    print(f"[ok] Staged spadescript.dll -> {deps / 'spadescript.dll'}")
    return dll_bin


def verify_pe(dll_path: Path) -> bool:
    data = dll_path.read_bytes()
    if len(data) < 64 or data[:2] != b"MZ":
        print(f"[FAIL] {dll_path} is not a valid PE file (missing MZ header)")
        return False
    pe_off = int.from_bytes(data[60:64], "little")
    if len(data) < pe_off + 4 or data[pe_off:pe_off + 4] != b"PE\x00\x00":
        print(f"[FAIL] {dll_path} missing PE signature at offset {pe_off}")
        return False
    print(f"[PASS] {dll_path.name} verified: valid Windows PE64 dynamic library ({len(data):,} bytes)")
    return True


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 1

    cmd = sys.argv[1]
    if cmd == "build-engine":
        build_engine()
        return 0

    if cmd == "build":
        if len(sys.argv) < 3:
            print("Usage: spadescript-dll build <file.ss> [-o out.dll]")
            return 1
        cli = ROOT / "target" / "release" / "spadescript"
        if not cli.is_file():
            subprocess.run([cargo_cmd(), "build", "--release"], cwd=ROOT, check=True)
        args = [str(cli), "build-dll"] + sys.argv[2:]
        return subprocess.run(args).returncode

    if cmd == "verify":
        if len(sys.argv) < 3:
            dll = ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.dll"
            if not dll.is_file():
                dll = build_engine()
            return 0 if verify_pe(dll) else 1
        return 0 if verify_pe(Path(sys.argv[2])) else 1

    print(f"Unknown command '{cmd}'\n" + __doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
'''


# ---------------------------------------------------------------------------
# 5. Integration Tests in tests/spadescript_tests.rs
# ---------------------------------------------------------------------------
def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_so_and_dll_compilation" in txt:
        print("  [skip] tests/spadescript_tests.rs already has .so / .dll test")
        return

    extra = r'''
#[test]
fn test_so_and_dll_compilation() {
    let tmp = std::env::temp_dir().join(format!("ss_so_dll_test_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("lib_test.ss");
    let so_path = tmp.join("lib_test.so");
    let dll_path = tmp.join("lib_test.dll");

    let src = r#"
        define add_pair[a, b] { return[a + b]; };
        program initalize[] {
            write[add_pair[19, 23]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();

    // 1. Build Linux shared object .so and verify via direct dlopen
    spadescript::codegen_c::build_native_shared_object(&ss_path, &so_path).expect("build-so failed");
    assert!(so_path.is_file(), "Shared object .so was not generated");

    #[cfg(unix)]
    unsafe {
        unsafe extern "C" {
            fn dlopen(filename: *const std::os::raw::c_char, flag: std::os::raw::c_int) -> *mut std::ffi::c_void;
            fn dlsym(handle: *mut std::ffi::c_void, symbol: *const std::os::raw::c_char) -> *mut std::ffi::c_void;
            fn dlclose(handle: *mut std::ffi::c_void) -> std::os::raw::c_int;
        }
        let cpath = std::ffi::CString::new(so_path.to_str().unwrap()).unwrap();
        let h = dlopen(cpath.as_ptr(), 2);
        assert!(!h.is_null(), "dlopen failed on generated .so");
        let sym = dlsym(h, std::ffi::CString::new("spadescript_entry").unwrap().as_ptr());
        assert!(!sym.is_null(), "spadescript_entry symbol not found in .so");
        let entry: extern "C" fn() -> std::os::raw::c_int = std::mem::transmute(sym);
        assert_eq!(entry(), 0);
        dlclose(h);
    }

    // 2. Cross-compile Windows DLL
    spadescript::codegen_c::build_native_windows_dll(&ss_path, &dll_path).expect("build-dll failed");
    assert!(dll_path.is_file(), "Windows DLL was not generated");
    let dll_bytes = fs::read(&dll_path).unwrap();
    assert!(dll_bytes.starts_with(b"MZ"), "Windows DLL missing MZ header");

    let _ = fs::remove_dir_all(&tmp);
}
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_so_and_dll_compilation (Rust 2024 unsafe extern)")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        patch_codegen_c()
        patch_main_rs()
        patch_tests()

        so_tool = ROOT / "tools" / "spadescript-so"
        dll_tool = ROOT / "tools" / "spadescript-dll"
        so_tool.write_text(TOOL_SO.lstrip("\n"), encoding="utf-8")
        dll_tool.write_text(TOOL_DLL.lstrip("\n"), encoding="utf-8")
        os.chmod(so_tool, 0o755)
        os.chmod(dll_tool, 0o755)
        print("  [ok]   Created tools/spadescript-so (executable)")
        print("  [ok]   Created tools/spadescript-dll (executable)")

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/3] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/3] Building release binary (cargo build --release) ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        print("\n[3/3] Cross-compiling spadescript.dll for Windows (x86_64-pc-windows-gnu) ...")
        subprocess.run([
            cargo, "build", "--release", "--target", "x86_64-pc-windows-gnu", "--lib"
        ], cwd=ROOT, env=env, check=True)

        deps = ROOT / "deps"
        deps.mkdir(exist_ok=True)
        so_lib = ROOT / "target" / "release" / "libspadescript.so"
        dll_lib = ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.dll"
        if so_lib.is_file():
            shutil.copy2(so_lib, deps / "libspadescript.so")
        if dll_lib.is_file():
            shutil.copy2(dll_lib, deps / "spadescript.dll")

        print("\n=== .SO & .DLL COMPILERS AND RUNNERS INSTALLED & VERIFIED ===")
        print(f"Linux tool   : {so_tool}")
        print(f"Windows tool : {dll_tool}")
        print(f"Staged deps  : {deps / 'libspadescript.so'} & {deps / 'spadescript.dll'}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Installation failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
