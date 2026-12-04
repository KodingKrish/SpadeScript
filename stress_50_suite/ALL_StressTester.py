#!/usr/bin/env python3
import argparse
import glob
import os
import subprocess
import sys
import time


def main():
    ap = argparse.ArgumentParser(description="Run ALL StressTester_01..50 scripts in this folder")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--stop-on-fail", action="store_true")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    scripts = sorted(glob.glob(os.path.join(here, "StressTester_*.py")))
    if not scripts:
        print("No StressTester_*.py scripts found.", file=sys.stderr)
        sys.exit(2)

    passed = 0
    failed = []
    t0 = time.time()

    print(f"Running {len(scripts)} StressTesters from {here}...")
    for script in scripts:
        base = os.path.basename(script)
        p = subprocess.run([sys.executable, script, "--bin", args.bin], capture_output=True, text=True)
        if p.returncode == 0:
            passed += 1
            print(f"  [PASS] {base}")
        else:
            detail = (p.stderr or p.stdout).strip()
            failed.append((base, detail))
            print(f"  [FAIL] {base} -> {detail}")
            if args.stop_on_fail:
                break

    elapsed = time.time() - t0
    print(f"\nSUMMARY: {passed}/{len(scripts)} passed, {len(failed)} failed in {elapsed:.2f}s")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
