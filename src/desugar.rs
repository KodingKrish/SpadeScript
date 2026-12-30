//! Single-file AST Desugar, Macro & Extension Hub for SpadeScript.
//!
//! Runs immediately after `Parser::parse_program()` for BOTH the FastVM
//! (`compile_source`) and Native AOT (`compile_to_c`).
//!
//! ============================================================================
//! HOW TO EXTEND SPADESCRIPT WITHOUT TOUCHING COMPILER / BYTECODE / VM / C:
//!   1. In SpadeScript itself (`.ss`):
//!        - `define my_op[a, b] { ... };`   -> callable as `my_op[a, b]`, `<my_op a, b>`, `a |> my_op[b]`
//!        - `bracket my_blk[n] { ... body[]; ... };` -> callable as `my_blk[n] { ... }` in BOTH VM & Native!
//!        - `bracket my_fn[x] { return[...]; };`    -> auto-inlined & works in BOTH VM & Native!
//!   2. Or add 1 match arm right here in `src/desugar.rs`:
//!        - Block commands (`my_cmd[args] { ... }`): `expand_block_command`
//!        - Statement commands (`my_stmt[a, b];`): `expand_stmt_call`
//!        - Expression commands (`my_expr[a, b]`): `expand_expr_call`
//!        - Magic operators (`<my_op a | b>`): `expand_magic_op`
//!   3. Or add runtime commands in `src/commands.rs` (`COMMANDS` table).
//! ============================================================================

use crate::ast::*;
use crate::span::{Span, SpadeError};
use std::collections::{HashMap, HashSet};

#[derive(Clone)]
struct InlineLeaf {
    params: Vec<String>,
    body_expr: Expr,
}

#[derive(Clone)]
struct BlockMacroDef {
    params: Vec<String>,
    body: Vec<Stmt>,
}

struct DesugarCtx {
    next_id: usize,
    inline_fns: HashMap<String, InlineLeaf>,
    block_macros: HashMap<String, BlockMacroDef>,
}

