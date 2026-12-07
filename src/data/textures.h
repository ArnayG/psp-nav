#ifndef PN_TEXTURES_H
#define PN_TEXTURES_H

#include <stddef.h>
#include "formats.h"

enum { PNTX_VERSION = 1, PNTX_LEVELS = 8, PNTX_MAX_BYTES = 1 << 20 };

typedef struct {
    const uint8_t *pixels;
    uint16_t width, height, stride;  /* stride in texels */
    uint32_t bytes;
} PntxLevel;

typedef struct {
    const uint32_t *palette;
    uint8_t bits, levels;
    PntxLevel mip[PNTX_LEVELS];
} PntxMaterial;

typedef struct PntxSet {
    PntxMaterial material[PN_MATERIALS + 1];  /* indexed by ID; slot 0 is unused */
    uint32_t mean_rgb[PN_MATERIALS];          /* opaque ABGR by ID minus one; zero means absent */
} PntxSet;

/* The views borrow the 16-byte aligned blob. After a failed parse, discard the views. */
int ptx_parse(PntxSet *set, const void *blob, size_t size);
/* Returns the owned backing blob on success; release with plat_free_aligned after rendering ends. */
void *ptx_load(PntxSet *set, const char *path);
/* Read the optional .mean companion for use when a PNTX pack is unavailable. */
int ptx_load_means(uint32_t means[PN_MATERIALS], const char *path);
/* Expand one swizzled level into width * height RGBA8 pixels. */
void ptx_expand(const PntxMaterial *m, unsigned level, uint32_t *rgba);

#endif
