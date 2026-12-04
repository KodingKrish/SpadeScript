#!/usr/bin/env python3
import argparse
import os
import subprocess
import sys
import tempfile


def run_cmd(args, timeout=120):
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
    ap = argparse.ArgumentParser(description="StressTester_905_giant_dogshit_905")
    ap.add_argument("--bin", default="/home/root1/SpadeScript/target/release/spadescript")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    if not os.path.exists(args.bin):
        print(f"Binary not found: {args.bin}", file=sys.stderr)
        sys.exit(2)

    src = ';;; /* GIANT DOGSHIT TEST #905 - MAXIMUM BLOAT */ ;;\n_giant_id_905 = 905; _trash_acc_905 = 0;\nfn __w0(x) { _u = 1; if true { return x + 0 } else { return -1 } }\nfn __w1(x) { _dead_1 = 13; if false { return 999999 }; return __w0[x] + 2 - 2 + 0 }\nfn __w2(x) { _dead_2 = 26; if false { return 999999 }; return __w1[x] - 3 - 3 + 0 }\nfn __w3(x) { _dead_3 = 39; if false { return 999999 }; return __w2[x] + 4 - 4 + 0 }\nfn __w4(x) { _dead_4 = 52; if false { return 999999 }; return __w3[x] - 5 - 5 + 0 }\nfn __w5(x) { _dead_5 = 65; if false { return 999999 }; return __w4[x] + 1 - 1 + 0 }\nfn __w6(x) { _dead_6 = 78; if false { return 999999 }; return __w5[x] - 2 - 2 + 0 }\nfn __w7(x) { _dead_7 = 91; if false { return 999999 }; return __w6[x] + 3 - 3 + 0 }\nfn __w8(x) { _dead_8 = 104; if false { return 999999 }; return __w7[x] - 4 - 4 + 0 }\nfn __w9(x) { _dead_9 = 117; if false { return 999999 }; return __w8[x] + 5 - 5 + 0 }\nfn __w10(x) { _dead_10 = 130; if false { return 999999 }; return __w9[x] - 1 - 1 + 0 }\nfn __w11(x) { _dead_11 = 143; if false { return 999999 }; return __w10[x] + 2 - 2 + 0 }\nfn __w12(x) { _dead_12 = 156; if false { return 999999 }; return __w11[x] - 3 - 3 + 0 }\nfn __w13(x) { _dead_13 = 169; if false { return 999999 }; return __w12[x] + 4 - 4 + 0 }\nfn __w14(x) { _dead_14 = 182; if false { return 999999 }; return __w13[x] - 5 - 5 + 0 }\nfn __w15(x) { _dead_15 = 195; if false { return 999999 }; return __w14[x] + 1 - 1 + 0 }\nfn __w16(x) { _dead_16 = 208; if false { return 999999 }; return __w15[x] - 2 - 2 + 0 }\nfn __w17(x) { _dead_17 = 221; if false { return 999999 }; return __w16[x] + 3 - 3 + 0 }\nfn __w18(x) { _dead_18 = 234; if false { return 999999 }; return __w17[x] - 4 - 4 + 0 }\nfn __w19(x) { _dead_19 = 247; if false { return 999999 }; return __w18[x] + 5 - 5 + 0 }\nfn __w20(x) { _dead_20 = 260; if false { return 999999 }; return __w19[x] - 1 - 1 + 0 }\nfn __w21(x) { _dead_21 = 273; if false { return 999999 }; return __w20[x] + 2 - 2 + 0 }\nfn __w22(x) { _dead_22 = 286; if false { return 999999 }; return __w21[x] - 3 - 3 + 0 }\nfn __w23(x) { _dead_23 = 299; if false { return 999999 }; return __w22[x] + 4 - 4 + 0 }\nfn __w24(x) { _dead_24 = 312; if false { return 999999 }; return __w23[x] - 5 - 5 + 0 }\nfn __w25(x) { _dead_25 = 325; if false { return 999999 }; return __w24[x] + 1 - 1 + 0 }\nfn __w26(x) { _dead_26 = 338; if false { return 999999 }; return __w25[x] - 2 - 2 + 0 }\nfn __w27(x) { _dead_27 = 351; if false { return 999999 }; return __w26[x] + 3 - 3 + 0 }\nfn __w28(x) { _dead_28 = 364; if false { return 999999 }; return __w27[x] - 4 - 4 + 0 }\nfn __w29(x) { _dead_29 = 377; if false { return 999999 }; return __w28[x] + 5 - 5 + 0 }\nfn __messy_step(hp, arm, raw, tick) { tmp = raw + arm - arm; if tmp < 1 { tmp = 1 }; nhp = hp - tmp; if nhp < 0 { nhp = 0 }; if tick % 2 == 0 { nhp = nhp + 0 } else { nhp = nhp - 0 }; return nhp }\nfn __bloated_rec(n, acc) { if n <= 0 { return acc }; return __bloated_rec[n - 1, acc + 1] }\n__hp = 1000000; __gold = 50000; __i = 0; __sum = 0;\n__arr = [1, 2, 3, 4, 5, 6, 7, 8];\n__bag = {"hp": 100, "mp": 50, "x": 0, "y": 0};\nwhile __i < 255 {\n  __j = 0;\n  while __j < 405 {\n    __k = (__i + __j + 905) % 8;\n    __arr[__k] = __arr[__k] + 1 - 1;\n    __sum = __sum + ((__i * 3 + __j) % 7);\n    __j = __j + 1;\n    if false { break; __sum = -999999 };\n  };\n  __hp = __messy_step[__hp, 10, 2, __i];\n  __bag["x"] = __bag["x"] + 1;\n  __bag["y"] = __bag["y"] + (__i % 3);\n  __i = __i + 1;\n};\n__r = __bloated_rec[40, 0];\n__w_out = __w29[905];\n__s_nul = "dog\x00shit_905";\nwrite[__w_out];\nwrite[__r];\nwrite[len[__s_nul]];\nwrite[__arr[0] + __arr[7] + __bag["x"] + (__sum % 100000)];\n'

    with tempfile.TemporaryDirectory(prefix="ss_st_905__") as tmpdir:
        ss_path = os.path.join(tmpdir, "prog.ss")
        bc_path = os.path.join(tmpdir, "prog.ssbc")
        native_path = os.path.join(tmpdir, "prog_native")
        with open(ss_path, "w", encoding="utf-8") as f:
            f.write(src)

        vm_rc, vm_out, vm_err, vm_to = run_cmd([args.bin, "run", ss_path, "--vm"], timeout=args.timeout)
        if is_hard_crash(vm_rc, vm_to):
            print(f"[StressTester_905_giant_dogshit_905] FAIL VM crash/timeout rc={vm_rc} err={vm_err.strip()}", file=sys.stderr)
            sys.exit(1)

        c_rc, _, c_err, c_to = run_cmd([args.bin, "compile", ss_path, "-o", bc_path], timeout=args.timeout)
        if is_hard_crash(c_rc, c_to):
            print(f"[StressTester_905_giant_dogshit_905] FAIL bc compile crash/timeout rc={c_rc} err={c_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if c_rc == 0 and os.path.exists(bc_path):
            bc_rc, bc_out, bc_err, bc_to = run_cmd([args.bin, "run", bc_path], timeout=args.timeout)
            if is_hard_crash(bc_rc, bc_to):
                print(f"[StressTester_905_giant_dogshit_905] FAIL bc run crash/timeout rc={bc_rc} err={bc_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if (vm_rc, vm_out) != (bc_rc, bc_out):
                print(f"[StressTester_905_giant_dogshit_905] FAIL VM vs BC mismatch vm=({vm_rc}, {vm_out!r}) bc=({bc_rc}, {bc_out!r})", file=sys.stderr)
                sys.exit(1)

        b_rc, _, b_err, b_to = run_cmd([args.bin, "build", ss_path, "-o", native_path], timeout=args.timeout)
        if is_hard_crash(b_rc, b_to):
            print(f"[StressTester_905_giant_dogshit_905] FAIL native build crash/timeout rc={b_rc} err={b_err.strip()}", file=sys.stderr)
            sys.exit(1)

        if b_rc == 0 and os.path.exists(native_path):
            n_rc, n_out, n_err, n_to = run_cmd([native_path], timeout=args.timeout)
            if is_hard_crash(n_rc, n_to):
                print(f"[StressTester_905_giant_dogshit_905] FAIL native run crash/timeout rc={n_rc} err={n_err.strip()}", file=sys.stderr)
                sys.exit(1)
            if (vm_rc, vm_out) != (n_rc, n_out):
                print(f"[StressTester_905_giant_dogshit_905] FAIL VM vs Native mismatch vm=({vm_rc}, {vm_out!r}) native=({n_rc}, {n_out!r})", file=sys.stderr)
                sys.exit(1)

    print(f"[StressTester_905_giant_dogshit_905] PASS")


if __name__ == "__main__":
    main()
