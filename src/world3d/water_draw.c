/* Water surface drawing (see water.h). Near the eye only: the zone's chunks already paint water flat on
 * the terrain, so this overlay fades out by DRAW_R and the paint carries on beyond it.
 *
 * Per frame, for each wet chunk piece in range: the full 8 m cells of its mask (two triangles each, on a
 * shared 17 x 17 corner grid) and its explicit triangles, at the body's surface + draw lift. Every vertex
 * gets a gentle ripple (a few cm of height and a moving light/dark shimmer; rivers add bands that drift
 * downstream) from a sine table, so the cost is a few multiply-adds per vertex. Colours: pools turquoise
 * (lit pools glow at night), ponds and lakes blue-green, rivers darker. Triangles near the camera are
 * clipped on the CPU (the PSP GE does not clip at the near plane). One static vertex buffer, one draw. */
#include "water.h"
#include "../platform/plat.h"
#include <math.h>
#include <string.h>

#define DRAW_R 40.0f         /* overlay range (m), faded out over the last FADE_M: the PSP CPU cost grows with */
#define FADE_M 12.0f         /* its area (PPSSPP: 0.84 ms at 64 m, 0.49 ms at 40 m over open river) */
#define SMALL_R 36.0f        /* pools, spas, fountains: the chunk paint shows them beyond this */
#define SMALL_FADE 10.0f
#define VERT_MAX 4800        /* output vertices per frame (1600 triangles) */
#define NEAR_MARGIN 0.3f
#define PIECES_MAX 8
#define TAB 256
#define VC_MAX 1024         /* shared-vertex cache per piece (larger pieces fall back to per-corner work) */

typedef struct { float x, y, z; float r, g, b, a; uint32_t abgr; unsigned oc; } CV;   /* oc: outside-plane bits */

static struct {
    Vertex out[VERT_MAX];
    int nout, tris, accept;
    float sin_tab[TAB + 1];
    int tab_ready;
    const float (*planes)[4];
    float eye[3], t, night;
    float wl[3];            /* world light multiplier (0..1 per channel) */
    CV corner_v[(WT_MASK_CELLS + 1) * (WT_MASK_CELLS + 1)];   /* mask-grid corners of the current piece */
    unsigned corner_stamp[(WT_MASK_CELLS + 1) * (WT_MASK_CELLS + 1)], stamp;
    CV vc[VC_MAX];          /* explicit-triangle vertices of the current piece, computed once on first use */
    unsigned vc_stamp[VC_MAX];
} D;

int wt_draw_stats(void) { return D.tris; }

static void next_stamp(void) {   /* one stamp for both caches; on wrap-around both are cleared */
    if (++D.stamp == 0) {
        memset(D.corner_stamp, 0, sizeof(D.corner_stamp));
        memset(D.vc_stamp, 0, sizeof(D.vc_stamp));
        D.stamp = 1;
    }
}

static float tsin(float ph) {   /* sin(ph) from the table, ph in radians (any sign) */
    float f = ph * (TAB / 6.2831853f) + TAB * 4096.0f;   /* positive for |ph| < 25000 rad: truncation = floor */
    int i = (int)f;
    float u = f - (float)i;
    i &= TAB - 1;
    return D.sin_tab[i] + (D.sin_tab[i + 1] - D.sin_tab[i]) * u;
}

static void base_rgb(const WaterBody *b, float *r, float *g, float *bl) {
    switch (b->kind) {
    case WK_POOL: case WK_SPA: *r = 70; *g = 196; *bl = 214; break;
    case WK_FOUNTAIN: *r = 92; *g = 172; *bl = 196; break;
    case WK_RIVER: case WK_STREAM: case WK_CANAL: *r = 46; *g = 86; *bl = 96; break;
    default: *r = 58; *g = 108; *bl = 124; break;
    }
}

/* Ripple height offset and shimmer (brightness factor) at (x,z). */
static void ripple(const WaterBody *b, float x, float z, float *dy, float *sh) {
    float t = D.t, h, s;
    int small = b->kind == WK_POOL || b->kind == WK_SPA || b->kind == WK_FOUNTAIN;
    float k = small ? 2.2f : 1.0f;      /* pools: shorter, quicker ripples */
    h = tsin(0.9f * k * x + 1.6f * t) + tsin(0.7f * k * z - 1.2f * t + 0.3f * x);
    s = 0.07f * tsin(0.31f * k * x + 0.17f * k * z + 0.8f * t) + 0.05f * tsin(-0.13f * k * x + 0.37f * k * z + 1.1f * t);
    if (b->flags & WF_FLOW) {           /* bands drifting downstream */
        float p = b->flow[0] * x + b->flow[1] * z;
        s += 0.07f * tsin(0.22f * p - 1.3f * t) + 0.03f * tsin(0.5f * p - 2.1f * t + 0.4f * (b->flow[1] * x - b->flow[0] * z));
    }
    *dy = h * (small ? 0.008f : 0.018f);
    *sh = 1.0f + s;
}

