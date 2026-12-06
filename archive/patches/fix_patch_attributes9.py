#!/usr/bin/env python3
"""
fix_patch_attributes9.py — Ensures every FnDecl { ... } literal without
`attributes:` gets `, attributes: Vec::new()` in patch_attributes.py,
then runs it.
"""

from pathlib import Path
import re

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

s_fix = txt.find("def _fix_fndecl_literal(")
e_fix = txt.find("def _add_field_to_struct_literal(", s_fix)
assert s_fix != -1 and e_fix != -1

new_fix_fn = r'''def _fix_fndecl_literal(s: str) -> str:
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
        if "attributes:" in inner or "attributes :" in inner:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            out.append(s[idx:close_idx] + sep + " attributes: Vec::new()}")
        idx = close_idx + 1
    res = "".join(out)

    # Fallback pass for any single-line FnDecl { ... } literal still missing attributes
    def _repl_single_line(m: re.Match) -> str:
        body = m.group(1)
        if "attributes:" in body or "attributes :" in body or "=>" in m.group(0):
            return m.group(0)
        trimmed = body.rstrip()
        sep = "" if (not trimmed or trimmed.endswith(",")) else ","
        return f"FnDecl {{{body}{sep} attributes: Vec::new()}}"

    res = re.sub(r"\bFnDecl\s*\{([^{}\n]+)\}", _repl_single_line, res)
    return res


'''

txt = txt[:s_fix] + new_fix_fn + txt[e_fix:]

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes9.py updated patch_attributes.py cleanly.")
