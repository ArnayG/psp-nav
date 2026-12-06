#include "chunks.h"
#include "mesh.h"
#include "../core/prof.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_PSUBS 64
#define UNLOAD_MARGIN 96.0f     /* unload chunks this far beyond the streaming radius */
#define STRIP_MARGIN 60.0f      /* drop lod 1 from chunks this far beyond near_load */
#define UPGRADE_PENALTY 30.0f   /* a missing chunk at d beats an upgrade at d - 30 m */
/* Chunks this close to the streaming centre (the player) are never freed: world.c keeps pointers to
 * their collider rings between world_update and world_draw (physics, camera collision). */
#define PROTECT_R 72.0f
#define CHUNK_MAX_BYTES (4u << 20)   /* larger pack entries are treated as corrupt (v1 chunks are < 1 MB) */

/* Submeshes of a blob being loaded (vertices still inside the blob, float format). */
typedef struct { const Vertex *v; uint32_t n; int kind, lod; } PSub;
typedef struct { PSub s[MAX_PSUBS]; int n; } PSubs;

int cc_open(ChunkCache *c, const char *path, int chunk_size, const int range[4], uint32_t budget, char *err, int errn) {
    uint32_t i;
    memset(c, 0, sizeof(*c));
    c->budget = budget;
    c->chunk_size = chunk_size > 0 ? chunk_size : 128;
    c->fmt = r_mesh_format();
    c->near_load = 140.0f;
    memcpy(c->range, range, sizeof(c->range));
    if (pak_open(&c->pak, path, PAK_KIND_CHUNKS) != 0) {
        snprintf(err, errn, "%s", c->pak.error);
        return -1;
    }
    c->bad = calloc(c->pak.hdr.count ? c->pak.hdr.count : 1, 1);
    for (i = 0; c->bad && i < c->pak.hdr.count; i++) {
        const PakEntry *e = &c->pak.entries[i];
        /* a corrupt index entry must not size (or wrap) the read buffer: cap it, and no offset overflow */
        if (e->size < sizeof(ChunkHeader) || e->size > CHUNK_MAX_BYTES || e->offset > 0xffffffffu - e->size) {
            c->bad[i] = 1;
            c->nbad++;
            continue;
        }
        if (e->size > c->stage_cap) c->stage_cap = e->size;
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
    return 0;
}

static void bury(ChunkCache *c, WCol *cols) {
    if (!cols) return;
    if (c->ngrave == (int)(sizeof(c->grave) / sizeof(c->grave[0]))) free(c->grave[--c->ngrave]);   /* never reached: <= WC_SLOTS frees per frame */
    c->grave[c->ngrave++] = cols;
}
static void empty_grave(ChunkCache *c) {
    while (c->ngrave > 0) free(c->grave[--c->ngrave]);
}

static void free_slot(ChunkCache *c, WChunk *w) {
    if (w->vbuf) plat_free_aligned(w->vbuf);
    bury(c, w->cols);
    c->bytes -= w->size;
    memset(w, 0, sizeof(*w));
}

void cc_close(ChunkCache *c) {
    int i;
    if (c->open && c->pending) plat_fread_poll(c->pak.f, 1);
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

/* Roof height for a collider whose top_dm is 0 (unknown): look at the chunk's building vertices that sit
 * on the footprint corners. Each corner's highest vertex is its wall top; the lower median over the
 * corners ignores a taller neighbour that shares a wall, and gable ridges (between corners). */
static void fallback_top(WCol *col, const PSubs *ps) {
    float cmax[64];
    int k, s, nc = col->n < 64 ? col->n : 64, found = 0;
    for (k = 0; k < nc; k++) cmax[k] = -1e30f;
    for (s = 0; s < ps->n; s++) {
        const Vertex *v = ps->s[s].v;
        uint32_t i, n = ps->s[s].n;
        if (ps->s[s].kind != 2 || ps->s[s].lod == LOD_FAR) continue;
        for (i = 0; i < n; i++) {
            float x = v[i].x, z = v[i].z;
            if (x < col->x0 - 0.2f || x > col->x1 + 0.2f || z < col->z0 - 0.2f || z > col->z1 + 0.2f) continue;
            for (k = 0; k < nc; k++) {
                float dx = x - col->xz[2 * k], dz = z - col->xz[2 * k + 1];
                if (dx * dx + dz * dz < 0.15f * 0.15f && v[i].y > cmax[k]) cmax[k] = v[i].y;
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
        const Vertex *v = ps->s[s].v;
        uint32_t k, n = ps->s[s].n;
        if (ps->s[s].kind != kind || ps->s[s].lod == LOD_FAR) continue;
        for (k = 0; k < n; k++) {
            int gx = (int)((v[k].x - ox) / cell), gz = (int)((v[k].z - oz) / cell), c;
            if (gx < 0 || gz < 0 || gx >= g || gz >= g) continue;
            c = gz * g + gx;
            if (v[k].y > hmax[c]) { hmax[c] = v[k].y; ax[c] = v[k].x; az[c] = v[k].z; }
            if (v[k].y < hmin[c]) hmin[c] = v[k].y;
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
static const uint8_t *parse_subs(const void *blob, uint32_t size, ChunkHeader *h, PSubs *ps) {
    const uint8_t *p = blob, *end = (const uint8_t *)blob + size;
    int i;
    memcpy(h, p, sizeof(*h));
    p += sizeof(ChunkHeader);
    ps->n = 0;
    for (i = 0; i < h->submesh_count; i++) {
        SubMesh s;
        if ((size_t)(end - p) < sizeof(SubMesh)) break;
        memcpy(&s, p, sizeof(s));
        p += sizeof(SubMesh);
        /* never trust the count beyond the bytes actually present (vertex_count * 16 wraps on PSP) */
        if (s.vertex_count > (size_t)(end - p) / sizeof(Vertex)) s.vertex_count = (uint32_t)((size_t)(end - p) / sizeof(Vertex));
        if (ps->n < MAX_PSUBS && s.prim == 3 && s.vertex_count >= 3) {
            ps->s[ps->n].v = (const Vertex *)p;
            ps->s[ps->n].n = s.vertex_count - s.vertex_count % 3;
            ps->s[ps->n].kind = s.kind;
            ps->s[ps->n].lod = s.lod;
            ps->n++;
        }
        p += (size_t)s.vertex_count * sizeof(Vertex);
    }
    return p;
}

/* Copy the collider rings out of the blob (one allocation: ring table + points). */
static int parse_cols(WChunk *w, const uint8_t *p, int count, const PSubs *ps) {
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
    w->cols = calloc(1, count * sizeof(WCol) + pts * 2 * sizeof(float));
    if (!w->cols) return -1;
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
    return (int)(count * sizeof(WCol) + pts * 2 * sizeof(float));
}

/* A building's collider is copied into every chunk it overlaps, but its mesh lives in one chunk only.
 * Rings of loaded neighbours still without a roof height take it from the new chunk's building vertices.
 * (The other direction would need the neighbours' float vertices, which are not kept; the current data
 * sets top_dm on every ring, so this is only a fallback.) */
static void resolve_neighbours(ChunkCache *c, WChunk *w, const PSubs *ps) {
    int i, k;
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *o = &c->slot[i];
        if (!o->used || o == w || abs(o->cx - w->cx) > 2 || abs(o->cz - w->cz) > 2) continue;
        for (k = 0; k < o->ncols; k++)
            if (!o->cols[k].has_top && o->cols[k].x1 >= w->bmin[0] && o->cols[k].x0 <= w->bmax[0] &&
                o->cols[k].z1 >= w->bmin[2] && o->cols[k].z0 <= w->bmax[2]) fallback_top(&o->cols[k], ps);
    }
}

static float chunk_dist(const ChunkCache *c, int cx, int cz, float x, float z) {
    int cs = c->chunk_size;
    float dx = x < cx * cs ? cx * cs - x : x > (cx + 1) * cs ? x - (cx + 1) * cs : 0;
    float dz = z < cz * cs ? cz * cs - z : z > (cz + 1) * cs ? z - (cz + 1) * cs : 0;
    return sqrtf(dx * dx + dz * dz);
}

/* Free memory for `need` more bytes: farthest chunks from the streaming centre first, never one in use
 * this frame. */
static int make_room(ChunkCache *c, uint32_t need, int frame, const WChunk *keep) {
    while (c->bytes + need > c->budget) {
        int i, best = -1;
        float bd = -1;
        for (i = 0; i < WC_SLOTS; i++) {
            WChunk *w = &c->slot[i];
            float d;
            if (!w->used || w == keep || w->last_used >= frame) continue;
            d = chunk_dist(c, w->cx, w->cz, c->cx_, c->cz_);
            if (d > PROTECT_R && d > bd) { bd = d; best = i; }
        }
        if (best < 0) return -1;
        free_slot(c, &c->slot[best]);
        c->unloads++;
    }
    return 0;
}

static int lod_class(int lod) { return lod == LOD_NEAR ? 0 : lod == LOD_FAR ? 2 : 1; }

/* Build the chunk's render buffer from the blob's submeshes: bucket triangles into cells by centroid,
 * order [lod1][lod0][lod2] within each cell, encode in the cache's vertex format. keep_near = 0 drops lod 1. */
static int build_vbuf(ChunkCache *c, WChunk *w, const PSubs *ps, int keep_near, int frame) {
    uint32_t cnt[WC_CELLS][3], cur[WC_CELLS][3], total = 0, near_file = 0;
    float bmin[3] = {1e30f, 1e30f, 1e30f}, bmax[3] = {-1e30f, -1e30f, -1e30f};
    float cs = (float)c->chunk_size, cell = cs / WC_GRID, ox = w->cx * cs, oz = w->cz * cs;
    int s, k, j, vs = mesh_vsize(c->fmt);
    uint32_t i;
    void *buf = NULL;
    memset(cnt, 0, sizeof(cnt));
    for (s = 0; s < ps->n; s++) {
        int cls = lod_class(ps->s[s].lod);
        const Vertex *v = ps->s[s].v;
        if (cls == 0) near_file += ps->s[s].n;
        if (cls == 0 && !keep_near) continue;
        for (i = 0; i + 2 < ps->s[s].n; i += 3) {
            float mx = (v[i].x + v[i + 1].x + v[i + 2].x) * (1.0f / 3), mz = (v[i].z + v[i + 1].z + v[i + 2].z) * (1.0f / 3);
            int gx = (int)floorf((mx - ox) / cell), gz = (int)floorf((mz - oz) / cell);
            gx = gx < 0 ? 0 : gx >= WC_GRID ? WC_GRID - 1 : gx;
            gz = gz < 0 ? 0 : gz >= WC_GRID ? WC_GRID - 1 : gz;
            cnt[gz * WC_GRID + gx][cls] += 3;
            for (j = 0; j < 3; j++) {
                const float *p = &v[i + j].x;
                for (k = 0; k < 3; k++) { if (p[k] < bmin[k]) bmin[k] = p[k]; if (p[k] > bmax[k]) bmax[k] = p[k]; }
            }
        }
    }
    for (k = 0; k < WC_CELLS; k++) total += cnt[k][0] + cnt[k][1] + cnt[k][2];
    if (total) {
        if (make_room(c, total * vs, frame, w) != 0) return -1;
        buf = plat_alloc_aligned((size_t)total * vs);
        if (!buf) return -1;
    }
    if (w->vbuf) { plat_free_aligned(w->vbuf); c->bytes -= w->vbytes; w->size -= w->vbytes; }
    w->vbuf = buf;
    w->vbytes = total * vs;
    w->fmt = c->fmt;
    w->has_near = keep_near;
    w->file_near_verts = near_file;
    c->bytes += w->vbytes;
    w->size += w->vbytes;
    if (!total) { memset(w->cell, 0, sizeof(w->cell)); return 0; }
    mesh_frame(bmin, bmax, w->mo, w->ms);
    total = 0;
    for (k = 0; k < WC_CELLS; k++) {
        WCell *ce = &w->cell[k];
        ce->start = total;
        ce->n_near = cnt[k][0]; ce->n_always = cnt[k][1]; ce->n_far = cnt[k][2];
        cur[k][0] = total; cur[k][1] = total + cnt[k][0]; cur[k][2] = total + cnt[k][0] + cnt[k][1];
        total += cnt[k][0] + cnt[k][1] + cnt[k][2];
        for (j = 0; j < 3; j++) { ce->bmin[j] = 1e30f; ce->bmax[j] = -1e30f; }
        ce->max_ext = 0;
    }
    for (s = 0; s < ps->n; s++) {
        int cls = lod_class(ps->s[s].lod);
        const Vertex *v = ps->s[s].v;
        if (cls == 0 && !keep_near) continue;
        for (i = 0; i + 2 < ps->s[s].n; i += 3) {
            float mx = (v[i].x + v[i + 1].x + v[i + 2].x) * (1.0f / 3), mz = (v[i].z + v[i + 1].z + v[i + 2].z) * (1.0f / 3);
            int gx = (int)floorf((mx - ox) / cell), gz = (int)floorf((mz - oz) / cell), ci;
            WCell *ce;
            gx = gx < 0 ? 0 : gx >= WC_GRID ? WC_GRID - 1 : gx;
            gz = gz < 0 ? 0 : gz >= WC_GRID ? WC_GRID - 1 : gz;
            ci = gz * WC_GRID + gx;
            ce = &w->cell[ci];
            mesh_encode(c->fmt, (char *)buf + (size_t)cur[ci][cls] * vs, &v[i], 3, w->mo, w->ms);
            cur[ci][cls] += 3;
            {
                float tmin[3], tmax[3];
                for (k = 0; k < 3; k++) { tmin[k] = tmax[k] = (&v[i].x)[k]; }
                for (j = 1; j < 3; j++)
                    for (k = 0; k < 3; k++) {
                        float q = (&v[i + j].x)[k];
                        if (q < tmin[k]) tmin[k] = q;
                        if (q > tmax[k]) tmax[k] = q;
                    }
                for (k = 0; k < 3; k++) {
                    if (tmin[k] < ce->bmin[k]) ce->bmin[k] = tmin[k];
                    if (tmax[k] > ce->bmax[k]) ce->bmax[k] = tmax[k];
                    if (tmax[k] - tmin[k] > ce->max_ext) ce->max_ext = tmax[k] - tmin[k];
                }
            }
        }
    }
    plat_cache_flush(buf, (size_t)total * vs);   /* the GE reads the vertices straight from this buffer */
    return 0;
}

/* Drop the lod 1 ranges of a chunk (it moved away): a smaller copy of [lod0][lod2] per cell. */
static void strip_near(ChunkCache *c, WChunk *w) {
    uint32_t total = 0, o = 0;
    int k, vs = mesh_vsize(w->fmt);
    char *buf;
    if (!w->has_near) return;
    for (k = 0; k < WC_CELLS; k++) total += w->cell[k].n_always + w->cell[k].n_far;
    buf = total ? plat_alloc_aligned((size_t)total * vs) : NULL;
    if (total && !buf) return;
    for (k = 0; k < WC_CELLS; k++) {
        WCell *ce = &w->cell[k];
        uint32_t n = ce->n_always + ce->n_far;
        if (n) memcpy(buf + (size_t)o * vs, (char *)w->vbuf + (size_t)(ce->start + ce->n_near) * vs, (size_t)n * vs);
        ce->start = o;
        ce->n_near = 0;
        o += n;
    }
    if (buf) plat_cache_flush(buf, (size_t)total * vs);
    plat_free_aligned(w->vbuf);
    c->bytes -= w->vbytes;
    w->size -= w->vbytes;
    w->vbuf = buf;
    w->vbytes = total * vs;
    c->bytes += w->vbytes;
    w->size += w->vbytes;
    w->has_near = 0;
    w->lod_near = 0;
    c->downgrades++;
}

static WChunk *free_slot_for(ChunkCache *c, int frame) {
    int i, best = -1;
    float bd = -1;
    for (i = 0; i < WC_SLOTS; i++) if (!c->slot[i].used) return &c->slot[i];
    for (i = 0; i < WC_SLOTS; i++) {
        float d;
        if (c->slot[i].last_used >= frame) continue;
        d = chunk_dist(c, c->slot[i].cx, c->slot[i].cz, c->cx_, c->cz_);
        if (d > PROTECT_R && d > bd) { bd = d; best = i; }
    }
    if (best < 0) return NULL;
    free_slot(c, &c->slot[best]);
    return &c->slot[best];
}

/* Turn a blob that was read into c->stage into a loaded chunk (or upgrade an existing one with lod 1). */
static int finish(ChunkCache *c, int cx, int cz, uint32_t size, int want_near, int frame) {
    const char *err = NULL;
    ChunkHeader h;
    PSubs ps;
    const uint8_t *colp;
    WChunk *w = cc_get(c, cx, cz);
    int r;
    if (chunk_validate(c->stage, size, &err) != 0) {
        plat_log("chunk %d,%d: %s", cx, cz, err);
        c->failures++;
        return -1;
    }
    colp = parse_subs(c->stage, size, &h, &ps);
    if (w) {                                     /* upgrade: rebuild the vertex buffer only */
        if (w->has_near || !want_near) return 0;
        if (build_vbuf(c, w, &ps, 1, frame) != 0) return -2;
        c->upgrades++;
        return 0;
    }
    w = free_slot_for(c, frame);
    if (!w) return -2;
    memset(w, 0, sizeof(*w));
    w->used = 1;
    w->cx = cx;
    w->cz = cz;
    w->last_used = frame;
    memcpy(w->bmin, h.bmin, sizeof(w->bmin));
    memcpy(w->bmax, h.bmax, sizeof(w->bmax));
    r = parse_cols(w, colp, h.collider_count, &ps);
    if (r < 0) { free_slot(c, w); c->failures++; return -1; }
    w->size = (uint32_t)r;
    c->bytes += w->size;
    find_anchors(w, &ps, c->chunk_size, 6, 8.0f, 8.0f, 16, ANCHOR_LANDMARK);
    find_anchors(w, &ps, c->chunk_size, 4, 4.0f, 5.0f, 24, ANCHOR_TREE);
    resolve_neighbours(c, w, &ps);
    if (build_vbuf(c, w, &ps, want_near, frame) != 0) { free_slot(c, w); return -2; }
    c->loads++;
    return 0;
}

static int is_bad(const ChunkCache *c, const PakEntry *e) { return c->bad[e - c->pak.entries]; }
static void mark_bad(ChunkCache *c, const PakEntry *e) {
    if (!c->bad[e - c->pak.entries]) { c->bad[e - c->pak.entries] = 1; c->nbad++; }
}

/* Best next job around (x,z): a missing chunk (nearest first) or a lod 1 upgrade. Returns 0 if none. */
static int pick_job(ChunkCache *c, float x, float z, float radius, int *bx, int *bz, const PakEntry **be, int *near) {
    int cs = c->chunk_size, ix, iz, found = 0;
    int cx0 = (int)floorf((x - radius) / cs), cx1 = (int)floorf((x + radius) / cs);
    int cz0 = (int)floorf((z - radius) / cs), cz1 = (int)floorf((z + radius) / cs);
    float best = 1e30f;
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
            } else score = d;
            e = pak_find(&c->pak, (uint32_t)(ix + 32768), (uint32_t)(iz + 32768), 0);
            if (!e || is_bad(c, e)) continue;   /* hole in the data: just draw what exists */
            best = score; *bx = ix; *bz = iz; *be = e; *near = d < c->near_load; found = 1;
        }
    return found;
}

int cc_stream(ChunkCache *c, float x, float z, float radius, int max_loads, int frame) {
    int done = 0, tries = 0;
    if (!c->open) return 0;
    if (c->pending) { plat_fread_poll(c->pak.f, 1); c->pending = 0; }
    c->cx_ = x;
    c->cz_ = z;
    empty_grave(c);      /* only called outside a frame (zone entry): nobody holds ring pointers */
    /* bounded: failures and no-op upgrades also use up tries, so bad data can never spin here */
    while (done < max_loads && tries++ < max_loads + 64) {
        int bx, bz, near, r;
        const PakEntry *e;
        if (!pick_job(c, x, z, radius, &bx, &bz, &e, &near)) break;
        if (plat_fread_at(c->pak.f, e->offset, c->stage, e->size) != (int)e->size) { c->failures++; mark_bad(c, e); continue; }
        r = finish(c, bx, bz, e->size, near, frame);
        if (r == -1) { mark_bad(c, e); continue; }
        if (r == -2) break;                       /* over budget: try again later */
        done++;
    }
    return done;
}

int cc_update(ChunkCache *c, float x, float z, float radius, int frame) {
    int done = 0, i;
    if (!c->open) return 0;
    c->cx_ = x;
    c->cz_ = z;
    empty_grave(c);      /* last frame's draw is done and world.c has re-gathered its rings */
    if (c->pending) {
        int r = plat_fread_poll(c->pak.f, 0);
        if (r != -2) {
            double t = plat_time();
            c->pending = 0;
            c->read_s += t - c->pend_t0;
            prof_begin(PROF_STREAM);
            if (r != (int)c->pend_e->size) { c->failures++; mark_bad(c, c->pend_e); }
            else {
                /* the player may have moved on: recheck whether lod 1 is still wanted */
                int near = c->pend_near && chunk_dist(c, c->pend_cx, c->pend_cz, x, z) < c->near_load + STRIP_MARGIN;
                int fr = finish(c, c->pend_cx, c->pend_cz, c->pend_e->size, near, frame);
                if (fr == -1) mark_bad(c, c->pend_e);
                done = fr == 0;
            }
            prof_end(PROF_STREAM);
            prof_add(PC_LOADS, done);
        }
    }
    /* housekeeping, one step per frame: unload a chunk far outside the radius, else strip lod 1 */
    {
        int far_i = -1, strip_i = -1;
        float far_d = radius + UNLOAD_MARGIN, strip_d = c->near_load + STRIP_MARGIN;
        for (i = 0; i < WC_SLOTS; i++) {
            WChunk *w = &c->slot[i];
            float d;
            if (!w->used || w->last_used >= frame) continue;
            d = chunk_dist(c, w->cx, w->cz, x, z);
            if (d > far_d) { far_d = d; far_i = i; }
            else if (w->has_near && w->file_near_verts && d > strip_d) { strip_d = d; strip_i = i; }
        }
        if (far_i >= 0) { free_slot(c, &c->slot[far_i]); c->unloads++; }
        else if (strip_i >= 0) strip_near(c, &c->slot[strip_i]);
    }
    if (!c->pending) {
        int bx, bz, near;
        const PakEntry *e;
        if (pick_job(c, x, z, radius, &bx, &bz, &e, &near)) {
            if (plat_fread_async(c->pak.f, e->offset, c->stage, e->size) == 0) {
                c->pending = 1;
                c->pend_cx = bx; c->pend_cz = bz; c->pend_near = near; c->pend_e = e;
                c->pend_t0 = plat_time();
            } else { c->failures++; mark_bad(c, e); }
        }
    }
    return done;
}
