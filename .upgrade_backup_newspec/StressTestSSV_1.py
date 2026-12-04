#!/usr/bin/env python3
"""
StressTestSSV_1.py — Exhaustive SpadeScript Language & Toolchain Stress Tester.
Runs comprehensive feature, edge-case, negative, bytecode-parity, scale, and
randomized fuzz tests, halting immediately on the first detected error.

Usage:
  python3 StressTestSSV_1.py                # Full suite + 500 fuzz iterations
  python3 StressTestSSV_1.py --fuzz 5000    # Full suite + 5000 fuzz iterations
  python3 StressTestSSV_1.py --infinite     # Full suite + infinite fuzz until error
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
REPRO_FILE = ROOT / "stress_failure_repro.ss"
TIMEOUT_SECS = 5.0


class StressFailure(Exception):
    def __init__(self, name: str, reason: str, source: str, extra_files: dict[str, str] | None = None):
        super().__init__(reason)
        self.name = name
        self.reason = reason
        self.source = source
        self.extra_files = extra_files or {}


def find_binary() -> Path:
    candidates = [
        ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript"),
        ROOT / "target" / "debug" / ("spadescript.exe" if os.name == "nt" else "spadescript"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if Path(cargo).exists() or shutil.which(cargo):
        print("[setup] Binary not found; building release binary...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, check=True)
        if candidates[0].is_file():
            return candidates[0]
    raise RuntimeError("Could not locate or build spadescript binary.")


def run_cli(bin_path: Path, args: list[str], stdin_data: str = "", cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(bin_path), *args],
        input=stdin_data,
        text=True,
        capture_output=True,
        timeout=TIMEOUT_SECS,
        cwd=cwd or ROOT,
    )


def check_no_rust_panic(proc: subprocess.CompletedProcess[str], name: str, source: str) -> None:
    combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
    if "panicked at" in combined or "SIGSEGV" in combined or proc.returncode < 0:
        raise StressFailure(
            name,
            f"Rust panic/crash detected (rc={proc.returncode})\n--- STDERR ---\n{proc.stderr}\n--- STDOUT ---\n{proc.stdout}",
            source,
        )


def assert_program(
    bin_path: Path,
    name: str,
    source: str,
    expected_lines: list[str] | None = None,
    stdin_data: str = "",
    expect_error: bool = False,
    extra_files: dict[str, str] | None = None,
    check_bytecode_parity: bool = True,
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rel, content in (extra_files or {}).items():
            fp = tdir / rel
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(content, encoding="utf-8")

        ss_path = tdir / "case.ss"
        ssbc_path = tdir / "case.ssbc"
        ss_path.write_text(source, encoding="utf-8")

        try:
            proc_run = run_cli(bin_path, ["run", str(ss_path)], stdin_data=stdin_data, cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressFailure(name, f"Timed out after {TIMEOUT_SECS}s during 'run case.ss'", source, extra_files)

        check_no_rust_panic(proc_run, name, source)

        if expect_error:
            if proc_run.returncode == 0:
                raise StressFailure(
                    name,
                    f"Expected non-zero error, but exited 0.\nSTDOUT:\n{proc_run.stdout}",
                    source,
                    extra_files,
                )
            return

        if proc_run.returncode != 0:
            raise StressFailure(
                name,
                f"Expected exit 0, got {proc_run.returncode}\nSTDERR:\n{proc_run.stderr}\nSTDOUT:\n{proc_run.stdout}",
                source,
                extra_files,
            )

        actual_lines = proc_run.stdout.splitlines()
        if expected_lines is not None and actual_lines != expected_lines:
            raise StressFailure(
                name,
                f"Output mismatch.\nExpected: {expected_lines!r}\nActual  : {actual_lines!r}\nSTDERR  : {proc_run.stderr}",
                source,
                extra_files,
            )

        if check_bytecode_parity:
            # Verify tokens, compile, disasm, and run .ssbc produce identical output
            for subcmd in (["tokens", str(ss_path)], ["compile", str(ss_path), "-o", str(ssbc_path)], ["disasm", str(ssbc_path)]):
                try:
                    p = run_cli(bin_path, subcmd, cwd=tdir)
                except subprocess.TimeoutExpired:
                    raise StressFailure(name, f"Timed out during {subcmd}", source, extra_files)
                check_no_rust_panic(p, name, source)
                if p.returncode != 0:
                    raise StressFailure(name, f"Subcommand {subcmd} failed (rc={p.returncode}):\n{p.stderr}", source, extra_files)

            try:
                proc_bc = run_cli(bin_path, ["run", str(ssbc_path)], stdin_data=stdin_data, cwd=tdir)
            except subprocess.TimeoutExpired:
                raise StressFailure(name, "Timed out during 'run case.ssbc'", source, extra_files)
            check_no_rust_panic(proc_bc, name, source)
            if proc_bc.returncode != 0:
                raise StressFailure(name, f".ssbc run failed (rc={proc_bc.returncode}):\n{proc_bc.stderr}", source, extra_files)
            if proc_bc.stdout != proc_run.stdout:
                raise StressFailure(
                    name,
                    f".ss vs .ssbc output mismatch!\n.ss  : {proc_run.stdout!r}\n.ssbc: {proc_bc.stdout!r}",
                    source,
                    extra_files,
                )


def deterministic_cases() -> list[dict]:
    return [
        {
            "name": "01_comments_whitespace_and_eof",
            "source": """
                // leading comment
                /* single line block comment */
                /*
                   multi-line
                   block comment * / still inside
                */
                write/*inline*/["ok"];
                // trailing comment without newline""",
            "expected": ["ok"],
        },
        {
            "name": "02_strings_escapes_utf8_raw_and_fstrings",
            "source": r"""
                var name = ["Spade"];
                var a = [10];
                var b = [20];
                write[""];
                write["line1\nline2\ttab\\slash\"quote"];
                write["utf8: ♠️🔥π"];
                write[r"903890fu90gf''' "" dhuidhd"];
                write[r""];
                write[f"100% fun f(name) sum=f(a + b)"];
                define helper[x] { return[x * 2]; };
                write[f"nested=f(helper[7])"];
            """,
            "expected": [
                "",
                "line1",
                "line2\ttab\\slash\"quote",
                "utf8: ♠️🔥π",
                '903890fu90gf\'\'\' "" dhuidhd',
                "",
                "100% fun Spade sum=30",
                "nested=14",
            ],
        },
        {
            "name": "03_math_precedence_unary_and_comparisons",
            "source": """
                write[1 + 2 * 3 - 4 / 2];
                write[(1 + 2) * (10 % 4)];
                write[-5 + 12];
                write[--7];
                write[1.5 + 2];
                write[2 + 1.5];
                write[1 = 1];
                write[1 == 1];
                write[1 != 2];
                write[3 < 5 and 5 <= 5];
                write[6 > 5 and 6 >= 6];
                write[not False];
                write[!True];
                write[True or False];
                write[False and True];
            """,
            "expected": [
                "5", "6", "7", "7", "3.5", "3.5",
                "True", "True", "True", "True", "True", "True", "False", "True", "False",
            ],
        },
        {
            "name": "04_types_defaults_lock_and_cast",
            "source": """
                var s[str];
                var s2[string] = ["hi"];
                var i[int] = [int];
                var f[float] = [float];
                var b[bool] = [bool];
                var l[list] = [];
                var l2[list] = [["x", "y"]];
                var d[dic] = [dic];
                var r[raw] = [raw];
                var n[null] = [null];
                write[s];
                write[s2];
                write[i];
                write[f];
                write[b];
                write[len[l]];
                write[l2[1]];
                write[d];
                write[r];
                write[n];
                write[cast[42, str]];
                write[cast["42", int] + 8];
                write[cast["3.25", float]];
                write[cast[1, bool]];
                write[cast[0, bool]];
                write[cast["abc", list]];
                write[cast["abc", raw]];
                lock var k = [99];
                var m = [1];
                lock m;
                write[k + m];
            """,
            "expected": [
                "", "hi", "0", "0", "False", "0", "y", "{}", "raw(0 bytes)", "null",
                "42", "50", "3.25", "True", "False", '["a", "b", "c"]', "raw(3 bytes)", "100",
            ],
        },
        {
            "name": "05_if_elif_else_and_nested_loops_break",
            "source": """
                if[0 = 1] then { write["a"]; }
                else if[2 = 3] then { write["b"]; }
                else if { write["c"]; }
                else { write["d"]; };

                var total = [0];
                loop[4] {
                    var inner = [0];
                    while[inner < 5] then {
                        inner = inner + 1;
                        if[inner = 3] then {
                            break[];
                        };
                        total = total + 1;
                    };
                };
                write[total];

                loop[0] { write["never"]; };
                var c = [0];
                loop[5] {
                    c = c + 1;
                    if[c = 2] then {
                        if[True] then { break[]; };
                    };
                };
                write[c];
            """,
            "expected": ["c", "8", "2"],
        },
        {
            "name": "06_sets_functions_recursion_and_early_return",
            "source": """
                set["dispatch"] {
                    case[1] { write["one"]; };
                    case["two"] { write["two_out"]; };
                };
                write[dispatch[1]];
                write[dispatch["two"]];
                write[dispatch[999]];

                define no_brackets { return["nb"]; };
                write[no_brackets[]];

                define calc[a, b | bonus: c] {
                    if[a < 0] then { return[0] | [int]; };
                    return[a + b + c] | [int];
                };
                write[calc[-1, 5 | bonus: 9]];
                write[calc[3, 4 | bonus: 5]];
                write[calc[3, 4, 5]];

                define fib[n] {
                    if[n <= 1] then { return[n]; };
                    return[fib[n - 1] + fib[n - 2]];
                };
                write[fib[10]];
            """,
            "expected": ["one", "1", "two_out", "two", "null", "nb", "0", "12", "12", "55"],
        },
        {
            "name": "07_classes_multiple_instances_and_methods",
            "source": """
                class Box[x, y, self] {
                    define _loadout_ {
                        self.x = x
                        self.y = y
                    };
                    define sum[self] {
                        return[self.x + self.y]
                    };
                    define bump[self, dx] {
                        self.x = self.x + dx
                        return[self.sum[]]
                    };
                };
                var b1 = [Box[10, 20]];
                var b2 = [Box[100, 200]];
                write[b1.bump[5]];
                write[b1.sum[]];
                write[b2.sum[]];
            """,
            "expected": ["35", "35", "300"],
        },
        {
            "name": "08_visibility_labels_aliases_and_closures",
            "source": """
                public var pub_v = ["pub"];
                if[True] then (label: "blk") {
                    private var secret = ["hidden"];
                    write[secret];
                };
                write[blk.secret];
                write[blk.write];

                var orig[str] = ["v1"](label: "alias");
                write[alias];
                alias = "v2";
                write[orig];

                define mk[a, b](label: "lblfn") {
                    private var tag[str] = ["oreo"];
                    return[f"f(tag):f(a):f(b)"];
                };
                write[lblfn.tag];
                write[lblfn["x", "y"]];
                write[pub_v];
            """,
            "expected": ["hidden", "hidden", "hidden", "v1", "v2", "oreo", "oreo:x:y", "pub"],
        },
        {
            "name": "09_lists_dics_stdlib_and_input",
            "source": """
                get "ss.math";
                get "ss.str";

                var lst[list] = [10, 20];
                lst.add[30];
                lst.append[40];
                write[lst.len[]];
                write[lst.pop[]];
                write[lst.remove[1]];
                lst[0] = 99;
                write[lst];
                lst.clear[];
                write[len[lst]];

                var d[dic] = [{"a": 1, "b": "hi"}];
                d["c"] = 3;
                d.a = 7;
                write[d.has["b"]];
                write[d.keys[]];
                write[d["a"]];

                write[abs[-12]];
                write[floor[3.9]];
                write[ceil[3.1]];
                write[upper[trim["  hello  "]]];
                write[split["a,b,c", ","]];
                write[str.lower["ABC"]];
                write[input["prompt: "]];
            """,
            "stdin": "user_typed_line\n",
            "expected": [
                "4", "40", "20", "[99, 30]", "0",
                "True", '["a", "b", "c"]', "7",
                "12", "3", "4", "HELLO", '["a", "b", "c"]', "abc", "prompt: user_typed_line",
            ],
        },
        {
            "name": "10_attempt_handle_unwinding_and_nested",
            "source": """
                define boom[] {
                    return[10 / 0];
                };
                attempt {
                    attempt {
                        write["ok_inner"];
                    } handle[e1] {
                        write["should_not_run"];
                    };
                    boom[];
                } handle[err] {
                    write["caught_outer"];
                };

                // Ensure try stack stays clean after nested attempt returns normally
                define early_ret_in_try[] {
                    attempt {
                        return[77];
                    } handle[e] {
                        return[-1];
                    };
                };
                write[early_ret_in_try[]];
                var x = [10 / 0];
            """,
            # Note: last line intentionally causes unhandled division-by-zero AFTER early_ret_in_try!
            # If early_ret_in_try leaked a TryFrame, this would wrongly succeed or crash!
            "expect_error": True,
        },
        {
            "name": "11_file_io_raw_append_and_local_module_import",
            "source": """
                get "helper_mod";
                write[mod_global];
                write[mod_fn[21]];

                file[m:"w" | p:"out.txt"];
                file[m:"w" | p:"out.txt" | w:"alpha"];
                file[m:"a" | p:"out.txt" | w:"_beta"];
                write[file[mode;"read" | path:"out.txt" | raw:False]];
                var raw_bytes = [file[m:"r" | p:"out.txt" | raw:True]];
                write[len[raw_bytes]];
            """,
            "extra_files": {
                "helper_mod.ss": """
                    global var mod_global = ["from_mod"];
                    global define mod_fn[x] { return[x * 2]; };
                """
            },
            "expected": ["from_mod", "42", "alpha_beta", "10"],
        },
        {
            "name": "12_events_timers_random_line_jump_and_program_init",
            "source": """
                write["top"];
                line[line[1], col[1] | stopAt[loop: 2]];
                event ev { write["ev_ran"]; };
                run_event[ev];
                start_timer<"t1">[];
                var elapsed = [<timer | "t1">];
                write[elapsed >= 0.0];
                timer<"t1">[clear];
                write[<random[5, 5]>];
                write[<key | "a", is_held>];
                write[<Mouse | y>];
                program initalize[] {
                    write["init_ran"];
                };
            """,
            "expected": ["top", "top", "top", "ev_ran", "True", "5", "False", "0", "init_ran"],
        },
        {
            "name": "13_scale_deep_expr_and_many_iterations",
            "source": (
                "var acc = [0];\n"
                "loop[5000] { acc = acc + 1; };\n"
                "write[acc];\n"
                "write[" + "+".join(["1"] * 120) + "];\n"
            ),
            "expected": ["5000", "120"],
        },
        # Negative / error-handling tests (must return non-zero cleanly, NEVER panic)
        {"name": "neg_01_lock_reassign", "source": "lock var x = [1]; x = 2;", "expect_error": True},
        {"name": "neg_02_type_mismatch_decl", "source": 'var x[int] = ["not_int"];', "expect_error": True},
        {"name": "neg_03_type_mismatch_assign", "source": 'var x[int] = [5]; x = "oops";', "expect_error": True},
        {"name": "neg_04_div_by_zero", "source": "write[1 / 0];", "expect_error": True},
        {"name": "neg_05_mod_by_zero", "source": "write[1 % 0];", "expect_error": True},
        {"name": "neg_06_break_outside_loop", "source": "break[];", "expect_error": True},
        {"name": "neg_07_unterminated_comment", "source": "/* oops", "expect_error": True},
        {"name": "neg_08_unterminated_string", "source": 'write["oops];', "expect_error": True},
        {"name": "neg_09_unterminated_fstring", "source": 'write[f"hi f(x"];', "expect_error": True},
        {"name": "neg_10_list_oob", "source": "var l[list] = [1, 2]; write[l[9]];", "expect_error": True},
        {"name": "neg_11_dic_missing_key", "source": 'var d[dic] = [{"a": 1}]; write[d["z"]];', "expect_error": True},
        {"name": "neg_12_random_inverted_bounds", "source": "write[<random[10, 1]>];", "expect_error": True},
    ]


