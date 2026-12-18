//! Single-file Runtime Command Registry for SpadeScript.
//!
//! ============================================================================
//! HOW TO ADD A NEW RUNTIME COMMAND WITHOUT EDITING THE COMPILER OR VM:
//!   1. Write a handler function `fn cmd_your_name(...) -> Result<Value, SpadeError>`
//!   2. Add 1 `CommandDef { ... }` entry to `COMMANDS` below.
//!   3. Done! It automatically works in scripts, `.ssbc`, `check`, and namespaces
//!      (use `"ns.name"` to auto-create a namespace `ns.name[...]`).
//! ============================================================================

use crate::span::SpadeError;
use crate::vm::{ListData, Value};
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;
use std::time::{SystemTime, UNIX_EPOCH};

pub type CommandHandler = fn(
    receiver: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError>;

pub struct CommandDef {
    pub name: &'static str,
    pub doc: &'static str,
    pub handler: CommandHandler,
    /// Optional C expression emitter for Native AOT (`codegen_c.rs`).
    /// If `None`, Native AOT cleanly falls back to the FastVM when this command is used.
    pub c_emit: Option<fn(args: &[String]) -> Result<String, SpadeError>>,
}

pub const COMMANDS: &[CommandDef] = &[
    CommandDef {
        name: "now_ms",
        doc: "Returns current Unix epoch time in milliseconds (int).",
        handler: cmd_now_ms,
        c_emit: None,
    },
    CommandDef {
        name: "env_get",
        doc: "Reads environment variable `env_get[\"NAME\" | default: \"\"]`.",
        handler: cmd_env_get,
        c_emit: None,
    },
    CommandDef {
        name: "sign",
        doc: "Returns -1, 0, or 1 matching the sign of a number.",
        handler: cmd_sign,
        c_emit: Some(c_emit_sign),
    },
    CommandDef {
        name: "join_str",
        doc: "Joins a list into a string: `join_str[list, \", \"]`.",
        handler: cmd_join_str,
        c_emit: None,
    },
    CommandDef {
        name: "list_commands",
        doc: "Returns a list of all registered custom runtime command names.",
        handler: cmd_list_commands,
        c_emit: None,
    },
];

pub fn lookup_command(name: &str) -> Option<&'static CommandDef> {
    COMMANDS.iter().find(|c| c.name == name)
}

/// Collects dotted commands (e.g. `"sys.env"`) under namespace `"sys"`.
pub fn namespace_members(ns: &str) -> Vec<(&'static str, &'static str)> {
    let prefix = format!("{ns}.");
    COMMANDS
        .iter()
        .filter_map(|c| c.name.strip_prefix(&prefix).map(|member| (member, c.name)))
        .collect()
}

pub fn dispatch_command(
    name: &str,
    receiver: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let def = lookup_command(name)
        .ok_or_else(|| SpadeError::runtime(format!("Unknown custom command '{name}'")))?;
    (def.handler)(receiver, args, named)
}

// ---------------------------------------------------------------------------
// Command Handlers
// ---------------------------------------------------------------------------

fn cmd_now_ms(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as i64)
        .unwrap_or(0);
    Ok(Value::Int(ms))
}

fn cmd_env_get(
    _rec: Option<Value>,
    args: Vec<Value>,
    named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let key = args
        .first()
        .map(|v| v.to_spade_string())
        .ok_or_else(|| SpadeError::runtime("env_get[key] expects a variable name"))?;
    let mut nmap: HashMap<String, Value> = named.into_iter().collect();
    let fallback = nmap
        .remove("default")
        .map(|v| v.to_spade_string())
        .unwrap_or_default();
    let val = std::env::var(&key).unwrap_or(fallback);
    Ok(Value::Str(Rc::new(val)))
}

fn cmd_sign(_rec: Option<Value>, args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let v = args.first().ok_or_else(|| SpadeError::runtime("sign[x] expects 1 number"))?;
    match v {
        Value::Int(i) => Ok(Value::Int(i.signum())),
        Value::Float(f) => Ok(Value::Int(if *f > 0.0 { 1 } else if *f < 0.0 { -1 } else { 0 })),
        other => Err(SpadeError::runtime(format!("sign[] expects int or float, got {}", other.type_name()))),
    }
}

fn c_emit_sign(args: &[String]) -> Result<String, SpadeError> {
    let a0 = args.first().map(String::as_str).unwrap_or("ss_int(0)");
    Ok(format!(
        "({{ SSVal _sv = ({a0}); double _fv = (_sv.tag == SS_INT) ? (double)_sv.as.i : _sv.as.f; ss_int(_fv > 0.0 ? 1LL : (_fv < 0.0 ? -1LL : 0LL)); }})"
    ))
}

fn cmd_join_str(
    _rec: Option<Value>,
    args: Vec<Value>,
    _named: Vec<(String, Value)>,
) -> Result<Value, SpadeError> {
    let Some(Value::List(list_rc)) = args.first() else {
        return Err(SpadeError::runtime("join_str[list, sep] expects a list as arg 1"));
    };
    let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_default();
    let parts: Vec<String> = list_rc
        .borrow()
        .to_vec_cloned()
        .into_iter()
        .map(|v| v.to_spade_string())
        .collect();
    Ok(Value::Str(Rc::new(parts.join(&sep))))
}

fn cmd_list_commands(_rec: Option<Value>, _args: Vec<Value>, _named: Vec<(String, Value)>) -> Result<Value, SpadeError> {
    let items: Vec<Value> = COMMANDS
        .iter()
        .map(|c| Value::Str(Rc::new(c.name.to_string())))
        .collect();
    Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(items)))))
}
