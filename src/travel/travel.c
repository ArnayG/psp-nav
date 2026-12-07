/* Travel picker + plane flight cutscene. See travel.h.
 *
 * World units for the flight: 1 unit = 0.1 degree of latitude (~11 km). The map is projected
 * equirectangularly around the file's lon0/lat0 (x east, z south, y up), the route is a great circle
 * (slerp in lat/lon, then projected, so it curves on the flat map like a real flight path).
 *
 * PSP notes: the GE does not reliably clip triangles at the near plane or far outside the guard band,
 * so map cells near the camera are clipped on the CPU against the near and side planes (same idea as
 * draw_nearclipped in world.c); far cells are drawn in place from the cached arrays (R_PERSIST). */
#include "travel.h"
#include "tmath.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../core/mat.h"
#include "../ui/ui.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define D2R 0.01745329252f
#define S_DEG 10.0f                 /* units per degree of latitude */
#define CRUISE_Y 2.4f               /* cruise altitude (cartoon scale) */
#define X_DEG 8.0f                  /* horizontal units per degree of longitude */
#define WORLD_WIDTH (360.0f * X_DEG)
#define WM_HEADER_SIZE 24
#define WM_MAX_SIZE 300000
#define NEAR_CLIP_R 34.0f           /* cells closer than this are CPU-clipped */
#define ZNEAR 0.1f
#define ZFAR 230.0f
#define FOG_START 70.0f
#define FOG_END 200.0f
#define TMPV_MAX 6144                /* transient vertices per flush (multiple of 6) */
#define NCLOUD 90
#define FADE_S 0.6f
#define END_HOLD_S 0.5f             /* rollout after touchdown before the fade */

#define COL_OCEAN   RGB(48, 98, 160)
#define COL_HAZE    RGB(196, 218, 238)
#define COL_SKY_TOP RGB(64, 124, 206)

/* ------------------------------------------------------------------ labels
 * (the START > Travel picker itself lives in src/ui/picker.c) */
static const char *state_abbrev(const char *s) {
    static const char *T[] = {
        "Alabama", "AL", "Alaska", "AK", "Arizona", "AZ", "Arkansas", "AR", "California", "CA", "Colorado", "CO",
        "Connecticut", "CT", "Delaware", "DE", "Florida", "FL", "Georgia", "GA", "Hawaii", "HI", "Idaho", "ID",
        "Illinois", "IL", "Indiana", "IN", "Iowa", "IA", "Kansas", "KS", "Kentucky", "KY", "Louisiana", "LA",
        "Maine", "ME", "Maryland", "MD", "Massachusetts", "MA", "Michigan", "MI", "Minnesota", "MN",
        "Mississippi", "MS", "Missouri", "MO", "Montana", "MT", "Nebraska", "NE", "Nevada", "NV",
        "New Hampshire", "NH", "New Jersey", "NJ", "New Mexico", "NM", "New York", "NY", "North Carolina", "NC",
        "North Dakota", "ND", "Ohio", "OH", "Oklahoma", "OK", "Oregon", "OR", "Pennsylvania", "PA",
        "Rhode Island", "RI", "South Carolina", "SC", "South Dakota", "SD", "Tennessee", "TN", "Texas", "TX",
        "Utah", "UT", "Vermont", "VT", "Virginia", "VA", "Washington", "WA", "West Virginia", "WV",
        "Wisconsin", "WI", "Wyoming", "WY"};
    unsigned i;
    for (i = 0; i < sizeof(T) / sizeof(T[0]); i += 2) if (!strcmp(s, T[i])) return T[i + 1];
    return NULL;
}

void travel_label(int index, char *buf, int n) {
    const Destination *dest = travel_destination(index);
    char name[64], *c;
    size_t l;
    if (!dest) { if (n > 0) buf[0] = 0; return; }
    snprintf(name, sizeof(name), "%s", dest->name);
    l = strlen(name);
    if (l > 7 && !strcmp(name + l - 7, " Campus")) name[l - 7] = 0;
    c = strstr(name, ", ");
    if (c && state_abbrev(c + 2)) snprintf(c + 2, sizeof(name) - (size_t)(c + 2 - name), "%s", state_abbrev(c + 2));
    if (dest->airport[0] && n > 4 + (int)strlen(dest->airport))
        snprintf(buf, n, "%.*s (%s)", n - 4 - (int)strlen(dest->airport), name, dest->airport);
    else snprintf(buf, n, "%s", name);
}

/* ------------------------------------------------------------------ world map */
typedef struct { float bmin[3], bmax[3]; int t0, nt, l0, nl; } WCell;
static struct {
    int nx, nz, west, south, version, wraps;
    float lon0, lat0, q;
    double xmin, ymin, xmax, ymax;
    Vertex *tv, *lv;
    WCell *cell;
} WM;

static void proj(double lat, double lon, float *x, float *z) {
    *x = (float)((lon - WM.lon0) * X_DEG);
    *z = (float)(-(lat - WM.lat0) * S_DEG);
}

static int grid_index(double value, int start, int count) {
    int i = (int)floor((value - start) / 2);
    return i < 0 ? 0 : i >= count ? count - 1 : i;
}

static int cell_of(double lat, double lon) {
    return grid_index(lat, WM.south, WM.nz) * WM.nx + grid_index(lon, WM.west, WM.nx);
}

static uint32_t land_col(int kind, double lat, double lon) {
    if (kind == 2) return RGB(176, 180, 166);
    if (kind == 3) return RGB(72, 132, 198);
    {   /* US land: greener north-east, tan south-west */
        float f = (float)((lat - 25.0) / 24.0 * 0.6 + (lon + 125.0) / 58.0 * 0.6);
        int r, g, b;
        f = f < 0 ? 0 : f > 1 ? 1 : f;
        r = (int)(228 + (160 - 228) * f); g = (int)(208 + (198 - 208) * f); b = (int)(150 + (122 - 150) * f);
        return RGB(r, g, b);
    }
}
static uint32_t line_col(int kind) {
    if (kind == 4) return RGB(236, 244, 252);
    if (kind == 6) return RGB(160, 30, 30);
    return RGB(128, 108, 84);
}
static void setv(Vertex *v, float x, float y, float z, uint32_t c) { v->x = x; v->y = y; v->z = z; v->abgr = c; }