/* Far from the eye the swell is invisible: shimmer only (half the table lookups). */
static void ripple_far(const WaterBody *b, float x, float z, float *dy, float *sh) {
    float s = 0.07f * tsin(0.31f * x + 0.17f * z + 0.8f * D.t);
    if (b->flags & WF_FLOW) s += 0.07f * tsin(0.22f * (b->flow[0] * x + b->flow[1] * z) - 1.3f * D.t);
    *dy = 0;
    *sh = 1.0f + s;
}

#define NEAR_RIPPLE_M 25.0f

static float plane_d(int k, const CV *v) {
    const float *pl = D.planes[k];
    return pl[0] * v->x + pl[1] * v->y + pl[2] * v->z + pl[3] - (k == 4 ? NEAR_MARGIN : 0);
}

static uint32_t pack(const CV *v) {
    int r = (int)(v->r + .5f), g = (int)(v->g + .5f), b = (int)(v->b + .5f), a = (int)(v->a + .5f);
    r = r < 0 ? 0 : r > 255 ? 255 : r;
    g = g < 0 ? 0 : g > 255 ? 255 : g;
    b = b < 0 ? 0 : b > 255 ? 255 : b;
    a = a < 0 ? 0 : a > 255 ? 255 : a;
    return (uint32_t)a << 24 | (uint32_t)b << 16 | (uint32_t)g << 8 | (uint32_t)r;
}

static void emit_v(const CV *v) {   /* a shared vertex: colour packed once in make_cv */
    Vertex *o = &D.out[D.nout++];
    o->abgr = v->abgr;
    o->x = v->x; o->y = v->y; o->z = v->z;
}

static void emit_clipped(const CV *v) {
    Vertex *o = &D.out[D.nout++];
    o->abgr = pack(v);
    o->x = v->x; o->y = v->y; o->z = v->z;
}

/* Triangle, clipped against the near plane (with margin) and the four side planes unless accepted. */
static void tri(const CV *a, const CV *b, const CV *c) {
    CV pa[9], pb[9], *in = pa, *out = pb;
    int n = 3, k, j;
    if (D.nout + 3 > VERT_MAX) return;
    if (D.accept || !(a->oc | b->oc | c->oc)) {   /* wholly inside (most of them): no clipping */
        emit_v(a); emit_v(b); emit_v(c); D.tris++;
        return;
    }
    if (a->oc & b->oc & c->oc) return;               /* wholly outside one plane */
    pa[0] = *a; pa[1] = *b; pa[2] = *c;
    for (k = 0; k < 5 && n >= 3; k++) {
        float d[9];
        int m = 0, inside = 0, pl = k == 0 ? 4 : k - 1;
        for (j = 0; j < n; j++) inside += (d[j] = plane_d(pl, &in[j])) >= 0;
        if (inside == n) continue;
        if (!inside) return;
        for (j = 0; j < n && m < 8; j++) {
            int q = (j + 1) % n;
            if (d[j] >= 0) out[m++] = in[j];
            if ((d[j] < 0) != (d[q] < 0) && m < 9) {
                float u = d[j] / (d[j] - d[q]);
                CV *o = &out[m++];
                o->x = in[j].x + (in[q].x - in[j].x) * u;
                o->y = in[j].y + (in[q].y - in[j].y) * u;
                o->z = in[j].z + (in[q].z - in[j].z) * u;
                o->r = in[j].r + (in[q].r - in[j].r) * u;
                o->g = in[j].g + (in[q].g - in[j].g) * u;
                o->b = in[j].b + (in[q].b - in[j].b) * u;
                o->a = in[j].a + (in[q].a - in[j].a) * u;
            }
        }
        n = m;
        { CV *t = in; in = out; out = t; }
    }
    if (n < 3 || D.nout + 3 * (n - 2) > VERT_MAX) return;
    for (j = 1; j + 1 < n; j++) { emit_clipped(&in[0]); emit_clipped(&in[j]); emit_clipped(&in[j + 1]); D.tris++; }
}

