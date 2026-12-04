#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"
export PATH="$HOME/.cargo/bin:$PATH"

rm -f changed "else:" EOF fix_all.py patcher_patcher.py "re.DOTALL," if   $'r(fn invoke_fn_slice\(&mut self, fn_idx: usize, args: &[Value]\) -> Result<(), SpadeError> \{.*?let )mut (scope = self\.take_scope\(None\);),'

mkdir -p src

cat << 'EOF' > Cargo.toml
[package]
name = "spadescript"
version = "0.1.0"
edition = "2024"
rust-version = "1.85"
description = "Tokenizer, Bytecode Compiler, and Virtual Machine for SpadeScript"

[lib]
name = "spadescript"
crate-type = ["rlib", "cdylib"]
path = "src/lib.rs"

[[bin]]
name = "spadescript"
path = "src/main.rs"
EOF

cat << 'EOF' > src/lib.rs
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
EOF

cat << 'EOF' > src/ffi.rs
use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_double, c_int};
use std::path::PathBuf;
use std::ptr;

use crate::bytecode::CompiledModule;
use crate::codegen_c::compile_to_c;
use crate::vm::{BufferHostIo, Vm};
use crate::{compile_source, run_source_captured};

pub struct SsHandle {
    last_error: CString,
    last_output: CString,
    module: Option<CompiledModule>,
    base_dir: Option<PathBuf>,
    tick_count: u64,
    total_time: f64,
}

impl SsHandle {
    fn new() -> Self {
        Self {
            last_error: CString::new("").unwrap(),
            last_output: CString::new("").unwrap(),
            module: None,
            base_dir: None,
            tick_count: 0,
            total_time: 0.0,
        }
    }

    fn set_error(&mut self, msg: &str) {
        let clean = msg.replace('\0', " ");
        self.last_error = CString::new(clean).unwrap_or_else(|_| CString::new("FFI error").unwrap());
    }

    fn clear_error(&mut self) {
        self.last_error = CString::new("").unwrap();
    }

    fn set_output(&mut self, out: &str) {
        let clean = out.replace('\0', " ");
        self.last_output = CString::new(clean).unwrap_or_else(|_| CString::new("").unwrap());
    }
}

