#!/usr/bin/env python3
"""
patch_command_system.py — Installs the two-layer extensible command architecture
for SpadeScript v0.1.6:
  1. src/commands.rs — Single-file runtime CommandRegistry (0 core edits to add commands)
  2. src/desugar.rs  — Single-file AST syntax/block-command rewriter (VM + AOT parity)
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
BACKUP = ROOT / ".upgrade_backup_cmdsys"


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
# 1. src/commands.rs — Single-File Runtime Command Registry
# ---------------------------------------------------------------------------
COMMANDS_RS = r'''//! Single-file Runtime Command Registry for SpadeScript.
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
'''

# ---------------------------------------------------------------------------
# 2. src/desugar.rs — Single-File AST Syntax & Block-Command Macro Layer
# ---------------------------------------------------------------------------
DESUGAR_RS = r'''//! Single-file AST Desugar & Macro Pass for SpadeScript.
//!
//! Runs immediately after `Parser::parse_program()` for BOTH the FastVM
//! (`compile_source`) and Native AOT (`compile_to_c`).
//!
//! ============================================================================
//! HOW TO ADD A NEW SYNTAX OR BLOCK COMMAND WITHOUT TOUCHING THE COMPILER:
//!   - Block commands (`my_cmd[args] { ... }`): add an arm to `expand_block_command`
//!   - Statement commands (`my_stmt[a, b];`): add an arm to `expand_stmt_call`
//!   - Expression commands (`my_expr[a, b]`): add an arm to `expand_expr_call`
//!
//! Because this pass rewrites into frozen core AST nodes (`if`, `while`, `var`,
//! `attempt`, binary ops, ternary), bytecode, VM, and Native AOT all get your
//! new command automatically with zero divergence.
//! ============================================================================

use crate::ast::*;
use crate::span::{Span, SpadeError};

struct DesugarCtx {
    next_id: usize,
}

impl DesugarCtx {
    fn new() -> Self {
        Self { next_id: 1 }
    }

    fn fresh(&mut self, prefix: &str) -> String {
        let id = self.next_id;
        self.next_id += 1;
        format!("__dsg_{prefix}_{id}")
    }
}

pub fn desugar_program(program: &mut Program) -> Result<(), SpadeError> {
    let mut ctx = DesugarCtx::new();
    let old = std::mem::take(&mut program.statements);
    program.statements = desugar_stmt_list(old, &mut ctx)?;
    Ok(())
}

fn desugar_stmt_list(stmts: Vec<Stmt>, ctx: &mut DesugarCtx) -> Result<Vec<Stmt>, SpadeError> {
    let mut out = Vec::with_capacity(stmts.len());
    for s in stmts {
        out.extend(desugar_stmt(s, ctx)?);
    }
    Ok(out)
}

fn desugar_fn_decl(mut decl: FnDecl, ctx: &mut DesugarCtx) -> Result<FnDecl, SpadeError> {
    decl.body = desugar_stmt_list(decl.body, ctx)?;
    for sf in &mut decl.subfunctions {
        sf.body = desugar_stmt_list(std::mem::take(&mut sf.body), ctx)?;
    }
    Ok(decl)
}

fn desugar_stmt(stmt: Stmt, ctx: &mut DesugarCtx) -> Result<Vec<Stmt>, SpadeError> {
    match stmt {
        // -----------------------------------------------------------------
        // Generic Block Command Hook: `name[args] { block }`
        // -----------------------------------------------------------------
        Stmt::BracketBlockCall { callee, args, block, span } => {
            let block = desugar_stmt_list(block, ctx)?;
            let args = desugar_call_args(args, ctx)?;
            let callee = desugar_expr(callee, ctx)?;
            if let Expr::Ident(ref name, _) = callee
                && let Some(expanded) = expand_block_command(name, &args, &block, span, ctx)?
            {
                return Ok(expanded);
            }
            Ok(vec![Stmt::BracketBlockCall { callee, args, block, span }])
        }

        // -----------------------------------------------------------------
        // Statement-level Call Hook: `name[args];`
        // -----------------------------------------------------------------
        Stmt::ExprStmt { expr, span } => {
            let expr = desugar_expr(expr, ctx)?;
            if let Expr::BracketCall { ref callee, ref args, span: cspan } = expr
                && let Expr::Ident(ref name, _) = **callee
                && let Some(expanded) = expand_stmt_call(name, args, cspan, ctx)?
            {
                return Ok(expanded);
            }
            Ok(vec![Stmt::ExprStmt { expr, span }])
        }

        // -----------------------------------------------------------------
        // Recursive traversal across core AST statements
        // -----------------------------------------------------------------
        Stmt::VarDecl { attributes, visibility, locked, name, forced_type, init, label, span } => {
            let init = init.map(|e| desugar_expr(e, ctx)).transpose()?;
            Ok(vec![Stmt::VarDecl { attributes, visibility, locked, name, forced_type, init, label, span }])
        }
        Stmt::Assign { mut target, value, span } => {
            target = match target {
                AssignTarget::Var(n) => AssignTarget::Var(n),
                AssignTarget::Field { object, field } => AssignTarget::Field { object: desugar_expr(object, ctx)?, field },
                AssignTarget::Index { object, index } => AssignTarget::Index {
                    object: desugar_expr(object, ctx)?,
                    index: desugar_expr(index, ctx)?,
                },
            };
            Ok(vec![Stmt::Assign { target, value: desugar_expr(value, ctx)?, span }])
        }
        Stmt::If { branches, else_branch, label, span } => {
            let mut new_branches = Vec::with_capacity(branches.len());
            for (c, b) in branches {
                new_branches.push((c.map(|e| desugar_expr(e, ctx)).transpose()?, desugar_stmt_list(b, ctx)?));
            }
            let else_branch = else_branch.map(|b| desugar_stmt_list(b, ctx)).transpose()?;
            Ok(vec![Stmt::If { branches: new_branches, else_branch, label, span }])
        }
        Stmt::While { cond, body, label, span } => Ok(vec![Stmt::While {
            cond: desugar_expr(cond, ctx)?,
            body: desugar_stmt_list(body, ctx)?,
            label,
            span,
        }]),
        Stmt::Loop { count, body, label, span } => Ok(vec![Stmt::Loop {
            count: desugar_expr(count, ctx)?,
            body: desugar_stmt_list(body, ctx)?,
            label,
            span,
        }]),
        Stmt::ForIn { var_name, iterable, body, label, span } => Ok(vec![Stmt::ForIn {
            var_name,
            iterable: desugar_expr(iterable, ctx)?,
            body: desugar_stmt_list(body, ctx)?,
            label,
            span,
        }]),
        Stmt::UnpackVarDecl { visibility, locked, names, init, span } => Ok(vec![Stmt::UnpackVarDecl {
            visibility,
            locked,
            names,
            init: desugar_expr(init, ctx)?,
            span,
        }]),
        Stmt::Assert { cond, msg, span } => Ok(vec![Stmt::Assert {
            cond: desugar_expr(cond, ctx)?,
            msg: msg.map(|m| desugar_expr(m, ctx)).transpose()?,
            span,
        }]),
        Stmt::SetDecl { name, cases, span } => {
            let mut new_cases = Vec::with_capacity(cases.len());
            for (ce, cb) in cases {
                new_cases.push((desugar_expr(ce, ctx)?, desugar_stmt_list(cb, ctx)?));
            }
            Ok(vec![Stmt::SetDecl { name, cases: new_cases, span }])
        }
        Stmt::DefineFn(decl) => Ok(vec![Stmt::DefineFn(desugar_fn_decl(decl, ctx)?)]),
        Stmt::Return { value, ret_type, span } => Ok(vec![Stmt::Return {
            value: value.map(|e| desugar_expr(e, ctx)).transpose()?,
            ret_type,
            span,
        }]),
        Stmt::ProgramInit { name, body, label, span } => Ok(vec![Stmt::ProgramInit {
            name,
            body: desugar_stmt_list(body, ctx)?,
            label,
            span,
        }]),
        Stmt::ClassDecl { attributes, visibility, name, params, methods, span } => {
            let mut new_methods = Vec::with_capacity(methods.len());
            for m in methods {
                new_methods.push(desugar_fn_decl(m, ctx)?);
            }
            Ok(vec![Stmt::ClassDecl { attributes, visibility, name, params, methods: new_methods, span }])
        }
        Stmt::AttemptHandle { try_body, err_var, handle_body, span } => Ok(vec![Stmt::AttemptHandle {
            try_body: desugar_stmt_list(try_body, ctx)?,
            err_var,
            handle_body: desugar_stmt_list(handle_body, ctx)?,
            span,
        }]),
        Stmt::EventDecl { attributes, visibility, name, body, span } => Ok(vec![Stmt::EventDecl {
            attributes,
            visibility,
            name,
            body: desugar_stmt_list(body, ctx)?,
            span,
        }]),
        Stmt::BracketDef { name, params, body, span } => Ok(vec![Stmt::BracketDef {
            name,
            params,
            body: desugar_stmt_list(body, ctx)?,
            span,
        }]),
        Stmt::LabelAssign { visibility, label, target_var, init, span } => Ok(vec![Stmt::LabelAssign {
            visibility,
            label,
            target_var,
            init: init.map(|e| desugar_expr(e, ctx)).transpose()?,
            span,
        }]),
        other => Ok(vec![other]),
    }
}

fn desugar_call_args(args: Vec<CallArg>, ctx: &mut DesugarCtx) -> Result<Vec<CallArg>, SpadeError> {
    args.into_iter()
        .map(|a| match a {
            CallArg::Positional(e) => Ok(CallArg::Positional(desugar_expr(e, ctx)?)),
            CallArg::Named { key, value } => Ok(CallArg::Named { key, value: desugar_expr(value, ctx)? }),
        })
        .collect()
}

fn desugar_expr(expr: Expr, ctx: &mut DesugarCtx) -> Result<Expr, SpadeError> {
    match expr {
        Expr::BracketCall { callee, args, span } => {
            let callee = Box::new(desugar_expr(*callee, ctx)?);
            let args = desugar_call_args(args, ctx)?;
            if let Expr::Ident(ref name, _) = *callee
                && let Some(expanded) = expand_expr_call(name, &args, span, ctx)?
            {
                return Ok(expanded);
            }
            Ok(Expr::BracketCall { callee, args, span })
        }
        Expr::Spread { expr, span } => Ok(Expr::Spread { expr: Box::new(desugar_expr(*expr, ctx)?), span }),
        Expr::Lambda { param, body, span } => Ok(Expr::Lambda { param, body: Box::new(desugar_expr(*body, ctx)?), span }),
        Expr::ListLit(items, span) => {
            let mut out = Vec::with_capacity(items.len());
            for it in items { out.push(desugar_expr(it, ctx)?); }
            Ok(Expr::ListLit(out, span))
        }
        Expr::DicLit(entries, span) => {
            let mut out = Vec::with_capacity(entries.len());
            for (k, v) in entries { out.push((desugar_expr(k, ctx)?, desugar_expr(v, ctx)?)); }
            Ok(Expr::DicLit(out, span))
        }
        Expr::FString(parts, span) => {
            let mut out = Vec::with_capacity(parts.len());
            for p in parts {
                out.push(match p {
                    FStrPart::Text(t) => FStrPart::Text(t),
                    FStrPart::Interp(e) => FStrPart::Interp(desugar_expr(e, ctx)?),
                });
            }
            Ok(Expr::FString(out, span))
        }
        Expr::Unary { op, expr, span } => Ok(Expr::Unary { op, expr: Box::new(desugar_expr(*expr, ctx)?), span }),
        Expr::Binary { left, op, right, span } => Ok(Expr::Binary {
            left: Box::new(desugar_expr(*left, ctx)?),
            op,
            right: Box::new(desugar_expr(*right, ctx)?),
            span,
        }),
        Expr::Member { object, field, span } => Ok(Expr::Member { object: Box::new(desugar_expr(*object, ctx)?), field, span }),
        Expr::SafeMember { object, field, span } => Ok(Expr::SafeMember { object: Box::new(desugar_expr(*object, ctx)?), field, span }),
        Expr::Ternary { cond, then_expr, else_expr, span } => Ok(Expr::Ternary {
            cond: Box::new(desugar_expr(*cond, ctx)?),
            then_expr: Box::new(desugar_expr(*then_expr, ctx)?),
            else_expr: Box::new(desugar_expr(*else_expr, ctx)?),
            span,
        }),
        Expr::NullCoalesce { left, right, span } => Ok(Expr::NullCoalesce {
            left: Box::new(desugar_expr(*left, ctx)?),
            right: Box::new(desugar_expr(*right, ctx)?),
            span,
        }),
        Expr::Match { scrutinee, arms, span } => {
            let scrutinee = Box::new(desugar_expr(*scrutinee, ctx)?);
            let mut new_arms = Vec::with_capacity(arms.len());
            for (pat, val) in arms {
                new_arms.push((pat.map(|p| desugar_expr(p, ctx)).transpose()?, desugar_expr(val, ctx)?));
            }
            Ok(Expr::Match { scrutinee, arms: new_arms, span })
        }
        Expr::Dbg { expr, span } => Ok(Expr::Dbg { expr: Box::new(desugar_expr(*expr, ctx)?), span }),
        Expr::Cast { expr, target, span } => Ok(Expr::Cast { expr: Box::new(desugar_expr(*expr, ctx)?), target, span }),
        Expr::TypeOf(inner, span) => Ok(Expr::TypeOf(Box::new(desugar_expr(*inner, ctx)?), span)),
        other => Ok(other),
    }
}

// ===========================================================================
// BUILT-IN SYNTAX & BLOCK COMMAND REWRITE PLUGINS (Add new commands here!)
// ===========================================================================

fn pos_arg(args: &[CallArg], idx: usize) -> Option<&Expr> {
    args.iter().filter_map(|a| match a {
        CallArg::Positional(e) => Some(e),
        CallArg::Named { .. } => None,
    }).nth(idx)
}

fn expr_to_target(e: &Expr) -> Option<AssignTarget> {
    match e {
        Expr::Ident(n, _) => Some(AssignTarget::Var(n.clone())),
        Expr::Member { object, field, .. } => Some(AssignTarget::Field { object: (**object).clone(), field: field.clone() }),
        Expr::BracketCall { callee, args, .. } if args.len() == 1 => {
            if let CallArg::Positional(idx) = &args[0] {
                Some(AssignTarget::Index { object: (**callee).clone(), index: idx.clone() })
            } else {
                None
            }
        }
        _ => None,
    }
}

fn expand_block_command(
    name: &str,
    args: &[CallArg],
    block: &[Stmt],
    span: Span,
    ctx: &mut DesugarCtx,
) -> Result<Option<Vec<Stmt>>, SpadeError> {
    match name {
        // `unless[cond] { ... }` -> `if[!cond] then { ... }`
        "unless" => {
            let cond = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile("unless[cond] { ... } expects 1 condition", Some(span)))?
                .clone();
            let negated = Expr::Unary { op: UnaryOp::Not, expr: Box::new(cond), span };
            Ok(Some(vec![Stmt::If {
                branches: vec![(Some(negated), block.to_vec())],
                else_branch: None,
                label: None,
                span,
            }]))
        }

        // `until[cond] { ... }` -> `while[!cond] then { ... }`
        "until" => {
            let cond = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile("until[cond] { ... } expects 1 condition", Some(span)))?
                .clone();
            let negated = Expr::Unary { op: UnaryOp::Not, expr: Box::new(cond), span };
            Ok(Some(vec![Stmt::While {
                cond: negated,
                body: block.to_vec(),
                label: None,
                span,
            }]))
        }

        // `retry[n] { ... }` -> retries block up to `n` times on runtime error
        "retry" => {
            let count_expr = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile("retry[count] { ... } expects a count", Some(span)))?
                .clone();
            let rem_var = ctx.fresh("retry_rem");
            let ok_var = ctx.fresh("retry_ok");
            let err_var = ctx.fresh("retry_err");

            let mut try_body = block.to_vec();
            try_body.push(Stmt::Assign {
                target: AssignTarget::Var(ok_var.clone()),
                value: Expr::Bool(true, span),
                span,
            });

            let handle_body = vec![
                Stmt::Assign {
                    target: AssignTarget::Var(rem_var.clone()),
                    value: Expr::Binary {
                        left: Box::new(Expr::Ident(rem_var.clone(), span)),
                        op: BinaryOp::Sub,
                        right: Box::new(Expr::Int(1, span)),
                        span,
                    },
                    span,
                },
                Stmt::If {
                    branches: vec![(
                        Some(Expr::Binary {
                            left: Box::new(Expr::Ident(rem_var.clone(), span)),
                            op: BinaryOp::Lte,
                            right: Box::new(Expr::Int(0, span)),
                            span,
                        }),
                        vec![Stmt::ExprStmt {
                            expr: Expr::BracketCall {
                                callee: Box::new(Expr::Ident("error".into(), span)),
                                args: vec![CallArg::Positional(Expr::Ident(err_var.clone(), span))],
                                span,
                            },
                            span,
                        }],
                    )],
                    else_branch: None,
                    label: None,
                    span,
                },
            ];

            let loop_cond = Expr::Binary {
                left: Box::new(Expr::Binary {
                    left: Box::new(Expr::Ident(rem_var.clone(), span)),
                    op: BinaryOp::Gt,
                    right: Box::new(Expr::Int(0, span)),
                    span,
                }),
                op: BinaryOp::And,
                right: Box::new(Expr::Unary {
                    op: UnaryOp::Not,
                    expr: Box::new(Expr::Ident(ok_var.clone(), span)),
                    span,
                }),
                span,
            };

            Ok(Some(vec![
                Stmt::VarDecl {
                    attributes: Vec::new(), visibility: Visibility::Default, locked: false,
                    name: rem_var, forced_type: Some(ValueType::Int), init: Some(count_expr), label: None, span,
                },
                Stmt::VarDecl {
                    attributes: Vec::new(), visibility: Visibility::Default, locked: false,
                    name: ok_var, forced_type: Some(ValueType::Bool), init: Some(Expr::Bool(false, span)), label: None, span,
                },
                Stmt::While {
                    cond: loop_cond,
                    body: vec![Stmt::AttemptHandle { try_body, err_var, handle_body, span }],
                    label: None,
                    span,
                },
            ]))
        }

        // `bench["label"] { ... }` -> measures elapsed ms and writes `[bench label] X ms`
        "bench" => {
            let label_expr = pos_arg(args, 0)
                .cloned()
                .unwrap_or_else(|| Expr::Str("block".into(), span));
            let lbl_var = ctx.fresh("bench_lbl");
            let ms_var = ctx.fresh("bench_ms");
            let tid_expr = Expr::Binary {
                left: Box::new(Expr::Str("__bench_".into(), span)),
                op: BinaryOp::Add,
                right: Box::new(Expr::Ident(lbl_var.clone(), span)),
                span,
            };

            let mut out = Vec::with_capacity(block.len() + 6);
            out.push(Stmt::VarDecl {
                attributes: Vec::new(), visibility: Visibility::Default, locked: false,
                name: lbl_var.clone(), forced_type: None, init: Some(label_expr), label: None, span,
            });
            out.push(Stmt::ExprStmt {
                expr: Expr::TimerCmd { id: Box::new(tid_expr.clone()), action: "start".into(), span },
                span,
            });
            out.extend(block.iter().cloned());
            out.push(Stmt::VarDecl {
                attributes: Vec::new(), visibility: Visibility::Default, locked: false,
                name: ms_var.clone(),
                forced_type: None,
                init: Some(Expr::Binary {
                    left: Box::new(Expr::TimerRead { id: Box::new(tid_expr.clone()), span }),
                    op: BinaryOp::Mul,
                    right: Box::new(Expr::Float(1000.0, span)),
                    span,
                }),
                label: None,
                span,
            });
            out.push(Stmt::ExprStmt {
                expr: Expr::TimerCmd { id: Box::new(tid_expr), action: "clear".into(), span },
                span,
            });
            out.push(Stmt::ExprStmt {
                expr: Expr::BracketCall {
                    callee: Box::new(Expr::Ident("write".into(), span)),
                    args: vec![CallArg::Positional(Expr::FString(
                        vec![
                            FStrPart::Text("[bench ".into()),
                            FStrPart::Interp(Expr::Ident(lbl_var, span)),
                            FStrPart::Text("] ".into()),
                            FStrPart::Interp(Expr::Ident(ms_var, span)),
                            FStrPart::Text(" ms".into()),
                        ],
                        span,
                    ))],
                    span,
                },
                span,
            });
            Ok(Some(out))
        }

        _ => Ok(None),
    }
}

fn expand_stmt_call(
    name: &str,
    args: &[CallArg],
    span: Span,
    ctx: &mut DesugarCtx,
) -> Result<Option<Vec<Stmt>>, SpadeError> {
    match name {
        // `swap[a, b];` -> temp-variable swap of two variables, fields, or list slots
        "swap" => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else {
                return Err(SpadeError::compile("swap[a, b] expects 2 assignable targets", Some(span)));
            };
            let (Some(ta), Some(tb)) = (expr_to_target(a), expr_to_target(b)) else {
                return Err(SpadeError::compile("swap[a, b] arguments must be variables, fields, or indices", Some(span)));
            };
            let tmp = ctx.fresh("swap");
            Ok(Some(vec![
                Stmt::VarDecl {
                    attributes: Vec::new(), visibility: Visibility::Default, locked: false,
                    name: tmp.clone(), forced_type: None, init: Some(a.clone()), label: None, span,
                },
                Stmt::Assign { target: ta, value: b.clone(), span },
                Stmt::Assign { target: tb, value: Expr::Ident(tmp, span), span },
            ]))
        }
        _ => Ok(None),
    }
}

fn expand_expr_call(
    name: &str,
    args: &[CallArg],
    span: Span,
    _ctx: &mut DesugarCtx,
) -> Result<Option<Expr>, SpadeError> {
    match name {
        // `lerp[a, b, t]` -> `a + (b - a) * t`
        "lerp" if args.len() == 3 => {
            let (Some(a), Some(b), Some(t)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let diff = Expr::Binary { left: Box::new(b.clone()), op: BinaryOp::Sub, right: Box::new(a.clone()), span };
            let scaled = Expr::Binary { left: Box::new(diff), op: BinaryOp::Mul, right: Box::new(t.clone()), span };
            Ok(Some(Expr::Binary { left: Box::new(a.clone()), op: BinaryOp::Add, right: Box::new(scaled), span }))
        }
        // `between[x, lo, hi]` -> `(x >= lo) and (x <= hi)`
        "between" if args.len() == 3 => {
            let (Some(x), Some(lo), Some(hi)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let c1 = Expr::Binary { left: Box::new(x.clone()), op: BinaryOp::Gte, right: Box::new(lo.clone()), span };
            let c2 = Expr::Binary { left: Box::new(x.clone()), op: BinaryOp::Lte, right: Box::new(hi.clone()), span };
            Ok(Some(Expr::Binary { left: Box::new(c1), op: BinaryOp::And, right: Box::new(c2), span }))
        }
        // `min[a, b]` -> `a < b ? a : b`
        "min" if args.len() == 2 => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let cond = Expr::Binary { left: Box::new(a.clone()), op: BinaryOp::Lt, right: Box::new(b.clone()), span };
            Ok(Some(Expr::Ternary { cond: Box::new(cond), then_expr: Box::new(a.clone()), else_expr: Box::new(b.clone()), span }))
        }
        // `max[a, b]` -> `a > b ? a : b`
        "max" if args.len() == 2 => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let cond = Expr::Binary { left: Box::new(a.clone()), op: BinaryOp::Gt, right: Box::new(b.clone()), span };
            Ok(Some(Expr::Ternary { cond: Box::new(cond), then_expr: Box::new(a.clone()), else_expr: Box::new(b.clone()), span }))
        }
        // `clamp[x, lo, hi]` -> `x < lo ? lo : (x > hi ? hi : x)`
        "clamp" if args.len() == 3 => {
            let (Some(x), Some(lo), Some(hi)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let hi_cond = Expr::Binary { left: Box::new(x.clone()), op: BinaryOp::Gt, right: Box::new(hi.clone()), span };
            let hi_clamp = Expr::Ternary { cond: Box::new(hi_cond), then_expr: Box::new(hi.clone()), else_expr: Box::new(x.clone()), span };
            let lo_cond = Expr::Binary { left: Box::new(x.clone()), op: BinaryOp::Lt, right: Box::new(lo.clone()), span };
            Ok(Some(Expr::Ternary { cond: Box::new(lo_cond), then_expr: Box::new(lo.clone()), else_expr: Box::new(hi_clamp), span }))
        }
        _ => Ok(None),
    }
}
'''


def patch_lib_rs() -> None:
    lp = ROOT / "src" / "lib.rs"
    txt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "pub mod commands;" not in txt:
        txt = txt.replace("pub mod compiler;", "pub mod commands;\npub mod compiler;\npub mod desugar;", 1)
    old_compile = "pub fn compile_source(src: &str) -> Result<CompiledModule, SpadeError> {\n    Compiler::new().compile(&Parser::new(tokenize_source(src)?).parse_program()?)\n}"
    new_compile = (
        "pub fn compile_source(src: &str) -> Result<CompiledModule, SpadeError> {\n"
        "    let mut program = Parser::new(tokenize_source(src)?).parse_program()?;\n"
        "    crate::desugar::desugar_program(&mut program)?;\n"
        "    Compiler::new().compile(&program)\n"
        "}"
    )
    if new_compile not in txt:
        if old_compile not in txt:
            raise RuntimeError("Missing compile_source anchor in src/lib.rs")
        txt = txt.replace(old_compile, new_compile, 1)
    lp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/lib.rs: wired commands + desugar_program into compile_source")


def patch_stdlib_rs() -> None:
    sp = ROOT / "src" / "stdlib.rs"
    txt = sp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "Custom(&'static str)" not in txt:
        txt = txt.replace(
            "    SpadeScriptLoad,\n}",
            "    SpadeScriptLoad,\n    Custom(&'static str),\n}",
            1,
        )
        sp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/stdlib.rs: added BuiltinKind::Custom(&'static str)")


def patch_vm_rs() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "BuiltinKind::Custom(" not in txt:
        # 1) Dispatch Custom commands in invoke_builtin
        anchor_inv = "        match kind {\n            BuiltinKind::Write => {"
        if anchor_inv not in txt:
            raise RuntimeError("Missing invoke_builtin anchor in src/vm.rs")
        txt = txt.replace(
            anchor_inv,
            "        match kind {\n"
            "            BuiltinKind::Custom(cmd_name) => crate::commands::dispatch_command(cmd_name, receiver, args, named),\n"
            "            BuiltinKind::Write => {",
            1,
        )

        # 2) Resolve top-level and namespace custom commands in resolve_var
        anchor_res = '        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }'
        if anchor_res not in txt:
            raise RuntimeError("Missing resolve_var builtins anchor in src/vm.rs")
        txt = txt.replace(
            anchor_res,
            anchor_res
            + "\n        if let Some(c) = crate::commands::lookup_command(name) { return Ok(Value::Builtin(BuiltinKind::Custom(c.name))); }"
            + "\n        let ns_members = crate::commands::namespace_members(name);"
            + "\n        if !ns_members.is_empty() {"
            + "\n            let mut map = HashMap::new();"
            + "\n            for (m, full) in ns_members { map.insert(m.to_string(), Value::Builtin(BuiltinKind::Custom(full))); }"
            + "\n            return Ok(Value::Namespace(Rc::new(RefCell::new(NamespaceData::plain(map, None)))));"
            + "\n        }",
            1,
        )

        # 3) Ensure imported .ss files in exec_import also run desugar_program if parsed directly
        imp_start = txt.find("fn exec_import(")
        if imp_start != -1:
            imp_slice = txt[imp_start:imp_start + 3500]
            if "parse_program()?" in imp_slice and "desugar_program" not in imp_slice:
                new_imp = re.sub(
                    r"(let\s+)(?:mut\s+)?(\w+)\s*=\s*(Parser::new\([^\n]+\)\.parse_program\(\)\?;)",
                    r"\1mut \2 = \3\n        crate::desugar::desugar_program(&mut \2)?;",
                    imp_slice,
                    count=1,
                )
                txt = txt[:imp_start] + new_imp + txt[imp_start + 3500:]

        vp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/vm.rs: wired BuiltinKind::Custom dispatch & command resolution")


def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1) Run desugar_program right after flatten_imports inside generate()
    old_gen = "        self.flatten_imports(&program.statements, bd.as_deref(), &mut flat)?;"
    if "desugar_program" not in txt:
        if old_gen not in txt:
            raise RuntimeError("Missing flatten_imports anchor in src/codegen_c.rs")
        txt = txt.replace(
            old_gen,
            old_gen
            + "\n        let mut desugared_prog = Program { statements: flat };"
            + "\n        crate::desugar::desugar_program(&mut desugared_prog)?;"
            + "\n        let flat = desugared_prog.statements;",
            1,
        )

    # 2) Ensure Expr::Ternary is supported in Native AOT emit_expr (for clamp/min/max)
    if "Expr::Ternary {" not in txt:
        anchor_expr = "            Expr::Member { object, field, .. } => {"
        if anchor_expr not in txt:
            raise RuntimeError("Missing Expr::Member anchor in src/codegen_c.rs")
        txt = txt.replace(
            anchor_expr,
            "            Expr::Ternary { cond, then_expr, else_expr, .. } => {\n"
            "                let cc = self.emit_cond_bool(cond)?;\n"
            "                let te = self.emit_expr(then_expr)?;\n"
            "                let ee = self.emit_expr(else_expr)?;\n"
            "                format!(\"(({cc}) ? ({te}) : ({ee}))\")\n"
            "            }\n"
            + anchor_expr,
            1,
        )

    # 3) Query commands::lookup_command(name) for C-emitted custom commands
    if "crate::commands::lookup_command" not in txt:
        anchor_b = '                        "sqrt" | "abs" | "floor" | "ceil" => {'
        if anchor_b in txt:
            txt = txt.replace(
                anchor_b,
                '                        other if crate::commands::lookup_command(other).is_some() => {\n'
                '                            let def = crate::commands::lookup_command(other).unwrap();\n'
                '                            if let Some(emit_fn) = def.c_emit {\n'
                '                                let mut c_args = Vec::with_capacity(args.len());\n'
                '                                for a in args {\n'
                '                                    let e = match a { CallArg::Positional(ex) | CallArg::Named { value: ex, .. } => self.emit_expr(ex)? };\n'
                '                                    c_args.push(e);\n'
                '                                }\n'
                '                                return emit_fn(&c_args);\n'
                '                            }\n'
                '                            return Err(SpadeError::compile(format!("Custom command \'{other}\' uses FastVM"), Some(expr.span())));\n'
                '                        }\n'
                + anchor_b,
                1,
            )

    cg.write_text(txt, encoding="utf-8")
    print("  [ok]   src/codegen_c.rs: wired desugar_program, Ternary AOT, and custom command c_emit")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_command_registry_and_desugar_plugins" in txt:
        print("  [skip] tests/spadescript_tests.rs already has command system test")
        return

    extra = r'''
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
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added test_command_registry_and_desugar_plugins")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        (ROOT / "src" / "commands.rs").write_text(COMMANDS_RS.lstrip("\n"), encoding="utf-8")
        print("  [ok]   Created src/commands.rs")
        (ROOT / "src" / "desugar.rs").write_text(DESUGAR_RS.lstrip("\n"), encoding="utf-8")
        print("  [ok]   Created src/desugar.rs")

        patch_lib_rs()
        patch_stdlib_rs()
        patch_vm_rs()
        patch_codegen_c()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("\n[1/2] Running cargo test ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)

        print("\n[2/2] Building release binary & libraries (cargo build --release) ...")
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and exe.is_file():
            shutil.copy2(exe, dist_lin)
            os.chmod(dist_lin, 0o755)

        print("\n=== EXTENSIBLE COMMAND SYSTEM INSTALLED & VERIFIED ===")
        print(f"Runtime commands : {ROOT / 'src' / 'commands.rs'}")
        print(f"Syntax/block cmds: {ROOT / 'src' / 'desugar.rs'}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Failed: {exc}\nRolling back src/ and tests/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
