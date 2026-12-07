#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

old_ast_fn = '''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "pub struct Attribute" in txt:
        print("  [skip] src/ast.rs already has Attribute")
        return

    attr_def = """#[derive(Debug, Clone, PartialEq)]
pub struct Attribute { pub name: String, pub args: Vec<CallArg>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct Program"""
    if "#[derive(Debug, Clone, PartialEq)]\\npub struct Program" not in txt:
        raise RuntimeError("Missing Program anchor in src/ast.rs")
    txt = txt.replace("#[derive(Debug, Clone, PartialEq)]\\npub struct Program", attr_def, 1)

    stmt_anchor = "pub enum Stmt {"
    if stmt_anchor not in txt:
        raise RuntimeError("Missing Stmt anchor in src/ast.rs")
    txt = txt.replace(
        stmt_anchor,
        "pub enum Stmt {\\n    AttributeDirective(Attribute),\\n    Attributed { attributes: Vec<Attribute>, inner: Box<Stmt> },",
        1,
    )
    ap.write_text(txt, encoding="utf-8")
    print("  [ok]   src/ast.rs: added Attribute, Stmt::AttributeDirective, Stmt::Attributed")'''

new_ast_fn = '''def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    changed = False

    if "pub struct Attribute" not in txt:
        attr_def = """#[derive(Debug, Clone, PartialEq)]
pub struct Attribute { pub name: String, pub args: Vec<CallArg>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct Program"""
        if "#[derive(Debug, Clone, PartialEq)]\\npub struct Program" not in txt:
            raise RuntimeError("Missing Program anchor in src/ast.rs")
        txt = txt.replace("#[derive(Debug, Clone, PartialEq)]\\npub struct Program", attr_def, 1)
        changed = True

    stmt_anchor = "pub enum Stmt {"
    if stmt_anchor not in txt:
        raise RuntimeError("Missing Stmt anchor in src/ast.rs")
    if "AttributeDirective(" not in txt:
        txt = txt.replace(stmt_anchor, "pub enum Stmt {\\n    AttributeDirective(Attribute),", 1)
        changed = True
    if "Attributed {" not in txt:
        txt = txt.replace(stmt_anchor, "pub enum Stmt {\\n    Attributed { attributes: Vec<Attribute>, inner: Box<Stmt> },", 1)
        changed = True

    if changed:
        ap.write_text(txt, encoding="utf-8")
        print("  [ok]   src/ast.rs: ensured Attribute, AttributeDirective, and Attributed")
    else:
        print("  [skip] src/ast.rs already has Attribute + Attributed")'''

old_comp_fn = '''def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "Stmt::AttributeDirective" in txt:
        print("  [skip] src/compiler.rs already handles attributes")
        return

    # Unwrap Stmt::Attributed inside is_hoisted_decl
    if "fn is_hoisted_decl(stmt: &Stmt) -> bool {" in txt:
        txt = txt.replace(
            "    fn is_hoisted_decl(stmt: &Stmt) -> bool {\\n        matches!(",
            "    fn is_hoisted_decl(stmt: &Stmt) -> bool {\\n        if let Stmt::Attributed { inner, .. } = stmt { return Self::is_hoisted_decl(inner); }\\n        matches!(",
            1,
        )

    # Ignore AttributeDirective and compile inner for Attributed
    stmt_anchor = "    fn compile_stmt(&mut self, stmt: &Stmt, chunk: &mut Chunk) -> Result<(), SpadeError> {\\n        match stmt {"
    if stmt_anchor not in txt:
        raise RuntimeError("Missing compile_stmt anchor in src/compiler.rs")
    txt = txt.replace(
        stmt_anchor,
        stmt_anchor
        + "\\n            Stmt::AttributeDirective(_) => {}\\n"
        + "            Stmt::Attributed { inner, .. } => return self.compile_stmt(inner, chunk),",
        1,
    )
    cp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/compiler.rs: ignored attributes at runtime")'''

new_comp_fn = '''def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "Stmt::Attributed" in txt:
        print("  [skip] src/compiler.rs already handles Stmt::Attributed")
        return

    if "fn is_hoisted_decl" in txt:
        txt = re.sub(
            r"(fn is_hoisted_decl\\s*\\(\\s*stmt\\s*:\\s*&Stmt\\s*\\)\\s*->\\s*bool\\s*\\{)",
            r"\\1\\n        if let Stmt::Attributed { inner, .. } = stmt { return Self::is_hoisted_decl(inner); }",
            txt,
            count=1,
        )

    add_arms = "\\n            Stmt::Attributed { inner, .. } => return self.compile_stmt(inner, chunk),"
    if "Stmt::AttributeDirective" not in txt:
        add_arms = "\\n            Stmt::AttributeDirective(_) => {}" + add_arms

    txt, n = re.subn(
        r"(fn compile_stmt\\s*\\(&mut self,\\s*stmt:\\s*&Stmt,\\s*chunk:\\s*&mut Chunk\\)\\s*->\\s*Result<\\(\\),\\s*SpadeError>\\s*\\{\\s*match\\s+stmt\\s*\\{)",
        r"\\1" + add_arms,
        txt,
        count=1,
    )
    if n != 1:
        raise RuntimeError("Missing compile_stmt anchor in src/compiler.rs")
    cp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/compiler.rs: handled Stmt::Attributed (ignored at runtime)")'''

if old_ast_fn not in txt:
    raise RuntimeError("Could not locate patch_ast in patch_attributes.py")
if old_comp_fn not in txt:
    raise RuntimeError("Could not locate patch_compiler in patch_attributes.py")

updated = txt.replace(old_ast_fn, new_ast_fn, 1).replace(old_comp_fn, new_comp_fn, 1)
compile(updated, str(p), "exec")
p.write_text(updated, encoding="utf-8")
print("[ok] Updated patch_attributes.py cleanly. Running it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
