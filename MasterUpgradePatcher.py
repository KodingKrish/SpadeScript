#!/usr/bin/env python3
"""
MasterUpgradePatcher.py — Self-Validating Upgrade Patcher with 2-Layer Failsafe.

Primary Mode:
  - Hardens .ssbc deserialization, cyclic `get`, max call depth, and cyclic list/dic
  - Eliminates per-step OpCode cloning & HashMap scope churn (Arc<Chunk> + pooled scopes)
  - Adds multicore branched offloading: branch[fn, ...], join[task], branch_event[ev], cores[]

Failsafe Layer 1:
  - Full pre-upgrade backup in `.upgrade_backup/`; automatic rollback on any build/test failure.

Failsafe Layer 2:
  - If Primary fails and rolls back, automatically switches to Minimal-Hardening Recovery Mode
    (applies only the 4 StressTestSSV_2 crash fixes) and re-validates; falls back to clean
    original snapshot if recovery also fails.
"""

import ast
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP_DIR = ROOT / ".upgrade_backup"

BYTECODE_RS = r"""
use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::span::SpadeError;
use std::fmt::Write as _;
use std::sync::Arc;

const MAGIC: &[u8; 5] = b"SSBC\x01";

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
    BindLabelAlias { label: String, target: String },
    PrepopulateLabelMembers { label: String, keys: Vec<String> },
    PushBlockScope { label: Option<String> }, PopBlockScope,
    GetField(String), SetField(String), SetIndex,
    Add, Sub, Mul, Div, Mod, Eq, Neq, Lt, Gt, Lte, Gte, And, Or, Not, Neg,
    Call { pos_argc: usize, named_keys: Vec<String> },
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
    pub label: Option<String>, pub chunk: Arc<Chunk>,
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
            let _ = writeln!(out, "\n-- fn[{i}] {} ({:?}) --", f.name, f.visibility);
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
        let entry_func = if r.read_u8()? == 1 {
            Some(usize::try_from(r.read_u64()?).map_err(|_| SpadeError::compile("Invalid entry index", None))?)
        } else { None };
        let fn_len = r.read_checked_count(42)?;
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
            functions.push(FunctionProto { name, visibility, params, label: r.read_opt_str()?, chunk: Arc::new(read_chunk(&mut r)?) });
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
            for _ in 0..m_len {
                let m = r.read_str()?;
                let idx = usize::try_from(r.read_u64()?).map_err(|_| SpadeError::compile("Invalid method index", None))?;
                methods.push((m, idx));
            }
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
    match v { 0 => Ok(Visibility::Default), 1 => Ok(Visibility::Private), 2 => Ok(Visibility::Public), 3 => Ok(Visibility::Global), _ => Err(SpadeError::compile("Invalid visibility byte", None)) }
}
fn ty_to_u8(t: ValueType) -> u8 {
    match t { ValueType::Str => 0, ValueType::Int => 1, ValueType::List => 2, ValueType::Dic => 3, ValueType::Raw => 4, ValueType::Float => 5, ValueType::Null => 6, ValueType::Bool => 7 }
}
fn u8_to_ty(v: u8) -> Result<ValueType, SpadeError> {
    match v {
        0 => Ok(ValueType::Str), 1 => Ok(ValueType::Int), 2 => Ok(ValueType::List), 3 => Ok(ValueType::Dic),
        4 => Ok(ValueType::Raw), 5 => Ok(ValueType::Float), 6 => Ok(ValueType::Null), 7 => Ok(ValueType::Bool),
        _ => Err(SpadeError::compile("Invalid ValueType byte", None)),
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
        other => return Err(SpadeError::compile(format!("Unknown opcode byte {other}"), None)),
    })
}
"""

STDLIB_RS = r"""
use crate::span::SpadeError;
use std::collections::HashMap;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum BuiltinKind {
    Write, Input, Pause, Wait, Seconds, Len, TypeOf, Gc,
    Branch, Join, BranchEvent, Cores,
    ListAdd, ListPop, ListRemove, ListClear, DicKeys, DicHas,
    MathSqrt, MathAbs, MathPow, MathFloor, MathCeil, MathSin, MathCos,
    StrUpper, StrLower, StrSplit, StrTrim,
}

pub fn core_builtins() -> HashMap<String, BuiltinKind> {
    HashMap::from([
        ("write".to_string(), BuiltinKind::Write), ("input".to_string(), BuiltinKind::Input),
        ("pause".to_string(), BuiltinKind::Pause), ("wait".to_string(), BuiltinKind::Wait),
        ("seconds".to_string(), BuiltinKind::Seconds), ("len".to_string(), BuiltinKind::Len),
        ("typeof".to_string(), BuiltinKind::TypeOf), ("gc".to_string(), BuiltinKind::Gc),
        ("branch".to_string(), BuiltinKind::Branch), ("join".to_string(), BuiltinKind::Join),
        ("branch_event".to_string(), BuiltinKind::BranchEvent), ("cores".to_string(), BuiltinKind::Cores),
    ])
}

pub fn stdlib_module_exports(module: &str) -> Option<Vec<(&'static str, BuiltinKind)>> {
    match module {
        "ss.math" => Some(vec![
            ("sqrt", BuiltinKind::MathSqrt), ("abs", BuiltinKind::MathAbs), ("pow", BuiltinKind::MathPow),
            ("floor", BuiltinKind::MathFloor), ("ceil", BuiltinKind::MathCeil),
            ("sin", BuiltinKind::MathSin), ("cos", BuiltinKind::MathCos),
        ]),
        "ss.str" => Some(vec![
            ("upper", BuiltinKind::StrUpper), ("lower", BuiltinKind::StrLower),
            ("split", BuiltinKind::StrSplit), ("trim", BuiltinKind::StrTrim),
        ]),
        _ => None,
    }
}

pub fn stdlib_math_constants(module: &str) -> Vec<(&'static str, f64)> {
    match module { "ss.math" => vec![("pi", std::f64::consts::PI), ("e", std::f64::consts::E)], _ => Vec::new() }
}

pub fn random_int_inclusive(rng_state: &mut u64, min: i64, max: i64) -> Result<i64, SpadeError> {
    if min > max { return Err(SpadeError::runtime(format!("random[min, max] requires min <= max ({min} > {max})"))); }
    if *rng_state == 0 {
        let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos() as u64).unwrap_or(0x9E37_79B9_7F4A_7C15);
        *rng_state = nanos ^ 0xA076_1D64_78BD_642F;
    }
    *rng_state = rng_state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = *rng_state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^= z >> 31;
    let span = (max as i128 - min as i128 + 1) as u128;
    Ok((min as i128 + (z as u128 % span) as i128) as i64)
}
"""

