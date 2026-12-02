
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

static SSVal v_pi, v_e;
static SSVal fn_greet(SSVal v_who, SSVal v_feel);
static SSVal fn_initalize(void);
static SSVal fn_greet(SSVal v_who, SSVal v_feel) {
  return ss_add(ss_add(ss_add(ss_add(ss_str(""), ss_str("Hello ")), ss_cast_str(v_who)), ss_str("! Mood: ")), ss_cast_str(v_feel));
  return ss_null();
}
static SSVal fn_initalize(void) {
  SSVal v_items = ({ SSList *_l0 = ss_list_new_cap(4); ss_list_push(_l0, ss_str("spade")); ss_list_push(_l0, ss_str("script")); ss_list_val(_l0); });
  (void)(({ SSVal _o = v_items; ss_list_push(_o.as.list, ss_str("rust")); _o; }));
  (void)(ss_write(fn_greet(ss_str("World"), ss_str("awesome"))));
  (void)(ss_write(ss_add(ss_add(ss_add(ss_add(ss_str(""), ss_str("sqrt(25) = ")), ss_cast_str(ss_math_sqrt(ss_int(25LL)))), ss_str(", items = ")), ss_cast_str(v_items))));
  return ss_null();
}
static void ss_top_level(void) {
  v_pi = ss_float(3.14159265358979312);
  v_e = ss_float(2.71828182845904509);
}
int main(void) {
  ss_top_level();
  fn_initalize();
  return 0;
}
