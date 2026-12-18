#!/usr/bin/env python3
"""
Unified test, StressTester, and benchmark runner for SpadeScript.

- Verifies `tools/build_spadescript_all.py` outputs across OSes, languages, and web.
- Runs Cargo / repo test files if present.
- Runs `stress_50_suite/StressTester_*.py` and `stress_50_suite/run_*.sh` suites.
- Benchmarks build, hashing, and generated artifacts, saving a report to
  `dist/test_reports/latest_report.json`.
"""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional


def fnv1a_64(data: bytes) -> int:
    h = 0xCBF29CE484222325
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def run_timed(cmd: List[str], cwd: pathlib.Path, timeout: int = 30) -> Dict[str, Any]:
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        out_full = (proc.stdout or "").strip()
        err_full = (proc.stderr or "").strip()
        return {
            "cmd": cmd,
            "returncode": proc.returncode,
            "ok": proc.returncode == 0,
            "elapsed_ms": round(elapsed_ms, 2),
            "stdout": out_full,
            "stderr": err_full,
            "stdout_tail": "\n".join(out_full.splitlines()[-10:]),
            "stderr_tail": "\n".join(err_full.splitlines()[-10:]),
        }
    except subprocess.TimeoutExpired:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "cmd": cmd,
            "returncode": -1,
            "ok": False,
            "elapsed_ms": round(elapsed_ms, 2),
            "stdout": "",
            "stderr": f"Timed out after {timeout}s",
            "stdout_tail": "",
            "stderr_tail": f"Timed out after {timeout}s",
        }
    except OSError as exc:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "cmd": cmd,
            "returncode": -2,
            "ok": False,
            "elapsed_ms": round(elapsed_ms, 2),
            "stdout": "",
            "stderr": str(exc),
            "stdout_tail": "",
            "stderr_tail": str(exc),
        }


