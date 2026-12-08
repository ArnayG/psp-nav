/* Exercise the real loader and renderer with CPU draw sinks so this also runs under TSan. */
#include "../src/world3d/chunks.h"
#include "../src/world3d/grade.h"
#include "../src/world3d/mesh.h"
#include "../src/world3d/wrender.h"
#include "../src/map2d/tilecache.h"
#include "../src/ui/palette.h"
#include "../src/core/prof.h"
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { NCHUNKS = 16, CHUNK_BUDGET = 8 << 20 };
static const int range[] = {0, 0, NCHUNKS - 1, 0};
static char chunk_path[512], tile_path[512];
static ChunkCache sync_cache, cache;
static TileCache tiles;
static TilePaks packs;
static uint32_t draw_hash;
static int frame, drawn;
static uint32_t blocked_offset, blocked_size;
static int block_read, read_entered;
static pthread_t render_thread;
App g_app;

static void next_tick(void) {
    const struct timespec delay = {0, 250000};
    nanosleep(&delay, NULL);
}

void stream_test_before_read(uint32_t off, uint32_t n) {
    if (!__atomic_load_n(&block_read, __ATOMIC_ACQUIRE) || off != blocked_offset || n != blocked_size) return;
    assert(!pthread_equal(pthread_self(), render_thread));
    __atomic_store_n(&read_entered, 1, __ATOMIC_RELEASE);
    double until = plat_time() + 5;
    while (__atomic_load_n(&block_read, __ATOMIC_ACQUIRE)) {
        assert(plat_time() < until);
        next_tick();
    }
}

const char *app_path(const char *rel) { (void)rel; return tile_path; }
void r_set_model(const float *m) { (void)m; }
void r_material_bind(unsigned id) { (void)id; }

static void draw_bytes(const void *p, size_t bytes, int n) {
    const unsigned char *v = p;
    for (size_t i = 0; i < bytes; i++) draw_hash = (draw_hash ^ v[i]) * 16777619u;
    drawn += n;
}
void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    draw_bytes(v, (size_t)n * mesh_vsize(fmt), n);
}
int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    draw_bytes(v, (size_t)n * mesh_tvsize(fmt), n);
    return n;
}
void r_draw_tris(const Vertex *v, int n, int flags) { draw_bytes(v, (size_t)n * sizeof(*v), n); }
int r_draw_material_tris(const TVertex *v, int n) { draw_bytes(v, (size_t)n * sizeof(*v), n); return n; }

static void draw_world(ChunkCache *c, float x) {
    const float eye[3] = {x, 10, 35};
    const float planes[6][4] = {{0, 0, 0, 100}, {0, 0, 0, 100}, {0, 0, 0, 100},
                                {0, 0, 0, 100}, {0, 0, 0, 100}, {0, 0, 0, 100}};
    wr_draw(c, eye, planes, WR_NEAR_PAD, frame);
    prof_frame();
}

static void open_chunks(ChunkCache *c, int fmt, uint32_t budget) {
    char err[100] = {0};
    int rc = cc_open(c, chunk_path, 128, range, budget, err, sizeof(err));
    if (rc != 0) fprintf(stderr, "%s\n", err);
    assert(rc == 0);
    c->fmt = fmt;
}

static void compare_chunk(const WChunk *a, const WChunk *b) {
    assert(a && b && a->has_near == b->has_near);
    assert(a->fmt == b->fmt && a->tex_fmt == b->tex_fmt && a->tex_offset == b->tex_offset);
    assert(a->vbytes == b->vbytes && !memcmp(a->vbuf, b->vbuf, a->vbytes));
    /* near chunks carry the tree's sway morph pairs inside vbuf at the same offset */
    assert(!a->has_near || (a->sway && (char *)a->sway - (char *)a->vbuf == (char *)b->sway - (char *)b->vbuf));
    assert(!memcmp(a->mo, b->mo, sizeof(a->mo)) && !memcmp(a->ms, b->ms, sizeof(a->ms)));
    assert(!memcmp(a->cell, b->cell, sizeof(a->cell)));
    assert(!memcmp(a->pavement, b->pavement, sizeof(a->pavement)));
    assert(a->nanchors == b->nanchors &&
           !memcmp(a->anchors, b->anchors, (size_t)a->nanchors * sizeof(*a->anchors)));
    assert(a->size == b->size && a->ncols == b->ncols && a->ncols == 1);
    assert(a->cols->n == b->cols->n && a->cols->top == b->cols->top &&
           a->cols->has_top == b->cols->has_top);
    size_t cols_bytes = (size_t)a->cols->n * 2 * sizeof(float);
    assert(!memcmp(a->cols->xz, b->cols->xz, cols_bytes));
    size_t grid_bytes = a->size - a->vbytes - sizeof(WCol) - cols_bytes;
    assert(grid_bytes && !memcmp(a->roof_grid, b->roof_grid, grid_bytes));
    assert(!memcmp(a->roof_cell, b->roof_cell, sizeof(a->roof_cell)));
}

