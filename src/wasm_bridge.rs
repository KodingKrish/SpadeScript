use crate::span::SpadeError;

#[cfg(target_arch = "wasm32")]
mod imp {
    use super::*;
    use crate::bytecode::CompiledModule;
    use crate::compile_source;
    use crate::vm::{HostIo, Value, Vm};
    use std::alloc::{Layout, alloc, dealloc};
    use std::rc::Rc;

    unsafe extern "C" {
        fn ss_host_write(ptr: *const u8, len: usize);
        fn ss_host_error(ptr: *const u8, len: usize);
        fn ss_host_now_ms() -> f64;
        fn ss_host_epoch_ms() -> f64;
        fn ss_host_dom_set_html(sel_ptr: *const u8, sel_len: usize, html_ptr: *const u8, html_len: usize) -> i32;
        fn ss_host_dom_set_text(sel_ptr: *const u8, sel_len: usize, txt_ptr: *const u8, txt_len: usize) -> i32;
        fn ss_host_dom_get_value(sel_ptr: *const u8, sel_len: usize, out_ptr: *mut u8, out_cap: usize) -> i32;
        fn ss_host_dom_on(sel_ptr: *const u8, sel_len: usize, ev_ptr: *const u8, ev_len: usize, fn_ptr: *const u8, fn_len: usize) -> i32;
        fn ss_host_prompt(p_ptr: *const u8, p_len: usize, out_ptr: *mut u8, out_cap: usize) -> i32;
        fn ss_host_alert(ptr: *const u8, len: usize);
    }

    pub fn host_now_ms() -> f64 {
        unsafe { ss_host_now_ms() }
    }

    pub fn host_epoch_ms() -> f64 {
        unsafe { ss_host_epoch_ms() }
    }

    pub fn dom_set_html(selector: &str, html: &str) -> Result<(), SpadeError> {
        let rc = unsafe {
            ss_host_dom_set_html(selector.as_ptr(), selector.len(), html.as_ptr(), html.len())
        };
        if rc == 0 {
            Ok(())
        } else {
            Err(SpadeError::runtime(format!("web.set_html: element not found '{selector}'")))
        }
    }

    pub fn dom_set_text(selector: &str, text: &str) -> Result<(), SpadeError> {
        let rc = unsafe {
            ss_host_dom_set_text(selector.as_ptr(), selector.len(), text.as_ptr(), text.len())
        };
        if rc == 0 {
            Ok(())
        } else {
            Err(SpadeError::runtime(format!("web.set_text: element not found '{selector}'")))
        }
    }

    pub fn dom_get_value(selector: &str) -> Result<String, SpadeError> {
        let mut buf = vec![0u8; 65536];
        let n = unsafe {
            ss_host_dom_get_value(selector.as_ptr(), selector.len(), buf.as_mut_ptr(), buf.len())
        };
        if n < 0 {
            return Err(SpadeError::runtime(format!("web.get_value: element not found '{selector}'")));
        }
        let len = (n as usize).min(buf.len());
        Ok(String::from_utf8_lossy(&buf[..len]).into_owned())
    }

    pub fn dom_on(selector: &str, event_name: &str, fn_name: &str) -> Result<(), SpadeError> {
        let rc = unsafe {
            ss_host_dom_on(
                selector.as_ptr(),
                selector.len(),
                event_name.as_ptr(),
                event_name.len(),
                fn_name.as_ptr(),
                fn_name.len(),
            )
        };
        if rc == 0 {
            Ok(())
        } else {
            Err(SpadeError::runtime(format!("web.on: element not found '{selector}'")))
        }
    }

    pub fn host_alert(msg: &str) -> Result<(), SpadeError> {
        unsafe { ss_host_alert(msg.as_ptr(), msg.len()); }
        Ok(())
    }

    fn emit_err(msg: &str) {
        unsafe { ss_host_error(msg.as_ptr(), msg.len()); }
    }

    pub struct WasmHostIo;
    impl HostIo for WasmHostIo {
        fn write_line(&mut self, text: &str) {
            unsafe { ss_host_write(text.as_ptr(), text.len()); }
        }
        fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError> {
            let mut buf = vec![0u8; 16384];
            let n = unsafe { ss_host_prompt(prompt.as_ptr(), prompt.len(), buf.as_mut_ptr(), buf.len()) };
            if n < 0 {
                return Ok(String::new());
            }
            let len = (n as usize).min(buf.len());
            Ok(String::from_utf8_lossy(&buf[..len]).into_owned())
        }
        fn pause(&mut self) {}
    }

