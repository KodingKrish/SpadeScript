#!/usr/bin/env python3
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_fastvm"

BYTECODE_RS = r"""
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
    Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,
    Call { pos_argc: usize, named_keys: Vec<String> },
    Call0, Call1, Call2,
    Cast(ValueType), FileOp(Vec<String>), Random, TimerRead, TimerCmd(String),
    KeyQuery(String), MouseQuery(String),
    Jump(usize), JumpIfFalse(usize), JumpSource { site_id: usize, stop_at: Option<usize> },
    PushTry { catch_ip: usize, err_var: String }, PopTry,
    Return(Option<ValueType>), Import(String), RunEvent(String), Pop, Halt,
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
            OpCode::Jump(t) | OpCode::JumpIfFalse(t) => *t = target,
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
fn ty_to_u8(t: ValueType) -> u8 {
    match t { ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3, ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7 }
}
fn u8_to_ty(v: u8) -> Result<ValueType, SpadeError> {
    match v {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        _ => Err(SpadeError::compile("Invalid ValueType", None)),
    }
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
            match forced_type { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) }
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
        OpCode::Cast(t) => { buf.push(31); buf.push(ty_to_u8(*t)); }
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
        OpCode::Return(rt) => { buf.push(43); match rt { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) } }
        OpCode::Import(m) => { buf.push(44); write_str(m, buf); }
        OpCode::RunEvent(e) => { buf.push(45); write_str(e, buf); }
        OpCode::Pop => buf.push(46), OpCode::Halt => buf.push(47),
        OpCode::LoadLocal(s) => { buf.push(48); write_u64(*s as u64, buf); }
        OpCode::DeclareLocal { slot, locked, forced_type } => {
            buf.push(49); write_u64(*slot as u64, buf); buf.push(u8::from(*locked));
            match forced_type { Some(t) => { buf.push(1); buf.push(ty_to_u8(*t)); } None => buf.push(0) }
        }
        OpCode::StoreLocal(s) => { buf.push(50); write_u64(*s as u64, buf); }
        OpCode::LockLocal(s) => { buf.push(51); write_u64(*s as u64, buf); }
        OpCode::Call0 => buf.push(52),
        OpCode::Call1 => buf.push(53),
        OpCode::Call2 => buf.push(54),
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
            forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },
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
        31 => OpCode::Cast(u8_to_ty(r.read_u8()?)?),
        32 => { let n = r.read_checked_count(8)?; let mut keys = Vec::with_capacity(n); for _ in 0..n { keys.push(r.read_str()?); } OpCode::FileOp(keys) }
        33 => OpCode::Random, 34 => OpCode::TimerRead, 35 => OpCode::TimerCmd(r.read_str()?),
        36 => OpCode::KeyQuery(r.read_str()?), 37 => OpCode::MouseQuery(r.read_str()?),
        38 => OpCode::Jump(r.read_usize()?), 39 => OpCode::JumpIfFalse(r.read_usize()?),
        40 => OpCode::JumpSource { site_id: r.read_usize()?, stop_at: if r.read_u8()? == 1 { Some(r.read_usize()?) } else { None } },
        41 => OpCode::PushTry { catch_ip: r.read_usize()?, err_var: r.read_str()? },
        42 => OpCode::PopTry,
        43 => OpCode::Return(if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None }),
        44 => OpCode::Import(r.read_str()?), 45 => OpCode::RunEvent(r.read_str()?),
        46 => OpCode::Pop, 47 => OpCode::Halt,
        48 => OpCode::LoadLocal(r.read_usize()?),
        49 => OpCode::DeclareLocal {
            slot: r.read_usize()?, locked: r.read_u8()? != 0,
            forced_type: if r.read_u8()? == 1 { Some(u8_to_ty(r.read_u8()?)?) } else { None },
        },
        50 => OpCode::StoreLocal(r.read_usize()?),
        51 => OpCode::LockLocal(r.read_usize()?),
        52 => OpCode::Call0, 53 => OpCode::Call1, 54 => OpCode::Call2,
        other => return Err(SpadeError::compile(format!("Unknown opcode byte {other}"), None)),
    })
}
"""

