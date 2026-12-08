/* Swimmable water: the zone's water.bin (docs/FORMATS.md "water.bin", written by tools/zone_water.py).
 *
 * water.c loads and validates the file and answers point queries (is (x,z) in water, the surface, the
 * depth there with the shore ramp, the body's kind and flags); it is pure C and unit-tested. water_draw.c
 * draws the animated surface near the eye. Without the file a zone simply has no swimmable water.
 *
 * Coordinates: zone metres, +x east, +z south, y up. */
#ifndef PN_WATER_H
#define PN_WATER_H
#include "phys.h"
#include <stddef.h>
#include <stdint.h>

enum { WK_POOL, WK_POND, WK_LAKE, WK_RIVER, WK_STREAM, WK_CANAL, WK_FOUNTAIN, WK_RESERVOIR, WK_SPA, WK_KINDS };
enum { WF_LIT = 1, WF_NODRAW = 2, WF_HARD = 4, WF_FLOW = 8, WF_SEASONAL = 16, WF_PRIVATE = 32 };
#define WT_SHORE_MARGIN 8.0f   /* rings are clipped to the chunk square grown by this (shore distance cap) */
#define WT_MASK_CELLS 16       /* full-cell mask: 16 x 16 cells per chunk */

typedef struct {
    float surface;             /* water surface height (physics) */
    float draw_dy;             /* drawn surface lift over `surface` */
    float depth, edge, shelf;  /* deepest water, depth at the shore, ramp distance (m) */
    float flow[2];             /* unit flow direction (0,0 = still) */
    float ladder[2];
    int kind, flags, has_ladder;
} WaterBody;

typedef struct {
    const uint8_t *blob;       /* piece header */
    int body, has_mask;
    int nrings, nring_verts, nverts, ntris;
    const uint16_t *mask;      /* 16 rows, or NULL */
    const uint16_t *ring_len;
    const int16_t *ring_xz;    /* q8 */
    const int16_t *vert_xz;    /* q8 */
    const uint16_t *tris;
    float x0, z0, x1, z1;      /* ring bounding box (m) */
    const float (*tblk)[4];    /* triangles in runs of WT_TBLK (file order, spatially coherent): x0, z0, x1, z1 (m) */
} WaterPiece;

#define WT_TBLK 16

/* Load data/zones/<id>/water.bin. 0 = loaded, -1 = missing (fine: no water), -2 = invalid (rejected,
 * logged; the zone has no water). Replaces any previous file. */
int  wt_load(const char *path);
/* Take a blob already in memory (tests). owned = 1: wt_free() frees it with free(). Same return codes. */
int  wt_load_mem(void *blob, size_t size, int owned);
void wt_free(void);
int  wt_loaded(void);
int  wt_body_count(void);
const WaterBody *wt_body(int i);
float wt_chunk_size(void);
/* Seasonal bodies (flag 16, Lake Lagunita) hold water December to April. month 1..12, 0 = always wet. */
void wt_set_month(int month);
int  wt_month_from_utc(int64_t utc);   /* 1..12 (UTC calendar month) */
int  wt_body_wet(int i);

/* Water at (x,z): 1 and *w filled (surface, depth here with the shore ramp, kind, flags, ladder
 * distance), or 0 when dry. Suitable as the PEnv water callback (u is ignored). */
/* The drawn ground (terrain mesh + paint lift). With it, queries and drawing raise the water to just above
 * the chunk's water paint where the terrain inside a body sits above its surface (DEM-blurred banks),
 * keeping the bottom where it was, so the swimmer is never hidden under painted water. NULL = off. */
void wt_set_ground(float (*ground)(float x, float z));
float wt_lift_surface(float x, float z, float surface);   /* that raised surface at (x,z) */
int  wt_query(float x, float z, PWater *w);
int  wt_query_cb(void *u, float x, float z, PWater *w);

/* Iterate the pieces of chunk (cx, cz): returns the count, fills up to max pieces. */
int  wt_chunk_pieces(int cx, int cz, WaterPiece *out, int max);

/* ---- drawing (water_draw.c) ---- */
/* Animated surface of the water within ~100 m of the eye (fades out into the chunk's own water paint).
 * t = seconds (animation clock), night = 0..1 (lit pools glow), world_light = the daylight multiplier. */
void wt_draw(const float eye[3], const float planes[6][4], float t, float night, uint32_t world_light);
/* Underwater look for an eye at eye_y below the surface at (x,z): 1 and the fog colour / range to use. */
int  wt_underwater(const float eye[3], uint32_t *fog_abgr, float *fog_start, float *fog_end);
int  wt_draw_stats(void);   /* triangles submitted last frame */
#endif
