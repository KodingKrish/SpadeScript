#!/usr/bin/env python3
"""
patch_universal_extensions.py — Installs the Universal Safe Extension Layer:
  1. Open Type System (ValueType::Custom(String) accepts any type name in var x[Type])
  2. Primitive Extension Methods in src/commands.rs (list.*, str.*, dic.*, int.*, float.*)
  3. Parser Syntax Tolerance (optional semicolons after }, trailing commas, generic block commands)
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "vm.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_universal_ext"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("src", "tests"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)


def restore() -> None:
    for rel in ("src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        if s.is_dir():
            shutil.copytree(s, d)


# ---------------------------------------------------------------------------
# 1. src/ast.rs — ValueType::Custom(String)
# ---------------------------------------------------------------------------
def patch_ast() -> None:
    ap = ROOT / "src" / "ast.rs"
    txt = ap.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_ty = """#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ValueType { Str, Int, List, Dic, Raw, Float, Null, Bool }

impl ValueType {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "str" | "string" => Some(Self::Str), "int" => Some(Self::Int),
            "list" => Some(Self::List), "dic" => Some(Self::Dic),
            "raw" => Some(Self::Raw), "float" => Some(Self::Float),
            "null" => Some(Self::Null), "bool" => Some(Self::Bool),
            _ => None,
        }
    }
}"""

    new_ty = """#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ValueType {
    Str, Int, List, Dic, Raw, Float, Null, Bool,
    Custom(String),
}

