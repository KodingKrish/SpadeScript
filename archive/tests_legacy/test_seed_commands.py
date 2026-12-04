#!/usr/bin/env python3
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

CASES = {
    "write_and_types": '''
write["hello"];
var s[str] = ["gopa"];
var i[int] = [50];
var f[float] = [0.5];
var b[bool] = [true];
var l[list] = ["gogo", "yee", "egg"];
var d[dic] = {"pool": ":3", "meow": "cat", "number": 10};
var n[null] = [null];
write[s];
write[i];
''',
    "lock_and_cast": '''
var x = ["123"];
lock x;
var y = [cast[x, int]];
write[y + 7];
''',
    "if_while_loop_break": '''
var out = [0];
if[1 == 1] then {
    out = [out + 1];
} else {
    out = [out + 100];
};
var c = [0];
while[c < 3] then {
    c = [c + 1];
    out = [out + 10];
};
loop[2] {
    out = [out + 1];
};
write[out];
''',
    "set_case": '''
set["jara"] {
    case[1] {
        write["one"];
    };
    case[2] {
        write[":D"];
    };
};
jara[2];
''',
    "define_and_return": '''
define add3[a, b, c] {
    return[a + b + c] | [int];
};
write[add3[2, 3, 4]];
''',
    "fstring_and_raw": '''
var name = ["Krish"];
write[f"hi f(name)"];
write[r"raw\\nval"];
''',
    "program_init": '''
program initalize[] {
    write["init_ran"];
};
''',
    "class_basic": '''
class Box[v, self] {
    define _loadout_ {
        self.v = v;
    };
    define show[self] {
        write[self.v];
    };
};
var b = [Box[42]];
b.show[];
''',
    "attempt_handle": '''
attempt {
    var z = [1 / 0];
    write[z];
} handle[err] {
    write[f"caught: f(err)"];
};
''',
    "list_dic_methods": '''
var arr[list] = ["a", "b"];
arr.add["c"];
arr.append["d"];
write[arr.len[]];
var mp[dic] = {"k": "v"};
write[mp["k"]];
''',
    "helper_ops": '''
var txt = ["meow kitty cat"];
write[<find "kitty" in txt>];
write[<separate txt 5 to 10>];
write[<type of txt>];
''',
    "var_insert_overwrite": '''
var msg = ["manuscript"];
msg.var.overwrite["manuscript" | "cats"];
write[msg];
''',
    "write_color": '''
write["colored"].color["red"];
''',
    "subfunctions": '''
define kitty[a | subfunction: []] {
    write["base"];
}
subfunction["pandi"] {
    write["sub_pandi"];
};
kitty["x"];
''',
    "nodefig_basic": '''
NodeFig CustomNode input[a, b] output[c] {
    [MathNode | mode: "addition" | input1:a, input2:b | output = label[] | (label: "MathNode1")];
    [CustomNode[9, 8] | output: c = [MathNode1.output]];
};
write["nodefig_ok"];
''',
}


def run_cmd(args, timeout=20):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def main():
    ap = argparse.ArgumentParser(description="Run SpadeScript.txt seed cases")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--keep-dir", default="", help="Optional directory to keep generated .ss/.ssbc/native/log files")
    args = ap.parse_args()

    bin_path = Path(args.bin)
    if not bin_path.is_file():
        print(f"[err] Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    if args.keep_dir:
        tmp = Path(args.keep_dir)
        tmp.mkdir(parents=True, exist_ok=True)
        ctx = None
    else:
        ctx = tempfile.TemporaryDirectory(prefix="ss_seed__")
        tmp = Path(ctx.name)

    try:
        passed = []
        failed = []

        for name, src in CASES.items():
            ss_path = tmp / f"{name}.ss"
            bc_path = tmp / f"{name}.ssbc"
            nat_path = tmp / f"{name}_native"
            ss_path.write_text(src.lstrip(), encoding="utf-8")

            vm_rc, vm_out, vm_err, vm_to = run_cmd([str(bin_path), "run", str(ss_path), "--vm"])
            c_rc, _, c_err, c_to = run_cmd([str(bin_path), "compile", str(ss_path), "-o", str(bc_path)])

            bc_ok = False
            bc_rc, bc_out, bc_err, bc_to = 1, "", "", False
            if c_rc == 0 and bc_path.is_file():
                bc_rc, bc_out, bc_err, bc_to = run_cmd([str(bin_path), "run", str(bc_path)])
                bc_ok = (bc_rc == 0 and not bc_to)

            b_rc, _, b_err, b_to = run_cmd([str(bin_path), "build", str(ss_path), "-o", str(nat_path)])
            nat_status = "skip"
            if b_rc == 0 and nat_path.is_file():
                n_rc, n_out, n_err, n_to = run_cmd([str(nat_path)])
                nat_status = "timeout" if n_to else (f"rc={n_rc}" if n_rc != 0 else f"ok({n_out.strip()!r})")
            else:
                nat_status = "timeout" if b_to else f"build_rc={b_rc}"

            vm_ok = (vm_rc == 0 and not vm_to)
            parity_ok = (vm_ok and bc_ok and (vm_rc, vm_out) == (bc_rc, bc_out))

            summary = f"{name:22s} | vm={vm_rc} bc={bc_rc} parity={parity_ok} nat={nat_status}"
            if vm_ok and bc_ok and parity_ok:
                passed.append(summary)
                print(f"[PASS] {summary} | out={vm_out.strip()!r}")
            else:
                failed.append((name, summary, vm_out, vm_err, bc_err, b_err))
                print(f"[FAIL] {summary}")
                if vm_err.strip():
                    print(f"       vm_err: {vm_err.strip().splitlines()[0]}")
                if c_err.strip():
                    print(f"       bc_err: {c_err.strip().splitlines()[0]}")
                if b_err.strip():
                    print(f"       nat_err: {b_err.strip().splitlines()[0]}")

        print(f"\nSummary: {len(passed)} passed, {len(failed)} failed out of {len(CASES)} cases.")
    finally:
        if ctx is not None:
            ctx.cleanup()


if __name__ == "__main__":
    main()