impl DesugarCtx {
    fn new() -> Self {
        Self {
            next_id: 1,
            inline_fns: HashMap::new(),
            block_macros: HashMap::new(),
        }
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

    // Pre-pass: register user-defined block macros (`bracket` with `body[];`/`yield[];`)
    // and pure leaf functions (`define` / `bracket`) for automatic inlining across VM & Native AOT.
    for s in &old {
        match s {
            Stmt::DefineFn(d) => {
                if d.subfunctions.is_empty() && d.label.is_none()
                    && let Some(leaf) = extract_inline_leaf(d)
                {
                    ctx.inline_fns.insert(d.name.clone(), leaf);
                }
            }
            Stmt::BracketDef { name, params, body, span } => {
                if stmts_have_body_placeholder(body) {
                    ctx.block_macros.insert(
                        name.clone(),
                        BlockMacroDef { params: params.clone(), body: body.clone() },
                    );
                } else {
                    let decl = bracket_to_fndecl(name, params, body, *span);
                    if let Some(leaf) = extract_inline_leaf(&decl) {
                        ctx.inline_fns.insert(name.clone(), leaf);
                    }
                }
            }
            _ => {}
        }
    }

    program.statements = desugar_stmt_list(old, &mut ctx)?;
    Ok(())
}

fn bracket_to_fndecl(name: &str, params: &[String], body: &[Stmt], span: Span) -> FnDecl {
    FnDecl {
        visibility: Visibility::Public,
        name: name.to_string(),
        params: params.iter().map(|p| ParamSpec::Positional(p.clone())).collect(),
        body: body.to_vec(),
        subfunctions: Vec::new(),
        label: None,
        span,
        attributes: Vec::new(),
    }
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
        // Generic Block Command & User Block-Macro Hook: `name[args] { block }`
        // -----------------------------------------------------------------
        Stmt::BracketBlockCall { callee, args, block, span } => {
            let block = desugar_stmt_list(block, ctx)?;
            let args = desugar_call_args(args, ctx)?;
            let callee = desugar_expr(callee, ctx)?;
            if let Expr::Ident(ref name, _) = callee {
                if let Some(mac) = ctx.block_macros.get(name).cloned() {
                    let expanded = expand_user_block_macro(&mac, &args, &block, span, ctx)?;
                    return desugar_stmt_list(expanded, ctx);
                }
                if let Some(expanded) = expand_block_command(name, &args, &block, span, ctx)? {
                    return Ok(expanded);
                }
            }
            Ok(vec![Stmt::BracketBlockCall { callee, args, block, span }])
        }

        // -----------------------------------------------------------------
        // User BracketDef -> BlockMacro (if uses `body[]`/`yield[]`) or DefineFn (works in AOT too!)
        // -----------------------------------------------------------------
        Stmt::BracketDef { name, params, body, span } => {
            if stmts_have_body_placeholder(&body) {
                ctx.block_macros.insert(name, BlockMacroDef { params, body });
                return Ok(Vec::new());
            }
            let mut decl = bracket_to_fndecl(&name, &params, &body, span);
            decl = desugar_fn_decl(decl, ctx)?;
            if let Some(leaf) = extract_inline_leaf(&decl) {
                ctx.inline_fns.insert(name, leaf);
            }
            Ok(vec![Stmt::DefineFn(decl)])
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
            if let Expr::Ident(ref name, cspan) = *callee {
                if let Some(mname) = name.strip_prefix("__magic_") {
                    if let Some(expanded) = expand_magic_op(mname, &args, span, ctx)? {
                        return Ok(expanded);
                    }
                    // Fallback: any user `define name[...]` / `bracket name[...]` / `commands.rs` works as `<name ...>`!
                    return Ok(Expr::BracketCall {
                        callee: Box::new(Expr::Ident(mname.to_string(), cspan)),
                        args,
                        span,
                    });
                }
                if let Some(expanded) = expand_expr_call(name, &args, span, ctx)? {
                    return Ok(expanded);
                }
                if let Some(leaf) = ctx.inline_fns.get(name).cloned()
                    && args.len() == leaf.params.len()
                    && args.iter().all(|a| matches!(a, CallArg::Positional(_)))
                {
                    let mut subst = HashMap::new();
                    for (pname, arg) in leaf.params.iter().zip(args.iter()) {
                        if let CallArg::Positional(ae) = arg {
                            subst.insert(pname.clone(), ae.clone());
                        }
                    }
                    let all_safe = leaf.params.iter().all(|p| {
                        let uses = count_ident_uses(&leaf.body_expr, p);
                        let arg_e = &subst[p];
                        uses <= 1 || is_pure_cheap_expr(arg_e)
                    });
                    if all_safe {
                        return Ok(subst_expr(leaf.body_expr, &subst, span));
                    }
                }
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
// BUILT-IN EXTENSION PLUGINS (Block, Statement, Expression, Magic `<...>`)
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

fn mk_bin(l: Expr, op: BinaryOp, r: Expr, span: Span) -> Expr {
    Expr::Binary { left: Box::new(l), op, right: Box::new(r), span }
}

fn mk_call(fn_name: &str, cargs: Vec<Expr>, span: Span) -> Expr {
    Expr::BracketCall {
        callee: Box::new(Expr::Ident(fn_name.into(), span)),
        args: cargs.into_iter().map(CallArg::Positional).collect(),
        span,
    }
}

fn mk_method(obj: Expr, m: &str, cargs: Vec<Expr>, span: Span) -> Expr {
    Expr::BracketCall {
        callee: Box::new(Expr::Member { object: Box::new(obj), field: m.into(), span }),
        args: cargs.into_iter().map(CallArg::Positional).collect(),
        span,
    }
}

fn mk_var(name: String, init: Expr, span: Span) -> Stmt {
    Stmt::VarDecl {
        attributes: Vec::new(),
        visibility: Visibility::Default,
        locked: false,
        name,
        forced_type: None,
        init: Some(init),
        label: None,
        span,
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

        // `when[cond] { ... }` / `guard[cond] { ... }`
        "when" => {
            let cond = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile("when[cond] { ... } expects 1 condition", Some(span)))?
                .clone();
            Ok(Some(vec![Stmt::If {
                branches: vec![(Some(cond), block.to_vec())],
                else_branch: None,
                label: None,
                span,
            }]))
        }
        "guard" => {
            let cond = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile("guard[cond] { ... } expects 1 condition", Some(span)))?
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

        // `times[n] { ... }` / `repeat[n] { ... }` -> `loop[n] { ... }`
        "times" | "repeat" => {
            let count = pos_arg(args, 0)
                .ok_or_else(|| SpadeError::compile(format!("{name}[count] {{ ... }} expects a count"), Some(span)))?
                .clone();
            Ok(Some(vec![Stmt::Loop { count, body: block.to_vec(), label: None, span }]))
        }

        // `forever { ... }` -> `while[true] then { ... }`
        "forever" => Ok(Some(vec![Stmt::While {
            cond: Expr::Bool(true, span),
            body: block.to_vec(),
            label: None,
            span,
        }])),

        // `for_range[i, start, end] { ... }` or `for_range[i, start, end, step] { ... }`
        "for_range" => {
            let (Some(Expr::Ident(var_name, _)), Some(start_e), Some(end_e)) =
                (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2))
            else {
                return Err(SpadeError::compile(
                    "for_range[i, start, end (, step)] { ... } expects identifier + start + end",
                    Some(span),
                ));
            };
            let step_e = pos_arg(args, 3).cloned().unwrap_or(Expr::Int(1, span));
            let end_v = ctx.fresh("fr_end");
            let step_v = ctx.fresh("fr_step");
            let mut wbody = block.to_vec();
            wbody.push(Stmt::Assign {
                target: AssignTarget::Var(var_name.clone()),
                value: mk_bin(Expr::Ident(var_name.clone(), span), BinaryOp::Add, Expr::Ident(step_v.clone(), span), span),
                span,
            });
            let cond = mk_bin(Expr::Ident(var_name.clone(), span), BinaryOp::Lt, Expr::Ident(end_v.clone(), span), span);
            Ok(Some(vec![
                mk_var(var_name.clone(), start_e.clone(), span),
                mk_var(end_v, end_e.clone(), span),
                mk_var(step_v, step_e, span),
                Stmt::While { cond, body: wbody, label: None, span },
            ]))
        }

        // `countdown[i, n] { ... }` -> runs i = n - 1 down to 0
        "countdown" => {
            let (Some(Expr::Ident(var_name, _)), Some(start_e)) = (pos_arg(args, 0), pos_arg(args, 1)) else {
                return Err(SpadeError::compile("countdown[i, count] { ... } expects identifier + count", Some(span)));
            };
            let mut wbody = vec![Stmt::Assign {
                target: AssignTarget::Var(var_name.clone()),
                value: mk_bin(Expr::Ident(var_name.clone(), span), BinaryOp::Sub, Expr::Int(1, span), span),
                span,
            }];
            wbody.extend(block.iter().cloned());
            let cond = mk_bin(Expr::Ident(var_name.clone(), span), BinaryOp::Gt, Expr::Int(0, span), span);
            Ok(Some(vec![
                mk_var(var_name.clone(), start_e.clone(), span),
                Stmt::While { cond, body: wbody, label: None, span },
            ]))
        }

        // `for_each[item, list] { ... }` -> index loop (works fast in VM AND unboxes in Native AOT!)
        "for_each" => {
            let (Some(Expr::Ident(item_name, _)), Some(list_e)) = (pos_arg(args, 0), pos_arg(args, 1)) else {
                return Err(SpadeError::compile("for_each[item, list] { ... } expects identifier + list", Some(span)));
            };
            let idx_v = ctx.fresh("fe_i");
            let len_v = ctx.fresh("fe_len");
            let list_v = if let Expr::Ident(existing, _) = list_e {
                existing.clone()
            } else {
                ctx.fresh("fe_arr")
            };
            let mut out = Vec::new();
            if !matches!(list_e, Expr::Ident(_, _)) {
                out.push(mk_var(list_v.clone(), list_e.clone(), span));
            }
            out.push(mk_var(idx_v.clone(), Expr::Int(0, span), span));
            out.push(mk_var(len_v.clone(), mk_call("len", vec![Expr::Ident(list_v.clone(), span)], span), span));
            let mut wbody = Vec::with_capacity(block.len() + 2);
            wbody.push(mk_var(
                item_name.clone(),
                mk_call(&list_v, vec![Expr::Ident(idx_v.clone(), span)], span),
                span,
            ));
            wbody.extend(block.iter().cloned());
            wbody.push(Stmt::Assign {
                target: AssignTarget::Var(idx_v.clone()),
                value: mk_bin(Expr::Ident(idx_v.clone(), span), BinaryOp::Add, Expr::Int(1, span), span),
                span,
            });
            out.push(Stmt::While {
                cond: mk_bin(Expr::Ident(idx_v, span), BinaryOp::Lt, Expr::Ident(len_v, span), span),
                body: wbody,
                label: None,
                span,
            });
            Ok(Some(out))
        }

        // `once[flag_var] { ... }` -> runs block only if `!flag_var`, then sets `flag_var = true`
        "once" => {
            let Some(Expr::Ident(flag_name, _)) = pos_arg(args, 0) else {
                return Err(SpadeError::compile("once[flag_var] { ... } expects a boolean variable", Some(span)));
            };
            let mut body = block.to_vec();
            body.insert(
                0,
                Stmt::Assign {
                    target: AssignTarget::Var(flag_name.clone()),
                    value: Expr::Bool(true, span),
                    span,
                },
            );
            let cond = Expr::Unary { op: UnaryOp::Not, expr: Box::new(Expr::Ident(flag_name.clone(), span)), span };
            Ok(Some(vec![Stmt::If {
                branches: vec![(Some(cond), body)],
                else_branch: None,
                label: None,
                span,
            }]))
        }

        // `attempt_quiet { ... }` -> forgiving try/catch that ignores errors
        "attempt_quiet" => {
            let err_var = ctx.fresh("q_err");
            Ok(Some(vec![Stmt::AttemptHandle {
                try_body: block.to_vec(),
                err_var,
                handle_body: Vec::new(),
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
                    value: mk_bin(Expr::Ident(rem_var.clone(), span), BinaryOp::Sub, Expr::Int(1, span), span),
                    span,
                },
                Stmt::If {
                    branches: vec![(
                        Some(mk_bin(Expr::Ident(rem_var.clone(), span), BinaryOp::Lte, Expr::Int(0, span), span)),
                        vec![Stmt::ExprStmt {
                            expr: mk_call("error", vec![Expr::Ident(err_var.clone(), span)], span),
                            span,
                        }],
                    )],
                    else_branch: None,
                    label: None,
                    span,
                },
            ];

            let loop_cond = mk_bin(
                mk_bin(Expr::Ident(rem_var.clone(), span), BinaryOp::Gt, Expr::Int(0, span), span),
                BinaryOp::And,
                Expr::Unary { op: UnaryOp::Not, expr: Box::new(Expr::Ident(ok_var.clone(), span)), span },
                span,
            );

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

        // `bench["label"] { ... }` / `timed["label"] { ... }`
        "bench" | "timed" => {
            let label_expr = pos_arg(args, 0)
                .cloned()
                .unwrap_or_else(|| Expr::Str("block".into(), span));
            let lbl_var = ctx.fresh("bench_lbl");
            let ms_var = ctx.fresh("bench_ms");
            let tid_expr = mk_bin(Expr::Str("__bench_".into(), span), BinaryOp::Add, Expr::Ident(lbl_var.clone(), span), span);

            let mut out = Vec::with_capacity(block.len() + 6);
            out.push(mk_var(lbl_var.clone(), label_expr, span));
            out.push(Stmt::ExprStmt {
                expr: Expr::TimerCmd { id: Box::new(tid_expr.clone()), action: "start".into(), span },
                span,
            });
            out.extend(block.iter().cloned());
            out.push(mk_var(
                ms_var.clone(),
                mk_bin(Expr::TimerRead { id: Box::new(tid_expr.clone()), span }, BinaryOp::Mul, Expr::Float(1000.0, span), span),
                span,
            ));
            out.push(Stmt::ExprStmt {
                expr: Expr::TimerCmd { id: Box::new(tid_expr), action: "clear".into(), span },
                span,
            });
            out.push(Stmt::ExprStmt {
                expr: mk_call(
                    "write",
                    vec![Expr::FString(
                        vec![
                            FStrPart::Text("[bench ".into()),
                            FStrPart::Interp(Expr::Ident(lbl_var, span)),
                            FStrPart::Text("] ".into()),
                            FStrPart::Interp(Expr::Ident(ms_var, span)),
                            FStrPart::Text(" ms".into()),
                        ],
                        span,
                    )],
                    span,
                ),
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
        // `swap[a, b];`
        "swap" => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else {
                return Err(SpadeError::compile("swap[a, b] expects 2 assignable targets", Some(span)));
            };
            let (Some(ta), Some(tb)) = (expr_to_target(a), expr_to_target(b)) else {
                return Err(SpadeError::compile("swap[a, b] arguments must be variables, fields, or indices", Some(span)));
            };
            let tmp = ctx.fresh("swap");
            Ok(Some(vec![
                mk_var(tmp.clone(), a.clone(), span),
                Stmt::Assign { target: ta, value: b.clone(), span },
                Stmt::Assign { target: tb, value: Expr::Ident(tmp, span), span },
            ]))
        }
        // `inc[x];` or `inc[x, delta];`
        "inc" => {
            let Some(a) = pos_arg(args, 0) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let delta = pos_arg(args, 1).cloned().unwrap_or(Expr::Int(1, span));
            Ok(Some(vec![Stmt::Assign { target, value: mk_bin(a.clone(), BinaryOp::Add, delta, span), span }]))
        }
        // `dec[x];` or `dec[x, delta];`
        "dec" => {
            let Some(a) = pos_arg(args, 0) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let delta = pos_arg(args, 1).cloned().unwrap_or(Expr::Int(1, span));
            Ok(Some(vec![Stmt::Assign { target, value: mk_bin(a.clone(), BinaryOp::Sub, delta, span), span }]))
        }
        // `mul_by[x, k];` / `div_by[x, k];`
        "mul_by" | "div_by" => {
            let (Some(a), Some(k)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let op = if name == "mul_by" { BinaryOp::Mul } else { BinaryOp::Div };
            Ok(Some(vec![Stmt::Assign { target, value: mk_bin(a.clone(), op, k.clone(), span), span }]))
        }
        // `toggle[flag];`
        "toggle" => {
            let Some(a) = pos_arg(args, 0) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            Ok(Some(vec![Stmt::Assign {
                target,
                value: Expr::Unary { op: UnaryOp::Not, expr: Box::new(a.clone()), span },
                span,
            }]))
        }
        // `default_var[x, fallback];` -> if x is null, set x = fallback
        "default_var" => {
            let (Some(a), Some(fb)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let cond = mk_bin(a.clone(), BinaryOp::Eq, Expr::Null(span), span);
            Ok(Some(vec![Stmt::If {
                branches: vec![(Some(cond), vec![Stmt::Assign { target, value: fb.clone(), span }])],
                else_branch: None,
                label: None,
                span,
            }]))
        }
        // `clamp_var[x, lo, hi];`
        "clamp_var" => {
            let (Some(a), Some(_lo), Some(_hi)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let clamped = expand_expr_call("clamp", args, span, ctx)?.unwrap();
            Ok(Some(vec![Stmt::Assign { target, value: clamped, span }]))
        }
        // `min_var[x, v];` / `max_var[x, v];`
        "min_var" | "max_var" => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let Some(target) = expr_to_target(a) else { return Ok(None); };
            let op = if name == "min_var" { BinaryOp::Gt } else { BinaryOp::Lt };
            Ok(Some(vec![Stmt::If {
                branches: vec![(Some(mk_bin(a.clone(), op, b.clone(), span)), vec![Stmt::Assign { target, value: b.clone(), span }])],
                else_branch: None,
                label: None,
                span,
            }]))
        }
        // `fill_list[dst, val, count];`
        "fill_list" => {
            let (Some(dst), Some(val), Some(cnt)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let i_v = ctx.fresh("fl_i");
            let c_v = ctx.fresh("fl_n");
            Ok(Some(vec![
                mk_var(i_v.clone(), Expr::Int(0, span), span),
                mk_var(c_v.clone(), cnt.clone(), span),
                Stmt::While {
                    cond: mk_bin(Expr::Ident(i_v.clone(), span), BinaryOp::Lt, Expr::Ident(c_v, span), span),
                    body: vec![
                        Stmt::ExprStmt { expr: mk_method(dst.clone(), "add", vec![val.clone()], span), span },
                        Stmt::Assign {
                            target: AssignTarget::Var(i_v.clone()),
                            value: mk_bin(Expr::Ident(i_v.clone(), span), BinaryOp::Add, Expr::Int(1, span), span),
                            span,
                        },
                    ],
                    label: None,
                    span,
                },
            ]))
        }
        // `extend[dst, src];` -> appends all items of `src` into `dst`
        "extend" => {
            let (Some(dst), Some(src)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let item_v = ctx.fresh("ext_it");
            let fe_args = vec![CallArg::Positional(Expr::Ident(item_v.clone(), span)), CallArg::Positional(src.clone())];
            let body = vec![Stmt::ExprStmt {
                expr: mk_method(dst.clone(), "add", vec![Expr::Ident(item_v, span)], span),
                span,
            }];
            expand_block_command("for_each", &fe_args, &body, span, ctx)
        }
        // `push_unique[list, item];`
        "push_unique" => {
            let (Some(list_e), Some(item_e)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let iv = ctx.fresh("pu_i");
            let lv = ctx.fresh("pu_n");
            let found = ctx.fresh("pu_ok");
            let item_v = ctx.fresh("pu_val");
            let eq_c = mk_bin(mk_call(&match list_e { Expr::Ident(s, _) => s.clone(), _ => {
                // fallback to simple expression check
                return Ok(None);
            }}, vec![Expr::Ident(iv.clone(), span)], span), BinaryOp::Eq, Expr::Ident(item_v.clone(), span), span);
            Ok(Some(vec![
                mk_var(item_v.clone(), item_e.clone(), span),
                mk_var(found.clone(), Expr::Bool(false, span), span),
                mk_var(iv.clone(), Expr::Int(0, span), span),
                mk_var(lv.clone(), mk_call("len", vec![list_e.clone()], span), span),
                Stmt::While {
                    cond: mk_bin(
                        mk_bin(Expr::Ident(iv.clone(), span), BinaryOp::Lt, Expr::Ident(lv, span), span),
                        BinaryOp::And,
                        Expr::Unary { op: UnaryOp::Not, expr: Box::new(Expr::Ident(found.clone(), span)), span },
                        span,
                    ),
                    body: vec![
                        Stmt::If {
                            branches: vec![(Some(eq_c), vec![Stmt::Assign {
                                target: AssignTarget::Var(found.clone()),
                                value: Expr::Bool(true, span),
                                span,
                            }])],
                            else_branch: None,
                            label: None,
                            span,
                        },
                        Stmt::Assign {
                            target: AssignTarget::Var(iv.clone()),
                            value: mk_bin(Expr::Ident(iv.clone(), span), BinaryOp::Add, Expr::Int(1, span), span),
                            span,
                        },
                    ],
                    label: None,
                    span,
                },
                Stmt::If {
                    branches: vec![(
                        Some(Expr::Unary { op: UnaryOp::Not, expr: Box::new(Expr::Ident(found, span)), span }),
                        vec![Stmt::ExprStmt { expr: mk_method(list_e.clone(), "add", vec![Expr::Ident(item_v, span)], span), span }],
                    )],
                    else_branch: None,
                    label: None,
                    span,
                },
            ]))
        }
        // `assert_eq[a, b];` / `assert_ne[a, b];`
        "assert_eq" | "assert_ne" => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let op = if name == "assert_eq" { BinaryOp::Eq } else { BinaryOp::Neq };
            let cond = mk_bin(a.clone(), op, b.clone(), span);
            Ok(Some(vec![Stmt::Assert { cond, msg: pos_arg(args, 2).cloned(), span }]))
        }
        // `log_var["label", val];`
        "log_var" => {
            let (Some(lbl), Some(val)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            Ok(Some(vec![Stmt::ExprStmt {
                expr: mk_call(
                    "write",
                    vec![Expr::FString(
                        vec![
                            FStrPart::Text("[".into()),
                            FStrPart::Interp(lbl.clone()),
                            FStrPart::Text("] ".into()),
                            FStrPart::Interp(val.clone()),
                        ],
                        span,
                    )],
                    span,
                ),
                span,
            }]))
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
            let diff = mk_bin(b.clone(), BinaryOp::Sub, a.clone(), span);
            let scaled = mk_bin(diff, BinaryOp::Mul, t.clone(), span);
            Ok(Some(mk_bin(a.clone(), BinaryOp::Add, scaled, span)))
        }
        // `invlerp[a, b, v]` -> `(v - a) / (b - a)`
        "invlerp" if args.len() == 3 => {
            let (Some(a), Some(b), Some(v)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            Ok(Some(mk_bin(
                mk_bin(v.clone(), BinaryOp::Sub, a.clone(), span),
                BinaryOp::Div,
                mk_bin(b.clone(), BinaryOp::Sub, a.clone(), span),
                span,
            )))
        }
        // `remap[v, in_lo, in_hi, out_lo, out_hi]`
        "remap" if args.len() == 5 => {
            let (Some(v), Some(ilo), Some(ihi), Some(olo), Some(ohi)) =
                (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2), pos_arg(args, 3), pos_arg(args, 4))
            else {
                return Ok(None);
            };
            let t = mk_bin(
                mk_bin(v.clone(), BinaryOp::Sub, ilo.clone(), span),
                BinaryOp::Div,
                mk_bin(ihi.clone(), BinaryOp::Sub, ilo.clone(), span),
                span,
            );
            Ok(Some(mk_bin(
                olo.clone(),
                BinaryOp::Add,
                mk_bin(mk_bin(ohi.clone(), BinaryOp::Sub, olo.clone(), span), BinaryOp::Mul, t, span),
                span,
            )))
        }
        // `between[x, lo, hi]` -> `(x >= lo) and (x <= hi)`
        "between" if args.len() == 3 => {
            let (Some(x), Some(lo), Some(hi)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let c1 = mk_bin(x.clone(), BinaryOp::Gte, lo.clone(), span);
            let c2 = mk_bin(x.clone(), BinaryOp::Lte, hi.clone(), span);
            Ok(Some(mk_bin(c1, BinaryOp::And, c2, span)))
        }
        // `min[a, b]` / `max[a, b]`
        "min" if args.len() == 2 => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let cond = mk_bin(a.clone(), BinaryOp::Lt, b.clone(), span);
            Ok(Some(Expr::Ternary { cond: Box::new(cond), then_expr: Box::new(a.clone()), else_expr: Box::new(b.clone()), span }))
        }
        "max" if args.len() == 2 => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            let cond = mk_bin(a.clone(), BinaryOp::Gt, b.clone(), span);
            Ok(Some(Expr::Ternary { cond: Box::new(cond), then_expr: Box::new(a.clone()), else_expr: Box::new(b.clone()), span }))
        }
        // `clamp[x, lo, hi]`
        "clamp" if args.len() == 3 => {
            let (Some(x), Some(lo), Some(hi)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2)) else {
                return Ok(None);
            };
            let hi_cond = mk_bin(x.clone(), BinaryOp::Gt, hi.clone(), span);
            let hi_clamp = Expr::Ternary { cond: Box::new(hi_cond), then_expr: Box::new(hi.clone()), else_expr: Box::new(x.clone()), span };
            let lo_cond = mk_bin(x.clone(), BinaryOp::Lt, lo.clone(), span);
            Ok(Some(Expr::Ternary { cond: Box::new(lo_cond), then_expr: Box::new(lo.clone()), else_expr: Box::new(hi_clamp), span }))
        }
        // `abs[x]` (pure numeric inline ternary — compiles to branchless abs in C!)
        "abs" if args.len() == 1 && is_pure_cheap_expr(pos_arg(args, 0).unwrap()) => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(Expr::Ternary {
                cond: Box::new(mk_bin(x.clone(), BinaryOp::Lt, Expr::Int(0, span), span)),
                then_expr: Box::new(Expr::Unary { op: UnaryOp::Neg, expr: Box::new(x.clone()), span }),
                else_expr: Box::new(x),
                span,
            }))
        }
        "sq" | "square" if args.len() == 1 && is_pure_cheap_expr(pos_arg(args, 0).unwrap()) => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(x.clone(), BinaryOp::Mul, x, span)))
        }
        "cube" if args.len() == 1 && is_pure_cheap_expr(pos_arg(args, 0).unwrap()) => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(mk_bin(x.clone(), BinaryOp::Mul, x.clone(), span), BinaryOp::Mul, x, span)))
        }
        "avg" if args.len() == 2 => {
            let (Some(a), Some(b)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            Ok(Some(mk_bin(mk_bin(a.clone(), BinaryOp::Add, b.clone(), span), BinaryOp::Div, Expr::Float(2.0, span), span)))
        }
        "wrap" if args.len() == 2 => {
            let (Some(x), Some(n)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            Ok(Some(mk_bin(
                mk_bin(mk_bin(x.clone(), BinaryOp::Mod, n.clone(), span), BinaryOp::Add, n.clone(), span),
                BinaryOp::Mod,
                n.clone(),
                span,
            )))
        }
        "step" if args.len() == 2 => {
            let (Some(edge), Some(x)) = (pos_arg(args, 0), pos_arg(args, 1)) else { return Ok(None); };
            Ok(Some(Expr::Ternary {
                cond: Box::new(mk_bin(x.clone(), BinaryOp::Lt, edge.clone(), span)),
                then_expr: Box::new(Expr::Int(0, span)),
                else_expr: Box::new(Expr::Int(1, span)),
                span,
            }))
        }
        "manh" if args.len() == 4 => {
            let (Some(x1), Some(y1), Some(x2), Some(y2)) = (pos_arg(args, 0), pos_arg(args, 1), pos_arg(args, 2), pos_arg(args, 3)) else {
                return Ok(None);
            };
            let dx = mk_bin(x1.clone(), BinaryOp::Sub, x2.clone(), span);
            let dy = mk_bin(y1.clone(), BinaryOp::Sub, y2.clone(), span);
            let ax = Expr::Ternary {
                cond: Box::new(mk_bin(dx.clone(), BinaryOp::Lt, Expr::Int(0, span), span)),
                then_expr: Box::new(Expr::Unary { op: UnaryOp::Neg, expr: Box::new(dx.clone()), span }),
                else_expr: Box::new(dx),
                span,
            };
            let ay = Expr::Ternary {
                cond: Box::new(mk_bin(dy.clone(), BinaryOp::Lt, Expr::Int(0, span), span)),
                then_expr: Box::new(Expr::Unary { op: UnaryOp::Neg, expr: Box::new(dy.clone()), span }),
                else_expr: Box::new(dy),
                span,
            };
            Ok(Some(mk_bin(ax, BinaryOp::Add, ay, span)))
        }
        "is_even" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(mk_bin(x, BinaryOp::Mod, Expr::Int(2, span), span), BinaryOp::Eq, Expr::Int(0, span), span)))
        }
        "is_odd" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(mk_bin(x, BinaryOp::Mod, Expr::Int(2, span), span), BinaryOp::Neq, Expr::Int(0, span), span)))
        }
        "is_empty" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(mk_call("len", vec![x], span), BinaryOp::Eq, Expr::Int(0, span), span)))
        }
        "is_null" if args.len() == 1 => {
            Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Eq, Expr::Null(span), span)))
        }
        "is_pos" if args.len() == 1 => {
            Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Gt, Expr::Int(0, span), span)))
        }
        "is_neg" if args.len() == 1 => {
            Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Lt, Expr::Int(0, span), span)))
        }
        "is_zero" if args.len() == 1 => {
            Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Eq, Expr::Int(0, span), span)))
        }
        "coalesce" if args.len() == 2 => Ok(Some(Expr::NullCoalesce {
            left: Box::new(pos_arg(args, 0).unwrap().clone()),
            right: Box::new(pos_arg(args, 1).unwrap().clone()),
            span,
        })),
        "iif" if args.len() == 3 => Ok(Some(Expr::Ternary {
            cond: Box::new(pos_arg(args, 0).unwrap().clone()),
            then_expr: Box::new(pos_arg(args, 1).unwrap().clone()),
            else_expr: Box::new(pos_arg(args, 2).unwrap().clone()),
            span,
        })),
        "first" if args.len() == 1 => {
            Ok(Some(Expr::BracketCall {
                callee: Box::new(pos_arg(args, 0).unwrap().clone()),
                args: vec![CallArg::Positional(Expr::Int(0, span))],
                span,
            }))
        }
        "last" if args.len() == 1 => {
            Ok(Some(Expr::BracketCall {
                callee: Box::new(pos_arg(args, 0).unwrap().clone()),
                args: vec![CallArg::Positional(Expr::Int(-1, span))],
                span,
            }))
        }
        _ => Ok(None),
    }
}

