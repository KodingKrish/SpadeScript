from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var d[dic] = [dic];
var i = [0];
start_timer<"dic">[];
while[i < {n}] then {{
    var k = ["k" + cast[i, str]];
    d[k] = i % 97;
    i = i + 1;
}};
var j = [0];
var total = [0];
while[j < {n}] then {{
    var k2 = ["k" + cast[j, str]];
    total = total + d[k2];
    j = j + 1;
}};
var dt = [<timer | "dic">];
timer<"dic">[clear];
write[f"dic_rw|f(dt)|f(total)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
t0 = time.perf_counter()
d = {{}}
for i in range({n}):
    d[f"k{{i}}"] = i % 97
total = 0
for j in range({n}):
    total += d[f"k{{j}}"]
dt = time.perf_counter() - t0
print(f"dic_rw|{{dt:.9f}}|{{total}}")
"""


def rust_src(n: int) -> str:
    return f"""
use std::collections::HashMap;
use std::time::Instant;

fn main() {{
    let n: i64 = {n};
    let t0 = Instant::now();
    let mut d: HashMap<String, i64> = HashMap::new();
    for i in 0..n {{ d.insert(format!("k{{i}}"), i % 97); }}
    let mut total: i64 = 0;
    for j in 0..n {{ total += d[&format!("k{{j}}")]; }}
    let dt = t0.elapsed().as_secs_f64();
    println!("dic_rw|{{dt:.9}}|{{total}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const n = {n};
const t0 = now();
const d = new Map();
for (let i = 0; i < n; i++) d.set("k" + i, i % 97);
let total = 0;
for (let j = 0; j < n; j++) total += d.get("k" + j);
const dt = (now() - t0) / 1000.0;
console.log(`dic_rw|${{dt.toFixed(9)}}|${{total}}`);
"""


SUITE = BenchmarkSuite(
    name="dic_ops",
    description="Dictionary insert and string-key lookup sum",
    category="cross-lang",
    scales={"quick": 2000, "default": 8000, "heavy": 20000},
    unit_label="keys",
    spade=spade_src,
    python=python_src,
    rust=rust_src,
    node=node_src,
    notes="C skipped (no stdlib hashmap)",
)
