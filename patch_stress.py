#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path

p = Path("StressTestSSV_1.py")
src = p.read_text(encoding="utf-8")

old_start = '            "name": "02_strings_escapes_utf8_raw_and_fstrings",\n            "source": r\'\'\''
new_start = '            "name": "02_strings_escapes_utf8_raw_and_fstrings",\n            "source": r"""'
old_end = "            ''',\n            \"expected\": ["
new_end = '            """,\n            "expected": ['

if old_start not in src or old_end not in src:
    print("Target block not found (maybe already patched).", file=sys.stderr)
    sys.exit(1)

patched = src.replace(old_start, new_start, 1).replace(old_end, new_end, 1)
compile(patched, str(p), "exec")
p.write_text(patched, encoding="utf-8")
print("Patched StressTestSSV_1.py cleanly (syntax verified). Running stress test...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
