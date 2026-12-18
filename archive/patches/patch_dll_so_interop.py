#!/usr/bin/env python3
"""
patch_dll_so_interop.py — Enables full bidirectional .so / .dll interoperability:
  Part A: Compiled SpadeScript .so / .dll files export `public` / `[Export]`
          functions (`ss_cval_<fn>`, `ss_fn_<fn>`, `spadescript_call`) and
          auto-generate a standalone companion `.h` header for external DLLs.
  Part B: `src/native_plugin.rs` + `load_lib[...]` lets SpadeScript scripts
          dynamically load and call external `.so` and `.dll` files.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "vm.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_interop"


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
    for rel in ("src", "include", "tests"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)


def restore() -> None:
    for rel in ("src", "include", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


# ---------------------------------------------------------------------------
# 1. src/native_plugin.rs — Cross-platform .so / .dll loader for SpadeScript
# ---------------------------------------------------------------------------
NATIVE_PLUGIN_RS = r'''//! Cross-platform `.so` / `.dll` dynamic library loader for SpadeScript.
//! Allows `.ss` scripts to load and call both SpadeScript-compiled shared
//! libraries and arbitrary third-party C/C++/Rust `.so` / `.dll` plugins.

use crate::ffi::{SpadeCTag, SpadeCUnion, SpadeCValue};
use crate::span::SpadeError;
use crate::stdlib::BuiltinKind;
use crate::vm::{ListData, MethodTarget, NamespaceData, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::{CStr, CString, c_char, c_void};
use std::rc::Rc;
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::{Mutex, OnceLock};

#[cfg(unix)]
unsafe extern "C" {
    fn dlopen(filename: *const c_char, flag: std::os::raw::c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
    fn dlclose(handle: *mut c_void) -> std::os::raw::c_int;
    fn dlerror() -> *const c_char;
}

#[cfg(windows)]
unsafe extern "system" {
    fn LoadLibraryA(lpLibFileName: *const c_char) -> *mut c_void;
    fn GetProcAddress(hModule: *mut c_void, lpProcName: *const c_char) -> *mut c_void;
    fn FreeLibrary(hLibModule: *mut c_void) -> i32;
}

struct LoadedLib {
    handle: usize,
    path: String,
}

static NEXT_LIB_ID: AtomicI64 = AtomicI64::new(1);
static LIB_TABLE: OnceLock<Mutex<HashMap<i64, LoadedLib>>> = OnceLock::new();

fn lib_table() -> &'static Mutex<HashMap<i64, LoadedLib>> {
    LIB_TABLE.get_or_init(|| Mutex::new(HashMap::new()))
}

unsafe fn open_raw(path: &str) -> Result<usize, SpadeError> {
    let cpath = CString::new(path)
        .map_err(|e| SpadeError::runtime(format!("Invalid library path '{path}': {e}")))?;
    #[cfg(unix)]
    unsafe {
        let h = dlopen(cpath.as_ptr(), 2); // RTLD_NOW | RTLD_LOCAL
        if h.is_null() {
            let ep = dlerror();
            let msg = if !ep.is_null() {
                CStr::from_ptr(ep).to_string_lossy().into_owned()
            } else {
                "Unknown dlopen error".into()
            };
            return Err(SpadeError::runtime(format!("Failed to load '{path}': {msg}")));
        }
        Ok(h as usize)
    }
    #[cfg(windows)]
    unsafe {
        let h = LoadLibraryA(cpath.as_ptr());
        if h.is_null() {
            return Err(SpadeError::runtime(format!("LoadLibraryA failed for '{path}'")));
        }
        Ok(h as usize)
    }
}

unsafe fn sym_raw(handle: usize, name: &str) -> Option<*mut c_void> {
    let cname = CString::new(name).ok()?;
    #[cfg(unix)]
    unsafe {
        let p = dlsym(handle as *mut c_void, cname.as_ptr());
        if p.is_null() { None } else { Some(p) }
    }
    #[cfg(windows)]
    unsafe {
        let p = GetProcAddress(handle as *mut c_void, cname.as_ptr());
        if p.is_null() { None } else { Some(p) }
    }
}

unsafe fn close_raw(handle: usize) {
    #[cfg(unix)]
    unsafe {
        let _ = dlclose(handle as *mut c_void);
    }
    #[cfg(windows)]
    unsafe {
        let _ = FreeLibrary(handle as *mut c_void);
    }
}

pub fn load_library(path: &str) -> Result<Value, SpadeError> {
    let handle = unsafe { open_raw(path)? };
    let id = NEXT_LIB_ID.fetch_add(1, Ordering::Relaxed);
    lib_table()
        .lock()
        .unwrap()
        .insert(id, LoadedLib { handle, path: path.to_string() });

    let id_val = Value::Int(id);
    let members = HashMap::from([
        ("__plugin_lib_id".into(), id_val.clone()),
        ("path".into(), Value::Str(Rc::new(path.to_string()))),
        ("run".into(), Value::BoundMethod(Rc::new((id_val.clone(), MethodTarget::Builtin(BuiltinKind::Custom("plugin.run")))))),
        ("call".into(), Value::BoundMethod(Rc::new((id_val.clone(), MethodTarget::Builtin(BuiltinKind::Custom("plugin.call")))))),
        ("call_c".into(), Value::BoundMethod(Rc::new((id_val.clone(), MethodTarget::Builtin(BuiltinKind::Custom("plugin.call_c")))))),
        ("close".into(), Value::BoundMethod(Rc::new((id_val, MethodTarget::Builtin(BuiltinKind::Custom("plugin.close")))))),
    ]);

    Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData {
        members,
        callable_func: None,
        callable_method: None,
    }))))
}

pub fn close_library(id: i64) -> Result<Value, SpadeError> {
    if let Some(lib) = lib_table().lock().unwrap().remove(&id) {
        unsafe { close_raw(lib.handle); }
        Ok(Value::Bool(true))
    } else {
        Ok(Value::Bool(false))
    }
}

pub fn run_library_entry(id: i64) -> Result<Value, SpadeError> {
    let (handle, path) = {
        let g = lib_table().lock().unwrap();
        let l = g.get(&id).ok_or_else(|| SpadeError::runtime("Native library is already closed"))?;
        (l.handle, l.path.clone())
    };
    unsafe {
        if let Some(sym) = sym_raw(handle, "spadescript_entry").or_else(|| sym_raw(handle, "main")) {
            let f: extern "C" fn() -> std::os::raw::c_int = std::mem::transmute(sym);
            Ok(Value::Int(f() as i64))
        } else {
            Err(SpadeError::runtime(format!("No 'spadescript_entry' or 'main' found in '{path}'")))
        }
    }
}

fn values_to_cvals(args: &[Value]) -> (Vec<SpadeCValue>, Vec<CString>) {
    let mut keep_strs = Vec::new();
    let mut out = Vec::with_capacity(args.len());
    for a in args {
        let cv = match a {
            Value::Null => SpadeCValue::default(),
            Value::Int(i) => SpadeCValue { tag: SpadeCTag::Int as u8, val: SpadeCUnion { i: *i } },
            Value::Float(f) => SpadeCValue { tag: SpadeCTag::Float as u8, val: SpadeCUnion { f: *f } },
            Value::Bool(b) => SpadeCValue { tag: SpadeCTag::Bool as u8, val: SpadeCUnion { b: *b } },
            Value::Str(s) => {
                let cs = CString::new(s.replace('\0', "")).unwrap_or_default();
                let ptr = cs.as_ptr();
                keep_strs.push(cs);
                SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
            }
            Value::List(l) => {
                let ld = l.borrow();
                if ld.len() == 2 {
                    let x = match ld.get_checked(0) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                    let y = match ld.get_checked(1) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                    SpadeCValue { tag: SpadeCTag::Vec2 as u8, val: SpadeCUnion { vec: [x, y, 0.0] } }
                } else if ld.len() == 3 {
                    let x = match ld.get_checked(0) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                    let y = match ld.get_checked(1) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                    let z = match ld.get_checked(2) { Ok(Value::Float(f)) => f, Ok(Value::Int(i)) => i as f64, _ => 0.0 };
                    SpadeCValue { tag: SpadeCTag::Vec3 as u8, val: SpadeCUnion { vec: [x, y, z] } }
                } else {
                    let cs = CString::new(a.to_spade_string().replace('\0', "")).unwrap_or_default();
                    let ptr = cs.as_ptr();
                    keep_strs.push(cs);
                    SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                }
            }
            other => {
                let cs = CString::new(other.to_spade_string().replace('\0', "")).unwrap_or_default();
                let ptr = cs.as_ptr();
                keep_strs.push(cs);
                SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
            }
        };
        out.push(cv);
    }
    (out, keep_strs)
}

unsafe fn cval_to_value(cv: SpadeCValue) -> Value {
    unsafe {
        match cv.tag {
            1 => Value::Int(cv.val.i),
            2 => Value::Float(cv.val.f),
            3 => Value::Bool(cv.val.b),
            4 => {
                if cv.val.s.is_null() {
                    Value::Str(Rc::new(String::new()))
                } else {
                    Value::Str(Rc::new(CStr::from_ptr(cv.val.s).to_string_lossy().into_owned()))
                }
            }
            5 => Value::List(Rc::new(RefCell::new(ListData::Mixed(vec![
                Value::Float(cv.val.vec[0]),
                Value::Float(cv.val.vec[1]),
            ])))),
            6 => Value::List(Rc::new(RefCell::new(ListData::Mixed(vec![
                Value::Float(cv.val.vec[0]),
                Value::Float(cv.val.vec[1]),
                Value::Float(cv.val.vec[2]),
            ])))),
            7 => Value::Int(cv.val.handle as i64),
            _ => Value::Null,
        }
    }
}

pub fn call_library_cval(id: i64, fn_name: &str, args: &[Value]) -> Result<Value, SpadeError> {
    let (handle, path) = {
        let g = lib_table().lock().unwrap();
        let l = g.get(&id).ok_or_else(|| SpadeError::runtime("Native library is already closed"))?;
        (l.handle, l.path.clone())
    };
    let (cargs, _keep) = values_to_cvals(args);
    let ptr = if cargs.is_empty() { std::ptr::null() } else { cargs.as_ptr() };
    let argc = cargs.len();

    unsafe {
        let sym_direct = format!("ss_cval_{fn_name}");
        if let Some(sym) = sym_raw(handle, &sym_direct).or_else(|| sym_raw(handle, fn_name)) {
            let f: extern "C" fn(*const SpadeCValue, usize) -> SpadeCValue = std::mem::transmute(sym);
            return Ok(cval_to_value(f(ptr, argc)));
        }
        if let Some(disp) = sym_raw(handle, "spadescript_call") {
            let f: extern "C" fn(*const c_char, *const SpadeCValue, usize) -> SpadeCValue = std::mem::transmute(disp);
            let cname = CString::new(fn_name).map_err(|_| SpadeError::runtime("Invalid function name"))?;
            return Ok(cval_to_value(f(cname.as_ptr(), ptr, argc)));
        }
    }
    Err(SpadeError::runtime(format!("Exported function '{fn_name}' not found in '{path}'")))
}

/// Calls a raw standard C function in an external `.so`/`.dll` (up to 4 args).
/// `ret_ty`: `"i64"`, `"f64"`, `"bool"`, `"str"`, `"void"`
pub fn call_library_raw_c(
    id: i64,
    fn_name: &str,
    ret_ty: &str,
    args: &[Value],
) -> Result<Value, SpadeError> {
    let (handle, path) = {
        let g = lib_table().lock().unwrap();
        let l = g.get(&id).ok_or_else(|| SpadeError::runtime("Native library is already closed"))?;
        (l.handle, l.path.clone())
    };
    let sym = unsafe { sym_raw(handle, fn_name) }
        .ok_or_else(|| SpadeError::runtime(format!("C symbol '{fn_name}' not found in '{path}'")))?;

    if args.len() > 4 {
        return Err(SpadeError::runtime("call_c[] supports up to 4 raw C arguments (use call[] for unlimited SpadeCValue args)"));
    }

    #[derive(Clone, Copy)]
    enum CArg { I(i64), F(f64), S(*const c_char) }
    let mut keep_strs = Vec::new();
    let mut cargs = Vec::with_capacity(args.len());
    for a in args {
        match a {
            Value::Int(i) => cargs.push(CArg::I(*i)),
            Value::Bool(b) => cargs.push(CArg::I(i64::from(*b))),
            Value::Null => cargs.push(CArg::I(0)),
            Value::Float(f) => cargs.push(CArg::F(*f)),
            Value::Str(s) => {
                let cs = CString::new(s.replace('\0', "")).unwrap_or_default();
                let p = cs.as_ptr();
                keep_strs.push(cs);
                cargs.push(CArg::S(p));
            }
            other => {
                let cs = CString::new(other.to_spade_string().replace('\0', "")).unwrap_or_default();
                let p = cs.as_ptr();
                keep_strs.push(cs);
                cargs.push(CArg::S(p));
            }
        }
    }

    // Support common homogeneous & mixed scalar signatures (0..=4 args)
    let all_float = !cargs.is_empty() && cargs.iter().all(|a| matches!(a, CArg::F(_)));
    unsafe {
        if ret_ty == "f64" || ret_ty == "float" {
            let out: f64 = match (all_float, cargs.as_slice()) {
                (_, []) => { let f: extern "C" fn() -> f64 = std::mem::transmute(sym); f() }
                (true, [CArg::F(a)]) => { let f: extern "C" fn(f64) -> f64 = std::mem::transmute(sym); f(*a) }
                (true, [CArg::F(a), CArg::F(b)]) => { let f: extern "C" fn(f64, f64) -> f64 = std::mem::transmute(sym); f(*a, *b) }
                (true, [CArg::F(a), CArg::F(b), CArg::F(c)]) => { let f: extern "C" fn(f64, f64, f64) -> f64 = std::mem::transmute(sym); f(*a, *b, *c) }
                (true, [CArg::F(a), CArg::F(b), CArg::F(c), CArg::F(d)]) => { let f: extern "C" fn(f64, f64, f64, f64) -> f64 = std::mem::transmute(sym); f(*a, *b, *c, *d) }
                _ => return Err(SpadeError::runtime("call_c[] float return currently expects all-float or 0 args")),
            };
            return Ok(Value::Float(out));
        }

        // Convert non-float scalar args to usize/i64 word slots
        let w = |a: CArg| -> i64 {
            match a { CArg::I(i) => i, CArg::S(p) => p as usize as i64, CArg::F(f) => f as i64 }
        };
        let res_i: i64 = match cargs.as_slice() {
            [] => { let f: extern "C" fn() -> i64 = std::mem::transmute(sym); f() }
            [a] => { let f: extern "C" fn(i64) -> i64 = std::mem::transmute(sym); f(w(*a)) }
            [a, b] => { let f: extern "C" fn(i64, i64) -> i64 = std::mem::transmute(sym); f(w(*a), w(*b)) }
            [a, b, c] => { let f: extern "C" fn(i64, i64, i64) -> i64 = std::mem::transmute(sym); f(w(*a), w(*b), w(*c)) }
            [a, b, c, d] => { let f: extern "C" fn(i64, i64, i64, i64) -> i64 = std::mem::transmute(sym); f(w(*a), w(*b), w(*c), w(*d)) }
            _ => unreachable!(),
        };
        drop(keep_strs);
        match ret_ty {
            "void" | "null" => Ok(Value::Null),
            "bool" => Ok(Value::Bool(res_i != 0)),
            "str" | "string" => {
                let p = res_i as usize as *const c_char;
                if p.is_null() { Ok(Value::Null) }
                else { Ok(Value::Str(Rc::new(CStr::from_ptr(p).to_string_lossy().into_owned()))) }
            }
            _ => Ok(Value::Int(res_i)),
        }
    }
}
'''


# ---------------------------------------------------------------------------
# 2. include/spadescript.h — Guard SpadeCValue with SPADE_C_VALUE_DEFINED
# ---------------------------------------------------------------------------
def patch_header() -> None:
    hp = ROOT / "include" / "spadescript.h"
    txt = hp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "SPADE_C_VALUE_DEFINED" in txt:
        return
    old_cval = """typedef enum {
    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,
    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7
} SpadeCTag;

