use std::fmt;
use std::fs;
use std::io::IsTerminal;
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Span {
    pub line: usize,
    pub col: usize,
    pub offset: usize,
    pub len: usize,
}

impl Span {
    pub fn new(line: usize, col: usize, offset: usize, len: usize) -> Self {
        Self { line, col, offset, len }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorKind {
    Lex,
    Parse,
    Compile,
    Runtime,
}

impl ErrorKind {
    pub fn code(&self) -> &'static str {
        match self {
            ErrorKind::Lex => "E0001",
            ErrorKind::Parse => "E0002",
            ErrorKind::Compile => "E0003",
            ErrorKind::Runtime => "E0004",
        }
    }
}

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
pub struct SpadeError {
    pub kind: ErrorKind,
    pub message: String,
    pub span: Option<Span>,
}

impl SpadeError {
    pub fn new(kind: ErrorKind, message: impl Into<String>, span: Option<Span>) -> Self {
        Self { kind, message: message.into(), span }
    }
    pub fn lex(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Lex, message, Some(span)) }
    pub fn parse(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Parse, message, Some(span)) }
    pub fn compile(message: impl Into<String>, span: Option<Span>) -> Self { Self::new(ErrorKind::Compile, message, span) }
    pub fn runtime(message: impl Into<String>) -> Self { Self::new(ErrorKind::Runtime, message, None) }
    pub fn runtime_at(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Runtime, message, Some(span)) }

    pub fn render_rustc_style(&self, source_path: Option<&Path>) -> String {
        let use_color = should_use_color();
        let (red_b, bold, blue_b, reset) = if use_color {
            ("\x1b[1;31m", "\x1b[1m", "\x1b[1;34m", "\x1b[0m")
        } else {
            ("", "", "", "")
        };

        let mut out = String::new();
        out.push_str(&format!(
            "{red_b}error[{code}]{reset}{bold}: {msg}{reset}\n",
            code = self.kind.code(),
            msg = self.message
        ));

        let Some(span) = self.span else {
            return out;
        };

        let file_display = source_path.and_then(|p| p.to_str()).unwrap_or("<input>");

        out.push_str(&format!(
            "  {blue_b}-->{reset} {file}:{line}:{col}\n",
            file = file_display,
            line = span.line,
            col = span.col
        ));

        let file_contents = source_path.and_then(|p| fs::read_to_string(p).ok());
        if let Some(src) = file_contents {
            if let Some(line_text) = src.lines().nth(span.line.saturating_sub(1)) {
                let gutter_pad = format!("{}", span.line).len().max(2);
                let gutter_empty = " ".repeat(gutter_pad);

                out.push_str(&format!("{blue_b}{gutter_empty} |{reset}\n"));
                out.push_str(&format!(
                    "{blue_b}{line:>pad$} |{reset} {text}\n",
                    line = span.line,
                    pad = gutter_pad,
                    text = line_text
                ));

                let col_offset = span.col.saturating_sub(1);
                let underline_len = span.len.max(1);
                let pointer = "^".repeat(underline_len);

                out.push_str(&format!(
                    "{blue_b}{gutter_empty} |{reset} {indent}{red_b}{pointer}{reset}\n",
                    indent = " ".repeat(col_offset)
                ));
            }
        } else {
            out.push_str(&format!("{blue_b}   |{reset}\n"));
        }

        out
    }
}

fn should_use_color() -> bool {
    if std::env::var("NO_COLOR").is_ok() {
        return false;
    }
    if std::env::var("CLICOLOR_FORCE").as_deref() == Ok("1") {
        return true;
    }
    std::io::stderr().is_terminal()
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
