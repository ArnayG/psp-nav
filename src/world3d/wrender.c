#include "wrender.h"
#include "daylight.h"
#include "lod.h"
#include "mesh.h"
#include "wr_batch.h"
#include "sway.h"
#include "../core/mat.h"
#include "../core/prof.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SIDECLIP_DEPTH 40.0f    /* triangles closer than this may be clipped against the side planes */
#define FOG_MARGIN 20.0f        /* far plane = fog end + this */
#define NEAR_PREFETCH 50.0f     /* lod 1 is loaded this far beyond near_m (time to stream it in) */
#define LOAD_MARGIN 16.0f       /* chunks are loaded this far beyond far_m (the eye trails the player) */
#define WARMUP_FRAMES 30        /* frames after (re)entering before the adaptive controller listens */

static struct {
    const ZoneInfo *zone;
    Adapt ad;
    int last_frame, warm;
    uint64_t materials;
    uint32_t material_means[PN_MATERIALS];
    const ZoneInfo *light_zone;
    DaylightMode light_mode;
    int light_frame;
    double next_light_sample;
} R;

void wr_daylight_sync(const ZoneInfo *z, int frame) {
    DaylightMode mode = daylight_mode_get();
    int changed = R.light_zone != z;
    double now;
    if (!changed && R.light_frame == frame && R.light_mode == mode) return;
    now = plat_time();
    if (changed || R.light_mode != mode || now >= R.next_light_sample) {
        int64_t utc = plat_utc_time();
        if (utc >= 0) daylight_update(utc, z->origin_lat, z->origin_lon);
        R.next_light_sample = now + 4.0;
    }
    R.light_zone = z;
    R.light_mode = mode;
    R.light_frame = frame;
}

void wr_set_materials(uint64_t available) {
    R.materials = available;
    R.ad.textures_visible = R.ad.textures = g_app.cfg.textures && available;
}

void wr_set_material_means(const uint32_t means[PN_MATERIALS]) {
    memcpy(R.material_means, means, sizeof(R.material_means));
}

static uint32_t material_light(uint32_t light, uint32_t mean) {
    /* The ambient multiplier supplies both world light and tile colour for an unsampled run. */
    uint32_t tint = UINT32_C(0xff000000);
    unsigned shift;
    if (!mean) return light;
    if (light == UINT32_MAX) return mean;
    for (shift = 0; shift < 24; shift += 8) {
        unsigned a = (light >> shift) & 255, b = (mean >> shift) & 255;
        tint |= ((a * b + 127) / 255) << shift;
    }
    return tint;
}

static float base_far(const ZoneInfo *z) {
    float f = g_app.cfg.far_dist > 0 ? g_app.cfg.far_dist : z->fog_end + FOG_MARGIN;
    return f < 60.0f ? 60.0f : f;
}

static void ensure(const ZoneInfo *z) {
    if (R.zone == z) return;
    R.zone = z;
    R.warm = 0;
    adapt_init(&R.ad, g_app.cfg.near_dist >= 0 ? g_app.cfg.near_dist : 90.0f, base_far(z), 1000.0f / 30.0f);
    R.ad.textures_visible = R.ad.textures = g_app.cfg.textures && R.materials;
}

float wr_far_m(const ZoneInfo *z) {
    if (!z) return 280.0f;
    ensure(z);
    return FOG_MARGIN + (R.ad.far_m - FOG_MARGIN) * (daylight_state()->fog_end / 260.0f);
}
float wr_glow_far_m(const ZoneInfo *z) {
    if (!z) return 280.0f;
    ensure(z);
    return lod_glow_far(wr_far_m(z), R.ad.far_m, daylight_state()->lights_on);
}
float wr_near_m(void) { return R.zone ? R.ad.near_m : g_app.cfg.near_dist; }

/* Scale the reference palette's fog against the zone's authored daytime range. */
float wr_fog_start(const ZoneInfo *z) {
    float end = wr_fog_end(z);
    const DaylightState *d = daylight_state();
    float day_ratio = z->fog_end > 1.0f ? z->fog_start / z->fog_end : 120.0f / 260.0f;
    return end * day_ratio * (d->fog_start / d->fog_end) * (260.0f / 120.0f);
}
float wr_fog_end(const ZoneInfo *z) { return wr_far_m(z) - FOG_MARGIN; }

