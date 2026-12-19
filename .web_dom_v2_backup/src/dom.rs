//! DOM reading layer + JSON for SpadeScript.
//!
//! A DOM node is a plain `dic` (JSON-shaped), just like every other SpadeScript dictionary:
//!   { "tag": "a", "attrs": { "href": "/x" }, "children": [ "text", { ...node... } ], "text": "textContent" }
//! `children` mixes strings (text nodes) and element dics, like JS `childNodes`.
//! Zero dependencies and pure Rust, so it also compiles to WebAssembly.

use crate::span::SpadeError;
use crate::vm::{ListData, Value};
use std::cell::RefCell;
use std::rc::Rc;
use std::sync::Mutex;

const MAX_DEPTH: usize = 200;

// ---------------------------------------------------------------------------
// Value helpers
// ---------------------------------------------------------------------------

fn rt<T>(msg: impl Into<String>) -> Result<T, SpadeError> { Err(SpadeError::runtime(msg)) }
fn sv(x: &str) -> Value { Value::Str(Rc::new(x.to_string())) }
fn dv(items: Vec<(String, Value)>) -> Value { Value::Dic(Rc::new(RefCell::new(items))) }
fn lv(items: Vec<Value>) -> Value { Value::List(Rc::new(RefCell::new(ListData::from_values(items)))) }

fn get(v: &Value, key: &str) -> Option<Value> {
    if let Value::Dic(d) = v { d.borrow().iter().find(|(k, _)| k == key).map(|(_, x)| x.clone()) } else { None }
}
fn tag_of(v: &Value) -> String {
    match get(v, "tag") { Some(Value::Str(s)) => s.to_string(), _ => String::new() }
}
fn is_elem(v: &Value) -> bool { matches!(get(v, "tag"), Some(Value::Str(_))) }
fn children_of(v: &Value) -> Vec<Value> {
    match get(v, "children") { Some(Value::List(l)) => l.borrow().to_vec_cloned(), _ => Vec::new() }
}
fn attrs_of(v: &Value) -> Vec<(String, String)> {
    match get(v, "attrs") {
        Some(Value::Dic(d)) => d.borrow().iter().map(|(k, x)| (k.clone(), x.to_spade_string())).collect(),
        _ => Vec::new(),
    }
}

// ---------------------------------------------------------------------------
// HTML parser (tolerant, no dependencies)
// ---------------------------------------------------------------------------

enum Kid { Text(String), Elem(Elem) }
struct Elem { tag: String, attrs: Vec<(String, String)>, kids: Vec<Kid> }

const VOID: &[&str] = &[
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
];

fn decode_entities(s: &str) -> String {
    if !s.contains('&') { return s.to_string(); }
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(p) = rest.find('&') {
        out.push_str(&rest[..p]);
        rest = &rest[p..];
        if let Some(semi) = rest[1..].find(';').filter(|&n| n <= 10) {
            let name = &rest[1..1 + semi];
            let rep: Option<String> = if let Some(num) = name.strip_prefix('#') {
                let code = if let Some(h) = num.strip_prefix('x').or_else(|| num.strip_prefix('X')) {
                    u32::from_str_radix(h, 16).ok()
                } else {
                    num.parse::<u32>().ok()
                };
                code.and_then(char::from_u32).map(|c| c.to_string())
            } else {
                let r = match name {
                    "amp" => "&", "lt" => "<", "gt" => ">", "quot" => "\"", "apos" => "'",
                    "nbsp" => "\u{a0}", "copy" => "\u{a9}", "reg" => "\u{ae}", "trade" => "\u{2122}",
                    "hellip" => "\u{2026}", "mdash" => "\u{2014}", "ndash" => "\u{2013}",
                    "laquo" => "\u{ab}", "raquo" => "\u{bb}", "euro" => "\u{20ac}",
                    _ => "",
                };
                if r.is_empty() { None } else { Some(r.to_string()) }
            };
            if let Some(r) = rep {
                out.push_str(&r);
                rest = &rest[semi + 2..];
                continue;
            }
        }
        out.push('&');
        rest = &rest[1..];
    }
    out.push_str(rest);
    out
}

fn closes(top: &str, new: &str) -> bool {
    match top {
        "p" => matches!(new,
            "p" | "div" | "ul" | "ol" | "dl" | "table" | "h1" | "h2" | "h3" | "h4" | "h5" | "h6" | "pre"
            | "blockquote" | "form" | "section" | "article" | "header" | "footer" | "nav" | "aside" | "hr"
            | "fieldset" | "address" | "figure" | "main"),
        "li" => new == "li",
        "dt" | "dd" => matches!(new, "dt" | "dd"),
        "option" => matches!(new, "option" | "optgroup"),
        "td" | "th" => matches!(new, "td" | "th" | "tr" | "tbody" | "thead" | "tfoot"),
        "tr" => matches!(new, "tr" | "tbody" | "thead" | "tfoot"),
        "thead" | "tbody" | "tfoot" => matches!(new, "thead" | "tbody" | "tfoot"),
        _ => false,
    }
}

fn attach(stack: &mut [Elem], k: Kid) {
    if let Some(t) = stack.last_mut() { t.kids.push(k); }
}

fn pop_into_parent(stack: &mut Vec<Elem>) {
    if stack.len() > 1 {
        let e = stack.pop().unwrap();
        attach(stack, Kid::Elem(e));
    }
}

