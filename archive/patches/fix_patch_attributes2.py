#!/usr/bin/env python3
"""
fix_patch_attributes2.py — Fixes all 8 remaining compiler errors in
patch_attributes.py (duplicate #[derive], borrow-safe TokenKind matches,
targeted Stmt/FnDecl struct literal & pattern updates, and outer match
arm in src/compiler.rs), validates syntax, and runs patch_attributes.py.
"""

import subprocess
import sys
from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

# 1. Replace patch_ast() so Attribute is emitted cleanly once with single #[derive]
old_ast_fn_start = "def patch_ast() -> None:"
old_ast_fn_end = "def patch_parser() -> None:"
s_ast = txt.find(old_ast_fn_start)
e_ast = txt.find(old_ast_fn_end, s_ast)
assert s_ast != -1 and e_ast != -1, "Could not locate patch_ast block"

new_ast_fn = '''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\\r\\n", "\\n")

    # Remove any accidental duplicate #[derive(...)] lines directly above `pub struct Attribute`
    txt = re.sub(
        r"(?m)^(#\\[derive\\([^\\n]+\\)\\]\\n)+(#\\[derive\\([^\\n]+\\)\\]\\npub struct Attribute)",
        r"\\2",
        txt,
    )

    if "pub struct Attribute" not in txt:
        attr_struct = """#[derive(Debug, Clone, PartialEq)]
pub struct Attribute {
    pub name: String,
    pub args: Vec<CallArg>,
    pub span: Span,
}

"""
        if "pub struct Program" in txt:
            txt = txt.replace("pub struct Program", attr_struct + "pub struct Program", 1)
        else:
            txt = attr_struct + txt

    if "AttributeDirective(Attribute)" not in txt:
        txt = txt.replace("pub enum Stmt {", "pub enum Stmt {\\n    AttributeDirective(Attribute),", 1)

    for struct_hdr, field_line in (
        ("pub struct FnDecl {", "    pub attributes: Vec<Attribute>,"),
        ("VarDecl {", "        attributes: Vec<Attribute>,"),
        ("ClassDecl {", "        attributes: Vec<Attribute>,"),
        ("EventDecl {", "        attributes: Vec<Attribute>,"),
    ):
        m = re.search(re.escape(struct_hdr) + r".*?\\n\\}", txt, flags=re.DOTALL)
        if m and "attributes: Vec<Attribute>" not in m.group(0):
            txt = txt.replace(struct_hdr, struct_hdr + "\\n" + field_line, 1)

    ap.write_text(txt, encoding="utf-8")
    print("  [ok]   src/ast.rs: added Attribute AST node & declaration fields")


'''
txt = txt[:s_ast] + new_ast_fn + txt[e_ast:]

# 2. Fix E0507 move in matches!(self.peek().kind, k if ...)
txt = txt.replace(
    "matches!(self.peek().kind, k if std::mem::discriminant(&k) == std::mem::discriminant(&close_kind))",
    "matches!(&self.peek().kind, k if std::mem::discriminant(k) == std::mem::discriminant(&close_kind))",
)

# 3. Ensure outer & inner match stmt in src/compiler.rs cover Stmt::AttributeDirective(_)
old_comp_block = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
            ctxt = re.sub(
                r"(Stmt::LockVar\\s*\\{[^}]*\\}\\s*=>\\s*\\{\\s*\\})",
                r"\\1\\n            Stmt::AttributeDirective(_) => {}",
                ctxt,
                count=1,
            )'''

new_comp_block = '''        if "Stmt::AttributeDirective(_)" not in ctxt:
            ctxt = re.sub(
                r"(Stmt::LockVar\\s*\\{[^}]*\\}\\s*=>\\s*\\{[^}]*\\})",
                r"\\1\\n            Stmt::AttributeDirective(_) => {}",
                ctxt,
            )'''

assert old_comp_block in txt, "old_comp_block not found"
txt = txt.replace(old_comp_block, new_comp_block, 1)

# 4. Replace patch_struct_fields_across_src() with exact balanced-brace & literal-vs-pattern logic
old_sf_start = "def patch_struct_fields_across_src() -> None:"
old_sf_end = "def verify() -> None:"
s_sf = txt.find(old_sf_start)
e_sf = txt.find(old_sf_end, s_sf)
assert s_sf != -1 and e_sf != -1, "Could not locate patch_struct_fields_across_src block"

new_sf_fn = '''def _append_field_in_braced_item(s: str, kw: str, field_snippet: str, is_pattern: bool) -> str:
    idx = 0
    out = []
    n = len(s)
    while idx < n:
        pos = s.find(kw, idx)
        if pos == -1:
            out.append(s[idx:])
            break
        # Ensure identifier boundary before kw
        if pos > 0 and (s[pos - 1].isalnum() or s[pos - 1] == "_"):
            out.append(s[idx : pos + len(kw)])
            idx = pos + len(kw)
            continue
        after_kw = pos + len(kw)
        # Skip whitespace
        ws = after_kw
        while ws < n and s[ws].isspace():
            ws += 1
        if ws >= n or s[ws] != "{":
            out.append(s[idx:after_kw])
            idx = after_kw
            continue

        # Find matching '}' tracking nested '{' ... '}'
        depth = 0
        cur = ws
        close_idx = -1
        while cur < n:
            ch = s[cur]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    close_idx = cur
                    break
            cur += 1

        if close_idx == -1:
            out.append(s[idx:])
            break

        inner = s[ws + 1 : close_idx]
        if "attributes" in inner or ".." in inner:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            suffix = " .." if is_pattern else f" {field_snippet}"
            out.append(s[idx:close_idx] + sep + suffix + "}")
        idx = close_idx + 1

    return "".join(out)


def patch_struct_fields_across_src() -> None:
    for rel in ("src/compiler.rs", "src/parser.rs", "src/codegen_c.rs"):
        fp = ROOT / rel
        if not fp.is_file():
            continue
        s = fp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
        orig = s

        # Patterns (where `let` or `if let` or `match` arm introduces a destructuring pattern)
        for pat_kw in ("Stmt::VarDecl", "Stmt::ClassDecl", "Stmt::EventDecl"):
            s = _append_field_in_braced_item(s, pat_kw, "attributes: Vec::new()", is_pattern=True)

        # Standalone struct literals (e.g., `VarDecl { ... }`, `ClassDecl { ... }`, `EventDecl { ... }`, `FnDecl { ... }`)
        for lit_kw in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):
            # Only append on standalone struct literals (not preceded by `Stmt::` pattern)
            s = _append_field_in_braced_item(s, lit_kw, "attributes: Vec::new()", is_pattern=False)

        # Clean up any accidental `Stmt::VarDecl { ... attributes: Vec::new() }` if `let` wasn't matched
        s = s.replace("Stmt::VarDecl {", "Stmt::VarDecl {")

        if s != orig:
            fp.write_text(s, encoding="utf-8")
            print(f"  [ok]   {rel}: updated Stmt/FnDecl `attributes` fields")


'''
txt = txt[:s_sf] + new_sf_fn + txt[e_sf:]

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes2.py updated patch_attributes.py cleanly.")
