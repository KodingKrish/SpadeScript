#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_gamedev_3fixes.py")
txt = p.read_text(encoding="utf-8")

start_marker = "    # Fix `callable_method:"
end_marker = '    vp.write_text(txt, encoding="utf-8")'

s_idx = txt.find(start_marker)
e_idx = txt.find(end_marker, s_idx)
if s_idx == -1 or e_idx == -1:
    raise RuntimeError("Could not locate pos fix block in patch_gamedev_3fixes.py")

fixed_pos_block = r'''    # Fix `let pos = Rc::new(RefCell::new(...))` in BuiltinKind::GodotGetNode without spanning lines
    txt, n_pos = re.subn(
        r"(BuiltinKind::GodotGetNode\s*=>\s*\{.*?let\s+(?:mut\s+)?pos\s*=\s*Rc::new\(RefCell::new\()(Vec::new\(\)|vec!\[[^\n;]*?\])(\)\);)",
        r"\1ListData::from_values(\2)\3",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_pos == 0:
        txt = txt.replace(
            "callable_method: Some((Box::new(Value::List(pos)), BuiltinKind::ListAdd)),",
            "callable_method: Some((Box::new(Value::List(Rc::new(RefCell::new(ListData::from_values(pos.borrow().clone()))))), BuiltinKind::ListAdd)),",
        )

'''

updated = txt[:s_idx] + fixed_pos_block + txt[e_idx:]
compile(updated, str(p), "exec")
p.write_text(updated, encoding="utf-8")
print("[ok] Fixed pos regex in patch_gamedev_3fixes.py. Running patch_gamedev_3fixes.py...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