fn parse_html(src: &str) -> Elem {
    let bytes = src.as_bytes();
    let len = bytes.len();
    let mut stack: Vec<Elem> = vec![Elem { tag: "#document".into(), attrs: Vec::new(), kids: Vec::new() }];
    let mut i = 0usize;
    let is_ws = |b: u8| b == b' ' || b == b'\t' || b == b'\n' || b == b'\r' || b == 0x0c;

    while i < len {
        if bytes[i] != b'<' {
            let j = src[i..].find('<').map_or(len, |n| i + n);
            attach(&mut stack, Kid::Text(decode_entities(&src[i..j])));
            i = j;
            continue;
        }
        let rest = &src[i..];
        if rest.starts_with("<!--") {
            i = rest.find("-->").map_or(len, |n| i + n + 3);
            continue;
        }
        if rest.starts_with("<!") || rest.starts_with("<?") {
            i = rest.find('>').map_or(len, |n| i + n + 1);
            continue;
        }
        if rest.starts_with("</") {
            let close = rest.find('>');
            let inner = match close { Some(n) => &rest[2..n], None => &rest[2..] };
            let name = inner.split_whitespace().next().unwrap_or("").to_ascii_lowercase();
            i += close.map_or(rest.len(), |n| n + 1);
            if let Some(pos) = stack.iter().rposition(|e| e.tag == name) {
                if pos >= 1 { while stack.len() > pos { pop_into_parent(&mut stack); } }
            }
            continue;
        }
        if !bytes.get(i + 1).is_some_and(|b| b.is_ascii_alphabetic()) {
            attach(&mut stack, Kid::Text("<".to_string()));
            i += 1;
            continue;
        }

        // open tag
        let mut j = i + 1;
        while j < len && !is_ws(bytes[j]) && bytes[j] != b'/' && bytes[j] != b'>' { j += 1; }
        let name = src[i + 1..j].to_ascii_lowercase();
        let mut attrs: Vec<(String, String)> = Vec::new();
        let mut self_close = false;
        loop {
            while j < len && is_ws(bytes[j]) { j += 1; }
            if j >= len { break; }
            if bytes[j] == b'>' { j += 1; break; }
            if bytes[j] == b'/' {
                if bytes.get(j + 1) == Some(&b'>') { self_close = true; j += 2; break; }
                j += 1;
                continue;
            }
            let ns = j;
            while j < len && !is_ws(bytes[j]) && !matches!(bytes[j], b'=' | b'>' | b'/') { j += 1; }
            if j == ns { j += 1; continue; }
            let aname = src[ns..j].to_ascii_lowercase();
            while j < len && is_ws(bytes[j]) { j += 1; }
            let mut value = String::new();
            if j < len && bytes[j] == b'=' {
                j += 1;
                while j < len && is_ws(bytes[j]) { j += 1; }
                if j < len && (bytes[j] == b'"' || bytes[j] == b'\'') {
                    let q = bytes[j];
                    j += 1;
                    let vs = j;
                    while j < len && bytes[j] != q { j += 1; }
                    value = decode_entities(&src[vs..j]);
                    if j < len { j += 1; }
                } else {
                    let vs = j;
                    while j < len && !is_ws(bytes[j]) && bytes[j] != b'>' { j += 1; }
                    value = decode_entities(&src[vs..j]);
                }
            }
            if !attrs.iter().any(|(k, _)| *k == aname) { attrs.push((aname, value)); }
        }
        i = j;

        while stack.len() > 1 && closes(&stack.last().unwrap().tag, &name) { pop_into_parent(&mut stack); }

        let too_deep = stack.len() >= MAX_DEPTH;
        if VOID.contains(&name.as_str()) || self_close || too_deep {
            attach(&mut stack, Kid::Elem(Elem { tag: name, attrs, kids: Vec::new() }));
        } else if matches!(name.as_str(), "script" | "style" | "textarea" | "title") {
            let lower = src[i..].to_ascii_lowercase();
            let needle = format!("</{name}");
            let (body_end, after) = match lower.find(&needle) {
                Some(n) => {
                    let close_gt = lower[n..].find('>').map_or(lower.len(), |g| n + g + 1);
                    (i + n, i + close_gt)
                }
                None => (len, len),
            };
            let raw = &src[i..body_end];
            let text = if name == "textarea" || name == "title" { decode_entities(raw) } else { raw.to_string() };
            let kids = if text.is_empty() { Vec::new() } else { vec![Kid::Text(text)] };
            attach(&mut stack, Kid::Elem(Elem { tag: name, attrs, kids }));
            i = after;
        } else {
            stack.push(Elem { tag: name, attrs, kids: Vec::new() });
        }
    }
    while stack.len() > 1 { pop_into_parent(&mut stack); }
    stack.pop().unwrap()
}

fn text_of_elem(e: &Elem, out: &mut String) {
    for k in &e.kids {
        match k { Kid::Text(t) => out.push_str(t), Kid::Elem(c) => text_of_elem(c, out) }
    }
}

fn elem_to_value(e: &Elem) -> Value {
    let mut text = String::new();
    text_of_elem(e, &mut text);
    let kids: Vec<Value> = e.kids.iter().map(|k| match k { Kid::Text(t) => sv(t), Kid::Elem(c) => elem_to_value(c) }).collect();
    let attrs: Vec<(String, Value)> = e.attrs.iter().map(|(k, v)| (k.clone(), sv(v))).collect();
    dv(vec![
        ("tag".into(), sv(&e.tag)),
        ("attrs".into(), dv(attrs)),
        ("children".into(), lv(kids)),
        ("text".into(), sv(&text)),
    ])
}

