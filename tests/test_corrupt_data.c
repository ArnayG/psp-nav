/* Corrupt-data robustness test: every reader of Memory Stick data (pack index, tile validation and
 * iteration, chunk validation plus the real chunk streamer, heightfield, textures, JSON, config.ini) is fed many
 * thousands of systematically damaged variants of valid files. A variant may be rejected or accepted;
 * it must never crash, read out of bounds or perform an unaligned 16/32-bit load. Built with
 * -fsanitize=address,undefined (tests/corrupt.mk), so any such access aborts the run.
 *
 * Usage: test_corrupt_data <testdata dir>      (testdata from tools/make_testdata.py)
 * Fixed seed: a failure reproduces exactly. Regression cases for each issue found are in regress_*. */
#define _DARWIN_C_SOURCE 1   /* MAP_ANON with _POSIX_C_SOURCE (macOS) */
#define _DEFAULT_SOURCE 1    /* MAP_ANON (glibc) */
#include "../src/core/config.h"
#include "../src/core/json.h"
#include "../src/data/pak.h"
#include "../src/data/textures.h"
#include "../src/data/model.h"
#include "../src/world3d/chunks.h"
#include <float.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static int g_fail, g_pass;
#define CHECK(c, ...) do { if (c) g_pass++; else { g_fail++; if (g_fail < 50) { printf("FAIL %s:%d [%s #%ld]: ", __FILE__, __LINE__, g_fmt, g_variant); printf(__VA_ARGS__); printf("\n"); } } } while (0)
static const char *g_fmt = "";
static long g_variant;

/* ================= memory-backed platform layer (any path except /nonexistent* opens g_vf) ================= */
static const uint8_t *g_vf;
static size_t g_vf_n;
static char *g_out;            /* last plat_write_file */
static size_t g_out_n;
static int g_open_files;
void plat_log(const char *fmt, ...) { (void)fmt; }
/* Out-of-bounds detection. With AddressSanitizer every allocation is exact. Where ASan cannot run (the
 * Apple clang 17 ASan runtime hangs at start-up on macOS 26, see tests/corrupt.mk), buffers handed to the
 * readers come from guard_alloc instead: the buffer ends at (or, when the reader needs 2/4/16-byte
 * alignment, at most align-1 bytes before) a PROT_NONE page, so reading past the end faults at once. */
#if defined(__has_feature)
#if __has_feature(address_sanitizer)
#define HAVE_ASAN 1
#endif
#endif
#if defined(__SANITIZE_ADDRESS__)
#define HAVE_ASAN 1
#endif
#ifndef HAVE_ASAN
#include <sys/mman.h>
#include <unistd.h>
typedef struct { void *p, *base; size_t len; } GuardRec;
static GuardRec g_guard[64];
static void *guard_alloc(size_t n, size_t align, size_t phase) {
    size_t pg = (size_t)sysconf(_SC_PAGESIZE), len = ((n + align + pg - 1) / pg + 1) * pg, i;
    uint8_t *base, *end, *p;
    base = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    if (base == MAP_FAILED) return NULL;
    end = base + len - pg;
    mprotect(end, pg, PROT_NONE);
    p = end - n;
    while (((uintptr_t)p % align) != phase % align) p--;
    for (i = 0; i < 64; i++) if (!g_guard[i].p) { g_guard[i].p = p; g_guard[i].base = base; g_guard[i].len = len; return p; }
    munmap(base, len);
    return NULL;
}
static int guard_free(void *p) {
    size_t i;
    for (i = 0; p && i < 64; i++) if (g_guard[i].p == p) { munmap(g_guard[i].base, g_guard[i].len); g_guard[i].p = NULL; return 1; }
    return 0;
}
#else
static int guard_free(void *p) { (void)p; return 0; }
#endif
void *plat_alloc_aligned(size_t size) { void *p = NULL; return posix_memalign(&p, 16, size ? size : 1) ? NULL : p; }
void plat_free_aligned(void *p) { if (!guard_free(p)) free(p); }
void plat_cache_flush(const void *p, size_t size) { (void)p; (void)size; }
static int vf_missing(const char *path) { return !path || !g_vf || !strncmp(path, "/nonexistent", 12); }
void *plat_load_file(const char *path, size_t *n) {
    char *b;
    if (vf_missing(path)) return NULL;
#ifdef HAVE_ASAN
    b = plat_alloc_aligned(g_vf_n + 1);                /* exact size + NUL, like the real loaders */
#else
    b = guard_alloc(g_vf_n + 1, 16, 0);                /* 16-aligned like the real loaders, guard page after */
#endif
    if (!b) return NULL;
    memcpy(b, g_vf, g_vf_n);
    b[g_vf_n] = 0;
    if (n) *n = g_vf_n;
    return b;
}
int plat_write_file(const char *path, const void *d, size_t n) {
    (void)path;
    free(g_out);
    g_out = malloc(n + 1);
    if (!g_out) return -1;
    memcpy(g_out, d, n);
    g_out[n] = 0;
    g_out_n = n;
    return 0;
}
struct PlatFile { int magic; };
PlatFile *plat_fopen(const char *path) {
    PlatFile *f;
    if (vf_missing(path)) return NULL;
    f = malloc(sizeof(*f));
    f->magic = 0x5046;
    g_open_files++;
    return f;
}
int plat_fread_at(PlatFile *f, uint32_t off, void *dst, uint32_t n) {
    if (!f || f->magic != 0x5046) return -1;
    if (off >= g_vf_n) return 0;
    if (n > g_vf_n - off) n = (uint32_t)(g_vf_n - off);
    memcpy(dst, g_vf + off, n);
    return (int)n;
}
void plat_fclose(PlatFile *f) { if (f) { f->magic = 0; g_open_files--; free(f); } }
double plat_time(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
int plat_frame_index(void) { return 0; }
int r_mesh_format(void) { return 0; }
static int g_async_result = -1, g_async_pending;
int plat_fread_async(PlatFile *f, uint32_t off, void *dst, uint32_t n) { g_async_result = plat_fread_at(f, off, dst, n); g_async_pending = 1; return g_async_result < 0 ? -1 : 0; }
int plat_fread_poll(PlatFile *f, int wait) { (void)f; (void)wait; if (!g_async_pending) return -1; g_async_pending = 0; return g_async_result; }

/* ================= helpers ================= */
static uint64_t g_rng = 0x2545F4914F6CDD1Dull;          /* fixed seed */
static uint32_t rnd(void) { g_rng ^= g_rng << 13; g_rng ^= g_rng >> 7; g_rng ^= g_rng << 17; return (uint32_t)(g_rng >> 32); }
static uint32_t rndn(uint32_t n) { return n ? rnd() % n : 0; }

typedef struct { uint8_t *d; size_t n, cap; } Buf;
static void buf_put(Buf *b, const void *p, size_t n) {
    if (b->n + n > b->cap) { b->cap = (b->n + n) * 2 + 64; b->d = realloc(b->d, b->cap); }
    memcpy(b->d + b->n, p, n);
    b->n += n;
}
static void buf_u8(Buf *b, uint8_t v) { buf_put(b, &v, 1); }
static void buf_u16(Buf *b, uint16_t v) { buf_put(b, &v, 2); }
static void buf_u32(Buf *b, uint32_t v) { buf_put(b, &v, 4); }
static void buf_f(Buf *b, float v) { buf_put(b, &v, 4); }
static void buf_align(Buf *b, size_t a) { while (b->n % a) buf_u8(b, 0); }

static uint8_t *load(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    long len;
    uint8_t *b;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); len = ftell(f); fseek(f, 0, SEEK_SET);
    b = malloc((size_t)len + 1);
    if (fread(b, 1, (size_t)len, f) != (size_t)len) { fclose(f); free(b); return NULL; }
    fclose(f);
    *n = (size_t)len;
    return b;
}

/* Copy into a buffer of exactly n bytes (16-aligned base + misalign) so ASan flags any byte past the end. */
typedef struct { void *base; uint8_t *p; } Exact;
static Exact exact(const uint8_t *d, size_t n, size_t misalign) {
    Exact e;
#ifdef HAVE_ASAN
    e.base = plat_alloc_aligned(n + misalign);
    e.p = (uint8_t *)e.base + misalign;
#else
    e.p = guard_alloc(n, 16, misalign);
    e.base = e.p;
#endif
    if (n) memcpy(e.p, d, n);
    return e;
}

static int finitef(float f) { return f - f == 0; }

/* ================= structural field maps (where the interesting numbers live) ================= */
typedef struct { uint32_t off; uint8_t w; uint8_t isf; } Field;
typedef struct { Field *f; int n, cap; } Fields;
static void fadd(Fields *fs, uint32_t off, int w, int isf) {
    if (fs->n == fs->cap) { fs->cap = fs->cap * 2 + 32; fs->f = realloc(fs->f, fs->cap * sizeof(Field)); }
    fs->f[fs->n].off = off; fs->f[fs->n].w = (uint8_t)w; fs->f[fs->n].isf = (uint8_t)isf;
    fs->n++;
}
static uint16_t g16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t g32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }

