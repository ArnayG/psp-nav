/* Atomic whole-file replace for the stdio platforms (desktop build and the unit-test stubs). */
#ifndef PN_FILE_ATOMIC_H
#define PN_FILE_ATOMIC_H
#include <stddef.h>

#define PN_ATOMIC_TMP_SUFFIX ".tmp"

/* Write data to "<path>.tmp", flush it, then rename it over path, so readers see either the old file
 * or the complete new one. On any failure the temp file is removed and path is left untouched.
 * max_write limits how many bytes are actually written (tests inject a short write with it; pass
 * (size_t)-1 normally). 0 = ok. */
int pn_write_file_atomic(const char *path, const void *data, size_t size, size_t max_write);
#endif
