/* Hero skyline: loader, per-frame triangle list, draw. See skyline.h and docs/FORMATS.md "skyline.bin". */
#include "skyline.h"
#include "../platform/plat.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define HDR 16
#define ITEM 24

static struct {
    void *blob;
    int owned, nitems, ntris;
    SkItem items[SK_MAX_ITEMS];
    const Vertex *v;           /* ntris * 3 vertices, absolute zone coordinates, unhazed colours */
} S;

static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }
static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static float rdf(const uint8_t *p) { uint32_t u = rd32(p); float f; memcpy(&f, &u, 4); return f; }

void sk_free(void) {
    if (S.blob && S.owned == 1) free(S.blob);
    else if (S.blob && S.owned == 2) plat_free_aligned(S.blob);
    memset(&S, 0, sizeof(S));
}

int sk_count(void) { return S.nitems; }
const SkItem *sk_item(int i) { return i >= 0 && i < S.nitems ? &S.items[i] : NULL; }

int sk_load_mem(void *blob, size_t size, int owned) {
    const uint8_t *p = blob;
    int i, n, nt, sum = 0;
    sk_free();
    if (!blob) return -1;
    S.blob = blob;
    S.owned = owned;
    if (size < HDR || memcmp(p, "PNSK", 4) || rd16(p + 4) != SK_VERSION || ((uintptr_t)blob & 3)) goto bad;
    n = rd16(p + 6);
    nt = (int)rd32(p + 8);
    if (n < 1 || n > SK_MAX_ITEMS || nt < 1 || nt > SK_MAX_TRIS) goto bad;
    if (size != (size_t)HDR + (size_t)n * ITEM + (size_t)nt * 3 * sizeof(Vertex)) goto bad;
    for (i = 0; i < n; i++) {
        const uint8_t *q = p + HDR + i * ITEM;
        SkItem *it = &S.items[i];
        int k;
        for (k = 0; k < 3; k++) it->c[k] = rdf(q + 4 * k);
        it->r = rdf(q + 12);
        it->ntris = rd16(q + 16);
        it->flags = rd16(q + 18);
        it->first = (int)rd32(q + 20);
        if (!(it->r > 0 && it->r < 500) || it->ntris < 1 || it->first != sum) goto bad;
        for (k = 0; k < 3; k++) if (!(fabsf(it->c[k]) < 1e5f)) goto bad;
        sum += it->ntris;
    }
    if (sum != nt) goto bad;
    S.v = (const Vertex *)(p + HDR + n * ITEM);
    for (i = 0; i < nt * 3; i++)
        if (!(fabsf(S.v[i].x) < 1e5f && fabsf(S.v[i].y) < 1e4f && fabsf(S.v[i].z) < 1e5f)) goto bad;
    S.nitems = n;
    S.ntris = nt;
    return 0;
bad:
    plat_log("skyline: invalid skyline.bin (%u bytes), no skyline", (unsigned)size);
    sk_free();
    return -2;
}

int sk_load(const char *path) {
    size_t size = 0;
    void *blob;
    int r;
    if (getenv("PN_NO_SKYLINE")) { sk_free(); return -1; }   /* A/B cost runs */
    blob = plat_load_file(path, &size);
    if (!blob) { sk_free(); return -1; }
    r = sk_load_mem(blob, size, 2);
    if (r == 0) plat_log("skyline: %s: %d items, %d tris", path, S.nitems, S.ntris);
    return r;
}

/* Full fog at d0, clearing to hmin over `fade` metres (smoothstep), then thickening as u^2 to 1 at `range`. */
static float haze_curve(float d, float d0, float fade, float hmin, float range) {
    float f = (d - d0) / fade, u, far_haze;
    if (f <= 0) return 1.0f;
    u = (d - d0) / (range - d0 > 1 ? range - d0 : 1);
    if (u > 1) u = 1;
    far_haze = hmin + (1.0f - hmin) * u * u;
    if (f >= 1) return far_haze;
    f = f * f * (3 - 2 * f);
    return 1.0f + (far_haze - 1.0f) * f;
}

float sk_haze(float d, float d0) { return haze_curve(d, d0, SK_FADE_M, SK_HAZE_MIN, SK_RANGE); }
float sk_canopy_haze(float d, float far_m) {
    return haze_curve(d, far_m + SK_CANOPY_MARGIN, SK_CANOPY_FADE_M, SK_CANOPY_HAZE_MIN, SK_CANOPY_RANGE);
}

/* c lit by the world light (per channel /255), then hazed toward fog by t */
static uint32_t haze(uint32_t c, uint32_t light, uint32_t fog, float t) {
    uint32_t o = 0xff000000u;
    int k;
    for (k = 0; k < 24; k += 8) {
        float a = (float)((c >> k) & 0xff) * (float)((light >> k) & 0xff) * (1.0f / 255), b = (float)((fog >> k) & 0xff);
        o |= (uint32_t)(a + (b - a) * t + 0.5f) << k;
    }
    return o;
}

typedef struct { float d2; int v; } Order;
static int cmp_far_first(const void *a, const void *b) {
    float x = ((const Order *)a)->d2, y = ((const Order *)b)->d2;
    return x < y ? 1 : x > y ? -1 : 0;
}
static int cmp_near_first(const void *a, const void *b) { return cmp_far_first(b, a); }

