use std::ffi::{c_char, c_void};

#[repr(C)]
pub struct SpadeVmHandle { _private: [u8; 0] }

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct SpadeHostCallbacks {
    pub user_data: *mut c_void,
    pub write_line: Option<extern "C" fn(*mut c_void, *const c_char)>,
    pub query_key: Option<extern "C" fn(*mut c_void, *const c_char, *const c_char) -> bool>,
    pub query_mouse: Option<extern "C" fn(*mut c_void, *const c_char) -> i64>,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub union SpadeCUnion { pub i: i64, pub f: f64, pub b: bool, pub s: *const c_char, pub vec: [f64; 3], pub handle: u64 }

#[repr(C)]
#[derive(Clone, Copy)]
pub struct SpadeCValue { pub tag: u8, pub val: SpadeCUnion }

pub type SpadeNativeFn = extern "C" fn(*mut c_void, *const c_char, *const SpadeCValue, usize) -> SpadeCValue;

extern "C" {
    pub fn ss_vm_new_from_source(src: *const c_char, base_dir: *const c_char) -> *mut SpadeVmHandle;
    pub fn ss_vm_set_callbacks(vm: *mut SpadeVmHandle, cb: SpadeHostCallbacks);
    pub fn ss_vm_register_native(vm: *mut SpadeVmHandle, f: Option<SpadeNativeFn>, ud: *mut c_void);
    pub fn ss_vm_run_init(vm: *mut SpadeVmHandle) -> i32;
    pub fn ss_vm_call_0(vm: *mut SpadeVmHandle, fn_name: *const c_char) -> i32;
    pub fn ss_vm_call_f64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: f64) -> i32;
    pub fn ss_vm_last_error(vm: *const SpadeVmHandle) -> *const c_char;
    pub fn ss_vm_free(vm: *mut SpadeVmHandle);
}
