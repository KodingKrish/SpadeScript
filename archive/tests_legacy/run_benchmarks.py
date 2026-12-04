#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

WORKLOADS = {
    "loop_sum": '''
var i = [0];
var acc = [0];
while[i < 200000] then {
    i = [i + 1];
    acc = [acc + i];
};
write[acc];
''',
    "nested_call": '''
define add_step[a, b] {
    return[a + b] | [int];
};
var n = [0];
var total = [0];
while[n < 50000] then {
    n = [n + 1];
    total = [add_step[total, n]];
};
write[total];
''',
    "list_ops": '''
var items[list] = [];
var k = [0];
while[k < 20000] then {
    k = [k + 1];
    items.add[k];
};
write[items.len[]];
''',
}


def find_repo_benchmarks() -> list[Path]:
    matches = []
    for p in ROOT.rglob("*"):
        if p.is_file() and "bench" in p.name.lower() and p.suffix in {".py", ".sh", ".rs"} and not str(p).startswith(str(ROOT / "target")):
            matches.append(p)
    return sorted(matches)


def timed_run(args: list[str], timeout: int = 30):
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        dt = time.perf_counter() - t0
        return p.returncode, p.stdout, p.stderr, dt, False
    except subprocess.TimeoutExpired as e:
        dt = time.perf_counter() - t0
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, dt, True


def main():
    ap = argparse.ArgumentParser(description="Run SpadeScript benchmarks")
    ap.add_argument("--bin", default=str(ROOT / "target" / "release" / "spadescript"))
    ap.add_argument("--runs", type=int, default=3, help="Iterations per workload for median/best timing")
    args = ap.parse_args()

    bin_path = Path(args.bin)
    if not bin_path.is_file():
        print(f"[err] Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    repo_benches = find_repo_benchmarks()
    if repo_benches:
        print("=== Found benchmark files in repo ===")
        for b in repo_benches:
            print(f"  - {b.relative_to(ROOT)}")
            if b.suffix == ".py":
                rc, out, err, dt, to = timed_run([sys.executable, str(b)])
                print(f"    -> rc={rc} to={to} time={dt:.3f}s")
                if out.strip():
                    print(f"       stdout: {out.strip().splitlines()[-1]}")
                if err.strip():
                    print(f"       stderr: {err.strip().splitlines()[-1]}")

    print(f"\n=== Built-in workload benchmark (runs={args.runs}) ===")
    with tempfile.TemporaryDirectory(prefix="ss_bench__") as tmpdir:
        tmp = Path(tmpdir)
        for name, src in WORKLOADS.items():
            ss_path = tmp / f"{name}.ss"
            bc_path = tmp / f"{name}.ssbc"
            nat_path = tmp / f"{name}_native"
            ss_path.write_text(src.lstrip(), encoding="utf-8")

            c_rc, _, c_err, c_dt, _ = timed_run([str(bin_path), "compile", str(ss_path), "-o", str(bc_path)])
            b_rc, _, b_err, b_dt, _ = timed_run([str(bin_path), "build", str(ss_path), "-o", str(nat_path)])

            vm_times = []
            bc_times = []
            nat_times = []
            vm_ref = None
            bc_ref = None
            nat_ref = None

            for _ in range(max(1, args.runs)):
                rc, out, err, dt, to = timed_run([str(bin_path), "run", str(ss_path), "--vm"])
                if rc == 0 and not to:
                    vm_times.append(dt)
                    vm_ref = (rc, out)

                if c_rc == 0 and bc_path.is_file():
                    rc2, out2, _, dt2, to2 = timed_run([str(bin_path), "run", str(bc_path)])
                    if rc2 == 0 and not to2:
                        bc_times.append(dt2)
                        bc_ref = (rc2, out2)

                if b_rc == 0 and nat_path.is_file():
                    rc3, out3, _, dt3, to3 = timed_run([str(nat_path)])
                    if rc3 == 0 and not to3:
                        nat_times.append(dt3)
                        nat_ref = (rc3, out3)

            vm_s = f"{min(vm_times):.4f}s" if vm_times else "FAIL"
            bc_s = f"{min(bc_times):.4f}s" if bc_times else (f"c_rc={c_rc}" if c_rc else "FAIL")
            nat_s = f"{min(nat_times):.4f}s" if nat_times else (f"b_rc={b_rc}" if b_rc else "FAIL")
            parity = (vm_ref is not None and vm_ref == bc_ref and (nat_ref is None or vm_ref == nat_ref))

            print(f"[{name:14s}] vm={vm_s:9s} bc={bc_s:9s} nat={nat_s:9s} parity={parity} | out={vm_ref[1].strip() if vm_ref else 'err'!r}")


if __name__ == "__main__":
    main()
