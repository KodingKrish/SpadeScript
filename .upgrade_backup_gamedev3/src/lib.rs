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
