#!/usr/bin/env python3
"""
patch_language_and_runner.py — Tailored for SpadeScript v0.1.1:
  - Preserves all existing v0.1.1 features (opcodes 62..=74, ||, px, DicRemove, etc.)
  - Adds Game-Dev QoL Syntax (0b/0x/_, deg, +=/++/??/?./?:/**/|>/match/struct/for..in/repeat/elif/continue/dbg/assert)
  - Adds Negative list indexing, Vector swizzling (.XZ/.XY), String *, Rich List/Dic/Str methods
  - Adds Runtime line:col error spans + SpadeCValue & ss_vm_register_native C-ABI
  - Generates godot_bridge/ SpadeScriptRunner gdext crate (if absent)
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "vm.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_lang_gd"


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


def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


# ---------------------------------------------------------------------------
# 1. Tokens & Lexer
# ---------------------------------------------------------------------------
def patch_tokens_and_lexer() -> None:
    tp = ROOT / "src" / "token.rs"
    ttxt = tp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "PipeGreater" not in ttxt:
        sub_once(
            tp,
            "    Plus, Minus, Star, Slash, Percent,",
            "    Plus, Minus, Star, Slash, Percent, StarStar,\n"
            "    PlusEq, MinusEq, StarEq, SlashEq, PercentEq, PlusPlus, MinusMinus,\n"
            "    Question, QuestionQuestion, QuestionQuestionEq, QuestionDot,\n"
            "    PipeGreater, FatArrow, DotDotDot,",
            "tok_new_ops",
        )

    lp = ROOT / "src" / "lexer.rs"
    ltxt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "PipeGreater" not in ltxt:
        old_ops = """        let kind = match ch {
            '[' => TokenKind::LBracket, ']' => TokenKind::RBracket,
            '{' => TokenKind::LBrace, '}' => TokenKind::RBrace,
            '(' => TokenKind::LParen, ')' => TokenKind::RParen,
            '+' => TokenKind::Plus, '-' => TokenKind::Minus,
            '*' => TokenKind::Star, '/' => TokenKind::Slash, '%' => TokenKind::Percent,
            '|' => if self.current_char() == Some('|') { self.advance(); TokenKind::Or } else { TokenKind::Pipe }, '.' => TokenKind::Dot, ',' => TokenKind::Comma,
            ':' => TokenKind::Colon, ';' => TokenKind::Semi,
            '=' => if self.current_char() == Some('=') { self.advance(); TokenKind::EqEq } else { TokenKind::Eq },
            '!' => if self.current_char() == Some('=') { self.advance(); TokenKind::NotEq } else { TokenKind::Bang },
            '<' => if self.current_char() == Some('=') { self.advance(); TokenKind::LessEq } else { TokenKind::LAngle },
            '>' => if self.current_char() == Some('=') { self.advance(); TokenKind::GreaterEq } else { TokenKind::RAngle },"""

        new_ops = """        let kind = match ch {
            '[' => TokenKind::LBracket, ']' => TokenKind::RBracket,
            '{' => TokenKind::LBrace, '}' => TokenKind::RBrace,
            '(' => TokenKind::LParen, ')' => TokenKind::RParen,
            '+' => match self.current_char() {
                Some('+') => { self.advance(); TokenKind::PlusPlus }
                Some('=') => { self.advance(); TokenKind::PlusEq }
                _ => TokenKind::Plus,
            },
            '-' => match self.current_char() {
                Some('-') => { self.advance(); TokenKind::MinusMinus }
                Some('=') => { self.advance(); TokenKind::MinusEq }
                _ => TokenKind::Minus,
            },
            '*' => match self.current_char() {
                Some('*') => { self.advance(); TokenKind::StarStar }
                Some('=') => { self.advance(); TokenKind::StarEq }
                _ => TokenKind::Star,
            },
            '/' => if self.current_char() == Some('=') { self.advance(); TokenKind::SlashEq } else { TokenKind::Slash },
            '%' => if self.current_char() == Some('=') { self.advance(); TokenKind::PercentEq } else { TokenKind::Percent },
            '|' => match self.current_char() {
                Some('|') => { self.advance(); TokenKind::Or }
                Some('>') => { self.advance(); TokenKind::PipeGreater }
                _ => TokenKind::Pipe,
            },
            '.' => {
                if self.current_char() == Some('.') && self.peek_char(1) == Some('.') {
                    self.advance(); self.advance(); TokenKind::DotDotDot
                } else { TokenKind::Dot }
            }
            '?' => match self.current_char() {
                Some('?') => {
                    self.advance();
                    if self.current_char() == Some('=') { self.advance(); TokenKind::QuestionQuestionEq }
                    else { TokenKind::QuestionQuestion }
                }
                Some('.') => { self.advance(); TokenKind::QuestionDot }
                _ => TokenKind::Question,
            },
            ',' => TokenKind::Comma, ':' => TokenKind::Colon, ';' => TokenKind::Semi,
            '=' => match self.current_char() {
                Some('=') => { self.advance(); TokenKind::EqEq }
                Some('>') => { self.advance(); TokenKind::FatArrow }
                _ => TokenKind::Eq,
            },
            '!' => if self.current_char() == Some('=') { self.advance(); TokenKind::NotEq } else { TokenKind::Bang },
            '<' => if self.current_char() == Some('=') { self.advance(); TokenKind::LessEq } else { TokenKind::LAngle },
            '>' => if self.current_char() == Some('=') { self.advance(); TokenKind::GreaterEq } else { TokenKind::RAngle },"""
        sub_once(lp, old_ops, new_ops, "lex_new_ops")

    ltxt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "to_radians()" not in ltxt:
        pat_num = re.compile(r"    fn lex_number\(&mut self, line: usize, col: usize, offset: usize\) -> Result<Token, SpadeError> \{.*?\n    \}", re.DOTALL)
        new_lex_num = """    fn lex_number(&mut self, line: usize, col: usize, offset: usize) -> Result<Token, SpadeError> {
        if self.current_char() == Some('0') && matches!(self.peek_char(1), Some('x' | 'X' | 'b' | 'B')) {
            self.advance();
            let base_ch = self.advance().unwrap();
            let radix = if base_ch == 'x' || base_ch == 'X' { 16 } else { 2 };
            let mut digits = String::new();
            while let Some(ch) = self.current_char() {
                if ch == '_' { self.advance(); continue; }
                if ch.is_digit(radix) { digits.push(ch); self.advance(); } else { break; }
            }
            let span = Span::new(line, col, offset, self.pos - offset);
            if digits.is_empty() { return Err(SpadeError::lex("Expected digits after radix prefix", span)); }
            let val = i64::from_str_radix(&digits, radix).map_err(|_| SpadeError::lex(format!("Invalid radix-{radix} int '{digits}'"), span))?;
            return Ok(Token::new(TokenKind::Int(val), span));
        }

        let mut is_float = false;
        let mut clean = String::new();
        while let Some(ch) = self.current_char() {
            if ch.is_ascii_digit() {
                clean.push(ch); self.advance();
            } else if ch == '_' && self.peek_char(1).is_some_and(|c| c.is_ascii_digit() || c == '_') {
                self.advance();
            } else if ch == '.' && !is_float && self.peek_char(1).is_some_and(|c| c.is_ascii_digit()) && !self.has_second_dot_after_frac() {
                is_float = true; clean.push('.'); self.advance();
            } else { break; }
        }
        if self.src[self.pos..].starts_with("deg") && !self.peek_char(3).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance(); self.advance(); self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            let val = clean.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid deg literal '{clean}deg'"), span))?;
            return Ok(Token::new(TokenKind::Float(val.to_radians()), span));
        }
        if self.current_char() == Some('m') && self.peek_char(1) == Some('s') && !self.peek_char(2).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance(); self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            let val = clean.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid duration '{clean}ms'"), span))?;
            return Ok(Token::new(TokenKind::Float(val / 1000.0), span));
        }
        if self.current_char() == Some('s') && !self.peek_char(1).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            let val = clean.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid duration '{clean}s'"), span))?;
            return Ok(Token::new(TokenKind::Float(val), span));
        }
        if self.current_char() == Some('p') && self.peek_char(1) == Some('x') && !self.peek_char(2).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance(); self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            if is_float {
                let val = clean.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid px '{clean}px'"), span))?;
                return Ok(Token::new(TokenKind::Float(val), span));
            }
            let val = clean.parse::<i64>().map_err(|_| SpadeError::lex(format!("Invalid px '{clean}px'"), span))?;
            return Ok(Token::new(TokenKind::Int(val), span));
        }
        let span = Span::new(line, col, offset, self.pos - offset);
        if is_float {
            let val = clean.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid float '{clean}'"), span))?;
            Ok(Token::new(TokenKind::Float(val), span))
        } else {
            let val = clean.parse::<i64>().map_err(|_| SpadeError::lex(format!("Invalid int '{clean}'"), span))?;
            Ok(Token::new(TokenKind::Int(val), span))
        }
    }"""
        ltxt, n = pat_num.subn(new_lex_num, ltxt, count=1)
        if n != 1:
            raise RuntimeError("Could not patch lex_number in src/lexer.rs")
        lp.write_text(ltxt, encoding="utf-8")
    print("  [ok]   src/token.rs & src/lexer.rs: 0b/0x, '_', deg, px, ms/s, ||, and new ops")


# ---------------------------------------------------------------------------
# 2. AST & Parser
# ---------------------------------------------------------------------------
def patch_ast_and_parser() -> None:
    ap = ROOT / "src" / "ast.rs"
    atxt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Continue {" not in atxt:
        sub_once(ap, "    Break { span: Span },", "    Break { span: Span },\n    Continue { span: Span },", "ast_continue")
        sub_once(
            ap,
            "    Loop { count: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },",
            "    Loop { count: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },\n"
            "    ForIn { var_name: String, iterable: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },\n"
            "    UnpackVarDecl { visibility: Visibility, locked: bool, names: Vec<String>, init: Expr, span: Span },\n"
            "    Assert { cond: Expr, msg: Option<Expr>, span: Span },",
            "ast_forin_unpack_assert",
        )
        sub_once(
            ap,
            "pub enum BinaryOp { Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or }",
            "pub enum BinaryOp { Add, Sub, Mul, Div, Mod, Pow, In, NotIn, Eq, Neq, Lt, Gt, Lte, Gte, And, Or }",
            "ast_binop",
        )
        sub_once(
            ap,
            "    Member { object: Box<Expr>, field: String, span: Span },",
            "    Member { object: Box<Expr>, field: String, span: Span },\n"
            "    SafeMember { object: Box<Expr>, field: String, span: Span },\n"
            "    Ternary { cond: Box<Expr>, then_expr: Box<Expr>, else_expr: Box<Expr>, span: Span },\n"
            "    NullCoalesce { left: Box<Expr>, right: Box<Expr>, span: Span },\n"
            "    Match { scrutinee: Box<Expr>, arms: Vec<(Option<Expr>, Expr)>, span: Span },\n"
            "    Dbg { expr: Box<Expr>, span: Span },",
            "ast_expr_new",
        )
        atxt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")
        atxt = atxt.replace(
            "| Expr::Member { span: s, .. }",
            "| Expr::Member { span: s, .. } | Expr::SafeMember { span: s, .. } | Expr::Ternary { span: s, .. } | Expr::NullCoalesce { span: s, .. } | Expr::Match { span: s, .. } | Expr::Dbg { span: s, .. }",
        )
        ap.write_text(atxt, encoding="utf-8")

    pp = ROOT / "src" / "parser.rs"
    ptxt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "parse_block_or_single_stmt" not in ptxt:
        # 1) parse_block_or_single_stmt
        sub_once(
            pp,
            "    fn parse_block(&mut self) -> Result<Vec<Stmt>, SpadeError> {",
            """    fn parse_block_or_single_stmt(&mut self) -> Result<Vec<Stmt>, SpadeError> {
        if self.peek().kind == TokenKind::LBrace {
            self.parse_block()
        } else {
            Ok(vec![self.parse_stmt()?])
        }
    }

    fn parse_block(&mut self) -> Result<Vec<Stmt>, SpadeError> {""",
            "parser_block_or_single",
        )

        # 2) repeat, for..in, continue, struct, assert in parse_stmt_inner
        sub_once(
            pp,
            "            TokenKind::Loop => self.parse_loop(span),",
            """            TokenKind::Loop => self.parse_loop(span),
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
            }""",
            "parser_new_stmts",
        )

        # 3) Compound assignments, ++, --, ??=
        sub_once(
            pp,
            "                let lhs = self.parse_expr_opts(false, true)?;\n                if self.peek().kind == TokenKind::Eq {",
            """                let lhs = self.parse_expr_opts(false, true)?;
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
                if self.peek().kind == TokenKind::Eq {""",
            "parser_compound_assign",
        )

        # 4) Tuple/Array unpacking: var [x, y, z] = expr;
        sub_once(
            pp,
            "    fn parse_var_decl(&mut self, visibility: Visibility, locked: bool, span: Span) -> Result<Stmt, SpadeError> {\n        let (name, _) = self.expect_ident()?;",
            """    fn parse_var_decl(&mut self, visibility: Visibility, locked: bool, span: Span) -> Result<Stmt, SpadeError> {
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
        let (name, _) = self.expect_ident()?;""",
            "parser_unpack_var",
        )

        # 5) Scoped single-statement guard clauses & elif ONLY in parse_if / parse_while / parse_loop
        sub_once(
            pp,
            """    fn parse_if(&mut self, span: Span) -> Result<Stmt, SpadeError> {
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
    }""",
            """    fn parse_if(&mut self, span: Span) -> Result<Stmt, SpadeError> {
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
    }""",
            "parser_if_elif_guard",
        )

        # 6) parse_struct_decl right before parse_get_import
        sub_once(
            pp,
            "    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {",
            """    fn parse_struct_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {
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

    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {""",
            "parser_struct_decl",
        )

        # 7) Expression upgrades: pipe |>, ternary ? :, ?? null-coalesce, chained comparisons + in/not in, ** power, ?. safe member, match, dbg
        sub_once(
            pp,
            "    fn parse_expr_opts(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> { self.parse_or(allow_single_eq, allow_gt) }",
            """    fn parse_expr_opts(&mut self, allow_single_eq: bool, allow_gt: bool) -> Result<Expr, SpadeError> {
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
    }""",
            "parser_pipe_ternary_nullcoal",
        )

        old_cmp = """    fn parse_comparison(&mut self, allow_gt: bool) -> Result<Expr, SpadeError> {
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
    }"""
        new_cmp = """    fn parse_comparison(&mut self, allow_gt: bool) -> Result<Expr, SpadeError> {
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
    }"""
        sub_once(pp, old_cmp, new_cmp, "parser_chained_cmp_in")

        sub_once(
            pp,
            """    fn parse_factor(&mut self) -> Result<Expr, SpadeError> {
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
    }""",
            """    fn parse_factor(&mut self) -> Result<Expr, SpadeError> {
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
    }""",
            "parser_pow_fn",
        )

        # SafeMember `?.` in parse_postfix (matching v0.1.1's expect_key_ident)
        sub_once(
            pp,
            """                TokenKind::Dot => {
                    let span = self.advance().span;
                    let (field, _) = self.expect_key_ident()?;
                    expr = Expr::Member { object: Box::new(expr), field, span };
                }""",
            """                TokenKind::Dot => {
                    let span = self.advance().span;
                    let (field, _) = self.expect_key_ident()?;
                    expr = Expr::Member { object: Box::new(expr), field, span };
                }
                TokenKind::QuestionDot => {
                    let span = self.advance().span;
                    let (field, _) = self.expect_key_ident()?;
                    expr = Expr::SafeMember { object: Box::new(expr), field, span };
                }""",
            "parser_safemember",
        )

        # match & dbg in parse_primary
        sub_once(
            pp,
            "            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }",
            """            TokenKind::Ident(ref s) if s == "dbg" && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::LBracket) => {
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
            TokenKind::Ident(s) => { self.advance(); Ok(Expr::Ident(s, tok.span)) }""",
            "parser_dbg_match",
        )

        pp.write_text(
            pp.read_text(encoding="utf-8")
            + """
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
""",
            encoding="utf-8",
        )
    print("  [ok]   src/ast.rs & src/parser.rs: QoL expressions, for..in, repeat, match, struct, ?., ??, |>")


# ---------------------------------------------------------------------------
# 3. Bytecode (Opcodes 75..=80) & Compiler
# ---------------------------------------------------------------------------
def patch_bytecode_and_compiler() -> None:
    bp = ROOT / "src" / "bytecode.rs"
    btxt = bp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "GetFieldSafe" not in btxt:
        sub_once(
            bp,
            "    Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,",
            "    Add, Sub, Mul, Div, Mod, Pow, In, NotIn, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,\n"
            "    GetFieldSafe(String), Assert, Dbg { line: usize, col: usize },",
            "bc_new_ops",
        )
        sub_once(
            bp,
            "        OpCode::AttachBlock { ev_idx } => { buf.push(74); write_u64(*ev_idx as u64, buf); }",
            "        OpCode::AttachBlock { ev_idx } => { buf.push(74); write_u64(*ev_idx as u64, buf); }\n"
            "        OpCode::Pow => buf.push(75), OpCode::In => buf.push(76), OpCode::NotIn => buf.push(77),\n"
            "        OpCode::GetFieldSafe(s) => { buf.push(78); write_str(s, buf); }\n"
            "        OpCode::Assert => buf.push(79),\n"
            "        OpCode::Dbg { line, col } => { buf.push(80); write_u64(*line as u64, buf); write_u64(*col as u64, buf); }",
            "bc_w_new",
        )
        sub_once(
            bp,
            "        74 => OpCode::AttachBlock { ev_idx: r.read_usize()? },",
            "        74 => OpCode::AttachBlock { ev_idx: r.read_usize()? },\n"
            "        75 => OpCode::Pow, 76 => OpCode::In, 77 => OpCode::NotIn,\n"
            "        78 => OpCode::GetFieldSafe(r.read_str()?),\n"
            "        79 => OpCode::Assert,\n"
            "        80 => OpCode::Dbg { line: r.read_usize()?, col: r.read_usize()? },",
            "bc_r_new",
        )

    cp = ROOT / "src" / "compiler.rs"
    ctxt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Stmt::ForIn" not in ctxt:
        sub_once(
            cp,
            "struct LoopContext { break_jumps: Vec<usize>, scope_depth: usize }",
            "struct LoopContext { break_jumps: Vec<usize>, continue_jumps: Vec<usize>, scope_depth: usize }",
            "comp_loop_ctx",
        )
        ctxt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
        ctxt = ctxt.replace(
            "LoopContext { break_jumps: Vec::new(), scope_depth:",
            "LoopContext { break_jumps: Vec::new(), continue_jumps: Vec::new(), scope_depth:",
        )
        ctxt = ctxt.replace(
            "                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);\n"
            "                let after_loop = chunk.code.len();\n"
            "                chunk.patch_jump(exit_jump, after_loop);\n"
            "                for bj in self.loop_stack.pop().unwrap().break_jumps { chunk.patch_jump(bj, after_loop); }",
            "                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);\n"
            "                let after_loop = chunk.code.len();\n"
            "                chunk.patch_jump(exit_jump, after_loop);\n"
            "                let lctx = self.loop_stack.pop().unwrap();\n"
            "                for cj in lctx.continue_jumps { chunk.patch_jump(cj, loop_start); }\n"
            "                for bj in lctx.break_jumps { chunk.patch_jump(bj, after_loop); }",
        )
        cp.write_text(ctxt, encoding="utf-8")

        sub_once(
            cp,
            "            Stmt::Break { span } => {",
            """            Stmt::Continue { span } => {
                let Some(ctx) = self.loop_stack.last() else { return Err(SpadeError::compile("'continue' outside loop", Some(*span))); };
                for _ in 0..self.current_scope_depth.saturating_sub(ctx.scope_depth) { chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
                let jmp = chunk.emit(OpCode::Jump(0), span.line, span.col);
                self.loop_stack.last_mut().unwrap().continue_jumps.push(jmp);
            }
            Stmt::ForIn { var_name, iterable, body, label, span } => {
                let id = self.next_site_id; self.next_site_id += 1;
                let lst_var = format!("__for_list_{id}");
                let idx_var = format!("__for_idx_{id}");
                let len_var = format!("__for_len_{id}");
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                self.compile_expr(iterable, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: lst_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let z = chunk.add_const(Constant::Int(0));
                chunk.emit(OpCode::LoadConst(z), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: idx_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                chunk.emit(OpCode::LoadVar("len".into()), span.line, span.col);
                chunk.emit(OpCode::LoadVar(lst_var.clone()), span.line, span.col);
                chunk.emit(OpCode::Call1, span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: len_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);

                let loop_start = chunk.code.len();
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                chunk.emit(OpCode::LoadVar(len_var), span.line, span.col);
                chunk.emit(OpCode::Lt, span.line, span.col);
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), continue_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                chunk.emit(OpCode::PushBlockScope { label: label.clone() }, span.line, span.col);
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                chunk.emit(OpCode::LoadVar(lst_var), span.line, span.col);
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                chunk.emit(OpCode::Call1, span.line, span.col);
                if self.in_fast_fn && self.labeled_depth == 0 {
                    let vslot = self.next_local_slot; self.next_local_slot += 1;
                    self.local_scopes.last_mut().unwrap().insert(var_name.clone(), vslot);
                    chunk.emit(OpCode::DeclareLocal { slot: vslot, locked: false, forced_type: None }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::DeclareVar { name: var_name.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                }
                self.compile_stmt_list(body, chunk)?;
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);

                let cont_ip = chunk.code.len();
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                let one = chunk.add_const(Constant::Int(1));
                chunk.emit(OpCode::LoadConst(one), span.line, span.col);
                chunk.emit(OpCode::Add, span.line, span.col);
                chunk.emit(OpCode::StoreVar(idx_var), span.line, span.col);
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);

                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                let lctx = self.loop_stack.pop().unwrap();
                for cj in lctx.continue_jumps { chunk.patch_jump(cj, cont_ip); }
                for bj in lctx.break_jumps { chunk.patch_jump(bj, after_loop); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
            }
            Stmt::UnpackVarDecl { visibility, locked, names, init, span } => {
                let id = self.next_site_id; self.next_site_id += 1;
                let tmp_var = format!("__unpack_{id}");
                self.compile_expr(init, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: tmp_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                for (i, n) in names.iter().enumerate() {
                    chunk.emit(OpCode::LoadVar(tmp_var.clone()), span.line, span.col);
                    let ic = chunk.add_const(Constant::Int(i as i64));
                    chunk.emit(OpCode::LoadConst(ic), span.line, span.col);
                    chunk.emit(OpCode::Call1, span.line, span.col);
                    if self.in_fast_fn && self.labeled_depth == 0 && *visibility == Visibility::Default {
                        let slot = self.next_local_slot; self.next_local_slot += 1;
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(n.clone(), slot); }
                        chunk.emit(OpCode::DeclareLocal { slot, locked: *locked, forced_type: None }, span.line, span.col);
                    } else {
                        chunk.emit(OpCode::DeclareVar { name: n.clone(), visibility: *visibility, locked: *locked, forced_type: None }, span.line, span.col);
                    }
                }
            }
            Stmt::Assert { cond, msg, span } => {
                self.compile_expr(cond, chunk)?;
                match msg {
                    Some(m) => self.compile_expr(m, chunk)?,
                    None => { let mc = chunk.add_const(Constant::Str("Assertion failed".into())); chunk.emit(OpCode::LoadConst(mc), span.line, span.col); }
                }
                chunk.emit(OpCode::Assert, span.line, span.col);
            }
            Stmt::Break { span } => {""",
            "comp_new_stmts",
        )

        sub_once(
            cp,
            "                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte,\n                    BinaryOp::And | BinaryOp::Or => unreachable!(),",
            "                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte,\n                    BinaryOp::Pow => OpCode::Pow, BinaryOp::In => OpCode::In, BinaryOp::NotIn => OpCode::NotIn,\n                    BinaryOp::And | BinaryOp::Or => unreachable!(),",
            "comp_binop_new",
        )

        sub_once(
            cp,
            "            Expr::Member { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetField(field.clone()), span.line, span.col); }",
            """            Expr::Member { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetField(field.clone()), span.line, span.col); }
            Expr::SafeMember { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetFieldSafe(field.clone()), span.line, span.col); }
            Expr::Dbg { expr, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Dbg { line: span.line, col: span.col }, span.line, span.col); }
            Expr::Ternary { cond, then_expr, else_expr, .. } => {
                self.compile_expr(cond, chunk)?;
                let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                self.compile_expr(then_expr, chunk)?;
                let je = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(jf, chunk.code.len());
                self.compile_expr(else_expr, chunk)?;
                chunk.patch_jump(je, chunk.code.len());
            }
            Expr::NullCoalesce { left, right, .. } => {
                self.compile_expr(left, chunk)?;
                let tid = self.next_site_id; self.next_site_id += 1;
                let tv = format!("__nc_{tid}");
                chunk.emit(OpCode::DeclareVar { name: tv.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                chunk.emit(OpCode::LoadVar(tv.clone()), span.line, span.col);
                let nc = chunk.add_const(Constant::Null);
                chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                chunk.emit(OpCode::Neq, span.line, span.col);
                let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadVar(tv), span.line, span.col);
                let je = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(jf, chunk.code.len());
                self.compile_expr(right, chunk)?;
                chunk.patch_jump(je, chunk.code.len());
            }
            Expr::Match { scrutinee, arms, .. } => {
                let tid = self.next_site_id; self.next_site_id += 1;
                let mv = format!("__match_{tid}");
                self.compile_expr(scrutinee, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: mv.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let mut end_jumps = Vec::new();
                let mut matched_default = false;
                for (pat_opt, val_expr) in arms {
                    if let Some(pat) = pat_opt {
                        chunk.emit(OpCode::LoadVar(mv.clone()), span.line, span.col);
                        self.compile_expr(pat, chunk)?;
                        chunk.emit(OpCode::Eq, span.line, span.col);
                        let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                        self.compile_expr(val_expr, chunk)?;
                        end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                        chunk.patch_jump(jf, chunk.code.len());
                    } else {
                        self.compile_expr(val_expr, chunk)?;
                        end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                        matched_default = true;
                    }
                }
                if !matched_default {
                    let nc = chunk.add_const(Constant::Null);
                    chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }""",
            "comp_expr_new",
        )
    print("  [ok]   src/bytecode.rs (opcodes 75..=80) & src/compiler.rs")


def patch_codegen_c_ops() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    if not cg.is_file():
        return
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "BinaryOp::Pow" not in txt:
        txt = txt.replace(
            'BinaryOp::Mod => format!("ss_mod({l}, {r})"),',
            'BinaryOp::Mod => format!("ss_mod({l}, {r})"),\n                    BinaryOp::Pow | BinaryOp::In | BinaryOp::NotIn => return Err(SpadeError::compile("Native AOT fallback", None)),',
            1,
        )
        cg.write_text(txt, encoding="utf-8")
        print("  [ok]   src/codegen_c.rs: added Pow/In/NotIn fallback arms")


# ---------------------------------------------------------------------------
# 4. Stdlib & VM Upgrades
# ---------------------------------------------------------------------------
def patch_vm_and_stdlib() -> None:
    sp = ROOT / "src" / "stdlib.rs"
    stxt = sp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ListContains" not in stxt:
        sub_once(
            sp,
            "    ListAdd, ListPop, ListRemove, ListClear, ListSort,",
            "    ListAdd, ListPop, ListRemove, ListClear, ListSort, ListContains,",
            "stdlib_list_contains",
        )
        sub_once(
            sp,
            "    DicKeys, DicHas, Dic1BasedGet, DicAdd, DicRemove, DicOverwrite, DicOrder,",
            "    DicKeys, DicHas, DicValues, Dic1BasedGet, DicAdd, DicRemove, DicOverwrite, DicOrder,",
            "stdlib_dic_values",
        )
        sub_once(
            sp,
            "    StrUpper, StrLower, StrSplit, StrTrim,",
            "    StrUpper, StrLower, StrSplit, StrTrim, StrContains, StrReplace, StrToInt, StrToFloat,",
            "stdlib_str_methods",
        )

    vp = ROOT / "src" / "vm.rs"
    vtxt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "NativeCallable" not in vtxt:
        # 1) HostIo native hook
        sub_once(
            vp,
            "    fn query_mouse(&self, _axis: &str) -> i64 { 0 }\n}",
            "    fn query_mouse(&self, _axis: &str) -> i64 { 0 }\n"
            "    fn has_native(&self) -> bool { false }\n"
            "    fn call_native(&mut self, _name: &str, _args: &[Value]) -> Option<Result<Value, SpadeError>> { None }\n}",
            "vm_host_native",
        )

        # 2) Value::NativeCallable & NativeNamespace (preserving Range(i64, i64))
        sub_once(
            vp,
            "    BoundMethod(Rc<(Value, MethodTarget)>), Task(TaskHandle), Range(i64, i64),\n}",
            "    BoundMethod(Rc<(Value, MethodTarget)>), Task(TaskHandle), Range(i64, i64),\n"
            "    NativeCallable(Rc<String>), NativeNamespace(Rc<String>),\n}",
            "vm_value_native",
        )
        vtxt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
        vtxt = vtxt.replace(
            'Value::Task(_) => "task", Value::Range(_, _) => "range",',
            'Value::Task(_) => "task", Value::Range(_, _) => "range", Value::NativeCallable(_) => "native_fn", Value::NativeNamespace(_) => "native_ns",',
        ).replace(
            'Value::Task(_) => "<branch task>".into(),\n            Value::Range(a, b) => format!("<from {a} to {b}>"),',
            'Value::Task(_) => "<branch task>".into(),\n            Value::Range(a, b) => format!("<from {a} to {b}>"),\n            Value::NativeCallable(n) => format!("<native {n}>"),\n            Value::NativeNamespace(n) => format!("<ns {n}>"),',
        )
        vp.write_text(vtxt, encoding="utf-8")

        # 3) Negative list indexing inside ListData
        sub_once(
            vp,
            """    #[inline]
    pub fn get_checked(&self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                Ok(Value::Int(v[idx as usize]))
            }
            ListData::Mixed(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                Ok(v[idx as usize].clone())
            }
        }
    }""",
            """    #[inline]
    pub fn resolve_idx(len: usize, idx: i64) -> Result<usize, SpadeError> {
        let r = if idx < 0 { (len as i64) + idx } else { idx };
        if r < 0 || (r as usize) >= len {
            return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
        }
        Ok(r as usize)
    }

    #[inline]
    pub fn get_checked(&self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => Ok(Value::Int(v[Self::resolve_idx(v.len(), idx)?])),
            ListData::Mixed(v) => Ok(v[Self::resolve_idx(v.len(), idx)?].clone()),
        }
    }""",
            "vm_neg_list_get",
        )
        sub_once(
            vp,
            """    #[inline]
    pub fn set_checked(&mut self, idx: i64, val: Value) -> Result<(), SpadeError> {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                v[idx as usize] = x;
                Ok(())
            }
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                this.set_checked(idx, non_int)
            }
            (ListData::Mixed(v), val) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                v[idx as usize] = val;
                Ok(())
            }
        }
    }""",
            """    #[inline]
    pub fn set_checked(&mut self, idx: i64, val: Value) -> Result<(), SpadeError> {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => {
                let u = Self::resolve_idx(v.len(), idx)?;
                v[u] = x;
                Ok(())
            }
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                this.set_checked(idx, non_int)
            }
            (ListData::Mixed(v), val) => {
                let u = Self::resolve_idx(v.len(), idx)?;
                v[u] = val;
                Ok(())
            }
        }
    }""",
            "vm_neg_list_set",
        )

        # 4) Runtime source_map Span attachment
        sub_once(
            vp,
            "            if let Err(err) = loop_res {",
            """            if let Err(mut err) = loop_res {
                if err.span.is_none()
                    && let Some(sp) = chunk.source_map.get(ip.saturating_sub(1))
                    && sp.line > 0
                {
                    err.span = Some(crate::span::Span::new(sp.line, sp.col, 0, 1));
                }""",
            "vm_runtime_span",
        )

        # 5) String multiplication & List + List
        sub_once(
            vp,
            """                        OpCode::Mul => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Int(x.checked_mul(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?)),
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_mul, |x, y| x * y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },""",
            """                        OpCode::Mul => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Int(x.checked_mul(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?)),
                            (Some(Value::Int(n)), Some(Value::Str(s))) | (Some(Value::Str(s)), Some(Value::Int(n))) => {
                                self.stack.push(Value::Str(Rc::new(s.repeat(n.max(0) as usize))));
                            }
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_mul, |x, y| x * y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },""",
            "vm_str_mul",
        )
        sub_once(
            vp,
            '            (Value::Str(x), o) => Value::Str(Rc::new(format!("{x}{}", o.to_spade_string()))),',
            '            (Value::Str(x), o) => Value::Str(Rc::new(format!("{x}{}", o.to_spade_string()))),\n'
            '            (Value::List(a), Value::List(b)) => {\n'
            '                let mut combined = a.borrow().to_vec_cloned();\n'
            '                combined.extend(b.borrow().to_vec_cloned());\n'
            '                Value::List(Rc::new(RefCell::new(ListData::from_values(combined))))\n'
            '            }',
            "vm_list_concat",
        )

        # 6) New cold ops (75..=80)
        sub_once(
            vp,
            "            OpCode::Import(m) => self.exec_import(m, None)?,",
            """            OpCode::Pow => {
                let b = self.pop_val()?; let a = self.pop_val()?;
                let res = match (a, b) {
                    (Value::Int(x), Value::Int(y)) if y >= 0 => Value::Int(x.saturating_pow(y as u32)),
                    (x, y) => Value::Float(as_float(&x)?.powf(as_float(&y)?)),
                };
                self.stack.push(res);
            }
            OpCode::In | OpCode::NotIn => {
                let col = self.pop_val()?; let item = self.pop_val()?;
                let found = match col {
                    Value::List(l) => l.borrow().find_pos_eq(&item).is_some(),
                    Value::Dic(d) => { let k = item.to_spade_string(); d.borrow().iter().any(|(dk, _)| dk == &k) }
                    Value::Str(s) => s.contains(&item.to_spade_string()),
                    other => return Err(SpadeError::runtime(format!("'in' not supported for {}", other.type_name()))),
                };
                self.stack.push(Value::Bool(if matches!(op, OpCode::NotIn) { !found } else { found }));
            }
            OpCode::GetFieldSafe(field) => {
                let obj = self.pop_val()?;
                if matches!(obj, Value::Null) { self.stack.push(Value::Null); }
                else { let v = self.get_field(obj, field)?; self.stack.push(v); }
            }
            OpCode::Assert => {
                let msg = self.pop_val()?.to_spade_string();
                let cond = self.pop_val()?;
                if !cond.is_truthy() { return Err(SpadeError::runtime(format!("Assertion failed: {msg}"))); }
            }
            OpCode::Dbg { line, col } => {
                let val = self.pop_val()?;
                let msg = format!("[line {line}:{col}] dbg = {}", val.to_spade_string());
                self.record_output(&msg);
                self.stack.push(val);
            }
            OpCode::Import(m) => self.exec_import(m, None)?,""",
            "vm_cold_new_ops",
        )

        # 7) Native hooks in resolve_var, get_field (swizzling + .Count + Str methods), invoke_value, invoke_builtin
        sub_once(
            vp,
            '        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }',
            '        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }\n'
            '        if self.host.get().has_native() {\n'
            '            if name.starts_with("__native_") { return Ok(Value::NativeCallable(Rc::new(name.to_string()))); }\n'
            '            if name == "GD" || name == "Godot" { return Ok(Value::NativeNamespace(Rc::new(name.to_string()))); }\n'
            '        }',
            "vm_resolve_native",
        )

        sub_once(
            vp,
            '            Value::List(_) => {',
            """            Value::NativeNamespace(ns) => Ok(Value::NativeCallable(Rc::new(format!("{ns}.{field}")))),
            Value::List(ref list_rc) => {
                if matches!(field, "Count" | "count") {
                    return Ok(Value::Int(list_rc.borrow().len() as i64));
                }
                if field.len() >= 2 && field.len() <= 3 && field.chars().all(|c| matches!(c, 'x' | 'y' | 'z' | 'X' | 'Y' | 'Z')) {
                    let ld = list_rc.borrow();
                    let mut out = Vec::with_capacity(field.len());
                    for ch in field.chars() {
                        let idx = match ch { 'x' | 'X' => 0, 'y' | 'Y' => 1, _ => 2 };
                        out.push(ld.get_checked(idx)?);
                    }
                    return Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(out)))));
                }""",
            "vm_swizzle_and_count",
        )

        vtxt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
        vtxt = vtxt.replace(
            '"add" | "append" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,',
            '"add" | "append" | "Add" | "Append" | "Push" | "push" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,\n                    "Contains" | "contains" => BuiltinKind::ListContains,\n                    "RemoveAt" | "remove_at" => BuiltinKind::ListRemove,\n                    "Sort" => BuiltinKind::ListSort, "Clear" => BuiltinKind::ListClear, "Len" => BuiltinKind::Len,',
        ).replace(
            '"keys" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicKeys))))),',
            '"keys" | "Keys" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicKeys))))),\n'
            '                "values" | "Values" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicValues))))),\n'
            '                "remove" | "Remove" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicRemove))))),\n'
            '                "ContainsKey" | "contains_key" | "Has" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::DicHas))))),\n'
            '                "Count" | "count" => Ok(Value::Int(d.borrow().len() as i64)),',
        )
        vp.write_text(vtxt, encoding="utf-8")

        sub_once(
            vp,
            "            other => Err(SpadeError::runtime(format!(\"Cannot access member '{field}' on {}\", other.type_name()))),",
            """            Value::Str(ref s) => match field {
                "Count" | "count" => Ok(Value::Int(s.chars().count() as i64)),
                "Len" | "len" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::Len))))),
                "Split" | "split" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrSplit))))),
                "Trim" | "trim" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrTrim))))),
                "Contains" | "contains" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrContains))))),
                "Replace" | "replace" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrReplace))))),
                "ToInt" | "to_int" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrToInt))))),
                "ToFloat" | "to_float" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrToFloat))))),
                "Upper" | "upper" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrUpper))))),
                "Lower" | "lower" => Ok(Value::BoundMethod(Rc::new((obj.clone(), MethodTarget::Builtin(BuiltinKind::StrLower))))),
                _ => Err(SpadeError::runtime(format!("Str has no method '{field}'"))),
            },
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),""",
            "vm_str_methods",
        )

        sub_once(
            vp,
            "            Value::Builtin(kind) => {",
            """            Value::NativeCallable(cname) => {
                if let Some(res) = self.host.get_mut().call_native(&cname, &pos_args) {
                    let v = res?;
                    self.stack.push(v);
                    Ok(())
                } else {
                    Err(SpadeError::runtime(format!("Native function '{cname}' has no registered host handler")))
                }
            }
            Value::Builtin(kind) => {""",
            "vm_invoke_native",
        )

        sub_once(
            vp,
            "            BuiltinKind::ListSort => {",
            """            BuiltinKind::ListContains => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let target = args.first().cloned().unwrap_or(Value::Null);
                Ok(Value::Bool(list.borrow().find_pos_eq(&target).is_some()))
            }
            BuiltinKind::DicValues => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(dic.borrow().iter().map(|(_, v)| v.clone()).collect())))))
            }
            BuiltinKind::StrContains => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let sub = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(s.contains(&sub)))
            }
            BuiltinKind::StrReplace => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let old = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let new_s = args.get(1).map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Str(Rc::new(s.replace(&old, &new_s))))
            }
            BuiltinKind::StrToInt => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let v = s.trim().parse::<i64>().map_err(|_| SpadeError::runtime(format!("Cannot parse '{s}' as int")))?;
                Ok(Value::Int(v))
            }
            BuiltinKind::StrToFloat => {
                let s = receiver.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
                let v = s.trim().parse::<f64>().map_err(|_| SpadeError::runtime(format!("Cannot parse '{s}' as float")))?;
                Ok(Value::Float(v))
            }
            BuiltinKind::ListSort => {""",
            "vm_rich_builtin_arms",
        )

        # Update StrUpper/Lower/Trim/Split to honor receiver when called as str.Trim[] / str.Split[...]
        vtxt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
        vtxt = vtxt.replace(
            'BuiltinKind::StrUpper => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase()))),',
            'BuiltinKind::StrUpper => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase()))),',
        ).replace(
            'BuiltinKind::StrLower => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase()))),',
            'BuiltinKind::StrLower => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase()))),',
        ).replace(
            'BuiltinKind::StrTrim => Ok(Value::Str(Rc::new(args.first().map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string()))),',
            'BuiltinKind::StrTrim => Ok(Value::Str(Rc::new(receiver.as_ref().or_else(|| args.first()).map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string()))),',
        ).replace(
            """            BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());""",
            """            BuiltinKind::StrSplit => {
                let (s, sep) = if let Some(rec) = receiver {
                    (rec.to_spade_string(), args.first().map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string()))
                } else {
                    (args.first().map(|v| v.to_spade_string()).unwrap_or_default(), args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string()))
                };""",
        )
        vp.write_text(vtxt, encoding="utf-8")
    print("  [ok]   src/stdlib.rs & src/vm.rs: swizzling, neg list index, spans, rich methods, native hooks")


# ---------------------------------------------------------------------------
# 5. C-ABI SpadeCValue + ss_vm_register_native
# ---------------------------------------------------------------------------
def patch_ffi_and_header() -> None:
    fp = ROOT / "src" / "ffi.rs"
    if not fp.is_file():
        return
    ftxt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ss_vm_register_native" not in ftxt:
        cvalue_defs = """
