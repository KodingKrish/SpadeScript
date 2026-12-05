#!/usr/bin/env python3
"""
patch_gamedev_3fixes.py — Applies all 3 Game-Dev Production Upgrades in one pass:
  1. Native AOT Scratch Arena + Unboxed int64_t Local Inference (src/codegen_c.rs)
  2. libspadescript C-ABI FFI + include/spadescript.h + cdylib/staticlib (Cargo.toml, src/ffi.rs)
  3. Fast VM ListData::Ints(Vec<i64>) + Inline Frame-Switch Loop (src/vm.rs)

Designed to run from ~/SpadeScript/archive/patches/ with automatic backup & rollback.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def find_root() -> Path:
    cur = Path(__file__).resolve().parent
    for cand in (cur, *cur.parents):
        if (cand / "Cargo.toml").is_file() and (cand / "src" / "vm.rs").is_file():
            return cand
    raise RuntimeError("Could not locate SpadeScript root (Cargo.toml + src/vm.rs)")


ROOT = find_root()
BACKUP = ROOT / ".upgrade_backup_gamedev3"


def cargo_env() -> dict[str, str]:
    env = os.environ.copy()
    cargo_bin = Path.home() / ".cargo" / "bin"
    sep = ";" if os.name == "nt" else ":"
    if cargo_bin.exists():
        env["PATH"] = f"{cargo_bin}{sep}{env.get('PATH', '')}"
    return env


def backup() -> None:
    if BACKUP.exists():
        shutil.rmtree(BACKUP)
    BACKUP.mkdir(parents=True)
    for rel in ("Cargo.toml", "src", "tests"):
        s, d = ROOT / rel, BACKUP / rel
        if s.is_dir():
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)


def restore() -> None:
    for rel in ("Cargo.toml", "src", "tests"):
        s, d = BACKUP / rel, ROOT / rel
        if d.is_dir():
            shutil.rmtree(d)
        elif d.is_file():
            d.unlink()
        if s.is_dir():
            shutil.copytree(s, d)
        elif s.is_file():
            shutil.copy2(s, d)


# ---------------------------------------------------------------------------
# FIX 1: AOT Scratch Arena + Unboxed int64_t Local Fast Path (src/codegen_c.rs)
# ---------------------------------------------------------------------------
CODEGEN_C_RS = r"""use crate::ast::*;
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

#ifdef __TINYC__
#define __builtin_expect(x, v) (x)
#endif

#ifdef _WIN32
#include <windows.h>
static double ss_now_sec(void) {
    LARGE_INTEGER freq, cnt;
    QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&cnt);
    return (double)cnt.QuadPart / (double)freq.QuadPart;
}
#else
static double ss_now_sec(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec * 1e-9;
}
#endif

// Per-frame / scratch bump arena for strings & short-lived temporaries
#define SS_ARENA_CHUNK (1024 * 1024)
typedef struct SSArenaChunk {
    struct SSArenaChunk *next;
    size_t used;
    size_t cap;
    uint8_t data[];
} SSArenaChunk;

static SSArenaChunk *ss_arena_head = NULL;
static SSArenaChunk *ss_arena_cur = NULL;

static void *ss_arena_alloc(size_t sz) {
    sz = (sz + 7) & ~(size_t)7;
    if (!ss_arena_cur || ss_arena_cur->used + sz > ss_arena_cur->cap) {
        if (ss_arena_cur && ss_arena_cur->next && ss_arena_cur->next->cap >= sz) {
            ss_arena_cur = ss_arena_cur->next;
            ss_arena_cur->used = 0;
        } else {
            size_t cap = sz > SS_ARENA_CHUNK ? sz : SS_ARENA_CHUNK;
            SSArenaChunk *c = (SSArenaChunk *)malloc(sizeof(SSArenaChunk) + cap);
            c->next = NULL; c->used = 0; c->cap = cap;
            if (ss_arena_cur) { c->next = ss_arena_cur->next; ss_arena_cur->next = c; }
            else { ss_arena_head = c; }
            ss_arena_cur = c;
        }
    }
    void *ptr = ss_arena_cur->data + ss_arena_cur->used;
    ss_arena_cur->used += sz;
    return ptr;
}

static void ss_arena_reset(void) {
    for (SSArenaChunk *c = ss_arena_head; c; c = c->next) c->used = 0;
    ss_arena_cur = ss_arena_head;
}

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
    char *copy = (char *)ss_arena_alloc(n + 1);
    memcpy(copy, s, n + 1);
    return ss_str_take(copy);
}

static SSList *ss_list_new_cap(size_t cap) {
    SSList *l = (SSList *)malloc(sizeof(SSList));
    l->len = 0; l->cap = cap > 16 ? cap : 16;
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
        case SS_STR: return v.as.s;
        case SS_BOOL: return ss_str(v.as.b ? "True" : "False").as.s;
        case SS_NULL: return ss_str("null").as.s;
        case SS_RAW: snprintf(buf, sizeof(buf), "raw(%zu bytes)", v.as.raw->len); return ss_str(buf).as.s;
        case SS_LIST: {
            size_t cap = 64, len = 1; char *tmp = (char *)malloc(cap); tmp[0] = '[';
            for (size_t i = 0; i < v.as.list->len; i++) {
                if (i > 0) { if (len + 3 >= cap) { cap *= 2; tmp = (char *)realloc(tmp, cap); } tmp[len++] = ','; tmp[len++] = ' '; }
                SSVal item = v.as.list->items[i];
                char *sub = ss_to_cstr(item);
                size_t sl = strlen(sub);
                while (len + sl + 8 >= cap) { cap *= 2; tmp = (char *)realloc(tmp, cap); }
                if (item.tag == SS_STR) tmp[len++] = '"';
                memcpy(tmp + len, sub, sl); len += sl;
                if (item.tag == SS_STR) tmp[len++] = '"';
            }
            tmp[len++] = ']'; tmp[len] = '\0';
            char *out = (char *)ss_arena_alloc(len + 1);
            memcpy(out, tmp, len + 1);
            free(tmp);
            return out;
        }
        case SS_DIC: return ss_str("<dic>").as.s;
        case SS_OBJ: return ss_str("<object>").as.s;
        default: return ss_str("null").as.s;
    }
}

static inline int64_t ss_div_i(int64_t a, int64_t b) { if (b == 0) ss_throw("Division by zero"); return a / b; }
static inline int64_t ss_mod_i(int64_t a, int64_t b) { if (b == 0) ss_throw("Modulo by zero"); return a % b; }

static inline SSVal ss_add(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_int(a.as.i + b.as.i);
    if (a.tag == SS_FLOAT && b.tag == SS_FLOAT) return ss_float(a.as.f + b.as.f);
    if (a.tag == SS_INT && b.tag == SS_FLOAT) return ss_float((double)a.as.i + b.as.f);
    if (a.tag == SS_FLOAT && b.tag == SS_INT) return ss_float(a.as.f + (double)b.as.i);
    if (a.tag == SS_STR || b.tag == SS_STR) {
        char *sa = ss_to_cstr(a), *sb = ss_to_cstr(b);
        size_t la = strlen(sa), lb = strlen(sb);
        char *out = (char *)ss_arena_alloc(la + lb + 1);
        memcpy(out, sa, la); memcpy(out + la, sb, lb + 1);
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
static inline bool ss_cond_lt(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i < b.as.i) : ss_truthy(ss_lt(a, b)); }
static inline bool ss_cond_gt(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i > b.as.i) : ss_truthy(ss_gt(a, b)); }
static inline bool ss_cond_lte(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i <= b.as.i) : ss_truthy(ss_lte(a, b)); }
static inline bool ss_cond_gte(SSVal a, SSVal b) { return __builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1) ? (a.as.i >= b.as.i) : ss_truthy(ss_gte(a, b)); }
static inline bool ss_cond_eq(SSVal a, SSVal b) { return ss_eq_bool(a, b); }
static inline bool ss_cond_neq(SSVal a, SSVal b) { return !ss_eq_bool(a, b); }
static inline void ss_inc(SSVal *v, int64_t d) { if (__builtin_expect(v->tag == SS_INT, 1)) v->as.i += d; else *v = ss_add(*v, ss_int(d)); }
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
    if (obj.tag == SS_DIC) return ss_dic_get(obj.as.dic, ss_to_cstr(idx));
    if (obj.tag == SS_STR && idx.tag == SS_INT) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= strlen(obj.as.s)) ss_throw("String index out of bounds");
        char b[2] = { obj.as.s[i], '\0' };
        return ss_str(b);
    }
    ss_throw("Value not indexable"); return ss_null();
}

static inline SSVal ss_index_i(SSVal obj, int64_t i) {
    if (__builtin_expect(obj.tag == SS_LIST, 1)) {
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        return obj.as.list->items[i];
    }
    return ss_index(obj, ss_int(i));
}

