#include "chunks.h"
#include "mesh.h"
#include "grade.h"
#include "sway.h"
#include "../core/prof.h"
#ifdef __PSP__
#include "../platform/psp/hw.h"
#endif
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define V1_MAX_PSUBS 64
#define UNLOAD_MARGIN 96.0f     /* unload chunks this far beyond the streaming radius */
#define RING_PENALTY 100000.0f /* pick_job: glow-ring chunks (past core_r) only once the core is complete */
#define STRIP_MARGIN 60.0f      /* drop lod 1 from chunks this far beyond near_load */
#define UPGRADE_PENALTY 30.0f   /* a missing chunk at d beats an upgrade at d - 30 m */
/* Chunks this close to the streaming centre (the player) are never freed: world.c keeps pointers to
 * their collider rings between world_update and world_draw (physics, camera collision). */
#define PROTECT_R 72.0f
#define CHUNK_MAX_BYTES (4u << 20)   /* larger pack entries are treated as corrupt (v1 chunks are < 1 MB) */

enum { CHUNK_FORMAT = -1, CHUNK_BUDGET = -2, CHUNK_READ = -3, CHUNK_ALLOC = -4 };

/* Submeshes of a blob being loaded (vertices still inside the blob, float format). */
typedef struct { const uint8_t *v; uint32_t n; int kind, lod, material; } PSub;
typedef struct { PSub s[PNCK_MAX_SUBS]; int n; } PSubs;

static Vertex sub_vertex(const PSub *s, uint32_t i) {
    Vertex v;
    if (s->material) memcpy(&v, s->v + i * sizeof(TVertexDisk) + 4, sizeof(v));
    else memcpy(&v, s->v + i * sizeof(Vertex), sizeof(v));
    return v;
}

#ifdef __PSP__
typedef struct { Pak *pak; const char *path; int result; } OpenChunks;
static void open_chunks(void *arg) {
    OpenChunks *open = arg;
    open->result = pak_open(open->pak, open->path, PAK_KIND_CHUNKS);
}
#endif

int cc_open(ChunkCache *c, const char *path, int chunk_size, const int range[4], uint32_t budget, char *err, int errn) {
    uint32_t i;
    memset(c, 0, sizeof(*c));
    c->budget = budget;
#ifdef __PSP__
    if (psp_low_memory() && c->budget > (5u << 20)) c->budget = 5u << 20;
#endif
    c->chunk_size = chunk_size > 0 ? chunk_size : 128;
    c->fmt = r_mesh_format();
    c->near_load = 140.0f;
    memcpy(c->range, range, sizeof(c->range));
#ifdef __PSP__
    OpenChunks open = { .pak = &c->pak, .path = path, .result = -1 };
    PspIoJob job = {0};
    if (!plat_running() || psp_io_submit(&job, open_chunks, &open) != 0) {
        snprintf(err, errn, "chunk loader unavailable");
        return -1;
    }
    psp_io_collect(&job, 1);
    int result = open.result;
    uint32_t stage_limit = psp_low_memory() ? 1u << 20 : CHUNK_MAX_BYTES;
#else
    int result = pak_open(&c->pak, path, PAK_KIND_CHUNKS);
    uint32_t stage_limit = CHUNK_MAX_BYTES;
#endif
    if (result != 0) {
        snprintf(err, errn, "%s", c->pak.error);
        return -1;
    }
    c->bad = calloc(c->pak.hdr.count ? c->pak.hdr.count : 1, 1);
    for (i = 0; c->bad && i < c->pak.hdr.count; i++) {
        const PakEntry *e = &c->pak.entries[i];
        /* a corrupt index entry must not size (or wrap) the read buffer: cap it, and no offset overflow */
        unsigned min_size;
        if (e->k2 != 0 && e->k2 != PNCK_ROOF_KEY) continue;
        min_size = e->k2 == 0 ? sizeof(ChunkHeader) : sizeof(RoofHeader);
        if (e->size < min_size || e->size > stage_limit || !pak_entry_readable(&c->pak, e)) {
            c->bad[i] = 1;
            c->nbad++;
            continue;
        }
        if (e->k2 == 0 && e->size > c->stage_cap) c->stage_cap = e->size;
    }
    c->stage = c->bad ? plat_alloc_aligned(c->stage_cap + 16) : NULL;
    if (!c->stage) {
        free(c->bad);
        c->bad = NULL;
        snprintf(err, errn, "out of memory for a %u byte chunk read buffer", (unsigned)c->stage_cap);
        pak_close(&c->pak);
        return -1;
    }
    c->open = 1;
#ifdef __PSP__
    plat_log("chunks: index %u, stage %u B, cache budget %u B", c->pak.hdr.count, c->stage_cap, c->budget);
    psp_memory_log("campus pack");
#endif
    return 0;
}

static void bury(ChunkCache *c, WCol *cols, uint32_t bytes) {
    if (!cols) return;
    /* At most WC_SLOTS retirements plus one failed publication per update. */
    c->grave_bytes += bytes;
    c->grave[c->ngrave++] = cols;
}
static void empty_grave(ChunkCache *c) {
    while (c->ngrave > 0) free(c->grave[--c->ngrave]);
    c->grave_bytes = 0;
}

static void discard_prepared(ChunkCache *c) {
    WChunk *w = &c->prepared;
    if (w->vbuf) plat_free_aligned(w->vbuf);
    if (w->cols) free(w->cols);
    if (w->roof_grid) free(w->roof_grid);
    if (c->pend_roof) plat_free_aligned(c->pend_roof);
    c->pend_roof = NULL;
    memset(w, 0, sizeof(*w));
}

static int collect_chunk(ChunkCache *c, int wait);

static void free_slot(ChunkCache *c, WChunk *w) {
    if (w->vbuf) plat_free_aligned(w->vbuf);
    bury(c, w->cols, w->size - w->vbytes);   /* counts the roof grid too until the grave empties: conservative */
    free(w->roof_grid);                       /* roof queries never hold pointers across frames */
    c->bytes -= w->size;
    memset(w, 0, sizeof(*w));
}

void cc_close(ChunkCache *c) {
    int i;
    if (c->pending) {
        collect_chunk(c, 1);
        discard_prepared(c);
        c->pend_strip = NULL;
    }
    c->pending = 0;
    for (i = 0; i < WC_SLOTS; i++) if (c->slot[i].used) free_slot(c, &c->slot[i]);
    empty_grave(c);
    free(c->bad);
    c->bad = NULL;
    if (c->stage) plat_free_aligned(c->stage);
    c->stage = NULL;
    if (c->open) pak_close(&c->pak);
    c->open = 0;
}

WChunk *cc_get(ChunkCache *c, int cx, int cz) {
    int i;
    for (i = 0; i < WC_SLOTS; i++)
        if (c->slot[i].used && c->slot[i].cx == cx && c->slot[i].cz == cz) return &c->slot[i];
    return NULL;
}

static WChunk *get_default(void *u, int cx, int cz) { return cc_get((ChunkCache *)u, cx, cz); }

int cc_is_paved(ChunkCache *c, float x, float z) { return cc_is_paved_via(c, x, z, get_default, c); }

int cc_is_paved_via(ChunkCache *c, float x, float z, WChunk *(*get)(void *u, int cx, int cz), void *u) {
    float scale = (float)WC_SURFACE_GRID / c->chunk_size;
    int gx = (int)floorf(x * scale), gz = (int)floorf(z * scale);
    int x0 = (int)floorf((float)(gx - WC_SURFACE_BORDER) / WC_SURFACE_GRID);
    int z0 = (int)floorf((float)(gz - WC_SURFACE_BORDER) / WC_SURFACE_GRID);
    int x1 = (int)floorf((float)(gx + WC_SURFACE_BORDER) / WC_SURFACE_GRID);
    int z1 = (int)floorf((float)(gz + WC_SURFACE_BORDER) / WC_SURFACE_GRID);
    int cx, cz;
    for (cz = z0; cz <= z1; cz++)
        for (cx = x0; cx <= x1; cx++) {
            const WChunk *w = get(u, cx, cz);
            int ix = gx - cx * WC_SURFACE_GRID + WC_SURFACE_BORDER;
            int iz = gz - cz * WC_SURFACE_GRID + WC_SURFACE_BORDER;
            int bit = iz * WC_SURFACE_SIDE + ix;
            if (w && (w->pavement[bit / 8] & (1u << (bit % 8)))) return 1;
        }
    return 0;
}