static void await_chunk(int cx, float x, float radius) {
    for (int i = 0; i < 4000 && !cc_get(&cache, cx, 0); i++) {
        cc_update(&cache, x, 8, radius, ++frame);
        draw_world(&cache, x);
        next_tick();
    }
    assert(cc_get(&cache, cx, 0));
}

static void check_roof_pressure(int fmt) {
    const WChunk *full = cc_get(&sync_cache, 0, 0);
    uint32_t base = full->vbytes + sizeof(WCol) + 8 * sizeof(float);
    open_chunks(&cache, fmt, base);
    await_chunk(0, 8, 50);
    WChunk *w = cc_get(&cache, 0, 0);
    assert(w->size == base && !memcmp(w->vbuf, full->vbuf, full->vbytes));
    assert(!w->roof_grid && w->cols->has_top == RING_TOP_FLAT && cache.roof_fallback_logged);
    const PRing *rings[] = {w->cols};
    const PEnv env = {.rings = rings, .nrings = 1};
    PRoofHit hit = {0};
    int on_roof = 0;
    drawn = 0;
    draw_world(&cache, 8);
    assert(drawn > 0 && phys_solid(&env, 8, 11, 8));
    assert(phys_floor(&env, 8, 8, 14, &on_roof) == 12 && on_roof);
    assert(!cc_roof_sample(&cache, 8, 8, 20, &hit));
    cc_close(&cache);
}

static void check_slow_roof(int fmt) {
    open_chunks(&cache, fmt, CHUNK_BUDGET);
    assert(cc_stream(&cache, 8, 8, 40, 1, ++frame) == 1);
    const PakEntry *roof = pak_find(&cache.pak, 32769, 32768, PNCK_ROOF_KEY);
    assert(roof);
    blocked_offset = roof->offset;
    blocked_size = roof->size;
    __atomic_store_n(&read_entered, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&block_read, 1, __ATOMIC_RELEASE);
    for (int i = 0; i < 4000 && !__atomic_load_n(&read_entered, __ATOMIC_ACQUIRE); i++) {
        cc_update(&cache, 132, 8, 40, ++frame);
        next_tick();
    }
    assert(__atomic_load_n(&read_entered, __ATOMIC_ACQUIRE));
    drawn = 0;
    for (int i = 0; i < 120; i++) {
        cc_update(&cache, 132, 8, 40, ++frame);
        draw_world(&cache, 132);
        assert(!cc_get(&cache, 1, 0));
    }
    assert(drawn > 0);
    cc_update(&cache, 14 * 128 + 8, 8, 40, ++frame);
    assert(!cc_get(&cache, 0, 0));
    __atomic_store_n(&block_read, 0, __ATOMIC_RELEASE);
    await_chunk(14, 14 * 128 + 8, 40);
    PRoofHit hit = {0};
    assert(!cc_get(&cache, 1, 0) && !cc_roof_sample(&cache, 136, 8, 20, &hit));
    assert(cc_roof_sample(&cache, 14 * 128 + 8, 8, 20, &hit) && hit.y == 10);
    puts("Slow PNRF: 120 draw frames while I/O was blocked, stale result dropped");
    cc_close(&cache);
}

static void check_lod(int fmt) {
    open_chunks(&cache, fmt, CHUNK_BUDGET);
    cache.near_load = 20;
    await_chunk(0, 8, 40);
    WChunk *w = cc_get(&cache, 0, 0);
    WCol *cols = w->cols;
    uint32_t *grid = w->roof_grid;
    assert(w->has_near);
    for (int i = 0; i < 4000 && w->has_near; i++) {
        cc_update(&cache, 260, 8, 190, ++frame);
        draw_world(&cache, 260);
        next_tick();
    }
    assert(!w->has_near && cache.downgrades > 0 && w->cols == cols && w->roof_grid == grid);
    for (int i = 0; i < 4000 && !w->has_near; i++) {
        cc_update(&cache, 8, 8, 40, ++frame);
        draw_world(&cache, 8);
        next_tick();
    }
    assert(cache.upgrades > 0 && w->cols == cols && w->roof_grid == grid);
    compare_chunk(w, cc_get(&sync_cache, 0, 0));
    cc_close(&cache);
}

static void open_tiles(void) {
    snprintf(g_app.regions[0].pak, sizeof(g_app.regions[0].pak), "stream-tiles.pak");
    tc_init(&tiles, 4 << 20, 2);
}

static TileMesh *road_frame(int bucket) {
    int absent;
    tc_begin_frame(&tiles);
    TileMesh *m = tc_get_region(&packs, &tiles, 0, 16, 5, 6, &absent);
    assert(m && !absent);
    tc_build_lines(&tiles, m, bucket);
    return m;
}

