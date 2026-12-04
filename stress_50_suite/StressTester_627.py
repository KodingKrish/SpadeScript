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
    ap = argparse.ArgumentParser(description="StressTester_627_shield_barrier_regen_delay_v4")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {args.bin}", file=sys.stderr)
        sys.exit(2)

    src = '__pro_v = 3; shield = 10; max_s = 50; delay = 3; dmg_taken = true; i = 0; while i < 7 { if dmg_taken { delay = 3; dmg_taken = false } elif delay > 0 { delay = delay - 1 } else { shield = shield + 12; if shield > max_s { shield = max_s } }; i = i + 1 }; write[shield]'
    strict_parity = True

    with tempfile.TemporaryDirectory(prefix="ss_st_627__") as tmpdir:
        ss_path = os.path.join(tmpdir, "prog.ss")
        bc_path = os.path.join(tmpdir, "prog.ssbc")
        native_path = os.path.join(tmpdir, "prog_native")
        with open(ss_path, "w", encoding="utf-8") as f:
            f.write(src)

        vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path, "--vm"])
        if is_hard_crash(vm_rc, vm_to):
            print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL VM crash rc={vm_rc} err={vm_err.strip()}", file=sys.stderr)
            sys.exit(1)

        c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path])
        if is_hard_crash(c_rc, c_to):
            print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL bc compile crash rc={c_rc} err={c_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if c_rc == 0 and os.path.exists(bc_path):
            bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path])
            if is_hard_crash(bc_rc, bc_to):
                print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL bc run crash rc={bc_rc} err={bc_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (bc_rc, bc_out):
                print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL VM vs BC mismatch vm=({vm_rc}, {vm_out!r}) bc=({bc_rc}, {bc_out!r})", file=sys.stderr)
                sys.exit(1)

        b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path])
        if is_hard_crash(b_rc, b_to):
            print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL native build crash rc={b_rc} err={b_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if b_rc == 0 and os.path.exists(native_path):
            n_rc, n_out, n_err, n_to = run_cmd([native_path])
            if is_hard_crash(n_rc, n_to):
                print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL native run crash rc={n_rc} err={n_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (n_rc, n_out):
                print(f"[StressTester_627_shield_barrier_regen_delay_v4] FAIL VM vs Native mismatch vm=({vm_rc}, {vm_out!r}) native=({n_rc}, {n_out!r})", file=sys.stderr)
                sys.exit(1)

    print(f"[StressTester_627_shield_barrier_regen_delay_v4] PASS")


if __name__ == "__main__":
    main()
