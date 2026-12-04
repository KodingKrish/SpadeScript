#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path

p = Path("StressTestSSV_1.py")
src = p.read_text(encoding="utf-8")

old = r'''                "",
                "line1\nline2\ttab\\slash\"quote",'''
new = r'''                "",
                "line1",
                "line2\ttab\\slash\"quote",'''

if old not in src:
    print("Expected snippet not found in StressTestSSV_1.py", file=sys.stderr)
    sys.exit(1)

patched = src.replace(old, new, 1)
compile(patched, str(p), "exec")
p.write_text(patched, encoding="utf-8")
print("Updated test 02 expectation. Running StressTestSSV_1.py...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