/// Parses HTML into a `#document` node (a plain dic).
pub fn parse_document(html: &str) -> Value { elem_to_value(&parse_html(html)) }

// ---------------------------------------------------------------------------
// Host document (set by a browser / embedding host)
// ---------------------------------------------------------------------------

static HOST_DOC: Mutex<Option<String>> = Mutex::new(None);

/// Called by the embedding host (e.g. JS glue passing `document.documentElement.outerHTML`).
pub fn set_document_html(html: &str) {
    if let Ok(mut g) = HOST_DOC.lock() { *g = Some(html.to_string()); }
}

// ---------------------------------------------------------------------------
// CSS selectors
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
enum AttrOp { Exists, Eq, Word, Dash, Prefix, Suffix, Sub }
#[derive(Debug, Clone)]
struct AttrSel { name: String, op: AttrOp, val: String }
#[derive(Debug, Clone)]
enum Pseudo { Nth(i64, i64), LastChild, OnlyChild, Empty, Not(Box<Simple>) }
#[derive(Debug, Clone, Default)]
struct Simple { tag: Option<String>, id: Option<String>, classes: Vec<String>, attrs: Vec<AttrSel>, pseudos: Vec<Pseudo> }
#[derive(Debug, Clone, Copy, PartialEq)]
enum Comb { Descendant, Child, Adjacent, Sibling }
type Complex = Vec<(Comb, Simple)>;

struct SelParser { c: Vec<char>, i: usize, src: String }

impl SelParser {
    fn err<T>(&self, m: &str) -> Result<T, SpadeError> { rt(format!("Invalid selector '{}': {m}", self.src)) }
    fn peek(&self) -> Option<char> { self.c.get(self.i).copied() }
    fn ws(&mut self) -> bool {
        let s = self.i;
        while self.peek().is_some_and(|c| c.is_whitespace()) { self.i += 1; }
        self.i > s
    }
    fn ident(&mut self) -> String {
        let s = self.i;
        while self.peek().is_some_and(|c| c.is_alphanumeric() || c == '-' || c == '_') { self.i += 1; }
        self.c[s..self.i].iter().collect()
    }
    fn expect(&mut self, ch: char) -> Result<(), SpadeError> {
        if self.peek() == Some(ch) { self.i += 1; Ok(()) } else { self.err(&format!("expected '{ch}'")) }
    }
    fn list(&mut self) -> Result<Vec<Complex>, SpadeError> {
        let mut out = Vec::new();
        loop {
            out.push(self.complex()?);
            self.ws();
            match self.peek() {
                Some(',') => { self.i += 1; }
                None => break,
                Some(c) => return self.err(&format!("unexpected '{c}'")),
            }
        }
        Ok(out)
    }
    fn complex(&mut self) -> Result<Complex, SpadeError> {
        self.ws();
        let mut parts: Complex = Vec::new();
        let mut comb = Comb::Descendant;
        loop {
            let s = self.simple()?;
            parts.push((comb, s));
            let had_ws = self.ws();
            match self.peek() {
                Some('>') => { self.i += 1; self.ws(); comb = Comb::Child; }
                Some('+') => { self.i += 1; self.ws(); comb = Comb::Adjacent; }
                Some('~') => { self.i += 1; self.ws(); comb = Comb::Sibling; }
                Some(',') | None => break,
                Some(_) if had_ws => comb = Comb::Descendant,
                Some(c) => return self.err(&format!("unexpected '{c}'")),
            }
        }
        Ok(parts)
    }
    fn simple(&mut self) -> Result<Simple, SpadeError> {
        let mut s = Simple::default();
        let mut any = false;
        loop {
            match self.peek() {
                Some('*') => { self.i += 1; any = true; }
                Some('#') => {
                    self.i += 1;
                    let n = self.ident();
                    if n.is_empty() { return self.err("empty id"); }
                    s.id = Some(n);
                    any = true;
                }
                Some('.') => {
                    self.i += 1;
                    let n = self.ident();
                    if n.is_empty() { return self.err("empty class"); }
                    s.classes.push(n);
                    any = true;
                }
                Some('[') => { self.i += 1; let a = self.attr()?; s.attrs.push(a); any = true; }
                Some(':') => { self.i += 1; let p = self.pseudo()?; s.pseudos.push(p); any = true; }
                Some(c) if !any && (c.is_alphabetic() || c == '_') => {
                    s.tag = Some(self.ident().to_ascii_lowercase());
                    any = true;
                }
                _ => break,
            }
        }
        if !any { return self.err("expected a selector"); }
        Ok(s)
    }
    fn attr(&mut self) -> Result<AttrSel, SpadeError> {
        self.ws();
        let name = self.ident().to_ascii_lowercase();
        if name.is_empty() { return self.err("empty attribute name"); }
        self.ws();
        let op = match self.peek() {
            Some(']') => { self.i += 1; return Ok(AttrSel { name, op: AttrOp::Exists, val: String::new() }); }
            Some('=') => { self.i += 1; AttrOp::Eq }
            Some(c @ ('~' | '|' | '^' | '$' | '*')) if self.c.get(self.i + 1) == Some(&'=') => {
                self.i += 2;
                match c { '~' => AttrOp::Word, '|' => AttrOp::Dash, '^' => AttrOp::Prefix, '$' => AttrOp::Suffix, _ => AttrOp::Sub }
            }
            _ => return self.err("bad attribute selector"),
        };
        self.ws();
        let val: String = match self.peek() {
            Some(q @ ('"' | '\'')) => {
                self.i += 1;
                let s = self.i;
                while self.peek().is_some_and(|c| c != q) { self.i += 1; }
                if self.peek().is_none() { return self.err("unterminated string"); }
                let v: String = self.c[s..self.i].iter().collect();
                self.i += 1;
                v
            }
            _ => {
                let s = self.i;
                while self.peek().is_some_and(|c| c != ']' && !c.is_whitespace()) { self.i += 1; }
                self.c[s..self.i].iter().collect()
            }
        };
        self.ws();
        if matches!(self.peek(), Some('i' | 'I' | 's' | 'S')) { self.i += 1; self.ws(); }
        self.expect(']')?;
        Ok(AttrSel { name, op, val })
    }
    fn pseudo(&mut self) -> Result<Pseudo, SpadeError> {
        let name = self.ident().to_ascii_lowercase();
        match name.as_str() {
            "first-child" => Ok(Pseudo::Nth(0, 1)),
            "last-child" => Ok(Pseudo::LastChild),
            "only-child" => Ok(Pseudo::OnlyChild),
            "empty" => Ok(Pseudo::Empty),
            "not" => {
                self.expect('(')?;
                self.ws();
                let inner = self.simple()?;
                self.ws();
                self.expect(')')?;
                Ok(Pseudo::Not(Box::new(inner)))
            }
            "nth-child" => {
                self.expect('(')?;
                let s = self.i;
                while self.peek().is_some_and(|c| c != ')') { self.i += 1; }
                let arg: String = self.c[s..self.i].iter().collect();
                self.expect(')')?;
                match parse_nth(&arg) {
                    Some((a, b)) => Ok(Pseudo::Nth(a, b)),
                    None => self.err(&format!("bad :nth-child({arg})")),
                }
            }
            other => self.err(&format!("unsupported pseudo-class ':{other}'")),
        }
    }
}

