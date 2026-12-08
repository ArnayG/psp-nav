#include "tilecache.h"
#include "../ui/palette.h"
#include "../core/prof.h"
#ifdef __PSP__
#include "../platform/psp/hw.h"
#endif

static void evict(TileCache *c, size_t need);
static void collect_lines(TileCache *c);
static void build_line_slice(void *arg);
#ifdef __PSP__
static void collect_tile(TileCache *c);
#endif
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void tc_init(TileCache *c, size_t budget, int lpf) {
    memset(c, 0, sizeof(*c));
    c->budget = budget;
#ifdef __PSP__
    if (psp_low_memory()) c->budget /= 2;
#endif
    c->load_budget = lpf;
}

static void release_mesh(TileMesh *m) {
    if (m->blob) plat_free_aligned(m->blob);
    if (m->fill) plat_free_aligned(m->fill);
    if (m->lines) plat_free_aligned(m->lines);
    if (m->labels) free(m->labels);
    memset(m, 0, sizeof(*m));
}

static void free_mesh(TileCache *c, TileMesh *m) {
    c->bytes -= m->bytes;
    release_mesh(m);
}

void tc_clear(TileCache *c) {
    int i;
    TileRoadBuild *r = &c->roads;
    if (r->running) loader_collect(&r->job, 1);
    plat_free_aligned(r->back);
    plat_free_aligned(r->retired);
    memset(r, 0, sizeof(*r));
#ifdef __PSP__
    if (c->pending_file) {
        plat_fread_poll(c->pending_file, 1);
        release_mesh(&c->pending_tile);
        c->pending_file = NULL;
        c->pending_budget = 0;
    }
    memset(c->retry, 0, sizeof(c->retry));
#endif
    for (i = 0; i < TILECACHE_MAX; i++) if (c->t[i].in_use) free_mesh(c, &c->t[i]);
    c->bytes = 0;
}

void tc_begin_frame(TileCache *c) {
    c->frame++;
    c->loads_this_frame = 0;
    collect_lines(c);
#ifdef __PSP__
    collect_tile(c);
#endif
    prof_set(PC_TILE_KB, (int)(c->bytes / 1024));
}

TileMesh *tc_peek(TileCache *c, int region, int z, int x, int y) {
    int i;
    for (i = 0; i < TILECACHE_MAX; i++) {
        TileMesh *m = &c->t[i];
        if (m->in_use && m->region == region && m->z == z && m->x == x && m->y == y) return m;
    }
    return NULL;
}

/* ---- style ---- */
static uint32_t area_color(int kind, int cls) {
    if (kind == VT_LAYER_WATER) return COL_WATER;
    if (kind == VT_LAYER_BUILDING) return COL_BUILDING;
    switch (cls) {
    case LU_PARK: return COL_PARK;
    case LU_GRASS: return COL_GRASS;
    case LU_FOREST: return COL_FOREST;
    case LU_RESIDENTIAL: return COL_RESIDENTIAL;
    case LU_COMMERCIAL: return COL_COMMERCIAL;
    case LU_INDUSTRIAL: return COL_INDUSTRIAL;
    case LU_UNIVERSITY: return COL_UNIVERSITY;
    case LU_SPORTS: return COL_SPORTS;
    case LU_CEMETERY: return COL_CEMETERY;
    case LU_PARKING: return COL_PARKING;
    case LU_FARMLAND: return COL_FARMLAND;
    case LU_GOLF: return COL_GOLF;
    default: return COL_RESIDENTIAL;
    }
}

int road_visible(int cls, float z) {
    switch (cls) {
    case ROAD_MOTORWAY: case ROAD_TRUNK: case ROAD_PRIMARY: return 1;
    case ROAD_LINK: return z >= 12.5f;
    case ROAD_SECONDARY: case ROAD_TERTIARY: case ROAD_RAIL: return z >= 12;
    case ROAD_RESIDENTIAL: return z >= 13;
    case ROAD_SERVICE: return z >= 15;
    case ROAD_FOOTWAY: case ROAD_PATH: case ROAD_CYCLEWAY: return z >= 15.5f;
    default: return z >= 14;
    }
}