/* pass 0: count per cell; pass 1: write */
static int wm_walk(const uint8_t *buf, size_t size, int pass) {
    uint16_t nl = 0;
    size_t off = WM_HEADER_SIZE;
    int li, ci;
    if (buf) memcpy(&nl, buf + 6, 2);
    for (ci = 0; ci < WM.nx * WM.nz; ci++) {   /* ocean quad under every cell */
        WCell *c = &WM.cell[ci];
        if (pass == 0) c->nt += 6;
        else {
            double la = WM.south + (ci / WM.nx) * 2, lo = WM.west + (ci % WM.nx) * 2;
            float x0, z0, x1, z1;
            Vertex *v = &WM.tv[c->t0];
            proj(fmax(la, WM.ymin), fmax(lo, WM.xmin), &x0, &z0);
            proj(fmin(la + 2, WM.ymax), fmin(lo + 2, WM.xmax), &x1, &z1);
            setv(&v[0], x0, 0, z0, COL_OCEAN); setv(&v[1], x1, 0, z0, COL_OCEAN); setv(&v[2], x1, 0, z1, COL_OCEAN);
            setv(&v[3], x0, 0, z0, COL_OCEAN); setv(&v[4], x1, 0, z1, COL_OCEAN); setv(&v[5], x0, 0, z1, COL_OCEAN);
            c->nt = 6;
        }
    }
    for (li = 0; li < nl; li++) {
        uint8_t kind, geom;
        uint16_t np;
        uint32_t bs;
        size_t p, end;
        int pi;
        if (size - off < 8) return -1;
        kind = buf[off];
        geom = buf[off + 1];
        if (geom != 2 && geom != 3) return -1;
        memcpy(&np, buf + off + 2, 2);
        memcpy(&bs, buf + off + 4, 4);
        p = off + 8;
        if (bs > size - p || (bs & 1)) return -1;
        end = p + bs;
        for (pi = 0; pi < np; pi++) {
            uint16_t cnt;
            const int16_t *xy;
            int k;
            if (end - p < 2) return -1;
            memcpy(&cnt, buf + p, 2);
            xy = (const int16_t *)(buf + p + 2);   /* 2-byte aligned: the buffer is 16-byte aligned, offsets even */
            p += 2 + (size_t)cnt * 4;
            if (p > end || (geom == 3 ? cnt < 3 || cnt % 3 : cnt < 2)) return -1;
#define LON(i) (WM.lon0 + xy[2 * (i)] * WM.q)
#define LAT(i) (WM.lat0 + xy[2 * (i) + 1] * WM.q)
            if (pass == 0) {
                for (k = 0; k < cnt; k++)
                    if (LON(k) < WM.xmin - WM.q || LON(k) > WM.xmax + WM.q ||
                        LAT(k) < WM.ymin - WM.q || LAT(k) > WM.ymax + WM.q) return -1;
            }
            if (geom == 3) {
                for (k = 0; k + 2 < cnt; k += 3) {
                    double cla = (LAT(k) + LAT(k + 1) + LAT(k + 2)) / 3, clo = (LON(k) + LON(k + 1) + LON(k + 2)) / 3;
                    WCell *c = &WM.cell[cell_of(cla, clo)];
                    int j;
                    if (pass == 0) { c->nt += 3; continue; }
                    for (j = 0; j < 3; j++) {
                        float x, z;
                        proj(LAT(k + j), LON(k + j), &x, &z);
                        setv(&WM.tv[c->t0 + c->nt++], x, 0, z, land_col(kind, LAT(k + j), LON(k + j)));
                    }
                }
            } else if (geom == 2) {
                for (k = 0; k + 1 < cnt; k++) {
                    WCell *c = &WM.cell[cell_of((LAT(k) + LAT(k + 1)) / 2, (LON(k) + LON(k + 1)) / 2)];
                    float x, z;
                    if (pass == 0) { c->nl += 2; continue; }
                    proj(LAT(k), LON(k), &x, &z);
                    setv(&WM.lv[c->l0 + c->nl++], x, 0.02f, z, line_col(kind));
                    proj(LAT(k + 1), LON(k + 1), &x, &z);
                    setv(&WM.lv[c->l0 + c->nl++], x, 0.02f, z, line_col(kind));
                }
            }
#undef LON
#undef LAT
        }
        if (p != end) return -1;
        off = end;
    }
    return !buf || off == size ? 0 : -1;
}

static void wm_free(void) {
    if (WM.tv) plat_free_aligned(WM.tv);
    if (WM.lv) plat_free_aligned(WM.lv);
    free(WM.cell);
    memset(&WM, 0, sizeof(WM));
}

static int wm_decode(const uint8_t *buf, size_t size) {
    int i, t = 0, l = 0;
    uint16_t version = 2;
    uint32_t span = 180 | (90u << 16);
    if (buf) {
        if (size < WM_HEADER_SIZE || size > WM_MAX_SIZE || memcmp(buf, "PNWM", 4)) return -1;
        memcpy(&version, buf + 4, 2);
        memcpy(&WM.lon0, buf + 8, 4);
        memcpy(&WM.lat0, buf + 12, 4);
        memcpy(&WM.q, buf + 16, 4);
        memcpy(&span, buf + 20, 4);
        if (!isfinite(WM.lon0) || !isfinite(WM.lat0) || !(WM.q > 0 && WM.q <= 1)) return -1;
    }
    WM.version = version;
    if (version == 1 && span == 0) {
        WM.xmin = -127.5; WM.xmax = -65;
        WM.ymin = 23; WM.ymax = 50.5;
    } else if (version == 2) {
        WM.xmin = WM.lon0 - (span & 0xffff); WM.xmax = WM.lon0 + (span & 0xffff);
        WM.ymin = WM.lat0 - (span >> 16); WM.ymax = WM.lat0 + (span >> 16);
    } else return -1;
    if (WM.xmin < -180 || WM.xmax > 180 || WM.xmin >= WM.xmax ||
        WM.ymin < -90 || WM.ymax > 90 || WM.ymin >= WM.ymax) return -1;
    WM.wraps = WM.xmin == -180 && WM.xmax == 180;
    WM.west = 2 * (int)floor(WM.xmin / 2);
    WM.south = 2 * (int)floor(WM.ymin / 2);
    WM.nx = (int)ceil((WM.xmax - WM.west) / 2);
    WM.nz = (int)ceil((WM.ymax - WM.south) / 2);
    WM.cell = calloc((size_t)WM.nx * WM.nz, sizeof(*WM.cell));
    if (!WM.cell || wm_walk(buf, size, 0) != 0) return -1;
    for (i = 0; i < WM.nx * WM.nz; i++) {
        WCell *c = &WM.cell[i];
        c->t0 = t; t += c->nt; c->nt = 0;
        c->l0 = l; l += c->nl; c->nl = 0;
    }
    WM.tv = plat_alloc_aligned((size_t)t * sizeof(Vertex));
    if (l) WM.lv = plat_alloc_aligned((size_t)l * sizeof(Vertex));
    if (!WM.tv || (l && !WM.lv) || wm_walk(buf, size, 1) != 0) return -1;
    for (i = 0; i < WM.nx * WM.nz; i++) {
        WCell *c = &WM.cell[i];
        int k;
        c->bmin[0] = c->bmin[2] = 1e9f; c->bmax[0] = c->bmax[2] = -1e9f;
        c->bmin[1] = 0; c->bmax[1] = 0.05f;
        for (k = 0; k < c->nt + c->nl; k++) {
            const Vertex *v = k < c->nt ? &WM.tv[c->t0 + k] : &WM.lv[c->l0 + k - c->nt];
            if (v->x < c->bmin[0]) c->bmin[0] = v->x;
            if (v->x > c->bmax[0]) c->bmax[0] = v->x;
            if (v->z < c->bmin[2]) c->bmin[2] = v->z;
            if (v->z > c->bmax[2]) c->bmax[2] = v->z;
        }
    }
    plat_cache_flush(WM.tv, (size_t)t * sizeof(Vertex));
    if (l) plat_cache_flush(WM.lv, (size_t)l * sizeof(Vertex));
    plat_log("travel: world map %d tri verts, %d line verts (%.0f KB)", t, l, (t + l) * 16 / 1024.0);
    return 0;
}

