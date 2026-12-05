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

static int ss_call_depth = 0;
#define SS_MAX_CALL_DEPTH 65536

static void ss_throw(const char *msg) {
    ss_call_depth = 0;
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
static inline void ss_set_str_len(const char *ptr, size_t len);
static inline SSVal ss_str(const char *s) {
    size_t n = strlen(s);
    char *copy = (char *)malloc(n + 1);
    memcpy(copy, s, n + 1);
    ss_set_str_len(copy, n);
    return ss_str_take(copy);
}

#define SS_STRLEN_CAP 4096u
#define SS_STRLEN_MASK (SS_STRLEN_CAP - 1u)
static struct { const char *ptr; size_t len; } ss_strlen_tab[SS_STRLEN_CAP];

static inline size_t ss_ptr_slot(const char *ptr) {
    uintptr_t u = (uintptr_t)ptr;
    return (size_t)(((u >> 3) ^ (u >> 11)) & SS_STRLEN_MASK);
}

static inline void ss_set_str_len(const char *ptr, size_t len) {
    if (!ptr) return;
    size_t idx = ss_ptr_slot(ptr);
    ss_strlen_tab[idx].ptr = ptr;
    ss_strlen_tab[idx].len = len;
}

static inline size_t ss_get_str_len(const char *ptr) {
    if (!ptr) return 0;
    size_t idx = ss_ptr_slot(ptr);
    if (__builtin_expect(ss_strlen_tab[idx].ptr == ptr, 1)) {
        return ss_strlen_tab[idx].len;
    }
    size_t n = strlen(ptr);
    ss_strlen_tab[idx].ptr = ptr;
    ss_strlen_tab[idx].len = n;
    return n;
}

static inline SSVal ss_str_bytes(const char *s, size_t n) {
    char *copy = (char *)malloc(n + 1);
    memcpy(copy, s, n);
    copy[n] = 0;
    ss_set_str_len(copy, n);
    return ss_str_take(copy);
}

static SSList *ss_list_new_cap(size_t cap) {
    SSList *l = (SSList *)malloc(sizeof(SSList));
    l->len = 0; l->cap = cap > 16 ? cap : 16;
    l->items = (SSVal *)malloc(l->cap * sizeof(SSVal));
    return l;
}
static inline SSVal ss_list_val(SSList *l) { SSVal v; v.tag = SS_LIST; v.as.list = l; return v; }
static inline void ss_list_grow(SSList *l) {
    size_t next_cap = l->cap < 16 ? 16 : (l->cap + (l->cap >> 1));
    SSVal *next_items = (SSVal *)realloc(l->items, next_cap * sizeof(SSVal));
    if (!next_items) ss_throw("Out of memory growing list");
    l->items = next_items;
    l->cap = next_cap;
}
static inline void ss_list_push(SSList *l, SSVal val) {
    if (__builtin_expect(l->len >= l->cap, 0)) { ss_list_grow(l); }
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
        case SS_INT: {
            int n = snprintf(buf, sizeof(buf), "%lld", (long long)v.as.i);
            return ss_str_bytes(buf, n > 0 ? (size_t)n : 0).as.s;
        }
        case SS_FLOAT: {
            int n = snprintf(buf, sizeof(buf), "%.15g", v.as.f);
            return ss_str_bytes(buf, n > 0 ? (size_t)n : 0).as.s;
        }
        case SS_STR: return ss_str_bytes(v.as.s, ss_get_str_len(v.as.s)).as.s;
        case SS_BOOL: return v.as.b ? ss_str_bytes("True", 4).as.s : ss_str_bytes("False", 5).as.s;
        case SS_NULL: return ss_str_bytes("null", 4).as.s;
        case SS_RAW: {
            int n = snprintf(buf, sizeof(buf), "raw(%zu bytes)", v.as.raw->len);
            return ss_str_bytes(buf, n > 0 ? (size_t)n : 0).as.s;
        }
        case SS_LIST: {
            size_t cap = v.as.list->len * 12 + 4, len = 1;
            char *out = (char *)malloc(cap);
            out[0] = '[';
            for (size_t i = 0; i < v.as.list->len; i++) {
                if (i > 0) {
                    if (len + 3 >= cap) { cap *= 2; out = (char *)realloc(out, cap); }
                    out[len++] = ','; out[len++] = ' ';
                }
                SSVal item = v.as.list->items[i];
                char *sub = ss_to_cstr(item);
                size_t sl = ss_get_str_len(sub);
                while (len + sl + 8 >= cap) { cap *= 2; out = (char *)realloc(out, cap); }
                if (item.tag == SS_STR) out[len++] = '"';
                memcpy(out + len, sub, sl); len += sl;
                if (item.tag == SS_STR) out[len++] = '"';
                free(sub);
            }
            out[len++] = ']'; out[len] = '\0';
            ss_set_str_len(out, len);
            return out;
        }
        case SS_DIC: return ss_str_bytes("<dic>", 5).as.s;
        case SS_OBJ: return ss_str_bytes("<object>", 8).as.s;
        default: return ss_str_bytes("null", 4).as.s;
    }
}