// ===========================================================================
// MAGIC ANGLE-BRACKET OPERATOR HUB: `<name args | args>`
// Add new magic operators here — zero compiler, bytecode, VM, or C edits!
// Unknown `<name ...>` automatically calls any `define` / `bracket` / command!
// ===========================================================================

fn expand_magic_op(
    name: &str,
    args: &[CallArg],
    span: Span,
    ctx: &mut DesugarCtx,
) -> Result<Option<Expr>, SpadeError> {
    let is_ret_bool = |e: &Expr| matches!(e, Expr::Ident(t, _) if t == "__magic_ret_bool" || t == "bool");

    match name {
        // `<if [cond] | return[bool]>`, `<if cond | then>`, `<if cond | then | else>`
        "if" => {
            let Some(cond) = pos_arg(args, 0).cloned() else {
                return Err(SpadeError::compile("<if cond | expr> expects a condition", Some(span)));
            };
            let then_e = pos_arg(args, 1).cloned().unwrap_or(Expr::Null(span));
            if is_ret_bool(&then_e) {
                return Ok(Some(Expr::Cast { expr: Box::new(cond), target: ValueType::Bool, span }));
            }
            let else_e = pos_arg(args, 2).cloned().unwrap_or(Expr::Null(span));
            Ok(Some(Expr::Ternary {
                cond: Box::new(cond),
                then_expr: Box::new(then_e),
                else_expr: Box::new(else_e),
                span,
            }))
        }
        "unless" => {
            let Some(cond) = pos_arg(args, 0).cloned() else { return Ok(None); };
            let then_e = pos_arg(args, 1).cloned().unwrap_or(Expr::Null(span));
            let else_e = pos_arg(args, 2).cloned().unwrap_or(Expr::Null(span));
            Ok(Some(Expr::Ternary {
                cond: Box::new(Expr::Unary { op: UnaryOp::Not, expr: Box::new(cond), span }),
                then_expr: Box::new(then_e),
                else_expr: Box::new(else_e),
                span,
            }))
        }
        "pick" if args.len() == 3 => {
            Ok(Some(Expr::Ternary {
                cond: Box::new(pos_arg(args, 0).unwrap().clone()),
                then_expr: Box::new(pos_arg(args, 1).unwrap().clone()),
                else_expr: Box::new(pos_arg(args, 2).unwrap().clone()),
                span,
            }))
        }
        "not" if args.len() == 1 => {
            Ok(Some(Expr::Unary { op: UnaryOp::Not, expr: Box::new(pos_arg(args, 0).unwrap().clone()), span }))
        }
        "and" if args.len() == 2 => Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::And, pos_arg(args, 1).unwrap().clone(), span))),
        "or" if args.len() == 2 => Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Or, pos_arg(args, 1).unwrap().clone(), span))),
        "xor" if args.len() == 2 => {
            let a = Expr::Cast { expr: Box::new(pos_arg(args, 0).unwrap().clone()), target: ValueType::Bool, span };
            let b = Expr::Cast { expr: Box::new(pos_arg(args, 1).unwrap().clone()), target: ValueType::Bool, span };
            Ok(Some(mk_bin(a, BinaryOp::Neq, b, span)))
        }
        "abs" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(Expr::Ternary {
                cond: Box::new(mk_bin(x.clone(), BinaryOp::Lt, Expr::Int(0, span), span)),
                then_expr: Box::new(Expr::Unary { op: UnaryOp::Neg, expr: Box::new(x.clone()), span }),
                else_expr: Box::new(x),
                span,
            }))
        }
        "sign" if args.len() == 1 => Ok(Some(mk_call("sign", vec![pos_arg(args, 0).unwrap().clone()], span))),
        "min" | "max" | "lerp" | "invlerp" | "remap" | "between" | "clamp" | "avg" | "wrap" | "step" | "manh" => {
            expand_expr_call(name, args, span, ctx)
        }
        "square" | "sq" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(x.clone(), BinaryOp::Mul, x, span)))
        }
        "cube" if args.len() == 1 => {
            let x = pos_arg(args, 0).unwrap().clone();
            Ok(Some(mk_bin(mk_bin(x.clone(), BinaryOp::Mul, x.clone(), span), BinaryOp::Mul, x, span)))
        }
        "smoothstep" if args.len() == 3 => {
            let (lo, hi, x) = (pos_arg(args, 0).unwrap().clone(), pos_arg(args, 1).unwrap().clone(), pos_arg(args, 2).unwrap().clone());
            let raw_t = mk_bin(
                mk_bin(x, BinaryOp::Sub, lo.clone(), span),
                BinaryOp::Div,
                mk_bin(hi, BinaryOp::Sub, lo, span),
                span,
            );
            let clamp_args = vec![CallArg::Positional(raw_t), CallArg::Positional(Expr::Float(0.0, span)), CallArg::Positional(Expr::Float(1.0, span))];
            let t = expand_expr_call("clamp", &clamp_args, span, ctx)?.unwrap();
            // t * t * (3 - 2 * t)
            let three_minus_2t = mk_bin(Expr::Float(3.0, span), BinaryOp::Sub, mk_bin(Expr::Float(2.0, span), BinaryOp::Mul, t.clone(), span), span);
            Ok(Some(mk_bin(mk_bin(t.clone(), BinaryOp::Mul, t, span), BinaryOp::Mul, three_minus_2t, span)))
        }
        "dist" if args.len() == 4 => {
            let (x1, y1, x2, y2) = (pos_arg(args, 0).unwrap().clone(), pos_arg(args, 1).unwrap().clone(), pos_arg(args, 2).unwrap().clone(), pos_arg(args, 3).unwrap().clone());
            let dx = mk_bin(x2, BinaryOp::Sub, x1, span);
            let dy = mk_bin(y2, BinaryOp::Sub, y1, span);
            let d2 = mk_bin(mk_bin(dx.clone(), BinaryOp::Mul, dx, span), BinaryOp::Add, mk_bin(dy.clone(), BinaryOp::Mul, dy, span), span);
            Ok(Some(mk_call("sqrt", vec![d2], span)))
        }
        "even" if args.len() == 1 => expand_expr_call("is_even", args, span, ctx),
        "odd" if args.len() == 1 => expand_expr_call("is_odd", args, span, ctx),
        "pos" if args.len() == 1 => expand_expr_call("is_pos", args, span, ctx),
        "neg" if args.len() == 1 => expand_expr_call("is_neg", args, span, ctx),
        "zero" if args.len() == 1 => expand_expr_call("is_zero", args, span, ctx),
        "empty" if args.len() == 1 => expand_expr_call("is_empty", args, span, ctx),
        "default" | "coalesce" if args.len() == 2 => Ok(Some(Expr::NullCoalesce {
            left: Box::new(pos_arg(args, 0).unwrap().clone()),
            right: Box::new(pos_arg(args, 1).unwrap().clone()),
            span,
        })),
        "is_null" if args.len() == 1 => Ok(Some(mk_bin(pos_arg(args, 0).unwrap().clone(), BinaryOp::Eq, Expr::Null(span), span))),
        "is_int" | "is_float" | "is_str" | "is_bool" | "is_list" | "is_dic" if args.len() == 1 => {
            let target_ty = name.strip_prefix("is_").unwrap();
            Ok(Some(mk_bin(
                Expr::TypeOf(Box::new(pos_arg(args, 0).unwrap().clone()), span),
                BinaryOp::Eq,
                Expr::Str(target_ty.into(), span),
                span,
            )))
        }
        "str" if args.len() == 1 => Ok(Some(Expr::Cast { expr: Box::new(pos_arg(args, 0).unwrap().clone()), target: ValueType::Str, span })),
        "int" if args.len() == 1 => Ok(Some(Expr::Cast { expr: Box::new(pos_arg(args, 0).unwrap().clone()), target: ValueType::Int, span })),
        "float" if args.len() == 1 => Ok(Some(Expr::Cast { expr: Box::new(pos_arg(args, 0).unwrap().clone()), target: ValueType::Float, span })),
        "bool" if args.len() == 1 => Ok(Some(Expr::Cast { expr: Box::new(pos_arg(args, 0).unwrap().clone()), target: ValueType::Bool, span })),
        "type" if args.len() == 1 => Ok(Some(Expr::TypeOf(Box::new(pos_arg(args, 0).unwrap().clone()), span))),
        "len" if args.len() == 1 => Ok(Some(mk_call("len", vec![pos_arg(args, 0).unwrap().clone()], span))),
        "first" if args.len() == 1 => expand_expr_call("first", args, span, ctx),
        "last" if args.len() == 1 => expand_expr_call("last", args, span, ctx),
        "sum" if args.len() == 1 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "sum", vec![], span))),
        "reverse" if args.len() == 1 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "reverse", vec![], span))),
        "join" if args.len() == 2 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "join", vec![pos_arg(args, 1).unwrap().clone()], span))),
        "split" if args.len() == 2 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "split", vec![pos_arg(args, 1).unwrap().clone()], span))),
        "trim" if args.len() == 1 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "trim", vec![], span))),
        "upper" if args.len() == 1 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "upper", vec![], span))),
        "lower" if args.len() == 1 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "lower", vec![], span))),
        "contains" if args.len() == 2 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "contains", vec![pos_arg(args, 1).unwrap().clone()], span))),
        "starts" if args.len() == 2 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "starts_with", vec![pos_arg(args, 1).unwrap().clone()], span))),
        "ends" if args.len() == 2 => Ok(Some(mk_method(pos_arg(args, 0).unwrap().clone(), "ends_with", vec![pos_arg(args, 1).unwrap().clone()], span))),
        "echo" if args.len() == 1 => Ok(Some(mk_call("write", vec![pos_arg(args, 0).unwrap().clone()], span))),
        "pipe" if args.len() >= 2 => {
            let val = pos_arg(args, 0).unwrap().clone();
            let f = pos_arg(args, 1).unwrap().clone();
            let mut cargs = vec![CallArg::Positional(val)];
            for extra in args.iter().skip(2) { cargs.push(extra.clone()); }
            Ok(Some(Expr::BracketCall { callee: Box::new(f), args: cargs, span }))
        }
        _ => Ok(None),
    }
}

