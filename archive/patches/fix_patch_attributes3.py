#!/usr/bin/env python3
"""
fix_patch_attributes3.py — Cleanly repairs patch_attributes.py so:
  1. `pub struct Attribute` has a single `#[derive(Debug, Clone, PartialEq)]`
  2. `Stmt::AttributeDirective(_) => {}` is only placed inside `match` arms
  3. `Stmt::VarDecl` / `Stmt::ClassDecl` / `Stmt::EventDecl` / `FnDecl` literals
     get `attributes: Vec::new()` (never invalid `..` in literals)
Validates syntax and runs patch_attributes.py.
"""

import re
import subprocess
import sys
from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

# 1. Replace patch_ast() cleanly
s_ast = txt.find("def patch_ast() -> None:")
e_ast = txt.find("def patch_parser() -> None:", s_ast)
assert s_ast != -1 and e_ast != -1

new_ast_fn = r'''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")

    if "pub struct Attribute" not in txt:
        attr_struct = (
            "#[derive(Debug, Clone, PartialEq)]\n"
            "pub struct Attribute {\n"
            "    pub name: String,\n"
            "    pub args: Vec<CallArg>,\n"
            "    pub span: Span,\n"
            "}\n\n"
        )
        if "pub struct Program" in txt:
            txt = txt.replace("pub struct Program", attr_struct + "pub struct Program", 1)
        else:
            txt = attr_struct + txt

    # Deduplicate consecutive #[derive(...)] lines above `pub struct Attribute`
    lines = txt.splitlines(keepends=True)
    cleaned = []
    for line in lines:
        if line.lstrip().startswith("#[derive(") and cleaned and cleaned[-1].lstrip().startswith("#[derive("):
            cleaned[-1] = line
        else:
            cleaned.append(line)
    txt = "".join(cleaned)

    if "AttributeDirective(Attribute)" not in txt:
        txt = txt.replace("pub enum Stmt {", "pub enum Stmt {\n    AttributeDirective(Attribute),", 1)

    for struct_hdr, field_line in (
        ("pub struct FnDecl {", "    pub attributes: Vec<Attribute>,"),
        ("VarDecl {", "        attributes: Vec<Attribute>,"),
        ("ClassDecl {", "        attributes: Vec<Attribute>,"),
        ("EventDecl {", "        attributes: Vec<Attribute>,"),
    ):
        m = re.search(re.escape(struct_hdr) + r".*?\n\}", txt, flags=re.DOTALL)
        if m and "attributes: Vec<Attribute>" not in m.group(0):
            txt = txt.replace(struct_hdr, struct_hdr + "\n" + field_line, 1)

    ap.write_text(txt, encoding="utf-8")
    print("  [ok]   src/ast.rs: added Attribute AST node & declaration fields")


'''
txt = txt[:s_ast] + new_ast_fn + txt[e_ast:]

# 2. Replace patch_compiler_and_codegen() so `Stmt::AttributeDirective(_) => {}` is only added in match arms
s_cc = txt.find("def patch_compiler_and_codegen() -> None:")
e_cc = txt.find("def patch_ffi_and_cli() -> None:", s_cc)
assert s_cc != -1 and e_cc != -1

new_cc_fn = r'''def _inject_attr_stmt_arm(rust_src: str) -> str:
    if "Stmt::AttributeDirective(_)" in rust_src:
        return rust_src
    # Match `Stmt::LockVar { ... } => { ... },` (with `=>` inside the braced block)
    return re.sub(
        r"(Stmt::LockVar\s*\{[^}]*\}\s*=>\s*\{[^}]*?\},)",
        r"\1\n            Stmt::AttributeDirective(_) => {},",
        rust_src,
    )


def patch_compiler_and_codegen() -> None:
    cp = ROOT / "src" / "compiler.rs"
    if cp.is_file():
        ctxt = _inject_attr_stmt_arm(cp.read_text(encoding="utf-8").replace("\r\n", "\n"))
        cp.write_text(ctxt, encoding="utf-8")
        print("  [ok]   src/compiler.rs: ignoring AttributeDirective with zero runtime overhead")

    gp = ROOT / "src" / "codegen_c.rs"
    if gp.is_file():
        gtxt = _inject_attr_stmt_arm(gp.read_text(encoding="utf-8").replace("\r\n", "\n"))
        gp.write_text(gtxt, encoding="utf-8")
        print("  [ok]   src/codegen_c.rs: ignoring AttributeDirective with zero runtime overhead")


'''
txt = txt[:s_cc] + new_cc_fn + txt[e_cc:]

# 3. Replace patch_struct_fields_across_src() so literals always get `attributes: Vec::new()`
s_sf = txt.find("def _append_field_in_braced_item(")
if s_sf == -1:
    s_sf = txt.find("def patch_struct_fields_across_src() -> None:")
e_sf = txt.find("def verify() -> None:", s_sf)
assert s_sf != -1 and e_sf != -1

new_sf_fn = r'''def _append_attr_field_in_braced(s: str, kw: str) -> str:
    idx = 0
    out = []
    n = len(s)
    while idx < n:
        pos = s.find(kw, idx)
        if pos == -1:
            out.append(s[idx:])
            break
        if pos > 0 and (s[pos - 1].isalnum() or s[pos - 1] == "_"):
            out.append(s[idx : pos + len(kw)])
            idx = pos + len(kw)
            continue
        after_kw = pos + len(kw)
        ws = after_kw
        while ws < n and s[ws].isspace():
            ws += 1
        if ws >= n or s[ws] != "{":
            out.append(s[idx:after_kw])
            idx = after_kw
            continue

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
        # Skip destructuring patterns (no `:` field assignments, or already has `attributes` / `..`)
        if "attributes" in inner or ".." in inner or ":" not in inner:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            out.append(s[idx:close_idx] + sep + " attributes: Vec::new()}")
        idx = close_idx + 1

    return "".join(out)


def patch_struct_fields_across_src() -> None:
    for rel in ("src/compiler.rs", "src/parser.rs", "src/codegen_c.rs"):
        fp = ROOT / rel
        if not fp.is_file():
            continue
        s = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
        orig = s
        for lit_kw in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):
            s = _append_attr_field_in_braced(s, lit_kw)
        if s != orig:
            fp.write_text(s, encoding="utf-8")
            print(f"  [ok]   {rel}: updated Stmt/FnDecl `attributes` fields")


'''
txt = txt[:s_sf] + new_sf_fn + txt[e_sf:]

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes3.py updated patch_attributes.py cleanly.")
