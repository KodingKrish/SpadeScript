#!/usr/bin/env python3
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

EXTRA_CASES = {
    "warn_error_pause": '''
warn["heads up"];
pause[];
attempt {
    error["boom"];
} handle[e] {
    write[f"err: f(e)"];
};
''',
    "timer_and_random": '''
timer.set[name: "t1" | set: 5s];
write[<timer | "t1">];
timer.clear[name: "t1"];
write[<random from 1 to 10 | seed: 42>];
''',
    "api_and_server": '''
api godot as "GD";
api 127.0.0.1:3000 as "SRV";
api.current.passkey["dev_key"];
write["api_parsed"];
''',
    "terminal_cmds": '''
var sz = [terminal.get.WindowSize[]];
var out = [terminal.command["echo hi" | return_output: true]];
write["term_parsed"];
''',
    "bracket_and_declare": '''
bracket make custom[] {
    custom[a, b] {
        write[a];
    }
}
declare[custom[1, 2] | name: "aliased_call"];
aliased_call[];
''',
    "list_dic_extended": '''
var smth = ["item1", "item2", "item3"];
write[smth.list[1]];
var potato = {"fruit": "mango", "veg": "beans"};
write[potato.dic["fruit"]];
''',
    "labels_and_visibility": '''
if[true] then (label: "blk") {
    private var secret[str] = ["purr"];
    write[secret];
};
public var pubv[str] = ["open"];
write[pubv];
''',
}


def run_cmd(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, True


def main():
    ap = argparse.ArgumentParser(description="Probe server, API, terminal, and extra SpadeScript.txt features")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    args = ap.parse_args()

    bin_path = Path(args.bin)
    if not bin_path.is_file():
        print(f"[err] Binary not found: {bin_path}", file=sys.stderr)
        sys.exit(2)

    with tempfile.TemporaryDirectory(prefix="ss_extras__") as tmpdir:
        tmp = Path(tmpdir)
        for name, src in EXTRA_CASES.items():
            ss_path = tmp / f"{name}.ss"
            ss_path.write_text(src.lstrip(), encoding="utf-8")

            chk_rc, _, chk_err, _ = run_cmd([str(bin_path), "check", str(ss_path)])
            vm_rc, vm_out, vm_err, vm_to = run_cmd([str(bin_path), "run", str(ss_path), "--vm"])

            status = "TIMEOUT" if vm_to else ("OK" if vm_rc == 0 else f"VM_FAIL(rc={vm_rc})")
            print(f"[{name:22s}] check={chk_rc} vm={status} | out={vm_out.strip()!r}")
            err_line = (vm_err or chk_err).strip().splitlines()
            if vm_rc != 0 or vm_to or err_line:
                if err_line:
                    print(f"    err: {err_line[0]}")


if __name__ == "__main__":
    main()
