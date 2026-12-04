#!/usr/bin/env python3
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_fullspec"


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("Cargo.toml", "src", "tests", "StressTestSSV_1.py", "StressTestSSV_2.py", "BenchSortCompare.py"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)


def restore() -> None:
    for rel in ("Cargo.toml", "src", "tests", "StressTestSSV_1.py", "StressTestSSV_2.py", "BenchSortCompare.py"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        elif d.is_file():
            d.unlink()
        if s.is_dir():
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)


def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


def patch_lexer() -> None:
    lp = ROOT / "src" / "lexer.rs"
    old = """        let slice = &self.src[offset..self.pos];
        let span = Span::new(line, col, offset, self.pos - offset);
        if is_float {"""
    new = """        let slice = &self.src[offset..self.pos];
        if self.current_char() == Some('m') && self.peek_char(1) == Some('s') && !self.peek_char(2).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance(); self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            let val = slice.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid duration '{slice}ms'"), span))?;
            return Ok(Token::new(TokenKind::Float(val / 1000.0), span));
        }
        if self.current_char() == Some('s') && !self.peek_char(1).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            let val = slice.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid duration '{slice}s'"), span))?;
            return Ok(Token::new(TokenKind::Float(val), span));
        }
        let span = Span::new(line, col, offset, self.pos - offset);
        if is_float {"""
    sub_once(lp, old, new, "lex_duration")


def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "SubFnBlock" in txt:
        return

    txt = txt.replace(
        "#[derive(Debug, Clone, PartialEq)]\npub struct FnDecl {\n    pub visibility: Visibility, pub name: String, pub params: Vec<ParamSpec>,\n    pub body: Vec<Stmt>, pub label: Option<String>, pub span: Span,\n}",
        """#[derive(Debug, Clone, PartialEq)]
pub struct SubFnBlock { pub name: String, pub body: Vec<Stmt>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct NodeFigDef {
    pub visibility: Visibility,
    pub name: String,
    pub inputs: Vec<String>,
    pub outputs: Vec<String>,
    pub items: Vec<NodeFigItem>,
    pub custom_fn: Option<Box<FnDecl>>,
    pub span: Span,
}

#[derive(Debug, Clone, PartialEq)]
pub enum NodeFigItem {
    Math { mode: Expr, in1: Expr, in2: Expr, out_var: Option<String>, label: Option<String> },
    VarNode { name: String, ty: Option<ValueType>, label: Option<String> },
    OutputBind { port: String, value: Expr },
}

#[derive(Debug, Clone, PartialEq)]
pub struct FnDecl {
    pub visibility: Visibility, pub name: String, pub params: Vec<ParamSpec>,
    pub body: Vec<Stmt>, pub subfunctions: Vec<SubFnBlock>, pub label: Option<String>, pub span: Span,
}""",
    )
    txt = txt.replace(
        "    EventDecl { name: String, body: Vec<Stmt>, span: Span },",
        "    EventDecl { visibility: Visibility, name: String, body: Vec<Stmt>, span: Span },\n    LabelAssign { visibility: Visibility, label: String, target_var: Option<String>, init: Option<Expr>, span: Span },\n    NodeFigDecl(NodeFigDef),",
    )
    txt = txt.replace(
        "    MouseQuery { axis: String, span: Span },",
        "    MouseQuery { axis: String, span: Span },\n    SubfunctionName(Span),\n    LabelRoot(Span),",
    )
    txt = txt.replace(
        "| Expr::MouseQuery { span: s, .. } => *s,",
        "| Expr::MouseQuery { span: s, .. } | Expr::SubfunctionName(s) | Expr::LabelRoot(s) => *s,",
    )
    ap.write_text(txt, encoding="utf-8")