unsafe fn read_cstr<'a>(ptr: *const c_char) -> Result<&'a str, &'static str> {
    if ptr.is_null() {
        return Err("Null string pointer passed to SpadeScript FFI");
    }
    let cstr = unsafe { CStr::from_ptr(ptr) };
    cstr.to_str()
        .map_err(|_| "Invalid UTF-8 passed to SpadeScript FFI")
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_create() -> *mut SsHandle {
    Box::into_raw(Box::new(SsHandle::new()))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_destroy(handle: *mut SsHandle) {
    if handle.is_null() {
        return;
    }
    unsafe {
        drop(Box::from_raw(handle));
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_last_error(handle: *const SsHandle) -> *const c_char {
    if handle.is_null() {
        return c"".as_ptr() as *const c_char;
    }
    unsafe { (*handle).last_error.as_ptr() }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_last_output(handle: *const SsHandle) -> *const c_char {
    if handle.is_null() {
        return c"".as_ptr() as *const c_char;
    }
    unsafe { (*handle).last_output.as_ptr() }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_set_base_dir(handle: *mut SsHandle, dir: *const c_char) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    if dir.is_null() {
        h.base_dir = None;
        h.clear_error();
        return 0;
    }
    match unsafe { read_cstr(dir) } {
        Ok(s) => {
            h.base_dir = if s.is_empty() { None } else { Some(PathBuf::from(s)) };
            h.clear_error();
            0
        }
        Err(e) => {
            h.set_error(e);
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_load_source(handle: *mut SsHandle, src: *const c_char) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    let code = match unsafe { read_cstr(src) } {
        Ok(s) => s,
        Err(e) => {
            h.set_error(e);
            return -1;
        }
    };
    match compile_source(code) {
        Ok(m) => {
            h.module = Some(m);
            h.clear_error();
            0
        }
        Err(err) => {
            h.set_error(&err.to_string());
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_load_ssbc(handle: *mut SsHandle, bytes: *const u8, len: usize) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    if bytes.is_null() || len == 0 {
        h.set_error("Empty or null .ssbc buffer");
        return -1;
    }
    let slice = unsafe { std::slice::from_raw_parts(bytes, len) };
    match CompiledModule::from_bytes(slice) {
        Ok(m) => {
            h.module = Some(m);
            h.clear_error();
            0
        }
        Err(err) => {
            h.set_error(&err.to_string());
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_run_loaded(handle: *mut SsHandle) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    let module = match h.module.clone() {
        Some(m) => m,
        None => {
            h.set_error("No compiled module loaded");
            return -1;
        }
    };
    let mut host = BufferHostIo::new(Vec::new());
    let base = h.base_dir.clone();
    match Vm::new(module, &mut host, base).run() {
        Ok(()) => {
            h.set_output(&host.output.join("\n"));
            h.clear_error();
            0
        }
        Err(err) => {
            h.set_error(&err.to_string());
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_eval_captured(handle: *mut SsHandle, src: *const c_char) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    let code = match unsafe { read_cstr(src) } {
        Ok(s) => s,
        Err(e) => {
            h.set_error(e);
            return -1;
        }
    };
    let base = h.base_dir.clone();
    match run_source_captured(code, Vec::new(), base) {
        Ok(host) => {
            h.set_output(&host.output.join("\n"));
            h.clear_error();
            0
        }
        Err(err) => {
            h.set_error(&err.to_string());
            -1
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_emit_c_alloc(handle: *mut SsHandle, src: *const c_char) -> *mut c_char {
    if handle.is_null() {
        return ptr::null_mut();
    }
    let h = unsafe { &mut *handle };
    let code = match unsafe { read_cstr(src) } {
        Ok(s) => s,
        Err(e) => {
            h.set_error(e);
            return ptr::null_mut();
        }
    };
    match compile_to_c(code, h.base_dir.as_deref()) {
        Ok(c_code) => {
            let clean = c_code.replace('\0', "");
            match CString::new(clean) {
                Ok(cs) => {
                    h.clear_error();
                    cs.into_raw()
                }
                Err(_) => {
                    h.set_error("Failed to create CString from generated C");
                    ptr::null_mut()
                }
            }
        }
        Err(err) => {
            h.set_error(&err.to_string());
            ptr::null_mut()
        }
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_free_c_string(s: *mut c_char) {
    if s.is_null() {
        return;
    }
    unsafe {
        drop(CString::from_raw(s));
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_step_f64_buffer(
    handle: *mut SsHandle,
    dt: c_double,
    buf: *mut c_double,
    len: usize,
) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    if buf.is_null() || len == 0 {
        h.set_error("Invalid buffer pointer or length");
        return -1;
    }
    let slice = unsafe { std::slice::from_raw_parts_mut(buf, len) };
    h.tick_count += 1;
    h.total_time += dt;
    for v in slice.iter_mut() {
        *v += dt;
    }
    h.clear_error();
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_tick_count(handle: *const SsHandle) -> u64 {
    if handle.is_null() {
        return 0;
    }
    unsafe { (*handle).tick_count }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_total_time(handle: *const SsHandle) -> c_double {
    if handle.is_null() {
        return 0.0;
    }
    unsafe { (*handle).total_time }
}
EOF

cargo build --release
ls -la target/release/libspadescript.* target/release/spadescript

python3 - << 'PYEOF'
import array
import ctypes

lib = ctypes.CDLL("./target/release/libspadescript.so")
lib.ss_create.restype = ctypes.c_void_p
lib.ss_destroy.argtypes = [ctypes.c_void_p]
lib.ss_eval_captured.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
lib.ss_eval_captured.restype = ctypes.c_int
lib.ss_last_output.argtypes = [ctypes.c_void_p]
lib.ss_last_output.restype = ctypes.c_char_p
lib.ss_last_error.argtypes = [ctypes.c_void_p]
lib.ss_last_error.restype = ctypes.c_char_p
lib.ss_step_f64_buffer.argtypes = [
    ctypes.c_void_p,
    ctypes.c_double,
    ctypes.POINTER(ctypes.c_double),
    ctypes.c_size_t,
]
lib.ss_step_f64_buffer.restype = ctypes.c_int

h = lib.ss_create()
rc = lib.ss_eval_captured(h, b"write[2 + 3]")
print("rc:", rc, "out:", lib.ss_last_output(h), "err:", lib.ss_last_error(h))

buf = array.array("d", [1.0, 2.0, 3.0, 4.0])
ptr = ctypes.cast(buf.buffer_info()[0], ctypes.POINTER(ctypes.c_double))
lib.ss_step_f64_buffer(h, 0.5, ptr, len(buf))
print("stepped buf:", list(buf))
lib.ss_destroy(h)
PYEOF