/* Ground paint stores vertex colors, with no material IDs. Grass paint is green;
 * roads and paths are neutral or warm. Sample the paved triangles into a bit mask. */
static void sample_pavement(WChunk *w, const PSubs *ps, int cs) {
    float scale = (float)WC_SURFACE_GRID / cs;
    int s;
    for (s = 0; s < ps->n; s++) {
        uint32_t i;
        if (ps->s[s].kind != SUB_GROUND || ps->s[s].lod == LOD_FAR) continue;
        for (i = 0; i + 2 < ps->s[s].n; i += 3) {
            /* plain or textured (PNCK v2) layout; textured ground uses its colour modulation */
            const Vertex v[3] = {sub_vertex(&ps->s[s], i), sub_vertex(&ps->s[s], i + 1), sub_vertex(&ps->s[s], i + 2)};
            unsigned r = v[0].abgr & 255, g = (v[0].abgr >> 8) & 255, b = (v[0].abgr >> 16) & 255;
            float ax, az, bx, bz, cx, cz, area;
            int x0, x1, z0, z1, x, z;
            if (g * 10 > r * 11 && g * 10 > b * 11) continue;
            ax = (v[0].x - w->cx * cs) * scale + WC_SURFACE_BORDER;
            az = (v[0].z - w->cz * cs) * scale + WC_SURFACE_BORDER;
            bx = (v[1].x - w->cx * cs) * scale + WC_SURFACE_BORDER;
            bz = (v[1].z - w->cz * cs) * scale + WC_SURFACE_BORDER;
            cx = (v[2].x - w->cx * cs) * scale + WC_SURFACE_BORDER;
            cz = (v[2].z - w->cz * cs) * scale + WC_SURFACE_BORDER;
            area = (bx - ax) * (cz - az) - (bz - az) * (cx - ax);
            if (!isfinite(area) || fabsf(area) < 1e-6f) continue;
            x0 = (int)fminf(WC_SURFACE_SIDE, fmaxf(0.0f, ceilf(fminf(ax, fminf(bx, cx)) - 0.5f)));
            z0 = (int)fminf(WC_SURFACE_SIDE, fmaxf(0.0f, ceilf(fminf(az, fminf(bz, cz)) - 0.5f)));
            x1 = (int)fmaxf(-1.0f, fminf(WC_SURFACE_SIDE - 1, floorf(fmaxf(ax, fmaxf(bx, cx)) - 0.5f)));
            z1 = (int)fmaxf(-1.0f, fminf(WC_SURFACE_SIDE - 1, floorf(fmaxf(az, fmaxf(bz, cz)) - 0.5f)));
            for (z = z0; z <= z1; z++)
                for (x = x0; x <= x1; x++) {
                    float px = x + 0.5f, pz = z + 0.5f;
                    float ab = (bx - ax) * (pz - az) - (bz - az) * (px - ax);
                    float bc = (cx - bx) * (pz - bz) - (cz - bz) * (px - bx);
                    float ca = (ax - cx) * (pz - cz) - (az - cz) * (px - cx);
                    int bit = z * WC_SURFACE_SIDE + x;
                    if (area < 0 ? (ab <= 0 && bc <= 0 && ca <= 0) : (ab >= 0 && bc >= 0 && ca >= 0))
                        w->pavement[bit / 8] |= 1u << (bit % 8);
                }
        }
    }
}

/* Roof height for a collider whose top_dm is 0 (unknown): look at the chunk's building vertices that sit
 * on the footprint corners. Each corner's highest vertex is its wall top; the lower median over the
 * corners ignores a taller neighbour that shares a wall, and gable ridges (between corners). */
static void fallback_top(WCol *col, const PSubs *ps) {
    float cmax[64];
    int k, s, nc = col->n < 64 ? col->n : 64, found = 0;
    for (k = 0; k < nc; k++) cmax[k] = -1e30f;
    for (s = 0; s < ps->n; s++) {
        uint32_t i, n = ps->s[s].n;
        if (ps->s[s].kind != 2 || ps->s[s].lod == LOD_FAR) continue;
        for (i = 0; i < n; i++) {
            Vertex v = sub_vertex(&ps->s[s], i);
            float x = v.x, z = v.z;
            if (x < col->x0 - 0.2f || x > col->x1 + 0.2f || z < col->z0 - 0.2f || z > col->z1 + 0.2f) continue;
            for (k = 0; k < nc; k++) {
                float dx = x - col->xz[2 * k], dz = z - col->xz[2 * k + 1];
                if (dx * dx + dz * dz < 0.15f * 0.15f && v.y > cmax[k]) cmax[k] = v.y;
            }
        }
    }
    for (k = 0; k < nc; k++) if (cmax[k] > -1e29f) cmax[found++] = cmax[k];
    if (!found) return;
    for (k = 1; k < found; k++) {          /* insertion sort (rings are small) */
        float t = cmax[k];
        int j = k - 1;
        while (j >= 0 && cmax[j] > t) { cmax[j + 1] = cmax[j]; j--; }
        cmax[j + 1] = t;
    }
    col->top = cmax[(found - 1) / 2];
    col->has_top = 1;
}

/* Grapple anchors that are not roofs: tops of tall landmark parts (kind 6) and treetops (kind 4).
 * Vertices are binned on a grid; a cell whose height span is large enough gives its highest vertex.
 * Far stand-ins (lod 2) are skipped so a tree is not counted twice. */
static void find_anchors(WChunk *w, const PSubs *ps, int cs, int kind, float cell, float min_span, int max_out, int akind) {
    enum { G = 32 };
    static float hmax[G * G], hmin[G * G], ax[G * G], az[G * G];
    float ox = (float)w->cx * cs, oz = (float)w->cz * cs;
    int g = (int)(cs / cell), s, i, added = 0;
    if (g > G) g = G;
    for (i = 0; i < g * g; i++) { hmax[i] = -1e30f; hmin[i] = 1e30f; }
    for (s = 0; s < ps->n; s++) {
        uint32_t k, n = ps->s[s].n;
        if (ps->s[s].kind != kind || ps->s[s].lod == LOD_FAR) continue;
        for (k = 0; k < n; k++) {
            Vertex v = sub_vertex(&ps->s[s], k);
            int gx = (int)((v.x - ox) / cell), gz = (int)((v.z - oz) / cell), c;
            if (gx < 0 || gz < 0 || gx >= g || gz >= g) continue;
            c = gz * g + gx;
            if (v.y > hmax[c]) { hmax[c] = v.y; ax[c] = v.x; az[c] = v.z; }
            if (v.y < hmin[c]) hmin[c] = v.y;
        }
    }
    while (added < max_out && w->nanchors < WC_MAX_ANCHORS) {   /* highest cells first */
        int best = -1;
        for (i = 0; i < g * g; i++)
            if (hmax[i] > -1e29f && hmax[i] - hmin[i] >= min_span && (best < 0 || hmax[i] > hmax[best])) best = i;
        if (best < 0) break;
        w->anchors[w->nanchors].x = ax[best];
        w->anchors[w->nanchors].y = hmax[best];
        w->anchors[w->nanchors].z = az[best];
        w->anchors[w->nanchors].kind = akind;
        w->nanchors++;
        added++;
        hmax[best] = -1e30f;
    }
}