float road_width_px(int cls, float z) {
    float base, k, w;
    switch (cls) {
    case ROAD_MOTORWAY: base = 9; break;
    case ROAD_TRUNK: base = 8; break;
    case ROAD_PRIMARY: base = 8; break;
    case ROAD_SECONDARY: base = 7; break;
    case ROAD_TERTIARY: base = 6.5f; break;
    case ROAD_RESIDENTIAL: base = 5.5f; break;
    case ROAD_LINK: base = 5; break;
    case ROAD_SERVICE: base = 3; break;
    case ROAD_FOOTWAY: case ROAD_CYCLEWAY: base = 1.6f; break;
    case ROAD_PATH: base = 1.3f; break;
    case ROAD_RAIL: base = 1.8f; break;
    default: base = 2;
    }
    /* base = width at z16; grows/shrinks ~1.6x per zoom level */
    k = powf(1.6f, z - 16.0f);
    w = base * k;
    if (cls >= ROAD_FOOTWAY) w = base * (k > 1 ? powf(k, 0.5f) : k);
    if (w < 1.0f) w = 1.0f;
    if (w > 60.0f) w = 60.0f;
    return w;
}

static uint32_t road_fill(int cls) {
    switch (cls) {
    case ROAD_MOTORWAY: return COL_MOTORWAY;
    case ROAD_TRUNK: return COL_TRUNK;
    case ROAD_LINK: return COL_TRUNK;
    case ROAD_PRIMARY: return COL_PRIMARY;
    case ROAD_SECONDARY: return COL_SECONDARY;
    case ROAD_TERTIARY: return COL_MINOR;
    case ROAD_RESIDENTIAL: return COL_MINOR;
    case ROAD_SERVICE: return COL_SERVICE;
    case ROAD_FOOTWAY: return COL_FOOTWAY;
    case ROAD_PATH: return COL_PATH;
    case ROAD_CYCLEWAY: return COL_CYCLEWAY;
    case ROAD_RAIL: return COL_RAIL;
    default: return COL_MINOR;
    }
}
static uint32_t road_case(int cls) {
    switch (cls) {
    case ROAD_MOTORWAY: case ROAD_TRUNK: case ROAD_LINK: return COL_MOTORWAY_CASE;
    case ROAD_PRIMARY: case ROAD_SECONDARY: return COL_PRIMARY_CASE;
    default: return COL_MINOR_CASE;
    }
}
static int has_casing(int cls) { return (cls >= ROAD_MOTORWAY && cls <= ROAD_SERVICE) || cls == ROAD_LINK; }

/* draw priority (bottom -> top) */
static const int ROAD_ORDER[] = {ROAD_PATH, ROAD_FOOTWAY, ROAD_CYCLEWAY, ROAD_SERVICE, ROAD_RESIDENTIAL,
                                 ROAD_TERTIARY, ROAD_SECONDARY, ROAD_PRIMARY, ROAD_LINK, ROAD_TRUNK,
                                 ROAD_MOTORWAY, ROAD_RAIL};
#define NORDER (sizeof(ROAD_ORDER) / sizeof(ROAD_ORDER[0]))
PN_STATIC_ASSERT(TC_ROAD_LANES == 1 + 2 * NORDER, road_draw_lanes);

/* Clip a triangle to the tile square [0,EXTENT]^2 (tiles carry a buffer outside it, and area fills from a
 * neighbouring tile must not paint over this one's buildings). Writes up to 15 vertices; returns count. */
static int clip_tri(const int16_t *xy, uint32_t col, Vertex *out) {
    float a[10][2], b[10][2];
    int na = 3, nb, i, k, plane, n = 0;
    int inside_all = 1;
    for (i = 0; i < 3; i++) {
        a[i][0] = xy[2 * i]; a[i][1] = xy[2 * i + 1];
        if (a[i][0] < 0 || a[i][1] < 0 || a[i][0] > VT_EXTENT || a[i][1] > VT_EXTENT) inside_all = 0;
    }
    if (!inside_all) {
        for (plane = 0; plane < 4; plane++) {
            int ax = plane & 1;
            float lim = plane < 2 ? 0.0f : (float)VT_EXTENT, sgn = plane < 2 ? 1.0f : -1.0f;
            nb = 0;
            for (i = 0; i < na; i++) {
                float *p = a[i], *q = a[(i + 1) % na];
                float dp = (p[ax] - lim) * sgn, dq = (q[ax] - lim) * sgn;
                if (dp >= 0) { b[nb][0] = p[0]; b[nb][1] = p[1]; nb++; }
                if ((dp >= 0) != (dq >= 0)) {
                    float t = dp / (dp - dq);
                    b[nb][0] = p[0] + (q[0] - p[0]) * t; b[nb][1] = p[1] + (q[1] - p[1]) * t; nb++;
                }
            }
            na = nb;
            for (i = 0; i < na; i++) { a[i][0] = b[i][0]; a[i][1] = b[i][1]; }
            if (na < 3) return 0;
        }
    }
    for (k = 1; k + 1 < na; k++) {
        int idx[3] = {0, k, k + 1};
        for (i = 0; i < 3; i++) {
            if (out) { out[n].abgr = col; out[n].x = a[idx[i]][0]; out[n].y = a[idx[i]][1]; out[n].z = 0; }
            n++;
        }
    }
    return n;
}

