use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

fn temp_script_path(name: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before unix epoch")
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("spadescript_attr_test_{nanos}"));
    fs::create_dir_all(&dir).expect("failed to create temp test dir");
    dir.join(name)
}

fn run_spadescript(args: &[&str]) -> std::process::Output {
    let bin = env!("CARGO_BIN_EXE_spadescript");
    Command::new(bin)
        .args(args)
        .output()
        .expect("failed to execute spadescript binary")
}

#[test]
fn standalone_meow_and_godot_style_attributes_do_not_trigger_e0004() {
    let script = temp_script_path("attr_test.ss");
    let source = r#"
[Meow]

mango[];

define mango[] {
    write["hello world"];
};

[ExportGroup("Movement Settings")]
[Export]
define speed[] {
    write["5.0"];
};
"#;
    fs::write(&script, source).expect("failed to write test script");

    let script_str = script.to_str().expect("invalid temp path");
    let check_out = run_spadescript(&["check", script_str]);
    let run_out = run_spadescript(&["run", script_str]);

    let _ = fs::remove_file(&script);
    if let Some(parent) = script.parent() {
        let _ = fs::remove_dir_all(parent);
    }

    let check_stderr = String::from_utf8_lossy(&check_out.stderr);
    let check_stdout = String::from_utf8_lossy(&check_out.stdout);
    assert!(
        check_out.status.success(),
        "`spadescript check` failed:\nstdout: {check_stdout}\nstderr: {check_stderr}"
    );
    assert!(
        !check_stdout.contains("E0004") && !check_stderr.contains("E0004"),
        "unexpected E0004 in check output:\nstdout: {check_stdout}\nstderr: {check_stderr}"
    );

    let run_stderr = String::from_utf8_lossy(&run_out.stderr);
    let run_stdout = String::from_utf8_lossy(&run_out.stdout);
    assert!(
        run_out.status.success(),
        "`spadescript run` failed:\nstdout: {run_stdout}\nstderr: {run_stderr}"
    );
    assert!(
        !run_stdout.contains("E0004") && !run_stderr.contains("E0004"),
        "unexpected E0004 in run output:\nstdout: {run_stdout}\nstderr: {run_stderr}"
    );
    assert!(
        run_stdout.contains("hello world"),
        "expected stdout to contain 'hello world', got:\n{run_stdout}"
    );
}