/* Submesh table of a validated blob. Returns a pointer just past the last submesh (the colliders). */
static const uint8_t *parse_subs(const void *blob, ChunkHeader *h, PSubs *ps) {
    const uint8_t *p = blob;
    int i;
    memcpy(h, p, sizeof(*h));
    p += sizeof(ChunkHeader);
    ps->n = 0;
    for (i = 0; i < h->submesh_count; i++) {
        SubMesh s;
        int material;
        memcpy(&s, p, sizeof(s));
        p += sizeof(SubMesh);
        material = s.prim == PNCK_TEX_TRI ? s.lod : 0;
        if (s.vertex_count && (h->version != 1 || ps->n < V1_MAX_PSUBS)) {
            PSub sub = {p, s.vertex_count, s.kind, material ? LOD_NEAR : s.lod, material};
            ps->s[ps->n++] = sub;
        }
        p += (size_t)s.vertex_count * chunk_vertex_size(s.prim);
    }
    return p;
}

/* Copy the collider rings out of the blob (one allocation: ring table + points). */
static int parse_cols(uint32_t budget, WChunk *w, const uint8_t *p, int count, const PSubs *ps) {
    const uint8_t *q = p;
    size_t pts = 0;
    float *xz;
    int i, k;
    if (!count) return 0;
    for (i = 0; i < count; i++) {
        uint16_t n;
        memcpy(&n, q, 2);
        pts += n;
        q += 4 + 8 * (size_t)n;
    }
    uint32_t bytes = count * sizeof(WCol) + pts * 2 * sizeof(float);
    if (bytes > budget) return CHUNK_BUDGET;
    w->cols = calloc(1, bytes);
    if (!w->cols) return CHUNK_ALLOC;
    xz = (float *)(w->cols + count);
    for (i = 0; i < count; i++) {
        WCol *c = &w->cols[i];
        uint16_t n;
        int16_t top_dm;
        memcpy(&n, p, 2);
        memcpy(&top_dm, p + 2, 2);
        c->n = n;
        memcpy(xz, p + 4, 8 * (size_t)n);
        c->xz = xz;
        xz += 2 * n;
        c->x0 = c->z0 = 1e30f;
        c->x1 = c->z1 = -1e30f;
        for (k = 0; k < n; k++) {
            float x = c->xz[2 * k], z = c->xz[2 * k + 1];
            if (x < c->x0) c->x0 = x;
            if (x > c->x1) c->x1 = x;
            if (z < c->z0) c->z0 = z;
            if (z > c->z1) c->z1 = z;
        }
        if (top_dm != 0) { c->top = top_dm * 0.1f; c->has_top = 1; }
        else fallback_top(c, ps);
        p += 4 + 8 * (size_t)n;
    }
    w->ncols = count;
    return (int)bytes;
}

/* A building's collider is copied into every chunk it overlaps, but its mesh lives in one chunk only.
 * Rings of loaded neighbours still without a roof height take it from the new chunk's building vertices.
 * (The other direction would need the neighbours' float vertices, which are not kept; the current data
 * sets top_dm on every ring, so this is only a fallback.) */
static void resolve_neighbours(ChunkCache *c, WChunk *w) {
    PSubs ps;
    int i, k, parsed = 0;
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *o = &c->slot[i];
        if (!o->used || o == w || abs(o->cx - w->cx) > 2 || abs(o->cz - w->cz) > 2) continue;
        for (k = 0; k < o->ncols; k++)
            if (!o->cols[k].has_top && o->cols[k].x1 >= w->bmin[0] && o->cols[k].x0 <= w->bmax[0] &&
                o->cols[k].z1 >= w->bmin[2] && o->cols[k].z0 <= w->bmax[2]) {
                if (!parsed) {
                    ChunkHeader h;
                    parse_subs(c->stage, &h, &ps);
                    parsed = 1;
                }
                fallback_top(&o->cols[k], &ps);
            }
    }
}

static float chunk_dist(const ChunkCache *c, int cx, int cz, float x, float z) {
    int cs = c->chunk_size;
    float dx = x < cx * cs ? cx * cs - x : x > (cx + 1) * cs ? x - (cx + 1) * cs : 0;
    float dz = z < cz * cs ? cz * cs - z : z > (cz + 1) * cs ? z - (cz + 1) * cs : 0;
    return sqrtf(dx * dx + dz * dz);
}

static WChunk *farthest_evictable(ChunkCache *c, int frame, const WChunk *keep) {
    WChunk *best = NULL;
    float bd = PROTECT_R;
    for (int i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &c->slot[i];
        if (!w->used || w == keep || w == c->pend_strip || w->last_used >= frame) continue;
        float d = chunk_dist(c, w->cx, w->cz, c->cx_, c->cz_);
        if (d > bd) { bd = d; best = w; }
    }
    return best;
}

/* Free memory for `need` more bytes, farthest chunks first. */
static int make_room(ChunkCache *c, uint32_t need, int frame, const WChunk *keep) {
    if (need > c->budget) return -1;
    while (c->bytes + c->grave_bytes > c->budget - need) {
        WChunk *w = farthest_evictable(c, frame, keep);
        if (!w) return -1;
        free_slot(c, w);
        c->unloads++;
    }
    return 0;
}

static int lod_class(int lod) { return lod == LOD_NEAR ? 0 : lod == LOD_FAR ? 2 : 1; }
static int ring_chunk(const ChunkCache *c, float d) { return c->core_r > 0 && d > c->core_r; }
static uint32_t free_bytes(const ChunkCache *c) {
    uint32_t used = c->bytes + c->grave_bytes;
    return used < c->budget ? c->budget - used : 0;
}

static const Vertex *sub_triangle(const PSub *sub, uint32_t i, TVertex tv[3], Vertex xyz[3]) {
    int j;
    if (!sub->material) return (const Vertex *)sub->v + i;
    for (j = 0; j < 3; j++) {
        TVertexDisk d;
        Vertex p;
        memcpy(&d, sub->v + (i + j) * sizeof(TVertexDisk), sizeof(d));
        tv[j].u = d.u * (1.0f / PNCK_UV_SCALE);
        tv[j].v = d.v * (1.0f / PNCK_UV_SCALE);
        tv[j].abgr = d.abgr; tv[j].x = d.x; tv[j].y = d.y; tv[j].z = d.z;
        p.abgr = d.abgr; p.x = d.x; p.y = d.y; p.z = d.z;
        xyz[j] = p;
    }
    return xyz;
}

static int triangle_cell(const Vertex *v, float ox, float oz, float cell) {
    float mx = (v[0].x + v[1].x + v[2].x) * (1.0f / 3);
    float mz = (v[0].z + v[1].z + v[2].z) * (1.0f / 3);
    int gx = (int)floorf((mx - ox) / cell), gz = (int)floorf((mz - oz) / cell);
    gx = gx < 0 ? 0 : gx >= WC_GRID ? WC_GRID - 1 : gx;
    gz = gz < 0 ? 0 : gz >= WC_GRID ? WC_GRID - 1 : gz;
    return gz * WC_GRID + gx;
}

/* Lit window panes (kind 9) are pairs of triangles: both halves go to the cell of the pane's centre, so
 * a pane never straddles two cells and window_share always trims whole panes. */
static int sub_cell(const PSub *sub, uint32_t i, const Vertex *v, float ox, float oz, float cell) {
    if (sub->kind == SUB_WINDOW && !sub->material) {
        uint32_t p = i - i % 6, k;
        if (p + 6 <= sub->n) {
            const Vertex *q = (const Vertex *)sub->v + p;
            Vertex c = {0, 0, 0, 0};
            for (k = 0; k < 6; k++) { c.x += q[k].x * (1.0f / 6); c.z += q[k].z * (1.0f / 6); }
            {
                Vertex t[3] = {c, c, c};
                return triangle_cell(t, ox, oz, cell);
            }
        }
    }
    return triangle_cell(v, ox, oz, cell);
}

