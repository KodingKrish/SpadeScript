use crate::span::Span;
use std::fmt;

#[derive(Debug, Clone, PartialEq)]
pub enum TokenKind {
    Int(i64), Float(f64), Str(String), FStr(String), RawStr(String), Bool(bool), Null,
    Ident(String),
    Var, Lock, Cast, If, Then, Else, While, Loop, Set, Case, Break, Define, Return,
    Program, Get, Class, Public, Private, Global, Attempt, Handle, Event, RunEvent, And, Or, Not,
    LBracket, RBracket, LBrace, RBrace, LParen, RParen, LAngle, RAngle,
    Plus, Minus, Star, Slash, Percent, StarStar,
    PlusEq, MinusEq, StarEq, SlashEq, PercentEq, PlusPlus, MinusMinus,
    Question, QuestionQuestion, QuestionQuestionEq, QuestionDot,
    PipeGreater, FatArrow, DotDotDot, Eq, EqEq, Bang, NotEq, LessEq, GreaterEq,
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
