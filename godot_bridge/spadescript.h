#ifndef SPADESCRIPT_H
#define SPADESCRIPT_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct SsHandle SsHandle;

SsHandle *ss_create(void);
void ss_destroy(SsHandle *handle);

const char *ss_last_error(const SsHandle *handle);
const char *ss_last_output(const SsHandle *handle);

int ss_set_base_dir(SsHandle *handle, const char *dir);
int ss_load_source(SsHandle *handle, const char *src);
int ss_load_ssbc(SsHandle *handle, const uint8_t *bytes, size_t len);
int ss_run_loaded(SsHandle *handle);
int ss_eval_captured(SsHandle *handle, const char *src);

char *ss_emit_c_alloc(SsHandle *handle, const char *src);
void ss_free_c_string(char *s);

int ss_set_step_mode(SsHandle *handle, int mode);
int ss_set_step_param(SsHandle *handle, double param);
int ss_step_f64_buffer(SsHandle *handle, double dt, double *buf, size_t len);

uint64_t ss_tick_count(const SsHandle *handle);
double ss_total_time(const SsHandle *handle);

#ifdef __cplusplus
}
#endif

#endif /* SPADESCRIPT_H */