static void grow_bounds(WCell *ce, const Vertex *v, float bmin[3], float bmax[3]) {
    const float a[3] = {v[0].x, v[0].y, v[0].z};
    const float b[3] = {v[1].x, v[1].y, v[1].z};
    const float d[3] = {v[2].x, v[2].y, v[2].z};
    int k;
    for (k = 0; k < 3; k++) {
        float lo = a[k] < b[k] ? a[k] : b[k], hi = a[k] > b[k] ? a[k] : b[k];
        if (d[k] < lo) lo = d[k];
        if (d[k] > hi) hi = d[k];
        if (lo < bmin[k]) bmin[k] = lo;
        if (hi > bmax[k]) bmax[k] = hi;
        if (lo < ce->bmin[k]) ce->bmin[k] = lo;
        if (hi > ce->bmax[k]) ce->bmax[k] = hi;
        if (hi - lo > ce->max_ext) ce->max_ext = hi - lo;
    }
}

/* Plain classes 0 swaying near trees, 1-3 [near, always, far], 4 lit windows, 5-7 emissive [near, always,
 * far], 8 glow bodies, 9+ materials. Class 0 is the head of the cell's lod 1 range (n_near counts it). */
#define CLS_SWAY 0
#define CLS_WIN 4
#define CLS_BODY 8
#define CLS_PLAIN 9
static int is_sway(const PSub *sub) { return sub->kind == SUB_TREE && sub->lod == LOD_NEAR && !sub->material; }
static int bucket(const PSub *sub, int sway) {
    return sub->material ? CLS_PLAIN - 1 + sub->material
         : sub->kind == SUB_WINDOW ? CLS_WIN
         : sway && is_sway(sub) ? CLS_SWAY
         : 1 + lod_class(sub->lod) + (sub->kind == SUB_EMISSIVE ? 4 : 0);
}
/* An emissive triangle with alpha 0 adds nothing (blending is by source alpha): the pipeline uses such
 * triangles for a lit landmark's far body (docs/FORMATS.md), kept in their own class. */
static int tri_class(int cls, const Vertex *v) { return cls >= 5 && cls <= 7 && !(v[0].abgr >> 24) ? CLS_BODY : cls; }

/* Wind sway segmentation of the near tree submeshes (load time only; grows, never shrinks). build_vbuf
 * runs inside the single in-flight loader job (or synchronously when there is no loader), so this scratch
 * has exactly one user at a time; it must never be touched from the render thread. */
static uint16_t *g_sw_tri;          /* tree of each triangle, per sub from g_sw_tri0[s] */
static SwayTree *g_sw_trees;        /* trees of every sub, from g_sw_base[s] */
static uint32_t g_sw_tri_cap, g_sw_tree_cap;
static uint32_t g_sw_tri0[PNCK_MAX_SUBS], g_sw_base[PNCK_MAX_SUBS];
#define SWAY_MAX_TREES_PER_SUB 65535

static int sway_prepare(const PSubs *ps) {
    uint32_t ntri = 0, ntree = 0;
    int s;
    for (s = 0; s < ps->n; s++) if (is_sway(&ps->s[s])) ntri += ps->s[s].n / 3;
    if (!ntri) return 0;
    if (ntri > g_sw_tri_cap) {
        uint16_t *p = realloc(g_sw_tri, ntri * sizeof(*p));
        if (!p) return 0;
        g_sw_tri = p;
        g_sw_tri_cap = ntri;
    }
    if (ntri > g_sw_tree_cap) {          /* at most one tree per triangle */
        SwayTree *p = realloc(g_sw_trees, ntri * sizeof(*p));
        if (!p) return 0;
        g_sw_trees = p;
        g_sw_tree_cap = ntri;
    }
    ntri = 0;
    for (s = 0; s < ps->n; s++) {
        const PSub *sub = &ps->s[s];
        uint32_t room;
        if (!is_sway(sub)) continue;
        room = g_sw_tree_cap - ntree;
        g_sw_tri0[s] = ntri;
        g_sw_base[s] = ntree;
        ntree += (uint32_t)sway_segment((const Vertex *)sub->v, sub->n, g_sw_tri + ntri, g_sw_trees + ntree,
                                        (int)(room < SWAY_MAX_TREES_PER_SUB ? room : SWAY_MAX_TREES_PER_SUB));
        ntri += sub->n / 3;
    }
    return 1;
}
static const SwayTree *sway_tree(int s, uint32_t i) { return &g_sw_trees[g_sw_base[s] + g_sw_tri[g_sw_tri0[s] + i / 3]]; }
static void sway_pair(const SwayTree *t, const Vertex *v, Vertex out[2]) {
    float d[3];
    sway_offset(t, v->x, v->y, v->z, d);
    out[0] = *v; out[1] = *v;
    out[0].x -= d[0]; out[0].y -= d[1]; out[0].z -= d[2];
    out[1].x += d[0]; out[1].y += d[1]; out[1].z += d[2];
}

/* Cells have [near, always, far] ranges for ordinary triangles, then lit windows (near only), then
 * [near, always, far] for emissive triangles.
 * Textured vertices and their sparse run table follow the plain vertex buffer. */