static void fields_tile(const uint8_t *b, size_t n, uint32_t base, Fields *fs) {
    uint32_t off = 20, l, nl;
    if (n < 20) return;
    fadd(fs, base + 4, 2, 0); fadd(fs, base + 6, 2, 0);
    nl = g16(b + 6);
    for (l = 0; l < nl && off + 8 <= n; l++) {
        uint32_t end = off + 8 + g32(b + off + 4), nf = g16(b + off + 2), k;
        fadd(fs, base + off, 1, 0); fadd(fs, base + off + 1, 1, 0);
        fadd(fs, base + off + 2, 2, 0); fadd(fs, base + off + 4, 4, 0);
        off += 8;
        for (k = 0; k < nf && off < end; k++) {
            uint32_t nlen = b[off + 3], np, pp;
            fadd(fs, base + off, 2, 0); fadd(fs, base + off + 2, 1, 0); fadd(fs, base + off + 3, 1, 0);
            off += 4 + nlen + (nlen & 1);
            fadd(fs, base + off, 2, 0);
            np = g16(b + off);
            off += 2;
            for (pp = 0; pp < np; pp++) {
                fadd(fs, base + off, 2, 0);
                off += 2 + 4 * g16(b + off);
            }
        }
        off = end;
    }
}
static void fields_chunk(const uint8_t *b, size_t n, uint32_t base, Fields *fs) {
    uint32_t off = 40, i, ns, nc, k;
    if (n < 40) return;
    fadd(fs, base + 4, 2, 0); fadd(fs, base + 6, 2, 0); fadd(fs, base + 12, 2, 0);
    for (k = 0; k < 6; k++) fadd(fs, base + 16 + 4 * k, 4, 1);
    ns = g16(b + 6); nc = g16(b + 12);
    for (i = 0; i < ns; i++) {
        uint32_t vc = g32(b + off + 4);
        unsigned stride = chunk_vertex_size(b[off + 1]), uv = stride == sizeof(TVertexDisk) ? 4 : 0;
        fadd(fs, base + off, 1, 0); fadd(fs, base + off + 1, 1, 0); fadd(fs, base + off + 2, 2, 0); fadd(fs, base + off + 4, 4, 0);
        off += 8;
        for (k = 0; k < vc && k < 6; k++) {
            uint32_t v = base + off + stride * k;
            fadd(fs, v + uv + 4, 4, 1); fadd(fs, v + uv + 12, 4, 1);
            if (uv) { fadd(fs, v, 2, 0); fadd(fs, v + 2, 2, 0); }
        }
        if (vc) fadd(fs, base + off + stride * (vc - 1) + uv + 8, 4, 1);
        off += stride * vc;
    }
    for (i = 0; i < nc; i++) {
        uint32_t np = g16(b + off);
        fadd(fs, base + off, 2, 0); fadd(fs, base + off + 2, 2, 0);
        if (np) { fadd(fs, base + off + 4, 4, 1); fadd(fs, base + off + 4 + 8 * np - 4, 4, 1); }
        off += 4 + 8 * np;
    }
}
static void fields_pak(const uint8_t *b, size_t n, int kind, Fields *fs) {
    uint32_t i, cnt;
    if (n < 16) return;
    fadd(fs, 4, 2, 0); fadd(fs, 6, 2, 0); fadd(fs, 8, 4, 0);
    cnt = g32(b + 8);
    for (i = 0; i < cnt && 16 + 20 * (i + 1) <= n; i++) {
        uint32_t e = 16 + 20 * i, off = g32(b + e + 12), sz = g32(b + e + 16);
        int k;
        for (k = 0; k < 5; k++) fadd(fs, e + 4 * k, 4, 0);
        if (off + sz <= n) {                         /* the blob's own fields too */
            if (kind == PAK_KIND_TILES) fields_tile(b + off, sz, off, fs);
            else fields_chunk(b + off, sz, off, fs);
        }
    }
}
static void fields_hf(Fields *fs) {
    fadd(fs, 4, 2, 0); fadd(fs, 8, 4, 1); fadd(fs, 12, 4, 1); fadd(fs, 16, 4, 1); fadd(fs, 20, 4, 0); fadd(fs, 24, 4, 0);
}

/* ================= mutation engine ================= */
static const uint32_t IV[] = {0, 1, 2, 3, 4, 5, 7, 8, 15, 16, 17, 31, 0x7F, 0x80, 0xFF, 0x100, 0x7FFF, 0x8000, 0xFFFF,
                              0x10000, 0x10001, 0x7FFFFFFF, 0x80000000u, 0xFFFFFFFFu, 0xFFFFFFFEu, 0xFFFFFFF0u, 0xFFFFFFF8u,
                              0x0FFFFFFF, 0x10000000, 0x10000003, 0x20000000, 0x40000001, 0x00100000, 0x01000000};
static void put_val(uint8_t *p, int w, uint32_t v) {
    if (w == 1) *p = (uint8_t)v;
    else if (w == 2) { uint16_t s = (uint16_t)v; memcpy(p, &s, 2); }
    else memcpy(p, &v, 4);
}
static uint32_t get_val(const uint8_t *p, int w) { return w == 1 ? *p : w == 2 ? g16(p) : g32(p); }

/* One damaged copy of src into out (cap >= n + 64). Returns the new length. */
static size_t mutate(const uint8_t *src, size_t n, uint8_t *out, const Fields *fs) {
    size_t m = n, i;
    int op = (int)rndn(fs && fs->n ? 11 : 7), reps = 1 + (int)rndn(3), r;
    memcpy(out, src, n);
    for (r = 0; r < reps; r++) {
        switch (op) {
        case 0:                                  /* bit flips */
            for (i = 1 + rndn(8); i > 0 && m; i--) out[rndn((uint32_t)m)] ^= (uint8_t)(1u << rndn(8));
            break;
        case 1:                                  /* random byte runs */
            if (m) { size_t at = rndn((uint32_t)m), k = 1 + rndn(16); for (i = 0; i < k && at + i < m; i++) out[at + i] = (uint8_t)rnd(); }
            break;
        case 2:                                  /* insert 1-3 bytes: shifts everything after (misaligns) */
            { size_t at = rndn((uint32_t)m + 1), k = 1 + rndn(3); memmove(out + at + k, out + at, m - at); for (i = 0; i < k; i++) out[at + i] = (uint8_t)rnd(); m += k; }
            break;
        case 3:                                  /* delete 1-3 bytes */
            if (m) { size_t at = rndn((uint32_t)m), k = 1 + rndn(3); if (at + k > m) k = m - at; memmove(out + at, out + at + k, m - at - k); m -= k; }
            break;
        case 4:                                  /* truncate + flip */
            m = rndn((uint32_t)m + 1);
            if (m) out[rndn((uint32_t)m)] ^= (uint8_t)(1u << rndn(8));
            break;
        case 5:                                  /* splice a block of the file over another position */
            if (m > 2) { size_t a = rndn((uint32_t)m), b = rndn((uint32_t)m), k = 1 + rndn(64); if (a + k > m) k = m - a; if (b + k > m) k = m - b; memmove(out + b, out + a, k); }
            break;
        case 6:                                  /* zero or 0xFF a run */
            if (m) { size_t at = rndn((uint32_t)m), k = 1 + rndn(32); uint8_t v = rnd() & 1 ? 0xFF : 0; for (i = 0; i < k && at + i < m; i++) out[at + i] = v; }
            break;
        default: {                               /* structural field: interesting value, small delta, or float special */
            const Field *f = &fs->f[rndn((uint32_t)fs->n)];
            uint32_t v;
            if (f->off + f->w > m) break;
            if (f->isf) {
                static const float FV[] = {0.0f, -0.0f, 1e38f, -1e38f, 1e-40f, 3.0e9f, -3.0e9f, 65536.0f};
                float fv;
                uint32_t k = rndn(12);
                if (k < 8) fv = FV[k];
                else if (k == 8) fv = NAN;
                else if (k == 9) fv = INFINITY;
                else if (k == 10) fv = -INFINITY;
                else { v = rnd(); memcpy(&fv, &v, 4); }
                memcpy(out + f->off, &fv, 4);
                break;
            }
            switch (op) {
            case 7: v = IV[rndn(sizeof(IV) / sizeof(IV[0]))]; break;
            case 8: v = get_val(out + f->off, f->w) + (uint32_t)((int)rndn(9) - 4); break;
            case 9: { uint32_t c = rndn(6); v = c == 0 ? (uint32_t)m : c == 1 ? (uint32_t)m - 1 : c == 2 ? (uint32_t)m + 1 :
                      c == 3 ? (uint32_t)m - 16 : c == 4 ? get_val(out + f->off, f->w) | 1 : (uint32_t)m / 2; break; }
            default: v = rnd(); break;
            }
            put_val(out + f->off, f->w, v);
            if (op == 10 && rnd() & 1) m = rndn((uint32_t)m + 1);   /* and truncate */
        }
        }
    }
    return m;
}