static inline SSVal ss_add(SSVal a, SSVal b) {
    if (__builtin_expect(a.tag == SS_INT && b.tag == SS_INT, 1)) return ss_int(a.as.i + b.as.i);
    if (a.tag == SS_FLOAT && b.tag == SS_FLOAT) return ss_float(a.as.f + b.as.f);
    if (a.tag == SS_INT && b.tag == SS_FLOAT) return ss_float((double)a.as.i + b.as.f);
    if (a.tag == SS_FLOAT && b.tag == SS_INT) return ss_float(a.as.f + (double)b.as.i);
    if (a.tag == SS_STR || b.tag == SS_STR) {
        char *sa = ss_to_cstr(a), *sb = ss_to_cstr(b);
        size_t la = ss_get_str_len(sa), lb = ss_get_str_len(sb);
        char *out = (char *)malloc(la + lb + 1);
        memcpy(out, sa, la); memcpy(out + la, sb, lb + 1);
        ss_set_str_len(out, la + lb);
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
    if (a.tag == SS_STR && b.tag == SS_STR) { size_t la = ss_get_str_len(a.as.s), lb = ss_get_str_len(b.as.s); return la == lb && memcmp(a.as.s, b.as.s, la) == 0; }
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
        SSList *l = obj.as.list;
        uint64_t u = (uint64_t)idx.as.i;
        if (__builtin_expect(u >= (uint64_t)l->len, 0)) ss_throw("List index out of bounds");
        return l->items[u];
    }
    if (obj.tag == SS_DIC) {
        char *k = ss_to_cstr(idx); SSVal r = ss_dic_get(obj.as.dic, k); free(k); return r;
    }
    if (obj.tag == SS_STR && idx.tag == SS_INT) {
        int64_t i = idx.as.i;
        size_t slen = ss_get_str_len(obj.as.s);
        if (i < 0 || (size_t)i >= slen) ss_throw("String index out of bounds");
        char b[2] = { obj.as.s[i], '\0' };
        return ss_str_bytes(b, 1);
    }
    ss_throw("Value not indexable"); return ss_null();
}

static inline void ss_set_index(SSVal obj, SSVal idx, SSVal val) {
    if (__builtin_expect(obj.tag == SS_LIST && idx.tag == SS_INT, 1)) {
        SSList *l = obj.as.list;
        uint64_t u = (uint64_t)idx.as.i;
        if (__builtin_expect(u >= (uint64_t)l->len, 0)) ss_throw("List index out of bounds");
        l->items[u] = val;
        return;
    }
    if (obj.tag == SS_DIC) {
        char *k = ss_to_cstr(idx); ss_dic_set(obj.as.dic, k, val); free(k); return;
    }
    ss_throw("Cannot index-assign value");
}

