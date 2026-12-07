#!/usr/bin/env python3
"""
patch_attributes.py — Adds C#/Godot-style [...] attributes & JSON/FFI metadata export
to SpadeScript (ignored at runtime, preserved in AST & sent to editor/Godot compiler).
Leaves src/lexer.rs (# system) and src/bytecode.rs untouched.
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
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "parser.rs").is_file():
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


METADATA_RS = r"""use crate::ast::*;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use std::fmt::Write as _;

pub fn extract_metadata_json(src: &str) -> Result<String, SpadeError> {
    let tokens = Lexer::new(src).tokenize()?;
    let program = Parser::new(tokens).parse_program()?;
    Ok(program_metadata_to_json(&program))
}

pub fn program_metadata_to_json(program: &Program) -> String {
    let mut directives: Vec<&Attribute> = Vec::new();
    let mut properties: Vec<String> = Vec::new();
    let mut methods: Vec<String> = Vec::new();
    let mut events: Vec<String> = Vec::new();
    let mut classes: Vec<String> = Vec::new();

    let mut cur_group: Option<String> = None;
    let mut cur_subgroup: Option<String> = None;

    for stmt in &program.statements {
        collect_stmt_meta(
            stmt,
            &[],
            &mut cur_group,
            &mut cur_subgroup,
            &mut directives,
            &mut properties,
            &mut methods,
            &mut events,
            &mut classes,
        );
    }

    let mut out = String::from("{");
    out.push_str("\"directives\":[");
    for (i, d) in directives.iter().enumerate() {
        if i > 0 { out.push(','); }
        out.push_str(&attr_to_json(d));
    }
    out.push_str("],\"properties\":[");
    out.push_str(&properties.join(","));
    out.push_str("],\"methods\":[");
    out.push_str(&methods.join(","));
    out.push_str("],\"events\":[");
    out.push_str(&events.join(","));
    out.push_str("],\"classes\":[");
    out.push_str(&classes.join(","));
    out.push_str("]}");
    out
}

#[allow(clippy::too_many_arguments)]
fn collect_stmt_meta<'a>(
    stmt: &'a Stmt,
    inherited_attrs: &[Attribute],
    cur_group: &mut Option<String>,
    cur_subgroup: &mut Option<String>,
    directives: &mut Vec<&'a Attribute>,
    properties: &mut Vec<String>,
    methods: &mut Vec<String>,
    events: &mut Vec<String>,
    classes: &mut Vec<String>,
) {
    match stmt {
        Stmt::AttributeDirective(attr) => {
            update_group_state(attr, cur_group, cur_subgroup);
            directives.push(attr);
        }
        Stmt::Attributed { attributes, inner } => {
            let mut combined = inherited_attrs.to_vec();
            for a in attributes {
                update_group_state(a, cur_group, cur_subgroup);
                combined.push(a.clone());
            }
            collect_stmt_meta(
                inner,
                &combined,
                cur_group,
                cur_subgroup,
                directives,
                properties,
                methods,
                events,
                classes,
            );
        }
        Stmt::VarDecl { visibility, locked, name, forced_type, init, label, .. } => {
            let ty_str = forced_type.map(val_type_str).unwrap_or("auto");
            let def_json = init.as_ref().map(expr_to_json).unwrap_or_else(|| "null".into());
            let mut item = String::from("{");
            let _ = write!(
                item,
                "\"name\":{},\"type\":{},\"visibility\":{},\"locked\":{},\"default\":{}",
                json_str(name),
                json_str(ty_str),
                json_str(vis_str(*visibility)),
                locked,
                def_json
            );
            if let Some(g) = cur_group { let _ = write!(item, ",\"group\":{}", json_str(g)); }
            if let Some(sg) = cur_subgroup { let _ = write!(item, ",\"subgroup\":{}", json_str(sg)); }
            if let Some(lbl) = label { let _ = write!(item, ",\"label\":{}", json_str(lbl)); }
            item.push_str(",\"attributes\":[");
            for (i, a) in inherited_attrs.iter().enumerate() {
                if i > 0 { item.push(','); }
                item.push_str(&attr_to_json(a));
            }
            item.push_str("]}");
            properties.push(item);
        }
        Stmt::DefineFn(decl) => {
            methods.push(fn_to_json(decl, inherited_attrs));
        }
        Stmt::EventDecl { name, .. } => {
            let mut item = format!("{{\"name\":{},\"attributes\":[", json_str(name));
            for (i, a) in inherited_attrs.iter().enumerate() {
                if i > 0 { item.push(','); }
                item.push_str(&attr_to_json(a));
            }
            item.push_str("]}");
            events.push(item);
        }
        Stmt::ClassDecl { visibility, name, params, methods: cm, .. } => {
            let mut item = format!(
                "{{\"name\":{},\"visibility\":{},\"params\":[",
                json_str(name),
                json_str(vis_str(*visibility))
            );
            for (i, p) in params.iter().enumerate() {
                if i > 0 { item.push(','); }
                item.push_str(&json_str(p));
            }
            item.push_str("],\"methods\":[");
            for (i, m) in cm.iter().enumerate() {
                if i > 0 { item.push(','); }
                item.push_str(&fn_to_json(m, &[]));
            }
            item.push_str("],\"attributes\":[");
            for (i, a) in inherited_attrs.iter().enumerate() {
                if i > 0 { item.push(','); }
                item.push_str(&attr_to_json(a));
            }
            item.push_str("]}");
            classes.push(item);
        }
        _ => {}
    }
}

