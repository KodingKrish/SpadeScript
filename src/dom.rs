//! DOM layer + JSON for SpadeScript (v2).
//!
//! A DOM node is a plain `dic` (JSON-shaped), just like every other SpadeScript dictionary:
//!   { "tag": "a", "attrs": { "href": "/x" }, "children": [ "text", { ...node... } ], "text": "textContent" }
//! `children` mixes strings (text nodes) and element dics, like JS `childNodes`.
//! Nodes are shared references (like JS): editing a node through any variable edits the tree.
//! `text` is a snapshot made at parse time; `dom.text[node]` always recomputes it from the
//! real structure and `dom.refresh[root]` re-syncs every `text` field after edits.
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
fn kv(k: &str, v: Value) -> (String, Value) { (k.to_string(), v) }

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
fn attr_of(v: &Value, name: &str) -> Option<String> {
    attrs_of(v).into_iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, x)| x)
}
fn same(a: &Value, b: &Value) -> bool {
    matches!((a, b), (Value::Dic(x), Value::Dic(y)) if Rc::ptr_eq(x, y))
}
fn collapse_ws(s: &str) -> String { s.split_whitespace().collect::<Vec<_>>().join(" ") }

fn set_key(d: &Rc<RefCell<Vec<(String, Value)>>>, key: &str, val: Value) {
    let mut b = d.borrow_mut();
    if let Some(slot) = b.iter_mut().find(|(k, _)| k == key) { slot.1 = val; } else { b.push((key.to_string(), val)); }
}

// ---------------------------------------------------------------------------
// HTML entities (the full HTML 4 table, generated from Python's html.entities)
// ---------------------------------------------------------------------------

const ENTITIES: &[(&str, u32)] = &[
    ("AElig", 198), ("Aacute", 193), ("Acirc", 194), ("Agrave", 192), ("Alpha", 913), ("Aring",
    197), ("Atilde", 195), ("Auml", 196), ("Beta", 914), ("Ccedil", 199), ("Chi", 935), ("Dagger",
    8225), ("Delta", 916), ("ETH", 208), ("Eacute", 201), ("Ecirc", 202), ("Egrave", 200),
    ("Epsilon", 917), ("Eta", 919), ("Euml", 203), ("Gamma", 915), ("Iacute", 205), ("Icirc", 206),
    ("Igrave", 204), ("Iota", 921), ("Iuml", 207), ("Kappa", 922), ("Lambda", 923), ("Mu", 924),
    ("Ntilde", 209), ("Nu", 925), ("OElig", 338), ("Oacute", 211), ("Ocirc", 212), ("Ograve", 210),
    ("Omega", 937), ("Omicron", 927), ("Oslash", 216), ("Otilde", 213), ("Ouml", 214), ("Phi", 934),
    ("Pi", 928), ("Prime", 8243), ("Psi", 936), ("Rho", 929), ("Scaron", 352), ("Sigma", 931),
    ("THORN", 222), ("Tau", 932), ("Theta", 920), ("Uacute", 218), ("Ucirc", 219), ("Ugrave", 217),
    ("Upsilon", 933), ("Uuml", 220), ("Xi", 926), ("Yacute", 221), ("Yuml", 376), ("Zeta", 918),
    ("aacute", 225), ("acirc", 226), ("acute", 180), ("aelig", 230), ("agrave", 224), ("alefsym",
    8501), ("alpha", 945), ("amp", 38), ("and", 8743), ("ang", 8736), ("aring", 229), ("asymp",
    8776), ("atilde", 227), ("auml", 228), ("bdquo", 8222), ("beta", 946), ("brvbar", 166), ("bull",
    8226), ("cap", 8745), ("ccedil", 231), ("cedil", 184), ("cent", 162), ("chi", 967), ("circ",
    710), ("clubs", 9827), ("cong", 8773), ("copy", 169), ("crarr", 8629), ("cup", 8746), ("curren",
    164), ("dArr", 8659), ("dagger", 8224), ("darr", 8595), ("deg", 176), ("delta", 948), ("diams",
    9830), ("divide", 247), ("eacute", 233), ("ecirc", 234), ("egrave", 232), ("empty", 8709),
    ("emsp", 8195), ("ensp", 8194), ("epsilon", 949), ("equiv", 8801), ("eta", 951), ("eth", 240),
    ("euml", 235), ("euro", 8364), ("exist", 8707), ("fnof", 402), ("forall", 8704), ("frac12",
    189), ("frac14", 188), ("frac34", 190), ("frasl", 8260), ("gamma", 947), ("ge", 8805), ("gt",
    62), ("hArr", 8660), ("harr", 8596), ("hearts", 9829), ("hellip", 8230), ("iacute", 237),
    ("icirc", 238), ("iexcl", 161), ("igrave", 236), ("image", 8465), ("infin", 8734), ("int",
    8747), ("iota", 953), ("iquest", 191), ("isin", 8712), ("iuml", 239), ("kappa", 954), ("lArr",
    8656), ("lambda", 955), ("lang", 9001), ("laquo", 171), ("larr", 8592), ("lceil", 8968),
    ("ldquo", 8220), ("le", 8804), ("lfloor", 8970), ("lowast", 8727), ("loz", 9674), ("lrm", 8206),
    ("lsaquo", 8249), ("lsquo", 8216), ("lt", 60), ("macr", 175), ("mdash", 8212), ("micro", 181),
    ("middot", 183), ("minus", 8722), ("mu", 956), ("nabla", 8711), ("nbsp", 160), ("ndash", 8211),
    ("ne", 8800), ("ni", 8715), ("not", 172), ("notin", 8713), ("nsub", 8836), ("ntilde", 241),
    ("nu", 957), ("oacute", 243), ("ocirc", 244), ("oelig", 339), ("ograve", 242), ("oline", 8254),
    ("omega", 969), ("omicron", 959), ("oplus", 8853), ("or", 8744), ("ordf", 170), ("ordm", 186),
    ("oslash", 248), ("otilde", 245), ("otimes", 8855), ("ouml", 246), ("para", 182), ("part",
    8706), ("permil", 8240), ("perp", 8869), ("phi", 966), ("pi", 960), ("piv", 982), ("plusmn",
    177), ("pound", 163), ("prime", 8242), ("prod", 8719), ("prop", 8733), ("psi", 968), ("quot",
    34), ("rArr", 8658), ("radic", 8730), ("rang", 9002), ("raquo", 187), ("rarr", 8594), ("rceil",
    8969), ("rdquo", 8221), ("real", 8476), ("reg", 174), ("rfloor", 8971), ("rho", 961), ("rlm",
    8207), ("rsaquo", 8250), ("rsquo", 8217), ("sbquo", 8218), ("scaron", 353), ("sdot", 8901),
    ("sect", 167), ("shy", 173), ("sigma", 963), ("sigmaf", 962), ("sim", 8764), ("spades", 9824),
    ("sub", 8834), ("sube", 8838), ("sum", 8721), ("sup", 8835), ("sup1", 185), ("sup2", 178),
    ("sup3", 179), ("supe", 8839), ("szlig", 223), ("tau", 964), ("there4", 8756), ("theta", 952),
    ("thetasym", 977), ("thinsp", 8201), ("thorn", 254), ("tilde", 732), ("times", 215), ("trade",
    8482), ("uArr", 8657), ("uacute", 250), ("uarr", 8593), ("ucirc", 251), ("ugrave", 249), ("uml",
    168), ("upsih", 978), ("upsilon", 965), ("uuml", 252), ("weierp", 8472), ("xi", 958), ("yacute",
    253), ("yen", 165), ("yuml", 255), ("zeta", 950), ("zwj", 8205), ("zwnj", 8204)
];