fn parse_nth(arg: &str) -> Option<(i64, i64)> {
    let a: String = arg.chars().filter(|c| !c.is_whitespace()).collect::<String>().to_ascii_lowercase();
    match a.as_str() {
        "odd" => return Some((2, 1)),
        "even" => return Some((2, 0)),
        _ => {}
    }
    if let Some(p) = a.find('n') {
        let (as_, bs) = (&a[..p], &a[p + 1..]);
        let av = match as_ { "" | "+" => 1, "-" => -1, x => x.parse::<i64>().ok()? };
        let bv = if bs.is_empty() { 0 } else { bs.parse::<i64>().ok()? };
        Some((av, bv))
    } else {
        a.parse::<i64>().ok().map(|n| (0, n))
    }
}

fn nth_matches(a: i64, b: i64, pos: i64) -> bool {
    if a == 0 { return pos == b; }
    let diff = pos - b;
    diff % a == 0 && diff / a >= 0
}

struct Flat {
    node: Value,
    tag: String,
    attrs: Vec<(String, String)>,
    parent: Option<usize>,
    prev: Vec<usize>,
    nth: usize,
    count: usize,
    has_kids: bool,
}

fn make_flat(node: &Value, parent: Option<usize>, prev: Vec<usize>, nth: usize, count: usize) -> Flat {
    Flat {
        node: node.clone(), tag: tag_of(node), attrs: attrs_of(node), parent, prev, nth, count,
        has_kids: !children_of(node).is_empty(),
    }
}

fn flatten(node: &Value, parent: usize, out: &mut Vec<Flat>, depth: usize) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    let elems: Vec<Value> = children_of(node).into_iter().filter(is_elem).collect();
    let count = elems.len();
    let mut sibs: Vec<usize> = Vec::new();
    for (n, c) in elems.iter().enumerate() {
        let idx = out.len();
        out.push(make_flat(c, Some(parent), sibs.clone(), n + 1, count));
        sibs.push(idx);
        flatten(c, idx, out, depth + 1)?;
    }
    Ok(())
}

fn attr_ok(v: Option<&str>, a: &AttrSel) -> bool {
    let Some(x) = v else { return false };
    match a.op {
        AttrOp::Exists => true,
        AttrOp::Eq => x == a.val,
        AttrOp::Word => x.split_whitespace().any(|w| w == a.val),
        AttrOp::Dash => x == a.val || x.starts_with(&format!("{}-", a.val)),
        AttrOp::Prefix => !a.val.is_empty() && x.starts_with(&a.val),
        AttrOp::Suffix => !a.val.is_empty() && x.ends_with(&a.val),
        AttrOp::Sub => !a.val.is_empty() && x.contains(&a.val),
    }
}

fn match_simple(f: &Flat, s: &Simple) -> bool {
    if let Some(t) = &s.tag { if !f.tag.eq_ignore_ascii_case(t) { return false; } }
    let find = |name: &str| f.attrs.iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, v)| v.as_str());
    if let Some(id) = &s.id { if find("id") != Some(id.as_str()) { return false; } }
    if !s.classes.is_empty() {
        let cls = find("class").unwrap_or("");
        if !s.classes.iter().all(|c| cls.split_whitespace().any(|w| w == c)) { return false; }
    }
    for a in &s.attrs { if !attr_ok(find(&a.name), a) { return false; } }
    for p in &s.pseudos {
        let ok = match p {
            Pseudo::Nth(a, b) => nth_matches(*a, *b, f.nth as i64),
            Pseudo::LastChild => f.nth == f.count,
            Pseudo::OnlyChild => f.count == 1,
            Pseudo::Empty => !f.has_kids,
            Pseudo::Not(inner) => !match_simple(f, inner),
        };
        if !ok { return false; }
    }
    true
}

