#!/usr/bin/env python3
"""
StressTestWeirdSyntax_3.py — Mega "WTF Valid Code" & Weird-Formatting Stress Tester.

Tests weird, valid, bizarrely formatted, and complex syntax constructs that major
languages (C/Python/JS/Rust) accept, plus differential weird-formatting fuzzing.
"""

import argparse
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPRO = ROOT / "repro_weird_v3.ss"
TIMEOUT = 5.0
VM_ENV = {**os.environ, "SPADE_VM": "1"}


class WeirdFailure(Exception):
    def __init__(self, name: str, reason: str, src: str):
        super().__init__(reason)
        self.name = name
        self.reason = reason
        self.src = src


def find_bin() -> Path:
    for rel in ("target/release/spadescript", "target/release/spadescript.exe", "target/debug/spadescript"):
        p = ROOT / rel
        if p.is_file():
            return p
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, check=True)
    return ROOT / ("target/release/spadescript.exe" if os.name == "nt" else "target/release/spadescript")


def run_cli(bin_path: Path, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(bin_path), *args],
        text=True,
        capture_output=True,
        timeout=TIMEOUT,
        cwd=cwd,
        env=VM_ENV,
    )


def assert_no_crash(proc: subprocess.CompletedProcess[str], name: str, src: str) -> None:
    comb = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if proc.returncode < 0 or proc.returncode in (101, 134, 139) or "panicked at" in comb or "stack overflow" in comb:
        raise WeirdFailure(name, f"CRASH/PANIC (rc={proc.returncode})\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}", src)


