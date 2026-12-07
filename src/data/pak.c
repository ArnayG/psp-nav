/* PNPK / PNVT / PNCK / PNHF readers. Everything read from the Memory Stick is untrusted: a truncated or
 * corrupted file must produce an error, never a crash. Rules used throughout (see docs/CORRUPT_DATA.md):
 *  - bounds checks compare against the *remaining* byte count, never "cursor + length > end" (which can
 *    wrap on the 32-bit PSP or form an out-of-range pointer);
 *  - multi-byte fields are read with memcpy, and every pointer handed to a caller that dereferences it
 *    directly (tile xy arrays, chunk vertices) is checked for natural alignment first: the PSP's MIPS CPU
 *    faults on unaligned halfword/word loads;
 *  - floats that feed integer conversions or grid indexing must be finite, and chunk coordinates must
 *    lie within +-2^20 m so the streamer's float->int cell and quantization casts cannot overflow. */
#include "pak.h"
#ifdef __PSP__
#include "../platform/psp/hw.h"
#endif
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PAK_MAX_ENTRIES 1000000u                /* 20 MB of index: far above any real pack */
#define PAK_MAX_BLOB    (16u * 1024 * 1024)     /* real blobs are < 1 MB; also bounds chunk staging buffers */
#define HF_MAX_DIM      65535u

static uint16_t rd16(const uint8_t *p) { uint16_t v; memcpy(&v, p, 2); return v; }
static uint32_t rd32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
/* Finite test on the bit pattern: immune to -ffast-math and needs no libm. */
static int finite_bits(uint32_t u) { return (u & 0x7f800000u) != 0x7f800000u; }
static int finite_f(float f) { uint32_t u; memcpy(&u, &f, 4); return finite_bits(u); }
/* |f| <= 2^20 (0x49800000 = 1048576.0f) on the bit pattern; NaN and inf compare larger. */
static int coord_bits(uint32_t u) { return (u & 0x7fffffffu) <= 0x49800000u; }
static int coord_f(float f) { uint32_t u; memcpy(&u, &f, 4); return coord_bits(u); }

static int keycmp(const PakEntry *e, uint32_t k0, uint32_t k1, uint32_t k2) {
    if (e->k0 != k0) return e->k0 < k0 ? -1 : 1;
    if (e->k1 != k1) return e->k1 < k1 ? -1 : 1;
    if (e->k2 != k2) return e->k2 < k2 ? -1 : 1;
    return 0;
}

static int pak_fail(Pak *p, const char *msg, const char *path) {
    snprintf(p->error, sizeof(p->error), "%s: %s", msg, path);
    pak_close(p);
    return -1;
}

int pak_open(Pak *p, const char *path, int expect_kind) {
    uint32_t n, i;
    memset(p, 0, sizeof(*p));
    p->f = plat_fopen(path);
    if (!p->f) { snprintf(p->error, sizeof(p->error), "missing %s", path); return -1; }
    if (plat_fread_at(p->f, 0, &p->hdr, sizeof(PakHeader)) != (int)sizeof(PakHeader) ||
        memcmp(p->hdr.magic, "PNPK", 4) != 0) {
        snprintf(p->error, sizeof(p->error), "not a PNPK pack: %s", path);
        pak_close(p);
        return -1;
    }
    if (p->hdr.version != 1) {
        snprintf(p->error, sizeof(p->error), "pack version %u (want 1)", p->hdr.version);
        pak_close(p);
        return -1;
    }
    if (expect_kind && p->hdr.kind != expect_kind) {
        snprintf(p->error, sizeof(p->error), "pack kind %u (want %d)", p->hdr.kind, expect_kind);
        pak_close(p);
        return -1;
    }
    n = p->hdr.count;
#ifdef __PSP__
    p->file_size_hint = psp_file_size(p->f);
    /* Bound memory per live index before allocating it. Chunk packs need a higher ceiling. */
    uint32_t max_entries = p->hdr.kind == PAK_KIND_TILES ? 32768u : 65536u;
#else
    uint32_t max_entries = PAK_MAX_ENTRIES;
#endif
    if (n > max_entries) return pak_fail(p, "bad pack count", path);
    p->entries = plat_alloc_aligned((size_t)n * sizeof(PakEntry) + 16);
    if (!p->entries) return pak_fail(p, "out of memory (pack index)", path);
    if (n && plat_fread_at(p->f, sizeof(PakHeader), p->entries, n * (uint32_t)sizeof(PakEntry)) !=
                 (int)(n * sizeof(PakEntry)))
        return pak_fail(p, "truncated pack index", path);
    /* Binary search needs strictly sorted keys: an unsorted index is corrupt as a whole. Individual bad
     * entries (oversized, past EOF, wrapping) do not fail the pack: pak_read rejects them and the chunk
     * streamer marks them bad, so one damaged blob costs one tile or chunk, not the zone. */
    for (i = 1; i < n; i++) {
        const PakEntry *e = &p->entries[i];
        if (keycmp(&p->entries[i - 1], e->k0, e->k1, e->k2) >= 0) return pak_fail(p, "pack index not sorted", path);
    }
    return 0;
}

