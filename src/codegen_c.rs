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
    size_t str_len;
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
struct SSDic { char **keys; SSVal *vals; uint64_t *hashes; int64_t *slots; size_t len; size_t cap; size_t slot_mask; };
struct SSObj { int class_id; SSDic *fields; };

static jmp_buf ss_try_stack[256];
static int ss_try_depth_save[256];
static int ss_try_top = 0;
static int ss_call_depth = 0;
#define SS_MAX_CALL_DEPTH 256
static char ss_last_err_msg[1024] = {0};

static void ss_throw(const char *msg) {
    snprintf(ss_last_err_msg, sizeof(ss_last_err_msg), "%s", msg ? msg : "RuntimeError");
    if (ss_try_top > 0) {
        int idx = --ss_try_top;
        ss_call_depth = ss_try_depth_save[idx];
        longjmp(ss_try_stack[idx], 1);
    }
    fprintf(stderr, "RuntimeError: %s\n", ss_last_err_msg);
    exit(1);
}

static inline SSVal ss_null(void) { SSVal v; v.tag = SS_NULL; v.str_len = 0; v.as.i = 0; return v; }
static inline SSVal ss_int(int64_t x) { SSVal v; v.tag = SS_INT; v.str_len = 0; v.as.i = x; return v; }
static inline SSVal ss_float(double x) { SSVal v; v.tag = SS_FLOAT; v.str_len = 0; v.as.f = x; return v; }
static inline SSVal ss_bool(bool b) { SSVal v; v.tag = SS_BOOL; v.str_len = 0; v.as.b = b; return v; }
static inline SSVal ss_str_len_take(char *s, size_t n) {
    SSVal v; v.tag = SS_STR; v.str_len = n; v.as.s = s; return v;
}
static inline SSVal ss_str_take(char *s) {
    size_t n = s ? strlen(s) : 0;
    return ss_str_len_take(s, n);
}
static inline SSVal ss_str_len(const char *s, size_t n) {
    char *copy = (char *)ss_arena_alloc(n + 1);
    if (s && n > 0) memcpy(copy, s, n);
    copy[n] = '\0';
    return ss_str_len_take(copy, n);
}
static inline SSVal ss_str(const char *s) {
    return ss_str_len(s, s ? strlen(s) : 0);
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

static inline uint64_t ss_dic_hash(const char *s, size_t n) {
    uint64_t h = 14695981039346656037ULL;
    for (size_t i = 0; i < n; i++) { h ^= (unsigned char)s[i]; h *= 1099511628211ULL; }
    return h;
}
static void ss_dic_rehash(SSDic *d, size_t new_tsize) {
    free(d->slots);
    d->slots = (int64_t *)malloc(new_tsize * sizeof(int64_t));
    for (size_t i = 0; i < new_tsize; i++) d->slots[i] = -1;
    size_t mask = new_tsize - 1;
    d->slot_mask = mask;
    for (size_t i = 0; i < d->len; i++) {
        size_t pos = (size_t)d->hashes[i] & mask;
        while (d->slots[pos] != -1) pos = (pos + 1) & mask;
        d->slots[pos] = (int64_t)i;
    }
}
static SSDic *ss_dic_new(void) {
    SSDic *d = (SSDic *)malloc(sizeof(SSDic));
    d->len = 0; d->cap = 16;
    d->keys = (char **)malloc(d->cap * sizeof(char *));
    d->vals = (SSVal *)malloc(d->cap * sizeof(SSVal));
    d->hashes = (uint64_t *)malloc(d->cap * sizeof(uint64_t));
    size_t tsize = 32;
    d->slots = (int64_t *)malloc(tsize * sizeof(int64_t));
    for (size_t i = 0; i < tsize; i++) d->slots[i] = -1;
    d->slot_mask = tsize - 1;
    return d;
}
static inline SSVal ss_dic_val(SSDic *d) { SSVal v; v.tag = SS_DIC; v.as.dic = d; return v; }
static void ss_dic_set(SSDic *d, const char *k, SSVal val) {
    size_t n = strlen(k);
    uint64_t h = ss_dic_hash(k, n);
    size_t pos = (size_t)h & d->slot_mask;
    while (d->slots[pos] != -1) {
        int64_t idx = d->slots[pos];
        if (d->hashes[idx] == h && strcmp(d->keys[idx], k) == 0) { d->vals[idx] = val; return; }
        pos = (pos + 1) & d->slot_mask;
    }
    if ((d->len + 1) * 10 >= (d->slot_mask + 1) * 7) {
        ss_dic_rehash(d, (d->slot_mask + 1) * 2);
        pos = (size_t)h & d->slot_mask;
        while (d->slots[pos] != -1) pos = (pos + 1) & d->slot_mask;
    }
    if (d->len >= d->cap) {
        d->cap *= 2;
        d->keys = (char **)realloc(d->keys, d->cap * sizeof(char *));
        d->vals = (SSVal *)realloc(d->vals, d->cap * sizeof(SSVal));
        d->hashes = (uint64_t *)realloc(d->hashes, d->cap * sizeof(uint64_t));
    }
    char *kc = (char *)malloc(n + 1); memcpy(kc, k, n + 1);
    size_t idx = d->len++;
    d->keys[idx] = kc; d->vals[idx] = val; d->hashes[idx] = h; d->slots[pos] = (int64_t)idx;
}
static SSVal ss_dic_get(SSDic *d, const char *k) {
    size_t n = strlen(k);
    uint64_t h = ss_dic_hash(k, n);
    size_t pos = (size_t)h & d->slot_mask;
    while (d->slots[pos] != -1) {
        int64_t idx = d->slots[pos];
        if (d->hashes[idx] == h && strcmp(d->keys[idx], k) == 0) return d->vals[idx];
        pos = (pos + 1) & d->slot_mask;
    }
    ss_throw("Dictionary key not found");
    return ss_null();
}

static inline bool ss_truthy(SSVal v) {
    switch (v.tag) {
        case SS_BOOL: return v.as.b;
        case SS_INT: return v.as.i != 0;
        case SS_FLOAT: return v.as.f != 0.0;
        case SS_STR: return v.str_len > 0;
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
        size_t la = (a.tag == SS_STR) ? a.str_len : strlen(sa);
        size_t lb = (b.tag == SS_STR) ? b.str_len : strlen(sb);
        char *out = (char *)ss_arena_alloc(la + lb + 1);
        if (la > 0) memcpy(out, sa, la);
        if (lb > 0) memcpy(out + la, sb, lb);
        out[la + lb] = '\0';
        return ss_str_len_take(out, la + lb);
    }
    ss_throw("Invalid '+' operands");
    return ss_null();
}

static inline void ss_str_append_cap(SSVal *dst, size_t *cap, SSVal b) {
    if (__builtin_expect(dst->tag != SS_STR, 0)) {
        if (*cap > 0) { free(dst->as.s); *cap = 0; }
        *dst = ss_add(*dst, b);
        return;
    }
    char *sb = ss_to_cstr(b);
    size_t lb = (b.tag == SS_STR) ? b.str_len : strlen(sb);
    size_t la = dst->str_len;
    size_t need = la + lb + 1;
    if (__builtin_expect(*cap >= need, 1)) {
        if (lb > 0) memmove(dst->as.s + la, sb, lb);
        dst->as.s[la + lb] = '\0';
        dst->str_len = la + lb;
        return;
    }
    size_t new_cap = (*cap == 0) ? 64 : *cap;
    while (new_cap < need) new_cap *= 2;
    char *nbuf = (*cap == 0) ? (char *)malloc(new_cap) : (char *)realloc(dst->as.s, new_cap);
    if (*cap == 0 && la > 0) memcpy(nbuf, dst->as.s, la);
    if (lb > 0) memmove(nbuf + la, sb, lb);
    nbuf[la + lb] = '\0';
    dst->as.s = nbuf;
    dst->str_len = la + lb;
    *cap = new_cap;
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
    if (a.tag == SS_STR && b.tag == SS_STR) return a.str_len == b.str_len && (a.str_len == 0 || memcmp(a.as.s, b.as.s, a.str_len) == 0);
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
        if (i < 0 || (size_t)i >= obj.str_len) ss_throw("String index out of bounds");
        return ss_str_len(&obj.as.s[i], 1);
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

static void ss_write_bytes_nl(const char *data, size_t len) {
    if (data != NULL && len > 0) {
        fwrite(data, 1, len, stdout);
    }
    putchar('\n');
}
static SSVal ss_write(SSVal v) {
    if (v.tag == SS_STR && v.as.s != NULL) {
        ss_write_bytes_nl(v.as.s, v.str_len);
        return v;
    }
    puts(ss_to_cstr(v));
    return v;
}
static inline int64_t ss_len_i(SSVal v) {
    if (v.tag == SS_LIST) return (int64_t)v.as.list->len;
    if (v.tag == SS_STR) return (int64_t)v.str_len;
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
static uint64_t ss_splitmix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}
static void ss_seed_rng(SSVal seedv) {
    uint64_t s = (seedv.tag == SS_INT) ? (uint64_t)seedv.as.i : (uint64_t)seedv.as.f;
    ss_rng_state = ss_splitmix64(s);
}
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

#ifdef _WIN32
#define SS_EXPORT __declspec(dllexport)
#else
#define SS_EXPORT __attribute__((visibility("default")))
#endif

#ifndef SPADE_C_VALUE_DEFINED
#define SPADE_C_VALUE_DEFINED
typedef enum {
    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,
    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7
} SpadeCTag;

typedef struct SpadeCValue {
    uint8_t tag;
    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;
} SpadeCValue;
#endif

static inline SSVal ss_from_cval(SpadeCValue cv) {
    switch (cv.tag) {
        case SPADE_C_INT: return ss_int(cv.val.i);
        case SPADE_C_FLOAT: return ss_float(cv.val.f);
        case SPADE_C_BOOL: return ss_bool(cv.val.b);
        case SPADE_C_STR: return ss_str(cv.val.s ? cv.val.s : "");
        case SPADE_C_VEC2: {
            SSList *l = ss_list_new_cap(2);
            ss_list_push(l, ss_float(cv.val.vec[0]));
            ss_list_push(l, ss_float(cv.val.vec[1]));
            return ss_list_val(l);
        }
        case SPADE_C_VEC3: {
            SSList *l = ss_list_new_cap(3);
            ss_list_push(l, ss_float(cv.val.vec[0]));
            ss_list_push(l, ss_float(cv.val.vec[1]));
            ss_list_push(l, ss_float(cv.val.vec[2]));
            return ss_list_val(l);
        }
        default: return ss_null();
    }
}

static inline SpadeCValue ss_to_cval(SSVal v) {
    SpadeCValue out;
    memset(&out, 0, sizeof(out));
    switch (v.tag) {
        case SS_NULL: out.tag = SPADE_C_NULL; break;
        case SS_INT: out.tag = SPADE_C_INT; out.val.i = v.as.i; break;
        case SS_FLOAT: out.tag = SPADE_C_FLOAT; out.val.f = v.as.f; break;
        case SS_BOOL: out.tag = SPADE_C_BOOL; out.val.b = v.as.b; break;
        case SS_STR: out.tag = SPADE_C_STR; out.val.s = v.as.s ? v.as.s : ""; break;
        case SS_LIST:
            if (v.as.list && v.as.list->len == 2) {
                SSVal x = v.as.list->items[0], y = v.as.list->items[1];
                out.tag = SPADE_C_VEC2;
                out.val.vec[0] = (x.tag == SS_FLOAT) ? x.as.f : (double)x.as.i;
                out.val.vec[1] = (y.tag == SS_FLOAT) ? y.as.f : (double)y.as.i;
            } else if (v.as.list && v.as.list->len == 3) {
                SSVal x = v.as.list->items[0], y = v.as.list->items[1], z = v.as.list->items[2];
                out.tag = SPADE_C_VEC3;
                out.val.vec[0] = (x.tag == SS_FLOAT) ? x.as.f : (double)x.as.i;
                out.val.vec[1] = (y.tag == SS_FLOAT) ? y.as.f : (double)y.as.i;
                out.val.vec[2] = (z.tag == SS_FLOAT) ? z.as.f : (double)z.as.i;
            } else {
                out.tag = SPADE_C_STR;
                out.val.s = ss_to_cstr(v);
            }
            break;
        default:
            out.tag = SPADE_C_STR;
            out.val.s = ss_to_cstr(v);
            break;
    }
    return out;
}
"#;


fn is_exported_fn(d: &FnDecl) -> bool {
    matches!(d.visibility, Visibility::Public | Visibility::Global)
        || d.attributes.iter().any(|a| a.name == "Export")
}

pub fn compile_to_c_header(src: &str, base_dir: Option<&Path>) -> Result<String, SpadeError> {
    let tokens = Lexer::new(src).tokenize()?;
    let program = Parser::new(tokens).parse_program()?;
    let mut cg = CCodegen::new(base_dir.map(|p| p.to_path_buf()));
    let mut flat = Vec::new();
    cg.flatten_imports(&program.statements, base_dir, &mut flat)?;
    let mut dp = Program { statements: flat };
    crate::desugar::desugar_program(&mut dp)?;

    let mut hdr = String::new();
    hdr.push_str("#ifndef SPADESCRIPT_LIB_H\n#define SPADESCRIPT_LIB_H\n\n");
    hdr.push_str("#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n\n");
    hdr.push_str("#ifdef _WIN32\n#define SS_LIB_API __declspec(dllimport)\n#else\n#define SS_LIB_API\n#endif\n\n");
    hdr.push_str("#ifdef __cplusplus\nextern \"C\" {\n#endif\n\n");
    hdr.push_str("#ifndef SPADE_C_VALUE_DEFINED\n#define SPADE_C_VALUE_DEFINED\n");
    hdr.push_str("typedef enum {\n");
    hdr.push_str("    SPADE_C_NULL = 0, SPADE_C_INT = 1, SPADE_C_FLOAT = 2, SPADE_C_BOOL = 3,\n");
    hdr.push_str("    SPADE_C_STR = 4, SPADE_C_VEC2 = 5, SPADE_C_VEC3 = 6, SPADE_C_PTR = 7\n");
    hdr.push_str("} SpadeCTag;\n\n");
    hdr.push_str("typedef struct SpadeCValue {\n");
    hdr.push_str("    uint8_t tag;\n");
    hdr.push_str("    union { int64_t i; double f; bool b; const char *s; double vec[3]; uint64_t handle; } val;\n");
    hdr.push_str("} SpadeCValue;\n#endif\n\n");
    hdr.push_str("static inline SpadeCValue spade_c_null(void) { SpadeCValue v = {0}; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_int(int64_t x) { SpadeCValue v = {0}; v.tag = SPADE_C_INT; v.val.i = x; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_float(double x) { SpadeCValue v = {0}; v.tag = SPADE_C_FLOAT; v.val.f = x; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_bool(bool b) { SpadeCValue v = {0}; v.tag = SPADE_C_BOOL; v.val.b = b; return v; }\n");
    hdr.push_str("static inline SpadeCValue spade_c_str(const char *s) { SpadeCValue v = {0}; v.tag = SPADE_C_STR; v.val.s = s; return v; }\n\n");
    hdr.push_str("SS_LIB_API void spadescript_init(void);\n");
    hdr.push_str("SS_LIB_API int spadescript_entry(void);\n");
    hdr.push_str("SS_LIB_API SpadeCValue spadescript_call(const char *name, const SpadeCValue *args, size_t argc);\n\n");

    for s in &dp.statements {
        if let Stmt::DefineFn(d) = s
            && is_exported_fn(d)
        {
            let _ = writeln!(hdr, "/* Exported SpadeScript function: {} (arity {}) */", d.name, d.params.len());
            let _ = writeln!(hdr, "SS_LIB_API SpadeCValue ss_cval_{}(const SpadeCValue *args, size_t argc);", d.name);
        }
    }
    hdr.push_str("\n#ifdef __cplusplus\n}\n#endif\n\n#endif /* SPADESCRIPT_LIB_H */\n");
    Ok(hdr)
}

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
    str_builders: HashSet<String>,
    locked_vars: HashSet<String>,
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
            str_builders: HashSet::new(),
            locked_vars: HashSet::new(),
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
        let mut desugared_prog = Program { statements: flat };
        crate::desugar::desugar_program(&mut desugared_prog)?;
        let flat = desugared_prog.statements;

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
                    init_decl = Some(FnDecl { visibility: Visibility::Public, name, params: Vec::new(), body, subfunctions: Vec::new(), label, span , attributes: Vec::new()});
                }
                Stmt::VarDecl { ref name, .. } => {
                    self.globals.insert(name.clone());
                    top_stmts.push(s);
                }
                other => top_stmts.push(other),
            }
        }

        let mut banned_top = HashSet::new();
        for d in &fn_decls {
            for s in &d.body { mark_stmt_all_idents(s, &mut banned_top); }
        }
        for (_, cases) in &set_decls {
            for (e, body) in cases {
                mark_expr_idents(e, &mut banned_top);
                for s in body { mark_stmt_all_idents(s, &mut banned_top); }
            }
        }
        for (_, body) in &ev_decls {
            for s in body { mark_stmt_all_idents(s, &mut banned_top); }
        }
        if let Some(ref init) = init_decl {
            for s in &init.body { mark_stmt_all_idents(s, &mut banned_top); }
        }
        let top_str_builders = infer_str_builders(&top_stmts, &banned_top);

        let _ = writeln!(self.out, "{C_RUNTIME_PREAMBLE}");
        for g in &self.globals {
            let _ = writeln!(self.out, "static SSVal v_{g};");
            if top_str_builders.contains(g) {
                let _ = writeln!(self.out, "static size_t v_{g}_cap = 0;");
            }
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
        self.str_builders = top_str_builders;
        self.local_scopes.push(self.globals.clone());
        for s in &top_stmts { self.emit_stmt(s, 2)?; }
        self.local_scopes.pop();
        self.str_builders.clear();
        let _ = writeln!(self.out, "}}");

        let _ = writeln!(self.out, "static int ss_is_initialized = 0;");
        let _ = writeln!(self.out, "SS_EXPORT void spadescript_init(void) {{");
        let _ = writeln!(self.out, "  if (!ss_is_initialized) {{ ss_is_initialized = 1; ss_top_level(); }}");
        let _ = writeln!(self.out, "}}");

        let mut exported_fns = Vec::new();
        for d in &fn_decls {
            if is_exported_fn(d) {
                exported_fns.push(d);
                let params_sig: Vec<String> = d.params.iter().map(|p| {
                    let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
                    format!("SSVal v_{n}")
                }).collect();
                let sig_str = if params_sig.is_empty() { "void".to_string() } else { params_sig.join(", ") };
                let arg_names: Vec<String> = d.params.iter().map(|p| {
                    let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
                    format!("v_{n}")
                }).collect();
                let _ = writeln!(self.out, "SS_EXPORT SSVal ss_fn_{}({sig_str}) {{", d.name);
                let _ = writeln!(self.out, "  spadescript_init();");
                let _ = writeln!(self.out, "  return fn_{}({});", d.name, arg_names.join(", "));
                let _ = writeln!(self.out, "}}");

                let cval_args: Vec<String> = (0..d.params.len())
                    .map(|idx| format!("({idx} < argc ? ss_from_cval(args[{idx}]) : ss_null())"))
                    .collect();
                let _ = writeln!(self.out, "SS_EXPORT SpadeCValue ss_cval_{}(const SpadeCValue *args, size_t argc) {{", d.name);
                let _ = writeln!(self.out, "  (void)args; (void)argc;");
                let _ = writeln!(self.out, "  spadescript_init();");
                let _ = writeln!(self.out, "  return ss_to_cval(fn_{}({}));", d.name, cval_args.join(", "));
                let _ = writeln!(self.out, "}}");
            }
        }

        let _ = writeln!(self.out, "SS_EXPORT SpadeCValue spadescript_call(const char *name, const SpadeCValue *args, size_t argc) {{");
        let _ = writeln!(self.out, "  spadescript_init();");
        let _ = writeln!(self.out, "  if (!name) return ss_to_cval(ss_null());");
        for d in &exported_fns {
            let _ = writeln!(self.out, "  if (strcmp(name, {:?}) == 0) return ss_cval_{}(args, argc);", d.name, d.name);
        }
        let _ = writeln!(self.out, "  SpadeCValue nf; memset(&nf, 0, sizeof(nf)); return nf;
}}");

        let _ = writeln!(self.out, "SS_EXPORT int spadescript_entry(void) {{");
        let _ = writeln!(self.out, "  spadescript_init();");
        if let Some(ref ename) = self.entry_name { let _ = writeln!(self.out, "  fn_{ename}();"); }
        let _ = writeln!(self.out, "  return 0;\n}}");
        let _ = writeln!(self.out, "int main(void) {{\n  return spadescript_entry();\n}}");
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
        let _ = writeln!(self.out, "  if (++ss_call_depth > SS_MAX_CALL_DEPTH) {{ ss_call_depth--; ss_throw(\"Maximum call depth exceeded\"); }}");
        let mut scope = HashSet::new();
        for p in &d.params {
            let n = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
            scope.insert(n.clone());
        }
        let saved_unboxed = std::mem::take(&mut self.unboxed_ints);
        let saved_str_builders = std::mem::take(&mut self.str_builders);
        self.unboxed_ints = infer_unboxed_ints(&d.body, &d.params, &self.globals);
        self.str_builders = infer_str_builders_fn(&d.body, &d.params, &self.globals);
        self.local_scopes.push(scope);
        for s in &d.body { self.emit_stmt(s, 2)?; }
        self.local_scopes.pop();
        self.unboxed_ints = saved_unboxed;
        self.str_builders = saved_str_builders;
        let _ = writeln!(self.out, "  ss_call_depth--;\n  return ss_null();\n}}");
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
                    if self.str_builders.contains(name) {
                        let _ = writeln!(self.out, "{pad}if (v_{name}_cap > 0) {{ free(v_{name}.as.s); v_{name}_cap = 0; }}");
                    }
                    let _ = writeln!(self.out, "{pad}v_{name} = {rhs};");
                } else {
                    if let Some(top) = self.local_scopes.last_mut() { top.insert(name.clone()); }
                    let _ = writeln!(self.out, "{pad}SSVal v_{name} = {rhs};");
                    if self.str_builders.contains(name) {
                        let _ = writeln!(self.out, "{pad}size_t v_{name}_cap = 0;");
                    }
                }
            }
            Stmt::LockVar { name, .. } => {
                self.locked_vars.insert(name.clone());
            }
            Stmt::Assign { target, value, .. } => match target {
                AssignTarget::Var(name) => {
                    if self.locked_vars.contains(name) {
                        let _ = writeln!(self.out, "{pad}ss_throw(\"Cannot assign to locked variable\");");
                    }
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
                    } else if self.str_builders.contains(name) {
                        if let Expr::Binary { left, op: BinaryOp::Add, right, .. } = value
                            && let Expr::Ident(ln, _) = left.as_ref()
                            && ln == name
                        {
                            let rhs = self.emit_expr(right)?;
                            let _ = writeln!(self.out, "{pad}ss_str_append_cap(&v_{name}, &v_{name}_cap, {rhs});");
                        } else {
                            let rhs = self.emit_expr(value)?;
                            let _ = writeln!(self.out, "{pad}if (v_{name}_cap > 0) {{ free(v_{name}.as.s); v_{name}_cap = 0; }}");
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
                let _ = writeln!(self.out, "{pad}{{ SSVal _rv = {wrapped}; ss_call_depth--; return _rv; }}");
            }
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                let _ = writeln!(self.out, "{pad}if ((ss_try_depth_save[ss_try_top] = ss_call_depth), setjmp(ss_try_stack[ss_try_top++]) == 0) {{");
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
            Expr::Str(s, _) | Expr::RawStr(s, _) => format!("ss_str_len({}, {}ULL)", c_escape_str(s), s.len()),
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
                        FStrPart::Text(t) => format!("ss_str_len({}, {}ULL)", c_escape_str(t), t.len()),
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
                    BinaryOp::Pow | BinaryOp::In | BinaryOp::NotIn => return Err(SpadeError::compile("Native AOT fallback", None)),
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
            Expr::Spread { span, .. } | Expr::Lambda { span, .. } => {
                return Err(SpadeError::compile(
                    "Native AOT build does not yet support spread/lambda expressions; use `spadescript run`",
                    Some(*span),
                ));
            }
            Expr::Random { min, max, seed, .. } => {
                let min_c = self.emit_expr(min)?;
                let max_c = self.emit_expr(max)?;
                if let Some(se) = seed {
                    let seed_c = self.emit_expr(se)?;
                    format!("({{ ss_seed_rng({seed_c}); ss_random({min_c}, {max_c}); }})")
                } else {
                    format!("ss_random({min_c}, {max_c})")
                }
            }
            Expr::TimerRead { id, .. } => format!("ss_timer_read({})", self.emit_expr(id)?),
            Expr::TimerCmd { id, action, .. } => {
                let idc = self.emit_expr(id)?;
                if action == "start" { format!("({{ ss_timer_start({idc}); ss_null(); }})") }
                else { format!("({{ ss_timer_clear({idc}); ss_null(); }})") }
            }
            Expr::Ternary { cond, then_expr, else_expr, .. } => {
                let cc = self.emit_cond_bool(cond)?;
                let te = self.emit_expr(then_expr)?;
                let ee = self.emit_expr(else_expr)?;
                format!("(({cc}) ? ({te}) : ({ee}))")
            }
            Expr::Member { object, field, .. } => {
                let o = self.emit_expr(object)?;
                if field == "Filter" || field == "filter" || field == "Map" || field == "map" {
                    return Err(SpadeError::compile(
                        format!("Native AOT build does not yet support '.{field}'; use `spadescript run`"),
                        Some(expr.span()),
                    ));
                }
                if field == "dic" {
                    o
                } else {
                    format!("ss_dic_get(({o}).as.dic, {field:?})")
                }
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
                        "wait" | "branch_event" | "error" => {
                            return Err(SpadeError::compile(
                                format!("Native AOT build does not yet support '{name}'; use `spadescript run`"),
                                Some(expr.span()),
                            ));
                        }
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
                        other if crate::commands::lookup_command(other).is_some() => {
                            let def = crate::commands::lookup_command(other).unwrap();
                            if let Some(emit_fn) = def.c_emit {
                                let mut c_args = Vec::with_capacity(args.len());
                                for a in args {
                                    let e = match a { CallArg::Positional(ex) | CallArg::Named { value: ex, .. } => self.emit_expr(ex)? };
                                    c_args.push(e);
                                }
                                return emit_fn(&c_args);
                            }
                            return Err(SpadeError::compile(format!("Custom command '{other}' uses FastVM"), Some(expr.span())));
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
                if label.is_some() || matches!(forced_type, Some(t) if t != &ValueType::Int) {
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
                let ok_ty = forced_type.is_none() || forced_type.as_ref() == Some(&ValueType::Int);
                let ok_init = match init { Some(e) => is_int_expr_with(e, ints), None => forced_type.as_ref() == Some(&ValueType::Int) };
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
                let ok_ty = forced_type.is_none() || forced_type.as_ref() == Some(&ValueType::Int);
                let ok_init = match init { Some(e) => is_int_expr_with(e, ints), None => forced_type.as_ref() == Some(&ValueType::Int) };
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

fn expr_mentions_ident(expr: &Expr, target: &str) -> bool {
    let mut ids = HashSet::new();
    mark_expr_idents(expr, &mut ids);
    ids.contains(target)
}

fn mark_expr_idents(expr: &Expr, out: &mut HashSet<String>) {
    match expr {
        Expr::Ident(n, _) => { out.insert(n.clone()); }
        Expr::Spread { expr, .. } | Expr::Unary { expr, .. } | Expr::Dbg { expr, .. }
        | Expr::Cast { expr, .. } | Expr::TypeOf(expr, _) => mark_expr_idents(expr, out),
        Expr::Lambda { param, body, .. } => { out.insert(param.clone()); mark_expr_idents(body, out); }
        Expr::ListLit(items, _) => for it in items { mark_expr_idents(it, out); },
        Expr::DicLit(pairs, _) => for (k, v) in pairs { mark_expr_idents(k, out); mark_expr_idents(v, out); },
        Expr::FString(parts, _) => for p in parts {
            if let FStrPart::Interp(e) = p { mark_expr_idents(e, out); }
        },
        Expr::Binary { left, right, .. } | Expr::NullCoalesce { left, right, .. } => {
            mark_expr_idents(left, out); mark_expr_idents(right, out);
        }
        Expr::Member { object, .. } | Expr::SafeMember { object, .. } => mark_expr_idents(object, out),
        Expr::Ternary { cond, then_expr, else_expr, .. } => {
            mark_expr_idents(cond, out); mark_expr_idents(then_expr, out); mark_expr_idents(else_expr, out);
        }
        Expr::Match { scrutinee, arms, .. } => {
            mark_expr_idents(scrutinee, out);
            for (pat, body) in arms {
                if let Some(pe) = pat { mark_expr_idents(pe, out); }
                mark_expr_idents(body, out);
            }
        }
        Expr::BracketCall { callee, args, .. } => {
            mark_expr_idents(callee, out);
            for a in args {
                match a {
                    CallArg::Positional(e) | CallArg::Named { value: e, .. } => mark_expr_idents(e, out),
                }
            }
        }
        Expr::FileOp { args, .. } => for a in args { mark_expr_idents(&a.value, out); },
        Expr::Random { min, max, seed, .. } => {
            mark_expr_idents(min, out); mark_expr_idents(max, out);
            if let Some(s) = seed { mark_expr_idents(s, out); }
        }
        Expr::TimerRead { id, .. } | Expr::TimerCmd { id, .. } | Expr::KeyQuery { key: id, .. } => mark_expr_idents(id, out),
        Expr::FindExpr { needle, haystack, .. } => { mark_expr_idents(needle, out); mark_expr_idents(haystack, out); }
        Expr::SeparateExpr { target, start, end, .. } => {
            mark_expr_idents(target, out); mark_expr_idents(start, out); mark_expr_idents(end, out);
        }
        Expr::RangeExpr { start, end, .. } => { mark_expr_idents(start, out); mark_expr_idents(end, out); }
        Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _)
        | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _)
        | Expr::MouseQuery { .. } | Expr::SubfunctionName(_) | Expr::LabelRoot(_) | Expr::ApiRoot(_) => {}
    }
}

fn mark_stmt_all_idents(stmt: &Stmt, out: &mut HashSet<String>) {
    match stmt {
        Stmt::VarDecl { name, init, .. } => {
            out.insert(name.clone());
            if let Some(e) = init { mark_expr_idents(e, out); }
        }
        Stmt::LockVar { name, .. } => { out.insert(name.clone()); }
        Stmt::Assign { target, value, .. } => {
            match target {
                AssignTarget::Var(n) => { out.insert(n.clone()); }
                AssignTarget::Field { object, .. } => mark_expr_idents(object, out),
                AssignTarget::Index { object, index } => { mark_expr_idents(object, out); mark_expr_idents(index, out); }
            }
            mark_expr_idents(value, out);
        }
        Stmt::If { branches, else_branch, .. } => {
            for (c, b) in branches {
                if let Some(ce) = c { mark_expr_idents(ce, out); }
                for s in b { mark_stmt_all_idents(s, out); }
            }
            if let Some(eb) = else_branch { for s in eb { mark_stmt_all_idents(s, out); } }
        }
        Stmt::While { cond, body, .. } => {
            mark_expr_idents(cond, out);
            for s in body { mark_stmt_all_idents(s, out); }
        }
        Stmt::Loop { count, body, .. } => {
            mark_expr_idents(count, out);
            for s in body { mark_stmt_all_idents(s, out); }
        }
        Stmt::ForIn { var_name, iterable, body, .. } => {
            out.insert(var_name.clone());
            mark_expr_idents(iterable, out);
            for s in body { mark_stmt_all_idents(s, out); }
        }
        Stmt::UnpackVarDecl { names, init, .. } => {
            for n in names { out.insert(n.clone()); }
            mark_expr_idents(init, out);
        }
        Stmt::Assert { cond, msg, .. } => {
            mark_expr_idents(cond, out);
            if let Some(m) = msg { mark_expr_idents(m, out); }
        }
        Stmt::GotoLine { target_line, target_col, stop_at, .. } => {
            mark_expr_idents(target_line, out); mark_expr_idents(target_col, out);
            if let Some(sa) = stop_at { mark_expr_idents(sa, out); }
        }
        Stmt::Return { value, .. } => { if let Some(v) = value { mark_expr_idents(v, out); } }
        Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
            out.insert(err_var.clone());
            for s in try_body { mark_stmt_all_idents(s, out); }
            for s in handle_body { mark_stmt_all_idents(s, out); }
        }
        Stmt::ExprStmt { expr, .. } => mark_expr_idents(expr, out),
        Stmt::BracketBlockCall { callee, args, block, .. } => {
            mark_expr_idents(callee, out);
            for a in args {
                match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => mark_expr_idents(e, out), }
            }
            for s in block { mark_stmt_all_idents(s, out); }
        }
        Stmt::SetDecl { cases, .. } => {
            for (e, body) in cases {
                mark_expr_idents(e, out);
                for s in body { mark_stmt_all_idents(s, out); }
            }
        }
        Stmt::DefineFn(d) => {
            for s in &d.body { mark_stmt_all_idents(s, out); }
        }
        Stmt::ProgramInit { body, .. } | Stmt::EventDecl { body, .. } | Stmt::BracketDef { body, .. } => {
            for s in body { mark_stmt_all_idents(s, out); }
        }
        Stmt::LabelAssign { target_var, init, .. } => {
            if let Some(tv) = target_var { out.insert(tv.clone()); }
            if let Some(e) = init { mark_expr_idents(e, out); }
        }
        _ => {}
    }
}

fn mark_expr_non_builder_uses(expr: &Expr, disq: &mut HashSet<String>) {
    match expr {
        Expr::Ident(n, _) => { disq.insert(n.clone()); }
        Expr::BracketCall { callee, args, .. } => {
            if matches!(callee.as_ref(), Expr::Ident(fn_name, _) if fn_name == "len" || fn_name == "write") {
                for a in args {
                    let e = match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => e };
                    if !matches!(e, Expr::Ident(_, _)) {
                        mark_expr_non_builder_uses(e, disq);
                    }
                }
            } else {
                mark_expr_non_builder_uses(callee, disq);
                for a in args {
                    let e = match a { CallArg::Positional(e) | CallArg::Named { value: e, .. } => e };
                    mark_expr_non_builder_uses(e, disq);
                }
            }
        }
        Expr::FString(parts, _) => {
            for p in parts {
                if let FStrPart::Interp(e) = p && !matches!(e, Expr::Ident(_, _)) {
                    mark_expr_non_builder_uses(e, disq);
                }
            }
        }
        Expr::Binary { left, op, right, .. } => {
            if matches!(op, BinaryOp::Eq | BinaryOp::Neq | BinaryOp::Lt | BinaryOp::Gt | BinaryOp::Lte | BinaryOp::Gte) {
                if !matches!(left.as_ref(), Expr::Ident(_, _)) { mark_expr_non_builder_uses(left, disq); }
                if !matches!(right.as_ref(), Expr::Ident(_, _)) { mark_expr_non_builder_uses(right, disq); }
            } else {
                mark_expr_non_builder_uses(left, disq);
                mark_expr_non_builder_uses(right, disq);
            }
        }
        Expr::Spread { expr, .. } | Expr::Unary { expr, .. } | Expr::Dbg { expr, .. }
        | Expr::Cast { expr, .. } | Expr::TypeOf(expr, _) => mark_expr_non_builder_uses(expr, disq),
        Expr::Lambda { param, body, .. } => { disq.insert(param.clone()); mark_expr_non_builder_uses(body, disq); }
        Expr::ListLit(items, _) => for it in items { mark_expr_non_builder_uses(it, disq); },
        Expr::DicLit(pairs, _) => for (k, v) in pairs {
            mark_expr_non_builder_uses(k, disq); mark_expr_non_builder_uses(v, disq);
        },
        Expr::NullCoalesce { left, right, .. } => {
            mark_expr_non_builder_uses(left, disq); mark_expr_non_builder_uses(right, disq);
        }
        Expr::Member { object, .. } | Expr::SafeMember { object, .. } => mark_expr_non_builder_uses(object, disq),
        Expr::Ternary { cond, then_expr, else_expr, .. } => {
            mark_expr_non_builder_uses(cond, disq);
            mark_expr_non_builder_uses(then_expr, disq);
            mark_expr_non_builder_uses(else_expr, disq);
        }
        Expr::Match { scrutinee, arms, .. } => {
            mark_expr_non_builder_uses(scrutinee, disq);
            for (pat, body) in arms {
                if let Some(pe) = pat { mark_expr_non_builder_uses(pe, disq); }
                mark_expr_non_builder_uses(body, disq);
            }
        }
        Expr::FileOp { args, .. } => for a in args { mark_expr_non_builder_uses(&a.value, disq); },
        Expr::Random { min, max, seed, .. } => {
            mark_expr_non_builder_uses(min, disq); mark_expr_non_builder_uses(max, disq);
            if let Some(s) = seed { mark_expr_non_builder_uses(s, disq); }
        }
        Expr::TimerRead { id, .. } | Expr::TimerCmd { id, .. } | Expr::KeyQuery { key: id, .. } => mark_expr_non_builder_uses(id, disq),
        Expr::FindExpr { needle, haystack, .. } => {
            mark_expr_non_builder_uses(needle, disq); mark_expr_non_builder_uses(haystack, disq);
        }
        Expr::SeparateExpr { target, start, end, .. } => {
            mark_expr_non_builder_uses(target, disq); mark_expr_non_builder_uses(start, disq); mark_expr_non_builder_uses(end, disq);
        }
        Expr::RangeExpr { start, end, .. } => {
            mark_expr_non_builder_uses(start, disq); mark_expr_non_builder_uses(end, disq);
        }
        Expr::Int(_, _) | Expr::Float(_, _) | Expr::Str(_, _) | Expr::RawStr(_, _)
        | Expr::Bool(_, _) | Expr::Null(_) | Expr::TypeDefault(_, _)
        | Expr::MouseQuery { .. } | Expr::SubfunctionName(_) | Expr::LabelRoot(_) | Expr::ApiRoot(_) => {}
    }
}

