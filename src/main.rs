// ============================================================================
// Core Rules of SpadeScript (see src/lib.rs):
//   1. Simple when you want it, complex when you want it (Never Need)
//   2. Set and forget
//   3. Simplicity, understanding, and flexibility matter more
//   4. Fits everywhere, light, yet EXTREMELY fast
//   5. More forgiving than HTML
// ============================================================================

use spadescript::bytecode::CompiledModule;
use spadescript::codegen_c::{build_native_executable, build_native_shared_object, build_native_windows_dll, compile_to_c};
use spadescript::span::SpadeError;
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::io::IsTerminal;
use std::path::{Path, PathBuf};
use std::process::{self, Command};

mod lang_docs;

fn color_banners() -> (&'static str, &'static str, &'static str) {
    if std::env::var("NO_COLOR").is_ok() { return ("", "", ""); }
    if std::env::var("CLICOLOR_FORCE").as_deref() == Ok("1") || std::io::stdout().is_terminal() {
        ("\x1b[1;32m", "\x1b[1;36m", "\x1b[0m")
    } else {
        ("", "", "")
    }
}

fn print_usage() {
    let (green, _, reset) = color_banners();
    eprintln!(
        "{green}SpadeScript Toolchain & Compiler{reset}\n\
         Usage:\n\
         \tspadescript run <file.ss|file.ssbc> [--vm]\n\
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

#[inline]
fn fnv1a_64(data: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf29ce484222325;
    for &b in data {
        h ^= b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}

fn try_auto_native_run(input_path: &Path) -> Option<i32> {
    if input_path.extension().and_then(|e| e.to_str()) == Some("ssbc") {
        return None;
    }
    let src = fs::read_to_string(input_path).ok()?;
    let src_hash = fnv1a_64(src.as_bytes());
    let key = format!("{src_hash:016x}");
    let cache_dir = env::temp_dir().join("spadescript_cache");
    let bin = cache_dir.join(if cfg!(windows) { format!("ss_{key}.exe") } else { format!("ss_{key}") });
    let fail_marker = cache_dir.join(format!("ss_{key}.fail"));
    if fail_marker.is_file() {
        return None;
    }
    if !bin.is_file() {
        let _ = fs::create_dir_all(&cache_dir);
        if build_native_executable(input_path, &bin).is_err() {
            let _ = fs::write(&fail_marker, b"");
            return None;
        }
    }
    Command::new(&bin).status().ok().map(|s| s.code().unwrap_or(1))
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 {
        print_usage();
        process::exit(1);
    }

    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let json_flag = args.iter().any(|a| a == "--json");
    let force_vm = args.iter().any(|a| a == "--vm") || env::var("SPADE_VM").as_deref() == Ok("1");
    let (green, cyan, reset) = color_banners();

    let result: Result<(), SpadeError> = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read '{}': {e}", input_path.display()), None)
            })?;
            tokenize_source(&src).map(|tokens| {
                if json_flag {
                    print!("[");
                    for (i, t) in tokens.iter().enumerate() {
                        if i > 0 { print!(","); }
                        let kstr = format!("{:?}", t.kind);
                        print!(
                            "{{\"line\":{},\"col\":{},\"offset\":{},\"len\":{},\"kind\":{}}}",
                            t.span.line, t.span.col, t.span.offset, t.span.len, json_esc(&kstr)
                        );
                    }
                    println!("]");
                } else {
                    for t in tokens {
                        println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind);
                    }
                }
            })
        }
        "metadata" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read \'{}\': {e}", input_path.display()), None)
            })?;
            let toks = spadescript::lexer::Lexer::new(&src).tokenize()?;
            let prog = spadescript::parser::Parser::new(toks).parse_program()?;
            println!("{}", spadescript::extract_attributes_json(&prog));
            Ok(())
        }
        "check" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read '{}': {e}", input_path.display()), None)
            })?;
            match compile_source(&src) {
                Ok(_) => {
                    if json_flag {
                        let toks = spadescript::lexer::Lexer::new(&src).tokenize()?;
                        let prog = spadescript::parser::Parser::new(toks).parse_program()?;
                        println!("{}", spadescript::extract_attributes_json(&prog));
                    } else {
                        eprintln!("{green}    Checking{reset} {}", input_path.display());
                        eprintln!("{green}    Finished{reset} syntax and type check OK");
                    }
                    Ok(())
                }
                Err(err) => {
                    if json_flag {
                        let (l, c) = err.span.map(|s| (s.line, s.col)).unwrap_or((1, 1));
                        println!(
                            "{{\"ok\":false,\"kind\":{},\"line\":{},\"col\":{},\"message\":{}}}",
                            json_esc(&err.kind.to_string()), l, c, json_esc(&err.message)
                        );
                        process::exit(1);
                    }
                    Err(err)
                }
            }
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read '{}': {e}", input_path.display()), None)
            })?;
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else {
                input_path.with_extension("ssbc")
            };
            eprintln!("{green}   Compiling{reset} {} (bytecode)", input_path.display());
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| {
                    SpadeError::compile(format!("Failed to write '{}': {e}", out.display()), None)
                })?;
                eprintln!("{green}    Finished{reset} output -> {cyan}{}{reset}", out.display());
                let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                    eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                }
                Ok(())
            })
        }
        "emit-c" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read '{}': {e}", input_path.display()), None)
            })?;
            compile_to_c(&src, input_path.parent()).and_then(|c| {
                if args.len() >= 5 && args[3] == "-o" {
                    fs::write(&args[4], c).map_err(|e| {
                        SpadeError::compile(format!("Failed to write '{}': {e}", args[4]), None)
                    })?;
                    eprintln!("{green}    Emitted{reset} C source -> {cyan}{}{reset}", args[4]);
                } else {
                    print!("{c}");
                }
                let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                    eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                }
                Ok(())
            })
        }
        "build-so" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else {
                input_path.with_extension("so")
            };
            eprintln!("{green}   Compiling{reset} {} (shared object .so)", input_path.display());
            build_native_shared_object(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
            })
        }
        "build-dll" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else {
                input_path.with_extension("dll")
            };
            eprintln!("{green}   Compiling{reset} {} (Windows DLL)", input_path.display());
            build_native_windows_dll(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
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
            let ext = out.extension().and_then(|e| e.to_str()).unwrap_or("");
            if ext == "so" {
                eprintln!("{green}   Compiling{reset} {} (shared object .so)", input_path.display());
                build_native_shared_object(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
                })
            } else if ext == "dll" {
                eprintln!("{green}   Compiling{reset} {} (Windows DLL)", input_path.display());
                build_native_windows_dll(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release library -> {cyan}{}{reset}", out.display());
                })
            } else {
                eprintln!("{green}   Compiling{reset} {} (native AOT)", input_path.display());
                build_native_executable(&input_path, &out).map(|_| {
                    eprintln!("{green}    Finished{reset} release executable -> {cyan}{}{reset}", out.display());
                    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
                    if let Ok(doc_path) = lang_docs::sync_language_docs_on_compile(root, Some(&input_path)) {
                        eprintln!("{green}    Updated{reset} language docs -> {cyan}{}{reset}", doc_path.display());
                    }
                })
            }
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => {
            if let Some(ext) = input_path.extension().and_then(|e| e.to_str()) {
                if ext == "so" || ext == "dylib" {
                    run_native_shared_library(&input_path)
                } else {
                    if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                        process::exit(code);
                    }
                    {
                        let t_load = std::time::Instant::now();
                        load_module(&input_path).and_then(|m| {
                            let load_ns = t_load.elapsed().as_nanos() as u64;
                            let mut host = StdHostIo;
                            let mut vm = Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf()));
                            vm.set_profile_load_ns(load_ns);
                            vm.run()
                        })
                    }
                }
            } else {
                if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                    process::exit(code);
                }
                {
                    let t_load = std::time::Instant::now();
                    load_module(&input_path).and_then(|m| {
                        let load_ns = t_load.elapsed().as_nanos() as u64;
                        let mut host = StdHostIo;
                        let mut vm = Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf()));
                        vm.set_profile_load_ns(load_ns);
                        vm.run()
                    })
                }
            }
        }
        _ => {
            print_usage();
            process::exit(1);
        }
    };

    if let Err(err) = result {
        eprint!("{}", err.render_rustc_style(Some(&input_path)));
        process::exit(1);
    }
    Ok(())
}

