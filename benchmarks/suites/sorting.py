import random
import subprocess
import tempfile
from pathlib import Path

from bench_api import BenchmarkSuite

ALGOS = ["bubble", "selection", "insertion", "merge", "quick"]
SEED = 20261202

SPADE_SORT_LIB = """
define copy_list[src] {
    var out[list] = [];
    var i = [0];
    var n = [len[src]];
    while[i < n] then {
        out.add[src[i]];
        i = i + 1;
    };
    return[out];
};

define bubble_sort[arr] {
    var n = [len[arr]];
    var i = [0];
    while[i < n] then {
        var j = [0];
        var limit = [n - i - 1];
        while[j < limit] then {
            if[arr[j] > arr[j + 1]] then {
                var tmp = [arr[j]];
                arr[j] = arr[j + 1];
                arr[j + 1] = tmp;
            };
            j = j + 1;
        };
        i = i + 1;
    };
    return[arr];
};

define selection_sort[arr] {
    var n = [len[arr]];
    var i = [0];
    while[i < n] then {
        var min_idx = [i];
        var j = [i + 1];
        while[j < n] then {
            if[arr[j] < arr[min_idx]] then { min_idx = j; };
            j = j + 1;
        };
        if[min_idx != i] then {
            var tmp = [arr[i]];
            arr[i] = arr[min_idx];
            arr[min_idx] = tmp;
        };
        i = i + 1;
    };
    return[arr];
};

define insertion_sort[arr] {
    var n = [len[arr]];
    var i = [1];
    while[i < n] then {
        var key = [arr[i]];
        var j = [i - 1];
        while[j >= 0] then {
            if[arr[j] > key] then {
                arr[j + 1] = arr[j];
                j = j - 1;
            } else {
                break[];
            };
        };
        arr[j + 1] = key;
        i = i + 1;
    };
    return[arr];
};

define slice_list[arr, lo, hi] {
    var out[list] = [];
    var i = [lo];
    while[i < hi] then {
        out.add[arr[i]];
        i = i + 1;
    };
    return[out];
};

define merge_lists[left, right] {
    var res[list] = [];
    var i = [0];
    var j = [0];
    var nl = [len[left]];
    var nr = [len[right]];
    while[i < nl and j < nr] then {
        if[left[i] <= right[j]] then {
            res.add[left[i]];
            i = i + 1;
        } else {
            res.add[right[j]];
            j = j + 1;
        };
    };
    while[i < nl] then { res.add[left[i]]; i = i + 1; };
    while[j < nr] then { res.add[right[j]]; j = j + 1; };
    return[res];
};

define merge_sort[arr] {
    var n = [len[arr]];
    if[n <= 1] then { return[arr]; };
    var mid = [n / 2];
    var left = [merge_sort[slice_list[arr, 0, mid]]];
    var right = [merge_sort[slice_list[arr, mid, n]]];
    return[merge_lists[left, right]];
};

define partition[arr, lo, hi] {
    var mid = [lo + (hi - lo) / 2];
    var mtmp = [arr[mid]];
    arr[mid] = arr[hi];
    arr[hi] = mtmp;
    var pivot = [arr[hi]];
    var i = [lo - 1];
    var j = [lo];
    while[j < hi] then {
        if[arr[j] <= pivot] then {
            i = i + 1;
            var tmp = [arr[i]];
            arr[i] = arr[j];
            arr[j] = tmp;
        };
        j = j + 1;
    };
    var tmp2 = [arr[i + 1]];
    arr[i + 1] = arr[hi];
    arr[hi] = tmp2;
    return[i + 1];
};

define quick_sort_rec[arr, lo, hi] {
    if[lo < hi] then {
        var p = [partition[arr, lo, hi]];
        quick_sort_rec[arr, lo, p - 1];
        quick_sort_rec[arr, p + 1, hi];
    };
    return[arr];
};

define quick_sort[arr] {
    var n = [len[arr]];
    if[n > 1] then { quick_sort_rec[arr, 0, n - 1]; };
    return[arr];
};
"""


def _gen_data(n: int) -> list[int]:
    rng = random.Random(SEED)
    return [rng.randint(-10000, 10000) for _ in range(n)]


def spade_src(n: int) -> str:
    data = _gen_data(n)
    lit = "[" + ", ".join(str(x) for x in data) + "]"
    lines = [
        SPADE_SORT_LIB,
        """
define join_csv[arr] {
    var out = [""];
    var i = [0];
    var n = [len[arr]];
    while[i < n] then {
        if[i > 0] then { out = out + ","; };
        out = out + cast[arr[i], str];
        i = i + 1;
    };
    return[out];
};
""",
        f"var base[list] = {lit};",
    ]
    for alg in ALGOS:
        lines.extend([
            f"var a_{alg} = [copy_list[base]];",
            f'start_timer<"{alg}">[];',
            f"var r_{alg} = [{alg}_sort[a_{alg}]];",
            f'var t_{alg} = [<timer | "{alg}">];',
            f'timer<"{alg}">[clear];',
            f'write[f"{alg}|f(t_{alg})|f(join_csv[r_{alg}])"];',
        ])
    return "\n".join(lines) + "\n"


