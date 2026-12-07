/* Tests: minimap maths (src/ui/minimap_math.c): world <-> minimap transform, edge-arrow clamping,
 * zoom by speed, texture refresh rule, texture UVs and the equivalent map zoom. */
#include "../src/ui/minimap.h"
#include <math.h>
#include <stdio.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define NEAR(a, b, eps) (fabs((double)(a) - (double)(b)) <= (eps))

static void test_transform(void) {
    float sx, sy, dx, dz;
    int i;
    /* north-up: east is right, south (+z) is down */
    mm_to_screen(10, 0, 0, 2, &sx, &sy);
    CHECK(NEAR(sx, 20, 1e-4) && NEAR(sy, 0, 1e-4), "north-up east %f %f", sx, sy);
    mm_to_screen(0, -10, 0, 2, &sx, &sy);
    CHECK(NEAR(sx, 0, 1e-4) && NEAR(sy, -20, 1e-4), "north-up north is up %f %f", sx, sy);
    /* heading-up facing east (90): a point east of the player is straight up, north is to the left */
    mm_to_screen(10, 0, 90, 1, &sx, &sy);
    CHECK(NEAR(sx, 0, 1e-4) && NEAR(sy, -10, 1e-4), "facing east: east is up %f %f", sx, sy);
    mm_to_screen(0, -10, 90, 1, &sx, &sy);
    CHECK(NEAR(sx, -10, 1e-4) && NEAR(sy, 0, 1e-4), "facing east: north is left %f %f", sx, sy);
    /* facing south (180): north is down, east is left */
    mm_to_screen(0, -10, 180, 1, &sx, &sy);
    CHECK(NEAR(sx, 0, 1e-4) && NEAR(sy, 10, 1e-4), "facing south: north is down %f %f", sx, sy);
    mm_to_screen(10, 0, 180, 1, &sx, &sy);
    CHECK(NEAR(sx, -10, 1e-4) && NEAR(sy, 0, 1e-4), "facing south: east is left %f %f", sx, sy);
    /* the point straight ahead along any heading lands straight up */
    for (i = 0; i < 360; i += 15) {
        float a = i * 0.01745329252f;
        mm_to_screen(sinf(a) * 50, -cosf(a) * 50, (float)i, 0.5f, &sx, &sy);
        CHECK(NEAR(sx, 0, 1e-3) && NEAR(sy, -25, 1e-3), "ahead at heading %d: %f %f", i, sx, sy);
    }
    /* inverse */
    for (i = 0; i < 360; i += 37) {
        mm_to_screen(-37.5f, 81.25f, (float)i, 0.23f, &sx, &sy);
        mm_from_screen(sx, sy, (float)i, 0.23f, &dx, &dz);
        CHECK(NEAR(dx, -37.5, 1e-3) && NEAR(dz, 81.25, 1e-3), "round trip at %d: %f %f", i, dx, dz);
    }
    /* scale: the disc radius in px is radius_m * ppm */
    mm_to_screen(150, 0, 0, MM_SCREEN_R / 150.0f, &sx, &sy);
    CHECK(NEAR(sx, MM_SCREEN_R, 1e-3), "150 m maps to the rim on foot: %f", sx);
    mm_from_screen(1, 1, 0, 0, &dx, &dz);
    CHECK(dx == 0 && dz == 0, "zero scale is safe");
}

static void test_edge(void) {
    float ex, ey, a;
    CHECK(mm_edge_clamp(3, -4, 10, &ex, &ey, &a) == 0 && ex == 3 && ey == -4, "inside is unchanged");
    CHECK(mm_edge_clamp(0, -10, 10, &ex, &ey, &a) == 0, "on the rim counts as inside");
    CHECK(mm_edge_clamp(0, -100, 30, &ex, &ey, &a) == 1 && NEAR(ex, 0, 1e-4) && NEAR(ey, -30, 1e-4) && NEAR(a, 0, 1e-3),
          "straight up clamps to the top, arrow 0: %f %f %f", ex, ey, a);
    CHECK(mm_edge_clamp(60, 0, 30, &ex, &ey, &a) == 1 && NEAR(ex, 30, 1e-4) && NEAR(ey, 0, 1e-4) && NEAR(a, 90, 1e-3),
          "right: arrow 90: %f %f %f", ex, ey, a);
    CHECK(mm_edge_clamp(0, 45, 30, &ex, &ey, &a) == 1 && NEAR(ey, 30, 1e-4) && NEAR(a, 180, 1e-3), "down: arrow 180 (%f)", a);
    CHECK(mm_edge_clamp(-45, 0, 30, &ex, &ey, &a) == 1 && NEAR(ex, -30, 1e-4) && NEAR(a, 270, 1e-3), "left: arrow 270 (%f)", a);
    CHECK(mm_edge_clamp(40, -40, 20, &ex, &ey, &a) == 1 && NEAR(sqrt(ex * ex + ey * ey), 20, 1e-3) && NEAR(a, 45, 1e-3) &&
          NEAR(ex, -ey, 1e-4), "diagonal keeps its direction: %f %f %f", ex, ey, a);
    CHECK(mm_edge_clamp(-1000, -1, 30, &ex, &ey, &a) == 1 && a > 270 && a < 271, "just above left: %f", a);
    CHECK(mm_edge_clamp(0, 0, 30, &ex, &ey, &a) == 0 && a == 0, "centre: no direction, no NaN");
}

