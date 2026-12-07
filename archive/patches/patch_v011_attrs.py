#!/usr/bin/env python3
"""
patch_v011_attrs.py — Targeted upgrade on top of SpadeScript v0.1.1's existing
attribute & metadata system:
  1. Adds named args (`key: val`) & `|` inside attribute [...] / (...) lists
  2. Enriches extract_attributes_json with type, visibility, default, group, params & class methods
  3. Includes metadata in `spadescript check --json`
  4. Leaves src/lexer.rs (# system) and src/bytecode.rs untouched
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "parser.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_v011_attrs"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("src", "tests"):
        shutil.copytree(ROOT / rel, BACKUP / rel)


def restore() -> None:
    for rel in ("src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


def patch_parser() -> None:
    pp = ROOT / "src" / "parser.rs"
    txt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_loop = """            while !matches!(&self.peek().kind, k if std::mem::discriminant(k) == std::mem::discriminant(&close_kind))
                && !matches!(&self.peek().kind, TokenKind::Eof)
            {
                let expr = self.parse_expr()?;
                args.push(CallArg::Positional(expr));
                if matches!(&self.peek().kind, TokenKind::Comma) {
                    self.advance();
                } else {
                    break;
                }
            }"""

    new_loop = """            while !matches!(&self.peek().kind, k if std::mem::discriminant(k) == std::mem::discriminant(&close_kind))
                && !matches!(&self.peek().kind, TokenKind::Eof)
            {
                let is_named = matches!(&self.peek().kind, TokenKind::Ident(_))
                    && self.peek_at(1).is_some_and(|t| t.kind == TokenKind::Colon);
                if is_named {
                    let (key, _) = self.expect_ident()?;
                    self.expect(TokenKind::Colon)?;
                    let value = self.parse_expr()?;
                    args.push(CallArg::Named { key, value });
                } else {
                    let expr = self.parse_expr()?;
                    args.push(CallArg::Positional(expr));
                }
                if matches!(&self.peek().kind, TokenKind::Comma | TokenKind::Pipe) {
                    self.advance();
                } else {
                    break;
                }
            }"""

    if new_loop in txt:
        print("  [skip] src/parser.rs already supports named args in attributes")
        return
    if old_loop not in txt:
        raise RuntimeError("Missing attribute arg loop anchor in src/parser.rs")
    pp.write_text(txt.replace(old_loop, new_loop, 1), encoding="utf-8")
    print("  [ok]   src/parser.rs: added named args & '|' separator in attributes")


def patch_lib() -> None:
    lp = ROOT / "src" / "lib.rs"
    txt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_fn = """pub fn extract_attributes_json(program: &crate::ast::Program) -> String {
    let mut directives = Vec::new();
    let mut declarations = Vec::new();
    for stmt in &program.statements {
        match stmt {
            crate::ast::Stmt::AttributeDirective(attr) => directives.push(attr_to_json(attr)),
            crate::ast::Stmt::VarDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"var\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::DefineFn(f) if !f.attributes.is_empty() => {
                let aj: Vec<String> = f.attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"define\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(&f.name), aj.join(",")));
            }
            crate::ast::Stmt::ClassDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"class\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::EventDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\\"kind\\":\\"event\\",\\"name\\":{},\\"attributes\\":[{}]}}", json_escape(name), aj.join(",")));
            }
            _ => {}
        }
    }
    format!(
        "{{\\"ok\\":true,\\"directives\\":[{}],\\"declarations\\":[{}]}}",
        directives.join(","),
        declarations.join(",")
    )
}"""

    new_fn = """fn attr_first_str(a: &crate::ast::Attribute) -> Option<String> {
    a.args.first().and_then(|arg| match arg {
        crate::ast::CallArg::Positional(crate::ast::Expr::Str(s, _))
        | crate::ast::CallArg::Named { value: crate::ast::Expr::Str(s, _), .. } => Some(s.clone()),
        _ => None,
    })
}