void wr_update(ChunkCache *cc, const ZoneInfo *z, float px, float pz, int frame) {
    int i, n = 0;
    wr_daylight_sync(z, frame);
    ensure(z);
    if (frame != R.last_frame + 1) R.warm = 0;       /* (re)entered: the first frames include the big load */
    R.last_frame = frame;
    if (R.warm < WARMUP_FRAMES) R.warm++;
    else if (g_app.cfg.adaptive && adapt_step(&R.ad, prof_busy_ms()) != 0)
        plat_log("gfx: adaptive near %.0f m far %.0f m textures %s (busy %.1f ms)",
                 R.ad.near_m, R.ad.far_m, R.ad.textures ? "on" : "off", prof_busy_ms());
    cc->near_load = R.ad.near_m + NEAR_PREFETCH;
    cc->core_r = wr_far_m(z) + LOAD_MARGIN;    /* the glow ring past it streams into spare memory only */
    cc_update(cc, px, pz, wr_glow_far_m(z) + LOAD_MARGIN, frame);   /* night: lit cells past the fog */
    for (i = 0; i < WC_SLOTS; i++) n += cc->slot[i].used;
    prof_set(PC_CHUNKS_LOADED, n);
    prof_set(PC_CACHE_KB, (int)(cc->bytes / 1024));
    prof_set(PC_NEAR_DIST, (int)R.ad.near_m);
    prof_set(PC_FAR_DIST, (int)wr_far_m(z));
}

/* ---- culling ---- */
typedef struct { WChunk *w; float d; } VisChunk;
typedef struct {
    const WChunk *w;
    const WCell *cell;
    uint16_t tex_next, tex_end;     /* near-view material runs still to draw */
    int near_view, clip;
    int glow_only;                  /* past the night fog: only the emissive overlay (lod_cell_pass 2) */
    float side_depth;
    float d;                        /* eye to cell box distance */
} DrawItem;
static struct { int on; float start, end; uint32_t colour; } g_fog;

void wr_fog(int on, float start, float end, uint32_t colour) {
    g_fog.on = on; g_fog.start = start; g_fog.end = end; g_fog.colour = colour;
    r_fog(on, start, end, colour);
}

static VisChunk g_vis[WC_SLOTS];
static DrawItem g_items[WC_SLOTS * WC_CELLS];
static WRBatch g_tex_batch;
#ifdef PN_RENDER_BENCH
void wr_bench_chunk(const WChunk *w);
void wr_bench_material_span(int runs);
#endif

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

/* A cell needs the CPU clipper only if it reaches within near_pad of the near plane, or comes closer
 * than its side_depth() and crosses a side plane. planes: 0-3 sides, 4 near, 5 far (mat_frustum_planes). */
static int cell_needs_clip(const float planes[6][4], const WCell *c, float sd, float near_pad) {
    float dn = plane_box_min(planes[4], c->bmin, c->bmax) - near_pad;
    int k;
    if (dn < 0) return 1;
    if (dn >= sd) return 0;
    for (k = 0; k < 4; k++) if (plane_box_min(planes[k], c->bmin, c->bmax) < 0) return 1;
    return 0;
}

/* ---- CPU clipping (only for the few cells that straddle the camera) ---- */
#define DEC_BATCH 1536
static Vertex g_dec[DEC_BATCH];
static TVertex g_tdec[DEC_BATCH];
#define CLIP_VERTS 3072
static union { Vertex plain[CLIP_VERTS]; TVertex tex[CLIP_VERTS]; } g_clip;
static int g_nclip;
static const float (*g_planes)[4];
static float g_near_pad;

/* Tree canopies in the camera's way (wr_set_focus): sway triangles with a corner (or centre) within FOCUS_CLEAR
 * of the eye -> target segment are skipped, so a chase camera inside or behind a canopy sees the player, not a
 * dark-green slab filling the view. */
#define FOCUS_CLEAR 1.6f
#define FOCUS_TRI_R 3.0f      /* cap on a triangle's own radius in the test */
#define FOCUS_REACH 0.75f     /* the boom from the eye up to this share of the way to the player */
static float g_focus[2][3];
static int g_focus_on, g_tree_hide;

void wr_set_focus(const float eye[3], const float target[3]) {
    memcpy(g_focus[0], eye, sizeof(g_focus[0]));
    int k;
    for (k = 0; k < 3; k++) g_focus[1][k] = eye[k] + (target[k] - eye[k]) * FOCUS_REACH;
    g_focus_on = 1;
}