fn match_at(flat: &[Flat], parts: &[(Comb, Simple)], pi: usize, i: usize) -> bool {
    if !match_simple(&flat[i], &parts[pi].1) { return false; }
    if pi == 0 { return true; }
    match parts[pi].0 {
        Comb::Child => flat[i].parent.is_some_and(|p| match_at(flat, parts, pi - 1, p)),
        Comb::Descendant => {
            let mut cur = flat[i].parent;
            while let Some(p) = cur {
                if match_at(flat, parts, pi - 1, p) { return true; }
                cur = flat[p].parent;
            }
            false
        }
        Comb::Adjacent => flat[i].prev.last().is_some_and(|&p| match_at(flat, parts, pi - 1, p)),
        Comb::Sibling => flat[i].prev.iter().any(|&p| match_at(flat, parts, pi - 1, p)),
    }
}

/// Runs a CSS selector list against the subtree below `root` (root itself is never returned).
pub fn query_nodes(root: &Value, selector: &str, first_only: bool) -> Result<Vec<Value>, SpadeError> {
    if !is_elem(root) { return rt("query: expected a DOM node (a dic with \"tag\")"); }
    let mut p = SelParser { c: selector.chars().collect(), i: 0, src: selector.to_string() };
    let groups = p.list()?;
    let mut flat = vec![make_flat(root, None, Vec::new(), 1, 1)];
    flatten(root, 0, &mut flat, 0)?;
    let mut out = Vec::new();
    for i in 1..flat.len() {
        if groups.iter().any(|g| match_at(&flat, g, g.len() - 1, i)) {
            out.push(flat[i].node.clone());
            if first_only { break; }
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// Serialization back to HTML / text
// ---------------------------------------------------------------------------

fn esc_text(s: &str) -> String { s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;") }
fn esc_attr(s: &str) -> String { s.replace('&', "&amp;").replace('"', "&quot;") }

fn write_children(v: &Value, out: &mut String, depth: usize, raw: bool) -> Result<(), SpadeError> {
    for c in children_of(v) { write_node(&c, out, depth + 1, raw)?; }
    Ok(())
}

fn write_node(v: &Value, out: &mut String, depth: usize, raw: bool) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    match v {
        Value::Str(t) => { if raw { out.push_str(t) } else { out.push_str(&esc_text(t)) } }
        Value::Dic(_) if is_elem(v) => {
            let tag = tag_of(v);
            if tag == "#document" { return write_children(v, out, depth, false); }
            out.push('<');
            out.push_str(&tag);
            for (k, x) in attrs_of(v) { out.push_str(&format!(" {k}=\"{}\"", esc_attr(&x))); }
            out.push('>');
            if !VOID.contains(&tag.as_str()) {
                write_children(v, out, depth, matches!(tag.as_str(), "script" | "style"))?;
                out.push_str(&format!("</{tag}>"));
            }
        }
        other => out.push_str(&esc_text(&other.to_spade_string())),
    }
    Ok(())
}

fn text_content(v: &Value, out: &mut String, depth: usize) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    match v {
        Value::Str(t) => out.push_str(t),
        Value::Dic(_) if is_elem(v) => { for c in children_of(v) { text_content(&c, out, depth + 1)?; } }
        _ => {}
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// JSON  (dic <-> JSON text)
// ---------------------------------------------------------------------------

fn json_str(s: &str, out: &mut String) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
}

fn nl(out: &mut String, indent: Option<usize>, level: usize) {
    if let Some(n) = indent { out.push('\n'); out.push_str(&" ".repeat(n * level)); }
}

/// Serializes any JSON-compatible SpadeScript value.
pub fn to_json(v: &Value, indent: Option<usize>) -> Result<String, SpadeError> {
    let mut out = String::new();
    write_json(v, &mut out, indent, 0)?;
    Ok(out)
}

fn write_json(v: &Value, out: &mut String, indent: Option<usize>, level: usize) -> Result<(), SpadeError> {
    if level > MAX_DEPTH { return rt("json.stringify: value is too deep (or contains a cycle)"); }
    match v {
        Value::Null => out.push_str("null"),
        Value::Bool(b) => out.push_str(if *b { "true" } else { "false" }),
        Value::Int(i) => out.push_str(&i.to_string()),
        Value::Float(f) => {
            if f.is_finite() {
                let t = f.to_string();
                out.push_str(&t);
                if !t.contains('.') && !t.contains('e') { out.push_str(".0"); }
            } else { out.push_str("null"); }
        }
        Value::Str(s) => json_str(s, out),
        Value::List(l) => {
            let items = l.borrow().to_vec_cloned();
            if items.is_empty() { out.push_str("[]"); return Ok(()); }
            out.push('[');
            for (n, it) in items.iter().enumerate() {
                if n > 0 { out.push(','); }
                nl(out, indent, level + 1);
                write_json(it, out, indent, level + 1)?;
            }
            nl(out, indent, level);
            out.push(']');
        }
        Value::Dic(d) => {
            let items = d.borrow().clone();
            if items.is_empty() { out.push_str("{}"); return Ok(()); }
            out.push('{');
            for (n, (k, x)) in items.iter().enumerate() {
                if n > 0 { out.push(','); }
                nl(out, indent, level + 1);
                json_str(k, out);
                out.push(':');
                if indent.is_some() { out.push(' '); }
                write_json(x, out, indent, level + 1)?;
            }
            nl(out, indent, level);
            out.push('}');
        }
        other => return rt(format!("json.stringify: cannot convert a {} to JSON", other.type_name())),
    }
    Ok(())
}

struct JsonParser<'a> { s: &'a [u8], i: usize }

impl JsonParser<'_> {
    fn err<T>(&self, m: &str) -> Result<T, SpadeError> { rt(format!("Invalid JSON at byte {}: {m}", self.i)) }
    fn ws(&mut self) { while self.i < self.s.len() && matches!(self.s[self.i], b' ' | b'\t' | b'\n' | b'\r') { self.i += 1; } }
    fn lit(&mut self, word: &str, v: Value) -> Result<Value, SpadeError> {
        if self.s[self.i..].starts_with(word.as_bytes()) { self.i += word.len(); Ok(v) } else { self.err("unexpected token") }
    }
    fn hex4(&mut self) -> Result<u32, SpadeError> {
        if self.i + 4 > self.s.len() { return self.err("bad \\u escape"); }
        let t = std::str::from_utf8(&self.s[self.i..self.i + 4]).ok().and_then(|h| u32::from_str_radix(h, 16).ok());
        match t { Some(n) => { self.i += 4; Ok(n) } None => self.err("bad \\u escape") }
    }
    fn string(&mut self) -> Result<String, SpadeError> {
        self.i += 1;
        let mut buf: Vec<u8> = Vec::new();
        loop {
            let Some(&b) = self.s.get(self.i) else { return self.err("unterminated string") };
            self.i += 1;
            match b {
                b'"' => break,
                b'\\' => {
                    let Some(&e) = self.s.get(self.i) else { return self.err("unterminated escape") };
                    self.i += 1;
                    let ch = match e {
                        b'"' => '"', b'\\' => '\\', b'/' => '/', b'b' => '\u{8}', b'f' => '\u{c}',
                        b'n' => '\n', b'r' => '\r', b't' => '\t',
                        b'u' => {
                            let hi = self.hex4()?;
                            if (0xD800..0xDC00).contains(&hi) && self.s[self.i..].starts_with(b"\\u") {
                                self.i += 2;
                                let lo = self.hex4()?;
                                char::from_u32(0x10000 + ((hi - 0xD800) << 10) + lo.wrapping_sub(0xDC00)).unwrap_or('\u{fffd}')
                            } else { char::from_u32(hi).unwrap_or('\u{fffd}') }
                        }
                        _ => return self.err("bad escape"),
                    };
                    let mut tmp = [0u8; 4];
                    buf.extend_from_slice(ch.encode_utf8(&mut tmp).as_bytes());
                }
                _ => buf.push(b),
            }
        }
        String::from_utf8(buf).or_else(|_| self.err("invalid UTF-8 in string"))
    }
    fn value(&mut self, depth: usize) -> Result<Value, SpadeError> {
        if depth > MAX_DEPTH { return self.err("nesting too deep"); }
        self.ws();
        match self.s.get(self.i).copied() {
            None => self.err("unexpected end"),
            Some(b'n') => self.lit("null", Value::Null),
            Some(b't') => self.lit("true", Value::Bool(true)),
            Some(b'f') => self.lit("false", Value::Bool(false)),
            Some(b'"') => { let s = self.string()?; Ok(sv(&s)) }
            Some(b'[') => {
                self.i += 1;
                let mut items = Vec::new();
                self.ws();
                if self.s.get(self.i) == Some(&b']') { self.i += 1; return Ok(lv(items)); }
                loop {
                    items.push(self.value(depth + 1)?);
                    self.ws();
                    match self.s.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b']') => { self.i += 1; break; }
                        _ => return self.err("expected ',' or ']'"),
                    }
                }
                Ok(lv(items))
            }
            Some(b'{') => {
                self.i += 1;
                let mut items: Vec<(String, Value)> = Vec::new();
                self.ws();
                if self.s.get(self.i) == Some(&b'}') { self.i += 1; return Ok(dv(items)); }
                loop {
                    self.ws();
                    if self.s.get(self.i) != Some(&b'"') { return self.err("expected a string key"); }
                    let k = self.string()?;
                    self.ws();
                    if self.s.get(self.i) != Some(&b':') { return self.err("expected ':'"); }
                    self.i += 1;
                    let v = self.value(depth + 1)?;
                    if let Some(slot) = items.iter_mut().find(|(ek, _)| *ek == k) { slot.1 = v; } else { items.push((k, v)); }
                    self.ws();
                    match self.s.get(self.i) {
                        Some(b',') => self.i += 1,
                        Some(b'}') => { self.i += 1; break; }
                        _ => return self.err("expected ',' or '}'"),
                    }
                }
                Ok(dv(items))
            }
            Some(b'-' | b'0'..=b'9') => {
                let st = self.i;
                while self.i < self.s.len() && matches!(self.s[self.i], b'-' | b'+' | b'.' | b'e' | b'E' | b'0'..=b'9') { self.i += 1; }
                let t = std::str::from_utf8(&self.s[st..self.i]).unwrap_or("");
                if !t.contains(['.', 'e', 'E']) {
                    if let Ok(n) = t.parse::<i64>() { return Ok(Value::Int(n)); }
                }
                match t.parse::<f64>() { Ok(f) => Ok(Value::Float(f)), Err(_) => self.err("bad number") }
            }
            Some(_) => self.err("unexpected character"),
        }
    }
}

