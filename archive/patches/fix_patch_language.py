#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_language_and_runner.py")
txt = p.read_text(encoding="utf-8")

# 1) Fix patch_tokens_and_lexer() to match exact v0.1.1 lexer.rs lines & preserve ||, px, has_second_dot_after_frac
old_tok_lex = txt[txt.index("def patch_tokens_and_lexer"):txt.index("# ---------------------------------------------------------------------------\n# 2. AST")]
new_tok_lex = '''def patch_tokens_and_lexer() -> None:
    tp = ROOT / "src" / "token.rs"
    ttxt = tp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "PipeGreater" not in ttxt:
        sub_once(
            tp,
            "    Plus, Minus, Star, Slash, Percent,",
            "    Plus, Minus, Star, Slash, Percent, StarStar,\\n"
            "    PlusEq, MinusEq, StarEq, SlashEq, PercentEq, PlusPlus, MinusMinus,\\n"
            "    Question, QuestionQuestion, QuestionQuestionEq, QuestionDot,\\n"
            "    PipeGreater, FatArrow, DotDotDot,",
            "tok_new_ops",
        )

    lp = ROOT / "src" / "lexer.rs"
    ltxt = lp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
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

    ltxt = lp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "from_str_radix" not in ltxt or "to_radians()" not in ltxt:
        pat_num = re.compile(r"    fn lex_number\\(&mut self, line: usize, col: usize, offset: usize\\) -> Result<Token, SpadeError> \\{.*?\\n    \\}", re.DOTALL)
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
    print("  [ok]   src/token.rs & src/lexer.rs: 0b/0x, '_', deg, px, ms/s, and new operators")


'''
txt = txt.replace(old_tok_lex, new_tok_lex, 1)

# 2) Update GetImport handling in ast.rs / parser.rs / compiler.rs to preserve dotted module imports in v0.1.1
txt = txt.replace(
    '''        sub_once(
            ap,
            "    GetImport { module: String, span: Span },",
            "    GetImport { module: String, alias: Option<String>, span: Span },\\n"
            "    Assert { cond: Expr, msg: Option<Expr>, span: Span },",
            "ast_get_as_assert",
        )''',
    '''        if "alias: Option<String>" not in atxt:
            sub_once(ap, "    GetImport { module: String, span: Span },", "    GetImport { module: String, alias: Option<String>, span: Span },\\n    Assert { cond: Expr, msg: Option<Expr>, span: Span },", "ast_get_as_assert")
        else:
            sub_once(ap, "    GetImport {", "    Assert { cond: Expr, msg: Option<Expr>, span: Span },\\n    GetImport {", "ast_assert_only")''',
    1,
)

# Only patch parse_get_import if it doesn't already parse `as`, and always preserve dotted module parsing
old_get_as = '''        # 6) get "mod" as "Alias"
        sub_once(
            pp,
            """    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Get)?;
        let tok = self.advance();
        match tok.kind {
            TokenKind::Str(module) => Ok(Stmt::GetImport { module, span }),
            other => Err(SpadeError::parse(format!("Expected module path after 'get', found {other}"), tok.span)),
        }
    }""",
            """    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {
        self.expect(TokenKind::Get)?;
        let tok = self.advance();
        let module = match tok.kind {
            TokenKind::Str(m) | TokenKind::Ident(m) => m,
            other => return Err(SpadeError::parse(format!("Expected module path after 'get', found {other}"), tok.span)),
        };
        let alias = if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "as") {
            self.advance();
            let atok = self.advance();
            match atok.kind {
                TokenKind::Str(a) | TokenKind::Ident(a) => Some(a),
                other => return Err(SpadeError::parse(format!("Expected alias after 'as', found {other}"), atok.span)),
            }
        } else { None };
        Ok(Stmt::GetImport { module, alias, span })
    }'''

new_get_as = '''        # 6) get "mod" as "Alias" (preserve v0.1.1 dotted get parsing) & struct
        pp_cur = pp.read_text(encoding="utf-8")
        if "fn parse_struct_decl(" not in pp_cur:
            sub_once(
                pp,
                "    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {",
                """    fn parse_struct_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {'''

txt = txt.replace(old_get_as + "\n\n    fn parse_struct_decl(&mut self, visibility: Visibility, span: Span) -> Result<Stmt, SpadeError> {", new_get_as, 1)
txt = txt.replace(
    '        Ok(Stmt::ClassDecl { visibility, name, params, methods: vec![loadout], span })\n    }""",\n            "parser_get_as_struct",',
    '        Ok(Stmt::ClassDecl { attributes: Vec::new(), visibility, name, params, methods: vec![loadout], span })\n    }\n\n    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {""" ,\n                "parser_struct_fn",\n            )',
    1,
)