/* ================= reader drivers ================= */
static long g_acc, g_rej;
static double g_t_last;

/* Tiles: validate; iterate layers/features (no parts) regardless; on success walk every point through
 * the int16_t pointers exactly as map2d/tilecache.c does (UBSan checks the alignment, ASan the bounds). */
static int run_tile(const uint8_t *d, size_t n, size_t misalign) {
    Exact e = exact(d, n, misalign);
    const uint8_t *b = e.p;
    const char *err = NULL;
    int ok = vt_validate(b, (uint32_t)n, &err) == 0, guard = 0;
    uint32_t off = sizeof(VtHeader);
    VtLayerIter it;
    VtFeature f;
    long sum = 0;
    CHECK(ok || err, "rejected tile without an error");
    if (misalign & 1) CHECK(!ok, "tile at an odd address accepted");
    while (vt_next_layer(b, (uint32_t)n, &off, &it) && guard++ < 70000)
        while (vt_next_feature(&it, &f)) sum += (long)strlen(f.name);
    if (ok) {
        off = sizeof(VtHeader);
        while (vt_next_layer(b, (uint32_t)n, &off, &it)) {
            int nf = 0;
            CHECK(!((uintptr_t)it.p & 1) && it.p >= b && it.end <= b + n, "layer cursor");
            while (vt_next_feature(&it, &f)) {
                const uint8_t *cur = f.parts;
                int p;
                nf++;
                CHECK(!((uintptr_t)f.parts & 1) && f.parts >= b && f.parts <= b + n, "feature parts pointer");
                for (p = 0; p < f.part_count; p++) {
                    const int16_t *xy;
                    int k, np = vt_next_part(&cur, &xy);
                    CHECK(cur <= it.end, "part runs past the layer");
                    for (k = 0; k < 2 * np; k++) sum += xy[k];
                }
            }
            CHECK(nf == it.layer.feature_count, "feature count after validation");
        }
        g_acc++;
    } else g_rej++;
    plat_free_aligned(e.base);
    (void)sum;
    return ok;
}

/* Chunks: validate; on success walk it like world3d/chunks.c parse_subs/parse_cols (direct struct and
 * float loads) and require every position to be finite. */
static int run_chunk(const uint8_t *d, size_t n, size_t misalign) {
    Exact e = exact(d, n, misalign);
    const uint8_t *b = e.p;
    const char *err = NULL;
    int ok = chunk_validate(b, (uint32_t)n, &err) == 0;
    CHECK(ok || err, "rejected chunk without an error");
    if (misalign & 3) CHECK(!ok, "misaligned chunk accepted");
    if (ok) {
        const ChunkHeader *h = (const ChunkHeader *)b;
        const uint8_t *p = b + sizeof(ChunkHeader);
        double acc = 0;
        int i;
        uint32_t k;
        for (i = 0; i < h->submesh_count; i++) {
            const SubMesh *s = (const SubMesh *)p;
            unsigned stride = chunk_vertex_size(s->prim);
            int textured = s->prim == PNCK_TEX_TRI;
            CHECK((s->prim == PNCK_TRI || (textured && h->version == PNCK_VERSION)) &&
                  s->vertex_count % 3 == 0, "submesh prim/count");
            p += sizeof(SubMesh);
            for (k = 0; k < s->vertex_count; k++, p += stride) {
                Vertex v;
                memcpy(&v, p + (textured ? 4 : 0), sizeof(v));   /* int16 UVs: always in range */
                CHECK(fabsf(v.x) <= 1048576.0f && fabsf(v.y) <= 1048576.0f && fabsf(v.z) <= 1048576.0f, "out-of-range vertex accepted");
                acc += v.abgr;
            }
        }
        for (i = 0; i < h->collider_count; i++) {
            uint16_t np = *(const uint16_t *)p;
            const float *xz = (const float *)(p + 4);
            for (k = 0; k < 2u * np; k++) CHECK(fabsf(xz[k]) <= 1048576.0f, "out-of-range collider accepted");
            p += 4 + 8 * (size_t)np;
        }
        CHECK(p == b + n, "chunk walk ends at the blob end");
        (void)acc;
        g_acc++;
    } else g_rej++;
    plat_free_aligned(e.base);
    return ok;
}

/* The real chunk streamer over a (damaged) pack: cc_open, synchronous and asynchronous streaming. */
static ChunkCache g_cc;
static void run_streamer(void) {
    int range[4] = {-64, -64, 64, 64}, f;
    char err[160];
    if (cc_open(&g_cc, "mem.pak", 128, range, 48u << 20, err, sizeof(err)) != 0) return;
    cc_stream(&g_cc, 0, 0, 1200, 64, 1);
    for (f = 2; f < 8; f++) cc_update(&g_cc, 0, 0, 1200, f);
    cc_update(&g_cc, 90000, 90000, 200, 9);
    cc_close(&g_cc);
}

static void run_pak(const uint8_t *d, size_t n, int kind, int streamer) {
    Pak pk;
    g_vf = d; g_vf_n = n;
    if (pak_open(&pk, "mem.pak", kind) == 0) {
        uint32_t i;
        for (i = 0; i < pk.hdr.count; i++) {
            const PakEntry *e = &pk.entries[i];
            void *blob;
            CHECK(pak_find(&pk, e->k0, e->k1, e->k2) == e, "pak_find on an accepted index");
            blob = pak_read(&pk, e);
            if (blob) {
                CHECK(e->offset >= 16 + 20 * pk.hdr.count && (uint64_t)e->offset + e->size <= n, "pak_read of an entry outside the file");
                if (kind == PAK_KIND_TILES) run_tile(blob, e->size, 0); else run_chunk(blob, e->size, 0);
                plat_free_aligned(blob);
            }
        }
        for (i = 0; i < 8; i++) pak_find(&pk, rnd() & 31, rnd(), rnd() & 1);
        pak_close(&pk);
        g_acc++;
    } else {
        CHECK(pk.error[0] && !pk.f && !pk.entries, "rejected pack must carry an error and own nothing");
        g_rej++;
    }
    if (streamer && kind == PAK_KIND_CHUNKS) run_streamer();
    CHECK(g_open_files == 0, "file handle leaked (%d open)", g_open_files);
}

static void run_hf(const uint8_t *d, size_t n) {
    Heightfield hf;
    char err[200];
    g_vf = d; g_vf_n = n;
    if (hf_load(&hf, "mem.bin", err, sizeof(err)) == 0) {
        static const float S[] = {0.0f, -1.0f, 1.0f, 1e9f, -1e9f, FLT_MAX, -FLT_MAX, 1e-30f};
        float xs[16], zs[16];
        int i, j, nxz = 0;
        float x1 = hf.h.x0 + hf.h.cell * (float)(hf.h.nx - 1), z1 = hf.h.z0 + hf.h.cell * (float)(hf.h.nz - 1);
        xs[nxz] = hf.h.x0; zs[nxz++] = hf.h.z0;
        xs[nxz] = x1; zs[nxz++] = z1;
        xs[nxz] = NAN; zs[nxz++] = INFINITY;
        xs[nxz] = -INFINITY; zs[nxz++] = NAN;
        for (i = 0; i < 8; i++) { xs[nxz] = S[i]; zs[nxz++] = S[7 - i]; }
        for (i = 0; i < 4; i++) { xs[nxz] = hf.h.x0 + (x1 - hf.h.x0) * (float)rndn(1000) / 999.0f; zs[nxz++] = hf.h.z0 + (z1 - hf.h.z0) * (float)rndn(1000) / 999.0f; }
        for (i = 0; i < nxz; i++)
            for (j = 0; j < nxz; j++) {
                float h = hf_sample(&hf, xs[i], zs[j]);
                CHECK(finitef(h) && fabsf(h) <= 3276.9f, "hf_sample(%g, %g) = %g", xs[i], zs[j], h);
            }
        hf_free(&hf);
        g_acc++;
    } else {
        CHECK(!strncmp(err, "bad heightfield", 15), "heightfield error text: %s", err);
        CHECK(!hf.mem && !hf.dm, "rejected heightfield owns nothing");
        g_rej++;
    }
}