#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SpadeCTag {
    Null = 0, Int = 1, Float = 2, Bool = 3, Str = 4, Vec2 = 5, Vec3 = 6, Ptr = 7,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub union SpadeCUnion {
    pub i: i64, pub f: f64, pub b: bool, pub s: *const c_char, pub vec: [f64; 3], pub handle: u64,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct SpadeCValue { pub tag: u8, pub val: SpadeCUnion }

impl Default for SpadeCValue {
    fn default() -> Self { Self { tag: 0, val: SpadeCUnion { i: 0 } } }
}

pub type SpadeNativeFn = extern "C" fn(user_data: *mut c_void, name: *const c_char, args: *const SpadeCValue, argc: usize) -> SpadeCValue;
"""
        sub_once(fp, "use std::rc::Rc;", "use std::rc::Rc;\nuse crate::vm::ListData;\n" + cvalue_defs, "ffi_cvalue_defs")
        sub_once(
            fp,
            "struct FfiHostIo {\n    cb: SpadeHostCallbacks,\n}",
            "struct FfiHostIo {\n    cb: SpadeHostCallbacks,\n    native_fn: Option<SpadeNativeFn>,\n    native_ud: *mut c_void,\n}",
            "ffi_host_fields",
        )
        ftxt = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
        ftxt = ftxt.replace(
            "FfiHostIo { cb: SpadeHostCallbacks::default() }",
            "FfiHostIo { cb: SpadeHostCallbacks::default(), native_fn: None, native_ud: ptr::null_mut() }",
        )
        fp.write_text(ftxt, encoding="utf-8")

        sub_once(
            fp,
            "    fn query_mouse(&self, axis: &str) -> i64 {",
            """    fn has_native(&self) -> bool { self.native_fn.is_some() }

    fn call_native(&mut self, name: &str, args: &[Value]) -> Option<Result<Value, crate::span::SpadeError>> {
        let nf = self.native_fn?;
        let Ok(cname) = CString::new(name) else { return Some(Err(crate::span::SpadeError::runtime("Invalid native fn name"))); };
        let mut keep_strs: Vec<CString> = Vec::new();
        let mut cargs: Vec<SpadeCValue> = Vec::with_capacity(args.len());
        for a in args {
            let cv = match a {
                Value::Null => SpadeCValue::default(),
                Value::Int(i) => SpadeCValue { tag: SpadeCTag::Int as u8, val: SpadeCUnion { i: *i } },
                Value::Float(f) => SpadeCValue { tag: SpadeCTag::Float as u8, val: SpadeCUnion { f: *f } },
                Value::Bool(b) => SpadeCValue { tag: SpadeCTag::Bool as u8, val: SpadeCUnion { b: *b } },
                Value::Str(s) => {
                    let cs = CString::new(s.replace('\\0', "")).unwrap_or_default();
                    let ptr = cs.as_ptr(); keep_strs.push(cs);
                    SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                }
                Value::List(l) => {
                    let ld = l.borrow();
                    if ld.len() == 2 {
                        let x = match ld.get_checked(0) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                        let y = match ld.get_checked(1) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                        SpadeCValue { tag: SpadeCTag::Vec2 as u8, val: SpadeCUnion { vec: [x, y, 0.0] } }
                    } else if ld.len() == 3 {
                        let x = match ld.get_checked(0) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                        let y = match ld.get_checked(1) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                        let z = match ld.get_checked(2) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                        SpadeCValue { tag: SpadeCTag::Vec3 as u8, val: SpadeCUnion { vec: [x, y, z] } }
                    } else {
                        let cs = CString::new(a.to_spade_string().replace('\\0', "")).unwrap_or_default();
                        let ptr = cs.as_ptr(); keep_strs.push(cs);
                        SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                    }
                }
                other => {
                    let cs = CString::new(other.to_spade_string().replace('\\0', "")).unwrap_or_default();
                    let ptr = cs.as_ptr(); keep_strs.push(cs);
                    SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                }
            };
            cargs.push(cv);
        }
        let ret = nf(self.native_ud, cname.as_ptr(), cargs.as_ptr(), cargs.len());
        drop(keep_strs);
        let out = unsafe {
            match ret.tag {
                1 => Value::Int(ret.val.i),
                2 => Value::Float(ret.val.f),
                3 => Value::Bool(ret.val.b),
                4 => Value::Str(Rc::new(cstr_to_string(ret.val.s).unwrap_or_default())),
                5 => Value::List(Rc::new(std::cell::RefCell::new(ListData::Mixed(vec![Value::Float(ret.val.vec[0]), Value::Float(ret.val.vec[1])])))),
                6 => Value::List(Rc::new(std::cell::RefCell::new(ListData::Mixed(vec![Value::Float(ret.val.vec[0]), Value::Float(ret.val.vec[1]), Value::Float(ret.val.vec[2])])))),
                7 => Value::Int(ret.val.handle as i64),
                _ => Value::Null,
            }
        };
        Some(Ok(out))
    }

    fn query_mouse(&self, axis: &str) -> i64 {""",
            "ffi_call_native_impl",
        )

        fp.write_text(
            fp.read_text(encoding="utf-8")
            + """

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_register_native(vm: *mut SpadeVmHandle, fn_ptr: Option<SpadeNativeFn>, user_data: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if let Some(h) = unsafe { vm.as_mut() } {
            let host = h.vm.host_mut();
            host.native_fn = fn_ptr;
            host.native_ud = user_data;
        }
    }));
}
""",
            encoding="utf-8",
        )
        print("  [ok]   src/ffi.rs: added SpadeCValue + ss_vm_register_native")

    hp = ROOT / "include" / "spadescript.h"
    if hp.is_file():
        htxt = hp.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "ss_vm_register_native" not in htxt:
            c_header_add = """