static int build_vbuf(const ChunkCache *c, WChunk *w, const PSubs *ps, int keep_near, uint32_t budget) {
    uint32_t cursor[WC_CELLS][CLS_PLAIN + PN_MATERIALS];
    WCell cells[WC_CELLS];
    uint16_t next_run[WC_CELLS];
#ifdef __PSP__
    uint32_t call_offset = 0, ncalls = 0, call_index = 0;
#endif
    uint32_t plain = 0, textured = 0, near_file = 0, nruns = 0, bytes;
    float bmin[3] = {1e30f, 1e30f, 1e30f}, bmax[3] = {-1e30f, -1e30f, -1e30f};
    float cs = (float)c->chunk_size, cell = cs / WC_GRID, ox = w->cx * cs, oz = w->cz * cs;
    int vs = mesh_vsize(c->fmt), tvs, tex_fmt = c->fmt == MESH_S16 ? MESH_T16 : MESH_TF32;
    int k, s, m, max_material = 0, sway = 0;
    uint32_t nsway = 0, sway_off = 0, geom_end;
    char *buf = NULL;

    memset(cursor, 0, sizeof(cursor));
    if (keep_near) sway = sway_prepare(ps);
    memset(cells, 0, sizeof(cells));
    for (k = 0; k < WC_CELLS; k++) {
        for (m = 0; m < 3; m++) {
            cells[k].bmin[m] = 1e30f;
            cells[k].bmax[m] = -1e30f;
        }
    }
    for (s = 0; s < ps->n; s++) {
        const PSub *sub = &ps->s[s];
        int mat = sub->material, cls = bucket(sub, sway);
        uint32_t i;
        if (sub->lod == LOD_NEAR) {
            near_file += sub->n;
            if (!keep_near) continue;
        }
        if (mat > max_material) max_material = mat;
        for (i = 0; i < sub->n; i += 3) {
            TVertex tv[3];
            Vertex xyz[3];
            const Vertex *v = sub_triangle(sub, i, tv, xyz);
            int ci, tc = tri_class(cls, v);
            if (cls == CLS_SWAY) {          /* whole tree in its trunk's cell; bounds cover both extremes */
                const SwayTree *t = sway_tree(s, i);
                Vertex c = {0, t->cx, 0, t->cz}, ct[3] = {c, c, c}, lo[3], hi[3];
                int j;
                ci = triangle_cell(ct, ox, oz, cell);
                for (j = 0; j < 3; j++) {
                    Vertex pr[2];
                    sway_pair(t, &v[j], pr);
                    lo[j] = pr[0]; hi[j] = pr[1];
                }
                grow_bounds(&cells[ci], lo, bmin, bmax);
                grow_bounds(&cells[ci], hi, bmin, bmax);
            } else ci = sub_cell(sub, i, v, ox, oz, cell);
            cursor[ci][tc] += 3;
            grow_bounds(&cells[ci], v, bmin, bmax);
            if (mat && tex_fmt == MESH_T16 && !mesh_uv_fits(tv)) tex_fmt = MESH_TWIDE;
        }
    }
    for (k = 0; k < WC_CELLS; k++) {
        nsway += cursor[k][CLS_SWAY];
        for (m = 0; m < CLS_PLAIN; m++) plain += cursor[k][m];
        for (m = CLS_PLAIN; m < CLS_PLAIN + max_material; m++) {
            textured += cursor[k][m];
            if (cursor[k][m]) {
                nruns++;
#ifdef __PSP__
                ncalls += cursor[k][m] <= R_DRAW_MAX_VERTICES;
#endif
            }
        }
    }
    tvs = mesh_tvsize(tex_fmt);
    bytes = plain * vs + textured * tvs + nruns * sizeof(WTexRun);
    if (nsway) {   /* morph pairs after the run table, 16-byte aligned for the GE */
        sway_off = (bytes + 15) & ~15u;
        bytes = sway_off + nsway * 2 * vs;
    }
    geom_end = bytes;
    if (bytes) {
        if (bytes > budget) return CHUNK_BUDGET;
#ifdef __PSP__
        if (ncalls) {
            uint32_t aligned = (bytes + 15) & ~15u;
            uint32_t with_calls = aligned + ncalls * R_MATERIAL_CALL_BYTES;
            /* Keep the geometry resident even when there is no space for optional lists. */
            if (with_calls <= budget) {
                buf = plat_alloc_aligned(with_calls);
                if (buf) { call_offset = aligned; bytes = with_calls; }
            }
        }
#endif
        if (!buf) buf = plat_alloc_aligned(bytes);
        if (!buf) return CHUNK_ALLOC;
    }
    w->vbuf = buf;
    w->fmt = c->fmt;
    w->tex_fmt = tex_fmt;
    w->tex_offset = plain * vs;
    w->runs = nruns ? (WTexRun *)(buf + w->tex_offset + textured * tvs) : NULL;
    w->sway = nsway ? buf + sway_off : NULL;
    if (buf) {
        /* Runs and alignment padding are zeroed so worker and synchronous builds are byte-identical. */
        uint32_t run_start = w->tex_offset + textured * tvs, pad_end = nsway ? sway_off : geom_end;
        memset(buf + run_start, 0, pad_end - run_start);
    }
#ifdef __PSP__
    w->tex_calls = call_offset ? buf + call_offset : NULL;
    if (w->tex_calls) memset(buf + geom_end, 0, call_offset - geom_end);
#endif
    w->vbytes = bytes;
    w->has_near = keep_near;
    w->file_near_verts = near_file;
    w->size += bytes;
    if (!bytes) { memset(w->cell, 0, sizeof(w->cell)); return 0; }
    mesh_frame(bmin, bmax, w->mo, w->ms);

    plain = textured = nruns = nsway = 0;
    for (k = 0; k < WC_CELLS; k++) {
        WCell *ce = &cells[k];
        ce->start = plain;
        ce->n_sway = cursor[k][CLS_SWAY];
        ce->sway_first = nsway;
        nsway += ce->n_sway;
        ce->n_near = cursor[k][CLS_SWAY] + cursor[k][1];
        ce->n_always = cursor[k][2];
        ce->n_far = cursor[k][3];
        ce->light_win = cursor[k][CLS_WIN];
        ce->light_near = cursor[k][5];
        ce->light_always = cursor[k][6];
        ce->light_far = cursor[k][7];
        ce->glow_body = cursor[k][CLS_BODY];
        for (m = 0; m < CLS_PLAIN; m++) {
            uint32_t count = cursor[k][m];
            cursor[k][m] = plain;
            plain += count;
        }
        ce->tex_first = next_run[k] = nruns;
        for (m = CLS_PLAIN; m < CLS_PLAIN + max_material; m++) ce->tex_count += cursor[k][m] != 0;
        nruns += ce->tex_count;
    }
    /* Keep cell lookup and triangle order within each run. Adjacent visible
     * runs for the same material can now share a draw from the vertex buffer. */
    for (m = CLS_PLAIN; m < CLS_PLAIN + max_material; m++) {
        for (k = 0; k < WC_CELLS; k++) {
            uint32_t n = cursor[k][m];
            WTexRun *run;
            if (!n) continue;
            run = &w->runs[next_run[k]++];
            run->first = textured;
            run->count = n;
            run->material = m - CLS_PLAIN + 1;
            cursor[k][m] = textured;
            textured += n;
#ifdef __PSP__
            run->call_index = UINT16_MAX;
            if (w->tex_calls && n <= R_DRAW_MAX_VERTICES) {
                const char *src = buf + w->tex_offset + (size_t)run->first * tvs;
                run->call_index = call_index++;
                r_build_material_call(buf + call_offset + run->call_index * R_MATERIAL_CALL_BYTES, src, n, tex_fmt);
            }
#endif
        }
    }
    memcpy(w->cell, cells, sizeof(cells));

    for (s = 0; s < ps->n; s++) {
        const PSub *sub = &ps->s[s];
        int mat = sub->material, cls = bucket(sub, sway);
        uint32_t i;
        if (!keep_near && sub->lod == LOD_NEAR) continue;
        for (i = 0; i < sub->n; i += 3) {
            TVertex tv[3];
            Vertex xyz[3];
            const Vertex *v = sub_triangle(sub, i, tv, xyz);
            const SwayTree *tree = NULL;
            int ci, tc = tri_class(cls, v);
            uint32_t at;
            if (cls == CLS_SWAY) {
                Vertex c;
                tree = sway_tree(s, i);
                c.abgr = 0; c.x = tree->cx; c.y = 0; c.z = tree->cz;
                {
                    Vertex ct[3] = {c, c, c};
                    ci = triangle_cell(ct, ox, oz, cell);
                }
            } else ci = sub_cell(sub, i, v, ox, oz, cell);
            at = cursor[ci][tc];
            Vertex g[3];   /* graded copy (docs/ART.md 2.2): once per load, never per frame */
            int j;
            for (j = 0; j < 3; j++) {
                g[j] = v[j];
                g[j].abgr = grade_abgr(v[j].abgr);
                tv[j].abgr = g[j].abgr;
            }
            if (mat) mesh_encode_tex(tex_fmt, buf + w->tex_offset + (size_t)at * tvs, tv, w->mo, w->ms);
            else mesh_encode(c->fmt, buf + (size_t)at * vs, g, 3, w->mo, w->ms);
            if (tree) {
                char *pair = buf + sway_off + (size_t)(cells[ci].sway_first + at - cells[ci].start) * 2 * vs;
                for (j = 0; j < 3; j++) {
                    Vertex pr[2];
                    sway_pair(tree, &g[j], pr);
                    mesh_encode(c->fmt, pair + (size_t)j * 2 * vs, pr, 2, w->mo, w->ms);
                }
            }
            cursor[ci][tc] = at + 3;
        }
    }
    return 0;
}

/* The main thread keeps src alive until it has collected the job. Copy only render fields. */
static void strip_near(ChunkCache *c) {
    const WChunk *src = c->pend_strip;
    WChunk *w = &c->prepared;
    uint32_t total = 0, o = 0;
    int k, vs = mesh_vsize(src->fmt);
    char *buf;
    for (k = 0; k < WC_CELLS; k++) {
        const WCell *ce = &src->cell[k];
        total += ce->n_always + ce->n_far + ce->light_always + ce->light_far + ce->glow_body;
    }
    buf = total ? plat_alloc_aligned((size_t)total * vs) : NULL;
    if (total && !buf) { c->pend_result = CHUNK_ALLOC; return; }
    w->fmt = src->fmt;
    w->file_near_verts = src->file_near_verts;
    memcpy(w->mo, src->mo, sizeof(w->mo));
    memcpy(w->ms, src->ms, sizeof(w->ms));
    memcpy(w->cell, src->cell, sizeof(w->cell));
    for (k = 0; k < WC_CELLS; k++) {
        WCell *ce = &w->cell[k];
        uint32_t n = ce->n_always + ce->n_far;
        uint32_t light = ce->light_always + ce->light_far + ce->glow_body;   /* the bodies follow light_far */
        const char *cell = (const char *)src->vbuf;
        if (n) memcpy(buf + (size_t)o * vs, cell + (size_t)(ce->start + ce->n_near) * vs, (size_t)n * vs);
        if (light) {
            const char *p = cell + (size_t)(ce->start + ce->n_near + n + ce->light_win + ce->light_near) * vs;
            memcpy(buf + (size_t)(o + n) * vs, p, (size_t)light * vs);
        }
        ce->start = o;
        ce->n_near = ce->n_sway = ce->sway_first = ce->light_win = ce->light_near = 0;
        ce->tex_first = ce->tex_count = 0;
        o += n + light;
    }
    w->vbuf = buf;
    w->vbytes = total * vs;
    w->tex_offset = w->vbytes;
}

