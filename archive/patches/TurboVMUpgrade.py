#!/usr/bin/env python3
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_turbo"

def backup() -> None:
    if BACKUP.exists(): shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("Cargo.toml", "src", "tests"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir(): shutil.copytree(s, d)
        elif s.is_file(): shutil.copy2(s, d)

def restore() -> None:
    for rel in ("Cargo.toml", "src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir(): shutil.rmtree(d)
        elif d.is_file(): d.unlink()
        if s.is_dir(): shutil.copytree(s, d)
        elif s.is_file(): shutil.copy2(s, d)

def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")

def patch_bytecode() -> None:
    bp = ROOT / "src" / "bytecode.rs"
    sub_once(bp, "    Call0, Call1, Call2,", "    Call0, Call1, Call2,\n    IncLocal(usize, i64),\n    GetLocalList(usize, usize),", "bc_enum")
    sub_once(bp, "        OpCode::Call2 => buf.push(54),", "        OpCode::Call2 => buf.push(54),\n        OpCode::IncLocal(s, d) => { buf.push(55); write_u64(*s as u64, buf); write_i64(*d, buf); }\n        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }", "bc_write")
    sub_once(bp, "        52 => OpCode::Call0, 53 => OpCode::Call1, 54 => OpCode::Call2,", "        52 => OpCode::Call0, 53 => OpCode::Call1, 54 => OpCode::Call2,\n        55 => OpCode::IncLocal(r.read_usize()?, r.read_i64()?),\n        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),", "bc_read")

def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    sub_once(
        cp,
        """                AssignTarget::Var(name) => {
                    self.compile_expr(value, chunk)?;
                    if let Some(slot) = self.lookup_local(name) {
                        chunk.emit(OpCode::StoreLocal(slot), span.line, span.col);
                    } else {
                        chunk.emit(OpCode::StoreVar(name.clone()), span.line, span.col);
                    }
                }""",
        """                AssignTarget::Var(name) => {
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
                }""",
        "comp_inclocal",
    )
    sub_once(
        cp,
        """            Expr::BracketCall { callee, args, .. } => {
                self.compile_expr(callee, chunk)?;
                if args.is_empty() {
                    chunk.emit(OpCode::Call0, span.line, span.col);
                } else if args.len() == 1 && let CallArg::Positional(e0) = &args[0] {
                    self.compile_expr(e0, chunk)?;
                    chunk.emit(OpCode::Call1, span.line, span.col);""",
        """            Expr::BracketCall { callee, args, .. } => {
                if args.len() == 1
                    && let CallArg::Positional(e0) = &args[0]
                    && let (Expr::Ident(aname, _), Expr::Ident(iname, _)) = (callee.as_ref(), e0)
                    && let (Some(aslot), Some(islot)) = (self.lookup_local(aname), self.lookup_local(iname))
                {
                    chunk.emit(OpCode::GetLocalList(aslot, islot), span.line, span.col);
                    return Ok(());
                }
                self.compile_expr(callee, chunk)?;
                if args.is_empty() {
                    chunk.emit(OpCode::Call0, span.line, span.col);
                } else if args.len() == 1 && let CallArg::Positional(e0) = &args[0] {
                    self.compile_expr(e0, chunk)?;
                    chunk.emit(OpCode::Call1, span.line, span.col);""",
        "comp_getlocallist",
    )

def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")

    # Replace run_until_depth + step_op with register-cached hot loop + #[cold] step_cold
    m_start = txt.find("    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {")
    m_end = txt.find("    fn pop_val(&mut self) -> Result<Value, SpadeError> {")
    if m_start == -1 or m_end == -1:
        raise RuntimeError("Could not locate run_until_depth..pop_val in src/vm.rs")

    new_engine = r'''    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        while self.frames.len() > min_depth {
            let frame_idx = self.frames.len() - 1;
            let chunk = Arc::clone(&self.frames[frame_idx].chunk);
            let code = &chunk.code;
            let code_len = code.len();
            let mut ip = self.frames[frame_idx].ip;

            let loop_res: Result<(), SpadeError> = (|| {
                loop {
                    if ip >= code_len {
                        self.frames[frame_idx].ip = ip;
                        return Ok(());
                    }
                    let op = &code[ip];
                    ip += 1;
                    match op {
                        OpCode::LoadConst(idx) => {
                            let c = chunk.constants.get(*idx).ok_or_else(|| SpadeError::runtime(format!("Constant index {idx} out of bounds")))?;
                            let val = match c {
                                Constant::Int(v) => Value::Int(*v), Constant::Float(v) => Value::Float(*v),
                                Constant::Str(s) => Value::Str(s.clone()), Constant::Bool(b) => Value::Bool(*b),
                                Constant::Null => Value::Null, Constant::Raw(r) => Value::Raw(r.clone()),
                                Constant::FuncRef(i) => Value::Function(*i), Constant::ClassRef(i) => Value::Class(*i),
                                Constant::EventRef(i) => Value::Event(*i), Constant::SetRef(i) => Value::Set(*i),
                            };
                            self.stack.push(val);
                        }
                        OpCode::LoadLocal(slot) => {
                            let val = self.frames[frame_idx].locals.get(*slot)
                                .ok_or_else(|| SpadeError::runtime("Local slot OOB"))?.value.clone();
                            self.stack.push(val);
                        }
                        OpCode::DeclareLocal { slot, locked, forced_type } => {
                            let value = self.pop_val()?;
                            if let Some(ft) = forced_type && !value.matches_type(*ft) {
                                return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                            }
                            let s = self.frames[frame_idx].locals.get_mut(*slot)
                                .ok_or_else(|| SpadeError::runtime("Local slot OOB"))?;
                            s.value = value; s.locked = *locked; s.forced_type = *forced_type;
                        }
                        OpCode::StoreLocal(slot) => {
                            let value = self.pop_val()?;
                            let s = self.frames[frame_idx].locals.get_mut(*slot)
                                .ok_or_else(|| SpadeError::runtime("Local slot OOB"))?;
                            assign_slot("<local>", s, value)?;
                        }
                        OpCode::LockLocal(slot) => {
                            let s = self.frames[frame_idx].locals.get_mut(*slot)
                                .ok_or_else(|| SpadeError::runtime("Local slot OOB"))?;
                            s.locked = true;
                        }
                        OpCode::IncLocal(slot, delta) => {
                            let s = self.frames[frame_idx].locals.get_mut(*slot)
                                .ok_or_else(|| SpadeError::runtime("Local slot OOB"))?;
                            if !s.locked && (s.forced_type.is_none() || s.forced_type == Some(ValueType::Int))
                                && let Value::Int(v) = s.value
                            {
                                s.value = Value::Int(v.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?);
                            } else {
                                let cur = s.value.clone();
                                self.binary_add_vals(cur, Value::Int(*delta))?;
                                let new_val = self.pop_val()?;
                                assign_slot("<local>", &mut self.frames[frame_idx].locals[*slot], new_val)?;
                            }
                        }
                        OpCode::GetLocalList(arr_slot, idx_slot) => {
                            let fallback = {
                                let locals = &self.frames[frame_idx].locals;
                                let a = &locals.get(*arr_slot).ok_or_else(|| SpadeError::runtime("Local slot OOB"))?.value;
                                let b = &locals.get(*idx_slot).ok_or_else(|| SpadeError::runtime("Local slot OOB"))?.value;
                                if let (Value::List(list), Value::Int(idx)) = (a, b) {
                                    let l = list.borrow();
                                    if *idx < 0 || (*idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[*idx as usize].clone());
                                    None
                                } else {
                                    Some((a.clone(), b.clone()))
                                }
                            };
                            if let Some((callee, arg0)) = fallback {
                                self.frames[frame_idx].ip = ip;
                                match callee {
                                    Value::Function(fn_idx) => { self.invoke_fn_slice(fn_idx, &[arg0])?; return Ok(()); }
                                    other => {
                                        self.invoke_value(other, vec![arg0], Vec::new())?;
                                        if self.frames.len() != frame_idx + 1 { return Ok(()); }
                                    }
                                }
                            }
                        }
                        OpCode::SetIndex => {
                            let val = self.pop_val()?; let idx = self.pop_val()?; let obj = self.pop_val()?;
                            match (obj, idx) {
                                (Value::List(list), Value::Int(i)) => {
                                    let mut l = list.borrow_mut();
                                    if i < 0 || (i as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {i} out of bounds"))); }
                                    l[i as usize] = val;
                                }
                                (Value::Dic(dic), key) => {
                                    let ks = key.to_spade_string(); let mut d = dic.borrow_mut();
                                    if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                                }
                                (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                            }
                        }
                        OpCode::Add => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_add_vals(a, b)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Sub => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_sub(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '-'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_sub, |x, y| x - y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Mul => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => {
                                self.stack.push(Value::Int(x.checked_mul(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '*'"))?));
                            }
                            (Some(b), Some(a)) => self.binary_num_vals(a, b, i64::checked_mul, |x, y| x * y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Eq => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x == y)),
                            (Some(b), Some(a)) => self.stack.push(Value::Bool(a.spade_eq(&b))),
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Neq => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x != y)),
                            (Some(b), Some(a)) => self.stack.push(Value::Bool(!a.spade_eq(&b))),
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Lt => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x < y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x < y, |x, y| x < y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Gt => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x > y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x > y, |x, y| x > y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Lte => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x <= y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x <= y, |x, y| x <= y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Gte => match (self.stack.pop(), self.stack.pop()) {
                            (Some(Value::Int(y)), Some(Value::Int(x))) => self.stack.push(Value::Bool(x >= y)),
                            (Some(b), Some(a)) => self.binary_cmp_vals(a, b, |x, y| x >= y, |x, y| x >= y)?,
                            _ => return Err(SpadeError::runtime("VM stack underflow")),
                        },
                        OpCode::Jump(target) => {
                            if *target > code_len { return Err(SpadeError::runtime(format!("Jump target {target} out of bounds"))); }
                            ip = *target;
                        }
                        OpCode::JumpIfFalse(target) => {
                            let cond = self.pop_val()?;
                            let truthy = match &cond { Value::Bool(b) => *b, Value::Int(i) => *i != 0, _ => cond.is_truthy() };
                            if !truthy {
                                if *target > code_len { return Err(SpadeError::runtime(format!("Jump target {target} out of bounds"))); }
                                ip = *target;
                            }
                        }
                        OpCode::Pop => { self.stack.pop(); }
                        OpCode::Call1 => {
                            let a0 = self.pop_val()?;
                            let callee = self.pop_val()?;
                            match (callee, a0) {
                                (Value::List(list), Value::Int(idx)) => {
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                }
                                (Value::Function(fn_idx), arg0) => {
                                    self.frames[frame_idx].ip = ip;
                                    self.invoke_fn_slice(fn_idx, &[arg0])?;
                                    return Ok(());
                                }
                                (other, arg0) => {
                                    self.frames[frame_idx].ip = ip;
                                    self.invoke_value(other, vec![arg0], Vec::new())?;
                                    if self.frames.len() != frame_idx + 1 { return Ok(()); }
                                }
                            }
                        }
                        OpCode::Call0 | OpCode::Call2 | OpCode::Call { .. } => {
                            self.frames[frame_idx].ip = ip;
                            self.step_call(op)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(()); }
                        }
                        OpCode::Return(ret_type) => {
                            self.frames[frame_idx].ip = ip;
                            self.exec_return(*ret_type)?;
                            return Ok(());
                        }
                        OpCode::Halt => {
                            self.frames[frame_idx].ip = ip;
                            if let Some(mut f) = self.frames.pop() {
                                for s in f.scopes.drain(..) { self.recycle_scope(s); }
                            }
                            return Ok(());
                        }
                        _ => {
                            self.frames[frame_idx].ip = ip;
                            self.step_cold(op, &chunk)?;
                            if self.frames.len() != frame_idx + 1 { return Ok(()); }
                            ip = self.frames[frame_idx].ip;
                        }
                    }
                }
            })();

            if let Err(err) = loop_res {
                if self.try_stack.last().is_some_and(|tf| tf.frame_depth > min_depth) {
                    let tf = self.try_stack.pop().unwrap();
                    while self.frames.len() > tf.frame_depth {
                        let mut popped = self.frames.pop().unwrap();
                        for s in popped.scopes.drain(..) { self.recycle_scope(s); }
                    }
                    let cur_len = self.frames.last().unwrap().scopes.len();
                    for _ in tf.scope_depth..cur_len {
                        let s = self.frames.last_mut().unwrap().scopes.pop().unwrap();
                        self.recycle_scope(s);
                    }
                    let catch_len = self.frames.last().unwrap().chunk.code.len();
                    if tf.catch_ip > catch_len { return Err(SpadeError::runtime("Corrupted catch_ip in bytecode")); }
                    let mut err_scope = self.take_scope(None);
                    err_scope.insert(tf.err_var, VarSlot { value: Value::Str(err.message), locked: false, visibility: Visibility::Private, forced_type: None });
                    let frame = self.frames.last_mut().unwrap();
                    frame.scopes.push(err_scope);
                    frame.ip = tf.catch_ip;
                } else { return Err(err); }
            } else if self.frames.len() == frame_idx + 1 && self.frames[frame_idx].ip >= code_len {
                let mut finished = self.frames.pop().unwrap();
                for s in finished.scopes.drain(..) { self.recycle_scope(s); }
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
                if !finished.return_to_caller { break; }
            }
        }
        Ok(())
    }

    #[inline(never)]
    fn step_call(&mut self, op: &OpCode) -> Result<(), SpadeError> {
        match op {
            OpCode::Call0 => {
                let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[])?,
                    other => self.invoke_value(other, Vec::new(), Vec::new())?,
                }
            }
            OpCode::Call2 => {
                let a1 = self.pop_val()?; let a0 = self.pop_val()?; let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[a0, a1])?,
                    other => self.invoke_value(other, vec![a0, a1], Vec::new())?,
                }
            }
            OpCode::Call { pos_argc, named_keys } => {
                if self.stack.len() < named_keys.len() + *pos_argc + 1 {
                    return Err(SpadeError::runtime("VM stack underflow in Call"));
                }
                let ns = self.stack.len() - named_keys.len();
                let nvals: Vec<Value> = self.stack.drain(ns..).collect();
                let named: Vec<(String, Value)> = named_keys.iter().cloned().zip(nvals).collect();
                let ps = self.stack.len() - *pos_argc;
                let pos_args: Vec<Value> = self.stack.drain(ps..).collect();
                let callee = self.pop_val()?;
                self.invoke_value(callee, pos_args, named)?;
            }
            _ => {}
        }
        Ok(())
    }

    #[inline(never)]
    fn exec_return(&mut self, ret_type: Option<ValueType>) -> Result<(), SpadeError> {
        let mut val = self.pop_val()?;
        if let Some(rt) = ret_type && !val.matches_type(rt) { val = cast_value(val, rt)?; }
        let mut finished = self.frames.pop().unwrap();
        let new_depth = self.frames.len();
        while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
        if let Some(lbl) = finished.fn_label.take()
            && let Some(LabelEntry::Namespace(ns)) = self.labels.get(&lbl)
            && let Some(root_scope) = finished.scopes.first()
        {
            let mut map = ns.borrow_mut();
            for (k, slot) in &root_scope.vars {
                if slot.visibility == Visibility::Private { map.members.insert(k.clone(), slot.value.clone()); }
            }
        }
        let to_caller = finished.return_to_caller;
        for s in finished.scopes.drain(..) { self.recycle_scope(s); }
        if to_caller { self.stack.push(val); } else { self.frames.clear(); }
        Ok(())
    }

    #[cold]
    #[inline(never)]
    fn step_cold(&mut self, op: &OpCode, chunk: &Chunk) -> Result<(), SpadeError> {
        match op {
            OpCode::MakeList(n) => {
                if self.stack.len() < *n { return Err(SpadeError::runtime("VM stack underflow in MakeList")); }
                let start = self.stack.len() - *n;
                let items: Vec<Value> = self.stack.drain(start..).collect();
                let v = self.gc.alloc_list(items); self.stack.push(v);
                if self.gc.should_collect() { self.collect_gc(); }
            }
            OpCode::MakeDic(n) => {
                let need = n.saturating_mul(2);
                if self.stack.len() < need { return Err(SpadeError::runtime("VM stack underflow in MakeDic")); }
                let start = self.stack.len() - need;
                let raw: Vec<Value> = self.stack.drain(start..).collect();
                let mut entries = Vec::with_capacity(*n);
                for pair in raw.chunks_exact(2) { entries.push((pair[0].to_spade_string(), pair[1].clone())); }
                let v = self.gc.alloc_dic(entries); self.stack.push(v);
                if self.gc.should_collect() { self.collect_gc(); }
            }
            OpCode::BuildFString(n) => {
                if self.stack.len() < *n { return Err(SpadeError::runtime("VM stack underflow in BuildFString")); }
                let start = self.stack.len() - *n;
                let mut out = String::new();
                for p in self.stack.drain(start..) { out.push_str(&p.to_spade_string()); }
                self.stack.push(Value::Str(out));
            }
            OpCode::LoadVar(name) => { let val = self.resolve_var(name)?; self.stack.push(val); }
            OpCode::DeclareVar { name, visibility, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(*ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch for '{name}': expected {ft:?}, got {}", value.type_name())));
                }
                self.declare_var_slot(name.clone(), VarSlot { value, locked: *locked, visibility: *visibility, forced_type: *forced_type });
            }
            OpCode::StoreVar(name) => { let val = self.pop_val()?; self.store_var(name, val)?; }
            OpCode::LockVar(name) => self.lock_var(name)?,
            OpCode::BindLabelAlias { label, target } => {
                if let Value::Function(fn_idx) = self.resolve_var(target)? {
                    let ns = self.gc.alloc_namespace(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) });
                    self.labels.insert(label.clone(), LabelEntry::Namespace(ns));
                } else {
                    self.labels.insert(label.clone(), LabelEntry::Alias(target.clone()));
                }
            }
            OpCode::PrepopulateLabelMembers { label, keys } => {
                if self.stack.len() < keys.len() { return Err(SpadeError::runtime("VM stack underflow")); }
                let start = self.stack.len() - keys.len();
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                if let Some(LabelEntry::Namespace(ns)) = self.labels.get(label) {
                    let mut map = ns.borrow_mut();
                    for (k, v) in keys.iter().zip(vals.into_iter()) { map.members.insert(k.clone(), v); }
                }
            }
            OpCode::PushBlockScope { label } => {
                let s = self.take_scope(label.clone());
                self.frames.last_mut().unwrap().scopes.push(s);
            }
            OpCode::PopBlockScope => {
                let cur_depth = self.frames.len();
                let popped = self.frames.last_mut().unwrap().scopes.pop();
                let rem_scopes = self.frames.last().unwrap().scopes.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > rem_scopes) {
                    self.try_stack.pop();
                }
                if let Some(mut scope) = popped {
                    if let Some(lbl) = scope.label.take() {
                        let mut members = HashMap::new();
                        for (k, slot) in scope.vars.drain(..) { members.insert(k, slot.value); }
                        if let Some(w) = scope.last_write.take() { members.entry("write".to_string()).or_insert(w); }
                        let ns = self.gc.alloc_namespace(NamespaceData { members, callable_func: None });
                        self.labels.insert(lbl, LabelEntry::Namespace(ns));
                    }
                    self.recycle_scope(scope);
                }
            }
            OpCode::GetField(field) => { let obj = self.pop_val()?; let v = self.get_field(obj, field)?; self.stack.push(v); }
            OpCode::SetField(field) => {
                let val = self.pop_val()?; let obj = self.pop_val()?;
                match obj {
                    Value::Object(inst) => { inst.borrow_mut().fields.insert(field.clone(), val); }
                    Value::Dic(entries) => {
                        let mut d = entries.borrow_mut();
                        if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == field) { *ex = val; } else { d.push((field.clone(), val)); }
                    }
                    Value::Namespace(ns) => { ns.borrow_mut().members.insert(field.clone(), val); }
                    other => return Err(SpadeError::runtime(format!("Cannot set field '{field}' on {}", other.type_name()))),
                }
            }
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
            OpCode::And => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() && b.is_truthy())); }
            OpCode::Or => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() || b.is_truthy())); }
            OpCode::Not => { let a = self.pop_val()?; self.stack.push(Value::Bool(!a.is_truthy())); }
            OpCode::Neg => match self.pop_val()? {
                Value::Int(i) => self.stack.push(Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?)),
                Value::Float(f) => self.stack.push(Value::Float(-f)),
                o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
            },
            OpCode::Cast(target) => { let val = self.pop_val()?; self.stack.push(cast_value(val, *target)?); }
            OpCode::FileOp(keys) => {
                if self.stack.len() < keys.len() { return Err(SpadeError::runtime("VM stack underflow in FileOp")); }
                let start = self.stack.len() - keys.len();
                let vals: Vec<Value> = self.stack.drain(start..).collect();
                let res = self.exec_file_op(keys, vals)?;
                self.stack.push(res);
            }
            OpCode::Random => {
                let max = as_int(&self.pop_val()?)?; let min = as_int(&self.pop_val()?)?;
                self.stack.push(Value::Int(random_int_inclusive(&mut self.rng_state, min, max)?));
            }
            OpCode::TimerRead => {
                let id = self.pop_val()?.to_spade_string();
                self.stack.push(Value::Float(self.timers.get(&id).map(|t| t.elapsed().as_secs_f64()).unwrap_or(0.0)));
            }
            OpCode::TimerCmd(action) => {
                let id = self.pop_val()?.to_spade_string();
                match action.as_str() {
                    "start" => { self.timers.insert(id, Instant::now()); }
                    "clear" | "reset" | "stop" => { self.timers.remove(&id); }
                    other => return Err(SpadeError::runtime(format!("Unknown timer action '{other}'"))),
                }
                self.stack.push(Value::Null);
            }
            OpCode::KeyQuery(query) => { let key = self.pop_val()?.to_spade_string(); let r = self.host.query_key(&key, query); self.stack.push(Value::Bool(r)); }
            OpCode::MouseQuery(axis) => { let v = self.host.query_mouse(axis); self.stack.push(Value::Int(v)); }
            OpCode::JumpSource { site_id, stop_at } => {
                let col_raw = as_int(&self.pop_val()?)?;
                let line_raw = as_int(&self.pop_val()?)?;
                if col_raw < 0 || line_raw < 0 {
                    return Err(SpadeError::runtime(format!("Invalid jump target line[{line_raw}], col[{col_raw}]")));
                }
                let (target_col, target_line) = (col_raw as usize, line_raw as usize);
                let count = self.jump_counts.get(site_id).copied().unwrap_or(0);
                if stop_at.is_some_and(|limit| count >= limit) {
                    self.jump_counts.insert(*site_id, 0);
                } else {
                    self.jump_counts.insert(*site_id, count + 1);
                    if let Some(sp) = chunk.source_map.iter()
                        .find(|sp| sp.line > target_line || (sp.line == target_line && sp.col >= target_col))
                        .or_else(|| chunk.source_map.iter().find(|sp| sp.line >= target_line))
                    {
                        let target_ip = sp.ip;
                        let cur_depth = self.frames.len();
                        while self.try_stack.last().is_some_and(|tf| tf.frame_depth == cur_depth && tf.scope_depth > 1) {
                            self.try_stack.pop();
                        }
                        let cur_scopes = self.frames.last().unwrap().scopes.len();
                        for _ in 1..cur_scopes {
                            let s = self.frames.last_mut().unwrap().scopes.pop().unwrap();
                            self.recycle_scope(s);
                        }
                        self.frames.last_mut().unwrap().ip = target_ip;
                    } else {
                        return Err(SpadeError::runtime(format!("line[{target_line}], col[{target_col}] target not found")));
                    }
                }
            }
            OpCode::PushTry { catch_ip, err_var } => {
                let f = self.frames.len(); let s = self.frames.last().unwrap().scopes.len();
                self.try_stack.push(TryFrame { frame_depth: f, scope_depth: s, catch_ip: *catch_ip, err_var: err_var.clone() });
            }
            OpCode::PopTry => { self.try_stack.pop(); }
            OpCode::Import(m) => self.exec_import(m)?,
            OpCode::RunEvent(ev_name) => {
                let Value::Event(ev_idx) = self.resolve_var(ev_name)? else {
                    return Err(SpadeError::runtime(format!("'{ev_name}' is not an event")));
                };
                self.invoke_event(ev_idx)?;
            }
            _ => {}
        }
        Ok(())
    }

'''
    txt = txt[:m_start] + new_engine.lstrip("\n") + txt[m_end:]
    vp.write_text(txt, encoding="utf-8")


def main() -> int:
    backup()
    try:
        patch_bytecode()
        patch_compiler()
        patch_vm()
        print("[TurboVMUpgrade] Applied register-ip + hot/cold split + GetLocalList/IncLocal. Running RunAllSSV_1.py...")
        res = subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"RunAllSSV_1.py exited with {res.returncode}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] TurboVMUpgrade failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        return 1


if __name__ == "__main__":
    sys.exit(main())
