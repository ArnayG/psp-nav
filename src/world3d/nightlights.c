/* Night lights: light pools, lamp glows, the driven car's headlights. See nightlights.h. */
#include "nightlights.h"
#include "daylight.h"
#include "../platform/plat.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define NL_MAX_LIGHTS 16384
#define NL_XZ_LIMIT 100000.0f
#define NL_Y_LIMIT 10000.0f
#define CAND_MAX 256
#define POOL_MAX 20          /* nearest lights that get a ground pool */
#define GLOW_MAX 32          /* nearest lights that get a halo (farther ones are a few pixels anyway) */
#define POOL_SIMPLE_M 30.0f  /* beyond this a pool is a plain 8-triangle fan, not the 24-triangle soft one */
#define VERT_MAX 2400        /* clipped output per frame (one draw) */
#define NEAR_MARGIN 0.3f     /* metres in front of the near plane (the GE does not clip there) */
#define POOL_SEG 8
#define LIFT 0.10f           /* pool height above the drawn ground */

typedef struct {
    float pool_r, pool_range, glow_r, glow_range;
    float pr, pg, pb;        /* pool centre colour (0..255, already scaled by intensity) */
    float gr, gg, gb;        /* glow centre colour */
    int use_ground;          /* 1: pool on the terrain mesh, 0: at the stored floor (porch, water) */
} Kind;

/* docs/ART.md 3.2: warm windows #FFC774, street-lamp pools #FFD9A0. */
static const Kind KINDS[NL_KINDS] = {
    /* street */ {5.5f, 55, 0.70f, 130, 255 * .40f, 217 * .40f, 160 * .40f, 255 * .85f, 230 * .85f, 184 * .85f, 1},
    /* lantern*/ {2.8f, 42, 0.45f, 85, 255 * .40f, 199 * .40f, 116 * .40f, 255 * .90f, 208 * .90f, 138 * .90f, 1},
    /* coach  */ {1.7f, 34, 0.30f, 70, 255 * .32f, 199 * .32f, 116 * .32f, 255 * .90f, 210 * .90f, 140 * .90f, 0},
    /* porch  */ {2.6f, 40, 0.34f, 70, 255 * .36f, 217 * .36f, 160 * .36f, 255 * .85f, 226 * .85f, 176 * .85f, 0},
    /* flood  */ {7.0f, 110, 1.80f, 260, 255 * .30f, 200 * .30f, 144 * .30f, 255 * .45f, 184 * .45f, 112 * .45f, 1},
    /* pool   */ {4.0f, 80, 0.00f, 0, 64 * .40f, 224 * .40f, 232 * .40f, 0, 0, 0, 0},
};

static struct {
    NightLight *v;
    int n;
    float glow_az, glow_k;
    Vertex out[VERT_MAX];
    int nout, last_verts;
    int overflow, clipped_tris, omitted_pools, omitted_halos;
    int accept;              /* 1: the current light is inside every clip plane, tri() skips clipping */
    const float (*planes)[4];
} N = {.glow_az = -1, .glow_k = .35f};

/* Pool heights are a pure function of the light and the zone's static heightfield: sample them once. */
#define PCACHE 64
static struct { int idx; float y, ry[POOL_SEG], my[POOL_SEG]; } PC[PCACHE];
static void pcache_clear(void) { int i; for (i = 0; i < PCACHE; i++) PC[i].idx = -1; }

/* ---- loading ---- */
static uint32_t rd32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static float rdf(const uint8_t *p) { uint32_t u = rd32(p); float f; memcpy(&f, &u, 4); return f; }

void nl_free(void) {
    free(N.v);
    pcache_clear();
    N.v = NULL;
    N.n = 0;
    N.glow_az = -1;
    N.glow_k = .35f;
}

