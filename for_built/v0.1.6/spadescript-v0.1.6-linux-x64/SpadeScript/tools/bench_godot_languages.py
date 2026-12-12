#!/usr/bin/env python3
"""
Godot Language & SpadeScript Speed Benchmark
Compares:
  - GDScript (via Godot CLI if installed)
  - C# / .NET (via dotnet CLI if installed)
  - C++17 (via g++ -O3 if installed)
  - SpadeScript (VM, .ssbc bytecode, and native build)
"""

import argparse
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path


def run_timed(cmd, cwd=None, timeout=60):
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return proc.returncode, elapsed_ms, proc.stdout.strip(), proc.stderr.strip()


def bench_spadescript(ss_bin: Path, iterations: int, loop_n: int, td: Path):
    if not ss_bin.is_file():
        print("  [SKIP] SpadeScript binary not found at", ss_bin)
        return

    src = f"""
acc = 1;
i = 0;
while [i < {loop_n}] {{
    acc = (acc * 3 + i) % 1000003;
    i = i + 1;
}}
write[acc];
"""
    ss_file = td / "bench_loop.ss"
    bc_file = td / "bench_loop.ssbc"
    nat_file = td / "bench_loop_native"
    ss_file.write_text(src, encoding="utf-8")

    vm_times, bc_times, nat_times = [], [], []
    for _ in range(iterations):
        rc, ms, _, err = run_timed([str(ss_bin), "run", str(ss_file)])
        if rc != 0:
            print(f"  [WARN] SpadeScript VM failed: {err}")
            break
        vm_times.append(ms)

    rc, _, _, err = run_timed([str(ss_bin), "compile", str(ss_file), "-o", str(bc_file)])
    if rc == 0:
        for _ in range(iterations):
            rc2, ms, _, err2 = run_timed([str(ss_bin), "run", str(bc_file)])
            if rc2 != 0:
                print(f"  [WARN] SpadeScript BC failed: {err2}")
                break
            bc_times.append(ms)

    rc, _, _, err = run_timed([str(ss_bin), "build", str(ss_file), "-o", str(nat_file)])
    if rc == 0 and nat_file.is_file():
        for _ in range(iterations):
            rc2, ms, _, err2 = run_timed([str(nat_file)])
            if rc2 != 0:
                print(f"  [WARN] SpadeScript Native failed: {err2}")
                break
            nat_times.append(ms)

    for label, vals in [
        ("SpadeScript (VM .ss)", vm_times),
        ("SpadeScript (BC .ssbc)", bc_times),
        ("SpadeScript (Native AOT)", nat_times),
    ]:
        if vals:
            print(f"  {label:<28} avg={statistics.mean(vals):8.2f} ms | min={min(vals):8.2f} ms")


def bench_cpp(gpp: str, iterations: int, loop_n: int, td: Path):
    cpp_src = td / "bench.cpp"
    exe = td / "bench_cpp_o3"
    cpp_src.write_text(
        f"""
#include <chrono>
#include <cstdint>
#include <iostream>
#include <vector>

int main() {{
    auto t0 = std::chrono::steady_clock::now();
    uint64_t acc = 1;
    for (uint64_t i = 0; i < {loop_n}ULL; ++i) {{
        acc = (acc * 3ULL + i) % 1000003ULL;
    }}
    std::vector<uint64_t> arr(50000);
    for (size_t i = 0; i < arr.size(); ++i) arr[i] = (acc + i) ^ (i * 1315423911ULL);
    uint64_t sum = 0;
    for (auto v : arr) sum += v & 1023ULL;
    auto t1 = std::chrono::steady_clock::now();
    double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    std::cout << "acc=" << acc << " sum=" << sum << " inner_ms=" << ms << "\\n";
    return 0;
}}
""",
        encoding="utf-8",
    )
    rc, build_ms, _, err = run_timed([gpp, "-O3", "-std=c++17", str(cpp_src), "-o", str(exe)])
    if rc != 0:
        print(f"  [SKIP] g++ build failed: {err}")
        return
    times = []
    for _ in range(iterations):
        rc2, ms, _, _ = run_timed([str(exe)])
        if rc2 == 0:
            times.append(ms)
    if times:
        print(f"  {'C++17 (-O3) [build ' + f'{build_ms:.0f}ms]':<28} avg={statistics.mean(times):8.2f} ms | min={min(times):8.2f} ms")


