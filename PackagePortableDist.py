#!/usr/bin/env python3
"""
PackagePortableDist.py — Builds standalone single-exe SpadeScript distribution:
  dist/<os>/
    spadescript(.exe)
    libraries/
    tools/

Usage:
  python3 PackagePortableDist.py             # Build host distribution (Linux)
  python3 PackagePortableDist.py --windows   # Also cross-compile Windows spadescript.exe
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_dist"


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
    shutil.copytree(ROOT / "src", BACKUP / "src")


def restore() -> None:
    d = ROOT / "src"
    if d.is_dir():
        shutil.rmtree(d)
    shutil.copytree(BACKUP / "src", d)


def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


def patch_library_and_tool_discovery() -> None:
    # 1) Add <exe_dir>/libraries/ resolution to src/vm.rs
    vp = ROOT / "src" / "vm.rs"
    vtxt = vp.read_text(encoding="utf-8")
    if 'join("libraries")' not in vtxt:
        sub_once(
            vp,
            """        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);""",
            """        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);
        if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {
            let lib_dir = exe_dir.join("libraries");
            let p = lib_dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
            let dotted = lib_dir.join(module_name.replace('.', "/"));
            candidates.push(dotted.with_extension("ss"));
            candidates.push(dotted);
        }""",
            "vm_exe_libraries",
        )

    # 2) Add <exe_dir>/libraries/, <exe_dir>/tools/ compiler discovery, and Windows/TCC C-runtime support in src/codegen_c.rs
    cp = ROOT / "src" / "codegen_c.rs"
    ctxt = cp.read_text(encoding="utf-8")
    if 'join("libraries")' not in ctxt:
        sub_once(
            cp,
            """                let raw = PathBuf::from(module);
                cands.push(raw.with_extension("ss"));
                cands.push(raw);""",
            """                let raw = PathBuf::from(module);
                cands.push(raw.with_extension("ss"));
                cands.push(raw);
                if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {
                    let lib_dir = exe_dir.join("libraries");
                    let lp = lib_dir.join(module);
                    cands.push(lp.with_extension("ss"));
                    cands.push(lp);
                    let dotted = lib_dir.join(module.replace('.', "/"));
                    cands.push(dotted.with_extension("ss"));
                    cands.push(dotted);
                }""",
            "codegen_exe_libraries",
        )

    if "ss_now_sec" not in ctxt:
        sub_once(
            cp,
            "#include <time.h>",
            """#include <time.h>
