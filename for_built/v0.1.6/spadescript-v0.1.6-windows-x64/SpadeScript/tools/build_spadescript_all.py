#!/usr/bin/env python3
"""
Unified multi-OS, multi-language, and web packager/compiler for SpadeScript.

- Collects `.ss` scripts from `libraries/` and `examples/` (plus optional extra paths).
- Computes 64-bit FNV-1a hashes and optionally emits `SPADESCRIPT_WAIT_WARM:<files>`.
- Builds/packages OS bundles under `dist/os/<os>` (`linux`, `windows`, `macos`).
- Generates language bindings/wrappers under `dist/lang/<lang>` (`c`, `cpp`, `rust`,
  `csharp`, `python`, `js`, `ts`, `go`, `java`, `lua`, `gdscript`, `bash`).
- Generates a runnable web bundle under `dist/web/` with `index.html`, `runner.js`,
  embedded script metadata/FNV-1a hashes, and a quick local launcher (`serve_web.sh`).
"""

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple


OS_PROFILES: Dict[str, Dict[str, Optional[str]]] = {
    "linux": {
        "rust_triple": "x86_64-unknown-linux-gnu",
        "bin_name": "spadescript",
        "launcher_name": "run_spadescript.sh",
    },
    "windows": {
        "rust_triple": "x86_64-pc-windows-gnu",
        "bin_name": "spadescript.exe",
        "launcher_name": "run_spadescript.bat",
    },
    "macos": {
        "rust_triple": "x86_64-apple-darwin",
        "bin_name": "spadescript",
        "launcher_name": "run_spadescript.sh",
    },
}

LANG_TARGETS = [
    "c",
    "cpp",
    "rust",
    "csharp",
    "python",
    "js",
    "ts",
    "go",
    "java",
    "lua",
    "gdscript",
    "bash",
]


