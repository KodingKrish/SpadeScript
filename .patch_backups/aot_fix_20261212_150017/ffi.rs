use crate::bytecode::CompiledModule;
use crate::compile_source;
use crate::vm::{HostIo, Value, Vm};
use std::ffi::{CStr, CString, c_char, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::ptr;
use std::rc::Rc;
use crate::vm::ListData;

#[repr(u8)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SpadeCTag {
    Null = 0, Int = 1, Float = 2, Bool = 3, Str = 4, Vec2 = 5, Vec3 = 6, Ptr = 7,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub union SpadeCUnion {
    pub i: i64, pub f: f64, pub b: bool, pub s: *const c_char, pub vec: [f64; 3], pub handle: u64,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct SpadeCValue { pub tag: u8, pub val: SpadeCUnion }

impl Default for SpadeCValue {
    fn default() -> Self { Self { tag: 0, val: SpadeCUnion { i: 0 } } }
}

pub type SpadeNativeFn = extern "C" fn(user_data: *mut c_void, name: *const c_char, args: *const SpadeCValue, argc: usize) -> SpadeCValue;


#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct SpadeHostCallbacks {
    pub user_data: *mut c_void,
    pub write_line: Option<extern "C" fn(user_data: *mut c_void, text: *const c_char)>,
    pub query_key: Option<extern "C" fn(user_data: *mut c_void, key: *const c_char, query: *const c_char) -> bool>,
    pub query_mouse: Option<extern "C" fn(user_data: *mut c_void, axis: *const c_char) -> i64>,
}

struct FfiHostIo {
    cb: SpadeHostCallbacks,
    native_fn: Option<SpadeNativeFn>,
    native_ud: *mut c_void,
}

impl HostIo for FfiHostIo {
    fn write_line(&mut self, text: &str) {
        if let Some(f) = self.cb.write_line
            && let Ok(cs) = CString::new(text)
        {
            f(self.cb.user_data, cs.as_ptr());
            return;
        }
        println!("{text}");
    }

    fn read_line(&mut self, _prompt: &str) -> Result<String, crate::span::SpadeError> {
        Ok(String::new())
    }

    fn pause(&mut self) {}

    fn query_key(&self, key: &str, query: &str) -> bool {
        if let Some(f) = self.cb.query_key
            && let (Ok(ck), Ok(cq)) = (CString::new(key), CString::new(query))
        {
            return f(self.cb.user_data, ck.as_ptr(), cq.as_ptr());
        }
        false
    }

    fn has_native(&self) -> bool { self.native_fn.is_some() }

    fn call_native(&mut self, name: &str, args: &[Value]) -> Option<Result<Value, crate::span::SpadeError>> {
        let nf = self.native_fn?;
        let Ok(cname) = CString::new(name) else { return Some(Err(crate::span::SpadeError::runtime("Invalid native fn name"))); };
        let mut keep_strs: Vec<CString> = Vec::new();
        let mut cargs: Vec<SpadeCValue> = Vec::with_capacity(args.len());
        for a in args {
            let cv = match a {
                Value::Null => SpadeCValue::default(),
                Value::Int(i) => SpadeCValue { tag: SpadeCTag::Int as u8, val: SpadeCUnion { i: *i } },
                Value::Float(f) => SpadeCValue { tag: SpadeCTag::Float as u8, val: SpadeCUnion { f: *f } },
                Value::Bool(b) => SpadeCValue { tag: SpadeCTag::Bool as u8, val: SpadeCUnion { b: *b } },
                Value::Str(s) => {
                    let cs = CString::new(s.replace('\0', "")).unwrap_or_default();
                    let ptr = cs.as_ptr(); keep_strs.push(cs);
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
                        let ptr = cs.as_ptr(); keep_strs.push(cs);
                        SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                    }
                }
                other => {
                    let cs = CString::new(other.to_spade_string().replace('\0', "")).unwrap_or_default();
                    let ptr = cs.as_ptr(); keep_strs.push(cs);
                    SpadeCValue { tag: SpadeCTag::Str as u8, val: SpadeCUnion { s: ptr } }
                }
            };
            cargs.push(cv);
        }
        let ret = nf(self.native_ud, cname.as_ptr(), cargs.as_ptr(), cargs.len());
        drop(keep_strs);
        let out = unsafe {
            match ret.tag {
                1 => Value::Int(ret.val.i),
                2 => Value::Float(ret.val.f),
                3 => Value::Bool(ret.val.b),
                4 => Value::Str(Rc::new(cstr_to_string(ret.val.s).unwrap_or_default())),
                5 => Value::List(Rc::new(std::cell::RefCell::new(ListData::Mixed(vec![Value::Float(ret.val.vec[0]), Value::Float(ret.val.vec[1])])))),
                6 => Value::List(Rc::new(std::cell::RefCell::new(ListData::Mixed(vec![Value::Float(ret.val.vec[0]), Value::Float(ret.val.vec[1]), Value::Float(ret.val.vec[2])])))),
                7 => Value::Int(ret.val.handle as i64),
                _ => Value::Null,
            }
        };
        Some(Ok(out))
    }

    fn query_mouse(&self, axis: &str) -> i64 {
        if let Some(f) = self.cb.query_mouse
            && let Ok(ca) = CString::new(axis)
        {
            return f(self.cb.user_data, ca.as_ptr());
        }
        0
    }
}

