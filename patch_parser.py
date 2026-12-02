#!/usr/bin/env python3
import os, shutil, subprocess, sys
from pathlib import Path

OLD = """            let (lkw, lspan) = self.expect_ident()?;
            if lkw != "loop" { return Err(SpadeError::parse("Expected 'loop: N'", lspan)); }"""

NEW = """            match &self.peek().kind {
                TokenKind::Loop => { self.advance(); }
                TokenKind::Ident(s) if s == "loop" => { self.advance(); }
                _ => return Err(SpadeError::parse("Expected 'loop: N'", self.peek().span)),
            }"""

for rel in ("src/parser.rs", "setup_spadescript.py"):
    p = Path(rel)
    if not p.is_file():
        continue
    txt = p.read_text(encoding="utf-8")
    if NEW in txt:
        print(f"Already patched: {rel}")
    elif OLD in txt:
        p.write_text(txt.replace(OLD, NEW, 1), encoding="utf-8")
        print(f"Patched: {rel}")
    elif rel == "src/parser.rs":
        print("Error: expected snippet not found in src/parser.rs", file=sys.stderr)
        sys.exit(1)

env = os.environ.copy()
cargo_bin = Path.home() / ".cargo" / "bin"
sep = ";" if os.name == "nt" else ":"
if cargo_bin.exists():
    env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"

cargo = shutil.which("cargo", path=env.get("PATH"))
if not cargo:
    print("Error: cargo not found in PATH or ~/.cargo/bin", file=sys.stderr)
    sys.exit(1)

print("[1/3] Running cargo test...")
subprocess.run([cargo, "test"], env=env, check=True)

print("[2/3] Building release binary...")
subprocess.run([cargo, "build", "--release"], env=env, check=True)

exe = Path("target") / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
print("[3/3] Running smoke test...")
subprocess.run([str(exe), "run", "examples/hello.ss"], env=env, check=True)

print(f"\nAll tests passed! Binary ready at: {exe.resolve()}")
