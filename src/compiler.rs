use crate::ast::*;
use crate::bytecode::*;
use crate::span::{SpadeError, Span};
use std::collections::HashMap;
use std::sync::Arc;

struct LoopContext { break_jumps: Vec<usize>, scope_depth: usize }

pub struct Compiler {
    functions: Vec<FunctionProto>, classes: Vec<ClassProto>,
    sets: Vec<SetProto>, events: Vec<EventProto>,
    entry_func: Option<usize>, next_site_id: usize,
    loop_stack: Vec<LoopContext>, current_scope_depth: usize,
    in_fast_fn: bool, labeled_depth: usize,
    local_scopes: Vec<HashMap<String, usize>>, next_local_slot: usize,
}

impl Compiler {
    pub fn new() -> Self {
        Self {
            functions: Vec::new(), classes: Vec::new(), sets: Vec::new(), events: Vec::new(),
            entry_func: None, next_site_id: 0, loop_stack: Vec::new(), current_scope_depth: 0,
            in_fast_fn: false, labeled_depth: 0, local_scopes: Vec::new(), next_local_slot: 0,
        }
    }

    pub fn compile(mut self, program: &Program) -> Result<CompiledModule, SpadeError> {
        let mut top_level = Chunk::new();
        for stmt in &program.statements { self.compile_stmt(stmt, &mut top_level)?; }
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

    fn block_needs_scope(&self, stmts: &[Stmt], label: &Option<String>) -> bool {
        if label.is_some() || !self.in_fast_fn || self.labeled_depth > 0 { return true; }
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
        for s in stmts { self.compile_stmt(s, chunk)?; }
        if self.in_fast_fn { self.local_scopes.pop(); }
        if needs_scope { self.current_scope_depth -= 1; chunk.emit(OpCode::PopBlockScope, span.line, span.col); }
        if was_labeled { self.labeled_depth -= 1; }
        Ok(())
    }

    fn emit_default_for_type(&self, ty: ValueType, chunk: &mut Chunk, span: Span) {
        match ty {
            ValueType::Str => { let c = chunk.add_const(Constant::Str(String::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Int => { let c = chunk.add_const(Constant::Int(0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Float => { let c = chunk.add_const(Constant::Float(0.0)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Bool => { let c = chunk.add_const(Constant::Bool(false)); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Null => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::Raw => { let c = chunk.add_const(Constant::Raw(Vec::new())); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
            ValueType::List => { chunk.emit(OpCode::MakeList(0), span.line, span.col); }
            ValueType::Dic => { chunk.emit(OpCode::MakeDic(0), span.line, span.col); }
        }
    }

    fn compile_stmt(&mut self, stmt: &Stmt, chunk: &mut Chunk) -> Result<(), SpadeError> {
        match stmt {
            Stmt::VarDecl { visibility, locked, name, forced_type, init, label, span } => {
                match init {
                    Some(expr) => self.compile_expr(expr, chunk)?,
                    None => match forced_type {
                        Some(t) => self.emit_default_for_type(*t, chunk, *span),
                        None => { let c = chunk.add_const(Constant::Null); chunk.emit(OpCode::LoadConst(c), span.line, span.col); }
                    },
                }
                if self.in_fast_fn && self.labeled_depth == 0 && *visibility == Visibility::Default && label.is_none() {
                    let slot = if let Some(&existing) = self.local_scopes.last().and_then(|m| m.get(name)) {
                        existing
                    } else {
                        let s = self.next_local_slot; self.next_local_slot += 1;
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone(), s); }
                        s
                    };
                    chunk.emit(OpCode::DeclareLocal { slot, locked: *locked, forced_type: *forced_type }, span.line, span.col);
                } else {
                    chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: *visibility, locked: *locked, forced_type: *forced_type }, span.line, span.col);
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
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                for bj in self.loop_stack.pop().unwrap().break_jumps { chunk.patch_jump(bj, after_loop); }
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
                self.loop_stack.push(LoopContext { break_jumps: Vec::new(), scope_depth: self.current_scope_depth });
                self.compile_block_stmts(body, label.clone(), chunk, *span)?;
                chunk.emit(OpCode::Jump(loop_start), span.line, span.col);
                let after_loop = chunk.code.len();
                chunk.patch_jump(exit_jump, after_loop);
                for bj in self.loop_stack.pop().unwrap().break_jumps { chunk.patch_jump(bj, after_loop); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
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
                    self.in_fast_fn = false;
                    self.compile_expr(expr, &mut ec)?;
                    ec.emit(OpCode::Return(None), expr.span().line, expr.span().col);
                    case_exprs.push(Arc::new(ec));
                    let mut bc = Chunk::new();
                    for s in body { self.compile_stmt(s, &mut bc)?; }
                    self.in_fast_fn = saved_fast;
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
                            else if let Some(ft) = forced_type { self.emit_default_for_type(*ft, chunk, decl.span); prepop_keys.push(name.clone()); }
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
                chunk.emit(OpCode::Return(*ret_type), span.line, span.col);
            }
            Stmt::ProgramInit { name, body, label, span } => {
                let decl = FnDecl { visibility: Visibility::Public, name: name.clone(), params: Vec::new(), body: body.clone(), label: label.clone(), span: *span };
                let fn_idx = self.compile_fn_proto(&decl)?;
                if name == "initalize" || name == "initialize" || self.entry_func.is_none() { self.entry_func = Some(fn_idx); }
                let c = chunk.add_const(Constant::FuncRef(fn_idx));
                chunk.emit(OpCode::LoadConst(c), span.line, span.col);
                chunk.emit(OpCode::DeclareVar { name: name.clone(), visibility: Visibility::Public, locked: false, forced_type: None }, span.line, span.col);
            }
            Stmt::GetImport { module, span } => { chunk.emit(OpCode::Import(module.clone()), span.line, span.col); }
            Stmt::ClassDecl { visibility, name, params, methods, span } => {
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
                for s in try_body { self.compile_stmt(s, chunk)?; }
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.emit(OpCode::PopTry, span.line, span.col);
                let skip_catch = chunk.emit(OpCode::Jump(0), span.line, span.col);
                chunk.patch_jump(push_try_ip, chunk.code.len());
                self.current_scope_depth += 1;
                if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
                for s in handle_body { self.compile_stmt(s, chunk)?; }
                if self.in_fast_fn { self.local_scopes.pop(); }
                self.current_scope_depth -= 1;
                chunk.emit(OpCode::PopBlockScope, span.line, span.col);
                chunk.patch_jump(skip_catch, chunk.code.len());
            }
            Stmt::EventDecl { name, body, span } => {
                let saved_fast = self.in_fast_fn;
                self.in_fast_fn = false;
                let mut ev_chunk = Chunk::new();
                for s in body { self.compile_stmt(s, &mut ev_chunk)?; }
                self.in_fast_fn = saved_fast;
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

        self.current_scope_depth = 0; self.labeled_depth = 0;
        let use_fast = decl.label.is_none();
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
        for s in &decl.body { self.compile_stmt(s, &mut fn_chunk)?; }
        let nc = fn_chunk.add_const(Constant::Null);
        fn_chunk.emit(OpCode::LoadConst(nc), decl.span.line, decl.span.col);
        fn_chunk.emit(OpCode::Return(None), decl.span.line, decl.span.col);

        let num_locals = if use_fast { self.next_local_slot } else { 0 };
        self.loop_stack = saved_loops; self.current_scope_depth = saved_depth;
        self.in_fast_fn = saved_fast; self.labeled_depth = saved_labeled;
        self.local_scopes = saved_scopes; self.next_local_slot = saved_next_slot;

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
            Expr::TypeDefault(t, _) => self.emit_default_for_type(*t, chunk, span),
            Expr::Ident(name, _) => {
                if let Some(slot) = self.lookup_local(name) { chunk.emit(OpCode::LoadLocal(slot), span.line, span.col); }
                else { chunk.emit(OpCode::LoadVar(name.clone()), span.line, span.col); }
            }
            Expr::ListLit(items, _) => { for item in items { self.compile_expr(item, chunk)?; } chunk.emit(OpCode::MakeList(items.len()), span.line, span.col); }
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
            Expr::Binary { left, op, right, .. } => {
                self.compile_expr(left, chunk)?; self.compile_expr(right, chunk)?;
                chunk.emit(match op {
                    BinaryOp::Add => OpCode::Add, BinaryOp::Sub => OpCode::Sub, BinaryOp::Mul => OpCode::Mul,
                    BinaryOp::Div => OpCode::Div, BinaryOp::Mod => OpCode::Mod, BinaryOp::Eq => OpCode::Eq,
                    BinaryOp::Neq => OpCode::Neq, BinaryOp::Lt => OpCode::Lt, BinaryOp::Gt => OpCode::Gt,
                    BinaryOp::Lte => OpCode::Lte, BinaryOp::Gte => OpCode::Gte, BinaryOp::And => OpCode::And, BinaryOp::Or => OpCode::Or,
                }, span.line, span.col);
            }
            Expr::Member { object, field, .. } => { self.compile_expr(object, chunk)?; chunk.emit(OpCode::GetField(field.clone()), span.line, span.col); }
            Expr::BracketCall { callee, args, .. } => {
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
            Expr::Cast { expr, target, .. } => { self.compile_expr(expr, chunk)?; chunk.emit(OpCode::Cast(*target), span.line, span.col); }
            Expr::Random { min, max, .. } => { self.compile_expr(min, chunk)?; self.compile_expr(max, chunk)?; chunk.emit(OpCode::Random, span.line, span.col); }
            Expr::TimerRead { id, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerRead, span.line, span.col); }
            Expr::TimerCmd { id, action, .. } => { self.compile_expr(id, chunk)?; chunk.emit(OpCode::TimerCmd(action.clone()), span.line, span.col); }
            Expr::KeyQuery { key, query, .. } => { self.compile_expr(key, chunk)?; chunk.emit(OpCode::KeyQuery(query.clone()), span.line, span.col); }
            Expr::MouseQuery { axis, .. } => { chunk.emit(OpCode::MouseQuery(axis.clone()), span.line, span.col); }
        }
        Ok(())
    }
}
impl Default for Compiler { fn default() -> Self { Self::new() } }
fn is_static_expr(expr: &Expr) -> bool {
    matches!(expr, Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _))
}
