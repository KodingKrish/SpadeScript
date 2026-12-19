#!/usr/bin/env python3
"""
Copy this file (or run: python3 benchmarks/BenchCompare.py --new-suite my_feature)
and remove the leading underscore so BenchCompare auto-discovers it.

Contract: every runtime prints one or more lines formatted as:
    <metric>|<elapsed_seconds>|<exact_parity_value>
Avoid '|' inside <exact_parity_value>.
"""

from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var i = [0];
var acc = [0];
start_timer<"main">[];
while[i < {n}] then {{
    acc = acc + i;
    i = i + 1;
}};
var dt = [<timer | "main">];
timer<"main">[clear];
write[f"main|f(dt)|f(acc)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
t0 = time.perf_counter()
acc = 0
for i in range({n}):
    acc += i
dt = time.perf_counter() - t0
print(f"main|{{dt:.9f}}|{{acc}}")
"""


SUITE = BenchmarkSuite(
    name="my_new_feature",
    description="Describe what this benchmark measures.",
    category="cross-lang",  # or "spadescript"
    scales={"quick": 1000, "default": 10000, "heavy": 50000},
    unit_label="iters",
    spade=spade_src,
    python=python_src,
    # Optional: c=..., rust=..., node=..., verify=...
)
