#ifndef SPADESCRIPT_H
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
char *ss_get_metadata_json(const char *src);
void ss_string_free(char *ptr);

#ifdef __cplusplus
}
#endif

#endif /* SPADESCRIPT_H */
