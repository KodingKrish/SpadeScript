#!/usr/bin/env python3
"""
bench_all_languages.py — Full Multi-Language Benchmark & Parity Suite for SpadeScript.

Languages:
  c, cpp, rust, csharp (.NET), go, gdscript (Godot 4), node (V8), java, python, php,
  spade-aot, spade-bc, spade-vm

Workloads:
  - Sort: sort_bubble, sort_insertion, sort_merge, sort_quick
  - Math: math_primes_sieve, math_matrix_mul, math_mandelbrot (float)
  - Game Logic: game_physics_aabb, game_astar_grid, game_ecs_combat

Usage:
  python3 bench_all_languages.py                     # Auto-installs missing runtimes + runs default preset
  python3 bench_all_languages.py --preset quick      # Fast run
  python3 bench_all_languages.py --no-install        # Skip downloading missing runtimes
  python3 bench_all_languages.py --suite game_ecs_combat,math_mandelbrot
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import stat
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

TOOLS_DIR = Path.home() / ".local" / "ss_bench_tools"

ALL_LANGS = [
    "c", "cpp", "rust", "csharp", "go", "node", "java",
    "gdscript", "python", "php", "spade-aot", "spade-bc", "spade-vm",
]

LABELS = {
    "c": "C (gcc -O2)",
    "cpp": "C++ (g++ -O2)",
    "rust": "Rust (rustc -O)",
    "csharp": "C# (.NET)",
    "go": "Go",
    "node": "Node.js (V8)",
    "java": "Java",
    "gdscript": "GDScript (Godot4)",
    "python": "Python 3",
    "php": "PHP",
    "spade-aot": "Spade (Native)",
    "spade-bc": "Spade (.ssbc)",
    "spade-vm": "Spade (VM)",
}

PRESETS = {
    "quick":   {"sort": 160, "sieve": 10000, "mat": 20, "mandel": 32, "phys_e": 35, "phys_t": 60,  "astar_g": 20, "astar_r": 12, "ecs_u": 24, "ecs_t": 60},
    "default": {"sort": 350, "sieve": 40000, "mat": 32, "mandel": 56, "phys_e": 65, "phys_t": 100, "astar_g": 28, "astar_r": 20, "ecs_u": 48, "ecs_t": 120},
    "heavy":   {"sort": 650, "sieve": 90000, "mat": 48, "mandel": 80, "phys_e": 100,"phys_t": 150, "astar_g": 36, "astar_r": 30, "ecs_u": 80, "ecs_t": 200},
}


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src").is_dir():
            return cand
    return cur


ROOT = find_root()


def find_spade_bin(override: str = "") -> Path:
    if override:
        p = Path(override)
        if not p.is_file():
            sys.exit(f"[err] Binary not found: {p}")
        return p
    env_b = os.environ.get("SS_BIN", "")
    if env_b and Path(env_b).is_file():
        return Path(env_b)
    for rel in ("target/release/spadescript", "target/release/spadescript.exe", "target/debug/spadescript"):
        p = ROOT / rel
        if p.is_file():
            return p
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, check=True)
    return ROOT / ("target/release/spadescript.exe" if os.name == "nt" else "target/release/spadescript")


def run_cmd(args: list[str], timeout: float = 45.0, env: dict[str, str] | None = None, cwd: Path | None = None):
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
        return p.returncode, p.stdout, p.stderr, time.perf_counter() - t0, False
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return -1, out, err, time.perf_counter() - t0, True
    except OSError as e:
        return -2, "", str(e), time.perf_counter() - t0, False


# ---------------------------------------------------------------------------
# Automatic user-space toolchain downloader (~/.local/ss_bench_tools)
# ---------------------------------------------------------------------------

def arch_tags() -> tuple[str, str, str]:
    m = platform.machine().lower()
    if m in ("x86_64", "amd64"):
        return "x64", "amd64", "x86_64"
    if m in ("aarch64", "arm64"):
        return "arm64", "arm64", "arm64"
    return "x64", "amd64", "x86_64"


def download_file(url: str, dest: Path, label: str) -> None:
    print(f"  [download] {label}: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "SpadeScript-Bench/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)


def extra_tool_paths() -> list[Path]:
    return [
        Path.home() / ".cargo" / "bin",
        TOOLS_DIR / "node" / "bin",
        TOOLS_DIR / "go" / "bin",
        TOOLS_DIR / "dotnet",
        TOOLS_DIR / "godot",
    ]


def build_env() -> dict[str, str]:
    env = os.environ.copy()
    paths = [str(p) for p in extra_tool_paths() if p.is_dir()]
    if paths:
        env["PATH"] = os.pathsep.join(paths) + os.pathsep + env.get("PATH", "")
    env["DOTNET_ROOT"] = str(TOOLS_DIR / "dotnet") if (TOOLS_DIR / "dotnet").is_dir() else env.get("DOTNET_ROOT", "")
    env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
    env["DOTNET_SKIP_FIRST_TIME_EXPERIENCE"] = "1"
    env["DOTNET_NOLOGO"] = "1"
    return env


def ensure_node(env: dict[str, str]) -> str | None:
    if p := shutil.which("node", path=env.get("PATH")):
        return p
    if sys.platform != "linux":
        return None
    node_arch, _, _ = arch_tags()
    node_dir = TOOLS_DIR / "node"
    try:
        req = urllib.request.Request("https://nodejs.org/dist/index.json", headers={"User-Agent": "SpadeScript-Bench/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            releases = json.loads(r.read().decode("utf-8"))
        lts = next(x["version"] for x in releases if x.get("lts"))
        url = f"https://nodejs.org/dist/{lts}/node-{lts}-linux-{node_arch}.tar.xz"
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / "node.tar.xz"
            download_file(url, arc, f"Node.js {lts}")
            with tarfile.open(arc, "r:xz") as tf:
                tf.extractall(tmp)
            extracted = next(Path(tmp).glob("node-v*-linux-*"))
            if node_dir.exists():
                shutil.rmtree(node_dir)
            shutil.move(str(extracted), str(node_dir))
        return str(node_dir / "bin" / "node")
    except Exception as e:
        print(f"  [warn] Node.js auto-install failed: {e}")
        return None


def ensure_go(env: dict[str, str]) -> str | None:
    if p := shutil.which("go", path=env.get("PATH")):
        return p
    if sys.platform != "linux":
        return None
    _, go_arch, _ = arch_tags()
    go_dir = TOOLS_DIR / "go"
    try:
        req = urllib.request.Request("https://go.dev/dl/?mode=json", headers={"User-Agent": "SpadeScript-Bench/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            rels = json.loads(r.read().decode("utf-8"))
        fname = next(
            f["filename"] for f in rels[0]["files"]
            if f.get("os") == "linux" and f.get("arch") == go_arch and f.get("kind") == "archive"
        )
        url = f"https://go.dev/dl/{fname}"
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            arc = Path(tmp) / fname
            download_file(url, arc, fname)
            with tarfile.open(arc, "r:gz") as tf:
                tf.extractall(tmp)
            if go_dir.exists():
                shutil.rmtree(go_dir)
            shutil.move(str(Path(tmp) / "go"), str(go_dir))
        return str(go_dir / "bin" / "go")
    except Exception as e:
        print(f"  [warn] Go auto-install failed: {e}")
        return None


def ensure_dotnet(env: dict[str, str]) -> str | None:
    if p := shutil.which("dotnet", path=env.get("PATH")):
        return p
    if sys.platform != "linux":
        return None
    dotnet_dir = TOOLS_DIR / "dotnet"
    try:
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "dotnet-install.sh"
            download_file("https://dot.net/v1/dotnet-install.sh", script, ".NET 8 SDK installer")
            script.chmod(script.stat().st_mode | stat.S_IEXEC)
            subprocess.run(
                ["bash", str(script), "--channel", "8.0", "--install-dir", str(dotnet_dir), "--no-path"],
                check=True,
                timeout=300,
            )
        bin_p = dotnet_dir / "dotnet"
        return str(bin_p) if bin_p.is_file() else None
    except Exception as e:
        print(f"  [warn] .NET SDK auto-install failed: {e}")
        return None


def ensure_godot(env: dict[str, str]) -> str | None:
    for cand in ("godot4", "godot"):
        if p := shutil.which(cand, path=env.get("PATH")):
            return p
    if sys.platform != "linux":
        return None
    _, _, gd_arch = arch_tags()
    gd_dir = TOOLS_DIR / "godot"
    try:
        req = urllib.request.Request(
            "https://api.github.com/repos/godotengine/godot/releases/latest",
            headers={"User-Agent": "SpadeScript-Bench/1.0", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            rel = json.loads(r.read().decode("utf-8"))
        asset = next(
            a for a in rel.get("assets", [])
            if f"_linux.{gd_arch}.zip" in a["name"] and "mono" not in a["name"].lower()
        )
        TOOLS_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            zpath = Path(tmp) / asset["name"]
            download_file(asset["browser_download_url"], zpath, f"Godot 4 ({asset['name']})")
            with zipfile.ZipFile(zpath) as zf:
                zf.extractall(tmp)
            exe = next(p for p in Path(tmp).iterdir() if p.is_file() and "Godot_" in p.name and not p.name.endswith(".zip"))
            gd_dir.mkdir(parents=True, exist_ok=True)
            dest = gd_dir / "godot4"
            shutil.move(str(exe), str(dest))
            dest.chmod(dest.stat().st_mode | stat.S_IEXEC)
        return str(dest)
    except Exception as e:
        print(f"  [warn] Godot 4 auto-install failed: {e}")
        return None


def resolve_toolchains(requested: list[str], auto_install: bool) -> tuple[dict[str, str | None], dict[str, str]]:
    env = build_env()
    tools: dict[str, str | None] = {
        "c": shutil.which("gcc", path=env.get("PATH")) or shutil.which("clang", path=env.get("PATH")),
        "cpp": shutil.which("g++", path=env.get("PATH")) or shutil.which("clang++", path=env.get("PATH")),
        "rust": shutil.which("rustc", path=env.get("PATH")),
        "python": sys.executable,
        "php": shutil.which("php", path=env.get("PATH")),
        "java": shutil.which("javac", path=env.get("PATH")),
        "node": shutil.which("node", path=env.get("PATH")),
        "go": shutil.which("go", path=env.get("PATH")),
        "csharp": shutil.which("dotnet", path=env.get("PATH")),
        "gdscript": shutil.which("godot4", path=env.get("PATH")) or shutil.which("godot", path=env.get("PATH")),
    }
    if auto_install:
        if "node" in requested and not tools["node"]:
            tools["node"] = ensure_node(env)
        if "go" in requested and not tools["go"]:
            tools["go"] = ensure_go(env)
        if "csharp" in requested and not tools["csharp"]:
            tools["csharp"] = ensure_dotnet(env)
        if "gdscript" in requested and not tools["gdscript"]:
            tools["gdscript"] = ensure_godot(env)
        env = build_env()
    return tools, env


# ---------------------------------------------------------------------------
# Code Generators (All benchmarks emit: SS_METRIC|<name>|<sec>|<checksum>)
# ---------------------------------------------------------------------------

def gen_spadescript(cfg: dict[str, int]) -> str:
    n_sort = cfg["sort"]
    n_sieve = cfg["sieve"]
    m_mat = cfg["mat"]
    s_man = cfg["mandel"]
    e_phys, t_phys = cfg["phys_e"], cfg["phys_t"]
    g_ast, r_ast = cfg["astar_g"], cfg["astar_r"]
    ecs_u, ecs_t = cfg["ecs_u"], cfg["ecs_t"]
    return f"""
define iabs[v] {{
    if[v < 0] then {{ return[-v]; }};
    return[v];
}};

define imax[a, b] {{
    if[a > b] then {{ return[a]; }};
    return[b];
}};

// --- 1. Sort suite (Lehmer RNG: exact in 53-bit float & 64-bit int) ---
define make_sort_data[n] {{
    var out[list] = [];
    var s = [1234567];
    var i = [0];
    while[i < n] then {{
        s = (s * 48271) % 2147483647;
        out.add[(s % 20001) - 10000];
        i = i + 1;
    }};
    return[out];
}};

define copy_list[src] {{
    var out[list] = [];
    var i = [0];
    while[i < len[src]] then {{
        out.add[src[i]];
        i = i + 1;
    }};
    return[out];
}};

define sort_hash[arr] {{
    var h = [0];
    var i = [0];
    while[i < len[arr]] then {{
        h = (h * 31 + (arr[i] + 10000)) % 1000000007;
        i = i + 1;
    }};
    return[h];
}};

define bubble_sort[arr] {{
    var n = [len[arr]];
    var i = [0];
    while[i < n] then {{
        var j = [0];
        var lim = [n - i - 1];
        while[j < lim] then {{
            if[arr[j] > arr[j + 1]] then {{
                var t = [arr[j]]; arr[j] = arr[j + 1]; arr[j + 1] = t;
            }};
            j = j + 1;
        }};
        i = i + 1;
    }};
    return[arr];
}};

define insertion_sort[arr] {{
    var n = [len[arr]];
    var i = [1];
    while[i < n] then {{
        var key = [arr[i]];
        var j = [i - 1];
        while[j >= 0] then {{
            if[arr[j] > key] then {{ arr[j + 1] = arr[j]; j = j - 1; }} else {{ break[]; }};
        }};
        arr[j + 1] = key;
        i = i + 1;
    }};
    return[arr];
}};

define slice_list[arr, lo, hi] {{
    var out[list] = [];
    var i = [lo];
    while[i < hi] then {{ out.add[arr[i]]; i = i + 1; }};
    return[out];
}};

define merge_sort[arr] {{
    var n = [len[arr]];
    if[n <= 1] then {{ return[arr]; }};
    var mid = [n / 2];
    var L = [merge_sort[slice_list[arr, 0, mid]]];
    var R = [merge_sort[slice_list[arr, mid, n]]];
    var res[list] = [];
    var i = [0]; var j = [0];
    while[i < len[L] and j < len[R]] then {{
        if[L[i] <= R[j]] then {{ res.add[L[i]]; i = i + 1; }} else {{ res.add[R[j]]; j = j + 1; }};
    }};
    while[i < len[L]] then {{ res.add[L[i]]; i = i + 1; }};
    while[j < len[R]] then {{ res.add[R[j]]; j = j + 1; }};
    return[res];
}};

define qpart[arr, lo, hi] {{
    var mid = [lo + (hi - lo) / 2];
    var mt = [arr[mid]]; arr[mid] = arr[hi]; arr[hi] = mt;
    var piv = [arr[hi]];
    var i = [lo - 1];
    var j = [lo];
    while[j < hi] then {{
        if[arr[j] <= piv] then {{
            i = i + 1;
            var t = [arr[i]]; arr[i] = arr[j]; arr[j] = t;
        }};
        j = j + 1;
    }};
    var t2 = [arr[i + 1]]; arr[i + 1] = arr[hi]; arr[hi] = t2;
    return[i + 1];
}};

define qrec[arr, lo, hi] {{
    if[lo < hi] then {{
        var p = [qpart[arr, lo, hi]];
        qrec[arr, lo, p - 1];
        qrec[arr, p + 1, hi];
    }};
    return[arr];
}};

var sbase = [make_sort_data[{n_sort}]];

var sb = [copy_list[sbase]];
start_timer<"t">[];
bubble_sort[sb];
var dt_sb = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|sort_bubble|" + cast[dt_sb, str] + "|" + cast[sort_hash[sb], str]];

var si = [copy_list[sbase]];
start_timer<"t">[];
insertion_sort[si];
var dt_si = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|sort_insertion|" + cast[dt_si, str] + "|" + cast[sort_hash[si], str]];

var sm = [copy_list[sbase]];
start_timer<"t">[];
var sm_out = [merge_sort[sm]];
var dt_sm = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|sort_merge|" + cast[dt_sm, str] + "|" + cast[sort_hash[sm_out], str]];

var sq = [copy_list[sbase]];
start_timer<"t">[];
qrec[sq, 0, len[sq] - 1];
var dt_sq = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|sort_quick|" + cast[dt_sq, str] + "|" + cast[sort_hash[sq], str]];

// --- 2. Math: Sieve of Eratosthenes ---
start_timer<"t">[];
var is_p[list] = [];
var k = [0];
while[k <= {n_sieve}] then {{ is_p.add[1]; k = k + 1; }};
is_p[0] = 0; is_p[1] = 0;
var p = [2];
while[p * p <= {n_sieve}] then {{
    if[is_p[p] = 1] then {{
        var m = [p * p];
        while[m <= {n_sieve}] then {{
            is_p[m] = 0;
            m = m + p;
        }};
    }};
    p = p + 1;
}};
var p_cnt = [0]; var p_sum = [0]; var pi = [2];
while[pi <= {n_sieve}] then {{
    if[is_p[pi] = 1] then {{ p_cnt = p_cnt + 1; p_sum = (p_sum + pi) % 1000000007; }};
    pi = pi + 1;
}};
var dt_sv = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|math_sieve|" + cast[dt_sv, str] + "|" + cast[p_cnt, str] + ":" + cast[p_sum, str]];

// --- 3. Math: Matrix Multiply ---
start_timer<"t">[];
var mm = [{m_mat}];
var ma[list] = []; var mb[list] = [];
var r = [0];
while[r < mm] then {{
    var c = [0];
    while[c < mm] then {{
        ma.add[(r * 17 + c * 31 + 7) % 97];
        mb.add[(r * 13 + c * 29 + 3) % 97];
        c = c + 1;
    }};
    r = r + 1;
}};
var m_acc = [0];
var ri = [0];
while[ri < mm] then {{
    var ci = [0];
    while[ci < mm] then {{
        var cell = [0];
        var ki = [0];
        while[ki < mm] then {{
            cell = cell + ma[ri * mm + ki] * mb[ki * mm + ci];
            ki = ki + 1;
        }};
        m_acc = (m_acc + cell) % 1000000007;
        ci = ci + 1;
    }};
    ri = ri + 1;
}};
var dt_mm = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|math_matmul|" + cast[dt_mm, str] + "|" + cast[m_acc, str]];

