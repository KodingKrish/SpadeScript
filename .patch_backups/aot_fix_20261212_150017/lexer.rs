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