fn named_entity(name: &str) -> Option<char> {
    if name == "apos" { return Some('\''); }
    ENTITIES.binary_search_by(|(n, _)| (*n).cmp(name)).ok().and_then(|i| char::from_u32(ENTITIES[i].1))
}

fn decode_entities(s: &str) -> String {
    if !s.contains('&') { return s.to_string(); }
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while let Some(p) = rest.find('&') {
        out.push_str(&rest[..p]);
        rest = &rest[p..];
        if let Some(semi) = rest[1..].find(';').filter(|&n| n <= 10) {
            let name = &rest[1..1 + semi];
            let rep: Option<char> = if let Some(num) = name.strip_prefix('#') {
                let code = if let Some(h) = num.strip_prefix('x').or_else(|| num.strip_prefix('X')) {
                    u32::from_str_radix(h, 16).ok()
                } else {
                    num.parse::<u32>().ok()
                };
                code.and_then(char::from_u32)
            } else {
                named_entity(name)
            };
            if let Some(c) = rep {
                out.push(c);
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

// ---------------------------------------------------------------------------
// HTML parser (tolerant, no dependencies)
// ---------------------------------------------------------------------------

enum Kid { Text(String), Elem(Elem) }
struct Elem { tag: String, attrs: Vec<(String, String)>, kids: Vec<Kid> }

const VOID: &[&str] = &[
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr",
];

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
        if rest.starts_with("<![CDATA[") {
            let end = rest.find("]]>");
            let body = &rest[9..end.unwrap_or(rest.len())];
            if !body.is_empty() { attach(&mut stack, Kid::Text(body.to_string())); }
            i += end.map_or(rest.len(), |n| n + 3);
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

fn kid_to_value(k: &Kid) -> Value {
    match k { Kid::Text(t) => sv(t), Kid::Elem(c) => elem_to_value(c) }
}

fn elem_to_value(e: &Elem) -> Value {
    let mut text = String::new();
    text_of_elem(e, &mut text);
    let kids: Vec<Value> = e.kids.iter().map(kid_to_value).collect();
    let attrs: Vec<(String, Value)> = e.attrs.iter().map(|(k, v)| (k.clone(), sv(v))).collect();
    dv(vec![kv("tag", sv(&e.tag)), kv("attrs", dv(attrs)), kv("children", lv(kids)), kv("text", sv(&text))])
}

/// Parses HTML into a `#document` node (a plain dic).
pub fn parse_document(html: &str) -> Value { elem_to_value(&parse_html(html)) }

/// Parses an HTML fragment into a list of text nodes (str) and element nodes (dic).
pub fn parse_fragment(html: &str) -> Vec<Value> { parse_html(html).kids.iter().map(kid_to_value).collect() }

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
struct AttrSel { name: String, op: AttrOp, val: String, ci: bool }
#[derive(Debug, Clone, Copy, PartialEq)]
enum Comb { Descendant, Child, Adjacent, Sibling }
type Complex = Vec<(Comb, Simple)>;
#[derive(Debug, Clone)]
enum Pseudo {
    Nth { a: i64, b: i64, last: bool, typed: bool },
    Only { typed: bool },
    Empty, Root, Checked, Disabled, Enabled, Required, Link,
    Not(Vec<Simple>),
    Any(Vec<Simple>),
    Has(Vec<Complex>),
}
#[derive(Debug, Clone, Default)]
struct Simple { tag: Option<String>, id: Option<String>, classes: Vec<String>, attrs: Vec<AttrSel>, pseudos: Vec<Pseudo> }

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
                Some(',') | Some(')') | None => break,
                Some(_) if had_ws => comb = Comb::Descendant,
                Some(c) => return self.err(&format!("unexpected '{c}'")),
            }
        }
        Ok(parts)
    }
    /// A relative selector for :has(), e.g. `> img`, `+ p`, `a.btn`.
    fn relative(&mut self) -> Result<Complex, SpadeError> {
        self.ws();
        let lead = match self.peek() {
            Some('>') => { self.i += 1; Comb::Child }
            Some('+') => { self.i += 1; Comb::Adjacent }
            Some('~') => { self.i += 1; Comb::Sibling }
            _ => Comb::Descendant,
        };
        let mut parts = self.complex()?;
        parts[0].0 = lead;
        Ok(parts)
    }
    fn simple_list(&mut self) -> Result<Vec<Simple>, SpadeError> {
        let mut out = Vec::new();
        loop {
            self.ws();
            out.push(self.simple()?);
            self.ws();
            if self.peek() == Some(',') { self.i += 1; } else { break; }
        }
        Ok(out)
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
            Some(']') => { self.i += 1; return Ok(AttrSel { name, op: AttrOp::Exists, val: String::new(), ci: false }); }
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
        let mut ci = false;
        if matches!(self.peek(), Some('i' | 'I' | 's' | 'S')) {
            ci = matches!(self.peek(), Some('i' | 'I'));
            self.i += 1;
            self.ws();
        }
        self.expect(']')?;
        Ok(AttrSel { name, op, val, ci })
    }
    fn nth_arg(&mut self, last: bool, typed: bool) -> Result<Pseudo, SpadeError> {
        self.expect('(')?;
        let s = self.i;
        while self.peek().is_some_and(|c| c != ')') { self.i += 1; }
        let arg: String = self.c[s..self.i].iter().collect();
        self.expect(')')?;
        match parse_nth(&arg) {
            Some((a, b)) => Ok(Pseudo::Nth { a, b, last, typed }),
            None => self.err(&format!("bad nth argument '{arg}'")),
        }
    }
    fn pseudo(&mut self) -> Result<Pseudo, SpadeError> {
        let name = self.ident().to_ascii_lowercase();
        match name.as_str() {
            "first-child" => Ok(Pseudo::Nth { a: 0, b: 1, last: false, typed: false }),
            "last-child" => Ok(Pseudo::Nth { a: 0, b: 1, last: true, typed: false }),
            "first-of-type" => Ok(Pseudo::Nth { a: 0, b: 1, last: false, typed: true }),
            "last-of-type" => Ok(Pseudo::Nth { a: 0, b: 1, last: true, typed: true }),
            "only-child" => Ok(Pseudo::Only { typed: false }),
            "only-of-type" => Ok(Pseudo::Only { typed: true }),
            "nth-child" => self.nth_arg(false, false),
            "nth-last-child" => self.nth_arg(true, false),
            "nth-of-type" => self.nth_arg(false, true),
            "nth-last-of-type" => self.nth_arg(true, true),
            "empty" => Ok(Pseudo::Empty),
            "root" => Ok(Pseudo::Root),
            "checked" => Ok(Pseudo::Checked),
            "disabled" => Ok(Pseudo::Disabled),
            "enabled" => Ok(Pseudo::Enabled),
            "required" => Ok(Pseudo::Required),
            "link" | "any-link" => Ok(Pseudo::Link),
            "not" | "is" | "where" | "matches" => {
                self.expect('(')?;
                let list = self.simple_list()?;
                self.expect(')')?;
                if name == "not" { Ok(Pseudo::Not(list)) } else { Ok(Pseudo::Any(list)) }
            }
            "has" => {
                self.expect('(')?;
                let mut rels = Vec::new();
                loop {
                    rels.push(self.relative()?);
                    self.ws();
                    if self.peek() == Some(',') { self.i += 1; } else { break; }
                }
                self.expect(')')?;
                Ok(Pseudo::Has(rels))
            }
            other => self.err(&format!("unsupported pseudo-class ':{other}'")),
        }
    }
}

fn parse_selector(sel: &str) -> Result<Vec<Complex>, SpadeError> {
    SelParser { c: sel.chars().collect(), i: 0, src: sel.to_string() }.list()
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

// ----- the flattened tree selectors run on -----

struct Flat {
    node: Value,
    tag: String,
    attrs: Vec<(String, String)>,
    parent: Option<usize>,
    empty: bool,
    end: usize,
}

struct Tree { f: Vec<Flat>, kids: Vec<Vec<usize>>, pos: Vec<usize> }

static ZERO: [usize; 1] = [0];

fn make_flat(node: &Value, parent: Option<usize>) -> Flat {
    let empty = children_of(node).iter().all(|c| matches!(c, Value::Str(t) if t.trim().is_empty()));
    Flat { node: node.clone(), tag: tag_of(node), attrs: attrs_of(node), parent, empty, end: 0 }
}

fn flatten(node: &Value, parent: usize, out: &mut Vec<Flat>, depth: usize) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    for c in children_of(node).into_iter().filter(is_elem) {
        let idx = out.len();
        out.push(make_flat(&c, Some(parent)));
        flatten(&c, idx, out, depth + 1)?;
        out[idx].end = out.len();
    }
    Ok(())
}

fn build_tree(root: &Value) -> Result<Tree, SpadeError> {
    let mut f = vec![make_flat(root, None)];
    flatten(root, 0, &mut f, 0)?;
    f[0].end = f.len();
    let mut kids: Vec<Vec<usize>> = vec![Vec::new(); f.len()];
    let mut pos = vec![0usize; f.len()];
    for j in 1..f.len() {
        let p = f[j].parent.unwrap();
        pos[j] = kids[p].len();
        kids[p].push(j);
    }
    Ok(Tree { f, kids, pos })
}

impl Tree {
    fn siblings(&self, i: usize) -> &[usize] {
        match self.f[i].parent { Some(p) => &self.kids[p], None => &ZERO }
    }
    /// (same-kind siblings before, same-kind siblings after)
    fn counts(&self, i: usize, typed: bool) -> (i64, i64) {
        let (mut before, mut after, mut seen) = (0i64, 0i64, false);
        for &s in self.siblings(i) {
            if s == i { seen = true; continue; }
            if typed && !self.f[s].tag.eq_ignore_ascii_case(&self.f[i].tag) { continue; }
            if seen { after += 1 } else { before += 1 }
        }
        (before, after)
    }
    fn prev_sibling(&self, i: usize) -> Option<usize> {
        let p = self.f[i].parent?;
        let n = self.pos[i];
        if n > 0 { Some(self.kids[p][n - 1]) } else { None }
    }
}

fn has_attr(f: &Flat, name: &str) -> bool { f.attrs.iter().any(|(k, _)| k.eq_ignore_ascii_case(name)) }

fn attr_ok(v: Option<&str>, a: &AttrSel) -> bool {
    let Some(x) = v else { return false };
    let (x, val) = if a.ci { (x.to_ascii_lowercase(), a.val.to_ascii_lowercase()) } else { (x.to_string(), a.val.clone()) };
    match a.op {
        AttrOp::Exists => true,
        AttrOp::Eq => x == val,
        AttrOp::Word => x.split_whitespace().any(|w| w == val),
        AttrOp::Dash => x == val || x.starts_with(&format!("{val}-")),
        AttrOp::Prefix => !val.is_empty() && x.starts_with(&val),
        AttrOp::Suffix => !val.is_empty() && x.ends_with(&val),
        AttrOp::Sub => !val.is_empty() && x.contains(&val),
    }
}

const CONTROLS: &[&str] = &["input", "button", "select", "textarea", "option", "optgroup", "fieldset"];

fn match_simple(t: &Tree, i: usize, s: &Simple) -> bool {
    let f = &t.f[i];
    if let Some(tag) = &s.tag { if !f.tag.eq_ignore_ascii_case(tag) { return false; } }
    let find = |name: &str| f.attrs.iter().find(|(k, _)| k.eq_ignore_ascii_case(name)).map(|(_, v)| v.as_str());
    if let Some(id) = &s.id { if find("id") != Some(id.as_str()) { return false; } }
    if !s.classes.is_empty() {
        let cls = find("class").unwrap_or("");
        if !s.classes.iter().all(|c| cls.split_whitespace().any(|w| w == c)) { return false; }
    }
    for a in &s.attrs { if !attr_ok(find(&a.name), a) { return false; } }
    for p in &s.pseudos {
        let ok = match p {
            Pseudo::Nth { a, b, last, typed } => {
                let (before, after) = t.counts(i, *typed);
                nth_matches(*a, *b, if *last { after + 1 } else { before + 1 })
            }
            Pseudo::Only { typed } => { let (b, a) = t.counts(i, *typed); b == 0 && a == 0 }
            Pseudo::Empty => f.empty,
            Pseudo::Root => f.parent == Some(0),
            Pseudo::Checked => has_attr(f, "checked") || (f.tag == "option" && has_attr(f, "selected")),
            Pseudo::Disabled => has_attr(f, "disabled"),
            Pseudo::Enabled => CONTROLS.contains(&f.tag.as_str()) && !has_attr(f, "disabled"),
            Pseudo::Required => has_attr(f, "required"),
            Pseudo::Link => (f.tag == "a" || f.tag == "area") && has_attr(f, "href"),
            Pseudo::Not(list) => !list.iter().any(|x| match_simple(t, i, x)),
            Pseudo::Any(list) => list.iter().any(|x| match_simple(t, i, x)),
            Pseudo::Has(rels) => rels.iter().any(|r| has_rel(t, i, r, 0)),
        };
        if !ok { return false; }
    }
    true
}

fn rel_candidates(t: &Tree, i: usize, comb: Comb) -> Vec<usize> {
    match comb {
        Comb::Child => t.kids[i].clone(),
        Comb::Descendant => (i + 1..t.f[i].end).collect(),
        Comb::Adjacent => match t.f[i].parent {
            Some(p) => t.kids[p].get(t.pos[i] + 1).copied().into_iter().collect(),
            None => Vec::new(),
        },
        Comb::Sibling => match t.f[i].parent {
            Some(p) => t.kids[p][t.pos[i] + 1..].to_vec(),
            None => Vec::new(),
        },
    }
}

fn has_rel(t: &Tree, i: usize, parts: &[(Comb, Simple)], k: usize) -> bool {
    rel_candidates(t, i, parts[k].0).into_iter()
        .any(|j| match_simple(t, j, &parts[k].1) && (k + 1 == parts.len() || has_rel(t, j, parts, k + 1)))
}

fn match_at(t: &Tree, parts: &[(Comb, Simple)], pi: usize, i: usize) -> bool {
    if !match_simple(t, i, &parts[pi].1) { return false; }
    if pi == 0 { return true; }
    match parts[pi].0 {
        Comb::Child => t.f[i].parent.is_some_and(|p| match_at(t, parts, pi - 1, p)),
        Comb::Descendant => {
            let mut cur = t.f[i].parent;
            while let Some(p) = cur {
                if match_at(t, parts, pi - 1, p) { return true; }
                cur = t.f[p].parent;
            }
            false
        }
        Comb::Adjacent => t.prev_sibling(i).is_some_and(|p| match_at(t, parts, pi - 1, p)),
        Comb::Sibling => {
            let Some(p) = t.f[i].parent else { return false };
            t.kids[p][..t.pos[i]].iter().any(|&s| match_at(t, parts, pi - 1, s))
        }
    }
}

/// Runs a CSS selector list against the subtree below `root` (root itself is never returned).
pub fn query_nodes(root: &Value, selector: &str, first_only: bool) -> Result<Vec<Value>, SpadeError> {
    if !is_elem(root) { return rt("query: expected a DOM node (a dic with \"tag\")"); }
    let groups = parse_selector(selector)?;
    let t = build_tree(root)?;
    let mut out = Vec::new();
    for i in 1..t.f.len() {
        if groups.iter().any(|g| match_at(&t, g, g.len() - 1, i)) {
            out.push(t.f[i].node.clone());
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

fn open_tag(v: &Value, tag: &str) -> String {
    let mut s = format!("<{tag}");
    for (k, x) in attrs_of(v) { s.push_str(&format!(" {k}=\"{}\"", esc_attr(&x))); }
    s.push('>');
    s
}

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
            out.push_str(&open_tag(v, &tag));
            if !VOID.contains(&tag.as_str()) {
                write_children(v, out, depth, matches!(tag.as_str(), "script" | "style"))?;
                out.push_str(&format!("</{tag}>"));
            }
        }
        other => out.push_str(&esc_text(&other.to_spade_string())),
    }
    Ok(())
}

fn is_raw_tag(t: &str) -> bool { matches!(t, "script" | "style" | "pre" | "textarea") }

fn pretty(v: &Value, out: &mut String, level: usize, ind: usize, depth: usize) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    let pad = " ".repeat(level * ind);
    match v {
        Value::Str(t) => {
            let tt = t.trim();
            if !tt.is_empty() { out.push_str(&pad); out.push_str(&esc_text(tt)); out.push('\n'); }
        }
        Value::Dic(_) if is_elem(v) => {
            let tag = tag_of(v);
            let kids = children_of(v);
            if tag == "#document" {
                for c in kids { pretty(&c, out, level, ind, depth + 1)?; }
                return Ok(());
            }
            let has_elem = kids.iter().any(is_elem);
            let has_text = kids.iter().any(|c| matches!(c, Value::Str(t) if !t.trim().is_empty()));
            if VOID.contains(&tag.as_str()) || is_raw_tag(&tag) || !has_elem || has_text {
                out.push_str(&pad);
                write_node(v, out, depth, false)?;
                out.push('\n');
            } else {
                out.push_str(&pad);
                out.push_str(&open_tag(v, &tag));
                out.push('\n');
                for c in kids { pretty(&c, out, level + 1, ind, depth + 1)?; }
                out.push_str(&pad);
                out.push_str(&format!("</{tag}>\n"));
            }
        }
        other => { out.push_str(&pad); out.push_str(&esc_text(&other.to_spade_string())); out.push('\n'); }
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

fn text_of(v: &Value) -> String {
    let mut s = String::new();
    let _ = text_content(v, &mut s, 0);
    s
}

// ---------------------------------------------------------------------------
// Editing: nodes are shared references, edits change the tree in place
// ---------------------------------------------------------------------------

fn set_children(node: &Value, kids: Vec<Value>) {
    match get(node, "children") {
        Some(Value::List(l)) => { *l.borrow_mut() = ListData::from_values(kids); }
        _ => { if let Value::Dic(d) = node { set_key(d, "children", lv(kids)); } }
    }
}

fn refresh_node_text(node: &Value) {
    if let Value::Dic(d) = node { set_key(d, "text", sv(&text_of(node))); }
}

fn refresh_tree(node: &Value, depth: usize) -> Result<(), SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    for c in children_of(node) { if is_elem(&c) { refresh_tree(&c, depth + 1)?; } }
    refresh_node_text(node);
    Ok(())
}

fn subtree_contains(root: &Value, target: &Value, depth: usize) -> bool {
    if depth > MAX_DEPTH { return true; }
    children_of(root).iter().any(|c| is_elem(c) && (same(c, target) || subtree_contains(c, target, depth + 1)))
}

fn valid_tag(t: &str) -> bool {
    t.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
        && t.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | ':'))
}