// ===========================================================================
// USER-DEFINED BLOCK MACRO EXPANSION (`bracket name[p] { ... body[]; ... }`)
// ===========================================================================

fn is_body_placeholder_stmt(s: &Stmt) -> bool {
    matches!(
        s,
        Stmt::ExprStmt { expr: Expr::BracketCall { callee, args, .. }, .. }
        if args.is_empty() && matches!(callee.as_ref(), Expr::Ident(n, _) if n == "body" || n == "yield")
    )
}

fn stmts_have_body_placeholder(stmts: &[Stmt]) -> bool {
    for s in stmts {
        if is_body_placeholder_stmt(s) { return true; }
        match s {
            Stmt::If { branches, else_branch, .. } => {
                if branches.iter().any(|(_, b)| stmts_have_body_placeholder(b)) { return true; }
                if let Some(eb) = else_branch && stmts_have_body_placeholder(eb) { return true; }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => {
                if stmts_have_body_placeholder(body) { return true; }
            }
            Stmt::AttemptHandle { try_body, handle_body, .. } => {
                if stmts_have_body_placeholder(try_body) || stmts_have_body_placeholder(handle_body) { return true; }
            }
            _ => {}
        }
    }
    false
}

fn collect_macro_locals(stmts: &[Stmt], out: &mut HashSet<String>) {
    for s in stmts {
        match s {
            Stmt::VarDecl { name, .. } => { out.insert(name.clone()); }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { collect_macro_locals(b, out); }
                if let Some(eb) = else_branch { collect_macro_locals(eb, out); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => collect_macro_locals(body, out),
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                out.insert(err_var.clone());
                collect_macro_locals(try_body, out);
                collect_macro_locals(handle_body, out);
            }
            _ => {}
        }
    }
}

fn expand_user_block_macro(
    mac: &BlockMacroDef,
    args: &[CallArg],
    caller_block: &[Stmt],
    span: Span,
    ctx: &mut DesugarCtx,
) -> Result<Vec<Stmt>, SpadeError> {
    let mut map: HashMap<String, Expr> = HashMap::new();
    let mut setup_stmts: Vec<Stmt> = Vec::new();

    for (idx, pname) in mac.params.iter().enumerate() {
        let arg_e = pos_arg(args, idx).cloned().unwrap_or(Expr::Null(span));
        if is_pure_cheap_expr(&arg_e) {
            map.insert(pname.clone(), arg_e);
        } else {
            let tmp = ctx.fresh("bm_arg");
            setup_stmts.push(mk_var(tmp.clone(), arg_e, span));
            map.insert(pname.clone(), Expr::Ident(tmp, span));
        }
    }

    let mut locals = HashSet::new();
    collect_macro_locals(&mac.body, &mut locals);
    let mut rename: HashMap<String, String> = HashMap::new();
    for loc in locals {
        let fresh_loc = ctx.fresh(&loc);
        map.insert(loc.clone(), Expr::Ident(fresh_loc.clone(), span));
        rename.insert(loc, fresh_loc);
    }

    let mut out = setup_stmts;
    out.extend(subst_macro_stmts(&mac.body, &map, &rename, caller_block, span));
    Ok(out)
}

fn subst_macro_stmts(
    stmts: &[Stmt],
    expr_map: &HashMap<String, Expr>,
    name_map: &HashMap<String, String>,
    caller_block: &[Stmt],
    span: Span,
) -> Vec<Stmt> {
    let mut out = Vec::with_capacity(stmts.len());
    for s in stmts {
        if is_body_placeholder_stmt(s) {
            out.extend(caller_block.iter().cloned());
            continue;
        }
        let mapped = match s.clone() {
            Stmt::VarDecl { attributes, visibility, locked, name, forced_type, init, label, .. } => Stmt::VarDecl {
                attributes,
                visibility,
                locked,
                name: name_map.get(&name).cloned().unwrap_or(name),
                forced_type,
                init: init.map(|e| subst_expr(e, expr_map, span)),
                label,
                span,
            },
            Stmt::Assign { target, value, .. } => {
                let target = match target {
                    AssignTarget::Var(n) => AssignTarget::Var(name_map.get(&n).cloned().unwrap_or(n)),
                    AssignTarget::Field { object, field } => AssignTarget::Field { object: subst_expr(object, expr_map, span), field },
                    AssignTarget::Index { object, index } => AssignTarget::Index {
                        object: subst_expr(object, expr_map, span),
                        index: subst_expr(index, expr_map, span),
                    },
                };
                Stmt::Assign { target, value: subst_expr(value, expr_map, span), span }
            }
            Stmt::If { branches, else_branch, label, .. } => Stmt::If {
                branches: branches.into_iter().map(|(c, b)| {
                    (c.map(|e| subst_expr(e, expr_map, span)), subst_macro_stmts(&b, expr_map, name_map, caller_block, span))
                }).collect(),
                else_branch: else_branch.map(|b| subst_macro_stmts(&b, expr_map, name_map, caller_block, span)),
                label,
                span,
            },
            Stmt::While { cond, body, label, .. } => Stmt::While {
                cond: subst_expr(cond, expr_map, span),
                body: subst_macro_stmts(&body, expr_map, name_map, caller_block, span),
                label,
                span,
            },
            Stmt::Loop { count, body, label, .. } => Stmt::Loop {
                count: subst_expr(count, expr_map, span),
                body: subst_macro_stmts(&body, expr_map, name_map, caller_block, span),
                label,
                span,
            },
            Stmt::ExprStmt { expr, .. } => Stmt::ExprStmt { expr: subst_expr(expr, expr_map, span), span },
            Stmt::Return { value, ret_type, .. } => Stmt::Return {
                value: value.map(|e| subst_expr(e, expr_map, span)),
                ret_type,
                span,
            },
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => Stmt::AttemptHandle {
                try_body: subst_macro_stmts(&try_body, expr_map, name_map, caller_block, span),
                err_var: name_map.get(&err_var).cloned().unwrap_or(err_var),
                handle_body: subst_macro_stmts(&handle_body, expr_map, name_map, caller_block, span),
                span,
            },
            Stmt::BracketBlockCall { callee, args, block, .. } => Stmt::BracketBlockCall {
                callee: subst_expr(callee, expr_map, span),
                args: args.into_iter().map(|a| match a {
                    CallArg::Positional(e) => CallArg::Positional(subst_expr(e, expr_map, span)),
                    CallArg::Named { key, value } => CallArg::Named { key, value: subst_expr(value, expr_map, span) },
                }).collect(),
                block: subst_macro_stmts(&block, expr_map, name_map, caller_block, span),
                span,
            },
            other => other,
        };
        out.push(mapped);
    }
    out
}

// ===========================================================================
// AUTOMATIC PURE LEAF-FUNCTION INLINING (zero-config, helps VM + .ssbc + AOT)
// ===========================================================================

fn extract_inline_leaf(decl: &FnDecl) -> Option<InlineLeaf> {
    let params: Vec<String> = decl.params.iter().map(|p| match p {
        ParamSpec::Positional(s) => s.clone(),
        ParamSpec::NamedAlias { local_name, .. } => local_name.clone(),
    }).collect();
    if decl.body.len() == 1
        && let Stmt::Return { value: Some(e), ret_type: None, .. } = &decl.body[0]
        && !expr_calls_name(e, &decl.name)
    {
        return Some(InlineLeaf { params, body_expr: e.clone() });
    }
    if decl.body.len() == 2
        && let Stmt::If { branches, else_branch: None, .. } = &decl.body[0]
        && branches.len() == 1
        && let (Some(cond), bstmts) = &branches[0]
        && bstmts.len() == 1
        && let Stmt::Return { value: Some(then_e), ret_type: None, .. } = &bstmts[0]
        && let Stmt::Return { value: Some(else_e), ret_type: None, .. } = &decl.body[1]
        && !expr_calls_name(cond, &decl.name)
        && !expr_calls_name(then_e, &decl.name)
        && !expr_calls_name(else_e, &decl.name)
    {
        let body_expr = Expr::Ternary {
            cond: Box::new(cond.clone()),
            then_expr: Box::new(then_e.clone()),
            else_expr: Box::new(else_e.clone()),
            span: decl.span,
        };
        return Some(InlineLeaf { params, body_expr });
    }
    None
}

fn is_pure_cheap_expr(e: &Expr) -> bool {
    match e {
        Expr::Int(_, _) | Expr::Float(_, _) | Expr::Bool(_, _) | Expr::Null(_) | Expr::Ident(_, _) => true,
        Expr::Unary { op: UnaryOp::Neg | UnaryOp::Not, expr, .. } => is_pure_cheap_expr(expr),
        Expr::Binary { left, right, .. } => is_pure_cheap_expr(left) && is_pure_cheap_expr(right),
        Expr::BracketCall { callee, args, .. }
            if args.len() == 1
                && matches!(callee.as_ref(), Expr::Ident(_, _))
                && matches!(&args[0], CallArg::Positional(idx) if is_pure_cheap_expr(idx)) => true,
        _ => false,
    }
}

fn expr_calls_name(e: &Expr, target: &str) -> bool {
    match e {
        Expr::BracketCall { callee, args, .. } => {
            if matches!(callee.as_ref(), Expr::Ident(n, _) if n == target) { return true; }
            expr_calls_name(callee, target)
                || args.iter().any(|a| match a { CallArg::Positional(x) | CallArg::Named { value: x, .. } => expr_calls_name(x, target) })
        }
        Expr::Unary { expr, .. } | Expr::Cast { expr, .. } => expr_calls_name(expr, target),
        Expr::Binary { left, right, .. } | Expr::NullCoalesce { left, right, .. } => {
            expr_calls_name(left, target) || expr_calls_name(right, target)
        }
        Expr::Ternary { cond, then_expr, else_expr, .. } => {
            expr_calls_name(cond, target) || expr_calls_name(then_expr, target) || expr_calls_name(else_expr, target)
        }
        _ => false,
    }
}

fn count_ident_uses(e: &Expr, target: &str) -> usize {
    match e {
        Expr::Ident(n, _) => usize::from(n == target),
        Expr::Unary { expr, .. } | Expr::Cast { expr, .. } | Expr::TypeOf(expr, _) => count_ident_uses(expr, target),
        Expr::Binary { left, right, .. } | Expr::NullCoalesce { left, right, .. } => {
            count_ident_uses(left, target) + count_ident_uses(right, target)
        }
        Expr::Ternary { cond, then_expr, else_expr, .. } => {
            count_ident_uses(cond, target) + count_ident_uses(then_expr, target) + count_ident_uses(else_expr, target)
        }
        Expr::BracketCall { callee, args, .. } => {
            count_ident_uses(callee, target)
                + args.iter().map(|a| match a { CallArg::Positional(x) | CallArg::Named { value: x, .. } => count_ident_uses(x, target) }).sum::<usize>()
        }
        _ => 0,
    }
}

fn subst_expr(e: Expr, map: &HashMap<String, Expr>, span: Span) -> Expr {
    match e {
        Expr::Ident(n, s) => map.get(&n).cloned().unwrap_or(Expr::Ident(n, s)),
        Expr::Unary { op, expr, .. } => Expr::Unary { op, expr: Box::new(subst_expr(*expr, map, span)), span },
        Expr::Binary { left, op, right, .. } => Expr::Binary {
            left: Box::new(subst_expr(*left, map, span)),
            op,
            right: Box::new(subst_expr(*right, map, span)),
            span,
        },
        Expr::Ternary { cond, then_expr, else_expr, .. } => Expr::Ternary {
            cond: Box::new(subst_expr(*cond, map, span)),
            then_expr: Box::new(subst_expr(*then_expr, map, span)),
            else_expr: Box::new(subst_expr(*else_expr, map, span)),
            span,
        },
        Expr::NullCoalesce { left, right, .. } => Expr::NullCoalesce {
            left: Box::new(subst_expr(*left, map, span)),
            right: Box::new(subst_expr(*right, map, span)),
            span,
        },
        Expr::Cast { expr, target, .. } => Expr::Cast { expr: Box::new(subst_expr(*expr, map, span)), target, span },
        Expr::TypeOf(inner, ..) => Expr::TypeOf(Box::new(subst_expr(*inner, map, span)), span),
        Expr::Member { object, field, .. } => Expr::Member { object: Box::new(subst_expr(*object, map, span)), field, span },
        Expr::FString(parts, ..) => Expr::FString(
            parts.into_iter().map(|p| match p {
                FStrPart::Text(t) => FStrPart::Text(t),
                FStrPart::Interp(ex) => FStrPart::Interp(subst_expr(ex, map, span)),
            }).collect(),
            span,
        ),
        Expr::BracketCall { callee, args, .. } => Expr::BracketCall {
            callee: Box::new(subst_expr(*callee, map, span)),
            args: args.into_iter().map(|a| match a {
                CallArg::Positional(x) => CallArg::Positional(subst_expr(x, map, span)),
                CallArg::Named { key, value } => CallArg::Named { key, value: subst_expr(value, map, span) },
            }).collect(),
            span,
        },
        other => other,
    }
}
