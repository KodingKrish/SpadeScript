use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::span::SpadeError;
use std::fmt::Write as _;
use std::sync::Arc;

const MAGIC: &[u8; 5] = b"SSBC\x02";

#[derive(Debug, Clone, PartialEq)]
pub enum Constant {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    FuncRef(usize), ClassRef(usize), EventRef(usize), SetRef(usize),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SourcePoint { pub ip: usize, pub line: usize, pub col: usize }

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CmpKind { Lt, Gt, Lte, Gte, Eq, Neq }

#[derive(Debug, Clone, PartialEq)]
pub enum OpCode {
    LoadConst(usize), MakeList(usize), MakeDic(usize), BuildFString(usize),
    LoadVar(String),
    DeclareVar { name: String, visibility: Visibility, locked: bool, forced_type: Option<ValueType> },
    StoreVar(String), LockVar(String),
    LoadLocal(usize),
    DeclareLocal { slot: usize, locked: bool, forced_type: Option<ValueType> },
    StoreLocal(usize), LockLocal(usize),
    BindLabelAlias { label: String, target: String },
    PrepopulateLabelMembers { label: String, keys: Vec<String> },
    PushBlockScope { label: Option<String> }, PopBlockScope,
    GetField(String), SetField(String), SetIndex,
    Add, Sub, Mul, Div, Mod, Pow, In, NotIn, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,
    GetFieldSafe(String), Assert, Dbg { line: usize, col: usize },
    Call { pos_argc: usize, named_keys: Vec<String> },
    Call0, Call1, Call2,
    IncLocal(usize, i64),
    GetLocalList(usize, usize),
    Cast(ValueType), FileOp(Vec<String>), Random, TimerRead, TimerCmd(String),
    KeyQuery(String), MouseQuery(String),
    Jump(usize), JumpIfFalse(usize),
    CmpLocalJumpFalse { a_slot: usize, b_slot: usize, cmp: CmpKind, target: usize },
    GetLocalListOffset(usize, usize, i64),
    SetLocalListOffset(usize, usize, i64),
    JumpSource { site_id: usize, stop_at: Option<usize> },
    PushTry { catch_ip: usize, err_var: String }, PopTry,
    Return(Option<ValueType>), Import(String), RunEvent(String), Pop, Halt,
    SubfunctionName, LoadLabelRoot, LoadApiRoot,
    ImportAs { module: String, alias: Option<String> },
    DeclareRename { old_name: String, new_name: String },
    ApiConnect { target: String, alias: Option<String> },
    FindOp, RandomRange { has_seed: bool }, SeparateOp, MakeRange, TypeOfOp, WriteColored,
    VarInsert(String), VarOverwrite(String),
    AttachBlock { ev_idx: usize },
}

#[derive(Debug, Clone, PartialEq)]
pub struct Chunk { pub code: Vec<OpCode>, pub constants: Vec<Constant>, pub source_map: Vec<SourcePoint> }

impl Chunk {
    pub fn new() -> Self { Self { code: Vec::new(), constants: Vec::new(), source_map: Vec::new() } }
    pub fn add_const(&mut self, c: Constant) -> usize {
        if let Some(idx) = self.constants.iter().position(|e| e == &c) { return idx; }
        self.constants.push(c);
        self.constants.len() - 1
    }
    pub fn emit(&mut self, op: OpCode, line: usize, col: usize) -> usize {
        let ip = self.code.len();
        self.code.push(op);
        self.source_map.push(SourcePoint { ip, line, col });
        ip
    }
    pub fn patch_jump(&mut self, ip: usize, target: usize) {
        match &mut self.code[ip] {
            OpCode::Jump(t) | OpCode::JumpIfFalse(t) | OpCode::CmpLocalJumpFalse { target: t, .. } => *t = target,
            OpCode::PushTry { catch_ip, .. } => *catch_ip = target,
            _ => {}
        }
    }
}
impl Default for Chunk { fn default() -> Self { Self::new() } }

#[derive(Debug, Clone, PartialEq)]
pub struct FunctionProto {
    pub name: String, pub visibility: Visibility, pub params: Vec<ParamSpec>,
    pub label: Option<String>, pub num_locals: usize, pub chunk: Arc<Chunk>,
}
#[derive(Debug, Clone, PartialEq)]
pub struct ClassProto { pub name: String, pub visibility: Visibility, pub params: Vec<String>, pub methods: Vec<(String, usize)> }
#[derive(Debug, Clone, PartialEq)]
pub struct SetProto { pub name: String, pub case_exprs: Vec<Arc<Chunk>>, pub case_bodies: Vec<Arc<Chunk>> }
#[derive(Debug, Clone, PartialEq)]
pub struct EventProto { pub name: String, pub chunk: Arc<Chunk> }

#[derive(Debug, Clone, PartialEq)]
pub struct CompiledModule {
    pub top_level: Arc<Chunk>, pub entry_func: Option<usize>,
    pub functions: Vec<FunctionProto>, pub classes: Vec<ClassProto>,
    pub sets: Vec<SetProto>, pub events: Vec<EventProto>,
}

impl CompiledModule {
    pub fn disassemble(&self) -> String {
        let mut out = String::new();
        let _ = writeln!(out, "=== SpadeScript Compiled Module ===");
        if let Some(entry) = self.entry_func { let _ = writeln!(out, "Entry Function Index: {entry}"); }
        let _ = writeln!(out, "\n-- <top_level> --");
        disassemble_chunk(&self.top_level, &mut out);
        for (i, f) in self.functions.iter().enumerate() {
            let _ = writeln!(out, "\n-- fn[{i}] {} ({:?}, locals={}) --", f.name, f.visibility, f.num_locals);
            disassemble_chunk(&f.chunk, &mut out);
        }
        for (i, c) in self.classes.iter().enumerate() {
            let _ = writeln!(out, "\n-- class[{i}] {} params={:?} methods={:?} --", c.name, c.params, c.methods);
        }
        for (i, s) in self.sets.iter().enumerate() {
            let _ = writeln!(out, "\n-- set[{i}] {} ({} cases) --", s.name, s.case_bodies.len());
            for (ci, body) in s.case_bodies.iter().enumerate() {
                let _ = writeln!(out, "  case[{ci}] expr:"); disassemble_chunk(&s.case_exprs[ci], &mut out);
                let _ = writeln!(out, "  case[{ci}] body:"); disassemble_chunk(body, &mut out);
            }
        }
        for (i, e) in self.events.iter().enumerate() {
            let _ = writeln!(out, "\n-- event[{i}] {} --", e.name);
            disassemble_chunk(&e.chunk, &mut out);
        }
        out
    }