static float focus_d2(float x, float y, float z) {
    const float *a = g_focus[0], *b = g_focus[1];
    float ab[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]}, ap[3] = {x - a[0], y - a[1], z - a[2]};
    float l2 = ab[0] * ab[0] + ab[1] * ab[1] + ab[2] * ab[2], t = 0, d[3];
    int k;
    if (l2 > 1e-6f) {
        t = (ap[0] * ab[0] + ap[1] * ab[1] + ap[2] * ab[2]) / l2;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
    }
    for (k = 0; k < 3; k++) d[k] = ap[k] - ab[k] * t;
    return d[0] * d[0] + d[1] * d[1] + d[2] * d[2];
}

/* Does the focus segment come within FOCUS_CLEAR of the box? (slab test against the grown box) */
static int focus_hits_box(const float bmin[3], const float bmax[3]) {
    float t0 = 0, t1 = 1;
    int k;
    for (k = 0; k < 3; k++) {
        float o = g_focus[0][k], d = g_focus[1][k] - o, lo = bmin[k] - FOCUS_CLEAR - FOCUS_TRI_R, hi = bmax[k] + FOCUS_CLEAR + FOCUS_TRI_R;
        if (fabsf(d) < 1e-6f) { if (o < lo || o > hi) return 0; continue; }
        {
            float a = (lo - o) / d, b = (hi - o) / d;
            if (a > b) { float t = a; a = b; b = t; }
            if (a > t0) t0 = a;
            if (b < t1) t1 = b;
            if (t0 > t1) return 0;
        }
    }
    return 1;
}

static int tri_in_focus(float x0, float y0, float z0, float x1, float y1, float z1, float x2, float y2, float z2) {
    /* the triangle's bounding sphere (radius capped: big canopy faces right over the boom count, a whole crown
     * beside the player does not) against the boom capsule */
    float cx = (x0 + x1 + x2) / 3, cy = (y0 + y1 + y2) / 3, cz = (z0 + z1 + z2) / 3, r2 = 0, r;
    float d0 = (x0 - cx) * (x0 - cx) + (y0 - cy) * (y0 - cy) + (z0 - cz) * (z0 - cz);
    float d1 = (x1 - cx) * (x1 - cx) + (y1 - cy) * (y1 - cy) + (z1 - cz) * (z1 - cz);
    float d2 = (x2 - cx) * (x2 - cx) + (y2 - cy) * (y2 - cy) + (z2 - cz) * (z2 - cz);
    r2 = d0 > d1 ? d0 : d1;
    r2 = r2 > d2 ? r2 : d2;
    r = sqrtf(r2);
    r = FOCUS_CLEAR + (r < FOCUS_TRI_R ? r : FOCUS_TRI_R);
    return focus_d2(cx, cy, cz) < r * r;
}

static void count_draw(uint32_t count, int textured, int sampled) {
    int tris = count / 3;
    if (!tris) return;
    if (textured) prof_add(PC_TEX_DRAWS, 1);
    if (sampled) prof_add(PC_TEX_TRIS, tris);
    prof_add(PC_TRIS, tris);
    prof_add(PC_DRAWS, 1);
}

static void clip_flush(int textured, int sampled) {
    if (!g_nclip) return;
    r_set_model(NULL);                 /* clipped output is in zone metres */
    if (textured) g_nclip = r_draw_material_tris(g_clip.tex, g_nclip);
    else r_draw_tris(g_clip.plain, g_nclip, 0);
    count_draw(g_nclip, textured, sampled);
    g_nclip = 0;
}
static void clip_lerp(TVertex *o, const TVertex *a, const TVertex *b, float da, float db) {
    float t = da / (da - db);
    int k;
    o->x = a->x + (b->x - a->x) * t; o->y = a->y + (b->y - a->y) * t; o->z = a->z + (b->z - a->z) * t;
    o->u = a->u + (b->u - a->u) * t;
    o->v = a->v + (b->v - a->v) * t;
    o->abgr = 0;
    for (k = 0; k < 32; k += 8) {   /* per-channel colour lerp */
        float ca = (float)((a->abgr >> k) & 0xff), cb = (float)((b->abgr >> k) & 0xff);
        o->abgr |= (uint32_t)(ca + (cb - ca) * t + 0.5f) << k;
    }
}
/* k = 0: padded near plane; k = 1..4: the side planes. */
static float plane_d(int k, float x, float y, float z) {
    const float *pl = g_planes[k == 0 ? 4 : k - 1];
    return pl[0] * x + pl[1] * y + pl[2] * z + pl[3] - (k == 0 ? g_near_pad : 0);
}

