/* Minimal stdio implementation of the plat.h file/memory functions for unit tests. */
#include "../src/platform/plat.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void plat_log(const char *fmt, ...) { va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap); fputc('\n', stderr); }
void *plat_alloc_aligned(size_t size) { void *p = NULL; return posix_memalign(&p, 16, size ? size : 16) ? NULL : p; }
void plat_free_aligned(void *p) { free(p); }
void plat_cache_flush(const void *p, size_t size) { (void)p; (void)size; }
void *plat_load_file(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    long len;
    char *b;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); len = ftell(f); fseek(f, 0, SEEK_SET);
    b = plat_alloc_aligned((size_t)len + 1);
    if (fread(b, 1, (size_t)len, f) != (size_t)len) { fclose(f); free(b); return NULL; }
    b[len] = 0;
    fclose(f);
    if (n) *n = (size_t)len;
    return b;
}
struct PlatFile { FILE *f; };
PlatFile *plat_fopen(const char *path) { FILE *f = fopen(path, "rb"); PlatFile *p; if (!f) return NULL; p = malloc(sizeof(*p)); p->f = f; return p; }
int plat_fread_at(PlatFile *f, uint32_t off, void *dst, uint32_t n) { if (fseek(f->f, (long)off, SEEK_SET)) return -1; return (int)fread(dst, 1, n, f->f); }
void plat_fclose(PlatFile *f) { fclose(f->f); free(f); }
/* render-path stubs (chunks.c / prof.c) */
#include <time.h>
void r_world_light(uint32_t abgr) { (void)abgr; }
double plat_time(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
int plat_frame_index(void) { return 0; }
int r_mesh_format(void) { return 0; /* MESH_F32 */ }
static int g_async_result = -1, g_async_pending;
int plat_fread_async(PlatFile *f, uint32_t off, void *dst, uint32_t n) { g_async_result = plat_fread_at(f, off, dst, n); g_async_pending = 1; return g_async_result < 0 ? -1 : 0; }
int plat_fread_poll(PlatFile *f, int wait) { (void)f; (void)wait; if (!g_async_pending) return -1; g_async_pending = 0; return g_async_result; }
int plat_write_file(const char *path, const void *d, size_t n) { FILE *f = fopen(path, "wb"); size_t w; if (!f) return -1; w = fwrite(d, 1, n, f); fclose(f); return w == n ? 0 : -1; }
#include <sys/stat.h>
int plat_mkdir(const char *path) { struct stat st; if (stat(path, &st) == 0) return S_ISDIR(st.st_mode) ? 0 : -1; return mkdir(path, 0777) == 0 ? 0 : -1; }
int64_t plat_utc_time(void) { return (int64_t)time(NULL); }
int plat_local_time(int *hour, int *minute) { *hour = 19; *minute = 42; return 0; }