/// Parses JSON text into dics / lists / scalars.
pub fn from_json(text: &str) -> Result<Value, SpadeError> {
    let mut p = JsonParser { s: text.as_bytes(), i: 0 };
    let v = p.value(0)?;
    p.ws();
    if p.i != p.s.len() { return p.err("trailing characters"); }
    Ok(v)
}

// ---------------------------------------------------------------------------
// Command handlers (registered in commands.rs as `dom.*`, `json.*`, `dic.*`, ...)
// ---------------------------------------------------------------------------

type Named = Vec<(String, Value)>;

fn node_and_args(rec: Option<Value>, mut args: Vec<Value>, who: &str) -> Result<(Value, Vec<Value>), SpadeError> {
    let node = match rec {
        Some(v @ Value::Dic(_)) => v,
        _ => {
            if args.is_empty() { return rt(format!("{who} expects a DOM node as its first argument")); }
            args.remove(0)
        }
    };
    if !is_elem(&node) {
        return rt(format!("{who}: expected a DOM node (a dic with a \"tag\" key), got {}", node.type_name()));
    }
    Ok((node, args))
}

fn str_arg(args: &[Value], n: usize, who: &str, what: &str) -> Result<String, SpadeError> {
    match args.get(n) {
        Some(Value::Str(s)) => Ok(s.to_string()),
        Some(o) => rt(format!("{who}: {what} must be a str, got {}", o.type_name())),
        None => rt(format!("{who}: missing {what}")),
    }
}