impl ValueType {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "str" | "string" => Some(Self::Str), "int" => Some(Self::Int),
            "list" => Some(Self::List), "dic" => Some(Self::Dic),
            "raw" => Some(Self::Raw), "float" => Some(Self::Float),
            "null" => Some(Self::Null), "bool" => Some(Self::Bool),
            other => Some(Self::Custom(other.to_string())),
        }
    }
    pub fn name(&self) -> &str {
        match self {
            Self::Str => "str", Self::Int => "int", Self::List => "list",
            Self::Dic => "dic", Self::Raw => "raw", Self::Float => "float",
            Self::Null => "null", Self::Bool => "bool", Self::Custom(s) => s.as_str(),
        }
    }
}"""

    if "Custom(String)" not in txt:
        if old_ty not in txt:
            raise RuntimeError("Missing ValueType enum anchor in src/ast.rs")
        txt = txt.replace(old_ty, new_ty, 1)
        ap.write_text(txt, encoding="utf-8")
        print("  [ok]   src/ast.rs: ValueType::Custom(String) allows open type annotations")


# ---------------------------------------------------------------------------
# 2. src/bytecode.rs — Backward-compatible Custom type serialization
# ---------------------------------------------------------------------------
def patch_bytecode() -> None:
    bp = ROOT / "src" / "bytecode.rs"
    txt = bp.read_text(encoding="utf-8").replace("\r\n", "\n")

    old_ty_helpers = """fn ty_to_u8(t: ValueType) -> u8 {
    match t { ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3, ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7 }
}
fn u8_to_ty(v: u8) -> Result<ValueType, SpadeError> {
    match v {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        _ => Err(SpadeError::compile("Invalid ValueType", None)),
    }
}"""

    new_ty_helpers = """fn ty_to_u8(t: &ValueType) -> u8 {
    match t {
        ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3,
        ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7,
        ValueType::Custom(_) => 8,
    }
}
fn write_ty_spec(t: &ValueType, buf: &mut Vec<u8>) {
    match t {
        ValueType::Custom(s) => { buf.push(8); write_str(s, buf); }
        builtin => buf.push(ty_to_u8(builtin)),
    }
}
fn read_ty_spec(r: &mut ByteReader<'_>) -> Result<ValueType, SpadeError> {
    match r.read_u8()? {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        8 => Ok(ValueType::Custom(r.read_str()?)),
        _ => Err(SpadeError::compile("Invalid ValueType byte", None)),
    }
}
fn read_opt_ty_spec(r: &mut ByteReader<'_>) -> Result<Option<ValueType>, SpadeError> {
    if r.read_u8()? == 1 { Ok(Some(read_ty_spec(r)?)) } else { Ok(None) }
}"""

    if "write_ty_spec" not in txt:
        if old_ty_helpers not in txt:
            raise RuntimeError("Missing ty_to_u8 anchor in src/bytecode.rs")
        txt = txt.replace(old_ty_helpers, new_ty_helpers, 1)

        txt = txt.replace(
            "match forced_type { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) }",
            "match forced_type { Some(t) => { buf.push(1); write_ty_spec(t, buf); } None => buf.push(0) }",
        )
        txt = txt.replace(
            "OpCode::Return(rt) => { buf.push(43); match rt { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) } }",
            "OpCode::Return(rt) => { buf.push(43); match rt { Some(t) => { buf.push(1); write_ty_spec(t, buf); } None => buf.push(0) } }",
        )
        txt = txt.replace(
            "OpCode::Cast(t) => { buf.push(31); buf.push(ty_to_u8(*t)); }",
            "OpCode::Cast(t) => { buf.push(31); write_ty_spec(t, buf); }",
        )

        txt = txt.replace(
            "forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },",
            "forced_type: read_opt_ty_spec(r)?,",
        )
        txt = txt.replace(
            "43 => OpCode::Return(if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None }),",
            "43 => OpCode::Return(read_opt_ty_spec(r)?),",
        )
        txt = txt.replace(
            "31 => OpCode::Cast(u8_to_ty(r.read_u8()?)?),",
            "31 => OpCode::Cast(read_ty_spec(r)?),",
        )

        bp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/bytecode.rs: serialized Custom types backward-compatibly")


# ---------------------------------------------------------------------------
# 3. src/compiler.rs — Handle ValueType without Copy & NodeFigItem borrow
# ---------------------------------------------------------------------------
def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")

    txt = txt.replace(
        "fn emit_default_for_type(&self, ty: ValueType, chunk: &mut Chunk, span: Span) {\n        match ty {",
        "fn emit_default_for_type(&self, ty: &ValueType, chunk: &mut Chunk, span: Span) {\n        match ty {",
    )
    if "ValueType::Custom(_)" not in txt:
        txt = txt.replace(
            "ValueType::Dic => { chunk.emit(OpCode::MakeDic(0), span.line, span.col); }",
            "ValueType::Dic => { chunk.emit(OpCode::MakeDic(0), span.line, span.col); }\n"
            "            ValueType::Custom(_) => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }",
        )

    txt = txt.replace("forced_type: *forced_type", "forced_type: forced_type.clone()")
    txt = txt.replace("Some(t) => self.emit_default_for_type(*t, chunk, *span),", "Some(t) => self.emit_default_for_type(t, chunk, *span),")
    txt = txt.replace("else if let Some(ft) = forced_type { self.emit_default_for_type(*ft, chunk, decl.span); prepop_keys.push(name.clone()); }",
                      "else if let Some(ft) = forced_type { self.emit_default_for_type(ft, chunk, decl.span); prepop_keys.push(name.clone()); }")
    txt = txt.replace("chunk.emit(OpCode::Return(*ret_type), span.line, span.col);",
                      "chunk.emit(OpCode::Return(ret_type.clone()), span.line, span.col);")
    txt = txt.replace("Expr::TypeDefault(t, _) => self.emit_default_for_type(*t, chunk, span),",
                      "Expr::TypeDefault(t, _) => self.emit_default_for_type(t, chunk, span),")
    txt = txt.replace("chunk.emit(OpCode::Cast(*target), span.line, span.col);",
                      "chunk.emit(OpCode::Cast(target.clone()), span.line, span.col);")

    # Fix NodeFig borrowing
    txt = txt.replace("forced_type: *ty, init: ty.map(|t| Expr::TypeDefault(t, sp))",
                      "forced_type: ty.clone(), init: ty.as_ref().map(|t| Expr::TypeDefault(t.clone(), sp))")

    cp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/compiler.rs: updated for cloned ValueType & custom default emission")


# ---------------------------------------------------------------------------
# 4. src/codegen_c.rs — Handle non-Copy ValueType
# ---------------------------------------------------------------------------
def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")

    txt = txt.replace("if *t != ValueType::Int", "if t != &ValueType::Int")
    txt = txt.replace("*forced_type == Some(ValueType::Int)", "forced_type.as_ref() == Some(&ValueType::Int)")
    txt = txt.replace("*forced_type = Some(ValueType::Int)", "forced_type = Some(ValueType::Int)")

    cg.write_text(txt, encoding="utf-8")
    print("  [ok]   src/codegen_c.rs: updated references for non-Copy ValueType")


# ---------------------------------------------------------------------------
# 5. src/lib.rs — Attribute JSON metadata export with custom types
# ---------------------------------------------------------------------------
def patch_lib() -> None:
    lp = ROOT / "src" / "lib.rs"
    txt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")

    txt = txt.replace(
        "let ty = forced_type.map(|t| format!(\"{t:?}\").to_lowercase()).unwrap_or_else(|| \"auto\".into());",
        "let ty = forced_type.as_ref().map(|t| t.name().to_string()).unwrap_or_else(|| \"auto\".into());",
    )
    lp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/lib.rs: updated extract_attributes_json for TypeSpec name")


# ---------------------------------------------------------------------------
# 6. src/vm.rs — Dynamic custom type checking & primitive method dispatch
# ---------------------------------------------------------------------------
def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1) Open type validation in matches_type
    old_matches = """    pub fn matches_type(&self, ty: ValueType) -> bool {
        matches!((self, ty),
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool))
    }"""

    new_matches = """    pub fn matches_type(&self, ty: &ValueType) -> bool {
        match (self, ty) {
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool) => true,
            (Value::Null, ValueType::Custom(_)) => true,
            (val, ValueType::Custom(custom_name)) => {
                if custom_name == "Vector2" {
                    matches!(val, Value::List(l) if l.borrow().len() == 2)
                } else if custom_name == "Vector3" {
                    matches!(val, Value::List(l) if l.borrow().len() == 3)
                } else if custom_name == "Callable" {
                    matches!(val, Value::Function(_) | Value::Builtin(_) | Value::BoundMethod(_) | Value::NativeCallable(_))
                } else if let Value::Namespace(ns) = val {
                    let b = ns.borrow();
                    if let Some(Value::Str(t)) = b.members.get("__type").or_else(|| b.members.get("__class")) {
                        t.as_str() == custom_name.as_str()
                    } else {
                        true
                    }
                } else {
                    true
                }
            }
            _ => false,
        }
    }"""

    if "ValueType::Custom(custom_name)" not in txt:
        if old_matches not in txt:
            raise RuntimeError("Missing matches_type anchor in src/vm.rs")
        txt = txt.replace(old_matches, new_matches, 1)

    # 2) cast_value signature & custom types
    txt = txt.replace("fn cast_value(val: Value, target: ValueType) -> Result<Value, SpadeError> {\n    Ok(match target {",
                      "fn cast_value(val: Value, target: &ValueType) -> Result<Value, SpadeError> {\n    Ok(match target {")
    if "Cannot cast {} to {}" not in txt:
        txt = txt.replace(
            "ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!(\"Cannot cast {} to dic\", o.type_name()))) },",
            "ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!(\"Cannot cast {} to dic\", o.type_name()))) },\n"
            "        ValueType::Custom(_) => if val.matches_type(target) { val } else { return Err(SpadeError::runtime(format!(\"Cannot cast {} to {}\", val.type_name(), target.name()))); },",
        )

    # 3) assign_slot & exec_return & DeclareLocal & DeclareVar
    txt = txt.replace("if let Some(ft) = slot.forced_type && !value.matches_type(ft) {\n        return Err(SpadeError::runtime(format!(\"Type mismatch assigning '{name}': expected {ft:?}, got {}\", value.type_name())));",
                      "if let Some(ft) = &slot.forced_type && !value.matches_type(ft) {\n        return Err(SpadeError::runtime(format!(\"Type mismatch assigning '{name}': expected {}, got {}\", ft.name(), value.type_name())));")
    txt = txt.replace("if let Some(rt) = ret_type && !val.matches_type(rt) { val = cast_value(val, *rt)?; }",
                      "if let Some(rt) = &ret_type && !val.matches_type(rt) { val = cast_value(val, rt)?; }")
    txt = txt.replace("if let Some(ft) = forced_type && !value.matches_type(*ft) {",
                      "if let Some(ft) = forced_type && !value.matches_type(ft) {")
    txt = txt.replace("s.forced_type = *forced_type;", "s.forced_type = forced_type.clone();")
    txt = txt.replace("forced_type: *forced_type", "forced_type: forced_type.clone()")
    txt = txt.replace("s.locked, s.forced_type)", "s.locked, s.forced_type.clone())")
    txt = txt.replace("OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, *target)?); }",
                      "OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, target)?); }")
    txt = txt.replace("exec_return(*ret_type)", "exec_return(ret_type.as_ref())")
    txt = txt.replace("fn exec_return(&mut self, ret_type: Option<ValueType>)",
                      "fn exec_return(&mut self, ret_type: Option<&ValueType>)")

    # 4) Dynamic primitive method extension hooks inside _ => { ... } blocks
    hook_list = '''_ => {
                    let custom_cmd = format!("list.{field}");
                    if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                        return Ok(Value::BoundMethod(Rc::new((
                            obj,
                            MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                        ))));
                    }
                    return Err(SpadeError::runtime(format!("List has no method '{field}'")));
                }'''
    txt = txt.replace('_ => return Err(SpadeError::runtime(format!("List has no method \'{field}\'"))),', hook_list, 1)

    hook_str = '''_ => {
                let custom_cmd = format!("str.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Str has no method '{field}'")))
            }'''
    txt = txt.replace('_ => Err(SpadeError::runtime(format!("Str has no method \'{field}\'"))),', hook_str, 1)

    hook_dic = '''_ => {
                if let Some((_, v)) = d.borrow().iter().find(|(k, _)| k == field) {
                    return Ok(v.clone());
                }
                let custom_cmd = format!("dic.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Dic has no key '{field}'")))
            }'''
    txt = txt.replace('_ => d.borrow().iter().find(|(k, _)| k == field).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Dic has no key \'{field}\'"))),', hook_dic, 1)

    hook_scalars = '''            Value::Int(_) => {
                let custom_cmd = format!("int.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Int has no method '{field}'")))
            }
            Value::Float(_) => {
                let custom_cmd = format!("float.{field}");
                if let Some(c) = crate::commands::lookup_command(&custom_cmd) {
                    return Ok(Value::BoundMethod(Rc::new((
                        obj,
                        MethodTarget::Builtin(BuiltinKind::Custom(c.name)),
                    ))));
                }
                Err(SpadeError::runtime(format!("Float has no method '{field}'")))
            }
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),'''
    txt = txt.replace('other => Err(SpadeError::runtime(format!("Cannot access member \'{field}\' on {}", other.type_name()))),', hook_scalars, 1)

    vp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/vm.rs: added open type checks and primitive method extension hooks")


# ---------------------------------------------------------------------------
# 7. src/commands.rs — Add built-in primitive extension methods (safe insertion)
# ---------------------------------------------------------------------------
def patch_commands() -> None:
    cp = ROOT / "src" / "commands.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")

    if '"list.sum"' not in txt:
        start_const = txt.find("pub const COMMANDS: &[CommandDef] = &[")
        if start_const == -1:
            raise RuntimeError("Missing pub const COMMANDS in src/commands.rs")
        end_slice = txt.find("\n];", start_const)
        if end_slice == -1:
            raise RuntimeError("Missing end of COMMANDS slice in src/commands.rs")

        extra_defs = r'''    CommandDef {
        name: "list.sum",
        doc: "Sums all numbers in a list: [1, 2, 3].sum[].",
        handler: cmd_list_sum,
        c_emit: None,
    },
    CommandDef {
        name: "list.reverse",
        doc: "Returns reversed list: [1, 2, 3].reverse[].",
        handler: cmd_list_reverse,
        c_emit: None,
    },
    CommandDef {
        name: "list.join",
        doc: "Joins list elements into a string: [\"a\", \"b\"].join[\"-\"].",
        handler: cmd_list_join_method,
        c_emit: None,
    },
    CommandDef {
        name: "str.reverse",
        doc: "Reverses a string: \"hello\".reverse[].",
        handler: cmd_str_reverse,
        c_emit: None,
    },
    CommandDef {
        name: "str.starts_with",
        doc: "Checks prefix: \"hello\".starts_with[\"he\"].",
        handler: cmd_str_starts_with,
        c_emit: None,
    },
    CommandDef {
        name: "str.ends_with",
        doc: "Checks suffix: \"hello\".ends_with[\"lo\"].",
        handler: cmd_str_ends_with,
        c_emit: None,
    },
    CommandDef {
        name: "dic.invert",
        doc: "Inverts keys and values of a dictionary.",
        handler: cmd_dic_invert,
        c_emit: None,
    },
    CommandDef {
        name: "int.to_hex",
        doc: "Formats integer as hex string: 255.to_hex[].",
        handler: cmd_int_to_hex,
        c_emit: None,
    },
    CommandDef {
        name: "int.to_bin",
        doc: "Formats integer as binary string: 10.to_bin[].",
        handler: cmd_int_to_bin,
        c_emit: None,
    },
    CommandDef {
        name: "float.round",
        doc: "Rounds float to N decimal digits: 3.14159.round[2].",
        handler: cmd_float_round,
        c_emit: None,
    },
'''
        extra_impls = r'''
fn cmd_list_sum(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".sum[] expects list receiver"));
    };
    let mut is_float = false;
    let mut sum_f = 0.0f64;
    let mut sum_i = 0i64;
    for v in lrc.borrow().to_vec_cloned() {
        match v {
            Value::Int(i) => { sum_i += i; sum_f += i as f64; }
            Value::Float(f) => { is_float = true; sum_f += f; }
            _ => return Err(SpadeError::runtime(".sum[] elements must be int or float")),
        }
    }
    if is_float { Ok(Value::Float(sum_f)) } else { Ok(Value::Int(sum_i)) }
}

fn cmd_list_reverse(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".reverse[] expects list receiver"));
    };
    let mut items = lrc.borrow().to_vec_cloned();
    items.reverse();
    Ok(Value::List(Rc::new(RefCell::new(ListData::from_values(items)))))
}

fn cmd_list_join_method(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::List(lrc)) = rec else {
        return Err(SpadeError::runtime(".join[] expects list receiver"));
    };
    let sep = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    let s: Vec<String> = lrc.borrow().to_vec_cloned().into_iter().map(|v| v.to_spade_string()).collect();
    Ok(Value::Str(Rc::new(s.join(&sep))))
}

fn cmd_str_reverse(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let rev: String = s.chars().rev().collect();
    Ok(Value::Str(Rc::new(rev)))
}

fn cmd_str_starts_with(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let pat = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    Ok(Value::Bool(s.starts_with(&pat)))
}

fn cmd_str_ends_with(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let s = rec.as_ref().map(|v| v.to_spade_string()).unwrap_or_default();
    let pat = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
    Ok(Value::Bool(s.ends_with(&pat)))
}

fn cmd_dic_invert(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let Some(Value::Dic(drc)) = rec else {
        return Err(SpadeError::runtime(".invert[] expects dic receiver"));
    };
    let out: Vec<(String, Value)> = drc.borrow().iter().map(|(k, v)| (v.to_spade_string(), Value::Str(Rc::new(k.clone())))).collect();
    Ok(Value::Dic(Rc::new(RefCell::new(out))))
}

fn cmd_int_to_hex(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match rec {
        Some(Value::Int(i)) => Ok(Value::Str(Rc::new(format!("{i:#x}")))),
        _ => Err(SpadeError::runtime(".to_hex[] expects int receiver")),
    }
}

fn cmd_int_to_bin(rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    match rec {
        Some(Value::Int(i)) => Ok(Value::Str(Rc::new(format!("{i:#b}")))),
        _ => Err(SpadeError::runtime(".to_bin[] expects int receiver")),
    }
}

fn cmd_float_round(rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let val = match rec {
        Some(Value::Float(f)) => f,
        Some(Value::Int(i)) => i as f64,
        _ => return Err(SpadeError::runtime(".round[] expects float/int receiver")),
    };
    let digits = args.first().and_then(|v| match v { Value::Int(i) => Some(*i as i32), _ => None }).unwrap_or(0);
    let factor = 10.0f64.powi(digits);
    let rounded = (val * factor).round() / factor;
    Ok(Value::Float(rounded))
}
'''
        txt = txt[:end_slice] + extra_defs + txt[end_slice:]
        txt += extra_impls
        cp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/commands.rs: added extension methods for list.*, str.*, dic.*, int.*, float.*")


# ---------------------------------------------------------------------------
# 8. src/parser.rs — Syntax tolerance & generic block commands
# ---------------------------------------------------------------------------
def patch_parser() -> None:
    pp = ROOT / "src" / "parser.rs"
    txt = pp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # Fix forced_type move
    txt = txt.replace(
        "if self.peek().kind == TokenKind::LBracket { Some(self.parse_bracket_initializer(forced_type)?) } else { Some(self.parse_expr()?) }",
        "if self.peek().kind == TokenKind::LBracket { Some(self.parse_bracket_initializer(forced_type.clone())?) } else { Some(self.parse_expr()?) }",
    )
    txt = txt.replace(
        "forced_type.map(|t| Expr::TypeDefault(t, span))",
        "forced_type.as_ref().map(|t| Expr::TypeDefault(t.clone(), span))",
    )

    old_block_arm = """                } else if self.peek().kind == TokenKind::LBrace {
                    if let Expr::BracketCall { callee, args, span: cspan } = lhs {
                        let block = self.parse_block()?;
                        Ok(Stmt::BracketBlockCall { callee: *callee, args, block, span: cspan })
                    } else {
                        Err(SpadeError::parse("Unexpected '{' after expression", self.peek().span))
                    }
                } else {"""

    new_block_arm = """                } else if self.peek().kind == TokenKind::LBrace {
                    let block = self.parse_block()?;
                    match lhs {
                        Expr::BracketCall { callee, args, span: cspan } => {
                            Ok(Stmt::BracketBlockCall { callee: *callee, args, block, span: cspan })
                        }
                        Expr::Ident(name, ispan) => {
                            Ok(Stmt::BracketBlockCall {
                                callee: Expr::Ident(name, ispan),
                                args: Vec::new(),
                                block,
                                span: ispan,
                            })
                        }
                        _ => Err(SpadeError::parse("Unexpected '{' after expression", self.peek().span)),
                    }
                } else {"""

    if "Expr::Ident(name, ispan) => {" not in txt:
        if old_block_arm not in txt:
            raise RuntimeError("Missing BracketBlockCall arm in src/parser.rs")
        txt = txt.replace(old_block_arm, new_block_arm, 1)

    txt = txt.replace(
        """                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    if self.peek().kind == TokenKind::DotDotDot {""",
        """                while !self.is_eof() && self.peek().kind != TokenKind::RBracket {
                    self.skip_semis();
                    if self.peek().kind == TokenKind::RBracket { break; }
                    if self.peek().kind == TokenKind::DotDotDot {""",
    )
    txt = txt.replace(
        """                while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
                    let key = self.parse_expr()?;
                    self.expect(TokenKind::Colon)?;
                    entries.push((key, self.parse_expr()?));
                    if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
                }""",
        """                while !self.is_eof() && self.peek().kind != TokenKind::RBrace {
                    self.skip_semis();
                    if self.peek().kind == TokenKind::RBrace { break; }
                    let key = self.parse_expr()?;
                    self.expect(TokenKind::Colon)?;
                    entries.push((key, self.parse_expr()?));
                    self.skip_semis();
                    if self.peek().kind == TokenKind::Comma { self.advance(); } else { break; }
                }""",
    )

    pp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/parser.rs: added block commands without [], trailing comma & semicolon tolerance")


# ---------------------------------------------------------------------------
# 9. Integration Tests
# ---------------------------------------------------------------------------
def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_universal_extension_layer" in txt:
        print("  [skip] tests/spadescript_tests.rs already has universal extension test")
        return

    extra = r'''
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
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_universal_extension_layer")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        patch_ast()
        patch_bytecode()
        patch_compiler()
        patch_codegen_c()
        patch_lib()
        patch_vm()
        patch_commands()
        patch_parser()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/2] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/2] Building release binary (cargo build --release) ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and exe.is_file():
            shutil.copy2(exe, dist_lin)
            os.chmod(dist_lin, 0o755)

        print("\n=== UNIVERSAL SAFE EXTENSION LAYER INSTALLED & VERIFIED ===")
        print("  - Open types: var x[Vector3], var y[CustomType] always valid")
        print("  - Extension methods: list.*, str.*, dic.*, int.*, float.* in src/commands.rs")
        print("  - Syntax tolerance: optional } semicolons & trailing commas accepted")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Installation failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())