static int wm_load(void) {
    size_t size;
    uint8_t *buf;
    int result = -1;
    wm_free();
    buf = plat_load_file(app_path("world/world.bin"), &size);
    if (!buf) buf = plat_load_file(app_path("world/conus.bin"), &size);
    if (buf) {
        result = wm_decode(buf, size);
        plat_free_aligned(buf);
    }
    if (result == 0) return 0;
    plat_log("travel: world map missing or invalid, flying over the ocean");
    wm_free();
    return wm_decode(NULL, 0);
}

/* ------------------------------------------------------------------ plane model */
#define PMAX 900
static Vertex g_pv[PMAX];       /* model-space positions, shaded colours (rewritten per frame) */
static uint32_t g_pbase[PMAX / 3];
static float g_pn[PMAX / 3][3]; /* face normals (model space) */
static int g_npv;

static void ptri(const float *a, const float *b, const float *c, const float *centre, uint32_t col) {
    float e1[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]}, e2[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]};
    float n[3] = {e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]};
    float l = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]), m[3];
    int t = g_npv / 3;
    if (g_npv + 3 > PMAX || l < 1e-9f) return;
    n[0] /= l; n[1] /= l; n[2] /= l;
    m[0] = (a[0] + b[0] + c[0]) / 3 - centre[0];
    m[1] = (a[1] + b[1] + c[1]) / 3 - centre[1];
    m[2] = (a[2] + b[2] + c[2]) / 3 - centre[2];
    if (n[0] * m[0] + n[1] * m[1] + n[2] * m[2] < 0) { n[0] = -n[0]; n[1] = -n[1]; n[2] = -n[2]; }   /* face outward */
    memcpy(g_pn[t], n, sizeof(n));
    g_pbase[t] = col;
    setv(&g_pv[g_npv++], a[0], a[1], a[2], col);
    setv(&g_pv[g_npv++], b[0], b[1], b[2], col);
    setv(&g_pv[g_npv++], c[0], c[1], c[2], col);
}
static void pquad(const float *a, const float *b, const float *c, const float *d, const float *centre, uint32_t col) {
    ptri(a, b, c, centre, col);
    ptri(a, c, d, centre, col);
}

/* tube along z: rings (z, r, y) with n sides; colfn picks a colour per face */
typedef uint32_t (*FaceCol)(int seg, int side);
static void tube(float cx, const float (*ring)[3], int nring, int sides, FaceCol fc) {
    int i, k;
    for (i = 0; i + 1 < nring; i++)
        for (k = 0; k < sides; k++) {
            float a0 = 6.2831853f * k / sides, a1 = 6.2831853f * (k + 1) / sides, p[4][3];
            float centre[3] = {cx, (ring[i][2] + ring[i + 1][2]) / 2, (ring[i][0] + ring[i + 1][0]) / 2};
            p[0][0] = cx + ring[i][1] * sinf(a0); p[0][1] = ring[i][2] + ring[i][1] * cosf(a0); p[0][2] = ring[i][0];
            p[1][0] = cx + ring[i][1] * sinf(a1); p[1][1] = ring[i][2] + ring[i][1] * cosf(a1); p[1][2] = ring[i][0];
            p[2][0] = cx + ring[i + 1][1] * sinf(a1); p[2][1] = ring[i + 1][2] + ring[i + 1][1] * cosf(a1); p[2][2] = ring[i + 1][0];
            p[3][0] = cx + ring[i + 1][1] * sinf(a0); p[3][1] = ring[i + 1][2] + ring[i + 1][1] * cosf(a0); p[3][2] = ring[i + 1][0];
            if (ring[i][1] < 1e-4f) ptri(p[0], p[2], p[3], centre, fc(i, k));
            else if (ring[i + 1][1] < 1e-4f) ptri(p[0], p[1], p[2], centre, fc(i, k));
            else pquad(p[0], p[1], p[2], p[3], centre, fc(i, k));
        }
}

/* slab from a planar quad outline (4 points, top surface) extruded down by th */
static void slab(const float (*q)[3], float th, uint32_t top, uint32_t bottom, uint32_t edge) {
    float b[4][3], centre[3] = {0, 0, 0};
    int i;
    for (i = 0; i < 4; i++) {
        b[i][0] = q[i][0]; b[i][1] = q[i][1] - th; b[i][2] = q[i][2];
        centre[0] += q[i][0] / 4; centre[1] += (q[i][1] - th * 0.5f) / 4; centre[2] += q[i][2] / 4;
    }
    pquad(q[0], q[1], q[2], q[3], centre, top);
    pquad(b[0], b[1], b[2], b[3], centre, bottom);
    for (i = 0; i < 4; i++) {
        int j = (i + 1) & 3;
        pquad(q[i], q[j], b[j], b[i], centre, edge);
    }
}

#define WHITE RGB(246, 246, 248)
#define CARD RGB(150, 24, 24)
static uint32_t fuse_col(int seg, int side) {
    if (seg == 1 && (side == 0 || side == 7 || side == 1 || side == 6)) return RGB(40, 50, 72);   /* cockpit */
    if (seg >= 2 && seg <= 4 && (side == 2 || side == 5)) return CARD;                          /* cheatline */
    if (side == 3 || side == 4) return RGB(214, 214, 220);                                       /* belly */
    if (seg >= 4) return side == 2 || side == 5 ? CARD : WHITE;                                   /* tail sweep */
    return WHITE;
}
static uint32_t eng_col(int seg, int side) { (void)side; return seg == 0 ? CARD : RGB(206, 208, 214); }

