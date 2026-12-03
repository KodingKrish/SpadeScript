#!/usr/bin/env python3
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_turbofast"


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("src", "tests"):
        shutil.copytree(ROOT / rel, BACKUP / rel)


def restore() -> None:
    for rel in ("src", "tests"):
        d = ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        shutil.copytree(BACKUP / rel, d)


def sub_once(path: Path, old: str, new: str, label: str) -> None:
    txt = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if new in txt:
        return
    if old not in txt:
        raise RuntimeError(f"Missing anchor in {path.name}: {label}")
    path.write_text(txt.replace(old, new, 1), encoding="utf-8")


def patch_bytecode() -> None:
    bp = ROOT / "src" / "bytecode.rs"
    txt = bp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "CmpLocalJumpFalse" in txt:
        return

    sub_once(
        bp,
        "#[derive(Debug, Clone, PartialEq)]\npub enum OpCode {",
        """#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CmpKind { Lt, Gt, Lte, Gte, Eq, Neq }

#[derive(Debug, Clone, PartialEq)]
pub enum OpCode {""",
        "bc_cmpkind",
    )
    sub_once(
        bp,
        "    Jump(usize), JumpIfFalse(usize), JumpSource { site_id: usize, stop_at: Option<usize> },",
        "    Jump(usize), JumpIfFalse(usize),\n    CmpLocalJumpFalse { a_slot: usize, b_slot: usize, cmp: CmpKind, target: usize },\n    GetLocalListOffset(usize, usize, i64),\n    SetLocalListOffset(usize, usize, i64),\n    JumpSource { site_id: usize, stop_at: Option<usize> },",
        "bc_op_variants",
    )
    sub_once(
        bp,
        "            OpCode::Jump(t) | OpCode::JumpIfFalse(t) => *t = target,",
        "            OpCode::Jump(t) | OpCode::JumpIfFalse(t) | OpCode::CmpLocalJumpFalse { target: t, .. } => *t = target,",
        "bc_patch_jump",
    )
    sub_once(
        bp,
        "        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }",
        """        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }
        OpCode::GetLocalListOffset(a, i, d) => { buf.push(59); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::SetLocalListOffset(a, i, d) => { buf.push(60); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => {
            buf.push(61); write_u64(*a_slot as u64, buf); write_u64(*b_slot as u64, buf);
            buf.push(*cmp as u8); write_u64(*target as u64, buf);
        }""",
        "bc_write_ops",
    )
    sub_once(
        bp,
        "        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),",
        """        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),
        59 => OpCode::GetLocalListOffset(r.read_usize()?, r.read_usize()?, r.read_i64()?),
        60 => OpCode::SetLocalListOffset(r.read_usize()?, r.read_usize()?, r.read_i64()?),
        61 => {
            let a_slot = r.read_usize()?; let b_slot = r.read_usize()?;
            let cmp = match r.read_u8()? {
                0 => CmpKind::Lt, 1 => CmpKind::Gt, 2 => CmpKind::Lte,
                3 => CmpKind::Gte, 4 => CmpKind::Eq, 5 => CmpKind::Neq,
                _ => return Err(SpadeError::compile("Invalid CmpKind byte", None)),
            };
            OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target: r.read_usize()? }
        }""",
        "bc_read_ops",
    )


def patch_compiler() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "CmpLocalJumpFalse" in txt:
        return

    sub_once(
        cp,
        "    fn lookup_local(&self, name: &str) -> Option<usize> {",
        """    fn compile_cond_jump_false(&mut self, cond: &Expr, chunk: &mut Chunk, span: Span) -> Result<usize, SpadeError> {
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

    fn lookup_local(&self, name: &str) -> Option<usize> {""",
        "comp_cond_helper",
    )

    sub_once(
        cp,
        "                AssignTarget::Index { object, index } => { self.compile_expr(object, chunk)?; self.compile_expr(index, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetIndex, span.line, span.col); }",
        """                AssignTarget::Index { object, index } => {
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
                }""",
        "comp_set_local_list",
    )

    sub_once(
        cp,
        """                    if let Some(cond) = opt_cond {
                        self.compile_expr(cond, chunk)?;
                        false_jump = Some(chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col));
                    }""",
        """                    if let Some(cond) = opt_cond {
                        false_jump = Some(self.compile_cond_jump_false(cond, chunk, *span)?);
                    }""",
        "comp_if_fused",
    )
    sub_once(
        cp,
        """            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                self.compile_expr(cond, chunk)?;
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);""",
        """            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                let exit_jump = self.compile_cond_jump_false(cond, chunk, *span)?;""",
        "comp_while_fused",
    )

    sub_once(
        cp,
        """                if args.len() == 1
                    && let CallArg::Positional(e0) = &args[0]
                    && let (Expr::Ident(aname, _), Expr::Ident(iname, _)) = (callee.as_ref(), e0)
                    && let (Some(aslot), Some(islot)) = (self.lookup_local(aname), self.lookup_local(iname))
                {
                    chunk.emit(OpCode::GetLocalList(aslot, islot), span.line, span.col);
                    return Ok(());
                }""",
        """                if args.len() == 1 && let CallArg::Positional(e0) = &args[0] && let Expr::Ident(aname, _) = callee.as_ref() {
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
                }""",
        "comp_get_local_list_offset",
    )


