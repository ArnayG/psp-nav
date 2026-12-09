/* fclip_poly (src/world3d/fclip.c): the landmark beam / home shaft clip. Release QA 2026-12-08 saw a thin
 * cardinal sliver at x~270 at the Quad: the Stanford University beam, 45 m behind the camera, went to the
 * GE unclipped and came out mirrored. Clipped, a beam behind the camera emits nothing, and every vertex
 * of a beam beside or in front of it projects on screen. */
#include "../src/world3d/fclip.h"
#include "../src/core/mat.h"
#include <math.h>
#include <stdio.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* The chase camera of the QA shots: eye 1.9 m up, looking down the -z axis and a little down. */
static void camera(float clip[16], float planes[6][4], float yaw_deg) {
    float view[16], proj[16], a = yaw_deg * 3.14159265f / 180.0f;
    float eye[3] = {0, 1.9f, 0}, at[3] = {sinf(a) * 5, 0.9f, -cosf(a) * 5}, up[3] = {0, 1, 0};
    mat_perspective(proj, 60.0f, 480.0f / 272.0f, 0.5f, 400.0f);
    mat_look_at(view, eye, at, up);
    mat_mul(clip, proj, view);
    mat_frustum_planes(clip, planes);
}

static int beam(const float planes[6][4], float x, float z, Vertex *out, int cap) {
    const uint32_t c = 0xaa15158cu, ct = 0x1415158cu;   /* cardinal, alpha 170 at the foot, 20 at the top */
    const float w = 0.8f, y0 = 0, y1 = 70;
    const Vertex q[2][4] = {
        {{c, x - w, y0, z}, {c, x + w, y0, z}, {ct, x + w, y1, z}, {ct, x - w, y1, z}},
        {{c, x, y0, z - w}, {c, x, y0, z + w}, {ct, x, y1, z + w}, {ct, x, y1, z - w}}};
    int n = fclip_poly(planes, 1.0f, q[0], 4, out, cap);
    return n + fclip_poly(planes, 1.0f, q[1], 4, out + n, cap - n);
}

/* All vertices in front of the padded near plane and on screen (a pixel of slack for the float clip). */
static int all_on_screen(const float clip[16], const float planes[6][4], const Vertex *v, int n) {
    int i;
    for (i = 0; i < n; i++) {
        float sx, sy, d = planes[4][0] * v[i].x + planes[4][1] * v[i].y + planes[4][2] * v[i].z + planes[4][3];
        if (d < 1.0f - 1e-3f || !mat_project(clip, v[i].x, v[i].y, v[i].z, &sx, &sy, NULL)) return 0;
        if (sx < -1 || sx > 481 || sy < -1 || sy > 273) return 0;
    }
    return 1;
}

void test_fclip_all(void) {
    float clip[16], planes[6][4];
    Vertex out[2 * 21];
    int n, yaw, bad = 0, i;
    camera(clip, planes, 0);
    /* the QA case: beam 44 m behind and to the left of the camera -> nothing reaches the GE */
    CHECK(beam(planes, -11.0f, 44.0f, out, 42) == 0, "beam behind the camera emitted %d vertices", beam(planes, -11.0f, 44.0f, out, 42));
    /* a beam right beside the eye (straddling the near plane, top far above the screen) stays on screen */
    n = beam(planes, 0.6f, -0.4f, out, 42);
    CHECK(n % 3 == 0 && all_on_screen(clip, planes, out, n), "beam beside the eye: %d vertices, off screen", n);
    /* a beam 30 m ahead is drawn, its foot alpha and colour unchanged */
    n = beam(planes, 2.0f, -30.0f, out, 42);
    CHECK(n >= 6 && all_on_screen(clip, planes, out, n), "beam ahead: %d vertices", n);
    for (i = 0; i < n; i++) if ((out[i].abgr & 0xffffffu) != 0x15158cu) bad++;
    CHECK(bad == 0, "beam ahead: %d vertices lost the cardinal rgb", bad);
    /* sweep: beams all round the camera at 1-60 m, every yaw: every emitted vertex is on screen */
    bad = 0;
    for (yaw = 0; yaw < 360; yaw += 15) {
        float r;
        camera(clip, planes, (float)yaw);
        for (r = 1.0f; r < 60.0f; r *= 1.6f) {
            int k;
            for (k = 0; k < 16; k++) {
                float a = k * 6.2831853f / 16;
                n = beam(planes, sinf(a) * r, cosf(a) * r, out, 42);
                if (n % 3 || !all_on_screen(clip, planes, out, n)) bad++;
            }
        }
    }
    CHECK(bad == 0, "%d beams round the camera left a vertex off screen", bad);
    /* the fan never overruns cap */
    camera(clip, planes, 0);
    CHECK(beam(planes, 0.6f, -0.4f, out, 5) == 0, "clipped fan overran a 5-vertex cap");
}