static void build_plane(void) {
    static const float fus[8][3] = {   /* z, radius, y */
        {-0.80f, 0.0f, -0.01f}, {-0.70f, 0.055f, 0.0f}, {-0.58f, 0.09f, 0.0f}, {-0.45f, 0.095f, 0.0f},
        {0.38f, 0.095f, 0.0f}, {0.58f, 0.07f, 0.025f}, {0.78f, 0.03f, 0.06f}, {0.80f, 0.0f, 0.06f}};
    static const float eng[4][3] = {{-0.24f, 0.05f, 0}, {-0.22f, 0.058f, 0}, {0.04f, 0.05f, 0}, {0.08f, 0.0f, 0}};
    int s;
    g_npv = 0;
    tube(0, fus, 8, 8, fuse_col);
    for (s = -1; s <= 1; s += 2) {
        float w[4][3] = {{0.06f * s, -0.03f, -0.20f}, {0.88f * s, 0.03f, 0.14f}, {0.88f * s, 0.03f, 0.29f}, {0.06f * s, -0.03f, 0.17f}};
        float h[4][3] = {{0.03f * s, 0.035f, 0.52f}, {0.33f * s, 0.06f, 0.67f}, {0.33f * s, 0.06f, 0.77f}, {0.03f * s, 0.035f, 0.74f}};
        float wl[3][3] = {{0.88f * s, 0.03f, 0.14f}, {0.88f * s, 0.03f, 0.29f}, {0.91f * s, 0.15f, 0.30f}};
        float wc[3] = {0.80f * s, 0.06f, 0.24f};
        int i;
        slab((const float (*)[3])w, 0.024f, RGB(236, 237, 240), RGB(196, 198, 204), RGB(220, 220, 224));
        slab((const float (*)[3])h, 0.016f, WHITE, RGB(200, 200, 206), WHITE);
        ptri(wl[0], wl[1], wl[2], wc, CARD);
        /* engine under the wing, with a pylon */
        {
            float ring[4][3];
            for (i = 0; i < 4; i++) { ring[i][0] = eng[i][0]; ring[i][1] = eng[i][1]; ring[i][2] = -0.105f; }
            tube(0.33f * s, (const float (*)[3])ring, 4, 7, eng_col);
        }
        {   /* dark intake disc */
            float c0[3] = {0.33f * s, -0.105f, -0.235f}, back[3] = {0.33f * s, -0.105f, 0.2f};
            int k;
            for (k = 0; k < 7; k++) {
                float a0 = 6.2831853f * k / 7, a1 = 6.2831853f * (k + 1) / 7;
                float p0[3] = {0.33f * s + 0.05f * sinf(a0), -0.105f + 0.05f * cosf(a0), -0.235f};
                float p1[3] = {0.33f * s + 0.05f * sinf(a1), -0.105f + 0.05f * cosf(a1), -0.235f};
                ptri(c0, p0, p1, back, RGB(36, 36, 42));
            }
        }
        {
            float py[4][3] = {{0.33f * s, -0.03f, -0.12f}, {0.33f * s, -0.03f, 0.05f}, {0.33f * s, -0.06f, 0.05f}, {0.33f * s, -0.06f, -0.12f}};
            float pc[3] = {0.40f * s, -0.045f, -0.03f};
            pquad(py[0], py[1], py[2], py[3], pc, RGB(200, 200, 206));
        }
    }
    {   /* vertical fin: cardinal, thin slab standing on the tail */
        float f[4][3] = {{0.0f, 0.08f, 0.44f}, {0.0f, 0.44f, 0.68f}, {0.0f, 0.44f, 0.80f}, {0.0f, 0.08f, 0.79f}};
        float l[4][3], r[4][3], c[3] = {0, 0.26f, 0.66f};
        int i;
        for (i = 0; i < 4; i++) {
            memcpy(l[i], f[i], sizeof(f[i])); l[i][0] = -0.009f;
            memcpy(r[i], f[i], sizeof(f[i])); r[i][0] = 0.009f;
        }
        pquad(l[0], l[1], l[2], l[3], c, CARD);
        pquad(r[0], r[1], r[2], r[3], c, CARD);
        for (i = 0; i < 4; i++) { int j = (i + 1) & 3; pquad(l[i], l[j], r[j], r[i], c, i == 0 ? WHITE : CARD); }
    }
}

/* ------------------------------------------------------------------ flight state */
typedef struct { float x, y, z, r; } Cloud;
static struct {
    int active, dest;
    char code0[8], code1[8], city0[64], city1[64];
    double lat0, lon0, lat1, lon1;
    double miles;
    FlightPolarCut polar;
    int past_pole;
    float t, fade, skip;        /* skip > 0: skipping, counts the fade-out */
    float pos[3], yaw, pitch, roll, last_yaw;
    float eye[3], at[3], off[3], aoff[3];   /* camera = plane + smoothed offsets (no lag at 25 units/s) */
    int cam_init;
    float view[16], proj[16], clip[16], planes[6][4];
    Cloud cloud[NCLOUD];
    Vertex runway[12];
    int phase;
    SfxHandle engine;
} F;

static const float FLIGHT_THROTTLE[] = {
    [FL_TAKEOFF] = 1.0f, [FL_CLIMB] = 0.9f, [FL_CRUISE] = 0.65f,
    [FL_DESCENT] = 0.35f, [FL_LANDED] = 0.0f
};

static Vertex g_tmp[TMPV_MAX];
static int g_ntmp;
static void tmp_flush(void) { if (g_ntmp) r_draw_tris(g_tmp, g_ntmp, 0); g_ntmp = 0; }

static float smooth01(float a, float b, float x) { float t = (x - a) / (b - a); t = t < 0 ? 0 : t > 1 ? 1 : t; return t * t * (3 - 2 * t); }

static void project_route(float s, float *x, float *z) {
    double lat, lon;
    gc_interp(F.lat0, F.lon0, F.lat1, F.lon1, s, &lat, &lon);
    proj(lat, lon_near(lon, F.lon0 + s * (F.lon1 - F.lon0)), x, z);
}

/* Plane position at time t (route + altitude + cruise weave), world units. */
static void path_at(float t, float *p) {
    float s, alt, pitch, w, off, blackout;
    float x2, z2, dx, dz, l;
    flight_profile(t, &s, &alt, &pitch);
    s = flight_polar_sample(F.polar, s, &blackout);
    project_route(s, &p[0], &p[2]);
    p[1] = 0.07f + alt * CRUISE_Y;
    /* gentle S-weave in cruise (gives the bank something to do) */
    w = smooth01(4.5f, 6.0f, t) * (1.0f - smooth01(10.0f, 11.5f, t));
    if (w > 0 && F.polar.before == F.polar.after) {
        project_route(fminf(s + 0.01f, 1.0f), &x2, &z2);
        dx = x2 - p[0]; dz = z2 - p[2];
        l = sqrtf(dx * dx + dz * dz);
        if (l > 1e-5f) {
            off = 0.55f * sinf(0.9f * (t - 4.5f)) * w;
            p[0] += -dz / l * off;
            p[2] += dx / l * off;
        }
    }
}

static void make_runway(Vertex *v, double lat, double lon, float yaw) {
    float x, z, fx = sinf(yaw * D2R), fz = -cosf(yaw * D2R), rx = -fz, rz = fx, L = 0.55f, W = 0.05f;
    uint32_t c = RGB(70, 72, 78);
    proj(lat, lon, &x, &z);
    setv(&v[0], x - fx * L - rx * W, 0.01f, z - fz * L - rz * W, c);
    setv(&v[1], x + fx * L - rx * W, 0.01f, z + fz * L - rz * W, c);
    setv(&v[2], x + fx * L + rx * W, 0.01f, z + fz * L + rz * W, c);
    v[3] = v[0]; v[4] = v[2];
    setv(&v[5], x - fx * L + rx * W, 0.01f, z - fz * L + rz * W, c);
}

static float heading_between(const float *a, const float *b, float def) {
    float dx = b[0] - a[0], dz = b[2] - a[2];
    if (dx * dx + dz * dz < 1e-10f) return def;
    return atan2f(dx, -dz) / D2R;
}

