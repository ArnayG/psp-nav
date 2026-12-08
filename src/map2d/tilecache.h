/* Vector tile cache: pak blobs -> GPU-ready meshes in tile units (0..4096), LRU with a memory budget. */
#ifndef PN_TILECACHE_H
#define PN_TILECACHE_H
#include "../data/pak.h"
#include "../app.h"
#include "../platform/loader.h"

typedef struct {
    float x, y;          /* tile units */
    float min_zoom;      /* only shown at view zoom >= this */
    int16_t prio;        /* lower = more important */
    uint8_t kind;        /* layer kind of origin (place / road / waterway) */
    char name[40];
} TileLabel;

typedef struct TileMesh {
    int region, z, x, y;
    int in_use;
    void *blob; uint32_t blob_size;   /* kept for rebuilding line meshes at other zoom buckets */
    Vertex *fill; int nfill;          /* area triangles (water, landuse, buildings), draw order */
    int nfill_nobuild;                /* vertex count before the building layer starts */
    Vertex *lines; int nlines; int lines_bucket;  /* road/waterway quads for zoom bucket (x2) */
    TileLabel *labels; int nlabels, label_capacity;
    size_t bytes;
    int last_used;
} TileMesh;

/* A single back buffer per cache, filled in bounded slices while the front stays drawable. */
#define TC_ROAD_LANES 25
typedef struct {
    LoaderJob job;
    TileMesh *tile;                  /* pinned until the final slice is collected */
    int bucket, wanted, running;
    Vertex *back, *retired;
    int retired_vertices;
    size_t room;
    int phase, nvertices;            /* count, emit, complete, or failed */
    uint32_t off, cursor[TC_ROAD_LANES];
    VtLayerIter layer;
    const uint8_t *parts;
    const int16_t *xy;
    int nparts, npoints;
    int nstyles;
    struct { int lane; float half_width; uint32_t color; } style[2];
    float zoom, view_zoom, units_per_pixel;
    int mini;
} TileRoadBuild;

#define TILECACHE_MAX 160
typedef struct {
    TileMesh t[TILECACHE_MAX];
    size_t bytes, budget;
    int frame;
    int loads_this_frame, load_budget;
    TileRoadBuild roads;
    int stat_loads, stat_evictions;
#ifdef __PSP__
    PlatFile *pending_file;
    TileMesh pending_tile;
    size_t pending_budget;
    unsigned pending_decode_us;
    struct { int region, z, x, y, until; } retry[16];
    unsigned retry_next;
#endif
} TileCache;

/* Indexes belong to the shared pak cache. Tile meshes own their data after a synchronous read. */
#define TILE_PAK_MAX 6
typedef struct {
    struct {
        Pak pak;
        unsigned used;  /* zero = closed */
        int region;
    } slots[TILE_PAK_MAX];
    unsigned clock;
    double retry_after[MAX_REGIONS];
#ifdef __PSP__
    PspIoJob open_job;      /* one region index opens at a time, on the I/O worker */
    int opening, open_slot, open_close, open_result;
    char open_path[256];
#endif
} TilePaks;
void tc_close_paks(TilePaks *paks);
/* Updates a hit, otherwise loads within the frame budget. Absent distinguishes a missing tile from a deferred read. */
TileMesh *tc_get_region(TilePaks *paks, TileCache *c, int region, int z, int x, int y, int *absent);

void tc_init(TileCache *c, size_t budget_bytes, int loads_per_frame);
void tc_clear(TileCache *c);
void tc_begin_frame(TileCache *c);
/* Peek without loading. */
TileMesh *tc_peek(TileCache *c, int region, int z, int x, int y);
/* Request quads for a zoom bucket. The previous front mesh remains drawable until publication. */
void tc_build_lines(TileCache *c, TileMesh *m, int bucket);
/* Minimap style (ui/minimap.c, its own cache): bucket = TC_MINIMAP_BUCKET + zoom * 2. Roads are drawn
 * TC_MINIMAP_WIDTH x wider (paths and footways TC_MINIMAP_PATH_WIDTH x) and each class appears
 * TC_MINIMAP_SHOW zoom levels earlier than on the map, so a small rotated disc stays readable. */
#define TC_MINIMAP_BUCKET 1000
#define TC_MINIMAP_WIDTH 1.35f
#define TC_MINIMAP_PATH_WIDTH 1.9f
#define TC_MINIMAP_SHOW 1.5f

/* Exposed for tests: style */
float road_width_px(int cls, float zoom);
int   road_visible(int cls, float zoom);
#endif