int nl_parse(const void *blob, uint32_t size) {
    const uint8_t *p = blob;
    uint32_t count, i;
    nl_free();
    if (!p || size < 20 || memcmp(p, "PNLT", 4) || (p[4] | p[5] << 8) != 1) return -1;
    count = rd32(p + 8);
    if (count > NL_MAX_LIGHTS || count > (size - 20) / 20) return -1;
    {
        float az = rdf(p + 12), k = rdf(p + 16);
        if (!(az >= -1 && az < 360) || !(k >= 0 && k <= 1)) return -1;
        N.glow_az = az;
        N.glow_k = k;
    }
    if (!count) return 0;
    N.v = malloc(count * sizeof(NightLight));
    if (!N.v) return -1;
    for (i = 0; i < count; i++) {
        const uint8_t *r = p + 20 + i * 20;
        NightLight *l = &N.v[i];
        l->x = rdf(r); l->y = rdf(r + 4); l->z = rdf(r + 8); l->ground = rdf(r + 12);
        l->kind = r[16]; l->radius_dm = r[17]; l->pad[0] = l->pad[1] = 0;
        if (!(fabsf(l->x) < NL_XZ_LIMIT && fabsf(l->y) < NL_Y_LIMIT &&
              fabsf(l->z) < NL_XZ_LIMIT && fabsf(l->ground) < NL_Y_LIMIT) ||
            l->kind >= NL_KINDS || (i && l->x < N.v[i - 1].x)) {   /* sorted by x for the range search */
            nl_free();
            return -1;
        }
    }
    N.n = (int)count;
    return N.n;
}

int nl_load(const char *path) {
    size_t size = 0;
    void *blob = plat_load_file(path, &size);
    int n;
    nl_free();
    if (!blob) return 0;
    n = nl_parse(blob, (uint32_t)size);
    plat_free_aligned(blob);
    if (n < 0) plat_log("night lights: %s is corrupt, ignored", path);
    return n;
}

int nl_count(void) { return N.n; }
const NightLight *nl_get(int i) { return i >= 0 && i < N.n ? &N.v[i] : NULL; }
void nl_city_glow(float *azimuth, float *strength) { *azimuth = N.glow_az; *strength = N.glow_k; }
int nl_last_verts(void) { return N.last_verts; }
void nl_last_budget(int *clipped_tris, int *omitted_pools, int *omitted_halos) {
    *clipped_tris = N.clipped_tris;
    *omitted_pools = N.omitted_pools;
    *omitted_halos = N.omitted_halos;
}

uint32_t nl_actor_light(uint32_t world_light) {
    static const float LIFT_RGB[3] = {196, 204, 232};   /* cool moonlit fill: readable, still "night" */
    float k = .55f * daylight_state()->night;
    uint32_t out = UINT32_C(0xff000000);
    int i;
    if (world_light == UINT32_MAX || k <= 0) return world_light;
    for (i = 0; i < 3; i++) {
        float c = (float)((world_light >> (8 * i)) & 255);
        if (c < LIFT_RGB[i]) c += (LIFT_RGB[i] - c) * k;
        out |= (uint32_t)(c + .5f) << (8 * i);
    }
    return out;
}

/* ---- clipped additive triangles ---- */
typedef struct { float x, y, z, r, g, b; } CV;

static float plane_d(int k, const CV *v) {
    const float *pl = N.planes[k];
    return pl[0] * v->x + pl[1] * v->y + pl[2] * v->z + pl[3] - (k == 4 ? NEAR_MARGIN : 0);
}

static uint32_t abgr(const CV *v) {
    int r = (int)(v->r + .5f), g = (int)(v->g + .5f), b = (int)(v->b + .5f);
    r = r < 0 ? 0 : r > 255 ? 255 : r;
    g = g < 0 ? 0 : g > 255 ? 255 : g;
    b = b < 0 ? 0 : b > 255 ? 255 : b;
    return UINT32_C(0xff000000) | (uint32_t)b << 16 | (uint32_t)g << 8 | (uint32_t)r;
}