fn make_node(tag: &str, attrs: Vec<(String, String)>, kids: Vec<Value>) -> Value {
    let attr_vals: Vec<(String, Value)> = attrs.iter().map(|(k, v)| (k.clone(), sv(v))).collect();
    let n = dv(vec![kv("tag", sv(tag)), kv("attrs", dv(attr_vals)), kv("children", lv(kids)), kv("text", sv(""))]);
    refresh_node_text(&n);
    n
}

fn val_str(v: &Value) -> String { match v { Value::Str(s) => s.to_string(), o => o.to_spade_string() } }

/// Turns str / node / list / null arguments into child nodes.
fn to_nodes(v: &Value, out: &mut Vec<Value>, who: &str) -> Result<(), SpadeError> {
    match v {
        Value::Null => {}
        Value::Str(_) => out.push(v.clone()),
        Value::Dic(_) if is_elem(v) => out.push(v.clone()),
        Value::List(l) => { for x in l.borrow().to_vec_cloned() { to_nodes(&x, out, who)?; } }
        Value::Int(_) | Value::Float(_) | Value::Bool(_) => out.push(sv(&v.to_spade_string())),
        o => return rt(format!("{who}: cannot use a {} as a DOM child (use a str, a node or a list of them)", o.type_name())),
    }
    Ok(())
}