typedef struct SpadeCValue {
    uint8_t tag;
    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;
} SpadeCValue;"""
    new_cval = "#ifndef SPADE_C_VALUE_DEFINED\n#define SPADE_C_VALUE_DEFINED\n" + old_cval + "\n#endif"
    if old_cval not in txt:
        raise RuntimeError("Missing SpadeCValue anchor in include/spadescript.h")
    hp.write_text(txt.replace(old_cval, new_cval, 1), encoding="utf-8")
    print("  [ok]   include/spadescript.h: guarded SpadeCValue with SPADE_C_VALUE_DEFINED")


# ---------------------------------------------------------------------------
# 3. src/codegen_c.rs — Export public/[Export] functions + companion `.h`
# ---------------------------------------------------------------------------
def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")

    if "SPADE_C_VALUE_DEFINED" not in txt:
        # Inject SpadeCValue + ss_from_cval + ss_to_cval at the end of C_RUNTIME_PREAMBLE
        cval_helpers = r'''
#ifdef _WIN32
#define SS_EXPORT __declspec(dllexport)
#else
#define SS_EXPORT __attribute__((visibility("default")))
#endif

#ifndef SPADE_C_VALUE_DEFINED
#define SPADE_C_VALUE_DEFINED
typedef enum {
    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,
    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7
} SpadeCTag;

typedef struct SpadeCValue {
    uint8_t tag;
    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;
} SpadeCValue;
#endif

static inline SSVal ss_from_cval(SpadeCValue cv) {
    switch (cv.tag) {
        case SPADE_C_INT: return ss_int(cv.val.i);
        case SPADE_C_FLOAT: return ss_float(cv.val.f);
        case SPADE_C_BOOL: return ss_bool(cv.val.b);
        case SPADE_C_STR: return ss_str(cv.val.s ? cv.val.s : "");
        case SPADE_C_VEC2: {
            SSList *l = ss_list_new_cap(2);
            ss_list_push(l, ss_float(cv.val.vec[0]));
            ss_list_push(l, ss_float(cv.val.vec[1]));
            return ss_list_val(l);
        }
        case SPADE_C_VEC3: {
            SSList *l = ss_list_new_cap(3);
            ss_list_push(l, ss_float(cv.val.vec[0]));
            ss_list_push(l, ss_float(cv.val.vec[1]));
            ss_list_push(l, ss_float(cv.val.vec[2]));
            return ss_list_val(l);
        }
        default: return ss_null();
    }
}

static inline SpadeCValue ss_to_cval(SSVal v) {
    SpadeCValue out;
    memset(&out, 0, sizeof(out));
    switch (v.tag) {
        case SS_NULL: out.tag = SPADE_C_NULL; break;
        case SS_INT: out.tag = SPADE_C_INT; out.val.i = v.as.i; break;
        case SS_FLOAT: out.tag = SPADE_C_FLOAT; out.val.f = v.as.f; break;
        case SS_BOOL: out.tag = SPADE_C_BOOL; out.val.b = v.as.b; break;
        case SS_STR: out.tag = SPADE_C_STR; out.val.s = v.as.s ? v.as.s : ""; break;
        case SS_LIST:
            if (v.as.list && v.as.list->len == 2) {
                SSVal x = v.as.list->items[0], y = v.as.list->items[1];
                out.tag = SPADE_C_VEC2;
                out.val.vec[0] = (x.tag == SS_FLOAT) ? x.as.f : (double)x.as.i;
                out.val.vec[1] = (y.tag == SS_FLOAT) ? y.as.f : (double)y.as.i;
            } else if (v.as.list && v.as.list->len == 3) {
                SSVal x = v.as.list->items[0], y = v.as.list->items[1], z = v.as.list->items[2];
                out.tag = SPADE_C_VEC3;
                out.val.vec[0] = (x.tag == SS_FLOAT) ? x.as.f : (double)x.as.i;
                out.val.vec[1] = (y.tag == SS_FLOAT) ? y.as.f : (double)y.as.i;
                out.val.vec[2] = (z.tag == SS_FLOAT) ? z.as.f : (double)z.as.i;
            } else {
                out.tag = SPADE_C_STR;
                out.val.s = ss_to_cstr(v);
            }
            break;
        default:
            out.tag = SPADE_C_STR;
            out.val.s = ss_to_cstr(v);
            break;
    }
    return out;
}
"#;'''
        anchor_pre = '    return ss_str(buf);\n}\n"#;'
        if anchor_pre not in txt:
            raise RuntimeError("Missing end of C_RUNTIME_PREAMBLE in src/codegen_c.rs")
        txt = txt.replace(anchor_pre, '    return ss_str(buf);\n}\n' + cval_helpers, 1)

    # Replace spadescript_entry + main block in generate() with init guard + exported public/[Export] wrappers + spadescript_call
    old_entry_block = '''        let _ = writeln!(self.out, "#ifdef _WIN32\\n#define SS_EXPORT __declspec(dllexport)\\n#else\\n#define SS_EXPORT __attribute__((visibility(\\"default\\")))\\n#endif");
        let _ = writeln!(self.out, "SS_EXPORT int spadescript_entry(void) {{");
        let _ = writeln!(self.out, "  ss_top_level();");
        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }
        let _ = writeln!(self.out, "  return 0;\\n}}");
        let _ = writeln!(self.out, "int main(void) {{\\n  return spadescript_entry();\\n}}");'''

    new_entry_block = '''        let _ = writeln!(self.out, "static int ss_is_initialized = 0;");
        let _ = writeln!(self.out, "SS_EXPORT void spadescript_init(void) {{");
        let _ = writeln!(self.out, "  if (!ss_is_initialized) {{ ss_is_initialized = 1; ss_top_level(); }}");
        let _ = writeln!(self.out, "}}");

        let mut exported_fns = Vec::new();
        for d in &fn_decls {
            if is_exported_fn(d) {
                exported_fns.push(d);
                let params_sig: Vec<String> = d.params.iter().map(|p| {
                    let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
                    format!("SSVal v_{n}")
                }).collect();
                let sig_str = if params_sig.is_empty() { "void".to_string() } else { params_sig.join(", ") };
                let arg_names: Vec<String> = d.params.iter().map(|p| {
                    let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
                    format!("v_{n}")
                }).collect();
                let _ = writeln!(self.out, "SS_EXPORT SSVal ss_fn_{}({sig_str}) {{", d.name);
                let _ = writeln!(self.out, "  spadescript_init();");
                let _ = writeln!(self.out, "  return fn_{}({});", d.name, arg_names.join(", "));
                let _ = writeln!(self.out, "}}");

                let cval_args: Vec<String> = (0..d.params.len())
                    .map(|idx| format!("({idx} < argc ? ss_from_cval(args[{idx}]) : ss_null())"))
                    .collect();
                let _ = writeln!(self.out, "SS_EXPORT SpadeCValue ss_cval_{}(const SpadeCValue *args, size_t argc) {{", d.name);
                let _ = writeln!(self.out, "  (void)args; (void)argc;");
                let _ = writeln!(self.out, "  spadescript_init();");
                let _ = writeln!(self.out, "  return ss_to_cval(fn_{}({}));", d.name, cval_args.join(", "));
                let _ = writeln!(self.out, "}}");
            }
        }

        let _ = writeln!(self.out, "SS_EXPORT SpadeCValue spadescript_call(const char *name, const SpadeCValue *args, size_t argc) {{");
        let _ = writeln!(self.out, "  spadescript_init();");
        let _ = writeln!(self.out, "  if (!name) return ss_to_cval(ss_null());");
        for d in &exported_fns {
            let _ = writeln!(self.out, "  if (strcmp(name, {:?}) == 0) return ss_cval_{}(args, argc);", d.name, d.name);
        }
        let _ = writeln!(self.out, "  SpadeCValue nf; memset(&nf, 0, sizeof(nf)); return nf;\n}}");

        let _ = writeln!(self.out, "SS_EXPORT int spadescript_entry(void) {{");
        let _ = writeln!(self.out, "  spadescript_init();");
        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }
        let _ = writeln!(self.out, "  return 0;\\n}}");
        let _ = writeln!(self.out, "int main(void) {{\\n  return spadescript_entry();\\n}}");'''

    if "spadescript_init" not in txt:
        if old_entry_block not in txt:
            raise RuntimeError("Missing spadescript_entry block in src/codegen_c.rs")
        txt = txt.replace(old_entry_block, new_entry_block, 1)

    # Add is_exported_fn + compile_to_c_header + write companion .h in build_native_shared_object & build_native_windows_dll
    header_helpers = r'''
fn is_exported_fn(d: &FnDecl) -> bool {
    matches!(d.visibility, Visibility::Public | Visibility::Global)
        || d.attributes.iter().any(|a| a.name == "Export")
}

pub fn compile_to_c_header(src: &str, base_dir: Option<&Path>) -> Result<String, SpadeError> {
    let tokens = Lexer::new(src).tokenize()?;
    let program = Parser::new(tokens).parse_program()?;
    let mut cg = CCodegen::new(base_dir.map(|p| p.to_path_buf()));
    let mut flat = Vec::new();
    cg.flatten_imports(&program.statements, base_dir, &mut flat)?;
    let mut dp = Program { statements: flat };
    crate::desugar::desugar_program(&mut dp)?;

    let mut hdr = String::new();
    hdr.push_str("#ifndef SPADESCRIPT_LIB_H\n#define SPADESCRIPT_LIB_H\n\n");
    hdr.push_str("#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n\n");
    hdr.push_str("#ifdef _WIN32\n#define SS_LIB_API __declspec(dllimport)\n#else\n#define SS_LIB_API\n#endif\n\n");
    hdr.push_str("#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n");
    hdr.push_str("#ifndef SPADE_C_VALUE_DEFINED\n#define SPADE_C_VALUE_DEFINED\n");
    hdr.push_str("typedef enum {\n");
    hdr.push_str("    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,\n");
    hdr.push_str("    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7\n");
    hdr.push_str("} SpadeCTag;\n\n");
    hdr.push_str("typedef struct SpadeCValue {\n");
    hdr.push_str("    uint8_t tag;\n");
    hdr.push_str("    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;\n");
    hdr.push_str("} SpadeCValue;\n#endif\n\n");
    hdr.push_str("static inline SpadeCValue spade_c_null(void) { SpadeCValue v = {0}; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_int(int64_t x) { SpadeCValue v = {0}; v.tag = SPADE_C_INT; v.val.i = x; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_float(double x) { SpadeCValue v = {0}; v.tag = SPADE_C_FLOAT; v.val.f = x; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_bool(bool b) { SpadeCValue v = {0}; v.tag = SPADE_C_BOOL; v.val.b = b; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_str(const char *s) { SpadeCValue v = {0}; v.tag = SPADE_C_STR; v.val.s = s; return v; }\n\n");
    hdr.push_str("SS_LIB_API void spadescript_init(void);\n");
    hdr.push_str("SS_LIB_API int spadescript_entry(void);\n");
    hdr.push_str("SS_LIB_API SpadeCValue spadescript_call(const char *name, const SpadeCValue *args, size_t argc);\n\n");

    for s in &dp.statements {
        if let Stmt::DefineFn(d) = s
            && is_exported_fn(d)
        {
            let _ = writeln!(hdr, "/* Exported SpadeScript function: {} (arity {}) */", d.name, d.params.len());
            let _ = writeln!(hdr, "SS_LIB_API SpadeCValue ss_cval_{}(const SpadeCValue *args, size_t argc);", d.name);
        }
    }
    hdr.push_str("\n#ifdef __cplusplus\n}\n#endif\n\n#endif /* SPADESCRIPT_LIB_H */\n");
    Ok(hdr)
}
'''
    if "compile_to_c_header" not in txt:
        txt = txt.replace(
            "pub fn compile_to_c(",
            header_helpers + "\npub fn compile_to_c(",
            1,
        )
        # Emit companion .h beside .so and .dll
        txt = txt.replace(
            "pub fn build_native_shared_object(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {\n"
            "    let src = fs::read_to_string(src_path)\n"
            "        .map_err(|e| SpadeError::compile(format!(\"Failed to read '{}': {e}\", src_path.display()), None))?;\n"
            "    let c_code = compile_to_c(&src, src_path.parent())?;",
            "pub fn build_native_shared_object(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {\n"
            "    let src = fs::read_to_string(src_path)\n"
            "        .map_err(|e| SpadeError::compile(format!(\"Failed to read '{}': {e}\", src_path.display()), None))?;\n"
            "    let c_code = compile_to_c(&src, src_path.parent())?;\n"
            "    let h_code = compile_to_c_header(&src, src_path.parent())?;",
            1,
        )
        txt, n_so = re.subn(
            r"(pub fn build_native_shared_object.*?C compiler '\{cc\}' failed with status \{status\}.*?)\n    Ok\(\(\)\)",
            r'\1\n    let _ = fs::write(out_path.with_extension("h"), h_code);\n    Ok(())',
            txt,
            count=1,
            flags=re.DOTALL,
        )
        assert n_so == 1, "Could not insert .h write in build_native_shared_object"
        txt = txt.replace(
            "pub fn build_native_windows_dll(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {\n"
            "    let src = fs::read_to_string(src_path)\n"
            "        .map_err(|e| SpadeError::compile(format!(\"Failed to read '{}': {e}\", src_path.display()), None))?;\n"
            "    let c_code = compile_to_c(&src, src_path.parent())?;",
            "pub fn build_native_windows_dll(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {\n"
            "    let src = fs::read_to_string(src_path)\n"
            "        .map_err(|e| SpadeError::compile(format!(\"Failed to read '{}': {e}\", src_path.display()), None))?;\n"
            "    let c_code = compile_to_c(&src, src_path.parent())?;\n"
            "    let h_code = compile_to_c_header(&src, src_path.parent())?;",
            1,
        )
        txt = txt.replace(
            "    if !status.success() {\n        return Err(SpadeError::compile(format!(\"MinGW compiler '{mingw}' failed with status {status}\"), None));\n    }\n    Ok(())",
            "    if !status.success() {\n        return Err(SpadeError::compile(format!(\"MinGW compiler '{mingw}' failed with status {status}\"), None));\n    }\n    let _ = fs::write(out_path.with_extension(\"h\"), h_code);\n    Ok(())",
            1,
        )

    cg.write_text(txt, encoding="utf-8")
    print("  [ok]   src/codegen_c.rs: exported public/[Export] fns (ss_cval_*, spadescript_call) + companion .h generator")


# ---------------------------------------------------------------------------
# 4. src/lib.rs, src/commands.rs, src/vm.rs — Wire load_lib[...] & dot-call
# ---------------------------------------------------------------------------
def patch_lib_commands_vm() -> None:
    lp = ROOT / "src" / "lib.rs"
    ltxt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "pub mod native_plugin;" not in ltxt:
        ltxt = ltxt.replace("pub mod lexer;", "pub mod lexer;\npub mod native_plugin;", 1)
        lp.write_text(ltxt, encoding="utf-8")
        print("  [ok]   src/lib.rs: exported pub mod native_plugin")

    cp = ROOT / "src" / "commands.rs"
    ctxt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if '"load_lib"' not in ctxt:
        plugin_cmds = r'''    CommandDef {
        name: "load_lib",
        doc: "Loads an external .so or .dll shared library: `var lib = [load_lib[\"./lib.so\"]];`.",
        handler: cmd_load_lib,
        c_emit: None,
    },
    CommandDef {
        name: "unload_lib",
        doc: "Unloads a previously loaded .so or .dll handle.",
        handler: cmd_unload_lib,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.run",
        doc: "Internal handler for `lib.run[]`.",
        handler: cmd_plugin_run,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call",
        doc: "Internal handler for `lib.call[\"fn\", ...]`.",
        handler: cmd_plugin_call,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call_direct",
        doc: "Internal handler for `lib.fn[...]`.",
        handler: cmd_plugin_call_direct,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.call_c",
        doc: "Internal handler for `lib.call_c[\"fn\", \"ret_ty\", ...]`.",
        handler: cmd_plugin_call_c,
        c_emit: None,
    },
    CommandDef {
        name: "plugin.close",
        doc: "Internal handler for `lib.close[]`.",
        handler: cmd_plugin_close,
        c_emit: None,
    },
];'''
        ctxt = ctxt.replace("];", plugin_cmds, 1)
        plugin_handlers = r'''
fn cmd_load_lib(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let path = args
        .first()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("load_lib[path] expects a .so or .dll path"))?;
    crate::native_plugin::load_library(&path)
}

fn cmd_unload_lib(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match args.first() {
        Some(Value::Int(id)) => crate::native_plugin::close_library(*id),
        Some(Value::Namespace(ns)) => {
            if let Some(Value::Int(id)) = ns.borrow().members.get("__plugin_lib_id") {
                return crate::native_plugin::close_library(*id);
            }
            Err(SpadeError::runtime("unload_lib[] argument is not a native library handle"))
        }
        _ => Err(SpadeError::runtime("unload_lib[] expects a library handle")),
    }
}

fn plugin_id_from_rec(rec: Option<Value>) -> Result<i64, SpadeError> {
    match rec {
        Some(Value::Int(id)) => Ok(id),
        _ => Err(SpadeError::runtime("Invalid native library receiver")),
    }
}

fn cmd_plugin_run(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    crate::native_plugin::run_library_entry(plugin_id_from_rec(rec)?)
}

fn cmd_plugin_close(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    crate::native_plugin::close_library(plugin_id_from_rec(rec)?)
}

fn cmd_plugin_call(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let id = plugin_id_from_rec(rec)?;
    let mut it = args.into_iter();
    let fn_name = it
        .next()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("lib.call[fn_name, ...] expects a function name"))?;
    let rest: Vec<Value> = it.collect();
    crate::native_plugin::call_library_cval(id, &fn_name, &rest)
}

fn cmd_plugin_call_direct(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime("Invalid direct plugin call receiver"));
    };
    let ld = lrc.borrow();
    let Value::Int(id) = ld.get_checked(0)? else {
        return Err(SpadeError::runtime("Invalid plugin id"));
    };
    let fn_name = ld.get_checked(1)?.to_spade_string();
    crate::native_plugin::call_library_cval(id, &fn_name, &args)
}

fn cmd_plugin_call_c(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let id = plugin_id_from_rec(rec)?;
    let mut it = args.into_iter();
    let fn_name = it
        .next()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("lib.call_c[fn_name, ret_type, ...] expects a function name"))?;
    let ret_ty = it
        .next()
        .map(|v| v.to_spade_string())
        .unwrap_or_else(|| "i64".to_string());
    let rest: Vec<Value> = it.collect();
    crate::native_plugin::call_library_raw_c(id, &fn_name, &ret_ty, &rest)
}
'''
        ctxt += plugin_handlers
        cp.write_text(ctxt, encoding="utf-8")
        print("  [ok]   src/commands.rs: added load_lib, unload_lib, and plugin.* handlers")

    vp = ROOT / "src" / "vm.rs"
    vtxt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    old_ns_field = '            Value::Namespace(ns) => ns.borrow().members.get(field).cloned().ok_or_else(|| SpadeError::runtime(format!("Namespace has no member \'{field}\'"))),'
    new_ns_field = '''            Value::Namespace(ns) => {
                let b = ns.borrow();
                if let Some(v) = b.members.get(field) {
                    return Ok(v.clone());
                }
                if let Some(Value::Int(lib_id)) = b.members.get("__plugin_lib_id") {
                    return Ok(Value::BoundMethod(Rc::new((
                        Value::List(Rc::new(RefCell::new(ListData::Mixed(vec![
                            Value::Int(*lib_id),
                            Value::Str(Rc::new(field.to_string())),
                        ])))),
                        MethodTarget::Builtin(BuiltinKind::Custom("plugin.call_direct")),
                    ))));
                }
                Err(SpadeError::runtime(format!("Namespace has no member '{field}'")))
            }'''
    if "__plugin_lib_id" not in vtxt:
        if old_ns_field not in vtxt:
            raise RuntimeError("Missing Value::Namespace get_field anchor in src/vm.rs")
        vp.write_text(vtxt.replace(old_ns_field, new_ns_field, 1), encoding="utf-8")
        print("  [ok]   src/vm.rs: enabled direct `lib.fn[...]` calls on loaded plugin namespaces")


# ---------------------------------------------------------------------------
# 5. Integration Tests in tests/spadescript_tests.rs
# ---------------------------------------------------------------------------
def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_cross_dll_so_interop_and_plugin_loader" in txt:
        print("  [skip] tests/spadescript_tests.rs already has cross-DLL/SO interop test")
        return

    extra = r'''
#[test]
fn test_cross_dll_so_interop_and_plugin_loader() {
    let tmp = std::env::temp_dir().join(format!("ss_interop_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);

    // 1. Build a SpadeScript shared library with public + [Export] functions
    let ss_lib = tmp.join("mathlib.ss");
    let so_lib = tmp.join("libmathlib.so");
    let hdr_lib = tmp.join("libmathlib.h");
    let dll_lib = tmp.join("mathlib.dll");
    let lib_src = r#"
        public var factor = [10];

        public define add_scaled[a, b] {
            return[(a + b) * factor];
        };

        [Export]
        define greet_tag[name] {
            return[f"hi_f(name)"];
        };

        program initalize[] {
            write["mathlib_init_ok"];
        };
    "#;
    fs::write(&ss_lib, lib_src).unwrap();

    spadescript::codegen_c::build_native_shared_object(&ss_lib, &so_lib).expect("build-so failed");
    assert!(so_lib.is_file());
    assert!(hdr_lib.is_file(), "Companion .h header should be auto-generated");
    let hdr_txt = fs::read_to_string(&hdr_lib).unwrap();
    assert!(hdr_txt.contains("ss_cval_add_scaled"));
    assert!(hdr_txt.contains("ss_cval_greet_tag"));
    assert!(hdr_txt.contains("spadescript_call"));

    // Windows DLL + companion .h check
    spadescript::codegen_c::build_native_windows_dll(&ss_lib, &dll_lib).expect("build-dll failed");
    assert!(dll_lib.is_file());
    assert!(tmp.join("mathlib.h").is_file());

    // 2. External C library #includes libmathlib.h and calls into libmathlib.so
    #[cfg(unix)]
    {
        let ext_c = tmp.join("external_consumer.c");
        let ext_so = tmp.join("libext_consumer.so");
        fs::write(&ext_c, r#"
            #include "libmathlib.h"
            #include <stdint.h>
            extern int64_t use_spade_lib(int64_t x, int64_t y) {
                SpadeCValue args[2] = { spade_c_int(x), spade_c_int(y) };
                SpadeCValue r1 = ss_cval_add_scaled(args, 2);
                SpadeCValue r2 = spadescript_call("add_scaled", args, 2);
                return r1.val.i + r2.val.i;
            }
            extern int64_t c_mul_add(int64_t a, int64_t b, int64_t c) {
                return a * b + c;
            }
            extern double c_half(double v) {
                return v * 0.5;
            }
        "#).unwrap();

        let status = std::process::Command::new("gcc")
            .args([
                "-shared", "-fPIC", "-O2",
                &format!("-I{}", tmp.display()),
                ext_c.to_str().unwrap(),
                so_lib.to_str().unwrap(),
                &format!("-Wl,-rpath,{}", tmp.display()),
                "-o", ext_so.to_str().unwrap(),
            ])
            .status()
            .expect("gcc external consumer failed");
        assert!(status.success(), "gcc compiling external consumer .so failed");

        // 3. SpadeScript loads BOTH libmathlib.so and third-party libext_consumer.so via load_lib[]!
        let consumer_ss = format!(r#"
            var m = [load_lib[{:?}]];
            write[m.add_scaled[2, 3]];
            write[m.greet_tag["World"]];
            write[m.call["add_scaled", 1, 4]];
            write[m.run[]];
            write[m.close[]];

            var ext = [load_lib[{:?}]];
            write[ext.call_c["use_spade_lib", "i64", 2, 3]];
            write[ext.call_c["c_mul_add", "i64", 6, 7, 10]];
            write[ext.call_c["c_half", "f64", 9.0]];
            unload_lib[ext];
        "#, so_lib.to_string_lossy(), ext_so.to_string_lossy());

        let host = run_source_captured(&consumer_ss, vec![], None).expect("load_lib script failed");
        assert_eq!(
            host.output,
            vec!["50", "hi_World", "50", "0", "True", "100", "52", "4.5"]
        );
    }

    let _ = fs::remove_dir_all(&tmp);
}
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_cross_dll_so_interop_and_plugin_loader")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        (ROOT / "src" / "native_plugin.rs").write_text(NATIVE_PLUGIN_RS.lstrip("\n"), encoding="utf-8")
        print("  [ok]   Created src/native_plugin.rs")

        patch_header()
        patch_codegen_c()
        patch_lib_commands_vm()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/3] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/3] Building release binary & libspadescript.so ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        print("\n[3/3] Cross-compiling spadescript.dll for Windows (x86_64-pc-windows-gnu) ...")
        subprocess.run([
            cargo, "build", "--release", "--target", "x86_64-pc-windows-gnu", "--lib"
        ], cwd=ROOT, env=env, check=True)

        deps = ROOT / "deps"
        deps.mkdir(exist_ok=True)
        for src_p, dst_name in [
            (ROOT / "target" / "release" / "libspadescript.so", "libspadescript.so"),
            (ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / "spadescript.dll", "spadescript.dll"),
            (ROOT / "include" / "spadescript.h", "spadescript.h"),
        ]:
            if src_p.is_file():
                shutil.copy2(src_p, deps / dst_name)

        print("\n=== CROSS-DLL / .SO INTEROP & NATIVE PLUGIN LOADER COMPLETE ===")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
