/* Tree wind sway (src/world3d/sway.c, mesh_blend): tree segmentation, planted feet, continuous
 * displacement, palm detection, bounded gusty weight and the CPU morph blend. */
#include "../src/world3d/sway.h"
#include "../src/world3d/mesh.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(ok, ...) do { \
    if (ok) g_tpass++; else { g_tfail++; printf("FAIL sway:%d: ", __LINE__); \
    printf(__VA_ARGS__); putchar('\n'); } \
} while (0)

static int nv;
static Vertex V[512];
static void tri(float ax, float ay, float az, float bx, float by, float bz, float cx, float cy, float cz) {
    Vertex a = {0xff336633u, ax, ay, az}, b = {0xff336633u, bx, by, bz}, c = {0xff336633u, cx, cy, cz};
    V[nv++] = a; V[nv++] = b; V[nv++] = c;
}
/* 3-sided trunk (6 tris) of radius r to height th, then a 4-sided crown cone to height h. */
static void tree(float x, float g, float z, float r, float th, float h, float cr) {
    int k;
    for (k = 0; k < 3; k++) {
        float a0 = 6.2831853f * k / 3, a1 = 6.2831853f * (k + 1) / 3;
        float x0 = x + r * cosf(a0), z0 = z + r * sinf(a0), x1 = x + r * cosf(a1), z1 = z + r * sinf(a1);
        tri(x0, g, z0, x1, g, z1, x1, g + th, z1);
        tri(x0, g, z0, x1, g + th, z1, x0, g + th, z0);
    }
    for (k = 0; k < 4; k++) {
        float a0 = 1.5707963f * k, a1 = 1.5707963f * (k + 1);
        tri(x + cr * cosf(a0), g + th, z + cr * sinf(a0), x + cr * cosf(a1), g + th, z + cr * sinf(a1), x, g + h, z);
    }
}

void test_sway_all(void) {
    uint16_t of[256];
    SwayTree t[16];
    int n, i, bad = 0;
    float d[3], d2[3];
    nv = 0;
    tree(0, 10, 0, 0.3f, 4, 10, 3);          /* broadleaf-ish */
    tree(9, 10.4f, 2, 0.3f, 13, 15, 2.5f);   /* palm-ish: trunk to 87% */
    tree(9.5f, 12, -9, 0.6f, 3, 12, 4);      /* thick trunk, a bit up the hill */
    n = sway_segment(V, (uint32_t)nv, of, t, 16);
    CHECK(n == 3, "three trees, got %d", n);
    for (i = 0; i < nv / 3; i++) if (of[i] != (i < 10 ? 0 : i < 20 ? 1 : 2)) bad++;
    CHECK(bad == 0, "%d triangles in the wrong tree", bad);
    CHECK(fabsf(t[0].cx) < 0.3f && fabsf(t[0].cz) < 0.3f, "trunk centre %.2f %.2f", t[0].cx, t[0].cz);
    CHECK(fabsf(t[0].base_y - 10) < 1e-4f && fabsf(t[0].height - 10) < 1e-3f, "base %.2f height %.2f", t[0].base_y, t[0].height);
    CHECK(!t[0].palm && t[1].palm && !t[2].palm, "palm flags %d %d %d", t[0].palm, t[1].palm, t[2].palm);
    /* foot planted, top moves, palms more than broadleaves */
    sway_offset(&t[0], 0.3f, 10, 0, d);
    CHECK(fabsf(d[0]) + fabsf(d[1]) + fabsf(d[2]) < 1e-6f, "foot moves %.3f", d[0]);
    sway_offset(&t[0], 0, 20, 0, d);
    CHECK(hypotf(d[0], d[2]) > 0.05f && hypotf(d[0], d[2]) <= SWAY_MAX_AMP, "top amp %.3f", hypotf(d[0], d[2]));
    sway_offset(&t[1], 9, 25.4f, 2, d2);
    CHECK(hypotf(d2[0], d2[2]) > 2 * hypotf(d[0], d[2]), "palm %.3f vs tree %.3f", hypotf(d2[0], d2[2]), hypotf(d[0], d[2]));
    /* downwind-ish */
    CHECK(d[0] * SWAY_WIND_X + d[2] * SWAY_WIND_Z > 0.8f * hypotf(d[0], d[2]), "direction off the wind");
    /* deterministic in the position (shared corners of two triangles never split) */
    sway_offset(&t[0], 1.5f, 15, 0.5f, d);
    sway_offset(&t[0], 1.5f, 15, 0.5f, d2);
    CHECK(!memcmp(d, d2, sizeof(d)), "not deterministic");
    /* weight: bounded, varies with time and position, slow (no frame-to-frame jumps) */
    {
        float lo = 1, hi = -1, maxstep = 0, prev = sway_cell_weight(0, 0, 0);
        double tt;
        for (tt = 1.0 / 30; tt < 60; tt += 1.0 / 30) {
            float s = sway_cell_weight(sway_clock(tt), 0, 0);
            if (s < lo) lo = s;
            if (s > hi) hi = s;
            if (fabsf(s - prev) > maxstep) maxstep = fabsf(s - prev);
            prev = s;
        }
        CHECK(lo >= -1 && hi <= 1 && hi - lo > 0.8f, "range %.2f..%.2f", lo, hi);
        CHECK(maxstep < 0.12f, "step %.3f per frame", maxstep);
        CHECK(fabsf(sway_cell_weight(5, 0, 0) - sway_cell_weight(5, 20, 0)) > 1e-3f, "no phase from position");
    }
    /* CPU blend = GE morph: t = 0.5 + 0.5 s */
    {
        Vertex p[2] = {{0xff102030u, 1, 2, 3}, {0xff102030u, 3, 2, 5}}, o;
        MeshV16 q[2] = {{0x1234, -100, 0, 50}, {0x1234, 100, 10, 150}}, qo;
        mesh_blend(MESH_F32, &o, p, 1, 0);
        CHECK(fabsf(o.x - 2) < 1e-6f && fabsf(o.z - 4) < 1e-6f && o.abgr == p[0].abgr, "f32 rest %.2f", o.x);
        mesh_blend(MESH_F32, &o, p, 1, 1);
        CHECK(fabsf(o.x - 3) < 1e-6f, "f32 full %.2f", o.x);
        mesh_blend(MESH_S16, &qo, q, 1, -0.5f);
        CHECK(qo.x == -50 && qo.z == 75 && qo.c == 0x1234, "s16 %d %d", qo.x, qo.z);
        {
            const float o3[3] = {10, 0, -5}, s3[3] = {32768, 32768, 32768};
            Vertex dv;
            mesh_decode_pairs(MESH_S16, &dv, q, 1, o3, s3, -0.5f);
            CHECK(fabsf(dv.x - (10 - 50)) < 1e-3f && fabsf(dv.z - (-5 + 75)) < 1e-3f, "decode pairs %.2f %.2f", dv.x, dv.z);
        }
    }
}