static void test_zoom(void) {
    float r = 0;
    int i;
    CHECK(mm_radius_for_speed(0) == MM_RADIUS_WALK && mm_radius_for_speed(1.6f) == MM_RADIUS_WALK, "walking: 150 m");
    CHECK(mm_radius_for_speed(NAN) == MM_RADIUS_WALK, "NaN speed: walking radius");
    CHECK(mm_radius_for_speed(13) > 200 && mm_radius_for_speed(13) < 300, "bike sprint widens: %f", mm_radius_for_speed(13));
    CHECK(mm_radius_for_speed(100) == MM_RADIUS_MAX, "fast car: capped at %f", mm_radius_for_speed(100));
    CHECK(mm_radius_for_speed(20) < mm_radius_for_speed(30), "monotonic");
    CHECK(mm_smooth(0, 150, 1, 0.016f) == 150, "first frame jumps to the target");
    r = 150;
    for (i = 0; i < 30; i++) r = mm_smooth(r, 400, 1.0f, 1.0f / 60);
    CHECK(r > 150 && r < 250, "half a second of smoothing moves part way: %f", r);
    for (i = 0; i < 600; i++) r = mm_smooth(r, 400, 1.0f, 1.0f / 60);
    CHECK(NEAR(r, 400, 1), "settles: %f", r);
}

static void test_refresh(void) {
    MmTexView t = {0, 0, 0, 0, 0};
    float u, v;
    CHECK(mm_needs_refresh(&t, 0, 0, 150) == 1, "no texture yet: refresh");
    t.valid = 1; t.cx = 100; t.cz = -50; t.radius_m = 150; t.half_m = 150 * MM_TEX_SCALE;
    CHECK(mm_needs_refresh(&t, 100, -50, 150) == 0, "same spot: keep");
    CHECK(mm_needs_refresh(&t, 120, -50, 150) == 0, "20 m away: keep");
    CHECK(mm_needs_refresh(&t, 100, -50 + 150 * MM_SLACK_MOVE + 1, 150) == 1, "past the move slack: refresh");
    CHECK(mm_needs_refresh(&t, 100, -50, 150 * MM_SLACK_GROW + 1) == 1, "zoomed out: refresh");
    CHECK(mm_needs_refresh(&t, 100, -50, 150 * MM_SLACK_SHRINK - 1) == 1, "zoomed in: refresh");
    /* whatever is kept, the visible circle stays inside the rendered square */
    CHECK(MM_SLACK_MOVE + MM_SLACK_GROW <= MM_TEX_SCALE, "slack fits the texture margin");
    mm_uv(&t, 100, -50, &u, &v);
    CHECK(NEAR(u, 0.5, 1e-6) && NEAR(v, 0.5, 1e-6), "centre uv");
    mm_uv(&t, 100 - t.half_m, -50 - t.half_m, &u, &v);
    CHECK(NEAR(u, 0, 1e-6) && NEAR(v, 0, 1e-6), "north-west corner is uv 0,0");
    mm_uv(&t, 100 + t.half_m, -50, &u, &v);
    CHECK(NEAR(u, 1, 1e-6) && NEAR(v, 0.5, 1e-6), "east edge is u 1");
}

static void test_equiv_zoom(void) {
    /* z16 at the equator: 256 * 2^16 px per 40075 km */
    float z = mm_equiv_zoom((float)(256.0 * 65536.0 / 40075016.686), 0);
    CHECK(NEAR(z, 16, 1e-3), "equator z16: %f", z);
    z = mm_equiv_zoom(MM_TEX / (2 * MM_RADIUS_WALK * MM_TEX_SCALE), 37.43);
    CHECK(z > 15 && z < 15.6, "walking at Stanford is about z15.3: %f", z);
    CHECK(mm_equiv_zoom(0, 37) == 0, "zero scale");
}

void test_minimap_all(void) {
    test_transform();
    test_edge();
    test_zoom();
    test_refresh();
    test_equiv_zoom();
}
