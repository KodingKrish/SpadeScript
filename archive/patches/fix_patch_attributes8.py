#!/usr/bin/env python3
"""
fix_patch_attributes8.py — Skips char literals in _find_matching_brace and
inserts `, attributes: Vec::new()` on FnDecl literals in patch_attributes.py,
then runs it.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

s_brace = txt.find("def _find_matching_brace(")
e_brace = txt.find("def _add_field_to_pattern(", s_brace)
assert s_brace != -1 and e_brace != -1

new_brace_fn = r'''def _find_matching_brace(s: str, open_brace: int) -> int:
    depth = 0
    cur = open_brace
    n = len(s)
    in_str = False
    in_char = False
    escape = False
    while cur < n:
        ch = s[cur]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        elif in_char:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == "'":
                in_char = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "'" and cur + 1 < n and s[cur + 1] != "'":
                # Avoid treating lifetime `'a` as a char literal unless `'...'`
                end_q = cur + 2
                if ch == "'" and cur + 2 < n and s[cur + 2] == "'":
                    in_char = True
                elif cur + 2 < n and s[cur + 2] == "'":
                    in_char = True
                elif cur + 3 < n and s[cur + 1] == "\\" and s[cur + 3] == "'":
                    in_char = True
                _ = end_q
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return cur
        cur += 1
    return -1


'''

txt = txt[:s_brace] + new_brace_fn + txt[e_brace:]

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
    return "".join(out)


'''

txt = txt[:s_fix] + new_fix_fn + txt[e_fix:]

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes8.py updated patch_attributes.py cleanly.")