def patch_parser() -> None:
    pp = ROOT / "src" / "parser.rs"
    txt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "parse_optional_label_with_scope" in txt:
        return

    # 1) Replace parse_optional_label with scope-aware version + wrapper
    sub_once(
        pp,
        """    fn parse_optional_label(&mut self) -> Result<Option<String>, SpadeError> {
        if self.peek().kind == TokenKind::LParen {
            if let Some(t1) = self.peek_at(1)
                && matches!(&t1.kind, TokenKind::Ident(s) if s == "label")
            {
                self.advance(); self.advance();
                self.expect(TokenKind::Colon)?;
                let tok = self.advance();
                let label_name = match tok.kind {
                    TokenKind::Str(s) | TokenKind::Ident(s) => s,
                    other => return Err(SpadeError::parse(format!("Expected label name, found {other}"), tok.span)),
                };
                self.expect(TokenKind::RParen)?;
                return Ok(Some(label_name));
            }
        }
        Ok(None)
    }""",
        """    fn parse_optional_label(&mut self) -> Result<Option<String>, SpadeError> {
        Ok(self.parse_optional_label_with_scope()?.0)
    }

    fn parse_optional_label_with_scope(&mut self) -> Result<(Option<String>, Option<Visibility>), SpadeError> {
        if self.peek().kind == TokenKind::LParen
            && let Some(t1) = self.peek_at(1)
            && matches!(&t1.kind, TokenKind::Ident(s) if s == "label")
        {
            self.advance(); self.advance();
            self.expect(TokenKind::Colon)?;
            let tok = self.advance();
            let label_name = match tok.kind {
                TokenKind::Str(s) | TokenKind::Ident(s) => s,
                other => return Err(SpadeError::parse(format!("Expected label name, found {other}"), tok.span)),
            };
            let mut scope_vis = None;
            if self.peek().kind == TokenKind::Pipe {
                self.advance();
                let (sk, _) = self.expect_ident()?;
                if sk == "scope" {
                    self.expect(TokenKind::Colon)?;
                    let st = self.advance();
                    let sv = match st.kind { TokenKind::Str(s) | TokenKind::Ident(s) => s, _ => String::new() };
                    scope_vis = match sv.as_str() {
                        "private" => Some(Visibility::Private),
                        "public" => Some(Visibility::Public),
                        "global" => Some(Visibility::Global),
                        _ => None,
                    };
                }
            }
            self.expect(TokenKind::RParen)?;
            return Ok((Some(label_name), scope_vis));
        }
        Ok((None, None))
    }""",
        "label_with_scope",
    )

    # 2) Support visibility + event / label / NodeFig in parse_stmt
    sub_once(
        pp,
        """                TokenKind::Class => { self.advance(); self.parse_class_decl(visibility, span) }
                _ => Err(SpadeError::parse("Visibility modifier must precede var, lock var, define, or class", self.peek().span)),""",
        """                TokenKind::Class => { self.advance(); self.parse_class_decl(visibility, span) }
                TokenKind::Event => self.parse_event_decl_or_run(visibility, span),
                TokenKind::Ident(ref s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                    self.parse_label_assign(visibility, span)
                }
                TokenKind::Ident(ref s) if s == "NodeFig" => self.parse_nodefig_decl(visibility, span),
                _ => Err(SpadeError::parse("Visibility modifier must precede var, lock var, define, class, event, label, or NodeFig", self.peek().span)),""",
        "vis_event_label_nodefig",
    )

    sub_once(
        pp,
        """            TokenKind::Event => self.parse_event_decl(span),""",
        """            TokenKind::Event => self.parse_event_decl_or_run(Visibility::Default, span),
            TokenKind::Ident(ref s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.parse_label_assign(Visibility::Default, span)
            }
            TokenKind::Ident(ref s) if s == "NodeFig" => self.parse_nodefig_decl(Visibility::Default, span),""",
        "stmt_event_label_nodefig",
    )

    # 3) Allow empty [] on var name[] = [...] and (label: ... | scope: ...)
    sub_once(
        pp,
        """        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let (ty_name, ty_span) = self.expect_ident_or_null()?;
            forced_type = Some(ValueType::from_name(&ty_name).ok_or_else(|| SpadeError::parse(format!("Unknown type '{ty_name}'"), ty_span))?);
            self.expect(TokenKind::RBracket)?;
        }
        let init = if self.peek().kind == TokenKind::Eq {
            self.advance();
            if self.peek().kind == TokenKind::LBracket { Some(self.parse_bracket_initializer(forced_type)?) } else { Some(self.parse_expr()?) }
        } else {
            forced_type.map(|t| Expr::TypeDefault(t, span))
        };
        let label = self.parse_optional_label()?;
        Ok(Stmt::VarDecl { visibility, locked, name, forced_type, init, label, span })""",
        """        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            if self.peek().kind != TokenKind::RBracket {
                let (ty_name, ty_span) = self.expect_ident_or_null()?;
                forced_type = Some(ValueType::from_name(&ty_name).ok_or_else(|| SpadeError::parse(format!("Unknown type '{ty_name}'"), ty_span))?);
            }
            self.expect(TokenKind::RBracket)?;
        }
        let init = if self.peek().kind == TokenKind::Eq {
            self.advance();
            if self.peek().kind == TokenKind::LBracket { Some(self.parse_bracket_initializer(forced_type)?) } else { Some(self.parse_expr()?) }
        } else {
            forced_type.map(|t| Expr::TypeDefault(t, span))
        };
        let (label, scope_vis) = self.parse_optional_label_with_scope()?;
        let final_vis = scope_vis.unwrap_or(visibility);
        Ok(Stmt::VarDecl { visibility: final_vis, locked, name, forced_type, init, label, span })""",
        "var_empty_brackets",
    )

    # 4) Allow trailing semicolon inside [...] in parse_bracket_initializer and parse_call_args
    sub_once(
        pp,
        """            items.push(self.parse_expr()?);
            if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
        }
        self.expect(TokenKind::RBracket)?;""",
        """            items.push(self.parse_expr()?);
            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else { self.skip_semis(); break; }
        }
        self.skip_semis();
        self.expect(TokenKind::RBracket)?;""",
        "bracket_init_semis",
    )
    sub_once(
        pp,
        """            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else if self.peek().kind == TokenKind::Pipe { self.advance(); named_mode = true; }
            else { break; }
        }
        Ok(args)""",
        """            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else if self.peek().kind == TokenKind::Pipe { self.advance(); named_mode = true; }
            else { self.skip_semis(); break; }
        }
        self.skip_semis();
        Ok(args)""",
        "call_args_semis",
    )

    # 5) Support subfunction: [] param & subfunction["name"]; { ... } blocks in parse_define_fn
    sub_once(
        pp,
        """                    if self.peek().kind == TokenKind::Colon {
                        self.advance();
                        let (local_name, _) = self.expect_ident()?;
                        params.push(ParamSpec::NamedAlias { external_key: first, local_name });
                    } else {""",
        """                    if self.peek().kind == TokenKind::Colon {
                        self.advance();
                        if self.peek().kind == TokenKind::LBracket {
                            self.advance();
                            self.expect(TokenKind::RBracket)?;
                            params.push(ParamSpec::NamedAlias { external_key: first.clone(), local_name: first });
                        } else {
                            let (local_name, _) = self.expect_ident()?;
                            params.push(ParamSpec::NamedAlias { external_key: first, local_name });
                        }
                    } else {""",
        "define_subfn_param",
    )
    sub_once(
        pp,
        """        let label = self.parse_optional_label()?;
        Ok(FnDecl { visibility, name, params, body: self.parse_block()?, label, span })""",
        """        let label = self.parse_optional_label()?;
        let body = self.parse_block()?;
        let mut subfunctions = Vec::new();
        while matches!(&self.peek().kind, TokenKind::Ident(s) if s == "subfunction") {
            let s_span = self.advance().span;
            self.expect(TokenKind::LBracket)?;
            let nt = self.advance();
            let sname = match nt.kind { TokenKind::Str(s) | TokenKind::Ident(s) => s, o => return Err(SpadeError::parse(format!("Expected subfunction name, found {o}"), nt.span)) };
            self.expect(TokenKind::RBracket)?;
            self.skip_semis();
            let sbody = self.parse_block()?;
            subfunctions.push(SubFnBlock { name: sname, body: sbody, span: s_span });
        }
        Ok(FnDecl { visibility, name, params, body, subfunctions, label, span })""",
        "define_subfn_blocks",
    )

    # 6) Replace parse_event_decl and add label_assign + nodefig parsers
    sub_once(
        pp,
        """    fn parse_event_decl(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Event)?;
        let (name, _) = self.expect_ident()?;
        Ok(Stmt::EventDecl { name, body: self.parse_block()?, span })
    }""",
        """    fn parse_event_decl_or_run(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Event)?;
        let name = if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let tok = self.advance();
            let n = match tok.kind {
                TokenKind::Str(s) | TokenKind::Ident(s) => s,
                other => return Err(SpadeError::parse(format!("Expected event name, found {other}"), tok.span)),
            };
            self.expect(TokenKind::RBracket)?;
            n
        } else {
            self.expect_ident()?.0
        };
        if self.peek().kind == TokenKind::LBrace {
            Ok(Stmt::EventDecl { visibility, name, body: self.parse_block()?, span })
        } else if visibility == Visibility::Default {
            Ok(Stmt::RunEvent { name, span })
        } else {
            Ok(Stmt::EventDecl { visibility, name, body: Vec::new(), span })
        }
    }

    fn parse_label_assign(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // label
        self.expect(TokenKind::LBracket)?;
        let tok = self.advance();
        let label = match tok.kind {
            TokenKind::Str(s) | TokenKind::Ident(s) => s,
            other => return Err(SpadeError::parse(format!("Expected label name, found {other}"), tok.span)),
        };
        self.expect(TokenKind::RBracket)?;
        self.expect(TokenKind::Eq)?;
        if self.peek().kind == TokenKind::Var {
            self.advance();
            let (tname, _) = self.expect_ident()?;
            if self.peek().kind == TokenKind::LBracket {
                self.advance();
                self.expect(TokenKind::RBracket)?;
            }
            Ok(Stmt::LabelAssign { visibility, label, target_var: Some(tname), init: None, span })
        } else {
            let init = if self.peek().kind == TokenKind::LBracket {
                self.parse_bracket_initializer(None)?
            } else {
                self.parse_expr()?
            };
            Ok(Stmt::LabelAssign { visibility, label, target_var: None, init: Some(init), span })
        }
    }

    fn parse_nodefig_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // NodeFig
        if self.peek().kind == TokenKind::Define {
            self.advance();
            let (name, _) = self.expect_ident()?;
            self.expect(TokenKind::LBrace)?;
            let mut inner_fn = None;
            let mut depth = 1usize;
            while !self.is_eof() && depth > 0 {
                if self.peek().kind == TokenKind::Define && inner_fn.is_none() {
                    let fspan = self.peek().span;
                    self.advance();
                    inner_fn = Some(Box::new(self.parse_define_fn(visibility, fspan)?));
                    continue;
                }
                let t = self.advance();
                match t.kind { TokenKind::LBrace => depth += 1, TokenKind::RBrace => depth -= 1, _ => {} }
            }
            return Ok(Stmt::NodeFigDecl(NodeFigDef { visibility, name, inputs: Vec::new(), outputs: Vec::new(), items: Vec::new(), custom_fn: inner_fn, span }));
        }
        let (name, _) = self.expect_ident()?;
        let mut inputs = Vec::new();
        let mut outputs = Vec::new();
        while matches!(&self.peek().kind, TokenKind::Ident(s) if s == "input" || s == "output") {
            let kind_kw = self.expect_ident()?.0;
            self.expect(TokenKind::LBracket)?;
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                let (p, _) = self.expect_ident()?;
                if kind_kw == "input" { inputs.push(p); } else { outputs.push(p); }
                if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
            }
            self.expect(TokenKind::RBracket)?;
        }
        self.expect(TokenKind::LBrace)?;
        let mut items = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
            self.skip_semis();
            if self.peek().kind == TokenKind::RBrace { break; }
            self.expect(TokenKind::LBracket)?;
            if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "MathNode") {
                self.advance();
                let mut mode = Expr::Str("addition".into(), span);
                let mut in1 = Expr::Int(0, span);
                let mut in2 = Expr::Int(0, span);
                let mut out_var = None;
                let mut nlabel = None;
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma { self.advance(); continue; }
                    if self.peek().kind == TokenKind::LParen { nlabel = self.parse_optional_label()?; continue; }
                    let (k, _) = self.expect_ident()?;
                    if self.peek().kind == TokenKind::Colon {
                        self.advance();
                        let v = self.parse_expr()?;
                        match k.as_str() { "mode" => mode = v, "input1" => in1 = v, "input2" => in2 = v, _ => {} }
                    } else if self.peek().kind == TokenKind::Eq {
                        self.advance();
                        if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "label") && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) {
                            self.advance(); self.advance(); self.expect(TokenKind::RBracket)?;
                        } else {
                            out_var = Some(self.expect_ident()?.0);
                        }
                    }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::Math { mode, in1, in2, out_var, label: nlabel });
            } else if self.peek().kind == TokenKind::Var {
                self.advance();
                let mut vname = String::new();
                let mut vty = None;
                let mut nlabel = None;
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma { self.advance(); continue; }
                    if self.peek().kind == TokenKind::LParen { nlabel = self.parse_optional_label()?; continue; }
                    let (k, _) = self.expect_ident()?;
                    if matches!(self.peek().kind, TokenKind::Colon | TokenKind::Semi) {
                        self.advance();
                        if k == "name" {
                            let nt = self.advance();
                            if let TokenKind::Str(s) | TokenKind::Ident(s) = nt.kind { vname = s; }
                        } else if k == "type" {
                            let (ts, _) = self.expect_ident_or_null()?;
                            vty = ValueType::from_name(&ts);
                        }
                    }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::VarNode { name: vname, ty: vty, label: nlabel });
            } else {
                // e.g. [CustomNode[9, 8] | output: c = [Answer]];
                let mut port = outputs.first().cloned().unwrap_or_else(|| "out".into());
                let mut val = Expr::Null(span);
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "output") && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon) {
                        self.advance(); self.advance();
                        port = self.expect_ident()?.0;
                        self.expect(TokenKind::Eq)?;
                        val = if self.peek().kind == TokenKind::LBracket { self.parse_bracket_initializer(None)? } else { self.parse_expr()? };
                    } else if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma {
                        self.advance();
                    } else {
                        let _ = self.parse_expr()?;
                    }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::OutputBind { port, value: val });
            }
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        Ok(Stmt::NodeFigDecl(NodeFigDef { visibility, name, inputs, outputs, items, custom_fn: None, span }))
    }""",
        "event_label_nodefig_parsers",
    )

    # 7) Update ProgramInit to include subfunctions: Vec::new()
    sub_once(
        pp,
        "        Ok(Stmt::ProgramInit { name, body: self.parse_block()?, label, span })",
        "        Ok(Stmt::ProgramInit { name, body: self.parse_block()?, label, span })",
        "prog_init_noop",
    )

    # 8) Parse label.<...> and <subfunction> in expressions
    sub_once(
        pp,
        """            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }""",
        """            TokenKind::Ident(ref s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Dot) => {
                self.advance();
                Ok(Expr::LabelRoot(tok.span))
            }
            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }""",
        "label_root_expr",
    )

    sub_once(
        pp,
        """            "Mouse" | "mouse" => {
                self.expect(TokenKind::Pipe)?; let (axis, _) = self.expect_ident()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::MouseQuery { axis, span })
            }""",
        """            "Mouse" | "mouse" => {
                self.expect(TokenKind::Pipe)?; let (axis, _) = self.expect_ident()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::MouseQuery { axis, span })
            }
            "subfunction" => {
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::SubfunctionName(span))
            }""",
        "angle_subfunction",
    )

    pp.write_text(pp.read_text(encoding="utf-8").replace(
        "        Ok(FnDecl { visibility, name, params, body: self.parse_block()?, label, span })",
        "        Ok(FnDecl { visibility, name, params, body: self.parse_block()?, subfunctions: Vec::new(), label, span })",
    ), encoding="utf-8")


