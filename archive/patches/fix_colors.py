#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("SetupRustcColorsAndDist.py")
txt = p.read_text(encoding="utf-8")

# Fix the literal backslashes before the single quotes
txt = txt.replace(r"\'.\'", "'.'")
p.write_text(txt, encoding="utf-8")
print("[ok] Fixed char escaping in SetupRustcColorsAndDist.py")

# Execute SetupRustcColorsAndDist.py forwarding any CLI arguments
args = [sys.executable, str(p)] + sys.argv[1:]
sys.exit(subprocess.run(args).returncode)
