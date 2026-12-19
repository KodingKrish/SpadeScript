use spadescript::bytecode::CompiledModule;
use spadescript::token::TokenKind;
use spadescript::vm::{BufferHostIo, Vm};
use spadescript::{compile_source, run_source_captured, tokenize_source};
use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

#[test]
fn test_tokenizer_comments_and_strings() {
    let src = r#"
        // line comment
        /* big ass comment */
        write["test"];
        write[r"903890fu90gf''' "" dhuidhd"];
        write[f"hello, i am f(name)"];
    "#;
    let tokens = tokenize_source(src).expect("tokenize failed");
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::Str(s) if s == "test")));
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::RawStr(s) if s.contains("dhuidhd"))));
    assert!(tokens.iter().any(|t| matches!(&t.kind, TokenKind::FStr(s) if s.contains("f(name)"))));
}

#[test]
fn test_variables_lock_and_cast() {
    let src = r#"
        var name[str] = ["gopa"]; var num = [50]; var fval[float] = [0.18393]; var empty[int] = [int];
        lock var locked_v = ["ooo"]; lock num;
        write[name]; write[cast[num, str]]; write[cast[num, string]]; write[fval]; write[empty];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["gopa", "50", "50", "0.18393", "0"]);
    assert!(run_source_captured("lock var x = [1]; x = 2;", vec![], None).is_err());
}

#[test]
fn test_control_flow_and_loops() {
    let src = r#"
        if[1 = 1] then { write["pandi"]; } else if { write["gopa"]; } else { write["ooo"]; };
        var i = [0];
        while[i < 3] then { i = i + 1; if[i = 2] then { break[]; }; };
        write[i];
        loop[3] { write["hai :3"]; };
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["pandi", "2", "hai :3", "hai :3", "hai :3"]);
}

#[test]
fn test_sets_and_functions() {
    let src = r#"
        set["jara"] { case[1] { write[1]; }; case[2] { write[":D"]; }; case[3] { write["haiwa"]; }; };
        var r = [jara[1]]; write[r]; jara[2];
        define gopal[a, b | somethinghere: c] { return[a + b + c] | [int]; };
        write[gopal[10, 20 | somethinghere: 5]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["1", "1", ":D", "35"]);
}

#[test]
fn test_classes_and_program_init() {
    let src = r#"
        class fruits[a, b, c, self] {
            define _loadout_ { self.a = a self.b = b self.c = c };
            define egg[self] { write[self.a] };
        };
        program initalize[] {
            var f = [fruits["apple", "banana", "cherry"]];
            f.egg[]; write[f.c];
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["apple", "cherry"]);
}