fn scan_str_builders(
    stmts: &[Stmt],
    decls: &mut HashMap<String, usize>,
    str_inits: &mut HashSet<String>,
    has_self_append: &mut HashSet<String>,
    disq: &mut HashSet<String>,
) {
    for stmt in stmts {
        match stmt {
            Stmt::VarDecl { name, forced_type, init, .. } => {
                *decls.entry(name.clone()).or_insert(0) += 1;
                let ty_ok = forced_type.is_none() || forced_type.as_ref() == Some(&ValueType::Str);
                let init_ok = match init {
                    None => forced_type.as_ref() == Some(&ValueType::Str),
                    Some(e) => {
                        mark_expr_non_builder_uses(e, disq);
                        !expr_mentions_ident(e, name) && matches!(e, Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::TypeDefault(ValueType::Str, _))
                    }
                };
                if ty_ok && init_ok { str_inits.insert(name.clone()); } else { disq.insert(name.clone()); }
            }
            Stmt::Assign { target, value, .. } => match target {
                AssignTarget::Var(name) => {
                    if let Expr::Binary { left, op: BinaryOp::Add, right, .. } = value
                        && let Expr::Ident(ln, _) = left.as_ref()
                        && ln == name
                    {
                        if expr_mentions_ident(right, name) { disq.insert(name.clone()); }
                        else { has_self_append.insert(name.clone()); }
                        mark_expr_non_builder_uses(right, disq);
                    } else {
                        if !matches!(value, Expr::Str(_, _) | Expr::RawStr(_, _) | Expr::TypeDefault(ValueType::Str, _)) {
                            disq.insert(name.clone());
                        }
                        mark_expr_non_builder_uses(value, disq);
                    }
                }
                AssignTarget::Field { object, .. } => {
                    mark_expr_non_builder_uses(object, disq);
                    mark_expr_non_builder_uses(value, disq);
                }
                AssignTarget::Index { object, index } => {
                    mark_expr_non_builder_uses(object, disq);
                    mark_expr_non_builder_uses(index, disq);
                    mark_expr_non_builder_uses(value, disq);
                }
            },
            Stmt::If { branches, else_branch, .. } => {
                for (c, b) in branches {
                    if let Some(ce) = c { mark_expr_non_builder_uses(ce, disq); }
                    scan_str_builders(b, decls, str_inits, has_self_append, disq);
                }
                if let Some(eb) = else_branch { scan_str_builders(eb, decls, str_inits, has_self_append, disq); }
            }
            Stmt::While { cond, body, .. } => {
                mark_expr_non_builder_uses(cond, disq);
                scan_str_builders(body, decls, str_inits, has_self_append, disq);
            }
            Stmt::Loop { count, body, .. } => {
                mark_expr_non_builder_uses(count, disq);
                scan_str_builders(body, decls, str_inits, has_self_append, disq);
            }
            Stmt::AttemptHandle { try_body, err_var, handle_body, .. } => {
                disq.insert(err_var.clone());
                scan_str_builders(try_body, decls, str_inits, has_self_append, disq);
                scan_str_builders(handle_body, decls, str_inits, has_self_append, disq);
            }
            Stmt::ExprStmt { expr, .. } => mark_expr_non_builder_uses(expr, disq),
            Stmt::Assert { cond, msg, .. } => {
                mark_expr_non_builder_uses(cond, disq);
                if let Some(m) = msg { mark_expr_non_builder_uses(m, disq); }
            }
            Stmt::GotoLine { target_line, target_col, stop_at, .. } => {
                mark_expr_non_builder_uses(target_line, disq);
                mark_expr_non_builder_uses(target_col, disq);
                if let Some(sa) = stop_at { mark_expr_non_builder_uses(sa, disq); }
            }
            Stmt::Return { value, .. } => {
                if let Some(v) = value { mark_expr_non_builder_uses(v, disq); }
            }
            other => mark_stmt_all_idents(other, disq),
        }
    }
}