static int walk_json(const JNode *n, int depth) {
    const JNode *c;
    int cnt = 0;
    if (!n) return 0;
    if (n->type == J_STR) CHECK(n->str != NULL && strlen(n->str) < 1u << 24, "string node");
    if (n->type == J_NUM) CHECK(isfinite(n->num), "number node not finite");
    if (n->key) (void)strlen(n->key);
    for (c = n->child; c; c = c->next) { cnt++; walk_json(c, depth + 1); }
    CHECK(cnt == n->n, "child count");
    CHECK(depth <= 65, "depth limit exceeded: %d", depth);
    return cnt;
}
static void run_json(const uint8_t *d, size_t n) {
    char *t = malloc(n + 1);
    JDoc doc;
    memcpy(t, d, n);
    t[n] = 0;
    if (json_parse(&doc, t) == 0) {
        CHECK(doc.root != NULL, "root");
        walk_json(doc.root, 0);
        json_get(doc.root, "zones"); json_at(doc.root, 3);
        json_num(json_get(doc.root, "format"), 0); json_str(json_get(doc.root, "name"), "");
        g_acc++;
    } else {
        CHECK(doc.error && !doc.root && !doc.blocks, "failed parse: error set, nothing owned");
        CHECK(doc.err_pos >= 0 && (size_t)doc.err_pos <= n, "error position %d of %zu", doc.err_pos, n);
        g_rej++;
    }
    json_free(&doc);
    free(t);
}

static void check_config(const Config *c) {
    const float *t = (const float *)&c->tun;
    size_t i;
    CHECK(strlen(c->gps_backend) < sizeof(c->gps_backend) && strlen(c->sim_gpx) < sizeof(c->sim_gpx), "config strings");
    CHECK(c->smoothing >= 0 && c->smoothing <= 0.95f, "smoothing %g", c->smoothing);
    CHECK(c->start_zoom >= 1 && c->start_zoom <= 22, "start_zoom %g", c->start_zoom);
    CHECK(finitef(c->walk_speed) && c->walk_speed > 0 && finitef(c->sprint_speed) && c->sprint_speed > 0, "speeds");
    CHECK(finitef(c->near_dist) && c->near_dist >= 0 && finitef(c->far_dist) && c->far_dist >= 0, "gfx distances");
    CHECK(c->fixed_lat >= -90 && c->fixed_lat <= 90 && c->fixed_lon >= -180 && c->fixed_lon <= 180, "fixed position");
    CHECK(c->sim_start >= 0 && c->sim_start < 1e9, "sim_start");
    for (i = 0; i < sizeof(Tunables) / sizeof(float); i++) CHECK(finitef(t[i]) && t[i] > 0 && t[i] <= 1000, "tunable %zu = %g", i, t[i]);
}
static void run_ini(const uint8_t *d, size_t n) {
    Config c;
    g_vf = d; g_vf_n = n;
    config_defaults(&c);
    CHECK(config_load(&c, "mem.ini") == 0, "config_load");
    check_config(&c);
    if (config_save_value("mem.ini", "game", "zip_speed", "31.5") == 0) {
        CHECK(g_out && strstr(g_out, "zip_speed = 31.5") != NULL, "saved value present");
        g_vf = (const uint8_t *)g_out; g_vf_n = g_out_n;
        config_defaults(&c);
        config_load(&c, "mem.ini");
        check_config(&c);
    } else CHECK(0, "config_save_value failed");
    g_acc++;
}

/* ================= tiny hand-built samples (every truncation length is cheap) ================= */
static void tiny_tile(Buf *b) {
    size_t l0;
    b->n = 0;
    buf_put(b, "PNVT", 4); buf_u16(b, 1); buf_u16(b, 2); buf_u32(b, 16); buf_u32(b, 10527); buf_u32(b, 25410);
    /* layer 1: triangles, one feature with an odd-length name (pad byte) */
    l0 = b->n;
    buf_u8(b, 2); buf_u8(b, 3); buf_u16(b, 1); buf_u32(b, 0);
    buf_u16(b, 1); buf_u8(b, 0); buf_u8(b, 3); buf_put(b, "abc", 3); buf_u8(b, 0);
    buf_u16(b, 1); buf_u16(b, 3); buf_u16(b, 0); buf_u16(b, 0); buf_u16(b, 4096); buf_u16(b, 0); buf_u16(b, 0); buf_u16(b, 4096);
    { uint32_t sz = (uint32_t)(b->n - l0 - 8); memcpy(b->d + l0 + 4, &sz, 4); }
    /* layer 2: points, two features (empty name, even name) */
    l0 = b->n;
    buf_u8(b, 6); buf_u8(b, 1); buf_u16(b, 2); buf_u32(b, 0);
    buf_u16(b, 4); buf_u8(b, 0); buf_u8(b, 0); buf_u16(b, 1); buf_u16(b, 1); buf_u16(b, 100); buf_u16(b, 200);
    buf_u16(b, 1); buf_u8(b, 0); buf_u8(b, 2); buf_put(b, "Hi", 2); buf_u16(b, 2); buf_u16(b, 1); buf_u16(b, 7); buf_u16(b, 8); buf_u16(b, 0);
    { uint32_t sz = (uint32_t)(b->n - l0 - 8); memcpy(b->d + l0 + 4, &sz, 4); }
}
static void tiny_chunk_version(Buf *b, int textured) {
    int i;
    b->n = 0;
    buf_put(b, "PNCK", 4); buf_u16(b, textured ? PNCK_VERSION : 1); buf_u16(b, 2); buf_u16(b, 0); buf_u16(b, 0); buf_u16(b, 2); buf_u16(b, 0);
    buf_f(b, 0); buf_f(b, 0); buf_f(b, 0); buf_f(b, 10); buf_f(b, 5); buf_f(b, 10);
    buf_u8(b, 1); buf_u8(b, 3); buf_u16(b, 0); buf_u32(b, 3);
    for (i = 0; i < 3; i++) { buf_u32(b, 0xff808080u); buf_f(b, (float)i); buf_f(b, 0); buf_f(b, (float)(i * 2)); }
    buf_u8(b, 2); buf_u8(b, textured ? PNCK_TEX_TRI : PNCK_TRI); buf_u16(b, 1); buf_u32(b, 6);
    for (i = 0; i < 6; i++) {
        if (textured) { buf_u16(b, (uint16_t)(int16_t)(i * 64)); buf_u16(b, (uint16_t)(int16_t)(-i * 32)); }
        buf_u32(b, 0xff4040ffu); buf_f(b, (float)i); buf_f(b, 5); buf_f(b, 1);
    }
    buf_u16(b, 4); buf_u16(b, 50);
    buf_f(b, 1); buf_f(b, 1); buf_f(b, 4); buf_f(b, 1); buf_f(b, 4); buf_f(b, 4); buf_f(b, 1); buf_f(b, 4);
    buf_u16(b, 3); buf_u16(b, 0);
    buf_f(b, 6); buf_f(b, 6); buf_f(b, 8); buf_f(b, 6); buf_f(b, 7); buf_f(b, 9);
}
static void tiny_chunk(Buf *b) { tiny_chunk_version(b, 0); }
static void tiny_hf(Buf *b, uint32_t nx, uint32_t nz, float cell) {
    uint32_t i;
    b->n = 0;
    buf_put(b, "PNHF", 4); buf_u16(b, 1); buf_u16(b, 0); buf_f(b, -6); buf_f(b, -4); buf_f(b, cell); buf_u32(b, nx); buf_u32(b, nz);
    for (i = 0; i < nx * nz; i++) buf_u16(b, (uint16_t)(int16_t)(i * 37 - 100));
}
/* A pack from blobs with keys (k0, i, 0), laid out like tools/pnfmt.py write_pak. */
static void make_pak(Buf *b, int kind, const uint8_t *const *blobs, const size_t *sizes, int n, uint32_t k0) {
    int i;
    size_t off;
    b->n = 0;
    buf_put(b, "PNPK", 4); buf_u16(b, 1); buf_u16(b, (uint16_t)kind); buf_u32(b, (uint32_t)n); buf_u32(b, 0);
    off = (16 + 20 * (size_t)n + 15) & ~(size_t)15;
    for (i = 0; i < n; i++) {
        buf_u32(b, k0); buf_u32(b, (uint32_t)i + (kind == PAK_KIND_CHUNKS ? 32768 : 0)); buf_u32(b, 0);
        buf_u32(b, (uint32_t)off); buf_u32(b, (uint32_t)sizes[i]);
        off = (off + sizes[i] + 15) & ~(size_t)15;
    }
    for (i = 0; i < n; i++) { buf_align(b, 16); buf_put(b, blobs[i], sizes[i]); }
}

/* ================= campaigns ================= */
typedef void (*Runner)(const uint8_t *, size_t);
static void r_tile(const uint8_t *d, size_t n) { run_tile(d, n, 0); if (rndn(8) == 0) run_tile(d, n, 1); }
static void r_chunk(const uint8_t *d, size_t n) { run_chunk(d, n, 0); if (rndn(8) == 0) run_chunk(d, n, 2); }
static void run_ptx(const uint8_t *d, size_t n) {
    PntxSet set;
    void *blob;
    unsigned id;
    g_vf = d;
    g_vf_n = n;
    blob = ptx_load(&set, "mem.ptx");
    if (blob) {
        for (id = 1; id <= PN_MATERIALS; id++) {
            const PntxMaterial *m = &set.material[id];
            unsigned l;
            for (l = 0; l < m->levels; l++) {
                const PntxLevel *v = &m->mip[l];
                uint32_t rgba[128 * 64];
                size_t off = v->pixels - (const uint8_t *)blob;
                CHECK((off & 15) == 0 && off <= n && v->bytes <= n - off, "invalid mip buffer");
                ptx_expand(m, l, rgba);
            }
        }
        plat_free_aligned(blob);
        g_acc++;
    } else g_rej++;
    CHECK(g_open_files == 0, "texture reader leaked a file handle");
}

