#!/usr/bin/env python3
"""
BenchCompare.py — Extensible SpadeScript & Multi-Language Benchmark Harness.

Auto-discovers every suite module in benchmarks/suites/*.py (ignoring _*.py).
To add a benchmark for a new language feature:
  python3 benchmarks/BenchCompare.py --new-suite my_feature
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
SUITES_DIR = BENCH_DIR / "suites"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))

from bench_api import BenchmarkSuite  # noqa: E402

ALL_RUNTIMES = ["c", "rust", "node", "python", "spade-aot", "spade-bc", "spade-vm"]
RUNTIME_LABELS = {
    "c": "C (gcc -O2)",
    "rust": "Rust (rustc -O)",
    "node": "Node.js (V8)",
    "python": "Python 3",
    "spade-aot": "Spade (Native)",
    "spade-bc": "Spade (.ssbc)",
    "spade-vm": "Spade (VM)",
}


def find_project_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src").is_dir():
            return cand
    return cur


ROOT = find_project_root()


def run_cmd(args: list[str], timeout: float = 30.0, env: dict[str, str] | None = None):
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        dt = time.perf_counter() - t0
        return p.returncode, p.stdout, p.stderr, dt, False
    except subprocess.TimeoutExpired as e:
        dt = time.perf_counter() - t0
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, dt, True
    except OSError as e:
        return -2, "", str(e), time.perf_counter() - t0, False


def find_spade_bin(override: str = "") -> Path:
    if override:
        p = Path(override)
        if not p.is_file():
            sys.exit(f"[err] Specified binary not found: {p}")
        return p
    for rel in ("target/release/spadescript", "target/release/spadescript.exe", "target/debug/spadescript"):
        p = ROOT / rel
        if p.is_file():
            return p
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    print("[setup] Building release binary...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, check=True)
    return ROOT / ("target/release/spadescript.exe" if os.name == "nt" else "target/release/spadescript")


def discover_suites() -> list[BenchmarkSuite]:
    suites: list[BenchmarkSuite] = []
    if not SUITES_DIR.is_dir():
        return suites
    for p in sorted(SUITES_DIR.glob("*.py")):
        if p.name.startswith("_"):
            continue
        spec = importlib.util.spec_from_file_location(f"bench_suite_{p.stem}", p)
        if not spec or not spec.loader:
            continue
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        found = getattr(mod, "SUITES", None)
        if found is None and hasattr(mod, "SUITE"):
            found = [getattr(mod, "SUITE")]
        if not found:
            continue
        for s in found:
            s.source_file = str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
            suites.append(s)
    return suites


def create_new_suite(raw_name: str) -> int:
    name = "".join(c if (c.isalnum() or c == "_") else "_" for c in raw_name.strip().lower()).strip("_")
    if not name:
        print("[err] Invalid suite name.", file=sys.stderr)
        return 2
    tpl = SUITES_DIR / "_template.py"
    dest = SUITES_DIR / f"{name}.py"
    if dest.exists():
        print(f"[err] Suite already exists: {dest}", file=sys.stderr)
        return 2
    text = tpl.read_text(encoding="utf-8").replace("TEMPLATE_NAME", name)
    dest.write_text(text, encoding="utf-8")
    print(f"Created new suite: {dest}")
    print(f"Edit it, then run: python3 benchmarks/BenchCompare.py --suite {name}")
    return 0


def parse_metrics(stdout: str) -> dict[str, tuple[float, str]]:
    out: dict[str, tuple[float, str]] = {}
    for line in stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 3:
            continue
        metric, sec_s, check = parts
        try:
            out[metric] = (float(sec_s) * 1000.0, check)
        except ValueError:
            continue
    return out


def detect_toolchains() -> dict[str, tuple[str | None, dict[str, str] | None]]:
    cargo_bin = Path.home() / ".cargo" / "bin"
    rs_env = os.environ.copy()
    if cargo_bin.exists():
        rs_env["PATH"] = f"{cargo_bin}{os.pathsep}{rs_env.get('PATH', '')}"
    return {
        "c": (shutil.which("gcc") or shutil.which("cc") or shutil.which("clang"), None),
        "rust": (shutil.which("rustc", path=rs_env.get("PATH")), rs_env),
        "node": (shutil.which("node"), None),
        "python": (sys.executable, None),
    }


def prepare_runtime(rt: str, suite: BenchmarkSuite, n: int, spade_bin: Path, toolchains, tdir: Path):
    """Returns (run_argv_or_None, status_note)."""
    if rt in ("spade-vm", "spade-bc", "spade-aot"):
        if suite.spade is None:
            return None, "not defined"
        ss = tdir / f"{suite.name}.ss"
        if not ss.exists():
            ss.write_text(suite.spade(n).lstrip(), encoding="utf-8")
        if rt == "spade-vm":
            return [str(spade_bin), "run", str(ss), "--vm"], "ok"
        if rt == "spade-bc":
            bc = tdir / f"{suite.name}.ssbc"
            rc, _, err, _, to = run_cmd([str(spade_bin), "compile", str(ss), "-o", str(bc)], timeout=30)
            if to or rc != 0 or not bc.is_file():
                msg = "timeout" if to else f"compile rc={rc}"
                return None, f"{msg}: {first_line(err)}" if err.strip() else msg
            return [str(spade_bin), "run", str(bc)], "ok"
        exe = tdir / f"{suite.name}_aot{'.exe' if os.name == 'nt' else ''}"
        rc, _, err, _, to = run_cmd([str(spade_bin), "build", str(ss), "-o", str(exe)], timeout=60)
        if to or rc != 0 or not exe.is_file():
            msg = "timeout" if to else f"build rc={rc}"
            return None, f"{msg}: {first_line(err)}" if err.strip() else msg
        return [str(exe)], "ok"

    gen = getattr(suite, rt, None)
    if gen is None:
        return None, "not defined"
    tool, env = toolchains[rt]
    if not tool:
        return None, "toolchain missing"

    if rt == "python":
        f = tdir / f"{suite.name}.py"
        f.write_text(gen(n).lstrip(), encoding="utf-8")
        return [tool, str(f)], "ok"
    if rt == "node":
        f = tdir / f"{suite.name}.js"
        f.write_text(gen(n).lstrip(), encoding="utf-8")
        return [tool, str(f)], "ok"
    if rt == "c":
        src = tdir / f"{suite.name}.c"
        exe = tdir / f"{suite.name}_c{'.exe' if os.name == 'nt' else ''}"
        src.write_text(gen(n).lstrip(), encoding="utf-8")
        rc, _, err, _, to = run_cmd([tool, "-O2", str(src), "-o", str(exe)], timeout=30, env=env)
        if to or rc != 0 or not exe.is_file():
            return None, f"gcc rc={rc}: {first_line(err)}"
        return [str(exe)], "ok"
    if rt == "rust":
        src = tdir / f"{suite.name}.rs"
        exe = tdir / f"{suite.name}_rs{'.exe' if os.name == 'nt' else ''}"
        src.write_text(gen(n).lstrip(), encoding="utf-8")
        rc, _, err, _, to = run_cmd([tool, "-O", str(src), "-o", str(exe)], timeout=60, env=env)
        if to or rc != 0 or not exe.is_file():
            return None, f"rustc rc={rc}: {first_line(err)}"
        return [str(exe)], "ok"
    return None, "unsupported"


def first_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for ln in lines:
        low = ln.lower()
        if "error" in low or "panic" in low or "fail" in low:
            return ln[:110]
    return lines[-1][:110] if lines else ""


def fmt_ms(ms: float) -> str:
    if ms < 0.01:
        return f"{ms * 1000.0:6.2f} us"
    if ms < 1000.0:
        return f"{ms:6.2f} ms"
    return f"{ms / 1000.0:6.3f}  s"


def bench_toolchain(spade_bin: Path, timeout: float) -> dict[str, object]:
    sample = """
