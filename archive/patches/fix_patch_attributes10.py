#!/usr/bin/env python3
"""
fix_patch_attributes10.py — Fixes Lexer/Parser::new calls in
tests/spadescript_tests.rs and the `metadata` match arm return type in
src/main.rs inside patch_attributes.py, then runs it.
"""

from pathlib import Path

p = Path("patch_attributes.py")
txt = p.read_text(encoding="utf-8")

old_main_branch = (
    r'"metadata" => {\n'
    r'            if let Some(path) = args.get(2) {\n'
    r'                if let Ok(src) = std::fs::read_to_string(path) {\n'
    r'                    if let (Ok(toks), Ok(prog)) = (spadescript::lexer::Lexer::new(&src).tokenize(), spadescript::parser::Parser::new(spadescript::lexer::Lexer::new(&src).tokenize().unwrap_or_default()).parse_program()) {\n'
    r'                        println!("{}", spadescript::extract_attributes_json(&prog));\n'
    r'                        return;\n'
    r'                    }\n'
    r'                }\n'
    r'            }\n'
    r'        }\n'
    r'        \1'
)

new_main_branch = (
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

assert old_main_branch in txt, "old_main_branch not found in patch_attributes.py"
txt = txt.replace(old_main_branch, new_main_branch, 1)

old_test_calls = (
    '    let toks = spadescript::lexer::Lexer::new(src).unwrap().tokenize().unwrap();\n'
    '    let prog = spadescript::parser::Parser::new(toks).unwrap().parse_program().unwrap();'
)
new_test_calls = (
    '    let toks = spadescript::lexer::Lexer::new(src).tokenize().unwrap();\n'
    '    let prog = spadescript::parser::Parser::new(toks).parse_program().unwrap();'
)
assert old_test_calls in txt, "old_test_calls not found in patch_attributes.py"
txt = txt.replace(old_test_calls, new_test_calls, 1)

compile(txt, str(p), "exec")
p.write_text(txt, encoding="utf-8")
print("[ok] fix_patch_attributes10.py updated patch_attributes.py cleanly.")