#ifdef __TINYC__
#define __builtin_expect(x, v) (x)
#endif
#ifdef _WIN32
#include <windows.h>
static double ss_now_sec(void) {
    LARGE_INTEGER freq, cnt;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&cnt);
    return (double)cnt.QuadPart / (double)freq.QuadPart;
}
#else
static double ss_now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}
#endif""",
            "codegen_win_tcc_header",
        )
        sub_once(
            cp,
            """static struct { char *id; struct timespec ts; bool active; } ss_timers[64];
static void ss_timer_start(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) {
        if (!ss_timers[i].active || strcmp(ss_timers[i].id, id) == 0) {
            if (!ss_timers[i].active) ss_timers[i].id = ss_str(id).as.s;
            ss_timers[i].active = true;
            clock_gettime(CLOCK_MONOTONIC, &ss_timers[i].ts);
            free(id); return;
        }
    }
    free(id);
}
static SSVal ss_timer_read(SSVal idv) {
    char *id = ss_to_cstr(idv); struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
    for (int i = 0; i < 64; i++) {
        if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) {
            double dt = (double)(now.tv_sec - ss_timers[i].ts.tv_sec) + (double)(now.tv_nsec - ss_timers[i].ts.tv_nsec) * 1e-9;
            free(id); return ss_float(dt);
        }
    }
    free(id); return ss_float(0.0);
}""",
            """static struct { char *id; double start_s; bool active; } ss_timers[64];
static void ss_timer_start(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) {
        if (!ss_timers[i].active || strcmp(ss_timers[i].id, id) == 0) {
            if (!ss_timers[i].active) ss_timers[i].id = ss_str(id).as.s;
            ss_timers[i].active = true;
            ss_timers[i].start_s = ss_now_sec();
            free(id); return;
        }
    }
    free(id);
}
static SSVal ss_timer_read(SSVal idv) {
    char *id = ss_to_cstr(idv); double now = ss_now_sec();
    for (int i = 0; i < 64; i++) {
        if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) {
            free(id); return ss_float(now - ss_timers[i].start_s);
        }
    }
    free(id); return ss_float(0.0);
}""",
            "codegen_ss_now_sec",
        )

    if 'join("tools")' not in ctxt:
        old_cc_block = """    let cc = std::env::var("CC")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "cc".to_string());

    let status = Command::new(&cc)
        .args([
            "-O3",
            "-std=c11",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-Wno-unused-but-set-variable",
        ])
        .arg(&c_tmp)
        .arg("-o")
        .arg(out_path)
        .arg("-lm")
        .status()"""
        # Handle either -O3 alone or -O3 + -march=native
        ctxt_now = cp.read_text(encoding="utf-8")
        if "-march=native" in ctxt_now:
            old_cc_block = old_cc_block.replace('            "-O3",', '            "-O3",\n            "-march=native",\n            "-fno-math-errno",')
        new_cc_block = """    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    if !is_tcc {
        cmd.args(["-O3", "-std=c11", "-Wno-unused-function", "-Wno-unused-variable", "-Wno-unused-but-set-variable"]);
    }
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    if !cfg!(windows) { cmd.arg("-lm"); }
    let status = cmd.status()"""
        sub_once(cp, old_cc_block, new_cc_block, "codegen_tools_cc")
        sub_once(
            cp,
            "struct CCodegen {",
            """fn find_c_compiler() -> String {
    if let Ok(cc) = std::env::var("CC") && !cc.is_empty() { return cc; }
    if let Ok(exe) = std::env::current_exe() && let Some(dir) = exe.parent() {
        let tools = dir.join("tools");
        let candidates = [
            tools.join("tcc").join("tcc.exe"),
            tools.join("tcc").join("tcc"),
            tools.join("mingw").join("bin").join("gcc.exe"),
            tools.join("gcc").join("bin").join("gcc.exe"),
            tools.join("gcc"),
        ];
        for c in candidates {
            if c.is_file() { return c.to_string_lossy().into_owned(); }
        }
    }
    if cfg!(windows) { "gcc".to_string() } else { "cc".to_string() }
}

struct CCodegen {""",
            "codegen_find_cc_fn",
        )


def populate_bundle(dist_dir: Path, bin_src: Path, exe_name: str) -> None:
    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    libs = dist_dir / "libraries"
    tools = dist_dir / "tools"
    libs.mkdir(parents=True)
    tools.mkdir(parents=True)

    shutil.copy2(bin_src, dist_dir / exe_name)
    if not exe_name.endswith(".exe"):
        os.chmod(dist_dir / exe_name, 0o755)

    (libs / "std_vec2.ss").write_text(
        """// Standard 2D Vector library inside libraries/
global define vec2_add[x1, y1, x2, y2] {
    return[[x1 + x2, y1 + y2]];
};
global define vec2_len2[x, y] {
    return[x * x + y * y];
};
""",
        encoding="utf-8",
    )
    (libs / "std_colors.ss").write_text(
        """// Standard colors dictionary inside libraries/
global var COLORS[dic] = [{"red": "#FF0000", "green": "#00FF00", "blue": "#0000FF", "white": "#FFFFFF"}];
""",
        encoding="utf-8",
    )
    (libs / "README.txt").write_text(
        "Drop any .ss library file in this folder.\n"
        "Any SpadeScript program can import it from anywhere using:\n"
        "  get \"std_vec2\";\n",
        encoding="utf-8",
    )
    (tools / "README.txt").write_text(
        "Optional portable tools folder.\n"
        "To make `spadescript build` produce standalone native executables with no system\n"
        "compiler installed, place TinyCC or MinGW here:\n"
        "  tools/tcc/tcc.exe        (Windows portable TinyCC)\n"
        "  tools/mingw/bin/gcc.exe  (Windows portable MinGW-w64)\n",
        encoding="utf-8",
    )
    if (ROOT / "examples" / "hello.ss").is_file():
        shutil.copy2(ROOT / "examples" / "hello.ss", dist_dir / "hello.ss")