fn update_group_state(attr: &Attribute, cur_group: &mut Option<String>, cur_subgroup: &mut Option<String>) {
    if attr.name == "ExportGroup" {
        *cur_group = first_str_arg(&attr.args);
        *cur_subgroup = None;
    } else if attr.name == "ExportSubgroup" {
        *cur_subgroup = first_str_arg(&attr.args);
    }
}

fn first_str_arg(args: &[CallArg]) -> Option<String> {
    args.first().and_then(|a| match a {
        CallArg::Positional(Expr::Str(s, _)) | CallArg::Named { value: Expr::Str(s, _), .. } => Some(s.clone()),
        _ => None,
    })
}

fn fn_to_json(decl: &FnDecl, attrs: &[Attribute]) -> String {
    let mut item = format!(
        "{{\"name\":{},\"visibility\":{},\"params\":[",
        json_str(&decl.name),
        json_str(vis_str(decl.visibility))
    );
    for (i, p) in decl.params.iter().enumerate() {
        if i > 0 { item.push(','); }
        let pname = match p {
            ParamSpec::Positional(s) => s,
            ParamSpec::NamedAlias { local_name, .. } => local_name,
        };
        item.push_str(&json_str(pname));
    }
    item.push_str("],\"attributes\":[");
    for (i, a) in attrs.iter().enumerate() {
        if i > 0 { item.push(','); }
        item.push_str(&attr_to_json(a));
    }
    item.push_str("]}");
    item
}

fn attr_to_json(a: &Attribute) -> String {
    let mut out = format!("{{\"name\":{},\"args\":[", json_str(&a.name));
    for (i, arg) in a.args.iter().enumerate() {
        if i > 0 { out.push(','); }
        match arg {
            CallArg::Positional(e) => out.push_str(&expr_to_json(e)),
            CallArg::Named { key, value } => {
                let _ = write!(out, "{{\"key\":{},\"value\":{}}}", json_str(key), expr_to_json(value));
            }
        }
    }
    out.push_str("]}");
    out
}

fn expr_to_json(e: &Expr) -> String {
    match e {
        Expr::Int(i, _) => i.to_string(),
        Expr::Float(f, _) => if f.is_finite() { format!("{f}") } else { "null".into() },
        Expr::Str(s, _) | Expr::RawStr(s, _) => json_str(s),
        Expr::Bool(b, _) => if *b { "true".into() } else { "false".into() },
        Expr::Null(_) => "null".into(),
        Expr::Ident(s, _) => json_str(s),
        Expr::Unary { op: UnaryOp::Neg, expr, .. } => match expr.as_ref() {
            Expr::Int(i, _) => (-i).to_string(),
            Expr::Float(f, _) => format!("{}", -f),
            _ => "null".into(),
        },
        Expr::Member { object, field, .. } => {
            if let Expr::Ident(o, _) = object.as_ref() {
                json_str(&format!("{o}.{field}"))
            } else {
                json_str(field)
            }
        }
        Expr::ListLit(items, _) => {
            let parts: Vec<String> = items.iter().map(expr_to_json).collect();
            format!("[{}]", parts.join(","))
        }
        Expr::BracketCall { callee, args, .. } => {
            let cname = if let Expr::Ident(n, _) = callee.as_ref() { n.as_str() } else { "call" };
            let parts: Vec<String> = args.iter().map(|a| match a {
                CallArg::Positional(v) | CallArg::Named { value: v, .. } => expr_to_json(v),
            }).collect();
            format!("{{\"call\":{},\"args\":[{}]}}", json_str(cname), parts.join(","))
        }
        _ => "null".into(),
    }
}

