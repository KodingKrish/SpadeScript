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
    ap = argparse.ArgumentParser(description="StressTester_413_aabb_3d_collision")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {args.bin}", file=sys.stderr)
        sys.exit(2)

    src = 'ax1 = 0; ay1 = 0; az1 = 0; ax2 = 6; ay2 = 6; az2 = 6; bx1 = 4; by1 = 2; bz1 = 5; bx2 = 9; by2 = 8; bz2 = 10; hit = (ax1 <= bx2 && bx1 <= ax2) && (ay1 <= by2 && by1 <= ay2) && (az1 <= bz2 && bz1 <= az2); write[hit]'
    strict_parity = True

    with tempfile.TemporaryDirectory(prefix="ss_st_413__") as tmpdir:
        ss_path = os.path.join(tmpdir, "prog.ss")
        bc_path = os.path.join(tmpdir, "prog.ssbc")
        native_path = os.path.join(tmpdir, "prog_native")
        with open(ss_path, "w", encoding="utf-8") as f:
            f.write(src)

        vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path, "--vm"])
        if is_hard_crash(vm_rc, vm_to):
            print(f"[StressTester_413_aabb_3d_collision] FAIL VM crash rc={vm_rc} err={vm_err.strip()}", file=sys.stderr)
            sys.exit(1)

        c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path])
        if is_hard_crash(c_rc, c_to):
            print(f"[StressTester_413_aabb_3d_collision] FAIL bc compile crash rc={c_rc} err={c_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if c_rc == 0 and os.path.exists(bc_path):
            bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path])
            if is_hard_crash(bc_rc, bc_to):
                print(f"[StressTester_413_aabb_3d_collision] FAIL bc run crash rc={bc_rc} err={bc_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (bc_rc, bc_out):
                print(f"[StressTester_413_aabb_3d_collision] FAIL VM vs BC mismatch vm=({vm_rc}, {vm_out!r}) bc=({bc_rc}, {bc_out!r})", file=sys.stderr)
                sys.exit(1)

        b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path])
        if is_hard_crash(b_rc, b_to):
            print(f"[StressTester_413_aabb_3d_collision] FAIL native build crash rc={b_rc} err={b_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if b_rc == 0 and os.path.exists(native_path):
            n_rc, n_out, n_err, n_to = run_cmd([native_path])
            if is_hard_crash(n_rc, n_to):
                print(f"[StressTester_413_aabb_3d_collision] FAIL native run crash rc={n_rc} err={n_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (n_rc, n_out):
                print(f"[StressTester_413_aabb_3d_collision] FAIL VM vs Native mismatch vm=({vm_rc}, {vm_out!r}) native=({n_rc}, {n_out!r})", file=sys.stderr)
                sys.exit(1)

    print(f"[StressTester_413_aabb_3d_collision] PASS")


if __name__ == "__main__":
    main()
