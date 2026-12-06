#!/usr/bin/env python3
"""
patch_attributes.py — Adds C#-style [Attribute] / [Attribute(args...)] /
[Attribute[args...]] metadata support to SpadeScript without affecting
runtime execution speed (ignored by VM & Native AOT), while exporting
metadata via `spadescript metadata <file.ss>` and `ss_get_metadata_json`
in libspadescript.

Ignores `#` comments and leaves stress-test fixes untouched.
Designed to live in ~/SpadeScript/archive/patches/.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src").is_dir():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_attributes"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("src", "tests", "include"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)


def restore() -> None:
    for rel in ("src", "tests", "include"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


def _find_matching_brace(s: str, open_brace: int) -> int:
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


def _add_field_to_pattern(s: str, pat_prefix: str) -> str:
    idx = 0
    out = []
    n = len(s)
    while idx < n:
        pos = s.find(pat_prefix, idx)
        if pos == -1:
            out.append(s[idx:])
            break
        if pos > 0 and (s[pos - 1].isalnum() or s[pos - 1] == "_"):
            out.append(s[idx : pos + len(pat_prefix)])
            idx = pos + len(pat_prefix)
            continue
        ws = pos + len(pat_prefix)
        while ws < n and s[ws].isspace():
            ws += 1
        if ws >= n or s[ws] != "{":
            out.append(s[idx : pos + len(pat_prefix)])
            idx = pos + len(pat_prefix)
            continue
        close_idx = _find_matching_brace(s, ws)
        if close_idx == -1:
            out.append(s[idx:])
            break
        after = s[close_idx + 1 : min(n, close_idx + 32)]
        inner = s[ws + 1 : close_idx]
        if "attributes" in inner or inner.rstrip().endswith("..") or "=>" not in after:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            out.append(s[idx:close_idx] + sep + " attributes: _}")
        idx = close_idx + 1
    return "".join(out)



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


def _add_field_to_struct_literal(s: str, lit_name: str, field_expr: str) -> str:
    idx = 0
    out = []
    n = len(s)
    while idx < n:
        pos = s.find(lit_name, idx)
        if pos == -1:
            out.append(s[idx:])
            break
        if pos > 0 and (s[pos - 1].isalnum() or s[pos - 1] == "_"):
            out.append(s[idx : pos + len(lit_name)])
            idx = pos + len(lit_name)
            continue
        prev_slice = s[max(0, pos - 16) : pos]
        if any(prev_slice.rstrip().endswith(kw) for kw in ("let ", "if let ", "while let ", "|")):
            out.append(s[idx : pos + len(lit_name)])
            idx = pos + len(lit_name)
            continue
        ws = pos + len(lit_name)
        while ws < n and s[ws].isspace():
            ws += 1
        if ws >= n or s[ws] != "{":
            out.append(s[idx : pos + len(lit_name)])
            idx = pos + len(lit_name)
            continue
        close_idx = _find_matching_brace(s, ws)
        if close_idx == -1:
            out.append(s[idx:])
            break
        after = s[close_idx + 1 : min(n, close_idx + 32)]
        inner = s[ws + 1 : close_idx]
        if "attributes" in inner or inner.rstrip().endswith("..") or "=>" in after:
            out.append(s[idx : close_idx + 1])
        else:
            trimmed = inner.rstrip()
            sep = "" if (not trimmed or trimmed.endswith(",")) else ","
            out.append(s[idx:close_idx] + sep + f" attributes: {field_expr}}}")
        idx = close_idx + 1
    return "".join(out)


def patch_ast() -> None:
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


def patch_parser() -> None:
    pp = ROOT / "src" / "parser.rs"
    txt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "fn parse_leading_attributes(" not in txt:
        helpers = """    fn is_attr_follower_token(tok: &TokenKind) -> bool {
        matches!(
            tok,
            TokenKind::LBracket
                | TokenKind::Var
                | TokenKind::Lock
                | TokenKind::Define
                | TokenKind::Class
                | TokenKind::Event
                | TokenKind::Private
                | TokenKind::Public
                | TokenKind::Global
        ) || matches!(tok, TokenKind::Ident(s) if s == "NodeFig")
    }

    fn is_standalone_attr_name(name: &str) -> bool {
        matches!(
            name,
            "ExportGroup"
                | "ExportSubgroup"
                | "Tool"
                | "GlobalClass"
                | "Icon"
                | "Category"
        )
    }

    fn try_parse_single_attribute(&mut self) -> Result<Option<Attribute>, SpadeError> {
        let start_pos = self.pos;
        let span = self.peek().span;
        if !matches!(&self.peek().kind, TokenKind::LBracket) {
            return Ok(None);
        }
        self.advance(); // '['
        let name = match &self.peek().kind {
            TokenKind::Ident(n) => {
                let s = n.clone();
                self.advance();
                s
            }
            _ => {
                self.pos = start_pos;
                return Ok(None);
            }
        };

        let mut args = Vec::new();
        if matches!(&self.peek().kind, TokenKind::LParen | TokenKind::LBracket) {
            let close_kind = if matches!(&self.peek().kind, TokenKind::LParen) {
                TokenKind::RParen
            } else {
                TokenKind::RBracket
            };
            self.advance(); // '(' or '['
            while !matches!(&self.peek().kind, k if std::mem::discriminant(k) == std::mem::discriminant(&close_kind))
                && !matches!(&self.peek().kind, TokenKind::Eof)
            {
                let expr = self.parse_expr()?;
                args.push(CallArg::Positional(expr));
                if matches!(&self.peek().kind, TokenKind::Comma) {
                    self.advance();
                } else {
                    break;
                }
            }
            if !matches!(&self.peek().kind, k if std::mem::discriminant(k) == std::mem::discriminant(&close_kind)) {
                self.pos = start_pos;
                return Ok(None);
            }
            self.advance(); // ')' or ']'
        }

        if !matches!(&self.peek().kind, TokenKind::RBracket) {
            self.pos = start_pos;
            return Ok(None);
        }
        self.advance(); // outer ']'

        let next_kind = &self.peek().kind;
        if Self::is_attr_follower_token(next_kind)
            || Self::is_standalone_attr_name(&name)
                && matches!(next_kind, TokenKind::Semi | TokenKind::Eof)
        {
            return Ok(Some(Attribute { name, args, span }));
        }

        self.pos = start_pos;
        Ok(None)
    }

    fn parse_leading_attributes(&mut self) -> Result<Vec<Attribute>, SpadeError> {
        let mut attrs = Vec::new();
        while let Some(attr) = self.try_parse_single_attribute()? {
            attrs.push(attr);
        }
        Ok(attrs)
    }
