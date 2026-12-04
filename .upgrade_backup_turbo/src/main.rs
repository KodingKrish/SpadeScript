use spadescript::bytecode::CompiledModule;
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;

fn print_usage() {
    eprintln!("SpadeScript Compiler & VM\nUsage:\n\tspadescript run <file.ss|file.ssbc>\n\tspadescript compile <file.ss> [-o <out.ssbc>]\n\tspadescript disasm <file.ss|file.ssbc>\n\tspadescript tokens <file.ss>");
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 { print_usage(); process::exit(1); }
    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let result = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            tokenize_source(&src).map(|tokens| { for t in tokens { println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind); } })
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else { input_path.with_extension("ssbc") };
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                println!("Compiled -> {}", out.display()); Ok(())
            })
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => load_module(&input_path).and_then(|m| {
            let mut host = StdHostIo;
            Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
        }),
        _ => { print_usage(); process::exit(1); }
    };
    if let Err(err) = result { eprintln!("{err}"); process::exit(1); }
}

fn load_module(path: &Path) -> Result<CompiledModule, spadescript::span::SpadeError> {
    if path.extension().and_then(|e| e.to_str()) == Some("ssbc") {
        let bytes = fs::read(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        CompiledModule::from_bytes(&bytes)
    } else {
        let src = fs::read_to_string(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        compile_source(&src)
    }
}