int travel_dest(void) { return F.dest; }

static void dest_city(int index, char *buf, int n) {
    char lab[64], *p;
    travel_label(index, lab, sizeof(lab));
    p = strstr(lab, " (");
    if (p) *p = 0;
    snprintf(buf, n, "%s", lab);
}

int travel_begin(int from, double from_lat, double from_lon, int dest) {
    const Destination *origin = travel_destination(from), *target = travel_destination(dest);
    unsigned rng = 2024u + (unsigned)dest * 77u;
    const Input no_input = {0};
    int i;
    float p0[3], p1[3];
    memset(&F, 0, sizeof(F));
    F.dest = dest;
    if (!target) return 1;
    snprintf(F.code1, sizeof(F.code1), "%s", target->airport[0] ? target->airport : "---");
    dest_city(dest, F.city1, sizeof(F.city1));
    F.lat1 = target->airport_lat;
    F.lon1 = target->airport_lon;
    if (origin) {
        snprintf(F.code0, sizeof(F.code0), "%s", origin->airport[0] ? origin->airport : "---");
        dest_city(from, F.city0, sizeof(F.city0));
        F.lat0 = origin->airport_lat;
        F.lon0 = origin->airport_lon;
    } else {
        snprintf(F.code0, sizeof(F.code0), "YOU");
        snprintf(F.city0, sizeof(F.city0), "Here");
        F.lat0 = from_lat;
        F.lon0 = from_lon;
    }
    /* At the pole longitude is arbitrary. Use the adjacent meridian for the runway and endpoint. */
    if (fabs(F.lat0) == 90 || fabs(F.lat1) == 90) {
        double lat, lon;
        gc_interp(F.lat0, F.lon0, F.lat1, F.lon1, fabs(F.lat0) == 90 ? 0.001 : 0.999, &lat, &lon);
        if (fabs(F.lat0) == 90) F.lon0 = lon;
        if (fabs(F.lat1) == 90) F.lon1 = lon;
    }
    F.lon1 = lon_near(F.lon1, F.lon0);
    F.miles = geo_distance_m(F.lat0, F.lon0, F.lat1, F.lon1) / 1609.344;
    if (from == dest || F.miles < 30 ||           /* nothing to fly */
        (origin && origin->airport[0] && !strcmp(origin->airport, target->airport))) return 1;
    if (wm_load() != 0) return 1;
    F.polar = flight_polar_cut(F.lat0, F.lon0, F.lat1, F.lon1);
    build_plane();
    F.active = 1;
    /* runways along the first / last leg */
    path_at(0, p0); path_at(0.6f, p1);
    F.yaw = F.last_yaw = heading_between(p0, p1, 0);
    make_runway(F.runway, F.lat0, F.lon0, F.yaw);
    path_at(FLIGHT_SECONDS - 0.6f, p0); path_at(FLIGHT_SECONDS, p1);
    make_runway(F.runway + 6, F.lat1, F.lon1, heading_between(p0, p1, F.yaw));
    /* clouds scattered along the cruise part of the route, below the plane */
    for (i = 0; i < NCLOUD; i++) {
        float t, p[3], side;
        rng = rng * 1103515245u + 12345u;
        t = 3.2f + (float)((rng >> 8) & 0xffff) / 65535.0f * 9.6f;
        path_at(t, p);
        rng = rng * 1103515245u + 12345u;
        side = ((float)((rng >> 8) & 0xffff) / 65535.0f - 0.5f) * 26.0f;
        rng = rng * 1103515245u + 12345u;
        F.cloud[i].x = p[0] + side * 0.7f + (((rng >> 8) & 0xff) / 255.0f - 0.5f) * 6;
        F.cloud[i].z = p[2] + side;
        F.cloud[i].y = CRUISE_Y * (0.45f + ((rng >> 4) & 0xf) / 15.0f * 0.2f);
        F.cloud[i].r = 0.5f + ((rng >> 16) & 0xff) / 255.0f * 0.9f;
    }
    travel_update(&no_input, 0);
    plat_log("travel: %s -> %s, %.0f mi", F.code0, F.code1, F.miles);
    F.engine = snd_play(SFX_JET_ENGINE, 1.0f, 0.0f, FLIGHT_THROTTLE[FL_TAKEOFF]);
    return 0;
}

void travel_end(void) {
    snd_stop(F.engine);
    F.engine = SFX_INVALID_HANDLE;
    wm_free();
    F.active = 0;
}

int travel_update(const Input *in, double dt) {
    float fdt = (float)dt, s, alt, pitch, p[3], p2[3], yaw, dyaw, a;
    int old_phase = F.phase;
    if (!F.active) return TRAVEL_DONE;
    if ((in->pressed & (BTN_CROSS | BTN_START)) && F.skip <= 0 && F.fade <= 0) F.skip = 0.0001f;
    F.t += fdt;
    if (F.skip > 0) {
        F.skip += fdt;
        if (F.skip >= FADE_S * 0.75f) return TRAVEL_DONE;
    } else if (F.t > FLIGHT_SECONDS + END_HOLD_S) {
        F.fade += fdt;
        if (F.fade >= FADE_S) return TRAVEL_DONE;
    }
    F.phase = flight_profile(F.t, &s, &alt, &pitch);
    if (F.phase != old_phase) snd_loop_param(F.engine, FLIGHT_THROTTLE[F.phase]);
    path_at(F.t, p);
    path_at(F.t + 0.05f, p2);
    if (F.polar.before < F.polar.after) {
        float cut = (F.polar.before + F.polar.after) * 0.5f;
        float ahead, ahead_alt, ahead_pitch;
        flight_profile(F.t + 0.05f, &ahead, &ahead_alt, &ahead_pitch);
        if (s < cut && ahead >= cut) memcpy(p2, p, sizeof(p2));
        if (s >= cut && !F.past_pole) {
            float a0[3], a1[3], end = fminf(F.polar.after + 0.005f, 1);
            project_route(F.polar.after, &a0[0], &a0[2]);
            project_route(end, &a1[0], &a1[2]);
            F.past_pole = 1;
            F.cam_init = 0;
            F.roll = 0;
            F.last_yaw = F.yaw = heading_between(a0, a1, F.yaw + 180.0f);
        }
    }
    yaw = heading_between(p, p2, F.yaw);
    memcpy(F.pos, p, sizeof(p));
    dyaw = fmodf(yaw - F.last_yaw + 540.0f, 360.0f) - 180.0f;
    F.last_yaw = yaw;
    F.yaw = yaw;
    F.pitch += (pitch - F.pitch) * (1.0f - expf(-4.0f * fdt));
    {
        float want = fdt > 0 ? dyaw / fdt * 5.0f : 0;
        if (want > 28) want = 28;
        if (want < -28) want = -28;
        if (alt < 0.2f) want *= alt / 0.2f;   /* wings level near the ground */
        F.roll += (want - F.roll) * (1.0f - expf(-3.0f * fdt));
    }
    /* chase camera: low and close on the runway, higher and further back in cruise */
    a = smooth01(0.0f, 1.0f, alt);
    {
        float fx = sinf(F.yaw * D2R), fz = -cosf(F.yaw * D2R), rx = -fz, rz = fx;
        float D = 3.0f + 3.2f * a, H = 0.75f + 2.0f * a, L = (0.6f + 0.8f * a) * sinf(0.23f * F.t + 0.6f);
        float eye[3], at[3], k = F.cam_init ? 1.0f - expf(-3.0f * fdt) : 1.0f;
        int i;
        eye[0] = p[0] - fx * D + rx * L;
        eye[1] = p[1] + H;
        eye[2] = p[2] - fz * D + rz * L;
        at[0] = p[0] + fx * 1.4f;
        at[1] = p[1] - 0.25f * a;
        at[2] = p[2] + fz * 1.4f;
        for (i = 0; i < 3; i++) {
            F.off[i] += (eye[i] - p[i] - F.off[i]) * k;
            F.aoff[i] += (at[i] - p[i] - F.aoff[i]) * (F.cam_init ? 1.0f - expf(-6.0f * fdt) : 1.0f);
            F.eye[i] = p[i] + F.off[i];
            F.at[i] = p[i] + F.aoff[i];
        }
        if (F.eye[1] < 0.35f) F.eye[1] = 0.35f;
        F.cam_init = 1;
    }
    return TRAVEL_FLYING;
}

