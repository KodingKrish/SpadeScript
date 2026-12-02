#!/usr/bin/env python3
"""
UnifySpadeScript.py — Merges fast CPython-style VM + GC + Multicore + Standalone AOT Native Compiler
(`spadescript build` / `emit-c`) + Editor Diagnostics (`check --json` / `tokens --json`).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKUP = ROOT / ".upgrade_backup_unified"

CODEGEN_C_RS = r"""
use crate::ast::*;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

const C_RUNTIME_PREAMBLE: &str = r#"
#define _POSIX_C_SOURCE 200809L
#include <ctype.h>
#include <math.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef enum {
    SS_NULL = 0, SS_INT, SS_FLOAT, SS_BOOL, SS_STR, SS_RAW, SS_LIST, SS_DIC, SS_OBJ
} SSTag;

typedef struct SSVal SSVal;
typedef struct SSList SSList;
typedef struct SSDic SSDic;
typedef struct SSObj SSObj;
typedef struct SSRaw SSRaw;

struct SSVal {
    uint8_t tag;
    union {
        int64_t i;
        double f;
        bool b;
        char *s;
        SSRaw *raw;
        SSList *list;
        SSDic *dic;
        SSObj *obj;
    } as;
};

struct SSRaw { uint8_t *data; size_t len; };
struct SSList { SSVal *items; size_t len; size_t cap; };
struct SSDic { char **keys; SSVal *vals; size_t len; size_t cap; };
struct SSObj { int class_id; SSDic *fields; };

static jmp_buf ss_try_stack[256];
static int ss_try_top = 0;
static char ss_last_err_msg[1024] = {0};

static void ss_throw(const char *msg) {
    snprintf(ss_last_err_msg, sizeof(ss_last_err_msg), "%s", msg ? msg : "RuntimeError");
    if (ss_try_top > 0) {
        longjmp(ss_try_stack[--ss_try_top], 1);
    }
    fprintf(stderr, "RuntimeError: %s\n", ss_last_err_msg);
    exit(1);
}

static inline SSVal ss_null(void) { SSVal v; v.tag = SS_NULL; v.as.i = 0; return v; }
static inline SSVal ss_int(int64_t x) { SSVal v; v.tag = SS_INT; v.as.i = x; return v; }
static inline SSVal ss_float(double x) { SSVal v; v.tag = SS_FLOAT; v.as.f = x; return v; }
static inline SSVal ss_bool(bool b) { SSVal v; v.tag = SS_BOOL; v.as.b = b; return v; }
static inline SSVal ss_str_take(char *s) { SSVal v; v.tag = SS_STR; v.as.s = s; return v; }
static inline SSVal ss_str(const char *s) {
    size_t n = strlen(s);
    char *copy = (char *)malloc(n + 1);
    memcpy(copy, s, n + 1);
    return ss_str_take(copy);
}

static SSList *ss_list_new_cap(size_t cap) {
    SSList *l = (SSList *)malloc(sizeof(SSList));
    l->len = 0; l->cap = cap > 0 ? cap : 4;
    l->items = (SSVal *)malloc(l->cap * sizeof(SSVal));
    return l;
}
static inline SSVal ss_list_val(SSList *l) { SSVal v; v.tag = SS_LIST; v.as.list = l; return v; }
static inline void ss_list_push(SSList *l, SSVal val) {
    if (l->len >= l->cap) { l->cap *= 2; l->items = (SSVal *)realloc(l->items, l->cap * sizeof(SSVal)); }
    l->items[l->len++] = val;
}

static SSDic *ss_dic_new(void) {
    SSDic *d = (SSDic *)malloc(sizeof(SSDic));
    d->len = 0; d->cap = 8;
    d->keys = (char **)malloc(d->cap * sizeof(char *));
    d->vals = (SSVal *)malloc(d->cap * sizeof(SSVal));
    return d;
}
static inline SSVal ss_dic_val(SSDic *d) { SSVal v; v.tag = SS_DIC; v.as.dic = d; return v; }
static void ss_dic_set(SSDic *d, const char *k, SSVal val) {
    for (size_t i = 0; i < d->len; i++) {
        if (strcmp(d->keys[i], k) == 0) { d->vals[i] = val; return; }
    }
    if (d->len >= d->cap) {
        d->cap *= 2;
        d->keys = (char **)realloc(d->keys, d->cap * sizeof(char *));
        d->vals = (SSVal *)realloc(d->vals, d->cap * sizeof(SSVal));
    }
    size_t n = strlen(k);
    char *kc = (char *)malloc(n + 1); memcpy(kc, k, n + 1);
    d->keys[d->len] = kc; d->vals[d->len] = val; d->len++;
}
static SSVal ss_dic_get(SSDic *d, const char *k) {
    for (size_t i = 0; i < d->len; i++) if (strcmp(d->keys[i], k) == 0) return d->vals[i];
    ss_throw("Dictionary key not found");
    return ss_null();
}

static inline bool ss_truthy(SSVal v) {
    switch (v.tag) {
        case SS_BOOL: return v.as.b;
        case SS_INT: return v.as.i != 0;
        case SS_FLOAT: return v.as.f != 0.0;
        case SS_STR: return v.as.s[0] != '\0';
        case SS_RAW: return v.as.raw->len > 0;
        case SS_LIST: return v.as.list->len > 0;
        case SS_DIC: return v.as.dic->len > 0;
        case SS_NULL: return false;
        default: return true;
    }
}

static char *ss_to_cstr(SSVal v) {
    char buf[128];
    switch (v.tag) {
        case SS_INT: snprintf(buf, sizeof(buf), "%lld", (long long)v.as.i); return ss_str(buf).as.s;
        case SS_FLOAT: snprintf(buf, sizeof(buf), "%.15g", v.as.f); return ss_str(buf).as.s;
        case SS_STR: return ss_str(v.as.s).as.s;
        case SS_BOOL: return ss_str(v.as.b ? "True" : "False").as.s;
        case SS_NULL: return ss_str("null").as.s;
        case SS_RAW: snprintf(buf, sizeof(buf), "raw(%zu bytes)", v.as.raw->len); return ss_str(buf).as.s;
        case SS_LIST: {
            size_t cap = 64, len = 1; char *out = (char *)malloc(cap); out[0] = '[';
            for (size_t i = 0; i < v.as.list->len; i++) {
                if (i > 0) { if (len + 3 >= cap) { cap *= 2; out = (char *)realloc(out, cap); } out[len++] = ','; out[len++] = ' '; }
                SSVal item = v.as.list->items[i];
                char *sub = ss_to_cstr(item);
                size_t sl = strlen(sub);
                while (len + sl + 8 >= cap) { cap *= 2; out = (char *)realloc(out, cap); }
                if (item.tag == SS_STR) out[len++] = '"';
                memcpy(out + len, sub, sl); len += sl;
                if (item.tag == SS_STR) out[len++] = '"';
                free(sub);
            }
            out[len++] = ']'; out[len] = '\0';
            return out;
        }
        case SS_DIC: return ss_str("<dic>").as.s;
        case SS_OBJ: return ss_str("<object>").as.s;
        default: return ss_str("null").as.s;
    }
}