/* ---- building meshes ---- */
static void build_fill(TileMesh *m, size_t limit) {
    uint32_t off;
    VtLayerIter it;
    VtFeature f;
    int pass, n = 0;
    for (pass = 0; pass < 2; pass++) {
        off = sizeof(VtHeader);
        n = 0;
        m->nfill_nobuild = -1;
        while (vt_next_layer(m->blob, m->blob_size, &off, &it)) {
            int kind = it.layer.kind;
            if (it.layer.geom != VT_GEOM_TRI) continue;
            if (kind == VT_LAYER_BUILDING && m->nfill_nobuild < 0) m->nfill_nobuild = n;
            while (vt_next_feature(&it, &f)) {
                const uint8_t *cur = f.parts;
                uint32_t col = area_color(kind, f.cls);
                int p;
                for (p = 0; p < f.part_count; p++) {
                    const int16_t *xy;
                    int k, np = vt_next_part(&cur, &xy);
                    np -= np % 3;
                    for (k = 0; k < np; k += 3) n += clip_tri(xy + 2 * k, col, pass ? &m->fill[n] : NULL);
                }
            }
        }
        if (m->nfill_nobuild < 0) m->nfill_nobuild = n;
        if (pass == 0) {
            if (n == 0) break;
            if ((size_t)n <= limit / sizeof(Vertex)) m->fill = plat_alloc_aligned((size_t)n * sizeof(Vertex));
            if (!m->fill) { n = 0; m->nfill_nobuild = 0; break; }   /* nothing to draw: both counts 0 */
        }
    }
    m->nfill = n;
    if (m->fill) plat_cache_flush(m->fill, (size_t)n * sizeof(Vertex));
}

static void add_label(TileMesh *m, size_t limit, float x, float y, int prio, float minz, int kind, const char *name) {
    TileLabel *l;
    if (!name[0] || x < 0 || y < 0 || x >= VT_EXTENT || y >= VT_EXTENT) return;
    if (m->nlabels == m->label_capacity) {
        int nc = m->label_capacity ? m->label_capacity * 2 : 16;
        /* Keep room for realloc's possible old and new buffers at the same time. */
        if ((size_t)(nc + m->label_capacity) > limit / sizeof(TileLabel)) return;
        TileLabel *nl = realloc(m->labels, nc * sizeof(TileLabel));
        if (!nl) return;
        m->labels = nl;
        m->label_capacity = nc;
    }
    l = &m->labels[m->nlabels++];
    l->x = x; l->y = y; l->prio = (int16_t)prio; l->min_zoom = minz; l->kind = (uint8_t)kind;
    strncpy(l->name, name, sizeof(l->name) - 1);
    l->name[sizeof(l->name) - 1] = 0;
}

