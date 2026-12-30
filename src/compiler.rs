// ============================================================================
// Core Rules of SpadeScript (see src/lib.rs):
//   1. Simple when you want it, complex when you want it (Never Need)
//   2. Set and forget
//   3. Simplicity, understanding, and flexibility matter more
//   4. Fits everywhere, light, yet EXTREMELY fast
//   5. More forgiving than HTML
// ============================================================================

use crate::ast::*;
use crate::bytecode::*;
use crate::span::{SpadeError, Span};
use std::collections::{HashMap, HashSet};
use std::sync::Arc;

struct LoopContext { break_jumps: Vec<usize>, continue_jumps: Vec<usize>, scope_depth: usize }

pub struct Compiler {
    functions: Vec<FunctionProto>, classes: Vec<ClassProto>,
    sets: Vec<SetProto>, events: Vec<EventProto>,
    entry_func: Option<usize>, next_site_id: usize,
    loop_stack: Vec<LoopContext>, current_scope_depth: usize,
    in_fast_fn: bool, labeled_depth: usize,
    local_scopes: Vec<HashMap<String, usize>>, next_local_slot: usize,
    top_escaped: std::collections::HashSet<String>,
}

impl Compiler {
    pub fn new() -> Self {
        Self {
            functions: Vec::new(), classes: Vec::new(), sets: Vec::new(), events: Vec::new(),
            entry_func: None, next_site_id: 0, loop_stack: Vec::new(), current_scope_depth: 0,
            in_fast_fn: false, labeled_depth: 0, local_scopes: Vec::new(), next_local_slot: 0,
            top_escaped: std::collections::HashSet::new(),
        }
    }

    fn is_hoisted_decl(stmt: &Stmt) -> bool {
        matches!(
            stmt,
            Stmt::DefineFn(_)
                | Stmt::ClassDecl { .. }
                | Stmt::SetDecl { .. }
                | Stmt::EventDecl { .. }
                | Stmt::NodeFigDecl(_)
        )
    }

    fn compile_stmt_list(&mut self, stmts: &[Stmt], chunk: &mut Chunk) -> Result<(), SpadeError> {
        for stmt in stmts {
            if Self::is_hoisted_decl(stmt) {
                self.compile_stmt(stmt, chunk)?;
            }
        }
        for stmt in stmts {
            if !Self::is_hoisted_decl(stmt) {
                self.compile_stmt(stmt, chunk)?;
            }
        }
        Ok(())
    }

    pub fn compile(mut self, program: &Program) -> Result<CompiledModule, SpadeError> {
        let mut top_level = Chunk::new();
        let top_use_fast = !has_dynamic_top_features(&program.statements);
        self.top_escaped = if top_use_fast { collect_top_escaped(&program.statements) } else { std::collections::HashSet::new() };
        self.in_fast_fn = top_use_fast;
        if top_use_fast {
            self.local_scopes.push(HashMap::new());
            self.next_local_slot = 0;
        }
        self.compile_stmt_list(&program.statements, &mut top_level)?;
        top_level.emit(OpCode::Halt, 0, 0);
        Ok(CompiledModule { top_level: Arc::new(top_level), entry_func: self.entry_func, functions: self.functions, classes: self.classes, sets: self.sets, events: self.events })
    }

