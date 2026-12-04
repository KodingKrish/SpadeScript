#!/usr/bin/env python3
from pathlib import Path

ROOT = Path(__file__).resolve().parent

FILES = {
    "src/parser.rs": r"""
use crate::ast::*;
use crate::lexer::Lexer;
use crate::span::{SpadeError, Span};
use crate::token::{Token, TokenKind};

pub struct Parser { tokens: Vec<Token>, pos: usize }

impl Parser {
    pub fn new(tokens: Vec<Token>) -> Self { Self { tokens, pos: 0 } }

    pub fn parse_program(&mut self) -> Result<Program, SpadeError> {
        let mut statements = Vec::new();
        while !self.is_eof() {
            self.skip_semis();
            if self.is_eof() { break; }
            statements.push(self.parse_stmt()?);
            self.skip_semis();
        }
        Ok(Program { statements })
    }

    fn peek(&self) -> &Token { self.tokens.get(self.pos).unwrap_or_else(|| self.tokens.last().unwrap()) }
    fn peek_at(&self, offset: usize) -> Option<&Token> { self.tokens.get(self.pos + offset) }
    fn advance(&mut self) -> Token {
        let tok = self.peek().clone();
        if self.pos + 1 < self.tokens.len() { self.pos += 1; }
        tok
    }
    fn is_eof(&self) -> bool { self.peek().kind == TokenKind::Eof }
    fn skip_semis(&mut self) { while self.peek().kind == TokenKind::Semi { self.advance(); } }

    fn expect(&mut self, expected: TokenKind) -> Result<Token, SpadeError> {
        let tok = self.peek().clone();
        if tok.kind == expected { self.advance(); Ok(tok) }
        else { Err(SpadeError::parse(format!("Expected {expected:?}, found {}", tok.kind), tok.span)) }
    }

    fn peek_is_key_ident(&self) -> bool {
        matches!(self.peek().kind, TokenKind::Ident(_) | TokenKind::Set | TokenKind::Get | TokenKind::Loop | TokenKind::Lock | TokenKind::Event | TokenKind::Var | TokenKind::Case)
    }

    fn expect_key_ident(&mut self) -> Result<(String, Span), SpadeError> {
        let tok = self.peek().clone();
        let n = match tok.kind {
            TokenKind::Ident(s) => s, TokenKind::Set => "set".into(), TokenKind::Get => "get".into(),
            TokenKind::Loop => "loop".into(), TokenKind::Lock => "lock".into(), TokenKind::Event => "event".into(),
            TokenKind::Var => "var".into(), TokenKind::Case => "case".into(),
            _ => return Err(SpadeError::parse(format!("Expected identifier, found {}", tok.kind), tok.span)),
        };
        self.advance(); Ok((n, tok.span))
    }

    fn expect_ident(&mut self) -> Result<(String, Span), SpadeError> {
        let tok = self.peek().clone();
        match tok.kind {
            TokenKind::Ident(s) => { self.advance(); Ok((s, tok.span)) }
            _ => Err(SpadeError::parse(format!("Expected identifier, found {}", tok.kind), tok.span)),
        }
    }

    fn parse_block(&mut self) -> Result<Vec<Stmt>, SpadeError> {
        self.expect(TokenKind::LBrace)?;
        let mut stmts = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
            self.skip_semis();
            if self.peek().kind == TokenKind::RBrace { break; }
            stmts.push(self.parse_stmt()?);
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        Ok(stmts)
    }

    fn parse_optional_label(&mut self) -> Result<Option<String>, SpadeError> {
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
    }

    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {
        let span = self.peek().span;
        let visibility = match self.peek().kind {
            TokenKind::Private => { self.advance(); Visibility::Private }
            TokenKind::Public => { self.advance(); Visibility::Public }
            TokenKind::Global => { self.advance(); Visibility::Global }
            _ => Visibility::Default,
        };
        if visibility != Visibility::Default {
            return match self.peek().kind {
                TokenKind::Lock => { self.advance(); self.expect(TokenKind::Var)?; self.parse_var_decl(visibility, true, span) }
                TokenKind::Var => { self.advance(); self.parse_var_decl(visibility, false, span) }
                TokenKind::Define => { self.advance(); Ok(Stmt::DefineFn(self.parse_define_fn(visibility, span)?)) }
                TokenKind::Class => { self.advance(); self.parse_class_decl(visibility, span) }
                TokenKind::Event => self.parse_event_decl_or_run(visibility, span),
                TokenKind::Ident(ref s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                    self.parse_label_assign(visibility, span)
                }
                TokenKind::Ident(ref s) if s == "NodeFig" => self.parse_nodefig_decl(visibility, span),
                _ => Err(SpadeError::parse("Visibility modifier must precede var, lock var, define, class, event, label, or NodeFig", self.peek().span)),
            };
        }

        match &self.peek().kind {
            TokenKind::Lock => {
                self.advance();
                if self.peek().kind == TokenKind::Var { self.advance(); self.parse_var_decl(Visibility::Default, true, span) }
                else { let (name, _) = self.expect_ident()?; Ok(Stmt::LockVar { name, span }) }
            }
            TokenKind::Var => { self.advance(); self.parse_var_decl(Visibility::Default, false, span) }
            TokenKind::If => self.parse_if(span),
            TokenKind::While => self.parse_while(span),
            TokenKind::Loop => self.parse_loop(span),
            TokenKind::Break => {
                self.advance();
                if self.peek().kind == TokenKind::LBracket { self.advance(); self.expect(TokenKind::RBracket)?; }
                Ok(Stmt::Break { span })
            }
            TokenKind::Set => self.parse_set_decl(span),
            TokenKind::Define => { self.advance(); Ok(Stmt::DefineFn(self.parse_define_fn(Visibility::Default, span)?)) }
            TokenKind::Return => self.parse_return(span),
            TokenKind::Program => self.parse_program_init(span),
            TokenKind::Get => self.parse_get_import(span),
            TokenKind::Class => { self.advance(); self.parse_class_decl(Visibility::Default, span) }
            TokenKind::Attempt => self.parse_attempt_handle(span),
            TokenKind::Event => self.parse_event_decl_or_run(Visibility::Default, span),
            TokenKind::RunEvent => self.parse_run_event(span),
            TokenKind::Ident(s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.parse_label_assign(Visibility::Default, span)
            }
            TokenKind::Ident(s) if s == "NodeFig" => self.parse_nodefig_decl(Visibility::Default, span),
            TokenKind::Ident(s) if s == "bracket" && self.peek_at(1).is_some_and(|t| matches!(&t.kind, TokenKind::Ident(m) if m == "make")) => {
                self.parse_bracket_make(span)
            }
            TokenKind::Ident(s) if s == "declare" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.parse_declare_rename(span)
            }
            TokenKind::Ident(s) if s == "api" && self.peek_at(1).is_some_and(|t| t.kind != TokenKind::Dot) => {
                self.parse_api_import(span)
            }
            TokenKind::Ident(name)
                if name == "line"
                    && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket)
                    && self.peek_at(2).is_some_and(|t| matches!(&t.kind, TokenKind::Ident(s) if s == "line")) =>
            {
                self.parse_goto_line(span)
            }
            _ => {
                let lhs = self.parse_expr_opts(false, true)?;
                if self.peek().kind == TokenKind::Eq {
                    self.advance();
                    let value = if self.peek().kind == TokenKind::LBracket { self.parse_bracket_initializer(None)? } else { self.parse_expr()? };
                    let target = match lhs {
                        Expr::Ident(name, _) => AssignTarget::Var(name),
                        Expr::Member { object, field, .. } => AssignTarget::Field { object: *object, field },
                        Expr::BracketCall { callee, mut args, .. } if args.len() == 1 => match args.remove(0) {
                            CallArg::Positional(index) => AssignTarget::Index { object: *callee, index },
                            CallArg::Named { .. } => return Err(SpadeError::parse("Invalid named index on assignment target", span)),
                        },
                        _ => return Err(SpadeError::parse("Invalid assignment target", span)),
                    };
                    Ok(Stmt::Assign { target, value, span })
                } else if self.peek().kind == TokenKind::LBrace {
                    if let Expr::BracketCall { callee, args, span: cspan } = lhs {
                        let block = self.parse_block()?;
                        Ok(Stmt::BracketBlockCall { callee: *callee, args, block, span: cspan })
                    } else {
                        Err(SpadeError::parse("Unexpected '{' after expression", self.peek().span))
                    }
                } else {
                    Ok(Stmt::ExprStmt { expr: lhs, span })
                }
            }
        }
    }

    fn parse_var_decl(&mut self, visibility: Visibility, locked: bool, span: Span) -> Result<Stmt, SpadeError> {
        let (name, _) = self.expect_ident()?;
        let mut forced_type = None;
        if self.peek().kind == TokenKind::LBracket {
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
        Ok(Stmt::VarDecl { visibility: scope_vis.unwrap_or(visibility), locked, name, forced_type, init, label, span })
    }

    fn expect_ident_or_null(&mut self) -> Result<(String, Span), SpadeError> {
        let tok = self.peek().clone();
        match tok.kind {
            TokenKind::Ident(s) => { self.advance(); Ok((s, tok.span)) }
            TokenKind::Null => { self.advance(); Ok(("null".to_string(), tok.span)) }
            _ => Err(SpadeError::parse(format!("Expected type name, found {}", tok.kind), tok.span)),
        }
    }

    fn parse_bracket_initializer(&mut self, forced_type: Option<ValueType>) -> Result<Expr, SpadeError> {
        let open_span = self.expect(TokenKind::LBracket)?.span;
        let mut items = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
            if items.is_empty() && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::RBracket) {
                let maybe_ty = match &self.peek().kind {
                    TokenKind::Ident(s) => ValueType::from_name(s),
                    TokenKind::Null => Some(ValueType::Null),
                    _ => None,
                };
                if let Some(ty) = maybe_ty {
                    let s = self.advance().span;
                    self.expect(TokenKind::RBracket)?;
                    return Ok(Expr::TypeDefault(ty, s));
                }
            }
            items.push(self.parse_expr()?);
            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else { self.skip_semis(); break; }
        }
        self.skip_semis();
        self.expect(TokenKind::RBracket)?;
        match forced_type {
            Some(ValueType::List) => if items.len() == 1 && matches!(items[0], Expr::ListLit(_, _)) { Ok(items.remove(0)) } else { Ok(Expr::ListLit(items, open_span)) },
            _ => if items.len() == 1 { Ok(items.remove(0)) } else { Ok(Expr::ListLit(items, open_span)) },
        }
    }

    fn parse_if(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::If)?; self.expect(TokenKind::LBracket)?;
        let cond = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        if self.peek().kind == TokenKind::Then { self.advance(); }
        let label = self.parse_optional_label()?;
        let body = self.parse_block()?;
        let mut branches = vec![(Some(cond), body)];
        let mut else_branch = None;
        while self.peek().kind == TokenKind::Else {
            self.advance();
            if self.peek().kind == TokenKind::If {
                self.advance();
                let bcond = if self.peek().kind == TokenKind::LBracket {
                    self.advance(); let c = self.parse_expr()?; self.expect(TokenKind::RBracket)?; Some(c)
                } else { None };
                if self.peek().kind == TokenKind::Then { self.advance(); }
                branches.push((bcond, self.parse_block()?));
            } else {
                else_branch = Some(self.parse_block()?);
                break;
            }
        }
        Ok(Stmt::If { branches, else_branch, label, span })
    }

    fn parse_while(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::While)?; self.expect(TokenKind::LBracket)?;
        let cond = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        if self.peek().kind == TokenKind::Then { self.advance(); }
        let label = self.parse_optional_label()?;
        Ok(Stmt::While { cond, body: self.parse_block()?, label, span })
    }

    fn parse_loop(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Loop)?; self.expect(TokenKind::LBracket)?;
        let count = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        let label = self.parse_optional_label()?;
        Ok(Stmt::Loop { count, body: self.parse_block()?, label, span })
    }

    fn parse_set_decl(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Set)?; self.expect(TokenKind::LBracket)?;
        let tok = self.advance();
        let name = match tok.kind {
            TokenKind::Str(s) | TokenKind::Ident(s) => s,
            other => return Err(SpadeError::parse(format!("Expected set name, found {other}"), tok.span)),
        };
        self.expect(TokenKind::RBracket)?; self.expect(TokenKind::LBrace)?;
        let mut cases = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
            self.skip_semis();
            if self.peek().kind == TokenKind::RBrace { break; }
            self.expect(TokenKind::Case)?; self.expect(TokenKind::LBracket)?;
            let val = self.parse_expr()?;
            self.expect(TokenKind::RBracket)?;
            cases.push((val, self.parse_block()?));
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        Ok(Stmt::SetDecl { name, cases, span })
    }

    fn parse_define_fn(&mut self, visibility: Visibility, span: Span) -> Result<FnDecl, SpadeError> {
        let (name, _) = self.expect_ident()?;
        let mut params = Vec::new();
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let mut named_section = false;
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                if self.peek().kind == TokenKind::Pipe { self.advance(); named_section = true; continue; }
                let (first, _) = self.expect_ident()?;
                if named_section || self.peek().kind == TokenKind::Colon {
                    if self.peek().kind == TokenKind::Colon {
                        self.advance();
                        if self.peek().kind == TokenKind::LBracket {
                            self.advance(); self.expect(TokenKind::RBracket)?;
                            params.push(ParamSpec::NamedAlias { external_key: first.clone(), local_name: first });
                        } else {
                            let (local_name, _) = self.expect_ident()?;
                            params.push(ParamSpec::NamedAlias { external_key: first, local_name });
                        }
                    } else {
                        params.push(ParamSpec::NamedAlias { external_key: first.clone(), local_name: first });
                    }
                } else {
                    params.push(ParamSpec::Positional(first));
                }
                if self.peek().kind == TokenKind::Comma { self.advance(); }
                else if self.peek().kind != TokenKind::Pipe { break; }
            }
            self.expect(TokenKind::RBracket)?;
        }
        let label = self.parse_optional_label()?;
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
        Ok(FnDecl { visibility, name, params, body, subfunctions, label, span })
    }

    fn parse_return(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Return)?;
        let value = if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let v = if self.peek().kind == TokenKind::RBracket { None } else { Some(self.parse_expr()?) };
            self.expect(TokenKind::RBracket)?;
            v
        } else { None };
        let ret_type = if self.peek().kind == TokenKind::Pipe {
            self.advance(); self.expect(TokenKind::LBracket)?;
            let (ty_name, ty_span) = self.expect_ident_or_null()?;
            let ty = ValueType::from_name(&ty_name).ok_or_else(|| SpadeError::parse(format!("Unknown return type '{ty_name}'"), ty_span))?;
            self.expect(TokenKind::RBracket)?;
            Some(ty)
        } else { None };
        Ok(Stmt::Return { value, ret_type, span })
    }

    fn parse_program_init(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Program)?;
        let (name, _) = self.expect_ident()?;
        if self.peek().kind == TokenKind::LBracket { self.advance(); self.expect(TokenKind::RBracket)?; }
        let label = self.parse_optional_label()?;
        Ok(Stmt::ProgramInit { name, body: self.parse_block()?, label, span })
    }

    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Get)?;
        let module = match self.peek().kind.clone() {
            TokenKind::Str(s) => { self.advance(); s }
            TokenKind::Ident(first) => {
                self.advance();
                let mut m = first;
                while self.peek().kind == TokenKind::Dot {
                    self.advance();
                    let (part, _) = self.expect_key_ident()?;
                    m.push('.');
                    m.push_str(&part);
                }
                m
            }
            other => return Err(SpadeError::parse(format!("Expected module path after 'get', found {other}"), self.peek().span)),
        };
        let alias = if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "as") {
            self.advance();
            let tok = self.advance();
            match tok.kind {
                TokenKind::Ident(s) | TokenKind::Str(s) => Some(s),
                other => return Err(SpadeError::parse(format!("Expected alias after 'as', found {other}"), tok.span)),
            }
        } else { None };
        Ok(Stmt::GetImport { module, alias, span })
    }

    fn parse_api_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // api
        let mut target = String::new();
        if let TokenKind::Str(s) = self.peek().kind.clone() {
            self.advance();
            target = s;
        } else {
            while !self.is_eof() {
                if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "as")
                    || matches!(self.peek().kind, TokenKind::Semi | TokenKind::Eof)
                {
                    break;
                }
                let tok = self.advance();
                match tok.kind {
                    TokenKind::Ident(s) => target.push_str(&s),
                    TokenKind::Int(i) => target.push_str(&i.to_string()),
                    TokenKind::Float(f) => target.push_str(&f.to_string()),
                    TokenKind::Dot => target.push('.'),
                    TokenKind::Colon => target.push(':'),
                    TokenKind::Slash => target.push('/'),
                    other => return Err(SpadeError::parse(format!("Unexpected token in 'api' target: {other}"), tok.span)),
                }
            }
        }
        let alias = if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "as") {
            self.advance();
            let tok = self.advance();
            match tok.kind {
                TokenKind::Str(s) | TokenKind::Ident(s) => Some(s),
                other => return Err(SpadeError::parse(format!("Expected alias after 'as', found {other}"), tok.span)),
            }
        } else { None };
        Ok(Stmt::ApiImport { target, alias, span })
    }

    fn parse_bracket_make(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // bracket
        let (mk, mk_span) = self.expect_ident()?;
        if mk != "make" { return Err(SpadeError::parse("Expected 'bracket make <name>[]'", mk_span)); }
        let (name, _) = self.expect_ident()?;
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket { self.advance(); }
            self.expect(TokenKind::RBracket)?;
        }
        self.expect(TokenKind::LBrace)?;
        self.skip_semis();
        let (inner_name, _) = self.expect_ident()?;
        let mut params = Vec::new();
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                let (p, _) = self.expect_ident()?;
                params.push(p);
                if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
            }
            self.expect(TokenKind::RBracket)?;
        }
        let body = self.parse_block()?;
        self.skip_semis();
        self.expect(TokenKind::RBrace)?;
        let final_name = if inner_name.is_empty() { name } else { inner_name };
        Ok(Stmt::BracketDef { name: final_name, params, body, span })
    }

    fn parse_declare_rename(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // declare
        self.expect(TokenKind::LBracket)?;
        let (old_name, _) = self.expect_ident()?;
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            self.expect(TokenKind::RBracket)?;
        }
        self.expect(TokenKind::Pipe)?;
        let (nk, nk_span) = self.expect_ident()?;
        if nk != "name" { return Err(SpadeError::parse("Expected '| name: \"...\"' in declare[...]", nk_span)); }
        self.expect(TokenKind::Colon)?;
        let tok = self.advance();
        let new_name = match tok.kind {
            TokenKind::Str(s) | TokenKind::Ident(s) => s,
            other => return Err(SpadeError::parse(format!("Expected new name in declare[...], found {other}"), tok.span)),
        };
        self.skip_semis();
        self.expect(TokenKind::RBracket)?;
        Ok(Stmt::DeclareRename { old_name, new_name, span })
    }

    fn parse_class_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        let (name, _) = self.expect_ident()?;
        let mut params = Vec::new();
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                let (p, _) = self.expect_ident()?;
                params.push(p);
                if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
            }
            self.expect(TokenKind::RBracket)?;
        }
        self.expect(TokenKind::LBrace)?;
        let mut methods = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
            self.skip_semis();
            if self.peek().kind == TokenKind::RBrace { break; }
            let m_span = self.peek().span;
            let m_vis = match self.peek().kind {
                TokenKind::Private => { self.advance(); Visibility::Private }
                TokenKind::Public => { self.advance(); Visibility::Public }
                TokenKind::Global => { self.advance(); Visibility::Global }
                _ => Visibility::Default,
            };
            self.expect(TokenKind::Define)?;
            methods.push(self.parse_define_fn(m_vis, m_span)?);
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        Ok(Stmt::ClassDecl { visibility, name, params, methods, span })
    }

    fn parse_attempt_handle(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Attempt)?;
        let try_body = self.parse_block()?;
        self.expect(TokenKind::Handle)?; self.expect(TokenKind::LBracket)?;
        let (err_var, _) = self.expect_ident()?;
        self.expect(TokenKind::RBracket)?;
        Ok(Stmt::AttemptHandle { try_body, err_var, handle_body: self.parse_block()?, span })
    }

    fn parse_event_decl_or_run(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Event)?;
        let name = if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let tok = self.advance();
            let n = match tok.kind { TokenKind::Str(s) | TokenKind::Ident(s) => s, o => return Err(SpadeError::parse(format!("Expected event name, found {o}"), tok.span)) };
            self.expect(TokenKind::RBracket)?;
            n
        } else { self.expect_ident()?.0 };
        if self.peek().kind == TokenKind::LBrace { Ok(Stmt::EventDecl { visibility, name, body: self.parse_block()?, span }) }
        else if visibility == Visibility::Default { Ok(Stmt::RunEvent { name, span }) }
        else { Ok(Stmt::EventDecl { visibility, name, body: Vec::new(), span }) }
    }

    fn parse_label_assign(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.advance();
        self.expect(TokenKind::LBracket)?;
        let tok = self.advance();
        let label = match tok.kind { TokenKind::Str(s) | TokenKind::Ident(s) => s, o => return Err(SpadeError::parse(format!("Expected label name, found {o}"), tok.span)) };
        self.expect(TokenKind::RBracket)?;
        self.expect(TokenKind::Eq)?;
        if self.peek().kind == TokenKind::Var {
            self.advance();
            let (tname, _) = self.expect_ident()?;
            if self.peek().kind == TokenKind::LBracket { self.advance(); self.expect(TokenKind::RBracket)?; }
            Ok(Stmt::LabelAssign { visibility, label, target_var: Some(tname), init: None, span })
        } else {
            let init = if self.peek().kind == TokenKind::LBracket { self.parse_bracket_initializer(None)? } else { self.parse_expr()? };
            Ok(Stmt::LabelAssign { visibility, label, target_var: None, init: Some(init), span })
        }
    }

    fn parse_nodefig_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.advance();
        if self.peek().kind == TokenKind::Define {
            self.advance();
            let (name, _) = self.expect_ident()?;
            self.expect(TokenKind::LBrace)?;
            let mut inner_fn = None;
            let mut depth = 1usize;
            while !self.is_eof() && depth > 0 {
                if self.peek().kind == TokenKind::Define && inner_fn.is_none() {
                    let fspan = self.peek().span; self.advance();
                    inner_fn = Some(Box::new(self.parse_define_fn(visibility, fspan)?));
                    continue;
                }
                let t = self.advance();
                match t.kind { TokenKind::LBrace => depth += 1, TokenKind::RBrace => depth -= 1, _ => {} }
            }
            return Ok(Stmt::NodeFigDecl(NodeFigDef { visibility, name, inputs: Vec::new(), outputs: Vec::new(), items: Vec::new(), custom_fn: inner_fn, span }));
        }
        let (name, _) = self.expect_ident()?;
        let (mut inputs, mut outputs) = (Vec::new(), Vec::new());
        while matches!(&self.peek().kind, TokenKind::Ident(s) if s == "input" || s == "output") {
            let kw = self.expect_ident()?.0;
            self.expect(TokenKind::LBracket)?;
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                let (p, _) = self.expect_ident()?;
                if kw == "input" { inputs.push(p); } else { outputs.push(p); }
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
                let (mut mode, mut in1, mut in2) = (Expr::Str("addition".into(), span), Expr::Int(0, span), Expr::Int(0, span));
                let (mut out_var, mut nlabel) = (None, None);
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
                        } else { out_var = Some(self.expect_ident()?.0); }
                    }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::Math { mode, in1, in2, out_var, label: nlabel });
            } else if self.peek().kind == TokenKind::Var {
                self.advance();
                let (mut vname, mut vty, mut nlabel) = (String::new(), None, None);
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma { self.advance(); continue; }
                    if self.peek().kind == TokenKind::LParen { nlabel = self.parse_optional_label()?; continue; }
                    let (k, _) = self.expect_ident()?;
                    if matches!(self.peek().kind, TokenKind::Colon | TokenKind::Semi) {
                        self.advance();
                        if k == "name" { if let TokenKind::Str(s) | TokenKind::Ident(s) = self.advance().kind { vname = s; } }
                        else if k == "type" { let (ts, _) = self.expect_ident_or_null()?; vty = ValueType::from_name(&ts); }
                    }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::VarNode { name: vname, ty: vty, label: nlabel });
            } else {
                let mut port = outputs.first().cloned().unwrap_or_else(|| "out".into());
                let mut val = Expr::Null(span);
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "output") && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon) {
                        self.advance(); self.advance();
                        port = self.expect_ident()?.0;
                        self.expect(TokenKind::Eq)?;
                        val = if self.peek().kind == TokenKind::LBracket { self.parse_bracket_initializer(None)? } else { self.parse_expr()? };
                    } else if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma { self.advance(); }
                    else { let _ = self.parse_expr()?; }
                }
                self.expect(TokenKind::RBracket)?;
                items.push(NodeFigItem::OutputBind { port, value: val });
            }
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        Ok(Stmt::NodeFigDecl(NodeFigDef { visibility, name, inputs, outputs, items, custom_fn: None, span }))
    }

    fn parse_run_event(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::RunEvent)?; self.expect(TokenKind::LBracket)?;
        let tok = self.advance();
        let name = match tok.kind {
            TokenKind::Ident(s) | TokenKind::Str(s) => s,
            other => return Err(SpadeError::parse(format!("Expected event name, found {other}"), tok.span)),
        };
        self.expect(TokenKind::RBracket)?;
        Ok(Stmt::RunEvent { name, span })
    }

    fn parse_goto_line(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); self.expect(TokenKind::LBracket)?;
        let (k1, k1_span) = self.expect_ident()?;
        if k1 != "line" { return Err(SpadeError::parse("Expected 'line[...]'", k1_span)); }
        self.expect(TokenKind::LBracket)?;
        let target_line = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        let mut target_col = Expr::Int(1, span);
        if self.peek().kind == TokenKind::Comma {
            self.advance();
            let (k2, k2_span) = self.expect_ident()?;
            if k2 != "col" { return Err(SpadeError::parse("Expected 'col[...]'", k2_span)); }
            self.expect(TokenKind::LBracket)?;
            target_col = self.parse_expr()?;
            self.expect(TokenKind::RBracket)?;
        }
        let mut stop_at = None;
        if self.peek().kind == TokenKind::Pipe {
            self.advance();
            let (k3, k3_span) = self.expect_ident()?;
            if k3 != "stopAt" { return Err(SpadeError::parse("Expected 'stopAt[loop: N]'", k3_span)); }
            self.expect(TokenKind::LBracket)?;
            match &self.peek().kind {
                TokenKind::Loop => { self.advance(); }
                TokenKind::Ident(s) if s == "loop" => { self.advance(); }
                _ => return Err(SpadeError::parse("Expected 'loop: N'", self.peek().span)),
            }
            self.expect(TokenKind::Colon)?;
            stop_at = Some(self.parse_expr()?);
            self.expect(TokenKind::RBracket)?;
        }
        self.expect(TokenKind::RBracket)?;
        Ok(Stmt::GotoLine { target_line, target_col, stop_at, span })
    }

    fn parse_expr(&mut self) -> Result<Expr, SpadeError> { self.parse_expr_opts(true, true) }
    fn parse_expr_no_gt(&mut self) -> Result<Expr, SpadeError> { self.parse_expr_opts(true, false) }
    fn parse_expr_opts(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> { self.parse_or(allow_single_eq, allow_gt) }

    fn parse_or(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut left = self.parse_and(allow_single_eq, allow_gt)?;
        while self.peek().kind == TokenKind::Or {
            let span = self.advance().span;
            let right = self.parse_and(allow_single_eq, allow_gt)?;
            left = Expr::Binary { left: Box::new(left), op: BinaryOp::Or, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_and(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut left = self.parse_equality(allow_single_eq, allow_gt)?;
        while self.peek().kind == TokenKind::And {
            let span = self.advance().span;
            let right = self.parse_equality(allow_single_eq, allow_gt)?;
            left = Expr::Binary { left: Box::new(left), op: BinaryOp::And, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_equality(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut left = self.parse_comparison(allow_gt)?;
        loop {
            let op = match self.peek().kind {
                TokenKind::EqEq => BinaryOp::Eq,
                TokenKind::Eq if allow_single_eq => BinaryOp::Eq,
                TokenKind::NotEq => BinaryOp::Neq,
                _ => break,
            };
            let span = self.advance().span;
            let right = self.parse_comparison(allow_gt)?;
            left = Expr::Binary { left: Box::new(left), op, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_comparison(&mut self, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut left = self.parse_term()?;
        loop {
            let op = match self.peek().kind {
                TokenKind::LAngle => BinaryOp::Lt,
                TokenKind::RAngle if allow_gt => BinaryOp::Gt,
                TokenKind::LessEq => BinaryOp::Lte,
                TokenKind::GreaterEq => BinaryOp::Gte,
                _ => break,
            };
            let span = self.advance().span;
            let right = self.parse_term()?;
            left = Expr::Binary { left: Box::new(left), op, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_term(&mut self) -> Result<Expr, SpadeError> {
        let mut left = self.parse_factor()?;
        loop {
            let op = match self.peek().kind {
                TokenKind::Plus => BinaryOp::Add, TokenKind::Minus => BinaryOp::Sub, _ => break,
            };
            let span = self.advance().span;
            let right = self.parse_factor()?;
            left = Expr::Binary { left: Box::new(left), op, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_factor(&mut self) -> Result<Expr, SpadeError> {
        let mut left = self.parse_unary()?;
        loop {
            let op = match self.peek().kind {
                TokenKind::Star => BinaryOp::Mul, TokenKind::Slash => BinaryOp::Div, TokenKind::Percent => BinaryOp::Mod, _ => break,
            };
            let span = self.advance().span;
            let right = self.parse_unary()?;
            left = Expr::Binary { left: Box::new(left), op, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_unary(&mut self) -> Result<Expr, SpadeError> {
        match self.peek().kind {
            TokenKind::Minus => { let span = self.advance().span; Ok(Expr::Unary { op: UnaryOp::Neg, expr: Box::new(self.parse_unary()?), span }) }
            TokenKind::Bang | TokenKind::Not => { let span = self.advance().span; Ok(Expr::Unary { op: UnaryOp::Not, expr: Box::new(self.parse_unary()?), span }) }
            _ => self.parse_postfix(),
        }
    }

    fn parse_postfix(&mut self) -> Result<Expr, SpadeError> {
        let mut expr = self.parse_primary()?;
        loop {
            match self.peek().kind {
                TokenKind::Dot => {
                    let span = self.advance().span;
                    let (field, _) = self.expect_key_ident()?;
                    expr = Expr::Member { object: Box::new(expr), field, span };
                }
                TokenKind::LBracket => {
                    let span = self.advance().span;
                    let args = self.parse_call_args()?;
                    self.expect(TokenKind::RBracket)?;
                    expr = Expr::BracketCall { callee: Box::new(expr), args, span };
                }
                _ => break,
            }
        }
        Ok(expr)
    }

    fn parse_call_args(&mut self) -> Result<Vec<CallArg>, SpadeError> {
        let mut args = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
            if self.peek().kind == TokenKind::Pipe { self.advance(); continue; }
            let is_named = self.peek_is_key_ident() && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon);
            if is_named {
                let (key, _) = self.expect_key_ident()?;
                self.expect(TokenKind::Colon)?;
                args.push(CallArg::Named { key, value: self.parse_expr()? });
            } else {
                args.push(CallArg::Positional(self.parse_expr()?));
            }
            if self.peek().kind == TokenKind::Comma || self.peek().kind == TokenKind::Pipe { self.advance(); }
            else { self.skip_semis(); break; }
        }
        self.skip_semis();
        Ok(args)
    }

    fn parse_primary(&mut self) -> Result<Expr, SpadeError> {
        let tok = self.peek().clone();
        match tok.kind {
            TokenKind::Int(v) => { self.advance(); Ok(Expr::Int(v, tok.span)) }
            TokenKind::Float(v) => { self.advance(); Ok(Expr::Float(v, tok.span)) }
            TokenKind::Str(s) => { self.advance(); Ok(Expr::Str(s, tok.span)) }
            TokenKind::RawStr(s) => { self.advance(); Ok(Expr::RawStr(s, tok.span)) }
            TokenKind::FStr(s) => { self.advance(); Ok(Expr::FString(self.parse_fstring_parts(&s, tok.span)?, tok.span)) }
            TokenKind::Bool(b) => { self.advance(); Ok(Expr::Bool(b, tok.span)) }
            TokenKind::Null => { self.advance(); Ok(Expr::Null(tok.span)) }
            TokenKind::Cast => self.parse_cast(tok.span),
            TokenKind::Ident(ref name) if name == "file" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => self.parse_file_op(tok.span),
            TokenKind::Ident(ref name) if (name == "timer" || name == "start_timer") && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LAngle) => self.parse_timer_cmd(tok.span),
            TokenKind::Ident(ref s) if s == "label" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Dot) => {
                self.advance(); Ok(Expr::LabelRoot(tok.span))
            }
            TokenKind::Ident(ref s) if s == "api" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Dot) => {
                self.advance(); Ok(Expr::ApiRoot(tok.span))
            }
            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }
            TokenKind::LParen => { self.advance(); let e = self.parse_expr()?; self.expect(TokenKind::RParen)?; Ok(e) }
            TokenKind::LBracket => {
                self.advance();
                let mut items = Vec::new();
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    items.push(self.parse_expr()?);
                    if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
                }
                self.expect(TokenKind::RBracket)?;
                Ok(Expr::ListLit(items, tok.span))
            }
            TokenKind::LBrace => {
                self.advance();
                let mut entries = Vec::new();
                while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
                    let key = self.parse_expr()?;
                    self.expect(TokenKind::Colon)?;
                    entries.push((key, self.parse_expr()?));
                    if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
                }
                self.expect(TokenKind::RBrace)?;
                Ok(Expr::DicLit(entries, tok.span))
            }
            TokenKind::LAngle => self.parse_angle_expr(tok.span),
            other => Err(SpadeError::parse(format!("Unexpected token in expression: {other}"), tok.span)),
        }
    }

    fn parse_cast(&mut self, span: Span) -> Result<Expr, SpadeError> {
        self.expect(TokenKind::Cast)?; self.expect(TokenKind::LBracket)?;
        let expr = self.parse_expr()?;
        self.expect(TokenKind::Comma)?;
        let (ty_name, ty_span) = self.expect_ident_or_null()?;
        let target = ValueType::from_name(&ty_name).ok_or_else(|| SpadeError::parse(format!("Unknown cast type '{ty_name}'"), ty_span))?;
        self.expect(TokenKind::RBracket)?;
        Ok(Expr::Cast { expr: Box::new(expr), target, span })
    }

    fn parse_file_op(&mut self, span: Span) -> Result<Expr, SpadeError> {
        self.advance(); self.expect(TokenKind::LBracket)?;
        let mut args = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
            let (key, _) = self.expect_ident()?;
            match self.peek().kind {
                TokenKind::Colon | TokenKind::Semi => { self.advance(); }
                _ => return Err(SpadeError::parse("Expected ':' or ';' after key in file[...]", self.peek().span)),
            }
            args.push(FileArg { key, value: self.parse_expr()? });
            if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
        }
        self.expect(TokenKind::RBracket)?;
        Ok(Expr::FileOp { args, span })
    }

    fn parse_timer_cmd(&mut self, span: Span) -> Result<Expr, SpadeError> {
        let (name, _) = self.expect_ident()?;
        self.expect(TokenKind::LAngle)?;
        let id = self.parse_expr_no_gt()?;
        self.expect(TokenKind::RAngle)?; self.expect(TokenKind::LBracket)?;
        let action = if name == "start_timer" && self.peek().kind == TokenKind::RBracket { "start".to_string() }
                     else { self.expect_ident()?.0 };
        self.expect(TokenKind::RBracket)?;
        Ok(Expr::TimerCmd { id: Box::new(id), action, span })
    }

    fn parse_angle_expr(&mut self, span: Span) -> Result<Expr, SpadeError> {
        self.expect(TokenKind::LAngle)?;
        let (head, head_span) = self.expect_ident()?;
        match head.as_str() {
            "random" => {
                if self.peek().kind == TokenKind::LBracket {
                    self.expect(TokenKind::LBracket)?; let min = self.parse_expr()?;
                    self.expect(TokenKind::Comma)?; let max = self.parse_expr()?;
                    self.expect(TokenKind::RBracket)?; self.expect(TokenKind::RAngle)?;
                    Ok(Expr::Random { min: Box::new(min), max: Box::new(max), seed: None, span })
                } else {
                    let (fk, fk_span) = self.expect_ident()?;
                    if fk != "from" { return Err(SpadeError::parse("Expected 'random[...]' or 'random from A to B'", fk_span)); }
                    let min = self.parse_expr_no_gt()?;
                    let (tk, tk_span) = self.expect_ident()?;
                    if tk != "to" { return Err(SpadeError::parse("Expected 'to' in '<random from A to B>'", tk_span)); }
                    let max = self.parse_expr_no_gt()?;
                    let seed = if self.peek().kind == TokenKind::Pipe {
                        self.advance();
                        let (sk, sk_span) = self.expect_ident()?;
                        if sk != "seed" { return Err(SpadeError::parse("Expected 'seed:' after '|'", sk_span)); }
                        self.expect(TokenKind::Colon)?;
                        Some(Box::new(self.parse_expr_no_gt()?))
                    } else { None };
                    self.expect(TokenKind::RAngle)?;
                    Ok(Expr::Random { min: Box::new(min), max: Box::new(max), seed, span })
                }
            }
            "timer" => {
                self.expect(TokenKind::Pipe)?; let id = self.parse_expr_no_gt()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::TimerRead { id: Box::new(id), span })
            }
            "key" => {
                self.expect(TokenKind::Pipe)?; let key = self.parse_expr_no_gt()?;
                self.expect(TokenKind::Comma)?; let (query, _) = self.expect_ident()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::KeyQuery { key: Box::new(key), query, span })
            }
            "Mouse" | "mouse" => {
                self.expect(TokenKind::Pipe)?; let (axis, _) = self.expect_ident()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::MouseQuery { axis, span })
            }
            "subfunction" => {
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::SubfunctionName(span))
            }
            "find" => {
                let needle = self.parse_postfix()?;
                let (ink, in_span) = self.expect_ident()?;
                if ink != "in" { return Err(SpadeError::parse("Expected 'in' in '<find X in Y>'", in_span)); }
                let haystack = self.parse_expr_no_gt()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::FindExpr { needle: Box::new(needle), haystack: Box::new(haystack), span })
            }
            "separate" => {
                let target = self.parse_postfix()?;
                let start = self.parse_expr_no_gt()?;
                let (tk, tk_span) = self.expect_ident()?;
                if tk != "to" { return Err(SpadeError::parse("Expected 'to' in '<separate target A to B>'", tk_span)); }
                let end = self.parse_expr_no_gt()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::SeparateExpr { target: Box::new(target), start: Box::new(start), end: Box::new(end), span })
            }
            "from" => {
                let start = self.parse_expr_no_gt()?;
                let (tk, tk_span) = self.expect_ident()?;
                if tk != "to" { return Err(SpadeError::parse("Expected 'to' in '<from A to B>'", tk_span)); }
                let end = self.parse_expr_no_gt()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::RangeExpr { start: Box::new(start), end: Box::new(end), span })
            }
            "type" => {
                let (ok, ok_span) = self.expect_ident()?;
                if ok != "of" { return Err(SpadeError::parse("Expected 'of' in '<type of X>'", ok_span)); }
                let target = self.parse_expr_no_gt()?;
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::TypeOf(Box::new(target), span))
            }
            _ if self.peek().kind == TokenKind::RAngle => {
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::Ident(head, head_span))
            }
            other => Err(SpadeError::parse(format!("Unknown angle-bracket construct '<{other} ...>'"), head_span)),
        }
    }

    fn parse_fstring_parts(&self, raw: &str, span: Span) -> Result<Vec<FStrPart>, SpadeError> {
        let mut parts = Vec::new();
        let mut text_buf = String::new();
        let bytes = raw.as_bytes();
        let mut i = 0usize;
        while i < bytes.len() {
            if bytes[i] == b'f' && i + 1 < bytes.len() && bytes[i + 1] == b'(' {
                if !text_buf.is_empty() { parts.push(FStrPart::Text(std::mem::take(&mut text_buf))); }
                i += 2;
                let expr_start = i;
                let (mut depth, mut in_str) = (1usize, false);
                while i < bytes.len() && depth > 0 {
                    let b = bytes[i];
                    if in_str {
                        if b == b'\\' { i += 2; continue; }
                        if b == b'"' { in_str = false; }
                    } else {
                        match b { b'"' => in_str = true, b'(' => depth += 1, b')' => { depth -= 1; if depth == 0 { break; } }, _ => {} }
                    }
                    i += 1;
                }
                if depth != 0 { return Err(SpadeError::parse("Unclosed f(...) interpolation", span)); }
                let tokens = Lexer::new(&raw[expr_start..i]).tokenize()?;
                let mut sub_parser = Parser::new(tokens);
                let expr = sub_parser.parse_expr()?;
                if !sub_parser.is_eof() {
                    return Err(SpadeError::parse("Unexpected trailing tokens in f(...) interpolation", span));
                }
                parts.push(FStrPart::Interp(expr));
                i += 1;
            } else {
                let ch = raw[i..].chars().next().unwrap();
                text_buf.push(ch);
                i += ch.len_utf8();
            }
        }
        if !text_buf.is_empty() || parts.is_empty() { parts.push(FStrPart::Text(text_buf)); }
        Ok(parts)
    }
}
""",
    "src/compiler.rs": r"""
use crate::ast::*;
use crate::bytecode::*;
use crate::span::{SpadeError, Span};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

struct LoopContext { break_jumps: Vec<usize>, scope_depth: usize }

pub struct Compiler {
    functions: Vec<FunctionProto>, classes: Vec<ClassProto>,
    sets: Vec<SetProto>, events: Vec<EventProto>,
    entry_func: Option<usize>, next_site_id: usize,
    loop_stack: Vec<LoopContext>, current_scope_depth: usize,
    in_fast_fn: bool, labeled_depth: usize,
    local_scopes: Vec<HashMap<String, usize>>, next_local_slot: usize,
}

impl Compiler {
    pub fn new() -> Self {
        Self {
            functions: Vec::new(), classes: Vec::new(), sets: Vec::new(), events: Vec::new(),
            entry_func: None, next_site_id: 0, loop_stack: Vec::new(), current_scope_depth: 0,
            in_fast_fn: false, labeled_depth: 0, local_scopes: Vec::new(), next_local_slot: 0,
        }
    }

    pub fn compile(mut self, program: &Program) -> Result<CompiledModule, SpadeError> {
        let mut top_level = Chunk::new();
        for stmt in &program.statements { self.compile_stmt(stmt, &mut top_level)?; }
        top_level.emit(OpCode::Halt, 0, 0);
        Ok(CompiledModule { top_level: Arc::new(top_level), entry_func: self.entry_func, functions: self.functions, classes: self.classes, sets: self.sets, events: self.events })
    }

    fn compile_cond_jump_false(&mut self, cond: &Expr, chunk: &mut Chunk, span: Span) -> Result<usize, SpadeError> {
        if let Expr::Binary { left, op, right, .. } = cond
            && let (Expr::Ident(an, _), Expr::Ident(bn, _)) = (left.as_ref(), right.as_ref())
            && let (Some(a_slot), Some(b_slot)) = (self.lookup_local(an), self.lookup_local(bn))
        {
            let cmp = match op {
                BinaryOp::Lt => Some(CmpKind::Lt), BinaryOp::Gt => Some(CmpKind::Gt),
                BinaryOp::Lte => Some(CmpKind::Lte), BinaryOp::Gte => Some(CmpKind::Gte),
                BinaryOp::Eq => Some(CmpKind::Eq), BinaryOp::Neq => Some(CmpKind::Neq),
                _ => None,
            };
            if let Some(cmp) = cmp {
                return Ok(chunk.emit(OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target: 0 }, span.line, span.col));
            }
        }
        self.compile_expr(cond, chunk)?;
        Ok(chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col))
    }

    fn lookup_local(&self, name: &str) -> Option<usize> {
        for map in self.local_scopes.iter().rev() { if let Some(&slot) = map.get(name) { return Some(slot); } }
        None
    }

    fn block_needs_scope(&self, stmts: &[Stmt], label: &Option<String>) -> bool {
        if label.is_some() || !self.in_fast_fn || self.labeled_depth > 0 { return true; }
        for s in stmts {
            if matches!(s,
                Stmt::VarDecl { visibility: Visibility::Private | Visibility::Public | Visibility::Global, .. }
                | Stmt::VarDecl { label: Some(_), .. }
                | Stmt::AttemptHandle { .. }
            ) { return true; }
        }
        false
    }

    fn compile_block_stmts(&mut self, stmts: &[Stmt], label: Option<String>, chunk: &mut Chunk, span: Span) -> Result<(), SpadeError> {
        let needs_scope = self.block_needs_scope(stmts, &label);
        let was_labeled = label.is_some();
        if was_labeled { self.labeled_depth += 1; }
        if needs_scope { chunk.emit(OpCode::PushBlockScope { label }, span.line, span.col); self.current_scope_depth += 1; }
        if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
        for s in stmts { self.compile_stmt(s, chunk)?; }
        if self.in_fast_fn { self.local_scopes.pop(); }
        if needs_scope { self.current_scope_depth -= 1; chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
        if was_labeled { self.labeled_depth -= 1; }
        Ok(())
    }

    fn emit_default_for_type(&self, ty: ValueType, chunk: &mut Chunk, span: Span) {
        match ty {
            ValueType::Str => { let c = chunk.add_const(Constant::Str(String::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Int => { let c = chunk.add_const(Constant::Int(0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Float => { let c = chunk.add_const(Constant::Float(0.0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Bool => { let c = chunk.add_const(Constant::Bool(false)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Null => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Raw => { let c = chunk.add_const(Constant::Raw(Vec::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::List => { chunk.emit(OpCode::MakeList(0), span.line, span.col); }
            ValueType::Dic => { chunk.emit(OpCode::MakeDic(0), span.line, span.col); }
        }
    }

    fn compile_stmt(&mut self, stmt: &Stmt, chunk: &mut Chunk) -> Result<(), SpadeError> {
        match stmt {
            Stmt::VarDecl { visibility, locked, name, forced_type, init, label, span } => {
                match init {
                    Some(expr) => self.compile_expr(expr, chunk)?,
                    None => match forced_type {
                        Some(t) => self.emit_default_for_type(*t, chunk, *span),
                        None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                    },
                }
                if self.in_fast_fn && self.labeled_depth == 0 && *visibility == Visibility::Default && label.is_none() {
                    let slot = if let Some(&existing) = self.local_scopes.last().and_then(|m| m.get(name)) {
                        existing
                    } else {
                        let s = self.next_local_slot; self.next_local_slot += 1;
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone(), s); }
                        s
                    };
                    chunk.emit(OpCode::DeclareLocal { slot, locked: *locked, forced_type: *forced_type }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: *locked, forced_type: *forced_type }, span.line, span.col);
                    if let Some(lbl) = label {
                        chunk.emit(OpCode::BindLabelAlias { label: lbl.clone(), target: name.clone() }, span.line, span.col);
                    }
                }
            }
            Stmt::LockVar { name, span } => {
                if let Some(slot) = self.lookup_local(name) { chunk.emit(OpCode::LockLocal(slot), span.line, span.col); }
                else { chunk.emit(OpCode::LockVar(name.clone()), span.line, span.col); }
            }
            Stmt::Assign { target, value, span } => match target {
                AssignTarget::Var(name) => {
                    if let Some(slot) = self.lookup_local(name) {
                        if let Expr::Binary { left, op: BinaryOp::Add, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(delta, _)) = (left.as_ref(), right.as_ref())
                            && ln == name
                        {
                            chunk.emit(OpCode::IncLocal(slot, *delta), span.line, span.col);
                            return Ok(());
                        }
                        if let Expr::Binary { left, op: BinaryOp::Sub, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(delta, _)) = (left.as_ref(), right.as_ref())
                            && ln == name && *delta != i64::MIN
                        {
                            chunk.emit(OpCode::IncLocal(slot, -*delta), span.line, span.col);
                            return Ok(());
                        }
                        self.compile_expr(value, chunk)?;
                        chunk.emit(OpCode::StoreLocal(slot), span.line, span.col);
                    } else {
                        self.compile_expr(value, chunk)?;
                        chunk.emit(OpCode::StoreVar(name.clone()), span.line, span.col);
                    }
                }
                AssignTarget::Field { object, field } => { self.compile_expr(object, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetField(field.clone()), span.line, span.col); }
                AssignTarget::Index { object, index } => {
                    if let Expr::Ident(aname, _) = object {
                        if let Some(aslot) = self.lookup_local(aname) {
                            if let Expr::Ident(iname, _) = index
                                && let Some(islot) = self.lookup_local(iname)
                            {
                                self.compile_expr(value, chunk)?;
                                chunk.emit(OpCode::SetLocalListOffset(aslot, islot, 0), span.line, span.col);
                                return Ok(());
                            }
                            if let Expr::Binary { left, op, right, .. } = index
                                && let (Expr::Ident(iname, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                                && let Some(islot) = self.lookup_local(iname)
                            {
                                let delta = match op {
                                    BinaryOp::Add => Some(*d),
                                    BinaryOp::Sub if *d != i64::MIN => Some(-*d),
                                    _ => None,
                                };
                                if let Some(delta) = delta {
                                    self.compile_expr(value, chunk)?;
                                    chunk.emit(OpCode::SetLocalListOffset(aslot, islot, delta), span.line, span.col);
                                    return Ok(());
                                }
                            }
                        }
                    }
                    self.compile_expr(object, chunk)?; self.compile_expr(index, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetIndex, span.line, span.col);
                }
            },
            Stmt::If { branches, else_branch, label, span } => {
                let mut end_jumps = Vec::new();
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let mut false_jump = None;
                    if let Some(cond) = opt_cond {
                        false_jump = Some(self.compile_cond_jump_false(cond, chunk, *span)?);
                    }
                    let block_label = if i == 0 { label.clone() } else { None };
                    self.compile_block_stmts(body, block_label, chunk, *span)?;
                    end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                    if let Some(fj) = false_jump { chunk.patch_jump(fj, chunk.code.len()); }
                }
                if let Some(eb) = else_branch { self.compile_block_stmts(eb, None, chunk, *span)?; }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }
            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                let exit_jump = self.compile_cond_jump_false(cond, chunk, *span)?;
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                for bj in self.loop_stack.pop().unwrap().break_jumps { chunk.patch_jump(bj, after_loop); }
            }
            Stmt::Loop { count, body, label, span } => {
                let counter_name = format!("__loop_ctr_{}", self.next_site_id);
                self.next_site_id += 1;
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                self.compile_expr(count, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: counter_name.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let loop_start = chunk.code.len();
                chunk.emit(OpCode::LoadVar(counter_name.clone()), span.line, span.col);
                let zero = chunk.add_const(Constant::Int(0));
                chunk.emit(OpCode::LoadConst(zero), span.line, span.col);
                chunk.emit(OpCode::Gt, span.line, span.col);
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadVar(counter_name.clone()), span.line, span.col);
                let one = chunk.add_const(Constant::Int(1));
                chunk.emit(OpCode::LoadConst(one), span.line, span.col);
                chunk.emit(OpCode::Sub, span.line, span.col);
                chunk.emit(OpCode::StoreVar(counter_name), span.line, span.col);
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                for bj in self.loop_stack.pop().unwrap().break_jumps { chunk.patch_jump(bj, after_loop); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
            }
            Stmt::Break { span } => {
                let Some(ctx) = self.loop_stack.last() else { return Err(SpadeError::compile("'break[]' outside loop", Some(*span))); };
                for _ in 0..self.current_scope_depth.saturating_sub(ctx.scope_depth) { chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
                let jmp = chunk.emit(OpCode::Jump(0), span.line, span.col);
                self.loop_stack.last_mut().unwrap().break_jumps.push(jmp);
            }
            Stmt::GotoLine { target_line, target_col, stop_at, span } => {
                let stop_val = match stop_at {
                    Some(Expr::Int(n, _)) if *n >= 0 => Some(*n as usize),
                    Some(_) => return Err(SpadeError::compile("stopAt[loop: N] expects non-negative int literal", Some(*span))),
                    None => None,
                };
                self.compile_expr(target_line, chunk)?; self.compile_expr(target_col, chunk)?;
                let site_id = self.next_site_id; self.next_site_id += 1;
                chunk.emit(OpCode::JumpSource { site_id, stop_at: stop_val }, span.line, span.col);
            }
            Stmt::SetDecl { name, cases, span } => {
                let (mut case_exprs, mut case_bodies) = (Vec::with_capacity(cases.len()), Vec::with_capacity(cases.len()));
                for (expr, body) in cases {
                    let mut ec = Chunk::new();
                    let saved_fast = self.in_fast_fn;
                    self.in_fast_fn = false;
                    self.compile_expr(expr, &mut ec)?;
                    ec.emit(OpCode::Return(None), expr.span().line, expr.span().col);
                    case_exprs.push(Arc::new(ec));
                    let mut bc = Chunk::new();
                    for s in body { self.compile_stmt(s, &mut bc)?; }
                    self.in_fast_fn = saved_fast;
                    let nc = bc.add_const(Constant::Null);
                    bc.emit(OpCode::LoadConst(nc), span.line, span.col);
                    bc.emit(OpCode::Return(None), span.line, span.col);
                    case_bodies.push(Arc::new(bc));
                }
                let set_idx = self.sets.len();
                self.sets.push(SetProto { name: name.clone(), case_exprs, case_bodies });
                let c = chunk.add_const(Constant::SetRef(set_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::DefineFn(decl) => {
                let fn_idx = self.compile_fn_proto(decl)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), decl.span.line, decl.span.col);
                chunk.emit(OpCode::DeclareVar { name: decl.name.clone(), visibility: decl.visibility, locked: false, forced_type: None }, decl.span.line, decl.span.col);
                if let Some(lbl) = &decl.label {
                    chunk.emit(OpCode::BindLabelAlias { label: lbl.clone(), target: decl.name.clone() }, decl.span.line, decl.span.col);
                    let mut prepop_keys = Vec::new();
                    for s in &decl.body {
                        if let Stmt::VarDecl { visibility: Visibility::Private, name, init: Some(init_expr), forced_type, .. } = s {
                            if is_static_expr(init_expr) { self.compile_expr(init_expr, chunk)?; prepop_keys.push(name.clone()); }
                            else if let Some(ft) = forced_type { self.emit_default_for_type(*ft, chunk, decl.span); prepop_keys.push(name.clone()); }
                        }
                    }
                    if !prepop_keys.is_empty() {
                        chunk.emit(OpCode::PrepopulateLabelMembers { label: lbl.clone(), keys: prepop_keys }, decl.span.line, decl.span.col);
                    }
                }
            }
            Stmt::Return { value, ret_type, span } => {
                match value {
                    Some(e) => self.compile_expr(e, chunk)?,
                    None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                }
                chunk.emit(OpCode::Return(*ret_type), span.line, span.col);
            }
            Stmt::ProgramInit { name, body, label, span } => {
                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), subfunctions: Vec::new(), label: label.clone(), span: *span };
                let fn_idx = self.compile_fn_proto(&decl)?;
                if name == "initalize" || name == "initialize" || self.entry_func.is_none() { self.entry_func = Some(fn_idx); }
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::GetImport { module, alias, span } => {
                if alias.is_some() {
                    chunk.emit(OpCode::ImportAs { module: module.clone(), alias: alias.clone() }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::Import(module.clone()), span.line, span.col);
                }
            }
            Stmt::ApiImport { target, alias, span } => {
                chunk.emit(OpCode::ApiConnect { target: target.clone(), alias: alias.clone() }, span.line, span.col);
            }
            Stmt::DeclareRename { old_name, new_name, span } => {
                chunk.emit(OpCode::DeclareRename { old_name: old_name.clone(), new_name: new_name.clone() }, span.line, span.col);
            }
            Stmt::BracketDef { name, params, body, span } => {
                let decl = FnDecl {
                    visibility: Visibility::Public,
                    name: name.clone(),
                    params: params.iter().map(|p| ParamSpec::Positional(p.clone())).collect(),
                    body: body.clone(),
                    subfunctions: Vec::new(),
                    label: None,
                    span: *span,
                };
                let fn_idx = self.compile_fn_proto(&decl)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::BracketBlockCall { callee, args, block, span } => {
                let saved_fast = self.in_fast_fn;
                self.in_fast_fn = false;
                let mut blk_chunk = Chunk::new();
                for s in block { self.compile_stmt(s, &mut blk_chunk)?; }
                self.in_fast_fn = saved_fast;
                let nc = blk_chunk.add_const(Constant::Null);
                blk_chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                blk_chunk.emit(OpCode::Return(None), span.line, span.col);
                let ev_idx = self.events.len();
                self.events.push(EventProto { name: format!("__block_{ev_idx}"), chunk: Arc::new(blk_chunk) });

                self.compile_expr(callee, chunk)?;
                let (mut pos_argc, mut named_keys) = (0usize, Vec::new());
                for arg in args {
                    if let CallArg::Positional(e) = arg { self.compile_expr(e, chunk)?; pos_argc += 1; }
                }
                for arg in args {
                    if let CallArg::Named { key, value } = arg { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                }
                chunk.emit(OpCode::AttachBlock { ev_idx }, span.line, span.col);
                chunk.emit(OpCode::Call { pos_argc, named_keys }, span.line, span.col);
                chunk.emit(OpCode::Pop, span.line, span.col);
            }
            Stmt::ClassDecl { visibility, name, params, methods, span } => {
                let mut compiled_methods = Vec::with_capacity(methods.len());
                for m in methods { compiled_methods.push((m.name.clone(), self.compile_fn_proto(m)?)); }
                let cls_idx = self.classes.len();
                self.classes.push(ClassProto { name: name.clone(), visibility: *visibility, params: params.clone(), methods: compiled_methods });
                let c = chunk.add_const(Constant::ClassRef(cls_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::AttemptHandle { try_body, err_var, handle_body, span } => {
                let push_try_ip = chunk.emit(OpCode::PushTry { catch_ip: 0, err_var: err_var.clone() }, span.line, span.col);
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                for s in try_body { self.compile_stmt(s, chunk)?; }
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.emit(OpCode::PopTry, span.line, span.col);
                let skip_catch = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(push_try_ip, chunk.code.len());
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                for s in handle_body { self.compile_stmt(s, chunk)?; }
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.patch_jump(skip_catch, chunk.code.len());
            }
            Stmt::EventDecl { visibility, name, body, span } => {
                let _ = visibility;
                let saved_fast = self.in_fast_fn;
                self.in_fast_fn = false;
                let mut ev_chunk = Chunk::new();
                for s in body { self.compile_stmt(s, &mut ev_chunk)?; }
                self.in_fast_fn = saved_fast;
                let nc = ev_chunk.add_const(Constant::Null);
                ev_chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                ev_chunk.emit(OpCode::Return(None), span.line, span.col);
                let ev_idx = self.events.len();
                self.events.push(EventProto { name: name.clone(), chunk: Arc::new(ev_chunk) });
                let c = chunk.add_const(Constant::EventRef(ev_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::RunEvent { name, span } => { chunk.emit(OpCode::RunEvent(name.clone()), span.line, span.col); }
            Stmt::LabelAssign { visibility, label, target_var, init, span } => {
                if let Some(tvar) = target_var {
                    let c = chunk.add_const(Constant::Null);
                    chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                    chunk.emit(OpCode::DeclareVar { name: tvar.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                    chunk.emit(OpCode::BindLabelAlias { label: label.clone(), target: tvar.clone() }, span.line, span.col);
                } else {
                    match init { Some(e) => self.compile_expr(e, chunk)?, None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); } }
                    chunk.emit(OpCode::DeclareVar { name: label.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                }
            }
            Stmt::NodeFigDecl(nf) => {
                let synth = if let Some(cf) = &nf.custom_fn { (**cf).clone() } else { compile_nodefig_to_fn(nf) };
                let fn_idx = self.compile_fn_proto(&synth)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), nf.span.line, nf.span.col);
                chunk.emit(OpCode::DeclareVar { name: nf.name.clone(), visibility: nf.visibility, locked: false, forced_type: None }, nf.span.line, nf.span.col);
            }
            Stmt::ExprStmt { expr, span } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Pop, span.line, span.col); }
        }
        Ok(())
    }

    fn compile_fn_proto(&mut self, decl: &FnDecl) -> Result<usize, SpadeError> {
        let saved_loops = std::mem::take(&mut self.loop_stack);
        let saved_depth = self.current_scope_depth;
        let saved_fast = self.in_fast_fn;
        let saved_labeled = self.labeled_depth;
        let saved_scopes = std::mem::take(&mut self.local_scopes);
        let saved_next_slot = self.next_local_slot;

        self.current_scope_depth = 0; self.labeled_depth = 0;
        let use_fast = decl.label.is_none() && decl.subfunctions.is_empty();
        self.in_fast_fn = use_fast; self.next_local_slot = 0;
        if use_fast {
            let mut root_map = HashMap::new();
            for p in &decl.params {
                let pname = match p { ParamSpec::Positional(n) => n.clone(), ParamSpec::NamedAlias { local_name, .. } => local_name.clone() };
                root_map.insert(pname, self.next_local_slot);
                self.next_local_slot += 1;
            }
            self.local_scopes.push(root_map);
        }

        let mut fn_chunk = Chunk::new();
        if decl.subfunctions.is_empty() {
            for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
        } else {
            let mut end_jumps = Vec::new();
            for sf in &decl.subfunctions {
                fn_chunk.emit(OpCode::LoadVar("subfunction".into()), sf.span.line, sf.span.col);
                let sc = fn_chunk.add_const(Constant::Str(sf.name.clone()));
                fn_chunk.emit(OpCode::LoadConst(sc), sf.span.line, sf.span.col);
                fn_chunk.emit(OpCode::Eq, sf.span.line, sf.span.col);
                let jf = fn_chunk.emit(OpCode::JumpIfFalse(0), sf.span.line, sf.span.col);
                for s in &sf.body { self.compile_stmt(s, &mut fn_chunk)?; }
                end_jumps.push(fn_chunk.emit(OpCode::Jump(0), sf.span.line, sf.span.col));
                fn_chunk.patch_jump(jf, fn_chunk.code.len());
            }
            for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
            let end_ip = fn_chunk.code.len();
            for ej in end_jumps { fn_chunk.patch_jump(ej, end_ip); }
        }
        let nc = fn_chunk.add_const(Constant::Null);
        fn_chunk.emit(OpCode::LoadConst(nc), decl.span.line, decl.span.col);
        fn_chunk.emit(OpCode::Return(None), decl.span.line, decl.span.col);

        let num_locals = if use_fast { self.next_local_slot } else { 0 };
        self.loop_stack = saved_loops; self.current_scope_depth = saved_depth;
        self.in_fast_fn = saved_fast; self.labeled_depth = saved_labeled;
        self.local_scopes = saved_scopes; self.next_local_slot = saved_next_slot;

        let idx = self.functions.len();
        self.functions.push(FunctionProto {
            name: decl.name.clone(), visibility: decl.visibility, params: decl.params.clone(),
            label: decl.label.clone(), num_locals, chunk: Arc::new(fn_chunk),
        });
        Ok(idx)
    }

    fn compile_expr(&mut self, expr: &Expr, chunk: &mut Chunk) -> Result<(), SpadeError> {
        let span = expr.span();
        match expr {
            Expr::Int(v, _) => { let c = chunk.add_const(Constant::Int(*v)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Float(v, _) => { let c = chunk.add_const(Constant::Float(*v)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Str(s, _) | Expr::RawStr(s, _) => { let c = chunk.add_const(Constant::Str(s.clone())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Bool(b, _) => { let c = chunk.add_const(Constant::Bool(*b)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Null(_) => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::TypeDefault(t, _) => self.emit_default_for_type(*t, chunk, span),
            Expr::Ident(name, _) => {
                if let Some(slot) = self.lookup_local(name) { chunk.emit(OpCode::LoadLocal(slot), span.line, span.col); }
                else { chunk.emit(OpCode::LoadVar(name.clone()), span.line, span.col); }
            }
            Expr::ListLit(items, _) => { for item in items { self.compile_expr(item, chunk)?; } chunk.emit(OpCode::MakeList(items.len()), span.line, span.col); }
            Expr::DicLit(entries, _) => { for (k, v) in entries { self.compile_expr(k, chunk)?; self.compile_expr(v, chunk)?; } chunk.emit(OpCode::MakeDic(entries.len()), span.line, span.col); }
            Expr::FString(parts, _) => {
                for p in parts {
                    match p {
                        FStrPart::Text(t) => { let c = chunk.add_const(Constant::Str(t.clone())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                        FStrPart::Interp(e) => self.compile_expr(e, chunk)?,
                    }
                }
                chunk.emit(OpCode::BuildFString(parts.len()), span.line, span.col);
            }
            Expr::Unary { op, expr, .. } => {
                self.compile_expr(expr, chunk)?;
                chunk.emit(match op { UnaryOp::Neg => OpCode::Neg, UnaryOp::Not => OpCode::Not }, span.line, span.col);
            }
            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte, BinaryOp::And => OpCode::And, BinaryOp::Or => OpCode::Or,
                }, span.line, span.col);
            }
            Expr::Member { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetField(field.clone()), span.line, span.col); }
            Expr::BracketCall { callee, args, .. } => {
                if let Expr::Member { object, field, .. } = callee.as_ref()
                    && field == "color"
                    && let Expr::BracketCall { callee: inner_c, args: inner_args, .. } = object.as_ref()
                    && matches!(inner_c.as_ref(), Expr::Ident(n, _) if n == "write")
                    && inner_args.len() == 1
                    && args.len() == 1
                    && let (CallArg::Positional(msg_e), CallArg::Positional(col_e)) = (&inner_args[0], &args[0])
                {
                    self.compile_expr(msg_e, chunk)?;
                    self.compile_expr(col_e, chunk)?;
                    chunk.emit(OpCode::WriteColored, span.line, span.col);
                    return Ok(());
                }
                if let Expr::Member { object, field, .. } = callee.as_ref()
                    && (field == "insert" || field == "overwrite")
                    && let Expr::Member { object: var_obj, field: vfield, .. } = object.as_ref()
                    && vfield == "var"
                    && let Expr::Ident(vname, _) = var_obj.as_ref()
                {
                    if field == "insert" {
                        if let Some(a0) = args.first() {
                            match a0 { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.compile_expr(e, chunk)? }
                        } else {
                            let nc = chunk.add_const(Constant::Str(String::new()));
                            chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                        }
                        chunk.emit(OpCode::VarInsert(vname.clone()), span.line, span.col);
                    } else {
                        for i in 0..2 {
                            if let Some(a) = args.get(i) {
                                match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.compile_expr(e, chunk)? }
                            } else {
                                let nc = chunk.add_const(Constant::Null);
                                chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                            }
                        }
                        chunk.emit(OpCode::VarOverwrite(vname.clone()), span.line, span.col);
                    }
                    return Ok(());
                }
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
                if args.len() == 1 && let CallArg::Positional(e0) = &args[0] && let Expr::Ident(aname, _) = callee.as_ref() {
                    if let Some(aslot) = self.lookup_local(aname) {
                        if let Expr::Ident(iname, _) = e0 && let Some(islot) = self.lookup_local(iname) {
                            chunk.emit(OpCode::GetLocalList(aslot, islot), span.line, span.col);
                            return Ok(());
                        }
                        if let Expr::Binary { left, op, right, .. } = e0
                            && let (Expr::Ident(iname, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                            && let Some(islot) = self.lookup_local(iname)
                        {
                            let delta = match op {
                                BinaryOp::Add => Some(*d),
                                BinaryOp::Sub if *d != i64::MIN => Some(-*d),
                                _ => None,
                            };
                            if let Some(delta) = delta {
                                chunk.emit(OpCode::GetLocalListOffset(aslot, islot, delta), span.line, span.col);
                                return Ok(());
                            }
                        }
                    }
                }
                self.compile_expr(callee, chunk)?;
                if args.is_empty() {
                    chunk.emit(OpCode::Call0, span.line, span.col);
                } else if args.len() == 1 && let CallArg::Positional(e0) = &args[0] {
                    self.compile_expr(e0, chunk)?;
                    chunk.emit(OpCode::Call1, span.line, span.col);
                } else if args.len() == 2 && let (CallArg::Positional(e0), CallArg::Positional(e1)) = (&args[0], &args[1]) {
                    self.compile_expr(e0, chunk)?; self.compile_expr(e1, chunk)?;
                    chunk.emit(OpCode::Call2, span.line, span.col);
                } else {
                    let (mut pos_argc, mut named_keys) = (0usize, Vec::new());
                    for arg in args {
                        match arg {
                            CallArg::Positional(e) => { self.compile_expr(e, chunk)?; pos_argc += 1; }
                            CallArg::Named { key, value } => { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                        }
                    }
                    chunk.emit(OpCode::Call { pos_argc, named_keys }, span.line, span.col);
                }
            }
            Expr::FileOp { args, .. } => {
                let mut keys = Vec::with_capacity(args.len());
                for a in args { self.compile_expr(&a.value, chunk)?; keys.push(a.key.clone()); }
                chunk.emit(OpCode::FileOp(keys), span.line, span.col);
            }
            Expr::Cast { expr, target, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Cast(*target), span.line, span.col); }
            Expr::Random { min, max, seed, .. } => {
                self.compile_expr(min, chunk)?; self.compile_expr(max, chunk)?;
                if let Some(se) = seed {
                    self.compile_expr(se, chunk)?;
                    chunk.emit(OpCode::RandomRange { has_seed: true }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::RandomRange { has_seed: false }, span.line, span.col);
                }
            }
            Expr::TimerRead { id, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerRead, span.line, span.col); }
            Expr::TimerCmd { id, action, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerCmd(action.clone()), span.line, span.col); }
            Expr::KeyQuery { key, query, .. } => { self.compile_expr(key, chunk)?; chunk.emit(OpCode::KeyQuery(query.clone()), span.line, span.col); }
            Expr::MouseQuery { axis, .. } => { chunk.emit(OpCode::MouseQuery(axis.clone()), span.line, span.col); }
            Expr::SubfunctionName(_) => { chunk.emit(OpCode::SubfunctionName, span.line, span.col); }
            Expr::LabelRoot(_) => { chunk.emit(OpCode::LoadLabelRoot, span.line, span.col); }
            Expr::ApiRoot(_) => { chunk.emit(OpCode::LoadApiRoot, span.line, span.col); }
            Expr::FindExpr { needle, haystack, .. } => {
                self.compile_expr(needle, chunk)?; self.compile_expr(haystack, chunk)?;
                chunk.emit(OpCode::FindOp, span.line, span.col);
            }
            Expr::SeparateExpr { target, start, end, .. } => {
                self.compile_expr(target, chunk)?; self.compile_expr(start, chunk)?; self.compile_expr(end, chunk)?;
                chunk.emit(OpCode::SeparateOp, span.line, span.col);
            }
            Expr::RangeExpr { start, end, .. } => {
                self.compile_expr(start, chunk)?; self.compile_expr(end, chunk)?;
                chunk.emit(OpCode::MakeRange, span.line, span.col);
            }
            Expr::TypeOf(inner, _) => {
                self.compile_expr(inner, chunk)?;
                chunk.emit(OpCode::TypeOfOp, span.line, span.col);
            }
        }
        Ok(())
    }
}
impl Default for Compiler { fn default() -> Self { Self::new() } }
fn is_static_expr(expr: &Expr) -> bool {
    matches!(expr, Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _))
}

fn compile_nodefig_to_fn(nf: &NodeFigDef) -> FnDecl {
    let sp = nf.span;
    let mut body = Vec::new();
    let mut out_entries = Vec::new();
    let mut declared_vars: HashSet<String> = nf.inputs.iter().cloned().collect();

    for item in &nf.items {
        if let NodeFigItem::VarNode { name, ty, label } = item {
            if !name.is_empty() && declared_vars.insert(name.clone()) {
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: name.clone(), forced_type: *ty, init: ty.map(|t| Expr::TypeDefault(t, sp)), label: label.clone(), span: sp });
            }
            if let Some(lbl) = label && declared_vars.insert(lbl.clone()) {
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl.clone(), forced_type: *ty, init: ty.map(|t| Expr::TypeDefault(t, sp)), label: None, span: sp });
            }
        }
    }

    for item in &nf.items {
        match item {
            NodeFigItem::Math { mode, in1, in2, out_var, label } => {
                let lbl_name = label.clone().unwrap_or_else(|| "__math_node".to_string());
                let mode_var = format!("_mode_{lbl_name}");
                let val_var = format!("_val_{lbl_name}");
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: mode_var.clone(), forced_type: None, init: Some(mode.clone()), label: None, span: sp });
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: val_var.clone(), forced_type: None, init: Some(Expr::Binary { left: Box::new(in1.clone()), op: BinaryOp::Add, right: Box::new(in2.clone()), span: sp }), label: None, span: sp });
                let mk = |mstr: &str, bop: BinaryOp| -> (Option<Expr>, Vec<Stmt>) {
                    let cond = Expr::Binary { left: Box::new(Expr::Ident(mode_var.clone(), sp)), op: BinaryOp::Eq, right: Box::new(Expr::Str(mstr.into(), sp)), span: sp };
                    let calc = Expr::Binary { left: Box::new(in1.clone()), op: bop, right: Box::new(in2.clone()), span: sp };
                    (Some(cond), vec![Stmt::Assign { target: AssignTarget::Var(val_var.clone()), value: calc, span: sp }])
                };
                body.push(Stmt::If {
                    branches: vec![mk("multiply", BinaryOp::Mul), mk("mul", BinaryOp::Mul), mk("subtraction", BinaryOp::Sub), mk("sub", BinaryOp::Sub), mk("divide", BinaryOp::Div), mk("div", BinaryOp::Div), mk("modulo", BinaryOp::Mod)],
                    else_branch: None, label: None, span: sp,
                });
                let dic_val = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::Ident(val_var.clone(), sp))], sp);
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl_name, forced_type: None, init: Some(dic_val), label: None, span: sp });
                if let Some(ov) = out_var {
                    if declared_vars.contains(ov) {
                        body.push(Stmt::Assign { target: AssignTarget::Var(ov.clone()), value: Expr::Ident(val_var, sp), span: sp });
                    } else {
                        declared_vars.insert(ov.clone());
                        body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: ov.clone(), forced_type: None, init: Some(Expr::Ident(val_var, sp)), label: None, span: sp });
                    }
                }
            }
            NodeFigItem::OutputBind { port, value } => out_entries.push((Expr::Str(port.clone(), sp), value.clone())),
            NodeFigItem::VarNode { .. } => {}
        }
    }
    let ret_dic = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::DicLit(out_entries, sp))], sp);
    body.push(Stmt::Return { value: Some(ret_dic), ret_type: None, span: sp });
    FnDecl { visibility: nf.visibility, name: nf.name.clone(), params: nf.inputs.iter().map(|s| ParamSpec::Positional(s.clone())).collect(), body, subfunctions: Vec::new(), label: None, span: sp }
}
""",
}

for rel, content in FILES.items():
    p = ROOT / rel
    p.write_text(content.lstrip("\n"), encoding="utf-8")
    print(f"  wrote {rel}")

print("[Part 2/4 complete] Ready for Part 3 (VM).")