def bench_csharp(dotnet: str, iterations: int, loop_n: int, td: Path):
    proj_dir = td / "cs_bench"
    proj_dir.mkdir(exist_ok=True)
    (proj_dir / "Bench.csproj").write_text(
        """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
  </PropertyGroup>
</Project>
""",
        encoding="utf-8",
    )
    (proj_dir / "Program.cs").write_text(
        f"""using System.Diagnostics;

var sw = Stopwatch.StartNew();
ulong acc = 1;
for (ulong i = 0; i < {loop_n}UL; i++)
{{
    acc = (acc * 3UL + i) % 1000003UL;
}}
var arr = new ulong[50000];
for (int i = 0; i < arr.Length; i++) arr[i] = (acc + (ulong)i) ^ ((ulong)i * 1315423911UL);
ulong sum = 0;
for (int i = 0; i < arr.Length; i++) sum += arr[i] & 1023UL;
sw.Stop();
Console.WriteLine($"acc={{acc}} sum={{sum}} inner_ms={{sw.Elapsed.TotalMilliseconds:F3}}");
""",
        encoding="utf-8",
    )
    rc, _, _, err = run_timed([dotnet, "build", "-c", "Release", "--nologo"], cwd=proj_dir)
    if rc != 0:
        print(f"  [SKIP] dotnet build failed: {err}")
        return
    times = []
    for _ in range(iterations):
        rc2, ms, _, _ = run_timed(
            [dotnet, "run", "-c", "Release", "--no-build", "--nologo"],
            cwd=proj_dir,
        )
        if rc2 == 0:
            times.append(ms)
    if times:
        print(f"  {'C# (.NET Release)':<28} avg={statistics.mean(times):8.2f} ms | min={min(times):8.2f} ms")


def bench_gdscript(godot_bin: str, iterations: int, loop_n: int, td: Path):
    gd_dir = td / "gd_bench"
    gd_dir.mkdir(exist_ok=True)
    (gd_dir / "project.godot").write_text(
        """; Engine configuration file.
config_version=5

[application]
config/name="GodotLangBench"
run/main_scene="res://Bench.tscn"
""",
        encoding="utf-8",
    )
    (gd_dir / "Bench.gd").write_text(
        f"""extends SceneTree

func _initialize() -> void:
var t0 := Time.get_ticks_usec()
var acc: int = 1
for i: int in range({loop_n}):
acc = (acc * 3 + i) % 1000003
var arr := PackedInt64Array()
arr.resize(50000)
for i: int in range(50000):
arr[i] = (acc + i) ^ (i * 1315423911)
var sum: int = 0
for v: int in arr:
sum += v & 1023
var t1 := Time.get_ticks_usec()
print("acc=", acc, " sum=", sum, " inner_ms=", (t1 - t0) / 1000.0)
quit()
""",
        encoding="utf-8",
    )
    (gd_dir / "Bench.tscn").write_text(
        """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://Bench.gd" id="1"]

[node name="Bench" type="Node"]
script = ExtResource("1")
""",
        encoding="utf-8",
    )
    times = []
    for _ in range(iterations):
        rc, ms, out, err = run_timed([godot_bin, "--headless", "--path", str(gd_dir)], timeout=30)
        if rc != 0:
            print(f"  [SKIP] Godot run failed: {err or out}")
            return
        times.append(ms)
    if times:
        print(f"  {'GDScript (Godot Headless)':<28} avg={statistics.mean(times):8.2f} ms | min={min(times):8.2f} ms")


def main():
    parser = argparse.ArgumentParser(description="Benchmark Godot languages vs SpadeScript")
    parser.add_argument("--iters", type=int, default=3, help="Iterations per target")
    parser.add_argument("--loop-n", type=int, default=250000, help="Loop iterations")
    parser.add_argument(
        "--ss-bin",
        type=Path,
        default=Path("/home/root1/SpadeScript/target/release/spadescript"),
    )
    args = parser.parse_args()

    print(f"Running language benchmark (iters={args.iters}, loop_n={args.loop_n})\n")
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        bench_spadescript(args.ss_bin, args.iters, args.loop_n, td)

        gpp = shutil.which("g++")
        if gpp:
            bench_cpp(gpp, args.iters, args.loop_n, td)
        else:
            print("  [SKIP] g++ not found in PATH")

        dotnet = shutil.which("dotnet")
        if dotnet:
            bench_csharp(dotnet, args.iters, args.loop_n, td)
        else:
            print("  [SKIP] dotnet not found in PATH")

        godot_bin = shutil.which("godot") or shutil.which("godot4")
        if godot_bin:
            bench_gdscript(godot_bin, args.iters, args.loop_n, td)
        else:
            print("  [SKIP] godot / godot4 not found in PATH")


if __name__ == "__main__":
    main()
