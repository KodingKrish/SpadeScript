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


def find_aot_subcommand(bin_path):
    rc, out, err, _ = run_cmd([bin_path, "--help"])
    help_text = f"{out}\n{err}"
    for cand in ("build", "aot", "compile-c", "native"):
        if cand in help_text:
            return cand
    return None


def main():
    ap = argparse.ArgumentParser(description="SpadeScript AOT/native compilation & parity stress tester")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--fuzz", type=int, default=150)
    ap.add_argument("--seed", type=int, default=20261204)
    args = ap.parse_args()

    bin_path = args.bin
    if not os.path.exists(bin_path):
        print(f"Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    aot_cmd = find_aot_subcommand(bin_path)
    if not aot_cmd:
        print("Could not detect AOT subcommand from --help; checking 'build' directly.")
        aot_cmd = "build"

    deterministic_cases = [
        (
            "aot_01_typed_vars_and_casts",
            "var i[int] = [10];\n"
            "var f[float] = [2.5];\n"
            "var s[str] = [\"v2\"];\n"
            "write[i]; write[f]; write[s];\n",
        ),
        (
            "aot_02_recursion_within_limit",
            "define sum_to[n] {\n"
            "  if[n <= 0] then { return[0]; };\n"
            "  return[n + sum_to[n - 1]];\n"
            "};\n"
            "write[sum_to[30]];\n",
        ),
        (
            "aot_03_deep_recursion_depth_guard",
            "define inf[n] { return[inf[n + 1]]; };\n"
            "attempt {\n"
            "  write[inf[0]];\n"
            "} handle[err] {\n"
            "  write[\"caught\"];\n"
            "};\n",
        ),
        (
            "aot_04_attempt_handle_after_recursion",
            "define rec_step[d] {\n"
            "  if[d <= 0] then { return[1]; };\n"
            "  return[rec_step[d - 1] + 1];\n"
            "};\n"
            "attempt {\n"
            "  write[rec_step[8]];\n"
            "} handle[e] {\n"
            "  write[\"recovered\"];\n"
            "};\n"
            "define clean[x] { return[x * 2]; };\n"
            "write[clean[21]];\n",
        ),
        (
            "aot_05_loops_conditionals_and_math",
            "var acc = [0];\n"
            "var idx = [0];\n"
            "while[idx < 10] then {\n"
            "  idx = idx + 1;\n"
            "  if[(idx % 2) = 0] then {\n"
            "    acc = acc + idx;\n"
            "  };\n"
            "};\n"
            "write[acc];\n",
        ),
    ]

    snippets = [
        "var a = [5];\nvar b = [7];\nwrite[a + b];\n",
        "define mul[x, y] { return[x * y]; };\nwrite[mul[6, 9]];\n",
        "if[3 > 1] then { write[\"gt\"]; } else { write[\"le\"]; };\n",
        "let n = 0;\nloop[4] { n = n + 3; };\nwrite[n];\n",
        "attempt { write[10 / 2]; } handle err { write[\"err\"]; };\n",
    ]

    failures = []
    print(f"[Phase 1] Running {len(deterministic_cases)} deterministic AOT cases (subcommand='{aot_cmd}')...")

    with tempfile.TemporaryDirectory(prefix="ss_aot_") as tmpdir:
        for idx, (name, src) in enumerate(deterministic_cases, 1):
            ss_path = os.path.join(tmpdir, f"{name}.ss")
            out_bin = os.path.join(tmpdir, f"{name}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(src)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                failures.append((name, f"VM crashed/timed out: rc={vm_rc} err={vm_err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            b_rc, b_out, b_err, b_to = run_cmd([bin_path, aot_cmd, ss_path, "-o", out_bin])
            if is_hard_crash(b_rc, b_to):
                failures.append((name, f"AOT build crashed/timed out: rc={b_rc} err={b_err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            if b_rc != 0 or not os.path.exists(out_bin):
                failures.append((name, f"AOT build failed (rc={b_rc}): {b_err.strip() or b_out.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            n_rc, n_out, n_err, n_to = run_cmd([out_bin])
            if is_hard_crash(n_rc, n_to):
                failures.append((name, f"Native binary crashed/timed out: rc={n_rc} err={n_err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            if (vm_rc, vm_out) != (n_rc, n_out):
                failures.append(
                    (
                        name,
                        f"Parity mismatch: VM=(rc={vm_rc}, out={vm_out!r}) vs Native=(rc={n_rc}, out={n_out!r})",
                    )
                )
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            print(f"  [{idx:02d}/{len(deterministic_cases):02d}] PASS  {name}")

        print(f"\n[Phase 2] Running {args.fuzz} randomized VM vs. Native differential iterations (seed={args.seed})...")
        rng = random.Random(args.seed)
        t0 = time.time()
        for i in range(1, args.fuzz + 1):
            prog = "".join(rng.choice(snippets) for _ in range(rng.randint(1, 4)))
            ss_path = os.path.join(tmpdir, f"aot_fuzz_{i}.ss")
            out_bin = os.path.join(tmpdir, f"aot_fuzz_{i}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(prog)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                failures.append((f"fuzz_{i}", f"VM hard crash: rc={vm_rc} err={vm_err.strip()}"))
                break

            b_rc, _, b_err, b_to = run_cmd([bin_path, aot_cmd, ss_path, "-o", out_bin])
            if is_hard_crash(b_rc, b_to):
                failures.append((f"fuzz_{i}", f"AOT build hard crash: rc={b_rc} err={b_err.strip()}"))
                break

            if b_rc == 0 and os.path.exists(out_bin):
                n_rc, n_out, n_err, n_to = run_cmd([out_bin])
                if is_hard_crash(n_rc, n_to):
                    failures.append((f"fuzz_{i}", f"Native hard crash: rc={n_rc} err={n_err.strip()}"))
                    break
                if (vm_rc, vm_out) != (n_rc, n_out):
                    failures.append(
                        (
                            f"fuzz_{i}",
                            f"Mismatch VM=({vm_rc}, {vm_out!r}) vs Native=({n_rc}, {n_out!r}) on:\n{prog}",
                        )
                    )
                    break

            if i % 50 == 0 or i == args.fuzz:
                print(f"  [aot-fuzz {i}/{args.fuzz}] {len(failures)} issues ({time.time() - t0:.1f}s elapsed)")

    if failures:
        print("\nFAILURES DETECTED:")
        for fname, detail in failures:
            print(f"  - {fname}: {detail}")
        sys.exit(1)

    print(f"\nALL NATIVE AOT & PARITY TESTS PASSED! ({len(deterministic_cases)} cases + {args.fuzz} fuzz iterations)")


if __name__ == "__main__":
    main()