typedef enum {
    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,
    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7
} SpadeCTag;

typedef struct SpadeCValue {
    uint8_t tag;
    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;
} SpadeCValue;

typedef SpadeCValue (*SpadeNativeFn)(void *user_data, const char *name, const SpadeCValue *args, size_t argc);

void ss_vm_register_native(SpadeVmHandle *vm, SpadeNativeFn fn, void *user_data);
"""
            htxt = htxt.replace("void ss_vm_set_callbacks(", c_header_add + "\nvoid ss_vm_set_callbacks(", 1)
            hp.write_text(htxt, encoding="utf-8")
            print("  [ok]   include/spadescript.h: added SpadeCValue + ss_vm_register_native")


# ---------------------------------------------------------------------------
# 6. godot_bridge SpadeScriptRunner gdext crate (only if runner.rs absent)
# ---------------------------------------------------------------------------
def ensure_godot_bridge_runner() -> None:
    gb = ROOT / "godot_bridge"
    runner_rs = gb / "src" / "runner.rs"
    if runner_rs.is_file():
        print("  [skip] godot_bridge/src/runner.rs already exists (preserved)")
        return
    (gb / "src").mkdir(parents=True, exist_ok=True)
    if not (gb / "Cargo.toml").is_file():
        (gb / "Cargo.toml").write_text(
            '[package]\nname = "spadescript_godot_bridge"\nversion = "0.1.1"\nedition = "2021"\n\n'
            '[lib]\ncrate-type = ["cdylib"]\n\n[dependencies]\ngodot = "0.5"\n',
            encoding="utf-8",
        )
    if not (gb / "src" / "lib.rs").is_file():
        (gb / "src" / "lib.rs").write_text(
            "use godot::prelude::*;\n\npub mod ffi_bindings;\npub mod runner;\n\n"
            "struct SpadeBridgeExtension;\n\n#[gdextension]\nunsafe impl ExtensionLibrary for SpadeBridgeExtension {}\n",
            encoding="utf-8",
        )
    if not (gb / "src" / "ffi_bindings.rs").is_file():
        (gb / "src" / "ffi_bindings.rs").write_text(
            """use std::ffi::{c_char, c_void};

