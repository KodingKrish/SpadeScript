#!/usr/bin/env python3
import subprocess
import sys
from pathlib import Path

p = Path("patch_gamedev_3fixes.py")
txt = p.read_text(encoding="utf-8")

old_block_start = "    # Builtin List methods"
old_block_end = '    vp.write_text(txt, encoding="utf-8")'

s_idx = txt.find(old_block_start)
e_idx = txt.find(old_block_end, s_idx)
if s_idx == -1 or e_idx == -1:
    raise RuntimeError("Could not locate Builtin List methods block in patch_gamedev_3fixes.py")

new_block = r'''    # Builtin List / Dic / Str methods & cast/rebase (resilient regex matching)
    sp = ROOT / "src" / "stdlib.rs"
    stxt = sp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ListSort" not in stxt:
        stxt = stxt.replace("ListClear,", "ListClear, ListSort,", 1)
        sp.write_text(stxt, encoding="utf-8")

    if '"sort" => BuiltinKind::ListSort' not in txt:
        txt = re.sub(
            r'("clear"\s*=>\s*BuiltinKind::ListClear,)',
            r'\1\n                    "sort" => BuiltinKind::ListSort,',
            txt,
            count=1,
        )

    txt, n_add = re.subn(
        r"BuiltinKind::ListAdd\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::ListAdd => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                {
                    let mut l = list.borrow_mut();
                    for item in args { l.push(item); }
                }
                Ok(Value::List(list))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_add != 1:
        raise RuntimeError("Could not patch BuiltinKind::ListAdd in src/vm.rs")

    txt, n_rem = re.subn(
        r"BuiltinKind::ListRemove\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                list.borrow_mut().remove_checked(idx)
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_rem != 1:
        raise RuntimeError("Could not patch BuiltinKind::ListRemove in src/vm.rs")

    sort_arm = """BuiltinKind::ListSort => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().sort();
                Ok(Value::List(list))
            }"""
    if "BuiltinKind::ListSort" in txt:
        txt = re.sub(r"BuiltinKind::ListSort\s*=>\s*\{.*?\n            \}", sort_arm, txt, count=1, flags=re.DOTALL)
    else:
        txt = re.sub(
            r"(BuiltinKind::ListClear\s*=>\s*\{.*?\n            \})",
            r"\1\n            " + sort_arm,
            txt,
            count=1,
            flags=re.DOTALL,
        )

    txt, n_dk = re.subn(
        r"BuiltinKind::DicKeys\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(dic.borrow().iter().map(|(k, _)| Value::Str(Rc::new(k.clone()))).collect())))))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_dk != 1:
        raise RuntimeError("Could not patch BuiltinKind::DicKeys in src/vm.rs")

    txt, n_sp = re.subn(
        r"BuiltinKind::StrSplit\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(s.split(&sep).map(|p| Value::Str(Rc::new(p.to_string()))).collect())))))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_sp != 1:
        raise RuntimeError("Could not patch BuiltinKind::StrSplit in src/vm.rs")

    txt = re.sub(
        r"Value::List\(l\)\s*=>\s*for v in l\.borrow_mut\(\)\.iter_mut\(\)\s*\{[^}]*\},",
        """Value::List(l) => if let ListData::Mixed(items) = &mut *l.borrow_mut() {
            for v in items.iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        },""",
        txt,
        count=1,
        flags=re.DOTALL,
    )

    txt, n_cl = re.subn(
        r"ValueType::List\s*=>\s*match val\s*\{.*?\n        \},",
        """ValueType::List => match val {
            Value::List(l) => Value::List(l),
            Value::Str(s) => Value::List(Rc::new(RefCell::new(ListData::Mixed(s.chars().map(|c| Value::Str(Rc::new(c.to_string()))).collect())))),
            o => Value::List(Rc::new(RefCell::new(ListData::from_values(vec![o])))),
        },""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_cl != 1:
        raise RuntimeError("Could not patch ValueType::List in cast_value")

'''

updated = txt[:s_idx] + new_block + txt[e_idx:]
compile(updated, str(p), "exec")
p.write_text(updated, encoding="utf-8")
print("[ok] Patched patch_gamedev_3fixes.py cleanly. Executing it now...\n")
sys.exit(subprocess.run([sys.executable, str(p)]).returncode)