def python_src(n: int) -> str:
    data = _gen_data(n)
    return f"""
import time
BASE = {data!r}

def bubble(arr):
    n = len(arr)
    for i in range(n):
        for j in range(0, n - i - 1):
            if arr[j] > arr[j + 1]:
                arr[j], arr[j + 1] = arr[j + 1], arr[j]
    return arr

def selection(arr):
    n = len(arr)
    for i in range(n):
        m = i
        for j in range(i + 1, n):
            if arr[j] < arr[m]:
                m = j
        if m != i:
            arr[i], arr[m] = arr[m], arr[i]
    return arr

def insertion(arr):
    for i in range(1, len(arr)):
        key = arr[i]; j = i - 1
        while j >= 0 and arr[j] > key:
            arr[j + 1] = arr[j]; j -= 1
        arr[j + 1] = key
    return arr

def merge_sort(arr):
    if len(arr) <= 1: return arr
    mid = len(arr) // 2
    L, R = merge_sort(arr[:mid]), merge_sort(arr[mid:])
    res = []; i = j = 0
    while i < len(L) and j < len(R):
        if L[i] <= R[j]: res.append(L[i]); i += 1
        else: res.append(R[j]); j += 1
    res.extend(L[i:]); res.extend(R[j:])
    return res

def quick_sort(arr):
    def part(a, lo, hi):
        mid = lo + (hi - lo) // 2
        a[mid], a[hi] = a[hi], a[mid]
        piv = a[hi]; i = lo - 1
        for j in range(lo, hi):
            if a[j] <= piv:
                i += 1; a[i], a[j] = a[j], a[i]
        a[i + 1], a[hi] = a[hi], a[i + 1]
        return i + 1
    def rec(a, lo, hi):
        if lo < hi:
            p = part(a, lo, hi)
            rec(a, lo, p - 1); rec(a, p + 1, hi)
    if len(arr) > 1: rec(arr, 0, len(arr) - 1)
    return arr

for name, fn in [("bubble", bubble), ("selection", selection), ("insertion", insertion), ("merge", merge_sort), ("quick", quick_sort)]:
    a = BASE.copy()
    t0 = time.perf_counter()
    res = fn(a)
    dt = time.perf_counter() - t0
    print(f"{{name}}|{{dt:.9f}}|{{','.join(map(str, res))}}")
"""


def c_src(n: int) -> str:
    data = _gen_data(n)
    c_arr = ", ".join(str(x) for x in data)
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
static void bubble(long long *a, int n) {{
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n - i - 1; j++)
            if (a[j] > a[j + 1]) {{ long long t = a[j]; a[j] = a[j + 1]; a[j + 1] = t; }}
}}
static void selection(long long *a, int n) {{
    for (int i = 0; i < n; i++) {{
        int m = i;
        for (int j = i + 1; j < n; j++) if (a[j] < a[m]) m = j;
        if (m != i) {{ long long t = a[i]; a[i] = a[m]; a[m] = t; }}
    }}
}}
static void insertion(long long *a, int n) {{
    for (int i = 1; i < n; i++) {{
        long long key = a[i]; int j = i - 1;
        while (j >= 0 && a[j] > key) {{ a[j + 1] = a[j]; j--; }}
        a[j + 1] = key;
    }}
}}
static void merge_rec(long long *a, long long *tmp, int lo, int hi) {{
    if (hi - lo <= 1) return;
    int mid = lo + (hi - lo) / 2;
    merge_rec(a, tmp, lo, mid); merge_rec(a, tmp, mid, hi);
    int i = lo, j = mid, k = lo;
    while (i < mid && j < hi) tmp[k++] = (a[i] <= a[j]) ? a[i++] : a[j++];
    while (i < mid) tmp[k++] = a[i++];
    while (j < hi) tmp[k++] = a[j++];
    memcpy(a + lo, tmp + lo, (size_t)(hi - lo) * sizeof(long long));
}}
static void merge_sort(long long *a, int n) {{
    long long *tmp = malloc((size_t)n * sizeof(long long));
    merge_rec(a, tmp, 0, n); free(tmp);
}}
static int part(long long *a, int lo, int hi) {{
    int mid = lo + (hi - lo) / 2;
    long long mt = a[mid]; a[mid] = a[hi]; a[hi] = mt;
    long long piv = a[hi]; int i = lo - 1;
    for (int j = lo; j < hi; j++) if (a[j] <= piv) {{ i++; long long t = a[i]; a[i] = a[j]; a[j] = t; }}
    long long t = a[i + 1]; a[i + 1] = a[hi]; a[hi] = t;
    return i + 1;
}}
static void quick_rec(long long *a, int lo, int hi) {{
    if (lo < hi) {{ int p = part(a, lo, hi); quick_rec(a, lo, p - 1); quick_rec(a, p + 1, hi); }}
}}
static void quick_sort(long long *a, int n) {{ if (n > 1) quick_rec(a, 0, n - 1); }}
static void report(const char *name, const long long *base, int n, void (*fn)(long long *, int)) {{
    long long *a = malloc((size_t)n * sizeof(long long));
    memcpy(a, base, (size_t)n * sizeof(long long));
    double t0 = now_sec(); fn(a, n); double dt = now_sec() - t0;
    printf("%s|%.9f|", name, dt);
    for (int i = 0; i < n; i++) printf("%s%lld", i ? "," : "", a[i]);
    printf("\\n"); free(a);
}}
int main(void) {{
    long long base[{len(data)}] = {{{c_arr}}};
    report("bubble", base, {len(data)}, bubble);
    report("selection", base, {len(data)}, selection);
    report("insertion", base, {len(data)}, insertion);
    report("merge", base, {len(data)}, merge_sort);
    report("quick", base, {len(data)}, quick_sort);
    return 0;
}}
"""


def rust_src(n: int) -> str:
    data = _gen_data(n)
    rs_arr = ", ".join(str(x) for x in data)
    return f"""