def fnv1a_64(data: bytes) -> int:
    h = 0xCBF29CE484222325
    for b in data:
        h ^= b
        h = (h * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def sanitize_ident(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"fn_{cleaned}"
    return cleaned


def extract_fn_names(source_text: str) -> List[str]:
    return re.findall(r"^\s*fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", source_text, flags=re.MULTILINE)


def find_host_binary(repo_root: pathlib.Path) -> Optional[pathlib.Path]:
    env_bin = os.environ.get("SPADESCRIPT_BIN")
    if env_bin and pathlib.Path(env_bin).exists():
        return pathlib.Path(env_bin)

    for cand in [
        repo_root / "target" / "release" / "spadescript",
        repo_root / "target" / "debug" / "spadescript",
        repo_root / "dist" / "linux" / "spadescript",
    ]:
        if cand.exists() and os.access(cand, os.X_OK):
            return cand

    found = shutil.which("spadescript")
    return pathlib.Path(found) if found else None


def find_cargo_artifact(
    repo_root: pathlib.Path, triple: Optional[str], bin_name: str
) -> Optional[pathlib.Path]:
    if triple:
        for profile in ("release", "debug"):
            p = repo_root / "target" / triple / profile / bin_name
            if p.exists():
                return p
    for profile in ("release", "debug"):
        p = repo_root / "target" / profile / bin_name
        if p.exists():
            return p
    return None


def try_cargo_build(repo_root: pathlib.Path, triple: str) -> Tuple[bool, str]:
    cargo = shutil.which("cargo")
    if not cargo:
        return False, "cargo not found in PATH"
    proc = subprocess.run(
        [cargo, "build", "--release", "--target", triple],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        return True, f"built via cargo ({triple})"
    err = (proc.stderr or proc.stdout or "").strip().splitlines()
    tail = err[-1] if err else "cargo build failed"
    return False, f"cargo ({triple}) failed: {tail}"


def collect_ss_files(repo_root: pathlib.Path, extra_paths: List[str]) -> List[pathlib.Path]:
    sources: List[pathlib.Path] = []
    for folder in ("libraries", "examples"):
        d = repo_root / folder
        if d.exists():
            sources.extend(sorted(d.rglob("*.ss")))

    for raw in extra_paths:
        p = pathlib.Path(raw)
        if not p.is_absolute():
            p = repo_root / p
        if p.is_dir():
            sources.extend(sorted(p.rglob("*.ss")))
        elif p.is_file():
            sources.append(p)

    unique: List[pathlib.Path] = []
    seen = set()
    for item in sources:
        rp = item.resolve()
        if rp not in seen and rp.exists():
            seen.add(rp)
            unique.append(item)
    return unique


def write_launcher(os_name: str, os_dir: pathlib.Path, bin_name: str, entry_rel: str) -> pathlib.Path:
    if os_name == "windows":
        bat_path = os_dir / "run_spadescript.bat"
        bat_path.write_text(
            f"""@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "BIN=%SCRIPT_DIR%bin\\{bin_name}"
set "ENTRY=%SCRIPT_DIR%{entry_rel}"

if exist "%BIN%" (
    "%BIN%" "%ENTRY%" %*
) else (
    echo [info] No Windows binary bundled at "%BIN%". Entry script: "%ENTRY%"
)
""",
            encoding="utf-8",
        )
        return bat_path

    sh_path = os_dir / "run_spadescript.sh"
    sh_path.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
BIN="$SCRIPT_DIR/bin/{bin_name}"
ENTRY="$SCRIPT_DIR/{entry_rel}"

if [ -x "$BIN" ]; then
    "$BIN" "$ENTRY" "$@"
elif command -v spadescript >/dev/null 2>&1; then
    spadescript "$ENTRY" "$@"
else
    echo "[info] No bundled binary for {os_name} at $BIN; entry script is $ENTRY"
fi
""",
        encoding="utf-8",
    )
    sh_path.chmod(0o755)
    return sh_path


def emit_lang_file(
    lang: str,
    script_path: pathlib.Path,
    source_text: str,
    fnv_hex: str,
    lang_out_dir: pathlib.Path,
) -> pathlib.Path:
    lang_out_dir.mkdir(parents=True, exist_ok=True)
    stem = script_path.stem
    ident_stem = sanitize_ident(stem)
    fns = [sanitize_ident(f) for f in extract_fn_names(source_text)]
    escaped_src = source_text.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')

    if lang == "c":
        out = lang_out_dir / f"{ident_stem}.c"
        fn_defs = "\n".join(f"void ss_{fn}(void) {{}}" for fn in fns)
        out.write_text(
            f"""#include <stdio.h>

/* SpadeScript C wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex}) */
{fn_defs}

int main(void) {{
    printf("SpadeScript [C] {script_path.name} [0x{fnv_hex}]\\n");
    return 0;
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "cpp":
        out = lang_out_dir / f"{ident_stem}.cpp"
        fn_defs = "\n".join(f"inline void {fn}() {{}}" for fn in fns)
        out.write_text(
            f"""#include <iostream>

// SpadeScript C++ wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
namespace spadescript::{ident_stem} {{
{fn_defs}
}}

int main() {{
    std::cout << "SpadeScript [C++] {script_path.name} [0x{fnv_hex}]\\n";
    return 0;
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "rust":
        out = lang_out_dir / f"{ident_stem}.rs"
        fn_defs = "\n".join(f"pub fn {fn}() {{}}" for fn in fns)
        out.write_text(
            f"""// SpadeScript Rust wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
pub const SOURCE_FNV1A_64: u64 = 0x{fnv_hex};
{fn_defs}

fn main() {{
    println!("SpadeScript [Rust] {script_path.name} [0x{fnv_hex}]");
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "csharp":
        out = lang_out_dir / f"{ident_stem}.cs"
        fn_defs = "\n    ".join(f"public static void {fn}() {{}}" for fn in fns)
        out.write_text(
            f"""using System;

// SpadeScript C# wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
public static class SpadeScript_{ident_stem}
{{
    public const ulong SourceFnv1a64 = 0x{fnv_hex}UL;
    {fn_defs}

    public static void Main()
    {{
        Console.WriteLine("SpadeScript [C#] {script_path.name} [0x{fnv_hex}]");
    }}
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "python":
        out = lang_out_dir / f"{ident_stem}.py"
        fn_defs = "\n".join(f"def {fn}(*args, **kwargs):\n    pass\n" for fn in fns)
        out.write_text(
            f'''"""SpadeScript Python wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})"""

SOURCE_FNV1A_64 = 0x{fnv_hex}
RAW_SOURCE = """{escaped_src}"""

{fn_defs}

if __name__ == "__main__":
    print(f"SpadeScript [Python] {script_path.name} [0x{fnv_hex}]")
''',
            encoding="utf-8",
        )
        return out

    if lang == "js":
        out = lang_out_dir / f"{ident_stem}.js"
        fn_defs = "\n".join(f"export function {fn}() {{}}" for fn in fns)
        out.write_text(
            f"""// SpadeScript JS wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
export const SOURCE_FNV1A_64 = "0x{fnv_hex}";
{fn_defs}

console.log("SpadeScript [JS] {script_path.name} [0x{fnv_hex}]");
""",
            encoding="utf-8",
        )
        return out

    if lang == "ts":
        out = lang_out_dir / f"{ident_stem}.ts"
        fn_defs = "\n".join(f"export function {fn}(..._args: unknown[]): void {{}}" for fn in fns)
        out.write_text(
            f"""// SpadeScript TS wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
export const SOURCE_FNV1A_64 = "0x{fnv_hex}" as const;
{fn_defs}

console.log("SpadeScript [TS] {script_path.name} [0x{fnv_hex}]");
""",
            encoding="utf-8",
        )
        return out

    if lang == "go":
        out = lang_out_dir / f"{ident_stem}.go"
        fn_defs = "\n".join(f"func {sanitize_ident(fn.capitalize())}() {{}}" for fn in fns)
        out.write_text(
            f"""package main

import "fmt"

// SpadeScript Go wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
const SourceFnv1a64 uint64 = 0x{fnv_hex}
{fn_defs}

func main() {{
\tfmt.Printf("SpadeScript [Go] {script_path.name} [0x%x]\\n", SourceFnv1a64)
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "java":
        cls = f"SpadeScript_{ident_stem}"
        out = lang_out_dir / f"{cls}.java"
        fn_defs = "\n    ".join(f"public static void {fn}() {{}}" for fn in fns)
        out.write_text(
            f"""// SpadeScript Java wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
public class {cls} {{
    public static final long SOURCE_FNV1A_64 = 0x{fnv_hex}L;
    {fn_defs}

    public static void main(String[] args) {{
        System.out.println("SpadeScript [Java] {script_path.name} [0x{fnv_hex}]");
    }}
}}
""",
            encoding="utf-8",
        )
        return out

    if lang == "lua":
        out = lang_out_dir / f"{ident_stem}.lua"
        fn_defs = "\n".join(f"function M.{fn}() end" for fn in fns)
        out.write_text(
            f"""-- SpadeScript Lua wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
local M = {{}}
M.SOURCE_FNV1A_64 = "0x{fnv_hex}"
{fn_defs}

print("SpadeScript [Lua] {script_path.name} [0x{fnv_hex}]")
return M
""",
            encoding="utf-8",
        )
        return out

    if lang == "gdscript":
        out = lang_out_dir / f"{ident_stem}.gd"
        fn_defs = "\n".join(f"func {fn}() -> void:\n\tpass\n" for fn in fns)
        out.write_text(
            f"""extends Node
# SpadeScript GDScript wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})

const SOURCE_FNV1A_64 := "0x{fnv_hex}"

{fn_defs}
func _ready() -> void:
\tprint("SpadeScript [GDScript] {script_path.name} [0x{fnv_hex}]")
""",
            encoding="utf-8",
        )
        return out

    out = lang_out_dir / f"{ident_stem}.sh"
    fn_defs = "\n".join(f"{fn}() {{ :; }}" for fn in fns)
    out.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
# SpadeScript Bash wrapper for {script_path.name} (FNV1a-64: 0x{fnv_hex})
SOURCE_FNV1A_64="0x{fnv_hex}"
{fn_defs}
echo "SpadeScript [Bash] {script_path.name} [$SOURCE_FNV1A_64]"
""",
        encoding="utf-8",
    )
    out.chmod(0o755)
    return out


def build_web_bundle(
    repo_root: pathlib.Path,
    ss_files: List[pathlib.Path],
    hashes: Dict[str, str],
) -> pathlib.Path:
    web_dir = repo_root / "dist" / "web"
    scripts_dir = web_dir / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)

    bundle_items = []
    for f in ss_files:
        rel = str(f.relative_to(repo_root)) if f.is_relative_to(repo_root) else f.name
        dest = scripts_dir / f.name
        shutil.copy2(f, dest)
        bundle_items.append(
            {
                "path": rel,
                "web_url": f"scripts/{f.name}",
                "fnv1a_64": hashes.get(rel, ""),
                "source": f.read_text(encoding="utf-8", errors="replace"),
            }
        )

    (web_dir / "bundle.json").write_text(json.dumps(bundle_items, indent=2) + "\n", encoding="utf-8")

    (web_dir / "runner.js").write_text(
        """export async function loadSpadeScriptBundle() {
  const res = await fetch("./bundle.json", { cache: "no-store" });
  if (!res.ok) throw new Error(`Failed to load bundle.json: ${res.status}`);
  return res.json();
}

export function warmSignal(targets) {
  return `SPADESCRIPT_WAIT_WARM:${targets.join(",")}`;
}
""",
        encoding="utf-8",
    )

    (web_dir / "index.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>SpadeScript Web Runner</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 2rem; background: #111318; color: #eef1f6; }
    select, button, pre { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    select, button { padding: 0.45rem 0.75rem; background: #1d222c; color: #eef1f6; border: 1px solid #343d4e; border-radius: 6px; }
    button { cursor: pointer; }
    pre { background: #0b0d11; padding: 1rem; border-radius: 8px; border: 1px solid #262d3a; overflow-x: auto; }
    .meta { color: #9fb0c7; font-size: 0.9rem; margin-bottom: 1rem; }
  </style>
</head>
<body>
  <h1>SpadeScript Web Runner</h1>
  <div class="meta">Bundles scripts from <code>libraries/</code> and <code>examples/</code> with FNV-1a hashes.</div>
  <div>
    <label for="scriptSelect">Script:</label>
    <select id="scriptSelect"></select>
    <button id="warmBtn" type="button">Emit Warm Signal</button>
  </div>
  <h3>Warm-Up / Output</h3>
  <pre id="warmOut">Waiting...</pre>
  <h3>Source</h3>
  <pre id="srcOut">Loading...</pre>
  <script type="module">
    import { loadSpadeScriptBundle, warmSignal } from "./runner.js";
    const select = document.getElementById("scriptSelect");
    const warmOut = document.getElementById("warmOut");
    const srcOut = document.getElementById("srcOut");
    const warmBtn = document.getElementById("warmBtn");

    const bundle = await loadSpadeScriptBundle();
    for (const item of bundle) {
      const opt = document.createElement("option");
      opt.value = item.path;
      opt.textContent = `${item.path} (${item.fnv1a_64})`;
      select.appendChild(opt);
    }

    function renderSelected() {
      const chosen = bundle.find((b) => b.path === select.value) || bundle[0];
      if (!chosen) {
        srcOut.textContent = "(no .ss scripts bundled)";
        return;
      }
      srcOut.textContent = chosen.source;
      warmOut.textContent = `Ready: ${chosen.path} | FNV1a-64: ${chosen.fnv1a_64}`;
    }

    select.addEventListener("change", renderSelected);
    warmBtn.addEventListener("click", () => {
      const paths = select.value ? [select.value] : bundle.map((b) => b.path);
      warmOut.textContent = warmSignal(paths);
    });
    renderSelected();
  </script>
</body>
</html>
""",
        encoding="utf-8",
    )

    serve_sh = web_dir / "serve_web.sh"
    serve_sh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
WEB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${1:-8080}"
echo "Serving SpadeScript Web Runner at http://0.0.0.0:${PORT}"
exec python3 -m http.server "$PORT" --directory "$WEB_DIR"
""",
        encoding="utf-8",
    )
    serve_sh.chmod(0o755)
    return web_dir


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build/package SpadeScript across OSes, languages, and web."
    )
    parser.add_argument(
        "--os",
        default="linux,windows,macos",
        help="Comma-separated OS targets (linux,windows,macos) or 'none'",
    )
    parser.add_argument(
        "--langs",
        default="all",
        help=f"Comma-separated language targets or 'all'/'none'. Options: {','.join(LANG_TARGETS)}",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        default=True,
        help="Include web runner bundle under dist/web (default: enabled)",
    )
    parser.add_argument(
        "--no-web",
        action="store_true",
        help="Skip generating the web bundle",
    )
    parser.add_argument(
        "--compile-missing",
        action="store_true",
        help="Attempt `cargo build --release --target <triple>` for missing OS binaries",
    )
    parser.add_argument(
        "--emit-warm",
        action="store_true",
        help="Emit SPADESCRIPT_WAIT_WARM:<files> to stdout before building",
    )
    parser.add_argument("extra_scripts", nargs="*", help="Extra .ss files or directories")
    args = parser.parse_args()

    repo_root = pathlib.Path("/home/root1/SpadeScript")
    if not repo_root.exists():
        repo_root = pathlib.Path.cwd()

    ss_files = collect_ss_files(repo_root, args.extra_scripts)
    if args.emit_warm and ss_files:
        print("SPADESCRIPT_WAIT_WARM:" + ",".join(str(p) for p in ss_files), flush=True)

    hashes: Dict[str, str] = {}
    for f in ss_files:
        rel = str(f.relative_to(repo_root)) if f.is_relative_to(repo_root) else f.name
        hashes[rel] = f"0x{fnv1a_64(f.read_bytes()):016x}"

    # 1. OS bundles
    if args.os.strip().lower() != "none":
        host_bin = find_host_binary(repo_root)
        selected_oses = [o.strip().lower() for o in args.os.split(",") if o.strip()]
        for os_name in selected_oses:
            profile = OS_PROFILES.get(os_name)
            if not profile:
                print(f"[warn] Unknown OS target: {os_name}", file=sys.stderr)
                continue

            os_dir = repo_root / "dist" / "os" / os_name
            bin_dir = os_dir / "bin"
            lib_dir = os_dir / "libraries"
            bin_dir.mkdir(parents=True, exist_ok=True)
            lib_dir.mkdir(parents=True, exist_ok=True)

            triple = profile["rust_triple"]
            bin_name = profile["bin_name"] or "spadescript"
            artifact = find_cargo_artifact(repo_root, triple, bin_name)
            if not artifact and os_name == "linux" and host_bin:
                artifact = host_bin

            note = "existing artifact"
            if not artifact and args.compile_missing and triple:
                ok, msg = try_cargo_build(repo_root, triple)
                note = msg
                if ok:
                    artifact = find_cargo_artifact(repo_root, triple, bin_name)

            if artifact and artifact.exists():
                dest_bin = bin_dir / bin_name
                shutil.copy2(artifact, dest_bin)
                if os_name != "windows":
                    dest_bin.chmod(0o755)
                status = f"bundled {artifact.name} ({note})"
            else:
                status = f"no binary for {triple} ({note})"

            copied: List[str] = []
            for f in ss_files:
                rel = f.relative_to(repo_root) if f.is_relative_to(repo_root) else pathlib.Path(f.name)
                dest_f = os_dir / rel
                dest_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, dest_f)
                copied.append(str(rel))

            entry_rel = copied[0] if copied else "libraries/std_warm.ss"
            launcher = write_launcher(os_name, os_dir, bin_name, entry_rel)
            manifest = {
                "os": os_name,
                "rust_target_triple": triple,
                "binary": f"bin/{bin_name}" if (bin_dir / bin_name).exists() else None,
                "launcher": launcher.name,
                "scripts": copied,
                "fnv1a_64": hashes,
            }
            (os_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            print(f"[os:{os_name:7s}] -> {os_dir.relative_to(repo_root)} | {status}")

    # 2. Language wrappers
    if args.langs.strip().lower() != "none":
        if args.langs.strip().lower() == "all":
            selected_langs = list(LANG_TARGETS)
        else:
            selected_langs = [l.strip().lower() for l in args.langs.split(",") if l.strip()]

        for lang in selected_langs:
            if lang not in LANG_TARGETS:
                print(f"[warn] Unknown language target: {lang}", file=sys.stderr)
                continue
            lang_dir = repo_root / "dist" / "lang" / lang
            for f in ss_files:
                rel = str(f.relative_to(repo_root)) if f.is_relative_to(repo_root) else f.name
                emit_lang_file(
                    lang=lang,
                    script_path=f,
                    source_text=f.read_text(encoding="utf-8", errors="replace"),
                    fnv_hex=hashes.get(rel, "0" * 16).removeprefix("0x"),
                    lang_out_dir=lang_dir,
                )
            print(f"[lang:{lang:8s}] -> {lang_dir.relative_to(repo_root)} ({len(ss_files)} script(s))")

    # 3. Web bundle
    if args.web and not args.no_web:
        web_dir = build_web_bundle(repo_root, ss_files, hashes)
        print(f"[web:browser ] -> {web_dir.relative_to(repo_root)} (run ./dist/web/serve_web.sh)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