"""
        anchor = "    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {"
        if anchor not in txt:
            raise RuntimeError("Could not find parse_stmt in src/parser.rs")
        txt = txt.replace(anchor, helpers + "\n" + anchor, 1)

        stmt_hook = """    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {
        let attrs = self.parse_leading_attributes()?;
        if !attrs.is_empty() {
            while matches!(&self.peek().kind, TokenKind::Semi) {
                self.advance();
            }
            if attrs.len() == 1 && Self::is_standalone_attr_name(&attrs[0].name)
                && !Self::is_attr_follower_token(&self.peek().kind)
            {
                return Ok(Stmt::AttributeDirective(attrs.into_iter().next().unwrap()));
            }
            let mut stmt = self.parse_stmt_inner()?;
            attach_attributes_to_stmt(&mut stmt, attrs);
            return Ok(stmt);
        }
        self.parse_stmt_inner()
    }

    fn parse_stmt_inner(&mut self) -> Result<Stmt, SpadeError> {"""
        txt = txt.replace(anchor, stmt_hook, 1)

        attach_fn = """
fn attach_attributes_to_stmt(stmt: &mut Stmt, attrs: Vec<Attribute>) {
    match stmt {
        Stmt::VarDecl { attributes, .. } => attributes.extend(attrs),
        Stmt::DefineFn(fn_decl) => fn_decl.attributes.extend(attrs),
        Stmt::ClassDecl { attributes, .. } => attributes.extend(attrs),
        Stmt::EventDecl { attributes, .. } => attributes.extend(attrs),
        _ => {}
    }
}
"""
        txt = txt + "\n" + attach_fn

    for lit_name in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):
        txt = _add_field_to_struct_literal(txt, lit_name, "Vec::new()")
    pp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/parser.rs: added disambiguated [Attribute] parsing & struct literals")


def patch_compiler_and_codegen() -> None:
    cp = ROOT / "src" / "compiler.rs"
    if cp.is_file():
        ctxt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "Stmt::AttributeDirective(_)" not in ctxt:
            inserted = False
            for pat in (
                r"(Stmt::RunEvent\s*\{[^}]*\}\s*=>\s*\{[^}]*?\},?)",
                r"(Stmt::ExprStmt\s*\{[^}]*\}\s*=>\s*\{[^}]*?\},?)",
            ):
                patched_arm, n_subs = re.subn(
                    pat,
                    r"\1\n            Stmt::AttributeDirective(_) => {},",
                    ctxt,
                    count=1,
                )
                if n_subs > 0:
                    ctxt = patched_arm
                    inserted = True
                    break
            if not inserted:
                raise RuntimeError("Could not insert Stmt::AttributeDirective(_) arm in src/compiler.rs")
        for pat in ("Stmt::VarDecl", "Stmt::ClassDecl", "Stmt::EventDecl"):
            ctxt = _add_field_to_pattern(ctxt, pat)
        for lit_name in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):
            ctxt = _add_field_to_struct_literal(ctxt, lit_name, "Vec::new()")
        ctxt = _fix_fndecl_literal(ctxt)
        cp.write_text(ctxt, encoding="utf-8")
        print("  [ok]   src/compiler.rs: updated patterns, literals, and AttributeDirective arm")

    gp = ROOT / "src" / "codegen_c.rs"
    if gp.is_file():
        gtxt = gp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "Stmt::AttributeDirective(_)" not in gtxt:
            gtxt = re.sub(
                r"(Stmt::LockVar\s*\{[^}]*\}\s*=>\s*\{[^}]*?\},)",
                r"\1\n            Stmt::AttributeDirective(_) => {},",
                gtxt,
            )
        for lit_name in ("VarDecl", "ClassDecl", "EventDecl", "FnDecl"):
            gtxt = _add_field_to_struct_literal(gtxt, lit_name, "Vec::new()")
        gp.write_text(gtxt, encoding="utf-8")
        print("  [ok]   src/codegen_c.rs: updated literals and AttributeDirective arm")


def patch_ffi_and_cli() -> None:
    inc = ROOT / "include" / "spadescript.h"
    if inc.is_file():
        itxt = inc.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "ss_get_metadata_json" not in itxt:
            itxt = itxt.replace(
                "void ss_vm_free(SpadeVmHandle *vm);",
                "void ss_vm_free(SpadeVmHandle *vm);\nchar *ss_get_metadata_json(const char *src);\nvoid ss_string_free(char *ptr);",
                1,
            )
            inc.write_text(itxt, encoding="utf-8")
            print("  [ok]   include/spadescript.h: declared ss_get_metadata_json")

    fp = ROOT / "src" / "ffi.rs"
    if fp.is_file():
        ftxt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "ss_get_metadata_json" not in ftxt:
            add_ffi = """
#[unsafe(no_mangle)]
pub extern "C" fn ss_get_metadata_json(src: *const c_char) -> *mut c_char {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src_str) = (unsafe { cstr_to_string(src) }) else {
            return ptr::null_mut();
        };
        let Ok(tokens) = crate::lexer::Lexer::new(&src_str).tokenize() else {
            return ptr::null_mut();
        };
        let Ok(program) = crate::parser::Parser::new(tokens).parse_program() else {
            return ptr::null_mut();
        };
        let json = crate::extract_attributes_json(&program);
        CString::new(json.replace('\\0', "")).map(|c| c.into_raw()).unwrap_or(ptr::null_mut())
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_string_free(p: *mut c_char) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !p.is_null() {
            unsafe { drop(CString::from_raw(p)); }
        }
    }));
}
"""
            ftxt = ftxt + "\n" + add_ffi
            fp.write_text(ftxt, encoding="utf-8")
            print("  [ok]   src/ffi.rs: exported ss_get_metadata_json & ss_string_free")

    lp = ROOT / "src" / "lib.rs"
    if lp.is_file():
        ltxt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "pub fn extract_attributes_json" not in ltxt:
            helper = """