// --- 4. Math: Floating-point Mandelbrot ---
start_timer<"t">[];
var ms = [{s_man}];
var ms_f = [cast[ms, float]];
var mb_tot = [0];
var py = [0];
while[py < ms] then {{
    var cy = [-1.5 + cast[py, float] * 3.0 / ms_f];
    var px = [0];
    while[px < ms] then {{
        var cx = [-2.0 + cast[px, float] * 3.0 / ms_f];
        var zx = [0.0]; var zy = [0.0];
        var it = [0];
        while[it < 40 and (zx * zx + zy * zy) <= 4.0] then {{
            var nx = [zx * zx - zy * zy + cx];
            zy = 2.0 * zx * zy + cy;
            zx = nx;
            it = it + 1;
        }};
        mb_tot = mb_tot + it;
        px = px + 1;
    }};
    py = py + 1;
}};
var dt_mb = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|math_mandelbrot|" + cast[dt_mb, str] + "|" + cast[mb_tot, str]];

// --- 5. Game Logic: 2D AABB Physics + Wall Bounce + Damage ---
start_timer<"t">[];
var ex[list] = []; var ey[list] = []; var evx[list] = []; var evy[list] = []; var ehp[list] = [];
var ei = [0];
while[ei < {e_phys}] then {{
    ex.add[((ei * 7919) % 80000) + 10000];
    ey.add[((ei * 6133) % 80000) + 10000];
    evx.add[((ei % 11) - 5) * 90];
    evy.add[((ei % 7) - 3) * 80];
    ehp.add[1000];
    ei = ei + 1;
}};
var ft = [0];
while[ft < {t_phys}] then {{
    var a = [0];
    while[a < {e_phys}] then {{
        ex[a] = ex[a] + evx[a];
        evy[a] = evy[a] + 12;
        ey[a] = ey[a] + evy[a];
        if[ex[a] < 0] then {{ ex[a] = -ex[a]; evx[a] = -evx[a]; }}
        else if[ex[a] > 100000] then {{ ex[a] = 200000 - ex[a]; evx[a] = -evx[a]; }};
        if[ey[a] < 0] then {{ ey[a] = -ey[a]; evy[a] = -evy[a]; }}
        else if[ey[a] > 100000] then {{ ey[a] = 200000 - ey[a]; evy[a] = -evy[a]; }};
        a = a + 1;
    }};
    var u = [0];
    while[u < {e_phys}] then {{
        var v = [u + 1];
        while[v < {e_phys}] then {{
            if[iabs[ex[u] - ex[v]] < 2000 and iabs[ey[u] - ey[v]] < 2000] then {{
                evx[u] = -evx[u]; evx[v] = -evx[v];
                ehp[u] = ehp[u] - 1; ehp[v] = ehp[v] - 1;
            }};
            v = v + 1;
        }};
        u = u + 1;
    }};
    ft = ft + 1;
}};
var ph_chk = [0];
var pk = [0];
while[pk < {e_phys}] then {{
    ph_chk = (ph_chk + iabs[ex[pk]] + iabs[ey[pk]] + ehp[pk]) % 1000000007;
    pk = pk + 1;
}};
var dt_ph = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|game_physics|" + cast[dt_ph, str] + "|" + cast[ph_chk, str]];

// --- 6. Game Logic: Grid Pathfinding (BFS shortest path over obstacle grids) ---
start_timer<"t">[];
var gg = [{g_ast}];
var gtot = [gg * gg];
var ast_chk = [0];
var gr = [0];
while[gr < {r_ast}] then {{
    var walls[list] = []; var dist[list] = [];
    var gy = [0];
    while[gy < gg] then {{
        var gx = [0];
        while[gx < gg] then {{
            var blk = [0];
            if[((gx * 37 + gy * 91 + gr * 13) % 10) < 2] then {{ blk = 1; }};
            walls.add[blk];
            dist.add[-1];
            gx = gx + 1;
        }};
        gy = gy + 1;
    }};
    walls[0] = 0; walls[gtot - 1] = 0;
    var q[list] = [0];
    dist[0] = 0;
    var head = [0];
    var visited = [1];
    while[head < len[q]] then {{
        var cur = [q[head]];
        head = head + 1;
        if[cur = gtot - 1] then {{ break[]; }};
        var cx = [cur % gg];
        var cy = [cur / gg];
        var nd = [dist[cur] + 1];
        if[cx + 1 < gg] then {{
            var ni = [cur + 1];
            if[walls[ni] = 0 and dist[ni] = -1] then {{ dist[ni] = nd; q.add[ni]; visited = visited + 1; }};
        }};
        if[cx - 1 >= 0] then {{
            var ni = [cur - 1];
            if[walls[ni] = 0 and dist[ni] = -1] then {{ dist[ni] = nd; q.add[ni]; visited = visited + 1; }};
        }};
        if[cy + 1 < gg] then {{
            var ni = [cur + gg];
            if[walls[ni] = 0 and dist[ni] = -1] then {{ dist[ni] = nd; q.add[ni]; visited = visited + 1; }};
        }};
        if[cy - 1 >= 0] then {{
            var ni = [cur - gg];
            if[walls[ni] = 0 and dist[ni] = -1] then {{ dist[ni] = nd; q.add[ni]; visited = visited + 1; }};
        }};
    }};
    ast_chk = (ast_chk + dist[gtot - 1] + 100 + visited) % 1000000007;
    gr = gr + 1;
}};
var dt_as = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|game_pathfind|" + cast[dt_as, str] + "|" + cast[ast_chk, str]];

// --- 7. Game Logic: RPG Combat & Cooldown State Machine ---
start_timer<"t">[];
var uhp[list] = []; var uatk[list] = []; var uarm[list] = []; var uteam[list] = []; var ucd[list] = [];
var ui = [0];
while[ui < {ecs_u}] then {{
    uhp.add[200 + (ui % 5) * 40];
    uatk.add[18 + (ui % 7) * 4];
    uarm.add[4 + (ui % 4) * 2];
    uteam.add[ui % 2];
    ucd.add[0];
    ui = ui + 1;
}};
var tot_dmg = [0];
var ct = [0];
while[ct < {ecs_t}] then {{
    var i = [0];
    while[i < {ecs_u}] then {{
        if[uhp[i] > 0] then {{
            if[ucd[i] = 0] then {{
                var best_idx = [-1];
                var best_hp = [999999];
                var j = [0];
                while[j < {ecs_u}] then {{
                    if[uhp[j] > 0 and uteam[j] != uteam[i] and uhp[j] < best_hp] then {{
                        best_hp = uhp[j];
                        best_idx = j;
                    }};
                    j = j + 1;
                }};
                if[best_idx >= 0] then {{
                    var dmg = [imax[1, uatk[i] - uarm[best_idx]]];
                    if[((ct + i) % 5) = 0] then {{ dmg = dmg * 2; }};
                    if[dmg > uhp[best_idx]] then {{ dmg = uhp[best_idx]; }};
                    uhp[best_idx] = uhp[best_idx] - dmg;
                    tot_dmg = tot_dmg + dmg;
                    ucd[i] = 2;
                }};
            }} else {{
                ucd[i] = ucd[i] - 1;
            }};
        }};
        i = i + 1;
    }};
    ct = ct + 1;
}};
var hp_rem = [0];
var hi = [0];
while[hi < {ecs_u}] then {{ hp_rem = hp_rem + uhp[hi]; hi = hi + 1; }};
var ecs_chk = [(tot_dmg * 131 + hp_rem) % 1000000007];
var dt_ec = [<timer | "t">]; timer<"t">[clear];
write["SS_METRIC|game_combat|" + cast[dt_ec, str] + "|" + cast[ecs_chk, str]];
"""


def gen_python(cfg: dict[str, int]) -> str:
    return f"""
import time

def make_sort_data(n):
    out, s = [], 1234567
    for _ in range(n):
        s = (s * 48271) % 2147483647
        out.append((s % 20001) - 10000)
    return out

def sort_hash(arr):
    h = 0
    for x in arr:
        h = (h * 31 + (x + 10000)) % 1000000007
    return h

def bubble_sort(arr):
    n = len(arr)
    for i in range(n):
        for j in range(n - i - 1):
            if arr[j] > arr[j + 1]:
                arr[j], arr[j + 1] = arr[j + 1], arr[j]

def insertion_sort(arr):
    for i in range(1, len(arr)):
        k = arr[i]; j = i - 1
        while j >= 0 and arr[j] > k:
            arr[j + 1] = arr[j]; j -= 1
        arr[j + 1] = k

def merge_sort(arr):
    if len(arr) <= 1: return arr
    m = len(arr) // 2
    L, R = merge_sort(arr[:m]), merge_sort(arr[m:])
    res = []; i = j = 0
    while i < len(L) and j < len(R):
        if L[i] <= R[j]: res.append(L[i]); i += 1
        else: res.append(R[j]); j += 1
    res.extend(L[i:]); res.extend(R[j:])
    return res

def quick_sort(arr):
    def qpart(a, lo, hi):
        mid = lo + (hi - lo) // 2
        a[mid], a[hi] = a[hi], a[mid]
        piv = a[hi]; i = lo - 1
        for j in range(lo, hi):
            if a[j] <= piv: i += 1; a[i], a[j] = a[j], a[i]
        a[i + 1], a[hi] = a[hi], a[i + 1]
        return i + 1
    def qrec(a, lo, hi):
        if lo < hi:
            p = qpart(a, lo, hi); qrec(a, lo, p - 1); qrec(a, p + 1, hi)
    qrec(arr, 0, len(arr) - 1)

sbase = make_sort_data({cfg['sort']})
for name, fn, ret in [("sort_bubble", bubble_sort, False), ("sort_insertion", insertion_sort, False), ("sort_merge", merge_sort, True), ("sort_quick", quick_sort, False)]:
    a = sbase.copy()
    t0 = time.perf_counter()
    res = fn(a) if ret else (fn(a) or a)
    dt = time.perf_counter() - t0
    print(f"SS_METRIC|{{name}}|{{dt:.9f}}|{{sort_hash(res)}}")

# Sieve
t0 = time.perf_counter()
N = {cfg['sieve']}
is_p = [1] * (N + 1); is_p[0] = is_p[1] = 0
p = 2
while p * p <= N:
    if is_p[p]:
        for m in range(p * p, N + 1, p): is_p[m] = 0
    p += 1
p_cnt = sum(is_p[2:])
p_sum = 0
for i in range(2, N + 1):
    if is_p[i]: p_sum = (p_sum + i) % 1000000007
print(f"SS_METRIC|math_sieve|{{time.perf_counter()-t0:.9f}}|{{p_cnt}}:{{p_sum}}")

# Matmul
t0 = time.perf_counter()
mm = {cfg['mat']}
ma = [(r * 17 + c * 31 + 7) % 97 for r in range(mm) for c in range(mm)]
mb = [(r * 13 + c * 29 + 3) % 97 for r in range(mm) for c in range(mm)]
m_acc = 0
for ri in range(mm):
    for ci in range(mm):
        cell = 0
        for ki in range(mm): cell += ma[ri * mm + ki] * mb[ki * mm + ci]
        m_acc = (m_acc + cell) % 1000000007
print(f"SS_METRIC|math_matmul|{{time.perf_counter()-t0:.9f}}|{{m_acc}}")

# Mandelbrot
t0 = time.perf_counter()
ms = {cfg['mandel']}; ms_f = float(ms); mb_tot = 0
for py in range(ms):
    cy = -1.5 + py * 3.0 / ms_f
    for px in range(ms):
        cx = -2.0 + px * 3.0 / ms_f
        zx = zy = 0.0; it = 0
        while it < 40 and (zx * zx + zy * zy) <= 4.0:
            zx, zy = zx * zx - zy * zy + cx, 2.0 * zx * zy + cy
            it += 1
        mb_tot += it
print(f"SS_METRIC|math_mandelbrot|{{time.perf_counter()-t0:.9f}}|{{mb_tot}}")

# Physics
t0 = time.perf_counter()
E, T = {cfg['phys_e']}, {cfg['phys_t']}
ex = [((i * 7919) % 80000) + 10000 for i in range(E)]
ey = [((i * 6133) % 80000) + 10000 for i in range(E)]
evx = [((i % 11) - 5) * 90 for i in range(E)]
evy = [((i % 7) - 3) * 80 for i in range(E)]
ehp = [1000] * E
for _ in range(T):
    for a in range(E):
        ex[a] += evx[a]; evy[a] += 12; ey[a] += evy[a]
        if ex[a] < 0: ex[a] = -ex[a]; evx[a] = -evx[a]
        elif ex[a] > 100000: ex[a] = 200000 - ex[a]; evx[a] = -evx[a]
        if ey[a] < 0: ey[a] = -ey[a]; evy[a] = -evy[a]
        elif ey[a] > 100000: ey[a] = 200000 - ey[a]; evy[a] = -evy[a]
    for u in range(E):
        for v in range(u + 1, E):
            if abs(ex[u] - ex[v]) < 2000 and abs(ey[u] - ey[v]) < 2000:
                evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u] -= 1; ehp[v] -= 1
ph_chk = sum(abs(ex[i]) + abs(ey[i]) + ehp[i] for i in range(E)) % 1000000007
print(f"SS_METRIC|game_physics|{{time.perf_counter()-t0:.9f}}|{{ph_chk}}")

# Pathfind
t0 = time.perf_counter()
gg, R = {cfg['astar_g']}, {cfg['astar_r']}; gtot = gg * gg; ast_chk = 0
for gr in range(R):
    walls = [1 if ((gx * 37 + gy * 91 + gr * 13) % 10) < 2 else 0 for gy in range(gg) for gx in range(gg)]
    walls[0] = walls[gtot - 1] = 0
    dist = [-1] * gtot; dist[0] = 0; q = [0]; head = 0; vis = 1
    while head < len(q):
        cur = q[head]; head += 1
        if cur == gtot - 1: break
        cx, cy = cur % gg, cur // gg; nd = dist[cur] + 1
        if cx + 1 < gg and walls[cur + 1] == 0 and dist[cur + 1] == -1: dist[cur + 1] = nd; q.append(cur + 1); vis += 1
        if cx - 1 >= 0 and walls[cur - 1] == 0 and dist[cur - 1] == -1: dist[cur - 1] = nd; q.append(cur - 1); vis += 1
        if cy + 1 < gg and walls[cur + gg] == 0 and dist[cur + gg] == -1: dist[cur + gg] = nd; q.append(cur + gg); vis += 1
        if cy - 1 >= 0 and walls[cur - gg] == 0 and dist[cur - gg] == -1: dist[cur - gg] = nd; q.append(cur - gg); vis += 1
    ast_chk = (ast_chk + dist[gtot - 1] + 100 + vis) % 1000000007
print(f"SS_METRIC|game_pathfind|{{time.perf_counter()-t0:.9f}}|{{ast_chk}}")

# Combat
t0 = time.perf_counter()
U, CT = {cfg['ecs_u']}, {cfg['ecs_t']}
uhp = [200 + (i % 5) * 40 for i in range(U)]
uatk = [18 + (i % 7) * 4 for i in range(U)]
uarm = [4 + (i % 4) * 2 for i in range(U)]
uteam = [i % 2 for i in range(U)]
ucd = [0] * U
tot_dmg = 0
for ct in range(CT):
    for i in range(U):
        if uhp[i] > 0:
            if ucd[i] == 0:
                best_idx = -1; best_hp = 999999
                for j in range(U):
                    if uhp[j] > 0 and uteam[j] != uteam[i] and uhp[j] < best_hp:
                        best_hp = uhp[j]; best_idx = j
                if best_idx >= 0:
                    dmg = max(1, uatk[i] - uarm[best_idx])
                    if ((ct + i) % 5) == 0: dmg *= 2
                    if dmg > uhp[best_idx]: dmg = uhp[best_idx]
                    uhp[best_idx] -= dmg; tot_dmg += dmg; ucd[i] = 2
            else:
                ucd[i] -= 1
