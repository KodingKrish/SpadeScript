from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var items[list] = [];
var i = [0];
start_timer<"list">[];
while[i < {n}] then {{
    items.add[i];
    i = i + 1;
}};
var j = [0];
var total = [0];
while[j < {n}] then {{
    items[j] = (items[j] + j) % 1000;
    total = total + items[j];
    j = j + 1;
}};
var dt = [<timer | "list">];
timer<"list">[clear];
write[f"list_rw|f(dt)|f(total)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
t0 = time.perf_counter()
items = []
for i in range({n}):
    items.append(i)
total = 0
for j in range({n}):
    items[j] = (items[j] + j) % 1000
    total += items[j]
dt = time.perf_counter() - t0
print(f"list_rw|{{dt:.9f}}|{{total}}")
"""


def c_src(n: int) -> str:
    return f"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <time.h>

static double now_sec(void) {{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}}

int main(void) {{
    size_t n = {n};
    double t0 = now_sec();
    size_t cap = 8, len = 0;
    int64_t *items = malloc(cap * sizeof(int64_t));
    for (size_t i = 0; i < n; i++) {{
        if (len == cap) {{ cap *= 2; items = realloc(items, cap * sizeof(int64_t)); }}
        items[len++] = (int64_t)i;
    }}
    int64_t total = 0;
    for (size_t j = 0; j < n; j++) {{
        items[j] = (items[j] + (int64_t)j) % 1000;
        total += items[j];
    }}
    double dt = now_sec() - t0;
    free(items);
    printf("list_rw|%.9f|%lld\\n", dt, (long long)total);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    return f"""
use std::time::Instant;

fn main() {{
    let n: usize = {n};
    let t0 = Instant::now();
    let mut items: Vec<i64> = Vec::new();
    for i in 0..n {{ items.push(i as i64); }}
    let mut total: i64 = 0;
    for j in 0..n {{
        items[j] = (items[j] + j as i64) % 1000;
        total += items[j];
    }}
    let dt = t0.elapsed().as_secs_f64();
    println!("list_rw|{{dt:.9}}|{{total}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const n = {n};
const t0 = now();
const items = [];
for (let i = 0; i < n; i++) items.push(i);
let total = 0;
for (let j = 0; j < n; j++) {{
    items[j] = (items[j] + j) % 1000;
    total += items[j];
}}
const dt = (now() - t0) / 1000.0;
console.log(`list_rw|${{dt.toFixed(9)}}|${{total}}`);
"""


SUITE = BenchmarkSuite(
    name="list_ops",
    description="Dynamic list push, indexed mutate, and sum",
    category="cross-lang",
    scales={"quick": 5000, "default": 20000, "heavy": 50000},
    unit_label="items",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
)
