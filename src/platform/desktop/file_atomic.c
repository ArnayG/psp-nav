/* Atomic whole-file replace (stdio + POSIX rename). See file_atomic.h. */
#include "file_atomic.h"
#include <stdio.h>
#include <unistd.h>

int pn_write_file_atomic(const char *path, const void *data, size_t size, size_t max_write) {
    char tmp[1024];
    FILE *f;
    size_t want = size < max_write ? size : max_write, w;
    int ok, n = snprintf(tmp, sizeof(tmp), "%s" PN_ATOMIC_TMP_SUFFIX, path);
    if (n <= 0 || n >= (int)sizeof(tmp)) return -1;
    f = fopen(tmp, "wb");
    if (!f) return -1;
    w = want ? fwrite(data, 1, want, f) : 0;
    ok = w == size;
    if (fflush(f) != 0) ok = 0;
    if (ok && fsync(fileno(f)) != 0) ok = 0;
    if (fclose(f) != 0) ok = 0;
    if (!ok || rename(tmp, path) != 0) { remove(tmp); return -1; }
    return 0;
}