/* ---- CPU clipping of near triangles / lines against the near + side planes ---- */
static float pd(int k, const Vertex *v) { return F.planes[k][0] * v->x + F.planes[k][1] * v->y + F.planes[k][2] * v->z + F.planes[k][3]; }
static void vlerp(Vertex *o, const Vertex *a, const Vertex *b, float t) {
    int c;
    uint32_t r = 0;
    o->x = a->x + (b->x - a->x) * t; o->y = a->y + (b->y - a->y) * t; o->z = a->z + (b->z - a->z) * t;
    for (c = 0; c < 32; c += 8) {
        int ca = (a->abgr >> c) & 0xff, cb = (b->abgr >> c) & 0xff;
        r |= (uint32_t)(ca + (int)((cb - ca) * t)) << c;
    }
    o->abgr = r;
}
static const int CLIP_PLANES[5] = {4, 0, 1, 2, 3};   /* near, left, right, bottom, top */

static void clip_tri(const Vertex *t) {
    Vertex a[10], b[10], *in = a, *out = b, *sw;
    int n = 3, pi, i;
    float d0 = pd(4, &t[0]), d1 = pd(4, &t[1]), d2 = pd(4, &t[2]);
    if (d0 < 0 && d1 < 0 && d2 < 0) return;
    memcpy(a, t, 3 * sizeof(Vertex));
    for (pi = 0; pi < 5 && n >= 3; pi++) {
        int k = CLIP_PLANES[pi], m = 0;
        float off = pi == 0 ? -ZNEAR * 0.5f : 0.0f;   /* a little in front of the near plane */
        for (i = 0; i < n; i++) {
            const Vertex *p = &in[i], *q = &in[(i + 1) % n];
            float dp = pd(k, p) + off, dq = pd(k, q) + off;
            if (dp >= 0) out[m++] = *p;
            if ((dp >= 0) != (dq >= 0) && m < 10) vlerp(&out[m++], p, q, dp / (dp - dq));
        }
        n = m;
        sw = in; in = out; out = sw;
    }
    for (i = 1; i + 1 < n; i++) {
        if (g_ntmp + 3 > TMPV_MAX) tmp_flush();
        g_tmp[g_ntmp++] = in[0];
        g_tmp[g_ntmp++] = in[i];
        g_tmp[g_ntmp++] = in[i + 1];
    }
}

static Vertex g_ltmp[2048];
static int g_nltmp;
static void ltmp_flush(void) { if (g_nltmp) r_draw_lines(g_ltmp, g_nltmp, 0); g_nltmp = 0; }
static void clip_line(const Vertex *a0, const Vertex *b0) {
    Vertex a = *a0, b = *b0;
    int pi;
    for (pi = 0; pi < 5; pi++) {
        int k = CLIP_PLANES[pi];
        float off = pi == 0 ? -ZNEAR * 0.5f : 0.0f, da = pd(k, &a) + off, db = pd(k, &b) + off;
        if (da < 0 && db < 0) return;
        if (da < 0) vlerp(&a, &a, &b, da / (da - db));
        else if (db < 0) vlerp(&b, &a, &b, da / (da - db));
    }
    if (g_nltmp + 2 > 2048) ltmp_flush();
    g_ltmp[g_nltmp++] = a;
    g_ltmp[g_nltmp++] = b;
}

static float box_dist(const WCell *c, float eye_x) {
    float dx = eye_x < c->bmin[0] ? c->bmin[0] - eye_x : eye_x > c->bmax[0] ? eye_x - c->bmax[0] : 0;
    float dz = F.eye[2] < c->bmin[2] ? c->bmin[2] - F.eye[2] : F.eye[2] > c->bmax[2] ? F.eye[2] - c->bmax[2] : 0;
    return sqrtf(dx * dx + dz * dz + F.eye[1] * F.eye[1]);
}

static void draw_ground_copy(float shift, int lines) {
    float eye_x = F.eye[0] - shift;
    double lon = WM.lon0 + eye_x / X_DEG, lat = WM.lat0 - F.eye[2] / S_DEG;
    double rx = ZFAR / X_DEG + 2, rz = ZFAR / S_DEG + 2;
    int x0 = 0, x1 = WM.nx - 1, z0 = 0, z1 = WM.nz - 1;
    float plane_d[6], model[16];
    int x, z, k;
    if (lon + rx < WM.xmin || lon - rx > WM.xmax || lat + rz < WM.ymin || lat - rz > WM.ymax) return;
    if (WM.version == 2) {     /* v2 line parts, like triangles, are cell-local */
        x0 = grid_index(lon - rx, WM.west, WM.nx); x1 = grid_index(lon + rx, WM.west, WM.nx);
        z0 = grid_index(lat - rz, WM.south, WM.nz); z1 = grid_index(lat + rz, WM.south, WM.nz);
    }
    mat_identity(model);
    model[12] = shift;
    r_set_model(model);
    for (k = 0; k < 6; k++) {
        plane_d[k] = F.planes[k][3];
        F.planes[k][3] += shift * F.planes[k][0];
    }
    for (z = z0; z <= z1; z++) {
        for (x = x0; x <= x1; x++) {
            const WCell *c = &WM.cell[z * WM.nx + x];
            int count = lines ? c->nl : c->nt;
            float d;
            if (!count || !mat_aabb_visible((const float (*)[4])F.planes, c->bmin, c->bmax)) continue;
            d = box_dist(c, eye_x);
            if (d > ZFAR) continue;
            if (lines) {
                const Vertex *v = &WM.lv[c->l0];
                if (d < NEAR_CLIP_R) for (k = 0; k < count; k += 2) clip_line(&v[k], &v[k + 1]);
                else { ltmp_flush(); r_draw_lines(v, count, R_PERSIST); }
            } else {
                const Vertex *v = &WM.tv[c->t0];
                if (d < NEAR_CLIP_R) for (k = 0; k < count; k += 3) clip_tri(&v[k]);
                else { tmp_flush(); r_draw_tris(v, count, R_PERSIST); }
            }
        }
    }
    if (lines) ltmp_flush(); else tmp_flush();
    for (k = 0; k < 6; k++) F.planes[k][3] = plane_d[k];
    r_set_model(NULL);
}