fn json_escape(s: &str) -> String {
    let mut out = String::from("\\"");
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\\\\""),
            '\\\\' => out.push_str("\\\\\\\\"),
            '\\n' => out.push_str("\\\\n"),
            '\\r' => out.push_str("\\\\r"),
            '\\t' => out.push_str("\\\\t"),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn attr_to_json(a: &crate::ast::Attribute) -> String {
    let args: Vec<String> = a.args.iter().map(|arg| match arg {
        crate::ast::CallArg::Positional(e) => json_escape(&format!("{e:?}")),
        crate::ast::CallArg::Named { key, value } => format!("{}:{}", json_escape(key), json_escape(&format!("{value:?}"))),
    }).collect();
    format!("{{\\"name\\":{},\\"args\\":[{}]}}", json_escape(&a.name), args.join(","))
}

pub fn extract_attributes_json(program: &crate::ast::Program) -> String {
    let mut directives = Vec::new();
    let mut declarations = Vec::new();
    for stmt in &program.statements {
        match stmt {
            crate::ast::Stmt::AttributeDirective(attr) => directives.push(attr_to_json(attr)),
            crate::ast::Stmt::VarDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"var\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::DefineFn(f) if !f.attributes.is_empty() => {
                let aj: Vec<String> = f.attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"define\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(&f.name), aj.join(",")));
            }
            crate::ast::Stmt::ClassDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"class\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::EventDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"event\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            _ => {}
        }
    }
    format!(
        "{{\\"ok\\":true,\\"directives\\":[{}],\\"declarations\\":[{}]}}",
        directives.join(","),
        declarations.join(",")
    )
}
"""
            ltxt = ltxt + "\n" + helper
            lp.write_text(ltxt, encoding="utf-8")
            print("  [ok]   src/lib.rs: added extract_attributes_json")

    mp = ROOT / "src" / "main.rs"
    if mp.is_file():
        mtxt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if '"metadata"' not in mtxt:
            mtxt = re.sub(
                r'("check"\s*=>\s*\{)',
                r'"metadata" => {\n            let src = fs::read_to_string(&input_path).map_err(|e| {\n                SpadeError::compile(format!("Failed to read \'{}\': {e}", input_path.display()), None)\n            })?;\n            let toks = spadescript::lexer::Lexer::new(&src).tokenize()?;\n            let prog = spadescript::parser::Parser::new(toks).parse_program()?;\n            println!("{}", spadescript::extract_attributes_json(&prog));\n            Ok(())\n        }\n        \1',
                mtxt,
                count=1,
            )
            mp.write_text(mtxt, encoding="utf-8")
            print("  [ok]   src/main.rs: added `metadata <file.ss>` CLI output")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    if not tp.is_file():
        return
    txt = tp.read_text(encoding="utf-8")
    if "fn test_attributes_ignored_and_exported" in txt:
        return

    test_fn = r'''
#[test]
fn test_attributes_ignored_and_exported() {
    let src = r#"
        [ExportGroup["Movement Settings"]]
        [Export] var speed = [5];
        [Tool]
        define tick_move[x] {
            return[x + speed];
        };
        write[tick_move[10]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("attribute script failed");
    assert_eq!(host.output, vec!["15"]);

    let toks = spadescript::lexer::Lexer::new(src).tokenize().unwrap();
    let prog = spadescript::parser::Parser::new(toks).parse_program().unwrap();
    let json = spadescript::extract_attributes_json(&prog);
    assert!(json.contains("\"ExportGroup\""));
    assert!(json.contains("\"Export\""));
    assert!(json.contains("\"Tool\""));
}
'''
    tp.write_text(txt.rstrip() + "\n" + test_fn.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_attributes_ignored_and_exported")


def verify() -> None:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH")

    print("\n[1/3] Running cargo test ...")
    subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

    print("\n[2/3] Building release binary & library ...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

    exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    with tempfile.TemporaryDirectory() as tmp:
        ss = Path(tmp) / "attr_demo.ss"
        ss.write_text(
            '[ExportGroup["Editor"]]\n[Export] var hp = [100];\nwrite[hp];\n',
            encoding="utf-8",
        )
        p_run = subprocess.run([str(exe), "run", str(ss)], env={**env, "SPADE_VM": "1"}, text=True, capture_output=True, check=True)
        assert p_run.stdout.strip() == "100", f"Expected 100, got {p_run.stdout!r}"

        p_meta = subprocess.run([str(exe), "metadata", str(ss)], env=env, text=True, capture_output=True, check=True)
        assert '"ExportGroup"' in p_meta.stdout and '"Export"' in p_meta.stdout
        print("  [PASS] Runtime ignores [] attributes & exports JSON metadata")

    print("\n[3/3] Done.")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        patch_ast()
        patch_parser()
        patch_compiler_and_codegen()
        patch_ffi_and_cli()
        patch_tests()
        verify()
        print("\n=== ATTRIBUTE SYSTEM PATCH COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Patch failed: {exc}\nRolling back src/, tests/, include/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
