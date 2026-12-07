#include "textures.h"
#ifdef __PSP__
#include "../platform/psp/hw.h"
#endif
#include "../platform/plat.h"
#include <string.h>

typedef struct { char magic[4]; uint16_t version, count; uint32_t bytes, reserved; } PntxHeader;
typedef struct {
    uint16_t id, width, height;
    uint8_t bits, levels;
    uint32_t reserved[2];
} PntxRecord;
PN_STATIC_ASSERT(sizeof(PntxHeader) == 16, pntx_header);
PN_STATIC_ASSERT(sizeof(PntxRecord) == 16, pntx_record);

static int header_ok(const PntxHeader *h) {
    return !memcmp(h->magic, "PNTX", 4) && h->version == PNTX_VERSION &&
           h->count > 0 && h->count <= PN_MATERIALS && !h->reserved &&
           h->bytes >= sizeof(*h) && h->bytes <= PNTX_MAX_BYTES;
}

static uint32_t texel(const PntxMaterial *m, const PntxLevel *v, unsigned row, unsigned x, unsigned y) {
    unsigned b = x * m->bits / 8;
    unsigned off = (y / 8 * row + b / 16 * 16) * 8 + (y % 8) * 16 + b % 16;
    unsigned index = v->pixels[off];
    if (m->bits == 4) index = (index >> (4 * (x & 1))) & 15;
    return m->palette[index];
}

static uint32_t base_mean(const PntxMaterial *m) {
    const PntxLevel *v = &m->mip[0];
    unsigned row = v->stride * m->bits / 8, n = v->width * v->height;
    unsigned r = 0, g = 0, b = 0, x, y;
    for (y = 0; y < v->height; y++) {
        for (x = 0; x < v->width; x++) {
            uint32_t c = texel(m, v, row, x, y);
            r += c & 255;
            g += (c >> 8) & 255;
            b += (c >> 16) & 255;
        }
    }
    return UINT32_C(0xff000000) | ((b + n / 2) / n << 16) | ((g + n / 2) / n << 8) | (r + n / 2) / n;
}

int ptx_parse(PntxSet *set, const void *blob, size_t size) {
    PntxHeader h;
    const uint8_t *p = blob;
    size_t rem;
    unsigned i, last_id = 0;
    memset(set, 0, sizeof(*set));
    if (!blob || size < sizeof(h) || ((uintptr_t)blob & 15)) return -1;
    memcpy(&h, p, sizeof(h));
    if (!header_ok(&h) || h.bytes != size) return -1;
    p += sizeof(h);
    rem = size - sizeof(h);
    for (i = 0; i < h.count; i++) {
        PntxRecord r;
        PntxMaterial *m;
        unsigned l, w, ht, clut_bytes;
        if (rem < sizeof(r)) return -1;
        memcpy(&r, p, sizeof(r));
        p += sizeof(r);
        rem -= sizeof(r);
        if (r.id <= last_id || r.id > PN_MATERIALS || r.reserved[0] || r.reserved[1] ||
            !((r.width == 32 && r.height == 32) ||
              ((r.width == 64 || r.width == 128) && r.height == 64)) ||
            (r.bits != 4 && r.bits != 8) || r.levels == 0 || r.levels > PNTX_LEVELS) return -1;
        m = &set->material[r.id];
        last_id = r.id;
        m->bits = r.bits;
        m->levels = r.levels;
        clut_bytes = 4u << r.bits;
        if (rem < clut_bytes) return -1;
        m->palette = (const uint32_t *)p;
        p += clut_bytes;
        rem -= clut_bytes;
        w = r.width;
        ht = r.height;
        for (l = 0; l < r.levels; l++) {
            PntxLevel *v = &m->mip[l];
            unsigned row = ((w * r.bits + 127) / 128) * 16;
            unsigned bytes = row * ((ht + 7) & ~7u);
            if (rem < bytes) return -1;
            v->width = w;
            v->height = ht;
            v->stride = row * 8 / r.bits;
            v->bytes = bytes;
            v->pixels = p;
            p += bytes;
            rem -= bytes;
            if (w == 1 && ht == 1 && l + 1 < r.levels) return -1;
            if (w > 1) w /= 2;
            if (ht > 1) ht /= 2;
        }
        set->mean_rgb[r.id - 1] = base_mean(m);
    }
    return rem ? -1 : 0;
}

void *ptx_load(PntxSet *set, const char *path) {
#ifdef __PSP__
    size_t size;
    void *blob = psp_load_bounded(path, &size, PNTX_MAX_BYTES);
    memset(set, 0, sizeof(*set));
    if (blob && ptx_parse(set, blob, size) != 0) {
        plat_free_aligned(blob);
        memset(set, 0, sizeof(*set));
        return NULL;
    }
    return blob;
#else
    PlatFile *f = plat_fopen(path);
    PntxHeader h;
    void *blob = NULL;
    memset(set, 0, sizeof(*set));
    if (!f) return NULL;
    if (plat_fread_at(f, 0, &h, sizeof(h)) == sizeof(h) && header_ok(&h)) {
        blob = plat_alloc_aligned(h.bytes + 1);
        if (blob && (plat_fread_at(f, 0, blob, h.bytes + 1) != (int)h.bytes ||
                     ptx_parse(set, blob, h.bytes) != 0)) {
            plat_free_aligned(blob);
            blob = NULL;
            memset(set, 0, sizeof(*set));
        }
    }
    plat_fclose(f);
    return blob;
#endif
}

int ptx_load_means(uint32_t means[PN_MATERIALS], const char *path) {
    PlatFile *f = plat_fopen(path);
    uint32_t entries[PN_MATERIALS + 1];
    size_t bytes = PN_MATERIALS * sizeof(*means);
    unsigned i;
    int got;
    if (!f) return -1;
    got = plat_fread_at(f, 0, entries, bytes + 1);
    plat_fclose(f);
    if (got != (int)bytes) return -1;
    for (i = 0; i < PN_MATERIALS; i++)
        if (entries[i] && (entries[i] >> 24) != 255) return -1;
    memcpy(means, entries, bytes);
    return 0;
}

void ptx_expand(const PntxMaterial *m, unsigned level, uint32_t *rgba) {
    const PntxLevel *v = &m->mip[level];
    unsigned row = v->stride * m->bits / 8, x, y;
    for (y = 0; y < v->height; y++)
        for (x = 0; x < v->width; x++) *rgba++ = texel(m, v, row, x, y);
}