    pub struct WasmVm {
        vm: Vm<'static, WasmHostIo>,
    }

    unsafe fn slice_str<'a>(ptr: *const u8, len: usize) -> &'a str {
        if ptr.is_null() || len == 0 {
            return "";
        }
        let bytes = unsafe { std::slice::from_raw_parts(ptr, len) };
        std::str::from_utf8(bytes).unwrap_or("")
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_alloc(len: usize) -> *mut u8 {
        if len == 0 {
            return std::ptr::NonNull::<u8>::dangling().as_ptr();
        }
        let layout = Layout::from_size_align(len, 1).unwrap();
        unsafe { alloc(layout) }
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_free(ptr: *mut u8, len: usize) {
        if len == 0 || ptr.is_null() {
            return;
        }
        let layout = Layout::from_size_align(len, 1).unwrap();
        unsafe { dealloc(ptr, layout) };
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_check(src_ptr: *const u8, src_len: usize) -> i32 {
        let src = unsafe { slice_str(src_ptr, src_len) };
        match compile_source(src) {
            Ok(_) => 0,
            Err(e) => {
                emit_err(&e.to_string());
                1
            }
        }
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_run(src_ptr: *const u8, src_len: usize) -> i32 {
        let src = unsafe { slice_str(src_ptr, src_len) };
        let module: CompiledModule = match compile_source(src) {
            Ok(m) => m,
            Err(e) => {
                emit_err(&e.to_string());
                return 1;
            }
        };
        let mut vm = Vm::new_owned(module, WasmHostIo, None);
        match vm.run() {
            Ok(()) => 0,
            Err(e) => {
                emit_err(&e.to_string());
                1
            }
        }
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_vm_new(src_ptr: *const u8, src_len: usize) -> *mut WasmVm {
        let src = unsafe { slice_str(src_ptr, src_len) };
        let module = match compile_source(src) {
            Ok(m) => m,
            Err(e) => {
                emit_err(&e.to_string());
                return std::ptr::null_mut();
            }
        };
        let mut vm = Vm::new_owned(module, WasmHostIo, None);
        if let Err(e) = vm.init_program() {
            emit_err(&e.to_string());
            return std::ptr::null_mut();
        }
        Box::into_raw(Box::new(WasmVm { vm }))
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_vm_call(
        vm_ptr: *mut WasmVm,
        fn_ptr: *const u8,
        fn_len: usize,
        arg_ptr: *const u8,
        arg_len: usize,
    ) -> i32 {
        let Some(handle) = (unsafe { vm_ptr.as_mut() }) else {
            return -1;
        };
        let fn_name = unsafe { slice_str(fn_ptr, fn_len) };
        let args = if !arg_ptr.is_null() && arg_len > 0 {
            let arg_str = unsafe { slice_str(arg_ptr, arg_len) };
            vec![Value::Str(Rc::new(arg_str.to_string()))]
        } else {
            Vec::new()
        };
        match handle.vm.call_by_name(fn_name, args) {
            Ok(_) => 0,
            Err(e) => {
                emit_err(&e.to_string());
                1
            }
        }
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn ss_wasm_vm_free(vm_ptr: *mut WasmVm) {
        if !vm_ptr.is_null() {
            unsafe { drop(Box::from_raw(vm_ptr)); }
        }
    }
}

#[cfg(not(target_arch = "wasm32"))]
mod imp {
    use super::*;
    pub fn dom_set_html(_selector: &str, _html: &str) -> Result<(), SpadeError> {
        Err(SpadeError::runtime("web.set_html requires the WASM browser runtime"))
    }
    pub fn dom_set_text(_selector: &str, _text: &str) -> Result<(), SpadeError> {
        Err(SpadeError::runtime("web.set_text requires the WASM browser runtime"))
    }
    pub fn dom_get_value(_selector: &str) -> Result<String, SpadeError> {
        Err(SpadeError::runtime("web.get_value requires the WASM browser runtime"))
    }
    pub fn dom_on(_selector: &str, _event_name: &str, _fn_name: &str) -> Result<(), SpadeError> {
        Err(SpadeError::runtime("web.on requires the WASM browser runtime"))
    }
    pub fn host_alert(_msg: &str) -> Result<(), SpadeError> {
        Err(SpadeError::runtime("web.alert requires the WASM browser runtime"))
    }
}

pub use imp::*;
