//! Single-file AST Desugar & Macro Pass for SpadeScript.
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