static WChunk *free_slot_for(ChunkCache *c, int frame) {
    for (int i = 0; i < WC_SLOTS; i++)
        if (!c->slot[i].used) return &c->slot[i];
    WChunk *w = farthest_evictable(c, frame, NULL);
    if (w) {
        free_slot(c, w);
        c->unloads++;
    }
    return w;
}

/* Signed centimetres from the chunk origin. Seams retain a centimetre of overlap;
 * the query uses its own chunk and the same WC_GRID cells as the mesh. */
static int roof_cell_axis(float cm, int cs) {
    int cell = (int)floorf(cm * (WC_GRID / (100.0f * cs)));
    return cell < 0 ? 0 : cell >= WC_GRID ? WC_GRID - 1 : cell;
}

static void roof_points(const uint8_t *p, int16_t xz[2 * PNRF_MAX_POINTS], uint16_t n) {
    memcpy(xz, p + sizeof(RoofFacet), 4 * n);
}

/* Validate before applying any wall overrides. Keep one packed copy of each plane and
 * put its byte offset in every cell touched by its bounds. */
static int parse_roofs(int cs, WChunk *w, const uint8_t *blob, uint32_t size, uint32_t budget) {
    RoofHeader h;
    const uint8_t *rings, *facets;
    uint32_t counts[WC_CELLS] = {0};
    uint32_t i, offset, index_count, facet_bytes;
    int pass;
    uint32_t bytes = 0;
    if (size < sizeof(h)) return -1;
    memcpy(&h, blob, sizeof(h));
    if (memcmp(h.magic, "PNRF", 4) || h.minor != PNCK_ROOF_MINOR ||
        h.ring_count > (size - sizeof(h)) / sizeof(RoofRing)) return -1;
    rings = blob + sizeof(h);
    facets = rings + h.ring_count * sizeof(RoofRing);
    facet_bytes = size - (uint32_t)(facets - blob);
    for (i = 0; i < h.ring_count; i++) {
        RoofRing r;
        memcpy(&r, rings + i * sizeof(r), sizeof(r));
        if (r.ring >= w->ncols) return -1;
    }
    for (pass = 0; pass < 2; pass++) {
        for (i = 0, offset = 0; i < h.facet_count; i++) {
            RoofFacet f;
            int16_t xz[2 * PNRF_MAX_POINTS];
            int j, x, z, x0, z0, x1, z1;
            if (facet_bytes - offset < sizeof(f)) return -1;
            memcpy(&f, facets + offset, sizeof(f));
            if (f.n < 3 || f.n > PNRF_MAX_POINTS ||
                (facet_bytes - offset - sizeof(f)) / 4 < f.n) return -1;
            roof_points(facets + offset, xz, f.n);
            x0 = x1 = xz[0]; z0 = z1 = xz[1];
            for (j = 0; j < 2 * f.n; j += 2) {
                x = xz[j]; z = xz[j + 1];
                if (x < x0) x0 = x;
                if (x > x1) x1 = x;
                if (z < z0) z0 = z;
                if (z > z1) z1 = z;
                if (!pass) {
                    int k = (j + 2) % (2 * f.n), l = (j + 4) % (2 * f.n);
                    if ((int64_t)(xz[k] - x) * (xz[l + 1] - z) -
                        (int64_t)(xz[k + 1] - z) * (xz[l] - x) <= 0) return -1;
                }
            }
            if (x0 < -1 || z0 < -1 || x1 > 100.0f * cs + 1 || z1 > 100.0f * cs + 1) return -1;
            x0 = roof_cell_axis(x0 - 1, cs); z0 = roof_cell_axis(z0 - 1, cs);
            x1 = roof_cell_axis(x1 + 1, cs); z1 = roof_cell_axis(z1 + 1, cs);
            for (z = z0; z <= z1; z++)
                for (x = x0; x <= x1; x++) {
                    uint32_t *next = &counts[z * WC_GRID + x];
                    if (pass) w->roof_grid[*next] = offset;
                    (*next)++;
                }
            offset += sizeof(f) + 4 * f.n;
        }
        if (!pass) {
            if (offset != facet_bytes) return -1;
            for (i = 0; i < WC_CELLS; i++) w->roof_cell[i + 1] = w->roof_cell[i] + counts[i];
            index_count = w->roof_cell[WC_CELLS];
            if (!index_count) break;
            bytes = index_count * sizeof(uint32_t) + facet_bytes;
            if (bytes > budget) return -2;
            w->roof_grid = malloc(bytes);
            if (!w->roof_grid) return -2;
            memcpy(w->roof_grid + index_count, facets, facet_bytes);
            memcpy(counts, w->roof_cell, sizeof(counts));
        }
    }
    return (int)bytes;
}

static void apply_eaves(WChunk *w, const void *blob) {
    RoofHeader h;
    const uint8_t *rings = (const uint8_t *)blob + sizeof(h);
    memcpy(&h, blob, sizeof(h));
    for (uint32_t i = 0; i < h.ring_count; i++) {
        RoofRing r;
        memcpy(&r, rings + i * sizeof(r), sizeof(r));
        w->cols[r.ring].has_top = RING_TOP_FACETS;
        w->cols[r.ring].top = r.eave_dm * 0.1f;
    }
}

int cc_roof_sample(ChunkCache *c, float x, float z, float max_y, PRoofHit *hit) {
    int cs = c->chunk_size;
    int cx = (int)floorf(x / cs), cz = (int)floorf(z / cs);
    WChunk *w = cc_get(c, cx, cz);
    const uint8_t *facets;
    int cell, found = 0;
    uint32_t i;
    if (!w || !w->roof_grid) return 0;
    x = (x - (float)cx * cs) * 100;
    z = (z - (float)cz * cs) * 100;
    cell = roof_cell_axis(z, cs) * WC_GRID + roof_cell_axis(x, cs);
    facets = (const uint8_t *)(w->roof_grid + w->roof_cell[WC_CELLS]);
    for (i = w->roof_cell[cell]; i < w->roof_cell[cell + 1]; i++) {
        const uint8_t *p = facets + w->roof_grid[i];
        RoofFacet f;
        int16_t xz[2 * PNRF_MAX_POINTS];
        float y, dx, dz;
        int j, k;
        memcpy(&f, p, sizeof(f));
        roof_points(p, xz, f.n);
        dx = f.dx / 65536.0f; dz = f.dz / 65536.0f;
        y = f.y_dm * 0.1f + 0.01f * (dx * (x - xz[0]) + dz * (z - xz[1]));
        if (y <= hit->y || y > max_y) continue;
        for (j = 0, k = 2 * (f.n - 1); j < 2 * f.n; k = j, j += 2) {
            int ex = xz[j] - xz[k], ez = xz[j + 1] - xz[k + 1];
            if (ex * (z - xz[k + 1]) - ez * (x - xz[k]) < -(abs(ex) + abs(ez))) break;
        }
        if (j == 2 * f.n) {
            *hit = (PRoofHit){y, dx, dz};
            found = 1;
        }
    }
    return found;
}

static int is_bad(const ChunkCache *c, const PakEntry *e) { return c->bad[e - c->pak.entries]; }
static void mark_bad(ChunkCache *c, const PakEntry *e) {
    if (!is_bad(c, e)) { c->bad[e - c->pak.entries] = 1; c->nbad++; }
}

static void retry_later(ChunkCache *c, const PakEntry *entry) {
    unsigned i = c->retry_next++ % (sizeof(c->retry) / sizeof(c->retry[0]));
    c->retry[i].entry = entry;
    c->retry[i].until = plat_time() + 0.5;
}

