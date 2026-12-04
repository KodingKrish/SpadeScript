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
    ap = argparse.ArgumentParser(description="StressTester_429_line_of_sight_step_ray")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {args.bin}", file=sys.stderr)
        sys.exit(2)

    src = 'sx = 0; sy = 0; sz = 0; ex = 6; ey = 0; ez = 0; obs_x = 3; obs_y = 0; obs_z = 0; obs_r = 1; dx = ex - sx; dy = ey - sy; dz = ez - sz; t_num = (obs_x - sx) * dx + (obs_y - sy) * dy + (obs_z - sz) * dz; len2 = dx * dx + dy * dy + dz * dz; cx = sx + (dx * t_num) / len2; cy = sy + (dy * t_num) / len2; cz = sz + (dz * t_num) / len2; rx = obs_x - cx; ry = obs_y - cy; rz = obs_z - cz; blocked = rx * rx + ry * ry + rz * rz <= obs_r * obs_r; write[blocked]'
    strict_parity = True

    with tempfile.TemporaryDirectory(prefix="ss_st_429__") as tmpdir:
        ss_path = os.path.join(tmpdir, "prog.ss")
        bc_path = os.path.join(tmpdir, "prog.ssbc")
        native_path = os.path.join(tmpdir, "prog_native")
        with open(ss_path, "w", encoding="utf-8") as f:
            f.write(src)

        vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path, "--vm"])
        if is_hard_crash(vm_rc, vm_to):
            print(f"[StressTester_429_line_of_sight_step_ray] FAIL VM crash rc={vm_rc} err={vm_err.strip()}", file=sys.stderr)
            sys.exit(1)

        c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path])
        if is_hard_crash(c_rc, c_to):
            print(f"[StressTester_429_line_of_sight_step_ray] FAIL bc compile crash rc={c_rc} err={c_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if c_rc == 0 and os.path.exists(bc_path):
            bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path])
            if is_hard_crash(bc_rc, bc_to):
                print(f"[StressTester_429_line_of_sight_step_ray] FAIL bc run crash rc={bc_rc} err={bc_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (bc_rc, bc_out):
                print(f"[StressTester_429_line_of_sight_step_ray] FAIL VM vs BC mismatch vm=({vm_rc}, {vm_out!r}) bc=({bc_rc}, {bc_out!r})", file=sys.stderr)
                sys.exit(1)

        b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path])
        if is_hard_crash(b_rc, b_to):
            print(f"[StressTester_429_line_of_sight_step_ray] FAIL native build crash rc={b_rc} err={b_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if b_rc == 0 and os.path.exists(native_path):
            n_rc, n_out, n_err, n_to = run_cmd([native_path])
            if is_hard_crash(n_rc, n_to):
                print(f"[StressTester_429_line_of_sight_step_ray] FAIL native run crash rc={n_rc} err={n_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if strict_parity and (vm_rc, vm_out) != (n_rc, n_out):
                print(f"[StressTester_429_line_of_sight_step_ray] FAIL VM vs Native mismatch vm=({vm_rc}, {vm_out!r}) native=({n_rc}, {n_out!r})", file=sys.stderr)
                sys.exit(1)

    print(f"[StressTester_429_line_of_sight_step_ray] PASS")


if __name__ == "__main__":
    main()