fn deep_clone(v: &Value, depth: usize) -> Result<Value, SpadeError> {
    if depth > MAX_DEPTH { return rt("DOM tree is too deep (or contains a cycle)"); }
    Ok(match v {
        Value::Dic(d) => {
            let items = d.borrow().clone();
            let mut out = Vec::with_capacity(items.len());
            for (k, x) in items { out.push((k, deep_clone(&x, depth + 1)?)); }
            dv(out)
        }
        Value::List(l) => {
            let items = l.borrow().to_vec_cloned();
            let mut out = Vec::with_capacity(items.len());
            for x in items.iter() { out.push(deep_clone(x, depth + 1)?); }
            lv(out)
        }
        o => o.clone(),
    })
}

fn class_list(node: &Value) -> Vec<String> {
    attr_of(node, "class").unwrap_or_default().split_whitespace().map(|s| s.to_string()).collect()
}

fn store_attr(node: &Value, name: &str, val: Option<String>) -> bool {
    let attrs = match get(node, "attrs") {
        Some(Value::Dic(d)) => d,
        _ => {
            let d = Rc::new(RefCell::new(Vec::new()));
            if let Value::Dic(n) = node { set_key(n, "attrs", Value::Dic(d.clone())); }
            d
        }
    };
    let name = name.to_ascii_lowercase();
    match val {
        Some(v) => { set_key(&attrs, &name, sv(&v)); true }
        None => {
            let mut b = attrs.borrow_mut();
            let before = b.len();
            b.retain(|(k, _)| *k != name);
            b.len() != before
        }
    }
}