fn infer_str_builders(stmts: &[Stmt], banned: &HashSet<String>) -> HashSet<String> {
    let mut decls = HashMap::new();
    let mut str_inits = HashSet::new();
    let mut has_self_append = HashSet::new();
    let mut disq = banned.clone();
    scan_str_builders(stmts, &mut decls, &mut str_inits, &mut has_self_append, &mut disq);
    has_self_append
        .into_iter()
        .filter(|n| decls.get(n).copied() == Some(1) && str_inits.contains(n) && !disq.contains(n))
        .collect()
}

fn infer_str_builders_fn(body: &[Stmt], params: &[ParamSpec], globals: &HashSet<String>) -> HashSet<String> {
    let mut banned = globals.clone();
    for p in params {
        let pn = match p { ParamSpec::Positional(s) => s, ParamSpec::NamedAlias { local_name, .. } => local_name };
        banned.insert(pn.clone());
    }
    infer_str_builders(body, &banned)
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
            0x00 => out.push_str("\\000"),
            other => { let _ = write!(out, "\\x{other:02x}"); }
        }
    }
    out.push('"');
    out
}


pub fn build_native_shared_object(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    let h_code = compile_to_c_header(&src, src_path.parent())?;
    static NEXT_SO_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let seq = NEXT_SO_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let c_tmp = std::env::temp_dir().join(format!("spadescript_so_{}_{}.c", std::process::id(), seq));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let cc = find_c_compiler();
    let is_tcc = cc.to_ascii_lowercase().contains("tcc");
    let mut cmd = Command::new(&cc);
    cmd.arg("-shared");
    if !cfg!(windows) {
        cmd.arg("-fPIC");
    }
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
    let _ = fs::write(out_path.with_extension("h"), h_code);
    Ok(())
}