var i = [0];
var acc = [0];
while[i < 10000] then {
    acc = (acc * 3 + i) % 1000000007;
    i = i + 1;
};
write[acc];
"""
    with tempfile.TemporaryDirectory(prefix="ss_tc_") as tmp:
        tdir = Path(tmp)
        ss = tdir / "tc.ss"
        bc = tdir / "tc.ssbc"
        exe = tdir / ("tc_aot.exe" if os.name == "nt" else "tc_aot")
        ss.write_text(sample.lstrip(), encoding="utf-8")

        chk_rc, _, _, chk_dt, _ = run_cmd([str(spade_bin), "check", str(ss)], timeout=timeout)
        cmp_rc, _, _, cmp_dt, _ = run_cmd([str(spade_bin), "compile", str(ss), "-o", str(bc)], timeout=timeout)
        bld_rc, _, _, bld_dt, _ = run_cmd([str(spade_bin), "build", str(ss), "-o", str(exe)], timeout=60)
        vm_rc, _, _, vm_dt, _ = run_cmd([str(spade_bin), "run", str(ss), "--vm"], timeout=timeout)
        bc_rc, _, _, bc_dt, _ = run_cmd([str(spade_bin), "run", str(bc)], timeout=timeout) if cmp_rc == 0 else (-1, "", "", 0.0, False)
        aot_rc, _, _, aot_dt, _ = run_cmd([str(exe)], timeout=timeout) if bld_rc == 0 else (-1, "", "", 0.0, False)

        return {
            "check_ms": chk_dt * 1000.0 if chk_rc == 0 else None,
            "compile_ms": cmp_dt * 1000.0 if cmp_rc == 0 else None,
            "build_aot_ms": bld_dt * 1000.0 if bld_rc == 0 else None,
            "cold_vm_ms": vm_dt * 1000.0 if vm_rc == 0 else None,
            "cold_bc_ms": bc_dt * 1000.0 if bc_rc == 0 else None,
            "cold_aot_ms": aot_dt * 1000.0 if aot_rc == 0 else None,
            "ss_bytes": ss.stat().st_size,
            "ssbc_bytes": bc.stat().st_size if bc.is_file() else None,
            "aot_bytes": exe.stat().st_size if exe.is_file() else None,
        }


def print_summary_and_charts(report: dict, active_rts: list[str], baseline: dict | None = None) -> list[str]:
    md_lines: list[str] = [
        f"# SpadeScript BenchCompare ({report['meta']['preset']}, runs={report['meta']['runs']})",
        "",
        f"Binary: `{report['meta']['bin']}`",
        "",
    ]

    geomean_vs_py: dict[str, list[float]] = {rt: [] for rt in active_rts}
    geomean_vs_vm: dict[str, list[float]] = {rt: [] for rt in active_rts}
    mismatches = 0

    for sname, sdata in report["suites"].items():
        print(f"\n=== {sname} ({sdata['category']}, {sdata['unit_label']}={sdata['scale']}) — {sdata['description']} ===")
        if sdata.get("verify_note"):
            print(f"    verify: {sdata['verify_note']}")
        md_lines.append(f"## {sname} ({sdata['unit_label']}={sdata['scale']})")
        md_lines.append("")

        metrics = sdata["metrics"]
        if not metrics:
            print("    (no metrics collected)")
            continue

        hdr_rts = [rt for rt in active_rts if any(rt in mdata for mdata in metrics.values())]
        header = f"  {'Metric':<16} | " + " | ".join(f"{RUNTIME_LABELS[rt]:>15}" for rt in hdr_rts) + " | Parity"
        print("-" * len(header))
        print(header)
        print("-" * len(header))
        md_lines.append("| Metric | " + " | ".join(RUNTIME_LABELS[rt] for rt in hdr_rts) + " | Parity |")
        md_lines.append("|---|" + "|".join("---:" for _ in hdr_rts) + "|---|")

        for mname, mdata in metrics.items():
            checks = {d["check"] for d in mdata.values() if d["status"] == "ok" and d.get("check") is not None}
            parity = "OK" if len(checks) <= 1 and checks else ("N/A" if not checks else "MISMATCH")
            if parity == "MISMATCH":
                mismatches += 1
            cells = []
            md_cells = []
            py_t = mdata.get("python", {}).get("min_ms") if mdata.get("python", {}).get("status") == "ok" else None
            vm_t = mdata.get("spade-vm", {}).get("min_ms") if mdata.get("spade-vm", {}).get("status") == "ok" else None

            for rt in hdr_rts:
                d = mdata.get(rt)
                if not d or d["status"] != "ok":
                    st = d["status"].upper() if d else "N/A"
                    cells.append(f"{st:>15}")
                    md_cells.append(st)
                else:
                    val = fmt_ms(d["min_ms"])
                    if baseline:
                        b = baseline.get("suites", {}).get(sname, {}).get("metrics", {}).get(mname, {}).get(rt, {})
                        if b.get("status") == "ok" and b.get("min_ms"):
                            pct = ((d["min_ms"] - b["min_ms"]) / b["min_ms"]) * 100.0
                            val = f"{val} ({pct:+.0f}%)"
                    cells.append(f"{val:>15}")
                    md_cells.append(val)
                    if py_t and d["min_ms"] > 0:
                        geomean_vs_py[rt].append(py_t / d["min_ms"])
                    if vm_t and d["min_ms"] > 0:
                        geomean_vs_vm[rt].append(vm_t / d["min_ms"])

            print(f"  {mname:<16} | " + " | ".join(cells) + f" | {parity}")
            md_lines.append(f"| `{mname}` | " + " | ".join(md_cells) + f" | {parity} |")

        print("-" * len(header))
        notes = sorted({
            f"{rt}: {d['note']}"
            for rt, d in sdata.get("runtime_notes", {}).items()
            if d.get("note") and d["note"] not in ("ok", "not defined")
        })
        for note in notes:
            print(f"    note: {note}")
        md_lines.append("")

    # Overall geometric mean speedup vs Python 3 (or vs Spade VM if Python excluded)
    use_py = any(geomean_vs_py.values())
    ratios_map = geomean_vs_py if use_py else geomean_vs_vm
    ref_name = "Python 3" if use_py else "Spade (VM)"
    scores = []
    for rt in active_rts:
        vals = ratios_map[rt]
        if vals:
            gm = math.exp(sum(math.log(v) for v in vals) / len(vals))
            scores.append((rt, gm, len(vals)))

    if scores:
        scores.sort(key=lambda x: x[1], reverse=True)
        max_gm = max(gm for _, gm, _ in scores) or 1.0
        print(f"\n=== OVERALL GEOMETRIC MEAN SPEEDUP vs {ref_name} (higher = faster) ===")
        md_lines.append(f"## Overall Geometric Mean Speedup vs {ref_name}")
        md_lines.append("")
        bar_w = 38
        for rt, gm, cnt in scores:
            filled = max(1, int((math.log1p(gm) / math.log1p(max_gm)) * bar_w)) if max_gm > 0 else 1
            print(f"  {RUNTIME_LABELS[rt]:<17} | {'#' * filled:<{bar_w}} {gm:8.2f}x  ({cnt} metrics)")
            md_lines.append(f"- **{RUNTIME_LABELS[rt]}**: `{gm:.2f}x` ({cnt} metrics)")
        md_lines.append("")

    tc = report.get("toolchain")
    if tc:
        print("\n=== SPADESCRIPT TOOLCHAIN & ARTIFACT METRICS ===")
        for label, key in [
            ("check", "check_ms"),
            ("compile (.ss->.ssbc)", "compile_ms"),
            ("build (.ss->native)", "build_aot_ms"),
            ("cold run (VM)", "cold_vm_ms"),
            ("cold run (.ssbc)", "cold_bc_ms"),
            ("cold run (native)", "cold_aot_ms"),
        ]:
            v = tc.get(key)
            print(f"  {label:<22}: {fmt_ms(v) if v is not None else 'N/A'}")
        print(f"  {'size (.ss)':<22}: {tc['ss_bytes']} bytes")
        print(f"  {'size (.ssbc)':<22}: {tc['ssbc_bytes'] if tc['ssbc_bytes'] is not None else 'N/A'} bytes")
        print(f"  {'size (native)':<22}: {tc['aot_bytes'] if tc['aot_bytes'] is not None else 'N/A'} bytes")

    if mismatches:
        print(f"\n[WARN] {mismatches} metric(s) had parity mismatches!")
    return md_lines


def main() -> int:
    ap = argparse.ArgumentParser(description="Modular SpadeScript & Multi-Language Benchmark Harness")
    ap.add_argument("--bin", default="", help="Path to spadescript binary")
    ap.add_argument("--preset", choices=("quick", "default", "heavy"), default="default")
    ap.add_argument("--runs", type=int, default=3, help="Timed runs per runtime (default: 3)")
    ap.add_argument("--warmup", type=int, default=1, help="Warmup runs per runtime (default: 1)")
    ap.add_argument("--timeout", type=float, default=30.0, help="Per-run timeout in seconds")
    ap.add_argument("--suite", default="", help="Comma-separated suites to include")
    ap.add_argument("--exclude", default="", help="Comma-separated suites to skip")
    ap.add_argument("--langs", default="", help=f"Comma-separated runtimes ({','.join(ALL_RUNTIMES)})")
    ap.add_argument("--no-verify", action="store_true", help="Skip suite correctness verification hooks")
    ap.add_argument("--no-toolchain", action="store_true", help="Skip SpadeScript CLI/artifact metrics")
    ap.add_argument("--list", action="store_true", help="List all discovered suites and exit")
    ap.add_argument("--new-suite", default="", help="Scaffold a new benchmark suite file in benchmarks/suites/")
    ap.add_argument("--json", default="", help="Write structured results JSON to path")
    ap.add_argument("--markdown", default="", help="Write Markdown report to path")
    ap.add_argument("--compare", default="", help="Compare timings against a previous --json report")
    args = ap.parse_args()

    if args.new_suite:
        return create_new_suite(args.new_suite)

    suites = discover_suites()
    if args.list:
        print(f"Discovered {len(suites)} suite(s) in {SUITES_DIR}:")
        for s in suites:
            langs = [rt for rt in ("c", "rust", "node", "python") if getattr(s, rt) is not None]
            if s.spade is not None:
                langs.extend(["spade-aot", "spade-bc", "spade-vm"])
            print(f"  - {s.name:<16} [{s.category:<11}] {s.description}")
            print(f"      scales={s.scales} | langs={','.join(langs)}")
        return 0

    inc = {x.strip() for x in args.suite.split(",") if x.strip()}
    exc = {x.strip() for x in args.exclude.split(",") if x.strip()}
    suites = [s for s in suites if (not inc or s.name in inc) and s.name not in exc]
    if not suites:
        print("[err] No matching suites selected.", file=sys.stderr)
        return 2

    active_rts = [x.strip() for x in args.langs.split(",") if x.strip()] if args.langs else list(ALL_RUNTIMES)
    bad_rts = [rt for rt in active_rts if rt not in ALL_RUNTIMES]
    if bad_rts:
        print(f"[err] Unknown runtime(s): {bad_rts}. Valid: {ALL_RUNTIMES}", file=sys.stderr)
        return 2

    spade_bin = find_spade_bin(args.bin)
    toolchains = detect_toolchains()
    baseline = None
    if args.compare:
        baseline = json.loads(Path(args.compare).read_text(encoding="utf-8"))

    print(f"Binary : {spade_bin}")
    print(f"Preset : {args.preset} | runs={args.runs} warmup={args.warmup} | suites={len(suites)}")

    report: dict = {
        "meta": {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "bin": str(spade_bin),
            "preset": args.preset,
            "runs": args.runs,
            "warmup": args.warmup,
        },
        "suites": {},
        "toolchain": None,
    }

    for suite in suites:
        n = suite.scales.get(args.preset, suite.scales.get("default", 100))
        print(f"\n[suite] {suite.name} ({suite.unit_label}={n}) ...")
        verify_note = ""
        if suite.verify and not args.no_verify:
            ok, msg = suite.verify(spade_bin, run_cmd)
            verify_note = f"{'PASS' if ok else 'FAIL'} — {msg}"
            print(f"  verify: {verify_note}")

        suite_metrics: dict[str, dict[str, dict]] = {}
        runtime_notes: dict[str, dict[str, str]] = {}

        with tempfile.TemporaryDirectory(prefix=f"ss_bench_{suite.name}_") as tmp:
            tdir = Path(tmp)
            for rt in active_rts:
                argv, note = prepare_runtime(rt, suite, n, spade_bin, toolchains, tdir)
                runtime_notes[rt] = {"note": note}
                if not argv:
                    continue

                # Warmup
                for _ in range(max(0, args.warmup)):
                    rc, _, err, _, to = run_cmd(argv, timeout=args.timeout)
                    if to or rc != 0:
                        runtime_notes[rt] = {"note": "timeout" if to else f"rc={rc}: {first_line(err)}"}
                        argv = None
                        break
                if not argv:
                    continue

                samples: dict[str, list[float]] = {}
                checks: dict[str, str] = {}
                failed_status = None
                for _ in range(max(1, args.runs)):
                    rc, out, err, _, to = run_cmd(argv, timeout=args.timeout)
                    if to:
                        failed_status = "timeout"
                        runtime_notes[rt] = {"note": "timed out"}
                        break
                    if rc != 0:
                        failed_status = "err"
                        runtime_notes[rt] = {"note": f"rc={rc}: {first_line(err)}"}
                        break
                    parsed = parse_metrics(out)
                    if not parsed:
                        failed_status = "err"
                        runtime_notes[rt] = {"note": "no metric lines emitted"}
                        break
                    for mname, (ms, chk) in parsed.items():
                        samples.setdefault(mname, []).append(ms)
                        checks[mname] = chk

                if failed_status:
                    for mname in suite_metrics:
                        suite_metrics[mname][rt] = {"status": failed_status}
                    continue

                for mname, ms_list in samples.items():
                    suite_metrics.setdefault(mname, {})[rt] = {
                        "status": "ok",
                        "min_ms": min(ms_list),
                        "median_ms": statistics.median(ms_list),
                        "check": checks[mname],
                    }

        report["suites"][suite.name] = {
            "category": suite.category,
            "description": suite.description,
            "unit_label": suite.unit_label,
            "scale": n,
            "verify_note": verify_note,
            "metrics": suite_metrics,
            "runtime_notes": runtime_notes,
        }

    if not args.no_toolchain:
        print("\n[toolchain] Measuring CLI & artifact metrics...")
        report["toolchain"] = bench_toolchain(spade_bin, args.timeout)

    md_lines = print_summary_and_charts(report, active_rts, baseline=baseline)

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nSaved JSON report -> {args.json}")
    if args.markdown:
        Path(args.markdown).write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        print(f"Saved Markdown report -> {args.markdown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