    pub fn to_bytes(&self) -> Vec<u8> {
        let mut buf = Vec::new();
        buf.extend_from_slice(MAGIC);
        write_chunk(&self.top_level, &mut buf);
        match self.entry_func { Some(idx) => { buf.push(1); write_u64(idx as u64, &mut buf); } None => buf.push(0) }
        write_u64(self.functions.len() as u64, &mut buf);
        for f in &self.functions {
            write_str(&f.name, &mut buf); buf.push(vis_to_u8(f.visibility));
            write_u64(f.params.len() as u64, &mut buf);
            for p in &f.params {
                match p {
                    ParamSpec::Positional(s) => { buf.push(0); write_str(s, &mut buf); }
                    ParamSpec::NamedAlias { external_key, local_name } => { buf.push(1); write_str(external_key, &mut buf); write_str(local_name, &mut buf); }
                }
            }
            write_opt_str(f.label.as_deref(), &mut buf);
            write_u64(f.num_locals as u64, &mut buf);
            write_chunk(&f.chunk, &mut buf);
        }
        write_u64(self.classes.len() as u64, &mut buf);
        for c in &self.classes {
            write_str(&c.name, &mut buf); buf.push(vis_to_u8(c.visibility));
            write_u64(c.params.len() as u64, &mut buf);
            for p in &c.params { write_str(p, &mut buf); }
            write_u64(c.methods.len() as u64, &mut buf);
            for (m, idx) in &c.methods { write_str(m, &mut buf); write_u64(*idx as u64, &mut buf); }
        }
        write_u64(self.sets.len() as u64, &mut buf);
        for s in &self.sets {
            write_str(&s.name, &mut buf);
            write_u64(s.case_exprs.len() as u64, &mut buf);
            for ce in &s.case_exprs { write_chunk(ce, &mut buf); }
            for cb in &s.case_bodies { write_chunk(cb, &mut buf); }
        }
        write_u64(self.events.len() as u64, &mut buf);
        for e in &self.events { write_str(&e.name, &mut buf); write_chunk(&e.chunk, &mut buf); }
        buf
    }

