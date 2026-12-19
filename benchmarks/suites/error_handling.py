from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
var ok = [0];
var caught = [0];
var i = [0];
start_timer<"try">[];
while[i < {n}] then {{
    attempt {{
        if[(i % 10) = 0] then {{
            var bad = [1 / 0];
            write[bad];
        }};
        ok = ok + 1;
    }} handle[e] {{
        caught = caught + 1;
    }};
    i = i + 1;
}};
var dt = [<timer | "try">];
timer<"try">[clear];
write[f"attempt_handle|f(dt)|f(ok):f(caught)"];
"""


def python_src(n: int) -> str:
    return f"""
import time
ok = 0
caught = 0
t0 = time.perf_counter()
for i in range({n}):
    try:
        if (i % 10) == 0:
            raise ZeroDivisionError("div0")
        ok += 1
    except Exception:
        caught += 1
dt = time.perf_counter() - t0
print(f"attempt_handle|{{dt:.9f}}|{{ok}}:{{caught}}")
"""


def node_src(n: int) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
let ok = 0, caught = 0;
const t0 = now();
for (let i = 0; i < {n}; i++) {{
    try {{
        if ((i % 10) === 0) throw new Error("div0");
        ok++;
    }} catch (_) {{
        caught++;
    }}
}}
const dt = (now() - t0) / 1000.0;
console.log(`attempt_handle|${{dt.toFixed(9)}}|${{ok}}:${{caught}}`);
"""


SUITE = BenchmarkSuite(
    name="error_handling",
    description="try/catch (attempt/handle) overhead with 10% throw rate",
    category="cross-lang",
    scales={"quick": 1000, "default": 5000, "heavy": 15000},
    unit_label="iters",
    spade=spade_src,
    python=python_src,
    node=node_src,
    notes="C/Rust skipped (no equivalent exception unwinding)",
)
