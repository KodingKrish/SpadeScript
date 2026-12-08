use crate::ffi_bindings::*;
use godot::classes::{FileAccess, Input, InputEvent, InputEventMouseMotion, Node};
use godot::classes::file_access::ModeFlags;
use godot::prelude::*;
use std::ffi::{CStr, CString, c_char, c_void};

#[derive(GodotClass)]
#[class(base = Node)]
pub struct SpadeScriptRunner {
    base: Base<Node>,
    #[export]
    script_path: GString,
    vm: *mut SpadeVmHandle,
    mouse_delta: Vector2,
}

impl Drop for SpadeScriptRunner {
    fn drop(&mut self) {
        if !self.vm.is_null() {
            unsafe { ss_vm_free(self.vm); }
            self.vm = std::ptr::null_mut();
        }
    }
}

extern "C" fn godot_write(_ud: *mut c_void, text: *const c_char) {
    if !text.is_null() {
        let s = unsafe { CStr::from_ptr(text) }.to_string_lossy();
        godot_print!("{s}");
    }
}

extern "C" fn godot_query_key(_ud: *mut c_void, key: *const c_char, _query: *const c_char) -> bool {
    if key.is_null() { return false; }
    let k = unsafe { CStr::from_ptr(key) }.to_string_lossy();
    Input::singleton().is_action_pressed(&*k)
}

extern "C" fn godot_query_mouse(ud: *mut c_void, axis: *const c_char) -> i64 {
    if ud.is_null() || axis.is_null() { return 0; }
    let runner = unsafe { &*(ud as *const SpadeScriptRunner) };
    let ax = unsafe { CStr::from_ptr(axis) }.to_string_lossy();
    match &*ax { "x" | "X" => runner.mouse_delta.x as i64, "y" | "Y" => runner.mouse_delta.y as i64, _ => 0 }
}

#[godot_api]
impl INode for SpadeScriptRunner {
    fn init(base: Base<Node>) -> Self {
        Self { base, script_path: GString::new(), vm: std::ptr::null_mut(), mouse_delta: Vector2::ZERO }
    }

    fn ready(&mut self) {
        let path = self.script_path.to_string();
        if path.is_empty() { return; }
        let Some(fa) = FileAccess::open(&self.script_path, ModeFlags::READ) else {
            godot_error!("[SpadeScriptRunner] Cannot open script: {path}");
            return;
        };
        let src = fa.get_as_text().to_string();
        let Ok(csrc) = CString::new(src) else { return; };
        unsafe {
            self.vm = ss_vm_new_from_source(csrc.as_ptr(), std::ptr::null());
            if self.vm.is_null() {
                godot_error!("[SpadeScriptRunner] Failed to compile {path}");
                return;
            }
            let ud = (self as *mut Self) as *mut c_void;
            ss_vm_set_callbacks(self.vm, SpadeHostCallbacks {
                user_data: ud,
                write_line: Some(godot_write),
                query_key: Some(godot_query_key),
                query_mouse: Some(godot_query_mouse),
            });
            if ss_vm_run_init(self.vm) > 0 {
                let err = CStr::from_ptr(ss_vm_last_error(self.vm)).to_string_lossy();
                godot_error!("[SpadeScriptRunner] {err}");
            }
            let rdy = CString::new("_ready").unwrap();
            let _ = ss_vm_call_0(self.vm, rdy.as_ptr());
        }
    }

    fn input(&mut self, event: Gd<InputEvent>) {
        if let Ok(mm) = event.try_cast::<InputEventMouseMotion>() {
            self.mouse_delta += mm.get_relative();
        }
    }

    fn physics_process(&mut self, delta: f64) {
        if self.vm.is_null() { return; }
        let fname = CString::new("_physics_process").unwrap();
        unsafe {
            let rc = ss_vm_call_f64(self.vm, fname.as_ptr(), delta);
            if rc > 0 {
                let err = CStr::from_ptr(ss_vm_last_error(self.vm)).to_string_lossy();
                godot_error!("[SpadeScriptRunner] {err}");
            }
        }
        self.mouse_delta = Vector2::ZERO;
    }

    fn exit_tree(&mut self) {
        if !self.vm.is_null() {
            unsafe { ss_vm_free(self.vm); }
            self.vm = std::ptr::null_mut();
        }
    }
}
