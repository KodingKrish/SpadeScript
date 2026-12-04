#!/usr/bin/env python3
"""
RunAllSSV_1.py — Runs the full SpadeScript verification pipeline in one command:
  1. cargo test
  2. cargo build --release
  3. Smoke test (examples/hello.ss + multicore/GC check)
  4. StressTestSSV_1.py (--fuzz 1000)
  5. StressTestSSV_2.py (--report-all)
  6. BenchSortCompare.py (--n 400)
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def run_step(name: str, cmd: list[str], env: dict[str, str] | None = None) -> tuple[str, bool, float]:
    print(f"\n{'=' * 72}\n[RUN] {name}: {' '.join(cmd)}\n{'=' * 72}")
    t0 = time.time()
    res = subprocess.run(cmd, cwd=ROOT, env=env)
    dt = time.time() - t0
    return name, (res.returncode == 0), dt


def main() -> int:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        print("Error: cargo not found in PATH or ~/.cargo/bin", file=sys.stderr)
        return 1

    exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    steps: list[tuple[str, list[str], dict[str, str] | None]] = [
        ("Rust Unit & Integration Tests", [cargo, "test"], env),
        ("Release Build", [cargo, "build", "--release"], env),
        ("Sample Smoke Test", [str(exe), "run", str(ROOT / "examples" / "hello.ss")], env),
    ]
    if (ROOT / "StressTestSSV_1.py").is_file():
        steps.append(("StressTestSSV_1 (25 cases + 1000 fuzz)", [sys.executable, str(ROOT / "StressTestSSV_1.py"), "--fuzz", "1000"], env))
    if (ROOT / "StressTestSSV_2.py").is_file():
        steps.append(("StressTestSSV_2 (Hardening & .ssbc fuzz)", [sys.executable, str(ROOT / "StressTestSSV_2.py"), "--report-all"], env))
    if (ROOT / "StressTestWeirdSyntax_3.py").is_file():
        steps.append(("StressTestWeirdSyntax_3 (WTF & chaos)", [sys.executable, str(ROOT / "StressTestWeirdSyntax_3.py")], env))
    if (ROOT / "BenchSortCompare.py").is_file():
        steps.append(("BenchSortCompare (N=400 multi-lang)", [sys.executable, str(ROOT / "BenchSortCompare.py"), "--n", "400"], env))

    results = []
    t_total = time.time()
    for name, cmd, senv in steps:
        res = run_step(name, cmd, senv)
        results.append(res)
        if not res[1]:
            print(f"\n[STOPPED] Step '{name}' failed!", file=sys.stderr)
            break

    print(f"\n{'=' * 72}\nRUN SUMMARY (Total elapsed: {time.time() - t_total:.2f}s)\n{'=' * 72}")
    all_ok = True
    for name, ok, dt in results:
        status = "PASS" if ok else "FAIL"
        all_ok &= ok
        print(f"  [{status}] {name:<44} ({dt:.2f}s)")
    print("=" * 72)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
