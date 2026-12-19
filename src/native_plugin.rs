//! Cross-platform `.so` / `.dll` dynamic library loader for SpadeScript.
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
    #[cfg(not(any(unix, windows)))]
    {
        let _ = cpath;
        Err(SpadeError::runtime("Native plugins are not supported on this target"))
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
    #[cfg(not(any(unix, windows)))]
    {
        let _ = (handle, cname);
        None
    }
}

unsafe fn close_raw(handle: usize) {
    #[cfg(not(any(unix, windows)))]
    let _ = handle;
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
