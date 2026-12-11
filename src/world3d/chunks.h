/* Zone chunk streaming from chunks.pak.
 *
 * A chunk blob is read whole (one pak entry), then turned into a render buffer and freed:
 *   - triangles are bucketed by centroid into WC_GRID x WC_GRID cells (32 m for 128 m chunks), each with
 *     its own bounding box, so the renderer culls and clips per cell instead of per 128 m chunk;
 *   - inside a cell the vertices are ordered [lod 1][lod 0][lod 2], so the near view (lod 0+1) and the
 *     far view (lod 0+2) each have one contiguous plain range. Emissive ranges repeat that layout,
 *     and textured near vertices follow in
 *     material-major vertex spans indexed by a cell-major run table;
 *   - near trees come first in each cell's lod 1 range and also get morph-target pairs for the wind
 *     sway (sway.h); a tree's triangles all go to the cell of its trunk, so a cell blends it as one;
 *   - PSP vertices use the static mesh codec (8 B plain, 12 B textured, 16 B with wide UVs);
 *   - chunks beyond near_load keep no lod 1 at all (dropped at load, or stripped later when the player
 *     moves away); coming back near re-reads the blob ("upgrade").
 * Colliders are copied out of the blob; grapple anchors and unknown roof heights are found at load.
 * Streaming is asynchronous (cc_update): one loader job in flight, at most one publication per frame. */
#ifndef PN_CHUNKS_H
#define PN_CHUNKS_H
#include "../data/pak.h"
#include "phys.h"
#include "../platform/loader.h"

#define WC_GRID 4
#define WC_CELLS (WC_GRID * WC_GRID)
#define WC_SLOTS 128
#define WC_SURFACE_GRID 128
#define WC_SURFACE_BORDER 4  /* older ground paint can extend past the chunk edge */
#define WC_SURFACE_SIDE (WC_SURFACE_GRID + 2 * WC_SURFACE_BORDER)

/* Building collider ring with roof height: top_dm from the data, or (top_dm == 0, unknown) the highest
 * building vertex over the footprint; has_top = 0 when neither is available (wall of unlimited height). */
typedef PRing WCol;
#define WC_MAX_ANCHORS 40
enum { ANCHOR_LANDMARK = 1, ANCHOR_TREE = 2 };
typedef struct { float x, y, z; int kind; } WAnchor;   /* grapple points that are not roof edges */

typedef struct {
    float bmin[3], bmax[3];
    uint32_t start;                      /* first vertex of the cell in the chunk's vertex buffer */
    uint32_t n_near, n_always, n_far;    /* vertex counts, laid out [lod 1][lod 0][lod 2] */
    uint32_t n_sway, sway_first;         /* the first n_sway lod 1 vertices are near trees, with morph pairs
                                          * from pair sway_first in WChunk.sway (docs/ART.md 5, sway.h) */
    uint32_t light_win;                  /* lit window panes (near only), right after the ordinary ranges */
    uint32_t light_near, light_always, light_far; /* emissive [lod 1][lod 0][lod 2] after the windows */
    uint32_t glow_body;                  /* alpha-0 emissive triangles, right after them: the far body of a lit
                                          * landmark, drawn opaque only past the night fog (wrender glow cells) */
    uint16_t tex_first, tex_count;      /* material runs in the near view */
    float max_ext;                       /* largest triangle bbox extent in the cell, metres (clip test) */
} WCell;

typedef struct {
    uint32_t first, count;
    uint8_t material;
#ifdef __PSP__
    uint16_t call_index;        /* single-run list, or UINT16_MAX for direct submission */
#endif
} WTexRun;

typedef struct {
    int used, cx, cz, last_used;
    float bmin[3], bmax[3];
    /* render buffer */
    void *vbuf;
    uint32_t vbytes;
    int fmt;                    /* MESH_F32 / MESH_S16 */
    int tex_fmt;                /* MESH_TF32 / MESH_T16 / MESH_TWIDE */
    uint32_t tex_offset;        /* byte offset of the textured vertices in vbuf */
    WTexRun *runs;              /* material runs at the tail of vbuf */
    void *sway;                 /* tree morph pairs (rest - D, rest + D) in fmt, after the runs; NULL = none */
#ifdef __PSP__
    void *tex_calls;             /* immutable draw lists owned by vbuf */
#endif
    float mo[3], ms[3];         /* S16 decode: p = mo + ms * q / 32768 */
    WCell cell[WC_CELLS];
    int has_near;               /* vbuf holds the lod 1 detail */
    uint32_t file_near_verts;   /* lod 1 vertices in the file (0: nothing to upgrade) */
    int lod_near;               /* renderer's current LOD choice for this chunk (hysteresis state) */
    /* gameplay data */
    WCol *cols;
    int ncols;
    uint32_t *roof_grid;         /* cell index lists, then the packed facet records */
    uint32_t roof_cell[WC_CELLS + 1];
    WAnchor anchors[WC_MAX_ANCHORS];   /* landmark tops (kind 6) and treetops (kind 4), found at load */
    int nanchors;
    uint8_t pavement[WC_SURFACE_SIDE * WC_SURFACE_SIDE / 8];
    uint32_t size;              /* resident bytes: vertex buffer + colliders */
} WChunk;

