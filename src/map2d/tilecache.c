#include "tilecache.h"
#include "../ui/palette.h"
#include "../core/prof.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void tc_init(TileCache *c, size_t budget, int lpf) {
    memset(c, 0, sizeof(*c));
    c->budget = budget;
    c->load_budget = lpf;
}

static void free_mesh(TileCache *c, TileMesh *m) {
    if (m->blob) plat_free_aligned(m->blob);
    if (m->fill) plat_free_aligned(m->fill);
    if (m->lines) plat_free_aligned(m->lines);
    if (m->labels) free(m->labels);
    c->bytes -= m->bytes;
    memset(m, 0, sizeof(*m));
}

void tc_clear(TileCache *c) {
    int i;
    for (i = 0; i < TILECACHE_MAX; i++) if (c->t[i].in_use) free_mesh(c, &c->t[i]);
    c->bytes = 0;
}

void tc_begin_frame(TileCache *c) {
    c->frame++;
    c->loads_this_frame = 0;
    c->rebuilds_this_frame = 0;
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
#define NORDER 12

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
static void build_fill(TileMesh *m) {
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
            m->fill = plat_alloc_aligned((size_t)n * sizeof(Vertex));
            if (!m->fill) { n = 0; m->nfill_nobuild = 0; break; }   /* nothing to draw: both counts 0 */
        }
    }
    m->nfill = n;
    if (m->fill) plat_cache_flush(m->fill, (size_t)n * sizeof(Vertex));
}

static void add_label(TileMesh *m, int *cap, float x, float y, int prio, float minz, int kind, const char *name) {
    TileLabel *l;
    if (!name[0] || x < 0 || y < 0 || x >= VT_EXTENT || y >= VT_EXTENT) return;
    if (m->nlabels == *cap) {
        int nc = *cap ? *cap * 2 : 16;
        TileLabel *nl = realloc(m->labels, nc * sizeof(TileLabel));
        if (!nl) return;
        m->labels = nl;
        *cap = nc;
    }
    l = &m->labels[m->nlabels++];
    l->x = x; l->y = y; l->prio = (int16_t)prio; l->min_zoom = minz; l->kind = (uint8_t)kind;
    strncpy(l->name, name, sizeof(l->name) - 1);
    l->name[sizeof(l->name) - 1] = 0;
}

static void build_labels(TileMesh *m) {
    uint32_t off = sizeof(VtHeader);
    VtLayerIter it;
    VtFeature f;
    int cap = 0;
    while (vt_next_layer(m->blob, m->blob_size, &off, &it)) {
        int kind = it.layer.kind;
        while (vt_next_feature(&it, &f)) {
            const uint8_t *cur = f.parts;
            const int16_t *xy;
            if (!f.name[0] || f.part_count < 1) continue;
            if (kind == VT_LAYER_PLACE) {
                int prio = f.cls == PLACE_CITY ? 0 : f.cls == PLACE_TOWN ? 1 : f.cls == PLACE_SUBURB ? 2 : 6;
                float mz = f.cls <= PLACE_TOWN ? 0 : f.cls == PLACE_SUBURB ? 12.5f : 15.5f;
                if (vt_next_part(&cur, &xy) >= 1) add_label(m, &cap, xy[0], xy[1], prio, mz, kind, f.name);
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
                    add_label(m, &cap, bx, by, prio, mz, kind, f.name);
                }
            }
        }
    }
}

typedef struct { int kind, cls, nparts; const uint8_t *parts; } LineFeat;