COMPILER_RS = r"""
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
    in_fast_fn: bool,
    labeled_depth: usize,
    local_scopes: Vec<HashMap<String, usize>>,
    next_local_slot: usize,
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

    fn lookup_local(&self, name: &str) -> Option<usize> {
        for map in self.local_scopes.iter().rev() {
            if let Some(&slot) = map.get(name) { return Some(slot); }
        }
        None
    }

    fn block_needs_scope(&self, stmts: &[Stmt], label: &Option<String>) -> bool {
        if label.is_some() || !self.in_fast_fn || self.labeled_depth > 0 { return true; }
        for s in stmts {
            if matches!(s,
                Stmt::VarDecl { visibility: Visibility::Private | Visibility::Public | Visibility::Global, .. }
                | Stmt::VarDecl { label: Some(_), .. }
                | Stmt::AttemptHandle { .. }
            ) {
                return true;
            }
        }
        false
    }

    fn compile_block_stmts(&mut self, stmts: &[Stmt], label: Option<String>, chunk: &mut Chunk, span: Span) -> Result<(), SpadeError> {
        let needs_scope = self.block_needs_scope(stmts, &label);
        let was_labeled = label.is_some();
        if was_labeled { self.labeled_depth += 1; }
        if needs_scope {
            chunk.emit(OpCode::PushBlockScope { label }, span.line, span.col);
            self.current_scope_depth += 1;
        }
        if self.in_fast_fn { self.local_scopes.push(HashMap::new()); }
        for s in stmts { self.compile_stmt(s, chunk)?; }
        if self.in_fast_fn { self.local_scopes.pop(); }
        if needs_scope {
            self.current_scope_depth -= 1;
            chunk.emit(OpCode::PopBlockScope, span.line, span.col);
        }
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
                        let s = self.next_local_slot;
                        self.next_local_slot += 1;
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
                if let Some(slot) = self.lookup_local(name) {
                    chunk.emit(OpCode::LockLocal(slot), span.line, span.col);
                } else {
                    chunk.emit(OpCode::LockVar(name.clone()), span.line, span.col);
                }
            }
            Stmt::Assign { target, value, span } => match target {
                AssignTarget::Var(name) => {
                    self.compile_expr(value, chunk)?;
                    if let Some(slot) = self.lookup_local(name) {
                        chunk.emit(OpCode::StoreLocal(slot), span.line, span.col);
                    } else {
                        chunk.emit(OpCode::StoreVar(name.clone()), span.line, span.col);
                    }
                }
                AssignTarget::Field { object, field } => { self.compile_expr(object, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetField(field.clone()), span.line, span.col); }
                AssignTarget::Index { object, index } => { self.compile_expr(object, chunk)?; self.compile_expr(index, chunk)?; self.compile_expr(value, chunk)?; chunk.emit(OpCode::SetIndex, span.line, span.col); }
            },
            Stmt::If { branches, else_branch, label, span } => {
                let mut end_jumps = Vec::new();
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let mut false_jump = None;
                    if let Some(cond) = opt_cond {
                        self.compile_expr(cond, chunk)?;
                        false_jump = Some(chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col));
                    }
                    let block_label = if i == 0 { label.clone() } else { None };
                    self.compile_block_stmts(body, block_label, chunk, *span)?;
                    end_jumps.push(chunk.emit(OpCode::Jump(0), span.line, span.col));
                    if let Some(fj) = false_jump { chunk.patch_jump(fj, chunk.code.len()); }
                }
                if let Some(eb) = else_branch {
                    self.compile_block_stmts(eb, None, chunk, *span)?;
                }
                let end_ip = chunk.code.len();
                for ej in end_jumps { chunk.patch_jump(ej, end_ip); }
            }
            Stmt::While { cond, body, label, span } => {
                let loop_start = chunk.code.len();
                self.compile_expr(cond, chunk)?;
                let exit_jump = chunk.emit(OpCode::JumpIfFalse(0), span.line, span.col);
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

        self.current_scope_depth = 0;
        self.labeled_depth = 0;
        let use_fast = decl.label.is_none();
        self.in_fast_fn = use_fast;
        self.next_local_slot = 0;
        if use_fast {
            let mut root_map = HashMap::new();
            for p in &decl.params {
                let pname = match p {
                    ParamSpec::Positional(n) => n.clone(),
                    ParamSpec::NamedAlias { local_name, .. } => local_name.clone(),
                };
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

        self.loop_stack = saved_loops;
        self.current_scope_depth = saved_depth;
        self.in_fast_fn = saved_fast;
        self.labeled_depth = saved_labeled;
        self.local_scopes = saved_scopes;
        self.next_local_slot = saved_next_slot;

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
                if let Some(slot) = self.lookup_local(name) {
                    chunk.emit(OpCode::LoadLocal(slot), span.line, span.col);
                } else {
                    chunk.emit(OpCode::LoadVar(name.clone()), span.line, span.col);
                }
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
                self.compile_expr(callee, chunk)?;
                if args.is_empty() {
                    chunk.emit(OpCode::Call0, span.line, span.col);
                } else if args.len() == 1 && let CallArg::Positional(e0) = &args[0] {
                    self.compile_expr(e0, chunk)?;
                    chunk.emit(OpCode::Call1, span.line, span.col);
                } else if args.len() == 2 && let (CallArg::Positional(e0), CallArg::Positional(e1)) = (&args[0], &args[1]) {
                    self.compile_expr(e0, chunk)?;
                    self.compile_expr(e1, chunk)?;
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
"""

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