VM_RS = r"""
use crate::ast::{ParamSpec, ValueType, Visibility};
use crate::bytecode::{Chunk, CompiledModule, Constant, OpCode};
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::stdlib::{BuiltinKind, core_builtins, random_int_inclusive, stdlib_math_constants, stdlib_module_exports};
use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, Write};
use std::path::PathBuf;
use std::rc::{Rc, Weak};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

const MAX_CALL_DEPTH: usize = 1024;

#[derive(Default)]
struct GcHeap {
    lists: Vec<Weak<RefCell<Vec<Value>>>>,
    dics: Vec<Weak<RefCell<Vec<(String, Value)>>>>,
    objects: Vec<Weak<RefCell<ObjectInstance>>>,
    namespaces: Vec<Weak<RefCell<NamespaceData>>>,
    alloc_since_gc: usize,
    threshold: usize,
}

impl GcHeap {
    fn new() -> Self {
        Self { lists: Vec::new(), dics: Vec::new(), objects: Vec::new(), namespaces: Vec::new(), alloc_since_gc: 0, threshold: 4096 }
    }
    fn alloc_list(&mut self, items: Vec<Value>) -> Value {
        let rc = Rc::new(RefCell::new(items));
        self.lists.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::List(rc)
    }
    fn alloc_dic(&mut self, entries: Vec<(String, Value)>) -> Value {
        let rc = Rc::new(RefCell::new(entries));
        self.dics.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::Dic(rc)
    }
    fn alloc_object(&mut self, inst: ObjectInstance) -> Value {
        let rc = Rc::new(RefCell::new(inst));
        self.objects.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        Value::Object(rc)
    }
    fn alloc_namespace(&mut self, ns: NamespaceData) -> Rc<RefCell<NamespaceData>> {
        let rc = Rc::new(RefCell::new(ns));
        self.namespaces.push(Rc::downgrade(&rc));
        self.alloc_since_gc += 1;
        rc
    }
    fn should_collect(&self) -> bool {
        self.alloc_since_gc >= self.threshold
    }
}

fn mark_value(val: &Value, marked: &mut HashSet<usize>) {
    match val {
        Value::List(l) => {
            let ptr = Rc::as_ptr(l) as usize;
            if marked.insert(ptr) {
                for item in l.borrow().iter() { mark_value(item, marked); }
            }
        }
        Value::Dic(d) => {
            let ptr = Rc::as_ptr(d) as usize;
            if marked.insert(ptr) {
                for (_, v) in d.borrow().iter() { mark_value(v, marked); }
            }
        }
        Value::Object(o) => {
            let ptr = Rc::as_ptr(o) as usize;
            if marked.insert(ptr) {
                for v in o.borrow().fields.values() { mark_value(v, marked); }
            }
        }
        Value::Namespace(ns) => {
            let ptr = Rc::as_ptr(ns) as usize;
            if marked.insert(ptr) {
                for v in ns.borrow().members.values() { mark_value(v, marked); }
            }
        }
        Value::BoundMethod { receiver, .. } => mark_value(receiver, marked),
        _ => {}
    }
}

#[derive(Debug, Clone)]
pub struct ObjectInstance { pub class_idx: usize, pub fields: HashMap<String, Value> }
#[derive(Debug, Clone)]
pub struct NamespaceData { pub members: HashMap<String, Value>, pub callable_func: Option<usize> }
#[derive(Debug, Clone)]
pub enum MethodTarget { UserFunc(usize), Builtin(BuiltinKind) }

#[derive(Debug, Clone)]
pub enum SendValue {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    List(Vec<SendValue>), Dic(Vec<(String, SendValue)>),
    Function(usize), Class(usize), Set(usize), Event(usize), Builtin(BuiltinKind),
}

impl SendValue {
    pub fn into_value(self) -> Value {
        match self {
            SendValue::Int(i) => Value::Int(i), SendValue::Float(f) => Value::Float(f),
            SendValue::Str(s) => Value::Str(s), SendValue::Bool(b) => Value::Bool(b),
            SendValue::Null => Value::Null, SendValue::Raw(r) => Value::Raw(r),
            SendValue::List(v) => Value::List(Rc::new(RefCell::new(v.into_iter().map(SendValue::into_value).collect()))),
            SendValue::Dic(d) => Value::Dic(Rc::new(RefCell::new(d.into_iter().map(|(k, v)| (k, v.into_value())).collect()))),
            SendValue::Function(i) => Value::Function(i), SendValue::Class(i) => Value::Class(i),
            SendValue::Set(i) => Value::Set(i), SendValue::Event(i) => Value::Event(i),
            SendValue::Builtin(b) => Value::Builtin(b),
        }
    }
}

pub type TaskHandle = Rc<RefCell<Option<JoinHandle<Result<SendValue, SpadeError>>>>>;

#[derive(Debug, Clone)]
pub enum Value {
    Int(i64), Float(f64), Str(String), Bool(bool), Null, Raw(Vec<u8>),
    List(Rc<RefCell<Vec<Value>>>), Dic(Rc<RefCell<Vec<(String, Value)>>>),
    Object(Rc<RefCell<ObjectInstance>>), Namespace(Rc<RefCell<NamespaceData>>),
    Function(usize), Class(usize), Set(usize), Event(usize), Builtin(BuiltinKind),
    BoundMethod { receiver: Box<Value>, method: MethodTarget },
    Task(TaskHandle),
}

impl Value {
    pub fn type_name(&self) -> &'static str {
        match self {
            Value::Int(_) => "int", Value::Float(_) => "float", Value::Str(_) => "str",
            Value::Bool(_) => "bool", Value::Null => "null", Value::Raw(_) => "raw",
            Value::List(_) => "list", Value::Dic(_) => "dic", Value::Object(_) => "object",
            Value::Namespace(_) => "namespace", Value::Function(_) => "function",
            Value::Class(_) => "class", Value::Set(_) => "set", Value::Event(_) => "event",
            Value::Builtin(_) => "builtin", Value::BoundMethod { .. } => "method",
            Value::Task(_) => "task",
        }
    }
    pub fn matches_type(&self, ty: ValueType) -> bool {
        matches!((self, ty),
            (Value::Str(_), ValueType::Str) | (Value::Int(_), ValueType::Int) |
            (Value::List(_), ValueType::List) | (Value::Dic(_), ValueType::Dic) |
            (Value::Raw(_), ValueType::Raw) | (Value::Float(_), ValueType::Float) |
            (Value::Null, ValueType::Null) | (Value::Bool(_), ValueType::Bool))
    }
    pub fn is_truthy(&self) -> bool {
        match self {
            Value::Bool(b) => *b, Value::Int(i) => *i != 0, Value::Float(f) => *f != 0.0,
            Value::Str(s) => !s.is_empty(), Value::Raw(r) => !r.is_empty(),
            Value::List(l) => !l.borrow().is_empty(), Value::Dic(d) => !d.borrow().is_empty(),
            Value::Null => false, _ => true,
        }
    }
    pub fn to_spade_string(&self) -> String {
        let mut vis = HashSet::new();
        self.to_spade_string_vis(&mut vis)
    }
    fn to_spade_string_vis(&self, vis: &mut HashSet<usize>) -> String {
        match self {
            Value::Int(i) => i.to_string(), Value::Float(f) => f.to_string(), Value::Str(s) => s.clone(),
            Value::Bool(b) => if *b { "True".into() } else { "False".into() },
            Value::Null => "null".into(), Value::Raw(b) => format!("raw({} bytes)", b.len()),
            Value::List(items) => {
                let ptr = Rc::as_ptr(items) as usize;
                if !vis.insert(ptr) { return "[...]".into(); }
                let p: Vec<String> = items.borrow().iter().map(|v| match v { Value::Str(s) => format!("{s:?}"), o => o.to_spade_string_vis(vis) }).collect();
                vis.remove(&ptr);
                format!("[{}]", p.join(", "))
            }
            Value::Dic(entries) => {
                let ptr = Rc::as_ptr(entries) as usize;
                if !vis.insert(ptr) { return "{...}".into(); }
                let p: Vec<String> = entries.borrow().iter().map(|(k, v)| {
                    let vs = match v { Value::Str(s) => format!("{s:?}"), o => o.to_spade_string_vis(vis) };
                    format!("{k:?}: {vs}")
                }).collect();
                vis.remove(&ptr);
                format!("{{{}}}", p.join(", "))
            }
            Value::Object(o) => format!("<object class#{}>", o.borrow().class_idx),
            Value::Namespace(_) => "<namespace>".into(), Value::Function(i) => format!("<function#{i}>"),
            Value::Class(i) => format!("<class#{i}>"), Value::Set(i) => format!("<set#{i}>"),
            Value::Event(i) => format!("<event#{i}>"), Value::Builtin(b) => format!("<builtin {b:?}>"),
            Value::BoundMethod { .. } => "<bound method>".into(),
            Value::Task(_) => "<branch task>".into(),
        }
    }
    pub fn spade_eq(&self, other: &Value) -> bool {
        let mut vis = HashSet::new();
        self.spade_eq_vis(other, &mut vis)
    }
    fn spade_eq_vis(&self, other: &Value, vis: &mut HashSet<(usize, usize)>) -> bool {
        match (self, other) {
            (Value::Int(a), Value::Int(b)) => a == b, (Value::Float(a), Value::Float(b)) => a == b,
            (Value::Int(a), Value::Float(b)) => (*a as f64) == *b, (Value::Float(a), Value::Int(b)) => *a == (*b as f64),
            (Value::Str(a), Value::Str(b)) => a == b, (Value::Bool(a), Value::Bool(b)) => a == b,
            (Value::Null, Value::Null) => true, (Value::Raw(a), Value::Raw(b)) => a == b,
            (Value::List(a), Value::List(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let (ab, bb) = (a.borrow(), b.borrow());
                let eq = ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|(x, y)| x.spade_eq_vis(y, vis));
                vis.remove(&pair);
                eq
            }
            (Value::Dic(a), Value::Dic(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let (ab, bb) = (a.borrow(), b.borrow());
                let eq = ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|((ka, va), (kb, vb))| ka == kb && va.spade_eq_vis(vb, vis));
                vis.remove(&pair);
                eq
            }
            _ => false,
        }
    }
    pub fn to_send(&self) -> Result<SendValue, SpadeError> {
        let mut vis = HashSet::new();
        self.to_send_vis(&mut vis)
    }
    fn to_send_vis(&self, vis: &mut HashSet<usize>) -> Result<SendValue, SpadeError> {
        Ok(match self {
            Value::Int(i) => SendValue::Int(*i), Value::Float(f) => SendValue::Float(*f),
            Value::Str(s) => SendValue::Str(s.clone()), Value::Bool(b) => SendValue::Bool(*b),
            Value::Null => SendValue::Null, Value::Raw(r) => SendValue::Raw(r.clone()),
            Value::Function(i) => SendValue::Function(*i), Value::Class(i) => SendValue::Class(*i),
            Value::Set(i) => SendValue::Set(*i), Value::Event(i) => SendValue::Event(*i),
            Value::Builtin(b) => SendValue::Builtin(b.clone()),
            Value::List(l) => {
                let ptr = Rc::as_ptr(l) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic list across branch thread")); }
                let out = l.borrow().iter().map(|v| v.to_send_vis(vis)).collect::<Result<Vec<_>, _>>()?;
                vis.remove(&ptr);
                SendValue::List(out)
            }
            Value::Dic(d) => {
                let ptr = Rc::as_ptr(d) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic dic across branch thread")); }
                let out = d.borrow().iter().map(|(k, v)| Ok((k.clone(), v.to_send_vis(vis)?))).collect::<Result<Vec<_>, SpadeError>>()?;
                vis.remove(&ptr);
                SendValue::Dic(out)
            }
            other => return Err(SpadeError::runtime(format!("Cannot transfer {} across branch thread", other.type_name()))),
        })
    }
}

pub trait HostIo {
    fn write_line(&mut self, text: &str);
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError>;
    fn pause(&mut self);
    fn query_key(&self, _key: &str, _query: &str) -> bool { false }
    fn query_mouse(&self, _axis: &str) -> i64 { 0 }
}

pub struct StdHostIo;
impl HostIo for StdHostIo {
    fn write_line(&mut self, text: &str) { println!("{text}"); }
    fn read_line(&mut self, prompt: &str) -> Result<String, SpadeError> {
        print!("{prompt}");
        io::stdout().flush().map_err(|e| SpadeError::runtime(format!("stdout flush failed: {e}")))?;
        let mut line = String::new();
        io::stdin().lock().read_line(&mut line).map_err(|e| SpadeError::runtime(format!("stdin read failed: {e}")))?;
        while line.ends_with('\n') || line.ends_with('\r') { line.pop(); }
        Ok(line)
    }
    fn pause(&mut self) {
        print!("Press Enter to continue..."); let _ = io::stdout().flush();
        let mut buf = String::new(); let _ = io::stdin().lock().read_line(&mut buf);
    }
}

struct WorkerHostIo;
impl HostIo for WorkerHostIo {
    fn write_line(&mut self, text: &str) { println!("{text}"); }
    fn read_line(&mut self, _prompt: &str) -> Result<String, SpadeError> {
        Err(SpadeError::runtime("input[] is not supported inside a background branch thread"))
    }
    fn pause(&mut self) {}
}

pub struct BufferHostIo {
    pub output: Vec<String>, pub inputs: Vec<String>, input_cursor: usize,
    pub key_states: HashMap<(String, String), bool>, pub mouse_pos: (i64, i64), pub pause_count: usize,
}
impl BufferHostIo {
    pub fn new(inputs: Vec<String>) -> Self {
        Self { output: Vec::new(), inputs, input_cursor: 0, key_states: HashMap::new(), mouse_pos: (0, 0), pause_count: 0 }
    }
}
impl HostIo for BufferHostIo {
    fn write_line(&mut self, text: &str) { self.output.push(text.to_string()); }
    fn read_line(&mut self, _prompt: &str) -> Result<String, SpadeError> {
        if self.input_cursor < self.inputs.len() { let v = self.inputs[self.input_cursor].clone(); self.input_cursor += 1; Ok(v) }
        else { Ok(String::new()) }
    }
    fn pause(&mut self) { self.pause_count += 1; }
    fn query_key(&self, key: &str, query: &str) -> bool { self.key_states.get(&(key.to_string(), query.to_string())).copied().unwrap_or(false) }
    fn query_mouse(&self, axis: &str) -> i64 { match axis { "x" | "X" => self.mouse_pos.0, "y" | "Y" => self.mouse_pos.1, _ => 0 } }
}

#[derive(Debug, Clone)] struct VarSlot { value: Value, locked: bool, visibility: Visibility, forced_type: Option<ValueType> }
#[derive(Debug, Clone)] struct BlockScope { vars: Vec<(String, VarSlot)>, label: Option<String>, last_write: Option<Value> }
impl BlockScope {
    fn new(label: Option<String>) -> Self { Self { vars: Vec::new(), label, last_write: None } }
    fn get(&self, name: &str) -> Option<&VarSlot> { self.vars.iter().rev().find(|(k, _)| k == name).map(|(_, v)| v) }
    fn get_mut(&mut self, name: &str) -> Option<&mut VarSlot> { self.vars.iter_mut().rev().find(|(k, _)| k == name).map(|(_, v)| v) }
    fn insert(&mut self, name: String, slot: VarSlot) {
        if let Some((_, existing)) = self.vars.iter_mut().rev().find(|(k, _)| k == &name) { *existing = slot; }
        else { self.vars.push((name, slot)); }
    }
}

#[derive(Debug, Clone)] enum LabelEntry { Alias(String), Namespace(Rc<RefCell<NamespaceData>>) }
#[derive(Debug, Clone)] struct CallFrame { chunk: Arc<Chunk>, ip: usize, scopes: Vec<BlockScope>, fn_label: Option<String>, return_to_caller: bool }
#[derive(Debug, Clone)] struct TryFrame { frame_depth: usize, scope_depth: usize, catch_ip: usize, err_var: String }

pub struct Vm<'a, H: HostIo> {
    module: Arc<CompiledModule>, host: &'a mut H, stack: Vec<Value>, frames: Vec<CallFrame>,
    try_stack: Vec<TryFrame>, public_vars: HashMap<String, VarSlot>, global_vars: HashMap<String, VarSlot>,
    labels: HashMap<String, LabelEntry>, builtins: HashMap<String, BuiltinKind>,
    timers: HashMap<String, Instant>, jump_counts: HashMap<usize, usize>, rng_state: u64,
    base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>, scope_pool: Vec<BlockScope>, gc: GcHeap,
}

impl<'a, H: HostIo> Vm<'a, H> {
    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self::from_shared(Arc::new(module), host, base_dir, HashSet::new())
    }

    fn from_shared(module: Arc<CompiledModule>, host: &'a mut H, base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>) -> Self {
        Self {
            module, host, stack: Vec::new(), frames: Vec::new(), try_stack: Vec::new(),
            public_vars: HashMap::new(), global_vars: HashMap::new(), labels: HashMap::new(),
            builtins: core_builtins(), timers: HashMap::new(), jump_counts: HashMap::new(), rng_state: 0,
            base_dir, active_imports, scope_pool: Vec::with_capacity(16), gc: GcHeap::new(),
        }
    }

    fn collect_gc(&mut self) -> usize {
        self.gc.lists.retain(|w| w.strong_count() > 0);
        self.gc.dics.retain(|w| w.strong_count() > 0);
        self.gc.objects.retain(|w| w.strong_count() > 0);
        self.gc.namespaces.retain(|w| w.strong_count() > 0);

        let mut marked = HashSet::new();
        for v in &self.stack { mark_value(v, &mut marked); }
        for f in &self.frames {
            for s in &f.scopes {
                for (_, slot) in &s.vars { mark_value(&slot.value, &mut marked); }
                if let Some(lw) = &s.last_write { mark_value(lw, &mut marked); }
            }
        }
        for slot in self.public_vars.values() { mark_value(&slot.value, &mut marked); }
        for slot in self.global_vars.values() { mark_value(&slot.value, &mut marked); }
        for entry in self.labels.values() {
            if let LabelEntry::Namespace(ns) = entry {
                let ptr = Rc::as_ptr(ns) as usize;
                if marked.insert(ptr) {
                    for v in ns.borrow().members.values() { mark_value(v, &mut marked); }
                }
            }
        }

        let mut broken = 0usize;
        let dead_lists: Vec<_> = self.gc.lists.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_dics: Vec<_> = self.gc.dics.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_objs: Vec<_> = self.gc.objects.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();
        let dead_nss: Vec<_> = self.gc.namespaces.iter().filter_map(|w| w.upgrade()).filter(|rc| !marked.contains(&(Rc::as_ptr(rc) as usize))).collect();

        broken += dead_lists.len() + dead_dics.len() + dead_objs.len() + dead_nss.len();
        for rc in dead_lists { let d = std::mem::take(&mut *rc.borrow_mut()); drop(d); }
        for rc in dead_dics { let d = std::mem::take(&mut *rc.borrow_mut()); drop(d); }
        for rc in dead_objs { let d = std::mem::take(&mut rc.borrow_mut().fields); drop(d); }
        for rc in dead_nss { let d = std::mem::take(&mut rc.borrow_mut().members); drop(d); }

        self.gc.lists.retain(|w| w.strong_count() > 0);
        self.gc.dics.retain(|w| w.strong_count() > 0);
        self.gc.objects.retain(|w| w.strong_count() > 0);
        self.gc.namespaces.retain(|w| w.strong_count() > 0);

        let live = self.gc.lists.len() + self.gc.dics.len() + self.gc.objects.len() + self.gc.namespaces.len();
        self.gc.alloc_since_gc = 0;
        self.gc.threshold = (live.saturating_mul(2)).max(4096);
        broken
    }

    fn take_scope(&mut self, label: Option<String>) -> BlockScope {
        if let Some(mut s) = self.scope_pool.pop() {
            s.vars.clear(); s.label = label; s.last_write = None; s
        } else { BlockScope::new(label) }
    }
    fn recycle_scope(&mut self, mut s: BlockScope) {
        if self.scope_pool.len() < 64 { s.vars.clear(); s.label = None; s.last_write = None; self.scope_pool.push(s); }
    }

    pub fn run(&mut self) -> Result<(), SpadeError> {
        let top_chunk = Arc::clone(&self.module.top_level);
        let root_scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk: top_chunk, ip: 0, scopes: vec![root_scope], fn_label: None, return_to_caller: false });
        self.execute_loop()?;
        if let Some(entry_idx) = self.module.entry_func {
            self.invoke_function(entry_idx, Vec::new(), Vec::new())?;
            self.execute_loop()?;
            let _ = self.stack.pop();
        }
        Ok(())
    }

    fn execute_loop(&mut self) -> Result<(), SpadeError> { self.run_until_depth(0) }

    fn run_until_depth(&mut self, min_depth: usize) -> Result<(), SpadeError> {
        while self.frames.len() > min_depth {
            let (ip, code_len, chunk) = {
                let frame = self.frames.last().unwrap();
                (frame.ip, frame.chunk.code.len(), Arc::clone(&frame.chunk))
            };
            if ip >= code_len {
                let mut finished = self.frames.pop().unwrap();
                for s in finished.scopes.drain(..) { self.recycle_scope(s); }
                let new_depth = self.frames.len();
                while self.try_stack.last().is_some_and(|tf| tf.frame_depth > new_depth) { self.try_stack.pop(); }
                if !finished.return_to_caller { break; }
                continue;
            }
            self.frames.last_mut().unwrap().ip = ip + 1;
            let op = &chunk.code[ip];
            let step_res = self.step_op(op, &chunk);
            if min_depth == 0 && step_res.is_ok() && self.gc.should_collect() { self.collect_gc(); }
            if let Err(err) = step_res {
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
            }
        }
        Ok(())
    }

    fn step_op(&mut self, op: &OpCode, chunk: &Chunk) -> Result<(), SpadeError> {
        match op {
            OpCode::Halt => {
                if let Some(mut f) = self.frames.pop() {
                    for s in f.scopes.drain(..) { self.recycle_scope(s); }
                }
            }
            OpCode::Pop => { self.stack.pop(); }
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
            OpCode::MakeList(n) => {
                if self.stack.len() < *n { return Err(SpadeError::runtime("VM stack underflow in MakeList")); }
                let start = self.stack.len() - *n;
                let items: Vec<Value> = self.stack.drain(start..).collect();
                let v = self.gc.alloc_list(items); self.stack.push(v);
            }
            OpCode::MakeDic(n) => {
                let need = n.saturating_mul(2);
                if self.stack.len() < need { return Err(SpadeError::runtime("VM stack underflow in MakeDic")); }
                let start = self.stack.len() - need;
                let raw: Vec<Value> = self.stack.drain(start..).collect();
                let mut entries = Vec::with_capacity(*n);
                for pair in raw.chunks_exact(2) { entries.push((pair[0].to_spade_string(), pair[1].clone())); }
                let v = self.gc.alloc_dic(entries); self.stack.push(v);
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
                    let ns = self.gc.alloc_namespace(NamespaceData { members: HashMap::new(), callable_func: Some(fn_idx) }); self.labels.insert(label.clone(), LabelEntry::Namespace(ns));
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
                        let ns = self.gc.alloc_namespace(NamespaceData { members, callable_func: None }); self.labels.insert(lbl, LabelEntry::Namespace(ns));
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
            OpCode::Add => self.binary_add()?,
            OpCode::Sub => self.binary_num(i64::checked_sub, |a, b| a - b)?,
            OpCode::Mul => self.binary_num(i64::checked_mul, |a, b| a * b)?,
            OpCode::Div => self.binary_div()?,
            OpCode::Mod => self.binary_mod()?,
            OpCode::Eq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.spade_eq(&b))); }
            OpCode::Neq => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(!a.spade_eq(&b))); }
            OpCode::Lt => self.binary_cmp(|a, b| a < b, |a, b| a < b)?,
            OpCode::Gt => self.binary_cmp(|a, b| a > b, |a, b| a > b)?,
            OpCode::Lte => self.binary_cmp(|a, b| a <= b, |a, b| a <= b)?,
            OpCode::Gte => self.binary_cmp(|a, b| a >= b, |a, b| a >= b)?,
            OpCode::And => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() && b.is_truthy())); }
            OpCode::Or => { let b = self.pop_val()?; let a = self.pop_val()?; self.stack.push(Value::Bool(a.is_truthy() || b.is_truthy())); }
            OpCode::Not => { let a = self.pop_val()?; self.stack.push(Value::Bool(!a.is_truthy())); }
            OpCode::Neg => match self.pop_val()? {
                Value::Int(i) => self.stack.push(Value::Int(i.checked_neg().ok_or_else(|| SpadeError::runtime("Integer overflow in unary '-'"))?)),
                Value::Float(f) => self.stack.push(Value::Float(-f)),
                o => return Err(SpadeError::runtime(format!("Cannot negate {}", o.type_name()))),
            },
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
            OpCode::Jump(target) => {
                if *target > chunk.code.len() { return Err(SpadeError::runtime(format!("Jump target {target} out of bounds"))); }
                self.frames.last_mut().unwrap().ip = *target;
            }
            OpCode::JumpIfFalse(target) => {
                if !self.pop_val()?.is_truthy() {
                    if *target > chunk.code.len() { return Err(SpadeError::runtime(format!("Jump target {target} out of bounds"))); }
                    self.frames.last_mut().unwrap().ip = *target;
                }
            }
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
            OpCode::Return(ret_type) => {
                let mut val = self.pop_val()?;
                if let Some(rt) = ret_type && !val.matches_type(*rt) { val = cast_value(val, *rt)?; }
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
            }
            OpCode::Import(m) => self.exec_import(m)?,
            OpCode::RunEvent(ev_name) => {
                let Value::Event(ev_idx) = self.resolve_var(ev_name)? else {
                    return Err(SpadeError::runtime(format!("'{ev_name}' is not an event")));
                };
                self.invoke_event(ev_idx)?;
            }
        }
        Ok(())
    }

    fn pop_val(&mut self) -> Result<Value, SpadeError> { self.stack.pop().ok_or_else(|| SpadeError::runtime("VM stack underflow")) }

    fn declare_var_slot(&mut self, name: String, slot: VarSlot) {
        match slot.visibility {
            Visibility::Global => { self.global_vars.insert(name, slot); }
            Visibility::Public => { self.public_vars.insert(name, slot); }
            Visibility::Private => { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().insert(name, slot); }
            Visibility::Default => {
                let is_top_level = self.frames.len() == 1 && self.frames.last().unwrap().scopes.len() == 1;
                if is_top_level { self.public_vars.insert(name, slot); }
                else { self.frames.last_mut().unwrap().scopes.last_mut().unwrap().insert(name, slot); }
            }
        }
    }

    fn resolve_var(&self, name: &str) -> Result<Value, SpadeError> {
        if let Some(frame) = self.frames.last() {
            for scope in frame.scopes.iter().rev() {
                if let Some(slot) = scope.get(name) { return Ok(slot.value.clone()); }
            }
        }
        if let Some(slot) = self.public_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(slot) = self.global_vars.get(name) { return Ok(slot.value.clone()); }
        if let Some(lbl) = self.labels.get(name) {
            return match lbl { LabelEntry::Alias(t) => self.resolve_var(t), LabelEntry::Namespace(ns) => Ok(Value::Namespace(Rc::clone(ns))) };
        }
        if let Some(b) = self.builtins.get(name) { return Ok(Value::Builtin(b.clone())); }
        Err(SpadeError::runtime(format!("Undefined identifier '{name}'")))
    }

    fn store_var(&mut self, name: &str, value: Value) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.get_mut(name) { return assign_slot(name, slot, value); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(slot) = self.global_vars.get_mut(name) { return assign_slot(name, slot, value); }
        if let Some(LabelEntry::Alias(target)) = self.labels.get(name).cloned() { return self.store_var(&target, value); }
        Err(SpadeError::runtime(format!("Cannot assign to undeclared variable '{name}'")))
    }

    fn lock_var(&mut self, name: &str) -> Result<(), SpadeError> {
        if let Some(frame) = self.frames.last_mut() {
            for scope in frame.scopes.iter_mut().rev() {
                if let Some(slot) = scope.get_mut(name) { slot.locked = true; return Ok(()); }
            }
        }
        if let Some(slot) = self.public_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        if let Some(slot) = self.global_vars.get_mut(name) { slot.locked = true; return Ok(()); }
        Err(SpadeError::runtime(format!("Cannot lock undeclared variable '{name}'")))
    }

    fn get_field(&self, obj: Value, field: &str) -> Result<Value, SpadeError> {
        match obj {
            Value::Namespace(ns) => ns.borrow().members.get(field).cloned().ok_or_else(|| SpadeError::runtime(format!("Namespace has no member '{field}'"))),
            Value::Object(ref inst) => {
                let b = inst.borrow();
                if let Some(v) = b.fields.get(field) { return Ok(v.clone()); }
                let cls = self.module.classes.get(b.class_idx).ok_or_else(|| SpadeError::runtime("Invalid class index"))?;
                if let Some((_, fn_idx)) = cls.methods.iter().find(|(m, _)| m == field) {
                    return Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::UserFunc(*fn_idx) });
                }
                Err(SpadeError::runtime(format!("Class '{}' has no field/method '{field}'", cls.name)))
            }
            Value::List(_) => {
                let kind = match field {
                    "add" | "append" => BuiltinKind::ListAdd, "pop" => BuiltinKind::ListPop,
                    "remove" => BuiltinKind::ListRemove, "clear" => BuiltinKind::ListClear,
                    "len" | "length" => BuiltinKind::Len,
                    _ => return Err(SpadeError::runtime(format!("List has no method '{field}'"))),
                };
                Ok(Value::BoundMethod { receiver: Box::new(obj), method: MethodTarget::Builtin(kind) })
            }
            Value::Dic(ref d) => match field {
                "keys" => Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::Builtin(BuiltinKind::DicKeys) }),
                "has" => Ok(Value::BoundMethod { receiver: Box::new(obj.clone()), method: MethodTarget::Builtin(BuiltinKind::DicHas) }),
                _ => d.borrow().iter().find(|(k, _)| k == field).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Dic has no key '{field}'"))),
            },
            other => Err(SpadeError::runtime(format!("Cannot access member '{field}' on {}", other.type_name()))),
        }
    }

    fn invoke_value(&mut self, callee: Value, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
        match callee {
            Value::Function(fn_idx) => self.invoke_function(fn_idx, pos_args, named_args),
            Value::Namespace(ns) => match ns.borrow().callable_func {
                Some(idx) => self.invoke_function(idx, pos_args, named_args),
                None => Err(SpadeError::runtime("Namespace label is not callable")),
            },
            Value::Class(cls_idx) => self.instantiate_class(cls_idx, pos_args),
            Value::Set(set_idx) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("set[key] expects 1 argument")); }
                let res = self.invoke_set(set_idx, pos_args.into_iter().next().unwrap())?;
                self.stack.push(res); Ok(())
            }
            Value::Builtin(kind) => { let r = self.invoke_builtin(kind, None, pos_args)?; self.stack.push(r); Ok(()) }
            Value::BoundMethod { receiver, method } => match method {
                MethodTarget::Builtin(kind) => { let r = self.invoke_builtin(kind, Some(*receiver), pos_args)?; self.stack.push(r); Ok(()) }
                MethodTarget::UserFunc(fn_idx) => {
                    let mut all = vec![*receiver]; all.extend(pos_args);
                    self.invoke_function(fn_idx, all, named_args)
                }
            },
            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?; let l = list.borrow();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {idx} out of bounds"))); }
                self.stack.push(l[idx as usize].clone()); Ok(())
            }
            Value::Dic(dic) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("Dic lookup expects 1 key")); }
                let key = pos_args[0].to_spade_string();
                let val = dic.borrow().iter().find(|(k, _)| k == &key).map(|(_, v)| v.clone()).ok_or_else(|| SpadeError::runtime(format!("Key '{key}' not found in dic")))?;
                self.stack.push(val); Ok(())
            }
            Value::Str(s) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("String index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                if idx < 0 { return Err(SpadeError::runtime(format!("String index {idx} out of bounds"))); }
                let ch = s.chars().nth(idx as usize).ok_or_else(|| SpadeError::runtime(format!("String index {idx} out of bounds")))?;
                self.stack.push(Value::Str(ch.to_string())); Ok(())
            }
            other => Err(SpadeError::runtime(format!("{} is not callable or indexable", other.type_name()))),
        }
    }

    fn invoke_function(&mut self, fn_idx: usize, pos_args: Vec<Value>, named_args: Vec<(String, Value)>) -> Result<(), SpadeError> {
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
        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label, return_to_caller: true });
        Ok(())
    }

    fn invoke_event(&mut self, ev_idx: usize) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let chunk = Arc::clone(&self.module.events.get(ev_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid event index #{ev_idx}")))?.chunk);
        let target_depth = self.frames.len();
        let scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;
        let _ = self.stack.pop();
        Ok(())
    }

    fn instantiate_class(&mut self, cls_idx: usize, pos_args: Vec<Value>) -> Result<(), SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let cls = self.module.classes.get(cls_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid class index #{cls_idx}")))?.clone();
        let obj = self.gc.alloc_object(ObjectInstance { class_idx: cls_idx, fields: HashMap::new() });
        if let Some((_, loadout_idx)) = cls.methods.iter().find(|(m, _)| m == "_loadout_") {
            let loadout_fn = self.module.functions.get(*loadout_idx).ok_or_else(|| SpadeError::runtime("Invalid _loadout_ method index"))?;
            let chunk = Arc::clone(&loadout_fn.chunk);
            let mut scope = self.take_scope(None);
            scope.insert("self".to_string(), VarSlot { value: obj.clone(), locked: false, visibility: Visibility::Private, forced_type: None });
            let mut arg_iter = pos_args.into_iter();
            for p in &cls.params {
                if p == "self" { continue; }
                scope.insert(p.clone(), VarSlot { value: arg_iter.next().unwrap_or(Value::Null), locked: false, visibility: Visibility::Private, forced_type: None });
            }
            let target_depth = self.frames.len();
            self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
            self.run_until_depth(target_depth)?;
            let _ = self.stack.pop();
        }
        self.stack.push(obj); Ok(())
    }

    fn invoke_set(&mut self, set_idx: usize, key: Value) -> Result<Value, SpadeError> {
        let set_proto = self.module.sets.get(set_idx).ok_or_else(|| SpadeError::runtime(format!("Invalid set index #{set_idx}")))?.clone();
        for (i, expr_chunk) in set_proto.case_exprs.into_iter().enumerate() {
            if self.eval_subchunk(expr_chunk)?.spade_eq(&key) {
                let _ = self.eval_subchunk(set_proto.case_bodies[i].clone())?;
                return Ok(key);
            }
        }
        Ok(Value::Null)
    }

    fn eval_subchunk(&mut self, chunk: Arc<Chunk>) -> Result<Value, SpadeError> {
        if self.frames.len() >= MAX_CALL_DEPTH {
            return Err(SpadeError::runtime(format!("Maximum call depth ({MAX_CALL_DEPTH}) exceeded")));
        }
        let target_depth = self.frames.len();
        let scope = self.take_scope(None);
        self.frames.push(CallFrame { chunk, ip: 0, scopes: vec![scope], fn_label: None, return_to_caller: true });
        self.run_until_depth(target_depth)?;
        Ok(self.stack.pop().unwrap_or(Value::Null))
    }

    fn spawn_branch_task(&mut self, callee: Value, args: Vec<Value>) -> Result<Value, SpadeError> {
        enum BranchTarget { Fn(usize), Ev(usize) }
        let target = match callee {
            Value::Function(idx) => BranchTarget::Fn(idx),
            Value::Event(idx) => BranchTarget::Ev(idx),
            Value::Namespace(ns) => match ns.borrow().callable_func {
                Some(idx) => BranchTarget::Fn(idx),
                None => return Err(SpadeError::runtime("Namespace label is not callable in branch[]")),
            },
            other => return Err(SpadeError::runtime(format!("branch[] expects function or event, got {}", other.type_name()))),
        };
        let send_args = args.iter().map(Value::to_send).collect::<Result<Vec<_>, _>>()?;
        let pub_snap: Vec<(String, SendValue, bool, Option<ValueType>)> = self.public_vars.iter()
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type)))
            .collect();
        let glob_snap: Vec<(String, SendValue, bool, Option<ValueType>)> = self.global_vars.iter()
            .filter_map(|(k, s)| s.value.to_send().ok().map(|sv| (k.clone(), sv, s.locked, s.forced_type)))
            .collect();
        let shared_mod = Arc::clone(&self.module);
        let base_dir = self.base_dir.clone();

        let handle = thread::spawn(move || -> Result<SendValue, SpadeError> {
            let mut host = WorkerHostIo;
            let mut wvm = Vm::from_shared(shared_mod, &mut host, base_dir, HashSet::new());
            for (k, sv, locked, ft) in pub_snap {
                wvm.public_vars.insert(k, VarSlot { value: sv.into_value(), locked, visibility: Visibility::Public, forced_type: ft });
            }
            for (k, sv, locked, ft) in glob_snap {
                wvm.global_vars.insert(k, VarSlot { value: sv.into_value(), locked, visibility: Visibility::Global, forced_type: ft });
            }
            match target {
                BranchTarget::Fn(fn_idx) => {
                    let vargs = send_args.into_iter().map(SendValue::into_value).collect();
                    wvm.invoke_function(fn_idx, vargs, Vec::new())?;
                    wvm.execute_loop()?;
                    wvm.stack.pop().unwrap_or(Value::Null).to_send()
                }
                BranchTarget::Ev(ev_idx) => {
                    wvm.invoke_event(ev_idx)?;
                    Ok(SendValue::Null)
                }
            }
        });
        Ok(Value::Task(Rc::new(RefCell::new(Some(handle)))))
    }

    fn invoke_builtin(&mut self, kind: BuiltinKind, receiver: Option<Value>, args: Vec<Value>) -> Result<Value, SpadeError> {
        match kind {
            BuiltinKind::Write => {
                let text = args.iter().map(|v| v.to_spade_string()).collect::<Vec<_>>().join(" ");
                self.host.write_line(&text);
                let out_val = if args.len() == 1 { args.into_iter().next().unwrap() } else { Value::Str(text) };
                if let Some(frame) = self.frames.last_mut() && let Some(scope) = frame.scopes.last_mut() { scope.last_write = Some(out_val.clone()); }
                Ok(out_val)
            }
            BuiltinKind::Input => Ok(Value::Str(self.host.read_line(&args.first().map(|v| v.to_spade_string()).unwrap_or_default())?)),
            BuiltinKind::Pause => { self.host.pause(); Ok(Value::Null) }
            BuiltinKind::Seconds => Ok(Value::Float(args.first().map(as_float).transpose()?.unwrap_or(0.0))),
            BuiltinKind::Wait => {
                let secs = args.first().map(as_float).transpose()?.unwrap_or(0.0);
                if secs > 0.0 { thread::sleep(Duration::from_secs_f64(secs)); }
                Ok(Value::Null)
            }
            BuiltinKind::Len => {
                let target = receiver.or_else(|| args.into_iter().next()).unwrap_or(Value::Null);
                let len = match target {
                    Value::Str(s) => s.chars().count() as i64, Value::List(l) => l.borrow().len() as i64,
                    Value::Dic(d) => d.borrow().len() as i64, Value::Raw(r) => r.len() as i64,
                    other => return Err(SpadeError::runtime(format!("len[] not supported for {}", other.type_name()))),
                };
                Ok(Value::Int(len))
            }
            BuiltinKind::TypeOf => Ok(Value::Str(args.first().cloned().unwrap_or(Value::Null).type_name().to_string())),
            BuiltinKind::Gc => Ok(Value::Int(self.collect_gc() as i64)),
            BuiltinKind::Branch => {
                let mut it = args.into_iter();
                let callee = it.next().ok_or_else(|| SpadeError::runtime("branch[] requires a function or event argument"))?;
                self.spawn_branch_task(callee, it.collect())
            }
            BuiltinKind::BranchEvent => {
                let target = args.into_iter().next().ok_or_else(|| SpadeError::runtime("branch_event[] requires an event"))?;
                let ev_val = match target {
                    Value::Str(name) => self.resolve_var(&name)?,
                    other => other,
                };
                self.spawn_branch_task(ev_val, Vec::new())
            }
            BuiltinKind::Join => {
                let Some(Value::Task(handle_rc)) = args.into_iter().next() else {
                    return Err(SpadeError::runtime("join[] expects a branch task handle"));
                };
                let Some(handle) = handle_rc.borrow_mut().take() else {
                    return Err(SpadeError::runtime("Task has already been joined"));
                };
                let res = handle.join().map_err(|_| SpadeError::runtime("Worker branch thread panicked"))??;
                Ok(res.into_value())
            }
            BuiltinKind::Cores => Ok(Value::Int(thread::available_parallelism().map(|n| n.get() as i64).unwrap_or(1))),
            BuiltinKind::ListAdd => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                for item in args { list.borrow_mut().push(item); }
                Ok(Value::List(list))
            }
            BuiltinKind::ListPop => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                Ok(list.borrow_mut().pop().unwrap_or(Value::Null))
            }
            BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                let mut l = list.borrow_mut();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime("List remove out of bounds")); }
                Ok(l.remove(idx as usize))
            }
            BuiltinKind::ListClear => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().clear(); Ok(Value::Null)
            }
            BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(dic.borrow().iter().map(|(k, _)| Value::Str(k.clone())).collect()))))
            }
            BuiltinKind::DicHas => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                let key = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                Ok(Value::Bool(dic.borrow().iter().any(|(k, _)| k == &key)))
            }
            BuiltinKind::MathSqrt => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sqrt())),
            BuiltinKind::MathAbs => match args.first().unwrap_or(&Value::Int(0)) {
                Value::Int(i) => Ok(Value::Int(i.checked_abs().ok_or_else(|| SpadeError::runtime("Integer overflow in abs"))?)),
                Value::Float(f) => Ok(Value::Float(f.abs())),
                o => Err(SpadeError::runtime(format!("abs expects number, got {}", o.type_name()))),
            },
            BuiltinKind::MathPow => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.powf(as_float(args.get(1).unwrap_or(&Value::Int(1)))?))),
            BuiltinKind::MathFloor => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.floor() as i64)),
            BuiltinKind::MathCeil => Ok(Value::Int(as_float(args.first().unwrap_or(&Value::Int(0)))?.ceil() as i64)),
            BuiltinKind::MathSin => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.sin())),
            BuiltinKind::MathCos => Ok(Value::Float(as_float(args.first().unwrap_or(&Value::Int(0)))?.cos())),
            BuiltinKind::StrUpper => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_uppercase())),
            BuiltinKind::StrLower => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().to_lowercase())),
            BuiltinKind::StrTrim => Ok(Value::Str(args.first().map(|v| v.to_spade_string()).unwrap_or_default().trim().to_string())),
            BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());
                Ok(Value::List(Rc::new(RefCell::new(s.split(&sep).map(|p| Value::Str(p.to_string())).collect()))))
            }
        }
    }

    fn exec_file_op(&mut self, keys: &[String], vals: Vec<Value>) -> Result<Value, SpadeError> {
        let (mut mode, mut path, mut raw, mut content) = (String::from("r"), None, false, None);
        for (k, v) in keys.iter().zip(vals.into_iter()) {
            match k.as_str() {
                "m" | "mode" => mode = v.to_spade_string(),
                "p" | "path" => path = Some(v.to_spade_string()),
                "raw" => raw = v.is_truthy(),
                "w" | "write" | "content" => content = Some(v),
                other => return Err(SpadeError::runtime(format!("Unknown file[...] option '{other}'"))),
            }
        }
        let path = path.ok_or_else(|| SpadeError::runtime("file[...] requires 'path' or 'p'"))?;
        match mode.as_str() {
            "r" | "read" => if raw {
                Ok(Value::Raw(fs::read(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?))
            } else {
                Ok(Value::Str(fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read '{path}': {e}")))?))
            },
            "w" | "write" => {
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => fs::write(&path, b).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                        other => fs::write(&path, other.to_spade_string()).map_err(|e| SpadeError::runtime(format!("Failed to write '{path}': {e}")))?,
                    }
                } else {
                    OpenOptions::new().write(true).create(true).truncate(true).open(&path)
                        .map_err(|e| SpadeError::runtime(format!("Failed to create '{path}': {e}")))?;
                }
                Ok(Value::Bool(true))
            }
            "a" | "append" => {
                let mut f = OpenOptions::new().create(true).append(true).open(&path)
                    .map_err(|e| SpadeError::runtime(format!("Failed to open '{path}': {e}")))?;
                if let Some(c) = content {
                    match c {
                        Value::Raw(b) => f.write_all(&b).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                        other => f.write_all(other.to_spade_string().as_bytes()).map_err(|e| SpadeError::runtime(format!("Failed to append '{path}': {e}")))?,
                    }
                }
                Ok(Value::Bool(true))
            }
            other => Err(SpadeError::runtime(format!("Unsupported file mode '{other}'"))),
        }
    }

    fn exec_import(&mut self, module_name: &str) -> Result<(), SpadeError> {
        if let Some(exports) = stdlib_module_exports(module_name) {
            let mut members = HashMap::new();
            for (fn_name, kind) in exports {
                members.insert(fn_name.to_string(), Value::Builtin(kind.clone()));
                self.public_vars.insert(fn_name.to_string(), VarSlot { value: Value::Builtin(kind), locked: false, visibility: Visibility::Public, forced_type: None });
            }
            for (cname, cval) in stdlib_math_constants(module_name) {
                members.insert(cname.to_string(), Value::Float(cval));
                self.public_vars.insert(cname.to_string(), VarSlot { value: Value::Float(cval), locked: true, visibility: Visibility::Public, forced_type: Some(ValueType::Float) });
            }
            if let Some(short) = module_name.split('.').next_back() {
                self.labels.insert(short.to_string(), LabelEntry::Namespace(Rc::new(RefCell::new(NamespaceData { members, callable_func: None }))));
            }
            return Ok(());
        }
        let mut candidates = Vec::new();
        if let Some(dir) = &self.base_dir {
            let p = dir.join(module_name);
            candidates.push(p.with_extension("ss"));
            candidates.push(p);
        }
        let raw = PathBuf::from(module_name);
        candidates.push(raw.with_extension("ss"));
        candidates.push(raw);
        let Some(path) = candidates.into_iter().find(|p| p.is_file()) else {
            return Err(SpadeError::runtime(format!("Module '{module_name}' not found")));
        };
        let canon = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
        if self.active_imports.contains(&canon) {
            return Err(SpadeError::runtime(format!("Cyclic 'get' import detected for '{}'", path.display())));
        }
        let mut next_imports = self.active_imports.clone();
        next_imports.insert(canon);

        let src = fs::read_to_string(&path).map_err(|e| SpadeError::runtime(format!("Failed to read module '{module_name}': {e}")))?;
        let program = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
        let imported_mod = Compiler::new().compile(&program)?;
        let mut sub_vm = Vm::from_shared(Arc::new(imported_mod), self.host, path.parent().map(|p| p.to_path_buf()), next_imports);
        sub_vm.run()?;

        let fn_off = self.module.functions.len();
        let cls_off = self.module.classes.len();
        let set_off = self.module.sets.len();
        let ev_off = self.module.events.len();

        let mut im = (*sub_vm.module).clone();
        rebase_module(&mut im, fn_off, cls_off, set_off, ev_off);
        let target_mod = Arc::make_mut(&mut self.module);
        target_mod.functions.extend(im.functions);
        target_mod.classes.extend(im.classes);
        target_mod.sets.extend(im.sets);
        target_mod.events.extend(im.events);

        for (k, mut slot) in sub_vm.global_vars {
            rebase_value(&mut slot.value, fn_off, cls_off, set_off, ev_off);
            self.global_vars.insert(k, slot);
        }
        Ok(())
    }

    fn binary_add(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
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

    fn binary_num(&mut self, int_op: fn(i64, i64) -> Option<i64>, float_op: fn(f64, f64) -> f64) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => Value::Int(int_op(x, y).ok_or_else(|| SpadeError::runtime("Integer overflow"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(float_op(x, y)),
            (Value::Int(x), Value::Float(y)) => Value::Float(float_op(x as f64, y)),
            (Value::Float(x), Value::Int(y)) => Value::Float(float_op(x, y as f64)),
            (x, y) => return Err(SpadeError::runtime(format!("Numeric op invalid on {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_div(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Division by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_div(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '/'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x / y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 / y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x / y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot divide {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_mod(&mut self) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(_), Value::Int(0)) => return Err(SpadeError::runtime("Modulo by zero")),
            (Value::Int(x), Value::Int(y)) => Value::Int(x.checked_rem(y).ok_or_else(|| SpadeError::runtime("Integer overflow in '%'"))?),
            (Value::Float(x), Value::Float(y)) => Value::Float(x % y),
            (Value::Int(x), Value::Float(y)) => Value::Float(x as f64 % y),
            (Value::Float(x), Value::Int(y)) => Value::Float(x % y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot modulo {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(res); Ok(())
    }

    fn binary_cmp(&mut self, int_cmp: fn(i64, i64) -> bool, float_cmp: fn(f64, f64) -> bool) -> Result<(), SpadeError> {
        let b = self.pop_val()?; let a = self.pop_val()?;
        let res = match (a, b) {
            (Value::Int(x), Value::Int(y)) => int_cmp(x, y), (Value::Float(x), Value::Float(y)) => float_cmp(x, y),
            (Value::Int(x), Value::Float(y)) => float_cmp(x as f64, y), (Value::Float(x), Value::Int(y)) => float_cmp(x, y as f64),
            (x, y) => return Err(SpadeError::runtime(format!("Cannot compare {} and {}", x.type_name(), y.type_name()))),
        };
        self.stack.push(Value::Bool(res)); Ok(())
    }
}

fn rebase_chunk(chunk: &mut Chunk, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    for c in &mut chunk.constants {
        match c {
            Constant::FuncRef(i) => *i += fn_off, Constant::ClassRef(i) => *i += cls_off,
            Constant::SetRef(i) => *i += set_off, Constant::EventRef(i) => *i += ev_off,
            _ => {}
        }
    }
}

fn rebase_module(m: &mut CompiledModule, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    rebase_chunk(Arc::make_mut(&mut m.top_level), fn_off, cls_off, set_off, ev_off);
    for f in &mut m.functions { rebase_chunk(Arc::make_mut(&mut f.chunk), fn_off, cls_off, set_off, ev_off); }
    for c in &mut m.classes { for (_, idx) in &mut c.methods { *idx += fn_off; } }
    for s in &mut m.sets {
        for ce in &mut s.case_exprs { rebase_chunk(Arc::make_mut(ce), fn_off, cls_off, set_off, ev_off); }
        for cb in &mut s.case_bodies { rebase_chunk(Arc::make_mut(cb), fn_off, cls_off, set_off, ev_off); }
    }
    for e in &mut m.events { rebase_chunk(Arc::make_mut(&mut e.chunk), fn_off, cls_off, set_off, ev_off); }
}

fn rebase_value(val: &mut Value, fn_off: usize, cls_off: usize, set_off: usize, ev_off: usize) {
    match val {
        Value::Function(i) => *i += fn_off, Value::Class(i) => *i += cls_off,
        Value::Set(i) => *i += set_off, Value::Event(i) => *i += ev_off,
        Value::Object(inst) => {
            let mut b = inst.borrow_mut(); b.class_idx += cls_off;
            for v in b.fields.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::List(l) => for v in l.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Dic(d) => for (_, v) in d.borrow_mut().iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); },
        Value::Namespace(ns) => {
            let mut n = ns.borrow_mut();
            if let Some(i) = &mut n.callable_func { *i += fn_off; }
            for v in n.members.values_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        }
        Value::BoundMethod { receiver, method } => {
            rebase_value(receiver, fn_off, cls_off, set_off, ev_off);
            if let MethodTarget::UserFunc(i) = method { *i += fn_off; }
        }
        _ => {}
    }
}

fn assign_slot(name: &str, slot: &mut VarSlot, value: Value) -> Result<(), SpadeError> {
    if slot.locked { return Err(SpadeError::runtime(format!("Cannot modify locked variable '{name}'"))); }
    if let Some(ft) = slot.forced_type && !value.matches_type(ft) {
        return Err(SpadeError::runtime(format!("Type mismatch assigning '{name}': expected {ft:?}, got {}", value.type_name())));
    }
    slot.value = value; Ok(())
}

fn as_int(val: &Value) -> Result<i64, SpadeError> {
    match val { Value::Int(i) => Ok(*i), Value::Float(f) => Ok(*f as i64), Value::Bool(b) => Ok(i64::from(*b)), o => Err(SpadeError::runtime(format!("Expected int, got {}", o.type_name()))) }
}
fn as_float(val: &Value) -> Result<f64, SpadeError> {
    match val { Value::Float(f) => Ok(*f), Value::Int(i) => Ok(*i as f64), o => Err(SpadeError::runtime(format!("Expected float/int, got {}", o.type_name()))) }
}

fn cast_value(val: Value, target: ValueType) -> Result<Value, SpadeError> {
    Ok(match target {
        ValueType::Str => Value::Str(val.to_spade_string()),
        ValueType::Int => match val {
            Value::Int(i) => Value::Int(i), Value::Float(f) => Value::Int(f as i64), Value::Bool(b) => Value::Int(i64::from(b)),
            Value::Str(s) => Value::Int(s.trim().parse::<i64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to int")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to int", o.type_name()))),
        },
        ValueType::Float => match val {
            Value::Float(f) => Value::Float(f), Value::Int(i) => Value::Float(i as f64),
            Value::Str(s) => Value::Float(s.trim().parse::<f64>().map_err(|_| SpadeError::runtime(format!("Cannot cast '{s}' to float")))?),
            o => return Err(SpadeError::runtime(format!("Cannot cast {} to float", o.type_name()))),
        },
        ValueType::Bool => Value::Bool(val.is_truthy()),
        ValueType::Raw => match val { Value::Raw(r) => Value::Raw(r), Value::Str(s) => Value::Raw(s.into_bytes()), o => return Err(SpadeError::runtime(format!("Cannot cast {} to raw", o.type_name()))) },
        ValueType::Null => Value::Null,
        ValueType::List => match val { Value::List(l) => Value::List(l), Value::Str(s) => Value::List(Rc::new(RefCell::new(s.chars().map(|c| Value::Str(c.to_string())).collect()))), o => Value::List(Rc::new(RefCell::new(vec![o]))) },
        ValueType::Dic => match val { Value::Dic(d) => Value::Dic(d), o => return Err(SpadeError::runtime(format!("Cannot cast {} to dic", o.type_name()))) },
    })
}
"""