def gen_random_valid_program(rng: random.Random) -> tuple[str, list[str]]:
    """Generates a random valid SpadeScript program and computes expected stdout in Python."""
    lines = []
    expected = []
    vars_int: dict[str, int] = {}

    for idx in range(rng.randint(3, 8)):
        vname = f"v{idx}"
        val = rng.randint(-50, 50)
        vars_int[vname] = val
        if rng.random() < 0.5:
            lines.append(f"var {vname}[int] = [{val}];")
        else:
            lines.append(f"var {vname} = [{val}];")

    vnames = list(vars_int.keys())
    for _ in range(rng.randint(4, 10)):
        op_choice = rng.choice(["arith", "if", "loop", "fn", "list", "dic", "attempt"])
        if op_choice == "arith":
            a, b = rng.choice(vnames), rng.choice(vnames)
            op = rng.choice(["+", "-", "*"])
            rhs_val = (vars_int[a] + vars_int[b]) if op == "+" else (vars_int[a] - vars_int[b]) if op == "-" else (vars_int[a] * vars_int[b])
            target = rng.choice(vnames)
            vars_int[target] = rhs_val
            lines.append(f"{target} = {a} {op} {b};")
            lines.append(f"write[{target}];")
            expected.append(str(rhs_val))
        elif op_choice == "if":
            a, b = rng.choice(vnames), rng.choice(vnames)
            cond = vars_int[a] > vars_int[b]
            tval, fval = rng.randint(1, 99), rng.randint(100, 199)
            lines.append(f"if[{a} > {b}] then {{ write[{tval}]; }} else {{ write[{fval}]; }};")
            expected.append(str(tval if cond else fval))
        elif op_choice == "loop":
            n = rng.randint(0, 4)
            v = rng.choice(vnames)
            step = rng.randint(1, 5)
            vars_int[v] += n * step
            lines.append(f"loop[{n}] {{ {v} = {v} + {step}; }};")
            lines.append(f"write[{v}];")
            expected.append(str(vars_int[v]))
        elif op_choice == "fn":
            c1, c2 = rng.randint(-10, 10), rng.randint(-10, 10)
            fn_name = f"fn_{rng.randint(100, 99999)}"
            lines.append(f"define {fn_name}[x, y] {{ return[x * 2 + y]; }};")
            lines.append(f"write[{fn_name}[{c1}, {c2}]];")
            expected.append(str(c1 * 2 + c2))
        elif op_choice == "list":
            lname = f"lst_{rng.randint(100, 99999)}"
            a, b = rng.randint(1, 20), rng.randint(21, 40)
            lines.append(f'var {lname}[list] = [{a}]; {lname}.add[{b}]; write[{lname}[1]];')
            expected.append(str(b))
        elif op_choice == "dic":
            dname = f"dic_{rng.randint(100, 99999)}"
            val = rng.randint(1, 999)
            lines.append(f'var {dname}[dic] = [{{"k": {val}}}]; write[{dname}["k"]];')
            expected.append(str(val))
        elif op_choice == "attempt":
            lines.append('attempt { var z = [1 / 0]; } handle[err] { write["handled"]; };')
            expected.append("handled")

    return "\n".join(lines) + "\n", expected


