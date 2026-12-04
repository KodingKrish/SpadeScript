#!/usr/bin/env bash
set -euo pipefail

OUT_DIR="stress_50_suite"
mkdir -p "$OUT_DIR"

python3 - <<'PY'
import os

out_dir = "stress_50_suite"
os.makedirs(out_dir, exist_ok=True)

scenarios = [
    ("01_empty_and_whitespace", '""', '"   \\t\\r\\n  "'),
    ("02_semicolon_flood", '";;;;;;"', '"var a = [1];;; write[a];;;"'),
    ("03_line_comments_eof", '"// trailing comment"', '"var x = [5]; // eol\\nwrite[x];"'),
    ("04_unclosed_block_comment", '"/* unclosed comment"', '"/* closed */\\nwrite[1];"'),
    ("05_string_literals_escapes", '"write[\\"hello\\\\nworld\\"];"', '"write[\\"tab\\\\there\\"];"'),
    ("06_unclosed_double_quote", '"write[\\"unterminated"', '"write[\\"ok\\"];"'),
    ("07_unclosed_single_quote", '"write[\'unterminated"', '"write[42];"'),
    ("08_unclosed_brackets", '"write[123"', '"write[[1, 2, 3]];"'),
    ("09_unclosed_parens", '"write[(1 + 2"', '"write[(1 + 2) * 3];"'),
    ("10_unclosed_braces", '"if[1 = 1] then { write[1];"', '"if[1 = 1] then { write[1]; };"'),
    ("11_integer_arithmetic", '"var a = [12]; var b = [5]; write[a + b]; write[a - b]; write[a * b]; write[a / b]; write[a % b];"', '"write[(2 + 3) * 4];"'),
    ("12_float_arithmetic", '"var x = [2.5]; var y = [1.5]; write[x + y]; write[x * y];"', '"write[1.0 + 2.25];"'),
    ("13_unary_chains", '"write[-----5]; write[----5]; write[-(1 + -(2 + -3))];"', '"write[-0];"'),
    ("14_equality_comparisons", '"write[1 = 1]; write[1 = 2]; write[1 < 2]; write[2 > 1];"', '"var k = [10]; write[k = 10];"'),
    ("15_var_declarations", '"var n = [7]; var s = [\\"spade\\"]; write[n]; write[s];"', '"var empty = [0]; write[empty];"'),
    ("16_var_reassignment", '"var c = [1]; c = c + 1; c = c * 10; write[c];"', '"var v = [3]; v = v + 4; write[v];"'),
    ("17_lock_immutability", '"lock var fixed = [99]; write[fixed];"', '"lock var tag = [\\"locked\\"]; write[tag];"'),
    ("18_type_casting", '"write[cast[42, str]]; write[cast[\\"15\\", int] + 5];"', '"write[cast[3.5, str]];"'),
    ("19_if_then_branch", '"var flag = [1]; if[flag = 1] then { write[\\"yes\\"]; };"', '"if[0 = 1] then { write[\\"no\\"]; }; write[\\"done\\"];"'),
    ("20_if_else_branch", '"if[5 < 2] then { write[\\"lt\\"]; } else { write[\\"gte\\"]; };"', '"if[5 > 2] then { write[\\"gt\\"]; } else { write[\\"lte\\"]; };"'),
    ("21_while_loops", '"var i = [0]; var sum = [0]; while[i < 6] then { i = i + 1; sum = sum + i; }; write[sum];"', '"var n = [3]; while[n > 0] then { n = n - 1; }; write[n];"'),
    ("22_counted_loop_blocks", '"var acc = [0]; loop[5] { acc = acc + 2; }; write[acc];"', '"loop[3] { write[\\"tick\\"]; };"'),
    ("23_break_in_while", '"var i = [0]; while[i < 20] then { i = i + 1; if[i = 4] then { break[]; }; }; write[i];"', '"var x = [0]; while[1 = 1] then { x = x + 3; if[x >= 9] then { break[]; }; }; write[x];"'),
    ("24_nested_loops", '"var total = [0]; var a = [0]; while[a < 3] then { a = a + 1; var b = [0]; while[b < 4] then { b = b + 1; total = total + 1; }; }; write[total];"', '"loop[2] { loop[2] { write[1]; }; };"'),
    ("25_simple_functions", '"define sq[x] { return[x * x]; }; write[sq[6]];"', '"define greet[] { return[\\"hi\\"]; }; write[greet[]];"'),
    ("26_multi_arg_functions", '"define sub_mul[a, b, c] { return[(a - b) * c]; }; write[sub_mul[10, 3, 4]];"', '"define sum2[x, y] { return[x + y]; }; write[sum2[11, 22]];"'),
    ("27_early_return_paths", '"define sign[n] { if[n < 0] then { return[-1]; }; if[n = 0] then { return[0]; }; return[1]; }; write[sign[-8]]; write[sign[0]]; write[sign[8]];"', '"define first_even[a, b] { if[(a % 2) = 0] then { return[a]; }; return[b]; }; write[first_even[3, 8]];"'),
    ("28_bounded_recursion", '"define fact[n] { if[n <= 1] then { return[1]; }; return[n * fact[n - 1]]; }; write[fact[6]];"', '"define tri[n] { if[n <= 0] then { return[0]; }; return[n + tri[n - 1]]; }; write[tri[10]];"'),
    ("29_mutual_recursion", '"define even_step[n] { if[n = 0] then { return[1]; }; return[odd_step[n - 1]]; }; define odd_step[n] { if[n = 0] then { return[0]; }; return[even_step[n - 1]]; }; write[even_step[8]]; write[odd_step[8]];"', '"define down_a[k] { if[k <= 0] then { return[0]; }; return[down_b[k - 1]]; }; define down_b[k] { if[k <= 0] then { return[0]; }; return[down_a[k - 1]]; }; write[down_a[4]];"'),
    ("30_deep_recursion_guard", '"define inf_rec[d] { return[inf_rec[d + 1]]; }; attempt { write[inf_rec[0]]; } handle[err] { write[\\"depth_guarded\\"]; };"', '"attempt { var z = [1 / 0]; write[z]; } handle[e] { write[\\"div_guarded\\"]; };"'),
    ("31_attempt_handle_basic", '"attempt { var r = [10 / 2]; write[r]; } handle[err] { write[\\"err\\"]; };"', '"attempt { var bad = [10 / 0]; write[bad]; } handle[err] { write[\\"caught\\"]; };"'),
    ("32_nested_attempt_handle", '"attempt { attempt { var x = [1 / 0]; write[x]; } handle[e1] { write[\\"inner\\"]; var y = [1 % 0]; write[y]; }; } handle[e2] { write[\\"outer\\"]; };"', '"attempt { write[\\"safe\\"]; } handle[e] { write[\\"never\\"]; };"'),
    ("33_attempt_with_loops", '"var count = [0]; attempt { loop[8] { count = count + 1; if[count = 5] then { var boom = [1 / 0]; write[boom]; }; }; } handle[err] { write[count]; };"', '"var k = [0]; while[k < 3] then { k = k + 1; }; write[k];"'),
    ("34_attempt_with_functions", '"define risky[v] { if[v = 0] then { var x = [1 / 0]; return[x]; }; return[v * 2]; }; attempt { write[risky[5]]; write[risky[0]]; } handle[err] { write[\\"fn_err\\"]; };"', '"define ok_fn[v] { return[v + 1]; }; write[ok_fn[9]];"'),
    ("35_lists_and_indexing", '"var nums = [10, 20, 30, 40]; write[nums[0]]; write[nums[3]];"', '"var pair = [7, 14]; write[pair[1]];"'),
    ("36_nested_lists", '"var grid = [[1, 2], [3, 4]]; var row = [grid[1]]; write[row[0]];"', '"var nested = [[5]]; var first = [nested[0]]; write[first[0]];"'),
    ("37_prefix_truncation_1", '"var a = [1]; var b = [2]; write[a + b];"[:7]', '"var a = [1]; var b = [2]; write[a + b];"[:15]'),
    ("38_prefix_truncation_2", '"define f[x] { return[x + 1]; }; write[f[4]];"[:12]', '"define f[x] { return[x + 1]; }; write[f[4]];"[:24]'),
    ("39_prefix_truncation_3", '"if[1 = 1] then { write[\\"ok\\"]; } else { write[\\"no\\"]; };"[:16]', '"if[1 = 1] then { write[\\"ok\\"]; } else { write[\\"no\\"]; };"[:28]'),
    ("40_trailing_plus", '"write[1 +"', '"write[1 + 2];"'),
    ("41_trailing_minus", '"write[-"', '"write[-5];"'),
    ("42_trailing_not", '"write[!"', '"write[!0];"'),
    ("43_trailing_dot", '"write[obj."', '"write[123];"'),
    ("44_trailing_attempt", '"attempt { write[1]; }"', '"attempt { write[1]; } handle[e] { write[2]; };"'),
    ("45_nul_byte_input", '"write[\\"a\\x00b\\"]"', '"write[\\"clean\\"];"'),
    ("46_bytecode_compile_run", '"var x = [12]; var y = [8]; write[x + y];"', '"var n = [5]; write[n * 3];"'),
    ("47_bytecode_parity_fn_loop", '"define acc_sum[k] { var s = [0]; var i = [1]; while[i <= k] then { s = s + i; i = i + 1; }; return[s]; }; write[acc_sum[10]];"', '"write[55];"'),
    ("48_native_build_parity", '"define fib_step[n] { if[n <= 1] then { return[n]; }; return[fib_step[n - 1] + fib_step[n - 2]]; }; write[fib_step[10]];"', '"write[55];"'),
    ("49_native_error_parity", '"attempt { var x = [10 / 0]; write[x]; } handle[err] { write[\\"native_handled\\"]; };"', '"write[\\"native_handled\\"];"'),
    ("50_combined_stress_mix", '"var total = [0]; define step_val[x] { return[x + 2]; }; loop[4] { total = total + step_val[3]; }; attempt { if[total = 20] then { write[total]; }; } handle[err] { write[\\"fail\\"]; };"', '"write[20];"'),
]