#[repr(C)]
pub struct SpadeVmHandle { _private: [u8; 0] }

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct SpadeHostCallbacks {
    pub user_data: *mut c_void,
    pub write_line: Option<extern "C" fn(*mut c_void, *const c_char)>,
    pub query_key: Option<extern "C" fn(*mut c_void, *const c_char, *const c_char) -> bool>,
    pub query_mouse: Option<extern "C" fn(*mut c_void, *const c_char) -> i64>,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub union SpadeCUnion { pub i: i64, pub f: f64, pub b: bool, pub s: *const c_char, pub vec: [f64; 3], pub handle: u64 }

#[repr(C)]
#[derive(Clone, Copy)]
pub struct SpadeCValue { pub tag: u8, pub val: SpadeCUnion }

pub type SpadeNativeFn = extern "C" fn(*mut c_void, *const c_char, *const SpadeCValue, usize) -> SpadeCValue;

extern "C" {
    pub fn ss_vm_new_from_source(src: *const c_char, base_dir: *const c_char) -> *mut SpadeVmHandle;
    pub fn ss_vm_set_callbacks(vm: *mut SpadeVmHandle, cb: SpadeHostCallbacks);
    pub fn ss_vm_register_native(vm: *mut SpadeVmHandle, f: Option<SpadeNativeFn>, ud: *mut c_void);
    pub fn ss_vm_run_init(vm: *mut SpadeVmHandle) -> i32;
    pub fn ss_vm_call_0(vm: *mut SpadeVmHandle, fn_name: *const c_char) -> i32;
    pub fn ss_vm_call_f64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: f64) -> i32;
    pub fn ss_vm_last_error(vm: *const SpadeVmHandle) -> *const c_char;
    pub fn ss_vm_free(vm: *mut SpadeVmHandle);
}
""",
            encoding="utf-8",
        )
    runner_rs.write_text(
        """use crate::ffi_bindings::*;