static inline void ss_set_index(SSVal obj, SSVal idx, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        int64_t i = idx.as.i;
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        obj.as.list->items[i] = val;
        return;
    }
    if (obj.tag == SS_DIC) { ss_dic_set(obj.as.dic, ss_to_cstr(idx), val); return; }
    ss_throw("Cannot index-assign value");
}

static inline void ss_set_index_i(SSVal obj, int64_t i, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST, 1)) {
        if (i < 0 || (size_t)i >= obj.as.list->len) ss_throw("List index out of bounds");
        obj.as.list->items[i] = val;
        return;
    }
    ss_set_index(obj, ss_int(i), val);
}

static SSVal ss_write(SSVal v) { puts(ss_to_cstr(v)); return v; }
static inline int64_t ss_len_i(SSVal v) {
    if (v.tag == SS_LIST) return (int64_t)v.as.list->len;
    if (v.tag == SS_STR) return (int64_t)strlen(v.as.s);
    if (v.tag == SS_DIC) return (int64_t)v.as.dic->len;
    if (v.tag == SS_RAW) return (int64_t)v.as.raw->len;
    return 0;
}
static SSVal ss_len(SSVal v) { return ss_int(ss_len_i(v)); }
static SSVal ss_cast_str(SSVal v) { return ss_str_take(ss_to_cstr(v)); }
static int64_t ss_cast_int_i(SSVal v) {
    if (v.tag == SS_INT) return v.as.i;
    if (v.tag == SS_FLOAT) return (int64_t)v.as.f;
    if (v.tag == SS_BOOL) return v.as.b ? 1 : 0;
    if (v.tag == SS_STR) return strtoll(v.as.s, NULL, 10);
    ss_throw("Cannot cast to int"); return 0;
}
static SSVal ss_cast_int(SSVal v) { return ss_int(ss_cast_int_i(v)); }
static SSVal ss_cast_float(SSVal v) {
    if (v.tag == SS_FLOAT) return v;
    if (v.tag == SS_INT) return ss_float((double)v.as.i);
    if (v.tag == SS_STR) return ss_float(strtod(v.as.s, NULL));
    ss_throw("Cannot cast to float"); return ss_float(0.0);
}