template = '''#!/usr/bin/env python3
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
    ap = argparse.ArgumentParser(description="StressTester_{num}: {name}")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {{args.bin}}", file=sys.stderr)
        sys.exit(2)

    cases = [
        ("case_a", {case_a}),
        ("case_b", {case_b}),
    ]

    with tempfile.TemporaryDirectory(prefix="ss_st_{num}_") as tmpdir:
        for label, src in cases:
            ss_path = os.path.join(tmpdir, f"{{label}}.ss")
            bc_path = os.path.join(tmpdir, f"{{label}}.ssbc")
            native_path = os.path.join(tmpdir, f"{{label}}_native")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(src)

            vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path])
            if is_hard_crash(vm_rc, vm_to):
                print(f"[StressTester_{num}] FAIL {{label}} VM crash rc={{vm_rc}} err={{vm_err.strip()}}", file=sys.stderr)
                sys.exit(1)

            c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path])
            if is_hard_crash(c_rc, c_to):
                print(f"[StressTester_{num}] FAIL {{label}} bc compile crash rc={{c_rc}} err={{c_err.strip()}}", file=sys.stderr)
                sys.exit(1)

            if c_rc == 0 and os.path.exists(bc_path):
                bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path])
                if is_hard_crash(bc_rc, bc_to):
                    print(f"[StressTester_{num}] FAIL {{label}} bc run crash rc={{bc_rc}} err={{bc_err.strip()}}", file=sys.stderr)
                    sys.exit(1)
                if (vm_rc, vm_out) != (bc_rc, bc_out):
                    print(f"[StressTester_{num}] FAIL {{label}} VM vs BC mismatch", file=sys.stderr)
                    sys.exit(1)

            b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path])
            if is_hard_crash(b_rc, b_to):
                print(f"[StressTester_{num}] FAIL {{label}} native build crash rc={{b_rc}} err={{b_err.strip()}}", file=sys.stderr)
                sys.exit(1)

            if b_rc == 0 and os.path.exists(native_path):
                n_rc, n_out, n_err, n_to = run_cmd([native_path])
                if is_hard_crash(n_rc, n_to):
                    print(f"[StressTester_{num}] FAIL {{label}} native run crash rc={{n_rc}} err={{n_err.strip()}}", file=sys.stderr)
                    sys.exit(1)
                if (vm_rc, vm_out) != (n_rc, n_out):
                    print(f"[StressTester_{num}] FAIL {{label}} VM vs Native mismatch", file=sys.stderr)
                    sys.exit(1)

    print(f"[StressTester_{num}] PASS ({name})")


if __name__ == "__main__":
    main()
'''

assert len(scenarios) == 50, f"Expected 50 scenarios, got {len(scenarios)}"
for idx, (name, ca, cb) in enumerate(scenarios, 1):
    num = f"{idx:02d}"
    script_path = os.path.join(out_dir, f"StressTester_{num}.py")
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(template.format(num=num, name=name, case_a=ca, case_b=cb))
    os.chmod(script_path, 0o755)

runner_code = '''#!/usr/bin/env python3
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
    print(f"\\nSUMMARY: {passed}/{len(scripts)} passed, {len(failed)} failed in {elapsed:.2f}s")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
'''

runner_path = os.path.join(out_dir, "ALL_StressTester.py")
with open(runner_path, "w", encoding="utf-8") as f:
    f.write(runner_code)
os.chmod(runner_path, 0o755)
print(f"Created 50 StressTester_*.py scripts + ALL_StressTester.py in {out_dir}/")
PY
python3 stress_50_suite/ALL_StressTester.py