static TileMesh *await_roads(int bucket) {
    for (int i = 0; i < 4000; i++) {
        TileMesh *m = road_frame(bucket);
        if (m->lines_bucket == bucket) return m;
        next_tick();
    }
    assert(0 && "road build timed out");
    return NULL;
}

static void check_streaming(int fmt) {
    enum { MAP_ZOOM = 32, MINI_ZOOM = TC_MINIMAP_BUCKET + MAP_ZOOM };
    open_chunks(&sync_cache, fmt, CHUNK_BUDGET);
    sync_cache.near_load = 3000;
    assert(cc_stream(&sync_cache, 8, 8, 2200, NCHUNKS, ++frame) == NCHUNKS);
    open_tiles();
    TileMesh *m = await_roads(MAP_ZOOM);
    size_t nroads = 6 * (2 * 4299 + 2);
    assert(m->nlines == (int)nroads && m->lines[0].abgr == COL_WATER_LINE);
    assert(m->lines[6].abgr == COL_MOTORWAY_CASE && m->lines[6 + 4299 * 6].abgr == COL_FOOTWAY);
    Vertex *map = malloc(nroads * sizeof(*map)), *mini = malloc(nroads * sizeof(*mini));
    assert(map && mini);
    memcpy(map, m->lines, nroads * sizeof(*map));
    m = await_roads(MINI_ZOOM);
    assert(m->nlines == (int)nroads && m->lines[6 + 4299 * 6].abgr == MM_COL_FOOTWAY);
    memcpy(mini, m->lines, nroads * sizeof(*mini));
    tc_clear(&tiles);
    tc_close_paks(&packs);

    loader_start();
    check_roof_pressure(fmt);
    check_slow_roof(fmt);
    check_lod(fmt);

    open_tiles();
    open_chunks(&cache, fmt, CHUNK_BUDGET);
    int swaps = 0, before = frame, prev_bucket = -1;
    uint64_t matched = 0;
    float peak_publish_ms = 0;
    for (int pass = 0; pass < 3; pass++) {
        for (int j = 0; j < NCHUNKS; j++) {
            int cx = pass % 2 ? NCHUNKS - 1 - j : j;
            float x = cx * 128 + 8;
            for (int tick = 0; tick < 36; tick++) {
                int bucket = (j + pass) % 2 ? MAP_ZOOM : MINI_ZOOM;
                cc_update(&cache, x, 8, 48, ++frame);
                draw_world(&cache, x);
                float publish_ms = prof_ms(PROF_STREAM);
                if (publish_ms > peak_publish_ms) peak_publish_ms = publish_ms;
                WChunk *w = cc_get(&cache, cx, 0);
                if (w) {
                    compare_chunk(w, cc_get(&sync_cache, cx, 0));
                    matched |= UINT64_C(1) << cx;
                }
                m = road_frame(bucket);
                if (m->lines) {
                    assert(m->nlines == (int)nroads);
                    const Vertex *gold = m->lines_bucket == MAP_ZOOM ? map : mini;
                    assert(!memcmp(gold, m->lines, nroads * sizeof(*gold)));
                    r_draw_tris(m->lines, m->nlines, R_PERSIST);
                }
                swaps += prev_bucket != m->lines_bucket;
                prev_bucket = m->lines_bucket;
                next_tick();
            }
            assert(cc_get(&cache, cx, 0));
        }
    }
    assert(matched == UINT64_C(0xffff) && swaps >= 12 && cache.unloads > 20 && draw_hash);
    printf("%s: %d frames, %d loads, %d evictions, %d road swaps, all 16 chunks byte-identical\n",
           fmt == MESH_S16 ? "S16" : "F32", frame - before, cache.loads, cache.unloads, swaps);
    printf("Peak desktop chunk publication: %.3f ms\n", peak_publish_ms);
    /* Exercise both drain paths with work queued when the scene is closed. */
    cc_update(&cache, 8, 8, 40, ++frame);
    road_frame(m->lines_bucket == MAP_ZOOM ? MINI_ZOOM : MAP_ZOOM);
    cc_close(&cache);
    tc_clear(&tiles);
    tc_close_paks(&packs);
    cc_close(&sync_cache);
    loader_stop();
    free(map);
    free(mini);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(chunk_path, sizeof(chunk_path), "%s/stream-chunks.pak", argv[1]);
    snprintf(tile_path, sizeof(tile_path), "%s/stream-tiles.pak", argv[1]);
    render_thread = pthread_self();
    g_app.cfg.near_dist = 90;
    g_app.cfg.textures = 1;
    wr_set_materials(UINT64_C(2));
    grade_set(GRADE_CALIFORNIA);
    check_streaming(MESH_F32);
    check_streaming(MESH_S16);
    return 0;
}
