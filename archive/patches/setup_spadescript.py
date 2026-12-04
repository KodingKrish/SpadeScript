#!/usr/bin/env python3
import os, platform, re, shutil, subprocess, sys, tempfile, urllib.request
from pathlib import Path

PROJECT_DIR = Path(os.environ.get("SPADESCRIPT_DIR", ".")).resolve()
MIN_RUST_VERSION = (1, 85, 0)

FILES = {
    "Cargo.toml": r"""
[package]
name = "spadescript"
version = "0.1.0"
edition = "2024"
rust-version = "1.85"
description = "Tokenizer, Bytecode Compiler, and Virtual Machine for SpadeScript"

[lib]
name = "spadescript"
path = "src/lib.rs"

[[bin]]
name = "spadescript"
path = "src/main.rs"
""",
    "src/span.rs": r"""
use std::fmt;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Span { pub line: usize, pub col: usize, pub offset: usize, pub len: usize }

impl Span {
    pub fn new(line: usize, col: usize, offset: usize, len: usize) -> Self { Self { line, col, offset, len } }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ErrorKind { Lex, Parse, Compile, Runtime }

impl fmt::Display for ErrorKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ErrorKind::Lex => write!(f, "LexError"),
            ErrorKind::Parse => write!(f, "ParseError"),
            ErrorKind::Compile => write!(f, "CompileError"),
            ErrorKind::Runtime => write!(f, "RuntimeError"),
        }
    }
}

#[derive(Debug, Clone)]
pub struct SpadeError { pub kind: ErrorKind, pub message: String, pub span: Option<Span> }

impl SpadeError {
    pub fn new(kind: ErrorKind, message: impl Into<String>, span: Option<Span>) -> Self {
        Self { kind, message: message.into(), span }
    }
    pub fn lex(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Lex, message, Some(span)) }
    pub fn parse(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Parse, message, Some(span)) }
    pub fn compile(message: impl Into<String>, span: Option<Span>) -> Self { Self::new(ErrorKind::Compile, message, span) }
    pub fn runtime(message: impl Into<String>) -> Self { Self::new(ErrorKind::Runtime, message, None) }
    pub fn runtime_at(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Runtime, message, Some(span)) }
}

impl fmt::Display for SpadeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.span {
            Some(s) => write!(f, "{} at {}:{}: {}", self.kind, s.line, s.col, self.message),
            None => write!(f, "{}: {}", self.kind, self.message),
        }
    }
}
impl std::error::Error for SpadeError {}
""",
    "src/token.rs": r"""
use crate::span::Span;
use std::fmt;

#[derive(Debug, Clone, PartialEq)]
pub enum TokenKind {
    Int(i64), Float(f64), Str(String), FStr(String), RawStr(String), Bool(bool), Null,
    Ident(String),
    Var, Lock, Cast, If, Then, Else, While, Loop, Set, Case, Break, Define, Return,
    Program, Get, Class, Public, Private, Global, Attempt, Handle, Event, RunEvent, And, Or, Not,
    LBracket, RBracket, LBrace, RBrace, LParen, RParen, LAngle, RAngle,
    Plus, Minus, Star, Slash, Percent, Eq, EqEq, Bang, NotEq, LessEq, GreaterEq,
    Pipe, Dot, Comma, Colon, Semi, Eof,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Token { pub kind: TokenKind, pub span: Span }

impl Token {
    pub fn new(kind: TokenKind, span: Span) -> Self { Self { kind, span } }
}

impl fmt::Display for TokenKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            TokenKind::Int(v) => write!(f, "Int({v})"),
            TokenKind::Float(v) => write!(f, "Float({v})"),
            TokenKind::Str(s) => write!(f, "Str({s:?})"),
            TokenKind::FStr(s) => write!(f, "FStr({s:?})"),
            TokenKind::RawStr(s) => write!(f, "RawStr({s:?})"),
            TokenKind::Bool(b) => write!(f, "Bool({b})"),
            TokenKind::Null => write!(f, "null"),
            TokenKind::Ident(s) => write!(f, "Ident({s})"),
            other => write!(f, "{other:?}"),
        }
    }
}
""",
    "src/lexer.rs": r"""
use crate::span::{SpadeError, Span};
use crate::token::{Token, TokenKind};

pub struct Lexer<'a> { src: &'a str, bytes: &'a [u8], pos: usize, line: usize, col: usize }

impl<'a> Lexer<'a> {
    pub fn new(src: &'a str) -> Self { Self { src, bytes: src.as_bytes(), pos: 0, line: 1, col: 1 } }

    pub fn tokenize(mut self) -> Result<Vec<Token>, SpadeError> {
        let mut tokens = Vec::new();
        loop {
            let tok = self.next_token()?;
            let is_eof = tok.kind == TokenKind::Eof;
            tokens.push(tok);
            if is_eof { break; }
        }
        Ok(tokens)
    }

    fn current_char(&self) -> Option<char> { self.src[self.pos..].chars().next() }
    fn peek_char(&self, byte_offset: usize) -> Option<char> { self.src.get(self.pos + byte_offset..)?.chars().next() }

    fn advance(&mut self) -> Option<char> {
        let ch = self.current_char()?;
        self.pos += ch.len_utf8();
        if ch == '\n' { self.line += 1; self.col = 1; } else { self.col += 1; }
        Some(ch)
    }

    fn skip_whitespace_and_comments(&mut self) -> Result<(), SpadeError> {
        loop {
            while let Some(ch) = self.current_char() {
                if ch.is_whitespace() { self.advance(); } else { break; }
            }
            if self.pos + 1 < self.bytes.len() && &self.bytes[self.pos..self.pos + 2] == b"//" {
                self.advance(); self.advance();
                while let Some(ch) = self.current_char() { if ch == '\n' { break; } self.advance(); }
                continue;
            }
            if self.pos + 1 < self.bytes.len() && &self.bytes[self.pos..self.pos + 2] == b"/*" {
                let start = Span::new(self.line, self.col, self.pos, 2);
                self.advance(); self.advance();
                let mut closed = false;
                while let Some(ch) = self.current_char() {
                    if ch == '*' && self.peek_char(1) == Some('/') { self.advance(); self.advance(); closed = true; break; }
                    self.advance();
                }
                if !closed { return Err(SpadeError::lex("Unterminated block comment", start)); }
                continue;
            }
            break;
        }
        Ok(())
    }

    fn next_token(&mut self) -> Result<Token, SpadeError> {
        self.skip_whitespace_and_comments()?;
        let (start_line, start_col, start_pos) = (self.line, self.col, self.pos);
        let Some(ch) = self.current_char() else {
            return Ok(Token::new(TokenKind::Eof, Span::new(start_line, start_col, start_pos, 0)));
        };

        if ch == 'f' && self.peek_char(1) == Some('"') {
            self.advance();
            let content = self.lex_fstring(start_line, start_col, start_pos)?;
            return Ok(Token::new(TokenKind::FStr(content), Span::new(start_line, start_col, start_pos, self.pos - start_pos)));
        }
        if ch == 'r' && self.peek_char(1) == Some('"') {
            self.advance();
            let content = self.lex_raw_string(start_line, start_col, start_pos)?;
            return Ok(Token::new(TokenKind::RawStr(content), Span::new(start_line, start_col, start_pos, self.pos - start_pos)));
        }
        if ch == '"' {
            let content = self.lex_string(start_line, start_col, start_pos)?;
            return Ok(Token::new(TokenKind::Str(content), Span::new(start_line, start_col, start_pos, self.pos - start_pos)));
        }
        if ch.is_ascii_digit() { return self.lex_number(start_line, start_col, start_pos); }
        if ch.is_ascii_alphabetic() || ch == '_' { return Ok(self.lex_ident_or_keyword(start_line, start_col, start_pos)); }

        self.advance();
        let kind = match ch {
            '[' => TokenKind::LBracket, ']' => TokenKind::RBracket,
            '{' => TokenKind::LBrace, '}' => TokenKind::RBrace,
            '(' => TokenKind::LParen, ')' => TokenKind::RParen,
            '+' => TokenKind::Plus, '-' => TokenKind::Minus,
            '*' => TokenKind::Star, '/' => TokenKind::Slash, '%' => TokenKind::Percent,
            '|' => TokenKind::Pipe, '.' => TokenKind::Dot, ',' => TokenKind::Comma,
            ':' => TokenKind::Colon, ';' => TokenKind::Semi,
            '=' => if self.current_char() == Some('=') { self.advance(); TokenKind::EqEq } else { TokenKind::Eq },
            '!' => if self.current_char() == Some('=') { self.advance(); TokenKind::NotEq } else { TokenKind::Bang },
            '<' => if self.current_char() == Some('=') { self.advance(); TokenKind::LessEq } else { TokenKind::LAngle },
            '>' => if self.current_char() == Some('=') { self.advance(); TokenKind::GreaterEq } else { TokenKind::RAngle },
            other => return Err(SpadeError::lex(format!("Unexpected character '{other}'"), Span::new(start_line, start_col, start_pos, other.len_utf8()))),
        };
        Ok(Token::new(kind, Span::new(start_line, start_col, start_pos, self.pos - start_pos)))
    }

    fn lex_string(&mut self, line: usize, col: usize, offset: usize) -> Result<String, SpadeError> {
        self.advance();
        let mut out = String::new();
        while let Some(ch) = self.advance() {
            match ch {
                '"' => return Ok(out),
                '\\' => {
                    let esc = self.advance().ok_or_else(|| SpadeError::lex("Unterminated escape", Span::new(line, col, offset, 1)))?;
                    match esc {
                        'n' => out.push('\n'), 't' => out.push('\t'), 'r' => out.push('\r'),
                        '0' => out.push('\0'), '"' => out.push('"'), '\\' => out.push('\\'),
                        other => { out.push('\\'); out.push(other); }
                    }
                }
                other => out.push(other),
            }
        }
        Err(SpadeError::lex("Unterminated string literal", Span::new(line, col, offset, self.pos - offset)))
    }

    fn lex_fstring(&mut self, line: usize, col: usize, offset: usize) -> Result<String, SpadeError> {
        self.advance();
        let mut out = String::new();
        let mut interp_depth = 0usize;
        while let Some(ch) = self.advance() {
            if interp_depth == 0 {
                match ch {
                    '"' => return Ok(out),
                    '\\' => {
                        let esc = self.advance().ok_or_else(|| SpadeError::lex("Unterminated escape in f-string", Span::new(line, col, offset, 1)))?;
                        match esc {
                            'n' => out.push('\n'), 't' => out.push('\t'), 'r' => out.push('\r'),
                            '"' => out.push('"'), '\\' => out.push('\\'),
                            other => { out.push('\\'); out.push(other); }
                        }
                    }
                    'f' if self.current_char() == Some('(') => { out.push('f'); out.push(self.advance().unwrap()); interp_depth = 1; }
                    other => out.push(other),
                }
            } else {
                out.push(ch);
                match ch {
                    '(' => interp_depth += 1,
                    ')' => interp_depth -= 1,
                    '"' => while let Some(inner) = self.advance() {
                        out.push(inner);
                        if inner == '\\' { if let Some(esc) = self.advance() { out.push(esc); } }
                        else if inner == '"' { break; }
                    },
                    _ => {}
                }
            }
        }
        Err(SpadeError::lex("Unterminated f-string literal", Span::new(line, col, offset, self.pos - offset)))
    }

    fn lex_raw_string(&mut self, line: usize, col: usize, offset: usize) -> Result<String, SpadeError> {
        self.advance();
        let mut out = String::new();
        while let Some(ch) = self.advance() {
            if ch == '"' {
                if self.current_char() == Some('"') && !self.next_non_space_after_one_is_closing_delim() {
                    self.advance(); out.push('"'); out.push('"'); continue;
                }
                return Ok(out);
            }
            out.push(ch);
        }
        Err(SpadeError::lex("Unterminated raw string literal", Span::new(line, col, offset, self.pos - offset)))
    }

    fn next_non_space_after_one_is_closing_delim(&self) -> bool {
        let mut idx = self.pos + 1;
        while let Some(rest) = self.src.get(idx..) {
            let Some(c) = rest.chars().next() else { return true; };
            if c == ' ' || c == '\t' { idx += c.len_utf8(); continue; }
            return matches!(c, ']' | ',' | ';' | '|' | ')' | '+' | '}' | '\n' | '\r');
        }
        true
    }

    fn lex_number(&mut self, line: usize, col: usize, offset: usize) -> Result<Token, SpadeError> {
        let mut is_float = false;
        while let Some(ch) = self.current_char() {
            if ch.is_ascii_digit() { self.advance(); }
            else if ch == '.' && !is_float && self.peek_char(1).is_some_and(|c| c.is_ascii_digit()) { is_float = true; self.advance(); }
            else { break; }
        }
        let slice = &self.src[offset..self.pos];
        let span = Span::new(line, col, offset, self.pos - offset);
        if is_float {
            let val = slice.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid float '{slice}'"), span))?;
            Ok(Token::new(TokenKind::Float(val), span))
        } else {
            let val = slice.parse::<i64>().map_err(|_| SpadeError::lex(format!("Invalid int '{slice}'"), span))?;
            Ok(Token::new(TokenKind::Int(val), span))
        }
    }

    fn lex_ident_or_keyword(&mut self, line: usize, col: usize, offset: usize) -> Token {
        while let Some(ch) = self.current_char() {
            if ch.is_ascii_alphanumeric() || ch == '_' { self.advance(); } else { break; }
        }
        let text = &self.src[offset..self.pos];
        let span = Span::new(line, col, offset, self.pos - offset);
        let kind = match text {
            "var" => TokenKind::Var, "lock" => TokenKind::Lock, "cast" => TokenKind::Cast,
            "if" => TokenKind::If, "then" => TokenKind::Then, "else" => TokenKind::Else,
            "while" => TokenKind::While, "loop" => TokenKind::Loop, "set" => TokenKind::Set,
            "case" => TokenKind::Case, "break" => TokenKind::Break, "define" => TokenKind::Define,
            "return" => TokenKind::Return, "program" => TokenKind::Program, "get" => TokenKind::Get,
            "class" => TokenKind::Class, "public" => TokenKind::Public, "private" => TokenKind::Private,
            "global" => TokenKind::Global, "attempt" => TokenKind::Attempt, "handle" => TokenKind::Handle,
            "event" => TokenKind::Event, "run_event" => TokenKind::RunEvent,
            "and" => TokenKind::And, "or" => TokenKind::Or, "not" => TokenKind::Not,
            "True" | "true" => TokenKind::Bool(true), "False" | "false" => TokenKind::Bool(false),
            "null" => TokenKind::Null,
            _ => TokenKind::Ident(text.to_string()),
        };
        Token::new(kind, span)
    }
}
""",
    "src/ast.rs": r"""
use crate::span::Span;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Visibility { Default, Private, Public, Global }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValueType { Str, Int, List, Dic, Raw, Float, Null, Bool }

impl ValueType {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "str" | "string" => Some(Self::Str), "int" => Some(Self::Int),
            "list" => Some(Self::List), "dic" => Some(Self::Dic),
            "raw" => Some(Self::Raw), "float" => Some(Self::Float),
            "null" => Some(Self::Null), "bool" => Some(Self::Bool),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct Program { pub statements: Vec<Stmt> }

#[derive(Debug, Clone, PartialEq)]
pub enum ParamSpec { Positional(String), NamedAlias { external_key: String, local_name: String } }

#[derive(Debug, Clone, PartialEq)]
pub struct FnDecl {
    pub visibility: Visibility, pub name: String, pub params: Vec<ParamSpec>,
    pub body: Vec<Stmt>, pub label: Option<String>, pub span: Span,
}

#[derive(Debug, Clone, PartialEq)]
pub enum AssignTarget {
    Var(String), Field { object: Expr, field: String }, Index { object: Expr, index: Expr },
}

#[derive(Debug, Clone, PartialEq)]
pub enum Stmt {
    VarDecl {
        visibility: Visibility, locked: bool, name: String, forced_type: Option<ValueType>,
        init: Option<Expr>, label: Option<String>, span: Span,
    },
    LockVar { name: String, span: Span },
    Assign { target: AssignTarget, value: Expr, span: Span },
    If { branches: Vec<(Option<Expr>, Vec<Stmt>)>, else_branch: Option<Vec<Stmt>>, label: Option<String>, span: Span },
    While { cond: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },
    Loop { count: Expr, body: Vec<Stmt>, label: Option<String>, span: Span },
    Break { span: Span },
    GotoLine { target_line: Expr, target_col: Expr, stop_at: Option<Expr>, span: Span },
    SetDecl { name: String, cases: Vec<(Expr, Vec<Stmt>)>, span: Span },
    DefineFn(FnDecl),
    Return { value: Option<Expr>, ret_type: Option<ValueType>, span: Span },
    ProgramInit { name: String, body: Vec<Stmt>, label: Option<String>, span: Span },
    GetImport { module: String, span: Span },
    ClassDecl { visibility: Visibility, name: String, params: Vec<String>, methods: Vec<FnDecl>, span: Span },
    AttemptHandle { try_body: Vec<Stmt>, err_var: String, handle_body: Vec<Stmt>, span: Span },
    EventDecl { name: String, body: Vec<Stmt>, span: Span },
    RunEvent { name: String, span: Span },
    ExprStmt { expr: Expr, span: Span },
}

#[derive(Debug, Clone, PartialEq)]
pub enum CallArg { Positional(Expr), Named { key: String, value: Expr } }

#[derive(Debug, Clone, PartialEq)]
pub struct FileArg { pub key: String, pub value: Expr }

#[derive(Debug, Clone, PartialEq)]
pub enum FStrPart { Text(String), Interp(Expr) }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UnaryOp { Neg, Not }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BinaryOp { Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or }

#[derive(Debug, Clone, PartialEq)]
pub enum Expr {
    Int(i64, Span), Float(f64, Span), Str(String, Span), RawStr(String, Span),
    Bool(bool, Span), Null(Span), Ident(String, Span), TypeDefault(ValueType, Span),
    ListLit(Vec<Expr>, Span), DicLit(Vec<(Expr, Expr)>, Span), FString(Vec<FStrPart>, Span),
    Unary { op: UnaryOp, expr: Box<Expr>, span: Span },
    Binary { left: Box<Expr>, op: BinaryOp, right: Box<Expr>, span: Span },
    Member { object: Box<Expr>, field: String, span: Span },
    BracketCall { callee: Box<Expr>, args: Vec<CallArg>, span: Span },
    FileOp { args: Vec<FileArg>, span: Span },
    Cast { expr: Box<Expr>, target: ValueType, span: Span },
    Random { min: Box<Expr>, max: Box<Expr>, span: Span },
    TimerRead { id: Box<Expr>, span: Span },
    TimerCmd { id: Box<Expr>, action: String, span: Span },
    KeyQuery { key: Box<Expr>, query: String, span: Span },
    MouseQuery { axis: String, span: Span },
}

impl Expr {
    pub fn span(&self) -> Span {
        match self {
            Expr::Int(_, s) | Expr::Float(_, s) | Expr::Str(_, s) | Expr::RawStr(_, s)
            | Expr::Bool(_, s) | Expr::Null(s) | Expr::Ident(_, s) | Expr::TypeDefault(_, s)
            | Expr::ListLit(_, s) | Expr::DicLit(_, s) | Expr::FString(_, s)
            | Expr::Unary { span: s, .. } | Expr::Binary { span: s, .. }
            | Expr::Member { span: s, .. } | Expr::BracketCall { span: s, .. }
            | Expr::FileOp { span: s, .. } | Expr::Cast { span: s, .. }
            | Expr::Random { span: s, .. } | Expr::TimerRead { span: s, .. }
            | Expr::TimerCmd { span: s, .. } | Expr::KeyQuery { span: s, .. }
            | Expr::MouseQuery { span: s, .. } => *s,
        }
    }
}
""",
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
                _ => Err(SpadeError::parse("Visibility modifier must precede var, lock var, define, or class", self.peek().span)),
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
            TokenKind::Event => self.parse_event_decl(span),
            TokenKind::RunEvent => self.parse_run_event(span),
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
        Ok(Stmt::VarDecl { visibility, locked, name, forced_type, init, label, span })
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
            if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
        }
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
                        let (local_name, _) = self.expect_ident()?;
                        params.push(ParamSpec::NamedAlias { external_key: first, local_name });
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
        Ok(FnDecl { visibility, name, params, body: self.parse_block()?, label, span })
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
        let tok = self.advance();
        match tok.kind {
            TokenKind::Str(module) => Ok(Stmt::GetImport { module, span }),
            other => Err(SpadeError::parse(format!("Expected module path after 'get', found {other}"), tok.span)),
        }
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

    fn parse_event_decl(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Event)?;
        let (name, _) = self.expect_ident()?;
        Ok(Stmt::EventDecl { name, body: self.parse_block()?, span })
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
                    let (field, _) = self.expect_ident()?;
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
        let mut named_mode = false;
        while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
            if self.peek().kind == TokenKind::Pipe { self.advance(); named_mode = true; continue; }
            let is_named = named_mode || (matches!(self.peek().kind, TokenKind::Ident(_)) && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon));
            if is_named {
                let (key, _) = self.expect_ident()?;
                self.expect(TokenKind::Colon)?;
                args.push(CallArg::Named { key, value: self.parse_expr()? });
            } else {
                args.push(CallArg::Positional(self.parse_expr()?));
            }
            if self.peek().kind == TokenKind::Comma { self.advance(); }
            else if self.peek().kind == TokenKind::Pipe { self.advance(); named_mode = true; }
            else { break; }
        }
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
                self.expect(TokenKind::LBracket)?; let min = self.parse_expr()?;
                self.expect(TokenKind::Comma)?; let max = self.parse_expr()?;
                self.expect(TokenKind::RBracket)?; self.expect(TokenKind::RAngle)?;
                Ok(Expr::Random { min: Box::new(min), max: Box::new(max), span })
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
    "src/bytecode.rs": r"""
use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::span::SpadeError;
use std::fmt::Write as _;

const MAGIC: &[u8; 5] = b"SSBC\x01";

#[derive(Debug, Clone, PartialEq)]
pub enum Constant {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    FuncRef(usize), ClassRef(usize), EventRef(usize), SetRef(usize),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SourcePoint { pub ip: usize, pub line: usize, pub col: usize }

#[derive(Debug, Clone, PartialEq)]
pub enum OpCode {
    LoadConst(usize), MakeList(usize), MakeDic(usize), BuildFString(usize),
    LoadVar(String),
    DeclareVar { name: String, visibility: Visibility, locked: bool, forced_type: Option<ValueType> },
    StoreVar(String), LockVar(String),
    BindLabelAlias { label: String, target: String },
    PrepopulateLabelMembers { label: String, keys: Vec<String> },
    PushBlockScope { label: Option<String> }, PopBlockScope,
    GetField(String), SetField(String), SetIndex,
    Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,
    Call { pos_argc: usize, named_keys: Vec<String> },
    Cast(ValueType), FileOp(Vec<String>), Random, TimerRead, TimerCmd(String),
    KeyQuery(String), MouseQuery(String),
    Jump(usize), JumpIfFalse(usize), JumpSource { site_id: usize, stop_at: Option<usize> },
    PushTry { catch_ip: usize, err_var: String }, PopTry,
    Return(Option<ValueType>), Import(String), RunEvent(String), Pop, Halt,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Chunk { pub code: Vec<OpCode>, pub constants: Vec<Constant>, pub source_map: Vec<SourcePoint> }

impl Chunk {
    pub fn new() -> Self { Self { code: Vec::new(), constants: Vec::new(), source_map: Vec::new() } }
    pub fn add_const(&mut self, c: Constant) -> usize {
        if let Some(idx) = self.constants.iter().position(|e| e == &c) { return idx; }
        self.constants.push(c);
        self.constants.len() - 1
    }
    pub fn emit(&mut self, op: OpCode, line: usize, col: usize) -> usize {
        let ip = self.code.len();
        self.code.push(op);
        self.source_map.push(SourcePoint { ip, line, col });
        ip
    }
    pub fn patch_jump(&mut self, ip: usize, target: usize) {
        match &mut self.code[ip] {
            OpCode::Jump(t) | OpCode::JumpIfFalse(t) => *t = target,
            OpCode::PushTry { catch_ip, .. } => *catch_ip = target,
            _ => {}
        }
    }
}
impl Default for Chunk { fn default() -> Self { Self::new() } }

#[derive(Debug, Clone, PartialEq)]
pub struct FunctionProto {
    pub name: String, pub visibility: Visibility, pub params: Vec<ParamSpec>,
    pub label: Option<String>, pub chunk: Chunk,
}
#[derive(Debug, Clone, PartialEq)]
pub struct ClassProto { pub name: String, pub visibility: Visibility, pub params: Vec<String>, pub methods: Vec<(String, usize)> }
#[derive(Debug, Clone, PartialEq)]
pub struct SetProto { pub name: String, pub case_exprs: Vec<Chunk>, pub case_bodies: Vec<Chunk> }
#[derive(Debug, Clone, PartialEq)]
pub struct EventProto { pub name: String, pub chunk: Chunk }

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledModule {
    pub top_level: Chunk, pub entry_func: Option<usize>,
    pub functions: Vec<FunctionProto>, pub classes: Vec<ClassProto>,
    pub sets: Vec<SetProto>, pub events: Vec<EventProto>,
}

impl CompiledModule {
    pub fn disassemble(&self) -> String {
        let mut out = String::new();
        let _ = writeln!(out, "=== SpadeScript Compiled Module ===");
        if let Some(entry) = self.entry_func { let _ = writeln!(out, "Entry Function Index: {entry}"); }
        let _ = writeln!(out, "\n-- <top_level> --");
        disassemble_chunk(&self.top_level, &mut out);
        for (i, f) in self.functions.iter().enumerate() {
            let _ = writeln!(out, "\n-- fn[{i}] {} ({:?}) --", f.name, f.visibility);
            disassemble_chunk(&f.chunk, &mut out);
        }
        for (i, c) in self.classes.iter().enumerate() {
            let _ = writeln!(out, "\n-- class[{i}] {} params={:?} methods={:?} --", c.name, c.params, c.methods);
        }
        for (i, s) in self.sets.iter().enumerate() {
            let _ = writeln!(out, "\n-- set[{i}] {} ({} cases) --", s.name, s.case_bodies.len());
            for (ci, body) in s.case_bodies.iter().enumerate() {
                let _ = writeln!(out, "  case[{ci}] expr:"); disassemble_chunk(&s.case_exprs[ci], &mut out);
                let _ = writeln!(out, "  case[{ci}] body:"); disassemble_chunk(body, &mut out);
            }
        }
        for (i, e) in self.events.iter().enumerate() {
            let _ = writeln!(out, "\n-- event[{i}] {} --", e.name);
            disassemble_chunk(&e.chunk, &mut out);
        }
        out
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        let mut buf = Vec::new();
        buf.extend_from_slice(MAGIC);
        write_chunk(&self.top_level, &mut buf);
        match self.entry_func { Some(idx) => { buf.push(1); write_u64(idx as u64, &mut buf); } None => buf.push(0) }
        write_u64(self.functions.len() as u64, &mut buf);
        for f in &self.functions {
            write_str(&f.name, &mut buf); buf.push(vis_to_u8(f.visibility));
            write_u64(f.params.len() as u64, &mut buf);
            for p in &f.params {
                match p {
                    ParamSpec::Positional(s) => { buf.push(0); write_str(s, &mut buf); }
                    ParamSpec::NamedAlias { external_key, local_name } => { buf.push(1); write_str(external_key, &mut buf); write_str(local_name, &mut buf); }
                }
            }
            write_opt_str(f.label.as_deref(), &mut buf);
            write_chunk(&f.chunk, &mut buf);
        }
        write_u64(self.classes.len() as u64, &mut buf);
        for c in &self.classes {
            write_str(&c.name, &mut buf); buf.push(vis_to_u8(c.visibility));
            write_u64(c.params.len() as u64, &mut buf);
            for p in &c.params { write_str(p, &mut buf); }
            write_u64(c.methods.len() as u64, &mut buf);
            for (m, idx) in &c.methods { write_str(m, &mut buf); write_u64(*idx as u64, &mut buf); }
        }
        write_u64(self.sets.len() as u64, &mut buf);
        for s in &self.sets {
            write_str(&s.name, &mut buf);
            write_u64(s.case_exprs.len() as u64, &mut buf);
            for ce in &s.case_exprs { write_chunk(ce, &mut buf); }
            for cb in &s.case_bodies { write_chunk(cb, &mut buf); }
        }
        write_u64(self.events.len() as u64, &mut buf);
        for e in &self.events { write_str(&e.name, &mut buf); write_chunk(&e.chunk, &mut buf); }
        buf
    }

    pub fn from_bytes(bytes: &[u8]) -> Result<Self, SpadeError> {
        let mut r = ByteReader { bytes, pos: 0 };
        if r.read_bytes(5)? != MAGIC { return Err(SpadeError::compile("Invalid .ssbc magic header", None)); }
        let top_level = read_chunk(&mut r)?;
        let entry_func = if r.read_u8()? == 1 { Some(r.read_u64()? as usize) } else { None };
        let fn_len = r.read_u64()? as usize;
        let mut functions = Vec::with_capacity(fn_len);
        for _ in 0..fn_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_u64()? as usize;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len {
                match r.read_u8()? {
                    0 => params.push(ParamSpec::Positional(r.read_str()?)),
                    1 => params.push(ParamSpec::NamedAlias { external_key: r.read_str()?, local_name: r.read_str()? }),
                    _ => return Err(SpadeError::compile("Invalid param tag", None)),
                }
            }
            functions.push(FunctionProto { name, visibility, params, label: r.read_opt_str()?, chunk: read_chunk(&mut r)? });
        }
        let cls_len = r.read_u64()? as usize;
        let mut classes = Vec::with_capacity(cls_len);
        for _ in 0..cls_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_u64()? as usize;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len { params.push(r.read_str()?); }
            let m_len = r.read_u64()? as usize;
            let mut methods = Vec::with_capacity(m_len);
            for _ in 0..m_len { methods.push((r.read_str()?, r.read_u64()? as usize)); }
            classes.push(ClassProto { name, visibility, params, methods });
        }
        let set_len = r.read_u64()? as usize;
        let mut sets = Vec::with_capacity(set_len);
        for _ in 0..set_len {
            let name = r.read_str()?; let n = r.read_u64()? as usize;
            let mut case_exprs = Vec::with_capacity(n); let mut case_bodies = Vec::with_capacity(n);
            for _ in 0..n { case_exprs.push(read_chunk(&mut r)?); }
            for _ in 0..n { case_bodies.push(read_chunk(&mut r)?); }
            sets.push(SetProto { name, case_exprs, case_bodies });
        }
        let ev_len = r.read_u64()? as usize;
        let mut events = Vec::with_capacity(ev_len);
        for _ in 0..ev_len { events.push(EventProto { name: r.read_str()?, chunk: read_chunk(&mut r)? }); }
        Ok(Self { top_level, entry_func, functions, classes, sets, events })
    }
}

fn disassemble_chunk(chunk: &Chunk, out: &mut String) {
    for (ip, op) in chunk.code.iter().enumerate() {
        let sp = chunk.source_map.get(ip).copied().unwrap_or(SourcePoint { ip, line: 0, col: 0 });
        let _ = writeln!(out, "  {ip:04} [{:3}:{:<3}] {op:?}", sp.line, sp.col);
    }
}

fn vis_to_u8(v: Visibility) -> u8 { match v { Visibility::Default => 0, Visibility::Private => 1, Visibility::Public => 2, Visibility::Global => 3 } }
fn u8_to_vis(v: u8) -> Result<Visibility, SpadeError> {
    match v { 0 => Ok(Visibility::Default), 1 => Ok(Visibility::Private), 2 => Ok(Visibility::Public), 3 => Ok(Visibility::Global), _ => Err(SpadeError::compile("Invalid visibility byte", None)) }
}
fn ty_to_u8(t: ValueType) -> u8 {
    match t { ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3, ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7 }
}
fn u8_to_ty(v: u8) -> Result<ValueType, SpadeError> {
    match v {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        _ => Err(SpadeError::compile("Invalid ValueType byte", None)),
    }
}
fn write_u64(v: u64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_i64(v: i64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_f64(v: f64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_str(s: &str, buf: &mut Vec<u8>) { write_u64(s.len() as u64, buf); buf.extend_from_slice(s.as_bytes()); }
fn write_opt_str(s: Option<&str>, buf: &mut Vec<u8>) { match s { Some(v) => { buf.push(1); write_str(v, buf); } None => buf.push(0) } }

fn write_chunk(chunk: &Chunk, buf: &mut Vec<u8>) {
    write_u64(chunk.constants.len() as u64, buf);
    for c in &chunk.constants {
        match c {
            Constant::Int(v) => { buf.push(0); write_i64(*v, buf); }
            Constant::Float(v) => { buf.push(1); write_f64(*v, buf); }
            Constant::Str(s) => { buf.push(2); write_str(s, buf); }
            Constant::Bool(b) => { buf.push(3); buf.push(u8::from(*b)); }
            Constant::Null => buf.push(4),
            Constant::Raw(r) => { buf.push(5); write_u64(r.len() as u64, buf); buf.extend_from_slice(r); }
            Constant::FuncRef(idx) => { buf.push(6); write_u64(*idx as u64, buf); }
            Constant::ClassRef(idx) => { buf.push(7); write_u64(*idx as u64, buf); }
            Constant::EventRef(idx) => { buf.push(8); write_u64(*idx as u64, buf); }
            Constant::SetRef(idx) => { buf.push(9); write_u64(*idx as u64, buf); }
        }
    }
    write_u64(chunk.code.len() as u64, buf);
    for op in &chunk.code { write_op(op, buf); }
    write_u64(chunk.source_map.len() as u64, buf);
    for sp in &chunk.source_map { write_u64(sp.ip as u64, buf); write_u64(sp.line as u64, buf); write_u64(sp.col as u64, buf); }
}

fn write_op(op: &OpCode, buf: &mut Vec<u8>) {
    match op {
        OpCode::LoadConst(i) => { buf.push(0); write_u64(*i as u64, buf); }
        OpCode::MakeList(n) => { buf.push(1); write_u64(*n as u64, buf); }
        OpCode::MakeDic(n) => { buf.push(2); write_u64(*n as u64, buf); }
        OpCode::BuildFString(n) => { buf.push(3); write_u64(*n as u64, buf); }
        OpCode::LoadVar(s) => { buf.push(4); write_str(s, buf); }
        OpCode::DeclareVar { name, visibility, locked, forced_type } => {
            buf.push(5); write_str(name, buf); buf.push(vis_to_u8(*visibility)); buf.push(u8::from(*locked));
            match forced_type { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) }
        }
        OpCode::StoreVar(s) => { buf.push(6); write_str(s, buf); }
        OpCode::LockVar(s) => { buf.push(7); write_str(s, buf); }
        OpCode::BindLabelAlias { label, target } => { buf.push(8); write_str(label, buf); write_str(target, buf); }
        OpCode::PrepopulateLabelMembers { label, keys } => {
            buf.push(9); write_str(label, buf); write_u64(keys.len() as u64, buf);
            for k in keys { write_str(k, buf); }
        }
        OpCode::PushBlockScope { label } => { buf.push(10); write_opt_str(label.as_deref(), buf); }
        OpCode::PopBlockScope => buf.push(11),
        OpCode::GetField(s) => { buf.push(12); write_str(s, buf); }
        OpCode::SetField(s) => { buf.push(13); write_str(s, buf); }
        OpCode::SetIndex => buf.push(14),
        OpCode::Add => buf.push(15), OpCode::Sub => buf.push(16), OpCode::Mul => buf.push(17),
        OpCode::Div => buf.push(18), OpCode::Mod => buf.push(19), OpCode::Eq => buf.push(20),
        OpCode::Neq => buf.push(21), OpCode::Lt => buf.push(22), OpCode::Gt => buf.push(23),
        OpCode::Lte => buf.push(24), OpCode::Gte => buf.push(25), OpCode::And => buf.push(26),
        OpCode::Or => buf.push(27), OpCode::Not => buf.push(28), OpCode::Neg => buf.push(29),
        OpCode::Call { pos_argc, named_keys } => {
            buf.push(30); write_u64(*pos_argc as u64, buf); write_u64(named_keys.len() as u64, buf);
            for k in named_keys { write_str(k, buf); }
        }
        OpCode::Cast(t) => { buf.push(31); buf.push(ty_to_u8(*t)); }
        OpCode::FileOp(keys) => { buf.push(32); write_u64(keys.len() as u64, buf); for k in keys { write_str(k, buf); } }
        OpCode::Random => buf.push(33), OpCode::TimerRead => buf.push(34),
        OpCode::TimerCmd(act) => { buf.push(35); write_str(act, buf); }
        OpCode::KeyQuery(q) => { buf.push(36); write_str(q, buf); }
        OpCode::MouseQuery(ax) => { buf.push(37); write_str(ax, buf); }
        OpCode::Jump(t) => { buf.push(38); write_u64(*t as u64, buf); }
        OpCode::JumpIfFalse(t) => { buf.push(39); write_u64(*t as u64, buf); }
        OpCode::JumpSource { site_id, stop_at } => {
            buf.push(40); write_u64(*site_id as u64, buf);
            match stop_at { Some(n) => { buf.push(1); write_u64(*n as u64, buf); } None => buf.push(0) }
        }
        OpCode::PushTry { catch_ip, err_var } => { buf.push(41); write_u64(*catch_ip as u64, buf); write_str(err_var, buf); }
        OpCode::PopTry => buf.push(42),
        OpCode::Return(rt) => { buf.push(43); match rt { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) } }
        OpCode::Import(m) => { buf.push(44); write_str(m, buf); }
        OpCode::RunEvent(e) => { buf.push(45); write_str(e, buf); }
        OpCode::Pop => buf.push(46), OpCode::Halt => buf.push(47),
    }
}

struct ByteReader<'a> { bytes: &'a [u8], pos: usize }
impl<'a> ByteReader<'a> {
    fn read_bytes(&mut self, len: usize) -> Result<&'a [u8], SpadeError> {
        if self.pos + len > self.bytes.len() { return Err(SpadeError::compile("Unexpected EOF reading bytecode", None)); }
        let s = &self.bytes[self.pos..self.pos + len]; self.pos += len; Ok(s)
    }
    fn read_u8(&mut self) -> Result<u8, SpadeError> { Ok(self.read_bytes(1)?[0]) }
    fn read_u64(&mut self) -> Result<u64, SpadeError> { Ok(u64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_i64(&mut self) -> Result<i64, SpadeError> { Ok(i64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_f64(&mut self) -> Result<f64, SpadeError> { Ok(f64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_str(&mut self) -> Result<String, SpadeError> {
        let len = self.read_u64()? as usize;
        String::from_utf8(self.read_bytes(len)?.to_vec()).map_err(|_| SpadeError::compile("Invalid UTF-8", None))
    }
    fn read_opt_str(&mut self) -> Result<Option<String>, SpadeError> { if self.read_u8()? == 1 { Ok(Some(self.read_str()?)) } else { Ok(None) } }
}

fn read_chunk(r: &mut ByteReader<'_>) -> Result<Chunk, SpadeError> {
    let c_len = r.read_u64()? as usize;
    let mut constants = Vec::with_capacity(c_len);
    for _ in 0..c_len {
        constants.push(match r.read_u8()? {
            0 => Constant::Int(r.read_i64()?), 1 => Constant::Float(r.read_f64()?),
            2 => Constant::Str(r.read_str()?), 3 => Constant::Bool(r.read_u8()? != 0), 4 => Constant::Null,
            5 => { let l = r.read_u64()? as usize; Constant::Raw(r.read_bytes(l)?.to_vec()) }
            6 => Constant::FuncRef(r.read_u64()? as usize), 7 => Constant::ClassRef(r.read_u64()? as usize),
            8 => Constant::EventRef(r.read_u64()? as usize), 9 => Constant::SetRef(r.read_u64()? as usize),
            _ => return Err(SpadeError::compile("Invalid constant tag", None)),
        });
    }
    let op_len = r.read_u64()? as usize;
    let mut code = Vec::with_capacity(op_len);
    for _ in 0..op_len { code.push(read_op(r)?); }
    let sm_len = r.read_u64()? as usize;
    let mut source_map = Vec::with_capacity(sm_len);
    for _ in 0..sm_len { source_map.push(SourcePoint { ip: r.read_u64()? as usize, line: r.read_u64()? as usize, col: r.read_u64()? as usize }); }
    Ok(Chunk { code, constants, source_map })
}

fn read_op(r: &mut ByteReader<'_>) -> Result<OpCode, SpadeError> {
    Ok(match r.read_u8()? {
        0 => OpCode::LoadConst(r.read_u64()? as usize), 1 => OpCode::MakeList(r.read_u64()? as usize),
        2 => OpCode::MakeDic(r.read_u64()? as usize), 3 => OpCode::BuildFString(r.read_u64()? as usize),
        4 => OpCode::LoadVar(r.read_str()?),
        5 => OpCode::DeclareVar {
            name: r.read_str()?, visibility: u8_to_vis(r.read_u8()?)?, locked: r.read_u8()? != 0,
            forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },
        },
        6 => OpCode::StoreVar(r.read_str()?), 7 => OpCode::LockVar(r.read_str()?),
        8 => OpCode::BindLabelAlias { label: r.read_str()?, target: r.read_str()? },
        9 => {
            let label = r.read_str()?; let n = r.read_u64()? as usize;
            let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); }
            OpCode::PrepopulateLabelMembers { label, keys }
        }
        10 => OpCode::PushBlockScope { label: r.read_opt_str()? }, 11 => OpCode::PopBlockScope,
        12 => OpCode::GetField(r.read_str()?), 13 => OpCode::SetField(r.read_str()?), 14 => OpCode::SetIndex,
        15 => OpCode::Add, 16 => OpCode::Sub, 17 => OpCode::Mul, 18 => OpCode::Div, 19 => OpCode::Mod,
        20 => OpCode::Eq, 21 => OpCode::Neq, 22 => OpCode::Lt, 23 => OpCode::Gt, 24 => OpCode::Lte,
        25 => OpCode::Gte, 26 => OpCode::And, 27 => OpCode::Or, 28 => OpCode::Not, 29 => OpCode::Neg,
        30 => {
            let pos_argc = r.read_u64()? as usize; let n = r.read_u64()? as usize;
            let mut named_keys = Vec::with_capacity(n); for _ in 0..n { named_keys.push(r.read_str()?); }
            OpCode::Call { pos_argc, named_keys }
        }
        31 => OpCode::Cast(u8_to_ty(r.read_u8()?)?),
        32 => { let n = r.read_u64()? as usize; let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); } OpCode::FileOp(keys) }
        33 => OpCode::Random, 34 => OpCode::TimerRead, 35 => OpCode::TimerCmd(r.read_str()?),
        36 => OpCode::KeyQuery(r.read_str()?), 37 => OpCode::MouseQuery(r.read_str()?),
        38 => OpCode::Jump(r.read_u64()? as usize), 39 => OpCode::JumpIfFalse(r.read_u64()? as usize),
        40 => OpCode::JumpSource { site_id: r.read_u64()? as usize, stop_at: if r.read_u8()? == 1 { Some(r.read_u64()? as usize) } else { None } },
        41 => OpCode::PushTry { catch_ip: r.read_u64()? as usize, err_var: r.read_str()? },
        42 => OpCode::PopTry,
        43 => OpCode::Return(if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None }),
        44 => OpCode::Import(r.read_str()?), 45 => OpCode::RunEvent(r.read_str()?),
        46 => OpCode::Pop, 47 => OpCode::Halt,
        other => return Err(SpadeError::compile(format!("Unknown opcode byte {other}"), None)),
    })
}
""",
    "src/compiler.rs": r"""
use crate::ast::*;
use crate::bytecode::*;
use crate::span::{SpadeError, Span};

struct LoopContext { break_jumps: Vec<usize>, scope_depth: usize }

pub struct Compiler {
    functions: Vec<FunctionProto>, classes: Vec<ClassProto>,
    sets: Vec<SetProto>, events: Vec<EventProto>,
    entry_func: Option<usize>, next_site_id: usize,
    loop_stack: Vec<LoopContext>, current_scope_depth: usize,
}

impl Compiler {
    pub fn new() -> Self {
        Self { functions: Vec::new(), classes: Vec::new(), sets: Vec::new(), events: Vec::new(),
               entry_func: None, next_site_id: 0, loop_stack: Vec::new(), current_scope_depth: 0 }
    }

    pub fn compile(mut self, program: &Program) -> Result<CompiledModule, SpadeError> {
        let mut top_level = Chunk::new();
        for stmt in &program.statements { self.compile_stmt(stmt, &mut top_level)?; }
        top_level.emit(OpCode::Halt, 0, 0);
        Ok(CompiledModule { top_level, entry_func: self.entry_func, functions: self.functions, classes: self.classes, sets: self.sets, events: self.events })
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
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: *locked, forced_type: *forced_type }, span.line, span.col);
                if let Some(lbl) = label {
                    chunk.emit(OpCode::BindLabelAlias { label: lbl.clone(), target: name.clone() }, span.line, span.col);
                }
            }
            Stmt::LockVar { name, span } => { chunk.emit(OpCode::LockVar(name.clone()), span.line, span.col); }
            Stmt::Assign { target, value, span } => match target {
                AssignTarget::Var(name) => { self.compile_expr(value, chunk)?; chunk.emit(OpCode::StoreVar(name.clone()), span.line, span.col); }
                AssignTarget::Field { object, field } => { self.compile_expr(object, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetField(field.clone()), span.line, span.col); }
                AssignTarget::Index { object, index } => { self.compile_expr(object, chunk)?; self.compile_expr(index, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetIndex, span.line, span.col); }
            },
            Stmt::If { branches, else_branch, label, span } => {
                let mut end_jumps = Vec::new();
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let mut false_jump = None;
                    if let Some(cond) = opt_cond {
                        self.compile_expr(cond, chunk)?;
                        false_jump = Some(chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col));
                    }
                    let block_label = if i == 0 { label.clone() } else { None };
                    chunk.emit(OpCode::PushBlockScope { label: block_label }, span.line, span.col);
                    self.current_scope_depth += 1;
                    for s in body { self.compile_stmt(s, chunk)?; }
                    self.current_scope_depth -= 1;
                    chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                    end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                    if let Some(fj) = false_jump { chunk.patch_jump(fj, chunk.code.len()); }
                }
                if let Some(eb) = else_branch {
                    chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                    self.current_scope_depth += 1;
                    for s in eb { self.compile_stmt(s, chunk)?; }
                    self.current_scope_depth -= 1;
                    chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }
            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                self.compile_expr(cond, chunk)?;
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                chunk.emit(OpCode::PushBlockScope { label: label.clone() }, span.line, span.col);
                self.current_scope_depth += 1;
                for s in body { self.compile_stmt(s, chunk)?; }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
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
                chunk.emit(OpCode::PushBlockScope { label: label.clone() }, span.line, span.col);
                self.current_scope_depth += 1;
                for s in body { self.compile_stmt(s, chunk)?; }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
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
                    self.compile_expr(expr, &mut ec)?;
                    ec.emit(OpCode::Return(None), expr.span().line, expr.span().col);
                    case_exprs.push(ec);
                    let mut bc = Chunk::new();
                    for s in body { self.compile_stmt(s, &mut bc)?; }
                    let nc = bc.add_const(Constant::Null);
                    bc.emit(OpCode::LoadConst(nc), span.line, span.col);
                    bc.emit(OpCode::Return(None), span.line, span.col);
                    case_bodies.push(bc);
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
                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), label: label.clone(), span: *span };
                let fn_idx = self.compile_fn_proto(&decl)?;
                if name == "initalize" || name == "initialize" || self.entry_func.is_none() { self.entry_func = Some(fn_idx); }
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::GetImport { module, span } => { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }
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
                for s in try_body { self.compile_stmt(s, chunk)?; }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.emit(OpCode::PopTry, span.line, span.col);
                let skip_catch = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(push_try_ip, chunk.code.len());
                self.current_scope_depth += 1;
                for s in handle_body { self.compile_stmt(s, chunk)?; }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.patch_jump(skip_catch, chunk.code.len());
            }
            Stmt::EventDecl { name, body, span } => {
                let mut ev_chunk = Chunk::new();
                for s in body { self.compile_stmt(s, &mut ev_chunk)?; }
                let nc = ev_chunk.add_const(Constant::Null);
                ev_chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                ev_chunk.emit(OpCode::Return(None), span.line, span.col);
                let ev_idx = self.events.len();
                self.events.push(EventProto { name: name.clone(), chunk: ev_chunk });
                let c = chunk.add_const(Constant::EventRef(ev_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::RunEvent { name, span } => { chunk.emit(OpCode::RunEvent(name.clone()), span.line, span.col); }
            Stmt::ExprStmt { expr, span } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Pop, span.line, span.col); }
        }
        Ok(())
    }

    fn compile_fn_proto(&mut self, decl: &FnDecl) -> Result<usize, SpadeError> {
        let saved_loops = std::mem::take(&mut self.loop_stack);
        let saved_depth = self.current_scope_depth;
        self.current_scope_depth = 0;
        let mut fn_chunk = Chunk::new();
        for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
        let nc = fn_chunk.add_const(Constant::Null);
        fn_chunk.emit(OpCode::LoadConst(nc), decl.span.line, decl.span.col);
        fn_chunk.emit(OpCode::Return(None), decl.span.line, decl.span.col);
        self.loop_stack = saved_loops;
        self.current_scope_depth = saved_depth;
        let idx = self.functions.len();
        self.functions.push(FunctionProto { name: decl.name.clone(), visibility: decl.visibility, params: decl.params.clone(), label: decl.label.clone(), chunk: fn_chunk });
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
            Expr::Ident(name, _) => { chunk.emit(OpCode::LoadVar(name.clone()), span.line, span.col); }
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
                self.compile_expr(callee, chunk)?;
                let (mut pos_argc, mut named_keys) = (0usize, Vec::new());
                for arg in args {
                    match arg {
                        CallArg::Positional(e) => { self.compile_expr(e, chunk)?; pos_argc += 1; }
                        CallArg::Named { key, value } => { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                    }
                }
                chunk.emit(OpCode::Call { pos_argc, named_keys }, span.line, span.col);
            }
            Expr::FileOp { args, .. } => {
                let mut keys = Vec::with_capacity(args.len());
                for a in args { self.compile_expr(&a.value, chunk)?; keys.push(a.key.clone()); }
                chunk.emit(OpCode::FileOp(keys), span.line, span.col);
            }
            Expr::Cast { expr, target, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Cast(*target), span.line, span.col); }
            Expr::Random { min, max, .. } => { self.compile_expr(min, chunk)?; self.compile_expr(max, chunk)?; chunk.emit(OpCode::Random, span.line, span.col); }
            Expr::TimerRead { id, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerRead, span.line, span.col); }
            Expr::TimerCmd { id, action, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerCmd(action.clone()), span.line, span.col); }
            Expr::KeyQuery { key, query, .. } => { self.compile_expr(key, chunk)?; chunk.emit(OpCode::KeyQuery(query.clone()), span.line, span.col); }
            Expr::MouseQuery { axis, .. } => { chunk.emit(OpCode::MouseQuery(axis.clone()), span.line, span.col); }
        }
        Ok(())
    }
}
impl Default for Compiler { fn default() -> Self { Self::new() } }

fn is_static_expr(expr: &Expr) -> bool {
    matches!(expr, Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _))
}
""",
    "src/stdlib.rs": r"""
use crate::span::SpadeError;
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BuiltinKind {
    Write, Input, Pause, Wait, Seconds, Len, TypeOf,
    ListAdd, ListPop, ListRemove, ListClear, DicKeys, DicHas,
    MathSqrt, MathAbs, MathPow, MathFloor, MathCeil, MathSin, MathCos,
    StrUpper, StrLower, StrSplit, StrTrim,
}

pub fn core_builtins() -> HashMap<String, BuiltinKind> {
    HashMap::from([
        ("write".to_string(), BuiltinKind::Write), ("input".to_string(), BuiltinKind::Input),
        ("pause".to_string(), BuiltinKind::Pause), ("wait".to_string(), BuiltinKind::Wait),
        ("seconds".to_string(), BuiltinKind::Seconds), ("len".to_string(), BuiltinKind::Len),
        ("typeof".to_string(), BuiltinKind::TypeOf),
    ])
}

pub fn stdlib_module_exports(module: &str) -> Option<Vec<(&'static str, BuiltinKind)>> {
    match module {
        "ss.math" => Some(vec![
            ("sqrt", BuiltinKind::MathSqrt), ("abs", BuiltinKind::MathAbs), ("pow", BuiltinKind::MathPow),
            ("floor", BuiltinKind::MathFloor), ("ceil", BuiltinKind::MathCeil),
            ("sin", BuiltinKind::MathSin), ("cos", BuiltinKind::MathCos),
        ]),
        "ss.str" => Some(vec![
            ("upper", BuiltinKind::StrUpper), ("lower", BuiltinKind::StrLower),
            ("split", BuiltinKind::StrSplit), ("trim", BuiltinKind::StrTrim),
        ]),
        _ => None,
    }
}

pub fn stdlib_math_constants(module: &str) -> Vec<(&'static str, f64)> {
    match module { "ss.math" => vec![("pi", std::f64::consts::PI), ("e", std::f64::consts::E)], _ => Vec::new() }
}

pub fn random_int_inclusive(rng_state: &mut u64, min: i64, max: i64) -> Result<i64, SpadeError> {
    if min > max { return Err(SpadeError::runtime(format!("random[min, max] requires min <= max ({min} > {max})"))); }
    if *rng_state == 0 {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0x9E37_79B9_7F4A_7C15);
        *rng_state = nanos ^ 0xA076_1D64_78BD_642F;
    }
    *rng_state = rng_state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *rng_state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^= z >> 31;
    let span = (max as i128 - min as i128 + 1) as u128;
    Ok((min as i128 + (z as u128 % span) as i128) as i64)
}
""",
    "src/vm.rs": r"""
use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::bytecode::{Chunk, CompiledModule, Constant, OpCode};
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::stdlib::{BuiltinKind, core_builtins, random_int_inclusive, stdlib_math_constants, stdlib_module_exports};
use std::cell::RefCell;
use std::collections::HashMap;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::thread;
use std::time::{Duration, Instant};

#[derive(Debug, Clone)]
pub struct ObjectInstance { pub class_idx: usize, pub fields: HashMap<String, Value> }
#[derive(Debug, Clone)]
pub struct NamespaceData { pub members: HashMap<String, Value>, pub callable_func: Option<usize> }
#[derive(Debug, Clone)]
pub enum MethodTarget { UserFunc(usize), Builtin(BuiltinKind) }

#[derive(Debug, Clone)]
pub enum Value {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    List(Rc<RefCell<Vec<Value>>>), Dic(Rc<RefCell<Vec<(String, Value)>>>),
    Object(Rc<RefCell<ObjectInstance>>), Namespace(Rc<RefCell<NamespaceData>>),
    Function(usize), Class(usize), Set(usize), Event(usize), Builtin(BuiltinKind),
    BoundMethod { receiver: Box<Value>, method: MethodTarget },
}

impl Value {
    pub fn type_name(&self) -> &'static str {
        match self {
            Value::Int(_) => "int", Value::Float(_) => "float", Value::Str(_) => "str",
            Value::Bool(_) => "bool", Value::Null => "null", Value::Raw(_) => "raw",
            Value::List(_) => "list", Value::Dic(_) => "dic", Value::Object(_) => "object",
            Value::Namespace(_) => "namespace", Value::Function(_) => "function",
            Value::Class(_) => "class", Value::Set(_) => "set", Value::Event(_) => "event",
            Value::Builtin(_) => "builtin", Value::BoundMethod { .. } => "method",
        }
    }
    pub fn matches_type(&self, ty: ValueType) -> bool {
        matches!((self, ty),
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool))
    }
    pub fn is_truthy(&self) -> bool {
        match self {
            Value::Bool(b) => *b, Value::Int(i) => *i != 0, Value::Float(f) => *f != 0.0,
            Value::Str(s) => !s.is_empty(), Value::Raw(r) => !r.is_empty(),
            Value::List(l) => !l.borrow().is_empty(), Value::Dic(d) => !d.borrow().is_empty(),
            Value::Null => false, _ => true,
        }
    }
    pub fn to_spade_string(&self) -> String {
        match self {
            Value::Int(i) => i.to_string(), Value::Float(f) => f.to_string(), Value::Str(s) => s.clone(),
            Value::Bool(b) => if *b { "True".into() } else { "False".into() },
            Value::Null => "null".into(), Value::Raw(b) => format!("raw({} bytes)", b.len()),
            Value::List(items) => {
                let p: Vec<String> = items.borrow().iter().map(|v| match v { Value::Str(s) => format!("{s:?}"), o => o.to_spade_string() }).collect();
                format!("[{}]", p.join(", "))
            }
            Value::Dic(entries) => {
                let p: Vec<String> = entries.borrow().iter().map(|(k, v)| {
                    let vs = match v { Value::Str(s) => format!("{s:?}"), o => o.to_spade_string() };
                    format!("{k:?}: {vs}")
                }).collect();
                format!("{{{}}}", p.join(", "))
            }
            Value::Object(o) => format!("<object class#{}>", o.borrow().class_idx),
            Value::Namespace(_) => "<namespace>".into(), Value::Function(i) => format!("<function#{i}>"),
            Value::Class(i) => format!("<class#{i}>"), Value::Set(i) => format!("<set#{i}>"),
            Value::Event(i) => format!("<event#{i}>"), Value::Builtin(b) => format!("<builtin {b:?}>"),
            Value::BoundMethod { .. } => "<bound method>".into(),
        }
    }
    pub fn spade_eq(&self, other: &Value) -> bool {
        match (self, other) {
            (Value::Int(a), Value::Int(b)) => a == b, (Value::Float(a), Value::Float(b)) => a == b,
            (Value::Int(a), Value::Float(b)) => (*a as f64) == *b, (Value::Float(a), Value::Int(b)) => *a == (*b as f64),
            (Value::Str(a), Value::Str(b)) => a == b, (Value::Bool(a), Value::Bool(b)) => a == b,
            (Value::Null, Value::Null) => true, (Value::Raw(a), Value::Raw(b)) => a == b,
            (Value::List(a), Value::List(b)) => {
                let (ab, bb) = (a.borrow(), b.borrow());
                ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|(x, y)| x.spade_eq(y))
            }
            (Value::Dic(a), Value::Dic(b)) => {
                let (ab, bb) = (a.borrow(), b.borrow());
                ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|((ka, va), (kb, vb))| ka == kb && va.spade_eq(vb))
            }
            _ => false,
        }
    }
}

pub trait HostIo {
    fn write_line(&mut self, text: &str);
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError>;
    fn pause(&mut self);
    fn query_key(&self, _key: &str, _query: &str) -> bool { false }
    fn query_mouse(&self, _axis: &str) -> i64 { 0 }
}

pub struct StdHostIo;
impl HostIo for StdHostIo {
    fn write_line(&mut self, text: &str) { println!("{text}"); }
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError> {
        print!("{prompt}");
        io::stdout().flush().map_err(|e| SpadeError::runtime(format!("stdout flush failed: {e}")))?;
        let mut line = String::new();
        io::stdin().lock().read_line(&mut line).map_err(|e| SpadeError::runtime(format!("stdin read failed: {e}")))?;
        while line.ends_with('\n') || line.ends_with('\r') { line.pop(); }
        Ok(line)
    }
    fn pause(&mut self) {
        print!("Press Enter to continue..."); let _ = io::stdout().flush();
        let mut buf = String::new(); let _ = io::stdin().lock().read_line(&mut buf);
    }
}

pub struct BufferHostIo {
    pub output: Vec<String>, pub inputs: Vec<String>, input_cursor: usize,
    pub key_states: HashMap<(String, String), bool>, pub mouse_pos: (i64, i64), pub pause_count: usize,
}
impl BufferHostIo {
    pub fn new(inputs: Vec<String>) -> Self {
        Self { output: Vec::new(), inputs, input_cursor: 0, key_states: HashMap::new(), mouse_pos: (0, 0), pause_count: 0 }
    }
}
impl HostIo for BufferHostIo {
    fn write_line(&mut self, text: &str) { self.output.push(text.to_string()); }
    fn read_line(&mut self, _prompt: &str) -> Result<String, SpadeError> {
        if self.input_cursor < self.inputs.len() { let v = self.inputs[self.input_cursor].clone(); self.input_cursor += 1; Ok(v) }
        else { Ok(String::new()) }
    }
    fn pause(&mut self) { self.pause_count += 1; }
    fn query_key(&self, key: &str, query: &str) -> bool { self.key_states.get(&(key.to_string(), query.to_string())).copied().unwrap_or(false) }
    fn query_mouse(&self, axis: &str) -> i64 { match axis { "x" | "X" => self.mouse_pos.0, "y" | "Y" => self.mouse_pos.1, _ => 0 } }
}

#[derive(Debug, Clone)] struct VarSlot { value: Value, locked: bool, visibility: Visibility, forced_type: Option<ValueType> }
#[derive(Debug, Clone)] struct BlockScope { vars: HashMap<String, VarSlot>, label: Option<String>, last_write: Option<Value> }
#[derive(Debug, Clone)] enum LabelEntry { Alias(String), Namespace(Rc<RefCell<NamespaceData>>) }
#[derive(Debug, Clone)] struct CallFrame { chunk: Chunk, ip: usize, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool }
#[derive(Debug, Clone)] struct TryFrame { frame_depth: usize, scope_depth: usize, catch_ip: usize, err_var: String }

pub struct Vm<'a, H: HostIo> {
    module: CompiledModule, host: &'a mut H, stack: Vec<Value>, frames: Vec<CallFrame>,
    try_stack: Vec<TryFrame>, public_vars: HashMap<String, VarSlot>, global_vars: HashMap<String, VarSlot>,
    labels: HashMap<String, LabelEntry>, builtins: HashMap<String, BuiltinKind>,
    timers: HashMap<String, Instant>, jump_counts: HashMap<usize, usize>, rng_state: u64, base_dir: Option<PathBuf>,
}

impl<'a, H: HostIo> Vm<'a, H> {
    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self {
            module, host, stack: Vec::new(), frames: Vec::new(), try_stack: Vec::new(),
            public_vars: HashMap::new(), global_vars: HashMap::new(), labels: HashMap::new(),
            builtins: core_builtins(), timers: HashMap::new(), jump_counts: HashMap::new(), rng_state: 0, base_dir,
        }
    }

    pub fn run(&mut self) -> Result<(), SpadeError> {
        let top_chunk = self.module.top_level.clone();
        self.frames.push(CallFrame {
            chunk: top_chunk, ip: 0,
            scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }],
            fn_label: None, return_to_caller: false,
        });
        self.execute_loop()?;
        if let Some(entry_idx) = self.module.entry_func {
            self.invoke_function(entry_idx, Vec::new(), Vec::new())?;
            self.execute_loop()?;
            let _ = self.stack.pop();
        }
        Ok(())
    }

    fn execute_loop(&mut self) -> Result<(), SpadeError> {
        self.run_until_depth(0)
    }

    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        while self.frames.len() > min_depth {
            let frame = self.frames.last_mut().unwrap();
            if frame.ip >= frame.chunk.code.len() {
                let finished = self.frames.pop().unwrap();
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) {
                    self.try_stack.pop();
                }
                if !finished.return_to_caller { break; }
                continue;
            }
            let ip = frame.ip;
            let op = frame.chunk.code[ip].clone();
            frame.ip += 1;
            if let Err(err) = self.step_op(op) {
                if self.try_stack.last().is_some_and(|tf| tf.frame_depth > min_depth) {
                    let tf = self.try_stack.pop().unwrap();
                    while self.frames.len() > tf.frame_depth { self.frames.pop(); }
                    let frame = self.frames.last_mut().unwrap();
                    while frame.scopes.len() > tf.scope_depth { frame.scopes.pop(); }
                    frame.scopes.push(BlockScope {
                        vars: HashMap::from([(tf.err_var, VarSlot { value: Value::Str(err.message), locked: false, visibility: Visibility::Private, forced_type: None })]),
                        label: None, last_write: None,
                    });
                    frame.ip = tf.catch_ip;
                } else {
                    return Err(err);
                }
            }
        }
        Ok(())
    }

    fn step_op(&mut self, op: OpCode) -> Result<(), SpadeError> {
        match op {
            OpCode::Halt => { self.frames.pop(); }
            OpCode::Pop => { self.stack.pop(); }
            OpCode::LoadConst(idx) => {
                let c = self.frames.last().unwrap().chunk.constants[idx].clone();
                let val = match c {
                    Constant::Int(v) => Value::Int(v), Constant::Float(v) => Value::Float(v),
                    Constant::Str(s) => Value::Str(s), Constant::Bool(b) => Value::Bool(b),
                    Constant::Null => Value::Null, Constant::Raw(r) => Value::Raw(r),
                    Constant::FuncRef(i) => Value::Function(i), Constant::ClassRef(i) => Value::Class(i),
                    Constant::EventRef(i) => Value::Event(i), Constant::SetRef(i) => Value::Set(i),
                };
                self.stack.push(val);
            }
            OpCode::MakeList(n) => {
                let start = self.stack.len().saturating_sub(n);
                let items: Vec<Value> = self.stack.drain(start..).collect();
                self.stack.push(Value::List(Rc::new(RefCell::new(items))));
            }
            OpCode::MakeDic(n) => {
                let start = self.stack.len().saturating_sub(n * 2);
                let raw: Vec<Value> = self.stack.drain(start..).collect();
                let mut entries = Vec::with_capacity(n);
                for pair in raw.chunks_exact(2) { entries.push((pair[0].to_spade_string(), pair[1].clone())); }
                self.stack.push(Value::Dic(Rc::new(RefCell::new(entries))));
            }
            OpCode::BuildFString(n) => {
                let start = self.stack.len().saturating_sub(n);
                let mut out = String::new();
                for p in self.stack.drain(start..) { out.push_str(&p.to_spade_string()); }
                self.stack.push(Value::Str(out));
            }
            OpCode::LoadVar(name) => { let val = self.resolve_var(&name)?; self.stack.push(val); }
            OpCode::DeclareVar { name, visibility, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch for '{name}': expected {ft:?}, got {}", value.type_name())));
                }
                self.declare_var_slot(name, VarSlot { value, locked, visibility, forced_type });
            }
            OpCode::StoreVar(name) => { let val = self.pop_val()?; self.store_var(&name, val)?; }
            OpCode::LockVar(name) => self.lock_var(&name)?,
            OpCode::BindLabelAlias { label, target } => {
                if let Value::Function(fn_idx) = self.resolve_var(&target)? {
                    self.labels.insert(label, LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) }))));
                } else {
                    self.labels.insert(label, LabelEntry::Alias(target));
                }
            }
            OpCode::PrepopulateLabelMembers { label, keys } => {
                let start = self.stack.len().saturating_sub(keys.len());
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                if let Some(LabelEntry::Namespace(ns)) = self.labels.get(&label) {
                    let mut map = ns.borrow_mut();
                    for (k, v) in keys.into_iter().zip(vals.into_iter()) { map.members.insert(k, v); }
                }
            }
            OpCode::PushBlockScope { label } => {
                self.frames.last_mut().unwrap().scopes.push(BlockScope { vars: HashMap::new(), label, last_write: None });
            }
            OpCode::PopBlockScope => {
                let cur_depth = self.frames.len();
                let popped = self.frames.last_mut().unwrap().scopes.pop();
                let rem_scopes = self.frames.last().unwrap().scopes.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > rem_scopes) {
                    self.try_stack.pop();
                }
                if let Some(scope) = popped && let Some(lbl) = scope.label {
                    let mut members = HashMap::new();
                    for (k, slot) in scope.vars { members.insert(k, slot.value); }
                    if let Some(w) = scope.last_write { members.entry("write".to_string()).or_insert(w); }
                    self.labels.insert(lbl, LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members, callable_func: None }))));
                }
            }
            OpCode::GetField(field) => { let obj = self.pop_val()?; let v = self.get_field(obj, &field)?; self.stack.push(v); }
            OpCode::SetField(field) => {
                let val = self.pop_val()?; let obj = self.pop_val()?;
                match obj {
                    Value::Object(inst) => { inst.borrow_mut().fields.insert(field, val); }
                    Value::Dic(entries) => {
                        let mut d = entries.borrow_mut();
                        if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &field) { *ex = val; } else { d.push((field, val)); }
                    }
                    Value::Namespace(ns) => { ns.borrow_mut().members.insert(field, val); }
                    other => return Err(SpadeError::runtime(format!("Cannot set field '{field}' on {}", other.type_name()))),
                }
            }
            OpCode::SetIndex => {
                let val = self.pop_val()?; let idx = self.pop_val()?; let obj = self.pop_val()?;
                match (obj, idx) {
                    (Value::List(list), Value::Int(i)) => {
                        let mut l = list.borrow_mut();
                        if i < 0 || (i as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {i} out of bounds"))); }
                        l[i as usize] = val;
                    }
                    (Value::Dic(dic), key) => {
                        let ks = key.to_spade_string(); let mut d = dic.borrow_mut();
                        if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                    }
                    (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                }
            }
            OpCode::Add => self.binary_add()?,
            OpCode::Sub => self.binary_num(i64::checked_sub, |a, b| a - b)?,
            OpCode::Mul => self.binary_num(i64::checked_mul, |a, b| a * b)?,
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
            OpCode::Eq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.spade_eq(&b))); }
            OpCode::Neq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(!a.spade_eq(&b))); }
            OpCode::Lt => self.binary_cmp(|a, b| a < b, |a, b| a < b)?,
            OpCode::Gt => self.binary_cmp(|a, b| a > b, |a, b| a > b)?,
            OpCode::Lte => self.binary_cmp(|a, b| a <= b, |a, b| a <= b)?,
            OpCode::Gte => self.binary_cmp(|a, b| a >= b, |a, b| a >= b)?,
            OpCode::And => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() && b.is_truthy())); }
            OpCode::Or => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() || b.is_truthy())); }
            OpCode::Not => { let a = self.pop_val()?; self.stack.push(Value::Bool(!a.is_truthy())); }
            OpCode::Neg => match self.pop_val()? {
                Value::Int(i) => self.stack.push(Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?)), Value::Float(f) => self.stack.push(Value::Float(-f)),
                o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
            },
            OpCode::Call { pos_argc, named_keys } => {
                let ns = self.stack.len().saturating_sub(named_keys.len());
                let nvals: Vec<Value> = self.stack.drain(ns..).collect();
                let named: Vec<(String, Value)> = named_keys.into_iter().zip(nvals).collect();
                let ps = self.stack.len().saturating_sub(pos_argc);
                let pos_args: Vec<Value> = self.stack.drain(ps..).collect();
                let callee = self.pop_val()?;
                self.invoke_value(callee, pos_args, named)?;
            }
            OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, target)?); }
            OpCode::FileOp(keys) => {
                let start = self.stack.len().saturating_sub(keys.len());
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                let res = self.exec_file_op(keys, vals)?;
                self.stack.push(res);
            }
            OpCode::Random => {
                let max = as_int(&self.pop_val()?)?; let min = as_int(&self.pop_val()?)?;
                self.stack.push(Value::Int(random_int_inclusive(&mut self.rng_state, min, max)?));
            }
            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                self.stack.push(Value::Float(self.timers.get(&id).map(|t| t.elapsed().as_secs_f64()).unwrap_or(0.0)));
            }
            OpCode::TimerCmd(action) => {
                let id = self.pop_val()?.to_spade_string();
                match action.as_str() {
                    "start" => { self.timers.insert(id, Instant::now()); }
                    "clear" | "reset" | "stop" => { self.timers.remove(&id); }
                    other => return Err(SpadeError::runtime(format!("Unknown timer action '{other}'"))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::KeyQuery(query) => { let key = self.pop_val()?.to_spade_string(); let r = self.host.query_key(&key, &query); self.stack.push(Value::Bool(r)); }
            OpCode::MouseQuery(axis) => { let v = self.host.query_mouse(&axis); self.stack.push(Value::Int(v)); }
            OpCode::Jump(target) => { self.frames.last_mut().unwrap().ip = target; }
            OpCode::JumpIfFalse(target) => { if !self.pop_val()?.is_truthy() { self.frames.last_mut().unwrap().ip = target; } }
            OpCode::JumpSource { site_id, stop_at } => {
                let col_raw = as_int(&self.pop_val()?)?;
                let line_raw = as_int(&self.pop_val()?)?;
                if col_raw < 0 || line_raw < 0 {
                    return Err(SpadeError::runtime(format!("Invalid jump target line[{line_raw}], col[{col_raw}]")));
                }
                let (target_col, target_line) = (col_raw as usize, line_raw as usize);
                let count = self.jump_counts.get(&site_id).copied().unwrap_or(0);
                if stop_at.is_some_and(|limit| count >= limit) {
                    self.jump_counts.insert(site_id, 0);
                } else {
                    self.jump_counts.insert(site_id, count + 1);
                    let frame = self.frames.last_mut().unwrap();
                    if let Some(sp) = frame.chunk.source_map.iter()
                        .find(|sp| sp.line > target_line || (sp.line == target_line && sp.col >= target_col))
                        .or_else(|| frame.chunk.source_map.iter().find(|sp| sp.line >= target_line))
                    {
                        frame.ip = sp.ip;
                        while frame.scopes.len() > 1 { frame.scopes.pop(); }
                    } else {
                        return Err(SpadeError::runtime(format!("line[{target_line}], col[{target_col}] target not found")));
                    }
                }
            }
            OpCode::PushTry { catch_ip, err_var } => {
                let f = self.frames.len(); let s = self.frames.last().unwrap().scopes.len();
                self.try_stack.push(TryFrame { frame_depth: f, scope_depth: s, catch_ip, err_var });
            }
            OpCode::PopTry => { self.try_stack.pop(); }
            OpCode::Return(ret_type) => {
                let mut val = self.pop_val()?;
                if let Some(rt) = ret_type && !val.matches_type(rt) { val = cast_value(val, rt)?; }
                let finished = self.frames.pop().unwrap();
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) {
                    self.try_stack.pop();
                }
                if let Some(lbl) = finished.fn_label
                    && let Some(LabelEntry::Namespace(ns)) = self.labels.get(&lbl)
                    && let Some(root_scope) = finished.scopes.first()
                {
                    let mut map = ns.borrow_mut();
                    for (k, slot) in &root_scope.vars {
                        if slot.visibility == Visibility::Private { map.members.insert(k.clone(), slot.value.clone()); }
                    }
                }
                if finished.return_to_caller { self.stack.push(val); } else { self.frames.clear(); }
            }
            OpCode::Import(m) => self.exec_import(&m)?,
            OpCode::RunEvent(ev_name) => {
                let Value::Event(ev_idx) = self.resolve_var(&ev_name)? else { return Err(SpadeError::runtime(format!("'{ev_name}' is not an event"))); };
                let chunk = self.module.events[ev_idx].chunk.clone();
                let target_depth = self.frames.len();
                self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
                self.run_until_depth(target_depth)?;
                let _ = self.stack.pop();
            }
        }
        Ok(())
    }

    fn pop_val(&mut self) -> Result<Value, SpadeError> { self.stack.pop().ok_or_else(|| SpadeError::runtime("VM stack underflow")) }

    fn declare_var_slot(&mut self, name: String, slot: VarSlot) {
        match slot.visibility {
            Visibility::Global => { self.global_vars.insert(name, slot); }
            Visibility::Public => { self.public_vars.insert(name, slot); }
            Visibility::Private => { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().vars.insert(name, slot); }
            Visibility::Default => {
                let is_top_level = self.frames.len() == 1 && self.frames.last().unwrap().scopes.len() == 1;
                if is_top_level { self.public_vars.insert(name, slot); }
                else { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().vars.insert(name, slot); }
            }
        }
    }

    fn resolve_var(&self, name: &str) -> Result<Value, SpadeError> {
        if let Some(frame) = self.frames.last() {
            for scope in frame.scopes.iter().rev() {
                if let Some(slot) = scope.vars.get(name) { return Ok(slot.value.clone()); }
            }
        }
        if let Some(slot) = self.public_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(slot) = self.global_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(lbl) = self.labels.get(name) {
            return match lbl { LabelEntry::Alias(t) => self.resolve_var(t), LabelEntry::Namespace(ns) => Ok(Value::Namespace(Rc::clone(ns))) };
        }
        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }
        Err(SpadeError::runtime(format!("Undefined identifier '{name}'")))
    }

    fn store_var(&mut self, name: &str, value: Value) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.vars.get_mut(name) { return assign_slot(name, slot, value); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(slot) = self.global_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(LabelEntry::Alias(target)) = self.labels.get(name).cloned() { return self.store_var(&target, value); }
        Err(SpadeError::runtime(format!("Cannot assign to undeclared variable '{name}'")))
    }

    fn lock_var(&mut self, name: &str) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.vars.get_mut(name) { slot.locked = true; return Ok(()); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        if let Some(slot) = self.global_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        Err(SpadeError::runtime(format!("Cannot lock undeclared variable '{name}'")))
    }

    fn get_field(&self, obj: Value, field: &str) -> Result<Value, SpadeError> {
        match obj {
            Value::Namespace(ns) => ns.borrow().members.get(field).cloned().ok_or_else(|| SpadeError::runtime(format!("Namespace has no member '{field}'"))),
            Value::Object(ref inst) => {
                let b = inst.borrow();
                if let Some(v) = b.fields.get(field) { return Ok(v.clone()); }
                let cls = &self.module.classes[b.class_idx];
                if let Some((_, fn_idx)) = cls.methods.iter().find(|(m, _)| m == field) {
                    return Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::UserFunc(*fn_idx) });
                }
                Err(SpadeError::runtime(format!("Class '{}' has no field/method '{field}'", cls.name)))
            }
            Value::List(_) => {
                let kind = match field {
                    "add" | "append" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,
                    "remove" => BuiltinKind::ListRemove, "clear" => BuiltinKind::ListClear,
                    "len" | "length" => BuiltinKind::Len,
                    _ => return Err(SpadeError::runtime(format!("List has no method '{field}'"))),
                };
                Ok(Value::BoundMethod { receiver: Box::new(obj), method: MethodTarget::Builtin(kind) })
            }
            Value::Dic(ref d) => match field {
                "keys" => Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::Builtin(BuiltinKind::DicKeys) }),
                "has" => Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::Builtin(BuiltinKind::DicHas) }),
                _ => d.borrow().iter().find(|(k, _)| k == field).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Dic has no key '{field}'"))),
            },
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),
        }
    }

    fn invoke_value(&mut self, callee: Value, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        match callee {
            Value::Function(fn_idx) => self.invoke_function(fn_idx, pos_args, named_args),
            Value::Namespace(ns) => match ns.borrow().callable_func {
                Some(idx) => self.invoke_function(idx, pos_args, named_args),
                None => Err(SpadeError::runtime("Namespace label is not callable")),
            },
            Value::Class(cls_idx) => self.instantiate_class(cls_idx, pos_args),
            Value::Set(set_idx) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("set[key] expects 1 argument")); }
                let res = self.invoke_set(set_idx, pos_args.into_iter().next().unwrap())?;
                self.stack.push(res); Ok(())
            }
            Value::Builtin(kind) => { let r = self.invoke_builtin(kind, None, pos_args)?; self.stack.push(r); Ok(()) }
            Value::BoundMethod { receiver, method } => match method {
                MethodTarget::Builtin(kind) => { let r = self.invoke_builtin(kind, Some(*receiver), pos_args)?; self.stack.push(r); Ok(()) }
                MethodTarget::UserFunc(fn_idx) => {
                    let mut all = vec![*receiver]; all.extend(pos_args);
                    self.invoke_function(fn_idx, all, named_args)
                }
            },
            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?; let l = list.borrow();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {idx} out of bounds"))); }
                self.stack.push(l[idx as usize].clone()); Ok(())
            }
            Value::Dic(dic) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("Dic lookup expects 1 key")); }
                let key = pos_args[0].to_spade_string();
                let val = dic.borrow().iter().find(|(k, _)| k == &key).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Key '{key}' not found in dic")))?;
                self.stack.push(val); Ok(())
            }
            Value::Str(s) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("String index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                if idx < 0 { return Err(SpadeError::runtime(format!("String index {idx} out of bounds"))); }
                let ch = s.chars().nth(idx as usize).ok_or_else(|| SpadeError::runtime(format!("String index {idx} out of bounds")))?;
                self.stack.push(Value::Str(ch.to_string())); Ok(())
            }
            other => Err(SpadeError::runtime(format!("{} is not callable or indexable", other.type_name()))),
        }
    }

    fn invoke_function(&mut self, fn_idx: usize, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        let proto = self.module.functions[fn_idx].clone();
        let mut vars = HashMap::new();
        let mut pos_iter = pos_args.into_iter();
        let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
        for param in &proto.params {
            match param {
                ParamSpec::Positional(name) => {
                    vars.insert(name.clone(), VarSlot { value: pos_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
                }
                ParamSpec::NamedAlias { external_key, local_name } => {
                    let val = named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null);
                    vars.insert(local_name.clone(), VarSlot { value: val, locked: false, visibility: Visibility::Private, forced_type: None });
                }
            }
        }
        self.frames.push(CallFrame { chunk: proto.chunk, ip: 0, scopes: vec![BlockScope { vars, label: None, last_write: None }], fn_label: proto.label, return_to_caller: true });
        Ok(())
    }

    fn instantiate_class(&mut self, cls_idx: usize, pos_args: Vec<Value>) -> Result<(), SpadeError> {
        let cls = self.module.classes[cls_idx].clone();
        let obj = Value::Object(Rc::new(RefCell::new(ObjectInstance { class_idx: cls_idx, fields: HashMap::new() })));
        if let Some((_, loadout_idx)) = cls.methods.iter().find(|(m, _)| m == "_loadout_") {
            let loadout_fn = self.module.functions[*loadout_idx].clone();
            let mut vars = HashMap::new();
            vars.insert("self".to_string(), VarSlot { value: obj.clone(), locked: false, visibility: Visibility::Private, forced_type: None });
            let mut arg_iter = pos_args.into_iter();
            for p in &cls.params {
                if p == "self" { continue; }
                vars.insert(p.clone(), VarSlot { value: arg_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
            }
            let target_depth = self.frames.len();
            self.frames.push(CallFrame { chunk: loadout_fn.chunk, ip: 0, scopes: vec![BlockScope { vars, label: None, last_write: None }], fn_label: None, return_to_caller: true });
            self.run_until_depth(target_depth)?;
            let _ = self.stack.pop();
        }
        self.stack.push(obj); Ok(())
    }

    fn invoke_set(&mut self, set_idx: usize, key: Value) -> Result<Value, SpadeError> {
        let set_proto = self.module.sets[set_idx].clone();
        for (i, expr_chunk) in set_proto.case_exprs.into_iter().enumerate() {
            if self.eval_subchunk(expr_chunk)?.spade_eq(&key) {
                let _ = self.eval_subchunk(set_proto.case_bodies[i].clone())?;
                return Ok(key);
            }
        }
        Ok(Value::Null)
    }

    fn eval_subchunk(&mut self, chunk: Chunk) -> Result<Value, SpadeError> {
        let target_depth = self.frames.len();
        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![BlockScope { vars: HashMap::new(), label: None, last_write: None }], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;
        Ok(self.stack.pop().unwrap_or(Value::Null))
    }

    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>) -> Result<Value, SpadeError> {
        match kind {
            BuiltinKind::Write => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                self.host.write_line(&text);
                let out_val = if args.len() == 1 { args.into_iter().next().unwrap() } else { Value::Str(text) };
                if let Some(frame) = self.frames.last_mut() && let Some(scope) = frame.scopes.last_mut() { scope.last_write = Some(out_val.clone()); }
                Ok(out_val)
            }
            BuiltinKind::Input => Ok(Value::Str(self.host.read_line(&args.first().map(|v| v.to_spade_string()).unwrap_or_default())?)),
            BuiltinKind::Pause => { self.host.pause(); Ok(Value::Null) }
            BuiltinKind::Seconds => Ok(Value::Float(args.first().map(as_float).transpose()?.unwrap_or(0.0))),
            BuiltinKind::Wait => {
                let secs = args.first().map(as_float).transpose()?.unwrap_or(0.0);
                if secs > 0.0 { thread::sleep(Duration::from_secs_f64(secs)); }
                Ok(Value::Null)
            }
            BuiltinKind::Len => {
                let target = receiver.or_else(|| args.into_iter().next()).unwrap_or(Value::Null);
                let len = match target {
                    Value::Str(s) => s.chars().count() as i64, Value::List(l) => l.borrow().len() as i64,
                    Value::Dic(d) => d.borrow().len() as i64, Value::Raw(r) => r.len() as i64,
                    other => return Err(SpadeError::runtime(format!("len[] not supported for {}", other.type_name()))),
                };
                Ok(Value::Int(len))
            }
            BuiltinKind::TypeOf => Ok(Value::Str(args.first().cloned().unwrap_or(Value::Null).type_name().to_string())),
            BuiltinKind::ListAdd => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                for item in args { list.borrow_mut().push(item); }
                Ok(Value::List(list))
            }
            BuiltinKind::ListPop => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                Ok(list.borrow_mut().pop().unwrap_or(Value::Null))
            }
            BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                let mut l = list.borrow_mut();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime("List remove out of bounds")); }
                Ok(l.remove(idx as usize))
            }
            BuiltinKind::ListClear => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().clear(); Ok(Value::Null)
            }
            BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(dic.borrow().iter().map(|(k, _)| Value::Str(k.clone())).collect()))))
            }
            BuiltinKind::DicHas => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let key = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(dic.borrow().iter().any(|(k, _)| k == &key)))
            }
            BuiltinKind::MathSqrt => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sqrt())),
            BuiltinKind::MathAbs => match args.first().unwrap_or(&Value::Int(0)) {
                Value::Int(i) => Ok(Value::Int(i.abs())), Value::Float(f) => Ok(Value::Float(f.abs())),
                o => Err(SpadeError::runtime(format!("abs expects number, got {}", o.type_name()))),
            },
            BuiltinKind::MathPow => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.powf(as_float(args.get(1).unwrap_or(&Value::Int(1)))?))),
            BuiltinKind::MathFloor => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.floor() as i64)),
            BuiltinKind::MathCeil => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.ceil() as i64)),
            BuiltinKind::MathSin => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sin())),
            BuiltinKind::MathCos => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.cos())),
            BuiltinKind::StrUpper => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase())),
            BuiltinKind::StrLower => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase())),
            BuiltinKind::StrTrim => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string())),
            BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());
                Ok(Value::List(Rc::new(RefCell::new(s.split(&sep).map(|p| Value::Str(p.to_string())).collect()))))
            }
        }
    }

    fn exec_file_op(&mut self, keys: Vec<String>, vals: Vec<Value>) -> Result<Value, SpadeError> {
        let (mut mode, mut path, mut raw, mut content) = (String::from("r"), None, false, None);
        for (k, v) in keys.into_iter().zip(vals.into_iter()) {
            match k.as_str() {
                "m" | "mode" => mode = v.to_spade_string(),
                "p" | "path" => path = Some(v.to_spade_string()),
                "raw" => raw = v.is_truthy(),
                "w" | "write" | "content" => content = Some(v),
                other => return Err(SpadeError::runtime(format!("Unknown file[...] option '{other}'"))),
            }
        }
        let path = path.ok_or_else(|| SpadeError::runtime("file[...] requires 'path' or 'p'"))?;
        match mode.as_str() {
            "r" | "read" => if raw {
                Ok(Value::Raw(fs::read(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?))
            } else {
                Ok(Value::Str(fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?))
            },
            "w" | "write" => {
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => fs::write(&path, b).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                        other => fs::write(&path, other.to_spade_string()).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                    }
                } else {
                    OpenOptions::new().write(true).create(true).truncate(true).open(&path)
                        .map_err(|e| SpadeError::runtime(format!("Failed to create '{path}': {e}")))?;
                }
                Ok(Value::Bool(true))
            }
            "a" | "append" => {
                let mut f = OpenOptions::new().create(true).append(true).open(&path)
                    .map_err(|e| SpadeError::runtime(format!("Failed to open '{path}': {e}")))?;
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => f.write_all(&b).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                        other => f.write_all(other.to_spade_string().as_bytes()).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                    }
                }
                Ok(Value::Bool(true))
            }
            other => Err(SpadeError::runtime(format!("Unsupported file mode '{other}'"))),
        }
    }

    fn exec_import(&mut self, module_name: &str) -> Result<(), SpadeError> {
        if let Some(exports) = stdlib_module_exports(module_name) {
            let mut members = HashMap::new();
            for (fn_name, kind) in exports {
                members.insert(fn_name.to_string(), Value::Builtin(kind.clone()));
                self.public_vars.insert(fn_name.to_string(), VarSlot { value: Value::Builtin(kind), locked: false, visibility: Visibility::Public, forced_type: None });
            }
            for (cname, cval) in stdlib_math_constants(module_name) {
                members.insert(cname.to_string(), Value::Float(cval));
                self.public_vars.insert(cname.to_string(), VarSlot { value: Value::Float(cval), locked: true, visibility: Visibility::Public, forced_type: Some(ValueType::Float) });
            }
            if let Some(short) = module_name.split('.').next_back() {
                self.labels.insert(short.to_string(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members, callable_func: None }))));
            }
            return Ok(());
        }
        let mut candidates = Vec::new();
        if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
        }
        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);
        let Some(path) = candidates.into_iter().find(|p| p.is_file()) else {
            return Err(SpadeError::runtime(format!("Module '{module_name}' not found")));
        };
        let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
        let program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        let imported_mod = Compiler::new().compile(&program)?;
        let mut sub_vm = Vm::new(imported_mod, self.host, path.parent().map(|p| p.to_path_buf()));
        sub_vm.run()?;
        let fn_off = self.module.functions.len();
        let cls_off = self.module.classes.len();
        let set_off = self.module.sets.len();
        let ev_off = self.module.events.len();
        let mut im = sub_vm.module;
        rebase_module(&mut im, fn_off, cls_off, set_off, ev_off);
        self.module.functions.extend(im.functions);
        self.module.classes.extend(im.classes);
        self.module.sets.extend(im.sets);
        self.module.events.extend(im.events);
        for (k, mut slot) in sub_vm.global_vars {
            rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
            self.global_vars.insert(k, slot);
        }
        Ok(())
    }

    fn binary_add(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x + y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 + y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x + y as f64),
            (Value::Str(x), o) => Value::Str(format!("{x}{}", o.to_spade_string())),
            (o, Value::Str(y)) => Value::Str(format!("{}{y}", o.to_spade_string())),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot add {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_num(&mut self, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(float_op(x, y)),
            (Value::Int(x), Value::Float(y)) => Value::Float(float_op(x as f64, y)),
            (Value::Float(x), Value::Int(y)) => Value::Float(float_op(x, y as f64)),
            (x, y) => return Err(SpadeError::runtime(format!("Numeric op invalid on {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_div(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Division by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_div(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '/'"))?), (Value::Float(x), Value::Float(y)) => Value::Float(x / y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 / y), (Value::Float(x), Value::Int(y)) => Value::Float(x / y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot divide {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_mod(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Modulo by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_rem(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '%'"))?), (Value::Float(x), Value::Float(y)) => Value::Float(x % y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 % y), (Value::Float(x), Value::Int(y)) => Value::Float(x % y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot modulo {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_cmp(&mut self, int_cmp: fn(i64, i64) -> bool, float_cmp: fn(f64, f64) -> bool) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => int_cmp(x, y), (Value::Float(x), Value::Float(y)) => float_cmp(x, y),
            (Value::Int(x), Value::Float(y)) => float_cmp(x as f64, y), (Value::Float(x), Value::Int(y)) => float_cmp(x, y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(Value::Bool(res)); Ok(())
    }
}

fn rebase_chunk(chunk: &mut Chunk, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    for c in &mut chunk.constants {
        match c {
            Constant::FuncRef(i) => *i += fn_off,
            Constant::ClassRef(i) => *i += cls_off,
            Constant::SetRef(i) => *i += set_off,
            Constant::EventRef(i) => *i += ev_off,
            _ => {}
        }
    }
}

fn rebase_module(m: &mut CompiledModule, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    rebase_chunk(&mut m.top_level, fn_off, cls_off, set_off, ev_off);
    for f in &mut m.functions { rebase_chunk(&mut f.chunk, fn_off, cls_off, set_off, ev_off); }
    for c in &mut m.classes { for (_, idx) in &mut c.methods { *idx += fn_off; } }
    for s in &mut m.sets {
        for ce in &mut s.case_exprs { rebase_chunk(ce, fn_off, cls_off, set_off, ev_off); }
        for cb in &mut s.case_bodies { rebase_chunk(cb, fn_off, cls_off, set_off, ev_off); }
    }
    for e in &mut m.events { rebase_chunk(&mut e.chunk, fn_off, cls_off, set_off, ev_off); }
}

fn rebase_value(val: &mut Value, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    match val {
        Value::Function(i) => *i += fn_off,
        Value::Class(i) => *i += cls_off,
        Value::Set(i) => *i += set_off,
        Value::Event(i) => *i += ev_off,
        Value::Object(inst) => {
            let mut b = inst.borrow_mut();
            b.class_idx += cls_off;
            for v in b.fields.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::List(l) => for v in l.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Dic(d) => for (_, v) in d.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Namespace(ns) => {
            let mut n = ns.borrow_mut();
            if let Some(i) = &mut n.callable_func { *i += fn_off; }
            for v in n.members.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::BoundMethod { receiver, method } => {
            rebase_value(receiver, fn_off, cls_off, set_off, ev_off);
            if let MethodTarget::UserFunc(i) = method { *i += fn_off; }
        }
        _ => {}
    }
}

fn assign_slot(name: &str, slot: &mut VarSlot, value: Value) -> Result<(), SpadeError> {
    if slot.locked { return Err(SpadeError::runtime(format!("Cannot modify locked variable '{name}'"))); }
    if let Some(ft) = slot.forced_type && !value.matches_type(ft) {
        return Err(SpadeError::runtime(format!("Type mismatch assigning '{name}': expected {ft:?}, got {}", value.type_name())));
    }
    slot.value = value; Ok(())
}

fn as_int(val: &Value) -> Result<i64, SpadeError> {
    match val { Value::Int(i) => Ok(*i), Value::Float(f) => Ok(*f as i64), Value::Bool(b) => Ok(i64::from(*b)), o => Err(SpadeError::runtime(format!("Expected int, got {}", o.type_name()))) }
}
fn as_float(val: &Value) -> Result<f64, SpadeError> {
    match val { Value::Float(f) => Ok(*f), Value::Int(i) => Ok(*i as f64), o => Err(SpadeError::runtime(format!("Expected float/int, got {}", o.type_name()))) }
}

fn cast_value(val: Value, target: ValueType) -> Result<Value, SpadeError> {
    Ok(match target {
        ValueType::Str => Value::Str(val.to_spade_string()),
        ValueType::Int => match val {
            Value::Int(i) => Value::Int(i), Value::Float(f) => Value::Int(f as i64), Value::Bool(b) => Value::Int(i64::from(b)),
            Value::Str(s) => Value::Int(s.trim().parse::<i64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to int")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to int", o.type_name()))),
        },
        ValueType::Float => match val {
            Value::Float(f) => Value::Float(f), Value::Int(i) => Value::Float(i as f64),
            Value::Str(s) => Value::Float(s.trim().parse::<f64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to float")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to float", o.type_name()))),
        },
        ValueType::Bool => Value::Bool(val.is_truthy()),
        ValueType::Raw => match val { Value::Raw(r) => Value::Raw(r), Value::Str(s) => Value::Raw(s.into_bytes()), o => return Err(SpadeError::runtime(format!("Cannot cast {} to raw", o.type_name()))) },
        ValueType::Null => Value::Null,
        ValueType::List => match val { Value::List(l) => Value::List(l), Value::Str(s) => Value::List(Rc::new(RefCell::new(s.chars().map(|c| Value::Str(c.to_string())).collect()))), o => Value::List(Rc::new(RefCell::new(vec![o]))) },
        ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!("Cannot cast {} to dic", o.type_name()))) },
    })
}
""",
    "src/lib.rs": r"""
pub mod ast;
pub mod bytecode;
pub mod compiler;
pub mod lexer;
pub mod parser;
pub mod span;
pub mod stdlib;
pub mod token;
pub mod vm;

use crate::bytecode::CompiledModule;
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::token::Token;
use crate::vm::{BufferHostIo, HostIo, StdHostIo, Vm};
use std::path::PathBuf;

pub fn tokenize_source(src: &str) -> Result<Vec<Token>, SpadeError> { Lexer::new(src).tokenize() }
pub fn compile_source(src: &str) -> Result<CompiledModule, SpadeError> {
    Compiler::new().compile(&Parser::new(tokenize_source(src)?).parse_program()?)
}
pub fn run_source(src: &str, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    let mut host = StdHostIo; Vm::new(compile_source(src)?, &mut host, base_dir).run()
}
pub fn run_source_captured(src: &str, inputs: Vec<String>, base_dir: Option<PathBuf>) -> Result<BufferHostIo, SpadeError> {
    let module = compile_source(src)?;
    let mut host = BufferHostIo::new(inputs);
    Vm::new(module, &mut host, base_dir).run()?;
    Ok(host)
}
pub fn run_module_with_host<H: HostIo>(module: CompiledModule, host: &mut H, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    Vm::new(module, host, base_dir).run()
}
""",
    "src/main.rs": r"""
use spadescript::bytecode::CompiledModule;
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;

fn print_usage() {
    eprintln!("SpadeScript Compiler & VM\nUsage:\n\tspadescript run <file.ss|file.ssbc>\n\tspadescript compile <file.ss> [-o <out.ssbc>]\n\tspadescript disasm <file.ss|file.ssbc>\n\tspadescript tokens <file.ss>");
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 { print_usage(); process::exit(1); }
    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let result = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            tokenize_source(&src).map(|tokens| { for t in tokens { println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind); } })
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else { input_path.with_extension("ssbc") };
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                println!("Compiled -> {}", out.display()); Ok(())
            })
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => load_module(&input_path).and_then(|m| {
            let mut host = StdHostIo;
            Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
        }),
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
""",
    "tests/spadescript_tests.rs": r"""
use spadescript::bytecode::CompiledModule;
use spadescript::token::TokenKind;
use spadescript::vm::{BufferHostIo, Vm};
use spadescript::{compile_source, run_source_captured, tokenize_source};
use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

#[test]
fn test_tokenizer_comments_and_strings() {
    let src = r#"
        // line comment
        /* big ass comment */
        write["test"];
        write[r"903890fu90gf''' "" dhuidhd"];
        write[f"hello, i am f(name)"];
    "#;
    let tokens = tokenize_source(src).expect("tokenize failed");
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::Str(s) if s == "test")));
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::RawStr(s) if s.contains("dhuidhd"))));
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::FStr(s) if s.contains("f(name)"))));
}

#[test]
fn test_variables_lock_and_cast() {
    let src = r#"
        var name[str] = ["gopa"]; var num = [50]; var fval[float] = [0.18393]; var empty[int] = [int];
        lock var locked_v = ["ooo"]; lock num;
        write[name]; write[cast[num, str]]; write[cast[num, string]]; write[fval]; write[empty];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["gopa", "50", "50", "0.18393", "0"]);
    assert!(run_source_captured("lock var x = [1]; x = 2;", vec![], None).is_err());
}

#[test]
fn test_control_flow_and_loops() {
    let src = r#"
        if[1 = 1] then { write["pandi"]; } else if { write["gopa"]; } else { write["ooo"]; };
        var i = [0];
        while[i < 3] then { i = i + 1; if[i = 2] then { break[]; }; };
        write[i];
        loop[3] { write["hai :3"]; };
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["pandi", "2", "hai :3", "hai :3", "hai :3"]);
}

#[test]
fn test_sets_and_functions() {
    let src = r#"
        set["jara"] { case[1] { write[1]; }; case[2] { write[":D"]; }; case[3] { write["haiwa"]; }; };
        var r = [jara[1]]; write[r]; jara[2];
        define gopal[a, b | somethinghere: c] { return[a + b + c] | [int]; };
        write[gopal[10, 20 | somethinghere: 5]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["1", "1", ":D", "35"]);
}

#[test]
fn test_classes_and_program_init() {
    let src = r#"
        class fruits[a, b, c, self] {
            define _loadout_ { self.a = a self.b = b self.c = c };
            define egg[self] { write[self.a] };
        };
        program initalize[] {
            var f = [fruits["apple", "banana", "cherry"]];
            f.egg[]; write[f.c];
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["apple", "cherry"]);
}

#[test]
fn test_labels_visibility_and_closures() {
    let src = r#"
        if[0 = 0] then (label: "gogo") { private var name[str] = ["meow"]; write[name]; };
        write[gogo.write];
        var name[str] = ["kaddy"](label: "ah"); write[name]; write[ah];
        define gopaal[a, b, c](label: "meow") { private var item[str] = ["oreo"]; return[f"i like f(item), f(a), f(b), f(c)"]; };
        write[meow.item]; write[meow["a", "ooo", "meow"]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["meow", "meow", "kaddy", "kaddy", "oreo", "i like oreo, a, ooo, meow"]);
}

#[test]
fn test_lists_dics_stdlib_and_attempt_file() {
    let tmp = std::env::temp_dir().join(format!("ss_test_{}.txt", SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()));
    let p = tmp.to_string_lossy().replace('\\', "/");
    let src = format!(r#"
        get "ss.math";
        var list[list] = ["meow", "cats", "something"]; list.add["egg"]; list.append["toast"]; write[list[4]];
        var dih[dic] = [{{"pool": ":3", "meow": "cat", "number": 10}}]; write[dih["pool"]]; write[dih.number];
        attempt {{ file[m:"r" | p:"{p}.missing"]; }} handle[error] {{ write["caught"]; }};
        file[m:"w" | p:"{p}" | w:"hai :D"];
        write[file[mode;"read" | path:"{p}" | raw:False]];
        write[sqrt[16]];
    "#);
    let host = run_source_captured(&src, vec![], None).expect("run failed");
    let _ = fs::remove_file(&tmp);
    assert_eq!(host.output, vec!["toast", ":3", "10", "caught", "hai :D", "4"]);
}

#[test]
fn test_events_timers_input_random_and_line_jump() {
    let src = r#"
        write["hi"];
        line[line[1], col[1] | stopAt[loop: 2]];
        event something { write["meow"]; };
        run_event[something];
        write[input["echo: "]];
        start_timer<"1">[]; var t = [<timer | "1">]; timer<"1">[clear];
        var r = [<random[1, 10]>]; write[r >= 1 and r <= 10];
        write[<key | "a", was_pressed>]; write[<Mouse | x>];
    "#;
    let decoded = CompiledModule::from_bytes(&compile_source(src).unwrap().to_bytes()).unwrap();
    let mut host = BufferHostIo::new(vec!["echoed".into()]);
    host.key_states.insert(("a".into(), "was_pressed".into()), true);
    host.mouse_pos = (120, 240);
    Vm::new(decoded, &mut host, None).run().unwrap();
    assert_eq!(host.output, vec!["hi", "hi", "hi", "meow", "echoed", "True", "True", "120"]);
}
""",
    "examples/hello.ss": r"""
get "ss.math";
define greet[who | mood: feel] { return[f"Hello f(who)! Mood: f(feel)"]; };
program initalize[] {
    var items[list] = ["spade", "script"]; items.add["rust"];
    write[greet["World" | mood: "awesome"]];
    write[f"sqrt(25) = f(sqrt[25]), items = f(items)"];
};
""",
}