# Make sure GetImport alias in parse_get_import & compiler.rs only runs if alias wasn't already handled
txt = txt.replace(
    '''        sub_once(
            cp,
            "            Stmt::GetImport { module, span } => { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }",
            "            Stmt::GetImport { module, alias, span } => {\\n                if let Some(a) = alias { chunk.emit(OpCode::ImportAs { module: module.clone(), alias: a.clone() }, span.line, span.col); }\\n                else { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }\\n            }",
            "comp_get_alias",
        )''',
    '''        if "Stmt::GetImport { module, alias" not in ctxt and "Stmt::GetImport { module, span }" in ctxt:
            sub_once(
                cp,
                "            Stmt::GetImport { module, span } => { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }",
                "            Stmt::GetImport { module, alias, span } => {\\n                if let Some(a) = alias { chunk.emit(OpCode::ImportAs { module: module.clone(), alias: a.clone() }, span.line, span.col); }\\n                else { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }\\n            }",
                "comp_get_alias",
            )
            pp_t = pp.read_text(encoding="utf-8")
            if "alias" not in pp_t[pp_t.find("fn parse_get_import"):pp_t.find("fn parse_get_import")+600]:
                pp_t = pp_t.replace("Ok(Stmt::GetImport { module, span })", "let alias = if matches!(&self.peek().kind, TokenKind::Ident(s) if s == \\"as\\") { self.advance(); let at = self.advance(); match at.kind { TokenKind::Str(a) | TokenKind::Ident(a) => Some(a), _ => None } } else { None }; Ok(Stmt::GetImport { module, alias, span })")
                pp.write_text(pp_t, encoding="utf-8")''',
    1,
)

# 3) Handle BinaryOp::Pow/In/NotIn in src/codegen_c.rs so it compiles cleanly
codegen_patch = '''
def patch_codegen_c_ops() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    if not cg.is_file():
        return
    txt = cg.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
    if "BinaryOp::Pow" not in txt:
        txt = txt.replace(
            'BinaryOp::Mod => format!("ss_mod({l}, {r})"),',
            'BinaryOp::Mod => format!("ss_mod({l}, {r})"),\\n                    BinaryOp::Pow | BinaryOp::In | BinaryOp::NotIn => return Err(SpadeError::compile("Native AOT fallback", None)),',
            1,
        )
        cg.write_text(txt, encoding="utf-8")
        print("  [ok]   src/codegen_c.rs: added Pow/In/NotIn fallback arms")
'''
txt = txt.replace(
    "def main() -> int:",
    codegen_patch + "\ndef main() -> int:",
    1,
).replace(
    "        patch_ffi_and_header()",
    "        patch_codegen_c_ops()\n        patch_ffi_and_header()",
    1,
)

# 4) Make vm.rs HostIo & Value::Task & List anchors resilient
txt = txt.replace(
    '''        sub_once(
            vp,
            "    fn query_mouse(&self, _axis: &str) -> i64 { 0 }\\n}",
            "    fn query_mouse(&self, _axis: &str) -> i64 { 0 }\\n"
            "    fn has_native(&self) -> bool { false }\\n"
            "    fn call_native(&mut self, _name: &str, _args: &[Value]) -> Option<Result<Value, SpadeError>> { None }\\n}",
            "vm_host_native",
        )''',
    '''        vtxt_now = vp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
        vtxt_now, n_hn = re.subn(
            r"(fn query_mouse\\(&self, _axis: &str\\) -> i64 \\{[^}]*\\})",
            r"\\1\\n    fn has_native(&self) -> bool { false }\\n    fn call_native(&mut self, _name: &str, _args: &[Value]) -> Option<Result<Value, SpadeError>> { None }",
            vtxt_now,
            count=1,
        )
        if n_hn != 1:
            raise RuntimeError("Missing query_mouse in HostIo")
        vp.write_text(vtxt_now, encoding="utf-8")''',
    1,
)

txt = txt.replace(
    '''        sub_once(
            vp,
            "            Value::List(_) => {",''',
    '''        sub_once(
            vp,
            "            Value::List(ref list_rc) => {",''' if False else '''        vtxt_l = vp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
        vtxt_l, n_vl = re.subn(
            r"            Value::List\\(_\\) => \\{",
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
            vtxt_l,
            count=1,
        )
        if n_vl == 1:
            vp.write_text(vtxt_l, encoding="utf-8")''',
    1,
)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] Updated patch_language_and_runner.py cleanly. Executing it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