def gen_random_malformed(rng: random.Random) -> str:
    """Generates adversarial/malformed syntax to ensure lexer/parser/compiler never panic."""
    atoms = [
        "var", "lock", "if", "then", "else", "while", "loop", "set", "case", "break",
        "define", "return", "program", "get", "class", "private", "public", "global",
        "attempt", "handle", "event", "run_event", "cast", "file", "line", "col", "stopAt",
        "write", "[", "]", "{", "}", "(", ")", "<", ">", "|", ":", ";", ",", ".", "=", "==",
        "!=", "+", "-", "*", "/", "%", '"', 'f"', 'r"', "//", "/*", "*/", "f(", "123", "0.5",
        "null", "True", "False", "label", "self", "error", "\n", " ", "\x00", "♠",
    ]
    return "".join(rng.choice(atoms) for _ in range(rng.randint(1, 60)))


def report_failure(err: StressFailure) -> int:
    REPRO_FILE.write_text(err.source, encoding="utf-8")
    print("\n" + "=" * 72, file=sys.stderr)
    print(f"ERROR FOUND in test: {err.name}", file=sys.stderr)
    print("=" * 72, file=sys.stderr)
    print(err.reason, file=sys.stderr)
    print(f"\nSaved failing source to: {REPRO_FILE}", file=sys.stderr)
    if err.extra_files:
        print(f"Extra files: {list(err.extra_files.keys())}", file=sys.stderr)
    print("-" * 72, file=sys.stderr)
    print(err.source.strip(), file=sys.stderr)
    print("=" * 72, file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="Exhaustive SpadeScript Stress Tester")
    ap.add_argument("--fuzz", type=int, default=500, help="Number of randomized fuzz iterations (default: 500)")
    ap.add_argument("--infinite", action="store_true", help="Fuzz indefinitely until an error is found")
    ap.add_argument("--seed", type=int, default=20261202, help="PRNG seed for reproducibility")
    args = ap.parse_args()

    bin_path = find_binary()
    print(f"Using binary: {bin_path}")
    cases = deterministic_cases()
    print(f"[Phase 1] Running {len(cases)} deterministic edge-case & negative tests...")

    t0 = time.time()
    try:
        for i, tc in enumerate(cases, 1):
            assert_program(
                bin_path=bin_path,
                name=tc["name"],
                source=tc["source"],
                expected_lines=tc.get("expected"),
                stdin_data=tc.get("stdin", ""),
                expect_error=tc.get("expect_error", False),
                extra_files=tc.get("extra_files"),
            )
            print(f"  [{i:02d}/{len(cases)}] PASS  {tc['name']}")

        rng = random.Random(args.seed)
        limit = None if args.infinite else args.fuzz
        mode_desc = "infinite (Ctrl+C to stop)" if limit is None else f"{limit} iterations"
        print(f"\n[Phase 2] Running randomized differential + crash fuzzing ({mode_desc}, seed={args.seed})...")

        it = 0
        while limit is None or it < limit:
            it += 1
            if it % 2 == 1:
                src, exp = gen_random_valid_program(rng)
                assert_program(
                    bin_path=bin_path,
                    name=f"fuzz_valid_{it}",
                    source=src,
                    expected_lines=exp,
                )
            else:
                bad_src = gen_random_malformed(rng)
                with tempfile.TemporaryDirectory() as tmp:
                    p = Path(tmp) / "fuzz_bad.ss"
                    p.write_text(bad_src, encoding="utf-8")
                    try:
                        proc = run_cli(bin_path, ["run", str(p)], cwd=Path(tmp))
                    except subprocess.TimeoutExpired:
                        raise StressFailure(f"fuzz_malformed_{it}", "Timed out on malformed input", bad_src)
                    check_no_rust_panic(proc, f"fuzz_malformed_{it}", bad_src)

            if it % 50 == 0:
                print(f"  [fuzz {it}] 0 errors so far ({time.time() - t0:.1f}s elapsed)")

    except StressFailure as err:
        return report_failure(err)
    except KeyboardInterrupt:
        print(f"\nStopped by user after {time.time() - t0:.1f}s with 0 errors found.")
        return 0

    print(f"\nALL TESTS PASSED! ({len(cases)} deterministic + {args.fuzz} fuzz iterations in {time.time() - t0:.1f}s, 0 errors found)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