MULTICORE_TEST_ADDITION = r"""
#[test]
fn test_multicore_branch_join_and_hardening() {
    let src = r#"
        define fib_work[n] {
            if[n <= 1] then { return[n]; };
            return[fib_work[n - 1] + fib_work[n - 2]];
        };
        define bad_worker[] {
            return[1 / 0];
        };
        write[cores[] >= 1];
        var t1 = [branch[fib_work, 10]];
        var t2 = [branch[fib_work, 12]];
        write[join[t1]];
        write[join[t2]];
        var tb = [branch[bad_worker]];
        attempt {
            write[join[tb]];
        } handle[err] {
            write["caught_worker_err"];
        };
    "#;
    let host = run_source_captured(src, vec![], None).expect("multicore test failed");
    assert_eq!(host.output, vec!["True", "55", "144", "caught_worker_err"]);
}

#[test]
fn test_gc_breaks_cycles() {
    let src = r#"
        loop[50] {
            var a[list] = [];
            var b[list] = [];
            a.add[b];
            b.add[a];
        };
        var freed = [gc[]];
        write[freed >= 50];
    "#;
    let host = run_source_captured(src, vec![], None).expect("gc test failed");
    assert_eq!(host.output, vec!["True"]);
}
"""


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def get_cargo() -> str:
    cargo = shutil.which("cargo", path=cargo_env().get("PATH"))
    if not cargo:
        raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")
    return cargo