ecs_chk = (tot_dmg * 131 + sum(uhp)) % 1000000007
print(f"SS_METRIC|game_combat|{{time.perf_counter()-t0:.9f}}|{{ecs_chk}}")
"""


def gen_c(cfg: dict[str, int]) -> str:
    return f"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>

static double now_sec(void) {{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}}
static inline int64_t iabs64(int64_t x) {{ return x < 0 ? -x : x; }}
static int64_t sort_hash(const int64_t *a, int n) {{
    int64_t h = 0;
    for (int i = 0; i < n; i++) h = (h * 31 + (a[i] + 10000)) % 1000000007;
    return h;
}}
static void bubble(int64_t *a, int n) {{
    for (int i = 0; i < n; i++)
        for (int j = 0; j < n - i - 1; j++)
            if (a[j] > a[j + 1]) {{ int64_t t = a[j]; a[j] = a[j + 1]; a[j + 1] = t; }}
}}
static void insertion(int64_t *a, int n) {{
    for (int i = 1; i < n; i++) {{
        int64_t k = a[i]; int j = i - 1;
        while (j >= 0 && a[j] > k) {{ a[j + 1] = a[j]; j--; }}
        a[j + 1] = k;
    }}
}}
static void mrec(int64_t *a, int64_t *tmp, int lo, int hi) {{
    if (hi - lo <= 1) return;
    int mid = lo + (hi - lo) / 2;
    mrec(a, tmp, lo, mid); mrec(a, tmp, mid, hi);
    int i = lo, j = mid, k = lo;
    while (i < mid && j < hi) tmp[k++] = (a[i] <= a[j]) ? a[i++] : a[j++];
    while (i < mid) tmp[k++] = a[i++];
    while (j < hi) tmp[k++] = a[j++];
    memcpy(a + lo, tmp + lo, (size_t)(hi - lo) * sizeof(int64_t));
}}
static void merge_sort(int64_t *a, int n) {{
    int64_t *tmp = (int64_t *)malloc((size_t)n * sizeof(int64_t));
    mrec(a, tmp, 0, n); free(tmp);
}}
static int qpart(int64_t *a, int lo, int hi) {{
    int mid = lo + (hi - lo) / 2;
    int64_t mt = a[mid]; a[mid] = a[hi]; a[hi] = mt;
    int64_t piv = a[hi]; int i = lo - 1;
    for (int j = lo; j < hi; j++) if (a[j] <= piv) {{ i++; int64_t t = a[i]; a[i] = a[j]; a[j] = t; }}
    int64_t t = a[i + 1]; a[i + 1] = a[hi]; a[hi] = t;
    return i + 1;
}}
static void qrec(int64_t *a, int lo, int hi) {{
    if (lo < hi) {{ int p = qpart(a, lo, hi); qrec(a, lo, p - 1); qrec(a, p + 1, hi); }}
}}
static void quick_sort(int64_t *a, int n) {{ if (n > 1) qrec(a, 0, n - 1); }}

int main(void) {{
    int nsort = {cfg['sort']};
    int64_t *sbase = (int64_t *)malloc((size_t)nsort * sizeof(int64_t));
    int64_t *buf = (int64_t *)malloc((size_t)nsort * sizeof(int64_t));
    int64_t sv = 1234567;
    for (int i = 0; i < nsort; i++) {{ sv = (sv * 48271LL) % 2147483647LL; sbase[i] = (sv % 20001) - 10000; }}

    double t0;
    memcpy(buf, sbase, (size_t)nsort * sizeof(int64_t));
    t0 = now_sec(); bubble(buf, nsort);
    printf("SS_METRIC|sort_bubble|%.9f|%lld\\n", now_sec() - t0, (long long)sort_hash(buf, nsort));

    memcpy(buf, sbase, (size_t)nsort * sizeof(int64_t));
    t0 = now_sec(); insertion(buf, nsort);
    printf("SS_METRIC|sort_insertion|%.9f|%lld\\n", now_sec() - t0, (long long)sort_hash(buf, nsort));

    memcpy(buf, sbase, (size_t)nsort * sizeof(int64_t));
    t0 = now_sec(); merge_sort(buf, nsort);
    printf("SS_METRIC|sort_merge|%.9f|%lld\\n", now_sec() - t0, (long long)sort_hash(buf, nsort));

    memcpy(buf, sbase, (size_t)nsort * sizeof(int64_t));
    t0 = now_sec(); quick_sort(buf, nsort);
    printf("SS_METRIC|sort_quick|%.9f|%lld\\n", now_sec() - t0, (long long)sort_hash(buf, nsort));
    free(sbase); free(buf);

    // Sieve
    t0 = now_sec();
    int ns = {cfg['sieve']};
    uint8_t *isp = (uint8_t *)malloc((size_t)(ns + 1));
    memset(isp, 1, (size_t)(ns + 1)); isp[0] = isp[1] = 0;
    for (int p = 2; p * p <= ns; p++) if (isp[p]) for (int m = p * p; m <= ns; m += p) isp[m] = 0;
    int64_t pcnt = 0, psum = 0;
    for (int i = 2; i <= ns; i++) if (isp[i]) {{ pcnt++; psum = (psum + i) % 1000000007; }}
    free(isp);
    printf("SS_METRIC|math_sieve|%.9f|%lld:%lld\\n", now_sec() - t0, (long long)pcnt, (long long)psum);

    // Matmul
    t0 = now_sec();
    int mm = {cfg['mat']};
    int64_t *ma = (int64_t *)malloc((size_t)(mm * mm) * sizeof(int64_t));
    int64_t *mb = (int64_t *)malloc((size_t)(mm * mm) * sizeof(int64_t));
    for (int r = 0; r < mm; r++) for (int c = 0; c < mm; c++) {{
        ma[r * mm + c] = (r * 17 + c * 31 + 7) % 97;
        mb[r * mm + c] = (r * 13 + c * 29 + 3) % 97;
    }}
    int64_t macc = 0;
    for (int ri = 0; ri < mm; ri++) for (int ci = 0; ci < mm; ci++) {{
        int64_t cell = 0;
        for (int ki = 0; ki < mm; ki++) cell += ma[ri * mm + ki] * mb[ki * mm + ci];
        macc = (macc + cell) % 1000000007;
    }}
    free(ma); free(mb);
    printf("SS_METRIC|math_matmul|%.9f|%lld\\n", now_sec() - t0, (long long)macc);

    // Mandelbrot
    t0 = now_sec();
    int ms = {cfg['mandel']}; double msf = (double)ms; int64_t mbtot = 0;
    for (int py = 0; py < ms; py++) {{
        double cy = -1.5 + (double)py * 3.0 / msf;
        for (int px = 0; px < ms; px++) {{
            double cx = -2.0 + (double)px * 3.0 / msf, zx = 0.0, zy = 0.0;
            int it = 0;
            while (it < 40 && (zx * zx + zy * zy) <= 4.0) {{
                double nx = zx * zx - zy * zy + cx;
                zy = 2.0 * zx * zy + cy; zx = nx; it++;
            }}
            mbtot += it;
        }}
    }}
    printf("SS_METRIC|math_mandelbrot|%.9f|%lld\\n", now_sec() - t0, (long long)mbtot);

    // Physics
    t0 = now_sec();
    int E = {cfg['phys_e']}, T = {cfg['phys_t']};
    int64_t *ex = (int64_t *)malloc((size_t)E * 8); int64_t *ey = (int64_t *)malloc((size_t)E * 8); int64_t *evx = (int64_t *)malloc((size_t)E * 8); int64_t *evy = (int64_t *)malloc((size_t)E * 8); int64_t *ehp = (int64_t *)malloc((size_t)E * 8);
    for (int i = 0; i < E; i++) {{
        ex[i] = ((i * 7919) % 80000) + 10000; ey[i] = ((i * 6133) % 80000) + 10000;
        evx[i] = ((i % 11) - 5) * 90; evy[i] = ((i % 7) - 3) * 80; ehp[i] = 1000;
    }}
    for (int ft = 0; ft < T; ft++) {{
        for (int a = 0; a < E; a++) {{
            ex[a] += evx[a]; evy[a] += 12; ey[a] += evy[a];
            if (ex[a] < 0) {{ ex[a] = -ex[a]; evx[a] = -evx[a]; }} else if (ex[a] > 100000) {{ ex[a] = 200000 - ex[a]; evx[a] = -evx[a]; }}
            if (ey[a] < 0) {{ ey[a] = -ey[a]; evy[a] = -evy[a]; }} else if (ey[a] > 100000) {{ ey[a] = 200000 - ey[a]; evy[a] = -evy[a]; }}
        }}
        for (int u = 0; u < E; u++) for (int v = u + 1; v < E; v++) {{
            if (iabs64(ex[u] - ex[v]) < 2000 && iabs64(ey[u] - ey[v]) < 2000) {{
                evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u]--; ehp[v]--;
            }}
        }}
    }}
    int64_t ph_chk = 0;
    for (int i = 0; i < E; i++) ph_chk = (ph_chk + iabs64(ex[i]) + iabs64(ey[i]) + ehp[i]) % 1000000007;
    free(ex); free(ey); free(evx); free(evy); free(ehp);
    printf("SS_METRIC|game_physics|%.9f|%lld\\n", now_sec() - t0, (long long)ph_chk);

    // Pathfind
    t0 = now_sec();
    int gg = {cfg['astar_g']}, R = {cfg['astar_r']}, gtot = gg * gg;
    uint8_t *walls = (uint8_t *)malloc((size_t)gtot);
    int *dist = (int *)malloc((size_t)gtot * sizeof(int));
    int *q = (int *)malloc((size_t)gtot * sizeof(int));
    int64_t ast_chk = 0;
    for (int gr = 0; gr < R; gr++) {{
        for (int gy = 0; gy < gg; gy++) for (int gx = 0; gx < gg; gx++) {{
            walls[gy * gg + gx] = (((gx * 37 + gy * 91 + gr * 13) % 10) < 2) ? 1 : 0;
            dist[gy * gg + gx] = -1;
        }}
        walls[0] = walls[gtot - 1] = 0;
        dist[0] = 0; q[0] = 0; int head = 0, tail = 1, vis = 1;
        while (head < tail) {{
            int cur = q[head++]; if (cur == gtot - 1) break;
            int cx = cur % gg, cy = cur / gg, nd = dist[cur] + 1;
            if (cx + 1 < gg && !walls[cur + 1] && dist[cur + 1] == -1) {{ dist[cur + 1] = nd; q[tail++] = cur + 1; vis++; }}
            if (cx - 1 >= 0 && !walls[cur - 1] && dist[cur - 1] == -1) {{ dist[cur - 1] = nd; q[tail++] = cur - 1; vis++; }}
            if (cy + 1 < gg && !walls[cur + gg] && dist[cur + gg] == -1) {{ dist[cur + gg] = nd; q[tail++] = cur + gg; vis++; }}
            if (cy - 1 >= 0 && !walls[cur - gg] && dist[cur - gg] == -1) {{ dist[cur - gg] = nd; q[tail++] = cur - gg; vis++; }}
        }}
        ast_chk = (ast_chk + dist[gtot - 1] + 100 + vis) % 1000000007;
    }}
    free(walls); free(dist); free(q);
    printf("SS_METRIC|game_pathfind|%.9f|%lld\\n", now_sec() - t0, (long long)ast_chk);

    // Combat
    t0 = now_sec();
    int U = {cfg['ecs_u']}, CT = {cfg['ecs_t']};
    int64_t *uhp = (int64_t *)malloc((size_t)U * 8); int64_t *uatk = (int64_t *)malloc((size_t)U * 8); int64_t *uarm = (int64_t *)malloc((size_t)U * 8); int64_t *uteam = (int64_t *)malloc((size_t)U * 8); int64_t *ucd = (int64_t *)malloc((size_t)U * 8);
    for (int i = 0; i < U; i++) {{
        uhp[i] = 200 + (i % 5) * 40; uatk[i] = 18 + (i % 7) * 4;
        uarm[i] = 4 + (i % 4) * 2; uteam[i] = i % 2; ucd[i] = 0;
    }}
    int64_t tot_dmg = 0;
    for (int ct = 0; ct < CT; ct++) {{
        for (int i = 0; i < U; i++) if (uhp[i] > 0) {{
            if (ucd[i] == 0) {{
                int bidx = -1; int64_t bhp = 999999;
                for (int j = 0; j < U; j++) if (uhp[j] > 0 && uteam[j] != uteam[i] && uhp[j] < bhp) {{ bhp = uhp[j]; bidx = j; }}
                if (bidx >= 0) {{
                    int64_t dmg = uatk[i] - uarm[bidx]; if (dmg < 1) dmg = 1;
                    if (((ct + i) % 5) == 0) dmg *= 2;
                    if (dmg > uhp[bidx]) dmg = uhp[bidx];
                    uhp[bidx] -= dmg; tot_dmg += dmg; ucd[i] = 2;
                }}
            }} else ucd[i]--;
        }}
    }}
    int64_t hprem = 0; for (int i = 0; i < U; i++) hprem += uhp[i];
    free(uhp); free(uatk); free(uarm); free(uteam); free(ucd);
    printf("SS_METRIC|game_combat|%.9f|%lld\\n", now_sec() - t0, (long long)((tot_dmg * 131 + hprem) % 1000000007));
    return 0;
}}
"""


def gen_cpp(cfg: dict[str, int]) -> str:
    return gen_c(cfg)


def gen_rust(cfg: dict[str, int]) -> str:
    return f"""
use std::time::Instant;

fn sort_hash(a: &[i64]) -> i64 {{
    let mut h = 0i64;
    for &x in a {{ h = (h * 31 + (x + 10000)) % 1000000007; }}
    h
}}
fn bubble(a: &mut [i64]) {{
    let n = a.len();
    for i in 0..n {{ for j in 0..n - i - 1 {{ if a[j] > a[j + 1] {{ a.swap(j, j + 1); }} }} }}
}}
fn insertion(a: &mut [i64]) {{
    for i in 1..a.len() {{
        let k = a[i]; let mut j = i as isize - 1;
        while j >= 0 && a[j as usize] > k {{ a[(j + 1) as usize] = a[j as usize]; j -= 1; }}
        a[(j + 1) as usize] = k;
    }}
}}
fn merge_sort(a: &mut [i64]) {{
    let n = a.len(); if n <= 1 {{ return; }}
    let mid = n / 2;
    let mut l = a[..mid].to_vec(); let mut r = a[mid..].to_vec();
    merge_sort(&mut l); merge_sort(&mut r);
    let (mut i, mut j, mut k) = (0, 0, 0);
    while i < l.len() && j < r.len() {{
        if l[i] <= r[j] {{ a[k] = l[i]; i += 1; }} else {{ a[k] = r[j]; j += 1; }}
        k += 1;
    }}
    while i < l.len() {{ a[k] = l[i]; i += 1; k += 1; }}
    while j < r.len() {{ a[k] = r[j]; j += 1; k += 1; }}
}}
fn qrec(a: &mut [i64], lo: isize, hi: isize) {{
    if lo < hi {{
        let mid = lo + (hi - lo) / 2;
        a.swap(mid as usize, hi as usize);
        let piv = a[hi as usize]; let mut i = lo - 1;
        for j in lo..hi {{ if a[j as usize] <= piv {{ i += 1; a.swap(i as usize, j as usize); }} }}
        a.swap((i + 1) as usize, hi as usize);
        let p = i + 1; qrec(a, lo, p - 1); qrec(a, p + 1, hi);
    }}
}}
fn quick(a: &mut [i64]) {{ if a.len() > 1 {{ qrec(a, 0, a.len() as isize - 1); }} }}

fn main() {{
    let nsort = {cfg['sort']};
    let mut sbase = Vec::with_capacity(nsort);
    let mut sv: i64 = 1234567;
    for _ in 0..nsort {{ sv = (sv * 48271) % 2147483647; sbase.push((sv % 20001) - 10000); }}

    for (name, f) in [("sort_bubble", bubble as fn(&mut [i64])), ("sort_insertion", insertion), ("sort_merge", merge_sort), ("sort_quick", quick)] {{
        let mut a = sbase.clone(); let t0 = Instant::now(); f(&mut a);
        println!("SS_METRIC|{{name}}|{{:.9}}|{{}}", t0.elapsed().as_secs_f64(), sort_hash(&a));
    }}

    let t0 = Instant::now();
    let ns = {cfg['sieve']};
    let mut isp = vec![1u8; ns + 1]; isp[0] = 0; isp[1] = 0;
    let mut p = 2usize;
    while p * p <= ns {{ if isp[p] == 1 {{ let mut m = p * p; while m <= ns {{ isp[m] = 0; m += p; }} }} p += 1; }}
    let (mut pcnt, mut psum) = (0i64, 0i64);
    for i in 2..=ns {{ if isp[i] == 1 {{ pcnt += 1; psum = (psum + i as i64) % 1000000007; }} }}
    println!("SS_METRIC|math_sieve|{{:.9}}|{{pcnt}}:{{psum}}", t0.elapsed().as_secs_f64());

    let t0 = Instant::now();
    let mm = {cfg['mat']};
    let mut ma = Vec::with_capacity(mm * mm); let mut mb = Vec::with_capacity(mm * mm);
    for r in 0..mm {{ for c in 0..mm {{
        ma.push(((r * 17 + c * 31 + 7) % 97) as i64);
        mb.push(((r * 13 + c * 29 + 3) % 97) as i64);
    }} }}
    let mut macc = 0i64;
    for ri in 0..mm {{ for ci in 0..mm {{
        let mut cell = 0i64;
        for ki in 0..mm {{ cell += ma[ri * mm + ki] * mb[ki * mm + ci]; }}
        macc = (macc + cell) % 1000000007;
    }} }}
    println!("SS_METRIC|math_matmul|{{:.9}}|{{macc}}", t0.elapsed().as_secs_f64());

    let t0 = Instant::now();
    let ms = {cfg['mandel']}; let msf = ms as f64; let mut mbtot = 0i64;
    for py in 0..ms {{
        let cy = -1.5 + (py as f64) * 3.0 / msf;
        for px in 0..ms {{
            let cx = -2.0 + (px as f64) * 3.0 / msf;
            let (mut zx, mut zy, mut it) = (0.0f64, 0.0f64, 0i64);
            while it < 40 && (zx * zx + zy * zy) <= 4.0 {{
                let nx = zx * zx - zy * zy + cx; zy = 2.0 * zx * zy + cy; zx = nx; it += 1;
            }}
            mbtot += it;
        }}
    }}
    println!("SS_METRIC|math_mandelbrot|{{:.9}}|{{mbtot}}", t0.elapsed().as_secs_f64());

    let t0 = Instant::now();
    let (e_cnt, t_cnt) = ({cfg['phys_e']}, {cfg['phys_t']});
    let mut ex = vec![0i64; e_cnt]; let mut ey = vec![0i64; e_cnt];
    let mut evx = vec![0i64; e_cnt]; let mut evy = vec![0i64; e_cnt]; let mut ehp = vec![1000i64; e_cnt];
    for i in 0..e_cnt {{
        ex[i] = ((i as i64 * 7919) % 80000) + 10000; ey[i] = ((i as i64 * 6133) % 80000) + 10000;
        evx[i] = ((i as i64 % 11) - 5) * 90; evy[i] = ((i as i64 % 7) - 3) * 80;
    }}
    for _ in 0..t_cnt {{
        for a in 0..e_cnt {{
            ex[a] += evx[a]; evy[a] += 12; ey[a] += evy[a];
            if ex[a] < 0 {{ ex[a] = -ex[a]; evx[a] = -evx[a]; }} else if ex[a] > 100000 {{ ex[a] = 200000 - ex[a]; evx[a] = -evx[a]; }}
            if ey[a] < 0 {{ ey[a] = -ey[a]; evy[a] = -evy[a]; }} else if ey[a] > 100000 {{ ey[a] = 200000 - ey[a]; evy[a] = -evy[a]; }}
        }}
        for u in 0..e_cnt {{ for v in (u + 1)..e_cnt {{
            if (ex[u] - ex[v]).abs() < 2000 && (ey[u] - ey[v]).abs() < 2000 {{
                evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u] -= 1; ehp[v] -= 1;
            }}
        }} }}
    }}
    let mut ph_chk = 0i64;
    for i in 0..e_cnt {{ ph_chk = (ph_chk + ex[i].abs() + ey[i].abs() + ehp[i]) % 1000000007; }}
    println!("SS_METRIC|game_physics|{{:.9}}|{{ph_chk}}", t0.elapsed().as_secs_f64());

    let t0 = Instant::now();
    let (gg, r_cnt) = ({cfg['astar_g']}, {cfg['astar_r']}); let gtot = gg * gg;
    let mut ast_chk = 0i64;
    let mut walls = vec![0u8; gtot]; let mut dist = vec![-1i32; gtot]; let mut q = vec![0usize; gtot];
    for gr in 0..r_cnt {{
        for gy in 0..gg {{ for gx in 0..gg {{
            walls[gy * gg + gx] = if ((gx * 37 + gy * 91 + gr * 13) % 10) < 2 {{ 1 }} else {{ 0 }};
            dist[gy * gg + gx] = -1;
        }} }}
        walls[0] = 0; walls[gtot - 1] = 0; dist[0] = 0; q[0] = 0;
        let (mut head, mut tail, mut vis) = (0usize, 1usize, 1i64);
        while head < tail {{
            let cur = q[head]; head += 1;
            if cur == gtot - 1 {{ break; }}
            let (cx, cy, nd) = (cur % gg, cur / gg, dist[cur] + 1);
            if cx + 1 < gg && walls[cur + 1] == 0 && dist[cur + 1] == -1 {{ dist[cur + 1] = nd; q[tail] = cur + 1; tail += 1; vis += 1; }}
            if cx >= 1 && walls[cur - 1] == 0 && dist[cur - 1] == -1 {{ dist[cur - 1] = nd; q[tail] = cur - 1; tail += 1; vis += 1; }}
            if cy + 1 < gg && walls[cur + gg] == 0 && dist[cur + gg] == -1 {{ dist[cur + gg] = nd; q[tail] = cur + gg; tail += 1; vis += 1; }}
            if cy >= 1 && walls[cur - gg] == 0 && dist[cur - gg] == -1 {{ dist[cur - gg] = nd; q[tail] = cur - gg; tail += 1; vis += 1; }}
        }}
        ast_chk = (ast_chk + dist[gtot - 1] as i64 + 100 + vis) % 1000000007;
    }}
    println!("SS_METRIC|game_pathfind|{{:.9}}|{{ast_chk}}", t0.elapsed().as_secs_f64());

    let t0 = Instant::now();
    let (u_cnt, ct_cnt) = ({cfg['ecs_u']}, {cfg['ecs_t']});
    let mut uhp: Vec<i64> = (0..u_cnt).map(|i| 200 + (i as i64 % 5) * 40).collect();
    let uatk: Vec<i64> = (0..u_cnt).map(|i| 18 + (i as i64 % 7) * 4).collect();
    let uarm: Vec<i64> = (0..u_cnt).map(|i| 4 + (i as i64 % 4) * 2).collect();
    let uteam: Vec<i64> = (0..u_cnt).map(|i| i as i64 % 2).collect();
    let mut ucd = vec![0i64; u_cnt];
    let mut tot_dmg = 0i64;
    for ct in 0..ct_cnt {{
        for i in 0..u_cnt {{ if uhp[i] > 0 {{
            if ucd[i] == 0 {{
                let (mut bidx, mut bhp) = (-1isize, 999999i64);
                for j in 0..u_cnt {{ if uhp[j] > 0 && uteam[j] != uteam[i] && uhp[j] < bhp {{ bhp = uhp[j]; bidx = j as isize; }} }}
                if bidx >= 0 {{
                    let bi = bidx as usize;
                    let mut dmg = (uatk[i] - uarm[bi]).max(1);
                    if ((ct as i64 + i as i64) % 5) == 0 {{ dmg *= 2; }}
                    if dmg > uhp[bi] {{ dmg = uhp[bi]; }}
                    uhp[bi] -= dmg; tot_dmg += dmg; ucd[i] = 2;
                }}
            }} else {{ ucd[i] -= 1; }}
        }} }}
    }}
    let hprem: i64 = uhp.iter().sum();
    println!("SS_METRIC|game_combat|{{:.9}}|{{}}", t0.elapsed().as_secs_f64(), (tot_dmg * 131 + hprem) % 1000000007);
}}
"""


