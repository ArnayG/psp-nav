#include "wrender.h"
#include "lod.h"
#include "mesh.h"
#include "../core/mat.h"
#include "../core/prof.h"
#include <math.h>
#include <string.h>

#define NEARCLIP_D 1.0f         /* CPU near clip plane, metres ahead of the camera's near plane */
#define SIDECLIP_DEPTH 40.0f    /* triangles closer than this may be clipped against the side planes */
#define FOG_MARGIN 20.0f        /* far plane = fog end + this */
#define NEAR_PREFETCH 50.0f     /* lod 1 is loaded this far beyond near_m (time to stream it in) */
#define LOAD_MARGIN 16.0f       /* chunks are loaded this far beyond far_m (the eye trails the player) */
#define WARMUP_FRAMES 30        /* frames after (re)entering before the adaptive controller listens */

static struct {
    const ZoneInfo *zone;
    Adapt ad;
    int last_frame, warm;
} R;

static float base_far(const ZoneInfo *z) {
    float f = g_app.cfg.far_dist > 0 ? g_app.cfg.far_dist : z->fog_end + FOG_MARGIN;
    return f < 60.0f ? 60.0f : f;
}

static void ensure(const ZoneInfo *z) {
    if (R.zone == z) return;
    R.zone = z;
    R.warm = 0;
    adapt_init(&R.ad, g_app.cfg.near_dist >= 0 ? g_app.cfg.near_dist : 90.0f, base_far(z), 1000.0f / 30.0f);
}

float wr_far_m(const ZoneInfo *z) {
    if (!z) return 280.0f;
    ensure(z);
    return R.ad.far_m;
}
float wr_near_m(void) { return R.zone ? R.ad.near_m : g_app.cfg.near_dist; }

/* The fog range scales with the far distance so the loaded edge always sits in full fog. */
static float fog_ratio(const ZoneInfo *z) {
    return z->fog_end > 1.0f ? (wr_far_m(z) - FOG_MARGIN) / z->fog_end : 1.0f;
}
float wr_fog_start(const ZoneInfo *z) { return z->fog_start * fog_ratio(z); }
float wr_fog_end(const ZoneInfo *z) { return z->fog_end * fog_ratio(z); }

void wr_update(ChunkCache *cc, const ZoneInfo *z, float px, float pz, int frame) {
    int i, n = 0;
    ensure(z);
    if (frame != R.last_frame + 1) R.warm = 0;       /* (re)entered: the first frames include the big load */
    R.last_frame = frame;
    if (R.warm < WARMUP_FRAMES) R.warm++;
    else if (g_app.cfg.adaptive && adapt_step(&R.ad, prof_busy_ms()) != 0)
        plat_log("gfx: adaptive near %.0f m far %.0f m (busy %.1f ms)", R.ad.near_m, R.ad.far_m, prof_busy_ms());
    cc->near_load = R.ad.near_m + NEAR_PREFETCH;
    cc_update(cc, px, pz, R.ad.far_m + LOAD_MARGIN, frame);
    for (i = 0; i < WC_SLOTS; i++) n += cc->slot[i].used;
    prof_set(PC_CHUNKS_LOADED, n);
    prof_set(PC_CACHE_KB, (int)(cc->bytes / 1024));
    prof_set(PC_NEAR_DIST, (int)R.ad.near_m);
    prof_set(PC_FAR_DIST, (int)R.ad.far_m);
}

/* ---- culling ---- */
typedef struct { WChunk *w; float d; } VisChunk;
typedef struct { const WChunk *w; uint32_t first, count; int clip; float side_depth; } DrawItem;
static VisChunk g_vis[WC_SLOTS];
static DrawItem g_items[WC_SLOTS * WC_CELLS];

/* Smallest signed distance of a box to a plane (the corner furthest on the negative side). */
static float plane_box_min(const float *pl, const float bmin[3], const float bmax[3]) {
    float x = pl[0] >= 0 ? bmin[0] : bmax[0], y = pl[1] >= 0 ? bmin[1] : bmax[1], z = pl[2] >= 0 ? bmin[2] : bmax[2];
    return pl[0] * x + pl[1] * y + pl[2] * z + pl[3];
}

/* Depth (from the near clip plane) under which a triangle of this cell must also be clipped against the
 * side planes. The GE keeps vertices within +-2048 px of the screen centre, i.e. lateral offset < ~8 x
 * depth at our FOVs; a triangle that is partly on screen can only reach past that when its extent E is
 * several times its depth. depth < E / 4 + 1 m is a safe margin; small triangles never need it. */
