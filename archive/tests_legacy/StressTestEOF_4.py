#!/usr/bin/env python3
import argparse
import os
import random
import subprocess
import sys
import tempfile
import time


def run_cmd(args, timeout=15):
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def is_hard_crash(rc, timed_out):
    if timed_out:
        return True
    # SIGSEGV (-11), SIGABRT (-6), SIGBUS (-7), SIGFPE (-8), SIGILL (-4), or Windows NT STATUS_* (> 0x80000000)
    if rc < 0:
        return True
    if rc >= 0x80000000:
        return True
    return False


def main():
    ap = argparse.ArgumentParser(description="SpadeScript EOF & truncated boundary stress tester")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--fuzz", type=int, default=400)
    ap.add_argument("--seed", type=int, default=20261203)
    args = ap.parse_args()

    bin_path = args.bin
    if not os.path.exists(bin_path):
        print(f"Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    deterministic_cases = [
        ("eof_01_empty_file", ""),
        ("eof_02_only_spaces_tabs", "   \t  \r\n  \t "),
        ("eof_03_only_semicolons", ";;;;;;"),
        ("eof_04_line_comment_no_newline", "// comment right up to EOF"),
        ("eof_05_block_comment_unclosed", "/* unclosed block comment to EOF"),
        ("eof_06_block_comment_star_eof", "/* comment ending with star *"),
        ("eof_07_double_quote_unclosed", 'write["hello world'),
        ("eof_08_single_quote_unclosed", "write['hello world"),
        ("eof_09_escaped_quote_before_eof", 'write["escaped quote \\"'),
        ("eof_10_fstring_unclosed", 'write[f"unclosed {1 + 2}'),
        ("eof_11_fstring_unclosed_brace", 'write[f"brace {1 + 2'),
        ("eof_12_fstring_empty_brace_eof", 'write[f"{'),
        ("eof_13_bracket_unclosed_write", "write[123"),
        ("eof_14_paren_unclosed_expr", "write[(1 + 2"),
        ("eof_15_brace_unclosed_block", "if[True] then { write[1];"),
        ("eof_16_brace_unclosed_fn", "define f[x] { return[x + 1];"),
        ("eof_17_trailing_operator_plus", "write[1 +"),
        ("eof_18_trailing_unary_minus", "write[-"),
        ("eof_19_trailing_not", "write[!"),
        ("eof_20_trailing_dot_member", "write[obj."),
        ("eof_21_trailing_colon_visibility", "public"),
        ("eof_22_trailing_import_path", 'import "'),
        ("eof_23_trailing_attempt_no_handle", "attempt { write[1]; }"),
        ("eof_24_nul_byte_and_eof", "write[\"a\x00b\""),
    ]

    valid_seeds = [
        'write["ok"];\n',
        'let x = 10;\nlet y = 20;\nwrite[x + y];\n',
        'define add[a, b] { return[a + b]; };\nwrite[add[3, 4]];\n',
        'if[True] then { write["branch"]; } else { write["other"]; };\n',
        'let items = [1, 2, 3];\nwrite[items[0]];\n',
    ]

    failures = []

    print(f"[Phase 1] Running {len(deterministic_cases)} EOF boundary cases...")
    with tempfile.TemporaryDirectory(prefix="ss_eof_") as tmpdir:
        for idx, (name, src) in enumerate(deterministic_cases, 1):
            ss_path = os.path.join(tmpdir, f"{name}.ss")
            with open(ss_path, "wb") as f:
                f.write(src.encode("utf-8", errors="surrogateescape"))

            rc, out, err, timed_out = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(rc, timed_out):
                failures.append((name, f"CRASH/TIMEOUT on run: rc={rc} timed_out={timed_out} stderr={err.strip()}"))
                print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                continue

            # If source compiles to .ssbc, running/loading .ssbc must also not hard-crash
            bc_path = os.path.join(tmpdir, f"{name}.ssbc")
            crc, _, _, c_to = run_cmd([bin_path, "compile", ss_path, "-o", bc_path])
            if not c_to and crc == 0 and os.path.exists(bc_path):
                brc, _, berr, b_to = run_cmd([bin_path, "run", bc_path])
                if is_hard_crash(brc, b_to):
                    failures.append((name, f"CRASH/TIMEOUT on .ssbc: rc={brc} stderr={berr.strip()}"))
                    print(f"  [{idx:02d}/{len(deterministic_cases):02d}] FAIL  {name}")
                    continue

            print(f"  [{idx:02d}/{len(deterministic_cases):02d}] PASS  {name} (rc={rc})")

        print(f"\n[Phase 2] Running {args.fuzz} prefix-truncation & EOF mutation iterations (seed={args.seed})...")
        rng = random.Random(args.seed)
        t0 = time.time()
        for i in range(1, args.fuzz + 1):
            base = rng.choice(valid_seeds)
            mode = i % 4
            if mode == 0:
                # Every prefix length including 0 and full string
                cut = rng.randint(0, len(base))
                sample = base[:cut]
            elif mode == 1:
                # Truncate + append random syntax tokens/delimiters without closing
                cut = rng.randint(1, len(base))
                tail = "".join(rng.choice(['"', "'", "{", "[", "(", "+", "-", "!", "/*", "//", ";", " "]) for _ in range(rng.randint(1, 6)))
                sample = base[:cut] + tail
            elif mode == 2:
                # Byte-level slice of random bytes ending abruptly
                raw = bytes(rng.randint(0, 255) for _ in range(rng.randint(0, 128)))
                ss_path = os.path.join(tmpdir, f"fuzz_{i}.ss")
                with open(ss_path, "wb") as f:
                    f.write(raw)
                rc, _, err, timed_out = run_cmd([bin_path, "run", ss_path])
                if is_hard_crash(rc, timed_out):
                    failures.append((f"fuzz_{i}_raw", f"rc={rc} timed_out={timed_out} stderr={err.strip()}"))
                    break
                continue
            else:
                # Duplicate statement and cut mid-line
                sample = (base * rng.randint(1, 4))[: rng.randint(0, len(base) * 3)]

            ss_path = os.path.join(tmpdir, f"fuzz_{i}.ss")
            with open(ss_path, "w", encoding="utf-8") as f:
                f.write(sample)

            rc, out, err, timed_out = run_cmd([bin_path, "run", ss_path])
            if is_hard_crash(rc, timed_out):
                failures.append((f"fuzz_{i}", f"rc={rc} timed_out={timed_out} src={sample!r} stderr={err.strip()}"))
                break

            if i % 100 == 0 or i == args.fuzz:
                print(f"  [eof-fuzz {i}/{args.fuzz}] {len(failures)} crashes ({time.time() - t0:.1f}s elapsed)")

    if failures:
        print("\nFAILURES DETECTED:")
        for fname, detail in failures:
            print(f"  - {fname}: {detail}")
        sys.exit(1)

    print(f"\nALL EOF BOUNDARY & TRUNCATION TESTS PASSED! ({len(deterministic_cases)} cases + {args.fuzz} fuzz iterations)")


if __name__ == "__main__":
    main()