fn expr_meta_json(e: &crate::ast::Expr) -> String {
    use crate::ast::{CallArg, Expr, UnaryOp};
    match e {
        Expr::Int(i, _) => i.to_string(),
        Expr::Float(f, _) => if f.is_finite() { format!("{f}") } else { "null".into() },
        Expr::Str(s, _) | Expr::RawStr(s, _) => json_escape(s),
        Expr::Bool(b, _) => if *b { "true".into() } else { "false".into() },
        Expr::Null(_) => "null".into(),
        Expr::Ident(s, _) => json_escape(s),
        Expr::Unary { op: UnaryOp::Neg, expr, .. } => match expr.as_ref() {
            Expr::Int(i, _) => (-i).to_string(),
            Expr::Float(f, _) => format!("{}", -f),
            _ => "null".into(),
        },
        Expr::Member { object, field, .. } => {
            if let Expr::Ident(o, _) = object.as_ref() { json_escape(&format!("{o}.{field}")) } else { json_escape(field) }
        }
        Expr::ListLit(items, _) => {
            let p: Vec<String> = items.iter().map(expr_meta_json).collect();
            format!("[{}]", p.join(","))
        }
        Expr::BracketCall { callee, args, .. } => {
            let cname = if let Expr::Ident(n, _) = callee.as_ref() { n.as_str() } else { "call" };
            let p: Vec<String> = args.iter().map(|a| match a {
                CallArg::Positional(v) | CallArg::Named { value: v, .. } => expr_meta_json(v),
            }).collect();
            format!("{{\\"call\\":{},\\"args\\":[{}]}}", json_escape(cname), p.join(","))
        }
        _ => "null".into(),
    }
}