def build_windows_exe(env: dict[str, str], cargo: str) -> Path:
    print("\n[Windows Cross-Compile] Checking x86_64-pc-windows-gnu target & mingw-w64...")
    if shutil.which("x86_64-w64-mingw32-gcc", path=env.get("PATH")) is None:
        if shutil.which("apt-get"):
            sudo = ["sudo"] if os.geteuid() != 0 and shutil.which("sudo") else []
            subprocess.run(sudo + ["apt-get", "update"], env=env, check=True)
            subprocess.run(sudo + ["apt-get", "install", "-y", "gcc-mingw-w64-x86-64"], env=env, check=True)
        else:
            raise RuntimeError("x86_64-w64-mingw32-gcc not found; install mingw-w64.")
    rustup = shutil.which("rustup", path=env.get("PATH"))
    if rustup:
        subprocess.run([rustup, "target", "add", "x86_64-pc-windows-gnu"], env=env, check=True)
    subprocess.run([cargo, "build", "--release", "--target", "x86_64-pc-windows-gnu"], cwd=ROOT, env=env, check=True)
    win_exe = ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.exe"
    strip_bin = shutil.which("x86_64-w64-mingw32-strip")
    if strip_bin:
        subprocess.run([strip_bin, str(win_exe)], check=False)
    return win_exe


def verify_portable_bundle(dist_dir: Path, exe_name: str) -> None:
    import tempfile
    exe = dist_dir / exe_name
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        s = t / "use_lib.ss"
        s.write_text('get "std_vec2";\nget "std_colors";\nwrite[vec2_add[3, 4, 10, 20]];\nwrite[COLORS["red"]];\n', encoding="utf-8")
        p = subprocess.run([str(exe), "run", str(s)], cwd=t, text=True, capture_output=True, check=True)
        assert p.stdout.splitlines() == ["[13, 24]", "#FF0000"], f"Unexpected bundle output: {p.stdout!r}"
    print(f"  [VERIFIED] Portable bundle at {dist_dir} resolved libraries/ from external directory!")


def main() -> int:
    ap = argparse.ArgumentParser(description="Package standalone SpadeScript 1-exe + libraries + tools bundle")
    ap.add_argument("--windows", action="store_true", help="Cross-compile Windows x86_64 spadescript.exe")
    args = ap.parse_args()

    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found")

    backup()
    try:
        patch_library_and_tool_discovery()
        print("[1/3] Running cargo test + cargo build --release...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        if os.name == "nt":
            win_bin = ROOT / "target" / "release" / "spadescript.exe"
            dist_win = ROOT / "dist" / "windows"
            populate_bundle(dist_win, win_bin, "spadescript.exe")
            verify_portable_bundle(dist_win, "spadescript.exe")
        else:
            lin_bin = ROOT / "target" / "release" / "spadescript"
            strip = shutil.which("strip")
            if strip:
                subprocess.run([strip, str(lin_bin)], check=False)
            dist_lin = ROOT / "dist" / "linux"
            populate_bundle(dist_lin, lin_bin, "spadescript")
            verify_portable_bundle(dist_lin, "spadescript")

            if args.windows:
                win_bin = build_windows_exe(env, cargo)
                dist_win = ROOT / "dist" / "windows"
                populate_bundle(dist_win, win_bin, "spadescript.exe")
                print(f"  [OK] Windows portable bundle ready at: {dist_win}")

        print("\n=== PORTABLE BUNDLE READY ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Packaging failed: {exc}\nRolling back src/...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