def patch_vm() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8")

    def sub(old: str, new: str, name: str) -> None:
        nonlocal txt
        if new in txt: return
        if old not in txt: raise RuntimeError(f"Missing anchor in src/vm.rs: {name}")
        txt = txt.replace(old, new, 1)

    sub(
        "struct CallFrame { chunk: Arc<Chunk>, ip: usize, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool }",
        "struct CallFrame { chunk: Arc<Chunk>, ip: usize, locals: Vec<VarSlot>, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool }",
        "callframe_locals",
    )
    for old_cf in [
        "CallFrame { chunk: top_chunk, ip: 0, scopes: vec![root_scope], fn_label: None, return_to_caller: false }",
        "CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label: None, return_to_caller: true }",
        "CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label, return_to_caller: true }",
    ]:
        txt = txt.replace(old_cf, old_cf.replace("ip: 0,", "ip: 0, locals: Vec::new(),"))

    # Replace invoke_function to populate frame.locals directly when num_locals > 0
    sub(
        """    fn invoke_function(&mut self, fn_idx: usize, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let mut scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        let mut pos_iter = pos_args.into_iter();
        let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
        for param in &proto.params {
            match param {
                ParamSpec::Positional(name) => {
                    scope.insert(name.clone(), VarSlot { value: pos_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
                }
                ParamSpec::NamedAlias { external_key, local_name } => {
                    let val = named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null);
                    scope.insert(local_name.clone(), VarSlot { value: val, locked: false, visibility: Visibility::Private, forced_type: None });
                }
            }
        }
        self.frames.push(CallFrame { chunk, ip: 0, locals: Vec::new(), scopes: vec![scope], fn_label, return_to_caller: true });
        Ok(())
    }""",
        """    fn invoke_function(&mut self, fn_idx: usize, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let mut scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        let num_locals = proto.num_locals;
        if num_locals > 0 && proto.label.is_none() {
            let mut locals = vec![VarSlot { value: Value::Null, locked: false, visibility: Visibility::Private, forced_type: None }; num_locals];
            if named_args.is_empty() {
                for (i, val) in pos_args.into_iter().take(proto.params.len()).enumerate() {
                    locals[i].value = val;
                }
            } else {
                let mut pos_iter = pos_args.into_iter();
                let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
                for (i, param) in proto.params.iter().enumerate() {
                    locals[i].value = match param {
                        ParamSpec::Positional(_) => pos_iter.next().unwrap_or(Value::Null),
                        ParamSpec::NamedAlias { external_key, .. } => named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null),
                    };
                }
            }
            self.frames.push(CallFrame { chunk, ip: 0, locals, scopes: vec![scope], fn_label, return_to_caller: true });
        } else {
            let mut pos_iter = pos_args.into_iter();
            let mut named_map: HashMap<String, Value> = named_args.into_iter().collect();
            for param in &proto.params {
                match param {
                    ParamSpec::Positional(name) => {
                        scope.insert(name.clone(), VarSlot { value: pos_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
                    }
                    ParamSpec::NamedAlias { external_key, local_name } => {
                        let val = named_map.remove(external_key).or_else(|| pos_iter.next()).unwrap_or(Value::Null);
                        scope.insert(local_name.clone(), VarSlot { value: val, locked: false, visibility: Visibility::Private, forced_type: None });
                    }
                }
            }
            self.frames.push(CallFrame { chunk, ip: 0, locals: Vec::new(), scopes: vec![scope], fn_label, return_to_caller: true });
        }
        Ok(())
    }""",
        "invoke_function_fast",
    )

    # Mark locals in collect_gc
    sub(
        "        for f in &self.frames {\n            for s in &f.scopes {",
        "        for f in &self.frames {\n            for slot in &f.locals { mark_value(&slot.value, &mut marked); }\n            for s in &f.scopes {",
        "gc_mark_locals",
    )

    # Fast ops + Local opcodes in step_op
    sub(
        "            OpCode::LoadVar(name) => { let val = self.resolve_var(name)?; self.stack.push(val); }",
        """            OpCode::LoadVar(name) => { let val = self.resolve_var(name)?; self.stack.push(val); }
            OpCode::LoadLocal(slot) => {
                let val = self.frames.last().unwrap().locals[*slot].value.clone();
                self.stack.push(val);
            }
            OpCode::DeclareLocal { slot, locked, forced_type } => {
                let value = self.pop_val()?;
                if let Some(ft) = forced_type && !value.matches_type(*ft) {
                    return Err(SpadeError::runtime(format!("Type mismatch: expected {ft:?}, got {}", value.type_name())));
                }
                let s = &mut self.frames.last_mut().unwrap().locals[*slot];
                s.value = value; s.locked = *locked; s.forced_type = *forced_type;
            }
            OpCode::StoreLocal(slot) => {
                let value = self.pop_val()?;
                let s = &mut self.frames.last_mut().unwrap().locals[*slot];
                assign_slot("<local>", s, value)?;
            }
            OpCode::LockLocal(slot) => {
                self.frames.last_mut().unwrap().locals[*slot].locked = true;
            }""",
        "local_opcodes",
    )

    # Inline fast Int paths for Add, Sub, Lt, Gt, Lte, Gte, Eq, JumpIfFalse and Call0/Call1/Call2
    sub(
        """            OpCode::Add => self.binary_add()?,
            OpCode::Sub => self.binary_num(i64::checked_sub, |a, b| a - b)?,
            OpCode::Mul => self.binary_num(i64::checked_mul, |a, b| a * b)?,
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
            OpCode::Eq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.spade_eq(&b))); }
            OpCode::Neq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(!a.spade_eq(&b))); }
            OpCode::Lt => self.binary_cmp(|a, b| a < b, |a, b| a < b)?,
            OpCode::Gt => self.binary_cmp(|a, b| a > b, |a, b| a > b)?,
            OpCode::Lte => self.binary_cmp(|a, b| a <= b, |a, b| a <= b)?,
            OpCode::Gte => self.binary_cmp(|a, b| a >= b, |a, b| a >= b)?,""",
        """            OpCode::Add => match (self.stack.pop(), self.stack.pop()) {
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
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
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
            },""",
        "fast_int_ops",
    )

    sub(
        """            OpCode::Call { pos_argc, named_keys } => {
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
            }""",
        """            OpCode::Call0 => {
                let callee = self.pop_val()?;
                match callee {
                    Value::Function(fn_idx) => self.invoke_fn_slice(fn_idx, &[])?,
                    other => self.invoke_value(other, Vec::new(), Vec::new())?,
                }
            }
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
                    (Value::Function(fn_idx), arg0) => self.invoke_fn_slice(fn_idx, &[arg0])?,
                    (other, arg0) => self.invoke_value(other, vec![arg0], Vec::new())?,
                }
            }
            OpCode::Call2 => {
                let a1 = self.pop_val()?;
                let a0 = self.pop_val()?;
                let callee = self.pop_val()?;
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
            }""",
        "fast_calls",
    )

    # Add invoke_fn_slice + binary_*_vals helpers
    sub(
        "    fn binary_add(&mut self) -> Result<(), SpadeError> {",
        """    fn invoke_fn_slice(&mut self, fn_idx: usize, args: &[Value]) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let mut scope = self.take_scope(None);
        let proto = self.module.functions.get(fn_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid function index #{fn_idx}")))?;
        let chunk = Arc::clone(&proto.chunk);
        let fn_label = proto.label.clone();
        if proto.num_locals > 0 && proto.label.is_none() {
            let mut locals = vec![VarSlot { value: Value::Null, locked: false, visibility: Visibility::Private, forced_type: None }; proto.num_locals];
            for (i, val) in args.iter().take(proto.params.len()).enumerate() {
                locals[i].value = val.clone();
            }
            self.frames.push(CallFrame { chunk, ip: 0, locals, scopes: vec![scope], fn_label, return_to_caller: true });
            return Ok(());
        }
        self.recycle_scope(scope);
        self.invoke_function(fn_idx, args.to_vec(), Vec::new())
    }

    fn binary_add_vals(&mut self, a: Value, b: Value) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_add(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '+'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x + y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 + y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x + y as f64),
            (Value::Str(x), o) => Value::Str(format!("{x}{}", o.to_spade_string())),
            (o, Value::Str(y)) => Value::Str(format!("{}{y}", o.to_spade_string())),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot add {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_num_vals(&mut self, a: Value, b: Value, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(float_op(x, y)),
            (Value::Int(x), Value::Float(y)) => Value::Float(float_op(x as f64, y)),
            (Value::Float(x), Value::Int(y)) => Value::Float(float_op(x, y as f64)),
            (x, y) => return Err(SpadeError::runtime(format!("Numeric op invalid on {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_cmp_vals(&mut self, a: Value, b: Value, int_cmp: fn(i64, i64) -> bool, float_cmp: fn(f64, f64) -> bool) -> Result<(), SpadeError> {
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => int_cmp(x, y), (Value::Float(x), Value::Float(y)) => float_cmp(x, y),
            (Value::Int(x), Value::Float(y)) => float_cmp(x as f64, y), (Value::Float(x), Value::Int(y)) => float_cmp(x, y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(Value::Bool(res)); Ok(())
    }

    fn binary_add(&mut self) -> Result<(), SpadeError> {""",
        "fast_helpers",
    )

    vp.write_text(txt, encoding="utf-8")


def main() -> int:
    backup()
    try:
        (ROOT / "src" / "bytecode.rs").write_text(BYTECODE_RS.lstrip("\n"), encoding="utf-8")
        (ROOT / "src" / "compiler.rs").write_text(COMPILER_RS.lstrip("\n"), encoding="utf-8")
        patch_vm()
        print("[FastVMUpgrade] Running RunAllSSV_1.py to verify & benchmark...")
        res = subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"RunAllSSV_1.py exited with {res.returncode}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] FastVMUpgrade failed: {exc}\nRolling back to pre-FastVM snapshot...", file=sys.stderr)
        restore()
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        return 1


if __name__ == "__main__":
    sys.exit(main())