    pub fn from_bytes(bytes: &[u8]) -> Result<Self, SpadeError> {
        let mut r = ByteReader { bytes, pos: 0 };
        if r.read_bytes(5)? != MAGIC { return Err(SpadeError::compile("Invalid .ssbc magic header", None)); }
        let top_level = Arc::new(read_chunk(&mut r)?);
        let entry_func = if r.read_u8()? == 1 { Some(r.read_usize()?) } else { None };
        let fn_len = r.read_checked_count(50)?;
        let mut functions = Vec::with_capacity(fn_len);
        for _ in 0..fn_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_checked_count(9)?;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len {
                match r.read_u8()? {
                    0 => params.push(ParamSpec::Positional(r.read_str()?)),
                    1 => params.push(ParamSpec::NamedAlias { external_key: r.read_str()?, local_name: r.read_str()? }),
                    _ => return Err(SpadeError::compile("Invalid param tag", None)),
                }
            }
            let label = r.read_opt_str()?;
            let num_locals = r.read_usize()?;
            if num_locals > 65_536 { return Err(SpadeError::compile("Corrupted bytecode: num_locals exceeds limit", None)); }
            functions.push(FunctionProto { name, visibility, params, label, num_locals, chunk: Arc::new(read_chunk(&mut r)?) });
        }
        let cls_len = r.read_checked_count(25)?;
        let mut classes = Vec::with_capacity(cls_len);
        for _ in 0..cls_len {
            let name = r.read_str()?; let visibility = u8_to_vis(r.read_u8()?)?;
            let p_len = r.read_checked_count(8)?;
            let mut params = Vec::with_capacity(p_len);
            for _ in 0..p_len { params.push(r.read_str()?); }
            let m_len = r.read_checked_count(16)?;
            let mut methods = Vec::with_capacity(m_len);
            for _ in 0..m_len { methods.push((r.read_str()?, r.read_usize()?)); }
            classes.push(ClassProto { name, visibility, params, methods });
        }
        let set_len = r.read_checked_count(16)?;
        let mut sets = Vec::with_capacity(set_len);
        for _ in 0..set_len {
            let name = r.read_str()?; let n = r.read_checked_count(48)?;
            let mut case_exprs = Vec::with_capacity(n); let mut case_bodies = Vec::with_capacity(n);
            for _ in 0..n { case_exprs.push(Arc::new(read_chunk(&mut r)?)); }
            for _ in 0..n { case_bodies.push(Arc::new(read_chunk(&mut r)?)); }
            sets.push(SetProto { name, case_exprs, case_bodies });
        }
        let ev_len = r.read_checked_count(32)?;
        let mut events = Vec::with_capacity(ev_len);
        for _ in 0..ev_len { events.push(EventProto { name: r.read_str()?, chunk: Arc::new(read_chunk(&mut r)?) }); }
        Ok(Self { top_level, entry_func, functions, classes, sets, events })
    }
}