pub fn cmd_dom_parse(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let html = match rec { Some(Value::Str(s)) => s.to_string(), _ => str_arg(&args, 0, "dom.parse", "html")? };
    Ok(parse_document(&html))
}

pub fn cmd_dom_load(_r: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let path = str_arg(&args, 0, "dom.load", "path")?;
    let html = std::fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("dom.load: cannot read '{path}': {e}")))?;
    Ok(parse_document(&html))
}

pub fn cmd_dom_document(_r: Option<Value>, _a: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let html = HOST_DOC.lock().ok().and_then(|g| g.clone());
    match html {
        Some(h) => Ok(parse_document(&h)),
        None => rt("dom.document: no host document is available (a browser host must provide one; use dom.parse[html] or dom.load[path] otherwise)"),
    }
}

pub fn cmd_dom_query(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "query")?;
    let sel = str_arg(&rest, 0, "query", "selector")?;
    Ok(query_nodes(&node, &sel, true)?.into_iter().next().unwrap_or(Value::Null))
}

pub fn cmd_dom_query_all(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "query_all")?;
    let sel = str_arg(&rest, 0, "query_all", "selector")?;
    Ok(lv(query_nodes(&node, &sel, false)?))
}

pub fn cmd_dom_attr(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "attr")?;
    let name = str_arg(&rest, 0, "attr", "attribute name")?;
    Ok(attrs_of(&node).iter().find(|(k, _)| k.eq_ignore_ascii_case(&name)).map_or(Value::Null, |(_, v)| sv(v)))
}

pub fn cmd_dom_text(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "text")?;
    let mut out = String::new();
    text_content(&node, &mut out, 0)?;
    Ok(sv(&out))
}

pub fn cmd_dom_html(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "html")?;
    let mut out = String::new();
    write_node(&node, &mut out, 0, false)?;
    Ok(sv(&out))
}

pub fn cmd_dom_inner_html(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "inner_html")?;
    let mut out = String::new();
    write_children(&node, &mut out, 0, matches!(tag_of(&node).as_str(), "script" | "style"))?;
    Ok(sv(&out))
}

pub fn cmd_dom_elements(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "elements")?;
    Ok(lv(children_of(&node).into_iter().filter(is_elem).collect()))
}

pub fn cmd_dom_classes(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "classes")?;
    let cls = attrs_of(&node).into_iter().find(|(k, _)| k == "class").map(|(_, v)| v).unwrap_or_default();
    Ok(lv(cls.split_whitespace().map(sv).collect()))
}

pub fn cmd_json_parse(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let text = match rec { Some(Value::Str(s)) => s.to_string(), _ => str_arg(&args, 0, "json.parse", "text")? };
    from_json(&text)
}

pub fn cmd_json_stringify(rec: Option<Value>, mut args: Vec<Value>, named: Named) -> Result<Value, SpadeError> {
    let v = match rec {
        Some(v @ (Value::Dic(_) | Value::List(_))) => v,
        _ => { if args.is_empty() { return rt("json.stringify expects a value"); } args.remove(0) }
    };
    let indent = match named.iter().find(|(k, _)| k == "indent").map(|(_, v)| v) {
        Some(Value::Int(n)) if *n > 0 => Some((*n).min(16) as usize),
        _ => None,
    };
    Ok(sv(&to_json(&v, indent)?))
}

