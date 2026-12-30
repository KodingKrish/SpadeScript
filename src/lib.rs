//! # The 5 Core Rules of SpadeScript
//!
//! 1. **Simple when you want it, complex when you want it (Never Need):**
//!    Start small with zero boilerplate; advanced power is always optional.
//! 2. **Set and forget:**
//!    The toolchain, optimizer, and runtime handle speed and safety automatically.
//! 3. **Simplicity, understanding, and flexibility matter more:**
//!    Never trade clarity or user freedom for rigid rules or magic complexity.
//! 4. **Fits everywhere, light, yet EXTREMELY fast:**
//!    Small, portable, zero-bloat binaries and VM — without sacrificing native speed.
//! 5. **More forgiving than HTML:**
//!    Keep runtime and parsing forgiving; optimizations must always preserve fallback behavior.

pub mod ast;
pub mod bytecode;
pub mod codegen_c;
pub mod commands;
pub mod compiler;
pub mod desugar;
pub mod dom;
pub mod ffi;
pub mod lexer;
pub mod native_plugin;
pub mod parser;
pub mod span;
pub mod stdlib;
pub mod token;
pub mod vm;
pub mod wasm_bridge;
pub mod web_server;
pub mod tcp;

use crate::bytecode::CompiledModule;
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::token::Token;
use crate::vm::{BufferHostIo, HostIo, StdHostIo, Vm};
use std::path::PathBuf;

pub fn tokenize_source(src: &str) -> Result<Vec<Token>, SpadeError> { Lexer::new(src).tokenize() }
pub fn compile_source(src: &str) -> Result<CompiledModule, SpadeError> {
    let mut program = Parser::new(tokenize_source(src)?).parse_program()?;
    crate::desugar::desugar_program(&mut program)?;
    Compiler::new().compile(&program)
}
pub fn run_source(src: &str, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    let mut host = StdHostIo; Vm::new(compile_source(src)?, &mut host, base_dir).run()
}
pub fn run_source_captured(src: &str, inputs: Vec<String>, base_dir: Option<PathBuf>) -> Result<BufferHostIo, SpadeError> {
    let module = compile_source(src)?;
    let mut host = BufferHostIo::new(inputs);
    Vm::new(module, &mut host, base_dir).run()?;
    Ok(host)
}
pub fn run_module_with_host<H: HostIo>(module: CompiledModule, host: &mut H, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    Vm::new(module, host, base_dir).run()
}


fn json_escape(s: &str) -> String {
    let mut out = String::from("\"");
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn attr_to_json(a: &crate::ast::Attribute) -> String {
    let args: Vec<String> = a.args.iter().map(|arg| match arg {
        crate::ast::CallArg::Positional(e) => json_escape(&format!("{e:?}")),
        crate::ast::CallArg::Named { key, value } => format!("{}:{}", json_escape(key), json_escape(&format!("{value:?}"))),
    }).collect();
    format!("{{\"name\":{},\"args\":[{}]}}", json_escape(&a.name), args.join(","))
}

fn attr_first_str(a: &crate::ast::Attribute) -> Option<String> {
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
            format!("{{\"call\":{},\"args\":[{}]}}", json_escape(cname), p.join(","))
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
                let ty = forced_type.as_ref().map(|t| t.name().to_string()).unwrap_or_else(|| "auto".into());
                let vis = format!("{visibility:?}").to_lowercase();
                let def = init.as_ref().map(expr_meta_json).unwrap_or_else(|| "null".into());
                let grp = cur_group.as_ref().map(|g| format!(",\"group\":{}", json_escape(g))).unwrap_or_default();
                let sgrp = cur_subgroup.as_ref().map(|g| format!(",\"subgroup\":{}", json_escape(g))).unwrap_or_default();
                declarations.push(format!(
                    "{{\"kind\":\"var\",\"name\":{},\"type\":{},\"visibility\":{},\"locked\":{},\"default\":{}{grp}{sgrp},\"attributes\":[{}]}}",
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
                    "{{\"kind\":\"define\",\"name\":{},\"visibility\":{},\"params\":[{}],\"attributes\":[{}]}}",
                    json_escape(&f.name), json_escape(&vis), params.join(","), aj.join(",")
                ));
            }
            crate::ast::Stmt::ClassDecl { attributes, visibility, name, methods, .. } => {
                if !attributes.is_empty() {
                    let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                    let vis = format!("{visibility:?}").to_lowercase();
                    declarations.push(format!(
                        "{{\"kind\":\"class\",\"name\":{},\"visibility\":{},\"attributes\":[{}]}}",
                        json_escape(name), json_escape(&vis), aj.join(",")
                    ));
                }
                for m in methods {
                    if !m.attributes.is_empty() {
                        let aj: Vec<String> = m.attributes.iter().map(attr_to_json).collect();
                        let vis = format!("{:?}", m.visibility).to_lowercase();
                        declarations.push(format!(
                            "{{\"kind\":\"method\",\"class\":{},\"name\":{},\"visibility\":{},\"attributes\":[{}]}}",
                            json_escape(name), json_escape(&m.name), json_escape(&vis), aj.join(",")
                        ));
                    }
                }
            }
            crate::ast::Stmt::EventDecl { attributes, visibility, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                let vis = format!("{visibility:?}").to_lowercase();
                declarations.push(format!(
                    "{{\"kind\":\"event\",\"name\":{},\"visibility\":{},\"attributes\":[{}]}}",
                    json_escape(name), json_escape(&vis), aj.join(",")
                ));
            }
            _ => {}
        }
    }
    format!(
        "{{\"ok\":true,\"directives\":[{}],\"declarations\":[{}]}}",
        directives.join(","),
        declarations.join(",")
    )
}
