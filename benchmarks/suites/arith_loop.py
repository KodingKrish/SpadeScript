from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var i = [0];
var acc = [0];
start_timer<"arith">[];
while[i < {n}] then {{
    acc = (acc * 3 + i * 7 + (i % 5)) % 1000000007;
    if[(i % 2) = 0] then {{
        acc = (acc + i) % 1000000007;
    }};
    i = i + 1;
}};
var dt = [<timer | "arith">];
timer<"arith">[clear];
write[f"arith|f(dt)|f(acc)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
t0 = time.perf_counter()
acc = 0
for i in range({n}):
    acc = (acc * 3 + i * 7 + (i % 5)) % 1000000007
    if (i % 2) == 0:
        acc = (acc + i) % 1000000007
dt = time.perf_counter() - t0
print(f"arith|{{dt:.9f}}|{{acc}}")
"""


def c_src(n: int) -> str:
    return f"""
#include <stdio.h>
#include <stdint.h>
#include <time.h>

static double now_sec(void) {{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}}

int main(void) {{
    int64_t acc = 0;
    int64_t n = {n};
    double t0 = now_sec();
    for (int64_t i = 0; i < n; i++) {{
        acc = (acc * 3 + i * 7 + (i % 5)) % 1000000007;
        if ((i % 2) == 0) acc = (acc + i) % 1000000007;
    }}
    double dt = now_sec() - t0;
    printf("arith|%.9f|%lld\\n", dt, (long long)acc);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    return f"""
use std::time::Instant;

fn main() {{
    let n: i64 = {n};
    let mut acc: i64 = 0;
    let t0 = Instant::now();
    for i in 0..n {{
        acc = (acc * 3 + i * 7 + (i % 5)) % 1000000007;
        if (i % 2) == 0 {{
            acc = (acc + i) % 1000000007;
        }}
    }}
    let dt = t0.elapsed().as_secs_f64();
    println!("arith|{{dt:.9}}|{{acc}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const n = {n};
let acc = 0;
const t0 = now();
for (let i = 0; i < n; i++) {{
    acc = (acc * 3 + i * 7 + (i % 5)) % 1000000007;
    if ((i % 2) === 0) acc = (acc + i) % 1000000007;
}}
const dt = (now() - t0) / 1000.0;
console.log(`arith|${{dt.toFixed(9)}}|${{acc}}`);
"""


SUITE = BenchmarkSuite(
    name="arith_loop",
    description="Tight integer arithmetic, modulo, and branch loop",
    category="cross-lang",
    scales={"quick": 25000, "default": 100000, "heavy": 300000},
    unit_label="iters",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
)