def gen_csharp(cfg: dict[str, int]) -> str:
    return f"""
using System;
using System.Collections.Generic;
using System.Diagnostics;

class Bench {{
    static long SortHash(long[] a) {{
        long h = 0;
        for (int i = 0; i < a.Length; i++) h = (h * 31 + (a[i] + 10000)) % 1000000007;
        return h;
    }}
    static void Bubble(long[] a) {{
        for (int i = 0; i < a.Length; i++)
            for (int j = 0; j < a.Length - i - 1; j++)
                if (a[j] > a[j + 1]) {{ long t = a[j]; a[j] = a[j + 1]; a[j + 1] = t; }}
    }}
    static void Insertion(long[] a) {{
        for (int i = 1; i < a.Length; i++) {{
            long k = a[i]; int j = i - 1;
            while (j >= 0 && a[j] > k) {{ a[j + 1] = a[j]; j--; }}
            a[j + 1] = k;
        }}
    }}
    static void MergeRec(long[] a, long[] tmp, int lo, int hi) {{
        if (hi - lo <= 1) return;
        int mid = lo + (hi - lo) / 2;
        MergeRec(a, tmp, lo, mid); MergeRec(a, tmp, mid, hi);
        int i = lo, j = mid, k = lo;
        while (i < mid && j < hi) tmp[k++] = (a[i] <= a[j]) ? a[i++] : a[j++];
        while (i < mid) tmp[k++] = a[i++];
        while (j < hi) tmp[k++] = a[j++];
        Array.Copy(tmp, lo, a, lo, hi - lo);
    }}
    static void MergeSort(long[] a) {{ MergeRec(a, new long[a.Length], 0, a.Length); }}
    static int QPart(long[] a, int lo, int hi) {{
        int mid = lo + (hi - lo) / 2;
        long mt = a[mid]; a[mid] = a[hi]; a[hi] = mt;
        long piv = a[hi]; int i = lo - 1;
        for (int j = lo; j < hi; j++) if (a[j] <= piv) {{ i++; long t = a[i]; a[i] = a[j]; a[j] = t; }}
        long t2 = a[i + 1]; a[i + 1] = a[hi]; a[hi] = t2;
        return i + 1;
    }}
    static void QRec(long[] a, int lo, int hi) {{
        if (lo < hi) {{ int p = QPart(a, lo, hi); QRec(a, lo, p - 1); QRec(a, p + 1, hi); }}
    }}
    static void QuickSort(long[] a) {{ if (a.Length > 1) QRec(a, 0, a.Length - 1); }}

    static void Main() {{
        int nsort = {cfg['sort']};
        var sbase = new long[nsort]; long sv = 1234567;
        for (int i = 0; i < nsort; i++) {{ sv = (sv * 48271L) % 2147483647L; sbase[i] = (sv % 20001) - 10000; }}
        var sw = new Stopwatch();
        foreach (var (name, fn) in new (string, Action<long[]>)[] {{
            ("sort_bubble", Bubble), ("sort_insertion", Insertion), ("sort_merge", MergeSort), ("sort_quick", QuickSort)
        }}) {{
            var a = (long[])sbase.Clone();
            sw.Restart(); fn(a); sw.Stop();
            Console.WriteLine($"SS_METRIC|{{name}}|{{sw.Elapsed.TotalSeconds:F9}}|{{SortHash(a)}}");
        }}

        sw.Restart();
        int ns = {cfg['sieve']}; var isp = new byte[ns + 1]; Array.Fill(isp, (byte)1); isp[0] = isp[1] = 0;
        for (int p = 2; p * p <= ns; p++) if (isp[p] == 1) for (int m = p * p; m <= ns; m += p) isp[m] = 0;
        long pcnt = 0, psum = 0;
        for (int i = 2; i <= ns; i++) if (isp[i] == 1) {{ pcnt++; psum = (psum + i) % 1000000007; }}
        sw.Stop();
        Console.WriteLine($"SS_METRIC|math_sieve|{{sw.Elapsed.TotalSeconds:F9}}|{{pcnt}}:{{psum}}");

        sw.Restart();
        int mm = {cfg['mat']}; var ma = new long[mm * mm]; var mb = new long[mm * mm];
        for (int r = 0; r < mm; r++) for (int c = 0; c < mm; c++) {{
            ma[r * mm + c] = (r * 17 + c * 31 + 7) % 97;
            mb[r * mm + c] = (r * 13 + c * 29 + 3) % 97;
        }}
        long macc = 0;
        for (int ri = 0; ri < mm; ri++) for (int ci = 0; ci < mm; ci++) {{
            long cell = 0;
            for (int ki = 0; ki < mm; ki++) cell += ma[ri * mm + ki] * mb[ki * mm + ci];
            macc = (macc + cell) % 1000000007;
        }}
        sw.Stop();
        Console.WriteLine($"SS_METRIC|math_matmul|{{sw.Elapsed.TotalSeconds:F9}}|{{macc}}");

        sw.Restart();
        int ms = {cfg['mandel']}; double msf = ms; long mbtot = 0;
        for (int py = 0; py < ms; py++) {{
            double cy = -1.5 + py * 3.0 / msf;
            for (int px = 0; px < ms; px++) {{
                double cx = -2.0 + px * 3.0 / msf, zx = 0, zy = 0; int it = 0;
                while (it < 40 && (zx * zx + zy * zy) <= 4.0) {{
                    double nx = zx * zx - zy * zy + cx; zy = 2.0 * zx * zy + cy; zx = nx; it++;
                }}
                mbtot += it;
            }}
        }}
        sw.Stop();
        Console.WriteLine($"SS_METRIC|math_mandelbrot|{{sw.Elapsed.TotalSeconds:F9}}|{{mbtot}}");

        sw.Restart();
        int E = {cfg['phys_e']}, T = {cfg['phys_t']};
        var ex = new long[E]; var ey = new long[E]; var evx = new long[E]; var evy = new long[E]; var ehp = new long[E];
        for (int i = 0; i < E; i++) {{
            ex[i] = ((i * 7919L) % 80000) + 10000; ey[i] = ((i * 6133L) % 80000) + 10000;
            evx[i] = ((i % 11) - 5) * 90; evy[i] = ((i % 7) - 3) * 80; ehp[i] = 1000;
        }}
        for (int ft = 0; ft < T; ft++) {{
            for (int a = 0; a < E; a++) {{
                ex[a] += evx[a]; evy[a] += 12; ey[a] += evy[a];
                if (ex[a] < 0) {{ ex[a] = -ex[a]; evx[a] = -evx[a]; }} else if (ex[a] > 100000) {{ ex[a] = 200000 - ex[a]; evx[a] = -evx[a]; }}
                if (ey[a] < 0) {{ ey[a] = -ey[a]; evy[a] = -evy[a]; }} else if (ey[a] > 100000) {{ ey[a] = 200000 - ey[a]; evy[a] = -evy[a]; }}
            }}
            for (int u = 0; u < E; u++) for (int v = u + 1; v < E; v++) {{
                if (Math.Abs(ex[u] - ex[v]) < 2000 && Math.Abs(ey[u] - ey[v]) < 2000) {{
                    evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u]--; ehp[v]--;
                }}
            }}
        }}
        long ph_chk = 0;
        for (int i = 0; i < E; i++) ph_chk = (ph_chk + Math.Abs(ex[i]) + Math.Abs(ey[i]) + ehp[i]) % 1000000007;
        sw.Stop();
        Console.WriteLine($"SS_METRIC|game_physics|{{sw.Elapsed.TotalSeconds:F9}}|{{ph_chk}}");

        sw.Restart();
        int gg = {cfg['astar_g']}, R = {cfg['astar_r']}, gtot = gg * gg;
        var walls = new byte[gtot]; var dist = new int[gtot]; var q = new int[gtot]; long ast_chk = 0;
        for (int gr = 0; gr < R; gr++) {{
            for (int gy = 0; gy < gg; gy++) for (int gx = 0; gx < gg; gx++) {{
                walls[gy * gg + gx] = (((gx * 37 + gy * 91 + gr * 13) % 10) < 2) ? (byte)1 : (byte)0;
                dist[gy * gg + gx] = -1;
            }}
            walls[0] = walls[gtot - 1] = 0; dist[0] = 0; q[0] = 0; int head = 0, tail = 1, vis = 1;
            while (head < tail) {{
                int cur = q[head++]; if (cur == gtot - 1) break;
                int cx = cur % gg, cy = cur / gg, nd = dist[cur] + 1;
                if (cx + 1 < gg && walls[cur + 1] == 0 && dist[cur + 1] == -1) {{ dist[cur + 1] = nd; q[tail++] = cur + 1; vis++; }}
                if (cx - 1 >= 0 && walls[cur - 1] == 0 && dist[cur - 1] == -1) {{ dist[cur - 1] = nd; q[tail++] = cur - 1; vis++; }}
                if (cy + 1 < gg && walls[cur + gg] == 0 && dist[cur + gg] == -1) {{ dist[cur + gg] = nd; q[tail++] = cur + gg; vis++; }}
                if (cy - 1 >= 0 && walls[cur - gg] == 0 && dist[cur - gg] == -1) {{ dist[cur - gg] = nd; q[tail++] = cur - gg; vis++; }}
            }}
            ast_chk = (ast_chk + dist[gtot - 1] + 100 + vis) % 1000000007;
        }}
        sw.Stop();
        Console.WriteLine($"SS_METRIC|game_pathfind|{{sw.Elapsed.TotalSeconds:F9}}|{{ast_chk}}");

        sw.Restart();
        int U = {cfg['ecs_u']}, CT = {cfg['ecs_t']};
        var uhp = new long[U]; var uatk = new long[U]; var uarm = new long[U]; var uteam = new long[U]; var ucd = new long[U];
        for (int i = 0; i < U; i++) {{
            uhp[i] = 200 + (i % 5) * 40; uatk[i] = 18 + (i % 7) * 4;
            uarm[i] = 4 + (i % 4) * 2; uteam[i] = i % 2;
        }}
        long tot_dmg = 0;
        for (int ct = 0; ct < CT; ct++) {{
            for (int i = 0; i < U; i++) if (uhp[i] > 0) {{
                if (ucd[i] == 0) {{
                    int bidx = -1; long bhp = 999999;
                    for (int j = 0; j < U; j++) if (uhp[j] > 0 && uteam[j] != uteam[i] && uhp[j] < bhp) {{ bhp = uhp[j]; bidx = j; }}
                    if (bidx >= 0) {{
                        long dmg = Math.Max(1L, uatk[i] - uarm[bidx]);
                        if (((ct + i) % 5) == 0) dmg *= 2;
                        if (dmg > uhp[bidx]) dmg = uhp[bidx];
                        uhp[bidx] -= dmg; tot_dmg += dmg; ucd[i] = 2;
                    }}
                }} else ucd[i]--;
            }}
        }}
        long hprem = 0; for (int i = 0; i < U; i++) hprem += uhp[i];
        sw.Stop();
        Console.WriteLine($"SS_METRIC|game_combat|{{sw.Elapsed.TotalSeconds:F9}}|{{(tot_dmg * 131 + hprem) % 1000000007}}");
    }}
}}
"""