static SSVal ss_write(SSVal v) {
    if (v.tag == SS_STR) {
        size_t n = ss_get_str_len(v.as.s);
        fwrite(v.as.s, 1, n, stdout);
        putchar(10);
        return v;
    }
    char *s = ss_to_cstr(v);
    puts(s);
    free(s);
    return v;
}
static SSVal ss_len(SSVal v) {
    if (v.tag == SS_LIST) return ss_int((int64_t)v.as.list->len);
    if (v.tag == SS_STR) return ss_int((int64_t)ss_get_str_len(v.as.s));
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

static struct { char *id; double start_s; bool active; } ss_timers[64];
static void ss_timer_start(SSVal idv) {
    char *id = ss_to_cstr(idv);
    for (int i = 0; i < 64; i++) {
        if (!ss_timers[i].active || strcmp(ss_timers[i].id, id) == 0) {
            if (!ss_timers[i].active) ss_timers[i].id = ss_str(id).as.s;
            ss_timers[i].active = true;
            ss_timers[i].start_s = ss_now_sec();
            free(id); return;
        }
    }
    free(id);
}
static SSVal ss_timer_read(SSVal idv) {
    char *id = ss_to_cstr(idv); double now = ss_now_sec();
    for (int i = 0; i < 64; i++) {
        if (ss_timers[i].active && strcmp(ss_timers[i].id, id) == 0) {
            free(id); return ss_float(now - ss_timers[i].start_s);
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

    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    if !is_tcc {
        cmd.args(["-O3", "-std=c11", "-Wno-unused-function", "-Wno-unused-variable", "-Wno-unused-but-set-variable"]);
    }
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    if !cfg!(windows) {
        cmd.arg("-lm");
    }
    let status = cmd.status().map_err(|e| SpadeError::compile(format!("Failed to invoke C compiler '{cc}': {e}"), None))?;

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
    forced_types: HashMap<String, ValueType>,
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
            forced_types: HashMap::new(),
        }
    }

    fn next_tmp(&mut self) -> usize { let id = self.tmp_id; self.tmp_id += 1; id }

    fn flatten_imports(&mut self, stmts: &[Stmt], dir: Option<&Path>, acc: &mut Vec<Stmt>) -> Result<(), SpadeError> {
        for s in stmts {
            if let Stmt::GetImport { module, alias, .. } = s {
                if alias.is_some() || module == "godot" || module == "godot.ss" { return Err(SpadeError::compile("Use VM for aliased/godot imports", None)); }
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
                Stmt::EventDecl { visibility: _, name, body, .. } => {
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
        if !d.subfunctions.is_empty() { return Err(SpadeError::compile("Subfunctions use VM", Some(d.span))); }
        self.emit_fn_sig(d, " {")?;
        let _ = writeln!(self.out, "  if (++ss_call_depth > SS_MAX_CALL_DEPTH) {{ ss_throw(\"Maximum call depth exceeded\"); }}");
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
        let _ = writeln!(self.out, "  ss_call_depth--;\n  return ss_null();\n}}");
        Ok(())
    }

    fn emit_cond_bool(&mut self, expr: &Expr) -> Result<String, SpadeError> {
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
                let check_code = match forced_type {
                    Some(ValueType::Int) => Some(("SS_INT", "Int")),
                    Some(ValueType::Float) => Some(("SS_FLOAT", "Float")),
                    Some(ValueType::Bool) => Some(("SS_BOOL", "Bool")),
                    Some(ValueType::Str) => Some(("SS_STR", "Str")),
                    Some(ValueType::Raw) => Some(("SS_RAW", "Raw")),
                    Some(ValueType::List) => Some(("SS_LIST", "List")),
                    Some(ValueType::Dic) => Some(("SS_DIC", "Dic")),
                    Some(ValueType::Null) => Some(("SS_NULL", "Null")),
                    None => None,
                };
                if let Some(ft) = forced_type {
                    self.forced_types.insert(name.clone(), *ft);
                } else {
                    self.forced_types.remove(name);
                }
                if self.is_declared_local(name) {
                    let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                } else {
                    if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone()); }
                    let _ = writeln!(self.out, "{pad}SSVal v_{name} = {rhs};");
                }
                if let Some((tag, ty_label)) = check_code {
                    let _ = writeln!(
                        self.out,
                        "{pad}if (v_{name}.tag != {tag}) {{ ss_throw(\"Type mismatch for '{name}': expected {ty_label}\"); }}"
                    );
                }
            }
            Stmt::LockVar { .. } => {}
            Stmt::Assign { target, value, .. } => {
                let rhs = self.emit_expr(value)?;
                match target {
                    AssignTarget::Var(name) => {
                        let check_code = self.forced_types.get(name).and_then(|ft| match ft {
                            ValueType::Int => Some(("SS_INT", "Int")),
                            ValueType::Float => Some(("SS_FLOAT", "Float")),
                            ValueType::Bool => Some(("SS_BOOL", "Bool")),
                            ValueType::Str => Some(("SS_STR", "Str")),
                            ValueType::Raw => Some(("SS_RAW", "Raw")),
                            ValueType::List => Some(("SS_LIST", "List")),
                            ValueType::Dic => Some(("SS_DIC", "Dic")),
                            ValueType::Null => Some(("SS_NULL", "Null")),
                        });
                        if let Expr::Binary { left, op, right, .. } = value
                            && let (Expr::Ident(ln, _), Expr::Int(d, _)) = (left.as_ref(), right.as_ref())
                            && ln == name && matches!(op, BinaryOp::Add | BinaryOp::Sub)
                        {
                            let delta = if *op == BinaryOp::Add { *d } else { -*d };
                            let _ = writeln!(self.out, "{pad}ss_inc(&v_{name}, {delta}LL);");
                        } else {
                            let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                        }
                        if let Some((tag, ty_label)) = check_code {
                            let _ = writeln!(
                                self.out,
                                "{pad}if (v_{name}.tag != {tag}) {{ ss_throw(\"Type mismatch for '{name}': expected {ty_label}\"); }}"
                            );
                        }
                    }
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
                let tid = self.next_tmp();
                let _ = writeln!(self.out, "{pad}SSVal _ret_{tid} = {wrapped};");
                let _ = writeln!(self.out, "{pad}ss_call_depth--;");
                let _ = writeln!(self.out, "{pad}return _ret_{tid};");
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
            Expr::Str(s, _) | Expr::RawStr(s, _) => format!("ss_str_bytes({}, {})", c_escape_str(s), s.len()),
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
                        FStrPart::Text(t) => format!("ss_str_bytes({}, {})", c_escape_str(t), t.len()),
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
                    if let Expr::Ident(ns_name, _) = object.as_ref()
                        && (ns_name == "SpadeScript" || ns_name == "spadescript")
                        && field == "load"
                    {
                        let arg_c = args.first().map(|a| match a {
                            CallArg::Positional(e) | CallArg::Named { value: e, .. } => self.emit_expr(e),
                        }).transpose()?.unwrap_or_else(|| "ss_str(\"all\")".into());
                        return Ok(format!(
                            "({{ SSVal _w = {arg_c}; printf(\"SPADESCRIPT_WAIT_WARM:%s\\n\", ss_cast_str(_w).as.str ? ss_cast_str(_w).as.str : \"\"); fflush(stdout); ss_int(1); }})"
                        ));
                    }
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
                    if let Expr::Ident(op_name, _) = idx_e {
                        if op_name == "sort" {
                            let obj_c = self.emit_expr(callee)?;
                            return Ok(format!("({{ SSVal _o = {obj_c}; if (_o.tag == SS_LIST && _o.as.list && _o.as.list->len > 1) {{ qsort(_o.as.list->items, _o.as.list->len, sizeof(SSVal), ss_cmp_vals); }} _o; }})"));
                        }
                    }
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
    let mut out = String::new();
    out.push(char::from(34));
    let bytes = s.as_bytes();
    for (i, &b) in bytes.iter().enumerate() {
        match b {
            34 => { out.push(char::from(92)); out.push(char::from(34)); }
            92 => { out.push(char::from(92)); out.push(char::from(92)); }
            10 => { out.push(char::from(92)); out.push(chr_n()); }
            13 => { out.push(char::from(92)); out.push(chr_r()); }
            9  => { out.push(char::from(92)); out.push(chr_t()); }
            32..=126 => out.push(b as char),
            0  => {
                let oct = bytes.get(i + 1).map(|&n| (48..=55).contains(&n)).unwrap_or(false);
                out.push(char::from(92));
                if oct { out.push_str("000"); } else { out.push(chr_zero()); }
            }
            other => {
                let hx = bytes.get(i + 1).map(|&n| n.is_ascii_hexdigit()).unwrap_or(false);
                out.push(char::from(92));
                out.push(chr_x());
                let _ = write!(out, "{other:02x}");
                if hx { out.push(char::from(34)); out.push(chr_sp()); out.push(char::from(34)); }
            }
        }
    }
    out.push(char::from(34));
    out
}
fn chr_n() -> char { 110 as char }
fn chr_r() -> char { 114 as char }
fn chr_t() -> char { 116 as char }
fn chr_x() -> char { 120 as char }
fn chr_zero() -> char { 48 as char }
fn chr_sp() -> char { 32 as char }
