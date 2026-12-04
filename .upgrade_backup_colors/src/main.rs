use spadescript::bytecode::CompiledModule;
use spadescript::codegen_c::{build_native_executable, compile_to_c};
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;

fn print_usage() {
    eprintln!(
        "SpadeScript Compiler & VM\nUsage:\n\
         \tspadescript run <file.ss|file.ssbc>\n\
         \tspadescript compile <file.ss> [-o <out.ssbc>]\n\
         \tspadescript build <file.ss> [-o <out_exe>]\n\
         \tspadescript emit-c <file.ss> [-o <out.c>]\n\
         \tspadescript check <file.ss> [--json]\n\
         \tspadescript disasm <file.ss|file.ssbc>\n\
         \tspadescript tokens <file.ss> [--json]"
    );
}

fn json_esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().collect();
    if args.len() >= 3 && (args[1] == "-e" || args[1] == "--eval") {
        let code = args[2..].join(" ");
        let mut host = StdHostIo;
        if let Err(err) = compile_source(&code).and_then(|m| Vm::new(m, &mut host, None).run()) {
            eprintln!("{err}");
            process::exit(1);
        }
        return;
    }
    if args.len() < 3 { print_usage(); process::exit(1); }
    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let json_flag = args.iter().any(|a| a == "--json");

    let result = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            tokenize_source(&src).map(|tokens| {
                if json_flag {
                    print!("[");
                    for (i, t) in tokens.iter().enumerate() {
                        if i > 0 { print!(","); }
                        let kstr = format!("{:?}", t.kind);
                        print!("{{\"line\":{},\"col\":{},\"offset\":{},\"len\":{},\"kind\":{}}}", t.span.line, t.span.col, t.span.offset, t.span.len, json_esc(&kstr));
                    }
                    println!("]");
                } else {
                    for t in tokens { println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind); }
                }
            })
        }
        "check" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            match compile_source(&src) {
                Ok(_) => {
                    if json_flag { println!("{{\"ok\":true}}"); } else { println!("OK"); }
                    Ok(())
                }
                Err(err) => {
                    if json_flag {
                        let (l, c) = err.span.map(|s| (s.line, s.col)).unwrap_or((1, 1));
                        println!("{{\"ok\":false,\"kind\":{},\"line\":{},\"col\":{},\"message\":{}}}", json_esc(&err.kind.to_string()), l, c, json_esc(&err.message));
                        process::exit(1);
                    }
                    Err(err)
                }
            }
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else { input_path.with_extension("ssbc") };
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                println!("Compiled -> {}", out.display()); Ok(())
            })
        }
        "emit-c" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            compile_to_c(&src, input_path.parent()).and_then(|c| {
                if args.len() >= 5 && args[3] == "-o" {
                    fs::write(&args[4], c).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                    println!("Emitted C -> {}", args[4]);
                } else {
                    print!("{c}");
                }
                Ok(())
            })
        }
        "build" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else if cfg!(windows) {
                input_path.with_extension("exe")
            } else {
                input_path.with_extension("")
            };
            build_native_executable(&input_path, &out).map(|_| println!("Built native executable -> {}", out.display()))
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