fn disassemble_chunk(chunk: &Chunk, out: &mut String) {
    for (ip, op) in chunk.code.iter().enumerate() {
        let sp = chunk.source_map.get(ip).copied().unwrap_or(SourcePoint { ip, line: 0, col: 0 });
        let _ = writeln!(out, "  {ip:04} [{:3}:{:<3}] {op:?}", sp.line, sp.col);
    }
}
fn vis_to_u8(v: Visibility) -> u8 { match v { Visibility::Default => 0, Visibility::Private => 1, Visibility::Public => 2, Visibility::Global => 3 } }
fn u8_to_vis(v: u8) -> Result<Visibility, SpadeError> {
    match v { 0 => Ok(Visibility::Default), 1 => Ok(Visibility::Private), 2 => Ok(Visibility::Public), 3 => Ok(Visibility::Global), _ => Err(SpadeError::compile("Invalid visibility", None)) }
}
fn ty_to_u8(t: &ValueType) -> u8 {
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
}
fn write_u64(v: u64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_i64(v: i64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_f64(v: f64, buf: &mut Vec<u8>) { buf.extend_from_slice(&v.to_le_bytes()); }
fn write_str(s: &str, buf: &mut Vec<u8>) { write_u64(s.len() as u64, buf); buf.extend_from_slice(s.as_bytes()); }
fn write_opt_str(s: Option<&str>, buf: &mut Vec<u8>) { match s { Some(v) => { buf.push(1); write_str(v, buf); } None => buf.push(0) } }

fn write_chunk(chunk: &Chunk, buf: &mut Vec<u8>) {
    write_u64(chunk.constants.len() as u64, buf);
    for c in &chunk.constants {
        match c {
            Constant::Int(v) => { buf.push(0); write_i64(*v, buf); }
            Constant::Float(v) => { buf.push(1); write_f64(*v, buf); }
            Constant::Str(s) => { buf.push(2); write_str(s, buf); }
            Constant::Bool(b) => { buf.push(3); buf.push(u8::from(*b)); }
            Constant::Null => buf.push(4),
            Constant::Raw(r) => { buf.push(5); write_u64(r.len() as u64, buf); buf.extend_from_slice(r); }
            Constant::FuncRef(idx) => { buf.push(6); write_u64(*idx as u64, buf); }
            Constant::ClassRef(idx) => { buf.push(7); write_u64(*idx as u64, buf); }
            Constant::EventRef(idx) => { buf.push(8); write_u64(*idx as u64, buf); }
            Constant::SetRef(idx) => { buf.push(9); write_u64(*idx as u64, buf); }
        }
    }
    write_u64(chunk.code.len() as u64, buf);
    for op in &chunk.code { write_op(op, buf); }
    write_u64(chunk.source_map.len() as u64, buf);
    for sp in &chunk.source_map { write_u64(sp.ip as u64, buf); write_u64(sp.line as u64, buf); write_u64(sp.col as u64, buf); }
}

fn write_op(op: &OpCode, buf: &mut Vec<u8>) {
    match op {
        OpCode::LoadConst(i) => { buf.push(0); write_u64(*i as u64, buf); }
        OpCode::MakeList(n) => { buf.push(1); write_u64(*n as u64, buf); }
        OpCode::MakeDic(n) => { buf.push(2); write_u64(*n as u64, buf); }
        OpCode::BuildFString(n) => { buf.push(3); write_u64(*n as u64, buf); }
        OpCode::LoadVar(s) => { buf.push(4); write_str(s, buf); }
        OpCode::DeclareVar { name, visibility, locked, forced_type } => {
            buf.push(5); write_str(name, buf); buf.push(vis_to_u8(*visibility)); buf.push(u8::from(*locked));
            match forced_type { Some(t) => { buf.push(1); write_ty_spec(t, buf); } None => buf.push(0) }
        }
        OpCode::StoreVar(s) => { buf.push(6); write_str(s, buf); }
        OpCode::LockVar(s) => { buf.push(7); write_str(s, buf); }
        OpCode::BindLabelAlias { label, target } => { buf.push(8); write_str(label, buf); write_str(target, buf); }
        OpCode::PrepopulateLabelMembers { label, keys } => {
            buf.push(9); write_str(label, buf); write_u64(keys.len() as u64, buf);
            for k in keys { write_str(k, buf); }
        }
        OpCode::PushBlockScope { label } => { buf.push(10); write_opt_str(label.as_deref(), buf); }
        OpCode::PopBlockScope => buf.push(11),
        OpCode::GetField(s) => { buf.push(12); write_str(s, buf); }
        OpCode::SetField(s) => { buf.push(13); write_str(s, buf); }
        OpCode::SetIndex => buf.push(14),
        OpCode::Add => buf.push(15), OpCode::Sub => buf.push(16), OpCode::Mul => buf.push(17),
        OpCode::Div => buf.push(18), OpCode::Mod => buf.push(19), OpCode::Eq => buf.push(20),
        OpCode::Neq => buf.push(21), OpCode::Lt => buf.push(22), OpCode::Gt => buf.push(23),
        OpCode::Lte => buf.push(24), OpCode::Gte => buf.push(25), OpCode::And => buf.push(26),
        OpCode::Or => buf.push(27), OpCode::Not => buf.push(28), OpCode::Neg => buf.push(29),
        OpCode::Call { pos_argc, named_keys } => {
            buf.push(30); write_u64(*pos_argc as u64, buf); write_u64(named_keys.len() as u64, buf);
            for k in named_keys { write_str(k, buf); }
        }
        OpCode::Cast(t) => { buf.push(31); write_ty_spec(t, buf); }
        OpCode::FileOp(keys) => { buf.push(32); write_u64(keys.len() as u64, buf); for k in keys { write_str(k, buf); } }
        OpCode::Random => buf.push(33), OpCode::TimerRead => buf.push(34),
        OpCode::TimerCmd(act) => { buf.push(35); write_str(act, buf); }
        OpCode::KeyQuery(q) => { buf.push(36); write_str(q, buf); }
        OpCode::MouseQuery(ax) => { buf.push(37); write_str(ax, buf); }
        OpCode::Jump(t) => { buf.push(38); write_u64(*t as u64, buf); }
        OpCode::JumpIfFalse(t) => { buf.push(39); write_u64(*t as u64, buf); }
        OpCode::JumpSource { site_id, stop_at } => {
            buf.push(40); write_u64(*site_id as u64, buf);
            match stop_at { Some(n) => { buf.push(1); write_u64(*n as u64, buf); } None => buf.push(0) }
        }
        OpCode::PushTry { catch_ip, err_var } => { buf.push(41); write_u64(*catch_ip as u64, buf); write_str(err_var, buf); }
        OpCode::PopTry => buf.push(42),
        OpCode::Return(rt) => { buf.push(43); match rt { Some(t) => { buf.push(1); write_ty_spec(t, buf); } None => buf.push(0) } }
        OpCode::Import(m) => { buf.push(44); write_str(m, buf); }
        OpCode::RunEvent(e) => { buf.push(45); write_str(e, buf); }
        OpCode::Pop => buf.push(46), OpCode::Halt => buf.push(47),
        OpCode::LoadLocal(s) => { buf.push(48); write_u64(*s as u64, buf); }
        OpCode::DeclareLocal { slot, locked, forced_type } => {
            buf.push(49); write_u64(*slot as u64, buf); buf.push(u8::from(*locked));
            match forced_type { Some(t) => { buf.push(1); write_ty_spec(t, buf); } None => buf.push(0) }
        }
        OpCode::StoreLocal(s) => { buf.push(50); write_u64(*s as u64, buf); }
        OpCode::LockLocal(s) => { buf.push(51); write_u64(*s as u64, buf); }
        OpCode::Call0 => buf.push(52), OpCode::Call1 => buf.push(53), OpCode::Call2 => buf.push(54),
        OpCode::IncLocal(s, d) => { buf.push(55); write_u64(*s as u64, buf); write_i64(*d, buf); }
        OpCode::GetLocalList(a, i) => { buf.push(56); write_u64(*a as u64, buf); write_u64(*i as u64, buf); }
        OpCode::SubfunctionName => buf.push(57),
        OpCode::LoadLabelRoot => buf.push(58),
        OpCode::GetLocalListOffset(a, i, d) => { buf.push(59); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::SetLocalListOffset(a, i, d) => { buf.push(60); write_u64(*a as u64, buf); write_u64(*i as u64, buf); write_i64(*d, buf); }
        OpCode::CmpLocalJumpFalse { a_slot, b_slot, cmp, target } => {
            buf.push(61); write_u64(*a_slot as u64, buf); write_u64(*b_slot as u64, buf);
            buf.push(*cmp as u8); write_u64(*target as u64, buf);
        }
        OpCode::ImportAs { module, alias } => { buf.push(62); write_str(module, buf); write_opt_str(alias.as_deref(), buf); }
        OpCode::DeclareRename { old_name, new_name } => { buf.push(63); write_str(old_name, buf); write_str(new_name, buf); }
        OpCode::ApiConnect { target, alias } => { buf.push(64); write_str(target, buf); write_opt_str(alias.as_deref(), buf); }
        OpCode::FindOp => buf.push(65),
        OpCode::RandomRange { has_seed } => { buf.push(66); buf.push(u8::from(*has_seed)); }
        OpCode::SeparateOp => buf.push(67),
        OpCode::MakeRange => buf.push(68),
        OpCode::TypeOfOp => buf.push(69),
        OpCode::WriteColored => buf.push(70),
        OpCode::VarInsert(s) => { buf.push(71); write_str(s, buf); }
        OpCode::VarOverwrite(s) => { buf.push(72); write_str(s, buf); }
        OpCode::LoadApiRoot => buf.push(73),
        OpCode::AttachBlock { ev_idx } => { buf.push(74); write_u64(*ev_idx as u64, buf); }
        OpCode::Pow => buf.push(75), OpCode::In => buf.push(76), OpCode::NotIn => buf.push(77),
        OpCode::GetFieldSafe(s) => { buf.push(78); write_str(s, buf); }
        OpCode::Assert => buf.push(79),
        OpCode::Dbg { line, col } => { buf.push(80); write_u64(*line as u64, buf); write_u64(*col as u64, buf); }
    }
}

struct ByteReader<'a> { bytes: &'a [u8], pos: usize }
impl<'a> ByteReader<'a> {
    fn remaining(&self) -> usize { self.bytes.len().saturating_sub(self.pos) }
    fn read_bytes(&mut self, len: usize) -> Result<&'a [u8], SpadeError> {
        if len > self.remaining() { return Err(SpadeError::compile("Unexpected EOF reading bytecode", None)); }
        let s = &self.bytes[self.pos..self.pos + len]; self.pos += len; Ok(s)
    }
    fn read_checked_count(&mut self, min_elem_bytes: usize) -> Result<usize, SpadeError> {
        let raw = self.read_u64()?;
        let n = usize::try_from(raw).map_err(|_| SpadeError::compile("Count overflows usize", None))?;
        if min_elem_bytes > 0 && n > self.remaining() / min_elem_bytes {
            return Err(SpadeError::compile("Corrupted bytecode: count exceeds remaining length", None));
        }
        Ok(n)
    }
    fn read_u8(&mut self) -> Result<u8, SpadeError> { Ok(self.read_bytes(1)?[0]) }
    fn read_u64(&mut self) -> Result<u64, SpadeError> { Ok(u64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_usize(&mut self) -> Result<usize, SpadeError> {
        usize::try_from(self.read_u64()?).map_err(|_| SpadeError::compile("Integer overflows usize", None))
    }
    fn read_i64(&mut self) -> Result<i64, SpadeError> { Ok(i64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_f64(&mut self) -> Result<f64, SpadeError> { Ok(f64::from_le_bytes(self.read_bytes(8)?.try_into().unwrap())) }
    fn read_str(&mut self) -> Result<String, SpadeError> {
        let len = self.read_checked_count(1)?;
        String::from_utf8(self.read_bytes(len)?.to_vec()).map_err(|_| SpadeError::compile("Invalid UTF-8", None))
    }
    fn read_opt_str(&mut self) -> Result<Option<String>, SpadeError> { if self.read_u8()? == 1 { Ok(Some(self.read_str()?)) } else { Ok(None) } }
}

fn read_chunk(r: &mut ByteReader<'_>) -> Result<Chunk, SpadeError> {
    let c_len = r.read_checked_count(1)?;
    let mut constants = Vec::with_capacity(c_len);
    for _ in 0..c_len {
        constants.push(match r.read_u8()? {
            0 => Constant::Int(r.read_i64()?), 1 => Constant::Float(r.read_f64()?),
            2 => Constant::Str(r.read_str()?), 3 => Constant::Bool(r.read_u8()? != 0), 4 => Constant::Null,
            5 => { let l = r.read_checked_count(1)?; Constant::Raw(r.read_bytes(l)?.to_vec()) }
            6 => Constant::FuncRef(r.read_usize()?), 7 => Constant::ClassRef(r.read_usize()?),
            8 => Constant::EventRef(r.read_usize()?), 9 => Constant::SetRef(r.read_usize()?),
            _ => return Err(SpadeError::compile("Invalid constant tag", None)),
        });
    }
    let op_len = r.read_checked_count(1)?;
    let mut code = Vec::with_capacity(op_len);
    for _ in 0..op_len { code.push(read_op(r)?); }
    let sm_len = r.read_checked_count(24)?;
    let mut source_map = Vec::with_capacity(sm_len);
    for _ in 0..sm_len { source_map.push(SourcePoint { ip: r.read_usize()?, line: r.read_usize()?, col: r.read_usize()? }); }
    Ok(Chunk { code, constants, source_map })
}

fn read_op(r: &mut ByteReader<'_>) -> Result<OpCode, SpadeError> {
    Ok(match r.read_u8()? {
        0 => OpCode::LoadConst(r.read_usize()?), 1 => OpCode::MakeList(r.read_usize()?),
        2 => OpCode::MakeDic(r.read_usize()?), 3 => OpCode::BuildFString(r.read_usize()?),
        4 => OpCode::LoadVar(r.read_str()?),
        5 => OpCode::DeclareVar {
            name: r.read_str()?, visibility: u8_to_vis(r.read_u8()?)?, locked: r.read_u8()? != 0,
            forced_type: read_opt_ty_spec(r)?,
        },
        6 => OpCode::StoreVar(r.read_str()?), 7 => OpCode::LockVar(r.read_str()?),
        8 => OpCode::BindLabelAlias { label: r.read_str()?, target: r.read_str()? },
        9 => {
            let label = r.read_str()?; let n = r.read_checked_count(8)?;
            let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); }
            OpCode::PrepopulateLabelMembers { label, keys }
        }
        10 => OpCode::PushBlockScope { label: r.read_opt_str()? }, 11 => OpCode::PopBlockScope,
        12 => OpCode::GetField(r.read_str()?), 13 => OpCode::SetField(r.read_str()?), 14 => OpCode::SetIndex,
        15 => OpCode::Add, 16 => OpCode::Sub, 17 => OpCode::Mul, 18 => OpCode::Div, 19 => OpCode::Mod,
        20 => OpCode::Eq, 21 => OpCode::Neq, 22 => OpCode::Lt, 23 => OpCode::Gt, 24 => OpCode::Lte,
        25 => OpCode::Gte, 26 => OpCode::And, 27 => OpCode::Or, 28 => OpCode::Not, 29 => OpCode::Neg,
        30 => {
            let pos_argc = r.read_usize()?; let n = r.read_checked_count(8)?;
            let mut named_keys = Vec::with_capacity(n); for _ in 0..n { named_keys.push(r.read_str()?); }
            OpCode::Call { pos_argc, named_keys }
        }
        31 => OpCode::Cast(read_ty_spec(r)?),
        32 => { let n = r.read_checked_count(8)?; let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); } OpCode::FileOp(keys) }
        33 => OpCode::Random, 34 => OpCode::TimerRead, 35 => OpCode::TimerCmd(r.read_str()?),
        36 => OpCode::KeyQuery(r.read_str()?), 37 => OpCode::MouseQuery(r.read_str()?),
        38 => OpCode::Jump(r.read_usize()?), 39 => OpCode::JumpIfFalse(r.read_usize()?),
        40 => OpCode::JumpSource { site_id: r.read_usize()?, stop_at: if r.read_u8()? == 1 { Some(r.read_usize()?) } else { None } },
        41 => OpCode::PushTry { catch_ip: r.read_usize()?, err_var: r.read_str()? },
        42 => OpCode::PopTry,
        43 => OpCode::Return(read_opt_ty_spec(r)?),
        44 => OpCode::Import(r.read_str()?), 45 => OpCode::RunEvent(r.read_str()?),
        46 => OpCode::Pop, 47 => OpCode::Halt,
        48 => OpCode::LoadLocal(r.read_usize()?),
        49 => OpCode::DeclareLocal {
            slot: r.read_usize()?, locked: r.read_u8()? != 0,
            forced_type: read_opt_ty_spec(r)?,
        },
        50 => OpCode::StoreLocal(r.read_usize()?), 51 => OpCode::LockLocal(r.read_usize()?),
        52 => OpCode::Call0, 53 => OpCode::Call1, 54 => OpCode::Call2,
        55 => OpCode::IncLocal(r.read_usize()?, r.read_i64()?),
        56 => OpCode::GetLocalList(r.read_usize()?, r.read_usize()?),
        57 => OpCode::SubfunctionName,
        58 => OpCode::LoadLabelRoot,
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
        }
        62 => OpCode::ImportAs { module: r.read_str()?, alias: r.read_opt_str()? },
        63 => OpCode::DeclareRename { old_name: r.read_str()?, new_name: r.read_str()? },
        64 => OpCode::ApiConnect { target: r.read_str()?, alias: r.read_opt_str()? },
        65 => OpCode::FindOp,
        66 => OpCode::RandomRange { has_seed: r.read_u8()? != 0 },
        67 => OpCode::SeparateOp,
        68 => OpCode::MakeRange,
        69 => OpCode::TypeOfOp,
        70 => OpCode::WriteColored,
        71 => OpCode::VarInsert(r.read_str()?),
        72 => OpCode::VarOverwrite(r.read_str()?),
        73 => OpCode::LoadApiRoot,
        74 => OpCode::AttachBlock { ev_idx: r.read_usize()? },
        75 => OpCode::Pow, 76 => OpCode::In, 77 => OpCode::NotIn,
        78 => OpCode::GetFieldSafe(r.read_str()?),
        79 => OpCode::Assert,
        80 => OpCode::Dbg { line: r.read_usize()?, col: r.read_usize()? },
        other => return Err(SpadeError::compile(format!("Unknown opcode byte {other}"), None)),
    })
}