def write_project(root: Path) -> None:
    print(f"[1/4] Writing SpadeScript project into: {root}")
    for rel, content in FILES.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content.lstrip("\n").rstrip("\n") + "\n", encoding="utf-8")
        print(f"  wrote {rel}")

def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env

def run_cmd(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print(f"  $ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=cwd, env=env, check=True)

def parse_rustc_version(rustc_bin: str, env: dict[str, str]) -> tuple[int, int, int] | None:
    try:
        out = subprocess.check_output([rustc_bin, "--version"], env=env, text=True).strip()
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
        return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None
    except Exception:
        return None

def ensure_unix_build_deps(env: dict[str, str]) -> None:
    sys_name = platform.system()
    if sys_name == "Linux":
        need_cc = shutil.which("cc", path=env.get("PATH")) is None and shutil.which("gcc", path=env.get("PATH")) is None
        need_curl = shutil.which("curl", path=env.get("PATH")) is None
        if not need_cc and not need_curl:
            return
        print("[2/4] Installing missing Linux C linker / curl prerequisites...")
        sudo = ["sudo"] if os.geteuid() != 0 and shutil.which("sudo") else []
        if shutil.which("apt-get"):
            run_cmd(sudo + ["apt-get", "update"], env=env)
            run_cmd(sudo + ["apt-get", "install", "-y", "build-essential", "curl", "ca-certificates"], env=env)
        elif shutil.which("dnf"):
            run_cmd(sudo + ["dnf", "install", "-y", "gcc", "curl", "ca-certificates"], env=env)
        elif shutil.which("pacman"):
            run_cmd(sudo + ["pacman", "-Sy", "--noconfirm", "base-devel", "curl"], env=env)
    elif sys_name == "Darwin":
        if subprocess.run(["xcode-select", "-p"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            subprocess.run(["xcode-select", "--install"], check=False)

def ensure_rust_installed() -> dict[str, str]:
    env = cargo_env()
    cargo, rustc = shutil.which("cargo", path=env.get("PATH")), shutil.which("rustc", path=env.get("PATH"))
    if cargo and rustc:
        ver = parse_rustc_version(rustc, env)
        if ver and ver >= MIN_RUST_VERSION:
            print(f"[2/4] Found Rust {ver[0]}.{ver[1]}.{ver[2]} (>= 1.85.0)")
            return env
        rustup = shutil.which("rustup", path=env.get("PATH"))
        if rustup:
            run_cmd([rustup, "update", "stable"], env=env)
            run_cmd([rustup, "default", "stable"], env=env)
            return cargo_env()
    print("[2/4] Installing Rust via rustup...")
    if os.name == "nt":
        arch = "aarch64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "rustup-init.exe"
            with urllib.request.urlopen(f"https://win.rustup.rs/{arch}") as r:
                exe.write_bytes(r.read())
            run_cmd([str(exe), "-y", "--default-toolchain", "stable"], env=env)
    else:
        ensure_unix_build_deps(env)
        with tempfile.TemporaryDirectory() as tmp:
            sh = Path(tmp) / "rustup.sh"
            with urllib.request.urlopen("https://sh.rustup.rs") as r:
                sh.write_bytes(r.read())
            run_cmd(["sh", str(sh), "-y", "--default-toolchain", "stable"], env=env)
    return cargo_env()

def build_and_test(root: Path, env: dict[str, str]) -> None:
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found after installation.")
    print("[3/4] Running cargo test...")
    run_cmd([cargo, "test"], cwd=root, env=env)
    print("[4/4] Building release binary...")
    run_cmd([cargo, "build", "--release"], cwd=root, env=env)
    exe = root / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
    run_cmd([str(exe), "run", str(root / "examples" / "hello.ss")], cwd=root, env=env)
    print(f"\nDone! Binary: {exe}")

if __name__ == "__main__":
    write_project(PROJECT_DIR)
    env = ensure_rust_installed()
    build_and_test(PROJECT_DIR, env)