typedef struct {
    Pak pak;
    int open;
    WChunk slot[WC_SLOTS];
    uint32_t bytes, budget;
    int range[4];            /* cx0, cz0, cx1, cz1 */
    int chunk_size;
    int fmt;                 /* vertex format for new buffers (r_mesh_format() at open) */
    float near_load;         /* chunks whose bbox is within this of the streaming centre keep lod 1 */
    float core_r;            /* 0, or the streaming core: chunks past it (the night glow ring) load only into free
                              * memory, nearest first, and never evict anything to get in */
    int loads, failures, upgrades, downgrades, unloads;   /* stats */
    uint8_t *bad;            /* per pack entry: 1 = oversized or corrupt, never tried again */
    int nbad;
    /* collider allocations of freed chunks: world.c may still hold ring pointers from this frame's
     * gather_rings (camera collision runs in world_draw), so they are released at the next cc_update */
    WCol *grave[WC_SLOTS * 2];
    int ngrave;
    uint32_t grave_bytes;
    struct { const PakEntry *entry; double until; } retry[16];
    unsigned retry_next;
    int roof_fallback_logged;
    void *stage;             /* aligned PNCK read buffer, exclusive to the in-flight job */
    uint32_t stage_cap;
    LoaderJob job;
    int pending, pend_near, pend_upgrade, pend_result, pend_roof_fallback;
    const PakEntry *pend_e;
    WChunk *pend_strip; /* pinned immutable mesh for a downgrade job */
    WChunk prepared;         /* unpublished worker output, swapped into a render slot on collect */
    void *pend_roof;         /* validated companion with eave overrides for publication */
    const char *pend_error;
    uint32_t pend_budget, pend_roof_bytes;
    unsigned pend_work_us;
    float cx_, cz_;          /* last streaming centre */
#ifdef PN_RENDER_BENCH
    int sim_read;            /* pending read in the benchmark's Memory Stick simulation */
#endif
    double read_s;           /* total seconds streaming jobs were in flight */
    double pend_t0;
} ChunkCache;

int  cc_open(ChunkCache *c, const char *path, int chunk_size, const int range[4], uint32_t budget, char *err, int errn);
void cc_close(ChunkCache *c);
WChunk *cc_get(ChunkCache *c, int cx, int cz);           /* loaded chunk or NULL */
int  cc_roof_sample(ChunkCache *c, float x, float z, float max_y, PRoofHit *hit);
int  cc_is_paved(ChunkCache *c, float x, float z);      /* from loaded ground paint */
/* The same with a caller-supplied chunk lookup (ambient.c memoizes lookups per frame instead of
 * scanning the WC_SLOTS slots for every probe). */
int  cc_is_paved_via(ChunkCache *c, float x, float z, WChunk *(*get)(void *u, int cx, int cz), void *u);
/* Synchronous: load up to max_loads missing chunks within `radius` of (x,z), nearest first (used when
 * entering a zone). Chunks within near_load get their lod 1 detail. Returns loads done. */
int  cc_stream(ChunkCache *c, float x, float z, float radius, int max_loads, int frame);
/* Per frame: collect at most one finished loader job, unload distant chunks and queue the next
 * load, LOD upgrade or LOD downgrade. Returns 1 when a load or upgrade was published. */
int  cc_update(ChunkCache *c, float x, float z, float radius, int frame);
/* Draw-range helpers: first vertex and count of a cell for the near (lod 0+1) or far (lod 0+2) view. */
static inline uint32_t wc_first(const WCell *k, int near_view) { return k->start + (near_view ? 0 : k->n_near); }
static inline uint32_t wc_count(const WCell *k, int near_view) { return k->n_always + (near_view ? k->n_near : k->n_far); }
/* Lit-window vertices to draw for a 0..1 share: whole panes (6 vertices) only. */
static inline uint32_t wc_body_first(const WCell *k) {
    return k->start + k->n_near + k->n_always + k->n_far + k->light_win + k->light_near + k->light_always + k->light_far;
}
static inline uint32_t wc_window_verts(const WCell *k, float share) {
    share = share < 0 ? 0 : share > 1 ? 1 : share;
    return (uint32_t)((float)(k->light_win / 6) * share + .5f) * 6;
}
#endif