use godot::classes::{FileAccess, Input, InputEvent, InputEventMouseMotion, Node};
use godot::classes::file_access::ModeFlags;
use godot::prelude::*;
use std::ffi::{CStr, CString, c_char, c_void};

#[derive(GodotClass)]
#[class(base = Node)]
pub struct SpadeScriptRunner {
    base: Base<Node>,
    #[export]
    script_path: GString,
    vm: *mut SpadeVmHandle,
    mouse_delta: Vector2,
}

impl Drop for SpadeScriptRunner {
    fn drop(&mut self) {
        if !self.vm.is_null() {
            unsafe { ss_vm_free(self.vm); }
            self.vm = std::ptr::null_mut();
        }
    }
}

extern "C" fn godot_write(_ud: *mut c_void, text: *const c_char) {
    if !text.is_null() {
        let s = unsafe { CStr::from_ptr(text) }.to_string_lossy();
        godot_print!("{s}");
    }
}

extern "C" fn godot_query_key(_ud: *mut c_void, key: *const c_char, _query: *const c_char) -> bool {
    if key.is_null() { return false; }
    let k = unsafe { CStr::from_ptr(key) }.to_string_lossy();
    Input::singleton().is_action_pressed(&*k)
}

extern "C" fn godot_query_mouse(ud: *mut c_void, axis: *const c_char) -> i64 {
    if ud.is_null() || axis.is_null() { return 0; }
    let runner = unsafe { &*(ud as *const SpadeScriptRunner) };
    let ax = unsafe { CStr::from_ptr(axis) }.to_string_lossy();
    match &*ax { "x" | "X" => runner.mouse_delta.x as i64, "y" | "Y" => runner.mouse_delta.y as i64, _ => 0 }
}