pub fn build_native_windows_dll(src_path: &Path, out_path: &Path) -> Result<(), SpadeError> {
    let src = fs::read_to_string(src_path)
        .map_err(|e| SpadeError::compile(format!("Failed to read '{}': {e}", src_path.display()), None))?;
    let c_code = compile_to_c(&src, src_path.parent())?;
    let h_code = compile_to_c_header(&src, src_path.parent())?;
    static NEXT_DLL_TMP_ID: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
    let seq = NEXT_DLL_TMP_ID.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let c_tmp = std::env::temp_dir().join(format!("spadescript_dll_{}_{}.c", std::process::id(), seq));
    fs::write(&c_tmp, &c_code)
        .map_err(|e| SpadeError::compile(format!("Failed to write temp C file: {e}"), None))?;

    let mingw = find_mingw_compiler();
    let mut cmd = Command::new(&mingw);
    cmd.args([
        "-shared",
        "-O3",
        "-std=c11",
        "-Wno-unused-function",
        "-Wno-unused-variable",
        "-Wno-unused-but-set-variable",
    ]);
    cmd.arg(&c_tmp).arg("-o").arg(out_path);
    let status = cmd
        .status()
        .map_err(|e| SpadeError::compile(format!("Failed to invoke MinGW compiler '{mingw}': {e}"), None))?;

    let _ = fs::remove_file(&c_tmp);
    if !status.success() {
        return Err(SpadeError::compile(format!("MinGW compiler '{mingw}' failed with status {status}"), None));
    }
    let _ = fs::write(out_path.with_extension("h"), h_code);
    Ok(())
}

fn find_mingw_compiler() -> String {
    if let Ok(cc) = std::env::var("CROSS_CC") && !cc.is_empty() { return cc; }
    for c in ["x86_64-w64-mingw32-gcc", "/usr/bin/x86_64-w64-mingw32-gcc", "gcc"] {
        if Command::new(c).arg("--version").output().is_ok() {
            return c.to_string();
        }
    }
    "x86_64-w64-mingw32-gcc".to_string()
}