void pak_close(Pak *p) {
    if (p->f) plat_fclose(p->f);
    if (p->entries) plat_free_aligned(p->entries);
    p->f = NULL;
    p->entries = NULL;
    p->hdr.count = 0;
}

const PakEntry *pak_find(const Pak *p, uint32_t k0, uint32_t k1, uint32_t k2) {
    int lo = 0, hi = (int)p->hdr.count - 1;
    if (!p->entries) return NULL;
    while (lo <= hi) {
        int mid = lo + (hi - lo) / 2, c = keycmp(&p->entries[mid], k0, k1, k2);
        if (c == 0) return &p->entries[mid];
        if (c < 0) lo = mid + 1; else hi = mid - 1;
    }
    return NULL;
}

/* Size 0 is rejected too: no blob is empty, and a zero-byte read at an offset past EOF would "succeed". */
int pak_entry_readable(const Pak *p, const PakEntry *e) {
    return e && p->f && e->size && e->size <= PAK_MAX_BLOB && e->offset <= 0xFFFFFFFFu - e->size &&
           e->offset >= sizeof(PakHeader) + (uint32_t)p->hdr.count * sizeof(PakEntry) &&
           (!p->file_size_hint || e->offset + e->size <= p->file_size_hint);
}

void *pak_read(Pak *p, const PakEntry *e) {
    void *buf;
    if (!pak_entry_readable(p, e)) return NULL;
    buf = plat_alloc_aligned((size_t)e->size + 16);
    if (!buf) return NULL;
    if (plat_fread_at(p->f, e->offset, buf, e->size) != (int)e->size) { plat_free_aligned(buf); return NULL; }
    return buf;
}

/* ---- vector tiles ---- */
int vt_next_layer(const uint8_t *blob, uint32_t size, uint32_t *off, VtLayerIter *it) {
    VtLayer l;
    uint32_t o = *off, rem;
    /* Features are read through int16_t pointers by the map code: the blob and every layer start must
     * be 2-byte aligned. */
    if (!blob || ((uintptr_t)blob & 1) || (o & 1) || o > size) return 0;
    rem = size - o;
    if (rem < sizeof(VtLayer)) return 0;
    memcpy(&l, blob + o, sizeof(VtLayer)); /* may be only 2-byte aligned: no direct u32 load */
    rem -= (uint32_t)sizeof(VtLayer);
    if (l.byte_size > rem || (l.byte_size & 1)) return 0;   /* byte_size is always even (FORMATS.md) */
    it->layer = l;
    it->p = blob + o + sizeof(VtLayer);
    it->end = it->p + l.byte_size;
    it->feature_left = l.feature_count;
    *off = o + (uint32_t)sizeof(VtLayer) + l.byte_size;
    return 1;
}

int vt_next_feature(VtLayerIter *it, VtFeature *f) {
    const uint8_t *p = it->p;
    size_t rem, nlp, i, np;
    int nl;
    if (it->feature_left <= 0 || !p || p > it->end || ((uintptr_t)p & 1)) return 0;
    rem = (size_t)(it->end - p);
    if (rem < 4) return 0;
    nl = p[3];
    nlp = (size_t)nl + (nl & 1);                 /* name plus the pad byte after an odd length */
    if (rem - 4 < nlp + 2) return 0;             /* padded name and the part count */
    f->cls = rd16(p);
    p += 4; rem -= 4;
    memcpy(f->name, p, (size_t)nl);
    f->name[nl] = 0;
    p += nlp; rem -= nlp;
    np = rd16(p);
    p += 2; rem -= 2;
    f->part_count = (int)np;
    f->parts = p;
    for (i = 0; i < np; i++) {
        size_t pc;
        if (rem < 2) return 0;
        pc = rd16(p);
        p += 2; rem -= 2;
        if (rem < 4 * pc) return 0;
        p += 4 * pc; rem -= 4 * pc;
    }
    it->p = p;
    it->feature_left--;
    return 1;
}

