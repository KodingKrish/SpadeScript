#!/usr/bin/env python3
"""
Cross-compile SpadeScript (and/or a .ss script via emit-c) into a Windows .exe
from Debian Linux using mingw-w64 (or an available LLVM/mingw cross linker)
and rustup.

Usage:
  python3 build_win_exe.py                  # builds spadescript.exe
  python3 build_win_exe.py --install-mingw  # auto-installs mingw-w64 via apt first
  python3 build_win_exe.py path/to/app.ss   # also compiles a .ss file to app.exe
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WIN_TARGET = "x86_64-pc-windows-gnu"
MINGW_CC = "x86_64-w64-mingw32-gcc"


def run(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> tuple[bool, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        capture_output=True,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, out


def install_mingw_apt() -> bool:
    print("[APT] Installing mingw-w64...")
    prefix = [] if os.geteuid() == 0 else ["sudo"]
    passed, out = run(prefix + ["apt-get", "update"])
    if not passed:
        print(f"[FAIL] apt-get update failed:\n{out}")
        return False
    passed, out = run(prefix + ["apt-get", "install", "-y", "mingw-w64"])
    if not passed:
        print(f"[FAIL] apt-get install -y mingw-w64 failed:\n{out}")
        return False
    print("[OK] Installed mingw-w64.")
    return True


def find_win_c_compiler() -> str | None:
    for cc in (MINGW_CC, "x86_64-w64-mingw32-clang", "clang"):
        found = shutil.which(cc)
        if found:
            return found
    return None


def ensure_rust_win_target() -> bool:
    cargo_path = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    rustup_path = shutil.which("rustup") or str(Path.home() / ".cargo/bin/rustup")

    if not Path(cargo_path).exists():
        print("[MISSING] cargo not found in PATH or ~/.cargo/bin.")
        return False
    print(f"[OK] Found cargo: {cargo_path}")

    if not Path(rustup_path).exists():
        print("[MISSING] rustup not found.")
        return False
    print(f"[OK] Found rustup: {rustup_path}")

    passed, out = run([rustup_path, "target", "list", "--installed"])
    if passed and WIN_TARGET in out.splitlines():
        print(f"[OK] Rust target {WIN_TARGET} is installed.")
        return True

    print(f"[INFO] Installing Rust target {WIN_TARGET}...")
    passed, out = run([rustup_path, "target", "add", WIN_TARGET])
    if passed:
        print(f"[OK] Installed {WIN_TARGET}.")
        return True

    print(f"[FAIL] Could not install {WIN_TARGET}:\n{out}")
    return False


def build_spadescript_exe(cc_path: str | None) -> Path | None:
    cargo_bin = shutil.which("cargo") or str(Path.home() / ".cargo/bin/cargo")
    env = os.environ.copy()
    cargo_bin_dir = str(Path(cargo_bin).parent)
    if cargo_bin_dir not in env.get("PATH", ""):
        env["PATH"] = f"{cargo_bin_dir}:{env.get('PATH', '')}"

    if cc_path:
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = cc_path
        env["CC_x86_64_pc_windows_gnu"] = cc_path

    print(f"\n[BUILD] Compiling {WIN_TARGET} release binary...")
    proc = subprocess.run(
        [cargo_bin, "build", "--release", "--target", WIN_TARGET],
        cwd=str(ROOT),
        env=env,
    )
    if proc.returncode != 0:
        print("[FAIL] cargo build for Windows target failed.")
        return None

    exe_path = ROOT / "target" / WIN_TARGET / "release" / "spadescript.exe"
    if exe_path.is_file():
        print(f"[OK] Built Windows binary -> {exe_path}")
        return exe_path

    print("[FAIL] Expected spadescript.exe not found after build.")
    return None


def build_ss_to_win_exe(ss_file: Path, out_exe: Path, cc_path: str | None) -> bool:
    host_bin = ROOT / "target" / "release" / "spadescript"
    if not host_bin.is_file():
        host_bin = ROOT / "target" / "debug" / "spadescript"
    if not host_bin.is_file():
        print("[FAIL] Host spadescript binary not found. Run 'cargo build --release' first.")
        return False

    c_file = out_exe.with_suffix(".c")
    print(f"\n[EMIT-C] {ss_file} -> {c_file}")
    passed, out = run([str(host_bin), "emit-c", str(ss_file), "-o", str(c_file)], cwd=ROOT)
    if not passed:
        print(f"[FAIL] emit-c failed:\n{out}")
        return False

    if not cc_path:
        print("[FAIL] No Windows C compiler found to compile .c -> .exe.")
        return False

    print(f"[CC] {cc_path} -O2 {c_file} -o {out_exe} -lm")
    passed, out = run([cc_path, "-O2", str(c_file), "-o", str(out_exe), "-lm"], cwd=ROOT)
    if not passed:
        print(f"[FAIL] C cross-compilation failed:\n{out}")
        return False

    print(f"[OK] Built Windows script executable -> {out_exe}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Windows .exe outputs from Debian.")
    parser.add_argument("script", nargs="?", help="Optional .ss script to compile to a Windows .exe")
    parser.add_argument("-o", "--output", help="Output .exe path for the .ss script")
    parser.add_argument("--install-mingw", action="store_true", help="Install mingw-w64 via apt if missing")
    args = parser.parse_args()

    cc_path = find_win_c_compiler()
    if not cc_path and args.install_mingw:
        if install_mingw_apt():
            cc_path = find_win_c_compiler()

    if not cc_path:
        print(f"[MISSING] {MINGW_CC} not found.")
        print("          Run with --install-mingw or run:")
        print("          sudo apt update && sudo apt install -y mingw-w64")
        return 1

    print(f"[OK] Found C compiler: {cc_path}")

    if not ensure_rust_win_target():
        return 1

    exe_path = build_spadescript_exe(cc_path)
    if exe_path is None:
        return 1

    if args.script:
        ss_path = Path(args.script)
        if not ss_path.is_file():
            ss_path = ROOT / args.script
        if not ss_path.is_file():
            print(f"[FAIL] Script not found: {args.script}")
            return 1

        out_exe = Path(args.output) if args.output else ss_path.with_suffix(".exe")
        if not build_ss_to_win_exe(ss_path, out_exe, cc_path):
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