fn store_classes(node: &Value, classes: &[String]) {
    if classes.is_empty() { store_attr(node, "class", None); } else { store_attr(node, "class", Some(classes.join(" "))); }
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

fn indent_arg(named: &Named) -> Option<usize> {
    match named.iter().find(|(k, _)| k == "indent").map(|(_, v)| v) {
        Some(Value::Int(n)) if *n > 0 => Some((*n).min(16) as usize),
        _ => None,
    }
}

// ----- parsing / loading -----

pub fn cmd_dom_parse(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let html = match rec { Some(Value::Str(s)) => s.to_string(), _ => str_arg(&args, 0, "dom.parse", "html")? };
    Ok(parse_document(&html))
}

pub fn cmd_dom_fragment(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let html = match rec { Some(Value::Str(s)) => s.to_string(), _ => str_arg(&args, 0, "dom.fragment", "html")? };
    Ok(lv(parse_fragment(&html)))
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

// ----- reading -----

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

pub fn cmd_dom_matches(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "matches")?;
    let sel = str_arg(&rest, 0, "matches", "selector")?;
    let groups = parse_selector(&sel)?;
    let t = build_tree(&node)?;
    Ok(Value::Bool(groups.iter().any(|g| match_at(&t, g, g.len() - 1, 0))))
}

pub fn cmd_dom_by_id(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "by_id")?;
    let id = str_arg(&rest, 0, "by_id", "id")?;
    let t = build_tree(&node)?;
    Ok((1..t.f.len()).find(|&j| t.f[j].attrs.iter().any(|(k, v)| k == "id" && *v == id)).map_or(Value::Null, |j| t.f[j].node.clone()))
}

pub fn cmd_dom_by_tag(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "by_tag")?;
    let tag = str_arg(&rest, 0, "by_tag", "tag")?;
    let t = build_tree(&node)?;
    Ok(lv((1..t.f.len()).filter(|&j| tag == "*" || t.f[j].tag.eq_ignore_ascii_case(&tag)).map(|j| t.f[j].node.clone()).collect()))
}

pub fn cmd_dom_by_class(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "by_class")?;
    let cls = str_arg(&rest, 0, "by_class", "class name")?;
    let t = build_tree(&node)?;
    let has = |j: usize| t.f[j].attrs.iter().any(|(k, v)| k == "class" && v.split_whitespace().any(|w| w == cls));
    Ok(lv((1..t.f.len()).filter(|&j| has(j)).map(|j| t.f[j].node.clone()).collect()))
}

pub fn cmd_dom_attr(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "attr")?;
    let name = str_arg(&rest, 0, "attr", "attribute name")?;
    Ok(attr_of(&node, &name).map_or(Value::Null, |v| sv(&v)))
}

pub fn cmd_dom_text(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "text")?;
    let mut out = String::new();
    text_content(&node, &mut out, 0)?;
    Ok(sv(&out))
}

pub fn cmd_dom_html(rec: Option<Value>, args: Vec<Value>, named: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "html")?;
    let mut out = String::new();
    match indent_arg(&named) {
        Some(n) => { pretty(&node, &mut out, 0, n, 0)?; out = out.trim_end().to_string(); }
        None => write_node(&node, &mut out, 0, false)?,
    }
    Ok(sv(&out))
}

pub fn cmd_dom_inner_html(rec: Option<Value>, args: Vec<Value>, named: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "inner_html")?;
    let mut out = String::new();
    match indent_arg(&named) {
        Some(n) => { for c in children_of(&node) { pretty(&c, &mut out, 0, n, 1)?; } out = out.trim_end().to_string(); }
        None => write_children(&node, &mut out, 0, matches!(tag_of(&node).as_str(), "script" | "style"))?,
    }
    Ok(sv(&out))
}

pub fn cmd_dom_elements(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "elements")?;
    Ok(lv(children_of(&node).into_iter().filter(is_elem).collect()))
}

pub fn cmd_dom_classes(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "classes")?;
    Ok(lv(class_list(&node).iter().map(|c| sv(c)).collect()))
}

pub fn cmd_dom_has_class(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "has_class")?;
    let name = str_arg(&rest, 0, "has_class", "class name")?;
    Ok(Value::Bool(class_list(&node).contains(&name)))
}

// ----- extraction helpers -----

pub fn cmd_dom_title(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "title")?;
    Ok(query_nodes(&node, "title", true)?.first().map_or(Value::Null, |t| sv(collapse_ws(&text_of(t)).as_str())))
}

pub fn cmd_dom_links(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "links")?;
    let out = query_nodes(&node, "a[href]", false)?.iter().map(|a| {
        dv(vec![kv("text", sv(&collapse_ws(&text_of(a)))), kv("href", sv(&attr_of(a, "href").unwrap_or_default()))])
    }).collect();
    Ok(lv(out))
}

pub fn cmd_dom_images(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "images")?;
    let out = query_nodes(&node, "img", false)?.iter().map(|a| {
        dv(vec![kv("src", sv(&attr_of(a, "src").unwrap_or_default())), kv("alt", sv(&attr_of(a, "alt").unwrap_or_default()))])
    }).collect();
    Ok(lv(out))
}

pub fn cmd_dom_meta(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "meta")?;
    let mut items: Vec<(String, Value)> = Vec::new();
    for m in query_nodes(&node, "meta", false)? {
        let key = attr_of(&m, "name").or_else(|| attr_of(&m, "property")).unwrap_or_default();
        if key.is_empty() { continue; }
        let val = sv(&attr_of(&m, "content").unwrap_or_default());
        if let Some(slot) = items.iter_mut().find(|(k, _)| *k == key) { slot.1 = val; } else { items.push((key, val)); }
    }
    Ok(dv(items))
}

pub fn cmd_dom_forms(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "forms")?;
    let mut forms = Vec::new();
    for form in query_nodes(&node, "form", false)? {
        let mut fields = Vec::new();
        for f in query_nodes(&form, "input, select, textarea, button", false)? {
            let name = attr_of(&f, "name").unwrap_or_default();
            if name.is_empty() { continue; }
            let tag = tag_of(&f);
            let (ty, value) = match tag.as_str() {
                "select" => {
                    let opts = query_nodes(&f, "option", false)?;
                    let chosen = opts.iter().find(|o| attr_of(o, "selected").is_some()).or(opts.first());
                    ("select".to_string(), chosen.map(|o| attr_of(o, "value").unwrap_or_else(|| collapse_ws(&text_of(o)))).unwrap_or_default())
                }
                "textarea" => ("textarea".to_string(), text_of(&f)),
                "button" => (attr_of(&f, "type").unwrap_or_else(|| "submit".into()).to_ascii_lowercase(), attr_of(&f, "value").unwrap_or_default()),
                _ => (attr_of(&f, "type").unwrap_or_else(|| "text".into()).to_ascii_lowercase(), attr_of(&f, "value").unwrap_or_default()),
            };
            let mut item = vec![kv("tag", sv(&tag)), kv("name", sv(&name)), kv("type", sv(&ty)), kv("value", sv(&value))];
            if ty == "checkbox" || ty == "radio" { item.push(kv("checked", Value::Bool(attr_of(&f, "checked").is_some()))); }
            fields.push(dv(item));
        }
        forms.push(dv(vec![
            kv("action", sv(&attr_of(&form, "action").unwrap_or_default())),
            kv("method", sv(&attr_of(&form, "method").unwrap_or_else(|| "get".into()).to_ascii_lowercase())),
            kv("fields", lv(fields)),
        ]));
    }
    Ok(lv(forms))
}

fn table_rows(node: &Value) -> Result<Vec<Vec<String>>, SpadeError> {
    let table = if tag_of(node) == "table" { Some(node.clone()) } else { query_nodes(node, "table", true)?.into_iter().next() };
    let Some(table) = table else { return Ok(Vec::new()) };
    let mut rows = Vec::new();
    for tr in query_nodes(&table, "tr", false)? {
        let cells: Vec<String> = children_of(&tr).iter()
            .filter(|c| is_elem(c) && matches!(tag_of(c).as_str(), "td" | "th"))
            .map(|c| collapse_ws(&text_of(c))).collect();
        rows.push(cells);
    }
    Ok(rows)
}