/* Only valid on features returned by vt_next_feature (which checked every part against the layer). */
int vt_next_part(const uint8_t **cursor, const int16_t **xy) {
    int n = rd16(*cursor);
    *xy = (const int16_t *)(const void *)(*cursor + 2);
    *cursor += 2 + 4 * (size_t)n;
    return n;
}

int vt_validate(const void *blob, uint32_t size, const char **err) {
    VtHeader h;
    uint32_t off = sizeof(VtHeader);
    int nl;
    VtLayerIter it;
    if (!blob || size < sizeof(VtHeader)) { *err = "truncated tile"; return -1; }
    if ((uintptr_t)blob & 1) { *err = "misaligned tile blob"; return -1; }
    memcpy(&h, blob, sizeof(h));
    if (memcmp(h.magic, "PNVT", 4)) { *err = "bad tile magic"; return -1; }
    if (h.version != 1) { *err = "tile version != 1"; return -1; }
    for (nl = 0; nl < h.layer_count; nl++) {
        VtFeature f;
        int nf = 0;
        if (!vt_next_layer(blob, size, &off, &it)) { *err = "truncated tile layer header"; return -1; }
        while (vt_next_feature(&it, &f)) nf++;
        if (nf != it.layer.feature_count) { *err = "truncated tile layer"; return -1; }
        if (it.p != it.end) { *err = "tile layer size mismatch"; return -1; }
    }
    if (off != size) { *err = "trailing bytes after tile layers"; return -1; }
    return 0;
}

/* ---- zone chunks ---- */
int chunk_validate(const void *blob, uint32_t size, const char **err) {
    ChunkHeader h;
    const uint8_t *p = blob;
    uint32_t rem, i, k;
    if (!blob || size < sizeof(ChunkHeader)) { *err = "truncated chunk"; return -1; }
    /* The mesh builder reads Vertex records (u32 + floats) in place. */
    if ((uintptr_t)blob & 3) { *err = "misaligned chunk blob"; return -1; }
    memcpy(&h, blob, sizeof(h));
    if (memcmp(h.magic, "PNCK", 4)) { *err = "bad chunk magic"; return -1; }
    if (h.version != 1 && h.version != PNCK_VERSION) { *err = "unsupported chunk version"; return -1; }
    if (h.version == PNCK_VERSION && h.submesh_count > PNCK_MAX_SUBS) { *err = "too many submeshes"; return -1; }
    for (k = 0; k < 3; k++)
        if (!coord_f(h.bmin[k]) || !coord_f(h.bmax[k])) { *err = "bad chunk bounds"; return -1; }
    p += sizeof(ChunkHeader);
    rem = size - (uint32_t)sizeof(ChunkHeader);
    for (i = 0; i < h.submesh_count; i++) {
        SubMesh s;
        unsigned stride, uv;
        if (rem < sizeof(SubMesh)) { *err = "truncated submesh"; return -1; }
        memcpy(&s, p, sizeof(s));
        p += sizeof(SubMesh); rem -= (uint32_t)sizeof(SubMesh);
        if (s.prim != PNCK_TRI && (h.version != PNCK_VERSION || s.prim != PNCK_TEX_TRI)) {
            *err = "bad submesh primitive"; return -1;
        }
        uv = s.prim == PNCK_TEX_TRI ? 4 : 0;          /* int16 u, v (always finite) before the Vertex */
        if (uv && (s.lod == 0 || s.lod > PN_MATERIALS)) { *err = "bad material ID"; return -1; }
        if ((s.kind == SUB_EMISSIVE && (s.prim != PNCK_TRI || s.lod > LOD_FAR)) ||
            (s.kind == SUB_WINDOW && (s.prim != PNCK_TRI || s.lod != LOD_NEAR))) {
            *err = "bad emissive submesh"; return -1;
        }
        stride = chunk_vertex_size(s.prim);
        if (s.vertex_count > rem / stride) { *err = "truncated vertices"; return -1; }
        if (s.vertex_count % 3) { *err = "triangle list not a multiple of 3"; return -1; }
        for (k = 0; k < s.vertex_count; k++, p += stride)
            if (!coord_bits(rd32(p + uv + 4)) || !coord_bits(rd32(p + uv + 8)) ||
                !coord_bits(rd32(p + uv + 12))) {
                *err = "non-finite or out-of-range vertex";
                return -1;
            }
        rem -= s.vertex_count * stride;
    }
    for (i = 0; i < h.collider_count; i++) {
        uint32_t n;
        if (rem < 4) { *err = "truncated collider"; return -1; }
        n = rd16(p);
        p += 4; rem -= 4;
        if (n > rem / 8) { *err = "truncated collider points"; return -1; }
        for (k = 0; k < 2 * n; k++, p += 4)
            if (!coord_bits(rd32(p))) { *err = "non-finite or out-of-range collider point"; return -1; }
        rem -= 8 * n;
    }
    if (rem) { *err = "trailing bytes after chunk"; return -1; }
    return 0;
}