def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "CmpLocalJumpFalse" in txt:
        return

    sub_once(
        vp,
        "use crate::bytecode::{Chunk, CompiledModule, Constant, OpCode};",
        "use crate::bytecode::{Chunk, CmpKind, CompiledModule, Constant, OpCode};",
        "vm_import_cmpkind",
    )

    new_arms = """                        OpCode::GetLocalListOffset(arr_slot, idx_slot, delta) => {
                            if *arr_slot >= llen || *idx_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let fallback = {
                                let a = &self.local_stack[lbase + *arr_slot].value;
                                let b = &self.local_stack[lbase + *idx_slot].value;
                                if let (Value::List(list), Value::Int(base_idx)) = (a, b) {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                    None
                                } else {
                                    Some((a.clone(), b.clone()))
                                }
                            };
                            if let Some((callee, bval)) = fallback {
                                self.binary_add_vals(bval, Value::Int(*delta))?;
                                let arg0 = self.pop_val()?;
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
                        OpCode::SetLocalListOffset(arr_slot, idx_slot, delta) => {
                            if *arr_slot >= llen || *idx_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let val = self.pop_val()?;
                            let a = &self.local_stack[lbase + *arr_slot].value;
                            let b = &self.local_stack[lbase + *idx_slot].value;
                            match (a, b) {
                                (Value::List(list), Value::Int(base_idx)) => {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let mut l = list.borrow_mut();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    l[idx as usize] = val;
                                }
                                (Value::Dic(dic), key) => {
                                    let dic_rc = Rc::clone(dic);
                                    let kc = key.clone();
                                    let ks = if *delta == 0 { kc.to_spade_string() } else {
                                        self.binary_add_vals(kc, Value::Int(*delta))?;
                                        self.pop_val()?.to_spade_string()
                                    };
                                    let mut d = dic_rc.borrow_mut();
                                    if let Some((_, ex)) = d.iter_mut().find(|(k, _)| k == &ks) { *ex = val; } else { d.push((ks, val)); }
                                }
                                (other, _) => return Err(SpadeError::runtime(format!("Cannot index-assign into {}", other.type_name()))),
                            }
                        }
                        OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => {
                            if *a_slot >= llen || *b_slot >= llen { return Err(SpadeError::runtime("Local slot OOB")); }
                            let a = &self.local_stack[lbase + *a_slot].value;
                            let b = &self.local_stack[lbase + *b_slot].value;
                            let cond = match (a, b) {
                                (Value::Int(x), Value::Int(y)) => match cmp {
                                    CmpKind::Lt => x < y, CmpKind::Gt => x > y,
                                    CmpKind::Lte => x <= y, CmpKind::Gte => x >= y,
                                    CmpKind::Eq => x == y, CmpKind::Neq => x != y,
                                },
                                (Value::Float(x), Value::Float(y)) => match cmp {
                                    CmpKind::Lt => x < y, CmpKind::Gt => x > y,
                                    CmpKind::Lte => x <= y, CmpKind::Gte => x >= y,
                                    CmpKind::Eq => x == y, CmpKind::Neq => x != y,
                                },
                                (Value::Int(x), Value::Float(y)) => {
                                    let xf = *x as f64;
                                    match cmp { CmpKind::Lt => xf < *y, CmpKind::Gt => xf > *y, CmpKind::Lte => xf <= *y, CmpKind::Gte => xf >= *y, CmpKind::Eq => xf == *y, CmpKind::Neq => xf != *y }
                                }
                                (Value::Float(x), Value::Int(y)) => {
                                    let yf = *y as f64;
                                    match cmp { CmpKind::Lt => *x < yf, CmpKind::Gt => *x > yf, CmpKind::Lte => *x <= yf, CmpKind::Gte => *x >= yf, CmpKind::Eq => *x == yf, CmpKind::Neq => *x != yf }
                                }
                                _ => match cmp {
                                    CmpKind::Eq => a.spade_eq(b),
                                    CmpKind::Neq => !a.spade_eq(b),
                                    _ => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", a.type_name(), b.type_name()))),
                                },
                            };
                            if !cond {
                                if *target > code_len { return Err(SpadeError::runtime("Jump target OOB")); }
                                ip = *target;
                            }
                        }
                        OpCode::SetIndex => {"""

    sub_once(vp, "                        OpCode::SetIndex => {", new_arms, "vm_turbo_ops")