static void draw_ground(void) {
    int j, k, center = WM.wraps ? (int)floorf(F.eye[0] / WORLD_WIDTH + 0.5f) : 0;
    int copies = WM.wraps ? 1 : 0;
    for (j = center - copies; j <= center + copies; j++) draw_ground_copy(j * WORLD_WIDTH, 0);
    for (k = 0; k < 12; k += 3) clip_tri(&F.runway[k]);
    tmp_flush();
    for (j = center - copies; j <= center + copies; j++) draw_ground_copy(j * WORLD_WIDTH, 1);
}

static void draw_clouds(void) {
    float rx = F.view[0], ry = F.view[4], rz = F.view[8], ux = F.view[1], uy = F.view[5], uz = F.view[9];
    int i, k, j;
    for (i = 0; i < NCLOUD; i++) {
        const Cloud *c = &F.cloud[i];
        float sx, sy, depth;
        if (!mat_project(F.clip, c->x, c->y, c->z, &sx, &sy, &depth)) continue;
        if (depth < 2.5f || depth > 140 || sx < -200 || sx > SCR_W + 200 || sy < -150 || sy > SCR_H + 150) continue;
        for (j = 0; j < 3; j++) {   /* three puffs per cloud */
            float ox = (j - 1) * c->r * 0.9f, oy = j == 1 ? c->r * 0.25f : 0, r = c->r * (j == 1 ? 1.0f : 0.7f);
            float cx = c->x + rx * ox + ux * oy, cy = c->y + ry * ox + uy * oy, cz = c->z + rz * ox + uz * oy;
            uint32_t ci = RGBA(255, 255, 255, 215), co = RGBA(236, 242, 250, 70);
            if (depth > 90) { ci = WITH_ALPHA(ci, (unsigned)(215 * (140 - depth) / 50)); co = WITH_ALPHA(co, (unsigned)(70 * (140 - depth) / 50)); }
            for (k = 0; k < 8; k++) {
                float a0 = 6.2831853f * k / 8, a1 = 6.2831853f * (k + 1) / 8;
                float c0 = cosf(a0) * r, s0 = sinf(a0) * r * 0.6f, c1 = cosf(a1) * r, s1 = sinf(a1) * r * 0.6f;
                if (g_ntmp + 3 > TMPV_MAX) tmp_flush();
                setv(&g_tmp[g_ntmp++], cx, cy, cz, ci);
                setv(&g_tmp[g_ntmp++], cx + rx * c0 + ux * s0, cy + ry * c0 + uy * s0, cz + rz * c0 + uz * s0, co);
                setv(&g_tmp[g_ntmp++], cx + rx * c1 + ux * s1, cy + ry * c1 + uy * s1, cz + rz * c1 + uz * s1, co);
            }
        }
    }
    tmp_flush();
}

static void draw_plane(void) {
    float f[3], r[3], u[3], m[16], L[3] = {-0.35f, 0.82f, 0.45f}, lm[3], cr = cosf(F.roll * D2R), sr = sinf(F.roll * D2R);
    float cp = cosf(F.pitch * D2R), sp = sinf(F.pitch * D2R), l;
    int t;
    f[0] = sinf(F.yaw * D2R) * cp; f[1] = sp; f[2] = -cosf(F.yaw * D2R) * cp;
    r[0] = -f[2]; r[1] = 0; r[2] = f[0];   /* f x up */
    l = sqrtf(r[0] * r[0] + r[2] * r[2]); r[0] /= l; r[2] /= l;
    u[0] = r[1] * f[2] - r[2] * f[1]; u[1] = r[2] * f[0] - r[0] * f[2]; u[2] = r[0] * f[1] - r[1] * f[0];
    {   /* roll: positive = right wing down */
        float r2[3], u2[3];
        int i;
        for (i = 0; i < 3; i++) { r2[i] = r[i] * cr - u[i] * sr; u2[i] = u[i] * cr + r[i] * sr; }
        memcpy(r, r2, sizeof(r)); memcpy(u, u2, sizeof(u));
    }
    l = sqrtf(L[0] * L[0] + L[1] * L[1] + L[2] * L[2]);
    L[0] /= l; L[1] /= l; L[2] /= l;
    lm[0] = r[0] * L[0] + r[1] * L[1] + r[2] * L[2];
    lm[1] = u[0] * L[0] + u[1] * L[1] + u[2] * L[2];
    lm[2] = -(f[0] * L[0] + f[1] * L[1] + f[2] * L[2]);   /* model +z = backward */
    for (t = 0; t < g_npv / 3; t++) {
        float d = g_pn[t][0] * lm[0] + g_pn[t][1] * lm[1] + g_pn[t][2] * lm[2], k = 0.58f + 0.5f * (d > 0 ? d : 0);
        uint32_t c = g_pbase[t], o;
        int cr8 = (int)((c & 0xff) * k), cg8 = (int)(((c >> 8) & 0xff) * k), cb8 = (int)(((c >> 16) & 0xff) * k);
        o = RGB(cr8 > 255 ? 255 : cr8, cg8 > 255 ? 255 : cg8, cb8 > 255 ? 255 : cb8);
        g_pv[t * 3].abgr = g_pv[t * 3 + 1].abgr = g_pv[t * 3 + 2].abgr = o;
    }
    {   /* soft shadow on the ground under the plane */
        float sx = F.pos[0], sz = F.pos[2], rad = 0.55f + F.pos[1] * 0.1f;
        unsigned al = (unsigned)(70 / (1.0f + F.pos[1] * 1.5f));
        int k;
        Vertex tri[3];
        for (k = 0; k < 10; k++) {
            float a0 = 6.2831853f * k / 10, a1 = 6.2831853f * (k + 1) / 10;
            setv(&tri[0], sx, 0.015f, sz, RGBA(0, 0, 0, al));
            setv(&tri[1], sx + cosf(a0) * rad, 0.015f, sz + sinf(a0) * rad * 0.6f, RGBA(0, 0, 0, 0));
            setv(&tri[2], sx + cosf(a1) * rad, 0.015f, sz + sinf(a1) * rad * 0.6f, RGBA(0, 0, 0, 0));
            clip_tri(tri);
        }
        r_blend(1);
        r_depth(0);
        tmp_flush();
        r_depth(1);
        r_blend(0);
    }
    m[0] = r[0]; m[1] = r[1]; m[2] = r[2]; m[3] = 0;
    m[4] = u[0]; m[5] = u[1]; m[6] = u[2]; m[7] = 0;
    m[8] = -f[0]; m[9] = -f[1]; m[10] = -f[2]; m[11] = 0;
    m[12] = F.pos[0]; m[13] = F.pos[1]; m[14] = F.pos[2]; m[15] = 1;
    r_set_model(m);
    r_draw_tris(g_pv, g_npv, 0);
    r_set_model(NULL);
}