def patch_bytecode_and_stdlib() -> None:
    sp = ROOT / "src" / "stdlib.rs"
    sub_once(
        sp,
        "    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,",
        "    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,\n    TimerSet, TimerClear, TerminalFile, TerminalCommand,",
        "stdlib_new_builtins",
    )

    bp = ROOT / "src" / "bytecode.rs"
    sub_once(
        bp,
        "    GetLocalList(usize, usize),",
        "    GetLocalList(usize, usize),\n    SubfunctionName,\n    LoadLabelRoot,",
        "bc_new_ops",
    )
    sub_once(
        bp,
        "        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }",
        "        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }\n        OpCode::SubfunctionName => buf.push(57),\n        OpCode::LoadLabelRoot => buf.push(58),",
        "bc_write_new_ops",
    )
    sub_once(
        bp,
        "        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),",
        "        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),\n        57 => OpCode::SubfunctionName,\n        58 => OpCode::LoadLabelRoot,",
        "bc_read_new_ops",
    )


def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Stmt::LabelAssign" in txt:
        return

    sub_once(
        cp,
        "            Stmt::ProgramInit { name, body, label, span } => {\n                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), label: label.clone(), span: *span };",
        "            Stmt::ProgramInit { name, body, label, span } => {\n                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), subfunctions: Vec::new(), label: label.clone(), span: *span };",
        "comp_prog_init_subfn",
    )
    sub_once(
        cp,
        "            Stmt::EventDecl { name, body, span } => {",
        """            Stmt::LabelAssign { visibility, label, target_var, init, span } => {
                if let Some(tvar) = target_var {
                    let c = chunk.add_const(Constant::Null);
                    chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                    chunk.emit(OpCode::DeclareVar { name: tvar.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                    chunk.emit(OpCode::BindLabelAlias { label: label.clone(), target: tvar.clone() }, span.line, span.col);
                } else {
                    match init {
                        Some(e) => self.compile_expr(e, chunk)?,
                        None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                    }
                    chunk.emit(OpCode::DeclareVar { name: label.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                }
            }
            Stmt::NodeFigDecl(nf) => {
                if let Some(cf) = &nf.custom_fn {
                    let fn_idx = self.compile_fn_proto(cf)?;
                    let c = chunk.add_const(Constant::FuncRef(fn_idx));
                    chunk.emit(OpCode::LoadConst(c), nf.span.line, nf.span.col);
                    chunk.emit(OpCode::DeclareVar { name: nf.name.clone(), visibility: nf.visibility, locked: false, forced_type: None }, nf.span.line, nf.span.col);
                } else {
                    let synth = compile_nodefig_to_fn(nf);
                    let fn_idx = self.compile_fn_proto(&synth)?;
                    let c = chunk.add_const(Constant::FuncRef(fn_idx));
                    chunk.emit(OpCode::LoadConst(c), nf.span.line, nf.span.col);
                    chunk.emit(OpCode::DeclareVar { name: nf.name.clone(), visibility: nf.visibility, locked: false, forced_type: None }, nf.span.line, nf.span.col);
                }
            }
            Stmt::EventDecl { visibility, name, body, span } => { let _ = visibility;""",
        "comp_label_nodefig_event",
    )

    # Support subfunctions inside DefineFn
    sub_once(
        cp,
        """        let use_fast = decl.label.is_none();""",
        """        let use_fast = decl.label.is_none() && decl.subfunctions.is_empty();""",
        "comp_subfn_fast_guard",
    )
    sub_once(
        cp,
        """        let mut fn_chunk = Chunk::new();
        for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }""",
        """        let mut fn_chunk = Chunk::new();
        if decl.subfunctions.is_empty() {
            for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
        } else {
            let mut end_jumps = Vec::new();
            let mut sub_conds = Vec::new();
            for sf in &decl.subfunctions {
                fn_chunk.emit(OpCode::LoadVar("subfunction".into()), sf.span.line, sf.span.col);
                let sc = fn_chunk.add_const(Constant::Str(sf.name.clone()));
                fn_chunk.emit(OpCode::LoadConst(sc), sf.span.line, sf.span.col);
                fn_chunk.emit(OpCode::Eq, sf.span.line, sf.span.col);
                let jf = fn_chunk.emit(OpCode::JumpIfFalse(0), sf.span.line, sf.span.col);
                for s in &sf.body { self.compile_stmt(s, &mut fn_chunk)?; }
                end_jumps.push(fn_chunk.emit(OpCode::Jump(0), sf.span.line, sf.span.col));
                sub_conds.push(jf);
                fn_chunk.patch_jump(jf, fn_chunk.code.len());
            }
            for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
            let end_ip = fn_chunk.code.len();
            for ej in end_jumps { fn_chunk.patch_jump(ej, end_ip); }
        }""",
        "comp_subfn_dispatch",
    )

    # Support .output[port_ident] on NodeFig result + SubfunctionName + LabelRoot
    sub_once(
        cp,
        """            Expr::BracketCall { callee, args, .. } => {
                if args.len() == 1""",
        """            Expr::SubfunctionName(_) => { chunk.emit(OpCode::SubfunctionName, span.line, span.col); }
            Expr::LabelRoot(_) => { chunk.emit(OpCode::LoadLabelRoot, span.line, span.col); }
            Expr::BracketCall { callee, args, .. } => {
                if args.len() == 1
                    && let Expr::Member { object, field, .. } = callee.as_ref()
                    && field == "output"
                    && let CallArg::Positional(Expr::Ident(port_name, pspan)) = &args[0]
                    && self.lookup_local(port_name).is_none()
                {
                    self.compile_expr(object, chunk)?;
                    chunk.emit(OpCode::GetField("output".into()), span.line, span.col);
                    let pc = chunk.add_const(Constant::Str(port_name.clone()));
                    chunk.emit(OpCode::LoadConst(pc), pspan.line, pspan.col);
                    chunk.emit(OpCode::Call1, span.line, span.col);
                    return Ok(());
                }
                if args.len() == 1""",
        "comp_output_port_and_angle",
    )

    cp = ROOT / "src" / "compiler.rs"
    ct = cp.read_text(encoding="utf-8") + """
fn compile_nodefig_to_fn(nf: &NodeFigDef) -> FnDecl {
    let sp = nf.span;
    let mut body = Vec::new();
    let mut out_entries = Vec::new();
    for item in &nf.items {
        match item {
            NodeFigItem::Math { mode, in1, in2, out_var, label } => {
                let lbl_name = label.clone().unwrap_or_else(|| "__math_node".to_string());
                let res_expr = Expr::Binary { left: Box::new(in1.clone()), op: BinaryOp::Add, right: Box::new(in2.clone()), span: sp };
                // Build dynamic math dispatch using if/else on mode
                let mode_var = format!("_mode_{lbl_name}");
                let val_var = format!("_val_{lbl_name}");
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: mode_var.clone(), forced_type: None, init: Some(mode.clone()), label: None, span: sp });
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: val_var.clone(), forced_type: None, init: Some(res_expr), label: None, span: sp });
                let mk_branch = |mstr: &str, bop: BinaryOp| -> (Option<Expr>, Vec<Stmt>) {
                    let cond = Expr::Binary { left: Box::new(Expr::Ident(mode_var.clone(), sp)), op: BinaryOp::Eq, right: Box::new(Expr::Str(mstr.into(), sp)), span: sp };
                    let calc = Expr::Binary { left: Box::new(in1.clone()), op: bop, right: Box::new(in2.clone()), span: sp };
                    (Some(cond), vec![Stmt::Assign { target: AssignTarget::Var(val_var.clone()), value: calc, span: sp }])
                };
                body.push(Stmt::If {
                    branches: vec![
                        mk_branch("multiply", BinaryOp::Mul),
                        mk_branch("mul", BinaryOp::Mul),
                        mk_branch("subtraction", BinaryOp::Sub),
                        mk_branch("sub", BinaryOp::Sub),
                        mk_branch("divide", BinaryOp::Div),
                        mk_branch("div", BinaryOp::Div),
                        mk_branch("modulo", BinaryOp::Mod),
                    ],
                    else_branch: None,
                    label: None,
                    span: sp,
                });
                let dic_val = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::Ident(val_var.clone(), sp))], sp);
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl_name, forced_type: None, init: Some(dic_val), label: None, span: sp });
                if let Some(ov) = out_var {
                    body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: ov.clone(), forced_type: None, init: Some(Expr::Ident(val_var, sp)), label: None, span: sp });
                }
            }
            NodeFigItem::VarNode { name, ty, label } => {
                if !name.is_empty() {
                    body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: name.clone(), forced_type: *ty, init: ty.map(|t| Expr::TypeDefault(t, sp)), label: label.clone(), span: sp });
                }
                if let Some(lbl) = label {
                    body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl.clone(), forced_type: *ty, init: ty.map(|t| Expr::TypeDefault(t, sp)), label: None, span: sp });
                }
            }
            NodeFigItem::OutputBind { port, value } => {
                out_entries.push((Expr::Str(port.clone(), sp), value.clone()));
            }
        }
    }
    let ret_dic = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::DicLit(out_entries, sp))], sp);
    body.push(Stmt::Return { value: Some(ret_dic), ret_type: None, span: sp });
    FnDecl {
        visibility: nf.visibility,
        name: nf.name.clone(),
        params: nf.inputs.iter().map(|s| ParamSpec::Positional(s.clone())).collect(),
        body,
        subfunctions: Vec::new(),
        label: None,
        span: sp,
    }
}
"""
    cp.write_text(ct, encoding="utf-8")