static inline SSVal ss_add(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_int(a.as.i + b.as.i);
    if (a.tag == SS_FLOAT && b.tag == SS_FLOAT) return ss_float(a.as.f + b.as.f);
    if (a.tag == SS_INT && b.tag == SS_FLOAT) return ss_float((double)a.as.i + b.as.f);
    if (a.tag == SS_FLOAT && b.tag == SS_INT) return ss_float(a.as.f + (double)b.as.i);
    if (a.tag == SS_STR || b.tag == SS_STR) {
        char *sa = ss_to_cstr(a), *sb = ss_to_cstr(b);
        size_t la = strlen(sa), lb = strlen(sb);
        char *out = (char *)malloc(la + lb + 1);
        memcpy(out, sa, la); memcpy(out + la, sb, lb + 1);
        free(sa); free(sb);
        return ss_str_take(out);
    }
    ss_throw("Invalid '+' operands");
    return ss_null();
}
static inline SSVal ss_sub(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_int(a.as.i - b.as.i);
    if (a.tag == SS_FLOAT || b.tag == SS_FLOAT) return ss_float((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) - (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
    ss_throw("Invalid '-' operands"); return ss_null();
}
static inline SSVal ss_mul(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_int(a.as.i * b.as.i);
    if (a.tag == SS_FLOAT || b.tag == SS_FLOAT) return ss_float((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) * (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
    ss_throw("Invalid '*' operands"); return ss_null();
}
static inline SSVal ss_div(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) {
        if (b.as.i == 0) ss_throw("Division by zero");
        return ss_int(a.as.i / b.as.i);
    }
    if (a.tag == SS_FLOAT || b.tag == SS_FLOAT) return ss_float((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) / (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
    ss_throw("Invalid '/' operands"); return ss_null();
}
static inline SSVal ss_mod(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) {
        if (b.as.i == 0) ss_throw("Modulo by zero");
        return ss_int(a.as.i % b.as.i);
    }
    ss_throw("Invalid '%' operands"); return ss_null();
}
static inline bool ss_eq_bool(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return a.as.i == b.as.i;
    if (a.tag == SS_FLOAT && b.tag == SS_FLOAT) return a.as.f == b.as.f;
    if (a.tag == SS_INT && b.tag == SS_FLOAT) return (double)a.as.i == b.as.f;
    if (a.tag == SS_FLOAT && b.tag == SS_INT) return a.as.f == (double)b.as.i;
    if (a.tag == SS_STR && b.tag == SS_STR) return strcmp(a.as.s, b.as.s) == 0;
    if (a.tag == SS_BOOL && b.tag == SS_BOOL) return a.as.b == b.as.b;
    if (a.tag == SS_NULL && b.tag == SS_NULL) return true;
    return false;
}
static inline SSVal ss_lt(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_bool(a.as.i < b.as.i);
    return ss_bool((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) < (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
}
static inline SSVal ss_gt(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_bool(a.as.i > b.as.i);
    return ss_bool((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) > (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
}
static inline SSVal ss_lte(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_bool(a.as.i <= b.as.i);
    return ss_bool((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) <= (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
}
static inline SSVal ss_gte(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_bool(a.as.i >= b.as.i);
    return ss_bool((a.tag == SS_FLOAT ? a.as.f : (double)a.as.i) >= (b.tag == SS_FLOAT ? b.as.f : (double)b.as.i));
}
static inline SSVal ss_neg(SSVal a) {
    if (a.tag == SS_INT) return ss_int(-a.as.i);
    if (a.tag == SS_FLOAT) return ss_float(-a.as.f);
    ss_throw("Cannot negate value"); return ss_null();
}

static inline SSVal ss_index(SSVal obj, SSVal idx) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        return obj.as.list->items[i];
    }
    if (obj.tag == SS_DIC) {
        char *k = ss_to_cstr(idx); SSVal r = ss_dic_get(obj.as.dic, k); free(k); return r;
    }
    if (obj.tag == SS_STR && idx.tag == SS_INT) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= strlen(obj.as.s)) ss_throw("String index out of bounds");
        char b[2] = { obj.as.s[i], '\0' };
        return ss_str(b);
    }
    ss_throw("Value not indexable"); return ss_null();
}

static inline void ss_set_index(SSVal obj, SSVal idx, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        obj.as.list->items[i] = val;
        return;
    }
    if (obj.tag == SS_DIC) {
        char *k = ss_to_cstr(idx); ss_dic_set(obj.as.dic, k, val); free(k); return;
    }
    ss_throw("Cannot index-assign value");
}

static SSVal ss_write(SSVal v) { char *s = ss_to_cstr(v); puts(s); free(s); return v; }
static SSVal ss_len(SSVal v) {
    if (v.tag == SS_LIST) return ss_int((int64_t)v.as.list->len);
    if (v.tag == SS_STR) return ss_int((int64_t)strlen(v.as.s));
    if (v.tag == SS_DIC) return ss_int((int64_t)v.as.dic->len);
    if (v.tag == SS_RAW) return ss_int((int64_t)v.as.raw->len);
    return ss_int(0);
}
static SSVal ss_cast_str(SSVal v) { return ss_str_take(ss_to_cstr(v)); }
static SSVal ss_cast_int(SSVal v) {
    if (v.tag == SS_INT) return v;
    if (v.tag == SS_FLOAT) return ss_int((int64_t)v.as.f);
    if (v.tag == SS_BOOL) return ss_int(v.as.b ? 1 : 0);
    if (v.tag == SS_STR) return ss_int(strtoll(v.as.s, NULL, 10));
    ss_throw("Cannot cast to int"); return ss_int(0);
}
static SSVal ss_cast_float(SSVal v) {
    if (v.tag == SS_FLOAT) return v;
    if (v.tag == SS_INT) return ss_float((double)v.as.i);
    if (v.tag == SS_STR) return ss_float(strtod(v.as.s, NULL));
    ss_throw("Cannot cast to float"); return ss_float(0.0);
}

static struct { char *id; struct timespec ts; bool active; } ss_timers[64];
static void ss_timer_start(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) {
        if (!ss_timers[i].active || strcmp(ss_timers[i].id, id) == 0) {
            if (!ss_timers[i].active) ss_timers[i].id = ss_str(id).as.s;
            ss_timers[i].active = true;
            clock_gettime(CLOCK_MONOTONIC, &ss_timers[i].ts);
            free(id); return;
        }
    }
    free(id);
}
static SSVal ss_timer_read(SSVal idv) {
    char *id = ss_to_cstr(idv); struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
    for (int i = 0; i < 64; i++) {
        if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) {
            double dt = (double)(now.tv_sec - ss_timers[i].ts.tv_sec) + (double)(now.tv_nsec - ss_timers[i].ts.tv_nsec) * 1e-9;
            free(id); return ss_float(dt);
        }
    }
    free(id); return ss_float(0.0);
}
static void ss_timer_clear(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) ss_timers[i].active = false;
    free(id);
}
static uint64_t ss_rng_state = 0;
static SSVal ss_random(SSVal minv, SSVal maxv) {
    int64_t lo = minv.as.i, hi = maxv.as.i;
    if (lo > hi) ss_throw("random min > max");
    if (ss_rng_state == 0) ss_rng_state = (uint64_t)time(NULL) ^ 0x9E3779B97F4A7C15ULL;
    ss_rng_state += 0x9E3779B97F4A7C15ULL;
    uint64_t z = ss_rng_state;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    z ^= z >> 31;
    return ss_int(lo + (int64_t)(z % (uint64_t)(hi - lo + 1)));
}
static int ss_cmp_vals(const void *pa, const void *pb) {
    SSVal a = *(const SSVal *)pa, b = *(const SSVal *)pb;
    if (a.tag == SS_INT && b.tag == SS_INT) return (a.as.i > b.as.i) - (a.as.i < b.as.i);
    double fa = (a.tag == SS_FLOAT) ? a.as.f : (double)a.as.i;
    double fb = (b.tag == SS_FLOAT) ? b.as.f : (double)b.as.i;
    return (fa > fb) - (fa < fb);
}
static SSVal ss_math_sqrt(SSVal v) { return ss_float(sqrt(v.tag == SS_FLOAT ? v.as.f : (double)v.as.i)); }
static SSVal ss_math_abs(SSVal v) { return v.tag == SS_INT ? ss_int(v.as.i < 0 ? -v.as.i : v.as.i) : ss_float(fabs(v.as.f)); }
static SSVal ss_math_floor(SSVal v) { return ss_int((int64_t)floor(v.tag == SS_FLOAT ? v.as.f : (double)v.as.i)); }
static SSVal ss_math_ceil(SSVal v) { return ss_int((int64_t)ceil(v.tag == SS_FLOAT ? v.as.f : (double)v.as.i)); }
static SSVal ss_input(SSVal p) {
    char *ps = ss_to_cstr(p); printf("%s", ps); fflush(stdout); free(ps);
    char buf[4096]; if (!fgets(buf, sizeof(buf), stdin)) return ss_str("");
    size_t n = strlen(buf); while (n > 0 && (buf[n-1] == '\n' || buf[n-1] == '\r')) buf[--n] = '\0';
    return ss_str(buf);
}
"#;

pub fn compile_to_c(src: &str, base_dir: Option<&Path>) -> Result<String, SpadeError> {
    let tokens = Lexer::new(src).tokenize()?;
    let program = Parser::new(tokens).parse_program()?;
    let mut cg = CCodegen::new(base_dir.map(|p| p.to_path_buf()));
    cg.generate(&program)
}

pub fn build_native_executable(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    let c_tmp = std::env::temp_dir().join(format!("spadescript_aot_{}.c", std::process::id()));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let cc = std::env::var("CC")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "cc".to_string());

    let status = Command::new(&cc)
        .args([
            "-O3",
            "-std=c11",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-Wno-unused-but-set-variable",
        ])
        .arg(&c_tmp)
        .arg("-o")
        .arg(out_path)
        .arg("-lm")
        .status()
        .map_err(|e| SpadeError::compile(format!("Failed to invoke C compiler '{cc}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("C compiler '{cc}' failed with status {status}"), None));
    }
    Ok(())
}

struct CCodegen {
    out: String,
    base_dir: Option<PathBuf>,
    loaded_files: HashSet<PathBuf>,
    fns: HashMap<String, Vec<ParamSpec>>,
    sets: HashSet<String>,
    #[allow(dead_code)]
    events: HashSet<String>,
    #[allow(dead_code)]
    classes: HashMap<String, (usize, Vec<String>, Vec<FnDecl>)>,
    globals: HashSet<String>,
    entry_name: Option<String>,
    tmp_id: usize,
    local_scopes: Vec<HashSet<String>>,
}

impl CCodegen {
    fn new(base_dir: Option<PathBuf>) -> Self {
        Self {
            out: String::new(),
            base_dir,
            loaded_files: HashSet::new(),
            fns: HashMap::new(),
            sets: HashSet::new(),
            events: HashSet::new(),
            classes: HashMap::new(),
            globals: HashSet::new(),
            entry_name: None,
            tmp_id: 0,
            local_scopes: Vec::new(),
        }
    }

    fn next_tmp(&mut self) -> usize { let id = self.tmp_id; self.tmp_id += 1; id }

    fn flatten_imports(&mut self, stmts: &[Stmt], dir: Option<&Path>, acc: &mut Vec<Stmt>) -> Result<(), SpadeError> {
        for s in stmts {
            if let Stmt::GetImport { module, .. } = s {
                if module == "ss.math" || module == "ss.str" { continue; }
                let mut cands = Vec::new();
                if let Some(d) = dir {
                    let p = d.join(module);
                    cands.push(p.with_extension("ss"));
                    cands.push(p);
                }
                let raw = PathBuf::from(module);
                cands.push(raw.with_extension("ss"));
                cands.push(raw);
                let Some(path) = cands.into_iter().find(|p| p.is_file()) else {
                    return Err(SpadeError::compile(format!("Imported module '{module}' not found"), None));
                };
                let canon = fs::canonicalize(&path).unwrap_or_else(|_| path.clone());
                if !self.loaded_files.insert(canon) {
                    return Err(SpadeError::compile(format!("Cyclic 'get' import '{}'", path.display()), None));
                }
                let src = fs::read_to_string(&path).map_err(|e| SpadeError::compile(format!("Read error: {e}"), None))?;
                let prog = Parser::new(Lexer::new(&src).tokenize()?).parse_program()?;
                self.flatten_imports(&prog.statements, path.parent(), acc)?;
            } else {
                acc.push(s.clone());
            }
        }
        Ok(())
    }

    fn generate(&mut self, program: &Program) -> Result<String, SpadeError> {
        let mut flat = Vec::new();
        let bd = self.base_dir.clone();
        self.flatten_imports(&program.statements, bd.as_deref(), &mut flat)?;

        // Pass 1: collect declarations
        let mut top_stmts = Vec::new();
        let mut fn_decls = Vec::new();
        let mut set_decls = Vec::new();
        let mut ev_decls = Vec::new();
        let mut init_decl: Option<FnDecl> = None;

        for s in flat {
            match s {
                Stmt::DefineFn(d) => {
                    self.fns.insert(d.name.clone(), d.params.clone());
                    fn_decls.push(d);
                }
                Stmt::SetDecl { name, cases, .. } => {
                    self.sets.insert(name.clone());
                    set_decls.push((name, cases));
                }
                Stmt::EventDecl { name, body, .. } => {
                    self.events.insert(name.clone());
                    ev_decls.push((name, body));
                }
                Stmt::ProgramInit { name, body, label, span } => {
                    self.entry_name = Some(name.clone());
                    init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, label, span });
                }
                Stmt::VarDecl { ref name, .. } => {
                    self.globals.insert(name.clone());
                    top_stmts.push(s);
                }
                other => top_stmts.push(other),
            }
        }

        let _ = writeln!(self.out, "{C_RUNTIME_PREAMBLE}");
        for g in &self.globals {
            let _ = writeln!(self.out, "static SSVal v_{g};");
        }
        let _ = writeln!(self.out, "static SSVal v_pi, v_e;");

        // Forward declarations
        for d in &fn_decls {
            self.emit_fn_sig(d, ";")?;
        }
        for (name, _) in &set_decls {
            let _ = writeln!(self.out, "static SSVal set_{name}(SSVal _key);");
        }
        for (name, _) in &ev_decls {
            let _ = writeln!(self.out, "static void ev_{name}(void);");
        }
        if let Some(ref init) = init_decl {
            self.emit_fn_sig(init, ";")?;
        }

        // Function definitions
        for d in &fn_decls {
            self.emit_fn_def(d)?;
        }
        for (name, cases) in &set_decls {
            let _ = writeln!(self.out, "static SSVal set_{name}(SSVal _key) {{");
            self.local_scopes.push(HashSet::new());
            for (expr, body) in cases {
                let ce = self.emit_expr(expr)?;
                let _ = writeln!(self.out, "  if (ss_eq_bool(_key, {ce})) {{");
                self.local_scopes.push(HashSet::new());
                for bs in body { self.emit_stmt(bs, 4)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "    return _key;");
                let _ = writeln!(self.out, "  }}");
            }
            self.local_scopes.pop();
            let _ = writeln!(self.out, "  return ss_null();\n}}");
        }
        for (name, body) in &ev_decls {
            let _ = writeln!(self.out, "static void ev_{name}(void) {{");
            self.local_scopes.push(HashSet::new());
            for bs in body { self.emit_stmt(bs, 2)?; }
            self.local_scopes.pop();
            let _ = writeln!(self.out, "}}");
        }
        if let Some(ref init) = init_decl {
            self.emit_fn_def(init)?;
        }

        // Top-level & main
        let _ = writeln!(self.out, "static void ss_top_level(void) {{");
        let _ = writeln!(self.out, "  v_pi = ss_float({:.17});", std::f64::consts::PI);
        let _ = writeln!(self.out, "  v_e = ss_float({:.17});", std::f64::consts::E);
        self.local_scopes.push(self.globals.clone());
        for s in &top_stmts {
            self.emit_stmt(s, 2)?;
        }
        self.local_scopes.pop();
        let _ = writeln!(self.out, "}}");

        let _ = writeln!(self.out, "int main(void) {{");
        let _ = writeln!(self.out, "  ss_top_level();");
        if let Some(ref ename) = self.entry_name {
            let _ = writeln!(self.out, "  fn_{ename}();");
        }
        let _ = writeln!(self.out, "  return 0;\n}}");
        Ok(std::mem::take(&mut self.out))
    }

    fn emit_fn_sig(&mut self, d: &FnDecl, suffix: &str) -> Result<(), SpadeError> {
        let params: Vec<String> = d.params.iter().map(|p| {
            let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
            format!("SSVal v_{n}")
        }).collect();
        let pstr = if params.is_empty() { "void".to_string() } else { params.join(", ") };
        let _ = writeln!(self.out, "static SSVal fn_{}({pstr}){suffix}", d.name);
        Ok(())
    }

    fn emit_fn_def(&mut self, d: &FnDecl) -> Result<(), SpadeError> {
        self.emit_fn_sig(d, " {")?;
        let mut scope = HashSet::new();
        for p in &d.params {
            let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
            scope.insert(n.clone());
        }
        self.local_scopes.push(scope);
        for s in &d.body {
            self.emit_stmt(s, 2)?;
        }
        self.local_scopes.pop();
        let _ = writeln!(self.out, "  return ss_null();\n}}");
        Ok(())
    }

    fn is_declared_local(&self, name: &str) -> bool {
        self.local_scopes.iter().rev().any(|s| s.contains(name))
    }

    fn emit_stmt(&mut self, stmt: &Stmt, indent: usize) -> Result<(), SpadeError> {
        let pad = " ".repeat(indent);
        match stmt {
            Stmt::VarDecl { name, forced_type, init, .. } => {
                let rhs = match init {
                    Some(e) => self.emit_expr(e)?,
                    None => match forced_type {
                        Some(ValueType::Int) => "ss_int(0)".into(),
                        Some(ValueType::Float) => "ss_float(0.0)".into(),
                        Some(ValueType::Bool) => "ss_bool(false)".into(),
                        Some(ValueType::Str) => "ss_str(\"\")".into(),
                        Some(ValueType::List) => "ss_list_val(ss_list_new_cap(4))".into(),
                        Some(ValueType::Dic) => "ss_dic_val(ss_dic_new())".into(),
                        _ => "ss_null()".into(),
                    },
                };
                if self.is_declared_local(name) {
                    let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                } else {
                    if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone()); }
                    let _ = writeln!(self.out, "{pad}SSVal v_{name} = {rhs};");
                }
            }
            Stmt::LockVar { .. } => {}
            Stmt::Assign { target, value, .. } => {
                let rhs = self.emit_expr(value)?;
                match target {
                    AssignTarget::Var(name) => { let _ = writeln!(self.out, "{pad}v_{name} = {rhs};"); }
                    AssignTarget::Index { object, index } => {
                        let o = self.emit_expr(object)?;
                        let idx = self.emit_expr(index)?;
                        let _ = writeln!(self.out, "{pad}ss_set_index({o}, {idx}, {rhs});");
                    }
                    AssignTarget::Field { object, field } => {
                        let o = self.emit_expr(object)?;
                        let _ = writeln!(self.out, "{pad}ss_dic_set({o}.as.dic, {field:?}, {rhs});");
                    }
                }
            }
            Stmt::If { branches, else_branch, .. } => {
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let kw = if i == 0 { "if" } else { "else if" };
                    let cond_c = match opt_cond {
                        Some(c) => format!("ss_truthy({})", self.emit_expr(c)?),
                        None => "1".to_string(),
                    };
                    let _ = writeln!(self.out, "{pad}{kw} ({cond_c}) {{");
                    self.local_scopes.push(HashSet::new());
                    for s in body { self.emit_stmt(s, indent + 2)?; }
                    self.local_scopes.pop();
                    let _ = writeln!(self.out, "{pad}}}");
                }
                if let Some(eb) = else_branch {
                    let _ = writeln!(self.out, "{pad}else {{");
                    self.local_scopes.push(HashSet::new());
                    for s in eb { self.emit_stmt(s, indent + 2)?; }
                    self.local_scopes.pop();
                    let _ = writeln!(self.out, "{pad}}}");
                }
            }
            Stmt::While { cond, body, .. } => {
                let cc = self.emit_expr(cond)?;
                let _ = writeln!(self.out, "{pad}while (ss_truthy({cc})) {{");
                self.local_scopes.push(HashSet::new());
                for s in body { self.emit_stmt(s, indent + 2)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "{pad}}}");
            }
            Stmt::Loop { count, body, .. } => {
                let tid = self.next_tmp();
                let cnt = self.emit_expr(count)?;
                let _ = writeln!(self.out, "{pad}for (int64_t _lc_{tid} = ({cnt}).as.i; _lc_{tid} > 0; _lc_{tid}--) {{");
                self.local_scopes.push(HashSet::new());
                for s in body { self.emit_stmt(s, indent + 2)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "{pad}}}");
            }
            Stmt::Break { .. } => { let _ = writeln!(self.out, "{pad}break;"); }
            Stmt::Return { value, ret_type, .. } => {
                let rv = match value { Some(e) => self.emit_expr(e)?, None => "ss_null()".to_string() };
                let wrapped = match ret_type {
                    Some(ValueType::Int) => format!("ss_cast_int({rv})"),
                    Some(ValueType::Float) => format!("ss_cast_float({rv})"),
                    Some(ValueType::Str) => format!("ss_cast_str({rv})"),
                    _ => rv,
                };
                let _ = writeln!(self.out, "{pad}return {wrapped};");
            }
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                let _ = writeln!(self.out, "{pad}if (setjmp(ss_try_stack[ss_try_top++]) == 0) {{");
                self.local_scopes.push(HashSet::new());
                for s in try_body { self.emit_stmt(s, indent + 2)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "{pad}  ss_try_top--;");
                let _ = writeln!(self.out, "{pad}}} else {{");
                self.local_scopes.push(HashSet::from([err_var.clone()]));
                let _ = writeln!(self.out, "{pad}  SSVal v_{err_var} = ss_str(ss_last_err_msg);");
                for s in handle_body { self.emit_stmt(s, indent + 2)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "{pad}}}");
            }
            Stmt::RunEvent { name, .. } => { let _ = writeln!(self.out, "{pad}ev_{name}();"); }
            Stmt::ExprStmt { expr, .. } => {
                let e = self.emit_expr(expr)?;
                let _ = writeln!(self.out, "{pad}(void)({e});");
            }
            Stmt::DefineFn(_) | Stmt::SetDecl { .. } | Stmt::EventDecl { .. } | Stmt::ProgramInit { .. } | Stmt::GetImport { .. } => {}
            other => {
                return Err(SpadeError::compile(
                    format!("Native AOT build does not yet support statement {other:?}; use `spadescript run`"),
                    None,
                ));
            }
        }
        Ok(())
    }

    fn emit_expr(&mut self, expr: &Expr) -> Result<String, SpadeError> {
        Ok(match expr {
            Expr::Int(v, _) => format!("ss_int({v}LL)"),
            Expr::Float(v, _) => format!("ss_float({v:?})"),
            Expr::Str(s, _) | Expr::RawStr(s, _) => format!("ss_str({})", c_escape_str(s)),
            Expr::Bool(b, _) => format!("ss_bool({b})"),
            Expr::Null(_) => "ss_null()".to_string(),
            Expr::TypeDefault(t, _) => match t {
                ValueType::Int => "ss_int(0)".into(),
                ValueType::Float => "ss_float(0.0)".into(),
                ValueType::Bool => "ss_bool(false)".into(),
                ValueType::Str => "ss_str(\"\")".into(),
                ValueType::List => "ss_list_val(ss_list_new_cap(4))".into(),
                ValueType::Dic => "ss_dic_val(ss_dic_new())".into(),
                _ => "ss_null()".into(),
            },
            Expr::Ident(name, _) => format!("v_{name}"),
            Expr::ListLit(items, _) => {
                let tid = self.next_tmp();
                let mut block = format!("({{ SSList *_l{tid} = ss_list_new_cap({}); ", items.len().max(4));
                for item in items {
                    let e = self.emit_expr(item)?;
                    let _ = write!(block, "ss_list_push(_l{tid}, {e}); ");
                }
                let _ = write!(block, "ss_list_val(_l{tid}); }})");
                block
            }
            Expr::DicLit(entries, _) => {
                let tid = self.next_tmp();
                let mut block = format!("({{ SSDic *_d{tid} = ss_dic_new(); ");
                for (k, v) in entries {
                    let kc = self.emit_expr(k)?;
                    let vc = self.emit_expr(v)?;
                    let _ = write!(block, "char *_ks{tid} = ss_to_cstr({kc}); ss_dic_set(_d{tid}, _ks{tid}, {vc}); free(_ks{tid}); ");
                }
                let _ = write!(block, "ss_dic_val(_d{tid}); }})");
                block
            }
            Expr::FString(parts, _) => {
                let mut acc = "ss_str(\"\")".to_string();
                for p in parts {
                    let rhs = match p {
                        FStrPart::Text(t) => format!("ss_str({})", c_escape_str(t)),
                        FStrPart::Interp(e) => format!("ss_cast_str({})", self.emit_expr(e)?),
                    };
                    acc = format!("ss_add({acc}, {rhs})");
                }
                acc
            }
            Expr::Unary { op, expr, .. } => {
                let e = self.emit_expr(expr)?;
                match op { UnaryOp::Neg => format!("ss_neg({e})"), UnaryOp::Not => format!("ss_bool(!ss_truthy({e}))") }
            }
            Expr::Binary { left, op, right, .. } => {
                let l = self.emit_expr(left)?;
                let r = self.emit_expr(right)?;
                match op {
                    BinaryOp::Add => format!("ss_add({l}, {r})"),
                    BinaryOp::Sub => format!("ss_sub({l}, {r})"),
                    BinaryOp::Mul => format!("ss_mul({l}, {r})"),
                    BinaryOp::Div => format!("ss_div({l}, {r})"),
                    BinaryOp::Mod => format!("ss_mod({l}, {r})"),
                    BinaryOp::Eq => format!("ss_bool(ss_eq_bool({l}, {r}))"),
                    BinaryOp::Neq => format!("ss_bool(!ss_eq_bool({l}, {r}))"),
                    BinaryOp::Lt => format!("ss_lt({l}, {r})"),
                    BinaryOp::Gt => format!("ss_gt({l}, {r})"),
                    BinaryOp::Lte => format!("ss_lte({l}, {r})"),
                    BinaryOp::Gte => format!("ss_gte({l}, {r})"),
                    BinaryOp::And => format!("ss_bool(ss_truthy({l}) && ss_truthy({r}))"),
                    BinaryOp::Or => format!("ss_bool(ss_truthy({l}) || ss_truthy({r}))"),
                }
            }
            Expr::Cast { expr, target, .. } => {
                let e = self.emit_expr(expr)?;
                match target {
                    ValueType::Str => format!("ss_cast_str({e})"),
                    ValueType::Int => format!("ss_cast_int({e})"),
                    ValueType::Float => format!("ss_cast_float({e})"),
                    ValueType::Bool => format!("ss_bool(ss_truthy({e}))"),
                    _ => e,
                }
            }
            Expr::Random { min, max, .. } => format!("ss_random({}, {})", self.emit_expr(min)?, self.emit_expr(max)?),
            Expr::TimerRead { id, .. } => format!("ss_timer_read({})", self.emit_expr(id)?),
            Expr::TimerCmd { id, action, .. } => {
                let idc = self.emit_expr(id)?;
                if action == "start" { format!("({{ ss_timer_start({idc}); ss_null(); }})") }
                else { format!("({{ ss_timer_clear({idc}); ss_null(); }})") }
            }
            Expr::Member { object, field, .. } => {
                let o = self.emit_expr(object)?;
                format!("ss_dic_get(({o}).as.dic, {field:?})")
            }
            Expr::BracketCall { callee, args, .. } => {
                if let Expr::Member { object, field, .. } = callee.as_ref() {
                    let obj_c = self.emit_expr(object)?;
                    match field.as_str() {
                        "add" | "append" => {
                            let a0 = args.first().map(|a| match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.emit_expr(e) }).transpose()?.unwrap_or_else(|| "ss_null()".into());
                            return Ok(format!("({{ SSVal _o = {obj_c}; ss_list_push(_o.as.list, {a0}); _o; }})"));
                        }
                        "len" | "length" => return Ok(format!("ss_len({obj_c})")),
                        "sort" => return Ok(format!("({{ SSVal _o = {obj_c}; qsort(_o.as.list->items, _o.as.list->len, sizeof(SSVal), ss_cmp_vals); _o; }})")),
                        "pop" => return Ok(format!("({{ SSVal _o = {obj_c}; _o.as.list->len ? _o.as.list->items[--_o.as.list->len] : ss_null(); }})")),
                        "clear" => return Ok(format!("({{ ({obj_c}).as.list->len = 0; ss_null(); }})")),
                        _ => {}
                    }
                }
                if let Expr::Ident(name, _) = callee.as_ref() {
                    if let Some(param_specs) = self.fns.get(name).cloned() {
                        let ordered = order_call_args(&param_specs, args);
                        let mut c_args = Vec::with_capacity(ordered.len());
                        for a in ordered { c_args.push(match a { Some(e) => self.emit_expr(e)?, None => "ss_null()".into() }); }
                        return Ok(format!("fn_{name}({})", c_args.join(", ")));
                    }
                    if self.sets.contains(name) {
                        let a0 = match args.first() { Some(CallArg::Positional(e) | CallArg::Named { value: e, .. }) => self.emit_expr(e)?, None => "ss_null()".into() };
                        return Ok(format!("set_{name}({a0})"));
                    }
                    match name.as_str() {
                        "write" => {
                            let a0 = match args.first() { Some(CallArg::Positional(e) | CallArg::Named { value: e, .. }) => self.emit_expr(e)?, None => "ss_str(\"\")".into() };
                            return Ok(format!("ss_write({a0})"));
                        }
                        "input" => {
                            let a0 = match args.first() { Some(CallArg::Positional(e) | CallArg::Named { value: e, .. }) => self.emit_expr(e)?, None => "ss_str(\"\")".into() };
                            return Ok(format!("ss_input({a0})"));
                        }
                        "len" => {
                            let a0 = match args.first() { Some(CallArg::Positional(e) | CallArg::Named { value: e, .. }) => self.emit_expr(e)?, None => "ss_null()".into() };
                            return Ok(format!("ss_len({a0})"));
                        }
                        "sqrt" | "abs" | "floor" | "ceil" => {
                            let a0 = match args.first() { Some(CallArg::Positional(e) | CallArg::Named { value: e, .. }) => self.emit_expr(e)?, None => "ss_int(0)".into() };
                            return Ok(format!("ss_math_{name}({a0})"));
                        }
                        _ => {}
                    }
                }
                if args.len() == 1 && let CallArg::Positional(idx_e) = &args[0] {
                    let obj_c = self.emit_expr(callee)?;
                    let idx_c = self.emit_expr(idx_e)?;
                    return Ok(format!("ss_index({obj_c}, {idx_c})"));
                }
                return Err(SpadeError::compile("Unsupported dynamic call in Native AOT mode; use `spadescript run`", Some(expr.span())));
            }
            _ => return Err(SpadeError::compile("Construct not yet supported in Native AOT mode; use `spadescript run`", Some(expr.span()))),
        })
    }
}

