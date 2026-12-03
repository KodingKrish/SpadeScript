#!/usr/bin/env python3
"""
SetupRustcColorsAndDist.py — Adds rustc-styled colored diagnostics to SpadeScript
and packages the portable standalone distribution (libraries/ + tools/).
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_colors"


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
    shutil.copytree(ROOT / "src", BACKUP / "src")
    if (ROOT / "tests").is_dir():
        shutil.copytree(ROOT / "tests", BACKUP / "tests")


def restore() -> None:
    for rel in ("src", "tests"):
        d = ROOT / rel
        s = BACKUP / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


# ---------------------------------------------------------------------------
# 1. Update src/span.rs with Rustc-like diagnostic renderer
# ---------------------------------------------------------------------------
SPAN_RS = r"""use std::fmt;
use std::fs;
use std::io::IsTerminal;
use std::path::Path;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Span {
    pub line: usize,
    pub col: usize,
    pub offset: usize,
    pub len: usize,
}

impl Span {
    pub fn new(line: usize, col: usize, offset: usize, len: usize) -> Self {
        Self { line, col, offset, len }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ErrorKind {
    Lex,
    Parse,
    Compile,
    Runtime,
}

impl ErrorKind {
    pub fn code(&self) -> &'static str {
        match self {
            ErrorKind::Lex => "E0001",
            ErrorKind::Parse => "E0002",
            ErrorKind::Compile => "E0003",
            ErrorKind::Runtime => "E0004",
        }
    }
}

impl fmt::Display for ErrorKind {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ErrorKind::Lex => write!(f, "LexError"),
            ErrorKind::Parse => write!(f, "ParseError"),
            ErrorKind::Compile => write!(f, "CompileError"),
            ErrorKind::Runtime => write!(f, "RuntimeError"),
        }
    }
}

#[derive(Debug, Clone)]
pub struct SpadeError {
    pub kind: ErrorKind,
    pub message: String,
    pub span: Option<Span>,
}

impl SpadeError {
    pub fn new(kind: ErrorKind, message: impl Into<String>, span: Option<Span>) -> Self {
        Self { kind, message: message.into(), span }
    }
    pub fn lex(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Lex, message, Some(span)) }
    pub fn parse(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Parse, message, Some(span)) }
    pub fn compile(message: impl Into<String>, span: Option<Span>) -> Self { Self::new(ErrorKind::Compile, message, span) }
    pub fn runtime(message: impl Into<String>) -> Self { Self::new(ErrorKind::Runtime, message, None) }
    pub fn runtime_at(message: impl Into<String>, span: Span) -> Self { Self::new(ErrorKind::Runtime, message, Some(span)) }

    pub fn render_rustc_style(&self, source_path: Option<&Path>) -> String {
        let use_color = should_use_color();
        let (red_b, bold, blue_b, reset) = if use_color {
            ("\x1b[1;31m", "\x1b[1m", "\x1b[1;34m", "\x1b[0m")
        } else {
            ("", "", "", "")
        };

        let mut out = String::new();
        out.push_str(&format!(
            "{red_b}error[{code}]{reset}{bold}: {msg}{reset}\n",
            code = self.kind.code(),
            msg = self.message
        ));

        let Some(span) = self.span else {
            return out;
        };

        let file_display = source_path.and_then(|p| p.to_str()).unwrap_or("<input>");

        out.push_str(&format!(
            "  {blue_b}-->{reset} {file}:{line}:{col}\n",
            file = file_display,
            line = span.line,
            col = span.col
        ));

        let file_contents = source_path.and_then(|p| fs::read_to_string(p).ok());
        if let Some(src) = file_contents {
            if let Some(line_text) = src.lines().nth(span.line.saturating_sub(1)) {
                let gutter_pad = format!("{}", span.line).len().max(2);
                let gutter_empty = " ".repeat(gutter_pad);

                out.push_str(&format!("{blue_b}{gutter_empty} |{reset}\n"));
                out.push_str(&format!(
                    "{blue_b}{line:>pad$} |{reset} {text}\n",
                    line = span.line,
                    pad = gutter_pad,
                    text = line_text
                ));

                let col_offset = span.col.saturating_sub(1);
                let underline_len = span.len.max(1);
                let pointer = "^".repeat(underline_len);

                out.push_str(&format!(
                    "{blue_b}{gutter_empty} |{reset} {indent}{red_b}{pointer}{reset}\n",
                    indent = " ".repeat(col_offset)
                ));
            }
        } else {
            out.push_str(&format!("{blue_b}   |{reset}\n"));
        }

        out
    }
}