static void build_labels(TileMesh *m, size_t limit) {
    uint32_t off = sizeof(VtHeader);
    VtLayerIter it;
    VtFeature f;
    while (vt_next_layer(m->blob, m->blob_size, &off, &it)) {
        int kind = it.layer.kind;
        while (vt_next_feature(&it, &f)) {
            const uint8_t *cur = f.parts;
            const int16_t *xy;
            if (!f.name[0] || f.part_count < 1) continue;
            if (kind == VT_LAYER_PLACE) {
                int prio = f.cls == PLACE_CITY ? 0 : f.cls == PLACE_TOWN ? 1 : f.cls == PLACE_SUBURB ? 2 : 6;
                float mz = f.cls <= PLACE_TOWN ? 0 : f.cls == PLACE_SUBURB ? 12.5f : 15.5f;
                if (vt_next_part(&cur, &xy) >= 1) add_label(m, limit, xy[0], xy[1], prio, mz, kind, f.name);
            } else if ((kind == VT_LAYER_ROAD && f.cls <= ROAD_RESIDENTIAL) || kind == VT_LAYER_WATERWAY) {
                /* anchor at the midpoint of the longest segment inside the tile */
                int p, k, np;
                float best = 0, bx = 0, by = 0;
                for (p = 0; p < f.part_count; p++) {
                    np = vt_next_part(&cur, &xy);
                    for (k = 0; k + 1 < np; k++) {
                        float dx = xy[2 * k + 2] - xy[2 * k], dy = xy[2 * k + 3] - xy[2 * k + 1];
                        float l2 = dx * dx + dy * dy, mx = xy[2 * k] + dx * 0.5f, my = xy[2 * k + 1] + dy * 0.5f;
                        if (l2 > best && mx >= 0 && my >= 0 && mx < VT_EXTENT && my < VT_EXTENT) { best = l2; bx = mx; by = my; }
                    }
                }
                if (best > 0) {
                    int prio = kind == VT_LAYER_WATERWAY ? 5 : 3 + (f.cls >= ROAD_TERTIARY);
                    float mz = kind == VT_LAYER_WATERWAY ? 15 : f.cls <= ROAD_SECONDARY ? 14.5f : 15.5f;
                    add_label(m, limit, bx, by, prio, mz, kind, f.name);
                }
            }
        }
    }
}

static int emit_line(Vertex *out, const int16_t *xy, int np, float hw, uint32_t col) {
    int k, n = 0;
    for (k = 0; k + 1 < np; k++) {
        float x0 = xy[2 * k], y0 = xy[2 * k + 1], x1 = xy[2 * k + 2], y1 = xy[2 * k + 3];
        float dx = x1 - x0, dy = y1 - y0;
        if (dx == 0 && dy == 0) continue;
        if (out) {
            float l = sqrtf(dx * dx + dy * dy), ux = dx / l * hw, uy = dy / l * hw;
            float nx = -uy, ny = ux;
            x0 -= ux; y0 -= uy; x1 += ux; y1 += uy;   /* square caps hide joint gaps */
            Vertex *v = out + n;
#define SV(i, X, Y) v[i].abgr = col; v[i].x = X; v[i].y = Y; v[i].z = 0
            SV(0, x0 + nx, y0 + ny); SV(1, x1 + nx, y1 + ny); SV(2, x1 - nx, y1 - ny);
            SV(3, x0 + nx, y0 + ny); SV(4, x1 - nx, y1 - ny); SV(5, x0 - nx, y0 - ny);
#undef SV
        }
        n += 6;
    }
    return n;
}

enum { ROAD_COUNT, ROAD_EMIT, ROAD_DONE, ROAD_FAILED };

static void add_road_style(TileRoadBuild *r, int lane, float width, uint32_t color) {
    int i = r->nstyles++;
    r->style[i].lane = lane;
    r->style[i].half_width = width * 0.5f * r->units_per_pixel;
    r->style[i].color = color;
}

static void road_styles(TileRoadBuild *r, int kind, int cls) {
    r->nstyles = 0;
    if (kind == VT_LAYER_WATERWAY) {
        if (r->view_zoom < 13 && cls != 1) return;
        float width = (cls == 1 ? 3.5f : 1.4f) * powf(1.5f, r->zoom - 16);
        if (width < 1) width = 1;
        if (r->mini) width *= TC_MINIMAP_WIDTH;
        add_road_style(r, 0, width, COL_WATER_LINE);
    } else if (kind == VT_LAYER_ROAD && road_visible(cls, r->view_zoom)) {
        unsigned i;
        uint32_t color = road_fill(cls);
        for (i = 0; i < NORDER && ROAD_ORDER[i] != cls; i++) {}
        if (i == NORDER) return;
        float width = road_width_px(cls, r->zoom);
        if (r->mini) {
            width *= cls == ROAD_FOOTWAY || cls == ROAD_PATH || cls == ROAD_CYCLEWAY
                ? TC_MINIMAP_PATH_WIDTH : TC_MINIMAP_WIDTH;
            if (color == COL_FOOTWAY) color = MM_COL_FOOTWAY;
            if (color == COL_PATH) color = MM_COL_PATH;
        }
        if (has_casing(cls) && r->view_zoom >= 13)
            add_road_style(r, 1 + i, width + (r->mini ? 1.5f : 2.0f), road_case(cls));
        add_road_style(r, 1 + NORDER + i, width, color);
    }
}