def patch_codegen_c() -> None:
    cg = ROOT / "src" / "codegen_c.rs"
    if not cg.is_file():
        return
    txt = cg.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ss_cond_lt" in txt:
        return

    sub_once(
        cg,
        "    l->len = 0; l->cap = cap > 0 ? cap : 4;",
        "    l->len = 0; l->cap = cap > 16 ? cap : 16;",
        "c_list_cap16",
    )
    sub_once(
        cg,
        "static inline SSVal ss_neg(SSVal a) {",
        """static inline bool ss_cond_lt(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i < b.as.i) : ss_truthy(ss_lt(a, b)); }
static inline bool ss_cond_gt(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i > b.as.i) : ss_truthy(ss_gt(a, b)); }
static inline bool ss_cond_lte(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i <= b.as.i) : ss_truthy(ss_lte(a, b)); }
static inline bool ss_cond_gte(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i >= b.as.i) : ss_truthy(ss_gte(a, b)); }
static inline bool ss_cond_eq(SSVal a, SSVal b) { return ss_eq_bool(a, b); }
static inline bool ss_cond_neq(SSVal a, SSVal b) { return !ss_eq_bool(a, b); }
static inline void ss_inc(SSVal *v, int64_t d) { if (__builtin_expect(v->tag == SS_INT, 1)) v->as.i += d; else *v = ss_add(*v, ss_int(d)); }
static inline SSVal ss_neg(SSVal a) {""",
        "c_bool_conds",
    )
    sub_once(
        cg,
        '        .args([\n            "-O3",',
        '        .args([\n            "-O3",\n            "-march=native",\n            "-fno-math-errno",',
        "c_march_native",
    )
    # Use direct bool conditions in if/while + ss_inc for j = j + 1
    sub_once(
        cg,
        "    fn is_declared_local(&self, name: &str) -> bool {",
        """    fn emit_cond_bool(&mut self, expr: &Expr) -> Result<String, SpadeError> {
        if let Expr::Binary { left, op, right, .. } = expr {
            let fname = match op {
                BinaryOp::Lt => Some("ss_cond_lt"), BinaryOp::Gt => Some("ss_cond_gt"),
                BinaryOp::Lte => Some("ss_cond_lte"), BinaryOp::Gte => Some("ss_cond_gte"),
                BinaryOp::Eq => Some("ss_cond_eq"), BinaryOp::Neq => Some("ss_cond_neq"),
                _ => None,
            };
            if let Some(f) = fname {
                return Ok(format!("{f}({}, {})", self.emit_expr(left)?, self.emit_expr(right)?));
            }
        }
        Ok(format!("ss_truthy({})", self.emit_expr(expr)?))
    }

    fn is_declared_local(&self, name: &str) -> bool {""",
        "c_emit_cond_bool",
    )
    sub_once(
        cg,
        '                    AssignTarget::Var(name) => { let _ = writeln!(self.out, "{pad}v_{name} = {rhs};"); }',
        """                    AssignTarget::Var(name) => {
                        if let Expr::Binary { left, op, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                            && ln == name && matches!(op, BinaryOp::Add | BinaryOp::Sub)
                        {
                            let delta = if *op == BinaryOp::Add { *d } else { -*d };
                            let _ = writeln!(self.out, "{pad}ss_inc(&v_{name}, {delta}LL);");
                        } else {
                            let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                        }
                    }""",
        "c_ss_inc",
    )
    sub_once(
        cg,
        '                        Some(c) => format!("ss_truthy({})", self.emit_expr(c)?),',
        '                        Some(c) => self.emit_cond_bool(c)?,',
        "c_if_cond_bool",
    )
    sub_once(
        cg,
        '            Stmt::While { cond, body, .. } => {\n                let cc = self.emit_expr(cond)?;\n                let _ = writeln!(self.out, "{pad}while (ss_truthy({cc})) {{");',
        '            Stmt::While { cond, body, .. } => {\n                let cc = self.emit_cond_bool(cond)?;\n                let _ = writeln!(self.out, "{pad}while ({cc}) {{");',
        "c_while_cond_bool",
    )


def main() -> int:
    backup()
    try:
        patch_bytecode()
        patch_compiler()
        patch_vm()
        patch_codegen_c()
        print("[TurboFastPatch] Applied VM superinstructions + AOT C optimizations. Running RunAllSSV_1.py...")
        res = subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"RunAllSSV_1.py exited with {res.returncode}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Rolling back due to: {exc}", file=sys.stderr)
        restore()
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        return 1


if __name__ == "__main__":
    sys.exit(main())