// ---------------------------------------------------------------------------
// Unit tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const PAGE: &str = r#"<!DOCTYPE html>
<html lang="en"><head><title>Demo &amp; Co</title><style>p > a { color: red }</style></head>
<body class="home dark">
  <!-- a comment -->
  <div id="main" class="card big">
    <h1>Hello <b>World</b></h1>
    <p class="intro">First <a href="/a?x=1&amp;y=2" class="btn primary">link A</a></p>
    <ul><li>one<li>two<li class="last">three</ul>
    <img src="x.png" alt='pic'><br>
    <input disabled value=plain>
  </div>
  <script>if (a < b && c > d) { go(); }</script>
</body></html>"#;

    fn doc() -> Value { parse_document(PAGE) }
    fn texts(v: Vec<Value>) -> Vec<String> {
        v.iter().map(|n| { let mut s = String::new(); text_content(n, &mut s, 0).unwrap(); s }).collect()
    }
    fn q(sel: &str) -> Vec<String> { texts(query_nodes(&doc(), sel, false).unwrap()) }

    #[test]
    fn parses_structure_and_entities() {
        assert_eq!(q("title"), vec!["Demo & Co"]);
        assert_eq!(q("h1"), vec!["Hello World"]);
        assert_eq!(tag_of(&doc()), "#document");
    }

    #[test]
    fn selectors_basic() {
        assert_eq!(q("#main").len(), 1);
        assert_eq!(q(".card").len(), 1);
        assert_eq!(q("div.card.big#main").len(), 1);
        assert_eq!(q("a.btn.primary"), vec!["link A"]);
        assert_eq!(q("li").len(), 3);
        assert_eq!(q("body.home.dark").len(), 1);
        assert_eq!(q("*").len() > 10, true);
    }

    #[test]
    fn selectors_combinators() {
        assert_eq!(q("div a"), vec!["link A"]);
        assert_eq!(q("p > a"), vec!["link A"]);
        assert_eq!(q("div > a").len(), 0);
        assert_eq!(q("h1 + p"), vec!["First link A"]);
        assert_eq!(q("h1 ~ ul li").len(), 3);
        assert_eq!(q("h1, p.intro").len(), 2);
    }

    #[test]
    fn selectors_attributes_and_pseudos() {
        assert_eq!(q("a[href]").len(), 1);
        assert_eq!(q("a[href^='/a']").len(), 1);
        assert_eq!(q("a[href$='y=2']").len(), 1);
        assert_eq!(q("a[href*='x=1']").len(), 1);
        assert_eq!(q("[class~=intro]").len(), 1);
        assert_eq!(q("img[alt=pic]").len(), 1);
        assert_eq!(q("input[disabled]").len(), 1);
        assert_eq!(q("li:first-child"), vec!["one"]);
        assert_eq!(q("li:last-child"), vec!["three"]);
        assert_eq!(q("li:nth-child(2)"), vec!["two"]);
        assert_eq!(q("li:nth-child(odd)"), vec!["one", "three"]);
        assert_eq!(q("li:not(.last)"), vec!["one", "two"]);
        assert_eq!(q("br:empty").len(), 1);
    }

    #[test]
    fn unclosed_and_void_and_raw_text() {
        assert_eq!(q("ul > li").len(), 3);
        assert_eq!(q("script"), vec!["if (a < b && c > d) { go(); }"]);
        assert_eq!(q("style"), vec!["p > a { color: red }"]);
        assert_eq!(q("br").len(), 1);
    }

    #[test]
    fn bad_selector_is_an_error() {
        assert!(query_nodes(&doc(), "div >", false).is_err());
        assert!(query_nodes(&doc(), "a[href", false).is_err());
        assert!(query_nodes(&doc(), "a:hover", false).is_err());
    }

    #[test]
    fn first_match_and_attr_and_html_round_trip() {
        let a = query_nodes(&doc(), "a", true).unwrap().remove(0);
        let v = cmd_dom_attr(Some(a.clone()), vec![sv("href")], vec![]).unwrap();
        assert_eq!(v.to_spade_string(), "/a?x=1&y=2");
        assert!(matches!(cmd_dom_attr(Some(a.clone()), vec![sv("nope")], vec![]).unwrap(), Value::Null));
        let html = cmd_dom_html(Some(a), vec![], vec![]).unwrap().to_spade_string();
        assert_eq!(html, "<a href=\"/a?x=1&amp;y=2\" class=\"btn primary\">link A</a>");
        let again = parse_document(&html);
        assert_eq!(texts(query_nodes(&again, "a", false).unwrap()), vec!["link A"]);
    }

    #[test]
    fn json_round_trip_and_errors() {
        let src = r#"{"a":1,"b":[true,null,2.5,"x\n\u00e9\ud83d\ude00"],"c":{"d":-3}}"#;
        let v = from_json(src).unwrap();
        let out = to_json(&v, None).unwrap();
        assert_eq!(out, r#"{"a":1,"b":[true,null,2.5,"x\né😀"],"c":{"d":-3}}"#);
        assert!(from_json("{\"a\":}").is_err());
        assert!(from_json("[1,2").is_err());
        assert!(from_json("1 2").is_err());
        let pretty = to_json(&from_json("{\"k\":[1,2]}").unwrap(), Some(2)).unwrap();
        assert_eq!(pretty, "{\n  \"k\": [\n    1,\n    2\n  ]\n}");
    }

    #[test]
    fn a_dom_node_is_json() {
        let d = parse_document("<p id=x>hi <b>you</b></p>");
        let j = to_json(&d, None).unwrap();
        let back = from_json(&j).unwrap();
        assert_eq!(texts(query_nodes(&back, "b", false).unwrap()), vec!["you"]);
    }
}