pub fn cmd_dom_table(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "table")?;
    Ok(lv(table_rows(&node)?.into_iter().map(|r| lv(r.iter().map(|c| sv(c)).collect())).collect()))
}

pub fn cmd_dom_records(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "records")?;
    let rows = table_rows(&node)?;
    let Some(head) = rows.first() else { return Ok(lv(Vec::new())) };
    let out = rows.iter().skip(1).map(|r| {
        let mut items: Vec<(String, Value)> = Vec::new();
        for (n, h) in head.iter().enumerate() {
            let val = sv(r.get(n).map_or("", |s| s.as_str()));
            if let Some(slot) = items.iter_mut().find(|(k, _)| k == h) { slot.1 = val; } else { items.push((h.clone(), val)); }
        }
        dv(items)
    }).collect();
    Ok(lv(out))
}

// ----- building / editing -----

pub fn cmd_dom_create(_r: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let tag = str_arg(&args, 0, "dom.create", "tag name")?.to_ascii_lowercase();
    if !valid_tag(&tag) { return rt(format!("dom.create: '{tag}' is not a valid tag name")); }
    let mut attrs: Vec<(String, String)> = Vec::new();
    let mut idx = 1;
    if let Some(d @ Value::Dic(_)) = args.get(1) {
        if !is_elem(d) {
            if let Value::Dic(x) = d { for (k, v) in x.borrow().iter() { attrs.push((k.to_ascii_lowercase(), val_str(v))); } }
            idx = 2;
        }
    }
    let mut kids = Vec::new();
    for a in args.iter().skip(idx) { to_nodes(a, &mut kids, "dom.create")?; }
    Ok(make_node(&tag, attrs, kids))
}

fn add_children(rec: Option<Value>, args: Vec<Value>, who: &str, front: bool) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, who)?;
    let mut new_kids = Vec::new();
    for a in &rest { to_nodes(a, &mut new_kids, who)?; }
    for k in &new_kids {
        if is_elem(k) && (same(k, &node) || subtree_contains(k, &node, 0)) {
            return rt(format!("{who}: cannot put a node inside itself or its own descendant"));
        }
    }
    let mut kids = children_of(&node);
    if front { new_kids.extend(kids); kids = new_kids; } else { kids.extend(new_kids); }
    set_children(&node, kids);
    refresh_node_text(&node);
    Ok(node)
}

pub fn cmd_dom_append(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> { add_children(rec, args, "append", false) }
pub fn cmd_dom_prepend(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> { add_children(rec, args, "prepend", true) }

pub fn cmd_dom_remove(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "remove")?;
    let Some(target) = rest.first() else { return rt("remove: missing the child node to remove") };
    let kids = children_of(&node);
    let kept: Vec<Value> = kids.iter().filter(|k| !same(k, target)).cloned().collect();
    let removed = kept.len() != kids.len();
    if removed { set_children(&node, kept); refresh_node_text(&node); }
    Ok(Value::Bool(removed))
}

pub fn cmd_dom_remove_all(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "remove_all")?;
    let sel = str_arg(&rest, 0, "remove_all", "selector")?;
    let groups = parse_selector(&sel)?;
    let t = build_tree(&node)?;
    let hits: Vec<usize> = (1..t.f.len()).filter(|&i| groups.iter().any(|g| match_at(&t, g, g.len() - 1, i))).collect();
    let mut parents: Vec<usize> = Vec::new();
    for &h in &hits {
        let p = t.f[h].parent.unwrap();
        let kids = children_of(&t.f[p].node);
        let kept: Vec<Value> = kids.iter().filter(|k| !same(k, &t.f[h].node)).cloned().collect();
        set_children(&t.f[p].node, kept);
        if !parents.contains(&p) { parents.push(p); }
    }
    for p in parents { refresh_node_text(&t.f[p].node); }
    refresh_tree(&node, 0)?;
    Ok(Value::Int(hits.len() as i64))
}

pub fn cmd_dom_set_attr(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "set_attr")?;
    let name = str_arg(&rest, 0, "set_attr", "attribute name")?;
    let Some(v) = rest.get(1) else { return rt("set_attr: missing the value") };
    match v {
        Value::Bool(true) => { store_attr(&node, &name, Some(String::new())); }
        Value::Bool(false) | Value::Null => { store_attr(&node, &name, None); }
        o => { store_attr(&node, &name, Some(val_str(o))); }
    }
    Ok(node)
}

pub fn cmd_dom_remove_attr(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "remove_attr")?;
    let name = str_arg(&rest, 0, "remove_attr", "attribute name")?;
    Ok(Value::Bool(store_attr(&node, &name, None)))
}

pub fn cmd_dom_set_text(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "set_text")?;
    let text = match rest.first() { Some(v) => val_str(v), None => return rt("set_text: missing the text") };
    set_children(&node, if text.is_empty() { Vec::new() } else { vec![sv(&text)] });
    refresh_node_text(&node);
    Ok(node)
}

pub fn cmd_dom_set_html(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "set_html")?;
    let html = str_arg(&rest, 0, "set_html", "html")?;
    set_children(&node, parse_fragment(&html));
    refresh_node_text(&node);
    Ok(node)
}

pub fn cmd_dom_add_class(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "add_class")?;
    let name = str_arg(&rest, 0, "add_class", "class name")?;
    let mut cl = class_list(&node);
    for c in name.split_whitespace() { if !cl.iter().any(|x| x == c) { cl.push(c.to_string()); } }
    store_classes(&node, &cl);
    Ok(node)
}

pub fn cmd_dom_remove_class(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "remove_class")?;
    let name = str_arg(&rest, 0, "remove_class", "class name")?;
    let drop: Vec<&str> = name.split_whitespace().collect();
    let cl: Vec<String> = class_list(&node).into_iter().filter(|c| !drop.contains(&c.as_str())).collect();
    store_classes(&node, &cl);
    Ok(node)
}

pub fn cmd_dom_toggle_class(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, rest) = node_and_args(rec, args, "toggle_class")?;
    let name = str_arg(&rest, 0, "toggle_class", "class name")?;
    let mut cl = class_list(&node);
    let now_on = if let Some(p) = cl.iter().position(|x| *x == name) { cl.remove(p); false } else { cl.push(name); true };
    store_classes(&node, &cl);
    Ok(Value::Bool(now_on))
}

pub fn cmd_dom_clone(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "clone")?;
    deep_clone(&node, 0)
}

pub fn cmd_dom_refresh(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let (node, _) = node_and_args(rec, args, "refresh")?;
    refresh_tree(&node, 0)?;
    Ok(node)
}

// ----- JSON commands -----

pub fn cmd_json_parse(rec: Option<Value>, args: Vec<Value>, _n: Named) -> Result<Value, SpadeError> {
    let text = match rec { Some(Value::Str(s)) => s.to_string(), _ => str_arg(&args, 0, "json.parse", "text")? };
    from_json(&text)
}

pub fn cmd_json_stringify(rec: Option<Value>, mut args: Vec<Value>, named: Named) -> Result<Value, SpadeError> {
    let v = match rec {
        Some(v @ (Value::Dic(_) | Value::List(_))) => v,
        _ => { if args.is_empty() { return rt("json.stringify expects a value"); } args.remove(0) }
    };
    Ok(sv(&to_json(&v, indent_arg(&named))?))
}

