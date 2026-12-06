#!/usr/bin/env python3
"""
fix_patch_attributes11.py — Fixes the `metadata` match arm inside `match cmd`
in src/main.rs so it evaluates cleanly to Result<(), SpadeError>, then runs
patch_attributes.py.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

bad_branch = (
    r'"metadata" => {\n'
    r'            if let Some(path) = args.get(2) {\n'
    r'                if let Ok(src) = std::fs::read_to_string(path) {\n'
    r'                    let toks = spadescript::lexer::Lexer::new(&src).tokenize();\n'
    r'                    if let (Ok(toks), Ok(prog)) = (toks, spadescript::parser::Parser::new(spadescript::lexer::Lexer::new(&src).tokenize().unwrap_or_default()).parse_program()) {\n'
    r'                        let _ = toks;\n'
    r'                        println!("{}", spadescript::extract_attributes_json(&prog));\n'
    r'                        result = Ok(());\n'
    r'                    }\n'
    r'                }\n'
    r'            }\n'
    r'            result\n'
    r'        }\n'
    r'        \1'
)

good_branch = (
    r'"metadata" => {\n'
    r'            let src = fs::read_to_string(&input_path).map_err(|e| {\n'
    r'                SpadeError::compile(format!("Failed to read \'{}\': {e}", input_path.display()), None)\n'
    r'            })?;\n'
    r'            let toks = spadescript::lexer::Lexer::new(&src).tokenize()?;\n'
    r'            let prog = spadescript::parser::Parser::new(toks).parse_program()?;\n'
    r'            println!("{}", spadescript::extract_attributes_json(&prog));\n'
    r'            Ok(())\n'
    r'        }\n'
    r'        \1'
)

assert bad_branch in txt, "bad_branch not found in patch_attributes.py"
txt = txt.replace(bad_branch, good_branch, 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes11.py updated patch_attributes.py cleanly.")
