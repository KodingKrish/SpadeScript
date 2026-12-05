#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_gamedev_3fixes.py")
txt = p.read_text(encoding="utf-8")

old = '    let c_tmp = std::env::temp_dir().join(format!("spadescript_aot_{}.c", std::process::id()));'
new = (
    '    static NEXT_AOT_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);\n'
    '    let seq = NEXT_AOT_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);\n'
    '    let c_tmp = std::env::temp_dir().join(format!("spadescript_aot_{}_{}.c", std::process::id(), seq));'
)

if new in txt:
    print("[skip] c_tmp atomic sequence already patched in patch_gamedev_3fixes.py")
elif old in txt:
    txt = txt.replace(old, new, 1)
    compile(txt, str(p), "exec")
    p.write_text(txt, encoding="utf-8")
    print("[ok] Patched c_tmp uniqueness in patch_gamedev_3fixes.py")
else:
    raise RuntimeError("Could not find c_tmp anchor in patch_gamedev_3fixes.py")

print("Running patch_gamedev_3fixes.py...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