pub fn extract_attributes_json(program: &crate::ast::Program) -> String {
    let mut directives = Vec::new();
    let mut declarations = Vec::new();
    let mut cur_group: Option<String> = None;
    let mut cur_subgroup: Option<String> = None;

    for stmt in &program.statements {
        match stmt {
            crate::ast::Stmt::AttributeDirective(attr) => {
                if attr.name == "ExportGroup" {
                    cur_group = attr_first_str(attr);
                    cur_subgroup = None;
                } else if attr.name == "ExportSubgroup" {
                    cur_subgroup = attr_first_str(attr);
                }
                directives.push(attr_to_json(attr));
            }
            crate::ast::Stmt::VarDecl { attributes, visibility, locked, name, forced_type, init, .. } if !attributes.is_empty() => {
                for a in attributes {
                    if a.name == "ExportGroup" { cur_group = attr_first_str(a); cur_subgroup = None; }
                    else if a.name == "ExportSubgroup" { cur_subgroup = attr_first_str(a); }
                }
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                let ty = forced_type.map(|t| format!("{t:?}").to_lowercase()).unwrap_or_else(|| "auto".into());
                let vis = format!("{visibility:?}").to_lowercase();
                let def = init.as_ref().map(expr_meta_json).unwrap_or_else(|| "null".into());
                let grp = cur_group.as_ref().map(|g| format!(",\\"group\\":{}", json_escape(g))).unwrap_or_default();
                let sgrp = cur_subgroup.as_ref().map(|g| format!(",\\"subgroup\\":{}", json_escape(g))).unwrap_or_default();
                declarations.push(format!(
                    "{{\\"kind\\":\\"var\\",\\"name\\":{},\\"type\\":{},\\"visibility\\":{},\\"locked\\":{},\\"default\\":{}{grp}{sgrp},\\"attributes\\":[{}]}}",
                    json_escape(name), json_escape(&ty), json_escape(&vis), locked, def, aj.join(",")
                ));
            }
            crate::ast::Stmt::DefineFn(f) if !f.attributes.is_empty() => {
                let aj: Vec<String> = f.attributes.iter().map(attr_to_json).collect();
                let vis = format!("{:?}", f.visibility).to_lowercase();
                let params: Vec<String> = f.params.iter().map(|p| match p {
                    crate::ast::ParamSpec::Positional(s) => json_escape(s),
                    crate::ast::ParamSpec::NamedAlias { local_name, .. } => json_escape(local_name),
                }).collect();
                declarations.push(format!(
                    "{{\\"kind\\":\\"define\\",\\"name\\":{},\\"visibility\\":{},\\"params\\":[{}],\\"attributes\\":[{}]}}",
                    json_escape(&f.name), json_escape(&vis), params.join(","), aj.join(",")
                ));
            }
            crate::ast::Stmt::ClassDecl { attributes, visibility, name, methods, .. } => {
                if !attributes.is_empty() {
                    let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                    let vis = format!("{visibility:?}").to_lowercase();
                    declarations.push(format!(
                        "{{\\"kind\\":\\"class\\",\\"name\\":{},\\"visibility\\":{},\\"attributes\\":[{}]}}",
                        json_escape(name), json_escape(&vis), aj.join(",")
                    ));
                }
                for m in methods {
                    if !m.attributes.is_empty() {
                        let aj: Vec<String> = m.attributes.iter().map(attr_to_json).collect();
                        let vis = format!("{:?}", m.visibility).to_lowercase();
                        declarations.push(format!(
                            "{{\\"kind\\":\\"method\\",\\"class\\":{},\\"name\\":{},\\"visibility\\":{},\\"attributes\\":[{}]}}",
                            json_escape(name), json_escape(&m.name), json_escape(&vis), aj.join(",")
                        ));
                    }
                }
            }
            crate::ast::Stmt::EventDecl { attributes, visibility, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                let vis = format!("{visibility:?}").to_lowercase();
                declarations.push(format!(
                    "{{\\"kind\\":\\"event\\",\\"name\\":{},\\"visibility\\":{},\\"attributes\\":[{}]}}",
                    json_escape(name), json_escape(&vis), aj.join(",")
                ));
            }
            _ => {}
        }
    }
    format!(
        "{{\\"ok\\":true,\\"directives\\":[{}],\\"declarations\\":[{}]}}",
        directives.join(","),
        declarations.join(",")
    )
}"""

    if "expr_meta_json" in txt:
        print("  [skip] src/lib.rs already has enriched extract_attributes_json")
        return
    if old_fn not in txt:
        raise RuntimeError("Missing extract_attributes_json anchor in src/lib.rs")
    lp.write_text(txt.replace(old_fn, new_fn, 1), encoding="utf-8")
    print("  [ok]   src/lib.rs: enriched extract_attributes_json (type, visibility, default, group, methods)")


def patch_main() -> None:
    mp = ROOT / "src" / "main.rs"
    txt = mp.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_check = """                    if json_flag {
                        println!("{{\\"ok\\":true}}");"""
    new_check = """                    if json_flag {
                        let toks = spadescript::lexer::Lexer::new(&src).tokenize()?;
                        let prog = spadescript::parser::Parser::new(toks).parse_program()?;
                        println!("{}", spadescript::extract_attributes_json(&prog));"""

    if new_check in txt:
        print("  [skip] src/main.rs check --json already emits attribute metadata")
        return
    if old_check not in txt:
        raise RuntimeError("Missing check --json anchor in src/main.rs")
    mp.write_text(txt.replace(old_check, new_check, 1), encoding="utf-8")
    print("  [ok]   src/main.rs: check --json now includes directives & declarations metadata")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_godot_csharp_style_attributes_metadata" in txt:
        print("  [skip] tests/spadescript_tests.rs already has Godot C#-style attribute test")
        return

    extra = r'''
#[test]
fn test_godot_csharp_style_attributes_metadata() {
    let src = r#"
        #region Editor Variables
        [ExportGroup("Movement Settings")]
        [Export] private var _baseSpeed[float] = [5.0];
        [Export(hint: "range", min: 1.0, max: 5.0)] private var _sprintMultiplier[float] = [1.8];
        [Export] public var _acceleration[float] = [15.0];
        #endregion

        write[_acceleration];
    "#;
    let host = run_source_captured(src, vec![], None).expect("attribute script failed");
    assert_eq!(host.output, vec!["15"]);

    let toks = spadescript::lexer::Lexer::new(src).tokenize().unwrap();
    let prog = spadescript::parser::Parser::new(toks).parse_program().unwrap();
    let json = spadescript::extract_attributes_json(&prog);
    assert!(json.contains("\"ok\":true"));
    assert!(json.contains("\"ExportGroup\""));
    assert!(json.contains("\"group\":\"Movement Settings\""));
    assert!(json.contains("\"name\":\"_baseSpeed\""));
    assert!(json.contains("\"type\":\"float\""));
    assert!(json.contains("\"visibility\":\"private\""));
    assert!(json.contains("\"default\":5"));
    assert!(json.contains("\"name\":\"_sprintMultiplier\""));
}
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_godot_csharp_style_attributes_metadata")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        patch_parser()
        patch_lib()
        patch_main()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/3] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/3] Building release binary & libraries (cargo build --release) ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and exe.is_file():
            shutil.copy2(exe, dist_lin)
            os.chmod(dist_lin, 0o755)

        print("\n[3/3] Live CLI check --json / metadata preview:")
        with tempfile.TemporaryDirectory() as tmp:
            ss = Path(tmp) / "controller_attrs.ss"
            ss.write_text(
                '#region Editor Variables\n'
                '[ExportGroup("Movement Settings")]\n'
                '[Export] private var _baseSpeed[float] = [5.0];\n'
                '[Export(hint: "range")] private var _sprintMultiplier[float] = [1.8];\n'
                '#endregion\n'
                'write["ok"];\n',
                encoding="utf-8",
            )
            p_chk = subprocess.run([str(exe), "check", str(ss), "--json"], text=True, capture_output=True, check=True)
            print("  check --json:", p_chk.stdout.strip())
            p_run = subprocess.run([str(exe), "run", str(ss)], env={**env, "SPADE_VM": "1"}, text=True, capture_output=True, check=True)
            assert p_run.stdout.strip() == "ok"

        print("\n=== v0.1.1 ATTRIBUTES & METADATA UPGRADE COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Failed: {exc}\nRolling back src/ and tests/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
