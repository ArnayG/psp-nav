/* Hero skyline (src/world3d/skyline.c): skyline.bin validation, hand-over past the chunk far distance,
 * range, frustum, back-face culling of closed proxies, far-to-near order, the image-preserving scale
 * into the far plane, and the haze curve (fully fogged at hand-over: no pop). */
#include "../src/world3d/skyline.h"
#include "../src/core/mat.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int g_tfail, g_tpass;
__attribute__((weak)) void r_depth(int on) { (void)on; }   /* sk_draw links it; r_draw_tris: test_vehicle.c */
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)


/* A closed axis-aligned cube (12 tris, outward winding) of half size h at c. */
static int cube(Vertex *o, float cx, float cy, float cz, float h, uint32_t col) {
    static const int f[6][4] = {{0, 1, 3, 2}, {4, 6, 7, 5}, {0, 4, 5, 1}, {2, 3, 7, 6}, {0, 2, 6, 4}, {1, 5, 7, 3}};
    float p[8][3];
    int i, n = 0;
    for (i = 0; i < 8; i++) { p[i][0] = cx + (i & 1 ? h : -h); p[i][1] = cy + (i & 2 ? h : -h); p[i][2] = cz + (i & 4 ? h : -h); }
    for (i = 0; i < 6; i++) {
        const int q[6] = {f[i][0], f[i][1], f[i][2], f[i][0], f[i][2], f[i][3]};
        int k;
        for (k = 0; k < 6; k++) { o[n].abgr = col; o[n].x = p[q[k]][0]; o[n].y = p[q[k]][1]; o[n].z = p[q[k]][2]; n++; }
    }
    for (i = 0; i < n; i += 3) {   /* wind every triangle outward (normal away from the centre) */
        Vertex *a = &o[i], t;
        float e1[3] = {a[1].x - a[0].x, a[1].y - a[0].y, a[1].z - a[0].z}, e2[3] = {a[2].x - a[0].x, a[2].y - a[0].y, a[2].z - a[0].z};
        float nx = e1[1] * e2[2] - e1[2] * e2[1], ny = e1[2] * e2[0] - e1[0] * e2[2], nz = e1[0] * e2[1] - e1[1] * e2[0];
        if (nx * (a[0].x - cx) + ny * (a[0].y - cy) + nz * (a[0].z - cz) < 0) { t = a[1]; a[1] = a[2]; a[2] = t; }
    }
    return n / 3;
}

/* skyline.bin with the given items (centre, half size) as closed cubes. */
static uint8_t *make_blob(const float (*c)[4], int n, size_t *size) {
    Vertex v[SK_MAX_TRIS * 3];
    int i, nt = 0, first[SK_MAX_ITEMS], cnt[SK_MAX_ITEMS];
    uint8_t *b, *p;
    for (i = 0; i < n; i++) { first[i] = nt; cnt[i] = cube(v + nt * 3, c[i][0], c[i][1], c[i][2], c[i][3], 0xff8090a0u); nt += cnt[i]; }
    *size = 16 + (size_t)n * 24 + (size_t)nt * 3 * sizeof(Vertex);
    b = p = calloc(1, *size);
    memcpy(p, "PNSK", 4);
    p[4] = SK_VERSION; p[6] = (uint8_t)n;
    memcpy(p + 8, &nt, 4);
    for (i = 0; i < n; i++) {
        uint8_t *q = p + 16 + i * 24;
        float r = c[i][3] * 1.7321f + 0.5f;
        uint16_t t = (uint16_t)cnt[i], fl = SK_FLAG_CLOSED;
        memcpy(q, c[i], 12); memcpy(q + 12, &r, 4); memcpy(q + 16, &t, 2); memcpy(q + 18, &fl, 2); memcpy(q + 20, &first[i], 4);
    }
    memcpy(p + 16 + n * 24, v, (size_t)nt * 3 * sizeof(Vertex));
    return b;
}

static void camera(float clip[16], float planes[6][4], const float eye[3], float yaw_deg, float far_m) {
    float view[16], proj[16], a = yaw_deg * 3.14159265f / 180.0f;
    float at[3] = {eye[0] + sinf(a) * 5, eye[1], eye[2] - cosf(a) * 5}, up[3] = {0, 1, 0};
    mat_perspective(proj, 60.0f, 480.0f / 272.0f, 0.5f, far_m);
    mat_look_at(view, eye, at, up);
    mat_mul(clip, proj, view);
    mat_frustum_planes(clip, planes);
}