fn vis_str(v: Visibility) -> &'static str {
    match v {
        Visibility::Default => "default",
        Visibility::Private => "private",
        Visibility::Public => "public",
        Visibility::Global => "global",
    }
}

fn val_type_str(t: ValueType) -> &'static str {
    match t {
        ValueType::Str => "str",
        ValueType::Int => "int",
        ValueType::List => "list",
        ValueType::Dic => "dic",
        ValueType::Raw => "raw",
        ValueType::Float => "float",
        ValueType::Null => "null",
        ValueType::Bool => "bool",
    }
}

pub fn json_str(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c if (c as u32) < 0x20 => { let _ = write!(o, "\\u{:04x}", c as u32); }
            c => o.push(c),
        }
    }
    o.push('"');
    o
}
"""


def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")
    changed = False

    if "pub struct Attribute" not in txt:
        attr_def = """#[derive(Debug, Clone, PartialEq)]
pub struct Attribute { pub name: String, pub args: Vec<CallArg>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct Program"""
        if "#[derive(Debug, Clone, PartialEq)]\npub struct Program" not in txt:
            raise RuntimeError("Missing Program anchor in src/ast.rs")
        txt = txt.replace("#[derive(Debug, Clone, PartialEq)]\npub struct Program", attr_def, 1)
        changed = True

    stmt_anchor = "pub enum Stmt {"
    if stmt_anchor not in txt:
        raise RuntimeError("Missing Stmt anchor in src/ast.rs")
    if "AttributeDirective(" not in txt:
        txt = txt.replace(stmt_anchor, "pub enum Stmt {\n    AttributeDirective(Attribute),", 1)
        changed = True
    if "Attributed {" not in txt:
        txt = txt.replace(stmt_anchor, "pub enum Stmt {\n    Attributed { attributes: Vec<Attribute>, inner: Box<Stmt> },", 1)
        changed = True

    if changed:
        ap.write_text(txt, encoding="utf-8")
        print("  [ok]   src/ast.rs: ensured Attribute, AttributeDirective, and Attributed")
    else:
        print("  [skip] src/ast.rs already has Attribute + Attributed")


def patch_parser() -> None:
    pp = ROOT / "src" / "parser.rs"
    txt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "fn parse_attribute(" in txt:
        print("  [skip] src/parser.rs already parses attributes")
        return

    attr_helpers = """    fn is_attr_name_token(kind: &TokenKind) -> bool {
        matches!(
            kind,
            TokenKind::Ident(_) | TokenKind::Set | TokenKind::Get | TokenKind::Loop
            | TokenKind::Lock | TokenKind::Event | TokenKind::Var | TokenKind::Case
        )
    }

    fn expect_attr_name(&mut self) -> Result<(String, Span), SpadeError> {
        let tok = self.peek().clone();
        let name = match tok.kind {
            TokenKind::Ident(s) => s,
            TokenKind::Set => "set".into(),
            TokenKind::Get => "get".into(),
            TokenKind::Loop => "loop".into(),
            TokenKind::Lock => "lock".into(),
            TokenKind::Event => "event".into(),
            TokenKind::Var => "var".into(),
            TokenKind::Case => "case".into(),
            _ => return Err(SpadeError::parse(format!("Expected attribute name, found {}", tok.kind), tok.span)),
        };
        self.advance();
        Ok((name, tok.span))
    }