fn order_call_args<'a>(params: &[ParamSpec], args: &'a [CallArg]) -> Vec<Option<&'a Expr>> {
    let mut pos = Vec::new();
    let mut named: HashMap<&str, &'a Expr> = HashMap::new();
    for a in args {
        match a {
            CallArg::Positional(e) => pos.push(e),
            CallArg::Named { key, value } => { named.insert(key.as_str(), value); }
        }
    }
    let mut pos_it = pos.into_iter();
    params.iter().map(|p| match p {
        ParamSpec::Positional(_) => pos_it.next(),
        ParamSpec::NamedAlias { external_key, .. } => named.remove(external_key.as_str()).or_else(|| pos_it.next()),
    }).collect()
}

fn c_escape_str(s: &str) -> String {
    let mut out = String::from("\"");
    for b in s.bytes() {
        match b {
            b'"' => out.push_str("\\\""),
            b'\\' => out.push_str("\\\\"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            b'\t' => out.push_str("\\t"),
            0x20..=0x7E => out.push(b as char),
            other => { let _ = write!(out, "\\x{other:02x}"); }
        }
    }
    out.push('"');
    out
}
"""

LIB_RS = r"""
pub mod ast;
pub mod bytecode;
pub mod codegen_c;
pub mod compiler;
pub mod lexer;
pub mod parser;
pub mod span;
pub mod stdlib;
pub mod token;
pub mod vm;

use crate::bytecode::CompiledModule;
use crate::compiler::Compiler;
use crate::lexer::Lexer;
use crate::parser::Parser;
use crate::span::SpadeError;
use crate::token::Token;
use crate::vm::{BufferHostIo, HostIo, StdHostIo, Vm};
use std::path::PathBuf;

pub fn tokenize_source(src: &str) -> Result<Vec<Token>, SpadeError> { Lexer::new(src).tokenize() }
pub fn compile_source(src: &str) -> Result<CompiledModule, SpadeError> {
    Compiler::new().compile(&Parser::new(tokenize_source(src)?).parse_program()?)
}
pub fn run_source(src: &str, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    let mut host = StdHostIo; Vm::new(compile_source(src)?, &mut host, base_dir).run()
}
pub fn run_source_captured(src: &str, inputs: Vec<String>, base_dir: Option<PathBuf>) -> Result<BufferHostIo, SpadeError> {
    let module = compile_source(src)?;
    let mut host = BufferHostIo::new(inputs);
    Vm::new(module, &mut host, base_dir).run()?;
    Ok(host)
}
pub fn run_module_with_host<H: HostIo>(module: CompiledModule, host: &mut H, base_dir: Option<PathBuf>) -> Result<(), SpadeError> {
    Vm::new(module, host, base_dir).run()
}
"""

MAIN_RS = r"""
use spadescript::bytecode::CompiledModule;
use spadescript::codegen_c::{build_native_executable, compile_to_c};
use spadescript::vm::{StdHostIo, Vm};
use spadescript::{compile_source, tokenize_source};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;

fn print_usage() {
    eprintln!(
        "SpadeScript Compiler & VM\nUsage:\n\
         \tspadescript run <file.ss|file.ssbc>\n\
         \tspadescript compile <file.ss> [-o <out.ssbc>]\n\
         \tspadescript build <file.ss> [-o <out_exe>]\n\
         \tspadescript emit-c <file.ss> [-o <out.c>]\n\
         \tspadescript check <file.ss> [--json]\n\
         \tspadescript disasm <file.ss|file.ssbc>\n\
         \tspadescript tokens <file.ss> [--json]"
    );
}

fn json_esc(s: &str) -> String {
    let mut o = String::with_capacity(s.len() + 2);
    o.push('"');
    for ch in s.chars() {
        match ch {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            '\r' => o.push_str("\\r"),
            '\t' => o.push_str("\\t"),
            c => o.push(c),
        }
    }
    o.push('"');
    o
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 3 { print_usage(); process::exit(1); }
    let cmd = args[1].as_str();
    let input_path = PathBuf::from(&args[2]);
    let json_flag = args.iter().any(|a| a == "--json");

    let result = match cmd {
        "tokens" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            tokenize_source(&src).map(|tokens| {
                if json_flag {
                    print!("[");
                    for (i, t) in tokens.iter().enumerate() {
                        if i > 0 { print!(","); }
                        let kstr = format!("{:?}", t.kind);
                        print!("{{\"line\":{},\"col\":{},\"offset\":{},\"len\":{},\"kind\":{}}}", t.span.line, t.span.col, t.span.offset, t.span.len, json_esc(&kstr));
                    }
                    println!("]");
                } else {
                    for t in tokens { println!("{:>4}:{:<3} {:?}", t.span.line, t.span.col, t.kind); }
                }
            })
        }
        "check" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            match compile_source(&src) {
                Ok(_) => {
                    if json_flag { println!("{{\"ok\":true}}"); } else { println!("OK"); }
                    Ok(())
                }
                Err(err) => {
                    if json_flag {
                        let (l, c) = err.span.map(|s| (s.line, s.col)).unwrap_or((1, 1));
                        println!("{{\"ok\":false,\"kind\":{},\"line\":{},\"col\":{},\"message\":{}}}", json_esc(&err.kind.to_string()), l, c, json_esc(&err.message));
                        process::exit(1);
                    }
                    Err(err)
                }
            }
        }
        "compile" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            let out = if args.len() >= 5 && args[3] == "-o" { PathBuf::from(&args[4]) } else { input_path.with_extension("ssbc") };
            compile_source(&src).and_then(|m| {
                fs::write(&out, m.to_bytes()).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                println!("Compiled -> {}", out.display()); Ok(())
            })
        }
        "emit-c" => {
            let src = fs::read_to_string(&input_path).unwrap_or_else(|e| { eprintln!("Read error: {e}"); process::exit(1); });
            compile_to_c(&src, input_path.parent()).and_then(|c| {
                if args.len() >= 5 && args[3] == "-o" {
                    fs::write(&args[4], c).map_err(|e| spadescript::span::SpadeError::compile(format!("Write error: {e}"), None))?;
                    println!("Emitted C -> {}", args[4]);
                } else {
                    print!("{c}");
                }
                Ok(())
            })
        }
        "build" => {
            let out = if args.len() >= 5 && args[3] == "-o" {
                PathBuf::from(&args[4])
            } else if cfg!(windows) {
                input_path.with_extension("exe")
            } else {
                input_path.with_extension("")
            };
            build_native_executable(&input_path, &out).map(|_| println!("Built native executable -> {}", out.display()))
        }
        "disasm" => load_module(&input_path).map(|m| print!("{}", m.disassemble())),
        "run" => load_module(&input_path).and_then(|m| {
            let mut host = StdHostIo;
            Vm::new(m, &mut host, input_path.parent().map(|p| p.to_path_buf())).run()
        }),
        _ => { print_usage(); process::exit(1); }
    };
    if let Err(err) = result { eprintln!("{err}"); process::exit(1); }
}