static void r_model(const uint8_t *d, size_t n) {
    RuntimeModel m;
    Exact x = exact(d, n, 0);
    int ok = model_parse(&m, x.p, n, NULL) == 0;
    g_acc += ok;
    g_rej += !ok;
    model_close(&m);
    plat_free_aligned(x.base);
}
static void r_pak_tiles(const uint8_t *d, size_t n) { run_pak(d, n, PAK_KIND_TILES, 0); }
static void r_pak_chunks(const uint8_t *d, size_t n) { run_pak(d, n, PAK_KIND_CHUNKS, 0); }
static void r_pak_chunks_stream(const uint8_t *d, size_t n) { run_pak(d, n, PAK_KIND_CHUNKS, 1); }

static long campaign(const char *name, Runner run, const uint8_t *src, size_t n, const Fields *fs,
                     size_t trunc_all_upto, long trunc_samples, long mutations) {
    uint8_t *w = malloc(n + 256);
    long count = 0, i;
    size_t len;
    g_fmt = name;
    run(src, n);                                                  /* the valid original */
    count++;
    for (len = 0; len < n && len <= trunc_all_upto; len++, count++) { g_variant = count; run(src, len); }
    for (i = 0; i < trunc_samples && n > trunc_all_upto; i++, count++) { g_variant = count; run(src, trunc_all_upto + rndn((uint32_t)(n - trunc_all_upto))); }
    for (i = 0; i < mutations; i++, count++) {
        g_variant = count;
        len = mutate(src, n, w, fs);
        run(w, len);
    }
    free(w);
    printf("  %-22s %7ld variants  (%zu B sample)  %.1f s\n", name, count, n, plat_time() - g_t_last);
    fflush(stdout);
    g_t_last = plat_time();
    return count;
}

/* ================= regression cases: one per issue found (see docs/CORRUPT_DATA.md) ================= */
static void set16(Buf *b, size_t off, uint16_t v) { memcpy(b->d + off, &v, 2); }
static void set32(Buf *b, size_t off, uint32_t v) { memcpy(b->d + off, &v, 4); }
static void setf(Buf *b, size_t off, float v) { memcpy(b->d + off, &v, 4); }
static int tile_ok(Buf *b) { const char *e; Exact x = exact(b->d, b->n, 0); int r = vt_validate(x.p, (uint32_t)b->n, &e) == 0; plat_free_aligned(x.base); return r; }
static int chunk_ok(Buf *b) { const char *e; Exact x = exact(b->d, b->n, 0); int r = chunk_validate(x.p, (uint32_t)b->n, &e) == 0; plat_free_aligned(x.base); return r; }
static int hf_ok(Buf *b) { Heightfield hf; char err[160]; int r; g_vf = b->d; g_vf_n = b->n; r = hf_load(&hf, "mem", err, sizeof(err)) == 0; hf_free(&hf); return r; }
static int json_ok(const char *s, const char **err) {
    char *t = strdup(s);
    JDoc d;
    int r = json_parse(&d, t) == 0;
    static char ebuf[64];
    snprintf(ebuf, sizeof(ebuf), "%s", d.error ? d.error : "");
    if (err) *err = ebuf;
    json_free(&d);
    free(t);
    return r;
}

static void regress_tiles(void) {
    Buf b = {0};
    g_fmt = "regress-tile";
    tiny_tile(&b);
    CHECK(tile_ok(&b), "tiny tile valid");
    /* #4a: layer byte_size near 2^32: "off + 8 + byte_size > size" wraps on the 32-bit PSP */
    tiny_tile(&b); set32(&b, 20 + 4, 0xFFFFFFF8u); CHECK(!tile_ok(&b), "wrapping layer byte_size");
    /* #4b: odd layer byte_size puts the next layer (and its int16 features) at an odd offset */
    tiny_tile(&b); { uint32_t s = g32(b.d + 24); buf_u8(&b, 0); memmove(b.d + 28 + s + 1, b.d + 28 + s, b.n - 1 - 28 - s); b.d[28 + s] = 0; set32(&b, 24, s + 1); }
    CHECK(!tile_ok(&b), "odd layer byte_size");
    /* #4c: odd name whose pad byte (and part count) lie past the layer end: old check omitted the pad */
    b.n = 0; buf_put(&b, "PNVT", 4); buf_u16(&b, 1); buf_u16(&b, 1); buf_u32(&b, 0); buf_u32(&b, 0); buf_u32(&b, 0);
    buf_u8(&b, 6); buf_u8(&b, 1); buf_u16(&b, 1); buf_u32(&b, 8);
    buf_u16(&b, 1); buf_u8(&b, 0); buf_u8(&b, 3); buf_put(&b, "abc", 3); buf_u8(&b, 0);
    CHECK(!tile_ok(&b), "name pad byte past the layer end");
    /* layer cursors must land on their declared boundaries */
    tiny_tile(&b); buf_u16(&b, 0); CHECK(!tile_ok(&b), "trailing bytes after the last layer");
    tiny_tile(&b); set16(&b, 6, 1); CHECK(!tile_ok(&b), "layer_count smaller than the data");
    tiny_tile(&b); set16(&b, 22, 0); CHECK(!tile_ok(&b), "feature_count smaller than the layer");
    /* odd blob address */
    tiny_tile(&b); { Exact x = exact(b.d, b.n, 1); const char *e; CHECK(vt_validate(x.p, (uint32_t)b.n, &e) != 0, "odd tile address"); plat_free_aligned(x.base); }
    /* part point count past the layer: 4*pc must be checked against what remains, not a pointer sum */
    tiny_tile(&b); set16(&b, 38, 0xFFFF); CHECK(!tile_ok(&b), "huge point count");
    free(b.d);
}

static void regress_textures(const uint8_t *data, size_t size) {
    PntxSet set;
    Buf b = {0};
    void *blob;
    static const unsigned bad[] = {4, 6, 8, 12, 16, 18, 20, 22, 23, 24};
    unsigned i;
    g_fmt = "regress-textures";
    g_vf = data;
    g_vf_n = size;
    blob = ptx_load(&set, "mem.ptx");
    CHECK(blob != NULL, "shipped PNTX parses");
    if (blob) {
        uint32_t rgba[128 * 64];
        const PntxMaterial *brick = &set.material[1], *windows = &set.material[4];
        CHECK(brick->bits == 4 && brick->levels == 4 && windows->bits == 8 && windows->levels == 5,
              "T4 and T8 materials with mips");
        ptx_expand(brick, 0, rgba);
        CHECK((rgba[0] >> 24) == 255 && rgba[0] != rgba[33], "T4 palette expansion with differing texels");
        ptx_expand(windows, 0, rgba);
        CHECK((rgba[0] >> 24) == 255 && rgba[0] != rgba[130], "T8 palette expansion with differing texels");
        plat_free_aligned(blob);
    }
    buf_put(&b, data, size);
    for (i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        memcpy(b.d, data, size);
        b.d[bad[i]] = 0xff;
        g_vf = b.d;
        g_vf_n = size;
        blob = ptx_load(&set, "mem.ptx");
        CHECK(!blob, "texture header corruption accepted at byte %u", bad[i]);
        if (blob) plat_free_aligned(blob);
    }
    {
        void *p = plat_alloc_aligned(size + 1);
        memcpy((uint8_t *)p + 1, data, size);
        CHECK(ptx_parse(&set, (uint8_t *)p + 1, size) != 0, "misaligned PNTX accepted");
        plat_free_aligned(p);
    }
    free(b.d);
}