def run_valid_case(bin_path: Path, name: str, src: str, expected: list[str]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        ss = tdir / "weird.ss"
        ssbc = tdir / "weird.ssbc"
        ss.write_text(src, encoding="utf-8")

        try:
            p_run = run_cli(bin_path, ["run", str(ss)], tdir)
        except subprocess.TimeoutExpired:
            raise WeirdFailure(name, "Timed out in 'run'", src)
        assert_no_crash(p_run, name, src)
        if p_run.returncode != 0:
            raise WeirdFailure(name, f"Expected exit 0, got {p_run.returncode}\nSTDERR:\n{p_run.stderr}", src)
        got = p_run.stdout.splitlines()
        if got != expected:
            raise WeirdFailure(name, f"Output mismatch.\nExpected: {expected!r}\nActual  : {got!r}", src)

        p_cmp = run_cli(bin_path, ["compile", str(ss), "-o", str(ssbc)], tdir)
        assert_no_crash(p_cmp, name + "_compile", src)
        if p_cmp.returncode != 0:
            raise WeirdFailure(name + "_compile", f"Compile failed: {p_cmp.stderr}", src)
        p_bc = run_cli(bin_path, ["run", str(ssbc)], tdir)
        assert_no_crash(p_bc, name + "_ssbc", src)
        if p_bc.returncode != 0 or p_bc.stdout != p_run.stdout:
            raise WeirdFailure(name + "_ssbc", f".ssbc mismatch: {p_bc.stdout!r} vs {p_run.stdout!r}", src)


def weird_valid_cases() -> list[tuple[str, str, list[str]]]:
    return [
        (
            "w01_zero_spaces_and_extra_semicolons",
            ";;;;;;var a=[1];;;var b=[2];;if[a<b]then{write[a+b];;;}else{write[0];};;;;",
            ["3"],
        ),
        (
            "w02_chaotic_newlines_tabs_and_inline_comments",
            "\t  write/*wtf*/\n\t [\n /*a*/ 10 /*b*/ + /*c*/ 20 /*d*/ \n ]\t\n ; /* /* fake nested */ /* // fake line */",
            ["30"],
        ),
        (
            "w03_empty_blocks_and_dead_statements",
            ";;; 1 + 2; \"ignored\"; True; null;\n"
            "if[True] then {} else {};\n"
            "if[False] then {;;;} else { write[\"ok\"]; };\n"
            "while[False] then { write[\"never\"]; };\n"
            "loop[0] { write[\"never2\"]; };\n"
            "loop[5] { ;;; };\n"
            "define noop[] {};\n"
            "write[noop[]];",
            ["ok", "null"],
        ),
        (
            "w04_stacked_unary_parens_and_chained_bools",
            "write[-----5]; write[----5]; write[-0 = 0];\n"
            "write[!!!!True]; write[not not not False];\n"
            "write[((((((1 + 2))) * ((3 + 4)))))];\n"
            "write[1 < 2 == True];\n"
            "write[1 == 1.0];\n"
            "write[0.0 = 0];\n"
            "write[-(1 + -(2 + -3))];",
            ["-5", "5", "True", "True", "True", "21", "True", "True", "True", "-2"],
        ),
        (
            "w05_higher_order_functions_and_fns_in_lists_dics",
            "define inc[x] { return[x + 1]; };\n"
            "define dec[x] { return[x - 1]; };\n"
            "define apply[fn, v] { return[fn[v]]; };\n"
            "write[apply[inc, 41]];\n"
            "var fns[list] = [inc, dec];\n"
            "write[fns[0][10]];\n"
            "write[fns[1][10]];\n"
            'var d[dic] = [{"up": inc, "down": dec}];\n'
            'write[d["up"][99]];\n'
            'write[d.down[99]];',
            ["42", "11", "9", "100", "98"],
        ),
        (
            "w06_fluent_method_chaining_and_immediate_return_indexing",
            "class Chain[v, self] {\n"
            "  define _loadout_ { self.v = v }\n"
            "  define add[self, d] { self.v = self.v + d return[self] }\n"
            "  define mul[self, k] { self.v = self.v * k return[self] }\n"
            "};\n"
            "write[Chain[10].add[5].mul[2].add[-3].v];\n"
            "define mk_list[] { return[[100, 200, 300]]; };\n"
            'define mk_dic[] { return[{"x": {"y": "deep"}}]; };\n'
            "write[mk_list[][1]];\n"
            'write[mk_dic[]["x"]["y"]];',
            ["27", "200", "deep"],
        ),
        (
            "w07_nested_lists_dics_and_single_forced_list",
            "var s1[list] = [42];\n"
            "var s2[list] = [[1, 2]];\n"
            "var m = [[[10, 20], [30, 40]]];\n"
            "write[len[s1]]; write[s1[0]];\n"
            "write[s2[0]]; write[s2[1]];\n"
            "write[m[0][1]]; write[m[1][0]];\n"
            'var d[dic] = [{"": 111, "a\\nb": [1, {"k": "ok"}]}];\n'
            'write[d[""]]; write[d["a\\nb"][1]["k"]];',
            ["1", "42", "1", "2", "20", "30", "111", "ok"],
        ),
        (
            "w08_self_assign_shadowing_and_sibling_blocks",
            "var x = [10];\n"
            "x = x;\n"
            "write[x];\n"
            "if[True] then { var x = [20]; write[x]; };\n"
            "if[True] then { var x = [30]; write[x]; };\n"
            "write[x];\n"
            "define sh[x] {\n"
            "  if[True] then { var x = [999]; write[x]; };\n"
            "  write[x];\n"
            "};\n"
            "sh[7];\n"
            "write[x];",
            ["10", "20", "30", "10", "999", "7", "10"],
        ),
        (
            "w09_weird_fstrings_raw_strings_and_unicode",
            'var x = [7];\n'
            'write[f""];\n'
            'write[f"f [not] f{no} just f"];\n'
            'write[f"calc=f((x + 3) * 2)"];\n'
            'write[f"q=f("hi")"];\n'
            'write[f"nest=f(f"in=f(x * x)")"];\n'
            'write[r"\\\\n\\\\t\'\'\' "" !@#$%"];\n'
            'write["こんにちは ♠️🔥"];',
            ["", "f [not] f{no} just f", "calc=20", "q=hi", "nest=in=49", '\\\\n\\\\t\'\'\' "" !@#$%', "こんにちは ♠️🔥"],
        ),
        (
            "w10_weird_arg_counts_named_out_of_order_and_ignored_return",
            "define f[a, b | k1: c, k2: d] {\n"
            "  write[f\"f(a),f(b),f(c),f(d)\"];\n"
            "  return[a];\n"
            "};\n"
            "f[1];\n"
            "f[1, 2, 3, 4, 5, 6];\n"
            "f[10 | k2: 20, k1: 30];\n"
            "f[7, 8 | k2: 9];",
            ["1,null,null,null", "1,2,3,4", "10,null,30,20", "7,8,null,9"],
        ),
        (
            "w11_mutual_recursion_and_early_return_everywhere",
            "define is_even[n] { if[n = 0] then { return[True]; }; return[is_odd[n - 1]]; };\n"
            "define is_odd[n] { if[n = 0] then { return[False]; }; return[is_even[n - 1]]; };\n"
            "write[is_even[12]]; write[is_odd[11]];\n"
            "define early_loop[] {\n"
            "  var i = [0];\n"
            "  while[i < 100] then {\n"
            "    i = i + 1;\n"
            "    if[i = 4] then { return[i * 10]; };\n"
            "  };\n"
            "  return[-1];\n"
            "};\n"
            "write[early_loop[]];",
            ["True", "True", "40"],
        ),
        (
            "w12_cramped_class_nested_if_set_exprs_and_break",
            'class Tiny[a,b,self]{define _loadout_{self.a=a self.b=b};define go[self]{return[self.a*self.b]};};\n'
            'write[Tiny[6,7].go[]];\n'
            'if[0=1]{write[1];}else if[0=2]{write[2];}else if[1=1]{write[3];}else{write[4];};\n'
            'set["weird"]{case[1+1]{write["two"];};case["a"+"b"]{write["ab"];};};\n'
            'weird[2]; weird["ab"];\n'
            'var c = [0];\n'
            'loop[10] { while[True] then { c = c + 1; break; }; if[c = 3] then { break[]; }; };\n'
            'write[c];',
            ["42", "3", "two", "ab", "3"],
        ),
        (
            "w13_string_concat_and_numeric_coercions",
            'write["num=" + 42];\n'
            'write[42 + "=num"];\n'
            'write[True + "!"];\n'
            'write[cast[3.99, int]];\n'
            'write[cast[" -17 ", int] + 7];\n'
            'write[cast[" 2.5 ", float] * 2];\n'
            'write[cast[0, bool]];\n'
            'write[cast["hi", bool]];',
            ["num=42", "42=num", "True!", "3", "-10", "5", "False", "True"],
        ),
        (
            "w14_list_dic_mutation_during_iteration_and_aliases",
            'var a[list] = [1, 2];\n'
            'var b = [a];\n'
            'b.add[3];\n'
            'write[a];\n'
            'var k = ["v1"](label: "ak");\n'
            'ak = "v2";\n'
            'write[k];\n'
            'var s = [""];\n'
            'loop[4] { s = s + "x"; };\n'
            'write[s];',
            ["[1, 2, 3]", "v2", "xxxx"],
        ),
        (
            "w15_one_liner_20_statements",
            "var a=[1];var b=[2];var c=[a+b];var d=[c*2];var e=[d-1];write[a];write[b];write[c];write[d];write[e];var i=[0];while[i<3]then{i=i+1;write[i];};",
            ["1", "2", "3", "6", "5", "1", "2", "3"],
        ),
    ]


def weird_format_transform(src: str, rng: random.Random) -> str:
    """Randomly injects weird spacing, tabs, newlines, extra ;;;, and /*c*/ around delimiters outside strings/comments."""
    out = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        # Preserve comments verbatim
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            if j == -1:
                out.append(src[i:])
                break
            out.append(src[i:j + 1])
            i = j + 1
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            if j == -1:
                out.append(src[i:])
                break
            out.append(src[i:j + 2])
            i = j + 2
            continue
        # Preserve f"...", r"...", "..." verbatim
        if (ch in ("f", "r") and i + 1 < n and src[i + 1] == '"') or ch == '"':
            if ch == "f":
                out.append("f")
                i += 1
                # scan fstring
                out.append('"')
                i += 1
                depth = 0
                while i < n:
                    c = src[i]
                    out.append(c)
                    if depth == 0:
                        if c == "\\":
                            i += 1
                            if i < n: out.append(src[i])
                        elif c == '"':
                            i += 1
                            break
                        elif c == "f" and i + 1 < n and src[i + 1] == "(":
                            i += 1
                            out.append("(")
                            depth = 1
                    else:
                        if c == "(": depth += 1
                        elif c == ")": depth -= 1
                        elif c == '"':
                            i += 1
                            while i < n:
                                ic = src[i]
                                out.append(ic)
                                i += 1
                                if ic == "\\" and i < n:
                                    out.append(src[i]); i += 1
                                elif ic == '"':
                                    break
                            continue
                    i += 1
                continue
            elif ch == "r":
                out.append('r"')
                i += 2
                while i < n:
                    c = src[i]
                    out.append(c)
                    i += 1
                    if c == '"':
                        if i < n and src[i] == '"' and (i + 1 < n and src[i + 1] not in "],;|)+}\n\r"):
                            out.append('"'); i += 1; continue
                        break
                continue
            else:
                out.append('"')
                i += 1
                while i < n:
                    c = src[i]
                    out.append(c)
                    i += 1
                    if c == "\\" and i < n:
                        out.append(src[i]); i += 1
                    elif c == '"':
                        break
                continue

        pad = lambda: rng.choice([" ", "\t", "\n", " /*w*/ ", "\n  \t /*x*/ \n"])
        if ch in "[]{}" and rng.random() < 0.45:
            out.append(pad() + ch + pad())
        elif ch == ";" and rng.random() < 0.5:
            out.append(pad() + (";" * rng.randint(1, 3)) + pad())
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def chaos_mutate(rng: random.Random, seeds: list[str]) -> str:
    base = rng.choice(seeds)
    mode = rng.randrange(4)
    if mode == 0:
        a, b = rng.choice([("[", "("), ("]", ")"), ("{", "("), ("}", ")"), (";", ":"), ('"', "'")])
        idxs = [i for i, c in enumerate(base) if c == a]
        if idxs:
            i = rng.choice(idxs)
            return base[:i] + b + base[i + 1:]
    elif mode == 1:
        return base[:rng.randint(0, max(1, len(base)))]
    elif mode == 2:
        junk = rng.choice(["/*", "*/", "f(", 'r"', "||", "===", "[[", "]]", "\x00", "🔥", "999999999999999999999999"])
        p = rng.randint(0, len(base))
        return base[:p] + junk + base[p:]
    soup = ["var", "if", "then", "else", "while", "loop", "define", "return", "class", "set", "case", "write",
            "[", "]", "{", "}", "(", ")", "<", ">", "|", ":", ";", ",", ".", "=", "!=", "+", "-", "*", '"', 'f"', 'r"', "0", "True", "☃", "\n", "\t"]
    return "".join(rng.choice(soup) for _ in range(rng.randint(1, 70)))


def fail_and_save(err: WeirdFailure) -> int:
    REPRO.write_text(err.src, encoding="utf-8")
    print("\n" + "=" * 72, file=sys.stderr)
    print(f"FAILURE FOUND: {err.name}", file=sys.stderr)
    print("=" * 72, file=sys.stderr)
    print(err.reason, file=sys.stderr)
    print(f"\nSaved reproducer -> {REPRO}", file=sys.stderr)
    print("-" * 72, file=sys.stderr)
    print(err.src, file=sys.stderr)
    print("=" * 72, file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Weird & WTF Valid Syntax Mega Stress Tester")
    ap.add_argument("--fmt-fuzz", type=int, default=500, help="Differential weird-formatting iterations (default: 500)")
    ap.add_argument("--chaos-fuzz", type=int, default=1000, help="Chaos crash-safety iterations (default: 1000)")
    ap.add_argument("--infinite", action="store_true", help="Fuzz forever until an error is found")
    ap.add_argument("--seed", type=int, default=20261203, help="PRNG seed")
    args = ap.parse_args()

    bin_path = find_bin()
    print(f"Using binary: {bin_path}")
    t0 = time.time()

    cases = weird_valid_cases()
    rng = random.Random(args.seed)

    try:
        print(f"[Phase 1] Running {len(cases)} 'WTF valid syntax' tests (.ss + .ssbc parity)...")
        for i, (name, src, exp) in enumerate(cases, 1):
            run_valid_case(bin_path, name, src, exp)
            print(f"  [{i:02d}/{len(cases)}] PASS  {name}")

        fmt_limit = None if args.infinite else args.fmt_fuzz
        print(f"\n[Phase 2] Running differential weird-formatting fuzzer ({'infinite' if fmt_limit is None else fmt_limit} iterations)...")
        it = 0
        while fmt_limit is None or it < fmt_limit:
            it += 1
            cname, base_src, exp = rng.choice(cases)
            weird_src = weird_format_transform(base_src, rng)
            run_valid_case(bin_path, f"fmt_{it}_{cname}", weird_src, exp)
            if it % 100 == 0:
                print(f"  [weird-fmt {it}] 0 mismatches ({time.time() - t0:.1f}s)")

        if not args.infinite:
            print(f"\n[Phase 3] Running chaos crash-safety fuzzer ({args.chaos_fuzz} iterations)...")
            seeds = [s for _, s, _ in cases]
            with tempfile.TemporaryDirectory() as tmp:
                tdir = Path(tmp)
                ss = tdir / "chaos.ss"
                ssbc = tdir / "chaos.ssbc"
                for c_it in range(1, args.chaos_fuzz + 1):
                    bad_src = chaos_mutate(rng, seeds)
                    ss.write_text(bad_src, encoding="utf-8")
                    try:
                        assert_no_crash(run_cli(bin_path, ["tokens", str(ss)], tdir), f"chaos_{c_it}_tok", bad_src)
                        assert_no_crash(run_cli(bin_path, ["compile", str(ss), "-o", str(ssbc)], tdir), f"chaos_{c_it}_cmp", bad_src)
                        assert_no_crash(run_cli(bin_path, ["run", str(ss)], tdir), f"chaos_{c_it}_run", bad_src)
                    except subprocess.TimeoutExpired:
                        raise WeirdFailure(f"chaos_{c_it}_timeout", "Timed out on chaos input", bad_src)
                    if c_it % 250 == 0:
                        print(f"  [chaos {c_it}] 0 crashes/panics ({time.time() - t0:.1f}s)")

    except WeirdFailure as err:
        return fail_and_save(err)
    except KeyboardInterrupt:
        print(f"\nInterrupted after {time.time() - t0:.1f}s with 0 errors found.")
        return 0

    print(f"\nALL WEIRD SYNTAX & FORMATTING STRESS TESTS PASSED! ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