fn should_use_color() -> bool {
    if std::env::var("NO_COLOR").is_ok() {
        return false;
    }
    if std::env::var("CLICOLOR_FORCE").as_deref() == Ok("1") {
        return true;
    }
    std::io::stderr().is_terminal()
}

impl fmt::Display for SpadeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.span {
            Some(s) => write!(f, "{} at {}:{}: {}", self.kind, s.line, s.col, self.message),
            None => write!(f, "{}: {}", self.kind, self.message),
        }
    }
}

impl std::error::Error for SpadeError {}
"""


# ---------------------------------------------------------------------------
# 2. Update src/main.rs with Cargo-like colored banners
# ---------------------------------------------------------------------------
MAIN_RS = r"""use spadescript::bytecode::CompiledModule;
use spadescript::codegen_c::{build_native_executable, compile_to_c};
use spadescript::span::SpadeError;
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::io::IsTerminal;
use std::path::{Path, PathBuf};
use std::process::{self, Command};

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

fn fnv1a_64(data: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf29ce484222325;
    for &b in data { h ^= b as u64; h = h.wrapping_mul(0x100000001b3); }
    h
}

fn try_auto_native_run(input_path: &Path) -> Option<i32> {
    if input_path.extension().and_then(|e| e.to_str()) == Some("ssbc") { return None; }
    let src = fs::read_to_string(input_path).ok()?;
    if src.contains("lock ") || src.contains("file[") { return None; }
    let abs = fs::canonicalize(input_path).unwrap_or_else(|_| input_path.to_path_buf());
    let key = format!("{:016x}_{:016x}", fnv1a_64(src.as_bytes()), fnv1a_64(abs.to_string_lossy().as_bytes()));
    let cache_dir = env::temp_dir().join("spadescript_cache");
    let _ = fs::create_dir_all(&cache_dir);
    let bin = cache_dir.join(if cfg!(windows) { format!("ss_{key}.exe") } else { format!("ss_{key}") });
    if !bin.is_file() {
        if compile_source(&src).is_err() { return None; }
        if build_native_executable(input_path, &bin).is_err() { return None; }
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
        "check" => {
            let src = fs::read_to_string(&input_path).map_err(|e| {
                SpadeError::compile(format!("Failed to read '{}': {e}", input_path.display()), None)
            })?;
            match compile_source(&src) {
                Ok(_) => {
                    if json_flag {
                        println!("{{\"ok\":true}}");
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
            eprintln!("{green}   Compiling{reset} {} (native AOT)", input_path.display());
            build_native_executable(&input_path, &out).map(|_| {
                eprintln!("{green}    Finished{reset} release executable -> {cyan}{}{reset}", out.display());
            })
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => {
            if !force_vm && let Some(code) = try_auto_native_run(&input_path) {
                process::exit(code);
            }
            load_module(&input_path).and_then(|m| {
                let mut host = StdHostIo;
                Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
            })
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
"""


# ---------------------------------------------------------------------------
# 3. Patch src/codegen_c.rs: compiler discovery & path resolution
# ---------------------------------------------------------------------------
def patch_codegen_c() -> None:
    cp = ROOT / "src" / "codegen_c.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # Add <exe_dir>/libraries/ to cands if missing
    old_cands = (
        '                let raw = PathBuf::from(module);\n'
        '                cands.push(raw.with_extension("ss"));\n'
        '                cands.push(raw);'
    )
    new_cands = (
        '                let raw = PathBuf::from(module);\n'
        '                cands.push(raw.with_extension("ss"));\n'
        '                cands.push(raw);\n'
        '                if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {\n'
        '                    let lib_dir = exe_dir.join("libraries");\n'
        '                    let lp = lib_dir.join(module);\n'
        '                    cands.push(lp.with_extension("ss"));\n'
        '                    cands.push(lp);\n'
        '                    let dotted = lib_dir.join(module.replace(".", "/"));\n'
        '                    cands.push(dotted.with_extension("ss"));\n'
        '                    cands.push(dotted);\n'
        '                }'
    )
    if 'let lib_dir = exe_dir.join("libraries");' not in txt and old_cands in txt:
        txt = txt.replace(old_cands, new_cands, 1)

    # Replace whole build_native_executable with robust portable version
    pat_build = re.compile(r'pub fn build_native_executable\(.*?\n\}\n', re.DOTALL)
    new_build = r"""pub fn build_native_executable(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    let c_tmp = std::env::temp_dir().join(format!("spadescript_aot_{}.c", std::process::id()));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    if !is_tcc {
        cmd.args(["-O3", "-std=c11", "-Wno-unused-function", "-Wno-unused-variable", "-Wno-unused-but-set-variable"]);
    }
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    if !cfg!(windows) {
        cmd.arg("-lm");
    }
    let status = cmd.status().map_err(|e| SpadeError::compile(format!("Failed to invoke C compiler '{cc}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("C compiler '{cc}' failed with status {status}"), None));
    }
    Ok(())
}

fn find_c_compiler() -> String {
    if let Ok(cc) = std::env::var("CC") && !cc.is_empty() { return cc; }
    if let Ok(exe) = std::env::current_exe() && let Some(dir) = exe.parent() {
        let tools = dir.join("tools");
        let candidates = [
            tools.join("tcc").join("tcc.exe"),
            tools.join("tcc").join("tcc"),
            tools.join("mingw").join("bin").join("gcc.exe"),
            tools.join("gcc").join("bin").join("gcc.exe"),
            tools.join("gcc"),
        ];
        for c in candidates {
            if c.is_file() { return c.to_string_lossy().into_owned(); }
        }
    }
    if cfg!(windows) { "gcc".to_string() } else { "cc".to_string() }
}
"""
    txt = pat_build.sub(new_build, txt, count=1)
    cp.write_text(txt, encoding="utf-8")


# ---------------------------------------------------------------------------
# 4. Patch src/vm.rs: libraries/ resolution relative to executable
# ---------------------------------------------------------------------------
def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if 'join("libraries")' in txt:
        return

    old_cands = (
        '        let raw = PathBuf::from(module_name);\n'
        '        candidates.push(raw.with_extension("ss"));\n'
        '        candidates.push(raw);'
    )
    new_cands = (
        '        let raw = PathBuf::from(module_name);\n'
        '        candidates.push(raw.with_extension("ss"));\n'
        '        candidates.push(raw);\n'
        '        if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {\n'
        '            let lib_dir = exe_dir.join("libraries");\n'
        '            let p = lib_dir.join(module_name);\n'
        '            candidates.push(p.with_extension("ss"));\n'
        '            candidates.push(p);\n'
        '            let dotted = lib_dir.join(module_name.replace(".", "/"));\n'
        '            candidates.push(dotted.with_extension("ss"));\n'
        '            candidates.push(dotted);\n'
        '        }'
    )
    if old_cands in txt:
        txt = txt.replace(old_cands, new_cands, 1)
        vp.write_text(txt, encoding="utf-8")


# ---------------------------------------------------------------------------
# 5. Populate portable directory bundle
# ---------------------------------------------------------------------------
def populate_bundle(dist_dir: Path, bin_src: Path, exe_name: str) -> None:
    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    libs = dist_dir / "libraries"
    tools = dist_dir / "tools"
    libs.mkdir(parents=True)
    tools.mkdir(parents=True)

    target_bin = dist_dir / exe_name
    shutil.copy2(bin_src, target_bin)
    if not exe_name.endswith(".exe"):
        os.chmod(target_bin, 0o755)

    (libs / "std_vec2.ss").write_text(
        "// Standard 2D Vector library inside libraries/\n"
        "global define vec2_add[x1, y1, x2, y2] {\n"
        "    return[[x1 + x2, y1 + y2]];\n"
        "};\n"
        "global define vec2_len2[x, y] {\n"
        "    return[x * x + y * y];\n"
        "};\n",
        encoding="utf-8",
    )
    (libs / "std_colors.ss").write_text(
        "// Standard colors dictionary inside libraries/\n"
        'global var COLORS[dic] = [{"red": "#FF0000", "green": "#00FF00", "blue": "#0000FF", "white": "#FFFFFF"}];\n',
        encoding="utf-8",
    )
    (libs / "README.txt").write_text(
        "Drop any .ss library file in this folder.\n"
        "Any SpadeScript program can import it using:\n"
        '  get "std_vec2";\n',
        encoding="utf-8",
    )
    (tools / "README.txt").write_text(
        "Optional portable C compiler folder.\n"
        "To make `spadescript build` generate native executables without installing a\n"
        "system compiler, place TinyCC or MinGW here:\n"
        "  tools/tcc/tcc.exe        (Windows portable TinyCC)\n"
        "  tools/tcc/tcc            (Linux portable TinyCC)\n",
        encoding="utf-8",
    )
    if (ROOT / "examples" / "hello.ss").is_file():
        shutil.copy2(ROOT / "examples" / "hello.ss", dist_dir / "hello.ss")


def build_windows_exe(env: dict[str, str], cargo: str) -> Path:
    print("\n[Cross-Compile Windows] Checking mingw-w64 toolchain...")
    if shutil.which("x86_64-w64-mingw32-gcc", path=env.get("PATH")) is None:
        if shutil.which("apt-get"):
            sudo = ["sudo"] if os.geteuid() != 0 and shutil.which("sudo") else []
            subprocess.run(sudo + ["apt-get", "update"], env=env, check=True)
            subprocess.run(sudo + ["apt-get", "install", "-y", "gcc-mingw-w64-x86-64"], env=env, check=True)
        else:
            raise RuntimeError("x86_64-w64-mingw32-gcc not found; install mingw-w64.")
    rustup = shutil.which("rustup", path=env.get("PATH"))
    if rustup:
        subprocess.run([rustup, "target", "add", "x86_64-pc-windows-gnu"], env=env, check=True)
    subprocess.run([cargo, "build", "--release", "--target", "x86_64-pc-windows-gnu"], cwd=ROOT, env=env, check=True)
    win_exe = ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.exe"
    strip_bin = shutil.which("x86_64-w64-mingw32-strip")
    if strip_bin:
        subprocess.run([strip_bin, str(win_exe)], check=False)
    return win_exe


def verify_bundle(dist_dir: Path, exe_name: str) -> None:
    exe = dist_dir / exe_name
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        s = t / "test_lib.ss"
        s.write_text('get "std_vec2";\nwrite[vec2_add[1, 2, 3, 4]];\n', encoding="utf-8")
        p = subprocess.run([str(exe), "run", str(s)], cwd=t, text=True, capture_output=True, check=True)
        assert p.stdout.strip() == "[4, 6]", f"Bundle verification failed: {p.stdout!r}"
    print(f"  [OK] Portable bundle at {dist_dir} verified.")


def main() -> int:
    ap = argparse.ArgumentParser(description="Apply Rustc colored diagnostics and package 1-exe bundle")
    ap.add_argument("--windows", action="store_true", help="Cross-compile Windows x86_64 spadescript.exe")
    args = ap.parse_args()

    env = cargo_env()
    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

    backup()
    try:
        print("[1/4] Updating src/span.rs with Rustc-styled colored diagnostics...")
        (ROOT / "src" / "span.rs").write_text(SPAN_RS.lstrip("\n"), encoding="utf-8")

        print("[2/4] Updating src/main.rs with Cargo-like colored banners...")
        (ROOT / "src" / "main.rs").write_text(MAIN_RS.lstrip("\n"), encoding="utf-8")

        print("[3/4] Patching compiler and VM for libraries/ and tools/ discovery...")
        patch_codegen_c()
        patch_vm()

        print("[4/4] Compiling and running tests...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        lin_bin = ROOT / "target" / "release" / "spadescript"
        strip = shutil.which("strip")
        if strip:
            subprocess.run([strip, str(lin_bin)], check=False)
        dist_lin = ROOT / "dist" / "linux"
        populate_bundle(dist_lin, lin_bin, "spadescript")
        verify_bundle(dist_lin, "spadescript")

        if args.windows:
            win_bin = build_windows_exe(env, cargo)
            dist_win = ROOT / "dist" / "windows"
            populate_bundle(dist_win, win_bin, "spadescript.exe")
            print(f"  [OK] Windows portable bundle ready at: {dist_win}")

        print("\n=== LIVE PREVIEW: RUSTC-STYLED DIAGNOSTICS ===")
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".ss", delete=False) as tf:
            tf.write('var name = ["Spade"];\nvar num = [1 + * 2];\nwrite[num];\n')
            temp_path = tf.name
        try:
            res = subprocess.run([str(lin_bin), "check", temp_path], capture_output=True, text=True)
            print(res.stderr)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)

        print("=== UPGRADE COMPLETE ===")
        print(f"Linux bundle   : {dist_lin}")
        if args.windows:
            print(f"Windows bundle : {ROOT / 'dist' / 'windows'}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Upgrade failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
