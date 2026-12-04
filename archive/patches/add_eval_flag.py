#!/usr/bin/env python3
"""
Add inline code execution (`spadescript -e 'write["gello"];'`) to src/main.rs.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
MAIN_RS = ROOT / "src" / "main.rs"


def main() -> int:
    if not MAIN_RS.is_file():
        print(f"[FAIL] Not found: {MAIN_RS}")
        return 1

    txt = MAIN_RS.read_text(encoding="utf-8")
    if 'args[1] == "-e"' in txt or 'args[1] == "--eval"' in txt:
        print("[SKIP] Inline -e/--eval support already present in src/main.rs.")
        return 0

    old_usage = r'''         "spadescript disasm <file.ss|file.ssbc>\n\
         "spadescript tokens <file.ss> [--json]"'''
    new_usage = r'''         "spadescript disasm <file.ss|file.ssbc>\n\
         "spadescript tokens <file.ss> [--json]\n\
         "spadescript -e '<code>'"'''

    if old_usage in txt:
        txt = txt.replace(old_usage, new_usage, 1)

    target = '''    let args: Vec<String> = env::args().collect();
    if args.len() < 3 { print_usage(); process::exit(1); }'''

    replacement = '''    let args: Vec<String> = env::args().collect();
    if args.len() >= 3 && (args[1] == "-e" || args[1] == "--eval") {
        let code = args[2..].join(" ");
        let mut host = StdHostIo;
        if let Err(err) = compile_source(&code).and_then(|m| Vm::new(m, &mut host, None).run()) {
            eprintln!("{err}");
            process::exit(1);
        }
        return;
    }
    if args.len() < 3 { print_usage(); process::exit(1); }'''

    if target not in txt:
        print("[FAIL] Could not find argument check anchor in src/main.rs.")
        return 1

    txt = txt.replace(target, replacement, 1)
    MAIN_RS.write_text(txt, encoding="utf-8")
    print("[OK] Added -e / --eval support to src/main.rs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