use std::time::Instant;
fn bubble(a: &mut [i64]) {{
    let n = a.len();
    for i in 0..n {{ for j in 0..n - i - 1 {{ if a[j] > a[j + 1] {{ a.swap(j, j + 1); }} }} }}
}}
fn selection(a: &mut [i64]) {{
    let n = a.len();
    for i in 0..n {{
        let mut m = i;
        for j in (i + 1)..n {{ if a[j] < a[m] {{ m = j; }} }}
        if m != i {{ a.swap(i, m); }}
    }}
}}
fn insertion(a: &mut [i64]) {{
    for i in 1..a.len() {{
        let key = a[i]; let mut j = i as isize - 1;
        while j >= 0 && a[j as usize] > key {{ a[(j + 1) as usize] = a[j as usize]; j -= 1; }}
        a[(j + 1) as usize] = key;
    }}
}}
fn merge_sort(a: &mut [i64]) {{
    let n = a.len(); if n <= 1 {{ return; }}
    let mid = n / 2;
    let mut left = a[..mid].to_vec(); let mut right = a[mid..].to_vec();
    merge_sort(&mut left); merge_sort(&mut right);
    let (mut i, mut j, mut k) = (0, 0, 0);
    while i < left.len() && j < right.len() {{
        if left[i] <= right[j] {{ a[k] = left[i]; i += 1; }} else {{ a[k] = right[j]; j += 1; }}
        k += 1;
    }}
    while i < left.len() {{ a[k] = left[i]; i += 1; k += 1; }}
    while j < right.len() {{ a[k] = right[j]; j += 1; k += 1; }}
}}
fn quick_rec(a: &mut [i64], lo: isize, hi: isize) {{
    if lo < hi {{
        let mid = lo + (hi - lo) / 2; a.swap(mid as usize, hi as usize);
        let piv = a[hi as usize]; let mut i = lo - 1;
        for j in lo..hi {{ if a[j as usize] <= piv {{ i += 1; a.swap(i as usize, j as usize); }} }}
        a.swap((i + 1) as usize, hi as usize); let p = i + 1;
        quick_rec(a, lo, p - 1); quick_rec(a, p + 1, hi);
    }}
}}
fn quick_sort(a: &mut [i64]) {{ if a.len() > 1 {{ quick_rec(a, 0, a.len() as isize - 1); }} }}
fn main() {{
    let base: Vec<i64> = vec![{rs_arr}];
    let suites: [(&str, fn(&mut [i64])); 5] = [
        ("bubble", bubble), ("selection", selection), ("insertion", insertion), ("merge", merge_sort), ("quick", quick_sort)
    ];
    for (name, f) in suites {{
        let mut a = base.clone(); let t0 = Instant::now(); f(&mut a);
        let dt = t0.elapsed().as_secs_f64();
        let csv: Vec<String> = a.iter().map(|v| v.to_string()).collect();
        println!("{{name}}|{{dt:.9}}|{{}}", csv.join(","));
    }}
}}
"""


def node_src(n: int) -> str:
    data = _gen_data(n)
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const BASE = {data!r};
function bubble(a) {{ for (let i=0;i<a.length;i++) for (let j=0;j<a.length-i-1;j++) if (a[j]>a[j+1]) {{ let t=a[j]; a[j]=a[j+1]; a[j+1]=t; }} return a; }}
function selection(a) {{ for (let i=0;i<a.length;i++) {{ let m=i; for (let j=i+1;j<a.length;j++) if (a[j]<a[m]) m=j; if (m!==i) {{ let t=a[i]; a[i]=a[m]; a[m]=t; }} }} return a; }}
function insertion(a) {{ for (let i=1;i<a.length;i++) {{ let k=a[i], j=i-1; while (j>=0 && a[j]>k) {{ a[j+1]=a[j]; j--; }} a[j+1]=k; }} return a; }}
function merge(a) {{
  if (a.length<=1) return a;
  let mid=(a.length/2)|0, L=merge(a.slice(0,mid)), R=merge(a.slice(mid)), res=[], i=0, j=0;
  while (i<L.length && j<R.length) res.push(L[i]<=R[j]?L[i++]:R[j++]);
  while (i<L.length) res.push(L[i++]); while (j<R.length) res.push(R[j++]); return res;
}}
function quick(a) {{
  function part(lo, hi) {{
    let mid = lo + (((hi - lo) / 2) | 0);
    [a[mid], a[hi]] = [a[hi], a[mid]];
    let piv = a[hi], i = lo - 1;
    for (let j = lo; j < hi; j++) if (a[j] <= piv) {{ i++; [a[i], a[j]] = [a[j], a[i]]; }}
    [a[i+1], a[hi]] = [a[hi], a[i+1]]; return i+1;
  }}
  function rec(lo, hi) {{ if (lo < hi) {{ let p = part(lo, hi); rec(lo, p-1); rec(p+1, hi); }} }}
  rec(0, a.length-1); return a;
}}
for (const [name, fn] of [["bubble",bubble],["selection",selection],["insertion",insertion],["merge",merge],["quick",quick]]) {{
  const a = BASE.slice(); const t0 = now(); const res = fn(a); const dt = (now() - t0) / 1000.0;
  console.log(`${{name}}|${{dt.toFixed(9)}}|${{res.join(",")}}`);
}}
"""


