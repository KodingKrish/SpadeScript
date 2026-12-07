pub mod ast;
pub mod bytecode;
pub mod codegen_c;
pub mod compiler;
pub mod ffi;
pub mod lexer;
pub mod parser;
pub mod span;
pub mod stdlib;
pub mod token;
pub mod vm;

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
    Compiler::new().compile(&Parser::new(tokenize_source(src)?).parse_program()?)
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

pub fn extract_attributes_json(program: &crate::ast::Program) -> String {
    let mut directives = Vec::new();
    let mut declarations = Vec::new();
    for stmt in &program.statements {
        match stmt {
            crate::ast::Stmt::AttributeDirective(attr) => directives.push(attr_to_json(attr)),
            crate::ast::Stmt::VarDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\"kind\":\"var\",\"name\":{},\"attributes\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::DefineFn(f) if !f.attributes.is_empty() => {
                let aj: Vec<String> = f.attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\"kind\":\"define\",\"name\":{},\"attributes\":[{}]}}", json_escape(&f.name), aj.join(",")));
            }
            crate::ast::Stmt::ClassDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\"kind\":\"class\",\"name\":{},\"attributes\":[{}]}}", json_escape(name), aj.join(",")));
            }
            crate::ast::Stmt::EventDecl { attributes, name, .. } if !attributes.is_empty() => {
                let aj: Vec<String> = attributes.iter().map(attr_to_json).collect();
                declarations.push(format!("{{\"kind\":\"event\",\"name\":{},\"attributes\":[{}]}}", json_escape(name), aj.join(",")));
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
