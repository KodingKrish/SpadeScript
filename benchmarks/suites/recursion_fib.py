from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
define fib[k] {{
    if[k <= 1] then {{ return[k]; }};
    return[fib[k - 1] + fib[k - 2]];
}};
start_timer<"fib">[];
var res = [fib[{n}]];
var dt = [<timer | "fib">];
timer<"fib">[clear];
write[f"fib|f(dt)|f(res)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
def fib(k):
    if k <= 1:
        return k
    return fib(k - 1) + fib(k - 2)
t0 = time.perf_counter()
res = fib({n})
dt = time.perf_counter() - t0
print(f"fib|{{dt:.9f}}|{{res}}")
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

static int64_t fib(int64_t k) {{
    if (k <= 1) return k;
    return fib(k - 1) + fib(k - 2);
}}

int main(void) {{
    double t0 = now_sec();
    int64_t res = fib({n});
    double dt = now_sec() - t0;
    printf("fib|%.9f|%lld\\n", dt, (long long)res);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    return f"""
use std::time::Instant;

fn fib(k: i64) -> i64 {{
    if k <= 1 {{ return k; }}
    fib(k - 1) + fib(k - 2)
}}

fn main() {{
    let t0 = Instant::now();
    let res = fib({n});
    let dt = t0.elapsed().as_secs_f64();
    println!("fib|{{dt:.9}}|{{res}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
function fib(k) {{
    if (k <= 1) return k;
    return fib(k - 1) + fib(k - 2);
}}
const t0 = now();
const res = fib({n});
const dt = (now() - t0) / 1000.0;
console.log(`fib|${{dt.toFixed(9)}}|${{res}}`);
"""


SUITE = BenchmarkSuite(
    name="recursion_fib",
    description="Recursive function call overhead (naive fib)",
    category="cross-lang",
    scales={"quick": 18, "default": 22, "heavy": 26},
    unit_label="fib(N)",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
)