static void next_road_pass(TileRoadBuild *r) {
    if (r->phase == ROAD_EMIT) { r->phase = ROAD_DONE; return; }
    uint32_t total = 0;
    for (unsigned i = 0; i < TC_ROAD_LANES; i++) {
        uint32_t count = r->cursor[i];
        r->cursor[i] = total;
        total += count;
    }
    if (total > r->room / sizeof(Vertex)) { r->phase = ROAD_FAILED; return; }
    /* Equal-sized roads at adjacent zoom buckets can reuse the buffer retired after the GPU sync. */
    if (total && total == (uint32_t)r->retired_vertices) r->back = r->retired;
    else {
        plat_free_aligned(r->retired);
        if (total) r->back = plat_alloc_aligned((size_t)total * sizeof(Vertex));
    }
    r->retired = NULL;
    r->retired_vertices = 0;
    if (!total) { r->phase = ROAD_DONE; return; }
    if (!r->back) { r->phase = ROAD_FAILED; return; }
    r->nvertices = total;
    r->off = sizeof(VtHeader);
    memset(&r->layer, 0, sizeof(r->layer));
    r->phase = ROAD_EMIT;
}

/* Worker time per slice. The worker runs below the render thread's priority, so a slice never delays a
 * frame; the budget only bounds how long chunk reads queued behind it wait. A whole tile usually fits in
 * one or two slices. The stress test uses single-step slices to exercise resumption mid-polyline. */
#ifdef PN_STREAM_STRESS
#define ROAD_SLICE_S 0.0
#else
#define ROAD_SLICE_S 0.004
#endif

/* Two passes through the tile. Per-style cursors preserve water/casing/fill order without a feature
 * array or sort. Each slice returns the loader to its queue, including on a long single polyline. */
static void build_line_slice(void *arg) {
    TileRoadBuild *r = arg;
    double until = plat_time() + ROAD_SLICE_S;
    int segments = 2048;
    int steps = 256;
    for (;;) {
        if (segments <= 0 || steps-- <= 0) {
            if (plat_time() >= until) return;
            segments = 2048;
            steps = 256;
        }
        if (r->npoints > 1) {
            int n = r->npoints - 1;
            if (n > segments) n = segments;
            for (int i = 0; i < r->nstyles; i++) {
                uint32_t *at = &r->cursor[r->style[i].lane];
                Vertex *out = r->back ? r->back + *at : NULL;
                *at += emit_line(out, r->xy, n + 1, r->style[i].half_width, r->style[i].color);
            }
            r->xy += 2 * n;
            r->npoints -= n;
            segments -= n;
        } else if (r->nparts) {
            r->npoints = vt_next_part(&r->parts, &r->xy);
            r->nparts--;
        } else {
            VtFeature f;
            if (vt_next_feature(&r->layer, &f)) {
                road_styles(r, r->layer.layer.kind, f.cls);
                if (r->nstyles) { r->parts = f.parts; r->nparts = f.part_count; }
            } else {
                if (!vt_next_layer(r->tile->blob, r->tile->blob_size, &r->off, &r->layer)) {
                    next_road_pass(r);
                    if (r->phase != ROAD_EMIT) return;
                    continue;
                }
                if (r->layer.layer.geom != VT_GEOM_LINE) r->layer.feature_left = 0;
            }
        }
    }
}