static void draw_run(const WChunk *w, const char *src, uint32_t n, int textured, int sampled) {
    if (n < 3) return;
    if (textured) n = r_draw_material_mesh(src, (int)n, w->tex_fmt, w->mo, w->ms);
    else r_draw_mesh(src, (int)n, w->fmt, w->mo, w->ms);
    count_draw(n, textured, sampled);
}

static void clip_push(const TVertex *v, int textured) {
    if (textured) g_clip.tex[g_nclip++] = *v;
    else {
        Vertex p = {v->abgr, v->x, v->y, v->z};
        g_clip.plain[g_nclip++] = p;
    }
}

/* Sway pair mode of draw_clipped (PSP): `base` holds morph pairs (stride 2 * vs); vertices are decoded
 * blended at g_clip_sway, and unclipped runs go to the GE as morph draws. */
static float g_clip_sway;
static int g_clip_pairs;
static void draw_run_any(const WChunk *w, const char *src, uint32_t n, int textured, int sampled) {
#ifdef __PSP__
    if (g_clip_pairs) {
        if (n < 3) return;
        r_draw_mesh_morph(src, (int)n, w->fmt, w->mo, w->ms, 0.5f + 0.5f * g_clip_sway);
        count_draw(n, 0, 0);
        return;
    }
#endif
    draw_run(w, src, n, textured, sampled);
}

/* Triangles fully inside are drawn straight from the cached buffer in runs; triangles crossing a plane
 * are clipped (Sutherland-Hodgman) into a transient buffer; triangles fully outside one are skipped. */
static void draw_clipped(const WChunk *w, const char *base, uint32_t count, int vs, float sdepth,
                         int textured, int sampled) {
    uint32_t off;
    int pvs = g_clip_pairs ? 2 * vs : vs;   /* source stride */
    prof_begin(PROF_CLIP);
    prof_add(PC_CLIP_TRIS, (int)(count / 3));
    for (off = 0; off < count; off += DEC_BATCH) {
        uint32_t n = count - off < DEC_BATCH ? count - off : DEC_BATCH, i, run = 0;
        const char *src = base + (size_t)off * pvs;
        const Vertex *v = NULL;
        const TVertex *tv = NULL;
        if (textured) {
            tv = w->tex_fmt == MESH_TF32 ? (const TVertex *)src : g_tdec;
            if (w->tex_fmt != MESH_TF32) mesh_decode_tex(w->tex_fmt, g_tdec, src, n, w->mo, w->ms);
        } else {
            if (g_clip_pairs) {
                v = g_dec;
                mesh_decode_pairs(w->fmt, g_dec, src, n, w->mo, w->ms, g_clip_sway);
            } else {
                v = w->fmt == MESH_F32 ? (const Vertex *)src : g_dec;
                if (w->fmt != MESH_F32) mesh_decode(w->fmt, g_dec, src, n, w->mo, w->ms);
            }
        }
        for (i = 0; i + 2 < n; i += 3) {
            float d[5][3];
            int k, j, mask = 0, culled = 0, close = 0;
            if (g_tree_hide)
                culled = textured ? tri_in_focus(tv[i].x, tv[i].y, tv[i].z, tv[i + 1].x, tv[i + 1].y, tv[i + 1].z,
                                                 tv[i + 2].x, tv[i + 2].y, tv[i + 2].z)
                                  : tri_in_focus(v[i].x, v[i].y, v[i].z, v[i + 1].x, v[i + 1].y, v[i + 1].z,
                                                 v[i + 2].x, v[i + 2].y, v[i + 2].z);
            for (j = 0; j < 3; j++) {
                d[0][j] = textured ? plane_d(0, tv[i + j].x, tv[i + j].y, tv[i + j].z)
                                   : plane_d(0, v[i + j].x, v[i + j].y, v[i + j].z);
                if (d[0][j] < sdepth) close = 1;
            }
            for (k = 0; k < (close ? 5 : 1) && !culled; k++) {
                int in = 0;
                if (k) for (j = 0; j < 3; j++)
                    d[k][j] = textured ? plane_d(k, tv[i + j].x, tv[i + j].y, tv[i + j].z)
                                       : plane_d(k, v[i + j].x, v[i + j].y, v[i + j].z);
                for (j = 0; j < 3; j++) in += d[k][j] >= 0;
                if (in == 0) { culled = 1; break; }
                if (in < 3) mask |= 1 << k;
            }
            if (!culled && !mask) continue;             /* stays in the current run */
            draw_run_any(w, src + (size_t)run * pvs, i - run, textured, sampled);
            run = i + 3;
            if (culled) continue;
            {
                TVertex pa[9], pb[9], *a = pa, *b = pb;
                int np = 3;
                if (textured) memcpy(pa, tv + i, 3 * sizeof(*pa));
                else for (j = 0; j < 3; j++) {
                    const Vertex *p = v + i + j;
                    TVertex t = {0, 0, p->abgr, p->x, p->y, p->z};
                    pa[j] = t;
                }
                for (k = 0; k < 5 && np >= 3; k++) {
                    int no = 0;
                    float dd[9];
                    if (!(mask & (1 << k))) continue;
                    for (j = 0; j < np; j++) dd[j] = plane_d(k, a[j].x, a[j].y, a[j].z);
                    for (j = 0; j < np && no < 9; j++) {
                        int q = (j + 1) % np;
                        if (dd[j] >= 0) b[no++] = a[j];
                        if (no < 9 && ((dd[j] < 0 && dd[q] > 0) || (dd[j] > 0 && dd[q] < 0)))
                            clip_lerp(&b[no++], &a[j], &a[q], dd[j], dd[q]);
                    }
                    np = no;
                    { TVertex *t = a; a = b; b = t; }
                }
                if (np < 3) continue;
                if (g_nclip + 3 * (np - 2) > CLIP_VERTS) clip_flush(textured, sampled);
                for (k = 1; k + 1 < np; k++) {
                    clip_push(&a[0], textured); clip_push(&a[k], textured); clip_push(&a[k + 1], textured);
                }
            }
        }
        draw_run_any(w, src + (size_t)run * pvs, n - n % 3 - run, textured, sampled);
    }
    clip_flush(textured, sampled);
    prof_end(PROF_CLIP);
}

