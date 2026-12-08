#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_language_and_runner.py")
txt = p.read_text(encoding="utf-8")


def replace_span(src: str, start_marker: str, end_marker: str, replacement: str, include_end: bool = False) -> str:
    s = src.find(start_marker)
    if s == -1:
        raise RuntimeError(f"Missing start_marker: {start_marker!r}")
    e = src.find(end_marker, s)
    if e == -1:
        raise RuntimeError(f"Missing end_marker: {end_marker!r}")
    if include_end:
        e += len(end_marker)
    return src[:s] + replacement + src[e:]


# 1) Replace patch_tokens_and_lexer() completely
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
txt = replace_span(
    txt,
    "def patch_tokens_and_lexer() -> None:",
    "# ---------------------------------------------------------------------------\n# 2. AST",
    new_tok_lex,
)

# 2) Fix GetImport AST check
txt = replace_span(
    txt,
    '        sub_once(\n            ap,\n            "    GetImport { module: String, span: Span },",',
    '"ast_get_as_assert",\n        )',
    '''        if "alias: Option<String>" not in atxt:
            sub_once(ap, "    GetImport { module: String, span: Span },", "    GetImport { module: String, alias: Option<String>, span: Span },\\n    Assert { cond: Expr, msg: Option<Expr>, span: Span },", "ast_get_as_assert")
        else:
            sub_once(ap, "    GetImport {", "    Assert { cond: Expr, msg: Option<Expr>, span: Span },\\n    GetImport {", "ast_assert_only")''',
    include_end=True,
)

# 3) Fix # 6) get "mod" as "Alias" & struct block up to # 7) Expression upgrades:
new_get_struct_block = '''        # 6) get "mod" as "Alias" (preserve dotted module paths) & struct
        pp_cur = pp.read_text(encoding="utf-8")
        if "fn parse_struct_decl(" not in pp_cur:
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
        let loadout = FnDecl { visibility: Visibility::Public, name: "_loadout_".into(), params: Vec::new(), body: loadout_body, label: None, span, ..Default::default() };
        Ok(Stmt::ClassDecl { visibility, name, params, methods: vec![loadout], span })
    }

    fn parse_get_import(&mut self, span: Span) -> Result<Stmt, SpadeError> {""",
                "parser_struct_fn",
            )
        pp_t = pp.read_text(encoding="utf-8")
        gi_start = pp_t.find("fn parse_get_import")
        if gi_start != -1 and "alias" not in pp_t[gi_start:gi_start + 900]:
            pp_t = pp_t.replace(
                "Ok(Stmt::GetImport { module, span })",
                'let alias = if matches!(&self.peek().kind, TokenKind::Ident(s) if s == "as") { self.advance(); let at = self.advance(); match at.kind { TokenKind::Str(a) | TokenKind::Ident(a) => Some(a), _ => None } } else { None }; Ok(Stmt::GetImport { module, alias, span })',
            )
            pp.write_text(pp_t, encoding="utf-8")

        # Fix FnDecl / ClassDecl field presence dynamically
        ptxt = pp.read_text(encoding="utf-8")
        has_attrs_on_fn = "pub attributes: Vec<Attribute>" in atxt
        has_subfn = "pub subfunctions: Vec<SubFnBlock>" in atxt
        fn_fields = 'visibility: Visibility::Public, name: "_loadout_".into(), params: Vec::new(), body: loadout_body, label: None, span'
        if has_subfn:
            fn_fields += ", subfunctions: Vec::new()"
        if has_attrs_on_fn:
            fn_fields = "attributes: Vec::new(), " + fn_fields
        ptxt = ptxt.replace(
            'visibility: Visibility::Public, name: "_loadout_".into(), params: Vec::new(), body: loadout_body, label: None, span, ..Default::default()',
            fn_fields,
        )
        if "ClassDecl { attributes:" in atxt or "pub attributes: Vec<Attribute>" in atxt:
            ptxt = ptxt.replace(
                "Ok(Stmt::ClassDecl { visibility, name, params, methods: vec![loadout], span })",
                "Ok(Stmt::ClassDecl { attributes: Vec::new(), visibility, name, params, methods: vec![loadout], span })",
            )
        pp.write_text(ptxt, encoding="utf-8")

        '''
txt = replace_span(
    txt,
    '        # 6) get "mod" as "Alias"',
    '        # 7) Expression upgrades:',
    new_get_struct_block,
)

# 4) Make comp_get_alias conditional
txt = replace_span(
    txt,
    '        sub_once(\n            cp,\n            "            Stmt::GetImport { module, span }',
    '"comp_get_alias",\n        )',
    '''        if "Stmt::GetImport { module, alias" not in ctxt and "Stmt::GetImport { module, span }" in ctxt:
            sub_once(
                cp,
                "            Stmt::GetImport { module, span } => { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }",
                "            Stmt::GetImport { module, alias, span } => {\\n                if let Some(a) = alias { chunk.emit(OpCode::ImportAs { module: module.clone(), alias: a.clone() }, span.line, span.col); }\\n                else { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }\\n            }",
                "comp_get_alias",
            )''',
    include_end=True,
)

# 5) Make vm_host_native & vm_swizzle_and_count regex-resilient
txt = replace_span(
    txt,
    '        # 1) Add call_native / has_native to HostIo\n        sub_once(',
    '"vm_host_native",\n        )',
    '''        # 1) Add call_native / has_native to HostIo
        vtxt_now = vp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
        vtxt_now, n_hn = re.subn(
            r"(fn query_mouse\\(&self, _axis: &str\\) -> i64 \\{[^}]*\\})",
            r"\\1\\n    fn has_native(&self) -> bool { false }\\n    fn call_native(&mut self, _name: &str, _args: &[Value]) -> Option<Result<Value, SpadeError>> { None }",
            vtxt_now,
            count=1,
        )
        if n_hn != 1:
            raise RuntimeError("Missing query_mouse in HostIo")
        vp.write_text(vtxt_now, encoding="utf-8")''',
    include_end=True,
)

txt = replace_span(
    txt,
    '        sub_once(\n            vp,\n            "            Value::List(_) => {",',
    '"vm_swizzle_and_count",\n        )',
    '''        vtxt_l = vp.read_text(encoding="utf-8").replace("\\r\\n", "\\n")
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
        if n_vl != 1:
            raise RuntimeError("Missing Value::List(_) => { in src/vm.rs")
        vp.write_text(vtxt_l, encoding="utf-8")''',
    include_end=True,
)

# 6) Add BinaryOp::Pow/In/NotIn fallback in src/codegen_c.rs
codegen_fn = '''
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
if "def patch_codegen_c_ops" not in txt:
    txt = txt.replace("def main() -> int:", codegen_fn + "\ndef main() -> int:", 1)
    txt = txt.replace("        patch_ffi_and_header()", "        patch_codegen_c_ops()\n        patch_ffi_and_header()", 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] Updated patch_language_and_runner.py cleanly (syntax verified). Running it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