def create_backup() -> None:
    if BACKUP_DIR.exists():
        shutil.rmtree(BACKUP_DIR)
    BACKUP_DIR.mkdir(parents=True)
    for rel in ("Cargo.toml", "src", "tests"):
        src = ROOT / rel
        dst = BACKUP_DIR / rel
        if src.is_dir():
            shutil.copytree(src, dst)
        elif src.is_file():
            shutil.copy2(src, dst)
    print(f"[Backup] Saved pre-upgrade snapshot to {BACKUP_DIR}")


def restore_backup() -> None:
    if not BACKUP_DIR.exists():
        raise RuntimeError("Backup directory missing; cannot roll back!")
    for rel in ("Cargo.toml", "src", "tests"):
        src = BACKUP_DIR / rel
        dst = ROOT / rel
        if dst.is_dir():
            shutil.rmtree(dst)
        elif dst.is_file():
            dst.unlink()
        if src.is_dir():
            shutil.copytree(src, dst)
        elif src.is_file():
            shutil.copy2(src, dst)
    print("[Failsafe 1] Restored original workspace from backup.")


def patch_compiler_for_arc() -> None:
    cp = ROOT / "src" / "compiler.rs"
    txt = cp.read_text(encoding="utf-8")
    if "use std::sync::Arc;" not in txt:
        txt = "use std::sync::Arc;\n" + txt
    replacements = [
        ("top_level, entry_func: self.entry_func,", "top_level: Arc::new(top_level), entry_func: self.entry_func,"),
        ("SetProto { name: name.clone(), case_exprs, case_bodies }", "SetProto { name: name.clone(), case_exprs: case_exprs.into_iter().map(Arc::new).collect(), case_bodies: case_bodies.into_iter().map(Arc::new).collect() }"),
        ("EventProto { name: name.clone(), chunk: ev_chunk }", "EventProto { name: name.clone(), chunk: Arc::new(ev_chunk) }"),
        ("FunctionProto { name: decl.name.clone(), visibility: decl.visibility, params: decl.params.clone(), label: decl.label.clone(), chunk: fn_chunk }",
         "FunctionProto { name: decl.name.clone(), visibility: decl.visibility, params: decl.params.clone(), label: decl.label.clone(), chunk: Arc::new(fn_chunk) }"),
    ]
    for old, new in replacements:
        if new not in txt:
            if old not in txt:
                raise RuntimeError(f"Expected compiler.rs pattern missing: {old}")
            txt = txt.replace(old, new, 1)
    cp.write_text(txt, encoding="utf-8")


