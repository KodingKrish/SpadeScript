#!/usr/bin/env python3
"""
StressTestSSV_2.py — SpadeScript Hardening, Binary .ssbc Fuzzing & Deep Semantics Stress Tester.

Targets areas NOT covered by StressTestSSV_1.py:
  1. Multi-hop cross-module imports (functions + classes + sets + events collision test)
  2. Class composition, method chaining, and nested f-string / scope shadowing
  3. Binary .ssbc truncation at EVERY byte offset (0..N)
  4. Binary .ssbc random bit-flip / header / opcode / index corruption fuzzing
  5. Cyclic `get` imports, unbounded recursion, self-referential list/dic cycles, deep AST nesting

Usage:
  python3 StressTestSSV_2.py                  # Stop on first error (default)
  python3 StressTestSSV_2.py --report-all     # Run all categories and summarize every failure
  python3 StressTestSSV_2.py --mutations 500  # Increase .ssbc corruption fuzz iterations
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
TIMEOUT_SECS = 5.0


class StressV2Failure(Exception):
    def __init__(self, name: str, reason: str, artifact_name: str = "", artifact_bytes: bytes = b""):
        super().__init__(reason)
        self.name = name
        self.reason = reason
        self.artifact_name = artifact_name
        self.artifact_bytes = artifact_bytes


def find_binary() -> Path:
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
        timeout=TIMEOUT_SECS,
        cwd=cwd,
    )


def assert_no_crash(proc: subprocess.CompletedProcess[str], name: str, artifact_name: str = "", artifact_bytes: bytes = b"") -> None:
    stderr = proc.stderr or ""
    stdout = proc.stdout or ""
    combined = stderr + "\n" + stdout
    if (
        proc.returncode < 0
        or proc.returncode in (101, 134, 139)
        or "panicked at" in combined
        or "memory allocation" in combined
        or "stack overflow" in combined
    ):
        raise StressV2Failure(
            name,
            f"CRASH/PANIC detected (rc={proc.returncode})\n--- STDERR ---\n{stderr.strip()}\n--- STDOUT ---\n{stdout.strip()}",
            artifact_name,
            artifact_bytes,
        )


def test_multihop_imports_and_collision(bin_path: Path) -> None:
    files = {
        "leaf.ss": """
            global var leaf_tag = ["LEAF"];
            global define leaf_fn[x] { return[x + 100]; };
            global class LeafBox[v, self] {
                define _loadout_ { self.v = v };
                define get_v[self] { return[self.v] };
            };
        """,
        "mid.ss": """
            get "leaf";
            global define mid_fn[x] {
                var b = [LeafBox[leaf_fn[x]]];
                return[b.get_v[]];
            };
        """,
        "main.ss": """
            define local_fn[x] { return[x * 3]; };
            class LocalBox[a, self] {
                define _loadout_ { self.a = a };
                define val[self] { return[self.a] };
            };
            set["local_set"] { case[1] { write["S1"]; }; };
            event local_ev { write["EV"]; };

            get "mid";
            write[leaf_tag];
            write[local_fn[4]];
            write[mid_fn[7]];
            var lb = [LocalBox[55]];
            write[lb.val[]];
            local_set[1];
            run_event[local_ev];
        """,
    }
    expected = ["LEAF", "12", "107", "55", "S1", "EV"]
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rel, content in files.items():
            (tdir / rel).write_text(content, encoding="utf-8")
        try:
            p_run = run_cli(bin_path, ["run", str(tdir / "main.ss")], cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressV2Failure("01_multihop_imports", "Timed out running main.ss")
        assert_no_crash(p_run, "01_multihop_imports", "repro_v2.ss", files["main.ss"].encode())
        if p_run.returncode != 0 or p_run.stdout.splitlines() != expected:
            raise StressV2Failure(
                "01_multihop_imports",
                f"Mismatch: rc={p_run.returncode}, expected={expected}, actual={p_run.stdout.splitlines()}, err={p_run.stderr}",
                "repro_v2.ss",
                files["main.ss"].encode(),
            )
        p_cmp = run_cli(bin_path, ["compile", str(tdir / "main.ss"), "-o", str(tdir / "main.ssbc")], cwd=tdir)
        assert_no_crash(p_cmp, "01_multihop_imports_compile")
        p_bc = run_cli(bin_path, ["run", str(tdir / "main.ssbc")], cwd=tdir)
        assert_no_crash(p_bc, "01_multihop_imports_bc")
        if p_bc.stdout != p_run.stdout:
            raise StressV2Failure("01_multihop_imports_bc", f".ss vs .ssbc mismatch: {p_run.stdout!r} vs {p_bc.stdout!r}")


def test_class_composition_and_nested_fstrings(bin_path: Path) -> None:
    src = r'''
        class Counter[start, self] {
            define _loadout_ { self.n = start };
            define inc[self, d] {
                self.n = self.n + d
                return[self.n]
            };
        };
        class Holder[c, self] {
            define _loadout_ { self.inner = c };
            define get_inner[self] { return[self.inner] };
        };

        var h = [Holder[Counter[10]]];
        write[h.get_inner[].inc[5]];
        write[h.get_inner[].inc[2]];

        public var x = ["outer_pub"];
        if[True] then (label: "shadow") {
            private var x = ["inner_priv"];
            write[x];
        };
        write[x];
        write[shadow.x];

        var z = [9];
        write[f"A=f(f"B=f(z + 1)")"];
    '''
    expected = ["15", "17", "inner_priv", "outer_pub", "inner_priv", "A=B=10"]
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        ss = tdir / "comp.ss"
        ss.write_text(src, encoding="utf-8")
        p = run_cli(bin_path, ["run", str(ss)], cwd=tdir)
        assert_no_crash(p, "02_class_composition_and_fstrings", "repro_v2.ss", src.encode())
        if p.returncode != 0 or p.stdout.splitlines() != expected:
            raise StressV2Failure(
                "02_class_composition_and_fstrings",
                f"rc={p.returncode}, expected={expected}, actual={p.stdout.splitlines()}, err={p.stderr}",
                "repro_v2.ss",
                src.encode(),
            )


def build_seed_ssbc(bin_path: Path, tdir: Path) -> bytes:
    src = """
        define add2[a, b] { return[a + b]; };
        class P[x, self] { define _loadout_ { self.x = x }; define g[self] { return[self.x] }; };
        set["s"] { case[1] { write["c1"]; }; };
        event ev { write["ev"]; };
        var p = [P[add2[3, 4]]];
        write[p.g[]];
        s[1];
        run_event[ev];
    """
    ss = tdir / "seed.ss"
    ssbc = tdir / "seed.ssbc"
    ss.write_text(src, encoding="utf-8")
    subprocess.run([str(bin_path), "compile", str(ss), "-o", str(ssbc)], cwd=tdir, check=True, capture_output=True)
    return ssbc.read_bytes()


def test_ssbc_truncation_every_offset(bin_path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        valid_bytes = build_seed_ssbc(bin_path, tdir)
        bad_file = tdir / "trunc.ssbc"
        for cut in range(len(valid_bytes)):
            chunk = valid_bytes[:cut]
            bad_file.write_bytes(chunk)
            for cmd in ("disasm", "run"):
                try:
                    p = run_cli(bin_path, [cmd, str(bad_file)], cwd=tdir)
                except subprocess.TimeoutExpired:
                    raise StressV2Failure(f"03_ssbc_trunc_{cmd}_{cut}", f"Timed out at cut={cut}", "repro_trunc.ssbc", chunk)
                assert_no_crash(p, f"03_ssbc_trunc_{cmd}_{cut}", "repro_trunc.ssbc", chunk)
                if p.returncode == 0:
                    raise StressV2Failure(f"03_ssbc_trunc_{cmd}_{cut}", f"Truncated .ssbc ({cut}/{len(valid_bytes)}) unexpectedly exited 0!", "repro_trunc.ssbc", chunk)


def test_ssbc_corruption_fuzz(bin_path: Path, mutations: int, seed: int) -> None:
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        valid_bytes = build_seed_ssbc(bin_path, tdir)
        mut_file = tdir / "mut.ssbc"

        # First test explicit adversarial out-of-bounds / huge-length mutations, then random bit flips
        for i in range(mutations):
            buf = bytearray(valid_bytes)
            if i == 0 and len(buf) > 15:
                # Corrupt constant count to huge u64 (tests OOM resilience)
                buf[5:13] = b"\xff\xff\xff\xff\xff\xff\xff\x7f"
            else:
                for _ in range(rng.randint(1, 4)):
                    idx = rng.randrange(len(buf))
                    buf[idx] ^= 1 << rng.randrange(8)
            mut_bytes = bytes(buf)
            mut_file.write_bytes(mut_bytes)
            for cmd in ("disasm", "run"):
                try:
                    p = run_cli(bin_path, [cmd, str(mut_file)], cwd=tdir)
                except subprocess.TimeoutExpired:
                    raise StressV2Failure(f"04_ssbc_mut_{i}_{cmd}", f"Timed out on mutated .ssbc #{i}", "repro_mut.ssbc", mut_bytes)
                assert_no_crash(p, f"04_ssbc_mut_{i}_{cmd}", "repro_mut.ssbc", mut_bytes)


def test_cyclic_imports(bin_path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "a.ss").write_text('get "b";\nwrite["a"];\n', encoding="utf-8")
        (tdir / "b.ss").write_text('get "a";\nwrite["b"];\n', encoding="utf-8")
        try:
            p = run_cli(bin_path, ["run", str(tdir / "a.ss")], cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressV2Failure("05_cyclic_imports", "Timed out on cyclic `get` imports", "repro_cycle_a.ss", b'get "b";\n')
        assert_no_crash(p, "05_cyclic_imports", "repro_cycle_a.ss", b'get "b";\n')
        if p.returncode == 0:
            raise StressV2Failure("05_cyclic_imports", "Cyclic `get` imports unexpectedly succeeded!", "repro_cycle_a.ss", b'get "b";\n')


def test_unbounded_recursion(bin_path: Path) -> None:
    src = "define inf[n] { return[inf[n + 1]]; };\nwrite[inf[0]];\n"
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        ss = tdir / "rec.ss"
        ss.write_text(src, encoding="utf-8")
        try:
            p = run_cli(bin_path, ["run", str(ss)], cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressV2Failure("06_unbounded_recursion", "Timed out on infinite recursion", "repro_rec.ss", src.encode())
        assert_no_crash(p, "06_unbounded_recursion", "repro_rec.ss", src.encode())
        if p.returncode == 0:
            raise StressV2Failure("06_unbounded_recursion", "Infinite recursion unexpectedly returned 0", "repro_rec.ss", src.encode())


def test_cyclic_list_and_eq(bin_path: Path) -> None:
    src = """
        var a[list] = [];
        a.add[a];
        write[a];
        var b[list] = [];
        b.add[b];
        write[a = b];
    """
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        ss = tdir / "cycle_list.ss"
        ss.write_text(src, encoding="utf-8")
        try:
            p = run_cli(bin_path, ["run", str(ss)], cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressV2Failure("07_cyclic_list_and_eq", "Timed out on self-referential list", "repro_cycle_list.ss", src.encode())
        assert_no_crash(p, "07_cyclic_list_and_eq", "repro_cycle_list.ss", src.encode())


def test_deep_ast_nesting(bin_path: Path) -> None:
    depth = 1500
    src = "write[" + ("(" * depth) + "42" + (")" * depth) + "];\n"
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        ss = tdir / "deep_ast.ss"
        ss.write_text(src, encoding="utf-8")
        try:
            p = run_cli(bin_path, ["run", str(ss)], cwd=tdir)
        except subprocess.TimeoutExpired:
            raise StressV2Failure("08_deep_ast_nesting", f"Timed out at paren depth={depth}", "repro_deep_ast.ss", src.encode())
        assert_no_crash(p, "08_deep_ast_nesting", "repro_deep_ast.ss", src.encode())


def save_repro(err: StressV2Failure) -> None:
    if err.artifact_name and err.artifact_bytes:
        out = ROOT / err.artifact_name
        out.write_bytes(err.artifact_bytes)
        print(f"  Saved reproducer -> {out}", file=sys.stderr)


def main() -> int:
    ap = argparse.ArgumentParser(description="SpadeScript Hardening & .ssbc Stress Tester (v2)")
    ap.add_argument("--mutations", type=int, default=200, help="Number of .ssbc corruption iterations (default: 200)")
    ap.add_argument("--seed", type=int, default=20261202, help="PRNG seed")
    ap.add_argument("--report-all", action="store_true", help="Continue across all checks and report every failure")
    args = ap.parse_args()

    bin_path = find_binary()
    print(f"Using binary: {bin_path}")

    checks = [
        ("01_multihop_imports_and_collision", lambda: test_multihop_imports_and_collision(bin_path)),
        ("02_class_composition_and_nested_fstrings", lambda: test_class_composition_and_nested_fstrings(bin_path)),
        ("03_ssbc_truncation_every_offset", lambda: test_ssbc_truncation_every_offset(bin_path)),
        ("04_ssbc_corruption_fuzz", lambda: test_ssbc_corruption_fuzz(bin_path, args.mutations, args.seed)),
        ("05_cyclic_imports", lambda: test_cyclic_imports(bin_path)),
        ("06_unbounded_recursion", lambda: test_unbounded_recursion(bin_path)),
        ("07_cyclic_list_and_eq", lambda: test_cyclic_list_and_eq(bin_path)),
        ("08_deep_ast_nesting", lambda: test_deep_ast_nesting(bin_path)),
    ]

    t0 = time.time()
    failures: list[StressV2Failure] = []
    for name, fn in checks:
        try:
            fn()
            print(f"  PASS  {name}")
        except StressV2Failure as err:
            failures.append(err)
            print(f"  FAIL  {err.name}\n        {err.reason}", file=sys.stderr)
            save_repro(err)
            if not args.report_all:
                return 1

    if failures:
        print(f"\nCompleted with {len(failures)} failure(s) in {time.time() - t0:.1f}s.", file=sys.stderr)
        return 1

    print(f"\nALL HARDENING & .ssbc STRESS CHECKS PASSED! ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