/* Clip against the near plane (with margin) and the four side planes; additive, so black is free. */
static void tri(const CV *a, const CV *b, const CV *c) {
    CV pa[9], pb[9], *in = pa, *out = pb;
    int n = 3, k, j;
    if (N.overflow) return;
    if (!N.accept) N.clipped_tris++;
    pa[0] = *a; pa[1] = *b; pa[2] = *c;
    for (k = N.accept ? 5 : 0; k < 5 && n >= 3; k++) {
        float d[9];
        int m = 0, inside = 0;
        for (j = 0; j < n; j++) inside += (d[j] = plane_d(k == 0 ? 4 : k - 1, &in[j])) >= 0;
        if (inside == n) continue;
        if (!inside) return;
        /* Strict sign changes add no duplicate vertex at an on-plane point, so a convex input grows by at
         * most one vertex per plane (3 + 5 <= 9); the bound only guards against float non-convexity. */
        for (j = 0; j < n && m < 9; j++) {
            int q = (j + 1) % n;
            if (d[j] >= 0) out[m++] = in[j];
            if (((d[j] < 0 && d[q] > 0) || (d[j] > 0 && d[q] < 0)) && m < 9) {
                float t = d[j] / (d[j] - d[q]);
                CV *o = &out[m++];
                o->x = in[j].x + (in[q].x - in[j].x) * t;
                o->y = in[j].y + (in[q].y - in[j].y) * t;
                o->z = in[j].z + (in[q].z - in[j].z) * t;
                o->r = in[j].r + (in[q].r - in[j].r) * t;
                o->g = in[j].g + (in[q].g - in[j].g) * t;
                o->b = in[j].b + (in[q].b - in[j].b) * t;
            }
        }
        n = m;
        { CV *t = in; in = out; out = t; }
    }
    if (n < 3) return;
    if (N.nout + 3 * (n - 2) > VERT_MAX) { N.overflow = 1; return; }
    for (j = 1; j + 1 < n; j++) {
        const CV *v[3] = {&in[0], &in[j], &in[j + 1]};
        int q;
        for (q = 0; q < 3; q++) {
            Vertex *o = &N.out[N.nout++];
            o->abgr = abgr(v[q]);
            o->x = v[q]->x; o->y = v[q]->y; o->z = v[q]->z;
        }
    }
}

static const float RING[POOL_SEG][2] = {
    {1, 0}, {.7071f, .7071f}, {0, 1}, {-.7071f, .7071f}, {-1, 0}, {-.7071f, -.7071f}, {0, -1}, {.7071f, -.7071f}
};

static void pool(int idx, float x, float y, float z, float r, float cr, float cg, float cb, float f, NlGround ground,
                 int follow, int simple) {
    CV c, rim[POOL_SEG], mid[POOL_SEG];
    int i, slot = idx & (PCACHE - 1), hit = PC[slot].idx == idx;
    if (follow && ground && !hit) {   /* follow the terrain, but never climb a wall */
        y = ground(x, z) + LIFT;
        for (i = 0; i < POOL_SEG; i++) {
            float ry = ground(x + RING[i][0] * r, z + RING[i][1] * r) + LIFT;
            float my = ground(x + RING[i][0] * r * .5f, z + RING[i][1] * r * .5f) + LIFT;
            PC[slot].ry[i] = ry < y - 1.5f ? y - 1.5f : ry > y + 1.5f ? y + 1.5f : ry;
            PC[slot].my[i] = my < y - 1.0f ? y - 1.0f : my > y + 1.0f ? y + 1.0f : my;
        }
        PC[slot].y = y;
        PC[slot].idx = idx;
        hit = 1;
    }
    follow = follow && ground && hit;
    if (follow) y = PC[slot].y;
    c = (CV){x, y, z, cr * f, cg * f, cb * f};
    for (i = 0; i < POOL_SEG; i++) {
        float rx = x + RING[i][0] * r, rz = z + RING[i][1] * r, mx = x + RING[i][0] * r * .5f, mz = z + RING[i][1] * r * .5f;
        float ry = follow ? PC[slot].ry[i] : y, my = follow ? PC[slot].my[i] : y;
        rim[i] = (CV){rx, ry, rz, 0, 0, 0};
        /* a soft falloff: 45% at half the radius reads as a pool, not a cone */
        mid[i] = (CV){mx, my, mz, c.r * .45f, c.g * .45f, c.b * .45f};
    }
    for (i = 0; i < POOL_SEG; i++) {
        int j = (i + 1) % POOL_SEG;
        if (simple) { tri(&c, &rim[i], &rim[j]); continue; }
        tri(&c, &mid[i], &mid[j]);
        tri(&mid[i], &rim[i], &rim[j]);
        tri(&mid[i], &rim[j], &mid[j]);
    }
}