def verify_edge_cases(spade_bin: Path, run_cmd) -> tuple[bool, str]:
    edge_cases = [
        ("empty", []),
        ("single", [42]),
        ("sorted", [1, 2, 3, 4, 5]),
        ("reversed", [5, 4, 3, 2, 1]),
        ("duplicates", [7, 7, 7, 7]),
        ("mixed_neg", [-3, 10, 0, -3, 5, 2, 10, -9]),
    ]
    with tempfile.TemporaryDirectory(prefix="ss_sort_verify_") as tmp:
        tdir = Path(tmp)
        for cname, data in edge_cases:
            lit = "[" + ", ".join(str(x) for x in data) + "]"
            exp = "[" + ", ".join(str(x) for x in sorted(data)) + "]"
            lines = [SPADE_SORT_LIB, f"var base[list] = {lit};"]
            for alg in ALGOS:
                lines.append(f"write[{alg}_sort[copy_list[base]]];")
            ss = tdir / f"{cname}.ss"
            bc = tdir / f"{cname}.ssbc"
            ss.write_text("\n".join(lines) + "\n", encoding="utf-8")

            rc1, out1, err1, _, to1 = run_cmd([str(spade_bin), "run", str(ss), "--vm"], timeout=20)
            rc2, _, err2, _, to2 = run_cmd([str(spade_bin), "compile", str(ss), "-o", str(bc)], timeout=20)
            if rc1 != 0 or to1:
                return False, f"edge '{cname}' VM failed: rc={rc1} {err1.strip()}"
            if rc2 != 0 or to2:
                return False, f"edge '{cname}' compile failed: rc={rc2} {err2.strip()}"
            rc3, out3, err3, _, to3 = run_cmd([str(spade_bin), "run", str(bc)], timeout=20)
            if rc3 != 0 or to3:
                return False, f"edge '{cname}' .ssbc failed: rc={rc3} {err3.strip()}"
            exp_lines = [exp] * len(ALGOS)
            if out1.splitlines() != exp_lines or out3.splitlines() != exp_lines:
                return False, f"edge '{cname}' mismatch: vm={out1.splitlines()} bc={out3.splitlines()} exp={exp_lines}"
    return True, "6 edge cases x 5 algorithms (VM + .ssbc) verified"


SUITE = BenchmarkSuite(
    name="sorting",
    description="Bubble, Selection, Insertion, Merge & Quick Sort + edge-case checks",
    category="cross-lang",
    scales={"quick": 150, "default": 400, "heavy": 800},
    unit_label="ints",
    spade=spade_src,
    python=python_src,
    c=c_src,
    rust=rust_src,
    node=node_src,
    verify=verify_edge_cases,
)
