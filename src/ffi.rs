use crate::bytecode::CompiledModule;
use crate::compile_source;
use crate::vm::{HostIo, Value, Vm};
use std::ffi::{CStr, CString, c_char, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::ptr;
use std::rc::Rc;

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
        let host = FfiHostIo { cb: SpadeHostCallbacks::default() };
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
        let host = FfiHostIo { cb: SpadeHostCallbacks::default() };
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