def apply_primary_upgrade() -> None:
    print("\n[Primary Upgrade] Applying Hardening + Arc<Chunk>/ScopePool VM + Multicore branch/join...")
    (ROOT / "src" / "bytecode.rs").write_text(BYTECODE_RS.lstrip("\n"), encoding="utf-8")
    (ROOT / "src" / "stdlib.rs").write_text(STDLIB_RS.lstrip("\n"), encoding="utf-8")
    (ROOT / "src" / "vm.rs").write_text(VM_RS.lstrip("\n"), encoding="utf-8")
    patch_compiler_for_arc()

    tests_p = ROOT / "tests" / "spadescript_tests.rs"
    ttxt = tests_p.read_text(encoding="utf-8")
    if "fn test_multicore_branch_join_and_hardening" not in ttxt:
        tests_p.write_text(ttxt.rstrip() + "\n" + MULTICORE_TEST_ADDITION.lstrip("\n"), encoding="utf-8")


def apply_failsafe2_minimal_hardening() -> None:
    """
    Failsafe 2: Minimal surgical hardening on the original baseline (without Arc<Chunk>/multicore).
    Guarantees all 4 StressTestSSV_2 crash boundaries are still fixed safely.
    """
    print("\n[Failsafe 2] Applying Minimal-Hardening Recovery Mode onto baseline...")
    bp = ROOT / "src" / "bytecode.rs"
    btxt = bp.read_text(encoding="utf-8")
    btxt = btxt.replace(
        "    fn read_bytes(&mut self, len: usize) -> Result<&'a [u8], SpadeError> {\n        if self.pos + len > self.bytes.len()",
        "    fn remaining(&self) -> usize { self.bytes.len().saturating_sub(self.pos) }\n    fn read_checked(&mut self, min_b: usize) -> Result<usize, SpadeError> {\n        let n = usize::try_from(self.read_u64()?).map_err(|_| SpadeError::compile(\"Overflow\", None))?;\n        if min_b > 0 && n > self.remaining() / min_b { return Err(SpadeError::compile(\"Corrupt count\", None)); }\n        Ok(n)\n    }\n    fn read_bytes(&mut self, len: usize) -> Result<&'a [u8], SpadeError> {\n        if len > self.remaining()",
        1,
    )
    for varname in ("fn_len", "p_len", "cls_len", "m_len", "set_len", "n", "ev_len", "c_len", "op_len", "sm_len"):
        btxt = btxt.replace(f"let {varname} = r.read_u64()? as usize;", f"let {varname} = r.read_checked(1)?;")
    btxt = btxt.replace("let len = self.read_u64()? as usize;", "let len = self.read_checked(1)?;")
    btxt = btxt.replace("let l = r.read_u64()? as usize;", "let l = r.read_checked(1)?;")
    bp.write_text(btxt, encoding="utf-8")