/* ---- heightfield ---- */
static int hf_check(const HfHeader *h, size_t n, const char **why) {
    size_t avail;
    if (n < sizeof(HfHeader)) { *why = "truncated header"; return -1; }
    if (memcmp(h->magic, "PNHF", 4)) { *why = "bad magic"; return -1; }
    if (h->version != 1) { *why = "version != 1"; return -1; }
    if (h->nx == 0 || h->nz == 0 || h->nx > HF_MAX_DIM || h->nz > HF_MAX_DIM) { *why = "bad dimensions"; return -1; }
    avail = (n - sizeof(HfHeader)) / 2;          /* samples present; division, so nothing can wrap */
    if (h->nx > avail || h->nz > avail / h->nx) { *why = "truncated samples"; return -1; }
    if (!finite_f(h->x0) || !finite_f(h->z0) || !finite_f(h->cell) || !(h->cell > 0)) { *why = "bad origin or cell size"; return -1; }
    return 0;
}

int hf_load(Heightfield *hf, const char *path, char *err, int errn) {
    size_t n = 0;
    const char *why = NULL;
    memset(hf, 0, sizeof(*hf));
#ifdef __PSP__
    hf->mem = psp_load_bounded(path, &n, psp_low_memory() ? 2u << 20 : 4u << 20);
#else
    hf->mem = plat_load_file(path, &n);
#endif
    if (!hf->mem) { snprintf(err, errn, "missing %s", path); return -1; }
    memcpy(&hf->h, hf->mem, n >= sizeof(HfHeader) ? sizeof(HfHeader) : n);
    if (hf_check(&hf->h, n, &why) != 0) {
        snprintf(err, errn, "bad heightfield %s: %s", path, why);
        hf_free(hf);
        return -1;
    }
    hf->dm = (int16_t *)(void *)((uint8_t *)hf->mem + sizeof(HfHeader)); /* offset 28 of a 16-aligned buffer */
    return 0;
}

void hf_free(Heightfield *hf) {
    if (hf->mem) plat_free_aligned(hf->mem);
    memset(hf, 0, sizeof(*hf));
}

float hf_sample(const Heightfield *hf, float x, float z) {
    float fx, fz, tx, tz, h00, h10, h01, h11, mx, mz;
    size_t ix, iz, ix1, iz1, nx, nz;
    if (!hf->dm || hf->h.nx == 0 || hf->h.nz == 0 || !(hf->h.cell > 0)) return 0;
    nx = hf->h.nx; nz = hf->h.nz;
    mx = (float)(nx - 1); mz = (float)(nz - 1);
    fx = (x - hf->h.x0) / hf->h.cell;
    fz = (z - hf->h.z0) / hf->h.cell;
    /* Written so NaN fails each test and lands on an edge: no non-finite value reaches the casts. */
    if (!(fx >= 0)) fx = 0;
    if (!(fz >= 0)) fz = 0;
    if (!(fx <= mx)) fx = mx;
    if (!(fz <= mz)) fz = mz;
    ix = (size_t)fx; iz = (size_t)fz;
    if (ix > nx - 1) ix = nx - 1;
    if (iz > nz - 1) iz = nz - 1;
    ix1 = ix + 1 < nx ? ix + 1 : ix;
    iz1 = iz + 1 < nz ? iz + 1 : iz;
    tx = fx - (float)ix; tz = fz - (float)iz;
    h00 = hf->dm[iz * nx + ix]; h10 = hf->dm[iz * nx + ix1];
    h01 = hf->dm[iz1 * nx + ix]; h11 = hf->dm[iz1 * nx + ix1];
    return ((h00 * (1 - tx) + h10 * tx) * (1 - tz) + (h01 * (1 - tx) + h11 * tx) * tz) * 0.1f;
}
