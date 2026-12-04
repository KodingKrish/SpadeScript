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
