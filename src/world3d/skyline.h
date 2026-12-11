/* Hero skyline: the zone's tier-1 landmarks (Stanford: Hoover Tower, Memorial Church, the Main Quad front,
 * the Dish) seen past the chunk draw distance, out to SK_RANGE, from the optional skyline.bin
 * (docs/FORMATS.md "skyline.bin", written by tools/zone_skyline.py). Without the file nothing is drawn.
 *
 * Per frame, after the sky and the hills and before the chunks: every item whose centre lies beyond the
 * chunk far distance + its radius (so the chunk landmark and its skyline proxy never both show) and that
 * passes the side/near frustum planes is
 *   - scaled toward the eye by SK_PLACE * far / distance (a uniform scale about the eye leaves its image
 *     unchanged, and keeps it inside the far plane and the GE's depth range),
 *   - hazed per vertex on the CPU by its true distance: fully fog-coloured at the hand-over distance (no
 *     pop as it appears), clearing to SK_HAZE_MIN over SK_FADE_M, then thickening again to SK_RANGE,
 *   - for closed items, culled to the triangles facing the eye,
 * and all surviving triangles are painter-sorted far to near and drawn with depth test and writes off,
 * so the skyline keeps its own occlusion and every chunk triangle drawn afterwards covers it.
 * Far canopy cells (SK_FLAG_CANOPY, e.g. the woods round dry Lake Lagunita, 290-400 m across the open basin)
 * are one triangle each: each cell is handed over on its own past the far distance, scaled by its own
 * distance, hazed lighter out to SK_CANOPY_RANGE, and at most SK_CANOPY_DRAW of them (the nearest) draw a frame.
 * Cost: one non-indexed list; per frame at most ~70 hero triangles after culling + SK_CANOPY_DRAW cells. */
#ifndef PN_SKYLINE_H
#define PN_SKYLINE_H
#include "../data/formats.h"
#include <stddef.h>
#include <stdint.h>

#define SK_VERSION 1
#define SK_MAX_ITEMS 48
#define SK_MAX_TRIS 512
#define SK_RANGE 1600.0f       /* items whose centre is farther are not drawn (fully hazed there) */
#define SK_PLACE 0.7f          /* drawn at this share of the far distance (uniformly scaled about the eye) */
#define SK_FADE_M 120.0f       /* haze clears over this many metres past the hand-over distance */
#define SK_HAZE_MIN 0.30f      /* lightest haze (just past the fade-in) */
#define SK_FLAG_CLOSED 1       /* outward-wound closed proxy: back faces are dropped on the CPU */
#define SK_FLAG_CANOPY 2       /* far canopy cells (one triangle each): handed over per cell past the far
                                * distance, drawn to SK_CANOPY_RANGE with their own lighter haze */
#define SK_CANOPY_RANGE 450.0f
#define SK_CANOPY_MARGIN 8.0f  /* cells start this far past the chunk far distance */
#define SK_CANOPY_FADE_M 50.0f
#define SK_CANOPY_HAZE_MIN 0.35f
#define SK_CANOPY_DRAW 110     /* at most this many canopy cells a frame (the nearest) */

typedef struct {
    float c[3], r;             /* bounding sphere (zone metres) */
    int first, ntris, flags;   /* triangles [first, first + ntris) of the vertex array */
} SkItem;

int  sk_load(const char *path);                       /* 0 = loaded; <0 = missing / invalid (then empty) */
int  sk_load_mem(void *blob, size_t size, int owned); /* owned: 1 = free(), 2 = plat_free_aligned() */
void sk_free(void);
int  sk_count(void);
const SkItem *sk_item(int i);
/* Haze factor (0 = item colour, 1 = fog colour) at true distance d for an item handed over at d0. */
float sk_haze(float d, float d0);
/* The same for a far canopy cell (handed over at far_m + SK_CANOPY_MARGIN, gone at SK_CANOPY_RANGE). */
float sk_canopy_haze(float d, float far_m);
/* The frame's skyline triangles (eye, frustum planes, chunk far distance, fog colour, daylight world
 * light multiplier) into out (cap vertices). Returns the vertex count (a multiple of 3). Pure: no rendering. */
int  sk_build(const float eye[3], const float planes[6][4], float far_m, uint32_t fog_abgr, uint32_t world_light,
              Vertex *out, int cap);
/* sk_build + draw (depth off, lit on the CPU so the haze keeps the true fog colour; restores depth on and
 * leaves the world light white). Returns the vertex count. */
int  sk_draw(const float eye[3], const float planes[6][4], float far_m, uint32_t fog_abgr, uint32_t world_light);
#endif