static void regress_chunks(void) {
    Buf b = {0};
    g_fmt = "regress-chunk";
    tiny_chunk(&b);
    CHECK(chunk_ok(&b), "tiny chunk valid");
    /* #3: vertex_count * 16 wraps to 48 on 32-bit: 0x10000003 vertices "fit" in 48 bytes */
    tiny_chunk(&b); set32(&b, 40 + 4, 0x10000003u); CHECK(!chunk_ok(&b), "wrapping vertex count");
    tiny_chunk(&b); set32(&b, 40 + 4, 0xFFFFFFFFu); CHECK(!chunk_ok(&b), "vertex count 2^32-1");
    tiny_chunk(&b); setf(&b, 48 + 4, NAN); CHECK(!chunk_ok(&b), "NaN vertex");
    tiny_chunk(&b); setf(&b, 48 + 12, INFINITY); CHECK(!chunk_ok(&b), "inf vertex");
    tiny_chunk(&b); setf(&b, b.n - 4, -INFINITY); CHECK(!chunk_ok(&b), "inf collider point");
    tiny_chunk(&b); setf(&b, 16, NAN); CHECK(!chunk_ok(&b), "NaN bounds");
    /* found by the campaign (UBSan in chunks.c build_vbuf): a finite but huge position (1e32) overflowed
     * the streamer's float->int grid-cell cast; coordinates are now limited to +-2^20 m */
    tiny_chunk(&b); setf(&b, 48 + 4, 1.08e32f); CHECK(!chunk_ok(&b), "huge vertex x");
    tiny_chunk(&b); setf(&b, 48 + 12, -3.0e9f); CHECK(!chunk_ok(&b), "huge vertex z");
    tiny_chunk(&b); setf(&b, b.n - 8, 2.0e6f); CHECK(!chunk_ok(&b), "huge collider point");
    tiny_chunk(&b); setf(&b, 48 + 4, 1048576.0f); CHECK(chunk_ok(&b), "2^20 m still accepted");
    tiny_chunk(&b); b.d[41] = 4; CHECK(!chunk_ok(&b), "unknown primitive");
    tiny_chunk(&b); set16(&b, 12, 3); CHECK(!chunk_ok(&b), "collider count past the end");
    tiny_chunk(&b); buf_u32(&b, 0); CHECK(!chunk_ok(&b), "trailing bytes");
    { size_t col = 40 + 8 + 48 + 8 + 96; tiny_chunk(&b); set16(&b, col, 0xFFFF); CHECK(!chunk_ok(&b), "huge collider point count"); }
    { Exact x; const char *e; tiny_chunk(&b); x = exact(b.d, b.n, 2); CHECK(chunk_validate(x.p, (uint32_t)b.n, &e) != 0, "misaligned chunk"); plat_free_aligned(x.base); }
    tiny_chunk_version(&b, 1); CHECK(chunk_ok(&b), "mixed v2 chunk valid");
    set16(&b, 4, 1); CHECK(!chunk_ok(&b), "v1 must reject textured primitive");
    tiny_chunk_version(&b, 1); set16(&b, 98, 0); CHECK(!chunk_ok(&b), "material 0 rejected");
    tiny_chunk_version(&b, 1); set16(&b, 98, 65); CHECK(!chunk_ok(&b), "material 65 rejected");
    tiny_chunk_version(&b, 1); setf(&b, 112, NAN); CHECK(!chunk_ok(&b), "NaN textured vertex x rejected (int16 UVs are always finite)");
    tiny_chunk_version(&b, 1); set16(&b, 6, 257); CHECK(!chunk_ok(&b), "v2 submesh limit");
    /* the streamer survives a pack whose only chunk wraps its vertex count */
    {
        Buf p = {0};
        const uint8_t *bl[1];
        size_t sz[1];
        tiny_chunk(&b); set32(&b, 40 + 4, 0x10000003u);
        bl[0] = b.d; sz[0] = b.n;
        make_pak(&p, PAK_KIND_CHUNKS, bl, sz, 1, 32768);
        g_vf = p.d; g_vf_n = p.n;
        run_streamer();
        CHECK(g_open_files == 0, "streamer closed its file");
        free(p.d);
    }
    free(b.d);
}

static void regress_hf(void) {
    Buf b = {0};
    Heightfield hf;
    char err[160];
    g_fmt = "regress-hf";
    tiny_hf(&b, 4, 3, 2.0f);
    CHECK(hf_ok(&b), "tiny heightfield valid");
    /* #5: nx*nz*2 wraps to 0 on 32-bit (0x10000 * 0x10000 * 2) */
    tiny_hf(&b, 4, 3, 2.0f); set32(&b, 20, 0x10000); set32(&b, 24, 0x10000); CHECK(!hf_ok(&b), "wrapping dimensions");
    tiny_hf(&b, 4, 3, 2.0f); set32(&b, 20, 0x80000000u); set32(&b, 24, 2); CHECK(!hf_ok(&b), "nx*nz*2 = 2^32");
    tiny_hf(&b, 4, 3, 2.0f); set32(&b, 24, 4); CHECK(!hf_ok(&b), "one row short");
    tiny_hf(&b, 4, 3, 0.0f); CHECK(!hf_ok(&b), "zero cell size");
    tiny_hf(&b, 4, 3, -1.0f); CHECK(!hf_ok(&b), "negative cell size");
    tiny_hf(&b, 4, 3, NAN); CHECK(!hf_ok(&b), "NaN cell size");
    tiny_hf(&b, 4, 3, 2.0f); setf(&b, 8, INFINITY); CHECK(!hf_ok(&b), "inf origin");
    tiny_hf(&b, 4, 3, 2.0f); set32(&b, 20, 0); CHECK(!hf_ok(&b), "zero width");
    /* non-finite queries land on an edge instead of an undefined float->int conversion */
    tiny_hf(&b, 4, 3, 2.0f); g_vf = b.d; g_vf_n = b.n;
    if (hf_load(&hf, "mem", err, sizeof(err)) == 0) {
        CHECK(finitef(hf_sample(&hf, NAN, NAN)), "NaN query");
        CHECK(hf_sample(&hf, INFINITY, -INFINITY) == hf_sample(&hf, 1e9f, -1e9f), "inf query clamps to the edge");
        CHECK(hf_sample(&hf, NAN, 0) == hf_sample(&hf, -1e9f, 0), "NaN query clamps to the low edge");
        hf_free(&hf);
    } else CHECK(0, "%s", err);
    CHECK(hf_sample(&hf, 1, 1) == 0, "freed heightfield samples 0");
    free(b.d);
}

static void regress_json(void) {
    const char *e;
    char *deep;
    int i;
    g_fmt = "regress-json";
    /* #9: deep nesting must be a parse error, not a stack overflow */
    deep = malloc(200001);
    for (i = 0; i < 200000; i++) deep[i] = '[';
    deep[200000] = 0;
    CHECK(!json_ok(deep, &e) && strstr(e, "deep"), "200000 nested arrays: %s", e);
    for (i = 0; i < 200000; i++) deep[i] = (i & 1) ? '{' : '[';
    CHECK(!json_ok(deep, &e), "mixed nesting");
    for (i = 0; i < 64; i++) { deep[i] = '['; deep[64 + i] = ']'; }
    deep[128] = 0;
    CHECK(json_ok(deep, NULL), "64 levels accepted");
    for (i = 0; i < 65; i++) { deep[i] = '['; deep[65 + i] = ']'; }
    deep[130] = 0;
    CHECK(!json_ok(deep, &e), "65 levels rejected");
    free(deep);
    CHECK(!json_ok("{\"a\": 1e999}", &e) && strstr(e, "range"), "1e999: %s", e);
    CHECK(!json_ok("[-1e999]", NULL), "-1e999");
    CHECK(!json_ok("[nan]", NULL) && !json_ok("[inf]", NULL) && !json_ok("[-inf]", NULL) && !json_ok("[infinity]", NULL), "nan/inf literals");
    CHECK(!json_ok("{\"a\": 1} xyz", &e) && strstr(e, "trailing"), "trailing garbage: %s", e);
    CHECK(json_ok("{\"a\": 1}  \r\n", NULL), "trailing whitespace ok");
    CHECK(!json_ok("\"\\u12", NULL) && !json_ok("\"abc", NULL) && !json_ok("\"\\", NULL), "unterminated strings");
    CHECK(!json_ok("", NULL) && !json_ok("-", NULL) && !json_ok("[1,", NULL) && !json_ok("{\"a\"", NULL), "truncated values");
    CHECK(json_ok("{\"s\": \"\\ud83d\\ude00\\u0000x\"}", NULL), "escapes incl. \\u0000 parse");
}

