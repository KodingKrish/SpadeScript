#!/usr/bin/env python3
"""
test_hoisting.py — End-to-end verification suite for SpadeScript order-independent
function, class, set, event, and nested declaration hoisting.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src").is_dir():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BIN = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
VM_ENV = {**os.environ, "SPADE_VM": "1"}


def run_checked(cmd: list[str], env: dict[str, str], expected: list[str], label: str) -> None:
    res = subprocess.run(cmd, env=env, text=True, capture_output=True, timeout=10)
    if res.returncode != 0:
        raise AssertionError(f"[{label}] exited {res.returncode}\nSTDERR:\n{res.stderr}\nSTDOUT:\n{res.stdout}")
    got = res.stdout.splitlines()
    if got != expected:
        raise AssertionError(f"[{label}] output mismatch\nExpected: {expected!r}\nGot     : {got!r}")
    print(f"  [PASS] {label}")


def main() -> int:
    if not BIN.is_file():
        print(f"Release binary not found at {BIN}; run `cargo build --release` first.", file=sys.stderr)
        return 1

    print(f"Testing binary: {BIN}\n")

    # 1. Top-level function + mutual recursion before definition (VM, .ssbc, and Native AOT)
    src_core = """
mango[];
write[add_via_helper[20, 22]];
write[is_even[10]];
write[is_odd[9]];

define mango[] {
    write["hello world"];
};

define add_via_helper[a, b] {
    return[mul_one[a + b]];
};

define mul_one[x] {
    return[x * 1];
};

define is_even[n] {
    if[n = 0] then { return[True]; };
    return[is_odd[n - 1]];
};

define is_odd[n] {
    if[n = 0] then { return[False]; };
    return[is_even[n - 1]];
};
"""
    exp_core = ["hello world", "42", "True", "True"]

    # 2. Class, Set, Event, Label, and Nested Function hoisting (VM + .ssbc)
    src_blocks = """
var b = [HoistedBox[21]];
write[b.dbl[]];
hoisted_set[2];
run_event[hoisted_ev];
write[lbl_fn.secret];
write[lbl_fn[5]];

if[True] then {
    if_inner[];
    define if_inner[] { write["if_inner_ok"]; };
};

class HoistedBox[v, self] {
    define _loadout_ { self.v = v };
    define dbl[self] { return[self.v * 2] };
};

set["hoisted_set"] {
    case[2] { write["set_ok"]; };
};

event hoisted_ev {
    write["ev_ok"];
};

define make_msg[x](label: "lbl_fn") {
    private var secret[str] = ["oreo"];
    return[f"f(secret):f(x)"];
};

program initalize[] {
    nested_bottom[];
    define nested_bottom[] {
        write["nested_ok"];
    };
};
"""
    exp_blocks = ["42", "set_ok", "ev_ok", "oreo", "oreo:5", "if_inner_ok", "nested_ok"]

    # 3. line[...] jump target accuracy with hoisted functions below
    src_jump = """write["top"];
line[line[1], col[1] | stopAt[loop: 2]];
bottom[];

define bottom[] {
    write["bottom_ok"];
};
"""
    exp_jump = ["top", "top", "top", "bottom_ok"]

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)

        print("[Test 1] Top-level & mutual-recursion hoisting:")
        f1 = t / "core.ss"
        b1 = t / "core.ssbc"
        e1 = t / ("core_aot.exe" if os.name == "nt" else "core_aot")
        f1.write_text(src_core, encoding="utf-8")
        run_checked([str(BIN), "run", str(f1)], VM_ENV, exp_core, "VM (.ss)")
        subprocess.run([str(BIN), "compile", str(f1), "-o", str(b1)], env=VM_ENV, check=True, capture_output=True)
        run_checked([str(BIN), "run", str(b1)], VM_ENV, exp_core, "Bytecode (.ssbc)")

        build_probe = subprocess.run([str(BIN), "build", str(f1), "-o", str(e1)], text=True, capture_output=True)
        if build_probe.returncode == 0 and e1.is_file():
            run_checked([str(e1)], os.environ.copy(), exp_core, "Native AOT (build)")
        else:
            print("  [SKIP] Native AOT `build` not enabled or C linker unavailable")

        print("\n[Test 2] Class, Set, Event, Label & Nested Block hoisting:")
        f2 = t / "blocks.ss"
        b2 = t / "blocks.ssbc"
        f2.write_text(src_blocks, encoding="utf-8")
        run_checked([str(BIN), "run", str(f2)], VM_ENV, exp_blocks, "VM (.ss)")
        subprocess.run([str(BIN), "compile", str(f2), "-o", str(b2)], env=VM_ENV, check=True, capture_output=True)
        run_checked([str(BIN), "run", str(b2)], VM_ENV, exp_blocks, "Bytecode (.ssbc)")

        print("\n[Test 3] line[...] source-map jump with hoisted functions below:")
        f3 = t / "jump.ss"
        b3 = t / "jump.ssbc"
        f3.write_text(src_jump, encoding="utf-8")
        run_checked([str(BIN), "run", str(f3)], VM_ENV, exp_jump, "VM (.ss)")
        subprocess.run([str(BIN), "compile", str(f3), "-o", str(b3)], env=VM_ENV, check=True, capture_output=True)
        run_checked([str(BIN), "run", str(b3)], VM_ENV, exp_jump, "Bytecode (.ssbc)")

    print("\nALL HOISTING TESTS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
