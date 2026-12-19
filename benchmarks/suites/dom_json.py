from bench_api import BenchmarkSuite


def spade_src(n: int) -> str:
    return f"""
start_timer<"cyc">[];
var cyc = dom.create["div"];
cyc.children = [[cyc]];
var caught = [0];
attempt {{ var _a = dom.text[cyc]; }} handle[e] {{ caught = caught + 1; }};
attempt {{ var _b = dom.html[cyc]; }} handle[e] {{ caught = caught + 1; }};
attempt {{ var _c = dom.query[cyc, "span"]; }} handle[e] {{ caught = caught + 1; }};
attempt {{ var _d = cyc.to_json[]; }} handle[e] {{ caught = caught + 1; }};
var t_cyc = [<timer | "cyc">];
timer<"cyc">[clear];
write[f"dom_cycle_guard|f(t_cyc)|f(caught)"];

start_timer<"dom">[];
var i = [0];
while[i < {n}] then {{
    var node = dom.create["div"];
    var _h = dom.html[node];
    var _t = dom.text[node];
    var _j = node.to_json[];
    i = i + 1;
}};
var t_dom = [<timer | "dom">];
timer<"dom">[clear];
write[f"dom_create_ser|f(t_dom)|f(i)"];
"""


SUITE = BenchmarkSuite(
    name="dom_json",
    description="DOM node create/html/text/to_json & 4 cycle guards",
    category="spadescript",
    scales={"quick": 100, "default": 500, "heavy": 2000},
    unit_label="nodes",
    spade=spade_src,
)