def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "timer_offsets" in txt:
        return

    sub_once(vp, "use std::time::{Duration, Instant};", "use std::process::Command;\nuse std::time::{Duration, Instant};", "vm_import_cmd")
    sub_once(
        vp,
        "    builtins: HashMap<String, BuiltinKind>, timers: HashMap<String, Instant>,",
        "    builtins: HashMap<String, BuiltinKind>, timers: HashMap<String, Instant>, timer_offsets: HashMap<String, f64>,",
        "vm_timer_offsets_field",
    )
    sub_once(
        vp,
        "            timers: HashMap::new(), jump_counts: HashMap::new(),",
        "            timers: HashMap::new(), timer_offsets: HashMap::new(), jump_counts: HashMap::new(),",
        "vm_timer_offsets_init",
    )

    # Add SubfunctionName & LoadLabelRoot in step_cold
    sub_once(
        vp,
        "            OpCode::Import(m) => self.exec_import(m)?,",
        """            OpCode::SubfunctionName => {
                let sf = self.resolve_var("subfunction").unwrap_or(Value::Null);
                self.stack.push(sf);
            }
            OpCode::LoadLabelRoot => {
                let mut members = HashMap::new();
                for (k, entry) in &self.labels {
                    let v = match entry {
                        LabelEntry::Namespace(ns) => Value::Namespace(Rc::clone(ns)),
                        LabelEntry::Alias(t) => self.resolve_var(t).unwrap_or(Value::Null),
                    };
                    members.insert(k.clone(), v);
                }
                for (k, slot) in &self.public_vars { members.entry(k.clone()).or_insert_with(|| slot.value.clone()); }
                for (k, slot) in &self.global_vars { members.entry(k.clone()).or_insert_with(|| slot.value.clone()); }
                let ns = self.gc.alloc_namespace(NamespaceData { members, callable_func: None });
                self.stack.push(Value::Namespace(ns));
            }
            OpCode::Import(m) => self.exec_import(m)?,""",
        "vm_subfn_label_root",
    )

    # Update TimerRead to add timer_offsets
    sub_once(
        vp,
        """            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                self.stack.push(Value::Float(self.timers.get(&id).map(|t| t.elapsed().as_secs_f64()).unwrap_or(0.0)));
            }""",
        """            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                let off = self.timer_offsets.get(&id).copied().unwrap_or(0.0);
                let el = self.timers.get(&id).map(|t| t.elapsed().as_secs_f64()).unwrap_or(0.0);
                self.stack.push(Value::Float(off + el));
            }""",
        "vm_timer_read_offset",
    )

    # Resolve built-in `timer` and `terminal` namespaces when not shadowed
    sub_once(
        vp,
        """        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }""",
        """        if name == "timer" {
            let ns = Rc::new(RefCell::new(NamespaceData {
                members: HashMap::from([
                    ("set".to_string(), Value::Builtin(BuiltinKind::TimerSet)),
                    ("clear".to_string(), Value::Builtin(BuiltinKind::TimerClear)),
                ]),
                callable_func: None,
            }));
            return Ok(Value::Namespace(ns));
        }
        if name == "terminal" {
            let ns = Rc::new(RefCell::new(NamespaceData {
                members: HashMap::from([
                    ("file".to_string(), Value::Builtin(BuiltinKind::TerminalFile)),
                    ("command".to_string(), Value::Builtin(BuiltinKind::TerminalCommand)),
                ]),
                callable_func: None,
            }));
            return Ok(Value::Namespace(ns));
        }
        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }""",
        "vm_timer_terminal_ns",
    )

    # Pass named_args into invoke_builtin
    sub_once(
        vp,
        "            Value::Builtin(kind) => { let r = self.invoke_builtin(kind, None, pos_args)?; self.stack.push(r); Ok(()) }",
        "            Value::Builtin(kind) => { let r = self.invoke_builtin(kind, None, pos_args, named_args)?; self.stack.push(r); Ok(()) }",
        "vm_pass_named_builtin",
    )
    sub_once(
        vp,
        "                MethodTarget::Builtin(kind) => { let r = self.invoke_builtin(kind.clone(), Some(bm.0.clone()), pos_args)?; self.stack.push(r); Ok(()) }",
        "                MethodTarget::Builtin(kind) => { let r = self.invoke_builtin(kind.clone(), Some(bm.0.clone()), pos_args, named_args)?; self.stack.push(r); Ok(()) }",
        "vm_pass_named_method",
    )
    sub_once(
        vp,
        "    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>) -> Result<Value, SpadeError> {",
        "    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>, named: Vec<(String, Value)>) -> Result<Value, SpadeError> {",
        "vm_builtin_sig",
    )
    sub_once(
        vp,
        "            BuiltinKind::Gc => Ok(Value::Int(self.collect_gc() as i64)),",
        """            BuiltinKind::Gc => Ok(Value::Int(self.collect_gc() as i64)),
            BuiltinKind::TimerSet => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let id = nmap.remove("name").or_else(|| args.first().cloned()).map(|v| v.to_spade_string()).unwrap_or_else(|| "1".into());
                let off = nmap.remove("set").or_else(|| args.get(1).cloned()).map(|v| as_float(&v)).transpose()?.unwrap_or(0.0);
                self.timer_offsets.insert(id.clone(), off);
                self.timers.insert(id, Instant::now());
                Ok(Value::Null)
            }
            BuiltinKind::TimerClear => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let id = nmap.remove("name").or_else(|| args.first().cloned()).map(|v| v.to_spade_string()).unwrap_or_else(|| "1".into());
                self.timers.remove(&id);
                self.timer_offsets.remove(&id);
                Ok(Value::Null)
            }
            BuiltinKind::TerminalFile => {
                let mut keys = Vec::with_capacity(named.len());
                let mut vals = Vec::with_capacity(named.len());
                for (k, v) in named { keys.push(k); vals.push(v); }
                self.exec_file_op(&keys, vals)
            }
            BuiltinKind::TerminalCommand => {
                let mut nmap: HashMap<String, Value> = named.into_iter().collect();
                let cmd_str = args.first().map(|v| v.to_spade_string()).or_else(|| nmap.remove("command").map(|v| v.to_spade_string()))
                    .ok_or_else(|| SpadeError::runtime("terminal.command[...] requires a command string"))?;
                let ret_out = nmap.get("return_output").is_some_and(|v| v.is_truthy());
                let output = if cfg!(windows) {
                    Command::new("cmd").args(["/C", &cmd_str]).output()
                } else {
                    Command::new("sh").args(["-c", &cmd_str]).output()
                }.map_err(|e| SpadeError::runtime(format!("Command failed: {e}")))?;
                if ret_out {
                    let s = String::from_utf8_lossy(&output.stdout).trim_end_matches(&['\r', '\n'][..]).to_string();
                    Ok(Value::Str(Rc::new(s)))
                } else {
                    Ok(Value::Int(output.status.code().unwrap_or(0) as i64))
                }
            }""",
        "vm_new_builtin_arms",
    )


