from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
class Acc[start, self] {{
    define _loadout_ {{
        self.v = start;
    }};
    define step[self, d] {{
        self.v = (self.v + d) % 1000000007;
    }};
    define get_val[self] {{
        return[self.v];
    }};
}};
start_timer<"oop">[];
var a = [Acc[0]];
var i = [0];
while[i < {n}] then {{
    a.step[(i % 7) + 1];
    i = i + 1;
}};
var res = [a.get_val[]];
var dt = [<timer | "oop">];
timer<"oop">[clear];
write[f"oop_method|f(dt)|f(res)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
class Acc:
    def __init__(self, start):
        self.v = start
    def step(self, d):
        self.v = (self.v + d) % 1000000007
    def get_val(self):
        return self.v
t0 = time.perf_counter()
a = Acc(0)
for i in range({n}):
    a.step((i % 7) + 1)
res = a.get_val()
dt = time.perf_counter() - t0
print(f"oop_method|{{dt:.9f}}|{{res}}")
"""


def c_src(n: int) -> str:
    return f"""
#include <stdio.h>
#include <stdint.h>
#include <time.h>

typedef struct {{ int64_t v; }} Acc;
static void acc_step(Acc *self, int64_t d) {{ self->v = (self->v + d) % 1000000007; }}
static int64_t acc_get_val(const Acc *self) {{ return self->v; }}

static double now_sec(void) {{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}}

int main(void) {{
    double t0 = now_sec();
    Acc a = {{0}};
    for (int64_t i = 0; i < {n}; i++) acc_step(&a, (i % 7) + 1);
    int64_t res = acc_get_val(&a);
    double dt = now_sec() - t0;
    printf("oop_method|%.9f|%lld\\n", dt, (long long)res);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    return f"""
use std::time::Instant;
struct Acc {{ v: i64 }}
impl Acc {{
    fn new(start: i64) -> Self {{ Self {{ v: start }} }}
    fn step(&mut self, d: i64) {{ self.v = (self.v + d) % 1000000007; }}
    fn get_val(&self) -> i64 {{ self.v }}
}}
fn main() {{
    let t0 = Instant::now();
    let mut a = Acc::new(0);
    for i in 0..{n}i64 {{ a.step((i % 7) + 1); }}
    let res = a.get_val();
    let dt = t0.elapsed().as_secs_f64();
    println!("oop_method|{{dt:.9}}|{{res}}");
}}
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
class Acc {{
    constructor(start) {{ this.v = start; }}
    step(d) {{ this.v = (this.v + d) % 1000000007; }}
    get_val() {{ return this.v; }}
}}
const t0 = now();
const a = new Acc(0);
for (let i = 0; i < {n}; i++) a.step((i % 7) + 1);
const res = a.get_val();
const dt = (now() - t0) / 1000.0;
console.log(`oop_method|${{dt.toFixed(9)}}|${{res}}`);
"""


SUITE = BenchmarkSuite(
    name="oop_dispatch",
    description="Class instantiation and instance method dispatch",
    category="cross-lang",
    scales={"quick": 5000, "default": 20000, "heavy": 50000},
    unit_label="calls",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
)
