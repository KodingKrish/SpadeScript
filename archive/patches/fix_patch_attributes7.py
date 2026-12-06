#!/usr/bin/env python3
"""
fix_patch_attributes7.py — Anchors the Stmt::AttributeDirective(_) match arm
on Stmt::ExprStmt / Stmt::RunEvent in patch_attributes.py, then runs it.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

old_block = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
            patched_arm, n_subs = re.subn(
                r"(Stmt::LockVar\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*?\\},)",
                r"\\1\\n            Stmt::AttributeDirective(_) => {},",
                ctxt,
            )
            if n_subs == 0:
                patched_arm, n_subs = re.subn(
                    r"(Stmt::ExprStmt\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*?\\},)",
                    r"\\1\\n            Stmt::AttributeDirective(_) => {},",
                    ctxt,
                )
            if n_subs == 0:
                raise RuntimeError("Could not insert Stmt::AttributeDirective(_) arm in src/compiler.rs")
            ctxt = patched_arm'''

new_block = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
            inserted = False
            for pat in (
                r"(Stmt::RunEvent\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*?\\},?)",
                r"(Stmt::ExprStmt\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*?\\},?)",
            ):
                patched_arm, n_subs = re.subn(
                    pat,
                    r"\\1\\n            Stmt::AttributeDirective(_) => {},",
                    ctxt,
                    count=1,
                )
                if n_subs > 0:
                    ctxt = patched_arm
                    inserted = True
                    break
            if not inserted:
                raise RuntimeError("Could not insert Stmt::AttributeDirective(_) arm in src/compiler.rs")'''

assert old_block in txt, "old_block not found in patch_attributes.py"
txt = txt.replace(old_block, new_block, 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes7.py updated patch_attributes.py cleanly.")