static int item_visible(const SkItem *it, const float planes[6][4]) {
    int p;
    for (p = 0; p < 5; p++)                     /* sides + near; the chunk far plane does not apply */
        if (planes[p][0] * it->c[0] + planes[p][1] * it->c[1] + planes[p][2] * it->c[2] + planes[p][3] < -it->r) return 0;
    return 1;
}

int sk_build(const float eye[3], const float planes[6][4], float far_m, uint32_t fog_abgr, uint32_t world_light,
             Vertex *out, int cap) {
    static Vertex tmp[SK_MAX_TRIS * 3];
    static Order ord[SK_MAX_TRIS], can[SK_MAX_TRIS];
    int i, n = 0, nc = 0, nv = 0;
    for (i = 0; i < S.nitems; i++) {
        const SkItem *it = &S.items[i];
        float dx = it->c[0] - eye[0], dy = it->c[1] - eye[1], dz = it->c[2] - eye[2];
        float dc = sqrtf(dx * dx + dy * dy + dz * dz), d0 = far_m + it->r, k;
        int t, canopy = it->flags & SK_FLAG_CANOPY;
        if (canopy) {   /* a chunk's far canopy cells: handed over one by one past the far distance */
            if (dc - it->r > SK_CANOPY_RANGE || dc + it->r < far_m + SK_CANOPY_MARGIN) continue;
        } else if (dc <= d0 || dc > SK_RANGE) continue;
        if (!item_visible(it, planes)) continue;
        k = SK_PLACE * far_m / dc;
        for (t = it->first; t < it->first + it->ntris; t++) {
            const Vertex *a = &S.v[t * 3];
            float cx, cy, cz, dt = 0;
            int j;
            if (it->flags & SK_FLAG_CLOSED) {   /* outward winding: keep the faces turned to the eye */
                float e1[3] = {a[1].x - a[0].x, a[1].y - a[0].y, a[1].z - a[0].z};
                float e2[3] = {a[2].x - a[0].x, a[2].y - a[0].y, a[2].z - a[0].z};
                float nx = e1[1] * e2[2] - e1[2] * e2[1], ny = e1[2] * e2[0] - e1[0] * e2[2], nz = e1[0] * e2[1] - e1[1] * e2[0];
                if (nx * (eye[0] - a[0].x) + ny * (eye[1] - a[0].y) + nz * (eye[2] - a[0].z) <= 0) continue;
            }
            cx = (a[0].x + a[1].x + a[2].x) * (1.0f / 3) - eye[0];
            cy = (a[0].y + a[1].y + a[2].y) * (1.0f / 3) - eye[1];
            cz = (a[0].z + a[1].z + a[2].z) * (1.0f / 3) - eye[2];
            if (canopy) {
                dt = sqrtf(cx * cx + cy * cy + cz * cz);
                if (dt < far_m + SK_CANOPY_MARGIN || dt > SK_CANOPY_RANGE) continue;
                k = SK_PLACE * far_m / dt;
            }
            for (j = 0; j < 3; j++) {
                float vx = a[j].x - eye[0], vy = a[j].y - eye[1], vz = a[j].z - eye[2];
                float d = sqrtf(vx * vx + vy * vy + vz * vz);
                Vertex *o = &tmp[(n + nc) * 3 + j];
                o->abgr = haze(a[j].abgr, world_light, fog_abgr, canopy ? sk_canopy_haze(d, far_m) : sk_haze(d, d0));
                o->x = eye[0] + vx * k; o->y = eye[1] + vy * k; o->z = eye[2] + vz * k;
            }
            if (canopy) { can[nc].d2 = cx * cx + cy * cy + cz * cz; can[nc].v = (n + nc) * 3; nc++; }
            else { ord[n].d2 = cx * cx + cy * cy + cz * cz; ord[n].v = (n + nc) * 3; n++; }
        }
    }
    if (nc > SK_CANOPY_DRAW) {   /* per-frame canopy budget: the nearest cells */
        qsort(can, (size_t)nc, sizeof(can[0]), cmp_near_first);
        nc = SK_CANOPY_DRAW;
    }
    for (i = 0; i < nc; i++) ord[n++] = can[i];
    if (n > 1) qsort(ord, (size_t)n, sizeof(ord[0]), cmp_far_first);
    for (i = 0; i < n && nv + 3 <= cap; i++) {
        memcpy(&out[nv], &tmp[ord[i].v], 3 * sizeof(Vertex));
        nv += 3;
    }
    return nv;
}

int sk_draw(const float eye[3], const float planes[6][4], float far_m, uint32_t fog_abgr, uint32_t world_light) {
    static Vertex v[SK_MAX_TRIS * 3];
    int n;
    if (!S.nitems) return 0;
    n = sk_build(eye, planes, far_m, fog_abgr, world_light, v, SK_MAX_TRIS * 3);
    if (!n) return 0;
    r_depth(0);
    r_world_light(UINT32_MAX);              /* lit on the CPU, before the haze */
    r_draw_tris(v, n, 0);
    r_depth(1);
    return n;
}