static void collect_lines(TileCache *c) {
    TileRoadBuild *r = &c->roads;
    TileMesh *m = r->tile;
    if (!m) return;
    if (r->running) {
        if (!loader_collect(&r->job, 0)) return;
        r->running = 0;
    }
    if (r->wanted == r->bucket && m->last_used >= c->frame - 1) {
        if (r->phase < ROAD_DONE) {
            /* Keep the worker busy between frames; tc_build_lines also resubmits while drawing. */
            r->running = loader_submit(&r->job, build_line_slice, r) == 0;
            return;
        }
        size_t bytes = (size_t)r->nvertices * sizeof(Vertex);
        size_t room = c->budget - c->bytes;
#ifdef __PSP__
        room -= c->pending_budget;
#endif
        if (r->phase == ROAD_DONE && bytes <= room) {
            size_t old_bytes = (size_t)m->nlines * sizeof(Vertex);
            prof_begin(PROF_TILES);
            plat_cache_flush(r->back, bytes);
            r->retired = m->lines;
            r->retired_vertices = m->nlines;
            m->lines = r->back;
            r->back = NULL;
            m->nlines = r->nvertices;
            c->bytes = c->bytes - old_bytes + bytes;
            m->bytes = m->bytes - old_bytes + bytes;
            prof_end(PROF_TILES);
        }
        /* Keep the previous front on allocation failure and try again at a different zoom. */
        m->lines_bucket = r->bucket;
    }
    if (r->back) {
        r->retired = r->back;
        r->retired_vertices = r->nvertices;
        r->back = NULL;
    }
    r->tile = NULL;
}

void tc_build_lines(TileCache *c, TileMesh *m, int bucket) {
    TileRoadBuild *r = &c->roads;
    if (r->tile && r->tile != m) return;
    if (r->tile) {
        /* The render thread can record a new request while the previous slice still owns its fields. */
        r->wanted = bucket;
        if (r->running || r->bucket != bucket) return;
    } else {
        if (m->lines_bucket == bucket) return;
        r->tile = m;
        r->bucket = r->wanted = bucket;
        r->off = sizeof(VtHeader);
        r->phase = ROAD_COUNT;
        r->npoints = r->nparts = r->nvertices = 0;
        memset(&r->layer, 0, sizeof(r->layer));
        memset(r->cursor, 0, sizeof(r->cursor));
        r->mini = bucket >= TC_MINIMAP_BUCKET;
        r->zoom = (r->mini ? bucket - TC_MINIMAP_BUCKET : bucket) * 0.5f;
        r->view_zoom = r->mini ? r->zoom + TC_MINIMAP_SHOW : r->zoom;
        r->units_per_pixel = VT_EXTENT / (256.0f * powf(2.0f, r->zoom - m->z));
        r->room = c->budget - c->bytes;
#ifdef __PSP__
        r->room -= c->pending_budget;
#endif
    }
    r->running = loader_submit(&r->job, build_line_slice, r) == 0;
}

static void evict(TileCache *c, size_t need) {
    while (c->bytes + need > c->budget) {
        int i, best = -1;
        for (i = 0; i < TILECACHE_MAX; i++) {
            TileMesh *m = &c->t[i];
            if (!m->in_use || m == c->roads.tile || m->last_used >= c->frame) continue;   /* never evict what this frame drew */
            if (best < 0 || m->last_used < c->t[best].last_used) best = i;
        }
        if (best < 0) return;
        free_mesh(c, &c->t[best]);
        c->stat_evictions++;
    }
}

static TileMesh *publish_tile(TileCache *c, TileMesh *tile) {
    int i;
    for (i = 0; i < TILECACHE_MAX && c->t[i].in_use; i++) {}
    if (i == TILECACHE_MAX) {
        size_t keep = c->budget;
        c->budget = c->bytes ? c->bytes - 1 : 0;
        evict(c, 0);
        c->budget = keep;
        for (i = 0; i < TILECACHE_MAX && c->t[i].in_use; i++) {}
    }
    if (i == TILECACHE_MAX || tile->bytes > c->budget - c->bytes) return NULL;
    TileMesh *m = &c->t[i];
    *m = *tile;
    m->last_used = c->frame;
    c->bytes += m->bytes;
    c->stat_loads++;
    return m;
}

static const char *decode_tile(TileMesh *m, size_t budget) {
    const char *error;
    if (vt_validate(m->blob, m->blob_size, &error) != 0) return error;
    m->lines_bucket = -1;
    m->bytes = m->blob_size + sizeof(*m);
    build_fill(m, budget - m->bytes);
    m->bytes += (size_t)m->nfill * sizeof(Vertex);
    build_labels(m, budget - m->bytes);
    m->bytes += (size_t)m->label_capacity * sizeof(TileLabel);
    m->in_use = 1;
    return NULL;
}