static void submit(const DrawItem *it, uint32_t first, uint32_t count, int textured, int sampled) {
    const WChunk *w = it->w;
    int vs = textured ? mesh_tvsize(w->tex_fmt) : mesh_vsize(w->fmt);
    const char *src;
    if (!count) return;
#ifdef PN_RENDER_BENCH
    wr_bench_chunk(w);
#endif
    src = (const char *)w->vbuf + (textured ? w->tex_offset : 0) + (size_t)first * vs;
    if (it->clip) draw_clipped(w, src, count, vs, it->side_depth, textured, sampled);
    else draw_run(w, src, count, textured, sampled);
}

/* ---- tree wind sway (docs/ART.md 5, sway.h) ----
 * PSP: unclipped cells blend the morph pairs on the GE. Desktop, and PSP cells that need the CPU clipper,
 * blend them on the CPU into this scratch (reset every frame; the PSP syncs the GE at frame end, so the
 * memory is free again by the next wr_draw). Cells that do not fit draw their trees at rest. */
#ifdef __PSP__
#define SWAY_SCRATCH_BYTES (64u << 10)
#else
#define SWAY_SCRATCH_BYTES (2u << 20)
#endif
static uint64_t g_sway_mem[SWAY_SCRATCH_BYTES / 8] __attribute__((aligned(64)));
static uint32_t g_sway_used;
/* Beyond this the sway is under a pixel or two; those cells draw their trees at rest within the plain
 * range (no extra draw). */
#define SWAY_DIST 55.0f
static int g_sway_off = -1;            /* PN_NO_SWAY=1 turns it off (A/B perf captures) */
static float g_sway_t;
static double g_sway_cpu;    /* PN_SWAY_PROF=N logs the CPU cost every N frames */
static int g_sway_prof, g_sway_frames;
static uint32_t g_sway_verts, g_sway_cpu_verts;