static void fmt_miles(double mi, char *buf, int n) {
    int m = (int)(mi + 0.5);
    if (m >= 1000) snprintf(buf, n, "%d,%03d mi", m / 1000, m % 1000);
    else snprintf(buf, n, "%d mi", m);
}

static void label3d(double lat, double lon, const char *code, const char *city) {
    float x, z, sx, sy, depth;
    proj(lat, lon, &x, &z);
    if (!mat_project(F.clip, x, 0.05f, z, &sx, &sy, &depth) || depth < 5.0f) return;   /* not over the plane */
    if (sx < -40 || sx > SCR_W + 40 || sy < 20 || sy > SCR_H - 30) return;
    d2_circle(sx, sy, 3.5f, RGB(255, 255, 255));
    d2_circle(sx, sy, 2.2f, COL_CARDINAL);
    d2_text_halo(sx + 6, sy - 10, code, COL_CARDINAL, COL_LABEL_HALO, 1);
    d2_text_halo(sx + 6, sy, city, COL_TEXT, COL_LABEL_HALO, 1);
}

static void draw_hud(float s) {
    char buf[64], mi[24];
    double left = F.miles * (1.0 - s);
    float x0 = 112, x1 = SCR_W - 112, px = x0 + (x1 - x0) * s;
    const char *phase;
    int alt_ft = (int)(F.pos[1] / CRUISE_Y * 35000.0f) / 500 * 500;
    /* top panel: codes and route progress */
    d2_rect(0, 0, SCR_W, 42, COL_PANEL_DARK);
    d2_text(12, 6, F.code0, COL_TEXT_LIGHT, 2);
    snprintf(buf, sizeof(buf), "%.13s", F.city0);
    d2_text(12, 26, buf, RGB(220, 210, 205), 1);
    d2_text(SCR_W - 12 - d2_text_width(F.code1, 2), 6, F.code1, COL_TEXT_LIGHT, 2);
    snprintf(buf, sizeof(buf), "%.13s", F.city1);
    d2_text(SCR_W - 12 - d2_text_width(buf, 1), 26, buf, RGB(220, 210, 205), 1);
    d2_rect(x0, 13, x1 - x0, 3, RGBA(255, 255, 255, 90));
    d2_rect(x0, 13, px - x0, 3, COL_CARDINAL_LT);
    d2_circle(x0, 14.5f, 3, RGB(255, 255, 255));
    d2_circle(x1, 14.5f, 3, RGB(255, 255, 255));
    d2_arrow(px, 14.5f, 7, 90, RGB(255, 255, 255));
    if (F.phase == FL_TAKEOFF) phase = F.pos[1] < 0.12f ? "Taking off" : "Lift-off";
    else if (F.phase == FL_CLIMB) phase = "Climbing";
    else if (F.phase == FL_CRUISE) phase = "Cruising";
    else if (F.phase == FL_DESCENT) phase = "Descending";
    else phase = "Landed";
    if (alt_ft > 0 && F.phase != FL_LANDED) snprintf(buf, sizeof(buf), "%s  %d,%03d ft", phase, alt_ft / 1000, alt_ft % 1000);
    else snprintf(buf, sizeof(buf), "%s", phase);
    d2_text_center(SCR_W / 2, 24, buf, COL_TEXT_LIGHT, 1);
    /* bottom panel: distance, ETA, skip hint */
    d2_rect(0, SCR_H - 18, SCR_W, 18, COL_PANEL_DARK);
    fmt_miles(left, mi, sizeof(mi));
    if (F.phase == FL_LANDED) snprintf(buf, sizeof(buf), "Welcome to %.51s", F.city1);
    else {
        int eta = (int)(left / 480.0 * 60.0 + (F.phase == FL_DESCENT ? 4 : 12));   /* 480 mph + taxi */
        snprintf(buf, sizeof(buf), "%s to go   ETA %dh %02dm", mi, eta / 60, eta % 60);
    }
    d2_text(8, SCR_H - 13, buf, COL_TEXT_LIGHT, 1);
    d2_text(SCR_W - 8 - d2_text_width(GLYPH_CROSS "/START skip", 1), SCR_H - 13, GLYPH_CROSS "/START skip", RGB(220, 210, 205), 1);
}

void travel_draw(void) {
    float s, alt, pitch, up[3] = {0, 1, 0}, hy, sxh;
    float fx = sinf(F.yaw * D2R), fz = -cosf(F.yaw * D2R);
    if (!F.active) { plat_frame_begin(RGB(0, 0, 0)); return; }
    flight_profile(F.t, &s, &alt, &pitch);
    mat_perspective(F.proj, 55.0f, (float)SCR_W / SCR_H, ZNEAR, ZFAR);
    mat_look_at(F.view, F.eye, F.at, up);
    mat_mul(F.clip, F.proj, F.view);
    mat_frustum_planes(F.clip, F.planes);
    plat_frame_begin(COL_HAZE);
    /* sky gradient down to the horizon line */
    d2_begin();
    if (!mat_project(F.clip, F.eye[0] + fx * 2000, F.eye[1], F.eye[2] + fz * 2000, &sxh, &hy, NULL)) hy = SCR_H * 0.3f;
    if (hy > 0) {
        float xy[12] = {0, 0, SCR_W, 0, SCR_W, hy, 0, 0, SCR_W, hy, 0, hy};
        uint32_t c1[3] = {COL_SKY_TOP, COL_SKY_TOP, COL_HAZE}, c2[3] = {COL_SKY_TOP, COL_HAZE, COL_HAZE};
        d2_tri3(xy, c1);
        d2_tri3(xy + 6, c2);
    }
    d2_flush();
    r_set_projection(F.proj);
    r_set_view(F.view);
    r_set_model(NULL);
    r_cull(0);
    r_depth(0);
    r_blend(1);
    r_fog(1, FOG_START, FOG_END, COL_HAZE);
    draw_ground();
    draw_clouds();
    r_depth(1);
    r_blend(0);
    draw_plane();
    r_fog(0, 0, 0, 0);
    d2_begin();
    label3d(F.lat0, F.lon0, F.code0, F.city0);
    label3d(F.lat1, F.lon1, F.code1, F.city1);
    draw_hud(s);
    {   /* fade: in over the first 0.5 s, out at the end or when skipping */
        float a = F.t < 0.5f ? 1.0f - F.t / 0.5f : 0.0f;
        float blackout;
        flight_polar_sample(F.polar, s, &blackout);
        a = fmaxf(a, blackout);
        if (F.skip > 0) a = fmaxf(a, F.skip / (FADE_S * 0.75f));
        if (F.fade > 0) a = fmaxf(a, F.fade / FADE_S);
        if (a > 1) a = 1;
        if (a > 0) d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (unsigned)(a * 255)));
    }
    hud_overlays();
    d2_flush();
    (void)sxh;
}