    fn compile_cond_jump_false(&mut self, cond: &Expr, chunk: &mut Chunk, span: Span) -> Result<usize, SpadeError> {
        if let Expr::Binary { left, op, right, .. } = cond
            && let (Expr::Ident(an, _), Expr::Ident(bn, _)) = (left.as_ref(), right.as_ref())
            && let (Some(a_slot), Some(b_slot)) = (self.lookup_local(an), self.lookup_local(bn))
        {
            let cmp = match op {
                BinaryOp::Lt => Some(CmpKind::Lt), BinaryOp::Gt => Some(CmpKind::Gt),
                BinaryOp::Lte => Some(CmpKind::Lte), BinaryOp::Gte => Some(CmpKind::Gte),
                BinaryOp::Eq => Some(CmpKind::Eq), BinaryOp::Neq => Some(CmpKind::Neq),
                _ => None,
            };
            if let Some(cmp) = cmp {
                return Ok(chunk.emit(OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target: 0 }, span.line, span.col));
            }
        }
        self.compile_expr(cond, chunk)?;
        Ok(chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col))
    }

    fn lookup_local(&self, name: &str) -> Option<usize> {
        for map in self.local_scopes.iter().rev() { if let Some(&slot) = map.get(name) { return Some(slot); } }
        None
    }

    fn block_has_top_decl(stmts: &[Stmt]) -> bool {
        for s in stmts {
            match s {
                Stmt::VarDecl { .. } | Stmt::AttemptHandle { .. } | Stmt::LabelAssign { .. }
                | Stmt::UnpackVarDecl { .. } | Stmt::ForIn { .. } | Stmt::DefineFn(_)
                | Stmt::ClassDecl { .. } | Stmt::SetDecl { .. } | Stmt::EventDecl { .. }
                | Stmt::NodeFigDecl(_) | Stmt::BracketDef { .. } | Stmt::DeclareRename { .. }
                | Stmt::GetImport { .. } | Stmt::ApiImport { .. } => return true,
                Stmt::If { branches, else_branch, label, .. } => {
                    if label.is_some() { return true; }
                    if branches.iter().any(|(_, b)| Self::block_has_top_decl(b)) { return true; }
                    if let Some(eb) = else_branch && Self::block_has_top_decl(eb) { return true; }
                }
                Stmt::While { body, label, .. } | Stmt::Loop { body, label, .. } => {
                    if label.is_some() || Self::block_has_top_decl(body) { return true; }
                }
                Stmt::BracketBlockCall { block, .. } => {
                    if Self::block_has_top_decl(block) { return true; }
                }
                _ => {}
            }
        }
        false
    }

    fn block_needs_scope(&self, stmts: &[Stmt], label: &Option<String>) -> bool {
        if label.is_some() || self.labeled_depth > 0 { return true; }
        if !self.in_fast_fn { return Self::block_has_top_decl(stmts); }
        for s in stmts {
            if matches!(s,
                Stmt::VarDecl { visibility: Visibility::Private | Visibility::Public | Visibility::Global, .. }
                | Stmt::VarDecl { label: Some(_), .. }
                | Stmt::AttemptHandle { .. }
            ) { return true; }
        }
        false
    }

    fn compile_block_stmts(&mut self, stmts: &[Stmt], label: Option<String>, chunk: &mut Chunk, span: Span) -> Result<(), SpadeError> {
        let needs_scope = self.block_needs_scope(stmts, &label);
        let was_labeled = label.is_some();
        if was_labeled { self.labeled_depth += 1; }
        if needs_scope { chunk.emit(OpCode::PushBlockScope { label }, span.line, span.col); self.current_scope_depth += 1; }
        if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
        self.compile_stmt_list(stmts, chunk)?;
        if self.in_fast_fn { self.local_scopes.pop(); }
        if needs_scope { self.current_scope_depth -= 1; chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
        if was_labeled { self.labeled_depth -= 1; }
        Ok(())
    }

    fn emit_default_for_type(&self, ty: &ValueType, chunk: &mut Chunk, span: Span) {
        match ty {
            ValueType::Str => { let c = chunk.add_const(Constant::Str(String::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Int => { let c = chunk.add_const(Constant::Int(0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Float => { let c = chunk.add_const(Constant::Float(0.0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Bool => { let c = chunk.add_const(Constant::Bool(false)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Null => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Raw => { let c = chunk.add_const(Constant::Raw(Vec::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::List => { chunk.emit(OpCode::MakeList(0), span.line, span.col); }
            ValueType::Dic => { chunk.emit(OpCode::MakeDic(0), span.line, span.col); }
            ValueType::Custom(_) => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
        }
    }

    fn compile_stmt(&mut self, stmt: &Stmt, chunk: &mut Chunk) -> Result<(), SpadeError> {
        match stmt {
            Stmt::VarDecl { visibility, locked, name, forced_type, init, label, span , attributes: _} => {
                match init {
                    Some(expr) => self.compile_expr(expr, chunk)?,
                    None => match forced_type {
                        Some(t) => self.emit_default_for_type(t, chunk, *span),
                        None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                    },
                }
                if self.in_fast_fn && self.labeled_depth == 0 && *visibility == Visibility::Default && label.is_none() && !self.top_escaped.contains(name) {
                    let slot = if let Some(&existing) = self.local_scopes.last().and_then(|m| m.get(name)) {
                        existing
                    } else {
                        let s = self.next_local_slot; self.next_local_slot += 1;
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone(), s); }
                        s
                    };
                    chunk.emit(OpCode::DeclareLocal { slot, locked: *locked, forced_type: forced_type.clone() }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: *locked, forced_type: forced_type.clone() }, span.line, span.col);
                    if let Some(lbl) = label {
                        chunk.emit(OpCode::BindLabelAlias { label: lbl.clone(), target: name.clone() }, span.line, span.col);
                    }
                }
            }
            Stmt::LockVar { name, span } => {
                if let Some(slot) = self.lookup_local(name) { chunk.emit(OpCode::LockLocal(slot), span.line, span.col); }
                else { chunk.emit(OpCode::LockVar(name.clone()), span.line, span.col); }
            }
            Stmt::Assign { target, value, span } => match target {
                AssignTarget::Var(name) => {
                    if let Some(slot) = self.lookup_local(name) {
                        if let Expr::Binary { left, op: BinaryOp::Add, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(delta, _)) = (left.as_ref(), right.as_ref())
                            && ln == name
                        {
                            chunk.emit(OpCode::IncLocal(slot, *delta), span.line, span.col);
                            return Ok(());
                        }
                        if let Expr::Binary { left, op: BinaryOp::Sub, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(delta, _)) = (left.as_ref(), right.as_ref())
                            && ln == name && *delta != i64::MIN
                        {
                            chunk.emit(OpCode::IncLocal(slot, -*delta), span.line, span.col);
                            return Ok(());
                        }
                        self.compile_expr(value, chunk)?;
                        chunk.emit(OpCode::StoreLocal(slot), span.line, span.col);
                    } else {
                        self.compile_expr(value, chunk)?;
                        chunk.emit(OpCode::StoreVar(name.clone()), span.line, span.col);
                    }
                }
                AssignTarget::Field { object, field } => { self.compile_expr(object, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetField(field.clone()), span.line, span.col); }
                AssignTarget::Index { object, index } => {
                    if let Expr::Ident(aname, _) = object {
                        if let Some(aslot) = self.lookup_local(aname) {
                            if let Expr::Ident(iname, _) = index
                                && let Some(islot) = self.lookup_local(iname)
                            {
                                self.compile_expr(value, chunk)?;
                                chunk.emit(OpCode::SetLocalListOffset(aslot, islot, 0), span.line, span.col);
                                return Ok(());
                            }
                            if let Expr::Binary { left, op, right, .. } = index
                                && let (Expr::Ident(iname, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                                && let Some(islot) = self.lookup_local(iname)
                            {
                                let delta = match op {
                                    BinaryOp::Add => Some(*d),
                                    BinaryOp::Sub if *d != i64::MIN => Some(-*d),
                                    _ => None,
                                };
                                if let Some(delta) = delta {
                                    self.compile_expr(value, chunk)?;
                                    chunk.emit(OpCode::SetLocalListOffset(aslot, islot, delta), span.line, span.col);
                                    return Ok(());
                                }
                            }
                        }
                    }
                    self.compile_expr(object, chunk)?; self.compile_expr(index, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetIndex, span.line, span.col);
                }
            },
            Stmt::If { branches, else_branch, label, span } => {
                let mut end_jumps = Vec::new();
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let mut false_jump = None;
                    if let Some(cond) = opt_cond {
                        false_jump = Some(self.compile_cond_jump_false(cond, chunk, *span)?);
                    }
                    let block_label = if i == 0 { label.clone() } else { None };
                    self.compile_block_stmts(body, block_label, chunk, *span)?;
                    end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                    if let Some(fj) = false_jump { chunk.patch_jump(fj, chunk.code.len()); }
                }
                if let Some(eb) = else_branch { self.compile_block_stmts(eb, None, chunk, *span)?; }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }
            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                let exit_jump = self.compile_cond_jump_false(cond, chunk, *span)?;
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), continue_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                let lctx = self.loop_stack.pop().unwrap();
                for cj in lctx.continue_jumps { chunk.patch_jump(cj, loop_start); }
                for bj in lctx.break_jumps { chunk.patch_jump(bj, after_loop); }
            }
            Stmt::Loop { count, body, label, span } => {
                let counter_name = format!("__loop_ctr_{}", self.next_site_id);
                self.next_site_id += 1;
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                self.compile_expr(count, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: counter_name.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let loop_start = chunk.code.len();
                chunk.emit(OpCode::LoadVar(counter_name.clone()), span.line, span.col);
                let zero = chunk.add_const(Constant::Int(0));
                chunk.emit(OpCode::LoadConst(zero), span.line, span.col);
                chunk.emit(OpCode::Gt, span.line, span.col);
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadVar(counter_name.clone()), span.line, span.col);
                let one = chunk.add_const(Constant::Int(1));
                chunk.emit(OpCode::LoadConst(one), span.line, span.col);
                chunk.emit(OpCode::Sub, span.line, span.col);
                chunk.emit(OpCode::StoreVar(counter_name), span.line, span.col);
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), continue_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                let lctx = self.loop_stack.pop().unwrap();
                for cj in lctx.continue_jumps { chunk.patch_jump(cj, loop_start); }
                for bj in lctx.break_jumps { chunk.patch_jump(bj, after_loop); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
            }
            Stmt::Continue { span } => {
                let Some(ctx) = self.loop_stack.last() else { return Err(SpadeError::compile("'continue' outside loop", Some(*span))); };
                for _ in 0..self.current_scope_depth.saturating_sub(ctx.scope_depth) { chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
                let jmp = chunk.emit(OpCode::Jump(0), span.line, span.col);
                self.loop_stack.last_mut().unwrap().continue_jumps.push(jmp);
            }
            Stmt::ForIn { var_name, iterable, body, label, span } => {
                let id = self.next_site_id; self.next_site_id += 1;
                let lst_var = format!("__for_list_{id}");
                let idx_var = format!("__for_idx_{id}");
                let len_var = format!("__for_len_{id}");
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                self.compile_expr(iterable, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: lst_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let z = chunk.add_const(Constant::Int(0));
                chunk.emit(OpCode::LoadConst(z), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: idx_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                chunk.emit(OpCode::LoadVar("len".into()), span.line, span.col);
                chunk.emit(OpCode::LoadVar(lst_var.clone()), span.line, span.col);
                chunk.emit(OpCode::Call1, span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: len_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);

                let loop_start = chunk.code.len();
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                chunk.emit(OpCode::LoadVar(len_var), span.line, span.col);
                chunk.emit(OpCode::Lt, span.line, span.col);
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), continue_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                chunk.emit(OpCode::PushBlockScope { label: label.clone() }, span.line, span.col);
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                chunk.emit(OpCode::LoadVar(lst_var), span.line, span.col);
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                chunk.emit(OpCode::Call1, span.line, span.col);
                if self.in_fast_fn && self.labeled_depth == 0 {
                    let vslot = self.next_local_slot; self.next_local_slot += 1;
                    self.local_scopes.last_mut().unwrap().insert(var_name.clone(), vslot);
                    chunk.emit(OpCode::DeclareLocal { slot: vslot, locked: false, forced_type: None }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::DeclareVar { name: var_name.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                }
                self.compile_stmt_list(body, chunk)?;
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);

                let cont_ip = chunk.code.len();
                chunk.emit(OpCode::LoadVar(idx_var.clone()), span.line, span.col);
                let one = chunk.add_const(Constant::Int(1));
                chunk.emit(OpCode::LoadConst(one), span.line, span.col);
                chunk.emit(OpCode::Add, span.line, span.col);
                chunk.emit(OpCode::StoreVar(idx_var), span.line, span.col);
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);

                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                let lctx = self.loop_stack.pop().unwrap();
                for cj in lctx.continue_jumps { chunk.patch_jump(cj, cont_ip); }
                for bj in lctx.break_jumps { chunk.patch_jump(bj, after_loop); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
            }
            Stmt::UnpackVarDecl { visibility, locked, names, init, span } => {
                let id = self.next_site_id; self.next_site_id += 1;
                let tmp_var = format!("__unpack_{id}");
                self.compile_expr(init, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: tmp_var.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                for (i, n) in names.iter().enumerate() {
                    chunk.emit(OpCode::LoadVar(tmp_var.clone()), span.line, span.col);
                    let ic = chunk.add_const(Constant::Int(i as i64));
                    chunk.emit(OpCode::LoadConst(ic), span.line, span.col);
                    chunk.emit(OpCode::Call1, span.line, span.col);
                    if self.in_fast_fn && self.labeled_depth == 0 && *visibility == Visibility::Default {
                        let slot = self.next_local_slot; self.next_local_slot += 1;
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(n.clone(), slot); }
                        chunk.emit(OpCode::DeclareLocal { slot, locked: *locked, forced_type: None }, span.line, span.col);
                    } else {
                        chunk.emit(OpCode::DeclareVar { name: n.clone(), visibility: *visibility, locked: *locked, forced_type: None }, span.line, span.col);
                    }
                }
            }
            Stmt::Assert { cond, msg, span } => {
                self.compile_expr(cond, chunk)?;
                match msg {
                    Some(m) => self.compile_expr(m, chunk)?,
                    None => { let mc = chunk.add_const(Constant::Str("Assertion failed".into())); chunk.emit(OpCode::LoadConst(mc), span.line, span.col); }
                }
                chunk.emit(OpCode::Assert, span.line, span.col);
            }
            Stmt::Break { span } => {
                let Some(ctx) = self.loop_stack.last() else { return Err(SpadeError::compile("'break[]' outside loop", Some(*span))); };
                for _ in 0..self.current_scope_depth.saturating_sub(ctx.scope_depth) { chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
                let jmp = chunk.emit(OpCode::Jump(0), span.line, span.col);
                self.loop_stack.last_mut().unwrap().break_jumps.push(jmp);
            }
            Stmt::GotoLine { target_line, target_col, stop_at, span } => {
                let stop_val = match stop_at {
                    Some(Expr::Int(n, _)) if *n >= 0 => Some(*n as usize),
                    Some(_) => return Err(SpadeError::compile("stopAt[loop: N] expects non-negative int literal", Some(*span))),
                    None => None,
                };
                self.compile_expr(target_line, chunk)?; self.compile_expr(target_col, chunk)?;
                let site_id = self.next_site_id; self.next_site_id += 1;
                chunk.emit(OpCode::JumpSource { site_id, stop_at: stop_val }, span.line, span.col);
            }
            Stmt::SetDecl { name, cases, span } => {
                let (mut case_exprs, mut case_bodies) = (Vec::with_capacity(cases.len()), Vec::with_capacity(cases.len()));
                for (expr, body) in cases {
                    let mut ec = Chunk::new();
                    let saved_fast = self.in_fast_fn;
                    let saved_scopes = std::mem::take(&mut self.local_scopes);
                    self.in_fast_fn = false;
                    self.compile_expr(expr, &mut ec)?;
                    ec.emit(OpCode::Return(None), expr.span().line, expr.span().col);
                    case_exprs.push(Arc::new(ec));
                    let mut bc = Chunk::new();
                    self.compile_stmt_list(body, &mut bc)?;
                    self.in_fast_fn = saved_fast;
                    self.local_scopes = saved_scopes;
                    let nc = bc.add_const(Constant::Null);
                    bc.emit(OpCode::LoadConst(nc), span.line, span.col);
                    bc.emit(OpCode::Return(None), span.line, span.col);
                    case_bodies.push(Arc::new(bc));
                }
                let set_idx = self.sets.len();
                self.sets.push(SetProto { name: name.clone(), case_exprs, case_bodies });
                let c = chunk.add_const(Constant::SetRef(set_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::DefineFn(decl) => {
                let fn_idx = self.compile_fn_proto(decl)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), decl.span.line, decl.span.col);
                chunk.emit(OpCode::DeclareVar { name: decl.name.clone(), visibility: decl.visibility, locked: false, forced_type: None }, decl.span.line, decl.span.col);
                if let Some(lbl) = &decl.label {
                    chunk.emit(OpCode::BindLabelAlias { label: lbl.clone(), target: decl.name.clone() }, decl.span.line, decl.span.col);
                    let mut prepop_keys = Vec::new();
                    for s in &decl.body {
                        if let Stmt::VarDecl { visibility: Visibility::Private, name, init: Some(init_expr), forced_type, .. } = s {
                            if is_static_expr(init_expr) { self.compile_expr(init_expr, chunk)?; prepop_keys.push(name.clone()); }
                            else if let Some(ft) = forced_type { self.emit_default_for_type(ft, chunk, decl.span); prepop_keys.push(name.clone()); }
                        }
                    }
                    if !prepop_keys.is_empty() {
                        chunk.emit(OpCode::PrepopulateLabelMembers { label: lbl.clone(), keys: prepop_keys }, decl.span.line, decl.span.col);
                    }
                }
            }
            Stmt::Return { value, ret_type, span } => {
                match value {
                    Some(e) => self.compile_expr(e, chunk)?,
                    None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                }
                chunk.emit(OpCode::Return(ret_type.clone()), span.line, span.col);
            }
            Stmt::ProgramInit { name, body, label, span } => {
                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), subfunctions: Vec::new(), label: label.clone(), span: *span , attributes: Vec::new()};
                let fn_idx = self.compile_fn_proto(&decl)?;
                if name == "initalize" || name == "initialize" || self.entry_func.is_none() { self.entry_func = Some(fn_idx); }
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::GetImport { module, alias, span } => {
                if alias.is_some() {
                    chunk.emit(OpCode::ImportAs { module: module.clone(), alias: alias.clone() }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::Import(module.clone()), span.line, span.col);
                }
            }
            Stmt::ApiImport { target, alias, span } => {
                chunk.emit(OpCode::ApiConnect { target: target.clone(), alias: alias.clone() }, span.line, span.col);
            }
            Stmt::DeclareRename { old_name, new_name, span } => {
                chunk.emit(OpCode::DeclareRename { old_name: old_name.clone(), new_name: new_name.clone() }, span.line, span.col);
            }
            Stmt::BracketDef { name, params, body, span } => {
                let decl = FnDecl {
                    visibility: Visibility::Public,
                    name: name.clone(),
                    params: params.iter().map(|p| ParamSpec::Positional(p.clone())).collect(),
                    body: body.clone(),
                    subfunctions: Vec::new(),
                    label: None,
                    span: *span,
                 attributes: Vec::new()};
                let fn_idx = self.compile_fn_proto(&decl)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::BracketBlockCall { callee, args, block, span } => {
                let saved_fast = self.in_fast_fn;
                let saved_scopes = std::mem::take(&mut self.local_scopes);
                self.in_fast_fn = false;
                let mut blk_chunk = Chunk::new();
                for s in block { self.compile_stmt(s, &mut blk_chunk)?; }
                self.in_fast_fn = saved_fast;
                self.local_scopes = saved_scopes;
                let nc = blk_chunk.add_const(Constant::Null);
                blk_chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                blk_chunk.emit(OpCode::Return(None), span.line, span.col);
                let ev_idx = self.events.len();
                self.events.push(EventProto { name: format!("__block_{ev_idx}"), chunk: Arc::new(blk_chunk) });

                self.compile_expr(callee, chunk)?;
                let (mut pos_argc, mut named_keys) = (0usize, Vec::new());
                for arg in args {
                    if let CallArg::Positional(e) = arg { self.compile_expr(e, chunk)?; pos_argc += 1; }
                }
                for arg in args {
                    if let CallArg::Named { key, value } = arg { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                }
                chunk.emit(OpCode::AttachBlock { ev_idx }, span.line, span.col);
                chunk.emit(OpCode::Call { pos_argc, named_keys }, span.line, span.col);
                chunk.emit(OpCode::Pop, span.line, span.col);
            }
            Stmt::ClassDecl { visibility, name, params, methods, span , attributes: _} => {
                let mut compiled_methods = Vec::with_capacity(methods.len());
                for m in methods { compiled_methods.push((m.name.clone(), self.compile_fn_proto(m)?)); }
                let cls_idx = self.classes.len();
                self.classes.push(ClassProto { name: name.clone(), visibility: *visibility, params: params.clone(), methods: compiled_methods });
                let c = chunk.add_const(Constant::ClassRef(cls_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::AttemptHandle { try_body, err_var, handle_body, span } => {
                let push_try_ip = chunk.emit(OpCode::PushTry { catch_ip: 0, err_var: err_var.clone() }, span.line, span.col);
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                self.compile_stmt_list(try_body, chunk)?;
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.emit(OpCode::PopTry, span.line, span.col);
                let skip_catch = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(push_try_ip, chunk.code.len());
                chunk.emit(OpCode::PushBlockScope { label: None }, span.line, span.col);
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                self.compile_stmt_list(handle_body, chunk)?;
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.patch_jump(skip_catch, chunk.code.len());
            }
            Stmt::EventDecl { visibility, name, body, span , attributes: _} => {
                let _ = visibility;
                let saved_fast = self.in_fast_fn;
                let saved_scopes = std::mem::take(&mut self.local_scopes);
                self.in_fast_fn = false;
                let mut ev_chunk = Chunk::new();
                self.compile_stmt_list(body, &mut ev_chunk)?;
                self.in_fast_fn = saved_fast;
                self.local_scopes = saved_scopes;
                let nc = ev_chunk.add_const(Constant::Null);
                ev_chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                ev_chunk.emit(OpCode::Return(None), span.line, span.col);
                let ev_idx = self.events.len();
                self.events.push(EventProto { name: name.clone(), chunk: Arc::new(ev_chunk) });
                let c = chunk.add_const(Constant::EventRef(ev_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::RunEvent { name, span } => { chunk.emit(OpCode::RunEvent(name.clone()), span.line, span.col); }
            Stmt::AttributeDirective(_) => {},
            Stmt::LabelAssign { visibility, label, target_var, init, span } => {
                if let Some(tvar) = target_var {
                    let c = chunk.add_const(Constant::Null);
                    chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                    chunk.emit(OpCode::DeclareVar { name: tvar.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                    chunk.emit(OpCode::BindLabelAlias { label: label.clone(), target: tvar.clone() }, span.line, span.col);
                } else {
                    match init { Some(e) => self.compile_expr(e, chunk)?, None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); } }
                    chunk.emit(OpCode::DeclareVar { name: label.clone(), visibility: *visibility, locked: false, forced_type: None }, span.line, span.col);
                }
            }
            Stmt::NodeFigDecl(nf) => {
                let synth = if let Some(cf) = &nf.custom_fn { (**cf).clone() } else { compile_nodefig_to_fn(nf) };
                let fn_idx = self.compile_fn_proto(&synth)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), nf.span.line, nf.span.col);
                chunk.emit(OpCode::DeclareVar { name: nf.name.clone(), visibility: nf.visibility, locked: false, forced_type: None }, nf.span.line, nf.span.col);
            }
            Stmt::ExprStmt { expr, span } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Pop, span.line, span.col); }
        }
        Ok(())
    }

    fn compile_fn_proto(&mut self, decl: &FnDecl) -> Result<usize, SpadeError> {
        let saved_loops = std::mem::take(&mut self.loop_stack);
        let saved_depth = self.current_scope_depth;
        let saved_fast = self.in_fast_fn;
        let saved_labeled = self.labeled_depth;
        let saved_scopes = std::mem::take(&mut self.local_scopes);
        let saved_next_slot = self.next_local_slot;
        let saved_top_escaped = std::mem::take(&mut self.top_escaped);

        self.current_scope_depth = 0; self.labeled_depth = 0;
        let use_fast = decl.label.is_none() && decl.subfunctions.is_empty();
        self.in_fast_fn = use_fast; self.next_local_slot = 0;
        if use_fast {
            let mut root_map = HashMap::new();
            for p in &decl.params {
                let pname = match p { ParamSpec::Positional(n) => n.clone(), ParamSpec::NamedAlias { local_name, .. } => local_name.clone() };
                root_map.insert(pname, self.next_local_slot);
                self.next_local_slot += 1;
            }
            self.local_scopes.push(root_map);
        }

        let mut fn_chunk = Chunk::new();
        if decl.subfunctions.is_empty() {
            self.compile_stmt_list(&decl.body, &mut fn_chunk)?;
        } else {
            let mut end_jumps = Vec::new();
            for sf in &decl.subfunctions {
                fn_chunk.emit(OpCode::LoadVar("subfunction".into()), sf.span.line, sf.span.col);
                let sc = fn_chunk.add_const(Constant::Str(sf.name.clone()));
                fn_chunk.emit(OpCode::LoadConst(sc), sf.span.line, sf.span.col);
                fn_chunk.emit(OpCode::Eq, sf.span.line, sf.span.col);
                let jf = fn_chunk.emit(OpCode::JumpIfFalse(0), sf.span.line, sf.span.col);
                for s in &sf.body { self.compile_stmt(s, &mut fn_chunk)?; }
                end_jumps.push(fn_chunk.emit(OpCode::Jump(0), sf.span.line, sf.span.col));
                fn_chunk.patch_jump(jf, fn_chunk.code.len());
            }
            self.compile_stmt_list(&decl.body, &mut fn_chunk)?;
            let end_ip = fn_chunk.code.len();
            for ej in end_jumps { fn_chunk.patch_jump(ej, end_ip); }
        }
        let nc = fn_chunk.add_const(Constant::Null);
        fn_chunk.emit(OpCode::LoadConst(nc), decl.span.line, decl.span.col);
        fn_chunk.emit(OpCode::Return(None), decl.span.line, decl.span.col);

        let num_locals = if use_fast { self.next_local_slot } else { 0 };
        self.loop_stack = saved_loops; self.current_scope_depth = saved_depth;
        self.in_fast_fn = saved_fast; self.labeled_depth = saved_labeled;
        self.local_scopes = saved_scopes; self.next_local_slot = saved_next_slot; self.top_escaped = saved_top_escaped;

        let idx = self.functions.len();
        self.functions.push(FunctionProto {
            name: decl.name.clone(), visibility: decl.visibility, params: decl.params.clone(),
            label: decl.label.clone(), num_locals, chunk: Arc::new(fn_chunk),
        });
        Ok(idx)
    }

    fn compile_expr(&mut self, expr: &Expr, chunk: &mut Chunk) -> Result<(), SpadeError> {
        let span = expr.span();
        match expr {
            Expr::Int(v, _) => { let c = chunk.add_const(Constant::Int(*v)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Float(v, _) => { let c = chunk.add_const(Constant::Float(*v)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Str(s, _) | Expr::RawStr(s, _) => { let c = chunk.add_const(Constant::Str(s.clone())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Bool(b, _) => { let c = chunk.add_const(Constant::Bool(*b)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::Null(_) => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            Expr::TypeDefault(t, _) => self.emit_default_for_type(t, chunk, span),
            Expr::Ident(name, _) => {
                if let Some(slot) = self.lookup_local(name) { chunk.emit(OpCode::LoadLocal(slot), span.line, span.col); }
                else { chunk.emit(OpCode::LoadVar(name.clone()), span.line, span.col); }
            }
            Expr::Spread { expr, .. } => {
                self.compile_expr(expr, chunk)?;
                chunk.emit(OpCode::Cast(ValueType::List), span.line, span.col);
            }
            Expr::Lambda { param, body, .. } => {
                let decl = FnDecl {
                    visibility: Visibility::Default,
                    name: format!("__lambda_{}_{}", span.line, span.col),
                    params: vec![ParamSpec::Positional(param.clone())],
                    body: vec![Stmt::Return { value: Some((**body).clone()), ret_type: None, span }],
                    subfunctions: Vec::new(),
                    label: None,
                    span,
                    attributes: Vec::new(),
                };
                let fn_idx = self.compile_fn_proto(&decl)?;
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
            }
            Expr::ListLit(items, _) => {
                let has_spread = items.iter().any(|it| matches!(it, Expr::Spread { .. }));
                if !has_spread {
                    for item in items { self.compile_expr(item, chunk)?; }
                    chunk.emit(OpCode::MakeList(items.len()), span.line, span.col);
                } else if items.is_empty() {
                    chunk.emit(OpCode::MakeList(0), span.line, span.col);
                } else {
                    for (idx, item) in items.iter().enumerate() {
                        match item {
                            Expr::Spread { expr, .. } => {
                                self.compile_expr(expr, chunk)?;
                                chunk.emit(OpCode::Cast(ValueType::List), span.line, span.col);
                            }
                            other => {
                                self.compile_expr(other, chunk)?;
                                chunk.emit(OpCode::MakeList(1), span.line, span.col);
                            }
                        }
                        if idx > 0 {
                            chunk.emit(OpCode::Add, span.line, span.col);
                        }
                    }
                }
            }
            Expr::DicLit(entries, _) => { for (k, v) in entries { self.compile_expr(k, chunk)?; self.compile_expr(v, chunk)?; } chunk.emit(OpCode::MakeDic(entries.len()), span.line, span.col); }
            Expr::FString(parts, _) => {
                for p in parts {
                    match p {
                        FStrPart::Text(t) => { let c = chunk.add_const(Constant::Str(t.clone())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                        FStrPart::Interp(e) => self.compile_expr(e, chunk)?,
                    }
                }
                chunk.emit(OpCode::BuildFString(parts.len()), span.line, span.col);
            }
            Expr::Unary { op, expr, .. } => {
                self.compile_expr(expr, chunk)?;
                chunk.emit(match op { UnaryOp::Neg => OpCode::Neg, UnaryOp::Not => OpCode::Not }, span.line, span.col);
            }
            Expr::Binary { left, op: BinaryOp::Or, right, .. } => {
                self.compile_expr(left, chunk)?;
                let true_c = chunk.add_const(Constant::Bool(true));
                let false_c = chunk.add_const(Constant::Bool(false));

                // If left is false, jump to evaluate right
                let false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                // Left was true: push True and jump to end
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                // Left was false: evaluate right
                let next_ip = chunk.code.len();
                chunk.patch_jump(false_jump, next_ip);
                self.compile_expr(right, chunk)?;

                let r_false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let r_end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                let r_next_ip = chunk.code.len();
                chunk.patch_jump(r_false_jump, r_next_ip);
                chunk.emit(OpCode::LoadConst(false_c), span.line, span.col);

                let finish_ip = chunk.code.len();
                chunk.patch_jump(end_jump, finish_ip);
                chunk.patch_jump(r_end_jump, finish_ip);
            }
            Expr::Binary { left, op: BinaryOp::And, right, .. } => {
                self.compile_expr(left, chunk)?;
                let false_c = chunk.add_const(Constant::Bool(false));
                let true_c = chunk.add_const(Constant::Bool(true));

                // If left is false, short-circuit immediately
                let false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);

                // Left was true: evaluate right
                self.compile_expr(right, chunk)?;
                let r_false_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadConst(true_c), span.line, span.col);
                let end_jump = chunk.emit(OpCode::Jump(0), span.line, span.col);

                // Either left or right was false: push False
                let next_ip = chunk.code.len();
                chunk.patch_jump(false_jump, next_ip);
                chunk.patch_jump(r_false_jump, next_ip);
                chunk.emit(OpCode::LoadConst(false_c), span.line, span.col);

                let finish_ip = chunk.code.len();
                chunk.patch_jump(end_jump, finish_ip);
            }
            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte,
                    BinaryOp::Pow => OpCode::Pow, BinaryOp::In => OpCode::In, BinaryOp::NotIn => OpCode::NotIn,
                    BinaryOp::And | BinaryOp::Or => unreachable!(),
                }, span.line, span.col);
            }
            Expr::Member { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetField(field.clone()), span.line, span.col); }
            Expr::SafeMember { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetFieldSafe(field.clone()), span.line, span.col); }
            Expr::Dbg { expr, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Dbg { line: span.line, col: span.col }, span.line, span.col); }
            Expr::Ternary { cond, then_expr, else_expr, .. } => {
                self.compile_expr(cond, chunk)?;
                let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                self.compile_expr(then_expr, chunk)?;
                let je = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(jf, chunk.code.len());
                self.compile_expr(else_expr, chunk)?;
                chunk.patch_jump(je, chunk.code.len());
            }
            Expr::NullCoalesce { left, right, .. } => {
                self.compile_expr(left, chunk)?;
                let tid = self.next_site_id; self.next_site_id += 1;
                let tv = format!("__nc_{tid}");
                chunk.emit(OpCode::DeclareVar { name: tv.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                chunk.emit(OpCode::LoadVar(tv.clone()), span.line, span.col);
                let nc = chunk.add_const(Constant::Null);
                chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                chunk.emit(OpCode::Neq, span.line, span.col);
                let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                chunk.emit(OpCode::LoadVar(tv), span.line, span.col);
                let je = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(jf, chunk.code.len());
                self.compile_expr(right, chunk)?;
                chunk.patch_jump(je, chunk.code.len());
            }
            Expr::Match { scrutinee, arms, .. } => {
                let tid = self.next_site_id; self.next_site_id += 1;
                let mv = format!("__match_{tid}");
                self.compile_expr(scrutinee, chunk)?;
                chunk.emit(OpCode::DeclareVar { name: mv.clone(), visibility: Visibility::Private, locked: false, forced_type: None }, span.line, span.col);
                let mut end_jumps = Vec::new();
                let mut matched_default = false;
                for (pat_opt, val_expr) in arms {
                    if let Some(pat) = pat_opt {
                        chunk.emit(OpCode::LoadVar(mv.clone()), span.line, span.col);
                        self.compile_expr(pat, chunk)?;
                        chunk.emit(OpCode::Eq, span.line, span.col);
                        let jf = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
                        self.compile_expr(val_expr, chunk)?;
                        end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                        chunk.patch_jump(jf, chunk.code.len());
                    } else {
                        self.compile_expr(val_expr, chunk)?;
                        end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                        matched_default = true;
                    }
                }
                if !matched_default {
                    let nc = chunk.add_const(Constant::Null);
                    chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }
            Expr::BracketCall { callee, args, .. } => {
                if let Expr::Member { object, field, .. } = callee.as_ref()
                    && field == "color"
                    && let Expr::BracketCall { callee: inner_c, args: inner_args, .. } = object.as_ref()
                    && matches!(inner_c.as_ref(), Expr::Ident(n, _) if n == "write")
                    && inner_args.len() == 1
                    && args.len() == 1
                    && let (CallArg::Positional(msg_e), CallArg::Positional(col_e)) = (&inner_args[0], &args[0])
                {
                    self.compile_expr(msg_e, chunk)?;
                    self.compile_expr(col_e, chunk)?;
                    chunk.emit(OpCode::WriteColored, span.line, span.col);
                    return Ok(());
                }
                if let Expr::Member { object, field, .. } = callee.as_ref()
                    && (field == "insert" || field == "overwrite")
                    && let Expr::Member { object: var_obj, field: vfield, .. } = object.as_ref()
                    && vfield == "var"
                    && let Expr::Ident(vname, _) = var_obj.as_ref()
                {
                    if field == "insert" {
                        if let Some(a0) = args.first() {
                            match a0 { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.compile_expr(e, chunk)? }
                        } else {
                            let nc = chunk.add_const(Constant::Str(String::new()));
                            chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                        }
                        chunk.emit(OpCode::VarInsert(vname.clone()), span.line, span.col);
                    } else {
                        for i in 0..2 {
                            if let Some(a) = args.get(i) {
                                match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.compile_expr(e, chunk)? }
                            } else {
                                let nc = chunk.add_const(Constant::Null);
                                chunk.emit(OpCode::LoadConst(nc), span.line, span.col);
                            }
                        }
                        chunk.emit(OpCode::VarOverwrite(vname.clone()), span.line, span.col);
                    }
                    return Ok(());
                }
                if args.len() == 1
                    && let Expr::Member { object, field, .. } = callee.as_ref()
                    && field == "output"
                    && let CallArg::Positional(Expr::Ident(port_name, pspan)) = &args[0]
                    && self.lookup_local(port_name).is_none()
                {
                    self.compile_expr(object, chunk)?;
                    chunk.emit(OpCode::GetField("output".into()), span.line, span.col);
                    let pc = chunk.add_const(Constant::Str(port_name.clone()));
                    chunk.emit(OpCode::LoadConst(pc), pspan.line, pspan.col);
                    chunk.emit(OpCode::Call1, span.line, span.col);
                    return Ok(());
                }
                if args.len() == 1 && let CallArg::Positional(e0) = &args[0] && let Expr::Ident(aname, _) = callee.as_ref() {
                    if let Some(aslot) = self.lookup_local(aname) {
                        if let Expr::Ident(iname, _) = e0 && let Some(islot) = self.lookup_local(iname) {
                            chunk.emit(OpCode::GetLocalList(aslot, islot), span.line, span.col);
                            return Ok(());
                        }
                        if let Expr::Binary { left, op, right, .. } = e0
                            && let (Expr::Ident(iname, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                            && let Some(islot) = self.lookup_local(iname)
                        {
                            let delta = match op {
                                BinaryOp::Add => Some(*d),
                                BinaryOp::Sub if *d != i64::MIN => Some(-*d),
                                _ => None,
                            };
                            if let Some(delta) = delta {
                                chunk.emit(OpCode::GetLocalListOffset(aslot, islot, delta), span.line, span.col);
                                return Ok(());
                            }
                        }
                    }
                }
                self.compile_expr(callee, chunk)?;
                if args.is_empty() {
                    chunk.emit(OpCode::Call0, span.line, span.col);
                } else if args.len() == 1 && let CallArg::Positional(e0) = &args[0] {
                    self.compile_expr(e0, chunk)?;
                    chunk.emit(OpCode::Call1, span.line, span.col);
                } else if args.len() == 2 && let (CallArg::Positional(e0), CallArg::Positional(e1)) = (&args[0], &args[1]) {
                    self.compile_expr(e0, chunk)?; self.compile_expr(e1, chunk)?;
                    chunk.emit(OpCode::Call2, span.line, span.col);
                } else {
                    let (mut pos_argc, mut named_keys) = (0usize, Vec::new());
                    for arg in args {
                        match arg {
                            CallArg::Positional(e) => { self.compile_expr(e, chunk)?; pos_argc += 1; }
                            CallArg::Named { key, value } => { self.compile_expr(value, chunk)?; named_keys.push(key.clone()); }
                        }
                    }
                    chunk.emit(OpCode::Call { pos_argc, named_keys }, span.line, span.col);
                }
            }
            Expr::FileOp { args, .. } => {
                let mut keys = Vec::with_capacity(args.len());
                for a in args { self.compile_expr(&a.value, chunk)?; keys.push(a.key.clone()); }
                chunk.emit(OpCode::FileOp(keys), span.line, span.col);
            }
            Expr::Cast { expr, target, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Cast(target.clone()), span.line, span.col); }
            Expr::Random { min, max, seed, .. } => {
                self.compile_expr(min, chunk)?; self.compile_expr(max, chunk)?;
                if let Some(se) = seed {
                    self.compile_expr(se, chunk)?;
                    chunk.emit(OpCode::RandomRange { has_seed: true }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::RandomRange { has_seed: false }, span.line, span.col);
                }
            }
            Expr::TimerRead { id, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerRead, span.line, span.col); }
            Expr::TimerCmd { id, action, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerCmd(action.clone()), span.line, span.col); }
            Expr::KeyQuery { key, query, .. } => { self.compile_expr(key, chunk)?; chunk.emit(OpCode::KeyQuery(query.clone()), span.line, span.col); }
            Expr::MouseQuery { axis, .. } => { chunk.emit(OpCode::MouseQuery(axis.clone()), span.line, span.col); }
            Expr::SubfunctionName(_) => { chunk.emit(OpCode::SubfunctionName, span.line, span.col); }
            Expr::LabelRoot(_) => { chunk.emit(OpCode::LoadLabelRoot, span.line, span.col); }
            Expr::ApiRoot(_) => { chunk.emit(OpCode::LoadApiRoot, span.line, span.col); }
            Expr::FindExpr { needle, haystack, .. } => {
                self.compile_expr(needle, chunk)?; self.compile_expr(haystack, chunk)?;
                chunk.emit(OpCode::FindOp, span.line, span.col);
            }
            Expr::SeparateExpr { target, start, end, .. } => {
                self.compile_expr(target, chunk)?; self.compile_expr(start, chunk)?; self.compile_expr(end, chunk)?;
                chunk.emit(OpCode::SeparateOp, span.line, span.col);
            }
            Expr::RangeExpr { start, end, .. } => {
                self.compile_expr(start, chunk)?; self.compile_expr(end, chunk)?;
                chunk.emit(OpCode::MakeRange, span.line, span.col);
            }
            Expr::TypeOf(inner, _) => {
                self.compile_expr(inner, chunk)?;
                chunk.emit(OpCode::TypeOfOp, span.line, span.col);
            }
        }
        Ok(())
    }
}
impl Default for Compiler { fn default() -> Self { Self::new() } }
fn is_static_expr(expr: &Expr) -> bool {
    matches!(expr, Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _))
}

fn compile_nodefig_to_fn(nf: &NodeFigDef) -> FnDecl {
    let sp = nf.span;
    let mut body = Vec::new();
    let mut out_entries = Vec::new();
    let mut declared_vars: HashSet<String> = nf.inputs.iter().cloned().collect();

    for item in &nf.items {
        if let NodeFigItem::VarNode { name, ty, label } = item {
            if !name.is_empty() && declared_vars.insert(name.clone()) {
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: name.clone(), forced_type: ty.clone(), init: ty.as_ref().map(|t| Expr::TypeDefault(t.clone(), sp)), label: label.clone(), span: sp , attributes: Vec::new()});
            }
            if let Some(lbl) = label && declared_vars.insert(lbl.clone()) {
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl.clone(), forced_type: ty.clone(), init: ty.as_ref().map(|t| Expr::TypeDefault(t.clone(), sp)), label: None, span: sp , attributes: Vec::new()});
            }
        }
    }

    for item in &nf.items {
        match item {
            NodeFigItem::Math { mode, in1, in2, out_var, label } => {
                let lbl_name = label.clone().unwrap_or_else(|| "__math_node".to_string());
                let mode_var = format!("_mode_{lbl_name}");
                let val_var = format!("_val_{lbl_name}");
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: mode_var.clone(), forced_type: None, init: Some(mode.clone()), label: None, span: sp , attributes: Vec::new()});
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: val_var.clone(), forced_type: None, init: Some(Expr::Binary { left: Box::new(in1.clone()), op: BinaryOp::Add, right: Box::new(in2.clone()), span: sp }), label: None, span: sp , attributes: Vec::new()});
                let mk = |mstr: &str, bop: BinaryOp| -> (Option<Expr>, Vec<Stmt>) {
                    let cond = Expr::Binary { left: Box::new(Expr::Ident(mode_var.clone(), sp)), op: BinaryOp::Eq, right: Box::new(Expr::Str(mstr.into(), sp)), span: sp };
                    let calc = Expr::Binary { left: Box::new(in1.clone()), op: bop, right: Box::new(in2.clone()), span: sp };
                    (Some(cond), vec![Stmt::Assign { target: AssignTarget::Var(val_var.clone()), value: calc, span: sp }])
                };
                body.push(Stmt::If {
                    branches: vec![mk("multiply", BinaryOp::Mul), mk("mul", BinaryOp::Mul), mk("subtraction", BinaryOp::Sub), mk("sub", BinaryOp::Sub), mk("divide", BinaryOp::Div), mk("div", BinaryOp::Div), mk("modulo", BinaryOp::Mod)],
                    else_branch: None, label: None, span: sp,
                });
                let dic_val = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::Ident(val_var.clone(), sp))], sp);
                body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: lbl_name, forced_type: None, init: Some(dic_val), label: None, span: sp , attributes: Vec::new()});
                if let Some(ov) = out_var {
                    if declared_vars.contains(ov) {
                        body.push(Stmt::Assign { target: AssignTarget::Var(ov.clone()), value: Expr::Ident(val_var, sp), span: sp });
                    } else {
                        declared_vars.insert(ov.clone());
                        body.push(Stmt::VarDecl { visibility: Visibility::Private, locked: false, name: ov.clone(), forced_type: None, init: Some(Expr::Ident(val_var, sp)), label: None, span: sp , attributes: Vec::new()});
                    }
                }
            }
            NodeFigItem::OutputBind { port, value } => out_entries.push((Expr::Str(port.clone(), sp), value.clone())),
            NodeFigItem::VarNode { .. } => {}
        }
    }
    let ret_dic = Expr::DicLit(vec![(Expr::Str("output".into(), sp), Expr::DicLit(out_entries, sp))], sp);
    body.push(Stmt::Return { value: Some(ret_dic), ret_type: None, span: sp });
    FnDecl { visibility: nf.visibility, name: nf.name.clone(), params: nf.inputs.iter().map(|s| ParamSpec::Positional(s.clone())).collect(), body, subfunctions: Vec::new(), label: None, span: sp , attributes: Vec::new()}
}


fn has_dynamic_top_features(stmts: &[Stmt]) -> bool {
    for s in stmts {
        match s {
            Stmt::GotoLine { .. } | Stmt::LabelAssign { .. } | Stmt::DeclareRename { .. }
            | Stmt::ApiImport { .. } | Stmt::BracketDef { .. } | Stmt::NodeFigDecl(_)
            | Stmt::ProgramInit { .. } => return true,
            Stmt::GetImport { module, .. } => {
                if !module.starts_with("ss.") { return true; }
            }
            Stmt::If { branches, else_branch, label, .. } => {
                if label.is_some() { return true; }
                if branches.iter().any(|(_, b)| has_dynamic_top_features(b)) { return true; }
                if let Some(eb) = else_branch && has_dynamic_top_features(eb) { return true; }
            }
            Stmt::While { body, label, .. } | Stmt::Loop { body, label, .. } | Stmt::ForIn { body, label, .. } => {
                if label.is_some() || has_dynamic_top_features(body) { return true; }
            }
            Stmt::AttemptHandle { try_body, handle_body, .. } => {
                if has_dynamic_top_features(try_body) || has_dynamic_top_features(handle_body) { return true; }
            }
            _ => {}
        }
    }
    false
}

fn collect_expr_names(e: &Expr, out: &mut std::collections::HashSet<String>) {
    match e {
        Expr::Ident(n, _) => { out.insert(n.clone()); }
        Expr::Spread { expr, .. } | Expr::Unary { expr, .. } | Expr::Dbg { expr, .. }
        | Expr::Cast { expr, .. } | Expr::TypeOf(expr, _) => collect_expr_names(expr, out),
        Expr::Lambda { param, body, .. } => { out.insert(param.clone()); collect_expr_names(body, out); }
        Expr::ListLit(items, _) => for it in items { collect_expr_names(it, out); },
        Expr::DicLit(pairs, _) => for (k, v) in pairs { collect_expr_names(k, out); collect_expr_names(v, out); },
        Expr::FString(parts, _) => for p in parts {
            if let FStrPart::Interp(ex) = p { collect_expr_names(ex, out); }
        },
        Expr::Binary { left, right, .. } | Expr::NullCoalesce { left, right, .. } => {
            collect_expr_names(left, out); collect_expr_names(right, out);
        }
        Expr::Member { object, .. } | Expr::SafeMember { object, .. } => collect_expr_names(object, out),
        Expr::Ternary { cond, then_expr, else_expr, .. } => {
            collect_expr_names(cond, out); collect_expr_names(then_expr, out); collect_expr_names(else_expr, out);
        }
        Expr::Match { scrutinee, arms, .. } => {
            collect_expr_names(scrutinee, out);
            for (pat, body) in arms {
                if let Some(pe) = pat { collect_expr_names(pe, out); }
                collect_expr_names(body, out);
            }
        }
        Expr::BracketCall { callee, args, .. } => {
            collect_expr_names(callee, out);
            for a in args {
                match a { CallArg::Positional(ex) | CallArg::Named { value: ex, .. } => collect_expr_names(ex, out), }
            }
        }
        Expr::FileOp { args, .. } => for a in args { collect_expr_names(&a.value, out); },
        Expr::Random { min, max, seed, .. } => {
            collect_expr_names(min, out); collect_expr_names(max, out);
            if let Some(se) = seed { collect_expr_names(se, out); }
        }
        Expr::TimerRead { id, .. } | Expr::TimerCmd { id, .. } | Expr::KeyQuery { key: id, .. } => collect_expr_names(id, out),
        Expr::FindExpr { needle, haystack, .. } => { collect_expr_names(needle, out); collect_expr_names(haystack, out); }
        Expr::SeparateExpr { target, start, end, .. } => {
            collect_expr_names(target, out); collect_expr_names(start, out); collect_expr_names(end, out);
        }
        Expr::RangeExpr { start, end, .. } => { collect_expr_names(start, out); collect_expr_names(end, out); }
        _ => {}
    }
}

fn collect_stmt_names(s: &Stmt, out: &mut std::collections::HashSet<String>) {
    match s {
        Stmt::VarDecl { name, init, .. } => { out.insert(name.clone()); if let Some(e) = init { collect_expr_names(e, out); } }
        Stmt::LockVar { name, .. } => { out.insert(name.clone()); }
        Stmt::Assign { target, value, .. } => {
            match target {
                AssignTarget::Var(n) => { out.insert(n.clone()); }
                AssignTarget::Field { object, .. } => collect_expr_names(object, out),
                AssignTarget::Index { object, index } => { collect_expr_names(object, out); collect_expr_names(index, out); }
            }
            collect_expr_names(value, out);
        }
        Stmt::If { branches, else_branch, .. } => {
            for (c, b) in branches {
                if let Some(ce) = c { collect_expr_names(ce, out); }
                for bs in b { collect_stmt_names(bs, out); }
            }
            if let Some(eb) = else_branch { for bs in eb { collect_stmt_names(bs, out); } }
        }
        Stmt::While { cond, body, .. } => { collect_expr_names(cond, out); for bs in body { collect_stmt_names(bs, out); } }
        Stmt::Loop { count, body, .. } => { collect_expr_names(count, out); for bs in body { collect_stmt_names(bs, out); } }
        Stmt::ForIn { var_name, iterable, body, .. } => {
            out.insert(var_name.clone()); collect_expr_names(iterable, out);
            for bs in body { collect_stmt_names(bs, out); }
        }
        Stmt::UnpackVarDecl { names, init, .. } => { for n in names { out.insert(n.clone()); } collect_expr_names(init, out); }
        Stmt::Assert { cond, msg, .. } => { collect_expr_names(cond, out); if let Some(m) = msg { collect_expr_names(m, out); } }
        Stmt::Return { value, .. } => { if let Some(v) = value { collect_expr_names(v, out); } }
        Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
            out.insert(err_var.clone());
            for bs in try_body { collect_stmt_names(bs, out); }
            for bs in handle_body { collect_stmt_names(bs, out); }
        }
        Stmt::ExprStmt { expr, .. } => collect_expr_names(expr, out),
        Stmt::BracketBlockCall { callee, args, block, .. } => {
            collect_expr_names(callee, out);
            for a in args { match a { CallArg::Positional(ex) | CallArg::Named { value: ex, .. } => collect_expr_names(ex, out), } }
            for bs in block { collect_stmt_names(bs, out); }
        }
        Stmt::DefineFn(d) => {
            for bs in &d.body { collect_stmt_names(bs, out); }
            for sf in &d.subfunctions { for bs in &sf.body { collect_stmt_names(bs, out); } }
        }
        Stmt::ClassDecl { methods, .. } => {
            for m in methods { for bs in &m.body { collect_stmt_names(bs, out); } }
        }
        Stmt::SetDecl { cases, .. } => {
            for (e, b) in cases { collect_expr_names(e, out); for bs in b { collect_stmt_names(bs, out); } }
        }
        Stmt::EventDecl { body, .. } | Stmt::ProgramInit { body, .. } | Stmt::BracketDef { body, .. } => {
            for bs in body { collect_stmt_names(bs, out); }
        }
        Stmt::RunEvent { name, .. } => { out.insert(name.clone()); }
        _ => {}
    }
}

fn collect_local_decls(stmts: &[Stmt], locals: &mut std::collections::HashSet<String>) {
    for s in stmts {
        match s {
            Stmt::VarDecl { name, .. } => { locals.insert(name.clone()); }
            Stmt::UnpackVarDecl { names, .. } => { for n in names { locals.insert(n.clone()); } }
            Stmt::ForIn { var_name, body, .. } => { locals.insert(var_name.clone()); collect_local_decls(body, locals); }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { collect_local_decls(b, locals); }
                if let Some(eb) = else_branch { collect_local_decls(eb, locals); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => collect_local_decls(body, locals),
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                locals.insert(err_var.clone());
                collect_local_decls(try_body, locals);
                collect_local_decls(handle_body, locals);
            }
            _ => {}
        }
    }
}

fn collect_fn_free_vars(params: &[ParamSpec], body: &[Stmt], sub_bodies: &[&[Stmt]], out: &mut std::collections::HashSet<String>) {
    let mut locals = std::collections::HashSet::new();
    for p in params {
        let pn = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
        locals.insert(pn.clone());
    }
    collect_local_decls(body, &mut locals);
    for sb in sub_bodies { collect_local_decls(sb, &mut locals); }

    let mut used = std::collections::HashSet::new();
    for bs in body { collect_stmt_names(bs, &mut used); }
    for sb in sub_bodies { for bs in *sb { collect_stmt_names(bs, &mut used); } }
    for name in used {
        if !locals.contains(&name) {
            out.insert(name);
        }
    }
}

fn collect_top_escaped(stmts: &[Stmt]) -> std::collections::HashSet<String> {
    let mut out = std::collections::HashSet::new();
    for s in stmts {
        match s {
            Stmt::DefineFn(d) => {
                out.insert(d.name.clone());
                let subs: Vec<&[Stmt]> = d.subfunctions.iter().map(|sf| sf.body.as_slice()).collect();
                collect_fn_free_vars(&d.params, &d.body, &subs, &mut out);
            }
            Stmt::ClassDecl { name, params, methods, .. } => {
                out.insert(name.clone());
                let cparams: Vec<ParamSpec> = params.iter().map(|s| ParamSpec::Positional(s.clone())).collect();
                for m in methods {
                    let mut all_p = cparams.clone();
                    all_p.extend(m.params.iter().cloned());
                    collect_fn_free_vars(&all_p, &m.body, &[], &mut out);
                }
            }
            Stmt::SetDecl { name, cases, .. } => {
                out.insert(name.clone());
                for (e, b) in cases { collect_expr_names(e, &mut out); for bs in b { collect_stmt_names(bs, &mut out); } }
            }
            Stmt::EventDecl { name, body, .. } => {
                out.insert(name.clone());
                for bs in body { collect_stmt_names(bs, &mut out); }
            }
            Stmt::BracketBlockCall { block, .. } => {
                for bs in block { collect_stmt_names(bs, &mut out); }
            }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { out.extend(collect_top_escaped(b)); }
                if let Some(eb) = else_branch { out.extend(collect_top_escaped(eb)); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => {
                out.extend(collect_top_escaped(body));
            }
            _ => {}
        }
    }
    out
}