    fn is_attribute_at(&self, start_pos: usize) -> bool {
        let Some(t0) = self.tokens.get(start_pos) else { return false; };
        if t0.kind != TokenKind::LBracket { return false; }
        let Some(t1) = self.tokens.get(start_pos + 1) else { return false; };
        if !Self::is_attr_name_token(&t1.kind) { return false; }

        let mut depth = 1usize;
        let mut i = start_pos + 1;
        let mut close_idx = None;
        while i < self.tokens.len() {
            match self.tokens[i].kind {
                TokenKind::LBracket => depth += 1,
                TokenKind::RBracket => {
                    depth -= 1;
                    if depth == 0 { close_idx = Some(i); break; }
                }
                TokenKind::Eof => break,
                _ => {}
            }
            i += 1;
        }
        let Some(cidx) = close_idx else { return false; };

        if cidx > start_pos + 2 {
            let valid_inner = match self.tokens[start_pos + 2].kind {
                TokenKind::LParen => {
                    let mut pd = 1usize;
                    let mut j = start_pos + 3;
                    let mut mc = None;
                    while j < cidx {
                        match self.tokens[j].kind {
                            TokenKind::LParen => pd += 1,
                            TokenKind::RParen => { pd -= 1; if pd == 0 { mc = Some(j); break; } }
                            _ => {}
                        }
                        j += 1;
                    }
                    mc == Some(cidx - 1)
                }
                TokenKind::LBracket => {
                    let mut bd = 1usize;
                    let mut j = start_pos + 3;
                    let mut mc = None;
                    while j < cidx {
                        match self.tokens[j].kind {
                            TokenKind::LBracket => bd += 1,
                            TokenKind::RBracket => { bd -= 1; if bd == 0 { mc = Some(j); break; } }
                            _ => {}
                        }
                        j += 1;
                    }
                    mc == Some(cidx - 1)
                }
                TokenKind::Colon | TokenKind::Comma | TokenKind::Pipe => true,
                _ => false,
            };
            if !valid_inner { return false; }
        }

        let Some(after) = self.tokens.get(cidx + 1) else { return false; };
        match &after.kind {
            TokenKind::Dot
            | TokenKind::Eq | TokenKind::EqEq | TokenKind::NotEq | TokenKind::Plus | TokenKind::Minus
            | TokenKind::Star | TokenKind::Slash | TokenKind::Percent | TokenKind::LAngle | TokenKind::RAngle
            | TokenKind::LessEq | TokenKind::GreaterEq | TokenKind::And | TokenKind::Or => false,
            TokenKind::Var | TokenKind::Lock | TokenKind::Define | TokenKind::Class | TokenKind::Event
            | TokenKind::Private | TokenKind::Public | TokenKind::Global | TokenKind::Program => true,
            TokenKind::Ident(s) if s == "NodeFig" => true,
            TokenKind::LBracket => self.is_attribute_at(cidx + 1),
            TokenKind::Semi | TokenKind::RBrace | TokenKind::Eof => {
                cidx > start_pos + 2
                    || matches!(&t1.kind, TokenKind::Ident(s) if s.chars().next().is_some_and(|c| c.is_ascii_uppercase()))
            }
            _ => cidx > start_pos + 2 && after.span.line > self.tokens[cidx].span.line,
        }
    }

    fn is_attribute_start(&self) -> bool { self.is_attribute_at(self.pos) }

    fn attr_chain_ends_with_decl(&self) -> bool {
        let mut p = self.pos;
        while self.is_attribute_at(p) {
            let mut depth = 1usize;
            p += 1;
            while p < self.tokens.len() && depth > 0 {
                match self.tokens[p].kind {
                    TokenKind::LBracket => depth += 1,
                    TokenKind::RBracket => depth -= 1,
                    _ => {}
                }
                p += 1;
            }
        }
        let Some(t) = self.tokens.get(p) else { return false; };
        matches!(
            t.kind,
            TokenKind::Var | TokenKind::Lock | TokenKind::Define | TokenKind::Class
            | TokenKind::Event | TokenKind::Private | TokenKind::Public | TokenKind::Global
            | TokenKind::Program
        ) || matches!(&t.kind, TokenKind::Ident(s) if s == "NodeFig")
    }