#[godot_api]
impl INode for SpadeScriptRunner {
    fn init(base: Base<Node>) -> Self {
        Self { base, script_path: GString::new(), vm: std::ptr::null_mut(), mouse_delta: Vector2::ZERO }
    }

    fn ready(&mut self) {
        let path = self.script_path.to_string();
        if path.is_empty() { return; }
        let Some(fa) = FileAccess::open(&self.script_path, ModeFlags::READ) else {
            godot_error!("[SpadeScriptRunner] Cannot open script: {path}");
            return;
        };
        let src = fa.get_as_text().to_string();
        let Ok(csrc) = CString::new(src) else { return; };
        unsafe {
            self.vm = ss_vm_new_from_source(csrc.as_ptr(), std::ptr::null());
            if self.vm.is_null() {
                godot_error!("[SpadeScriptRunner] Failed to compile {path}");
                return;
            }
            let ud = (self as *mut Self) as *mut c_void;
            ss_vm_set_callbacks(self.vm, SpadeHostCallbacks {
                user_data: ud,
                write_line: Some(godot_write),
                query_key: Some(godot_query_key),
                query_mouse: Some(godot_query_mouse),
            });
            if ss_vm_run_init(self.vm) > 0 {
                let err = CStr::from_ptr(ss_vm_last_error(self.vm)).to_string_lossy();
                godot_error!("[SpadeScriptRunner] {err}");
            }
            let rdy = CString::new("_ready").unwrap();
            let _ = ss_vm_call_0(self.vm, rdy.as_ptr());
        }
    }

