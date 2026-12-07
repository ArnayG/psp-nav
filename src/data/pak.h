/* PNPK pack reader: header + index read once, entries binary-searched, blobs read on demand. */
#ifndef PN_PAK_H
#define PN_PAK_H
#include "formats.h"
#include "../platform/plat.h"

typedef struct {
    PlatFile *f;
    PakHeader hdr;
    PakEntry *entries;
    uint32_t file_size_hint;
    char error[96];
} Pak;

int  pak_open(Pak *p, const char *path, int expect_kind);   /* 0 = ok, else p->error set */
void pak_close(Pak *p);
const PakEntry *pak_find(const Pak *p, uint32_t k0, uint32_t k1, uint32_t k2);
/* Reads a blob into a new 16-byte aligned buffer (free with plat_free_aligned). NULL if missing. */
int pak_entry_readable(const Pak *p, const PakEntry *e);
void *pak_read(Pak *p, const PakEntry *e);

/* Validate blobs held in memory. Return 0 if ok, else a static error string via *err. */
int vt_validate(const void *blob, uint32_t size, const char **err);
int chunk_validate(const void *blob, uint32_t size, const char **err);

/* Vector tile iteration. */
typedef struct {
    const uint8_t *p, *end;          /* cursor inside a layer */
    VtLayer layer;                   /* copied: layer headers may be only 2-byte aligned */
    int feature_left;
} VtLayerIter;
typedef struct {
    int cls;
    char name[256];                  /* NUL-terminated copy */
    int part_count;
    const uint8_t *parts;            /* start of parts: u16 count, i16 xy[] ... (2-byte aligned) */
} VtFeature;
/* Iterate layers: *off starts at sizeof(VtHeader); returns 0 when done. */
int vt_next_layer(const uint8_t *blob, uint32_t size, uint32_t *off, VtLayerIter *it);
int vt_next_feature(VtLayerIter *it, VtFeature *f);
/* Iterate parts of a feature: *cursor starts at f->parts. Returns point count and sets *xy. */
int vt_next_part(const uint8_t **cursor, const int16_t **xy);

/* Heightfield */
typedef struct { HfHeader h; int16_t *dm; void *mem; } Heightfield;
int   hf_load(Heightfield *hf, const char *path, char *err, int errn);
void  hf_free(Heightfield *hf);
float hf_sample(const Heightfield *hf, float x, float z);  /* metres, bilinear, edge-clamped; 0 if none */
#endif