static void glow(const float eye[3], float x, float y, float z, float r, float cr, float cg, float cb, float f) {
    float dx = x - eye[0], dy = y - eye[1], dz = z - eye[2], d = sqrtf(dx * dx + dy * dy + dz * dz), h;
    float rt[3], up[3];
    CV c, v[6];
    int i;
    if (d < 1.0f) return;
    dx /= d; dy /= d; dz /= d;
    h = sqrtf(dx * dx + dz * dz);
    if (h < 1e-3f) return;
    rt[0] = -dz / h; rt[1] = 0; rt[2] = dx / h;
    up[0] = rt[1] * dz - rt[2] * dy; up[1] = rt[2] * dx - rt[0] * dz; up[2] = rt[0] * dy - rt[1] * dx;
    r *= d > 25 ? (d / 25 < 3 ? d / 25 : 3) : 1;    /* a far lamp stays a few pixels wide */
    x -= dx * .4f; y -= dy * .4f; z -= dz * .4f;      /* in front of its own lens */
    c = (CV){x, y, z, cr * f, cg * f, cb * f};
    for (i = 0; i < 6; i++) {
        static const float CS[6][2] = {{1, 0}, {.5f, .8660254f}, {-.5f, .8660254f}, {-1, 0}, {-.5f, -.8660254f}, {.5f, -.8660254f}};
        float ca = CS[i][0] * r, sa = CS[i][1] * r;
        v[i] = (CV){x + rt[0] * ca + up[0] * sa, y + rt[1] * ca + up[1] * sa, z + rt[2] * ca + up[2] * sa, 0, 0, 0};
    }
    for (i = 0; i < 6; i++) tri(&c, &v[i], &v[(i + 1) % 6]);
}

static int sphere_visible(const float planes[6][4], float x, float y, float z, float r) {
    int k;
    for (k = 0; k < 6; k++)
        if (planes[k][0] * x + planes[k][1] * y + planes[k][2] * z + planes[k][3] < -r) return 0;
    return 1;
}

/* 1 when a sphere is inside the near plane (with margin) and the four side planes: no clipping needed. */
static int sphere_inside(float x, float y, float z, float r) {
    int k;
    for (k = 0; k < 5; k++) {
        const float *pl = N.planes[k];
        if (pl[0] * x + pl[1] * y + pl[2] * z + pl[3] - (k == 4 ? NEAR_MARGIN : 0) < r) return 0;
    }
    return 1;
}

static void begin(const float planes[6][4]) {
    N.planes = planes;
    N.nout = 0;
    N.accept = 0;
    N.overflow = 0;
}

/* Tentative vertices stay in the frame buffer only if the whole clipped effect fits. */
static int commit_effect(int start) {
    if (!N.overflow) return 1;
    N.nout = start;
    N.overflow = 0;
    return 0;
}

static void flush(void) {
    if (!N.nout) return;
    r_set_model(NULL);
    r_fog(0, 0, 0, 0);               /* fog would add its own colour; distance fades are done here */
    r_world_light(UINT32_MAX);
    r_blend_add(1);
    r_draw_tris(N.out, N.nout, 0);
    r_blend_add(0);
    N.last_verts += N.nout;
    N.nout = 0;
}

static float fade(float d, float range) {
    float f = (range - d) / (range * .3f);
    return f < 0 ? 0 : f > 1 ? 1 : f;
}