def gen_go(cfg: dict[str, int]) -> str:
    return f"""
package main

import (
    "fmt"
    "time"
)

func sortHash(a []int64) int64 {{
    var h int64 = 0
    for _, x := range a {{ h = (h*31 + (x + 10000)) % 1000000007 }}
    return h
}}
func bubble(a []int64) {{
    n := len(a)
    for i := 0; i < n; i++ {{
        for j := 0; j < n-i-1; j++ {{
            if a[j] > a[j+1] {{ a[j], a[j+1] = a[j+1], a[j] }}
        }}
    }}
}}
func insertion(a []int64) {{
    for i := 1; i < len(a); i++ {{
        k := a[i]; j := i - 1
        for j >= 0 && a[j] > k {{ a[j+1] = a[j]; j-- }}
        a[j+1] = k
    }}
}}
func mergeSort(a []int64) []int64 {{
    if len(a) <= 1 {{ return a }}
    m := len(a) / 2
    L := mergeSort(append([]int64(nil), a[:m]...))
    R := mergeSort(append([]int64(nil), a[m:]...))
    res := make([]int64, 0, len(a))
    i, j := 0, 0
    for i < len(L) && j < len(R) {{
        if L[i] <= R[j] {{ res = append(res, L[i]); i++ }} else {{ res = append(res, R[j]); j++ }}
    }}
    res = append(res, L[i:]...)
    res = append(res, R[j:]...)
    return res
}}
func qrec(a []int64, lo, hi int) {{
    if lo < hi {{
        mid := lo + (hi-lo)/2
        a[mid], a[hi] = a[hi], a[mid]
        piv := a[hi]; i := lo - 1
        for j := lo; j < hi; j++ {{
            if a[j] <= piv {{ i++; a[i], a[j] = a[j], a[i] }}
        }}
        a[i+1], a[hi] = a[hi], a[i+1]
        p := i + 1; qrec(a, lo, p-1); qrec(a, p+1, hi)
    }}
}}
func quickSort(a []int64) {{ if len(a) > 1 {{ qrec(a, 0, len(a)-1) }} }}
func iabs(x int64) int64 {{ if x < 0 {{ return -x }}; return x }}

func main() {{
    nsort := {cfg['sort']}
    sbase := make([]int64, nsort)
    var sv int64 = 1234567
    for i := 0; i < nsort; i++ {{ sv = (sv * 48271) % 2147483647; sbase[i] = (sv % 20001) - 10000 }}

    a := append([]int64(nil), sbase...); t0 := time.Now(); bubble(a)
    fmt.Printf("SS_METRIC|sort_bubble|%.9f|%d\\n", time.Since(t0).Seconds(), sortHash(a))

    a = append([]int64(nil), sbase...); t0 = time.Now(); insertion(a)
    fmt.Printf("SS_METRIC|sort_insertion|%.9f|%d\\n", time.Since(t0).Seconds(), sortHash(a))

    a = append([]int64(nil), sbase...); t0 = time.Now(); mres := mergeSort(a)
    fmt.Printf("SS_METRIC|sort_merge|%.9f|%d\\n", time.Since(t0).Seconds(), sortHash(mres))

    a = append([]int64(nil), sbase...); t0 = time.Now(); quickSort(a)
    fmt.Printf("SS_METRIC|sort_quick|%.9f|%d\\n", time.Since(t0).Seconds(), sortHash(a))

    t0 = time.Now()
    ns := {cfg['sieve']}
    isp := make([]byte, ns+1)
    for i := 2; i <= ns; i++ {{ isp[i] = 1 }}
    for p := 2; p*p <= ns; p++ {{ if isp[p] == 1 {{ for m := p * p; m <= ns; m += p {{ isp[m] = 0 }} }} }}
    var pcnt, psum int64
    for i := 2; i <= ns; i++ {{ if isp[i] == 1 {{ pcnt++; psum = (psum + int64(i)) % 1000000007 }} }}
    fmt.Printf("SS_METRIC|math_sieve|%.9f|%d:%d\\n", time.Since(t0).Seconds(), pcnt, psum)

    t0 = time.Now()
    mm := {cfg['mat']}
    ma := make([]int64, mm*mm); mb := make([]int64, mm*mm)
    for r := 0; r < mm; r++ {{ for c := 0; c < mm; c++ {{
        ma[r*mm+c] = int64((r*17 + c*31 + 7) % 97)
        mb[r*mm+c] = int64((r*13 + c*29 + 3) % 97)
    }} }}
    var macc int64
    for ri := 0; ri < mm; ri++ {{ for ci := 0; ci < mm; ci++ {{
        var cell int64
        for ki := 0; ki < mm; ki++ {{ cell += ma[ri*mm+ki] * mb[ki*mm+ci] }}
        macc = (macc + cell) % 1000000007
    }} }}
    fmt.Printf("SS_METRIC|math_matmul|%.9f|%d\\n", time.Since(t0).Seconds(), macc)

    t0 = time.Now()
    ms := {cfg['mandel']}; msf := float64(ms); var mbtot int64
    for py := 0; py < ms; py++ {{
        cy := -1.5 + float64(py)*3.0/msf
        for px := 0; px < ms; px++ {{
            cx := -2.0 + float64(px)*3.0/msf; zx, zy := 0.0, 0.0; var it int64
            for it < 40 && (zx*zx+zy*zy) <= 4.0 {{
                nx := zx*zx - zy*zy + cx; zy = 2.0*zx*zy + cy; zx = nx; it++
            }}
            mbtot += it
        }}
    }}
    fmt.Printf("SS_METRIC|math_mandelbrot|%.9f|%d\\n", time.Since(t0).Seconds(), mbtot)

    t0 = time.Now()
    E, T := {cfg['phys_e']}, {cfg['phys_t']}
    ex := make([]int64, E); ey := make([]int64, E); evx := make([]int64, E); evy := make([]int64, E); ehp := make([]int64, E)
    for i := 0; i < E; i++ {{
        ex[i] = int64((i*7919)%80000) + 10000; ey[i] = int64((i*6133)%80000) + 10000
        evx[i] = int64((i%11)-5) * 90; evy[i] = int64((i%7)-3) * 80; ehp[i] = 1000
    }}
    for ft := 0; ft < T; ft++ {{
        for a := 0; a < E; a++ {{
            ex[a] += evx[a]; evy[a] += 12; ey[a] += evy[a]
            if ex[a] < 0 {{ ex[a] = -ex[a]; evx[a] = -evx[a] }} else if ex[a] > 100000 {{ ex[a] = 200000 - ex[a]; evx[a] = -evx[a] }}
            if ey[a] < 0 {{ ey[a] = -ey[a]; evy[a] = -evy[a] }} else if ey[a] > 100000 {{ ey[a] = 200000 - ey[a]; evy[a] = -evy[a] }}
        }}
        for u := 0; u < E; u++ {{ for v := u + 1; v < E; v++ {{
            if iabs(ex[u]-ex[v]) < 2000 && iabs(ey[u]-ey[v]) < 2000 {{
                evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u]--; ehp[v]--
            }}
        }} }}
    }}
    var phChk int64
    for i := 0; i < E; i++ {{ phChk = (phChk + iabs(ex[i]) + iabs(ey[i]) + ehp[i]) % 1000000007 }}
    fmt.Printf("SS_METRIC|game_physics|%.9f|%d\\n", time.Since(t0).Seconds(), phChk)

    t0 = time.Now()
    gg, R := {cfg['astar_g']}, {cfg['astar_r']}; gtot := gg * gg
    walls := make([]byte, gtot); dist := make([]int, gtot); q := make([]int, gtot); var astChk int64
    for gr := 0; gr < R; gr++ {{
        for gy := 0; gy < gg; gy++ {{ for gx := 0; gx < gg; gx++ {{
            if ((gx*37 + gy*91 + gr*13) % 10) < 2 {{ walls[gy*gg+gx] = 1 }} else {{ walls[gy*gg+gx] = 0 }}
            dist[gy*gg+gx] = -1
        }} }}
        walls[0], walls[gtot-1] = 0, 0; dist[0] = 0; q[0] = 0; head, tail, vis := 0, 1, 1
        for head < tail {{
            cur := q[head]; head++; if cur == gtot-1 {{ break }}
            cx, cy, nd := cur%gg, cur/gg, dist[cur]+1
            if cx+1 < gg && walls[cur+1] == 0 && dist[cur+1] == -1 {{ dist[cur+1] = nd; q[tail] = cur+1; tail++; vis++ }}
            if cx-1 >= 0 && walls[cur-1] == 0 && dist[cur-1] == -1 {{ dist[cur-1] = nd; q[tail] = cur-1; tail++; vis++ }}
            if cy+1 < gg && walls[cur+gg] == 0 && dist[cur+gg] == -1 {{ dist[cur+gg] = nd; q[tail] = cur+gg; tail++; vis++ }}
            if cy-1 >= 0 && walls[cur-gg] == 0 && dist[cur-gg] == -1 {{ dist[cur-gg] = nd; q[tail] = cur-gg; tail++; vis++ }}
        }}
        astChk = (astChk + int64(dist[gtot-1]) + 100 + int64(vis)) % 1000000007
    }}
    fmt.Printf("SS_METRIC|game_pathfind|%.9f|%d\\n", time.Since(t0).Seconds(), astChk)

    t0 = time.Now()
    U, CT := {cfg['ecs_u']}, {cfg['ecs_t']}
    uhp := make([]int64, U); uatk := make([]int64, U); uarm := make([]int64, U); uteam := make([]int64, U); ucd := make([]int64, U)
    for i := 0; i < U; i++ {{
        uhp[i] = 200 + int64(i%5)*40; uatk[i] = 18 + int64(i%7)*4
        uarm[i] = 4 + int64(i%4)*2; uteam[i] = int64(i % 2)
    }}
    var totDmg int64
    for ct := 0; ct < CT; ct++ {{
        for i := 0; i < U; i++ {{ if uhp[i] > 0 {{
            if ucd[i] == 0 {{
                bidx := -1; var bhp int64 = 999999
                for j := 0; j < U; j++ {{ if uhp[j] > 0 && uteam[j] != uteam[i] && uhp[j] < bhp {{ bhp = uhp[j]; bidx = j }} }}
                if bidx >= 0 {{
                    dmg := uatk[i] - uarm[bidx]; if dmg < 1 {{ dmg = 1 }}
                    if ((ct + i) % 5) == 0 {{ dmg *= 2 }}
                    if dmg > uhp[bidx] {{ dmg = uhp[bidx] }}
                    uhp[bidx] -= dmg; totDmg += dmg; ucd[i] = 2
                }}
            }} else {{ ucd[i]-- }}
        }} }}
    }}
    var hprem int64; for i := 0; i < U; i++ {{ hprem += uhp[i] }}
    fmt.Printf("SS_METRIC|game_combat|%.9f|%d\\n", time.Since(t0).Seconds(), (totDmg*131+hprem)%1000000007)
}}
"""


def gen_node(cfg: dict[str, int]) -> str:
    return f"""
const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
function makeSortData(n) {{
    const out = []; let s = 1234567;
    for (let i = 0; i < n; i++) {{ s = (s * 48271) % 2147483647; out.push((s % 20001) - 10000); }}
    return out;
}}
function sortHash(a) {{
    let h = 0;
    for (let i = 0; i < a.length; i++) h = (h * 31 + (a[i] + 10000)) % 1000000007;
    return h;
}}
function bubble(a) {{ for (let i=0;i<a.length;i++) for (let j=0;j<a.length-i-1;j++) if (a[j]>a[j+1]) {{ const t=a[j];a[j]=a[j+1];a[j+1]=t; }} return a; }}
function insertion(a) {{ for (let i=1;i<a.length;i++) {{ const k=a[i]; let j=i-1; while (j>=0 && a[j]>k) {{ a[j+1]=a[j]; j--; }} a[j+1]=k; }} return a; }}
function merge(a) {{
    if (a.length<=1) return a;
    const m=(a.length/2)|0, L=merge(a.slice(0,m)), R=merge(a.slice(m)), res=[]; let i=0,j=0;
    while (i<L.length && j<R.length) res.push(L[i]<=R[j]?L[i++]:R[j++]);
    while (i<L.length) res.push(L[i++]); while (j<R.length) res.push(R[j++]); return res;
}}
function quick(a) {{
    function part(lo, hi) {{
        const mid = lo + (((hi - lo) / 2) | 0);
        [a[mid], a[hi]] = [a[hi], a[mid]];
        const piv = a[hi]; let i = lo - 1;
        for (let j = lo; j < hi; j++) if (a[j] <= piv) {{ i++; [a[i], a[j]] = [a[j], a[i]]; }}
        [a[i+1], a[hi]] = [a[hi], a[i+1]]; return i+1;
    }}
    function rec(lo, hi) {{ if (lo < hi) {{ const p = part(lo, hi); rec(lo, p-1); rec(p+1, hi); }} }}
    rec(0, a.length-1); return a;
}}
const sbase = makeSortData({cfg['sort']});
for (const [name, fn] of [["sort_bubble", bubble], ["sort_insertion", insertion], ["sort_merge", merge], ["sort_quick", quick]]) {{
    const a = sbase.slice(), t0 = now(), res = fn(a), dt = (now() - t0) / 1000.0;
    console.log(`SS_METRIC|${{name}}|${{dt.toFixed(9)}}|${{sortHash(res)}}`);
}}

let t0 = now();
const ns = {cfg['sieve']}; const isp = new Uint8Array(ns + 1); isp.fill(1); isp[0] = isp[1] = 0;
for (let p = 2; p * p <= ns; p++) if (isp[p]) for (let m = p * p; m <= ns; m += p) isp[m] = 0;
let pcnt = 0, psum = 0;
for (let i = 2; i <= ns; i++) if (isp[i]) {{ pcnt++; psum = (psum + i) % 1000000007; }}
console.log(`SS_METRIC|math_sieve|${{((now()-t0)/1000).toFixed(9)}}|${{pcnt}}:${{psum}}`);

t0 = now();
const mm = {cfg['mat']}, ma = [], mb = [];
for (let r = 0; r < mm; r++) for (let c = 0; c < mm; c++) {{ ma.push((r*17+c*31+7)%97); mb.push((r*13+c*29+3)%97); }}
let macc = 0;
for (let ri = 0; ri < mm; ri++) for (let ci = 0; ci < mm; ci++) {{
    let cell = 0; for (let ki = 0; ki < mm; ki++) cell += ma[ri*mm+ki]*mb[ki*mm+ci];
    macc = (macc + cell) % 1000000007;
}}
console.log(`SS_METRIC|math_matmul|${{((now()-t0)/1000).toFixed(9)}}|${{macc}}`);

t0 = now();
const ms = {cfg['mandel']}, msf = ms; let mbtot = 0;
for (let py = 0; py < ms; py++) {{
    const cy = -1.5 + py * 3.0 / msf;
    for (let px = 0; px < ms; px++) {{
        const cx = -2.0 + px * 3.0 / msf; let zx = 0, zy = 0, it = 0;
        while (it < 40 && (zx*zx + zy*zy) <= 4.0) {{ const nx = zx*zx - zy*zy + cx; zy = 2.0*zx*zy + cy; zx = nx; it++; }}
        mbtot += it;
    }}
}}
console.log(`SS_METRIC|math_mandelbrot|${{((now()-t0)/1000).toFixed(9)}}|${{mbtot}}`);

t0 = now();
const E = {cfg['phys_e']}, T = {cfg['phys_t']};
const ex = [], ey = [], evx = [], evy = [], ehp = [];
for (let i = 0; i < E; i++) {{
    ex.push(((i*7919)%80000)+10000); ey.push(((i*6133)%80000)+10000);
    evx.push(((i%11)-5)*90); evy.push(((i%7)-3)*80); ehp.push(1000);
}}
for (let ft = 0; ft < T; ft++) {{
    for (let a = 0; a < E; a++) {{
        ex[a]+=evx[a]; evy[a]+=12; ey[a]+=evy[a];
        if (ex[a]<0) {{ ex[a]=-ex[a]; evx[a]=-evx[a]; }} else if (ex[a]>100000) {{ ex[a]=200000-ex[a]; evx[a]=-evx[a]; }}
        if (ey[a]<0) {{ ey[a]=-ey[a]; evy[a]=-evy[a]; }} else if (ey[a]>100000) {{ ey[a]=200000-ey[a]; evy[a]=-evy[a]; }}
    }}
    for (let u = 0; u < E; u++) for (let v = u + 1; v < E; v++) {{
        if (Math.abs(ex[u]-ex[v]) < 2000 && Math.abs(ey[u]-ey[v]) < 2000) {{ evx[u]=-evx[u]; evx[v]=-evx[v]; ehp[u]--; ehp[v]--; }}
    }}
}}
let phChk = 0;
for (let i = 0; i < E; i++) phChk = (phChk + Math.abs(ex[i]) + Math.abs(ey[i]) + ehp[i]) % 1000000007;
console.log(`SS_METRIC|game_physics|${{((now()-t0)/1000).toFixed(9)}}|${{phChk}}`);

t0 = now();
const gg = {cfg['astar_g']}, R = {cfg['astar_r']}, gtot = gg * gg; let astChk = 0;
for (let gr = 0; gr < R; gr++) {{
    const walls = new Uint8Array(gtot), dist = new Int32Array(gtot).fill(-1), q = new Int32Array(gtot);
    for (let gy = 0; gy < gg; gy++) for (let gx = 0; gx < gg; gx++) walls[gy*gg+gx] = ((gx*37+gy*91+gr*13)%10) < 2 ? 1 : 0;
    walls[0] = walls[gtot-1] = 0; dist[0] = 0; q[0] = 0; let head = 0, tail = 1, vis = 1;
    while (head < tail) {{
        const cur = q[head++]; if (cur === gtot - 1) break;
        const cx = cur % gg, cy = (cur / gg) | 0, nd = dist[cur] + 1;
        if (cx+1 < gg && !walls[cur+1] && dist[cur+1] === -1) {{ dist[cur+1]=nd; q[tail++]=cur+1; vis++; }}
        if (cx-1 >= 0 && !walls[cur-1] && dist[cur-1] === -1) {{ dist[cur-1]=nd; q[tail++]=cur-1; vis++; }}
        if (cy+1 < gg && !walls[cur+gg] && dist[cur+gg] === -1) {{ dist[cur+gg]=nd; q[tail++]=cur+gg; vis++; }}
        if (cy-1 >= 0 && !walls[cur-gg] && dist[cur-gg] === -1) {{ dist[cur-gg]=nd; q[tail++]=cur-gg; vis++; }}
    }}
    astChk = (astChk + dist[gtot-1] + 100 + vis) % 1000000007;
}}
console.log(`SS_METRIC|game_pathfind|${{((now()-t0)/1000).toFixed(9)}}|${{astChk}}`);

t0 = now();
const U = {cfg['ecs_u']}, CT = {cfg['ecs_t']};
const uhp = [], uatk = [], uarm = [], uteam = [], ucd = [];
for (let i = 0; i < U; i++) {{ uhp.push(200+(i%5)*40); uatk.push(18+(i%7)*4); uarm.push(4+(i%4)*2); uteam.push(i%2); ucd.push(0); }}
let totDmg = 0;
for (let ct = 0; ct < CT; ct++) {{
    for (let i = 0; i < U; i++) if (uhp[i] > 0) {{
        if (ucd[i] === 0) {{
            let bidx = -1, bhp = 999999;
            for (let j = 0; j < U; j++) if (uhp[j] > 0 && uteam[j] !== uteam[i] && uhp[j] < bhp) {{ bhp = uhp[j]; bidx = j; }}
            if (bidx >= 0) {{
                let dmg = Math.max(1, uatk[i] - uarm[bidx]);
                if (((ct + i) % 5) === 0) dmg *= 2;
                if (dmg > uhp[bidx]) dmg = uhp[bidx];
                uhp[bidx] -= dmg; totDmg += dmg; ucd[i] = 2;
            }}
        }} else ucd[i]--;
    }}
}}
let hprem = 0; for (let i = 0; i < U; i++) hprem += uhp[i];
console.log(`SS_METRIC|game_combat|${{((now()-t0)/1000).toFixed(9)}}|${{(totDmg*131+hprem)%1000000007}}`);
"""


