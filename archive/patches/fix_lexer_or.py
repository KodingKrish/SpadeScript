#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LEXER_PATH = ROOT / "src" / "lexer.rs"
STRESS_64_PATH = ROOT / "stress_50_suite" / "StressTester_64.py"

OLD_PIPE = "'|' => TokenKind::Pipe,"
NEW_PIPE = "'|' => if self.current_char() == Some('|') { self.advance(); TokenKind::Or } else { TokenKind::Pipe },"


def patch_lexer() -> None:
    if not LEXER_PATH.is_file():
        print(f"[err] Missing {LEXER_PATH}", file=sys.stderr)
        sys.exit(1)

    src = LEXER_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    if NEW_PIPE in src:
        print("[ok] src/lexer.rs already lexes '||' as TokenKind::Or.")
        return

    if OLD_PIPE not in src:
        print("[err] Could not find single-pipe arm in src/lexer.rs", file=sys.stderr)
        sys.exit(1)

    updated = src.replace(OLD_PIPE, NEW_PIPE, 1)
    LEXER_PATH.write_text(updated, encoding="utf-8")
    print("[ok] Patched src/lexer.rs so '||' produces TokenKind::Or and single '|' stays TokenKind::Pipe.")


def build_and_test() -> None:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    if cargo_bin.is_dir():
        env["PATH"] = f"{cargo_bin}:{env.get('PATH', '')}"

    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        print("[err] cargo not found in PATH", file=sys.stderr)
        sys.exit(1)

    print("[build] Building release binary...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

    rel_bin = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    dist_bin = ROOT / "dist" / "linux" / "spadescript"
    if rel_bin.is_file() and dist_bin.parent.is_dir():
        shutil.copy2(rel_bin, dist_bin)
        os.chmod(dist_bin, 0o755)
        print(f"[sync] Updated {dist_bin}")

    if STRESS_64_PATH.is_file():
        print(f"[test] Running {STRESS_64_PATH}...")
        res = subprocess.run([sys.executable, str(STRESS_64_PATH), "--bin", str(rel_bin)], capture_output=True, text=True)
        print("  RC:", res.returncode)
        if res.stdout.strip():
            print("  STDOUT:", res.stdout.strip())
        if res.stderr.strip():
            print("  STDERR:", res.stderr.strip())
        if res.returncode != 0:
            sys.exit(res.returncode)


if __name__ == "__main__":
    patch_lexer()
    build_and_test()