#[test]
fn test_labels_visibility_and_closures() {
    let src = r#"
        if[0 = 0] then (label: "gogo") { private var name[str] = ["meow"]; write[name]; };
        write[gogo.write];
        var name[str] = ["kaddy"](label: "ah"); write[name]; write[ah];
        define gopaal[a, b, c](label: "meow") { private var item[str] = ["oreo"]; return[f"i like f(item), f(a), f(b), f(c)"]; };
        write[meow.item]; write[meow["a", "ooo", "meow"]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("run failed");
    assert_eq!(host.output, vec!["meow", "meow", "kaddy", "kaddy", "oreo", "i like oreo, a, ooo, meow"]);
}

#[test]
fn test_lists_dics_stdlib_and_attempt_file() {
    let tmp = std::env::temp_dir().join(format!("ss_test_{}.txt", SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()));
    let p = tmp.to_string_lossy().replace('\\', "/");
    let src = format!(r#"
        get "ss.math";
        var list[list] = ["meow", "cats", "something"]; list.add["egg"]; list.append["toast"]; write[list[4]];
        var dih[dic] = [{{"pool": ":3", "meow": "cat", "number": 10}}]; write[dih["pool"]]; write[dih.number];
        attempt {{ file[m:"r" | p:"{p}.missing"]; }} handle[error] {{ write["caught"]; }};
        file[m:"w" | p:"{p}" | w:"hai :D"];
        write[file[mode;"read" | path:"{p}" | raw:False]];
        write[sqrt[16]];
    "#);
    let host = run_source_captured(&src, vec![], None).expect("run failed");
    let _ = fs::remove_file(&tmp);
    assert_eq!(host.output, vec!["toast", ":3", "10", "caught", "hai :D", "4"]);
}

#[test]
fn test_events_timers_input_random_and_line_jump() {
    let src = r#"
        write["hi"];
        line[line[1], col[1] | stopAt[loop: 2]];
        event something { write["meow"]; };
        run_event[something];
        write[input["echo: "]];
        start_timer<"1">[]; var t = [<timer | "1">]; timer<"1">[clear];
        var r = [<random[1, 10]>]; write[r >= 1 and r <= 10];
        write[<key | "a", was_pressed>]; write[<Mouse | x>];
    "#;
    let decoded = CompiledModule::from_bytes(&compile_source(src).unwrap().to_bytes()).unwrap();
    let mut host = BufferHostIo::new(vec!["echoed".into()]);
    host.key_states.insert(("a".into(), "was_pressed".into()), true);
    host.mouse_pos = (120, 240);
    Vm::new(decoded, &mut host, None).run().unwrap();
    assert_eq!(host.output, vec!["hi", "hi", "hi", "meow", "echoed", "True", "True", "120"]);
}
#[test]
fn test_multicore_branch_join_and_hardening() {
    let src = r#"
        define fib_work[n] {
            if[n <= 1] then { return[n]; };
            return[fib_work[n - 1] + fib_work[n - 2]];
        };
        define bad_worker[] {
            return[1 / 0];
        };
        write[cores[] >= 1];
        var t1 = [branch[fib_work, 10]];
        var t2 = [branch[fib_work, 12]];
        write[join[t1]];
        write[join[t2]];
        var tb = [branch[bad_worker]];
        attempt {
            write[join[tb]];
        } handle[err] {
            write["caught_worker_err"];
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("multicore test failed");
    assert_eq!(host.output, vec!["True", "55", "144", "caught_worker_err"]);
}

#[test]
fn test_gc_breaks_cycles() {
    let src = r#"
        loop[50] {
            var a[list] = [];
            var b[list] = [];
            a.add[b];
            b.add[a];
        };
        var freed = [gc[]];
        write[freed >= 50];
    "#;
    let host = run_source_captured(src, vec![], None).expect("gc test failed");
    assert_eq!(host.output, vec!["True"]);
}
#[test]
fn test_aot_native_build_and_run() {
    let tmp = std::env::temp_dir().join(format!("ss_aot_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("app.ss");
    let bin_path = tmp.join(if cfg!(windows) { "app.exe" } else { "app" });
    let src = r#"
        define fib[n] { if[n <= 1] then { return[n]; }; return[fib[n - 1] + fib[n - 2]]; };
        program initalize[] {
            var arr[list] = [5, 2, 9, 1];
            arr.sort[];
            write[arr];
            write[fib[10]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();
    spadescript::codegen_c::build_native_executable(&ss_path, &bin_path).expect("AOT build failed");
    let out = std::process::Command::new(&bin_path).output().expect("run native failed");
    assert!(out.status.success());
    let stdout = String::from_utf8_lossy(&out.stdout);
    let lines: Vec<&str> = stdout.lines().collect();
    assert_eq!(lines, vec!["[1, 2, 5, 9]", "55"]);
    let _ = fs::remove_dir_all(&tmp);
}
#[test]
fn test_function_hoisting_order_independent() {
    let src = r#"
        // Call functions, classes, sets, and events BEFORE their definitions
        mango[];
        write[is_even[6]];
        write[is_odd[5]];

        var b = [HoistedBox[21]];
        write[b.dbl[]];
        hoisted_set[2];
        run_event[hoisted_ev];

        define mango[] {
            write["hello world"];
        };

        define is_even[n] {
            if[n = 0] then { return[True]; };
            return[is_odd[n - 1]];
        };

        define is_odd[n] {
            if[n = 0] then { return[False]; };
            return[is_even[n - 1]];
        };

        class HoistedBox[v, self] {
            define _loadout_ { self.v = v };
            define dbl[self] { return[self.v * 2] };
        };

        set["hoisted_set"] {
            case[2] { write["set_ok"]; };
        };

        event hoisted_ev {
            write["ev_ok"];
        };

        program initalize[] {
            nested_bottom[];
            define nested_bottom[] {
                write["nested_ok"];
            };
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("hoisting test failed");
    assert_eq!(
        host.output,
        vec!["hello world", "True", "True", "42", "set_ok", "ev_ok", "nested_ok"]
    );
}
#[test]
fn test_ffi_persistent_vm_and_typed_lists() {
    use std::ffi::{CStr, CString, c_void};
    use std::os::raw::c_char;

    extern "C" fn capture_write(ud: *mut c_void, text: *const c_char) {
        let vec = unsafe { &mut *(ud as *mut Vec<String>) };
        let s = unsafe { CStr::from_ptr(text) }.to_string_lossy().into_owned();
        vec.push(s);
    }

    let src = CString::new(r#"
        public var pos_x[float] = [0.0];
        public var tick_count[int] = [0];
        public var items[list] = [9, 3, 7, 1];
        items.sort[];

        define on_process[dt] {
            pos_x = pos_x + 10.0 * dt;
            tick_count = tick_count + 1;
        };

        event ping {
            write[items];
            items.add["promoted"];
            write[items[4]];
        };
    "#).unwrap();

    let mut out_lines: Vec<String> = Vec::new();
    let vm = spadescript::ffi::ss_vm_new_from_source(src.as_ptr(), std::ptr::null());
    assert!(!vm.is_null());

    spadescript::ffi::ss_vm_set_callbacks(
        vm,
        spadescript::ffi::SpadeHostCallbacks {
            user_data: (&mut out_lines as *mut Vec<String>) as *mut c_void,
            write_line: Some(capture_write),
            query_key: None,
            query_mouse: None,
        },
    );
    assert_eq!(spadescript::ffi::ss_vm_run_init(vm), 0);

    let proc_fn = CString::new("on_process").unwrap();
    for _ in 0..60 {
        assert_eq!(spadescript::ffi::ss_vm_call_f64(vm, proc_fn.as_ptr(), 0.5), 0);
    }

    let gx = CString::new("pos_x").unwrap();
    let gt = CString::new("tick_count").unwrap();
    assert!((spadescript::ffi::ss_vm_get_global_f64(vm, gx.as_ptr(), -1.0) - 300.0).abs() < 1e-6);
    assert_eq!(spadescript::ffi::ss_vm_get_global_i64(vm, gt.as_ptr(), -1), 60);

    let ev = CString::new("ping").unwrap();
    assert_eq!(spadescript::ffi::ss_vm_fire_event(vm, ev.as_ptr()), 0);
    assert_eq!(out_lines, vec!["[1, 3, 7, 9]", "promoted"]);

    spadescript::ffi::ss_vm_free(vm);
}

#[test]
fn test_aot_unboxed_and_arena() {
    let tmp = std::env::temp_dir().join(format!("ss_aot_arena_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("tick.ss");
    let bin_path = tmp.join(if cfg!(windows) { "tick.exe" } else { "tick" });
    let src = r#"
        define sum_loop[n] {
            var i = [0];
            var acc = [0];
            while[i < n] then {
                acc = acc + i;
                i = i + 1;
            };
            return[acc];
        };
        program initalize[] {
            var k = [0];
            while[k < 500] then {
                var tmp = [f"frame_f(k)"];
                if[k = 499] then { write[tmp]; };
                k = k + 1;
            };
            gc[];
            write[sum_loop[101]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();
    spadescript::codegen_c::build_native_executable(&ss_path, &bin_path).expect("AOT build failed");
    let out = std::process::Command::new(&bin_path).output().expect("native run failed");
    assert!(out.status.success());
    let lines: Vec<&str> = std::str::from_utf8(&out.stdout).unwrap().lines().collect();
    assert_eq!(lines, vec!["frame_499", "5050"]);
    let _ = fs::remove_dir_all(&tmp);
}
#[test]
fn test_attributes_ignored_and_exported() {
    let src = r#"
        [ExportGroup["Movement Settings"]]
        [Export] var speed = [5];
        [Tool]
        define tick_move[x] {
            return[x + speed];
        };
        write[tick_move[10]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("attribute script failed");
    assert_eq!(host.output, vec!["15"]);

    let toks = spadescript::lexer::Lexer::new(src).tokenize().unwrap();
    let prog = spadescript::parser::Parser::new(toks).parse_program().unwrap();
    let json = spadescript::extract_attributes_json(&prog);
    assert!(json.contains("\"ExportGroup\""));
    assert!(json.contains("\"Export\""));
    assert!(json.contains("\"Tool\""));
}
#[test]
fn test_godot_csharp_style_attributes_metadata() {
    let src = r#"
        #region Editor Variables
        [ExportGroup("Movement Settings")]
        [Export] private var _baseSpeed[float] = [5.0];
        [Export(hint: "range", min: 1.0, max: 5.0)] private var _sprintMultiplier[float] = [1.8];
        [Export] public var _acceleration[float] = [15.0];
        #endregion

        write[_acceleration];
    "#;
    let host = run_source_captured(src, vec![], None).expect("attribute script failed");
    assert_eq!(host.output, vec!["15"]);

    let toks = spadescript::lexer::Lexer::new(src).tokenize().unwrap();
    let prog = spadescript::parser::Parser::new(toks).parse_program().unwrap();
    let json = spadescript::extract_attributes_json(&prog);
    assert!(json.contains("\"ok\":true"));
    assert!(json.contains("\"ExportGroup\""));
    assert!(json.contains("\"group\":\"Movement Settings\""));
    assert!(json.contains("\"name\":\"_baseSpeed\""));
    assert!(json.contains("\"type\":\"float\""));
    assert!(json.contains("\"visibility\":\"private\""));
    assert!(json.contains("\"default\":5"));
    assert!(json.contains("\"name\":\"_sprintMultiplier\""));
}
#[test]
fn test_qol_gamedev_and_native_ffi() {
    let src = r#"
        var mask = [0b0101_0010];
        var hexv = [0xFF_00];
        var big = [1_000_000];
        write[mask]; write[hexv]; write[big];

        var x = [10];
        x += 5;
        x++;
        x--;
        write[x];
        write[2 ** 5];

        var hp = [50];
        if [0 <= hp <= 100] write["in_range"];
        if [False] { write["no"]; } elif [hp = 50] { write["elif_ok"]; };

        var n = [null];
        write[n?.speed ?? 5.5];
        n ??= 99;
        write[n];
        write[hp > 20 ? "alive" : "dead"];

        var rc = [0];
        repeat [3] { rc += 1; };
        write[rc];

        var arr[list] = [10, 20, 30, 40];
        write[arr[-1]];
        write[20 in arr];
        write[99 not in arr];

        var sum = [0];
        for [v in arr] {
            if [v = 20] continue;
            sum += v;
        };
        write[sum];

        struct Weapon { var name; var dmg = 25; };
        var w = [Weapon["Sword"]];
        write[w.name];
        write[w.dmg];

        var mult = match "ice" { "ice" => 2, _ => 1 };
        write[mult];

        define dbl[v] { return[v * 2]; };
        define add_n[v, k] { return[v + k]; };
        write[5 |> dbl |> add_n[3]];

        var vec = [[10, 20, 30]];
        write[vec.XZ];

        var [a, b, c] = vec;
        write[a + b + c];
        write["=" * 4];

        var s = [" 12,34 "];
        write[s.Trim[].Split[","][1].ToInt[]];
    "#;
    let host = run_source_captured(src, vec![], None).expect("QoL test failed");
    assert_eq!(
        host.output,
        vec![
            "82", "65280", "1000000", "15", "32", "in_range", "elif_ok",
            "5.5", "99", "alive", "3", "40", "True", "True", "80",
            "Sword", "25", "2", "13", "[10, 30]", "60", "====", "34"
        ]
    );
}

#[test]
fn test_native_c_abi_dispatch_and_runtime_span() {
    use std::ffi::{CStr, CString, c_void};
    use std::os::raw::c_char;

    extern "C" fn mock_godot_dispatch(_ud: *mut c_void, name: *const c_char, args: *const spadescript::ffi::SpadeCValue, argc: usize) -> spadescript::ffi::SpadeCValue {
        let fname = unsafe { CStr::from_ptr(name) }.to_string_lossy();
        let slice = unsafe { std::slice::from_raw_parts(args, argc) };
        if fname == "GD.Add2" && slice.len() == 2 {
            let a = unsafe { slice[0].val.i };
            let b = unsafe { slice[1].val.i };
            return spadescript::ffi::SpadeCValue {
                tag: spadescript::ffi::SpadeCTag::Int as u8,
                val: spadescript::ffi::SpadeCUnion { i: a + b },
            };
        }
        spadescript::ffi::SpadeCValue::default()
    }

    let src = CString::new("public var res = [GD.Add2[17, 25]];").unwrap();
    let vm = spadescript::ffi::ss_vm_new_from_source(src.as_ptr(), std::ptr::null());
    assert!(!vm.is_null());
    spadescript::ffi::ss_vm_register_native(vm, Some(mock_godot_dispatch), std::ptr::null_mut());
    assert_eq!(spadescript::ffi::ss_vm_run_init(vm), 0);
    let rname = CString::new("res").unwrap();
    assert_eq!(spadescript::ffi::ss_vm_get_global_i64(vm, rname.as_ptr(), -1), 42);
    spadescript::ffi::ss_vm_free(vm);
}
#[test]
fn test_command_registry_and_desugar_plugins() {
    let src = r#"
        // 1. Block commands (desugared in src/desugar.rs)
        var x = [5];
        unless[x = 10] {
            write["unless_ok"];
        };
        until[x = 8] {
            x += 1;
        };
        write[x];

        var tries = [0];
        retry[3] {
            tries += 1;
            if[tries < 2] { error["transient"]; };
            write["retry_ok"];
        };

        // 2. Statement + expression commands (desugared in src/desugar.rs)
        var a = [10];
        var b = [99];
        swap[a, b];
        write[a];
        write[b];
        write[clamp[150, 0, 100]];
        write[lerp[10.0, 20.0, 0.25]];
        write[min[7, 3]];
        write[max[7, 3]];
        write[between[5, 1, 10]];

        // 3. Runtime custom commands (registered in src/commands.rs)
        write[sign[-42]];
        write[join_str[["a", "b", "c"], "-"]];
        var cmds = [list_commands[]];
        write["now_ms" in cmds];
        write[now_ms[] > 0];
    "#;
    let host = run_source_captured(src, vec![], None).expect("command system test failed");
    assert_eq!(
        host.output,
        vec![
            "unless_ok", "8", "retry_ok",
            "99", "10", "100", "12.5", "3", "7", "True",
            "-1", "a-b-c", "True", "True"
        ]
    );

    // 4. Native AOT parity for desugared + c_emit commands
    let tmp = std::env::temp_dir().join(format!("ss_cmd_aot_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("cmds.ss");
    let bin_path = tmp.join(if cfg!(windows) { "cmds.exe" } else { "cmds" });
    let aot_src = r#"
        var p = [1];
        var q = [2];
        swap[p, q];
        unless[p = 1] { write[p]; };
        write[clamp[-5, 0, 10]];
        write[lerp[0.0, 100.0, 0.5]];
        write[sign[-9]];
    "#;
    fs::write(&ss_path, aot_src).unwrap();
    spadescript::codegen_c::build_native_executable(&ss_path, &bin_path).expect("AOT command build failed");
    let out = std::process::Command::new(&bin_path).output().unwrap();
    assert!(out.status.success());
    let lines: Vec<&str> = std::str::from_utf8(&out.stdout).unwrap().lines().collect();
    assert_eq!(lines, vec!["2", "0", "50", "-1"]);
    let _ = fs::remove_dir_all(&tmp);
}
#[test]
fn test_so_and_dll_compilation() {
    let tmp = std::env::temp_dir().join(format!("ss_so_dll_test_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("lib_test.ss");
    let so_path = tmp.join("lib_test.so");
    let dll_path = tmp.join("lib_test.dll");

    let src = r#"
        define add_pair[a, b] { return[a + b]; };
        program initalize[] {
            write[add_pair[19, 23]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();

    // 1. Build Linux shared object .so and verify via direct dlopen
    spadescript::codegen_c::build_native_shared_object(&ss_path, &so_path).expect("build-so failed");
    assert!(so_path.is_file(), "Shared object .so was not generated");

    #[cfg(unix)]
    unsafe {
        unsafe extern "C" {
            fn dlopen(filename: *const std::os::raw::c_char, flag: std::os::raw::c_int) -> *mut std::ffi::c_void;
            fn dlsym(handle: *mut std::ffi::c_void, symbol: *const std::os::raw::c_char) -> *mut std::ffi::c_void;
            fn dlclose(handle: *mut std::ffi::c_void) -> std::os::raw::c_int;
        }
        let cpath = std::ffi::CString::new(so_path.to_str().unwrap()).unwrap();
        let h = dlopen(cpath.as_ptr(), 2);
        assert!(!h.is_null(), "dlopen failed on generated .so");
        let sym = dlsym(h, std::ffi::CString::new("spadescript_entry").unwrap().as_ptr());
        assert!(!sym.is_null(), "spadescript_entry symbol not found in .so");
        let entry: extern "C" fn() -> std::os::raw::c_int = std::mem::transmute(sym);
        assert_eq!(entry(), 0);
        dlclose(h);
    }

    // 2. Cross-compile Windows DLL
    spadescript::codegen_c::build_native_windows_dll(&ss_path, &dll_path).expect("build-dll failed");
    assert!(dll_path.is_file(), "Windows DLL was not generated");
    let dll_bytes = fs::read(&dll_path).unwrap();
    assert!(dll_bytes.starts_with(b"MZ"), "Windows DLL missing MZ header");

    let _ = fs::remove_dir_all(&tmp);
}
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
#[test]
fn test_universal_extension_layer() {
    let src = r#"
        var pos[Vector2] = [[10.0, 20.0]];
        var world[Node3D] = [null];
        write[pos[0]];

        struct Weapon { var name; var dmg = 30; };
        var w[Weapon] = [Weapon["Excalibur"]];
        write[w.name];

        var nums = [10, 20, 30,];
        write[nums.sum[]];
        write[nums.reverse[]];
        write[["a", "b", "c",].join["-"]];

        write["hello".reverse[]];
        write["spadescript".starts_with["spade"]];
        write["engine.dll".ends_with[".dll"]];

        write[255.to_hex[]];
        write[10.to_bin[]];
        var pi_val = 3.14159;
        write[pi_val.round[2]];

        var d = {
            "name": "hero",
            "lvl": 5,
        };
        write[d["name"]];

        if [True] {
            write["if_no_semi_ok"];
        }

        bench {
            var sum = [0];
            loop[100] { sum += 1; };
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("universal extension test failed");
    let out = host.output;
    assert!(out.contains(&"10".to_string()) || out.contains(&"10.0".to_string()));
    assert!(out.contains(&"Excalibur".to_string()));
    assert!(out.contains(&"60".to_string()));
    assert!(out.contains(&"[30, 20, 10]".to_string()));
    assert!(out.contains(&"a-b-c".to_string()));
    assert!(out.contains(&"olleh".to_string()));
    assert!(out.contains(&"True".to_string()));
    assert!(out.contains(&"0xff".to_string()));
    assert!(out.contains(&"0b1010".to_string()));
    assert!(out.contains(&"3.14".to_string()));
    assert!(out.contains(&"hero".to_string()));
    assert!(out.contains(&"if_no_semi_ok".to_string()));
}

#[test]
fn test_dom_reading_and_json_layer() {
    let src = r##"
        var html = "<html><body class='home'><div id='main'><h1>Hello <b>World</b></h1><p class='intro'>Go <a href='/a?x=1&amp;y=2' class='btn primary'>link A</a></p><ul><li>one<li>two<li class='last'>three</ul></div></body></html>";
        var doc = dom.parse[html];
        write[doc.tag];
        write[dom.query[doc, "h1"].text];
        var link = doc.query["a.btn"];
        write[link.attr["href"]];
        write[link.attr["nope"]];
        write[doc.query_all["li:not(.last)"].len[]];
        write[doc.query["#main"].elements[].len[]];
        var data = { "name": "hero", "tags": ["a", "b"], "n": 3 };
        var back = json.parse[data.to_json[]];
        write[back.name];
        write[json.stringify[[1, 2, 3]]];
        write[json.parse[json.stringify[doc.query["ul"]]].tag];
        write[html.parse_html[].query["b"].text];
    "##;
    let host = run_source_captured(src, vec![], None).expect("dom layer test failed");
    let out = host.output;
    assert!(out.contains(&"#document".to_string()));
    assert!(out.contains(&"Hello World".to_string()));
    assert!(out.contains(&"/a?x=1&y=2".to_string()));
    assert!(out.contains(&"null".to_string()));
    assert!(out.contains(&"2".to_string()));
    assert!(out.contains(&"3".to_string()));
    assert!(out.contains(&"hero".to_string()));
    assert!(out.contains(&"[1,2,3]".to_string()));
    assert!(out.contains(&"ul".to_string()));
    assert!(out.contains(&"World".to_string()));
}

#[test]
fn test_dom_html_support_v2() {
    let src = r##"
        var page = "<html><head><title>Shop &amp; Co</title><meta name='description' content='Best shop'></head><body><h1>Items &euro;5</h1><table><tr><th>Name</th><th>Price</th></tr><tr><td>Pen</td><td>1</td></tr><tr><td>Ink</td><td>4</td></tr></table><a href='/home'>Home</a> <a href='/buy' class='btn'>Buy <b>now</b></a><form action='/order' method='post'><input name='qty' value='2'><select name='size'><option value='s'>S<option value='m' selected>M</select></form></body></html>";
        var doc = dom.parse[page];
        write[dom.title[doc]];
        write[dom.meta[doc].description];
        write[dom.query[doc, "h1"].text];
        write[dom.links[doc]];
        write[dom.table[doc]];
        write[dom.records[doc]];
        write[dom.forms[doc][0].fields[1].value];
        write[doc.query["body:has(> table)"].tag];
        write[doc.query_all["tr:nth-child(2n+1)"].len[]];
        var list = dom.create["ul", { "id": "menu" }];
        list.append_child[dom.create["li", "one"]];
        list.append_child[dom.create["li", { "class": "hot" }, "two"]];
        list.prepend_child[dom.create["li", "zero"]];
        write[list.html[]];
        write[list.text];
        var hot = list.query["li.hot"];
        hot.add_class["big"];
        hot.set_attr["data-id", 42];
        write[hot.html[]];
        list.remove_child[list.query["li"]];
        write[dom.text[list]];
        write[dom.remove_all[doc, "a"]];
        write[doc.query_all["a"].len[]];
    "##;
    let host = run_source_captured(src, vec![], None).expect("dom html v2 test failed");
    let out = host.output;
    let has = |s: &str| assert!(out.contains(&s.to_string()), "missing output: {s}");
    has("Shop & Co");
    has("Best shop");
    has("Items \u{20ac}5");
    has(r#"[{"text": "Home", "href": "/home"}, {"text": "Buy now", "href": "/buy"}]"#);
    has(r#"[["Name", "Price"], ["Pen", "1"], ["Ink", "4"]]"#);
    has(r#"[{"Name": "Pen", "Price": "1"}, {"Name": "Ink", "Price": "4"}]"#);
    has("m");
    has("body");
    has(r#"<ul id="menu"><li>zero</li><li>one</li><li class="hot">two</li></ul>"#);
    has("zeroonetwo");
    has(r#"<li class="hot big" data-id="42">two</li>"#);
    has("onetwo");
}