typedef struct { float r, g, b, a, y0, range, fade; const WaterBody *body; } PieceLook;

static void make_cv(const PieceLook *L, float x, float z, float dy, float sh, CV *v) {
    float dx = x - D.eye[0], dz = z - D.eye[2], d = sqrtf(dx * dx + dz * dz), f = (L->range - d) * L->fade;
    f = f < 0 ? 0 : f > 1 ? 1 : f;
    v->x = x; v->y = wt_lift_surface(x, z, L->y0) + dy; v->z = z;   /* never under the chunk's water paint */
    v->r = L->r * sh; v->g = L->g * sh; v->b = L->b * sh;
    v->a = L->a * f;
    v->abgr = pack(v);
    v->oc = 0;
    if (!D.accept) {   /* an accepted cell or piece lies wholly inside, so its corners do too */
        int k;
        for (k = 0; k < 5; k++) v->oc |= (unsigned)(plane_d(k, v) < 0) << k;
    }
}

/* Mask-grid corner (i, j) of the current piece: ripple, fade and bank lift once per corner, shared by up
 * to four cells. */
static const CV *corner(const PieceLook *L, int G, int i, int j, float x, float z) {
    int k = j * G + i;
    CV *v = &D.corner_v[k];
    if (D.corner_stamp[k] != D.stamp) {
        float dx = x - D.eye[0], dz = z - D.eye[2], dy, sh;
        if (dx * dx + dz * dz < NEAR_RIPPLE_M * NEAR_RIPPLE_M) ripple(L->body, x, z, &dy, &sh);
        else ripple_far(L->body, x, z, &dy, &sh);
        make_cv(L, x, z, dy, sh, v);
        D.corner_stamp[k] = D.stamp;
    }
    return v;
}

static int sphere_state(float x, float y, float z, float r) {   /* -1 outside, 1 inside (no clipping), 0 crossing */
    int k, all = 1;
    for (k = 0; k < 6; k++) {
        const float *pl = D.planes[k];
        float d = pl[0] * x + pl[1] * y + pl[2] * z + pl[3];
        if (d < -r) return -1;
        if (k < 5 && d - (k == 4 ? NEAR_MARGIN : 0) < r) all = 0;
    }
    return all;
}