def natural_sort_key(p: pathlib.Path) -> List[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", p.name)]


def verify_build_artifacts(repo_root: pathlib.Path, timeout: int) -> Dict[str, Any]:
    build_script = repo_root / "tools" / "build_spadescript_all.py"
    if not build_script.exists():
        return {"ok": False, "error": f"Missing {build_script}"}

    res = run_timed([sys.executable, str(build_script), "--emit-warm"], repo_root, timeout=timeout)
    warm_emitted = "SPADESCRIPT_WAIT_WARM:" in (res.get("stdout") or "")

    expected_os = ["linux", "windows", "macos"]
    os_checks: Dict[str, bool] = {}
    for os_name in expected_os:
        os_dir = repo_root / "dist" / "os" / os_name
        manifest_p = os_dir / "manifest.json"
        ok = os_dir.is_dir() and manifest_p.is_file()
        if ok:
            try:
                data = json.loads(manifest_p.read_text(encoding="utf-8"))
                for rel_script, hex_hash in (data.get("fnv1a_64") or {}).items():
                    src_file = repo_root / rel_script
                    if src_file.is_file():
                        actual = f"0x{fnv1a_64(src_file.read_bytes()):016x}"
                        if actual.lower() != str(hex_hash).lower():
                            ok = False
                            break
            except Exception:
                ok = False
        os_checks[os_name] = ok

    expected_langs = [
        "c", "cpp", "rust", "csharp", "python", "js",
        "ts", "go", "java", "lua", "gdscript", "bash",
    ]
    lang_checks = {
        lang: (repo_root / "dist" / "lang" / lang).is_dir()
        for lang in expected_langs
    }

    web_dir = repo_root / "dist" / "web"
    web_checks = {
        "index.html": (web_dir / "index.html").is_file(),
        "runner.js": (web_dir / "runner.js").is_file(),
        "bundle.json": (web_dir / "bundle.json").is_file(),
        "serve_web.sh": os.access(web_dir / "serve_web.sh", os.X_OK),
    }

    all_ok = (
        res["ok"]
        and warm_emitted
        and all(os_checks.values())
        and all(lang_checks.values())
        and all(web_checks.values())
    )
    return {
        "ok": all_ok,
        "build_run": res,
        "warm_signal_emitted": warm_emitted,
        "os_bundles": os_checks,
        "lang_bundles": lang_checks,
        "web_bundle": web_checks,
    }


def run_repo_tests(repo_root: pathlib.Path, timeout: int) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    cargo_toml = repo_root / "Cargo.toml"
    cargo_bin = shutil.which("cargo")
    if cargo_toml.is_file() and cargo_bin:
        results.append(run_timed([cargo_bin, "test"], repo_root, timeout=max(timeout, 60)))

    tests_dir = repo_root / "tests"
    if tests_dir.is_dir():
        for py_test in sorted(tests_dir.glob("test_*.py"), key=natural_sort_key):
            results.append(run_timed([sys.executable, str(py_test)], repo_root, timeout=timeout))

    return {
        "ok": all(r["ok"] for r in results) if results else True,
        "count": len(results),
        "runs": results,
    }


def run_stress_suite(
    repo_root: pathlib.Path,
    limit: Optional[int],
    include_sh: bool,
    timeout: int,
) -> Dict[str, Any]:
    suite_dir = repo_root / "stress_50_suite"
    if not suite_dir.is_dir():
        return {"ok": True, "skipped": "stress_50_suite directory not found", "runs": []}

    py_testers = sorted(suite_dir.glob("StressTester_*.py"), key=natural_sort_key)
    sh_runners = sorted(suite_dir.glob("run_*.sh"), key=natural_sort_key) if include_sh else []

    if limit is not None and limit >= 0:
        py_testers = py_testers[:limit]
        sh_runners = sh_runners[:limit]

    runs: List[Dict[str, Any]] = []
    for script in py_testers:
        runs.append(run_timed([sys.executable, str(script)], suite_dir, timeout=timeout))
    for runner in sh_runners:
        cmd = [str(runner)] if os.access(runner, os.X_OK) else ["bash", str(runner)]
        runs.append(run_timed(cmd, suite_dir, timeout=timeout))

    passed = sum(1 for r in runs if r["ok"])
    failed = len(runs) - passed
    return {
        "ok": failed == 0,
        "total": len(runs),
        "passed": passed,
        "failed": failed,
        "py_testers_count": len(py_testers),
        "sh_runners_count": len(sh_runners),
        "runs": runs,
    }


def run_benchmarks(repo_root: pathlib.Path, iterations: int, timeout: int) -> Dict[str, Any]:
    build_script = repo_root / "tools" / "build_spadescript_all.py"
    build_times: List[float] = []
    for _ in range(max(1, iterations)):
        r = run_timed([sys.executable, str(build_script), "--no-web", "--langs", "none"], repo_root, timeout=timeout)
        if r["ok"]:
            build_times.append(r["elapsed_ms"])

    ss_files = list((repo_root / "libraries").rglob("*.ss")) + list((repo_root / "examples").rglob("*.ss"))
    total_bytes = sum(f.stat().st_size for f in ss_files if f.is_file())
    t0 = time.perf_counter()
    hash_iters = max(1, iterations * 50)
    for _ in range(hash_iters):
        for f in ss_files:
            if f.is_file():
                fnv1a_64(f.read_bytes())
    hash_elapsed_ms = (time.perf_counter() - t0) * 1000.0

    dist_dir = repo_root / "dist"
    dist_size_bytes = sum(p.stat().st_size for p in dist_dir.rglob("*") if p.is_file()) if dist_dir.exists() else 0

    return {
        "iterations": max(1, iterations),
        "os_bundle_build_ms": {
            "samples": build_times,
            "avg_ms": round(sum(build_times) / len(build_times), 2) if build_times else None,
            "min_ms": round(min(build_times), 2) if build_times else None,
            "max_ms": round(max(build_times), 2) if build_times else None,
        },
        "fnv1a_benchmark": {
            "files_hashed": len(ss_files),
            "source_bytes": total_bytes,
            "total_hash_passes": hash_iters,
            "elapsed_ms": round(hash_elapsed_ms, 2),
        },
        "dist_footprint_bytes": dist_size_bytes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run SpadeScript test suites, StressTesters, and benchmarks.")
    parser.add_argument(
        "--stress-limit",
        type=int,
        default=10,
        help="Max StressTester_*.py / run_*.sh scripts to run (use -1 for all; default: 10)",
    )
    parser.add_argument(
        "--no-sh-stress",
        action="store_true",
        help="Skip stress_50_suite/run_*.sh scripts",
    )
    parser.add_argument(
        "--bench-iters",
        type=int,
        default=3,
        help="Number of benchmark iterations (default: 3)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="Per-command timeout in seconds (default: 30)",
    )
    args = parser.parse_args()

    repo_root = pathlib.Path("/home/root1/SpadeScript")
    if not repo_root.exists():
        repo_root = pathlib.Path.cwd()

    limit = None if args.stress_limit < 0 else args.stress_limit

    print("[1/4] Verifying build_spadescript_all.py across OSes, languages, and web...")
    build_report = verify_build_artifacts(repo_root, timeout=args.timeout)
    print(f"      Build & artifact check: {'PASS' if build_report['ok'] else 'FAIL'}")

    print("[2/4] Running repository / Cargo tests...")
    repo_test_report = run_repo_tests(repo_root, timeout=args.timeout)
    print(f"      Repo tests: {'PASS' if repo_test_report['ok'] else 'FAIL'} ({repo_test_report['count']} suite(s))")

    print(f"[3/4] Running stress_50_suite (limit={limit if limit is not None else 'ALL'}, sh={not args.no_sh_stress})...")
    stress_report = run_stress_suite(
        repo_root=repo_root,
        limit=limit,
        include_sh=not args.no_sh_stress,
        timeout=args.timeout,
    )
    if "skipped" in stress_report:
        print(f"      Stress suite skipped: {stress_report['skipped']}")
    else:
        print(
            f"      Stress suite: {stress_report['passed']}/{stress_report['total']} passed "
            f"({stress_report['failed']} failed)"
        )

    print(f"[4/4] Running benchmarks (iters={args.bench_iters})...")
    bench_report = run_benchmarks(repo_root, iterations=args.bench_iters, timeout=args.timeout)
    avg_ms = bench_report["os_bundle_build_ms"]["avg_ms"]
    print(f"      Avg OS bundle build: {avg_ms} ms | dist size: {bench_report['dist_footprint_bytes']} bytes")

    report_dir = repo_root / "dist" / "test_reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "latest_report.json"
    full_report = {
        "build_verification": build_report,
        "repo_tests": repo_test_report,
        "stress_suite": stress_report,
        "benchmarks": bench_report,
    }
    report_path.write_text(json.dumps(full_report, indent=2) + "\n", encoding="utf-8")
    print(f"Report saved to: {report_path.relative_to(repo_root)}")

    overall_ok = build_report["ok"] and repo_test_report["ok"] and stress_report["ok"]
    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
