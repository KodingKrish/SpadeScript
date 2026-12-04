#!/usr/bin/env python3
import argparse
import os
import random
import subprocess
import sys
import tempfile
import time


def run_cmd(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def is_hard_crash(rc, timed_out):
    if timed_out:
        return True
    return rc < 0 or rc >= 0x80000000


def main():
    ap = argparse.ArgumentParser(description="SpadeScript control-flow & error-handling parity stress tester")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--fuzz", type=int, default=200)
    ap.add_argument("--seed", type=int, default=20261205)
    args = ap.parse_args()

    bin_path = args.bin
    if not os.path.exists(bin_path):
        print(f"Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    deterministic_cases = [
        (
            "cf_01_nested_loops_and_early_break",
            "var total = [0];\n"
            "var i = [0];\n"
            "while[i < 5] then {\n"
            "  i = i + 1;\n"
            "  var j = [0];\n"
            "  while[j < 5] then {\n"
            "    j = j + 1;\n"
            "    if[j = 3] then { break[]; };\n"
            "    total = total + 1;\n"
            "  };\n"
            "};\n"
            "write[total];\n",
        ),
        (
            "cf_02_if_else_chain_and_fn_return",
            "define classify[n] {\n"
            "  if[n < 0] then { return[\"neg\"]; };\n"
            "  if[n = 0] then { return[\"zero\"]; };\n"
            "  return[\"pos\"];\n"
            "};\n"
            "write[classify[-4]];\n"
            "write[classify[0]];\n"
            "write[classify[9]];\n",
        ),
        (
            "cf_03_nested_attempt_handle_unwinding",
            "attempt {\n"
            "  attempt {\n"
            "    var x = [1 / 0];\n"
            "    write[x];\n"
            "  } handle[inner_err] {\n"
            "    write[\"inner_caught\"];\n"
            "    var y = [1 / 0];\n"
            "    write[y];\n"
            "  };\n"
            "} handle[outer_err] {\n"
            "  write[\"outer_caught\"];\n"
            "};\n"
            "write[\"after_unwind\"];\n",
        ),
        (
            "cf_04_loop_inside_attempt_handle",
            "var steps = [0];\n"
            "attempt {\n"
            "  loop[10] {\n"
            "    steps = steps + 1;\n"
            "    if[steps = 4] then {\n"
            "      var bad = [1 % 0];\n"
            "      write[bad];\n"
            "    };\n"
            "  };\n"
            "} handle[err] {\n"
            "  write[steps];\n"
            "};\n",
        ),
        (
            "cf_05_mutual_even_odd_recursion",
            "define is_even[n] {\n"
            "  if[n = 0] then { return[1]; };\n"
            "  return[is_odd[n - 1]];\n"
            "};\n"
            "define is_odd[n] {\n"
            "  if[n = 0] then { return[0]; };\n"
            "  return[is_even[n - 1]];\n"
            "};\n"
            "write[is_even[12]];\n"
            "write[is_odd[12]];\n",
        ),
    ]

    blocks = [
        "var k = [0];\nloop[3] { k = k + 2; };\nwrite[k];\n",
        "if[2 < 5] then { write[\"t\"]; } else { write[\"f\"]; };\n",
        "attempt { write[20 / 4]; } handle[e] { write[\"err\"]; };\n",
        "define dbl[v] { return[v * 2]; };\nwrite[dbl[8]];\n",
        "var m = [1];\nwhile[m < 4] then { m = m + 1; };\nwrite[m];\n",
    ]

    failures = []
    print(f"[Phase 1] Running {len(deterministic_cases)} deterministic control-flow & error cases...")

    with tempfile.TemporaryDirectory(prefix="ss_cf_") as tmpdir:
        for idx, (name, src) in enumerate(deterministic_cases, 1):
            ss_path = os.path.join(tmpdir, f"{name}.ss")
            bc_path = os.path.join(tmpdir, f"{name}.ssbc")
            native_path = os.path.join(tmpdir, f"{name}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(src)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                failures.append((name, f"VM hard crash: rc={vm_rc} err={vm_err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            c_rc, _, c_err, c_to = run_cmd([bin_path, "compile", ss_path, "-o", bc_path])
            if not c_to and c_rc == 0 and os.path.exists(bc_path):
                bc_rc, bc_out, bc_err, bc_to = run_cmd([bin_path, "run", bc_path])
                if is_hard_crash(bc_rc, bc_to):
                    failures.append((name, f"Bytecode hard crash: rc={bc_rc} err={bc_err.strip()}"))
                    print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                    continue
                if (vm_rc, vm_out) != (bc_rc, bc_out):
                    failures.append(
                        (
                            name,
                            f"VM vs .ssbc mismatch: VM=({vm_rc}, {vm_out!r}) vs BC=({bc_rc}, {bc_out!r})",
                        )
                    )
                    print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                    continue

            b_rc, _, b_err, b_to = run_cmd([bin_path, "build", ss_path, "-o", native_path])
            if is_hard_crash(b_rc, b_to):
                failures.append((name, f"Native build hard crash: rc={b_rc} err={b_err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            if b_rc == 0 and os.path.exists(native_path):
                n_rc, n_out, n_err, n_to = run_cmd([native_path])
                if is_hard_crash(n_rc, n_to):
                    failures.append((name, f"Native run hard crash: rc={n_rc} err={n_err.strip()}"))
                    print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                    continue
                if (vm_rc, vm_out) != (n_rc, n_out):
                    failures.append(
                        (
                            name,
                            f"VM vs Native mismatch: VM=({vm_rc}, {vm_out!r}) vs Native=({n_rc}, {n_out!r})",
                        )
                    )
                    print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                    continue

            print(f"  [{idx:02d}/{len(deterministic_cases):02d}] PASS  {name}")

        print(f"\n[Phase 2] Running {args.fuzz} randomized 3-way parity iterations (.ss vs .ssbc vs native, seed={args.seed})...")
        rng = random.Random(args.seed)
        t0 = time.time()
        for i in range(1, args.fuzz + 1):
            prog = "".join(rng.choice(blocks) for _ in range(rng.randint(1, 4)))
            ss_path = os.path.join(tmpdir, f"cf_fuzz_{i}.ss")
            bc_path = os.path.join(tmpdir, f"cf_fuzz_{i}.ssbc")
            native_path = os.path.join(tmpdir, f"cf_fuzz_{i}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(prog)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                failures.append((f"fuzz_{i}", f"VM hard crash: rc={vm_rc} err={vm_err.strip()}"))
                break

            c_rc, _, c_err, c_to = run_cmd([bin_path, "compile", ss_path, "-o", bc_path])
            if is_hard_crash(c_rc, c_to):
                failures.append((f"fuzz_{i}", f"Bytecode compile hard crash: rc={c_rc} err={c_err.strip()}"))
                break

            if c_rc == 0 and os.path.exists(bc_path):
                bc_rc, bc_out, bc_err, bc_to = run_cmd([bin_path, "run", bc_path])
                if is_hard_crash(bc_rc, bc_to):
                    failures.append((f"fuzz_{i}", f"Bytecode run hard crash: rc={bc_rc} err={bc_err.strip()}"))
                    break
                if (vm_rc, vm_out) != (bc_rc, bc_out):
                    failures.append((f"fuzz_{i}", f"VM vs BC mismatch on:\n{prog}"))
                    break

            b_rc, _, b_err, b_to = run_cmd([bin_path, "build", ss_path, "-o", native_path])
            if is_hard_crash(b_rc, b_to):
                failures.append((f"fuzz_{i}", f"Native build hard crash: rc={b_rc} err={b_err.strip()}"))
                break

            if b_rc == 0 and os.path.exists(native_path):
                n_rc, n_out, n_err, n_to = run_cmd([native_path])
                if is_hard_crash(n_rc, n_to):
                    failures.append((f"fuzz_{i}", f"Native run hard crash: rc={n_rc} err={n_err.strip()}"))
                    break
                if (vm_rc, vm_out) != (n_rc, n_out):
                    failures.append((f"fuzz_{i}", f"VM vs Native mismatch on:\n{prog}"))
                    break

            if i % 50 == 0 or i == args.fuzz:
                print(f"  [cf-fuzz {i}/{args.fuzz}] {len(failures)} issues ({time.time() - t0:.1f}s elapsed)")

    if failures:
        print("\nFAILURES DETECTED:")
        for fname, detail in failures:
            print(f"  - {fname}: {detail}")
        sys.exit(1)

    print(f"\nALL CONTROL FLOW & ERROR PARITY TESTS PASSED! ({len(deterministic_cases)} cases + {args.fuzz} fuzz iterations)")


if __name__ == "__main__":
    main()