static void regress_ini(void) {
    static const char *bad[] = {
        "[game]\nzip_speed = inf\ngravity = nan\nbike_speed = -5\nair_control = 1e999\njump_speed = 1e-999\n",
        "[gps]\nsmoothing = nan\nsim_start = inf\nfixed_lat = 1e300\nfixed_lon = nan\n[ui]\nstart_zoom = 1e999\n",
        "[gfx]\nnear_dist = -inf\nfar_dist = nan\nadaptive = 99999999999999999999999\n"
        "textures = maybe\ntexture_set = ../bad\n[debug]\nperf = -99999999999999999999\n",
        "[game\nwalk_speed = 0\nsprint_speed = inf\n[ ]\n=\n==\n[]]\n;\n#\n\r\n\r[game]\r\nwalk_speed\r\n",
    };
    Buf b = {0};
    size_t i;
    Config c;
    g_fmt = "regress-ini";
    for (i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) run_ini((const uint8_t *)bad[i], strlen(bad[i]));
    /* overlong lines: key, value, section name and comment of 100 KB each */
    {
        static const char *pre[] = {"[game]\n", "[game]\nzip_speed = ", "[", "[game]\n; "};
        for (i = 0; i < 4; i++) {
            size_t k, L = 100000;
            b.n = 0;
            buf_put(&b, pre[i], strlen(pre[i]));
            for (k = 0; k < L; k++) buf_u8(&b, (uint8_t)('a' + k % 26));
            buf_put(&b, "\ngravity = 20\n", 14);
            run_ini(b.d, b.n);
        }
        /* config_save_value with a long section / key / value */
        {
            char big[600];
            memset(big, 'k', sizeof(big) - 1);
            big[sizeof(big) - 1] = 0;
            g_vf = b.d; g_vf_n = b.n;
            CHECK(config_save_value("mem.ini", big, big, big) == 0 && strstr(g_out, big), "long section/key/value saved");
        }
    }
    /* an embedded NUL ends parsing; nothing past it is read */
    { static const char nul[] = "[game]\ngravity = 20\n\0zip_speed = inf\n"; run_ini((const uint8_t *)nul, sizeof(nul) - 1); }
    /* the values the regression strings tried to poison keep their defaults */
    {
        const char *s = bad[0];
        g_vf = (const uint8_t *)s; g_vf_n = strlen(s);
        config_defaults(&c);
        config_load(&c, "mem.ini");
        CHECK(c.tun.zip_speed == 24.0f && c.tun.gravity == 14.0f && c.tun.bike_speed == 9.0f, "bad tunables keep defaults");
    }
    {
        const char *s = bad[2];
        g_vf = (const uint8_t *)s; g_vf_n = strlen(s);
        config_defaults(&c);
        config_load(&c, "mem.ini");
        CHECK(c.near_dist == 90 && c.far_dist == 0 && c.adaptive == 1, "bad gfx values keep defaults");
        CHECK(c.textures && !strcmp(c.texture_set, "default"), "bad texture config keeps defaults");
    }
    {
        static const char s[] = "[gfx]\ntextures = off\ntexture_set = test-2\n";
        g_vf = (const uint8_t *)s; g_vf_n = sizeof(s) - 1;
        config_defaults(&c);
        config_load(&c, "mem.ini");
        CHECK(!c.textures && !strcmp(c.texture_set, "test-2"), "texture switch and set name parsed");
    }
    free(b.d);
}

static void regress_pak(const uint8_t *tile, size_t tn) {
    Buf p = {0};
    const uint8_t *bl[3] = {tile, tile, tile};
    size_t sz[3] = {tn, tn, tn};
    Pak pk;
    g_fmt = "regress-pak";
    make_pak(&p, PAK_KIND_TILES, bl, sz, 3, 16);
    g_vf = p.d; g_vf_n = p.n;
    CHECK(pak_open(&pk, "mem", PAK_KIND_TILES) == 0, "mini pak valid: %s", pk.error);
    pak_close(&pk);
    /* unsorted index: binary search would silently miss; rejected as a whole */
    { uint32_t t = g32(p.d + 16 + 4); set32(&p, 16 + 4, g32(p.d + 36 + 4)); set32(&p, 36 + 4, t); }
    CHECK(pak_open(&pk, "mem", PAK_KIND_TILES) != 0 && strstr(pk.error, "sorted"), "unsorted index: %s", pk.error);
    make_pak(&p, PAK_KIND_TILES, bl, sz, 3, 16); g_vf = p.d; g_vf_n = p.n;
    set32(&p, 8, 0xFFFFFFFFu); CHECK(pak_open(&pk, "mem", PAK_KIND_TILES) != 0, "count 2^32-1");
    set32(&p, 8, 4000000); CHECK(pak_open(&pk, "mem", PAK_KIND_TILES) != 0, "count past the file: truncated index");
    /* per-entry damage: the pack opens, the entry reads as missing */
    {
        static const uint32_t offs[] = {0, 16, 0xFFFFFFF0u, 0xFFFFFFFFu};
        size_t i;
        for (i = 0; i < 4; i++) {
            make_pak(&p, PAK_KIND_TILES, bl, sz, 3, 16); g_vf = p.d; g_vf_n = p.n;
            set32(&p, 16 + 12, offs[i]);
            if (pak_open(&pk, "mem", PAK_KIND_TILES) == 0) { CHECK(pak_read(&pk, &pk.entries[0]) == NULL, "entry offset %08x", offs[i]); pak_close(&pk); }
            else CHECK(0, "pack with one bad entry should open");
        }
        make_pak(&p, PAK_KIND_TILES, bl, sz, 3, 16); g_vf = p.d; g_vf_n = p.n;
        set32(&p, 16 + 16, 0xFFFFFFFFu);
        if (pak_open(&pk, "mem", PAK_KIND_TILES) == 0) { CHECK(pak_read(&pk, &pk.entries[0]) == NULL, "entry size 2^32-1"); pak_close(&pk); }
        set32(&p, 16 + 16, (uint32_t)p.n);
        if (pak_open(&pk, "mem", PAK_KIND_TILES) == 0) { CHECK(pak_read(&pk, &pk.entries[0]) == NULL, "entry past EOF"); pak_close(&pk); }
        /* found by the campaign: size 0 at an offset past EOF read 0 of 0 bytes and "succeeded" */
        set32(&p, 16 + 16, 0); set32(&p, 16 + 12, (uint32_t)p.n + 4096);
        if (pak_open(&pk, "mem", PAK_KIND_TILES) == 0) { CHECK(pak_read(&pk, &pk.entries[0]) == NULL, "empty entry past EOF"); pak_close(&pk); }
    }
    CHECK(g_open_files == 0, "handles closed");
    free(p.d);
}

static void regress_model(const uint8_t *data, size_t size) {
    RuntimeModel m;
    Exact x = exact(data, size, 0);
    float nan = NAN;
    uint32_t count = UINT32_MAX;
    size_t header = sizeof(ModelHeader);
    g_fmt = "regress-model";
    CHECK(model_parse(&m, x.p, size, NULL) == 0, "generic model accepted");
    model_close(&m);
    CHECK(model_parse(&m, x.p + 1, size - 1, NULL) != 0, "misaligned PNMD");
    CHECK(model_parse(&m, x.p, size - 1, NULL) != 0, "truncated PNMD vertex");
    memcpy(x.p + header + 16 + 4, &nan, sizeof(nan));
    CHECK(model_parse(&m, x.p, size, NULL) != 0, "non-finite vertex");
    memcpy(x.p + header + 16 + 4, data + header + 16 + 4, sizeof(nan));
    memcpy(x.p + offsetof(ModelHeader, wheels) + offsetof(ModelWheel, radius), &nan, sizeof(nan));
    CHECK(model_parse(&m, x.p, size, NULL) != 0, "non-finite radius");
    memcpy(x.p, data, size);
    memcpy(x.p + header + 4, &count, sizeof(count));
    CHECK(model_parse(&m, x.p, size, NULL) != 0, "oversized vertex count");
    plat_free_aligned(x.base);
}

/* ================= main ================= */
static uint8_t *load_req(const char *dir, const char *rel, size_t *n) {
    char path[600];
    uint8_t *d;
    snprintf(path, sizeof(path), "%s/%s", dir, rel);
    d = load(path, n);
    if (!d) { printf("missing %s (run tools/make_testdata.py)\n", path); exit(2); }
    return d;
}

typedef struct { const uint8_t *p; size_t n; } Blob;
static int cmp_blob(const void *a, const void *b) { size_t x = ((const Blob *)a)->n, y = ((const Blob *)b)->n; return x < y ? -1 : x > y; }
static int pak_blobs(const uint8_t *d, size_t n, Blob *out, int max) {
    uint32_t cnt = g32(d + 8), i;
    for (i = 0; i < cnt && (int)i < max; i++) {
        uint32_t off = g32(d + 16 + 20 * i + 12), sz = g32(d + 16 + 20 * i + 16);
        if ((uint64_t)off + sz > n) break;
        out[i].p = d + off; out[i].n = sz;
    }
    qsort(out, i, sizeof(Blob), cmp_blob);
    return (int)i;
}