static int read_chunk_entry(ChunkCache *c, const PakEntry *e, void *dst) {
#ifdef __PSP__
    return psp_worker_read(c->pak.f, e->offset, dst, e->size);
#else
    return plat_fread_at(c->pak.f, e->offset, dst, e->size);
#endif
}

static void prepare_roof(ChunkCache *c, WChunk *w) {
    const PakEntry *e = pak_find(&c->pak, c->pend_e->k0, c->pend_e->k1, PNCK_ROOF_KEY);
    if (!e || is_bad(c, e) || e->offset < sizeof(PakHeader) + c->pak.hdr.count * sizeof(PakEntry)) return;
    void *blob = plat_alloc_aligned(e->size);
    if (!blob) {
        c->pend_roof_fallback = 1;
        return;
    }
    if (read_chunk_entry(c, e, blob) == (int)e->size) {
        int bytes = parse_roofs(c->chunk_size, w, blob, e->size, c->pend_budget - w->size);
        if (bytes >= 0) {
            c->pend_roof = blob;
            c->pend_roof_bytes = (uint32_t)bytes;
            return;
        }
        c->pend_roof_fallback = bytes == -2;
        free(w->roof_grid);
        w->roof_grid = NULL;
        memset(w->roof_cell, 0, sizeof(w->roof_cell));
    }
    plat_free_aligned(blob);
}

/* This job writes only the private staging and output buffers. It never evicts or edits a live slot. */
static void prepare_chunk(ChunkCache *c, int read_result) {
    WChunk *w = &c->prepared;
    ChunkHeader h;
    PSubs ps;
    const PakEntry *e = c->pend_e;
    const uint8_t *cols;
    int bytes;
    if (read_result != (int)e->size) { c->pend_result = CHUNK_READ; return; }
    if (chunk_validate(c->stage, e->size, &c->pend_error) != 0) { c->pend_result = CHUNK_FORMAT; return; }
    cols = parse_subs(c->stage, &h, &ps);
    w->cx = (int)e->k0 - 32768;
    w->cz = (int)e->k1 - 32768;
    memcpy(w->bmin, h.bmin, sizeof(w->bmin));
    memcpy(w->bmax, h.bmax, sizeof(w->bmax));
    if (!c->pend_upgrade) {
        bytes = parse_cols(c->pend_budget, w, cols, h.collider_count, &ps);
        if (bytes < 0) { c->pend_result = bytes; return; }
        w->size = (uint32_t)bytes;
    }
    uint32_t room = c->pend_budget - w->size;
    c->pend_result = build_vbuf(c, w, &ps, c->pend_near, room);
    if (c->pend_result && c->pend_near && !c->pend_upgrade)
        c->pend_result = build_vbuf(c, w, &ps, 0, room);
    if (c->pend_result) return;
    if (c->pend_upgrade) return;
    find_anchors(w, &ps, c->chunk_size, 6, 8.0f, 8.0f, 16, ANCHOR_LANDMARK);
    find_anchors(w, &ps, c->chunk_size, 4, 4.0f, 5.0f, 24, ANCHOR_TREE);
    sample_pavement(w, &ps, c->chunk_size);
    if (h.pad == PNCK_ROOF_MINOR) prepare_roof(c, w);
}

static void run_chunk(void *arg) {
    ChunkCache *c = arg;
    double start = plat_time();
    if (c->pend_strip) strip_near(c);
    else prepare_chunk(c, read_chunk_entry(c, c->pend_e, c->stage));
    c->pend_work_us = (unsigned)((plat_time() - start) * 1000000);
}

static uint32_t job_budget(const ChunkCache *c, const WChunk *replace, int frame) {
    uint32_t room = c->budget;
    for (int i = 0; i < WC_SLOTS; i++) {
        const WChunk *w = &c->slot[i];
        if (!w->used) continue;
        uint32_t keep = w == replace ? w->size - w->vbytes
                      : w->last_used >= frame || chunk_dist(c, w->cx, w->cz, c->cx_, c->cz_) <= PROTECT_R ? w->size : 0;
        room = keep < room ? room - keep : 0;   /* an over-full cache gets no room rather than wrapping */
    }
    return room;
}

static int submit_chunk(ChunkCache *c, const PakEntry *e, int cx, int cz, int near, int frame,
                        WChunk *strip, int wait) {
    WChunk *replace = strip ? NULL : cc_get(c, cx, cz);
    c->pend_e = e;
    c->pend_near = near;
    c->pend_upgrade = replace != NULL;
    c->pend_strip = strip;
    c->pend_budget = job_budget(c, replace, frame);
    if (!strip && !replace && ring_chunk(c, chunk_dist(c, cx, cz, c->cx_, c->cz_)) && c->pend_budget > free_bytes(c))
        c->pend_budget = free_bytes(c);   /* a glow-ring chunk takes free memory only */
    c->pend_result = 0;
    c->pend_roof_fallback = 0;
    c->pend_roof_bytes = 0;
    c->pend_work_us = 0;
    c->pend_error = NULL;
    c->pend_t0 = plat_time();
#ifdef PN_RENDER_BENCH
    c->sim_read = !wait && e;
    if (c->sim_read) {
        if (plat_fread_async(c->pak.f, e->offset, c->stage, e->size) != 0) {
            c->failures++;
            mark_bad(c, e);
            return 0;
        }
        c->pending = 1;
        return 1;
    }
#else
    (void)wait;
#endif
    if (loader_submit(&c->job, run_chunk, c) != 0) {
        c->pend_strip = NULL;
        return 0;
    }
    c->pending = 1;
    return 1;
}

static int collect_chunk(ChunkCache *c, int wait) {
#ifdef PN_RENDER_BENCH
    if (c->sim_read) {
        int result = plat_fread_poll(c->pak.f, wait);
        if (result == -2) return 0;
        prepare_chunk(c, result);
    }
#endif
    if (!loader_collect(&c->job, wait)) return 0;
    c->pending = 0;
    c->read_s += plat_time() - c->pend_t0;
    return 1;
}

static void replace_mesh(ChunkCache *c, WChunk *w, WChunk *built) {
    plat_free_aligned(w->vbuf);
    w->size = w->size - w->vbytes + built->vbytes;
    c->bytes = c->bytes - w->vbytes + built->vbytes;
    w->vbuf = built->vbuf;
    built->vbuf = NULL;
    w->vbytes = built->vbytes;
    w->fmt = built->fmt;
    w->tex_fmt = built->tex_fmt;
    w->tex_offset = built->tex_offset;
    w->runs = built->runs;
    w->sway = built->sway;
#ifdef __PSP__
    w->tex_calls = built->tex_calls;
#endif
    memcpy(w->mo, built->mo, sizeof(w->mo));
    memcpy(w->ms, built->ms, sizeof(w->ms));
    memcpy(w->cell, built->cell, sizeof(w->cell));
    w->has_near = built->has_near;
    w->file_near_verts = built->file_near_verts;
    w->lod_near = 0;
    plat_cache_flush(w->vbuf, w->vbytes);
}

static void report_roof_fallback(ChunkCache *c, const WChunk *w) {
    if (c->roof_fallback_logged) return;
    c->roof_fallback_logged = 1;
    plat_log("chunk %d,%d: roof index out of memory, using PNCK collider tops", w->cx, w->cz);
}