#ifdef __PSP__
static void decode_pending_tile(void *arg) {
    TileCache *c = arg;
    double start = plat_time();
    decode_tile(&c->pending_tile, c->pending_budget);
    c->pending_decode_us = (unsigned)((plat_time() - start) * 1000000);
}

static void retry_tile(TileCache *c, int region, int z, int x, int y, int frames) {
    unsigned i = c->retry_next++ % (sizeof(c->retry) / sizeof(c->retry[0]));
    c->retry[i].region = region;
    c->retry[i].z = z;
    c->retry[i].x = x;
    c->retry[i].y = y;
    c->retry[i].until = c->frame + frames;
}

static void collect_tile(TileCache *c) {
    if (!c->pending_file) return;
    int result = plat_fread_poll(c->pending_file, 0);
    if (result == -2) return;
    TileMesh *tile = &c->pending_tile;
    c->pending_file = NULL;
    c->pending_budget = 0;
    if (c->pending_decode_us >= 4000) plat_log("tile worker decode: %u us", c->pending_decode_us);
    if (!tile->in_use || !publish_tile(c, tile)) {
        retry_tile(c, tile->region, tile->z, tile->x, tile->y, result == (int)tile->blob_size ? 120 : 30);
        release_mesh(tile);
    } else {
        memset(tile, 0, sizeof(*tile));  /* ownership transferred to the cache */
    }
}
#endif

static TileMesh *tc_load(TileCache *c, Pak *pak, int region, int z, int x, int y, int *absent) {
    TileMesh *m = tc_peek(c, region, z, x, y);
    *absent = 0;
    if (m) { m->last_used = c->frame; return m; }
    if (x < 0 || y < 0 || x >= (1 << z) || y >= (1 << z)) { *absent = 1; return NULL; }
#ifdef __PSP__
    if (!pak->f) return NULL;   /* Region pack still opening. */
#endif
    const PakEntry *e = pak_find(pak, (uint32_t)z, (uint32_t)x, (uint32_t)y);
    if (!pak_entry_readable(pak, e)) { *absent = 1; return NULL; }
#ifdef __PSP__
    if (e->size > (1u << 20)) { *absent = 1; return NULL; }
    if (c->pending_file || psp_file_busy(pak->f)) return NULL;
    for (unsigned i = 0; i < sizeof(c->retry) / sizeof(c->retry[0]); i++)
        if (c->frame < c->retry[i].until && c->retry[i].region == region && c->retry[i].z == z &&
            c->retry[i].x == x && c->retry[i].y == y) return NULL;
#endif
    if (c->loads_this_frame >= c->load_budget) return NULL;
    c->loads_this_frame++;
    size_t need = e->size + sizeof(TileMesh);
    if (need > c->budget) { *absent = 1; return NULL; }
#ifdef __PSP__
    size_t target = (size_t)e->size * 6 + sizeof(TileMesh);
    if (target > c->budget) target = c->budget;
#else
    size_t target = (size_t)e->size * 3 + sizeof(TileMesh);
    if (target > c->budget) target = need;
#endif
    evict(c, target);
    if (need > c->budget - c->bytes) return NULL;
#ifdef __PSP__
    void *blob = plat_alloc_aligned(e->size);
    if (!blob) return NULL;
    c->pending_tile = (TileMesh){ .blob = blob, .blob_size = e->size, .region = region, .z = z, .x = x, .y = y };
    c->pending_budget = c->budget - c->bytes;
    if (c->pending_budget > target) c->pending_budget = target;
    c->pending_decode_us = 0;
    if (psp_read_then(pak->f, e->offset, blob, e->size, decode_pending_tile, c) != 0) {
        release_mesh(&c->pending_tile);
        c->pending_budget = 0;
        return NULL;
    }
    c->pending_file = pak->f;
    return NULL;
#else
    void *blob = pak_read(pak, e);
    if (!blob) { *absent = 1; return NULL; }
    TileMesh tile = { .blob = blob, .blob_size = e->size, .region = region, .z = z, .x = x, .y = y };
    prof_begin(PROF_TILES);
    const char *error = decode_tile(&tile, c->budget - c->bytes);
    prof_end(PROF_TILES);
    if (error) plat_log("tile %d/%d/%d: %s", z, x, y, error);
    else m = publish_tile(c, &tile);
    if (!m) {
        release_mesh(&tile);
        *absent = 1;
    }
    return m;
#endif
}