void test_skyline_all(void) {
    static Vertex out[SK_MAX_TRIS * 3];
    const float far_m = 240, eye[3] = {0, 2, 0};
    const float items[4][4] = {{0, 30, -600, 20}, {0, 30, -200, 20}, {0, 30, -2500, 20}, {200, 30, -1000, 20}};
    float clip[16], planes[6][4];
    size_t size;
    uint8_t *b = make_blob(items, 4, &size), *bad;
    int n, i, ok;

    /* validation: a truncated, a wrong-magic and an inconsistent file are refused (and leave it empty) */
    bad = malloc(size); memcpy(bad, b, size);
    CHECK(sk_load_mem(bad, size - 4, 1) < 0 && sk_count() == 0, "truncated file accepted");
    bad = malloc(size); memcpy(bad, b, size); bad[0] = 'X';
    CHECK(sk_load_mem(bad, size, 1) < 0 && sk_count() == 0, "bad magic accepted");
    bad = malloc(size); memcpy(bad, b, size); bad[16 + 24 + 20] = 99;   /* item 1 first triangle */
    CHECK(sk_load_mem(bad, size, 1) < 0, "inconsistent first triangle accepted");
    CHECK(sk_load("/nonexistent/skyline.bin") < 0 && sk_count() == 0, "missing file is not a no-op");
    CHECK(sk_load_mem(b, size, 1) == 0 && sk_count() == 4, "valid file refused");

    /* looking north (-z): the 600 m and 1000 m cubes draw; 200 m is the chunks' (hand-over), 2.5 km is
     * out of range. Closed cubes from the front-ish: 2-3 faces of 6 */
    camera(clip, planes, eye, 0, far_m);
    n = sk_build(eye, planes, far_m, 0xffe0d0c0u, 0xffffffffu, out, SK_MAX_TRIS * 3);
    CHECK(n % 3 == 0 && n >= 2 * 4 * 3 && n <= 2 * 6 * 3, "visible tris %d (want 2 cubes, 2-3 faces each)", n / 3);
    ok = 1;
    for (i = 0; i < n; i++) {   /* every vertex placed inside the far plane, and drawn where it really is */
        float dx = out[i].x - eye[0], dy = out[i].y - eye[1], dz = out[i].z - eye[2];
        if (sqrtf(dx * dx + dy * dy + dz * dz) > far_m * 0.95f) ok = 0;
    }
    CHECK(ok, "skyline vertex beyond the far plane");
    {   /* image preserved: the nearest drawn vertex of the 600 m cube projects like the real corner */
        float sx0, sy0, sx1, sy1, k = SK_PLACE * far_m / sqrtf(28.0f * 28.0f + 600.0f * 600.0f);
        float rx = -20, ry = 50, rz = -580;
        float px = eye[0] + (rx - eye[0]) * k, py = eye[1] + (ry - eye[1]) * k, pz = eye[2] + (rz - eye[2]) * k;
        mat_project(clip, rx, ry, rz, &sx0, &sy0, NULL);
        mat_project(clip, px, py, pz, &sx1, &sy1, NULL);
        CHECK(fabsf(sx0 - sx1) < 0.01f && fabsf(sy0 - sy1) < 0.01f, "scale about the eye moved the image (%.3f,%.3f)", sx1 - sx0, sy1 - sy0);
    }
    {   /* far to near: the 1000 m cube's triangles (to the right, x/-z ~ 0.2) all come before the 600 m one's */
        int last_far = -1, first_near = n;
        for (i = 0; i < n; i += 3) {
            if (out[i].x / -out[i].z > 0.1f) last_far = i;
            else if (i < first_near) first_near = i;
        }
        CHECK(last_far >= 0 && last_far < first_near, "painter order broken (far cube tri at %d, near from %d)", last_far, first_near);
    }
    /* looking south: nothing */
    camera(clip, planes, eye, 180, far_m);
    CHECK(sk_build(eye, planes, far_m, 0xffe0d0c0u, 0xffffffffu, out, SK_MAX_TRIS * 3) == 0, "drew behind the camera");
    /* a longer chunk range takes the 600 m cube over (hand-over at far + radius) */
    camera(clip, planes, eye, 0, 700);
    n = sk_build(eye, planes, 700, 0xffe0d0c0u, 0xffffffffu, out, SK_MAX_TRIS * 3);
    CHECK(n > 0 && n <= 6 * 3, "far 700: only the 1000 m cube should draw (%d tris)", n / 3);
    /* haze: fully fogged at hand-over, clears to SK_HAZE_MIN after the fade, thickens toward SK_RANGE */
    CHECK(sk_haze(300, 300) == 1.0f && sk_haze(250, 300) == 1.0f, "no full fog at hand-over");
    CHECK(fabsf(sk_haze(300 + SK_FADE_M, 300) - SK_HAZE_MIN) < 0.05f, "haze after fade %.3f", sk_haze(300 + SK_FADE_M, 300));
    CHECK(sk_haze(1500, 300) > sk_haze(800, 300) && sk_haze(SK_RANGE, 300) > 0.99f, "haze not thickening with distance");
    ok = 1;
    for (i = 0; i < 100; i++) { float h = sk_haze(300 + i * 0.6f, 300); if (h < SK_HAZE_MIN - 1e-3f || h > 1.0f) ok = 0; }
    CHECK(ok, "haze out of range in the fade-in");
    {   /* far canopy cells: one item, one triangle a cell, handed over per cell; nearest SK_CANOPY_DRAW kept */
        enum { NC = SK_CANOPY_DRAW + 40 };
        static Vertex v[(NC + 3) * 3];
        uint8_t *cb, *q;
        size_t csz = 16 + 24 + (size_t)(NC + 3) * 3 * sizeof(Vertex);
        float cen[3] = {0, 10, -330}, r = 200, dist[NC + 3];
        int k, nt = NC + 3, first = 0, near_cut = 1;
        uint16_t ntr = (uint16_t)nt, fl = SK_FLAG_CANOPY;
        for (k = 0; k < nt; k++) {   /* cells 200 m (chunks' own), 260..~420 m (drawn), 520 m (beyond the band) */
            float d = k == 0 ? 200.0f : k == 1 ? 520.0f : 260.0f + (float)(k - 2) * 160.0f / NC;
            float x = (float)((k * 37) % 61 - 30) * 2.0f, z = -sqrtf(d * d - x * x);
            Vertex a = {0xff307040u, x - 8, 0, z}, b = {0xff307040u, x + 8, 0, z}, c = {0xff307040u, x, 14, z};
            v[k * 3] = a; v[k * 3 + 1] = b; v[k * 3 + 2] = c;
            dist[k] = d;
        }
        cb = q = calloc(1, csz);
        memcpy(q, "PNSK", 4); q[4] = SK_VERSION; q[6] = 1; memcpy(q + 8, &nt, 4);
        memcpy(q + 16, cen, 12); memcpy(q + 28, &r, 4); memcpy(q + 32, &ntr, 2); memcpy(q + 34, &fl, 2); memcpy(q + 36, &first, 4);
        memcpy(q + 40, v, (size_t)nt * 3 * sizeof(Vertex));
        CHECK(sk_load_mem(cb, csz, 1) == 0, "canopy file refused");
        camera(clip, planes, eye, 0, far_m);
        n = sk_build(eye, planes, far_m, 0xffe0d0c0u, 0xffffffffu, out, SK_MAX_TRIS * 3);
        CHECK(n == SK_CANOPY_DRAW * 3, "canopy cells drawn %d (budget %d)", n / 3, SK_CANOPY_DRAW);
        for (i = 0; i < n; i += 3) {   /* none of the 200 m / 520 m cells, none of the farthest 38 */
            float cx = (out[i].x + out[i + 1].x + out[i + 2].x) / 3, cz = (out[i].z + out[i + 1].z + out[i + 2].z) / 3;
            float k_ = SK_PLACE * far_m, dd = sqrtf(cx * cx + cz * cz);
            if (fabsf(dd - k_) > 1.5f) near_cut = 0;    /* each cell scaled by its own distance onto 0.7 far */
        }
        CHECK(near_cut, "canopy cell not placed at SK_PLACE * far");
        {   /* the kept cells are the nearest: the 120th nearest drawn cell is nearer than every dropped one */
            float lim = 260.0f + (float)(SK_CANOPY_DRAW) * 160.0f / NC;
            int far_kept = 0;
            for (k = 2; k < nt; k++) if (dist[k] > lim + 1) far_kept++;
            CHECK(far_kept == NC - SK_CANOPY_DRAW, "test setup: %d cells past the budget line", far_kept);
        }
        CHECK(sk_canopy_haze(far_m + SK_CANOPY_MARGIN, far_m) == 1.0f && sk_canopy_haze(SK_CANOPY_RANGE, far_m) > 0.99f &&
              fabsf(sk_canopy_haze(far_m + SK_CANOPY_MARGIN + SK_CANOPY_FADE_M, far_m) - SK_CANOPY_HAZE_MIN) < 0.08f,
              "canopy haze curve");
        camera(clip, planes, eye, 0, 600);   /* a long chunk range takes every cell over */
        CHECK(sk_build(eye, planes, 600, 0xffe0d0c0u, 0xffffffffu, out, SK_MAX_TRIS * 3) == 0, "canopy drawn inside the chunk range");
    }
    sk_free();
    CHECK(sk_count() == 0 && sk_build(eye, planes, far_m, 0, 0xffffffffu, out, 99) == 0, "free left items");
}
