#!/usr/bin/env python3
"""
fix_patch_attributes.py — Updates patch_attributes.py in place so all AST,
TokenKind, and struct pattern/literal sites compile cleanly, then runs it.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

# 1. Fix patch_ast(): deduplicate Attribute if already present or avoid double #[derive]
old_patch_ast = '''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "pub struct Attribute" in txt:
        print("  [skip] src/ast.rs already has Attribute")
        return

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

    txt = txt.replace(
        "pub enum Stmt {",
        "pub enum Stmt {\\n    AttributeDirective(Attribute),",
        1,
    )
    txt = txt.replace(
        "pub struct FnDecl {",
        "pub struct FnDecl {\\n    pub attributes: Vec<Attribute>,",
        1,
    )

    # Add optional attributes field on VarDecl, ClassDecl, EventDecl if present
    txt = re.sub(
        r"(VarDecl\\s*\\{)",
        r"\\1\\n        attributes: Vec<Attribute>,",
        txt,
        count=1,
    )
    txt = re.sub(
        r"(ClassDecl\\s*\\{)",
        r"\\1\\n        attributes: Vec<Attribute>,",
        txt,
        count=1,
    )
    txt = re.sub(
        r"(EventDecl\\s*\\{)",
        r"\\1\\n        attributes: Vec<Attribute>,",
        txt,
        count=1,
    )

    ap.write_text(txt, encoding="utf-8")
    print("  [ok]   src/ast.rs: added Attribute AST node & declaration fields")'''

new_patch_ast = '''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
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

    # Collapse any accidental duplicate #[derive(...)] lines directly above `pub struct Attribute`
    txt = re.sub(
        r"(?m)^(#\\[derive\\([^\\n]+\\)\\]\\n)+(#\\[derive\\([^\\n]+\\)\\]\\npub struct Attribute)",
        r"\\2",
        txt,
    )

    if "AttributeDirective(Attribute)" not in txt:
        txt = txt.replace("pub enum Stmt {", "pub enum Stmt {\\n    AttributeDirective(Attribute),", 1)

    for struct_hdr in (
        "pub struct FnDecl {",
        "VarDecl {",
        "ClassDecl {",
        "EventDecl {",
    ):
        # Only add `attributes: Vec<Attribute>,` if not already present inside that block
        m = re.search(re.escape(struct_hdr) + r".*?\\n\\}", txt, flags=re.DOTALL)
        if m and "attributes: Vec<Attribute>" not in m.group(0):
            txt = txt.replace(struct_hdr, struct_hdr + "\\n    pub attributes: Vec<Attribute>," if struct_hdr.startswith("pub struct") else struct_hdr + "\\n        attributes: Vec<Attribute>,", 1)

    ap.write_text(txt, encoding="utf-8")
    print("  [ok]   src/ast.rs: ensured clean Attribute AST node & declaration fields")'''

assert old_patch_ast in txt, "old_patch_ast not found"
txt = txt.replace(old_patch_ast, new_patch_ast, 1)

# 2. Fix TokenKind names in patch_parser() and add `attributes: Vec::new()` on struct literals
old_kw_block = '''            | TokenKind::KwVar
                | TokenKind::KwLock
                | TokenKind::KwDefine
                | TokenKind::KwClass
                | TokenKind::KwEvent
                | TokenKind::KwPrivate
                | TokenKind::KwPublic
                | TokenKind::KwGlobal
                | TokenKind::KwNodeFig'''

new_kw_block = '''            | TokenKind::Var
                | TokenKind::Lock
                | TokenKind::Define
                | TokenKind::Class
                | TokenKind::Event
                | TokenKind::Private
                | TokenKind::Public
                | TokenKind::Global'''

assert old_kw_block in txt, "old_kw_block not found"
txt = txt.replace(old_kw_block, new_kw_block, 1)

# 3. Ensure patch_compiler_and_codegen() and patch_parser() update missing `attributes` patterns/literals
old_verify_call = "        patch_tests()"
new_patch_chain = '''        patch_tests()
        patch_struct_fields_across_src()'''

assert old_verify_call in txt, "old_verify_call not found"
txt = txt.replace(old_verify_call, new_patch_chain, 1)

struct_fixer_fn = '''
def patch_struct_fields_across_src() -> None:
    for rel in ("src/compiler.rs", "src/parser.rs", "src/codegen_c.rs"):
        fp = ROOT / rel
        if not fp.is_file():
            continue
        s = fp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
        orig = s

        # Add `..` or `attributes: _` to existing VarDecl / ClassDecl / EventDecl patterns without `attributes`
        s = re.sub(
            r"(Stmt::VarDecl\\s*\\{)([^}]*?)(\\})",
            lambda m: m.group(0) if ("attributes" in m.group(2) or ".." in m.group(2))
            else (
                m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " attributes: Vec::new()" + m.group(3)
                if ":" in m.group(2)
                else m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " .." + m.group(3)
            ),
            s,
        )
        s = re.sub(
            r"(Stmt::ClassDecl\\s*\\{)([^}]*?)(\\})",
            lambda m: m.group(0) if ("attributes" in m.group(2) or ".." in m.group(2))
            else (
                m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " attributes: Vec::new()" + m.group(3)
                if ":" in m.group(2)
                else m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " .." + m.group(3)
            ),
            s,
        )
        s = re.sub(
            r"(Stmt::EventDecl\\s*\\{)([^}]*?)(\\})",
            lambda m: m.group(0) if ("attributes" in m.group(2) or ".." in m.group(2))
            else (
                m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " attributes: Vec::new()" + m.group(3)
                if ":" in m.group(2)
                else m.group(1) + m.group(2) + ("," if not m.group(2).rstrip().endswith(",") else "") + " .." + m.group(3)
            ),
            s,
        )
        # Add `attributes: Vec::new(),` to FnDecl literals missing it
        s = re.sub(
            r"((?:FnDecl\\s*\\{)(?:[^}]*?)\\bspan\\b[^}]*?)(\\})",
            lambda m: m.group(0) if "attributes" in m.group(1)
            else m.group(1) + ("," if not m.group(1).rstrip().endswith(",") else "") + " attributes: Vec::new()" + m.group(2),
            s,
        )

        if s != orig:
            fp.write_text(s, encoding="utf-8")
            print(f"  [ok]   {rel}: updated FnDecl/Stmt `attributes` fields")
'''

txt = txt.replace("def verify() -> None:", struct_fixer_fn + "\ndef verify() -> None:", 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes.py updated patch_attributes.py cleanly.")