static int emit_line(Vertex *out, const int16_t *xy, int np, float hw, uint32_t col) {
    int k, n = 0;
    for (k = 0; k + 1 < np; k++) {
        float x0 = xy[2 * k], y0 = xy[2 * k + 1], x1 = xy[2 * k + 2], y1 = xy[2 * k + 3];
        float dx = x1 - x0, dy = y1 - y0, l = sqrtf(dx * dx + dy * dy), ux, uy, nx, ny;
        if (l < 1e-3f) continue;
        ux = dx / l * hw; uy = dy / l * hw;
        nx = -uy; ny = ux;
        x0 -= ux; y0 -= uy; x1 += ux; y1 += uy;   /* square caps hide joint gaps */
        if (out) {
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

void tc_build_lines(TileCache *c, TileMesh *m, int bucket) {
    uint32_t off = sizeof(VtHeader);
    VtLayerIter it;
    VtFeature f;
    LineFeat *feats = NULL;
    int nf = 0, cap = 0, pass, i, o, n = 0;
    int mini = bucket >= TC_MINIMAP_BUCKET;
    float zoom = (mini ? bucket - TC_MINIMAP_BUCKET : bucket) * 0.5f;
    float vz = mini ? zoom + TC_MINIMAP_SHOW : zoom;   /* zoom used for "is this class shown" */
    float units_per_px = VT_EXTENT / (256.0f * powf(2.0f, zoom - m->z));
    if (m->lines && m->lines_bucket == bucket) return;
    if (m->lines && c->rebuilds_this_frame >= TC_REBUILDS_PER_FRAME) return;   /* next frame */
    c->rebuilds_this_frame++;
    prof_begin(PROF_TILES);
    if (m->lines) {
        plat_free_aligned(m->lines);
        m->lines = NULL;
    }
    m->bytes -= (size_t)m->nlines * sizeof(Vertex);
    c->bytes -= (size_t)m->nlines * sizeof(Vertex);
    m->nlines = 0;
    m->lines_bucket = bucket;
    while (vt_next_layer(m->blob, m->blob_size, &off, &it)) {
        if (it.layer.geom != VT_GEOM_LINE) continue;
        while (vt_next_feature(&it, &f)) {
            if (nf == cap) {
                int nc = cap ? cap * 2 : 64;
                LineFeat *nfp = realloc(feats, nc * sizeof(LineFeat));
                if (!nfp) break;              /* keep cap: the old array is still the one in use */
                feats = nfp;
                cap = nc;
            }
            feats[nf].kind = it.layer.kind;
            feats[nf].cls = f.cls;
            feats[nf].nparts = f.part_count;
            feats[nf].parts = f.parts;
            nf++;
        }
    }
    /* pass 0: count, pass 1: emit. Order: waterways, road casings, road fills (by priority). */
    for (pass = 0; pass < 2; pass++) {
        Vertex *out = pass ? m->lines : NULL;
        n = 0;
        for (i = 0; i < nf; i++) {
            const uint8_t *cur = feats[i].parts;
            float w;
            int p;
            if (feats[i].kind != VT_LAYER_WATERWAY) continue;
            w = (feats[i].cls == 1 ? 3.5f : 1.4f) * powf(1.5f, zoom - 16);
            if (w < 1) w = 1;
            if (mini) w *= TC_MINIMAP_WIDTH;
            if (vz < 13 && feats[i].cls != 1) continue;
            for (p = 0; p < feats[i].nparts; p++) {
                const int16_t *xy;
                int np = vt_next_part(&cur, &xy);
                n += emit_line(out ? out + n : NULL, xy, np, w * 0.5f * units_per_px, COL_WATER_LINE);
            }
        }
        for (o = 0; o < 2 * NORDER; o++) {
            int casing = o < NORDER, cls = ROAD_ORDER[o % NORDER];
            float w;
            if (!road_visible(cls, vz)) continue;
            if (casing && (!has_casing(cls) || vz < 13)) continue;
            w = road_width_px(cls, zoom);
            if (mini) w *= cls == ROAD_FOOTWAY || cls == ROAD_PATH || cls == ROAD_CYCLEWAY ? TC_MINIMAP_PATH_WIDTH : TC_MINIMAP_WIDTH;
            w += casing ? (mini ? 1.5f : 2.0f) : 0.0f;
            for (i = 0; i < nf; i++) {
                const uint8_t *cur = feats[i].parts;
                int p;
                if (feats[i].kind != VT_LAYER_ROAD || feats[i].cls != cls) continue;
                for (p = 0; p < feats[i].nparts; p++) {
                    const int16_t *xy;
                    int np = vt_next_part(&cur, &xy);
                    n += emit_line(out ? out + n : NULL, xy, np, w * 0.5f * units_per_px,
                                   casing ? road_case(cls) : road_fill(cls));
                }
            }
        }
        if (pass == 0) {
            if (n == 0) break;
            m->lines = plat_alloc_aligned((size_t)n * sizeof(Vertex));
            if (!m->lines) { n = 0; break; }
        }
    }
    free(feats);
    m->nlines = n;
    if (m->lines) plat_cache_flush(m->lines, (size_t)n * sizeof(Vertex));
    m->bytes += (size_t)n * sizeof(Vertex);
    c->bytes += (size_t)n * sizeof(Vertex);
    prof_end(PROF_TILES);
}

static void evict(TileCache *c, size_t need) {
    while (c->bytes + need > c->budget) {
        int i, best = -1;
        for (i = 0; i < TILECACHE_MAX; i++) {
            TileMesh *m = &c->t[i];
            if (!m->in_use || m->last_used >= c->frame) continue;   /* never evict what this frame drew */
            if (best < 0 || m->last_used < c->t[best].last_used) best = i;
        }
        if (best < 0) return;
        free_mesh(c, &c->t[best]);
        c->stat_evictions++;
    }
}

static TileMesh *tc_load(TileCache *c, Pak *pak, int region, int z, int x, int y, int *absent) {
    TileMesh *m;
    const PakEntry *e;
    const char *err;
    int i;
    e = pak_find(pak, (uint32_t)z, (uint32_t)x, (uint32_t)y);
    if (!e) { *absent = 1; return NULL; }
    c->loads_this_frame++;
    evict(c, e->size * 3);
    for (i = 0; i < TILECACHE_MAX && c->t[i].in_use; i++) {}
    if (i == TILECACHE_MAX) {     /* table full: evict LRU slot */
        size_t keep = c->budget;
        c->budget = c->bytes > 0 ? c->bytes - 1 : 0;
        evict(c, 0);
        c->budget = keep;
        for (i = 0; i < TILECACHE_MAX && c->t[i].in_use; i++) {}
        if (i == TILECACHE_MAX) return NULL;
    }
    m = &c->t[i];
    memset(m, 0, sizeof(*m));
    m->blob = pak_read(pak, e);
    if (!m->blob) { *absent = 1; return NULL; }
    m->blob_size = e->size;
    if (vt_validate(m->blob, e->size, &err) != 0) {
        plat_log("tile %d/%d/%d: %s", z, x, y, err);
        plat_free_aligned(m->blob);
        m->blob = NULL;
        *absent = 1;
        return NULL;
    }
    m->in_use = 1;
    m->region = region; m->z = z; m->x = x; m->y = y;
    prof_begin(PROF_TILES);
    build_fill(m);
    build_labels(m);
    prof_end(PROF_TILES);
    m->bytes = e->size + (size_t)m->nfill * sizeof(Vertex) + (size_t)m->nlabels * sizeof(TileLabel) + sizeof(TileMesh);
    c->bytes += m->bytes;
    m->last_used = c->frame;
    c->stat_loads++;
    return m;
}

void tc_close_paks(TilePaks *paks) {
    int i;
    for (i = 0; i < TILE_PAK_MAX; i++)
        if (paks->slots[i].used) pak_close(&paks->slots[i].pak);
    memset(paks, 0, sizeof(*paks));
}

TileMesh *tc_get_region(TilePaks *paks, TileCache *c, int region, int z, int x, int y, int *absent) {
    TileMesh *m = tc_peek(c, region, z, x, y);
    int i, slot = 0;
    *absent = 0;
    if (m) { m->last_used = c->frame; return m; }
    if (x < 0 || y < 0 || x >= (1 << z) || y >= (1 << z)) { *absent = 1; return NULL; }
    if (c->loads_this_frame >= c->load_budget || g_app.now < paks->retry_after[region]) return NULL;
    for (i = 0; i < TILE_PAK_MAX; i++) {
        if (paks->slots[i].used && paks->slots[i].region == region) { slot = i; break; }
        if (paks->slots[i].used < paks->slots[slot].used) slot = i;
    }
    if (i == TILE_PAK_MAX) {
        const RegionInfo *r = &g_app.regions[region];
        char rel[256];
        if (paks->slots[slot].used) pak_close(&paks->slots[slot].pak);
        paks->slots[slot].used = 0;
        snprintf(rel, sizeof(rel), "%s%s", r->dir, r->pak);
        if (pak_open(&paks->slots[slot].pak, app_path(rel), PAK_KIND_TILES) != 0) {
            c->loads_this_frame++;
            paks->retry_after[region] = g_app.now + 1.0;
            plat_log("map: %s", paks->slots[slot].pak.error);
            return NULL;
        }
        paks->slots[slot].region = region;
    }
    paks->slots[slot].used = ++paks->clock;
    return tc_load(c, &paks->slots[slot].pak, region, z, x, y, absent);
}