static void draw_sway(const DrawItem *it) {
    const WChunk *w = it->w;
    const WCell *c = it->cell;
    int vs = mesh_vsize(w->fmt);
    uint32_t n = c->n_sway, bytes = n * (uint32_t)vs;
    const char *pairs = (const char *)w->sway + (size_t)c->sway_first * 2 * vs;
    double t0 = g_sway_prof ? plat_time() : 0;   /* cost of the sway itself: clipping is not counted */
    float s = sway_cell_weight(g_sway_t, (c->bmin[0] + c->bmax[0]) * 0.5f, (c->bmin[2] + c->bmax[2]) * 0.5f);
    int hide = g_focus_on && focus_hits_box(c->bmin, c->bmax);   /* a canopy in the camera's way: CPU path */
    char *dst;
    g_sway_verts += n;
#ifdef __PSP__
    /* the GE blends: unclipped cells in one morph draw; clipped cells decode the pairs blended (in place of
     * the plain decode the clipper does anyway) and send their unclipped runs as morph draws */
    if (g_sway_prof) g_sway_cpu += plat_time() - t0;
    if (!it->clip && !hide) {
        r_draw_mesh_morph(pairs, (int)n, w->fmt, w->mo, w->ms, 0.5f + 0.5f * s);
        count_draw(n, 0, 0);
    } else {
        g_clip_pairs = 1;
        g_clip_sway = s;
        g_tree_hide = hide;
        draw_clipped(w, pairs, n, vs, it->side_depth, 0, 0);
        g_tree_hide = 0;
        g_clip_pairs = 0;
        g_sway_cpu_verts += n;
    }
    (void)bytes; (void)dst;
    return;
#endif
    if (g_sway_used + bytes > SWAY_SCRATCH_BYTES) {   /* out of scratch: at rest */
        submit(it, c->start, n, 0, 0);
        return;
    }
    dst = (char *)g_sway_mem + g_sway_used;
    g_sway_used += (bytes + 15) & ~15u;
    mesh_blend(w->fmt, dst, pairs, n, s);
    plat_cache_flush(dst, bytes);
    g_sway_cpu_verts += n;
    if (g_sway_prof) g_sway_cpu += plat_time() - t0;
    g_tree_hide = hide;
    if (it->clip || hide) draw_clipped(w, dst, n, vs, it->side_depth, 0, 0);
    else draw_run(w, dst, n, 0, 0);
    g_tree_hide = 0;
}

/* Only complete, unclipped spans can use the immutable PSP lists. */
static void submit_tex(const DrawItem *it, const WTexRun *run, uint32_t count, int runs, int sampled) {
#ifdef PN_RENDER_BENCH
    if (sampled && !it->clip && count <= R_DRAW_MAX_VERTICES) wr_bench_material_span(runs);
#endif
#ifdef __PSP__
    const WChunk *w = it->w;
    if (sampled && !it->clip && runs == 1 && w->tex_calls && run->call_index != UINT16_MAX) {
        count = r_draw_material_call((const char *)w->tex_calls + run->call_index * R_MATERIAL_CALL_BYTES,
                                     count, mesh_tvsize(w->tex_fmt), w->tex_fmt, w->mo, w->ms);
        if (count) prof_add(PC_TEX_CALLS, 1);
        count_draw(count, 1, sampled);
        return;
    }
#else
    (void)runs;
#endif
    submit(it, run->first, count, 1, sampled);
}

/* Draws every run of material `id` in visible-cell order; unsampled runs keep the same
 * material order at depth ties (review 3, finding 18), so sampling on/off submits identically. */
static void draw_material(unsigned id, unsigned words, int sampled) {
    const WTexRun *first = NULL;
    const DrawItem *prev = NULL;
    uint32_t count = 0;
    unsigned i, runs = 0;
    for (i = 0; i < words; i++) {
        uint32_t word = g_tex_batch.cells[id - 1][i];
        while (word) {
            DrawItem *it = &g_items[i * 32 + wr_batch_take(&word)];
            const WTexRun *run = &it->w->runs[it->tex_next];
            /* IDs are visited in order and the bucket guarantees a match. */
            while (run->material < id) run++;
            it->tex_next = run - it->w->runs + 1;
            if (first && prev->w == it->w && !prev->clip && !it->clip && wr_batch_merge(first, count, run)) {
                count += run->count;
                runs++;
                continue;
            }
            if (first) submit_tex(prev, first, count, runs, sampled);
            first = run;
            prev = it;
            count = run->count;
            runs = 1;
        }
    }
    if (first) submit_tex(prev, first, count, runs, sampled);
}