static void draw_piece(const WaterPiece *p, float cs, int cx, int cz) {
    const WaterBody *b = wt_body(p->body);
    PieceLook L;
    float cell = cs / WT_MASK_CELLS, x0 = cx * cs, z0 = cz * cs;
    int i, j, k, st;
    if (!b || (b->flags & WF_NODRAW) || !wt_body_wet(p->body)) return;
    L.body = b;
    L.y0 = b->surface + b->draw_dy;
    base_rgb(b, &L.r, &L.g, &L.b);
    if ((b->flags & WF_LIT) && D.night > 0) {   /* lit pool tiles: the water glows turquoise */
        float n = D.night;
        L.r = L.r * (1 - n) + 40 * n; L.g = L.g * (1 - n) + 214 * n; L.b = L.b * (1 - n) + 226 * n;
        L.r *= D.wl[0] + (1 - D.wl[0]) * n; L.g *= D.wl[1] + (1 - D.wl[1]) * n; L.b *= D.wl[2] + (1 - D.wl[2]) * n;
    } else {
        L.r *= D.wl[0]; L.g *= D.wl[1]; L.b *= D.wl[2];
    }
    L.a = b->kind == WK_POOL || b->kind == WK_SPA ? 196 : b->kind == WK_FOUNTAIN ? 170 : 214;
    {
        int small = b->kind == WK_POOL || b->kind == WK_SPA || b->kind == WK_FOUNTAIN;
        L.range = small ? SMALL_R : DRAW_R;
        L.fade = 1.0f / (small ? SMALL_FADE : FADE_M);
    }
    {   /* cull / accept by the piece's footprint within the chunk */
        float px0 = fmaxf(p->x0, x0), px1 = fminf(p->x1, x0 + cs), pz0 = fmaxf(p->z0, z0), pz1 = fminf(p->z1, z0 + cs);
        float mx = (px0 + px1) * 0.5f, mz = (pz0 + pz1) * 0.5f;
        float r = sqrtf((px1 - px0) * (px1 - px0) + (pz1 - pz0) * (pz1 - pz0)) * 0.5f + 0.2f;
        float dx = mx - D.eye[0], dz = mz - D.eye[2];
        if (px1 < px0 || pz1 < pz0) return;
        if (sqrtf(dx * dx + dz * dz) - r > L.range) return;
        st = sphere_state(mx, L.y0, mz, r);
        if (st < 0) return;
        D.accept = st > 0;
    }
    if (p->mask) {
        const int G = WT_MASK_CELLS + 1;
        int have = 0;
        for (i = 0; i < WT_MASK_CELLS; i++) have |= p->mask[i];
        if (have) {
            int piece_accept = D.accept;
            /* corners are shared by up to four cells: each one's ripple is computed once, on first use */
            next_stamp();
            for (j = 0; j < WT_MASK_CELLS; j++) {
                unsigned row = p->mask[j];
                if (!row) continue;
                for (i = 0; i < WT_MASK_CELLS; i++) {
                    const CV *v[4];
                    float cxm = x0 + (i + 0.5f) * cell, czm = z0 + (j + 0.5f) * cell, ccx = cxm - D.eye[0], ccz = czm - D.eye[2];
                    int cs_;
                    if (!(row >> i & 1)) continue;
                    if (ccx * ccx + ccz * ccz > (L.range + cell) * (L.range + cell)) continue;
                    if (piece_accept) D.accept = 1;
                    else {   /* off screen: skip before any ripple work; wholly on screen: no clipping */
                        cs_ = sphere_state(cxm, L.y0, czm, cell * 0.75f);
                        if (cs_ < 0) continue;
                        D.accept = cs_ > 0;
                    }
                    v[0] = corner(&L, G, i, j, x0 + i * cell, z0 + j * cell);
                    v[1] = corner(&L, G, i + 1, j, x0 + (i + 1) * cell, z0 + j * cell);
                    v[2] = corner(&L, G, i + 1, j + 1, x0 + (i + 1) * cell, z0 + (j + 1) * cell);
                    v[3] = corner(&L, G, i, j + 1, x0 + i * cell, z0 + (j + 1) * cell);
                    if (v[0]->a + v[1]->a + v[2]->a + v[3]->a <= 0) continue;
                    tri(v[0], v[1], v[2]);
                    tri(v[0], v[2], v[3]);
                }
            }
            D.accept = piece_accept;
        }
    }
    if (p->ntris > 0) {
        /* a triangulated polygon shares each vertex between ~3 triangles: ripple, fade and bank lift are
         * done once per vertex (stamped cache). Triangles are culled in file-order runs of WT_TBLK (the tool
         * writes them grid by grid, so a run is compact), then one by one only in runs that cross an edge. */
        int cache = p->nverts <= VC_MAX, blk, nblk = (p->ntris + WT_TBLK - 1) / WT_TBLK, piece_accept = D.accept;
        if (cache) next_stamp();
        for (blk = 0; blk < nblk; blk++) {
            const float *bb = p->tblk[blk];
            float mx = (bb[0] + bb[2]) * 0.5f, mz = (bb[1] + bb[3]) * 0.5f, ex = bb[2] - bb[0], ez = bb[3] - bb[1];
            float r = sqrtf(ex * ex + ez * ez) * 0.5f + 0.2f, dx = mx - D.eye[0], dz = mz - D.eye[2], dc = sqrtf(dx * dx + dz * dz);
            int in_range, kend = (blk + 1) * WT_TBLK * 3 < p->ntris * 3 ? (blk + 1) * WT_TBLK * 3 : p->ntris * 3;
            if (dc - r >= L.range) continue;
            in_range = dc + r < L.range;
            if (piece_accept) D.accept = 1;
            else {
                int st = sphere_state(mx, L.y0, mz, r);
                if (st < 0) continue;
                D.accept = st > 0;
            }
            for (k = blk * WT_TBLK * 3; k < kend; k += 3) {
                const CV *v[3];
                CV tmp[3];
                float px[3], pz[3];
                int q, side = 0;
                for (q = 0; q < 3; q++) {
                    int vi = p->tris[k + q];
                    px[q] = p->vert_xz[2 * vi] * 0.125f; pz[q] = p->vert_xz[2 * vi + 1] * 0.125f;
                }
                if (!in_range) {   /* wholly beyond the fade range: alpha 0 everywhere, skip before any vertex work */
                    float r2 = L.range * L.range, ax = px[0] - D.eye[0], az = pz[0] - D.eye[2], bx = px[1] - D.eye[0],
                          bz = pz[1] - D.eye[2], cx_ = px[2] - D.eye[0], cz_ = pz[2] - D.eye[2];
                    if (ax * ax + az * az >= r2 && bx * bx + bz * bz >= r2 && cx_ * cx_ + cz_ * cz_ >= r2) continue;
                }
                if (!D.accept)
                    for (q = 0; q < 4 && !side; q++) {
                        const float *pl = D.planes[q];
                        side = pl[0] * px[0] + pl[1] * L.y0 + pl[2] * pz[0] + pl[3] < -0.3f &&
                               pl[0] * px[1] + pl[1] * L.y0 + pl[2] * pz[1] + pl[3] < -0.3f &&
                               pl[0] * px[2] + pl[1] * L.y0 + pl[2] * pz[2] + pl[3] < -0.3f;
                    }
                if (side) continue;
                for (q = 0; q < 3; q++) {
                    int vi = p->tris[k + q];
                    CV *c = cache ? &D.vc[vi] : &tmp[q];
                    if (!cache || D.vc_stamp[vi] != D.stamp) {
                        float ddx = px[q] - D.eye[0], ddz = pz[q] - D.eye[2], dy, sh;
                        if (ddx * ddx + ddz * ddz < NEAR_RIPPLE_M * NEAR_RIPPLE_M) ripple(b, px[q], pz[q], &dy, &sh);
                        else ripple_far(b, px[q], pz[q], &dy, &sh);
                        make_cv(&L, px[q], pz[q], dy, sh, c);
                        if (cache) D.vc_stamp[vi] = D.stamp;
                    }
                    v[q] = c;
                }
                if (v[0]->a + v[1]->a + v[2]->a <= 0) continue;
                tri(v[0], v[1], v[2]);
            }
        }
        D.accept = piece_accept;
    }
}

