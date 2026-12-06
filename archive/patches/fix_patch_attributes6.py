#!/usr/bin/env python3
"""
fix_patch_attributes6.py — Fixes the remaining Stmt::AttributeDirective(_)
match arm and FnDecl struct literal in patch_attributes.py, then runs it.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

old_cc = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
            ctxt = re.sub(
                r"(Stmt::LockVar\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*?\\},)",
                r"\\1\\n            Stmt::AttributeDirective(_) => {},",
                ctxt,
            )'''

new_cc = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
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

assert old_cc in txt, "old_cc block not found in patch_attributes.py"
txt = txt.replace(old_cc, new_cc, 1)

helper_fn = '''
def _fix_fndecl_literal(s: str) -> str:
    idx = 0
    out = []
    n = len(s)
    while idx < n:
        pos = s.find("FnDecl", idx)
        if pos == -1:
            out.append(s[idx:])
            break
        if pos > 0 and (s[pos - 1].isalnum() or s[pos - 1] == "_"):
            out.append(s[idx : pos + 6])
            idx = pos + 6
            continue
        ws = pos + 6
        while ws < n and s[ws].isspace():
            ws += 1
        if ws >= n or s[ws] != "{":
            out.append(s[idx : pos + 6])
            idx = pos + 6
            continue
        close_idx = _find_matching_brace(s, ws)
        if close_idx == -1:
            out.append(s[idx:])
            break
        inner = s[ws + 1 : close_idx]
        if "attributes:" in inner or "attributes :" in inner or "=>" in s[close_idx + 1 : min(n, close_idx + 24)]:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            out.append(s[idx:close_idx] + sep + " attributes: Vec::new()}")
        idx = close_idx + 1
    return "".join(out)
'''

loop_line = '        for lit_name in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):\n            ctxt = _add_field_to_struct_literal(ctxt, lit_name, "Vec::new()")'
assert loop_line in txt, "lit_name loop not found in patch_compiler_and_codegen"
txt = txt.replace("def _add_field_to_struct_literal(", helper_fn + "\ndef _add_field_to_struct_literal(", 1)
txt = txt.replace(loop_line, loop_line + "\n        ctxt = _fix_fndecl_literal(ctxt)", 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes6.py updated patch_attributes.py cleanly.")