int main(int argc, char **argv) {
    const char *dir = argc > 1 ? argv[1] : "build/testdata";
    size_t tpak_n, cpak_n, hf_n, js_n[4], ini_n, tex_n, model_n;
    uint8_t *tpak = load_req(dir, "regions/testregion/tiles.pak", &tpak_n);
    uint8_t *cpak = load_req(dir, "zones/testzone/chunks.pak", &cpak_n);
    uint8_t *hfd = load_req(dir, "zones/testzone/height.bin", &hf_n);
    uint8_t *tex = load_req(dir, "textures/default.ptx", &tex_n);
    uint8_t *ini = load_req(dir, "config.ini", &ini_n);
    uint8_t *model = load_req("data", "models/mercedes_190d.pnmd", &model_n);
    static const char *jsn[4] = {"manifest.json", "regions/testregion/region.json", "zones/testzone/zone.json", "landmarks.json"};
    uint8_t *js[4];
    Blob tiles[512], chunks[512];
    int ntiles, nchunks, i;
    long total = 0, per[16] = {0};
    Buf tt = {0}, tc = {0}, tc2 = {0}, th = {0}, mp = {0};
    Fields fs = {0};
    double t0 = plat_time();
    g_t_last = t0;
    for (i = 0; i < 4; i++) js[i] = load_req(dir, jsn[i], &js_n[i]);
    ntiles = pak_blobs(tpak, tpak_n, tiles, 512);
    nchunks = pak_blobs(cpak, cpak_n, chunks, 512);
    if (ntiles < 3 || nchunks < 3) { printf("testdata packs too small\n"); return 2; }

    tiny_tile(&tt);
    if (!getenv("CORRUPT_NO_REGRESS")) {         /* set to run only the campaigns (e.g. against old readers) */
        printf("regressions...\n"); fflush(stdout);
        regress_tiles();
        regress_chunks();
        regress_textures(tex, tex_n);
        regress_hf();
        regress_json();
        regress_ini();
        regress_pak(tt.d, tt.n);
        regress_model(model, model_n);
    }

    /* ---- tiles: tiny tile, the 3 smallest, a median and the largest test tile ---- */
    {
        Blob s[6];
        int k;
        s[0].p = tt.d; s[0].n = tt.n;
        s[1] = tiles[0]; s[2] = tiles[1]; s[3] = tiles[2]; s[4] = tiles[ntiles / 2]; s[5] = tiles[ntiles - 1];
        for (k = 0; k < 6; k++) {
            fs.n = 0;
            fields_tile(s[k].p, s[k].n, 0, &fs);
            per[0] += campaign("tile", r_tile, s[k].p, s[k].n, &fs, 4096, 600, k == 0 ? 12000 : 5000);
        }
    }
    /* ---- chunks: tiny chunk, the 2 smallest, and the largest with colliders ---- */
    {
        Blob s[4];
        int k;
        s[0].p = tc.d; tiny_chunk(&tc); s[0].p = tc.d; s[0].n = tc.n;
        s[1] = chunks[0]; s[2] = chunks[1]; s[3] = chunks[nchunks - 1];
        for (k = 0; k < 4; k++) {
            fs.n = 0;
            fields_chunk(s[k].p, s[k].n, 0, &fs);
            per[1] += campaign("chunk", r_chunk, s[k].p, s[k].n, &fs, k < 3 ? 8192 : 1024, k < 3 ? 400 : 300,
                               k == 0 ? 15000 : k < 3 ? 5000 : 800);
        }
    }
    tiny_chunk_version(&tc2, 1);
    fs.n = 0;
    fields_chunk(tc2.d, tc2.n, 0, &fs);
    per[1] += campaign("chunk-textured", r_chunk, tc2.d, tc2.n, &fs, 4096, 0, 6000);
    /* ---- tile packs: a mini pack (exhaustive truncation) and the full test pack ---- */
    {
        const uint8_t *bl[4] = {tt.d, tiles[0].p, tiles[1].p, tiles[2].p};
        size_t sz[4] = {tt.n, tiles[0].n, tiles[1].n, tiles[2].n};
        make_pak(&mp, PAK_KIND_TILES, bl, sz, 4, 16);
        fs.n = 0; fields_pak(mp.d, mp.n, PAK_KIND_TILES, &fs);
        per[2] += campaign("pak-tiles-mini", r_pak_tiles, mp.d, mp.n, &fs, 1u << 20, 0, 12000);
        fs.n = 0; fields_pak(tpak, tpak_n, PAK_KIND_TILES, &fs);
        per[2] += campaign("pak-tiles-full", r_pak_tiles, tpak, tpak_n, &fs, 2048, 300, 2500);
    }
    /* ---- chunk packs: mini pack through pak + the real streamer (chunks.c), and the full test pack ---- */
    {
        const uint8_t *bl[3] = {tc2.d, chunks[0].p, chunks[1].p};
        size_t sz[3] = {tc2.n, chunks[0].n, chunks[1].n};
        make_pak(&mp, PAK_KIND_CHUNKS, bl, sz, 3, 32768);
        fs.n = 0; fields_pak(mp.d, mp.n, PAK_KIND_CHUNKS, &fs);
        per[3] += campaign("pak-chunks-mini", r_pak_chunks_stream, mp.d, mp.n, &fs, 2048, 600, 6000);
        bl[0] = tc.d; sz[0] = tc.n;
        make_pak(&mp, PAK_KIND_CHUNKS, bl, sz, 1, 32768);
        fs.n = 0; fields_pak(mp.d, mp.n, PAK_KIND_CHUNKS, &fs);
        per[3] += campaign("pak-chunks-tiny", r_pak_chunks_stream, mp.d, mp.n, &fs, 1u << 20, 0, 6000);
        fs.n = 0; fields_pak(cpak, cpak_n, PAK_KIND_CHUNKS, &fs);
        { int k; Fields idx = {0}; for (k = 0; k < fs.n; k++) if (fs.f[k].off < 16 + 20 * (uint32_t)nchunks) fadd(&idx, fs.f[k].off, fs.f[k].w, fs.f[k].isf);
          per[3] += campaign("pak-chunks-full", r_pak_chunks, cpak, cpak_n, &idx, 1024, 40, 400); free(idx.f); }
        g_fmt = "pak-chunks-full-stream";
        run_pak(cpak, cpak_n, PAK_KIND_CHUNKS, 1);
        CHECK(g_acc > 0, "full chunk pack accepted");
    }
    /* ---- heightfields ---- */
    {
        typedef void (*R)(const uint8_t *, size_t);
        R r = run_hf;
        fs.n = 0; fields_hf(&fs);
        tiny_hf(&th, 4, 3, 2.0f);
        per[4] += campaign("hf-tiny", r, th.d, th.n, &fs, 1u << 20, 0, 15000);
        tiny_hf(&th, 1, 1, 1.0f);
        per[4] += campaign("hf-1x1", r, th.d, th.n, &fs, 1u << 20, 0, 3000);
        per[4] += campaign("hf-test", r, hfd, hf_n, &fs, 512, 1500, 6000);
    }
    /* ---- JSON ---- */
    for (i = 0; i < 4; i++) per[5] += campaign(jsn[i], run_json, js[i], js_n[i], NULL, 1u << 20, 0, 6000);
    /* ---- config.ini ---- */
    per[6] += campaign("config.ini", run_ini, ini, ini_n, NULL, 1u << 20, 0, 12000);
    /* ---- PNMD runtime model ---- */
    fs.n = 0;
    fadd(&fs, 4, 2, 0);
    fadd(&fs, 6, 2, 0);
    for (i = 8; i < 120; i += 4) fadd(&fs, (uint32_t)i, 4, 1);
    {
        size_t off;
        for (off = sizeof(ModelHeader); off <= model_n && model_n - off >= 16; ) {
            uint32_t vertices = g32(model + off + 4);
            fadd(&fs, (uint32_t)off, 1, 0);
            fadd(&fs, (uint32_t)off + 2, 2, 0);
            fadd(&fs, (uint32_t)off + 4, 4, 0);
            off += 16;
            if (vertices > (model_n - off) / sizeof(Vertex)) break;
            off += vertices * sizeof(Vertex);
        }
    }
    per[7] += campaign("model", r_model, model, model_n, &fs, 1024, 1000, 8000);

    fs.n = 0;
    for (i = 4; i < 32; i++) fadd(&fs, i, 1, 0);
    per[8] += campaign("pntx", run_ptx, tex, tex_n, &fs, 1u << 20, 0, 5000);

    for (i = 0; i < 9; i++) total += per[i];
    printf("corrupt-data: %ld variants (tile %ld, chunk %ld, tile pak %ld, chunk pak %ld, heightfield %ld, json %ld, ini %ld, model %ld, pntx %ld)\n",
           total, per[0], per[1], per[2], per[3], per[4], per[5], per[6], per[7], per[8]);
#ifdef HAVE_ASAN
    printf("corrupt-data: AddressSanitizer + UBSan\n");
#else
    printf("corrupt-data: UBSan + guard pages (AddressSanitizer unavailable)\n");
#endif
    printf("corrupt-data: %ld accepted, %ld rejected, %.1f s\n", g_acc, g_rej, plat_time() - t0);
    printf("%d passed, %d failed\n", g_pass, g_fail);
    free(tpak); free(cpak); free(hfd); free(ini); free(tex); free(model);
    for (i = 0; i < 4; i++) free(js[i]);
    free(tt.d); free(tc.d); free(tc2.d); free(th.d); free(mp.d); free(fs.f); free(g_out);
    return g_fail ? 1 : 0;
}