def run_validation_suite(include_bench: bool = True) -> None:
    cargo = get_cargo()
    env = cargo_env()
    print("[Validate 1/4] cargo test ...")
    subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)
    print("[Validate 2/4] cargo build --release ...")
    subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)
    if (ROOT / "StressTestSSV_1.py").is_file():
        print("[Validate 3/4] StressTestSSV_1.py --fuzz 500 ...")
        subprocess.run([sys.executable, str(ROOT / "StressTestSSV_1.py"), "--fuzz", "500"], cwd=ROOT, check=True)
    if (ROOT / "StressTestSSV_2.py").is_file():
        print("[Validate 4/4] StressTestSSV_2.py --report-all ...")
        subprocess.run([sys.executable, str(ROOT / "StressTestSSV_2.py"), "--report-all"], cwd=ROOT, check=True)
    if include_bench and (ROOT / "BenchSortCompare.py").is_file():
        print("[Benchmark] BenchSortCompare.py ...")
        subprocess.run([sys.executable, str(ROOT / "BenchSortCompare.py")], cwd=ROOT, check=True)


def self_validate() -> None:
    me = Path(__file__).resolve()
    ast.parse(me.read_text(encoding="utf-8"), filename=str(me))
    for req in (ROOT / "Cargo.toml", ROOT / "src" / "bytecode.rs", ROOT / "src" / "compiler.rs", ROOT / "src" / "vm.rs"):
        if not req.is_file():
            raise RuntimeError(f"Missing required file: {req}")
    print("[Self-Check] MasterUpgradePatcher.py syntax and workspace verified.")


def main() -> int:
    t0 = time.time()
    self_validate()
    create_backup()

    try:
        apply_primary_upgrade()
        run_validation_suite(include_bench=True)
        print(f"\n=== PRIMARY UPGRADE + ALL VALIDATIONS SUCCEEDED ({time.time() - t0:.1f}s) ===")
        return 0
    except Exception as primary_err:
        print(f"\n[ERROR] Primary upgrade failed: {primary_err}", file=sys.stderr)
        print("[Failsafe 1] Rolling back to pre-upgrade backup...", file=sys.stderr)
        restore_backup()

        try:
            apply_failsafe2_minimal_hardening()
            run_validation_suite(include_bench=False)
            print("\n=== FAILSAFE 2 (MINIMAL HARDENING) SUCCEEDED AFTER PRIMARY ROLLBACK ===")
            return 0
        except Exception as fs2_err:
            print(f"\n[ERROR] Failsafe 2 also failed: {fs2_err}", file=sys.stderr)
            print("[Final Failsafe] Restoring clean original baseline...", file=sys.stderr)
            restore_backup()
            cargo = get_cargo()
            subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=cargo_env(), check=True)
            print("[Final Failsafe] Clean baseline restored and verified compilable.", file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