static float side_depth(const WCell *c) {
    float d = c->max_ext * 0.25f + 1.0f;
    return d < SIDECLIP_DEPTH ? d : SIDECLIP_DEPTH;
}

/* A cell needs the CPU clipper only if it reaches within NEARCLIP_D of the near plane, or comes closer
 * than its side_depth() and crosses a side plane. planes: 0-3 sides, 4 near, 5 far (mat_frustum_planes). */
static int cell_needs_clip(const float planes[6][4], const WCell *c, float sd) {
    float dn = plane_box_min(planes[4], c->bmin, c->bmax) - NEARCLIP_D;
    int k;
    if (dn < 0) return 1;
    if (dn >= sd) return 0;
    for (k = 0; k < 4; k++) if (plane_box_min(planes[k], c->bmin, c->bmax) < 0) return 1;
    return 0;
}

/* ---- CPU clipping (only for the few cells that straddle the camera) ---- */
#define DEC_BATCH 1536
static Vertex g_dec[DEC_BATCH];
static Vertex g_clip[3072];
static int g_nclip;
static const float (*g_planes)[4];

static void clip_flush(void) {
    if (!g_nclip) return;
    r_set_model(NULL);                 /* clipped output is in zone metres */
    r_draw_tris(g_clip, g_nclip, 0);
    prof_add(PC_TRIS, g_nclip / 3);
    prof_add(PC_DRAWS, 1);
    g_nclip = 0;
}
static void clip_lerp(Vertex *o, const Vertex *a, const Vertex *b, float da, float db) {
    float t = da / (da - db);
    int k;
    o->x = a->x + (b->x - a->x) * t; o->y = a->y + (b->y - a->y) * t; o->z = a->z + (b->z - a->z) * t;
    o->abgr = 0;
    for (k = 0; k < 32; k += 8) {   /* per-channel colour lerp */
        float ca = (float)((a->abgr >> k) & 0xff), cb = (float)((b->abgr >> k) & 0xff);
        o->abgr |= (uint32_t)(ca + (cb - ca) * t + 0.5f) << k;
    }
}
/* k = 0: near plane (offset NEARCLIP_D); k = 1..4: the side planes. */
static float plane_d(int k, const Vertex *p) {
    const float *pl = g_planes[k == 0 ? 4 : k - 1];
    return pl[0] * p->x + pl[1] * p->y + pl[2] * p->z + pl[3] - (k == 0 ? NEARCLIP_D : 0);
}
static void draw_run(const WChunk *w, const char *src, uint32_t n) {
    if (n < 3) return;
    r_draw_mesh(src, (int)n, w->fmt, w->mo, w->ms);
    prof_add(PC_TRIS, (int)(n / 3));
    prof_add(PC_DRAWS, 1);
}
/* Triangles fully inside are drawn straight from the cached buffer in runs; triangles crossing a plane
 * are clipped (Sutherland-Hodgman) into a transient buffer; triangles fully outside one are skipped. */