void wt_draw(const float eye[3], const float planes[6][4], float t, float night, uint32_t world_light) {
    float cs = wt_chunk_size();
    int cx0, cx1, cz0, cz1, cx, cz;
    D.nout = D.tris = 0;
    if (!wt_loaded() || !(cs > 0)) return;
    if (!D.tab_ready) {
        int i;
        for (i = 0; i <= TAB; i++) D.sin_tab[i] = sinf(i * (6.2831853f / TAB));
        D.tab_ready = 1;
    }
    D.planes = planes;
    memcpy(D.eye, eye, sizeof(D.eye));
    D.t = fmodf(t, 1000.0f);
    D.night = night < 0 ? 0 : night > 1 ? 1 : night;
    D.wl[0] = (world_light & 0xff) / 255.0f;
    D.wl[1] = (world_light >> 8 & 0xff) / 255.0f;
    D.wl[2] = (world_light >> 16 & 0xff) / 255.0f;
    cx0 = (int)floorf((eye[0] - DRAW_R) / cs); cx1 = (int)floorf((eye[0] + DRAW_R) / cs);
    cz0 = (int)floorf((eye[2] - DRAW_R) / cs); cz1 = (int)floorf((eye[2] + DRAW_R) / cs);
    for (cz = cz0; cz <= cz1; cz++)
        for (cx = cx0; cx <= cx1; cx++) {
            WaterPiece pc[PIECES_MAX];
            int n = wt_chunk_pieces(cx, cz, pc, PIECES_MAX), i;
            for (i = 0; i < n; i++) draw_piece(&pc[i], cs, cx, cz);
        }
    if (!D.nout) return;
    r_set_model(NULL);
    r_world_light(UINT32_MAX);          /* colours are lit above (lit pools glow at night) */
    r_blend(1);
    r_depth_write(0);                   /* translucent: what is under the surface still shows */
    r_draw_tris(D.out, D.nout, 0);
    r_depth_write(1);
    r_blend(0);
    r_world_light(world_light);
}

int wt_underwater(const float eye[3], uint32_t *fog_abgr, float *fog_start, float *fog_end) {
    PWater w;
    if (!wt_query(eye[0], eye[2], &w) || eye[1] > w.surface - 0.05f) return 0;
    if (w.kind == WK_POOL || w.kind == WK_SPA || w.kind == WK_FOUNTAIN) {
        *fog_abgr = 0xff000000u | (uint32_t)168 << 16 | (uint32_t)150 << 8 | 52;
        *fog_start = 0.5f; *fog_end = 14.0f;
    } else {
        *fog_abgr = 0xff000000u | (uint32_t)74 << 16 | (uint32_t)84 << 8 | 34;
        *fog_start = 0.0f; *fog_end = 7.0f;
    }
    return 1;
}