fn load_module(path: &Path) -> Result<CompiledModule, spadescript::span::SpadeError> {
    if path.extension().and_then(|e| e.to_str()) == Some("ssbc") {
        let bytes = fs::read(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        CompiledModule::from_bytes(&bytes)
    } else {
        let src = fs::read_to_string(path).map_err(|e| spadescript::span::SpadeError::compile(format!("Read error: {e}"), None))?;
        compile_source(&src)
    }
}
"""

AOT_TEST_ADDITION = r"""
#[test]
fn test_aot_native_build_and_run() {
    let tmp = std::env::temp_dir().join(format!("ss_aot_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("app.ss");
    let bin_path = tmp.join(if cfg!(windows) { "app.exe" } else { "app" });
    let src = r#"
        define fib[n] { if[n <= 1] then { return[n]; }; return[fib[n - 1] + fib[n - 2]]; };
        program initalize[] {
            var arr[list] = [5, 2, 9, 1];
            arr.sort[];
            write[arr];
            write[fib[10]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();
    spadescript::codegen_c::build_native_executable(&ss_path, &bin_path).expect("AOT build failed");
    let out = std::process::Command::new(&bin_path).output().expect("run native failed");
    assert!(out.status.success());
    let stdout = String::from_utf8_lossy(&out.stdout);
    let lines: Vec<&str> = stdout.lines().collect();
    assert_eq!(lines, vec!["[1, 2, 5, 9]", "55"]);
    let _ = fs::remove_dir_all(&tmp);
}
"""


def backup() -> None:
    if BACKUP.exists(): shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("Cargo.toml", "src", "tests", "BenchSortCompare.py"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir(): shutil.copytree(s, d)
        elif s.is_file(): shutil.copy2(s, d)


def restore() -> None:
    for rel in ("Cargo.toml", "src", "tests", "BenchSortCompare.py"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir(): shutil.rmtree(d)
        elif d.is_file(): d.unlink()
        if s.is_dir(): shutil.copytree(s, d)
        elif s.is_file(): shutil.copy2(s, d)


def patch_bench_sort_compare() -> None:
    bp = ROOT / "BenchSortCompare.py"
    if not bp.is_file():
        return
    txt = bp.read_text(encoding="utf-8")
    if "SpadeScript (Native AOT)" in txt:
        return
    old = '''    p_ss = subprocess.run([str(spade_bin), "run", str(ss)], text=True, capture_output=True, check=True)
    subprocess.run([str(spade_bin), "compile", str(ss), "-o", str(ssbc)], text=True, capture_output=True, check=True)
    p_bc = subprocess.run([str(spade_bin), "run", str(ssbc)], text=True, capture_output=True, check=True)
    return parse_bench_output(p_ss.stdout, expected_csv), parse_bench_output(p_bc.stdout, expected_csv)'''
    new = '''    p_ss = subprocess.run([str(spade_bin), "run", str(ss)], text=True, capture_output=True, check=True)
    subprocess.run([str(spade_bin), "compile", str(ss), "-o", str(ssbc)], text=True, capture_output=True, check=True)
    p_bc = subprocess.run([str(spade_bin), "run", str(ssbc)], text=True, capture_output=True, check=True)
    aot_exe = tdir / ("bench_aot.exe" if os.name == "nt" else "bench_aot")
    subprocess.run([str(spade_bin), "build", str(ss), "-o", str(aot_exe)], text=True, capture_output=True, check=True)
    p_aot = subprocess.run([str(aot_exe)], text=True, capture_output=True, check=True)
    return parse_bench_output(p_ss.stdout, expected_csv), parse_bench_output(p_bc.stdout, expected_csv), parse_bench_output(p_aot.stdout, expected_csv)'''
    txt = txt.replace(old, new, 1)
    txt = txt.replace(
        "-> tuple[dict[str, float], dict[str, float]]:",
        "-> tuple[dict[str, float], dict[str, float], dict[str, float]]:",
        1,
    )
    txt = txt.replace(
        '''        ss_res, ssbc_res = bench_spadescript(spade_bin, data, expected_csv, tdir)
        results.append(("SpadeScript (.ssbc)", ssbc_res))
        results.append(("SpadeScript (.ss)", ss_res))''',
        '''        ss_res, ssbc_res, aot_res = bench_spadescript(spade_bin, data, expected_csv, tdir)
        results.append(("SpadeScript (Native)", aot_res))
        results.append(("SpadeScript (.ssbc)", ssbc_res))
        results.append(("SpadeScript (.ss)", ss_res))''',
        1,
    )
    compile(txt, str(bp), "exec")
    bp.write_text(txt, encoding="utf-8")


def main() -> int:
    # Step 1: Ensure CPython-style VM upgrade is applied first if not already active
    b_txt = (ROOT / "src" / "bytecode.rs").read_text(encoding="utf-8")
    if 'b"SSBC\\x02"' not in b_txt:
        cpy = ROOT / "ApplyCPythonStyleVM.py"
        if not cpy.is_file():
            raise RuntimeError("ApplyCPythonStyleVM.py not found and SSBC\\x02 not yet applied.")
        print("[Step 1/2] Applying CPython-style VM optimization first...")
        subprocess.run([sys.executable, str(cpy)], cwd=ROOT, check=True)

    backup()
    try:
        print("[Step 2/2] Adding Standalone AOT Native Compiler (`codegen_c.rs`) & Editor Tooling (`check`/`tokens --json`)...")
        (ROOT / "src" / "codegen_c.rs").write_text(CODEGEN_C_RS.lstrip("\n"), encoding="utf-8")
        (ROOT / "src" / "lib.rs").write_text(LIB_RS.lstrip("\n"), encoding="utf-8")
        (ROOT / "src" / "main.rs").write_text(MAIN_RS.lstrip("\n"), encoding="utf-8")

        tp = ROOT / "tests" / "spadescript_tests.rs"
        ttxt = tp.read_text(encoding="utf-8")
        if "fn test_aot_native_build_and_run" not in ttxt:
            tp.write_text(ttxt.rstrip() + "\n" + AOT_TEST_ADDITION.lstrip("\n"), encoding="utf-8")

        patch_bench_sort_compare()

        res = subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        if res.returncode != 0:
            raise RuntimeError(f"RunAllSSV_1.py exited with {res.returncode}")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Unified upgrade failed: {exc}\nRolling back...", file=sys.stderr)
        restore()
        subprocess.run([sys.executable, str(ROOT / "RunAllSSV_1.py")], cwd=ROOT)
        return 1


if __name__ == "__main__":
    sys.exit(main())