// ---------------------------------------------------------------------------
// Unit tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const PAGE: &str = r#"<!DOCTYPE html>
<html lang="en"><head><title>Demo &amp; Co</title><meta name="description" content="A demo"><meta property="og:title" content="OG">
<style>p > a { color: red }</style></head>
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
    fn texts(v: Vec<Value>) -> Vec<String> { v.iter().map(text_of).collect() }
    fn q(sel: &str) -> Vec<String> { texts(query_nodes(&doc(), sel, false).unwrap()) }
    fn run(f: fn(Option<Value>, Vec<Value>, Named) -> Result<Value, SpadeError>, args: Vec<Value>) -> Value {
        f(None, args, vec![]).unwrap()
    }

    #[test]
    fn parses_structure_and_entities() {
        assert_eq!(q("title"), vec!["Demo & Co"]);
        assert_eq!(q("h1"), vec!["Hello World"]);
        assert_eq!(tag_of(&doc()), "#document");
    }

    #[test]
    fn full_html4_entity_table() {
        assert_eq!(ENTITIES.len(), 252);
        let d = parse_document("<p>&euro;&Omega;&hearts;&nbsp;&copy;&eacute;&rarr;&#x1F600;&#169;&amp;&notanentity;&apos;</p>");
        assert_eq!(text_of(&d), "\u{20ac}\u{3a9}\u{2665}\u{a0}\u{a9}\u{e9}\u{2192}\u{1f600}\u{a9}&&notanentity;'");
    }

    #[test]
    fn cdata_and_fragments() {
        let d = parse_document("<p><![CDATA[a < b & c]]></p>");
        assert_eq!(text_of(&d), "a < b & c");
        let frag = parse_fragment("hi <b>you</b> and <i>me</i>");
        assert_eq!(frag.len(), 4);
        assert!(matches!(&frag[0], Value::Str(_)));
        assert!(is_elem(&frag[1]));
    }

    #[test]
    fn selectors_basic_and_combinators() {
        assert_eq!(q("#main").len(), 1);
        assert_eq!(q("div.card.big#main").len(), 1);
        assert_eq!(q("a.btn.primary"), vec!["link A"]);
        assert_eq!(q("div a"), vec!["link A"]);
        assert_eq!(q("p > a"), vec!["link A"]);
        assert_eq!(q("div > a").len(), 0);
        assert_eq!(q("h1 + p"), vec!["First link A"]);
        assert_eq!(q("h1 ~ ul li").len(), 3);
        assert_eq!(q("h1, p.intro").len(), 2);
    }

    #[test]
    fn selectors_attributes() {
        assert_eq!(q("a[href^='/a']").len(), 1);
        assert_eq!(q("a[href$='y=2']").len(), 1);
        assert_eq!(q("a[href*='x=1']").len(), 1);
        assert_eq!(q("[class~=intro]").len(), 1);
        assert_eq!(q("img[alt=pic]").len(), 1);
        assert_eq!(q("img[alt=PIC i]").len(), 1);
        assert_eq!(q("img[alt=PIC]").len(), 0);
        assert_eq!(q("input[disabled]").len(), 1);
    }

    #[test]
    fn selectors_structural_pseudos() {
        assert_eq!(q("li:first-child"), vec!["one"]);
        assert_eq!(q("li:last-child"), vec!["three"]);
        assert_eq!(q("li:nth-child(2)"), vec!["two"]);
        assert_eq!(q("li:nth-child(odd)"), vec!["one", "three"]);
        assert_eq!(q("li:nth-last-child(1)"), vec!["three"]);
        assert_eq!(q("li:nth-last-child(-n+2)"), vec!["two", "three"]);
        assert_eq!(q("div > h1:first-of-type"), vec!["Hello World"]);
        assert_eq!(q("div > :first-of-type").len(), 6);
        assert_eq!(q("li:last-of-type"), vec!["three"]);
        assert_eq!(q("li:nth-of-type(2n)"), vec!["two"]);
        assert_eq!(q("p:only-of-type").len(), 1);
        assert_eq!(q("li:only-of-type").len(), 0);
        assert_eq!(q("br:empty").len(), 1);
        assert_eq!(q(":root").len(), 1);
        assert_eq!(q(":root")[0].contains("Demo"), true);
    }

    #[test]
    fn selectors_functional_pseudos() {
        assert_eq!(q("li:not(.last)"), vec!["one", "two"]);
        assert_eq!(q("li:not(.last, :first-child)"), vec!["two"]);
        assert_eq!(q(":is(h1, p.intro)").len(), 2);
        assert_eq!(q("div :where(b, a)").len(), 2);
        assert_eq!(q("div:has(> ul)").len(), 1);
        assert_eq!(q("div:has(a.btn)").len(), 1);
        assert_eq!(q("div:has(table)").len(), 0);
        assert_eq!(q("h1:has(+ p)").len(), 1);
        assert_eq!(q("li:has(+ li.last)"), vec!["two"]);
        assert_eq!(q("input:disabled").len(), 1);
        assert_eq!(q("input:enabled").len(), 0);
        assert_eq!(q("a:link").len(), 1);
    }

    #[test]
    fn unclosed_void_and_raw_text() {
        assert_eq!(q("ul > li").len(), 3);
        assert_eq!(q("script"), vec!["if (a < b && c > d) { go(); }"]);
        assert_eq!(q("style"), vec!["p > a { color: red }"]);
    }

    #[test]
    fn bad_selector_is_an_error() {
        for bad in ["div >", "a[href", "a:hover", "li:nth-child(x)", ":not(", "div:has()", ")"] {
            assert!(query_nodes(&doc(), bad, false).is_err(), "{bad} should fail");
        }
    }

    #[test]
    fn first_match_attr_and_html_round_trip() {
        let a = query_nodes(&doc(), "a", true).unwrap().remove(0);
        assert_eq!(cmd_dom_attr(Some(a.clone()), vec![sv("href")], vec![]).unwrap().to_spade_string(), "/a?x=1&y=2");
        assert!(matches!(cmd_dom_attr(Some(a.clone()), vec![sv("nope")], vec![]).unwrap(), Value::Null));
        let html = cmd_dom_html(Some(a), vec![], vec![]).unwrap().to_spade_string();
        assert_eq!(html, "<a href=\"/a?x=1&amp;y=2\" class=\"btn primary\">link A</a>");
    }

    #[test]
    fn extraction_helpers() {
        let d = doc();
        assert_eq!(run(cmd_dom_title, vec![d.clone()]).to_spade_string(), "Demo & Co");
        let meta = run(cmd_dom_meta, vec![d.clone()]);
        assert_eq!(get(&meta, "description").unwrap().to_spade_string(), "A demo");
        assert_eq!(get(&meta, "og:title").unwrap().to_spade_string(), "OG");
        let links = run(cmd_dom_links, vec![d.clone()]);
        let first = match &links { Value::List(l) => l.borrow().to_vec_cloned()[0].clone(), _ => panic!() };
        assert_eq!(get(&first, "text").unwrap().to_spade_string(), "link A");
        assert_eq!(get(&first, "href").unwrap().to_spade_string(), "/a?x=1&y=2");
        assert_eq!(texts(vec![run(cmd_dom_by_id, vec![d.clone(), sv("main")])]).len(), 1);
        assert_eq!(match run(cmd_dom_by_class, vec![d.clone(), sv("btn")]) { Value::List(l) => l.borrow().len(), _ => 0 }, 1);
        assert_eq!(match run(cmd_dom_by_tag, vec![d.clone(), sv("li")]) { Value::List(l) => l.borrow().len(), _ => 0 }, 3);
        let a = query_nodes(&d, "a", true).unwrap().remove(0);
        assert!(matches!(run(cmd_dom_matches, vec![a, sv("a.btn[href]")]), Value::Bool(true)));
    }

    #[test]
    fn tables_and_forms() {
        let d = parse_document("<table><tr><th>Name</th><th>Qty</th></tr><tr><td> Ann </td><td>3</td></tr><tr><td>Bob<td>5</table>\
            <form action='/go' method=POST><input name=q value=hi><input type=checkbox name=c checked><textarea name=t>txt</textarea>\
            <select name=s><option value=a>A<option value=b selected>B</select><input value=nameless></form>");
        let rows = run(cmd_dom_table, vec![d.clone()]).to_spade_string();
        assert_eq!(rows, "[[\"Name\", \"Qty\"], [\"Ann\", \"3\"], [\"Bob\", \"5\"]]");
        let recs = to_json(&run(cmd_dom_records, vec![d.clone()]), None).unwrap();
        assert_eq!(recs, r#"[{"Name":"Ann","Qty":"3"},{"Name":"Bob","Qty":"5"}]"#);
        let forms = to_json(&run(cmd_dom_forms, vec![d]), None).unwrap();
        assert_eq!(forms, concat!(r#"[{"action":"/go","method":"post","fields":["#,
            r#"{"tag":"input","name":"q","type":"text","value":"hi"},"#,
            r#"{"tag":"input","name":"c","type":"checkbox","value":"","checked":true},"#,
            r#"{"tag":"textarea","name":"t","type":"textarea","value":"txt"},"#,
            r#"{"tag":"select","name":"s","type":"select","value":"b"}]}]"#));
    }

    #[test]
    fn building_and_editing() {
        let ul = run(cmd_dom_create, vec![sv("ul"), dv(vec![kv("id", sv("list"))])]);
        let li = run(cmd_dom_create, vec![sv("li"), dv(vec![kv("class", sv("x"))]), sv("one")]);
        cmd_dom_append(Some(ul.clone()), vec![li.clone(), sv("tail")], vec![]).unwrap();
        cmd_dom_prepend(Some(ul.clone()), vec![run(cmd_dom_create, vec![sv("li"), sv("zero")])], vec![]).unwrap();
        assert_eq!(cmd_dom_html(Some(ul.clone()), vec![], vec![]).unwrap().to_spade_string(),
            "<ul id=\"list\"><li>zero</li><li class=\"x\">one</li>tail</ul>");
        assert_eq!(get(&ul, "text").unwrap().to_spade_string(), "zeroonetail");
        cmd_dom_set_attr(Some(li.clone()), vec![sv("data-n"), Value::Int(7)], vec![]).unwrap();
        cmd_dom_set_attr(Some(li.clone()), vec![sv("hidden"), Value::Bool(true)], vec![]).unwrap();
        assert_eq!(attr_of(&li, "data-n").unwrap(), "7");
        assert_eq!(attr_of(&li, "hidden").unwrap(), "");
        cmd_dom_set_attr(Some(li.clone()), vec![sv("hidden"), Value::Bool(false)], vec![]).unwrap();
        assert!(attr_of(&li, "hidden").is_none());
        cmd_dom_add_class(Some(li.clone()), vec![sv("y z")], vec![]).unwrap();
        cmd_dom_remove_class(Some(li.clone()), vec![sv("x")], vec![]).unwrap();
        assert_eq!(attr_of(&li, "class").unwrap(), "y z");
        assert!(matches!(cmd_dom_toggle_class(Some(li.clone()), vec![sv("y")], vec![]).unwrap(), Value::Bool(false)));
        assert_eq!(class_list(&li), vec!["z"]);
        cmd_dom_set_text(Some(li.clone()), vec![sv("1 < 2")], vec![]).unwrap();
        assert_eq!(cmd_dom_html(Some(li.clone()), vec![], vec![]).unwrap().to_spade_string(), "<li class=\"z\" data-n=\"7\">1 &lt; 2</li>");
        cmd_dom_set_html(Some(li.clone()), vec![sv("a <b>bold</b>")], vec![]).unwrap();
        assert_eq!(text_of(&li), "a bold");
        assert!(matches!(cmd_dom_remove(Some(ul.clone()), vec![li.clone()], vec![]).unwrap(), Value::Bool(true)));
        assert!(matches!(cmd_dom_remove(Some(ul.clone()), vec![li], vec![]).unwrap(), Value::Bool(false)));
        assert_eq!(text_of(&ul), "zerotail");
    }

    #[test]
    fn editing_rules() {
        let a = run(cmd_dom_create, vec![sv("div")]);
        let b = run(cmd_dom_create, vec![sv("p")]);
        cmd_dom_append(Some(a.clone()), vec![b.clone()], vec![]).unwrap();
        assert!(cmd_dom_append(Some(b.clone()), vec![a.clone()], vec![]).is_err(), "cycle must be refused");
        assert!(cmd_dom_append(Some(a.clone()), vec![a.clone()], vec![]).is_err());
        assert!(cmd_dom_create(None, vec![sv("1bad")], vec![]).is_err());
        let copy = run(cmd_dom_clone, vec![a.clone()]);
        cmd_dom_set_text(Some(query_nodes(&copy, "p", true).unwrap().remove(0)), vec![sv("changed")], vec![]).unwrap();
        assert_eq!(text_of(&a), "");
        assert_eq!(text_of(&copy), "changed");
        let doc2 = parse_document("<div><p class=ad>x</p><p>keep</p><span class=ad>y</span></div>");
        assert_eq!(cmd_dom_remove_all(Some(doc2.clone()), vec![sv(".ad")], vec![]).unwrap().to_spade_string(), "2");
        assert_eq!(text_of(&doc2), "keep");
        assert_eq!(get(&doc2, "text").unwrap().to_spade_string(), "keep");
    }

    #[test]
    fn pretty_printing() {
        let d = parse_document("<div id=a><p>hi <b>x</b></p><ul><li>one</li><li>two</li></ul><br></div>");
        let out = cmd_dom_html(Some(d), vec![], vec![kv("indent", Value::Int(2))]).unwrap().to_spade_string();
        assert_eq!(out, "<div id=\"a\">\n  <p>hi <b>x</b></p>\n  <ul>\n    <li>one</li>\n    <li>two</li>\n  </ul>\n  <br>\n</div>");
    }

    #[test]
    fn json_round_trip_and_errors() {
        let src = r#"{"a":1,"b":[true,null,2.5,"x\n\u00e9\ud83d\ude00"],"c":{"d":-3}}"#;
        let v = from_json(src).unwrap();
        assert_eq!(to_json(&v, None).unwrap(), r#"{"a":1,"b":[true,null,2.5,"x\né😀"],"c":{"d":-3}}"#);
        assert!(from_json("{\"a\":}").is_err());
        assert!(from_json("[1,2").is_err());
        assert!(from_json("1 2").is_err());
        let pretty = to_json(&from_json("{\"k\":[1,2]}").unwrap(), Some(2)).unwrap();
        assert_eq!(pretty, "{\n  \"k\": [\n    1,\n    2\n  ]\n}");
    }

    #[test]
    fn a_dom_node_is_json() {
        let d = parse_document("<p id=x>hi <b>you</b></p>");
        let back = from_json(&to_json(&d, None).unwrap()).unwrap();
        assert_eq!(texts(query_nodes(&back, "b", false).unwrap()), vec!["you"]);
    }
}
