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

    fn parse_block_or_single_stmt(&mut self) -> Result<Vec<Stmt>, SpadeError> {
        if self.peek().kind == TokenKind::LBrace {
            self.parse_block()
        } else {
            Ok(vec![self.parse_stmt()?])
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

    fn is_attr_follower_token(tok: &TokenKind) -> bool {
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

    fn is_standalone_attr_name(_name: &str) -> bool {
        true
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
                let is_named = matches!(&self.peek().kind, TokenKind::Ident(_))
                    && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon);
                if is_named {
                    let (key, _) = self.expect_ident()?;
                    self.expect(TokenKind::Colon)?;
                    let value = self.parse_expr()?;
                    args.push(CallArg::Named { key, value });
                } else {
                    let expr = self.parse_expr()?;
                    args.push(CallArg::Positional(expr));
                }
                if matches!(&self.peek().kind, TokenKind::Comma | TokenKind::Pipe) {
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

    fn parse_stmt(&mut self) -> Result<Stmt, SpadeError> {
        let attrs = self.parse_leading_attributes()?;
        if !attrs.is_empty() {
            while matches!(&self.peek().kind, TokenKind::Semi) {
                self.advance();
            }
            if !Self::is_attr_follower_token(&self.peek().kind) {
                return Ok(Stmt::AttributeDirective(attrs.into_iter().next().unwrap()));
            }
            let mut stmt = self.parse_stmt_inner()?;
            attach_attributes_to_stmt(&mut stmt, attrs);
            return Ok(stmt);
        }
        self.parse_stmt_inner()
    }

    fn parse_stmt_inner(&mut self) -> Result<Stmt, SpadeError> {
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
            TokenKind::Ident(s) if s == "repeat" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.advance();
                self.expect(TokenKind::LBracket)?;
                let count = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?;
                let label = self.parse_optional_label()?;
                Ok(Stmt::Loop { count, body: self.parse_block_or_single_stmt()?, label, span })
            }
            TokenKind::Ident(s) if s == "for" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.advance();
                self.expect(TokenKind::LBracket)?;
                let (var_name, _) = self.expect_ident()?;
                let (kw, kw_span) = self.expect_ident()?;
                if kw != "in" { return Err(SpadeError::parse("Expected 'in' in for[item in list]", kw_span)); }
                let iterable = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?;
                let label = self.parse_optional_label()?;
                Ok(Stmt::ForIn { var_name, iterable, body: self.parse_block_or_single_stmt()?, label, span })
            }
            TokenKind::Ident(s) if s == "continue" => {
                self.advance();
                if self.peek().kind == TokenKind::LBracket { self.advance(); self.expect(TokenKind::RBracket)?; }
                Ok(Stmt::Continue { span })
            }
            TokenKind::Ident(s) if s == "struct" && self.peek_at(1).is_some_and(|t| matches!(t.kind, TokenKind::Ident(_))) => {
                self.parse_struct_decl(Visibility::Default, span)
            }
            TokenKind::Ident(s) if s == "assert" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.advance();
                self.expect(TokenKind::LBracket)?;
                let cond = self.parse_expr()?;
                let msg = if self.peek().kind == TokenKind::Comma { self.advance(); Some(self.parse_expr()?) } else { None };
                self.expect(TokenKind::RBracket)?;
                Ok(Stmt::Assert { cond, msg, span })
            }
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
            TokenKind::Ident(s) if s == "bracket" && self.peek_at(1).is_some_and(|t| matches!(&t.kind, TokenKind::Ident(_))) => {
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
                if matches!(self.peek().kind, TokenKind::PlusPlus | TokenKind::MinusMinus) {
                    let is_inc = self.advance().kind == TokenKind::PlusPlus;
                    let op = if is_inc { BinaryOp::Add } else { BinaryOp::Sub };
                    let value = Expr::Binary { left: Box::new(lhs.clone()), op, right: Box::new(Expr::Int(1, span)), span };
                    let target = expr_to_assign_target(lhs, span)?;
                    return Ok(Stmt::Assign { target, value, span });
                }
                if matches!(self.peek().kind, TokenKind::PlusEq | TokenKind::MinusEq | TokenKind::StarEq | TokenKind::SlashEq | TokenKind::PercentEq | TokenKind::QuestionQuestionEq) {
                    let op_tok = self.advance().kind;
                    let rhs = self.parse_expr()?;
                    if op_tok == TokenKind::QuestionQuestionEq {
                        let target = expr_to_assign_target(lhs.clone(), span)?;
                        let cond = Expr::Binary { left: Box::new(lhs), op: BinaryOp::Eq, right: Box::new(Expr::Null(span)), span };
                        return Ok(Stmt::If { branches: vec![(Some(cond), vec![Stmt::Assign { target, value: rhs, span }])], else_branch: None, label: None, span });
                    }
                    let bop = match op_tok {
                        TokenKind::PlusEq => BinaryOp::Add, TokenKind::MinusEq => BinaryOp::Sub,
                        TokenKind::StarEq => BinaryOp::Mul, TokenKind::SlashEq => BinaryOp::Div,
                        _ => BinaryOp::Mod,
                    };
                    let value = Expr::Binary { left: Box::new(lhs.clone()), op: bop, right: Box::new(rhs), span };
                    let target = expr_to_assign_target(lhs, span)?;
                    return Ok(Stmt::Assign { target, value, span });
                }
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
                    let block = self.parse_block()?;
                    match lhs {
                        Expr::BracketCall { callee, args, span: cspan } => {
                            Ok(Stmt::BracketBlockCall { callee: *callee, args, block, span: cspan })
                        }
                        Expr::Ident(name, ispan) => {
                            Ok(Stmt::BracketBlockCall {
                                callee: Expr::Ident(name, ispan),
                                args: Vec::new(),
                                block,
                                span: ispan,
                            })
                        }
                        _ => Err(SpadeError::parse("Unexpected '{' after expression", self.peek().span)),
                    }
                } else {
                    Ok(Stmt::ExprStmt { expr: lhs, span })
                }
            }
        }
    }

    fn parse_var_decl(&mut self, visibility: Visibility, locked: bool, span: Span) -> Result<Stmt, SpadeError> {
        if self.peek().kind == TokenKind::LBracket {
            self.advance();
            let mut names = Vec::new();
            while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                names.push(self.expect_ident()?.0);
                if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
            }
            self.expect(TokenKind::RBracket)?;
            self.expect(TokenKind::Eq)?;
            let init = self.parse_expr()?;
            return Ok(Stmt::UnpackVarDecl { visibility, locked, names, init, span });
        }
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
            if self.peek().kind == TokenKind::LBracket { Some(self.parse_bracket_initializer(forced_type.clone())?) } else { Some(self.parse_expr()?) }
        } else {
            forced_type.as_ref().map(|t| Expr::TypeDefault(t.clone(), span))
        };
        let (label, scope_vis) = self.parse_optional_label_with_scope()?;
        Ok(Stmt::VarDecl { visibility: scope_vis.unwrap_or(visibility), locked, name, forced_type, init, label, span , attributes: Vec::new()})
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
                    if !matches!(ty, ValueType::Custom(_)) {
                        let s = self.advance().span;
                        self.expect(TokenKind::RBracket)?;
                        return Ok(Expr::TypeDefault(ty, s));
                    }
                }
            }
            if self.peek().kind == TokenKind::DotDotDot {
                let sp = self.advance().span;
                let inner = self.parse_expr()?;
                items.push(Expr::Spread { expr: Box::new(inner), span: sp });
            } else {
                items.push(self.parse_expr()?);
            }
            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else { self.skip_semis(); break; }
        }
        self.skip_semis();
        self.expect(TokenKind::RBracket)?;
        let has_spread = items.iter().any(|it| matches!(it, Expr::Spread { .. }));
        match forced_type {
            Some(ValueType::List) => {
                if !has_spread && items.len() == 1 && matches!(items[0], Expr::ListLit(_, _)) {
                    Ok(items.remove(0))
                } else {
                    Ok(Expr::ListLit(items, open_span))
                }
            }
            _ => {
                if !has_spread && items.len() == 1 {
                    Ok(items.remove(0))
                } else {
                    Ok(Expr::ListLit(items, open_span))
                }
            }
        }
    }

    fn parse_if(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::If)?; self.expect(TokenKind::LBracket)?;
        let cond = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        if self.peek().kind == TokenKind::Then { self.advance(); }
        let label = self.parse_optional_label()?;
        let body = self.parse_block_or_single_stmt()?;
        let mut branches = vec![(Some(cond), body)];
        let mut else_branch = None;
        while self.peek().kind == TokenKind::Else || matches!(&self.peek().kind, TokenKind::Ident(s) if s == "elif") {
            if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "elif") {
                self.advance();
                self.expect(TokenKind::LBracket)?;
                let c = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?;
                if self.peek().kind == TokenKind::Then { self.advance(); }
                branches.push((Some(c), self.parse_block_or_single_stmt()?));
                continue;
            }
            self.advance();
            if self.peek().kind == TokenKind::If {
                self.advance();
                let bcond = if self.peek().kind == TokenKind::LBracket {
                    self.advance(); let c = self.parse_expr()?; self.expect(TokenKind::RBracket)?; Some(c)
                } else { None };
                if self.peek().kind == TokenKind::Then { self.advance(); }
                branches.push((bcond, self.parse_block_or_single_stmt()?));
            } else {
                else_branch = Some(self.parse_block_or_single_stmt()?);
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
        Ok(Stmt::While { cond, body: self.parse_block_or_single_stmt()?, label, span })
    }

    fn parse_loop(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Loop)?; self.expect(TokenKind::LBracket)?;
        let count = self.parse_expr()?;
        self.expect(TokenKind::RBracket)?;
        let label = self.parse_optional_label()?;
        Ok(Stmt::Loop { count, body: self.parse_block_or_single_stmt()?, label, span })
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
        Ok(FnDecl { visibility, name, params, body, subfunctions, label, span , attributes: Vec::new()})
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

    fn parse_struct_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
        self.advance(); // struct
        let (name, _) = self.expect_ident()?;
        self.expect(TokenKind::LBrace)?;
        let mut fields = Vec::new();
        let mut defaults = Vec::new();
        while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
            self.skip_semis();
            if self.peek().kind == TokenKind::RBrace { break; }
            self.expect(TokenKind::Var)?;
            let (fname, fspan) = self.expect_ident()?;
            let mut fdef = Expr::Null(fspan);
            if self.peek().kind == TokenKind::Eq {
                self.advance();
                fdef = if self.peek().kind == TokenKind::LBracket { self.parse_bracket_initializer(None)? } else { self.parse_expr()? };
            }
            fields.push(fname);
            defaults.push(fdef);
            self.skip_semis();
        }
        self.expect(TokenKind::RBrace)?;
        let mut loadout_body = Vec::new();
        for (fname, fdef) in fields.iter().zip(defaults.into_iter()) {
            let arg_expr = Expr::Ident(fname.clone(), span);
            let val_expr = Expr::NullCoalesce { left: Box::new(arg_expr), right: Box::new(fdef), span };
            loadout_body.push(Stmt::Assign {
                target: AssignTarget::Field { object: Expr::Ident("self".into(), span), field: fname.clone() },
                value: val_expr,
                span,
            });
        }
        let mut params = fields;
        params.push("self".into());
        let loadout = FnDecl {
            attributes: Vec::new(), visibility: Visibility::Public, name: "_loadout_".into(),
            params: Vec::new(), body: loadout_body, subfunctions: Vec::new(), label: None, span,
        };
        Ok(Stmt::ClassDecl { attributes: Vec::new(), visibility, name, params, methods: vec![loadout], span })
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
        if matches!(&self.peek().kind, TokenKind::Ident(m) if m == "make") {
            self.advance(); // make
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
        } else {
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
            let body = self.parse_block()?;
            Ok(Stmt::BracketDef { name, params, body, span })
        }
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
        Ok(Stmt::ClassDecl { visibility, name, params, methods, span , attributes: Vec::new()})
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
        if self.peek().kind == TokenKind::LBrace { Ok(Stmt::EventDecl { visibility, name, body: self.parse_block()?, span , attributes: Vec::new()}) }
        else if visibility == Visibility::Default { Ok(Stmt::RunEvent { name, span }) }
        else { Ok(Stmt::EventDecl { visibility, name, body: Vec::new(), span , attributes: Vec::new()}) }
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
    fn parse_expr_opts(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let expr = self.parse_ternary(allow_single_eq, allow_gt)?;
        if self.peek().kind == TokenKind::PipeGreater {
            let mut left = expr;
            while self.peek().kind == TokenKind::PipeGreater {
                let span = self.advance().span;
                let right = self.parse_ternary(allow_single_eq, allow_gt)?;
                left = match right {
                    Expr::BracketCall { callee, mut args, .. } => {
                        args.insert(0, CallArg::Positional(left));
                        Expr::BracketCall { callee, args, span }
                    }
                    other => Expr::BracketCall { callee: Box::new(other), args: vec![CallArg::Positional(left)], span },
                };
            }
            return Ok(left);
        }
        Ok(expr)
    }

    fn parse_ternary(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut expr = self.parse_null_coalesce(allow_single_eq, allow_gt)?;
        if self.peek().kind == TokenKind::Question {
            let span = self.advance().span;
            let then_expr = self.parse_expr()?;
            self.expect(TokenKind::Colon)?;
            let else_expr = self.parse_ternary(allow_single_eq, allow_gt)?;
            expr = Expr::Ternary { cond: Box::new(expr), then_expr: Box::new(then_expr), else_expr: Box::new(else_expr), span };
        }
        Ok(expr)
    }

    fn parse_null_coalesce(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
        let mut left = self.parse_or(allow_single_eq, allow_gt)?;
        while self.peek().kind == TokenKind::QuestionQuestion {
            let span = self.advance().span;
            let right = self.parse_or(allow_single_eq, allow_gt)?;
            left = Expr::NullCoalesce { left: Box::new(left), right: Box::new(right), span };
        }
        Ok(left)
    }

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
        let first = self.parse_term()?;
        let mut chain: Vec<(BinaryOp, Expr, Span)> = Vec::new();
        loop {
            let op_opt = match &self.peek().kind {
                TokenKind::LAngle => Some(BinaryOp::Lt),
                TokenKind::RAngle if allow_gt => Some(BinaryOp::Gt),
                TokenKind::LessEq => Some(BinaryOp::Lte),
                TokenKind::GreaterEq => Some(BinaryOp::Gte),
                TokenKind::Ident(s) if s == "in" => Some(BinaryOp::In),
                TokenKind::Not if matches!(self.peek_at(1).map(|t| &t.kind), Some(TokenKind::Ident(s)) if s == "in") => {
                    self.advance();
                    Some(BinaryOp::NotIn)
                }
                _ => None,
            };
            let Some(op) = op_opt else { break; };
            let span = self.advance().span;
            let rhs = self.parse_term()?;
            chain.push((op, rhs, span));
        }
        if chain.is_empty() { return Ok(first); }
        if chain.len() == 1 {
            let (op, rhs, span) = chain.remove(0);
            return Ok(Expr::Binary { left: Box::new(first), op, right: Box::new(rhs), span });
        }
        let mut prev = first;
        let mut acc: Option<Expr> = None;
        for (op, rhs, span) in chain {
            let cmp_expr = Expr::Binary { left: Box::new(prev), op, right: Box::new(rhs.clone()), span };
            acc = Some(match acc {
                Some(a) => Expr::Binary { left: Box::new(a), op: BinaryOp::And, right: Box::new(cmp_expr), span },
                None => cmp_expr,
            });
            prev = rhs;
        }
        Ok(acc.unwrap())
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
        let mut left = self.parse_power()?;
        loop {
            let op = match self.peek().kind {
                TokenKind::Star => BinaryOp::Mul, TokenKind::Slash => BinaryOp::Div, TokenKind::Percent => BinaryOp::Mod, _ => break,
            };
            let span = self.advance().span;
            let right = self.parse_power()?;
            left = Expr::Binary { left: Box::new(left), op, right: Box::new(right), span };
        }
        Ok(left)
    }

    fn parse_power(&mut self) -> Result<Expr, SpadeError> {
        let left = self.parse_unary()?;
        if self.peek().kind == TokenKind::StarStar {
            let span = self.advance().span;
            let right = self.parse_power()?;
            return Ok(Expr::Binary { left: Box::new(left), op: BinaryOp::Pow, right: Box::new(right), span });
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
                TokenKind::QuestionDot => {
                    let span = self.advance().span;
                    let (field, _) = self.expect_key_ident()?;
                    expr = Expr::SafeMember { object: Box::new(expr), field, span };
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
            TokenKind::Ident(ref s) if s == "dbg" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
                self.advance(); self.advance();
                let inner = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?;
                Ok(Expr::Dbg { expr: Box::new(inner), span: tok.span })
            }
            TokenKind::Ident(ref s) if s == "match" => {
                self.advance();
                let scrutinee = self.parse_expr()?;
                self.expect(TokenKind::LBrace)?;
                let mut arms = Vec::new();
                while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
                    let pat = if matches!(&self.peek().kind, TokenKind::Ident(w) if w == "_") {
                        self.advance(); None
                    } else { Some(self.parse_expr()?) };
                    self.expect(TokenKind::FatArrow)?;
                    let val = self.parse_expr()?;
                    arms.push((pat, val));
                    if self.peek().kind == TokenKind::Comma { self.advance(); }
                    else { self.skip_semis(); if self.peek().kind == TokenKind::RBrace { break; } }
                }
                self.expect(TokenKind::RBrace)?;
                Ok(Expr::Match { scrutinee: Box::new(scrutinee), arms, span: tok.span })
            }
            TokenKind::Ident(s) if self.peek_at(1).is_some_and(|t| t.kind == TokenKind::FatArrow) => {
                self.advance();
                let arrow_span = self.advance().span;
                let body = self.parse_ternary(true, true)?;
                Ok(Expr::Lambda { param: s, body: Box::new(body), span: arrow_span })
            }
            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }
            TokenKind::LParen => { self.advance(); let e = self.parse_expr()?; self.expect(TokenKind::RParen)?; Ok(e) }
            TokenKind::LBracket => {
                self.advance();
                let mut items = Vec::new();
                let mut has_comma = false;
                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    self.skip_semis();
                    if self.peek().kind == TokenKind::RBracket { break; }
                    if self.peek().kind == TokenKind::DotDotDot {
                        let sp = self.advance().span;
                        let inner = self.parse_expr()?;
                        items.push(Expr::Spread { expr: Box::new(inner), span: sp });
                    } else {
                        items.push(self.parse_expr()?);
                    }
                    if self.peek().kind == TokenKind::Comma {
                        has_comma = true;
                        self.advance();
                    } else {
                        break;
                    }
                }
                self.expect(TokenKind::RBracket)?;
                let has_spread = items.iter().any(|it| matches!(it, Expr::Spread { .. }));
                if !has_comma && !has_spread && items.len() == 1 {
                    Ok(items.remove(0))
                } else {
                    Ok(Expr::ListLit(items, tok.span))
                }
            }
            TokenKind::LBrace => {
                self.advance();
                let mut entries = Vec::new();
                while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
                    self.skip_semis();
                    if self.peek().kind == TokenKind::RBrace { break; }
                    let key = self.parse_expr()?;
                    self.expect(TokenKind::Colon)?;
                    entries.push((key, self.parse_expr()?));
                    self.skip_semis();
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
        // Forgiving <if [cond] | then_expr (| else_expr)?> / <if cond | return[bool]>
        if self.peek().kind == TokenKind::If {
            self.advance();
            let cond = if self.peek().kind == TokenKind::LBracket {
                self.advance();
                let c = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?;
                c
            } else {
                self.parse_expr_no_gt()?
            };
            if self.peek().kind == TokenKind::Pipe {
                self.advance();
                // Support `<if ... | return[bool]>` (forgiving bool return sugar)
                let then_expr = if self.peek().kind == TokenKind::Return
                    || matches!(&self.peek().kind, TokenKind::Ident(s) if s == "return")
                {
                    let rspan = self.advance().span;
                    if self.peek().kind == TokenKind::LBracket {
                        self.advance();
                        let inner = self.parse_expr_no_gt()?;
                        self.expect(TokenKind::RBracket)?;
                        if matches!(&inner, Expr::Ident(s, _) if s == "bool") {
                            Expr::Ident("__magic_ret_bool".into(), rspan)
                        } else {
                            inner
                        }
                    } else {
                        Expr::Ident("bool".into(), rspan)
                    }
                } else {
                    self.parse_expr_no_gt()?
                };
                let mut args = vec![CallArg::Positional(cond), CallArg::Positional(then_expr)];
                if self.peek().kind == TokenKind::Pipe {
                    self.advance();
                    args.push(CallArg::Positional(self.parse_expr_no_gt()?));
                }
                self.expect(TokenKind::RAngle)?;
                return Ok(Expr::BracketCall {
                    callee: Box::new(Expr::Ident("__magic_if".into(), span)),
                    args,
                    span,
                });
            }
            self.expect(TokenKind::RAngle)?;
            return Ok(Expr::Cast { expr: Box::new(cond), target: ValueType::Bool, span });
        }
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
            other => {
                // Extensible generic magic operator:
                //   <name arg1, arg2 | arg3, arg4>
                // Rewrites to `__magic_<name>[...]` (handled in src/desugar.rs)
                // or falls back to calling user `define name[...]` / commands.rs!
                let mut args: Vec<CallArg> = Vec::new();
                while self.peek().kind != TokenKind::RAngle && !self.is_eof() {
                    if self.peek().kind == TokenKind::Pipe || self.peek().kind == TokenKind::Comma {
                        self.advance();
                        continue;
                    }
                    let arg_e = self.parse_expr_no_gt()?;
                    args.push(CallArg::Positional(arg_e));
                }
                self.expect(TokenKind::RAngle)?;
                Ok(Expr::BracketCall {
                    callee: Box::new(Expr::Ident(format!("__magic_{other}"), head_span)),
                    args,
                    span,
                })
            }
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


fn attach_attributes_to_stmt(stmt: &mut Stmt, attrs: Vec<Attribute>) {
    match stmt {
        Stmt::VarDecl { attributes, .. } => attributes.extend(attrs),
        Stmt::DefineFn(fn_decl) => fn_decl.attributes.extend(attrs),
        Stmt::ClassDecl { attributes, .. } => attributes.extend(attrs),
        Stmt::EventDecl { attributes, .. } => attributes.extend(attrs),
        _ => {}
    }
}

fn expr_to_assign_target(lhs: Expr, span: Span) -> Result<AssignTarget, SpadeError> {
    match lhs {
        Expr::Ident(name, _) => Ok(AssignTarget::Var(name)),
        Expr::Member { object, field, .. } => Ok(AssignTarget::Field { object: *object, field }),
        Expr::BracketCall { callee, mut args, .. } if args.len() == 1 => match args.remove(0) {
            CallArg::Positional(index) => Ok(AssignTarget::Index { object: *callee, index }),
            CallArg::Named { .. } => Err(SpadeError::parse("Invalid named index on assignment target", span)),
        },
        _ => Err(SpadeError::parse("Invalid assignment target", span)),
    }
}