def gen_gdscript(cfg: dict[str, int]) -> str:
    return f"""extends SceneTree

func sort_hash(a: Array) -> int:
    var h := 0
    for x in a:
        h = (h * 31 + (x + 10000)) % 1000000007
    return h

func bubble(a: Array) -> void:
    var n := a.size()
    for i in range(n):
        for j in range(n - i - 1):
            if a[j] > a[j + 1]:
                var t = a[j]; a[j] = a[j + 1]; a[j + 1] = t

func insertion(a: Array) -> void:
    for i in range(1, a.size()):
        var k = a[i]; var j := i - 1
        while j >= 0 and a[j] > k:
            a[j + 1] = a[j]; j -= 1
        a[j + 1] = k

func merge_sort(a: Array) -> Array:
    if a.size() <= 1: return a
    var m := a.size() / 2
    var L := merge_sort(a.slice(0, m))
    var R := merge_sort(a.slice(m, a.size()))
    var res := []; var i := 0; var j := 0
    while i < L.size() and j < R.size():
        if L[i] <= R[j]: res.append(L[i]); i += 1
        else: res.append(R[j]); j += 1
    while i < L.size(): res.append(L[i]); i += 1
    while j < R.size(): res.append(R[j]); j += 1
    return res

func qpart(a: Array, lo: int, hi: int) -> int:
    var mid := lo + (hi - lo) / 2
    var mt = a[mid]; a[mid] = a[hi]; a[hi] = mt
    var piv = a[hi]; var i := lo - 1
    for j in range(lo, hi):
        if a[j] <= piv:
            i += 1; var t = a[i]; a[i] = a[j]; a[j] = t
    var t2 = a[i + 1]; a[i + 1] = a[hi]; a[hi] = t2
    return i + 1

func qrec(a: Array, lo: int, hi: int) -> void:
    if lo < hi:
        var p := qpart(a, lo, hi)
        qrec(a, lo, p - 1); qrec(a, p + 1, hi)

func _init() -> void:
    var nsort := {cfg['sort']}
    var sbase := []; var sv := 1234567
    for i in range(nsort):
        sv = (sv * 48271) % 2147483647
        sbase.append((sv % 20001) - 10000)

    var a := sbase.duplicate(); var t0 := Time.get_ticks_usec(); bubble(a)
    print("SS_METRIC|sort_bubble|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, sort_hash(a)])

    a = sbase.duplicate(); t0 = Time.get_ticks_usec(); insertion(a)
    print("SS_METRIC|sort_insertion|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, sort_hash(a)])

    a = sbase.duplicate(); t0 = Time.get_ticks_usec(); var mres := merge_sort(a)
    print("SS_METRIC|sort_merge|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, sort_hash(mres)])

    a = sbase.duplicate(); t0 = Time.get_ticks_usec(); qrec(a, 0, a.size() - 1)
    print("SS_METRIC|sort_quick|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, sort_hash(a)])

    t0 = Time.get_ticks_usec()
    var ns := {cfg['sieve']}; var isp := []; isp.resize(ns + 1); isp.fill(1); isp[0] = 0; isp[1] = 0
    var p := 2
    while p * p <= ns:
        if isp[p] == 1:
            var m := p * p
            while m <= ns: isp[m] = 0; m += p
        p += 1
    var pcnt := 0; var psum := 0
    for i in range(2, ns + 1):
        if isp[i] == 1: pcnt += 1; psum = (psum + i) % 1000000007
    print("SS_METRIC|math_sieve|%.9f|%d:%d" % [(Time.get_ticks_usec()-t0)/1e6, pcnt, psum])

    t0 = Time.get_ticks_usec()
    var mm := {cfg['mat']}; var ma := []; var mb := []
    for r in range(mm):
        for c in range(mm):
            ma.append((r * 17 + c * 31 + 7) % 97); mb.append((r * 13 + c * 29 + 3) % 97)
    var macc := 0
    for ri in range(mm):
        for ci in range(mm):
            var cell := 0
            for ki in range(mm): cell += ma[ri * mm + ki] * mb[ki * mm + ci]
            macc = (macc + cell) % 1000000007
    print("SS_METRIC|math_matmul|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, macc])

    t0 = Time.get_ticks_usec()
    var ms := {cfg['mandel']}; var msf := float(ms); var mbtot := 0
    for py in range(ms):
        var cy := -1.5 + float(py) * 3.0 / msf
        for px in range(ms):
            var cx := -2.0 + float(px) * 3.0 / msf; var zx := 0.0; var zy := 0.0; var it := 0
            while it < 40 and (zx * zx + zy * zy) <= 4.0:
                var nx := zx * zx - zy * zy + cx; zy = 2.0 * zx * zy + cy; zx = nx; it += 1
            mbtot += it
    print("SS_METRIC|math_mandelbrot|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, mbtot])

    t0 = Time.get_ticks_usec()
    var E := {cfg['phys_e']}; var T := {cfg['phys_t']}
    var ex := []; var ey := []; var evx := []; var evy := []; var ehp := []
    for i in range(E):
        ex.append(((i * 7919) % 80000) + 10000); ey.append(((i * 6133) % 80000) + 10000)
        evx.append(((i % 11) - 5) * 90); evy.append(((i % 7) - 3) * 80); ehp.append(1000)
    for ft in range(T):
        for i in range(E):
            ex[i] += evx[i]; evy[i] += 12; ey[i] += evy[i]
            if ex[i] < 0: ex[i] = -ex[i]; evx[i] = -evx[i]
            elif ex[i] > 100000: ex[i] = 200000 - ex[i]; evx[i] = -evx[i]
            if ey[i] < 0: ey[i] = -ey[i]; evy[i] = -evy[i]
            elif ey[i] > 100000: ey[i] = 200000 - ey[i]; evy[i] = -evy[i]
        for u in range(E):
            for v in range(u + 1, E):
                if abs(ex[u] - ex[v]) < 2000 and abs(ey[u] - ey[v]) < 2000:
                    evx[u] = -evx[u]; evx[v] = -evx[v]; ehp[u] -= 1; ehp[v] -= 1
    var ph_chk := 0
    for i in range(E): ph_chk = (ph_chk + abs(ex[i]) + abs(ey[i]) + ehp[i]) % 1000000007
    print("SS_METRIC|game_physics|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, ph_chk])

    t0 = Time.get_ticks_usec()
    var gg := {cfg['astar_g']}; var R := {cfg['astar_r']}; var gtot := gg * gg; var ast_chk := 0
    for gr in range(R):
        var walls := []; var dist := []; walls.resize(gtot); dist.resize(gtot); dist.fill(-1)
        for gy in range(gg):
            for gx in range(gg):
                walls[gy * gg + gx] = 1 if ((gx * 37 + gy * 91 + gr * 13) % 10) < 2 else 0
        walls[0] = 0; walls[gtot - 1] = 0; dist[0] = 0
        var q := [0]; var head := 0; var vis := 1
        while head < q.size():
            var cur: int = q[head]; head += 1
            if cur == gtot - 1: break
            var cx := cur % gg; var cy := int(cur / gg); var nd := dist[cur] + 1
            if cx + 1 < gg and walls[cur + 1] == 0 and dist[cur + 1] == -1: dist[cur + 1] = nd; q.append(cur + 1); vis += 1
            if cx - 1 >= 0 and walls[cur - 1] == 0 and dist[cur - 1] == -1: dist[cur - 1] = nd; q.append(cur - 1); vis += 1
            if cy + 1 < gg and walls[cur + gg] == 0 and dist[cur + gg] == -1: dist[cur + gg] = nd; q.append(cur + gg); vis += 1
            if cy - 1 >= 0 and walls[cur - gg] == 0 and dist[cur - gg] == -1: dist[cur - gg] = nd; q.append(cur - gg); vis += 1
        ast_chk = (ast_chk + dist[gtot - 1] + 100 + vis) % 1000000007
    print("SS_METRIC|game_pathfind|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, ast_chk])

    t0 = Time.get_ticks_usec()
    var U := {cfg['ecs_u']}; var CT := {cfg['ecs_t']}
    var uhp := []; var uatk := []; var uarm := []; var uteam := []; var ucd := []
    for i in range(U):
        uhp.append(200 + (i % 5) * 40); uatk.append(18 + (i % 7) * 4)
        uarm.append(4 + (i % 4) * 2); uteam.append(i % 2); ucd.append(0)
    var tot_dmg := 0
    for ct in range(CT):
        for i in range(U):
            if uhp[i] > 0:
                if ucd[i] == 0:
                    var bidx := -1; var bhp := 999999
                    for j in range(U):
                        if uhp[j] > 0 and uteam[j] != uteam[i] and uhp[j] < bhp: bhp = uhp[j]; bidx = j
                    if bidx >= 0:
                        var dmg := max(1, uatk[i] - uarm[bidx])
                        if ((ct + i) % 5) == 0: dmg *= 2
                        if dmg > uhp[bidx]: dmg = uhp[bidx]
                        uhp[bidx] -= dmg; tot_dmg += dmg; ucd[i] = 2
                else:
                    ucd[i] -= 1
    var hprem := 0
    for i in range(U): hprem += uhp[i]
    print("SS_METRIC|game_combat|%.9f|%d" % [(Time.get_ticks_usec()-t0)/1e6, (tot_dmg * 131 + hprem) % 1000000007])
    quit()
"""


def gen_php(cfg: dict[str, int]) -> str:
    return f"""<?php
function sort_hash($a) {{
    $h = 0;
    foreach ($a as $x) $h = ($h * 31 + ($x + 10000)) % 1000000007;
    return $h;
}}
function bubble(&$a) {{
    $n = count($a);
    for ($i=0;$i<$n;$i++) for ($j=0;$j<$n-$i-1;$j++) if ($a[$j]>$a[$j+1]) {{ $t=$a[$j];$a[$j]=$a[$j+1];$a[$j+1]=$t; }}
}}
function insertion(&$a) {{
    $n = count($a);
    for ($i=1;$i<$n;$i++) {{ $k=$a[$i];$j=$i-1; while($j>=0 && $a[$j]>$k){{$a[$j+1]=$a[$j];$j--;}} $a[$j+1]=$k; }}
}}
function merge_sort($a) {{
    $n = count($a); if ($n<=1) return $a;
    $m = intdiv($n, 2);
    $L = merge_sort(array_slice($a, 0, $m)); $R = merge_sort(array_slice($a, $m));
    $res = []; $i=0; $j=0; $nl=count($L); $nr=count($R);
    while($i<$nl && $j<$nr) $res[] = ($L[$i]<=$R[$j]) ? $L[$i++] : $R[$j++];
    while($i<$nl) $res[] = $L[$i++]; while($j<$nr) $res[] = $R[$j++];
    return $res;
}}
function qpart(&$a, $lo, $hi) {{
    $mid = $lo + intdiv($hi - $lo, 2);
    $mt = $a[$mid]; $a[$mid] = $a[$hi]; $a[$hi] = $mt;
    $piv = $a[$hi]; $i = $lo - 1;
    for ($j=$lo;$j<$hi;$j++) if ($a[$j]<=$piv) {{ $i++; $t=$a[$i];$a[$i]=$a[$j];$a[$j]=$t; }}
    $t2=$a[$i+1];$a[$i+1]=$a[$hi];$a[$hi]=$t2; return $i+1;
}}
function qrec(&$a, $lo, $hi) {{ if ($lo<$hi) {{ $p=qpart($a,$lo,$hi); qrec($a,$lo,$p-1); qrec($a,$p+1,$hi); }} }}

$nsort = {cfg['sort']}; $sbase = []; $sv = 1234567;
for ($i=0;$i<$nsort;$i++) {{ $sv = ($sv * 48271) % 2147483647; $sbase[] = ($sv % 20001) - 10000; }}

$a = $sbase; $t0 = hrtime(true); bubble($a);
printf("SS_METRIC|sort_bubble|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, sort_hash($a));
$a = $sbase; $t0 = hrtime(true); insertion($a);
printf("SS_METRIC|sort_insertion|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, sort_hash($a));
$a = $sbase; $t0 = hrtime(true); $mres = merge_sort($a);
printf("SS_METRIC|sort_merge|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, sort_hash($mres));
$a = $sbase; $t0 = hrtime(true); qrec($a, 0, count($a)-1);
printf("SS_METRIC|sort_quick|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, sort_hash($a));

$t0 = hrtime(true); $ns = {cfg['sieve']}; $isp = array_fill(0, $ns+1, 1); $isp[0]=$isp[1]=0;
for ($p=2;$p*$p<=$ns;$p++) if ($isp[$p]) for ($m=$p*$p;$m<=$ns;$m+=$p) $isp[$m]=0;
$pcnt=0; $psum=0; for ($i=2;$i<=$ns;$i++) if ($isp[$i]) {{ $pcnt++; $psum=($psum+$i)%1000000007; }}
printf("SS_METRIC|math_sieve|%.9f|%d:%d\\n", (hrtime(true)-$t0)/1e9, $pcnt, $psum);

$t0 = hrtime(true); $mm = {cfg['mat']}; $ma=[]; $mb=[];
for ($r=0;$r<$mm;$r++) for ($c=0;$c<$mm;$c++) {{ $ma[]=($r*17+$c*31+7)%97; $mb[]=($r*13+$c*29+3)%97; }}
$macc = 0;
for ($ri=0;$ri<$mm;$ri++) for ($ci=0;$ci<$mm;$ci++) {{
    $cell=0; for ($ki=0;$ki<$mm;$ki++) $cell += $ma[$ri*$mm+$ki]*$mb[$ki*$mm+$ci];
    $macc = ($macc + $cell) % 1000000007;
}}
printf("SS_METRIC|math_matmul|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, $macc);

$t0 = hrtime(true); $ms = {cfg['mandel']}; $msf = (float)$ms; $mbtot = 0;
for ($py=0;$py<$ms;$py++) {{
    $cy = -1.5 + $py * 3.0 / $msf;
    for ($px=0;$px<$ms;$px++) {{
        $cx = -2.0 + $px * 3.0 / $msf; $zx=0.0; $zy=0.0; $it=0;
        while ($it < 40 && ($zx*$zx + $zy*$zy) <= 4.0) {{ $nx=$zx*$zx-$zy*$zy+$cx; $zy=2.0*$zx*$zy+$cy; $zx=$nx; $it++; }}
        $mbtot += $it;
    }}
}}
printf("SS_METRIC|math_mandelbrot|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, $mbtot);

$t0 = hrtime(true); $E = {cfg['phys_e']}; $T = {cfg['phys_t']};
$ex=[]; $ey=[]; $evx=[]; $evy=[]; $ehp=[];
for ($i=0;$i<$E;$i++) {{ $ex[]=(($i*7919)%80000)+10000; $ey[]=(($i*6133)%80000)+10000; $evx[]=(($i%11)-5)*90; $evy[]=(($i%7)-3)*80; $ehp[]=1000; }}
for ($ft=0;$ft<$T;$ft++) {{
    for ($a=0;$a<$E;$a++) {{
        $ex[$a]+=$evx[$a]; $evy[$a]+=12; $ey[$a]+=$evy[$a];
        if ($ex[$a]<0) {{ $ex[$a]=-$ex[$a]; $evx[$a]=-$evx[$a]; }} elseif ($ex[$a]>100000) {{ $ex[$a]=200000-$ex[$a]; $evx[$a]=-$evx[$a]; }}
        if ($ey[$a]<0) {{ $ey[$a]=-$ey[$a]; $evy[$a]=-$evy[$a]; }} elseif ($ey[$a]>100000) {{ $ey[$a]=200000-$ey[$a]; $evy[$a]=-$evy[$a]; }}
    }}
    for ($u=0;$u<$E;$u++) for ($v=$u+1;$v<$E;$v++) {{
        if (abs($ex[$u]-$ex[$v])<2000 && abs($ey[$u]-$ey[$v])<2000) {{ $evx[$u]=-$evx[$u]; $evx[$v]=-$evx[$v]; $ehp[$u]--; $ehp[$v]--; }}
    }}
}}
$ph_chk = 0; for ($i=0;$i<$E;$i++) $ph_chk = ($ph_chk + abs($ex[$i]) + abs($ey[$i]) + $ehp[$i]) % 1000000007;
printf("SS_METRIC|game_physics|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, $ph_chk);

$t0 = hrtime(true); $gg = {cfg['astar_g']}; $R = {cfg['astar_r']}; $gtot = $gg*$gg; $ast_chk = 0;
for ($gr=0;$gr<$R;$gr++) {{
    $walls = array_fill(0, $gtot, 0); $dist = array_fill(0, $gtot, -1);
    for ($gy=0;$gy<$gg;$gy++) for ($gx=0;$gx<$gg;$gx++) $walls[$gy*$gg+$gx] = (($gx*37+$gy*91+$gr*13)%10)<2 ? 1 : 0;
    $walls[0]=$walls[$gtot-1]=0; $dist[0]=0; $q=[0]; $head=0; $tail=1; $vis=1;
    while ($head < $tail) {{
        $cur = $q[$head++]; if ($cur == $gtot-1) break;
        $cx = $cur % $gg; $cy = intdiv($cur, $gg); $nd = $dist[$cur] + 1;
        if ($cx+1<$gg && $walls[$cur+1]==0 && $dist[$cur+1]==-1) {{ $dist[$cur+1]=$nd; $q[]=$cur+1; $tail++; $vis++; }}
        if ($cx-1>=0 && $walls[$cur-1]==0 && $dist[$cur-1]==-1) {{ $dist[$cur-1]=$nd; $q[]=$cur-1; $tail++; $vis++; }}
        if ($cy+1<$gg && $walls[$cur+$gg]==0 && $dist[$cur+$gg]==-1) {{ $dist[$cur+$gg]=$nd; $q[]=$cur+$gg; $tail++; $vis++; }}
        if ($cy-1>=0 && $walls[$cur-$gg]==0 && $dist[$cur-$gg]==-1) {{ $dist[$cur-$gg]=$nd; $q[]=$cur-$gg; $tail++; $vis++; }}
    }}
    $ast_chk = ($ast_chk + $dist[$gtot-1] + 100 + $vis) % 1000000007;
}}
printf("SS_METRIC|game_pathfind|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, $ast_chk);

$t0 = hrtime(true); $U = {cfg['ecs_u']}; $CT = {cfg['ecs_t']};
$uhp=[]; $uatk=[]; $uarm=[]; $uteam=[]; $ucd=[];
for ($i=0;$i<$U;$i++) {{ $uhp[]=200+($i%5)*40; $uatk[]=18+($i%7)*4; $uarm[]=4+($i%4)*2; $uteam[]=$i%2; $ucd[]=0; }}
$tot_dmg = 0;
for ($ct=0;$ct<$CT;$ct++) {{
    for ($i=0;$i<$U;$i++) if ($uhp[$i]>0) {{
        if ($ucd[$i]==0) {{
            $bidx=-1; $bhp=999999;
            for ($j=0;$j<$U;$j++) if ($uhp[$j]>0 && $uteam[$j]!=$uteam[$i] && $uhp[$j]<$bhp) {{ $bhp=$uhp[$j]; $bidx=$j; }}
            if ($bidx>=0) {{
                $dmg = max(1, $uatk[$i]-$uarm[$bidx]);
                if ((($ct+$i)%5)==0) $dmg *= 2;
                if ($dmg > $uhp[$bidx]) $dmg = $uhp[$bidx];
                $uhp[$bidx] -= $dmg; $tot_dmg += $dmg; $ucd[$i] = 2;
            }}
        }} else $ucd[$i]--;
    }}
}}
$hprem = array_sum($uhp);
printf("SS_METRIC|game_combat|%.9f|%d\\n", (hrtime(true)-$t0)/1e9, ($tot_dmg*131+$hprem)%1000000007);
"""