static void draw_clipped(const WChunk *w, uint32_t first, uint32_t count, float sdepth) {
    int vs = mesh_vsize(w->fmt);
    uint32_t off;
    prof_begin(PROF_CLIP);
    prof_add(PC_CLIP_TRIS, (int)(count / 3));
    for (off = 0; off < count; off += DEC_BATCH) {
        uint32_t n = count - off < DEC_BATCH ? count - off : DEC_BATCH, i, run = 0;
        const char *src = (const char *)w->vbuf + (size_t)(first + off) * vs;
        const Vertex *v = w->fmt == MESH_F32 ? (const Vertex *)src : g_dec;
        if (w->fmt != MESH_F32) mesh_decode(w->fmt, g_dec, src, n, w->mo, w->ms);
        for (i = 0; i + 2 < n; i += 3) {
            float d[5][3];
            int k, j, mask = 0, culled = 0, close = 0;
            for (j = 0; j < 3; j++) {
                d[0][j] = plane_d(0, &v[i + j]);
                if (d[0][j] < sdepth) close = 1;
            }
            for (k = 0; k < (close ? 5 : 1); k++) {
                int in = 0;
                if (k) for (j = 0; j < 3; j++) d[k][j] = plane_d(k, &v[i + j]);
                for (j = 0; j < 3; j++) in += d[k][j] >= 0;
                if (in == 0) { culled = 1; break; }
                if (in < 3) mask |= 1 << k;
            }
            if (!culled && !mask) continue;             /* stays in the current run */
            draw_run(w, src + (size_t)run * vs, i - run);
            run = i + 3;
            if (culled) continue;
            {
                Vertex pa[9], pb[9], *a = pa, *b = pb;
                int np = 3;
                pa[0] = v[i]; pa[1] = v[i + 1]; pa[2] = v[i + 2];
                for (k = 0; k < 5 && np >= 3; k++) {
                    int no = 0;
                    float dd[9];
                    if (!(mask & (1 << k))) continue;
                    for (j = 0; j < np; j++) dd[j] = plane_d(k, &a[j]);
                    for (j = 0; j < np; j++) {
                        int q = (j + 1) % np;
                        if (dd[j] >= 0) b[no++] = a[j];
                        if ((dd[j] >= 0) != (dd[q] >= 0) && no < 9) clip_lerp(&b[no++], &a[j], &a[q], dd[j], dd[q]);
                    }
                    np = no;
                    { Vertex *t = a; a = b; b = t; }
                }
                if (np < 3) continue;
                if (g_nclip + 3 * (np - 2) > (int)(sizeof(g_clip) / sizeof(g_clip[0]))) clip_flush();
                for (k = 1; k + 1 < np; k++) {
                    g_clip[g_nclip++] = a[0]; g_clip[g_nclip++] = a[k]; g_clip[g_nclip++] = a[k + 1];
                }
            }
        }
        draw_run(w, src + (size_t)run * vs, n - n % 3 - run);
    }
    clip_flush();
    prof_end(PROF_CLIP);
}

void wr_draw(ChunkCache *cc, const float eye[3], const float planes[6][4], int frame) {
    int i, k, nvis = 0, nitems = 0, nnear = 0;
    float far_m = R.zone ? R.ad.far_m : 280.0f, near_m = wr_near_m();
    prof_begin(PROF_CULL);
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &cc->slot[i];
        float d;
        if (!w->used || !w->vbuf) continue;
        if (lod_box_dist_xz(eye, w->bmin, w->bmax) > far_m) continue;
        if (!mat_aabb_visible(planes, w->bmin, w->bmax)) continue;
        d = lod_box_dist(eye, w->bmin, w->bmax);
        w->lod_near = lod_choose(w->lod_near, d, near_m);
        for (k = nvis; k > 0 && g_vis[k - 1].d > d; k--) g_vis[k] = g_vis[k - 1];   /* front to back */
        g_vis[k].w = w;
        g_vis[k].d = d;
        nvis++;
    }
    for (i = 0; i < nvis; i++) {
        WChunk *w = g_vis[i].w;
        int near_view = w->lod_near && w->has_near, order[WC_CELLS], no = 0, start = nitems;
        float cd[WC_CELLS];
        w->last_used = frame;
        for (k = 0; k < WC_CELLS; k++) {
            const WCell *c = &w->cell[k];
            float d;
            int j;
            if (!wc_count(c, near_view)) continue;
            if (lod_box_dist_xz(eye, c->bmin, c->bmax) > far_m) continue;
            if (!mat_aabb_visible(planes, c->bmin, c->bmax)) continue;
            d = lod_box_dist(eye, c->bmin, c->bmax);
            for (j = no; j > 0 && cd[j - 1] > d; j--) { cd[j] = cd[j - 1]; order[j] = order[j - 1]; }
            cd[j] = d;
            order[j] = k;
            no++;
        }
        for (k = 0; k < no; k++) {
            const WCell *c = &w->cell[order[k]];
            DrawItem *it = &g_items[nitems++];
            it->w = w;
            it->first = wc_first(c, near_view);
            it->count = wc_count(c, near_view);
            it->side_depth = side_depth(c);
            it->clip = cell_needs_clip(planes, c, it->side_depth);
        }
        if (nitems > start) nnear += near_view;
    }
    prof_end(PROF_CULL);
    prof_add(PC_CHUNKS_VIS, nvis);
    prof_add(PC_NEAR_CHUNKS, nnear);
    prof_add(PC_CELLS, nitems);
    g_planes = planes;
    for (i = 0; i < nitems; i++) {
        const DrawItem *it = &g_items[i];
        if (it->clip) draw_clipped(it->w, it->first, it->count, it->side_depth);
        else draw_run(it->w, (const char *)it->w->vbuf + (size_t)it->first * mesh_vsize(it->w->fmt), it->count);
    }
    r_set_model(NULL);
}