    fn input(&mut self, event: Gd<InputEvent>) {
        if let Ok(mm) = event.try_cast::<InputEventMouseMotion>() {
            self.mouse_delta += mm.get_relative();
        }
    }

    fn physics_process(&mut self, delta: f64) {
        if self.vm.is_null() { return; }
        let fname = CString::new("_physics_process").unwrap();
        unsafe {
            let rc = ss_vm_call_f64(self.vm, fname.as_ptr(), delta);
            if rc > 0 {
                let err = CStr::from_ptr(ss_vm_last_error(self.vm)).to_string_lossy();
                godot_error!("[SpadeScriptRunner] {err}");
            }
        }
        self.mouse_delta = Vector2::ZERO;
    }

    fn exit_tree(&mut self) {
        if !self.vm.is_null() {
            unsafe { ss_vm_free(self.vm); }
            self.vm = std::ptr::null_mut();
        }
    }
}
""",
        encoding="utf-8",
    )
    print("  [ok]   godot_bridge/: generated SpadeScriptRunner gdext crate")


# ---------------------------------------------------------------------------
# 7. Integration Tests
# ---------------------------------------------------------------------------
def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_qol_gamedev_and_native_ffi" in txt:
        return

    extra = r'''
#[test]
fn test_qol_gamedev_and_native_ffi() {
    let src = r#"
        var mask = [0b0101_0010];
        var hexv = [0xFF_00];
        var big = [1_000_000];
        write[mask]; write[hexv]; write[big];

        var x = [10];
        x += 5;
        x++;
        x--;
        write[x];
        write[2 ** 5];

        var hp = [50];
        if [0 <= hp <= 100] write["in_range"];
        if [False] { write["no"]; } elif [hp = 50] { write["elif_ok"]; };

        var n = [null];
        write[n?.speed ?? 5.5];
        n ??= 99;
        write[n];
        write[hp > 20 ? "alive" : "dead"];

        var rc = [0];
        repeat [3] { rc += 1; };
        write[rc];

        var arr[list] = [10, 20, 30, 40];
        write[arr[-1]];
        write[20 in arr];
        write[99 not in arr];

        var sum = [0];
        for [v in arr] {
            if [v = 20] continue;
            sum += v;
        };
        write[sum];

        struct Weapon { var name; var dmg = 25; };
        var w = [Weapon["Sword"]];
        write[w.name];
        write[w.dmg];

        var mult = match "ice" { "ice" => 2, _ => 1 };
        write[mult];

        define dbl[v] { return[v * 2]; };
        define add_n[v, k] { return[v + k]; };
        write[5 |> dbl |> add_n[3]];

        var vec = [[10, 20, 30]];
        write[vec.XZ];

        var [a, b, c] = vec;
        write[a + b + c];
        write["=" * 4];

        var s = [" 12,34 "];
        write[s.Trim[].Split[","][1].ToInt[]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("QoL test failed");
    assert_eq!(
        host.output,
        vec![
            "82", "65280", "1000000", "15", "32", "in_range", "elif_ok",
            "5.5", "99", "alive", "3", "40", "True", "True", "80",
            "Sword", "25", "2", "13", "[10, 30]", "60", "====", "34"
        ]
    );
}

#[test]
fn test_native_c_abi_dispatch_and_runtime_span() {
    use std::ffi::{CStr, CString, c_void};
    use std::os::raw::c_char;

    extern "C" fn mock_godot_dispatch(_ud: *mut c_void, name: *const c_char, args: *const spadescript::ffi::SpadeCValue, argc: usize) -> spadescript::ffi::SpadeCValue {
        let fname = unsafe { CStr::from_ptr(name) }.to_string_lossy();
        let slice = unsafe { std::slice::from_raw_parts(args, argc) };
        if fname == "GD.Add2" && slice.len() == 2 {
            let a = unsafe { slice[0].val.i };
            let b = unsafe { slice[1].val.i };
            return spadescript::ffi::SpadeCValue {
                tag: spadescript::ffi::SpadeCTag::Int as u8,
                val: spadescript::ffi::SpadeCUnion { i: a + b },
            };
        }
        spadescript::ffi::SpadeCValue::default()
    }

    let src = CString::new("public var res = [GD.Add2[17, 25]];").unwrap();
    let vm = spadescript::ffi::ss_vm_new_from_source(src.as_ptr(), std::ptr::null());
    assert!(!vm.is_null());
    spadescript::ffi::ss_vm_register_native(vm, Some(mock_godot_dispatch), std::ptr::null_mut());
    assert_eq!(spadescript::ffi::ss_vm_run_init(vm), 0);
    let rname = CString::new("res").unwrap();
    assert_eq!(spadescript::ffi::ss_vm_get_global_i64(vm, rname.as_ptr(), -1), 42);
    spadescript::ffi::ss_vm_free(vm);
}
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added QoL + Native C-ABI tests")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        patch_tokens_and_lexer()
        patch_ast_and_parser()
        patch_bytecode_and_compiler()
        patch_codegen_c_ops()
        patch_vm_and_stdlib()
        patch_ffi_and_header()
        ensure_godot_bridge_runner()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/2] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/2] Building release binary & libraries (cargo build --release) ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and exe.is_file():
            shutil.copy2(exe, dist_lin)
            os.chmod(dist_lin, 0o755)

        print("\n=== GAMEDEV LANGUAGE + NATIVE FFI + GODOT RUNNER UPGRADE COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Upgrade failed: {exc}\nRolling back src/, tests/, include/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