def gen_java(cfg: dict[str, int]) -> str:
    return f"""
import java.util.*;

public class Bench {{
    static long sortHash(long[] a) {{
        long h = 0;
        for (long x : a) h = (h * 31 + (x + 10000)) % 1000000007L;
        return h;
    }}
    static void bubble(long[] a) {{
        for (int i=0;i<a.length;i++) for (int j=0;j<a.length-i-1;j++) if (a[j]>a[j+1]) {{ long t=a[j];a[j]=a[j+1];a[j+1]=t; }}
    }}
    static void insertion(long[] a) {{
        for (int i=1;i<a.length;i++) {{ long k=a[i]; int j=i-1; while(j>=0 && a[j]>k){{a[j+1]=a[j];j--;}} a[j+1]=k; }}
    }}
    static void mrec(long[] a, long[] tmp, int lo, int hi) {{
        if (hi-lo<=1) return; int mid=lo+(hi-lo)/2; mrec(a,tmp,lo,mid); mrec(a,tmp,mid,hi);
        int i=lo,j=mid,k=lo; while(i<mid && j<hi) tmp[k++]=(a[i]<=a[j])?a[i++]:a[j++];
        while(i<mid) tmp[k++]=a[i++]; while(j<hi) tmp[k++]=a[j++]; System.arraycopy(tmp,lo,a,lo,hi-lo);
    }}
    static void mergeSort(long[] a) {{ mrec(a, new long[a.length], 0, a.length); }}
    static int qpart(long[] a, int lo, int hi) {{
        int mid=lo+(hi-lo)/2; long mt=a[mid]; a[mid]=a[hi]; a[hi]=mt; long piv=a[hi]; int i=lo-1;
        for (int j=lo;j<hi;j++) if (a[j]<=piv) {{ i++; long t=a[i];a[i]=a[j];a[j]=t; }}
        long t2=a[i+1];a[i+1]=a[hi];a[hi]=t2; return i+1;
    }}
    static void qrec(long[] a, int lo, int hi) {{ if (lo<hi) {{ int p=qpart(a,lo,hi); qrec(a,lo,p-1); qrec(a,p+1,hi); }} }}
    static void quickSort(long[] a) {{ if (a.length>1) qrec(a, 0, a.length-1); }}

    public static void main(String[] args) {{
        int nsort = {cfg['sort']}; long[] sbase = new long[nsort]; long sv = 1234567;
        for (int i=0;i<nsort;i++) {{ sv = (sv * 48271L) % 2147483647L; sbase[i] = (sv % 20001) - 10000; }}
        long[] a; long t0;
        a=sbase.clone(); t0=System.nanoTime(); bubble(a); System.out.printf("SS_METRIC|sort_bubble|%.9f|%d%n",(System.nanoTime()-t0)/1e9,sortHash(a));
        a=sbase.clone(); t0=System.nanoTime(); insertion(a); System.out.printf("SS_METRIC|sort_insertion|%.9f|%d%n",(System.nanoTime()-t0)/1e9,sortHash(a));
        a=sbase.clone(); t0=System.nanoTime(); mergeSort(a); System.out.printf("SS_METRIC|sort_merge|%.9f|%d%n",(System.nanoTime()-t0)/1e9,sortHash(a));
        a=sbase.clone(); t0=System.nanoTime(); quickSort(a); System.out.printf("SS_METRIC|sort_quick|%.9f|%d%n",(System.nanoTime()-t0)/1e9,sortHash(a));

        t0 = System.nanoTime(); int ns = {cfg['sieve']}; byte[] isp = new byte[ns+1]; Arrays.fill(isp,(byte)1); isp[0]=isp[1]=0;
        for (int p=2;p*p<=ns;p++) if (isp[p]==1) for (int m=p*p;m<=ns;m+=p) isp[m]=0;
        long pcnt=0, psum=0; for (int i=2;i<=ns;i++) if (isp[i]==1) {{ pcnt++; psum=(psum+i)%1000000007L; }}
        System.out.printf("SS_METRIC|math_sieve|%.9f|%d:%d%n",(System.nanoTime()-t0)/1e9,pcnt,psum);

        t0 = System.nanoTime(); int mm = {cfg['mat']}; long[] ma = new long[mm*mm], mb = new long[mm*mm];
        for (int r=0;r<mm;r++) for (int c=0;c<mm;c++) {{ ma[r*mm+c]=(r*17+c*31+7)%97; mb[r*mm+c]=(r*13+c*29+3)%97; }}
        long macc=0; for (int ri=0;ri<mm;ri++) for (int ci=0;ci<mm;ci++) {{
            long cell=0; for (int ki=0;ki<mm;ki++) cell+=ma[ri*mm+ki]*mb[ki*mm+ci]; macc=(macc+cell)%1000000007L;
        }}
        System.out.printf("SS_METRIC|math_matmul|%.9f|%d%n",(System.nanoTime()-t0)/1e9,macc);

        t0 = System.nanoTime(); int ms = {cfg['mandel']}; double msf = ms; long mbtot = 0;
        for (int py=0;py<ms;py++) {{ double cy=-1.5+py*3.0/msf; for (int px=0;px<ms;px++) {{
            double cx=-2.0+px*3.0/msf, zx=0, zy=0; int it=0;
            while (it<40 && (zx*zx+zy*zy)<=4.0) {{ double nx=zx*zx-zy*zy+cx; zy=2.0*zx*zy+cy; zx=nx; it++; }}
            mbtot += it;
        }} }}
        System.out.printf("SS_METRIC|math_mandelbrot|%.9f|%d%n",(System.nanoTime()-t0)/1e9,mbtot);

        t0 = System.nanoTime(); int E={cfg['phys_e']}, T={cfg['phys_t']};
        long[] ex=new long[E],ey=new long[E],evx=new long[E],evy=new long[E],ehp=new long[E];
        for (int i=0;i<E;i++){{ ex[i]=((i*7919L)%80000)+10000; ey[i]=((i*6133L)%80000)+10000; evx[i]=((i%11)-5)*90; evy[i]=((i%7)-3)*80; ehp[i]=1000; }}
        for (int ft=0;ft<T;ft++){{
            for (int i=0;i<E;i++){{
                ex[i]+=evx[i]; evy[i]+=12; ey[i]+=evy[i];
                if (ex[i]<0){{ex[i]=-ex[i];evx[i]=-evx[i];}} else if (ex[i]>100000){{ex[i]=200000-ex[i];evx[i]=-evx[i];}}
                if (ey[i]<0){{ey[i]=-ey[i];evy[i]=-evy[i];}} else if (ey[i]>100000){{ey[i]=200000-ey[i];evy[i]=-evy[i];}}
            }}
            for (int u=0;u<E;u++) for (int v=u+1;v<E;v++) if (Math.abs(ex[u]-ex[v])<2000 && Math.abs(ey[u]-ey[v])<2000) {{
                evx[u]=-evx[u]; evx[v]=-evx[v]; ehp[u]--; ehp[v]--;
            }}
        }}
        long ph_chk=0; for(int i=0;i<E;i++) ph_chk=(ph_chk+Math.abs(ex[i])+Math.abs(ey[i])+ehp[i])%1000000007L;
        System.out.printf("SS_METRIC|game_physics|%.9f|%d%n",(System.nanoTime()-t0)/1e9,ph_chk);

        t0 = System.nanoTime(); int gg={cfg['astar_g']}, R={cfg['astar_r']}, gtot=gg*gg;
        byte[] walls=new byte[gtot]; int[] dist=new int[gtot], q=new int[gtot]; long ast_chk=0;
        for (int gr=0;gr<R;gr++) {{
            for (int gy=0;gy<gg;gy++) for (int gx=0;gx<gg;gx++) {{ walls[gy*gg+gx]=(byte)((((gx*37+gy*91+gr*13)%10)<2)?1:0); dist[gy*gg+gx]=-1; }}
            walls[0]=walls[gtot-1]=0; dist[0]=0; q[0]=0; int head=0,tail=1,vis=1;
            while (head<tail) {{
                int cur=q[head++]; if (cur==gtot-1) break; int cx=cur%gg, cy=cur/gg, nd=dist[cur]+1;
                if (cx+1<gg && walls[cur+1]==0 && dist[cur+1]==-1){{dist[cur+1]=nd;q[tail++]=cur+1;vis++;}}
                if (cx-1>=0 && walls[cur-1]==0 && dist[cur-1]==-1){{dist[cur-1]=nd;q[tail++]=cur-1;vis++;}}
                if (cy+1<gg && walls[cur+gg]==0 && dist[cur+gg]==-1){{dist[cur+gg]=nd;q[tail++]=cur+gg;vis++;}}
                if (cy-1>=0 && walls[cur-gg]==0 && dist[cur-gg]==-1){{dist[cur-gg]=nd;q[tail++]=cur-gg;vis++;}}
            }}
            ast_chk=(ast_chk+dist[gtot-1]+100+vis)%1000000007L;
        }}
        System.out.printf("SS_METRIC|game_pathfind|%.9f|%d%n",(System.nanoTime()-t0)/1e9,ast_chk);

        t0 = System.nanoTime(); int U={cfg['ecs_u']}, CT={cfg['ecs_t']};
        long[] uhp=new long[U],uatk=new long[U],uarm=new long[U],uteam=new long[U],ucd=new long[U];
        for (int i=0;i<U;i++){{uhp[i]=200+(i%5)*40;uatk[i]=18+(i%7)*4;uarm[i]=4+(i%4)*2;uteam[i]=i%2;}}
        long tot_dmg=0;
        for (int ct=0;ct<CT;ct++) for (int i=0;i<U;i++) if (uhp[i]>0) {{
            if (ucd[i]==0) {{
                int bidx=-1; long bhp=999999;
                for (int j=0;j<U;j++) if (uhp[j]>0 && uteam[j]!=uteam[i] && uhp[j]<bhp){{bhp=uhp[j];bidx=j;}}
                if (bidx>=0) {{
                    long dmg=Math.max(1L, uatk[i]-uarm[bidx]); if (((ct+i)%5)==0) dmg*=2;
                    if (dmg>uhp[bidx]) dmg=uhp[bidx]; uhp[bidx]-=dmg; tot_dmg+=dmg; ucd[i]=2;
                }}
            }} else ucd[i]--;
        }}
        long hprem=0; for (long x : uhp) hprem+=x;
        System.out.printf("SS_METRIC|game_combat|%.9f|%d%n",(System.nanoTime()-t0)/1e9,(tot_dmg*131+hprem)%1000000007L);
    }}
}}
"""


# ---------------------------------------------------------------------------
# Compile / Run Orchestration
# ---------------------------------------------------------------------------