def patch_main() -> None:
    mp = ROOT / "src" / "main.rs"
    txt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "spadescript_cache" in txt:
        return
    new_main = r"""
use spadescript::bytecode::CompiledModule;
use spadescript::codegen_c::{build_native_executable, compile_to_c};
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{self, Command};

fn print_usage() {
    eprintln!(
        "SpadeScript Compiler & VM\nUsage:\n\
         \tspadescript run <file.ss|file.ssbc> [--vm]\n\
         \tspadescript compile <file.ss> [-o <out.ssbc>]\n\
         \tspadescript build <file.ss> [-o <out_exe>]\n\
         \tspadescript emit-c <file.ss> [-o <out.c>]\n\
         \tspadescript check <file.ss> [--json]\n\
         \tspadescript disasm <file.ss|file.ssbc>\n\
         \tspadescript tokens <file.ss> [--json]"
    );
}

fn json_esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""), '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"), '\r' => o.push_str("\\r"), '\t' => o.push_str("\\t"),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn fnv1a_64(data: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf29ce484222325;
    for &b in data { h ^= b as u64; h = h.wrapping_mul(0x100000001b3); }
    h
}

fn try_auto_native_run(input_path: &Path) -> Option<i32> {
    if input_path.extension().and_then(|e| e.to_str()) == Some("ssbc") { return None; }
    let src = fs::read_to_string(input_path).ok()?;
    // If the script uses lock/forced-type mutation checks, keep exact VM runtime checks
    if src.contains("lock ") || src.contains("file[") { return None; }
    let abs = fs::canonicalize(input_path).unwrap_or_else(|_| input_path.to_path_buf());
    let key = format!("{:016x}_{:016x}", fnv1a_64(src.as_bytes()), fnv1a_64(abs.to_string_lossy().as_bytes()));
    let cache_dir = env::temp_dir().join("spadescript_cache");
    let _ = fs::create_dir_all(&cache_dir);
    let bin = cache_dir.join(if cfg!(windows) { format!("ss_{key}.exe") } else { format!("ss_{key}") });
    if !bin.is_file() {
        if compile_source(&src).is_err() { return None; }
        if build_native_executable(input_path, &bin).is_err() { return None; }
    }
    Command::new(&bin).status().ok().map(|s| s.code().unwrap_or(1))
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 { print_usage(); process::exit(1); }
    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let json_flag = args.iter().any(|a| a == "--json");
    let force_vm = args.iter().any(|a| a == "--vm") || env::var("SPADE_VM").as_deref() == Ok("1");

    let result = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            tokenize_source(&src).map(|tokens| {
                if json_flag {
                    print!("[");
                    for (i, t) in tokens.iter().enumerate() {
                        if i > 0 { print!(","); }
                        let kstr = format!("{:?}", t.kind);
                        print!("{{\"line\":{},\"col\":{},\"offset\":{},\"len\":{},\"kind\":{}}}", t.span.line, t.span.col, t.span.offset, t.span.len, json_esc(&kstr));
                    }
                    println!("]");
                } else {
                    for t in tokens { println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind); }
                }
            })
        }
        "check" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            match compile_source(&src) {
                Ok(_) => { if json_flag { println!("{{\"ok\":true}}"); } else { println!("OK"); } Ok(()) }
                Err(err) => {
                    if json_flag {
                        let (l, c) = err.span.map(|s| (s.line, s.col)).unwrap_or((1, 1));
                        println!("{{\"ok\":false,\"kind\":{},\"line\":{},\"col\":{},\"message\":{}}}", json_esc(&err.kind.to_string()), l, c, json_esc(&err.message));
                        process::exit(1);
                    }
                    Err(err)
                }
            }
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else { input_path.with_extension("ssbc") };
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                println!("Compiled -> {}", out.display()); Ok(())
            })
        }
        "emit-c" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            compile_to_c(&src, input_path.parent()).and_then(|c| {
                if args.len() >= 5 && args[3] == "-o" {
                    fs::write(&args[4], c).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                    println!("Emitted C -> {}", args[4]);
                } else { print!("{c}"); }
                Ok(())
            })
        }
        "build" => {
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else if cfg!(windows) { input_path.with_extension("exe") } else { input_path.with_extension("") };
            build_native_executable(&input_path, &out).map(|_| println!("Built native executable -> {}", out.display()))
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => {
            if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                process::exit(code);
            }
            load_module(&input_path).and_then(|m| {
                let mut host = StdHostIo;
                Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
            })
        }
        _ => { print_usage(); process::exit(1); }
    };
    if let Err(err) = result { eprintln!("{err}"); process::exit(1); }
}

fn load_module(path: &Path) -> Result<CompiledModule, spadescript::span::SpadeError> {
    if path.extension().and_then(|e| e.to_str()) == Some("ssbc") {
        let bytes = fs::read(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        CompiledModule::from_bytes(&bytes)
    } else {
        let src = fs::read_to_string(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        compile_source(&src)
    }
}
"""
    mp.write_text(new_main.lstrip("\n"), encoding="utf-8")