fn load_module(path: &Path) -> Result<CompiledModule, SpadeError> {
    if path.extension().and_then(|e| e.to_str()) == Some("ssbc") {
        let bytes = fs::read(path).map_err(|e| {
            SpadeError::compile(format!("Failed to read '{}': {e}", path.display()), None)
        })?;
        CompiledModule::from_bytes(&bytes)
    } else {
        let src = fs::read_to_string(path).map_err(|e| {
            SpadeError::compile(format!("Failed to read '{}': {e}", path.display()), None)
        })?;
        compile_source(&src)
    }
}

#[cfg(unix)]
fn run_native_shared_library(path: &Path) -> Result<(), SpadeError> {
    use std::ffi::CString;
    let cpath = CString::new(path.to_string_lossy().as_bytes())
        .map_err(|e| SpadeError::runtime(format!("Invalid path string: {e}")))?;

    unsafe extern "C" {
        fn dlopen(filename: *const std::os::raw::c_char, flag: std::os::raw::c_int) -> *mut std::ffi::c_void;
        fn dlsym(handle: *mut std::ffi::c_void, symbol: *const std::os::raw::c_char) -> *mut std::ffi::c_void;
        fn dlclose(handle: *mut std::ffi::c_void) -> std::os::raw::c_int;
        fn dlerror() -> *const std::os::raw::c_char;
    }

    const RTLD_NOW: std::os::raw::c_int = 2;
    unsafe {
        let handle = dlopen(cpath.as_ptr(), RTLD_NOW);
        if handle.is_null() {
            let err_ptr = dlerror();
            let msg = if !err_ptr.is_null() {
                std::ffi::CStr::from_ptr(err_ptr).to_string_lossy().into_owned()
            } else {
                "Unknown dlopen error".to_string()
            };
            return Err(SpadeError::runtime(format!("Failed to load shared library '{}': {msg}", path.display())));
        }
        let sym_name = CString::new("spadescript_entry").unwrap();
        let sym = dlsym(handle, sym_name.as_ptr());
        if sym.is_null() {
            dlclose(handle);
            return Err(SpadeError::runtime(format!("Could not find 'spadescript_entry' in '{}'", path.display())));
        }
        let entry: extern "C" fn() -> std::os::raw::c_int = std::mem::transmute(sym);
        let code = entry();
        dlclose(handle);
        if code != 0 {
            process::exit(code);
        }
    }
    Ok(())
}

#[cfg(not(unix))]
fn run_native_shared_library(path: &Path) -> Result<(), SpadeError> {
    Err(SpadeError::runtime(format!("Running shared library directly is supported on Unix ({})", path.display())))
}
