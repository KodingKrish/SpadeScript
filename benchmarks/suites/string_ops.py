from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var s = [""];
var i = [0];
start_timer<"str">[];
while[i < {n}] then {{
    s = s + "ab";
    i = i + 1;
}};
var l = [len[s]];
var dt = [<timer | "str">];
timer<"str">[clear];
write[f"str_concat|f(dt)|f(l)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
t0 = time.perf_counter()
s = ""
for _ in range({n}):
    s = s + "ab"
l = len(s)
dt = time.perf_counter() - t0
print(f"str_concat|{{dt:.9f}}|{{l}}")
"""


def c_src(n: int) -> str:
    return f"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now_sec(void) {{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}}

int main(void) {{
    size_t n = {n};
    double t0 = now_sec();
    size_t cap = 16, len = 0;
    char *s = malloc(cap);
    s[0] = '\\0';
    for (size_t i = 0; i < n; i++) {{
        if (len + 3 > cap) {{ cap *= 2; s = realloc(s, cap); }}
        s[len++] = 'a'; s[len++] = 'b'; s[len] = '\\0';
    }}
    double dt = now_sec() - t0;
    free(s);
    printf("str_concat|%.9f|%zu\\n", dt, len);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    return f"""
use std::time::Instant;

fn main() {{
    let t0 = Instant::now();
    let mut s = String::new();
    for _ in 0..{n} {{ s.push_str("ab"); }}
    let l = s.len();
    let dt = t0.elapsed().as_secs_f64();
    println!("str_concat|{{dt:.9}}|{{l}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const t0 = now();
let s = "";
for (let i = 0; i < {n}; i++) s = s + "ab";
const l = s.length;
const dt = (now() - t0) / 1000.0;
console.log(`str_concat|${{dt.toFixed(9)}}|${{l}}`);
"""


SUITE = BenchmarkSuite(
    name="string_ops",
    description="Repeated string append and length check",
    category="cross-lang",
    scales={"quick": 1000, "default": 3000, "heavy": 10000},
    unit_label="appends",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
)
