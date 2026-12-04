#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys
import tempfile


def run_cmd(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def is_hard_crash(rc, timed_out):
    return timed_out or rc < 0 or rc >= 0x80000000


def main():
    ap = argparse.ArgumentParser(description="StressTester_29: 29_mutual_recursion")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {args.bin}", file=sys.stderr)
        sys.exit(2)

    cases = [
        ("case_a", "define even_step[n] { if[n = 0] then { return[1]; }; return[odd_step[n - 1]]; }; define odd_step[n] { if[n = 0] then { return[0]; }; return[even_step[n - 1]]; }; write[even_step[8]]; write[odd_step[8]];"),
        ("case_b", "define down_a[k] { if[k <= 0] then { return[0]; }; return[down_b[k - 1]]; }; define down_b[k] { if[k <= 0] then { return[0]; }; return[down_a[k - 1]]; }; write[down_a[4]];"),
    ]

    with tempfile.TemporaryDirectory(prefix="ss_st_29_") as tmpdir:
        for label, src in cases:
            ss_path = os.path.join(tmpdir, f"{label}.ss")
            bc_path = os.path.join(tmpdir, f"{label}.ssbc")
            native_path = os.path.join(tmpdir, f"{label}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(src)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                print(f"[StressTester_29] FAIL {label} VM crash rc={vm_rc} err={vm_err.strip()}", file=sys.stderr)
                sys.exit(1)

            c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path])
            if is_hard_crash(c_rc, c_to):
                print(f"[StressTester_29] FAIL {label} bc compile crash rc={c_rc} err={c_err.strip()}", file=sys.stderr)
                sys.exit(1)

            if c_rc == 0 and os.path.exists(bc_path):
                bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path])
                if is_hard_crash(bc_rc, bc_to):
                    print(f"[StressTester_29] FAIL {label} bc run crash rc={bc_rc} err={bc_err.strip()}", file=sys.stderr)
                    sys.exit(1)
                if (vm_rc, vm_out) != (bc_rc, bc_out):
                    print(f"[StressTester_29] FAIL {label} VM vs BC mismatch", file=sys.stderr)
                    sys.exit(1)

            b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path])
            if is_hard_crash(b_rc, b_to):
                print(f"[StressTester_29] FAIL {label} native build crash rc={b_rc} err={b_err.strip()}", file=sys.stderr)
                sys.exit(1)

            if b_rc == 0 and os.path.exists(native_path):
                n_rc, n_out, n_err, n_to = run_cmd([native_path])
                if is_hard_crash(n_rc, n_to):
                    print(f"[StressTester_29] FAIL {label} native run crash rc={n_rc} err={n_err.strip()}", file=sys.stderr)
                    sys.exit(1)
                if (vm_rc, vm_out) != (n_rc, n_out):
                    print(f"[StressTester_29] FAIL {label} VM vs Native mismatch", file=sys.stderr)
                    sys.exit(1)

    print(f"[StressTester_29] PASS (29_mutual_recursion)")


if __name__ == "__main__":
    main()
