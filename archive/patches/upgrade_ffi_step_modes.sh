#!/usr/bin/env bash
set -euo pipefail

cd "${1:-$HOME/SpadeScript}"
export PATH="$HOME/.cargo/bin:$PATH"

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
    step_mode: i32,
    step_param: f64,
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
            step_mode: 0,
            step_param: 1.0,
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
pub unsafe extern "C" fn ss_set_step_mode(handle: *mut SsHandle, mode: c_int) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    h.step_mode = mode;
    h.clear_error();
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn ss_set_step_param(handle: *mut SsHandle, param: c_double) -> c_int {
    if handle.is_null() {
        return -1;
    }
    let h = unsafe { &mut *handle };
    h.step_param = param;
    h.clear_error();
    0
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

    match h.step_mode {
        // Mode 0: linear drift/advance by dt
        0 => {
            for v in slice.iter_mut() {
                *v += dt;
            }
        }
        // Mode 1: exponential decay toward 0 using rate = step_param
        1 => {
            let rate = h.step_param.max(0.0);
            let factor = (-rate * dt).exp();
            for v in slice.iter_mut() {
                *v *= factor;
            }
        }
        // Mode 2: harmonic oscillation offset by index and total_time * step_param
        2 => {
            let freq = h.step_param;
            let phase = h.total_time * freq;
            for (i, v) in slice.iter_mut().enumerate() {
                *v += (phase + (i as f64) * 0.25).sin() * dt;
            }
        }
        other => {
            h.set_error(&format!("Unknown step mode: {other}"));
            return -1;
        }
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

python3 - << 'PYEOF'
import array
import ctypes

lib = ctypes.CDLL("./target/release/libspadescript.so")
lib.ss_create.restype = ctypes.c_void_p
lib.ss_destroy.argtypes = [ctypes.c_void_p]
lib.ss_set_step_mode.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.ss_set_step_mode.restype = ctypes.c_int
lib.ss_set_step_param.argtypes = [ctypes.c_void_p, ctypes.c_double]
lib.ss_set_step_param.restype = ctypes.c_int
lib.ss_step_f64_buffer.argtypes = [
    ctypes.c_void_p,
    ctypes.c_double,
    ctypes.POINTER(ctypes.c_double),
    ctypes.c_size_t,
]
lib.ss_step_f64_buffer.restype = ctypes.c_int
lib.ss_last_error.argtypes = [ctypes.c_void_p]
lib.ss_last_error.restype = ctypes.c_char_p

h = lib.ss_create()
buf = array.array("d", [10.0, 20.0, 30.0, 40.0])
ptr = ctypes.cast(buf.buffer_info()[0], ctypes.POINTER(ctypes.c_double))

lib.ss_set_step_mode(h, 0)
lib.ss_step_f64_buffer(h, 1.0, ptr, len(buf))
print("mode 0 (linear +dt):", list(buf))

lib.ss_set_step_mode(h, 1)
lib.ss_set_step_param(h, 0.5)
lib.ss_step_f64_buffer(h, 1.0, ptr, len(buf))
print("mode 1 (decay):", [round(x, 4) for x in buf])

lib.ss_set_step_mode(h, 2)
lib.ss_set_step_param(h, 2.0)
lib.ss_step_f64_buffer(h, 0.1, ptr, len(buf))
print("mode 2 (wave):", [round(x, 4) for x in buf])

lib.ss_destroy(h)
PYEOF