static int publish_chunk(ChunkCache *c, float radius, int frame) {
    WChunk *built = &c->prepared;
    WChunk *w;
    if (c->pend_strip) {
        w = c->pend_strip;
        c->pend_strip = NULL;
        if (c->pend_result || chunk_dist(c, w->cx, w->cz, c->cx_, c->cz_) <= c->near_load + STRIP_MARGIN) return 0;
        replace_mesh(c, w, built);
        c->downgrades++;
        return 0;
    }
    if (c->pend_result) {
        if (c->pend_result == CHUNK_READ || c->pend_result == CHUNK_FORMAT) c->failures++;
        if (c->pend_result == CHUNK_ALLOC) {
            /* The prepared mesh needs temporary heap space alongside the resident mesh. */
            WChunk *victim = farthest_evictable(c, frame, cc_get(c, built->cx, built->cz));
            if (victim) {
                free_slot(c, victim);
                c->unloads++;
            }
        }
        if (c->pend_error) {
            plat_log("chunk %d,%d: %s", (int)c->pend_e->k0 - 32768, (int)c->pend_e->k1 - 32768, c->pend_error);
            mark_bad(c, c->pend_e);
#ifndef __PSP__
        } else if (c->pend_result == CHUNK_READ) {
            mark_bad(c, c->pend_e);
#endif
        } else {
            retry_later(c, c->pend_e);
        }
        return 0;
    }
    float dist = chunk_dist(c, built->cx, built->cz, c->cx_, c->cz_);
    if (dist > radius) return 0;
    if (built->has_near && dist > c->near_load + STRIP_MARGIN) return 0;
    w = cc_get(c, built->cx, built->cz);
    if (c->pend_upgrade) {
        if (!w || w->has_near) return 0;
        uint32_t need = built->vbytes > w->vbytes ? built->vbytes - w->vbytes : 0;
        if (make_room(c, need, frame, w) != 0) { retry_later(c, c->pend_e); return 0; }
        replace_mesh(c, w, built);
        c->upgrades++;
        return 1;
    }
    if (w) return 0;
    if (ring_chunk(c, dist) && built->size > free_bytes(c)) { retry_later(c, c->pend_e); return 0; }
    w = free_slot_for(c, frame);
    if (!w || make_room(c, built->size, frame, NULL) != 0) {
        retry_later(c, c->pend_e);
        return 0;
    }
    /* Admit the PNCK first. Preserve its legacy tops if the optional index will not fit. */
    if (c->pend_roof_bytes && make_room(c, built->size + c->pend_roof_bytes, frame, NULL) != 0) {
        free(built->roof_grid);
        built->roof_grid = NULL;
        memset(built->roof_cell, 0, sizeof(built->roof_cell));
        c->pend_roof_fallback = 1;
    } else if (c->pend_roof) {
        apply_eaves(built, c->pend_roof);
        built->size += c->pend_roof_bytes;
    }
    if (c->pend_roof_fallback) report_roof_fallback(c, built);
    plat_cache_flush(built->vbuf, built->vbytes);
    *w = *built;
    memset(built, 0, sizeof(*built));
    w->used = 1;
    w->last_used = frame;
    c->bytes += w->size;
    resolve_neighbours(c, w);
    c->loads++;
    return 1;
}

static int pick_job(ChunkCache *c, float x, float z, float radius, int *bx, int *bz, const PakEntry **be, int *near) {
    int cs = c->chunk_size, ix, iz, found = 0;
    int cx0 = (int)floorf((x - radius) / cs), cx1 = (int)floorf((x + radius) / cs);
    int cz0 = (int)floorf((z - radius) / cs), cz1 = (int)floorf((z + radius) / cs);
    float best = 1e30f;
    double now = plat_time();
    if (cx0 < c->range[0]) cx0 = c->range[0];
    if (cz0 < c->range[1]) cz0 = c->range[1];
    if (cx1 > c->range[2]) cx1 = c->range[2];
    if (cz1 > c->range[3]) cz1 = c->range[3];
    for (iz = cz0; iz <= cz1; iz++)
        for (ix = cx0; ix <= cx1; ix++) {
            float d = chunk_dist(c, ix, iz, x, z), score;
            WChunk *w;
            const PakEntry *e;
            if (d > radius || d >= best) continue;
            w = cc_get(c, ix, iz);
            if (w) {
                if (w->has_near || !w->file_near_verts || d >= c->near_load) continue;
                score = d + UPGRADE_PENALTY;
                if (score >= best) continue;
            } else if (ring_chunk(c, d)) {
                /* the glow ring comes after every core load and lod 1 upgrade, and only into the room a typical
                 * resident chunk needs: night streaming never delays the near detail or churns the cache */
                int used = 0;
                for (int i = 0; i < WC_SLOTS; i++) used += c->slot[i].used;
                if (!used || free_bytes(c) < c->bytes / (uint32_t)used) continue;
                score = d + RING_PENALTY;
                if (score >= best) continue;
            } else score = d;
            e = pak_find(&c->pak, (uint32_t)(ix + 32768), (uint32_t)(iz + 32768), 0);
            int cooling = 0;
            for (unsigned i = 0; i < sizeof(c->retry) / sizeof(c->retry[0]); i++)
                if (c->retry[i].entry == e && now < c->retry[i].until) { cooling = 1; break; }
            if (cooling) continue;
            if (!e || is_bad(c, e)) continue;   /* hole in the data: just draw what exists */
            best = score; *bx = ix; *bz = iz; *be = e; *near = d < c->near_load; found = 1;
        }
    return found;
}

static int finish_job(ChunkCache *c, float radius, int frame) {
    double start = plat_time();
    int published = publish_chunk(c, radius, frame);
    discard_prepared(c);
#ifdef __PSP__
    unsigned us = (unsigned)((plat_time() - start) * 1000000);
    if (us >= 2000 || c->pend_work_us >= 150000)   /* worker time includes waits for the render thread */
        plat_log("chunks: worker %u us, publish %u us", c->pend_work_us, us);
#else
    (void)start;
#endif
    return published;
}

int cc_stream(ChunkCache *c, float x, float z, float radius, int max_loads, int frame) {
    int done = 0, tries = 0;
    if (!c->open) return 0;
    c->cx_ = x;
    c->cz_ = z;
    empty_grave(c);
#ifdef __PSP__
    /* Prime only the spawn vicinity before control is handed to physics. */
    if (radius > 24) radius = 24;
    if (max_loads > 4) max_loads = 4;
    int max_tries = 6;
#else
    int max_tries = max_loads + 64;
#endif
    if (c->pending && collect_chunk(c, 1)) done += finish_job(c, radius, frame);
    while (done < max_loads && tries++ < max_tries) {
        const PakEntry *e;
        int bx, bz, near;
#ifdef __PSP__
        if (!plat_running()) break;
#endif
        if (!pick_job(c, x, z, radius, &bx, &bz, &e, &near) ||
            !submit_chunk(c, e, bx, bz, near, frame, NULL, 1)) break;
        collect_chunk(c, 1);
        done += finish_job(c, radius, frame);
        if (c->pend_result == CHUNK_BUDGET || c->pend_result == CHUNK_ALLOC) break;
    }
    return done;
}

int cc_update(ChunkCache *c, float x, float z, float radius, int frame) {
    int done = 0, far_i = -1, strip_i = -1;
    float far_d = radius + UNLOAD_MARGIN, strip_d = c->near_load + STRIP_MARGIN;
    if (!c->open) return 0;
    c->cx_ = x;
    c->cz_ = z;
    empty_grave(c);      /* last frame's draw is done and world.c has re-gathered its rings */
    if (c->pending && collect_chunk(c, 0)) {
        prof_begin(PROF_STREAM);
        done = finish_job(c, radius, frame);
        prof_end(PROF_STREAM);
        prof_add(PC_LOADS, done);
    }

    for (int i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &c->slot[i];
        float d;
        if (!w->used || w == c->pend_strip || w->last_used >= frame) continue;
        d = chunk_dist(c, w->cx, w->cz, x, z);
        if (d > far_d) { far_d = d; far_i = i; }
        else if (w->has_near && w->file_near_verts && d > strip_d) { strip_d = d; strip_i = i; }
    }
    if (far_i >= 0) { free_slot(c, &c->slot[far_i]); c->unloads++; }
    if (!c->pending) {
        int bx, bz, near;
        const PakEntry *e;
        if (pick_job(c, x, z, radius, &bx, &bz, &e, &near)) {
            submit_chunk(c, e, bx, bz, near, frame, NULL, 0);
        } else if (far_i < 0 && strip_i >= 0) {
            submit_chunk(c, NULL, 0, 0, 0, frame, &c->slot[strip_i], 0);
        }
    }
    return done;
}