def prepare_runner(lang: str, cfg: dict[str, int], spade_bin: Path, tools: dict[str, str | None], env: dict[str, str], tdir: Path):
    if lang in ("spade-aot", "spade-bc", "spade-vm"):
        ss = tdir / "bench.ss"
        if not ss.exists():
            ss.write_text(gen_spadescript(cfg).lstrip(), encoding="utf-8")
        if lang == "spade-vm":
            return [str(spade_bin), "run", str(ss), "--vm"], tdir, "ok"
        if lang == "spade-bc":
            bc = tdir / "bench.ssbc"
            rc, _, err, _, to = run_cmd([str(spade_bin), "compile", str(ss), "-o", str(bc)], env=env)
            if to or rc != 0 or not bc.is_file():
                return None, tdir, f"compile rc={rc}: {err.strip().splitlines()[-1] if err.strip() else ''}"
            return [str(spade_bin), "run", str(bc)], tdir, "ok"
        exe = tdir / ("bench_ss_aot.exe" if os.name == "nt" else "bench_ss_aot")
        rc, _, err, _, to = run_cmd([str(spade_bin), "build", str(ss), "-o", str(exe)], timeout=90, env=env)
        if to or rc != 0 or not exe.is_file():
            return None, tdir, f"build rc={rc}: {err.strip().splitlines()[-1] if err.strip() else ''}"
        return [str(exe)], tdir, "ok"

    tool = tools.get(lang)
    if not tool:
        return None, tdir, "missing toolchain"

    if lang == "python":
        f = tdir / "bench.py"
        f.write_text(gen_python(cfg).lstrip(), encoding="utf-8")
        return [tool, str(f)], tdir, "ok"
    if lang == "php":
        f = tdir / "bench.php"
        f.write_text(gen_php(cfg).lstrip(), encoding="utf-8")
        return [tool, str(f)], tdir, "ok"
    if lang == "node":
        f = tdir / "bench.js"
        f.write_text(gen_node(cfg).lstrip(), encoding="utf-8")
        return [tool, str(f)], tdir, "ok"
    if lang == "c":
        src = tdir / "bench.c"; exe = tdir / "bench_c"
        src.write_text(gen_c(cfg).lstrip(), encoding="utf-8")
        rc, _, err, _, _ = run_cmd([tool, "-O2", str(src), "-o", str(exe)], env=env)
        return ([str(exe)], tdir, "ok") if rc == 0 else (None, tdir, f"gcc rc={rc}: {err.strip()}")
    if lang == "cpp":
        src = tdir / "bench.cpp"; exe = tdir / "bench_cpp"
        src.write_text(gen_cpp(cfg).lstrip(), encoding="utf-8")
        rc, _, err, _, _ = run_cmd([tool, "-O2", "-x", "c++", str(src), "-o", str(exe)], env=env)
        return ([str(exe)], tdir, "ok") if rc == 0 else (None, tdir, f"g++ rc={rc}: {err.strip()}")
    if lang == "rust":
        src = tdir / "bench.rs"; exe = tdir / "bench_rs"
        src.write_text(gen_rust(cfg).lstrip(), encoding="utf-8")
        rc, _, err, _, _ = run_cmd([tool, "-O", str(src), "-o", str(exe)], timeout=90, env=env)
        return ([str(exe)], tdir, "ok") if rc == 0 else (None, tdir, f"rustc rc={rc}: {err.strip()}")
    if lang == "go":
        gdir = tdir / "gobench"; gdir.mkdir(exist_ok=True)
        (gdir / "main.go").write_text(gen_go(cfg).lstrip(), encoding="utf-8")
        exe = gdir / "bench_go"
        rc, _, err, _, _ = run_cmd([tool, "build", "-o", str(exe), "main.go"], timeout=90, env=env, cwd=gdir)
        return ([str(exe)], gdir, "ok") if rc == 0 else (None, gdir, f"go build rc={rc}: {err.strip()}")
    if lang == "java":
        jdir = tdir / "javabench"; jdir.mkdir(exist_ok=True)
        (jdir / "Bench.java").write_text(gen_java(cfg).lstrip(), encoding="utf-8")
        rc, _, err, _, _ = run_cmd([tool, "Bench.java"], timeout=60, env=env, cwd=jdir)
        java_bin = shutil.which("java", path=env.get("PATH")) or "java"
        return ([java_bin, "Bench"], jdir, "ok") if rc == 0 else (None, jdir, f"javac rc={rc}: {err.strip()}")
    if lang == "csharp":
        csdir = tdir / "csbench"; csdir.mkdir(exist_ok=True)
        rc_v, v_out, _, _, _ = run_cmd([tool, "--version"], env=env)
        maj = v_out.strip().split(".")[0] if rc_v == 0 and v_out.strip() else "8"
        tfm = f"net{maj}.0" if maj.isdigit() else "net8.0"
        (csdir / "Bench.csproj").write_text(
            f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType><TargetFramework>{tfm}</TargetFramework><ImplicitUsings>disable</ImplicitUsings></PropertyGroup></Project>\n',
            encoding="utf-8",
        )
        (csdir / "Program.cs").write_text(gen_csharp(cfg).lstrip(), encoding="utf-8")
        rc, out, err, _, _ = run_cmd([tool, "build", "-c", "Release", "--nologo", "-v", "q"], timeout=120, env=env, cwd=csdir)
        dll = csdir / "bin" / "Release" / tfm / "Bench.dll"
        if rc != 0 or not dll.is_file():
            return None, csdir, f"dotnet build rc={rc}: {(err or out).strip().splitlines()[-1] if (err or out).strip() else ''}"
        return ([tool, str(dll)], csdir, "ok")
    if lang == "gdscript":
        gddir = tdir / "gdbench"; gddir.mkdir(exist_ok=True)
        (gddir / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Bench"\n', encoding="utf-8")
        (gddir / "bench.gd").write_text(gen_gdscript(cfg).lstrip(), encoding="utf-8")
        return [tool, "--headless", "--path", str(gddir), "-s", "res://bench.gd"], gddir, "ok"
    return None, tdir, "unknown"


def parse_metrics(stdout: str) -> dict[str, tuple[float, str]]:
    res: dict[str, tuple[float, str]] = {}
    for ln in stdout.splitlines():
        if not ln.startswith("SS_METRIC|"):
            continue
        parts = ln.strip().split("|")
        if len(parts) != 4:
            continue
        _, name, sec_s, chk = parts
        try:
            res[name] = (float(sec_s) * 1000.0, chk)
        except ValueError:
            pass
    return res


def fmt_ms(ms: float) -> str:
    if ms < 0.01:
        return f"{ms * 1000.0:6.2f} us"
    if ms < 1000.0:
        return f"{ms:6.2f} ms"
    return f"{ms / 1000.0:6.3f}  s"



def diagnose_slowdown(mname: str, vm_ms: float | None, nat_ms: float | None, c_ms: float | None, sec: dict | None = None) -> str:
    notes: list[str] = []
    if sec:
        tot = (sec.get("fast_ops", 0) + sec.get("orig_ops", 0) + sec.get("unlowered_ops", 0)) or 1
        fast_pct = sec.get("fast_ops", 0) * 100.0 / tot
        list_pct = sec.get("list_ops", 0) * 100.0 / tot
        cold_pct = sec.get("cold_ops", 0) * 100.0 / tot
        misses = sec.get("var_cache_misses", 0)
        hits = sec.get("var_cache_hits", 0)
        calls = sec.get("fn_calls", 0)
        b_ns = sec.get("builtin_ns", 0)
        gc_ns = sec.get("gc_ns", 0)
        wall = sec.get("wall_ns", 0) or 1
        top_fn = sec.get("top_fn", "")
        top_fn_pct = sec.get("top_fn_ns", 0) * 100.0 / wall
        if calls >= 1000:
            notes.append(f"{calls:,} fn calls (top: {top_fn} {top_fn_pct:.0f}%)")
        elif top_fn:
            notes.append(f"top fn: {top_fn} ({top_fn_pct:.0f}%)")
        if misses >= 500:
            tv = sec.get("top_var", "")
            tv_tag = f" {tv}" if tv else ""
            notes.append(f"{misses:,} var misses{tv_tag}")
        elif hits >= 2000:
            notes.append(f"{hits:,} top-level var hits")
        if list_pct >= 12.0:
            notes.append(f"list idx {list_pct:.0f}% ops")
        if b_ns * 100.0 / wall >= 12.0:
            notes.append(f"builtins {b_ns*100.0/wall:.0f}%")
        if gc_ns * 100.0 / wall >= 5.0:
            notes.append(f"GC {gc_ns/1e6:.2f}ms")
        if fast_pct < 65.0:
            notes.append(f"only {fast_pct:.0f}% FastOp")
        if cold_pct >= 5.0:
            notes.append(f"cold {cold_pct:.1f}%")
    if nat_ms and c_ms and c_ms > 0 and (nat_ms / c_ms) > 5.0:
        notes.append(f"Nat/C {nat_ms/c_ms:.1f}x")
    if not notes and vm_ms and nat_ms and nat_ms > 0:
        notes.append(f"VM dispatch ({vm_ms/nat_ms:.1f}x VM/Nat)")
    return "; ".join(notes[:3])


def run_vm_profile(cfg: dict[str, int], spade_bin: Path, env: dict[str, str]) -> dict | None:
    src = gen_spadescript(cfg).lstrip()
    src_lines = src.splitlines()
    section_by_line: dict[int, str] = {}
    cur_sec = "setup"
    for idx, ln in enumerate(src_lines, 1):
        st = ln.strip()
        if st.startswith("// ---") and st.endswith("---"):
            cur_sec = st.strip("/- ").strip()
        section_by_line[idx] = cur_sec

    with tempfile.TemporaryDirectory(prefix="ss_prof_") as tmp:
        ss = Path(tmp) / "prof.ss"
        ss.write_text(src, encoding="utf-8")
        penv = env.copy()
        penv["SPADE_PROFILE"] = "1"
        rc, out, err, dt, to = run_cmd([str(spade_bin), "run", str(ss), "--vm"], timeout=90.0, env=penv)
        if to or rc != 0:
            print(f"[profile] Failed to run profiler: rc={rc} to={to} {err.strip()}")
            return None
        prof = None
        for ln in err.splitlines():
            if ln.startswith("SPADE_PROFILE_JSON="):
                prof = json.loads(ln[len("SPADE_PROFILE_JSON="):])
                break
        if not prof:
            print("[profile] No SPADE_PROFILE_JSON found on stderr.")
            return None

        tot_ops = prof["total_ops"] or 1
        tot_ns = prof["total_ns"] or 1
        load_ms = prof.get("load_ns", 0) / 1e6
        wall_ms = prof.get("wall_ns", 0) / 1e6
        fast_pct = prof.get("fast_ops", 0) * 100.0 / tot_ops
        orig_pct = prof.get("orig_ops", 0) * 100.0 / tot_ops
        unlow_pct = prof.get("unlowered_ops", 0) * 100.0 / tot_ops
        cold_pct = prof.get("cold_ops", 0) * 100.0 / tot_ops
        vc_hits = prof.get("var_cache_hits", 0)
        vc_miss = prof.get("var_cache_misses", 0)
        vc_tot = vc_hits + vc_miss
        vc_rate = (vc_hits * 100.0 / vc_tot) if vc_tot > 0 else 100.0

        print(f"\n================ SPADESCRIPT VM EXECUTION PROFILE ({tot_ops:,} ops) ================")
        print(f"  Phase Split   : Compile/Load = {load_ms:6.2f} ms | VM Wall = {wall_ms:6.2f} ms | Total = {load_ms + wall_ms:6.2f} ms")
        print(f"  Dispatch Path : FastOp = {fast_pct:5.1f}% | Orig->step_one = {orig_pct:5.1f}% | Unlowered = {unlow_pct:4.1f}% | Cold = {cold_pct:4.2f}%")
        print(f"  Runtime Costs : User calls = {prof.get('fn_calls', 0):,} | Builtins = {prof.get('builtin_calls', 0):,} ({prof.get('builtin_ns', 0)/1e6:.2f} ms) | GC = {prof.get('gc_runs', 0)} runs, {prof.get('gc_freed', 0):,} freed ({prof.get('gc_ns', 0)/1e6:.2f} ms)")
        print(f"  Global Lookup : var_cache {vc_hits:,} hits / {vc_miss:,} misses ({vc_rate:.1f}% hit rate) | List ops = {prof.get('list_ops', 0):,}")

        if prof.get("funcs"):
            tot_self = sum(f["self_ns"] for f in prof["funcs"]) or 1
            print("\n  Top Functions (exact self-time, excluding builtins & GC):")
            for f in prof["funcs"][:10]:
                pct = f["self_ns"] * 100.0 / tot_self
                avg_ns = (f["self_ns"] / f["calls"]) if f["calls"] > 0 else 0.0
                print(f"    {f['name']:<20} {f['self_ns']/1e6:7.2f} ms ({pct:5.1f}%) | {f['calls']:>8,} calls ({avg_ns:6.0f} ns/call) | {f['ops']:>9,} ops")

        print("\n  Top Operations (exact counts + calibrated 1/32 sampled time):")
        for item in prof["ops"][:12]:
            op_pct = item["count"] * 100.0 / tot_ops
            tm_pct = item["ns"] * 100.0 / tot_ns
            print(f"    {item['op']:<22} {item['count']:>10,} ops ({op_pct:5.1f}%) | {item['ns']/1e6:7.2f} ms ({tm_pct:5.1f}%)")

        if prof.get("builtins"):
            print("\n  Top Builtins (exact calls & time):")
            for b in prof["builtins"][:8]:
                print(f"    {b['name']:<22} {b['calls']:>10,} calls | {b['ns']/1e6:7.2f} ms")

        if prof.get("vars"):
            print("\n  Top Global/Function-Escape Variable Lookups (LoadVar/StoreVar):")
            for v in prof["vars"][:8]:
                print(f"    {v['name']:<22} {v['count']:>10,} hits")

        if prof.get("lines"):
            print("\n  Hottest Source Lines (calibrated 1/32 sampled):")
            for linfo in prof["lines"][:8]:
                lno = linfo["line"]
                sec = section_by_line.get(lno, "?")
                snippet = src_lines[lno - 1].strip() if 1 <= lno <= len(src_lines) else ""
                if len(snippet) > 68:
                    snippet = snippet[:65] + "..."
                tm_pct = linfo["ns"] * 100.0 / tot_ns
                print(f"    L{lno:<4} ({tm_pct:4.1f}% | ~{linfo['count']:>8,} ops) [{sec}]  {snippet}")
        return prof

def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark all languages vs SpadeScript (Sort, Math, Game Logic)")
    ap.add_argument("--bin", default="", help="Path to spadescript binary")
    ap.add_argument("--preset", choices=("quick", "default", "heavy"), default="default")
    ap.add_argument("--runs", type=int, default=2, help="Timed runs per language (default: 2)")
    ap.add_argument("--warmup", type=int, default=1, help="Warmup runs per language (default: 1)")
    ap.add_argument("--timeout", type=float, default=45.0)
    ap.add_argument("--langs", default="", help=f"Comma-separated subset of {','.join(ALL_LANGS)}")
    ap.add_argument("--suite", default="", help="Comma-separated metric filter (e.g. game_physics,sort_quick)")
    ap.add_argument("--no-install", action="store_true", help="Do not auto-download missing runtimes")
    ap.add_argument("--json", default="", help="Save results JSON")
    ap.add_argument("--profile", action="store_true", help="Profile SpadeScript VM hotspots & slowdown causes")
    args = ap.parse_args()

    req_langs = [x.strip() for x in args.langs.split(",") if x.strip()] if args.langs else list(ALL_LANGS)
    metric_filter = {x.strip() for x in args.suite.split(",") if x.strip()}
    cfg = PRESETS[args.preset]
    spade_bin = find_spade_bin(args.bin)

    print(f"SpadeScript Binary: {spade_bin}")
    print(f"Preset: {args.preset} | runs={args.runs} warmup={args.warmup} | auto-install={not args.no_install}")
    tools, env = resolve_toolchains(req_langs, auto_install=not args.no_install)

    print("\n=== Toolchains ===")
    for lg in req_langs:
        if lg.startswith("spade-"):
            print(f"  [ready] {LABELS[lg]:<18} -> {spade_bin}")
        elif tools.get(lg):
            print(f"  [ready] {LABELS[lg]:<18} -> {tools[lg]}")
        else:
            print(f"  [skip ] {LABELS[lg]:<18} -> unavailable")

    results: dict[str, dict[str, dict]] = {}
    notes: dict[str, str] = {}

    with tempfile.TemporaryDirectory(prefix="ss_all_lang_") as tmp:
        tdir = Path(tmp)
        for lg in req_langs:
            print(f"\n[run] {LABELS[lg]} ...")
            argv, cwd, note = prepare_runner(lg, cfg, spade_bin, tools, env, tdir)
            notes[lg] = note
            if not argv:
                print(f"  -> skipped ({note})")
                continue

            for _ in range(max(0, args.warmup)):
                rc, _, err, _, to = run_cmd(argv, timeout=args.timeout, env=env, cwd=cwd)
                if to or rc != 0:
                    notes[lg] = "timeout" if to else f"rc={rc}: {err.strip().splitlines()[-1] if err.strip() else ''}"
                    argv = None
                    break
            if not argv:
                print(f"  -> failed warmup ({notes[lg]})")
                continue

            samples: dict[str, list[float]] = {}
            checks: dict[str, str] = {}
            ok_all = True
            for _ in range(max(1, args.runs)):
                rc, out, err, _, to = run_cmd(argv, timeout=args.timeout, env=env, cwd=cwd)
                if to or rc != 0:
                    notes[lg] = "timeout" if to else f"rc={rc}: {err.strip().splitlines()[-1] if err.strip() else ''}"
                    ok_all = False
                    break
                parsed = parse_metrics(out)
                if not parsed:
                    notes[lg] = "no SS_METRIC lines emitted"
                    ok_all = False
                    break
                for mname, (ms, chk) in parsed.items():
                    samples.setdefault(mname, []).append(ms)
                    checks[mname] = chk

            if ok_all:
                for mname, ms_list in samples.items():
                    if metric_filter and mname not in metric_filter:
                        continue
                    results.setdefault(mname, {})[lg] = {
                        "min_ms": min(ms_list),
                        "median_ms": statistics.median(ms_list),
                        "check": checks[mname],
                    }
                print(f"  -> OK ({len(samples)} metrics)")
            else:
                print(f"  -> failed ({notes[lg]})")

    if not results:
        print("\n[err] No benchmark results collected.")
        return 1

    active_langs = [lg for lg in req_langs if any(lg in mdata for mdata in results.values())]
    metrics_order = [
        "sort_bubble", "sort_insertion", "sort_merge", "sort_quick",
        "math_sieve", "math_matmul", "math_mandelbrot",
        "game_physics", "game_pathfind", "game_combat",
    ]
    metrics_order = [m for m in metrics_order if m in results] + [m for m in results if m not in metrics_order]

    print(f"\n================ ALL-LANGUAGE COMPARISON ({args.preset}) ================")
    header = f"  {'Benchmark':<16} | " + " | ".join(f"{LABELS[lg]:>16}" for lg in active_langs) + " | Parity"
    print("-" * len(header))
    print(header)
    print("-" * len(header))

    geomean_vs_py: dict[str, list[float]] = {lg: [] for lg in active_langs}
    geomean_vs_vm: dict[str, list[float]] = {lg: [] for lg in active_langs}

    for mname in metrics_order:
        mdata = results[mname]
        chks = {d["check"] for d in mdata.values()}
        parity = "OK" if len(chks) == 1 else f"MISMATCH({len(chks)})"
        py_t = mdata.get("python", {}).get("min_ms")
        vm_t = mdata.get("spade-vm", {}).get("min_ms")
        cells = []
        for lg in active_langs:
            d = mdata.get(lg)
            if not d:
                cells.append(f"{'N/A':>16}")
            else:
                cells.append(f"{fmt_ms(d['min_ms']):>16}")
                if py_t and d["min_ms"] > 0:
                    geomean_vs_py[lg].append(py_t / d["min_ms"])
                if vm_t and d["min_ms"] > 0:
                    geomean_vs_vm[lg].append(vm_t / d["min_ms"])
        print(f"  {mname:<16} | " + " | ".join(cells) + f" | {parity}")
    print("-" * len(header))

    use_py = any(geomean_vs_py.values())
    rmap = geomean_vs_py if use_py else geomean_vs_vm
    ref = "Python 3" if use_py else "Spade (VM)"
    scores = []
    for lg in active_langs:
        vals = rmap[lg]
        if vals:
            gm = math.exp(sum(math.log(v) for v in vals) / len(vals))
            scores.append((lg, gm, len(vals)))
    scores.sort(key=lambda x: x[1], reverse=True)
    max_gm = max(g for _, g, _ in scores) if scores else 1.0

    print(f"\n=== OVERALL GEOMETRIC MEAN SPEEDUP vs {ref} (Sort + Math + Game Logic) ===")
    for lg, gm, cnt in scores:
        filled = max(1, int((math.log1p(gm) / math.log1p(max_gm)) * 38))
        print(f"  {LABELS[lg]:<18} | {'#' * filled:<38} {gm:8.2f}x ({cnt} metrics)")

    prof_data = None
    if args.profile:
        prof_data = run_vm_profile(cfg, spade_bin, env)
        sec_map = {s["name"]: s for s in (prof_data or {}).get("sections", [])}
        print("\n================ SLOWDOWN & GAP ANALYSIS ================")
        print(f"  {'Benchmark':<16} | {'VM ms':>9} | {'Native ms':>10} | {'C ms':>9} | {'VM/Nat':>7} | {'Fast%':>6} | Measured Bottleneck")
        print("-" * 124)
        for mname in metrics_order:
            md = results[mname]
            vm_ms = md.get("spade-vm", {}).get("min_ms")
            nat_ms = md.get("spade-aot", {}).get("min_ms")
            c_ms = md.get("c", {}).get("min_ms")
            sec = sec_map.get(mname)
            vm_s = fmt_ms(vm_ms) if vm_ms is not None else "N/A"
            nat_s = fmt_ms(nat_ms) if nat_ms is not None else "N/A"
            c_s = fmt_ms(c_ms) if c_ms is not None else "N/A"
            r_vn = f"{vm_ms/nat_ms:6.1f}x" if (vm_ms and nat_ms and nat_ms > 0) else "N/A"
            if sec:
                stot = (sec.get("fast_ops", 0) + sec.get("orig_ops", 0) + sec.get("unlowered_ops", 0)) or 1
                fast_s = f"{sec.get('fast_ops', 0) * 100.0 / stot:5.1f}%"
            else:
                fast_s = "N/A"
            diag = diagnose_slowdown(mname, vm_ms, nat_ms, c_ms, sec)
            print(f"  {mname:<16} | {vm_s:>9} | {nat_s:>10} | {c_s:>9} | {r_vn:>7} | {fast_s:>6} | {diag}")

    if args.json:
        out_p = Path(args.json)
        payload = {"preset": args.preset, "results": results, "notes": notes}
        if prof_data is not None:
            payload["profile"] = prof_data
        out_p.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nSaved JSON -> {out_p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