void wr_draw(ChunkCache *cc, const float eye[3], const float planes[6][4], float near_pad, int frame) {
    const DaylightState *light = daylight_state();
    int i, k, nvis = 0, nitems = 0, nnear = 0, have_lights = 0, have_windows = 0, have_bodies = 0;
    unsigned words;
    uint64_t available = g_app.cfg.textures ? R.materials : 0, visible = 0;
    uint64_t enabled = R.ad.textures ? available : 0;
    float far_m = wr_far_m(R.zone), near_m = wr_near_m(), glow_far = wr_glow_far_m(R.zone);
    prof_begin(PROF_CULL);
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &cc->slot[i];
        float d;
        if (!w->used || !w->vbuf) continue;
        if (lod_box_dist_xz(eye, w->bmin, w->bmax) > glow_far) continue;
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
        int near_view = w->lod_near && w->has_near, order[WC_CELLS], glow[WC_CELLS], no = 0, start = nitems;
        float cd[WC_CELLS];
        w->last_used = frame;
        for (k = 0; k < WC_CELLS; k++) {
            const WCell *c = &w->cell[k];
            float d;
            int j;
            int emissive = light->lights_on && (c->light_always + (near_view ? c->light_near : c->light_far));
            int windows = near_view && c->light_win && light->window_share > 0, pass;
            int body = light->lights_on && c->glow_body;   /* a lit landmark's far body: glow cells only */
            if (!wc_count(c, near_view) && !(near_view && c->tex_count) && !emissive && !windows && !body) continue;
            pass = lod_cell_pass(lod_box_dist_xz(eye, c->bmin, c->bmax), far_m, glow_far, emissive || body);
            if (!pass) continue;
            if (!mat_aabb_visible(planes, c->bmin, c->bmax)) continue;
            if (pass == 2) windows = 0;
            else body = 0;
            have_bodies |= body;
            have_lights |= emissive;
            have_windows |= windows;
            d = lod_box_dist(eye, c->bmin, c->bmax);
            for (j = no; j > 0 && cd[j - 1] > d; j--) { cd[j] = cd[j - 1]; order[j] = order[j - 1]; glow[j] = glow[j - 1]; }
            cd[j] = d;
            order[j] = k;
            glow[j] = pass == 2;
            no++;
        }
        for (k = 0; k < no; k++) {
            const WCell *c = &w->cell[order[k]];
            DrawItem *it = &g_items[nitems++];
            it->w = w;
            it->cell = c;
            it->near_view = near_view;
            it->glow_only = glow[k];
            it->tex_next = c->tex_first;
            it->tex_end = c->tex_first + (near_view && !glow[k] ? c->tex_count : 0);
            it->side_depth = side_depth(c);
            it->d = cd[k];
            it->clip = cell_needs_clip(planes, c, it->side_depth, near_pad);
        }
        if (nitems > start) nnear += near_view;
    }
    prof_end(PROF_CULL);
    prof_add(PC_CHUNKS_VIS, nvis);
    prof_add(PC_NEAR_CHUNKS, nnear);
    prof_add(PC_CELLS, nitems);
    g_planes = planes;
    g_near_pad = near_pad;
    g_tex_batch.used = 0;
    words = (nitems + 31) / 32;
    if (g_sway_off < 0) {
        const char *e = getenv("PN_NO_SWAY");
        g_sway_off = e && atoi(e) != 0;
        e = getenv("PN_SWAY_PROF");
        g_sway_prof = e ? atoi(e) : 0;
    }
    {   /* PN_SWAY_T=S: deterministic sway clock (S + frame / 60) for frame-pair captures */
        static int fixed = -1;
        static double t0;
        if (fixed < 0) { const char *e = getenv("PN_SWAY_T"); fixed = e != NULL; t0 = e ? atof(e) : 0; }
        g_sway_t = sway_clock(fixed ? t0 + frame / 60.0 : plat_time());
    }
    g_sway_used = 0;
    for (i = 0; i < nitems; i++) {
        const DrawItem *it = &g_items[i];
        uint32_t first = wc_first(it->cell, it->near_view), count = wc_count(it->cell, it->near_view);
        unsigned run;
        if (it->glow_only) continue;
        if (it->near_view && it->cell->n_sway && it->w->sway && !g_sway_off && it->d < SWAY_DIST) {
            draw_sway(it);
            first += it->cell->n_sway;
            count -= it->cell->n_sway;
        }
        submit(it, first, count, 0, 0);
        for (run = it->tex_next; run < it->tex_end; run++) {
            unsigned id = it->w->runs[run].material;
            visible |= wr_material_bit(id);
            wr_batch_add(&g_tex_batch, id, i, words);
        }
    }
    R.ad.textures_visible = (visible & available) != 0;
    if (g_tex_batch.used) {
        unsigned id, bound = 0;
        uint32_t current_light = light->world_light;
        for (id = 1; id <= PN_MATERIALS; id++) {
            uint64_t bit = wr_material_bit(id);
            unsigned want;
            uint32_t tint;
            if (!(g_tex_batch.used & bit)) continue;
            want = (enabled & bit) ? id : 0;
            if (want != bound) {
                r_material_bind(want);
                if (want) prof_add(PC_TEX_BINDS, 1);
                bound = want;
            }
            tint = want ? light->world_light : material_light(light->world_light, R.material_means[id - 1]);
            if (tint != current_light) {
                r_world_light(tint);
                current_light = tint;
            }
            draw_material(id, words, want != 0);
        }
        if (bound) r_material_bind(0);
        if (current_light != light->world_light) r_world_light(light->world_light);
    }
    if (have_bodies && glow_far > far_m) {
        /* Past the night fog a lit landmark keeps its far body under the glow: night-shaded like the rest of
         * the world (world_light), fogged over the same long ramp as the glow, so washes and dials sit on a
         * dark tower silhouette, not in the empty sky. Nothing else is drawn in these cells. The body is a far
         * stand-in (a footprint box can be wider than the lit model), so it writes no depth: nearer geometry
         * still hides it, but it never hides its own washes. */
        float gs, ge;
        lod_glow_fog(g_fog.end, glow_far, &gs, &ge);
        if (g_fog.on) r_fog(1, gs, ge, g_fog.colour);
        r_depth_write(0);
        for (i = 0; i < nitems; i++) {
            const DrawItem *it = &g_items[i];
            if (it->glow_only && it->cell->glow_body) submit(it, wc_body_first(it->cell), it->cell->glow_body, 0, 0);
        }
        r_depth_write(1);
        if (g_fog.on) r_fog(1, g_fog.start, g_fog.end, g_fog.colour);
    }
    if (have_lights || have_windows) {
        /* Night pass. Lit windows come first in each cell, sorted by the pipeline so that a prefix is a
         * believable subset: window_share trims it late at night. They glow a little dimmer at dusk. */
        int glow = (int)(light->window_glow * 255 + .5f), full = glow >= 255;
        uint32_t win_light = full ? UINT32_MAX : UINT32_C(0xff000000) | (uint32_t)glow * UINT32_C(0x010101);
        float share = light->window_share > 1 ? 1 : light->window_share;
        if (have_windows) {
            r_world_light(win_light);
            for (i = 0; i < nitems; i++) {
                const DrawItem *it = &g_items[i];
                const WCell *c = it->cell;
                uint32_t n = it->near_view && !it->glow_only ? wc_window_verts(c, share) : 0;
                if (n) submit(it, c->start + c->n_near + c->n_always + c->n_far, n, 0, 0);
            }
        }
        if (have_lights) {
            /* Lamps and floodlight washes add onto the lit surface below them (opaque washes showed as hard
             * wedges at dusk); fog fades them towards black, not towards the fog colour. At night they keep
             * full strength to the fog end and fade out past the glow distance (lod_glow_fog), so a lit
             * tower reads across the quad while the dark world behind it stays in the fog. */
            float gs = g_fog.start, ge = g_fog.end;
            if (glow_far > far_m) lod_glow_fog(g_fog.end, glow_far, &gs, &ge);
            r_world_light(UINT32_MAX);
            if (g_fog.on) r_fog(1, gs, ge, UINT32_C(0xff000000));
            r_blend_add(1);
            for (i = 0; i < nitems; i++) {
                const DrawItem *it = &g_items[i];
                const WCell *c = it->cell;
                uint32_t first = c->start + c->n_near + c->n_always + c->n_far + c->light_win;
                uint32_t count = c->light_always + (it->near_view ? c->light_near : c->light_far);
                submit(it, first + (it->near_view ? 0 : c->light_near), count, 0, 0);
            }
            r_blend_add(0);
            if (g_fog.on) r_fog(1, g_fog.start, g_fog.end, g_fog.colour);
        }
        r_world_light(light->world_light);
    }
    if (g_sway_prof > 0 && ++g_sway_frames >= g_sway_prof) {
        plat_log("sway: %.3f ms/frame CPU (GE morph submits + CPU blends, clipping excluded), %u verts/frame, %u CPU-blended",
                 g_sway_cpu * 1000.0 / g_sway_frames, g_sway_verts / g_sway_frames, g_sway_cpu_verts / g_sway_frames);
        g_sway_cpu = 0; g_sway_frames = 0; g_sway_verts = g_sway_cpu_verts = 0;
    }
    r_set_model(NULL);
}