#ifdef __PSP__
/* Region indexes open on the I/O worker so a cold pack never stalls a frame. The worker closes the
 * slot's previous pack first, so retiring one costs the main thread nothing either. */
static void open_slot(void *arg) {
    TilePaks *p = arg;
    Pak *pak = &p->slots[p->open_slot].pak;
    if (p->open_close) pak_close(pak);
    memset(pak, 0, sizeof(*pak));
    p->open_result = pak_open(pak, p->open_path, PAK_KIND_TILES);
}

static void collect_open(TilePaks *p, int wait) {
    if (!p->opening || !psp_io_collect(&p->open_job, wait)) return;
    p->opening = 0;
    int s = p->open_slot;
    if (p->open_result == 0) {
        p->slots[s].used = ++p->clock;
        plat_log("map: region %d index %u entries", p->slots[s].region, p->slots[s].pak.hdr.count);
        psp_memory_log("map pack");
    } else {
        p->retry_after[p->slots[s].region] = g_app.now + 2.0;
        plat_log("map: %s", p->slots[s].pak.error);
    }
}
#endif

/* Callers clear every TileCache that reads these packs first, so no tile read is in flight. */
void tc_close_paks(TilePaks *paks) {
    int i;
#ifdef __PSP__
    collect_open(paks, 1);
#endif
    for (i = 0; i < TILE_PAK_MAX; i++)
        if (paks->slots[i].used) pak_close(&paks->slots[i].pak);
    memset(paks, 0, sizeof(*paks));
}

TileMesh *tc_get_region(TilePaks *paks, TileCache *c, int region, int z, int x, int y, int *absent) {
    TileMesh *m = tc_peek(c, region, z, x, y);
    int i, slot = -1;
    *absent = 0;
    if (m) { m->last_used = c->frame; return m; }
    if (x < 0 || y < 0 || x >= (1 << z) || y >= (1 << z)) { *absent = 1; return NULL; }
#ifdef __PSP__
    collect_open(paks, 0);
#endif
    if (c->loads_this_frame >= c->load_budget || g_app.now < paks->retry_after[region]) return NULL;
    for (i = 0; i < TILE_PAK_MAX; i++) {
        if (paks->slots[i].used && paks->slots[i].region == region) { slot = i; break; }
#ifdef __PSP__
        /* Never retire the slot being opened or a pack with a tile read in flight (either cache). */
        if ((paks->opening && i == paks->open_slot) || psp_file_busy(paks->slots[i].pak.f)) continue;
#endif
        if (slot < 0 || paks->slots[i].used < paks->slots[slot].used) slot = i;
    }
    if (i == TILE_PAK_MAX) {
        const RegionInfo *r = &g_app.regions[region];
        char rel[256];
        if (slot < 0) return NULL;
        snprintf(rel, sizeof(rel), "%s%s", r->dir, r->pak);
#ifdef __PSP__
        if (paks->opening || !plat_running()) return NULL;
        snprintf(paks->open_path, sizeof(paks->open_path), "%s", app_path(rel));
        paks->open_slot = slot;
        paks->open_close = paks->slots[slot].used != 0;
        if (psp_io_submit(&paks->open_job, open_slot, paks) != 0) return NULL;
        paks->opening = 1;
        paks->slots[slot].used = 0;
        paks->slots[slot].region = region;
        c->loads_this_frame++;
        return NULL;
#else
        if (paks->slots[slot].used) pak_close(&paks->slots[slot].pak);
        paks->slots[slot].used = 0;
        if (pak_open(&paks->slots[slot].pak, app_path(rel), PAK_KIND_TILES) != 0) {
            c->loads_this_frame++;
            paks->retry_after[region] = g_app.now + 1.0;
            plat_log("map: %s", paks->slots[slot].pak.error);
            return NULL;
        }
        paks->slots[slot].region = region;
#endif
    }
    paks->slots[slot].used = ++paks->clock;
    return tc_load(c, &paks->slots[slot].pak, region, z, x, y, absent);
}