pub struct SpadeVmHandle {
    vm: Vm<'static, FfiHostIo>,
    last_error: CString,
}

impl SpadeVmHandle {
    fn set_err(&mut self, msg: &str) {
        self.last_error = CString::new(msg.replace('\0', "")).unwrap_or_default();
    }
    fn clear_err(&mut self) {
        self.last_error = CString::default();
    }
}

unsafe fn cstr_to_string(ptr: *const c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    unsafe { CStr::from_ptr(ptr) }.to_str().ok().map(|s| s.to_string())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_new_from_source(src: *const c_char, base_dir: *const c_char) -> *mut SpadeVmHandle {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src_str) = (unsafe { cstr_to_string(src) }) else {
            return ptr::null_mut();
        };
        let dir = unsafe { cstr_to_string(base_dir) }.map(PathBuf::from);
        let Ok(module) = compile_source(&src_str) else {
            return ptr::null_mut();
        };
        let host = FfiHostIo { cb: SpadeHostCallbacks::default(), native_fn: None, native_ud: ptr::null_mut() };
        let vm = Vm::new_owned(module, host, dir);
        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_new_from_bytecode(bytes: *const u8, len: usize, base_dir: *const c_char) -> *mut SpadeVmHandle {
    catch_unwind(AssertUnwindSafe(|| {
        if bytes.is_null() || len == 0 {
            return ptr::null_mut();
        }
        let slice = unsafe { std::slice::from_raw_parts(bytes, len) };
        let dir = unsafe { cstr_to_string(base_dir) }.map(PathBuf::from);
        let Ok(module) = CompiledModule::from_bytes(slice) else {
            return ptr::null_mut();
        };
        let host = FfiHostIo { cb: SpadeHostCallbacks::default(), native_fn: None, native_ud: ptr::null_mut() };
        let vm = Vm::new_owned(module, host, dir);
        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_callbacks(vm: *mut SpadeVmHandle, cb: SpadeHostCallbacks) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if let Some(h) = unsafe { vm.as_mut() } {
            h.vm.host_mut().cb = cb;
        }
    }));
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_run_init(vm: *mut SpadeVmHandle) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        h.clear_err();
        match h.vm.init_program() {
            Ok(()) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_0(vm: *mut SpadeVmHandle, fn_name: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, Vec::new()) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_i64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: i64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, vec![Value::Int(arg)]) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_f64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: f64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, vec![Value::Float(arg)]) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_fire_event(vm: *mut SpadeVmHandle, event_name: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(event_name) }) else { return -1; };
        h.clear_err();
        match h.vm.trigger_event(&name) {
            Ok(()) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_i64(vm: *mut SpadeVmHandle, name: *const c_char, val: i64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        h.vm.set_global_value(&n, Value::Int(val));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_f64(vm: *mut SpadeVmHandle, name: *const c_char, val: f64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        h.vm.set_global_value(&n, Value::Float(val));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_str(vm: *mut SpadeVmHandle, name: *const c_char, val: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        let s = unsafe { cstr_to_string(val) }.unwrap_or_default();
        h.vm.set_global_value(&n, Value::Str(Rc::new(s)));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_get_global_i64(vm: *const SpadeVmHandle, name: *const c_char, default_val: i64) -> i64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_ref() }) else { return default_val; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return default_val; };
        match h.vm.get_global_value(&n) {
            Some(Value::Int(i)) => i,
            Some(Value::Float(f)) => f as i64,
            Some(Value::Bool(b)) => i64::from(b),
            _ => default_val,
        }
    }))
    .unwrap_or(default_val)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_get_global_f64(vm: *const SpadeVmHandle, name: *const c_char, default_val: f64) -> f64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_ref() }) else { return default_val; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return default_val; };
        match h.vm.get_global_value(&n) {
            Some(Value::Float(f)) => f,
            Some(Value::Int(i)) => i as f64,
            _ => default_val,
        }
    }))
    .unwrap_or(default_val)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_last_error(vm: *const SpadeVmHandle) -> *const c_char {
    if vm.is_null() {
        return ptr::null();
    }
    unsafe { (*vm).last_error.as_ptr() }
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_free(vm: *mut SpadeVmHandle) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !vm.is_null() {
            unsafe { drop(Box::from_raw(vm)); }
        }
    }));
}


#[unsafe(no_mangle)]
pub extern "C" fn ss_get_metadata_json(src: *const c_char) -> *mut c_char {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src_str) = (unsafe { cstr_to_string(src) }) else {
            return ptr::null_mut();
        };
        let Ok(tokens) = crate::lexer::Lexer::new(&src_str).tokenize() else {
            return ptr::null_mut();
        };
        let Ok(program) = crate::parser::Parser::new(tokens).parse_program() else {
            return ptr::null_mut();
        };
        let json = crate::extract_attributes_json(&program);
        CString::new(json.replace('\0', "")).map(|c| c.into_raw()).unwrap_or(ptr::null_mut())
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_string_free(p: *mut c_char) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !p.is_null() {
            unsafe { drop(CString::from_raw(p)); }
        }
    }));
}


#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_register_native(vm: *mut SpadeVmHandle, fn_ptr: Option<SpadeNativeFn>, user_data: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if let Some(h) = unsafe { vm.as_mut() } {
            let host = h.vm.host_mut();
            host.native_fn = fn_ptr;
            host.native_ud = user_data;
        }
    }));
}