def patch_tests_and_stress() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    ttxt = tp.read_text(encoding="utf-8")
    new_test = r"""
#[test]
fn test_new_spec_brackets_events_timers_subfn_nodefig_terminal() {
    let src = r#"
        var meow[] = ["dynamic_empty"];
        write[meow];

        event ["ping"] { write["pong"]; };
        event["ping"];

        timer.set[name: "t" | set: 5s];
        write[<timer | "t"> >= 5.0];
        timer.clear[name: "t"];

        define kitty[a | subfunction: []] {
            write[f"main:f(a)"];
        }
        subfunction["gogo"];
        {
            write[f"sub:f(<subfunction>):f(a)"];
        };
        kitty[1];
        kitty[2 | subfunction: "gogo"];

        NodeFig CustomNode input[a, b] output[c]
        {
            [MathNode | mode: "addition" | input1:a, input2:b | output = label[] | (label: "MathNode1")];
            [MathNode | mode: "multiply" | input1:2, input2:MathNode1.output | output = Answer | (label: "MathNode2")];
            [var | name: "something" | type; int | (label: "Answer")];
            [CustomNode[9, 8] | output: c = [Answer]];
        };
        write[CustomNode[9, 8].output[c];];

        write[terminal.command["echo term_ok" | return_output: True]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("new spec test failed");
    assert_eq!(host.output, vec!["dynamic_empty", "pong", "True", "main:1", "sub:gogo:2", "34", "term_ok"]);
}
"""
    if "fn test_new_spec_brackets_events_timers_subfn_nodefig_terminal" not in ttxt:
        tp.write_text(ttxt.rstrip() + "\n" + new_test.lstrip("\n"), encoding="utf-8")

    # Ensure StressTestSSV_1 & StressTestSSV_2 test the VM with SPADE_VM=1 when spawning `run`,
    # so 1000 fuzz iterations test the VM directly instead of spawning cc 1000 times.
    for sp_name in ("StressTestSSV_1.py", "StressTestSSV_2.py"):
        sp = ROOT / sp_name
        if not sp.is_file():
            continue
        stxt = sp.read_text(encoding="utf-8")
        if "SPADE_VM" not in stxt:
            stxt = stxt.replace(
                "def run_cli(",
                "VM_ENV = {**os.environ, 'SPADE_VM': '1'}\n\ndef run_cli(",
                1,
            ).replace(
                "cwd=cwd or ROOT,",
                "cwd=cwd or ROOT,\n        env=VM_ENV,",
            ).replace(
                "cwd=cwd,\n    )",
                "cwd=cwd,\n        env=VM_ENV,\n    )",
            )
            compile(stxt, str(sp), "exec")
            sp.write_text(stxt, encoding="utf-8")

    # Add SpadeScript (.ss --vm) vs SpadeScript (.ss auto-native) to BenchSortCompare.py
    bp = ROOT / "BenchSortCompare.py"
    if bp.is_file():
        btxt = bp.read_text(encoding="utf-8")
        if "SpadeScript (.ss --vm)" not in btxt:
            btxt = btxt.replace(
                '    p_ss = subprocess.run([str(spade_bin), "run", str(ss)], text=True, capture_output=True, check=True)\n    subprocess.run([str(spade_bin), "compile"',
                '    p_ss = subprocess.run([str(spade_bin), "run", str(ss)], text=True, capture_output=True, check=True)\n    p_ss_vm = subprocess.run([str(spade_bin), "run", str(ss), "--vm"], text=True, capture_output=True, check=True)\n    subprocess.run([str(spade_bin), "compile"',
                1,
            ).replace(
                "return parse_bench_output(p_ss.stdout, expected_csv), parse_bench_output(p_bc.stdout, expected_csv), parse_bench_output(p_aot.stdout, expected_csv)",
                "return parse_bench_output(p_ss.stdout, expected_csv), parse_bench_output(p_ss_vm.stdout, expected_csv), parse_bench_output(p_bc.stdout, expected_csv), parse_bench_output(p_aot.stdout, expected_csv)",
                1,
            ).replace(
                "-> tuple[dict[str, float], dict[str, float], dict[str, float]]:",
                "-> tuple[dict[str, float], dict[str, float], dict[str, float], dict[str, float]]:",
                1,
            ).replace(
                '        ss_res, ssbc_res, aot_res = bench_spadescript(spade_bin, data, expected_csv, tdir)\n'
                '        results.append(("SpadeScript (Native)", aot_res))\n'
                '        results.append(("SpadeScript (.ssbc)", ssbc_res))\n'
                '        results.append(("SpadeScript (.ss)", ss_res))',
                '        ss_res, ss_vm_res, ssbc_res, aot_res = bench_spadescript(spade_bin, data, expected_csv, tdir)\n'
                '        results.append(("SpadeScript (Native)", aot_res))\n'
                '        results.append(("SpadeScript (.ss auto)", ss_res))\n'
                '        results.append(("SpadeScript (.ssbc)", ssbc_res))\n'
                '        results.append(("SpadeScript (.ss --vm)", ss_vm_res))',
                1,
            )
            compile(btxt, str(bp), "exec")
            bp.write_text(btxt, encoding="utf-8")


def main() -> int:
    backup()
    try:
        patch_lexer()
        patch_ast()
        patch_parser()
        patch_bytecode_and_stdlib()
        patch_compiler()
        patch_vm()
        patch_main()
        patch_tests_and_stress()
        print("[UpgradeFullSpec] Applied all new features + auto-native `.ss` runner. Running RunAllSSV_1.py...")
        res = subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"RunAllSSV_1.py exited with {res.returncode}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] UpgradeFullSpec failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        return 1


if __name__ == "__main__":
    sys.exit(main())