    fn parse_attribute(&mut self) -> Result<Attribute, SpadeError> {
        let span = self.expect(TokenKind::LBracket)?.span;
        let (name, _) = self.expect_attr_name()?;
        let mut args = Vec::new();
        if self.peek().kind == TokenKind::LParen {
            self.advance();
            while !self.is_eof() && self.peek().kind != TokenKind::RParen {
                let is_named = Self::is_attr_name_token(&self.peek().kind)
                    && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon);
                if is_named {
                    let (k, _) = self.expect_attr_name()?;
                    self.expect(TokenKind::Colon)?;
                    args.push(CallArg::Named { key: k, value: self.parse_expr()? });
                } else {
                    args.push(CallArg::Positional(self.parse_expr()?));
                }
                if self.peek().kind == TokenKind::Comma || self.peek().kind == TokenKind::Pipe {
                    self.advance();
                } else {
                    break;
                }
            }
            self.expect(TokenKind::RParen)?;
        } else if self.peek().kind == TokenKind::LBracket {
            self.advance();
            args = self.parse_call_args()?;
            self.expect(TokenKind::RBracket)?;
        } else if matches!(self.peek().kind, TokenKind::Colon | TokenKind::Comma | TokenKind::Pipe) {
            self.advance();
            args = self.parse_call_args()?;
        }
        self.expect(TokenKind::RBracket)?;
        Ok(Attribute { name, args, span })
    }

    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {
        if self.is_attribute_start() {
            if self.attr_chain_ends_with_decl() {
                let mut attrs = Vec::new();
                while self.is_attribute_start() {
                    attrs.push(self.parse_attribute()?);
                }
                let inner = self.parse_stmt()?;
                return Ok(Stmt::Attributed { attributes: attrs, inner: Box::new(inner) });
            } else {
                let attr = self.parse_attribute()?;
                return Ok(Stmt::AttributeDirective(attr));
            }
        }
"""

    anchor = "    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {"
    if anchor not in txt:
        raise RuntimeError("Missing parse_stmt anchor in src/parser.rs")
    txt = txt.replace(anchor, attr_helpers, 1)

    # Allow visibility modifier followed by [Attribute] (e.g. `private [Export] var ...`)
    vis_anchor = "        if visibility != Visibility::Default {\n            return match self.peek().kind {"
    vis_repl = """        if visibility != Visibility::Default {
            if self.is_attribute_start() {
                let mut attrs = Vec::new();
                while self.is_attribute_start() {
                    attrs.push(self.parse_attribute()?);
                }
                let inner = match self.peek().kind {
                    TokenKind::Lock => { self.advance(); self.expect(TokenKind::Var)?; self.parse_var_decl(visibility, true, span)? }
                    TokenKind::Var => { self.advance(); self.parse_var_decl(visibility, false, span)? }
                    TokenKind::Define => { self.advance(); Stmt::DefineFn(self.parse_define_fn(visibility, span)?) }
                    TokenKind::Class => { self.advance(); self.parse_class_decl(visibility, span)? }
                    TokenKind::Event => self.parse_event_decl_or_run_opt(visibility, span)?,
                    _ => return Err(SpadeError::parse("Attribute after visibility must precede declaration", self.peek().span)),
                };
                return Ok(Stmt::Attributed { attributes: attrs, inner: Box::new(inner) });
            }
            return match self.peek().kind {"""
    if vis_anchor in txt:
        # Handle both versions that have parse_event_decl_or_run vs parse_event_decl
        if "parse_event_decl_or_run(" in txt:
            vis_repl = vis_repl.replace("parse_event_decl_or_run_opt(", "parse_event_decl_or_run(")
        else:
            vis_repl = vis_repl.replace(
                "TokenKind::Event => self.parse_event_decl_or_run_opt(visibility, span)?,",
                "TokenKind::Event => self.parse_event_decl(span)?,",
            )
        txt = txt.replace(vis_anchor, vis_repl, 1)

    # Allow [Attr] before class methods inside parse_class_decl
    cls_anchor = "            let m_span = self.peek().span;\n            let m_vis = match self.peek().kind {"
    cls_repl = """            while self.is_attribute_start() { let _ = self.parse_attribute()?; }
            let m_span = self.peek().span;
            let m_vis = match self.peek().kind {"""
    if cls_anchor in txt:
        txt = txt.replace(cls_anchor, cls_repl, 1)

    pp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/parser.rs: added [Attribute] parsing & disambiguation")


def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Stmt::Attributed" in txt:
        print("  [skip] src/compiler.rs already handles Stmt::Attributed")
        return

    if "fn is_hoisted_decl" in txt:
        txt = re.sub(
            r"(fn is_hoisted_decl\s*\(\s*stmt\s*:\s*&Stmt\s*\)\s*->\s*bool\s*\{)",
            r"\1\n        if let Stmt::Attributed { inner, .. } = stmt { return Self::is_hoisted_decl(inner); }",
            txt,
            count=1,
        )

    add_arms = "\n            Stmt::Attributed { inner, .. } => return self.compile_stmt(inner, chunk),"
    if "Stmt::AttributeDirective" not in txt:
        add_arms = "\n            Stmt::AttributeDirective(_) => {}" + add_arms

    txt, n = re.subn(
        r"(fn compile_stmt\s*\(&mut self,\s*stmt:\s*&Stmt,\s*chunk:\s*&mut Chunk\)\s*->\s*Result<\(\),\s*SpadeError>\s*\{\s*match\s+stmt\s*\{)",
        r"\1" + add_arms,
        txt,
        count=1,
    )
    if n != 1:
        raise RuntimeError("Missing compile_stmt anchor in src/compiler.rs")
    cp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/compiler.rs: handled Stmt::Attributed (ignored at runtime)")


def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    if not cg.is_file():
        return
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Stmt::AttributeDirective" in txt:
        print("  [skip] src/codegen_c.rs already handles attributes")
        return

    # Unwrap Stmt::Attributed during flatten_imports / Pass 1 / emit_stmt / infer_unboxed_ints
    txt = txt.replace(
        "        for s in flat {\n            match s {",
        "        let mut unwrapped = Vec::with_capacity(flat.len());\n"
        "        for mut s in flat {\n"
        "            while let Stmt::Attributed { inner, .. } = s { s = *inner; }\n"
        "            if !matches!(s, Stmt::AttributeDirective(_)) { unwrapped.push(s); }\n"
        "        }\n"
        "        for s in unwrapped {\n            match s {",
        1,
    )
    txt = txt.replace(
        "            Stmt::DefineFn(_) | Stmt::SetDecl { .. } | Stmt::EventDecl { .. } | Stmt::ProgramInit { .. } | Stmt::GetImport { .. } => {}",
        "            Stmt::AttributeDirective(_) | Stmt::DefineFn(_) | Stmt::SetDecl { .. } | Stmt::EventDecl { .. } | Stmt::ProgramInit { .. } | Stmt::GetImport { .. } => {}\n"
        "            Stmt::Attributed { inner, .. } => return self.emit_stmt(inner, indent),",
        1,
    )
    for fn_pat in (
        "fn collect_decl_counts(stmts: &[Stmt], decl_counts: &mut HashMap<String, usize>, banned: &mut HashSet<String>) {\n    for s in stmts {",
        "fn check_int_assignments(stmts: &[Stmt], ints: &HashSet<String>, banned: &mut HashSet<String>, changed: &mut bool) {\n    for s in stmts {",
        "fn add_candidate_ints(stmts: &[Stmt], ints: &mut HashSet<String>, banned: &HashSet<String>, changed: &mut bool) {\n    for s in stmts {",
    ):
        if fn_pat in txt:
            txt = txt.replace(
                fn_pat,
                fn_pat + "\n        let mut s = s;\n        while let Stmt::Attributed { inner, .. } = s { s = inner.as_ref(); }",
                1,
            )

    cg.write_text(txt, encoding="utf-8")
    print("  [ok]   src/codegen_c.rs: unwrapped attributes cleanly")


def patch_lib_and_main() -> None:
    lp = ROOT / "src" / "lib.rs"
    ltxt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "pub mod metadata;" not in ltxt:
        ltxt = ltxt.replace("pub mod lexer;", "pub mod lexer;\npub mod metadata;", 1)
        lp.write_text(ltxt, encoding="utf-8")
        print("  [ok]   src/lib.rs: exported pub mod metadata")

    mp = ROOT / "src" / "main.rs"
    mtxt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "extract_metadata_json" not in mtxt:
        mtxt = mtxt.replace(
            "use spadescript::{compile_source, tokenize_source};",
            "use spadescript::metadata::extract_metadata_json;\nuse spadescript::{compile_source, tokenize_source};",
            1,
        )
        mtxt = mtxt.replace(
            '        "check" => {',
            '        "metadata" => {\n'
            '            let src = fs::read_to_string(&input_path).map_err(|e| {\n'
            '                SpadeError::compile(format!("Failed to read \'{}\': {e}", input_path.display()), None)\n'
            '            })?;\n'
            '            extract_metadata_json(&src).map(|json| println!("{json}"))\n'
            '        }\n'
            '        "check" => {',
            1,
        )
        mtxt = mtxt.replace(
            'if json_flag {\n                        println!("{{\\"ok\\":true}}");',
            'if json_flag {\n                        let meta = extract_metadata_json(&src).unwrap_or_else(|_| "{}".into());\n                        println!("{{\\"ok\\":true,\\"metadata\\":{meta}}}");',
            1,
        )
        mtxt = mtxt.replace(
            'println!("{{\\"ok\\":true}}");',
            'let meta = extract_metadata_json(&src).unwrap_or_else(|_| "{}".into()); println!("{{\\"ok\\":true,\\"metadata\\":{meta}}}");',
        )
        mp.write_text(mtxt, encoding="utf-8")
        print("  [ok]   src/main.rs: added `metadata` command & `check --json` attributes output")


def patch_ffi_and_header() -> None:
    fp = ROOT / "src" / "ffi.rs"
    if not fp.is_file():
        return
    ftxt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ss_get_metadata_json" not in ftxt:
        ftxt = ftxt.replace(
            "use crate::compile_source;",
            "use crate::compile_source;\nuse crate::metadata::extract_metadata_json;",
            1,
        )
        ftxt = ftxt.replace(
            "pub struct SpadeVmHandle {\n    vm: Vm<'static, FfiHostIo>,\n    last_error: CString,\n}",
            "pub struct SpadeVmHandle {\n    vm: Vm<'static, FfiHostIo>,\n    last_error: CString,\n    metadata_json: CString,\n}",
            1,
        )
        ftxt = ftxt.replace(
            "        let vm = Vm::new_owned(module, host, dir);\n        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))",
            "        let meta = extract_metadata_json(&src_str).unwrap_or_else(|_| \"{}\".into());\n        let metadata_json = CString::new(meta.replace('\\0', \"\")).unwrap_or_default();\n        let vm = Vm::new_owned(module, host, dir);\n        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default(), metadata_json }))",
            1,
        )
        ftxt = ftxt.replace(
            "        let vm = Vm::new_owned(module, host, dir);\n        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))",
            "        let vm = Vm::new_owned(module, host, dir);\n        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default(), metadata_json: CString::new(\"{}\").unwrap_or_default() }))",
            1,
        )
        ftxt += r"""

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_get_metadata_json(vm: *const SpadeVmHandle) -> *const c_char {
    if vm.is_null() { return ptr::null(); }
    unsafe { (*vm).metadata_json.as_ptr() }
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_get_metadata_json(src: *const c_char) -> *mut c_char {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src_str) = (unsafe { cstr_to_string(src) }) else {
            return ptr::null_mut();
        };
        match extract_metadata_json(&src_str) {
            Ok(json) => CString::new(json.replace('\0', "")).map(|c| c.into_raw()).unwrap_or(ptr::null_mut()),
            Err(_) => ptr::null_mut(),
        }
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_free_string(s: *mut c_char) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !s.is_null() {
            unsafe { drop(CString::from_raw(s)); }
        }
    }));
}
"""
        fp.write_text(ftxt, encoding="utf-8")
        print("  [ok]   src/ffi.rs: exported ss_vm_get_metadata_json, ss_get_metadata_json, ss_free_string")

    hp = ROOT / "include" / "spadescript.h"
    if hp.is_file():
        htxt = hp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "ss_get_metadata_json" not in htxt:
            htxt = htxt.replace(
                "void ss_vm_free(SpadeVmHandle *vm);",
                "const char *ss_vm_get_metadata_json(const SpadeVmHandle *vm);\n"
                "char *ss_get_metadata_json(const char *src);\n"
                "void ss_free_string(char *s);\n"
                "void ss_vm_free(SpadeVmHandle *vm);",
                1,
            )
            hp.write_text(htxt, encoding="utf-8")
            print("  [ok]   include/spadescript.h: added metadata C-ABI declarations")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_attributes_ignored_and_exported" in txt:
        print("  [skip] tests/spadescript_tests.rs already has attributes test")
        return

    test_code = r'''
#[test]
fn test_attributes_ignored_and_exported() {
    let src = r#"
        [Tool];
        [ExportGroup("Movement Settings")]
        [Export] private var _baseSpeed[float] = [5.0];
        [Export(PropertyHint.Range, "1,5")] private var _sprintMultiplier[float] = [1.8];
        [Export] public var _acceleration[float] = [15.0];

        [Signal]
        event health_depleted {
            write["depleted"];
        };

        [Rpc]
        define sync_pos[x, y] {
            write[x + y];
        };

        program initalize[] {
            write[_acceleration];
            sync_pos[3, 4];
            run_event[health_depleted];
        };
    "#;
    // 1) Language runtime ignores attributes completely and executes normally
    let host = run_source_captured(src, vec![], None).expect("attribute runtime test failed");
    assert_eq!(host.output, vec!["15", "7", "depleted"]);

    // 2) Metadata JSON preserves all attributes & groups for Godot / Editor server
    let meta = spadescript::metadata::extract_metadata_json(src).expect("metadata extraction failed");
    assert!(meta.contains("\"name\":\"Tool\""));
    assert!(meta.contains("\"name\":\"ExportGroup\""));
    assert!(meta.contains("\"group\":\"Movement Settings\""));
    assert!(meta.contains("\"name\":\"_baseSpeed\""));
    assert!(meta.contains("\"name\":\"Export\""));
    assert!(meta.contains("\"name\":\"Signal\""));
    assert!(meta.contains("\"name\":\"Rpc\""));
}
'''
    tp.write_text(txt.rstrip() + "\n" + test_code.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_attributes_ignored_and_exported")


def verify_and_build() -> None:
    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

    print("\n[1/3] Running cargo test ...")
    subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

    print("\n[2/3] Building release binary & libraries (cargo build --release) ...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

    exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    dist_lin = ROOT / "dist" / "linux" / "spadescript"
    if dist_lin.parent.is_dir() and exe.is_file():
        shutil.copy2(exe, dist_lin)
        os.chmod(dist_lin, 0o755)

    print("\n[3/3] Live CLI attribute + metadata JSON test ...")
    with tempfile.TemporaryDirectory() as tmp:
        ss = Path(tmp) / "attrs.ss"
        ss.write_text(
            '[ExportGroup("Movement Settings")]\n'
            '[Export] private var _baseSpeed[float] = [5.0];\n'
            '[Export] private var _sprintMultiplier[float] = [1.8];\n'
            'write[_baseSpeed];\n',
            encoding="utf-8",
        )
        p_meta = subprocess.run([str(exe), "metadata", str(ss)], text=True, capture_output=True, check=True)
        print("  metadata JSON:", p_meta.stdout.strip())
        p_run = subprocess.run([str(exe), "run", str(ss)], env={**env, "SPADE_VM": "1"}, text=True, capture_output=True, check=True)
        assert p_run.stdout.strip() == "5", f"Unexpected output: {p_run.stdout!r}"
        print("  runtime output:", p_run.stdout.strip())


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        (ROOT / "src" / "metadata.rs").write_text(METADATA_RS.lstrip("\n"), encoding="utf-8")
        patch_ast()
        patch_parser()
        patch_compiler()
        patch_codegen_c()
        patch_lib_and_main()
        patch_ffi_and_header()
        patch_tests()
        verify_and_build()
        print("\n=== ATTRIBUTES & GODOT METADATA EXPORT COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Attribute patch failed: {exc}\nRolling back src/, tests/, include/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