static struct { char *id; double start_s; bool active; } ss_timers[64];
static void ss_timer_start(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) {
        if (!ss_timers[i].active || strcmp(ss_timers[i].id, id) == 0) {
            if (!ss_timers[i].active) {
                size_t n = strlen(id); ss_timers[i].id = (char *)malloc(n + 1); memcpy(ss_timers[i].id, id, n + 1);
            }
            ss_timers[i].active = true;
            ss_timers[i].start_s = ss_now_sec();
            return;
        }
    }
}
static SSVal ss_timer_read(SSVal idv) {
    char *id = ss_to_cstr(idv); double now = ss_now_sec();
    for (int i = 0; i < 64; i++) {
        if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) return ss_float(now - ss_timers[i].start_s);
    }
    return ss_float(0.0);
}
static void ss_timer_clear(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) ss_timers[i].active = false;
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
    printf("%s", ss_to_cstr(p)); fflush(stdout);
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
    static NEXT_AOT_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let seq = NEXT_AOT_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let c_tmp = std::env::temp_dir().join(format!("spadescript_aot_{}_{}.c", std::process::id(), seq));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    if !is_tcc {
        cmd.args([
            "-O3",
            "-march=native",
            "-fno-math-errno",
            "-std=c11",
            "-Wno-unused-function",
            "-Wno-unused-variable",
            "-Wno-unused-but-set-variable",
        ]);
    }
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    if !cfg!(windows) {
        cmd.arg("-lm");
    }
    let status = cmd
        .status()
        .map_err(|e| SpadeError::compile(format!("Failed to invoke C compiler '{cc}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("C compiler '{cc}' failed with status {status}"), None));
    }
    Ok(())
}

fn find_c_compiler() -> String {
    if let Ok(cc) = std::env::var("CC") && !cc.is_empty() { return cc; }
    if let Ok(exe) = std::env::current_exe() && let Some(dir) = exe.parent() {
        let tools = dir.join("tools");
        let candidates = [
            tools.join("tcc").join("tcc.exe"),
            tools.join("tcc").join("tcc"),
            tools.join("mingw").join("bin").join("gcc.exe"),
            tools.join("gcc").join("bin").join("gcc.exe"),
            tools.join("gcc"),
        ];
        for c in candidates {
            if c.is_file() { return c.to_string_lossy().into_owned(); }
        }
    }
    if cfg!(windows) { "gcc".to_string() } else { "cc".to_string() }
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
    unboxed_ints: HashSet<String>,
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
            unboxed_ints: HashSet::new(),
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
                if let Ok(exe) = std::env::current_exe() && let Some(exe_dir) = exe.parent() {
                    let lib_dir = exe_dir.join("libraries");
                    let lp = lib_dir.join(module);
                    cands.push(lp.with_extension("ss"));
                    cands.push(lp);
                    let dotted = lib_dir.join(module.replace(".", "/"));
                    cands.push(dotted.with_extension("ss"));
                    cands.push(dotted);
                }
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
                    init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, subfunctions: Vec::new(), label, span });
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

        for d in &fn_decls { self.emit_fn_sig(d, ";")?; }
        for (name, _) in &set_decls { let _ = writeln!(self.out, "static SSVal set_{name}(SSVal _key);"); }
        for (name, _) in &ev_decls { let _ = writeln!(self.out, "static void ev_{name}(void);"); }
        if let Some(ref init) = init_decl { self.emit_fn_sig(init, ";")?; }

        for d in &fn_decls { self.emit_fn_def(d)?; }
        for (name, cases) in &set_decls {
            let _ = writeln!(self.out, "static SSVal set_{name}(SSVal _key) {{");
            self.local_scopes.push(HashSet::new());
            for (expr, body) in cases {
                let ce = self.emit_expr(expr)?;
                let _ = writeln!(self.out, "  if (ss_eq_bool(_key, {ce})) {{");
                self.local_scopes.push(HashSet::new());
                for bs in body { self.emit_stmt(bs, 4)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "    return _key;\n  }}");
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
        if let Some(ref init) = init_decl { self.emit_fn_def(init)?; }

        let _ = writeln!(self.out, "static void ss_top_level(void) {{");
        let _ = writeln!(self.out, "  v_pi = ss_float({:.17});", std::f64::consts::PI);
        let _ = writeln!(self.out, "  v_e = ss_float({:.17});", std::f64::consts::E);
        self.local_scopes.push(self.globals.clone());
        for s in &top_stmts { self.emit_stmt(s, 2)?; }
        self.local_scopes.pop();
        let _ = writeln!(self.out, "}}");

        let _ = writeln!(self.out, "int main(void) {{");
        let _ = writeln!(self.out, "  ss_top_level();");
        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }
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
        let saved_unboxed = std::mem::take(&mut self.unboxed_ints);
        self.unboxed_ints = infer_unboxed_ints(&d.body, &d.params, &self.globals);
        self.local_scopes.push(scope);
        for s in &d.body { self.emit_stmt(s, 2)?; }
        self.local_scopes.pop();
        self.unboxed_ints = saved_unboxed;
        let _ = writeln!(self.out, "  return ss_null();\n}}");
        Ok(())
    }

    fn is_int_expr(&self, expr: &Expr) -> bool {
        is_int_expr_with(expr, &self.unboxed_ints)
    }

    fn emit_int_expr(&mut self, expr: &Expr) -> Result<String, SpadeError> {
        Ok(match expr {
            Expr::Int(v, _) => format!("{v}LL"),
            Expr::TypeDefault(ValueType::Int, _) => "0LL".to_string(),
            Expr::Ident(n, _) if self.unboxed_ints.contains(n) => format!("v_{n}"),
            Expr::Unary { op: UnaryOp::Neg, expr, .. } => format!("(-({}))", self.emit_int_expr(expr)?),
            Expr::Binary { left, op, right, .. } => {
                let l = self.emit_int_expr(left)?;
                let r = self.emit_int_expr(right)?;
                match op {
                    BinaryOp::Add => format!("({l} + {r})"),
                    BinaryOp::Sub => format!("({l} - {r})"),
                    BinaryOp::Mul => format!("({l} * {r})"),
                    BinaryOp::Div => format!("ss_div_i({l}, {r})"),
                    BinaryOp::Mod => format!("ss_mod_i({l}, {r})"),
                    _ => unreachable!(),
                }
            }
            Expr::Cast { expr, target: ValueType::Int, .. } => format!("ss_cast_int_i({})", self.emit_expr(expr)?),
            Expr::BracketCall { callee, args, .. }
                if matches!(callee.as_ref(), Expr::Ident(n, _) if n == "len") && args.len() == 1 =>
            {
                let a0 = match &args[0] { CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.emit_expr(e)? };
                format!("ss_len_i({a0})")
            }
            other => format!("({}).as.i", self.emit_expr(other)?),
        })
    }

    fn emit_cond_bool(&mut self, expr: &Expr) -> Result<String, SpadeError> {
        if let Expr::Binary { left, op, right, .. } = expr {
            if self.is_int_expr(left) && self.is_int_expr(right) {
                let cop = match op {
                    BinaryOp::Lt => Some("<"), BinaryOp::Gt => Some(">"),
                    BinaryOp::Lte => Some("<="), BinaryOp::Gte => Some(">="),
                    BinaryOp::Eq => Some("=="), BinaryOp::Neq => Some("!="),
                    _ => None,
                };
                if let Some(c) = cop {
                    return Ok(format!("({} {c} {})", self.emit_int_expr(left)?, self.emit_int_expr(right)?));
                }
            }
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

    fn is_declared_local(&self, name: &str) -> bool {
        self.local_scopes.iter().rev().any(|s| s.contains(name))
    }

    fn emit_stmt(&mut self, stmt: &Stmt, indent: usize) -> Result<(), SpadeError> {
        let pad = " ".repeat(indent);
        match stmt {
            Stmt::VarDecl { name, forced_type, init, .. } => {
                if self.unboxed_ints.contains(name) {
                    let rhs = match init {
                        Some(e) => self.emit_int_expr(e)?,
                        None => "0LL".to_string(),
                    };
                    if self.is_declared_local(name) {
                        let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                    } else {
                        if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone()); }
                        let _ = writeln!(self.out, "{pad}int64_t v_{name} = {rhs};");
                    }
                    return Ok(());
                }
                let rhs = match init {
                    Some(e) => self.emit_expr(e)?,
                    None => match forced_type {
                        Some(ValueType::Int) => "ss_int(0)".into(),
                        Some(ValueType::Float) => "ss_float(0.0)".into(),
                        Some(ValueType::Bool) => "ss_bool(false)".into(),
                        Some(ValueType::Str) => "ss_str(\"\")".into(),
                        Some(ValueType::List) => "ss_list_val(ss_list_new_cap(16))".into(),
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
            Stmt::Assign { target, value, .. } => match target {
                AssignTarget::Var(name) => {
                    if self.unboxed_ints.contains(name) {
                        if let Expr::Binary { left, op, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                            && ln == name && matches!(op, BinaryOp::Add | BinaryOp::Sub)
                        {
                            let delta = if *op == BinaryOp::Add { *d } else { -*d };
                            let _ = writeln!(self.out, "{pad}v_{name} += {delta}LL;");
                        } else {
                            let rhs = self.emit_int_expr(value)?;
                            let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                        }
                    } else if let Expr::Binary { left, op, right, .. } = value
                        && let (Expr::Ident(ln, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                        && ln == name && matches!(op, BinaryOp::Add | BinaryOp::Sub)
                    {
                        let delta = if *op == BinaryOp::Add { *d } else { -*d };
                        let _ = writeln!(self.out, "{pad}ss_inc(&v_{name}, {delta}LL);");
                    } else {
                        let rhs = self.emit_expr(value)?;
                        let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                    }
                }
                AssignTarget::Index { object, index } => {
                    let rhs = self.emit_expr(value)?;
                    let o = self.emit_expr(object)?;
                    if self.is_int_expr(index) {
                        let idx = self.emit_int_expr(index)?;
                        let _ = writeln!(self.out, "{pad}ss_set_index_i({o}, {idx}, {rhs});");
                    } else {
                        let idx = self.emit_expr(index)?;
                        let _ = writeln!(self.out, "{pad}ss_set_index({o}, {idx}, {rhs});");
                    }
                }
                AssignTarget::Field { object, field } => {
                    let rhs = self.emit_expr(value)?;
                    let o = self.emit_expr(object)?;
                    let _ = writeln!(self.out, "{pad}ss_dic_set({o}.as.dic, {field:?}, {rhs});");
                }
            },
            Stmt::If { branches, else_branch, .. } => {
                for (i, (opt_cond, body)) in branches.iter().enumerate() {
                    let kw = if i == 0 { "if" } else { "else if" };
                    let cond_c = match opt_cond {
                        Some(c) => self.emit_cond_bool(c)?,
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
                let cc = self.emit_cond_bool(cond)?;
                let _ = writeln!(self.out, "{pad}while ({cc}) {{");
                self.local_scopes.push(HashSet::new());
                for s in body { self.emit_stmt(s, indent + 2)?; }
                self.local_scopes.pop();
                let _ = writeln!(self.out, "{pad}}}");
            }
            Stmt::Loop { count, body, .. } => {
                let tid = self.next_tmp();
                let cnt_i = if self.is_int_expr(count) {
                    self.emit_int_expr(count)?
                } else {
                    format!("({}).as.i", self.emit_expr(count)?)
                };
                let _ = writeln!(self.out, "{pad}for (int64_t _lc_{tid} = {cnt_i}; _lc_{tid} > 0; _lc_{tid}--) {{");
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
        if self.is_int_expr(expr) && !matches!(expr, Expr::Int(_, _) | Expr::TypeDefault(_, _)) {
            return Ok(format!("ss_int({})", self.emit_int_expr(expr)?));
        }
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
                ValueType::List => "ss_list_val(ss_list_new_cap(16))".into(),
                ValueType::Dic => "ss_dic_val(ss_dic_new())".into(),
                _ => "ss_null()".into(),
            },
            Expr::Ident(name, _) => {
                if self.unboxed_ints.contains(name) { format!("ss_int(v_{name})") }
                else { format!("v_{name}") }
            }
            Expr::ListLit(items, _) => {
                let tid = self.next_tmp();
                let mut block = format!("({{ SSList *_l{tid} = ss_list_new_cap({}); ", items.len().max(16));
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
                    let _ = write!(block, "ss_dic_set(_d{tid}, ss_to_cstr({kc}), {vc}); ");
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
                        "gc" => return Ok("({ ss_arena_reset(); ss_int(0); })".to_string()),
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
                    if self.is_int_expr(idx_e) {
                        let idx_i = self.emit_int_expr(idx_e)?;
                        return Ok(format!("ss_index_i({obj_c}, {idx_i})"));
                    }
                    let idx_c = self.emit_expr(idx_e)?;
                    return Ok(format!("ss_index({obj_c}, {idx_c})"));
                }
                return Err(SpadeError::compile("Unsupported dynamic call in Native AOT mode; use `spadescript run`", Some(expr.span())));
            }
            _ => return Err(SpadeError::compile("Construct not yet supported in Native AOT mode; use `spadescript run`", Some(expr.span()))),
        })
    }
}

fn is_int_expr_with(expr: &Expr, ints: &HashSet<String>) -> bool {
    match expr {
        Expr::Int(_, _) | Expr::TypeDefault(ValueType::Int, _) => true,
        Expr::Ident(n, _) => ints.contains(n),
        Expr::Unary { op: UnaryOp::Neg, expr, .. } => is_int_expr_with(expr, ints),
        Expr::Binary { left, op: BinaryOp::Add | BinaryOp::Sub | BinaryOp::Mul | BinaryOp::Div | BinaryOp::Mod, right, .. } => {
            is_int_expr_with(left, ints) && is_int_expr_with(right, ints)
        }
        Expr::Cast { target: ValueType::Int, .. } => true,
        Expr::BracketCall { callee, args, .. }
            if matches!(callee.as_ref(), Expr::Ident(n, _) if n == "len") && args.len() == 1 => true,
        _ => false,
    }
}

fn collect_decl_counts(stmts: &[Stmt], decl_counts: &mut HashMap<String, usize>, banned: &mut HashSet<String>) {
    for s in stmts {
        match s {
            Stmt::VarDecl { name, forced_type, label, .. } => {
                *decl_counts.entry(name.clone()).or_insert(0) += 1;
                if label.is_some() || matches!(forced_type, Some(t) if *t != ValueType::Int) {
                    banned.insert(name.clone());
                }
            }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { collect_decl_counts(b, decl_counts, banned); }
                if let Some(eb) = else_branch { collect_decl_counts(eb, decl_counts, banned); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => collect_decl_counts(body, decl_counts, banned),
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                banned.insert(err_var.clone());
                collect_decl_counts(try_body, decl_counts, banned);
                collect_decl_counts(handle_body, decl_counts, banned);
            }
            _ => {}
        }
    }
}

fn check_int_assignments(stmts: &[Stmt], ints: &HashSet<String>, banned: &mut HashSet<String>, changed: &mut bool) {
    for s in stmts {
        match s {
            Stmt::VarDecl { name, forced_type, init, .. } => {
                if banned.contains(name) { continue; }
                let ok_ty = forced_type.is_none() || *forced_type == Some(ValueType::Int);
                let ok_init = match init { Some(e) => is_int_expr_with(e, ints), None => *forced_type == Some(ValueType::Int) };
                if !(ok_ty && ok_init) && ints.contains(name) {
                    banned.insert(name.clone());
                    *changed = true;
                }
            }
            Stmt::Assign { target: AssignTarget::Var(name), value, .. } => {
                if !is_int_expr_with(value, ints) {
                    if banned.insert(name.clone()) { *changed = true; }
                }
            }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { check_int_assignments(b, ints, banned, changed); }
                if let Some(eb) = else_branch { check_int_assignments(eb, ints, banned, changed); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => check_int_assignments(body, ints, banned, changed),
            Stmt::AttemptHandle { try_body, handle_body, .. } => {
                check_int_assignments(try_body, ints, banned, changed);
                check_int_assignments(handle_body, ints, banned, changed);
            }
            _ => {}
        }
    }
}

fn add_candidate_ints(stmts: &[Stmt], ints: &mut HashSet<String>, banned: &HashSet<String>, changed: &mut bool) {
    for s in stmts {
        match s {
            Stmt::VarDecl { name, forced_type, init, .. } => {
                if banned.contains(name) || ints.contains(name) { continue; }
                let ok_ty = forced_type.is_none() || *forced_type == Some(ValueType::Int);
                let ok_init = match init { Some(e) => is_int_expr_with(e, ints), None => *forced_type == Some(ValueType::Int) };
                if ok_ty && ok_init {
                    ints.insert(name.clone());
                    *changed = true;
                }
            }
            Stmt::If { branches, else_branch, .. } => {
                for (_, b) in branches { add_candidate_ints(b, ints, banned, changed); }
                if let Some(eb) = else_branch { add_candidate_ints(eb, ints, banned, changed); }
            }
            Stmt::While { body, .. } | Stmt::Loop { body, .. } => add_candidate_ints(body, ints, banned, changed),
            Stmt::AttemptHandle { try_body, handle_body, .. } => {
                add_candidate_ints(try_body, ints, banned, changed);
                add_candidate_ints(handle_body, ints, banned, changed);
            }
            _ => {}
        }
    }
}

fn infer_unboxed_ints(body: &[Stmt], params: &[ParamSpec], globals: &HashSet<String>) -> HashSet<String> {
    let mut decl_counts = HashMap::new();
    let mut banned: HashSet<String> = globals.clone();
    for p in params {
        let pn = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
        banned.insert(pn.clone());
    }
    collect_decl_counts(body, &mut decl_counts, &mut banned);
    for (name, count) in decl_counts {
        if count != 1 { banned.insert(name); }
    }

    let mut ints = HashSet::new();
    for _ in 0..8 {
        let mut changed = false;
        add_candidate_ints(body, &mut ints, &banned, &mut changed);
        check_int_assignments(body, &ints, &mut banned, &mut changed);
        for b in &banned {
            if ints.remove(b) { changed = true; }
        }
        if !changed { break; }
    }
    ints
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


# ---------------------------------------------------------------------------
# FIX 2: C-ABI FFI Module (src/ffi.rs) + C Header (include/spadescript.h)
# ---------------------------------------------------------------------------
FFI_RS = r"""use crate::bytecode::CompiledModule;
use crate::compile_source;
use crate::vm::{HostIo, Value, Vm};
use std::ffi::{CStr, CString, c_char, c_void};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::PathBuf;
use std::ptr;
use std::rc::Rc;

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct SpadeHostCallbacks {
    pub user_data: *mut c_void,
    pub write_line: Option<extern "C" fn(user_data: *mut c_void, text: *const c_char)>,
    pub query_key: Option<extern "C" fn(user_data: *mut c_void, key: *const c_char, query: *const c_char) -> bool>,
    pub query_mouse: Option<extern "C" fn(user_data: *mut c_void, axis: *const c_char) -> i64>,
}

struct FfiHostIo {
    cb: SpadeHostCallbacks,
}

impl HostIo for FfiHostIo {
    fn write_line(&mut self, text: &str) {
        if let Some(f) = self.cb.write_line
            && let Ok(cs) = CString::new(text)
        {
            f(self.cb.user_data, cs.as_ptr());
            return;
        }
        println!("{text}");
    }

    fn read_line(&mut self, _prompt: &str) -> Result<String, crate::span::SpadeError> {
        Ok(String::new())
    }

    fn pause(&mut self) {}

    fn query_key(&self, key: &str, query: &str) -> bool {
        if let Some(f) = self.cb.query_key
            && let (Ok(ck), Ok(cq)) = (CString::new(key), CString::new(query))
        {
            return f(self.cb.user_data, ck.as_ptr(), cq.as_ptr());
        }
        false
    }

    fn query_mouse(&self, axis: &str) -> i64 {
        if let Some(f) = self.cb.query_mouse
            && let Ok(ca) = CString::new(axis)
        {
            return f(self.cb.user_data, ca.as_ptr());
        }
        0
    }
}

pub struct SpadeVmHandle {
    vm: Vm<'static, FfiHostIo>,
    last_error: CString,
}

impl SpadeVmHandle {
    fn set_err(&mut self, msg: &str) {
        self.last_error = CString::new(msg.replace('\0', "")).unwrap_or_default();
    }
    fn clear_err(&mut self) {
        self.last_error = CString::default();
    }
}

unsafe fn cstr_to_string(ptr: *const c_char) -> Option<String> {
    if ptr.is_null() {
        return None;
    }
    unsafe { CStr::from_ptr(ptr) }.to_str().ok().map(|s| s.to_string())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_new_from_source(src: *const c_char, base_dir: *const c_char) -> *mut SpadeVmHandle {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src_str) = (unsafe { cstr_to_string(src) }) else {
            return ptr::null_mut();
        };
        let dir = unsafe { cstr_to_string(base_dir) }.map(PathBuf::from);
        let Ok(module) = compile_source(&src_str) else {
            return ptr::null_mut();
        };
        let host = FfiHostIo { cb: SpadeHostCallbacks::default() };
        let vm = Vm::new_owned(module, host, dir);
        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_new_from_bytecode(bytes: *const u8, len: usize, base_dir: *const c_char) -> *mut SpadeVmHandle {
    catch_unwind(AssertUnwindSafe(|| {
        if bytes.is_null() || len == 0 {
            return ptr::null_mut();
        }
        let slice = unsafe { std::slice::from_raw_parts(bytes, len) };
        let dir = unsafe { cstr_to_string(base_dir) }.map(PathBuf::from);
        let Ok(module) = CompiledModule::from_bytes(slice) else {
            return ptr::null_mut();
        };
        let host = FfiHostIo { cb: SpadeHostCallbacks::default() };
        let vm = Vm::new_owned(module, host, dir);
        Box::into_raw(Box::new(SpadeVmHandle { vm, last_error: CString::default() }))
    }))
    .unwrap_or(ptr::null_mut())
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_callbacks(vm: *mut SpadeVmHandle, cb: SpadeHostCallbacks) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if let Some(h) = unsafe { vm.as_mut() } {
            h.vm.host_mut().cb = cb;
        }
    }));
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_run_init(vm: *mut SpadeVmHandle) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        h.clear_err();
        match h.vm.init_program() {
            Ok(()) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_0(vm: *mut SpadeVmHandle, fn_name: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, Vec::new()) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_i64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: i64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, vec![Value::Int(arg)]) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_call_f64(vm: *mut SpadeVmHandle, fn_name: *const c_char, arg: f64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(fn_name) }) else { return -1; };
        h.clear_err();
        match h.vm.call_by_name(&name, vec![Value::Float(arg)]) {
            Ok(_) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_fire_event(vm: *mut SpadeVmHandle, event_name: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(name) = (unsafe { cstr_to_string(event_name) }) else { return -1; };
        h.clear_err();
        match h.vm.trigger_event(&name) {
            Ok(()) => 0,
            Err(e) => { h.set_err(&e.to_string()); 1 }
        }
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_i64(vm: *mut SpadeVmHandle, name: *const c_char, val: i64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        h.vm.set_global_value(&n, Value::Int(val));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_f64(vm: *mut SpadeVmHandle, name: *const c_char, val: f64) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        h.vm.set_global_value(&n, Value::Float(val));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_set_global_str(vm: *mut SpadeVmHandle, name: *const c_char, val: *const c_char) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_mut() }) else { return -1; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return -1; };
        let s = unsafe { cstr_to_string(val) }.unwrap_or_default();
        h.vm.set_global_value(&n, Value::Str(Rc::new(s)));
        0
    }))
    .unwrap_or(-2)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_get_global_i64(vm: *const SpadeVmHandle, name: *const c_char, default_val: i64) -> i64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_ref() }) else { return default_val; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return default_val; };
        match h.vm.get_global_value(&n) {
            Some(Value::Int(i)) => i,
            Some(Value::Float(f)) => f as i64,
            Some(Value::Bool(b)) => i64::from(b),
            _ => default_val,
        }
    }))
    .unwrap_or(default_val)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_get_global_f64(vm: *const SpadeVmHandle, name: *const c_char, default_val: f64) -> f64 {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { vm.as_ref() }) else { return default_val; };
        let Some(n) = (unsafe { cstr_to_string(name) }) else { return default_val; };
        match h.vm.get_global_value(&n) {
            Some(Value::Float(f)) => f,
            Some(Value::Int(i)) => i as f64,
            _ => default_val,
        }
    }))
    .unwrap_or(default_val)
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_last_error(vm: *const SpadeVmHandle) -> *const c_char {
    if vm.is_null() {
        return ptr::null();
    }
    unsafe { (*vm).last_error.as_ptr() }
}

#[unsafe(no_mangle)]
pub extern "C" fn ss_vm_free(vm: *mut SpadeVmHandle) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !vm.is_null() {
            unsafe { drop(Box::from_raw(vm)); }
        }
    }));
}
"""

SPADESCRIPT_H = r"""#ifndef SPADESCRIPT_H
#define SPADESCRIPT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct SpadeVmHandle SpadeVmHandle;

typedef struct SpadeHostCallbacks {
    void *user_data;
    void (*write_line)(void *user_data, const char *text);
    bool (*query_key)(void *user_data, const char *key, const char *query);
    int64_t (*query_mouse)(void *user_data, const char *axis);
} SpadeHostCallbacks;

SpadeVmHandle *ss_vm_new_from_source(const char *src, const char *base_dir);
SpadeVmHandle *ss_vm_new_from_bytecode(const uint8_t *bytes, size_t len, const char *base_dir);
void ss_vm_set_callbacks(SpadeVmHandle *vm, SpadeHostCallbacks cb);

/* Returns 0 on success, >0 on script error (see ss_vm_last_error), <0 on invalid handle */
int32_t ss_vm_run_init(SpadeVmHandle *vm);
int32_t ss_vm_call_0(SpadeVmHandle *vm, const char *fn_name);
int32_t ss_vm_call_i64(SpadeVmHandle *vm, const char *fn_name, int64_t arg);
int32_t ss_vm_call_f64(SpadeVmHandle *vm, const char *fn_name, double arg);
int32_t ss_vm_fire_event(SpadeVmHandle *vm, const char *event_name);

int32_t ss_vm_set_global_i64(SpadeVmHandle *vm, const char *name, int64_t val);
int32_t ss_vm_set_global_f64(SpadeVmHandle *vm, const char *name, double val);
int32_t ss_vm_set_global_str(SpadeVmHandle *vm, const char *name, const char *val);

int64_t ss_vm_get_global_i64(const SpadeVmHandle *vm, const char *name, int64_t default_val);
double ss_vm_get_global_f64(const SpadeVmHandle *vm, const char *name, double default_val);

const char *ss_vm_last_error(const SpadeVmHandle *vm);
void ss_vm_free(SpadeVmHandle *vm);

#ifdef __cplusplus
}
#endif

#endif /* SPADESCRIPT_H */
"""


def patch_cargo_toml() -> None:
    cp = ROOT / "Cargo.toml"
    txt = cp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "crate-type" not in txt:
        txt = txt.replace(
            '[lib]\nname = "spadescript"\npath = "src/lib.rs"',
            '[lib]\nname = "spadescript"\npath = "src/lib.rs"\ncrate-type = ["rlib", "cdylib", "staticlib"]',
            1,
        )
        cp.write_text(txt, encoding="utf-8")
        print("  [ok]   Cargo.toml: added crate-type = [rlib, cdylib, staticlib]")


def patch_lib_rs() -> None:
    lp = ROOT / "src" / "lib.rs"
    txt = lp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "pub mod ffi;" not in txt:
        txt = txt.replace("pub mod compiler;", "pub mod compiler;\npub mod ffi;", 1)
        lp.write_text(txt, encoding="utf-8")
        print("  [ok]   src/lib.rs: exported pub mod ffi")


# ---------------------------------------------------------------------------
# FIX 3 + HostRef/Persistent VM API in src/vm.rs (ListData::Ints fast path)
# ---------------------------------------------------------------------------
def patch_vm_rs() -> None:
    vp = ROOT / "src" / "vm.rs"
    txt = vp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "pub enum ListData" in txt:
        print("  [skip] src/vm.rs already has ListData & HostRef")
        return

    list_data_code = """
#[derive(Debug, Clone)]
pub enum ListData {
    Ints(Vec<i64>),
    Mixed(Vec<Value>),
}

impl ListData {
    pub fn from_values(items: Vec<Value>) -> Self {
        if items.iter().all(|v| matches!(v, Value::Int(_))) {
            let mut ints = Vec::with_capacity(items.len());
            for v in items {
                if let Value::Int(x) = v { ints.push(x); }
            }
            ListData::Ints(ints)
        } else {
            ListData::Mixed(items)
        }
    }

    #[inline]
    pub fn len(&self) -> usize {
        match self { ListData::Ints(v) => v.len(), ListData::Mixed(v) => v.len() }
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[inline]
    pub fn get_checked(&self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                Ok(Value::Int(v[idx as usize]))
            }
            ListData::Mixed(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                Ok(v[idx as usize].clone())
            }
        }
    }

    #[inline]
    pub fn set_checked(&mut self, idx: i64, val: Value) -> Result<(), SpadeError> {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                v[idx as usize] = x;
                Ok(())
            }
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                this.set_checked(idx, non_int)
            }
            (ListData::Mixed(v), val) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                }
                v[idx as usize] = val;
                Ok(())
            }
        }
    }

    #[inline]
    pub fn push(&mut self, val: Value) {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => v.push(x),
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                if let ListData::Mixed(v) = this { v.push(non_int); }
            }
            (ListData::Mixed(v), val) => v.push(val),
        }
    }

    pub fn pop(&mut self) -> Option<Value> {
        match self {
            ListData::Ints(v) => v.pop().map(Value::Int),
            ListData::Mixed(v) => v.pop(),
        }
    }

    pub fn remove_checked(&mut self, idx: i64) -> Result<Value, SpadeError> {
        match self {
            ListData::Ints(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime("List remove out of bounds"));
                }
                Ok(Value::Int(v.remove(idx as usize)))
            }
            ListData::Mixed(v) => {
                if idx < 0 || (idx as usize) >= v.len() {
                    return Err(SpadeError::runtime("List remove out of bounds"));
                }
                Ok(v.remove(idx as usize))
            }
        }
    }

    pub fn clear(&mut self) {
        match self {
            ListData::Ints(v) => v.clear(),
            ListData::Mixed(v) => v.clear(),
        }
    }

    pub fn sort(&mut self) {
        match self {
            ListData::Ints(v) => v.sort_unstable(),
            ListData::Mixed(v) => v.sort_by(cmp_values_for_sort),
        }
    }

    pub fn find_pos_eq(&self, val: &Value) -> Option<usize> {
        match self {
            ListData::Ints(v) => v.iter().position(|&x| Value::Int(x).spade_eq(val)),
            ListData::Mixed(v) => v.iter().position(|x| x.spade_eq(val)),
        }
    }

    pub fn slice_cloned(&self, skip_n: usize, take_n: usize) -> Vec<Value> {
        match self {
            ListData::Ints(v) => v.iter().skip(skip_n).take(take_n).map(|&x| Value::Int(x)).collect(),
            ListData::Mixed(v) => v.iter().skip(skip_n).take(take_n).cloned().collect(),
        }
    }

    pub fn to_vec_cloned(&self) -> Vec<Value> {
        match self {
            ListData::Ints(v) => v.iter().map(|&x| Value::Int(x)).collect(),
            ListData::Mixed(v) => v.clone(),
        }
    }

    #[inline]
    pub fn get_raw(&self, idx: usize) -> Value {
        match self {
            ListData::Ints(v) => Value::Int(v[idx]),
            ListData::Mixed(v) => v[idx].clone(),
        }
    }

    pub fn insert_at(&mut self, idx: usize, val: Value) {
        match (self, val) {
            (ListData::Ints(v), Value::Int(x)) => v.insert(idx, x),
            (this @ ListData::Ints(_), non_int) => {
                this.promote_to_mixed();
                if let ListData::Mixed(v) = this { v.insert(idx, non_int); }
            }
            (ListData::Mixed(v), val) => v.insert(idx, val),
        }
    }

    pub fn remove_raw(&mut self, idx: usize) -> Value {
        match self {
            ListData::Ints(v) => Value::Int(v.remove(idx)),
            ListData::Mixed(v) => v.remove(idx),
        }
    }

    pub fn remove_eq(&mut self, val: &Value) -> Option<Value> {
        if let Some(pos) = self.find_pos_eq(val) {
            Some(self.remove_raw(pos))
        } else {
            None
        }
    }

    pub fn as_mixed_mut(&mut self) -> &mut Vec<Value> {
        self.promote_to_mixed();
        match self {
            ListData::Mixed(v) => v,
            ListData::Ints(_) => unreachable!(),
        }
    }

    fn promote_to_mixed(&mut self) {
        if let ListData::Ints(ints) = self {
            let mixed: Vec<Value> = ints.iter().map(|&x| Value::Int(x)).collect();
            *self = ListData::Mixed(mixed);
        }
    }
}

pub enum HostRef<'a, H: HostIo> {
    Borrowed(&'a mut H),
    Owned(H),
}

impl<'a, H: HostIo> HostRef<'a, H> {
    #[inline]
    pub fn get(&self) -> &H {
        match self { HostRef::Borrowed(h) => h, HostRef::Owned(h) => h }
    }
    #[inline]
    pub fn get_mut(&mut self) -> &mut H {
        match self { HostRef::Borrowed(h) => h, HostRef::Owned(h) => h }
    }
}
"""

    def sub(old: str, new: str, label: str) -> None:
        nonlocal txt
        if new in txt:
            return
        if old not in txt:
            raise RuntimeError(f"Missing anchor in src/vm.rs: {label}")
        txt = txt.replace(old, new, 1)

    sub("const MAX_CALL_DEPTH: usize = 1024;", "const MAX_CALL_DEPTH: usize = 1024;\n" + list_data_code, "vm_listdata_decl")

    # 1) GcHeap lists type & alloc_list
    sub("    lists: Vec<Weak<RefCell<Vec<Value>>>>,", "    lists: Vec<Weak<RefCell<ListData>>>,", "gc_lists_field")
    sub(
        """    fn alloc_list(&mut self, items: Vec<Value>) -> Value {
        let rc = Rc::new(RefCell::new(items));""",
        """    fn alloc_list(&mut self, items: Vec<Value>) -> Value {
        let rc = Rc::new(RefCell::new(ListData::from_values(items)));""",
        "gc_alloc_list",
    )

    # 2) mark_value, SendValue, Value::List
    sub(
        """        Value::List(l) => {
            let ptr = Rc::as_ptr(l) as usize;
            if marked.insert(ptr) { for item in l.borrow().iter() { mark_value(item, marked); } }
        }""",
        """        Value::List(l) => {
            let ptr = Rc::as_ptr(l) as usize;
            if marked.insert(ptr)
                && let ListData::Mixed(items) = &*l.borrow()
            {
                for item in items.iter() { mark_value(item, marked); }
            }
        }""",
        "mark_list",
    )
    sub(
        "SendValue::List(v) => Value::List(Rc::new(RefCell::new(v.into_iter().map(SendValue::into_value).collect()))),",
        "SendValue::List(v) => Value::List(Rc::new(RefCell::new(ListData::from_values(v.into_iter().map(SendValue::into_value).collect())))),",
        "send_into_list",
    )
    sub("    List(Rc<RefCell<Vec<Value>>>), Dic(", "    List(Rc<RefCell<ListData>>), Dic(", "value_list_field")
    sub(
        """            Value::List(items) => {
                let ptr = Rc::as_ptr(items) as usize;
                if !vis.insert(ptr) { return "[...]".into(); }
                let p: Vec<String> = items.borrow().iter().map(|v| match v { Value::Str(s) => format!("{:?}", s.as_str()), o => o.to_spade_string_vis(vis) }).collect();
                vis.remove(&ptr);
                format!("[{}]", p.join(", "))
            }""",
        """            Value::List(items) => {
                let ptr = Rc::as_ptr(items) as usize;
                if !vis.insert(ptr) { return "[...]".into(); }
                let p: Vec<String> = match &*items.borrow() {
                    ListData::Ints(v) => v.iter().map(|x| x.to_string()).collect(),
                    ListData::Mixed(v) => v.iter().map(|val| match val { Value::Str(s) => format!("{:?}", s.as_str()), o => o.to_spade_string_vis(vis) }).collect(),
                };
                vis.remove(&ptr);
                format!("[{}]", p.join(", "))
            }""",
        "to_str_list",
    )
    sub(
        """            (Value::List(a), Value::List(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let (ab, bb) = (a.borrow(), b.borrow());
                let eq = ab.len() == bb.len() && ab.iter().zip(bb.iter()).all(|(x, y)| x.spade_eq_vis(y, vis));
                vis.remove(&pair);
                eq
            }""",
        """            (Value::List(a), Value::List(b)) => {
                let pair = (Rc::as_ptr(a) as usize, Rc::as_ptr(b) as usize);
                if pair.0 == pair.1 { return true; }
                if !vis.insert(pair) { return true; }
                let eq = match (&*a.borrow(), &*b.borrow()) {
                    (ListData::Ints(x), ListData::Ints(y)) => x == y,
                    (ListData::Mixed(x), ListData::Mixed(y)) => x.len() == y.len() && x.iter().zip(y.iter()).all(|(l, r)| l.spade_eq_vis(r, vis)),
                    (x, y) => x.len() == y.len() && (0..x.len()).all(|i| match (x.get_checked(i as i64), y.get_checked(i as i64)) {
                        (Ok(lx), Ok(ly)) => lx.spade_eq_vis(&ly, vis),
                        _ => false,
                    }),
                };
                vis.remove(&pair);
                eq
            }""",
        "eq_list",
    )
    sub(
        """            Value::List(l) => {
                let ptr = Rc::as_ptr(l) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic list across branch thread")); }
                let out = l.borrow().iter().map(|v| v.to_send_vis(vis)).collect::<Result<Vec<_>, _>>()?;
                vis.remove(&ptr);
                SendValue::List(out)
            }""",
        """            Value::List(l) => {
                let ptr = Rc::as_ptr(l) as usize;
                if !vis.insert(ptr) { return Err(SpadeError::runtime("Cannot send cyclic list across branch thread")); }
                let out = match &*l.borrow() {
                    ListData::Ints(v) => v.iter().map(|&x| SendValue::Int(x)).collect(),
                    ListData::Mixed(v) => v.iter().map(|x| x.to_send_vis(vis)).collect::<Result<Vec<_>, _>>()?,
                };
                vis.remove(&ptr);
                SendValue::List(out)
            }""",
        "to_send_list",
    )

    # 3) Vm.host -> HostRef + new_owned + persistent API
    sub("module: Arc<CompiledModule>, host: &'a mut H,", "module: Arc<CompiledModule>, host: HostRef<'a, H>,", "vm_host_field")
    sub(
        """    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self::from_shared(Arc::new(module), host, base_dir, HashSet::new())
    }

    fn from_shared(module: Arc<CompiledModule>, host: &'a mut H, base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>) -> Self {
        Self {
            module, host,""",
        """    pub fn new(module: CompiledModule, host: &'a mut H, base_dir: Option<PathBuf>) -> Self {
        Self::from_shared(Arc::new(module), HostRef::Borrowed(host), base_dir, HashSet::new())
    }

    pub fn new_owned(module: CompiledModule, host: H, base_dir: Option<PathBuf>) -> Vm<'static, H> {
        Vm::from_shared(Arc::new(module), HostRef::Owned(host), base_dir, HashSet::new())
    }

    pub fn host_mut(&mut self) -> &mut H { self.host.get_mut() }

    pub fn init_program(&mut self) -> Result<(), SpadeError> { self.run() }

    pub fn call_by_name(&mut self, name: &str, args: Vec<Value>) -> Result<Value, SpadeError> {
        let callee = self.resolve_var(name)?;
        let target_depth = self.frames.len();
        self.invoke_value(callee, args, Vec::new())?;
        if self.frames.len() > target_depth {
            self.run_until_depth(target_depth)?;
        }
        Ok(self.stack.pop().unwrap_or(Value::Null))
    }

    pub fn trigger_event(&mut self, name: &str) -> Result<(), SpadeError> {
        let Value::Event(ev_idx) = self.resolve_var(name)? else {
            return Err(SpadeError::runtime(format!("'{name}' is not an event")));
        };
        self.invoke_event(ev_idx)
    }

    pub fn set_global_value(&mut self, name: &str, value: Value) {
        if let Some(slot) = self.public_vars.get_mut(name) { slot.value = value; return; }
        if let Some(slot) = self.global_vars.get_mut(name) { slot.value = value; return; }
        self.public_vars.insert(name.to_string(), VarSlot { value, locked: false, visibility: Visibility::Public, forced_type: None });
    }

    pub fn get_global_value(&self, name: &str) -> Option<Value> {
        self.public_vars.get(name).or_else(|| self.global_vars.get(name)).map(|s| s.value.clone())
    }

    fn from_shared(module: Arc<CompiledModule>, host: HostRef<'a, H>, base_dir: Option<PathBuf>, active_imports: HashSet<PathBuf>) -> Self {
        Self {
            module, host,""",
        "vm_host_methods",
    )

    # Update self.host.* calls inside vm.rs to self.host.get().* / self.host.get_mut().*
    txt = txt.replace("self.host.write_line(", "self.host.get_mut().write_line(")
    txt = txt.replace("self.host.read_line(", "self.host.get_mut().read_line(")
    txt = txt.replace("self.host.pause()", "self.host.get_mut().pause()")
    txt = txt.replace("self.host.query_key(", "self.host.get().query_key(")
    txt = txt.replace("self.host.query_mouse(", "self.host.get().query_mouse(")
    txt = txt.replace(
        "Vm::from_shared(Arc::new(imported_mod), self.host,",
        "Vm::from_shared(Arc::new(imported_mod), HostRef::Borrowed(self.host.get_mut()),",
    )
    txt = txt.replace(
        "Vm::from_shared(shared_mod, &mut host,",
        "Vm::from_shared(shared_mod, HostRef::Borrowed(&mut host),",
    )

    # 4) Update collect_gc dead_lists drop
    sub(
        "for rc in dead_lists { let d = std::mem::take(&mut *rc.borrow_mut()); drop(d); }",
        "for rc in dead_lists { let d = std::mem::replace(&mut *rc.borrow_mut(), ListData::Ints(Vec::new())); drop(d); }",
        "gc_dead_lists",
    )

    # 5) Update List indexing & mutation ops in run_until_depth, invoke_value, invoke_builtin, cast_value, rebase_value
    sub(
        """                                if let (Value::List(list), Value::Int(idx)) = (a, b) {
                                    let l = list.borrow();
                                    if *idx < 0 || (*idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[*idx as usize].clone());
                                    None
                                }""",
        """                                if let (Value::List(list), Value::Int(idx)) = (a, b) {
                                    let val = list.borrow().get_checked(*idx)?;
                                    self.stack.push(val);
                                    None
                                }""",
        "vm_getlocallist",
    )
    sub(
        """                                if let (Value::List(list), Value::Int(base_idx)) = (a, b) {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                    None
                                }""",
        """                                if let (Value::List(list), Value::Int(base_idx)) = (a, b) {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let val = list.borrow().get_checked(idx)?;
                                    self.stack.push(val);
                                    None
                                }""",
        "vm_getlocallist_off",
    )
    sub(
        """                                (Value::List(list), Value::Int(base_idx)) => {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    let mut l = list.borrow_mut();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    l[idx as usize] = val;
                                }""",
        """                                (Value::List(list), Value::Int(base_idx)) => {
                                    let idx = base_idx.checked_add(*delta).ok_or_else(|| SpadeError::runtime("Integer overflow"))?;
                                    list.borrow_mut().set_checked(idx, val)?;
                                }""",
        "vm_setlocallist_off",
    )
    sub(
        """                                (Value::List(list), Value::Int(i)) => {
                                    let mut l = list.borrow_mut();
                                    if i < 0 || (i as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {i} out of bounds"))); }
                                    l[i as usize] = val;
                                }""",
        """                                (Value::List(list), Value::Int(i)) => {
                                    list.borrow_mut().set_checked(i, val)?;
                                }""",
        "vm_setindex",
    )
    sub(
        """                                (Value::List(list), Value::Int(idx)) => {
                                    let l = list.borrow();
                                    if idx < 0 || (idx as usize) >= l.len() {
                                        return Err(SpadeError::runtime(format!("List index {idx} out of bounds")));
                                    }
                                    self.stack.push(l[idx as usize].clone());
                                }""",
        """                                (Value::List(list), Value::Int(idx)) => {
                                    let val = list.borrow().get_checked(idx)?;
                                    self.stack.push(val);
                                }""",
        "vm_call1_list",
    )
    sub(
        """            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?; let l = list.borrow();
                if idx < 0 || (idx as usize) >= l.len() { return Err(SpadeError::runtime(format!("List index {idx} out of bounds"))); }
                self.stack.push(l[idx as usize].clone()); Ok(())
            }""",
        """            Value::List(list) => {
                if pos_args.len() != 1 { return Err(SpadeError::runtime("List index expects 1 int")); }
                let idx = as_int(&pos_args[0])?;
                let val = list.borrow().get_checked(idx)?;
                self.stack.push(val); Ok(())
            }""",
        "vm_invoke_list",
    )

    # Builtin List / Dic / Str methods & cast/rebase (resilient regex matching)
    sp = ROOT / "src" / "stdlib.rs"
    stxt = sp.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "ListSort" not in stxt:
        stxt = stxt.replace("ListClear,", "ListClear, ListSort,", 1)
        sp.write_text(stxt, encoding="utf-8")

    if '"sort" => BuiltinKind::ListSort' not in txt:
        txt = re.sub(
            r'("clear"\s*=>\s*BuiltinKind::ListClear,)',
            r'\1\n                    "sort" => BuiltinKind::ListSort,',
            txt,
            count=1,
        )

    txt, n_add = re.subn(
        r"BuiltinKind::ListAdd\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::ListAdd => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                {
                    let mut l = list.borrow_mut();
                    for item in args { l.push(item); }
                }
                Ok(Value::List(list))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_add != 1:
        raise RuntimeError("Could not patch BuiltinKind::ListAdd in src/vm.rs")

    txt, n_rem = re.subn(
        r"BuiltinKind::ListRemove\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::ListRemove => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                let idx = args.first().map(as_int).transpose()?.unwrap_or(0);
                list.borrow_mut().remove_checked(idx)
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_rem != 1:
        raise RuntimeError("Could not patch BuiltinKind::ListRemove in src/vm.rs")

    sort_arm = """BuiltinKind::ListSort => {
                let Some(Value::List(list)) = receiver else { return Err(SpadeError::runtime("Expected list")); };
                list.borrow_mut().sort();
                Ok(Value::List(list))
            }"""
    if "BuiltinKind::ListSort" in txt:
        txt = re.sub(r"BuiltinKind::ListSort\s*=>\s*\{.*?\n            \}", sort_arm, txt, count=1, flags=re.DOTALL)
    else:
        txt = re.sub(
            r"(BuiltinKind::ListClear\s*=>\s*\{.*?\n            \})",
            r"\1\n            " + sort_arm,
            txt,
            count=1,
            flags=re.DOTALL,
        )

    txt, n_dk = re.subn(
        r"BuiltinKind::DicKeys\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::DicKeys => {
                let Some(Value::Dic(dic)) = receiver else { return Err(SpadeError::runtime("Expected dic")); };
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(dic.borrow().iter().map(|(k, _)| Value::Str(Rc::new(k.clone()))).collect())))))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_dk != 1:
        raise RuntimeError("Could not patch BuiltinKind::DicKeys in src/vm.rs")

    txt, n_sp = re.subn(
        r"BuiltinKind::StrSplit\s*=>\s*\{.*?\n            \}",
        """BuiltinKind::StrSplit => {
                let s = args.first().map(|v| v.to_spade_string()).unwrap_or_default();
                let sep = args.get(1).map(|v| v.to_spade_string()).unwrap_or_else(|| " ".to_string());
                Ok(Value::List(Rc::new(RefCell::new(ListData::Mixed(s.split(&sep).map(|p| Value::Str(Rc::new(p.to_string()))).collect())))))
            }""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_sp != 1:
        raise RuntimeError("Could not patch BuiltinKind::StrSplit in src/vm.rs")

    txt = re.sub(
        r"Value::List\(l\)\s*=>\s*for v in l\.borrow_mut\(\)\.iter_mut\(\)\s*\{[^}]*\},",
        """Value::List(l) => if let ListData::Mixed(items) = &mut *l.borrow_mut() {
            for v in items.iter_mut() { rebase_value(v, fn_off, cls_off, set_off, ev_off); }
        },""",
        txt,
        count=1,
        flags=re.DOTALL,
    )

    txt, n_cl = re.subn(
        r"ValueType::List\s*=>\s*match val\s*\{.*?\n        \},",
        """ValueType::List => match val {
            Value::List(l) => Value::List(l),
            Value::Str(s) => Value::List(Rc::new(RefCell::new(ListData::Mixed(s.chars().map(|c| Value::Str(Rc::new(c.to_string()))).collect())))),
            o => Value::List(Rc::new(RefCell::new(ListData::from_values(vec![o])))),
        },""",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_cl != 1:
        raise RuntimeError("Could not patch ValueType::List in cast_value")

    # Extra ListData compatibility patches for extended list/splice/callable_method sites
    txt = txt.replace(
        "l.borrow().iter().position(|x| x.spade_eq(val))",
        "l.borrow().find_pos_eq(val)",
    )
    txt = txt.replace(
        "l.borrow().iter().skip((start - 1) as usize).take((end - start + 1) as usize).cloned().collect()",
        "l.borrow().slice_cloned((start - 1) as usize, (end - start + 1) as usize)",
    )
    txt = txt.replace(
        "vec.splice(s0..e0, std::iter::once(new_v));",
        "vec.as_mixed_mut().splice(s0..e0, std::iter::once(new_v));",
    )
    txt = txt.replace(
        "if let Some(pos) = vec.iter().position(|x| x.spade_eq(&old)) { vec[pos] = new_v; }",
        "{ let m = vec.as_mixed_mut(); if let Some(pos) = m.iter().position(|x| x.spade_eq(&old)) { m[pos] = new_v; } }",
    )
    txt = txt.replace(
        "Ok(l[(*i - 1) as usize].clone())",
        "Ok(l.get_raw((*i - 1) as usize))",
    )
    txt = txt.replace(
        "l.iter().position(|x| x.spade_eq(other))",
        "l.find_pos_eq(other)",
    )
    txt = txt.replace(
        "l.insert(idx0, item);",
        "l.insert_at(idx0, item);",
    )
    txt = txt.replace(
        "Ok(l.remove((i - 1) as usize))",
        "Ok(l.remove_raw((i - 1) as usize))",
    )
    txt = txt.replace(
        "if let Some(pos) = l.iter().position(|x| x.spade_eq(&other)) { Ok(l.remove(pos)) } else { Ok(Value::Null) }",
        "Ok(l.remove_eq(&other).unwrap_or(Value::Null))",
    )
    txt = txt.replace(
        "for item in l.borrow().iter() {",
        "for item in l.borrow().to_vec_cloned() {",
    )
    # Fix `let pos = Rc::new(RefCell::new(...))` in BuiltinKind::GodotGetNode without spanning lines
    txt, n_pos = re.subn(
        r"(BuiltinKind::GodotGetNode\s*=>\s*\{.*?let\s+(?:mut\s+)?pos\s*=\s*Rc::new\(RefCell::new\()(Vec::new\(\)|vec!\[[^\n;]*?\])(\)\);)",
        r"\1ListData::from_values(\2)\3",
        txt,
        count=1,
        flags=re.DOTALL,
    )
    if n_pos == 0:
        txt = txt.replace(
            "callable_method: Some((Box::new(Value::List(pos)), BuiltinKind::ListAdd)),",
            "callable_method: Some((Box::new(Value::List(Rc::new(RefCell::new(ListData::from_values(pos.borrow().clone()))))), BuiltinKind::ListAdd)),",
        )

    vp.write_text(txt, encoding="utf-8")
    print("  [ok]   src/vm.rs: upgraded ListData::Ints + HostRef + persistent FFI VM methods")


def patch_tests() -> None:
    tp = ROOT / "tests" / "spadescript_tests.rs"
    txt = tp.read_text(encoding="utf-8")
    if "fn test_ffi_persistent_vm_and_typed_lists" in txt:
        return

    extra = r'''
#[test]
fn test_ffi_persistent_vm_and_typed_lists() {
    use std::ffi::{CStr, CString, c_void};
    use std::os::raw::c_char;

    extern "C" fn capture_write(ud: *mut c_void, text: *const c_char) {
        let vec = unsafe { &mut *(ud as *mut Vec<String>) };
        let s = unsafe { CStr::from_ptr(text) }.to_string_lossy().into_owned();
        vec.push(s);
    }

    let src = CString::new(r#"
        public var pos_x[float] = [0.0];
        public var tick_count[int] = [0];
        public var items[list] = [9, 3, 7, 1];
        items.sort[];

        define on_process[dt] {
            pos_x = pos_x + 10.0 * dt;
            tick_count = tick_count + 1;
        };

        event ping {
            write[items];
            items.add["promoted"];
            write[items[4]];
        };
    "#).unwrap();

    let mut out_lines: Vec<String> = Vec::new();
    let vm = spadescript::ffi::ss_vm_new_from_source(src.as_ptr(), std::ptr::null());
    assert!(!vm.is_null());

    spadescript::ffi::ss_vm_set_callbacks(
        vm,
        spadescript::ffi::SpadeHostCallbacks {
            user_data: (&mut out_lines as *mut Vec<String>) as *mut c_void,
            write_line: Some(capture_write),
            query_key: None,
            query_mouse: None,
        },
    );
    assert_eq!(spadescript::ffi::ss_vm_run_init(vm), 0);

    let proc_fn = CString::new("on_process").unwrap();
    for _ in 0..60 {
        assert_eq!(spadescript::ffi::ss_vm_call_f64(vm, proc_fn.as_ptr(), 0.5), 0);
    }

    let gx = CString::new("pos_x").unwrap();
    let gt = CString::new("tick_count").unwrap();
    assert!((spadescript::ffi::ss_vm_get_global_f64(vm, gx.as_ptr(), -1.0) - 300.0).abs() < 1e-6);
    assert_eq!(spadescript::ffi::ss_vm_get_global_i64(vm, gt.as_ptr(), -1), 60);

    let ev = CString::new("ping").unwrap();
    assert_eq!(spadescript::ffi::ss_vm_fire_event(vm, ev.as_ptr()), 0);
    assert_eq!(out_lines, vec!["[1, 3, 7, 9]", "promoted"]);

    spadescript::ffi::ss_vm_free(vm);
}

#[test]
fn test_aot_unboxed_and_arena() {
    let tmp = std::env::temp_dir().join(format!("ss_aot_arena_{}", std::process::id()));
    let _ = fs::create_dir_all(&tmp);
    let ss_path = tmp.join("tick.ss");
    let bin_path = tmp.join(if cfg!(windows) { "tick.exe" } else { "tick" });
    let src = r#"
        define sum_loop[n] {
            var i = [0];
            var acc = [0];
            while[i < n] then {
                acc = acc + i;
                i = i + 1;
            };
            return[acc];
        };
        program initalize[] {
            var k = [0];
            while[k < 500] then {
                var tmp = [f"frame_f(k)"];
                if[k = 499] then { write[tmp]; };
                k = k + 1;
            };
            gc[];
            write[sum_loop[101]];
        };
    "#;
    fs::write(&ss_path, src).unwrap();
    spadescript::codegen_c::build_native_executable(&ss_path, &bin_path).expect("AOT build failed");
    let out = std::process::Command::new(&bin_path).output().expect("native run failed");
    assert!(out.status.success());
    let lines: Vec<&str> = std::str::from_utf8(&out.stdout).unwrap().lines().collect();
    assert_eq!(lines, vec!["frame_499", "5050"]);
    let _ = fs::remove_dir_all(&tmp);
}
'''
    tp.write_text(txt.rstrip() + "\n" + extra.lstrip("\n"), encoding="utf-8")
    print("  [ok]   tests/spadescript_tests.rs: added FFI + ListData + AOT Arena tests")


def main() -> int:
    print(f"[Info] SpadeScript root: {ROOT}")
    backup()
    try:
        print("[1/5] Patching Cargo.toml + src/lib.rs + include/spadescript.h + src/ffi.rs ...")
        patch_cargo_toml()
        patch_lib_rs()
        (ROOT / "src" / "ffi.rs").write_text(FFI_RS.lstrip("\n"), encoding="utf-8")
        inc_dir = ROOT / "include"
        inc_dir.mkdir(exist_ok=True)
        (inc_dir / "spadescript.h").write_text(SPADESCRIPT_H.lstrip("\n"), encoding="utf-8")

        print("[2/5] Writing AOT Scratch Arena + Unboxed int64_t codegen (src/codegen_c.rs) ...")
        (ROOT / "src" / "codegen_c.rs").write_text(CODEGEN_C_RS.lstrip("\n"), encoding="utf-8")

        print("[3/5] Patching VM ListData::Ints + HostRef + Persistent FFI API (src/vm.rs) ...")
        patch_vm_rs()
        patch_tests()

        env = cargo_env()
        cargo = shutil.which("cargo", path=env.get("PATH"))
        if not cargo:
            raise RuntimeError("cargo not found in PATH or ~/.cargo/bin")

        print("[4/5] Running cargo test + cargo build --release ...")
        subprocess.run([cargo, "test"], cwd=ROOT, env=env, check=True)
        subprocess.run([cargo, "build", "--release"], cwd=ROOT, env=env, check=True)

        exe = ROOT / "target" / "release" / ("spadescript.exe" if os.name == "nt" else "spadescript")
        dist_lin = ROOT / "dist" / "linux" / "spadescript"
        if dist_lin.parent.is_dir() and exe.is_file():
            shutil.copy2(exe, dist_lin)
            os.chmod(dist_lin, 0o755)
            print(f"  [ok]   Updated {dist_lin}")

        print("[5/5] Verifying existing test suites & benchmark ...")
        hoist_test = Path(__file__).resolve().parent / "test_hoisting.py"
        if hoist_test.is_file():
            subprocess.run([sys.executable, str(hoist_test)], env=env, check=True)
        for runner in ("StressTestSSV_1.py", "StressTestSSV_2.py", "StressTestWeirdSyntax_3.py", "BenchSortCompare.py"):
            rp = ROOT / runner
            if rp.is_file():
                extra = ["--report-all"] if runner == "StressTestSSV_2.py" else []
                subprocess.run([sys.executable, str(rp), *extra], cwd=ROOT, env=env, check=True)

        print("\n=== ALL 3 GAME-DEV UPGRADES APPLIED & VERIFIED ===")
        print(f"C Header : {ROOT / 'include' / 'spadescript.h'}")
        print(f"Library  : {ROOT / 'target' / 'release'} (libspadescript.so / .a)")
        return 0
    except Exception as exc:
        print(f"\n[FAILSAFE] Upgrade failed: {exc}\nRolling back Cargo.toml, src/, and tests/ ...", file=sys.stderr)
        restore()
        return 1


if __name__ == "__main__":
    sys.exit(main())
