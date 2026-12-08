#include "sway.h"
#include <math.h>

#define TWO_PI 6.2831853f

typedef struct { float cx, cz, ymin, ymax, hext, vext; } TriInfo;

static TriInfo tri_info(const Vertex *v) {
    TriInfo t;
    float x0 = v[0].x, x1 = v[0].x, z0 = v[0].z, z1 = v[0].z;
    int j;
    t.ymin = t.ymax = v[0].y;
    for (j = 1; j < 3; j++) {
        if (v[j].x < x0) x0 = v[j].x;
        if (v[j].x > x1) x1 = v[j].x;
        if (v[j].z < z0) z0 = v[j].z;
        if (v[j].z > z1) z1 = v[j].z;
        if (v[j].y < t.ymin) t.ymin = v[j].y;
        if (v[j].y > t.ymax) t.ymax = v[j].y;
    }
    t.cx = (v[0].x + v[1].x + v[2].x) * (1.0f / 3);
    t.cz = (v[0].z + v[1].z + v[2].z) * (1.0f / 3);
    t.hext = (x1 - x0) > (z1 - z0) ? (x1 - x0) : (z1 - z0);
    t.vext = t.ymax - t.ymin;
    return t;
}

/* A trunk side: tall and thin. */
static int is_trunk(const TriInfo *t) { return t->vext > 0.4f && t->hext < 0.45f * t->vext; }

static uint32_t hash2(float x, float z) {
    uint32_t h = (uint32_t)(int32_t)floorf(x * 4.0f) * 73856093u ^ (uint32_t)(int32_t)floorf(z * 4.0f) * 19349663u;
    h ^= h >> 13; h *= 0x5bd1e995u; h ^= h >> 15;
    return h;
}

static void finish_tree(SwayTree *t, float top) {
    float h = top - t->base_y, amp, a, jit;
    uint32_t r = hash2(t->cx, t->cz);
    if (h < 0.5f) h = 0.5f;
    t->height = h;
    t->palm = h > 4.0f && t->trunk_top > 0.62f * h;
    jit = 0.75f + 0.5f * (float)(r & 1023) / 1023.0f;              /* 0.75..1.25 */
    amp = (t->palm ? 0.030f : 0.015f) * h * jit;
    if (amp > SWAY_MAX_AMP) amp = SWAY_MAX_AMP;
    a = ((float)((r >> 10) & 1023) / 1023.0f - 0.5f) * 0.9f;       /* +-26 degrees off the wind */
    t->dx = amp * (SWAY_WIND_X * cosf(a) - SWAY_WIND_Z * sinf(a));
    t->dz = amp * (SWAY_WIND_X * sinf(a) + SWAY_WIND_Z * cosf(a));
}

int sway_segment(const Vertex *v, uint32_t n, uint16_t *tree_of_tri, SwayTree *trees, int max_trees) {
    uint32_t i;
    int nt = 0, ntrunk = 0;
    float top = 0, split = 0, sx = 0, sz = 0;
    SwayTree *cur = 0;
    if (max_trees < 1) return 0;
    for (i = 0; i + 2 < n; i += 3) {
        TriInfo t = tri_info(v + i);
        int trunk = is_trunk(&t);
        float dist = cur ? sqrtf((t.cx - cur->cx) * (t.cx - cur->cx) + (t.cz - cur->cz) * (t.cz - cur->cz)) : 0;
        /* A new tree starts at a trunk side standing on the ground clear of the current trunk. The thin
         * crown cone of a spruce starts well above the foot; the slope allowance covers hillside
         * neighbours; the split distance grows with the trunk width (one side of a thick oak trunk is
         * a metre from the next). Trees closer than that merge, which only shares their foot height. */
        if (!cur || (trunk && nt < max_trees && dist > split && t.ymin < cur->base_y + 0.5f + 0.15f * dist)) {
            if (cur) finish_tree(cur, top);
            cur = &trees[nt++];
            cur->cx = t.cx;
            cur->cz = t.cz;
            sx = trunk ? t.cx : 0;
            sz = trunk ? t.cz : 0;
            cur->base_y = t.ymin;
            cur->trunk_top = trunk ? t.vext : 0;
            ntrunk = trunk;
            split = 1.2f + (trunk ? 2.0f * t.hext : 0);
            top = t.ymax;
            dist = 0;
        } else if (trunk && dist < split && t.ymin < cur->base_y + 0.3f) {
            /* another side of this trunk: refine the trunk centre */
            sx += t.cx; sz += t.cz; ntrunk++;
            cur->cx = sx / ntrunk; cur->cz = sz / ntrunk;
            if (t.ymax - cur->base_y > cur->trunk_top) cur->trunk_top = t.ymax - cur->base_y;
        }
        if (t.ymin < cur->base_y) cur->base_y = t.ymin;
        if (t.ymax > top) top = t.ymax;
        tree_of_tri[i / 3] = (uint16_t)(nt - 1);
    }
    if (cur) finish_tree(cur, top);
    return nt;
}

void sway_offset(const SwayTree *t, float x, float y, float z, float d[3]) {
    float h = (y - t->base_y) / t->height, f;
    h = h < 0 ? 0 : h > 1.05f ? 1.05f : h;
    f = h * h;
    d[0] = t->dx * f;
    d[2] = t->dz * f;
    d[1] = 0;
    if (t->palm && y - t->base_y > t->trunk_top - 0.05f * t->height) {
        /* fronds: tips bob up and down a little more than the crown moves */
        float rx = x - t->cx, rz = z - t->cz, r = sqrtf(rx * rx + rz * rz);
        float amp = sqrtf(t->dx * t->dx + t->dz * t->dz);
        float k = r / (0.4f * t->height);
        d[1] = -0.6f * amp * (k > 1 ? 1 : k);
    }
}

/* sin(x) to about 0.1% (wrap to -pi..pi, parabola plus one refinement): no libm call per cell */
static float fast_sin(float x) {
    float y;
    x -= TWO_PI * floorf(x * (1.0f / TWO_PI) + 0.5f);
    y = 1.2732395f * x - 0.4052847f * x * fabsf(x);
    return 0.225f * (y * fabsf(y) - y) + y;
}

float sway_clock(double time_s) { return (float)fmod(time_s, 3600.0); }

float sway_cell_weight(float t, float x, float z) {
    /* phase from the position along the wind: gusts roll downwind at ~5 m/s */
    float along = x * SWAY_WIND_X + z * SWAY_WIND_Z, across = z * SWAY_WIND_X - x * SWAY_WIND_Z;
    float ph = along * (TWO_PI / 40.0f) + 0.6f * fast_sin(across * 0.05f);
    float gust = 0.55f + 0.30f * fast_sin(t * (TWO_PI / 11.3f) - ph * 0.30f) + 0.15f * fast_sin(t * (TWO_PI / 4.7f) - ph * 0.7f);
    float s = 0.75f * fast_sin(t * (TWO_PI / 3.3f) - ph) + 0.25f * fast_sin(t * (TWO_PI / 1.9f) - 1.7f * ph + 1.1f);
    s = gust * s;
    return s < -1 ? -1 : s > 1 ? 1 : s;
}