void nl_draw(const float eye[3], const float planes[6][4], NlGround ground) {
    const DaylightState *ds = daylight_state();
    static struct { float d; int i; } cand[CAND_MAX];
    float reach = KINDS[NL_FLOOD].glow_range, night = ds->night;
    int lo = 0, hi = N.n, nc = 0, i, k;
    N.last_verts = N.clipped_tris = N.omitted_pools = N.omitted_halos = 0;
    if (!N.n || !ds->lights_on || night <= 0) return;
    while (lo < hi) {   /* first light with x >= eye.x - reach */
        int mid = (lo + hi) / 2;
        if (N.v[mid].x < eye[0] - reach) lo = mid + 1; else hi = mid;
    }
    for (i = lo; i < N.n && N.v[i].x <= eye[0] + reach; i++) {
        const NightLight *l = &N.v[i];
        const Kind *kd = &KINDS[l->kind];
        float dx = l->x - eye[0], dz = l->z - eye[2], d = sqrtf(dx * dx + dz * dz);
        float range = kd->glow_range > kd->pool_range ? kd->glow_range : kd->pool_range;
        float r = l->radius_dm ? l->radius_dm * .1f : kd->pool_r;
        if (d > range || !sphere_visible(planes, l->x, (l->y + l->ground) * .5f, l->z, r + (l->y - l->ground) * .5f + 1))
            continue;
        if (nc == CAND_MAX && d >= cand[nc - 1].d) continue;
        for (k = nc < CAND_MAX ? nc++ : nc - 1; k > 0 && cand[k - 1].d > d; k--) cand[k] = cand[k - 1];
        cand[k].d = d;
        cand[k].i = i;
    }
    begin(planes);
    for (i = 0, k = 0; i < nc && k < POOL_MAX; i++) {
        const NightLight *l = &N.v[cand[i].i];
        const Kind *kd = &KINDS[l->kind];
        float f = fade(cand[i].d, kd->pool_range) * night, y, pr;
        int start = N.nout, simple = cand[i].d > POOL_SIMPLE_M;
        if (f <= 0) continue;
        y = l->ground + LIFT;
        pr = l->radius_dm ? l->radius_dm * .1f : kd->pool_r;
        N.accept = sphere_inside(l->x, y, l->z, pr + 3.0f);   /* terrain and rim heights may differ from the stored floor */
        pool(cand[i].i, l->x, y, l->z, pr, kd->pr, kd->pg, kd->pb, f, ground, kd->use_ground, simple);
        if (!commit_effect(start)) {
            if (!simple)
                pool(cand[i].i, l->x, y, l->z, pr, kd->pr, kd->pg, kd->pb, f, ground, kd->use_ground, 1);
            if (simple || !commit_effect(start)) N.omitted_pools++;
        }
        k++;
    }
    for (i = 0, k = 0; i < nc && k < GLOW_MAX; i++) {
        const NightLight *l = &N.v[cand[i].i];
        const Kind *kd = &KINDS[l->kind];
        float f = kd->glow_r > 0 ? fade(cand[i].d, kd->glow_range) * night : 0;
        int start = N.nout;
        if (f <= 0) continue;
        N.accept = sphere_inside(l->x, l->y, l->z, kd->glow_r * 3 + .5f);   /* glow grows to 3x when far */
        glow(eye, l->x, l->y, l->z, kd->glow_r, kd->gr, kd->gg, kd->gb, f);
        if (!commit_effect(start)) N.omitted_halos++;
        k++;
    }
    N.accept = 0;
    flush();
}

static void body_point(const float m[16], float x, float y, float z, float out[3]) {
    int k;
    for (k = 0; k < 3; k++) out[k] = m[12 + k] + m[k] * x + m[4 + k] * y + m[8 + k] * z;
}

void nl_draw_car(const float eye[3], const float body[16], const float bmin[3], const float bmax[3],
                 float front_sign, const float planes[6][4], NlGround ground) {
    const DaylightState *ds = daylight_state();
    static const float ROW_Z[3] = {0.4f, 6.0f, 15.0f}, ROW_W[3] = {0, 2.4f, 4.6f}, ROW_K[3] = {.50f, .30f, 0};
    float cx = (bmin[0] + bmax[0]) * .5f, hw = (bmax[0] - bmin[0]) * .5f, s = front_sign >= 0 ? 1.0f : -1.0f;
    float front = s > 0 ? bmax[2] : bmin[2], rear = s > 0 ? bmin[2] : bmax[2], night = ds->night;
    CV g[3][3];
    int r, c;
    if (!ds->lights_on || night <= 0) return;
    begin(planes);
    /* headlight cone: three rows across the road ahead, bright and narrow near the bumper */
    for (r = 0; r < 3; r++) {
        float w = r ? ROW_W[r] : hw * .85f;
        for (c = 0; c < 3; c++) {
            float p[3], k = ROW_K[r] * (c == 1 ? 1.0f : .45f) * night;
            body_point(body, cx + (c - 1) * w, 0, front + s * ROW_Z[r], p);
            p[1] = (ground ? ground(p[0], p[2]) : p[1]) + LIFT + .02f;
            g[r][c] = (CV){p[0], p[1], p[2], 255 * k, 244 * k, 220 * k};
        }
    }
    for (r = 0; r < 2; r++)
        for (c = 0; c < 2; c++) {
            tri(&g[r][c], &g[r + 1][c], &g[r + 1][c + 1]);
            tri(&g[r][c], &g[r + 1][c + 1], &g[r][c + 1]);
        }
    for (c = -1; c <= 1; c += 2) {
        float p[3];
        body_point(body, cx + c * (hw - .32f), .68f, front + s * .25f, p);
        glow(eye, p[0], p[1], p[2], .34f, 255 * .95f, 246 * .95f, 228 * .95f, night);
        body_point(body, cx + c * (hw - .28f), .82f, rear - s * .25f, p);
        glow(eye, p[0], p[1], p[2], .26f, 255 * .80f, 40 * .80f, 30 * .80f, night);
    }
    flush();
}
