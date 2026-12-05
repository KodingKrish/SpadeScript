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
