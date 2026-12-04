#!/usr/bin/env python3
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_ext"

if BACKUP.exists():
    shutil.rmtree(BACKUP)
BACKUP.mkdir(parents=True)
for rel in ("Cargo.toml", "src", "tests"):
    s, d = ROOT / rel, BACKUP / rel
    if s.is_dir():
        shutil.copytree(s, d)
    elif s.is_file():
        shutil.copy2(s, d)
print(f"[Backup] Saved snapshot to {BACKUP}")

FILES = {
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
            if (self.pos + 1 < self.bytes.len() && &self.bytes[self.pos..self.pos + 2] == b"//")
                || (self.pos < self.bytes.len() && self.bytes[self.pos] == b'#')
            {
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
                        'x' => {
                            let h1 = self.advance().ok_or_else(|| SpadeError::lex("Unterminated \\x escape", Span::new(line, col, offset, 1)))?;
                            let h2 = self.advance().ok_or_else(|| SpadeError::lex("Unterminated \\x escape", Span::new(line, col, offset, 1)))?;
                            let hex = format!("{h1}{h2}");
                            let byte = u8::from_str_radix(&hex, 16).map_err(|_| SpadeError::lex(format!("Invalid hex escape \\x{hex}"), Span::new(line, col, offset, 1)))?;
                            out.push(byte as char);
                        }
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
                            'x' => {
                                let h1 = self.advance().ok_or_else(|| SpadeError::lex("Unterminated \\x escape", Span::new(line, col, offset, 1)))?;
                                let h2 = self.advance().ok_or_else(|| SpadeError::lex("Unterminated \\x escape", Span::new(line, col, offset, 1)))?;
                                let hex = format!("{h1}{h2}");
                                let byte = u8::from_str_radix(&hex, 16).map_err(|_| SpadeError::lex(format!("Invalid hex escape \\x{hex}"), Span::new(line, col, offset, 1)))?;
                                out.push(byte as char);
                            }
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

    fn has_second_dot_after_frac(&self) -> bool {
        let mut idx = self.pos + 1;
        while let Some(&b) = self.bytes.get(idx) {
            if b.is_ascii_digit() { idx += 1; } else { return b == b'.'; }
        }
        false
    }

    fn lex_number(&mut self, line: usize, col: usize, offset: usize) -> Result<Token, SpadeError> {
        let mut is_float = false;
        while let Some(ch) = self.current_char() {
            if ch.is_ascii_digit() { self.advance(); }
            else if ch == '.' && !is_float && self.peek_char(1).is_some_and(|c| c.is_ascii_digit()) && !self.has_second_dot_after_frac() {
                is_float = true; self.advance();
            } else { break; }
        }
        let slice = &self.src[offset..self.pos];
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
        if self.current_char() == Some('p') && self.peek_char(1) == Some('x') && !self.peek_char(2).is_some_and(|c| c.is_ascii_alphanumeric() || c == '_') {
            self.advance(); self.advance();
            let span = Span::new(line, col, offset, self.pos - offset);
            if is_float {
                let val = slice.parse::<f64>().map_err(|_| SpadeError::lex(format!("Invalid px '{slice}px'"), span))?;
                return Ok(Token::new(TokenKind::Float(val), span));
            }
            let val = slice.parse::<i64>().map_err(|_| SpadeError::lex(format!("Invalid px '{slice}px'"), span))?;
            return Ok(Token::new(TokenKind::Int(val), span));
        }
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
pub struct SubFnBlock { pub name: String, pub body: Vec<Stmt>, pub span: Span }

#[derive(Debug, Clone, PartialEq)]
pub struct NodeFigDef {
    pub visibility: Visibility, pub name: String, pub inputs: Vec<String>, pub outputs: Vec<String>,
    pub items: Vec<NodeFigItem>, pub custom_fn: Option<Box<FnDecl>>, pub span: Span,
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
    GetImport { module: String, alias: Option<String>, span: Span },
    ClassDecl { visibility: Visibility, name: String, params: Vec<String>, methods: Vec<FnDecl>, span: Span },
    AttemptHandle { try_body: Vec<Stmt>, err_var: String, handle_body: Vec<Stmt>, span: Span },
    EventDecl { visibility: Visibility, name: String, body: Vec<Stmt>, span: Span },
    RunEvent { name: String, span: Span },
    LabelAssign { visibility: Visibility, label: String, target_var: Option<String>, init: Option<Expr>, span: Span },
    NodeFigDecl(NodeFigDef),
    BracketDef { name: String, params: Vec<String>, body: Vec<Stmt>, span: Span },
    BracketBlockCall { callee: Expr, args: Vec<CallArg>, block: Vec<Stmt>, span: Span },
    DeclareRename { old_name: String, new_name: String, span: Span },
    ApiImport { target: String, alias: Option<String>, span: Span },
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
    Random { min: Box<Expr>, max: Box<Expr>, seed: Option<Box<Expr>>, span: Span },
    TimerRead { id: Box<Expr>, span: Span },
    TimerCmd { id: Box<Expr>, action: String, span: Span },
    KeyQuery { key: Box<Expr>, query: String, span: Span },
    MouseQuery { axis: String, span: Span },
    SubfunctionName(Span),
    LabelRoot(Span),
    ApiRoot(Span),
    FindExpr { needle: Box<Expr>, haystack: Box<Expr>, span: Span },
    SeparateExpr { target: Box<Expr>, start: Box<Expr>, end: Box<Expr>, span: Span },
    RangeExpr { start: Box<Expr>, end: Box<Expr>, span: Span },
    TypeOf(Box<Expr>, Span),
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
            | Expr::MouseQuery { span: s, .. } | Expr::SubfunctionName(s)
            | Expr::LabelRoot(s) | Expr::ApiRoot(s) | Expr::FindExpr { span: s, .. }
            | Expr::SeparateExpr { span: s, .. } | Expr::RangeExpr { span: s, .. }
            | Expr::TypeOf(_, s) => *s,
        }
    }
}
""",
    "src/stdlib.rs": r"""
use crate::span::SpadeError;
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BuiltinKind {
    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,
    Warn, ErrorFn, Color,
    Branch, Join, BranchEvent, Cores,
    TimerSet, TimerClear,
    TerminalFile, TerminalCommand, TerminalCommandShell,
    TerminalRun, TerminalRunShell,
    TerminalGetWindowSize, TerminalSetWindowSize,
    TerminalGetLineLength, TerminalGetLineText,
    TerminalGetCurrentShell, TerminalCloseCurrentShell,
    TerminalGetCloseShell, TerminalGetOutputShell,
    ApiServe, ApiStop, ApiPasskey,
    ListAdd, ListPop, ListRemove, ListClear, ListSort,
    List1BasedGet, List1BasedInsert, List1BasedRemove,
    DicKeys, DicHas, Dic1BasedGet, DicAdd, DicRemove, DicOverwrite, DicOrder,
    MathSqrt, MathAbs, MathPow, MathFloor, MathCeil, MathSin, MathCos,
    StrUpper, StrLower, StrSplit, StrTrim,
    GodotPrint, GodotGetNode, GodotVector2,
}

pub fn core_builtins() -> HashMap<String, BuiltinKind> {
    HashMap::from([
        ("write".to_string(), BuiltinKind::Write), ("input".to_string(), BuiltinKind::Input),
        ("pause".to_string(), BuiltinKind::Pause), ("wait".to_string(), BuiltinKind::Wait),
        ("seconds".to_string(), BuiltinKind::Seconds), ("len".to_string(), BuiltinKind::Len),
        ("typeof".to_string(), BuiltinKind::TypeOf), ("type".to_string(), BuiltinKind::TypeOf),
        ("gc".to_string(), BuiltinKind::Gc),
        ("warn".to_string(), BuiltinKind::Warn), ("error".to_string(), BuiltinKind::ErrorFn),
        ("branch".to_string(), BuiltinKind::Branch), ("join".to_string(), BuiltinKind::Join),
        ("branch_event".to_string(), BuiltinKind::BranchEvent), ("cores".to_string(), BuiltinKind::Cores),
        ("Vector2".to_string(), BuiltinKind::GodotVector2),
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
        "godot" | "godot.ss" => Some(vec![
            ("print", BuiltinKind::GodotPrint),
            ("GetNode", BuiltinKind::GodotGetNode),
            ("Vector2", BuiltinKind::GodotVector2),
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
    "src/bytecode.rs": r"""
use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::span::SpadeError;
use std::fmt::Write as _;
use std::sync::Arc;

const MAGIC: &[u8; 5] = b"SSBC\x02";

#[derive(Debug, Clone, PartialEq)]
pub enum Constant {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    FuncRef(usize), ClassRef(usize), EventRef(usize), SetRef(usize),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SourcePoint { pub ip: usize, pub line: usize, pub col: usize }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CmpKind { Lt, Gt, Lte, Gte, Eq, Neq }

#[derive(Debug, Clone, PartialEq)]
pub enum OpCode {
    LoadConst(usize), MakeList(usize), MakeDic(usize), BuildFString(usize),
    LoadVar(String),
    DeclareVar { name: String, visibility: Visibility, locked: bool, forced_type: Option<ValueType> },
    StoreVar(String), LockVar(String),
    LoadLocal(usize),
    DeclareLocal { slot: usize, locked: bool, forced_type: Option<ValueType> },
    StoreLocal(usize), LockLocal(usize),
    BindLabelAlias { label: String, target: String },
    PrepopulateLabelMembers { label: String, keys: Vec<String> },
    PushBlockScope { label: Option<String> }, PopBlockScope,
    GetField(String), SetField(String), SetIndex,
    Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,
    Call { pos_argc: usize, named_keys: Vec<String> },
    Call0, Call1, Call2,
    IncLocal(usize, i64),
    GetLocalList(usize, usize),
    Cast(ValueType), FileOp(Vec<String>), Random, TimerRead, TimerCmd(String),
    KeyQuery(String), MouseQuery(String),
    Jump(usize), JumpIfFalse(usize),
    CmpLocalJumpFalse { a_slot: usize, b_slot: usize, cmp: CmpKind, target: usize },
    GetLocalListOffset(usize, usize, i64),
    SetLocalListOffset(usize, usize, i64),
    JumpSource { site_id: usize, stop_at: Option<usize> },
    PushTry { catch_ip: usize, err_var: String }, PopTry,
    Return(Option<ValueType>), Import(String), RunEvent(String), Pop, Halt,
    SubfunctionName, LoadLabelRoot, LoadApiRoot,
    ImportAs { module: String, alias: Option<String> },
    DeclareRename { old_name: String, new_name: String },
    ApiConnect { target: String, alias: Option<String> },
    FindOp, RandomRange { has_seed: bool }, SeparateOp, MakeRange, TypeOfOp, WriteColored,
    VarInsert(String), VarOverwrite(String),
    AttachBlock { ev_idx: usize },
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
            OpCode::Jump(t) | OpCode::JumpIfFalse(t) | OpCode::CmpLocalJumpFalse { target: t, .. } => *t = target,
            OpCode::PushTry { catch_ip, .. } => *catch_ip = target,
            _ => {}
        }
    }
}
impl Default for Chunk { fn default() -> Self { Self::new() } }

#[derive(Debug, Clone, PartialEq)]
pub struct FunctionProto {
    pub name: String, pub visibility: Visibility, pub params: Vec<ParamSpec>,
    pub label: Option<String>, pub num_locals: usize, pub chunk: Arc<Chunk>,
}
#[derive(Debug, Clone, PartialEq)]
pub struct ClassProto { pub name: String, pub visibility: Visibility, pub params: Vec<String>, pub methods: Vec<(String, usize)> }
#[derive(Debug, Clone, PartialEq)]
pub struct SetProto { pub name: String, pub case_exprs: Vec<Arc<Chunk>>, pub case_bodies: Vec<Arc<Chunk>> }
#[derive(Debug, Clone, PartialEq)]
pub struct EventProto { pub name: String, pub chunk: Arc<Chunk> }

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledModule {
    pub top_level: Arc<Chunk>, pub entry_func: Option<usize>,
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
            let _ = writeln!(out, "\n-- fn[{i}] {} ({:?}, locals={}) --", f.name, f.visibility, f.num_locals);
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
            write_u64(f.num_locals as u64, &mut buf);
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
        let top_level = Arc::new(read_chunk(&mut r)?);
        let entry_func = if r.read_u8()? == 1 { Some(r.read_usize()?) } else { None };
        let fn_len = r.read_checked_count(50)?;
        let mut functions = Vec::with_capacity(fn_len);
        for _ in 0..fn_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_checked_count(9)?;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len {
                match r.read_u8()? {
                    0 => params.push(ParamSpec::Positional(r.read_str()?)),
                    1 => params.push(ParamSpec::NamedAlias { external_key: r.read_str()?, local_name: r.read_str()? }),
                    _ => return Err(SpadeError::compile("Invalid param tag", None)),
                }
            }
            let label = r.read_opt_str()?;
            let num_locals = r.read_usize()?;
            if num_locals > 65_536 { return Err(SpadeError::compile("Corrupted bytecode: num_locals exceeds limit", None)); }
            functions.push(FunctionProto { name, visibility, params, label, num_locals, chunk: Arc::new(read_chunk(&mut r)?) });
        }
        let cls_len = r.read_checked_count(25)?;
        let mut classes = Vec::with_capacity(cls_len);
        for _ in 0..cls_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_checked_count(8)?;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len { params.push(r.read_str()?); }
            let m_len = r.read_checked_count(16)?;
            let mut methods = Vec::with_capacity(m_len);
            for _ in 0..m_len { methods.push((r.read_str()?, r.read_usize()?)); }
            classes.push(ClassProto { name, visibility, params, methods });
        }
        let set_len = r.read_checked_count(16)?;
        let mut sets = Vec::with_capacity(set_len);
        for _ in 0..set_len {
            let name = r.read_str()?; let n = r.read_checked_count(48)?;
            let mut case_exprs = Vec::with_capacity(n); let mut case_bodies = Vec::with_capacity(n);
            for _ in 0..n { case_exprs.push(Arc::new(read_chunk(&mut r)?)); }
            for _ in 0..n { case_bodies.push(Arc::new(read_chunk(&mut r)?)); }
            sets.push(SetProto { name, case_exprs, case_bodies });
        }
        let ev_len = r.read_checked_count(32)?;
        let mut events = Vec::with_capacity(ev_len);
        for _ in 0..ev_len { events.push(EventProto { name: r.read_str()?, chunk: Arc::new(read_chunk(&mut r)?) }); }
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
    match v { 0 => Ok(Visibility::Default), 1 => Ok(Visibility::Private), 2 => Ok(Visibility::Public), 3 => Ok(Visibility::Global), _ => Err(SpadeError::compile("Invalid visibility", None)) }
}
fn ty_to_u8(t: ValueType) -> u8 {
    match t { ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3, ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7 }
}
fn u8_to_ty(v: u8) -> Result<ValueType, SpadeError> {
    match v {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        _ => Err(SpadeError::compile("Invalid ValueType", None)),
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
        OpCode::LoadLocal(s) => { buf.push(48); write_u64(*s as u64, buf); }
        OpCode::DeclareLocal { slot, locked, forced_type } => {
            buf.push(49); write_u64(*slot as u64, buf); buf.push(u8::from(*locked));
            match forced_type { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) }
        }
        OpCode::StoreLocal(s) => { buf.push(50); write_u64(*s as u64, buf); }
        OpCode::LockLocal(s) => { buf.push(51); write_u64(*s as u64, buf); }
        OpCode::Call0 => buf.push(52), OpCode::Call1 => buf.push(53), OpCode::Call2 => buf.push(54),
        OpCode::IncLocal(s, d) => { buf.push(55); write_u64(*s as u64, buf); write_i64(*d, buf); }
        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }
        OpCode::SubfunctionName => buf.push(57),
        OpCode::LoadLabelRoot => buf.push(58),
        OpCode::GetLocalListOffset(a, i, d) => { buf.push(59); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::SetLocalListOffset(a, i, d) => { buf.push(60); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => {
            buf.push(61); write_u64(*a_slot as u64, buf); write_u64(*b_slot as u64, buf);
            buf.push(*cmp as u8); write_u64(*target as u64, buf);
        }
        OpCode::ImportAs { module, alias } => { buf.push(62); write_str(module, buf); write_opt_str(alias.as_deref(), buf); }
        OpCode::DeclareRename { old_name, new_name } => { buf.push(63); write_str(old_name, buf); write_str(new_name, buf); }
        OpCode::ApiConnect { target, alias } => { buf.push(64); write_str(target, buf); write_opt_str(alias.as_deref(), buf); }
        OpCode::FindOp => buf.push(65),
        OpCode::RandomRange { has_seed } => { buf.push(66); buf.push(u8::from(*has_seed)); }
        OpCode::SeparateOp => buf.push(67),
        OpCode::MakeRange => buf.push(68),
        OpCode::TypeOfOp => buf.push(69),
        OpCode::WriteColored => buf.push(70),
        OpCode::VarInsert(s) => { buf.push(71); write_str(s, buf); }
        OpCode::VarOverwrite(s) => { buf.push(72); write_str(s, buf); }
        OpCode::LoadApiRoot => buf.push(73),
        OpCode::AttachBlock { ev_idx } => { buf.push(74); write_u64(*ev_idx as u64, buf); }
    }
}

struct ByteReader<'a> { bytes: &'a [u8], pos: usize }
impl<'a> ByteReader<'a> {
    fn remaining(&self) -> usize { self.bytes.len().saturating_sub(self.pos) }
    fn read_bytes(&mut self, len: usize) -> Result<&'a [u8], SpadeError> {
        if len > self.remaining() { return Err(SpadeError::compile("Unexpected EOF reading bytecode", None)); }
        let s = &self.bytes[self.pos..self.pos + len]; self.pos += len; Ok(s)
    }
    fn read_checked_count(&mut self, min_elem_bytes: usize) -> Result<usize, SpadeError> {
        let raw = self.read_u64()?;
        let n = usize::try_from(raw).map_err(|_| SpadeError::compile("Count overflows usize", None))?;
        if min_elem_bytes > 0 && n > self.remaining() / min_elem_bytes {
            return Err(SpadeError::compile("Corrupted bytecode: count exceeds remaining length", None));
        }
        Ok(n)
    }
    fn read_u8(&mut self) -> Result<u8, SpadeError> { Ok(self.read_bytes(1)?[0]) }
    fn read_u64(&mut self) -> Result<u64, SpadeError> { Ok(u64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_usize(&mut self) -> Result<usize, SpadeError> {
        usize::try_from(self.read_u64()?).map_err(|_| SpadeError::compile("Integer overflows usize", None))
    }
    fn read_i64(&mut self) -> Result<i64, SpadeError> { Ok(i64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_f64(&mut self) -> Result<f64, SpadeError> { Ok(f64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_str(&mut self) -> Result<String, SpadeError> {
        let len = self.read_checked_count(1)?;
        String::from_utf8(self.read_bytes(len)?.to_vec()).map_err(|_| SpadeError::compile("Invalid UTF-8", None))
    }
    fn read_opt_str(&mut self) -> Result<Option<String>, SpadeError> { if self.read_u8()? == 1 { Ok(Some(self.read_str()?)) } else { Ok(None) } }
}

fn read_chunk(r: &mut ByteReader<'_>) -> Result<Chunk, SpadeError> {
    let c_len = r.read_checked_count(1)?;
    let mut constants = Vec::with_capacity(c_len);
    for _ in 0..c_len {
        constants.push(match r.read_u8()? {
            0 => Constant::Int(r.read_i64()?), 1 => Constant::Float(r.read_f64()?),
            2 => Constant::Str(r.read_str()?), 3 => Constant::Bool(r.read_u8()? != 0), 4 => Constant::Null,
            5 => { let l = r.read_checked_count(1)?; Constant::Raw(r.read_bytes(l)?.to_vec()) }
            6 => Constant::FuncRef(r.read_usize()?), 7 => Constant::ClassRef(r.read_usize()?),
            8 => Constant::EventRef(r.read_usize()?), 9 => Constant::SetRef(r.read_usize()?),
            _ => return Err(SpadeError::compile("Invalid constant tag", None)),
        });
    }
    let op_len = r.read_checked_count(1)?;
    let mut code = Vec::with_capacity(op_len);
    for _ in 0..op_len { code.push(read_op(r)?); }
    let sm_len = r.read_checked_count(24)?;
    let mut source_map = Vec::with_capacity(sm_len);
    for _ in 0..sm_len { source_map.push(SourcePoint { ip: r.read_usize()?, line: r.read_usize()?, col: r.read_usize()? }); }
    Ok(Chunk { code, constants, source_map })
}

fn read_op(r: &mut ByteReader<'_>) -> Result<OpCode, SpadeError> {
    Ok(match r.read_u8()? {
        0 => OpCode::LoadConst(r.read_usize()?), 1 => OpCode::MakeList(r.read_usize()?),
        2 => OpCode::MakeDic(r.read_usize()?), 3 => OpCode::BuildFString(r.read_usize()?),
        4 => OpCode::LoadVar(r.read_str()?),
        5 => OpCode::DeclareVar {
            name: r.read_str()?, visibility: u8_to_vis(r.read_u8()?)?, locked: r.read_u8()? != 0,
            forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },
        },
        6 => OpCode::StoreVar(r.read_str()?), 7 => OpCode::LockVar(r.read_str()?),
        8 => OpCode::BindLabelAlias { label: r.read_str()?, target: r.read_str()? },
        9 => {
            let label = r.read_str()?; let n = r.read_checked_count(8)?;
            let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); }
            OpCode::PrepopulateLabelMembers { label, keys }
        }
        10 => OpCode::PushBlockScope { label: r.read_opt_str()? }, 11 => OpCode::PopBlockScope,
        12 => OpCode::GetField(r.read_str()?), 13 => OpCode::SetField(r.read_str()?), 14 => OpCode::SetIndex,
        15 => OpCode::Add, 16 => OpCode::Sub, 17 => OpCode::Mul, 18 => OpCode::Div, 19 => OpCode::Mod,
        20 => OpCode::Eq, 21 => OpCode::Neq, 22 => OpCode::Lt, 23 => OpCode::Gt, 24 => OpCode::Lte,
        25 => OpCode::Gte, 26 => OpCode::And, 27 => OpCode::Or, 28 => OpCode::Not, 29 => OpCode::Neg,
        30 => {
            let pos_argc = r.read_usize()?; let n = r.read_checked_count(8)?;
            let mut named_keys = Vec::with_capacity(n); for _ in 0..n { named_keys.push(r.read_str()?); }
            OpCode::Call { pos_argc, named_keys }
        }
        31 => OpCode::Cast(u8_to_ty(r.read_u8()?)?),
        32 => { let n = r.read_checked_count(8)?; let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); } OpCode::FileOp(keys) }
        33 => OpCode::Random, 34 => OpCode::TimerRead, 35 => OpCode::TimerCmd(r.read_str()?),
        36 => OpCode::KeyQuery(r.read_str()?), 37 => OpCode::MouseQuery(r.read_str()?),
        38 => OpCode::Jump(r.read_usize()?), 39 => OpCode::JumpIfFalse(r.read_usize()?),
        40 => OpCode::JumpSource { site_id: r.read_usize()?, stop_at: if r.read_u8()? == 1 { Some(r.read_usize()?) } else { None } },
        41 => OpCode::PushTry { catch_ip: r.read_usize()?, err_var: r.read_str()? },
        42 => OpCode::PopTry,
        43 => OpCode::Return(if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None }),
        44 => OpCode::Import(r.read_str()?), 45 => OpCode::RunEvent(r.read_str()?),
        46 => OpCode::Pop, 47 => OpCode::Halt,
        48 => OpCode::LoadLocal(r.read_usize()?),
        49 => OpCode::DeclareLocal {
            slot: r.read_usize()?, locked: r.read_u8()? != 0,
            forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },
        },
        50 => OpCode::StoreLocal(r.read_usize()?), 51 => OpCode::LockLocal(r.read_usize()?),
        52 => OpCode::Call0, 53 => OpCode::Call1, 54 => OpCode::Call2,
        55 => OpCode::IncLocal(r.read_usize()?, r.read_i64()?),
        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),
        57 => OpCode::SubfunctionName,
        58 => OpCode::LoadLabelRoot,
        59 => OpCode::GetLocalListOffset(r.read_usize()?, r.read_usize()?, r.read_i64()?),
        60 => OpCode::SetLocalListOffset(r.read_usize()?, r.read_usize()?, r.read_i64()?),
        61 => {
            let a_slot = r.read_usize()?; let b_slot = r.read_usize()?;
            let cmp = match r.read_u8()? {
                0 => CmpKind::Lt, 1 => CmpKind::Gt, 2 => CmpKind::Lte,
                3 => CmpKind::Gte, 4 => CmpKind::Eq, 5 => CmpKind::Neq,
                _ => return Err(SpadeError::compile("Invalid CmpKind byte", None)),
            };
            OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target: r.read_usize()? }
        }
        62 => OpCode::ImportAs { module: r.read_str()?, alias: r.read_opt_str()? },
        63 => OpCode::DeclareRename { old_name: r.read_str()?, new_name: r.read_str()? },
        64 => OpCode::ApiConnect { target: r.read_str()?, alias: r.read_opt_str()? },
        65 => OpCode::FindOp,
        66 => OpCode::RandomRange { has_seed: r.read_u8()? != 0 },
        67 => OpCode::SeparateOp,
        68 => OpCode::MakeRange,
        69 => OpCode::TypeOfOp,
        70 => OpCode::WriteColored,
        71 => OpCode::VarInsert(r.read_str()?),
        72 => OpCode::VarOverwrite(r.read_str()?),
        73 => OpCode::LoadApiRoot,
        74 => OpCode::AttachBlock { ev_idx: r.read_usize()? },
        other => return Err(SpadeError::compile(format!("Unknown opcode byte {other}"), None)),
    })
}
""",
}

for rel, content in FILES.items():
    p = ROOT / rel
    p.write_text(content.lstrip("\n"), encoding="utf-8")
    print(f"  wrote {rel}")

print("[Part 1/4 complete] Ready for Part 2 (Parser & Compiler).")
