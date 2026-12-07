/* Tests: basketball physics for the hoops minigame (src/world3d/hoops.c): a guaranteed make from a
 * known release, a front-rim miss, a backboard bank shot, no tunnelling through the rim at max power,
 * the forgiving power meter and the 2/3-point line. */
#include "../src/world3d/hoops.h"
#include <math.h>
#include <stdio.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* Shoot from p at the meter-scaled ideal speed plus an aim offset; run 8 s. */
static void shot(const HoopGeom *g, const float p[3], float scale, float daim, Ball *b, int *first_hit) {
    float yaw, el = hoops_arc_deg(hoops_dist(g, p[0], p[2])), v[3];
    float s = hoops_ideal_speed(g, p, el, &yaw) * scale;
    int i;
    hoops_velocity(s, el, yaw + daim, v);
    ball_launch(b, p, v);
    if (first_hit) *first_hit = 0;
    for (i = 0; i < 480; i++) {
        int e = ball_step(b, g, 1.0f / 60.0f);
        if (first_hit && !*first_hit) *first_hit = e & (HB_RIM | HB_BOARD);
    }
}

static void test_make(const HoopGeom *g) {
    float p[3] = {0, 2.1f, -4.84f};          /* 4 m straight out, release at 2.1 m */
    float far3[3] = {3.5f, 2.1f, -0.84f - 6.06f};   /* 7 m on a 30 degree angle */
    Ball b;
    int i;
    shot(g, p, hoops_power_scale(HOOPS_SWEET), 0, &b, NULL);
    CHECK(b.scored && b.swish, "perfect release from 4 m: scored %d swish %d touched %d", b.scored, b.swish, b.touched);
    CHECK(ball_resting(&b) || b.p[1] < 0.5f, "ball back on the court after the make (y %.2f)", b.p[1]);
    shot(g, far3, hoops_power_scale(HOOPS_SWEET), 0, &b, NULL);
    CHECK(b.scored, "perfect release from 7 m: scored %d touched %d", b.scored, b.touched);
    for (i = -1; i <= 1; i++) {              /* anywhere in the sweet window still goes in */
        shot(g, p, hoops_power_scale(HOOPS_SWEET + i * HOOPS_SWEET_W * 0.95f), 0, &b, NULL);
        CHECK(b.scored, "sweet window edge %d from 4 m: scored %d", i, b.scored);
    }
    {   /* a ball dropped straight down the middle goes in and is slowed by the net */
        float q[3] = {g->rim[0], g->rim[1] + 1.0f, g->rim[2]}, v[3] = {0, 0, 0}, vmin = 0;
        int ev = 0;
        ball_launch(&b, q, v);
        for (i = 0; i < 120; i++) {
            ev |= ball_step(&b, g, 1.0f / 60.0f);
            if (b.in_net && b.v[1] < vmin) vmin = b.v[1];
        }
        CHECK(b.scored && b.swish && (ev & HB_NET), "drop through: scored %d swish %d events %d", b.scored, b.swish, ev);
    }
}

static void test_rim_out(const HoopGeom *g) {
    float p[3] = {0, 2.1f, -4.84f};
    Ball b;
    int first;
    shot(g, p, 0.975f, 0, &b, &first);      /* 2.5% short: catches the front rim and bounces out */
    CHECK(!b.scored && first == HB_RIM, "short shot: scored %d first hit %d (want rim)", b.scored, first);
    CHECK(b.p[2] < g->rim[2] - g->rim_r, "short shot ends in front of the hoop (z %.2f)", b.p[2]);
    shot(g, p, hoops_power_scale(0.25f), 0, &b, NULL);   /* way off the meter: air ball */
    CHECK(!b.scored && !(b.touched & (HB_RIM | HB_BOARD)), "weak shot is an air ball: touched %d", b.touched);
    shot(g, p, 1.0f, 3.0f, &b, &first);     /* 3 degrees wide clips the side of the rim */
    CHECK(!b.scored, "3 degrees wide misses (touched %d)", b.touched);
}

static void test_bank(const HoopGeom *g) {
    /* 45 degrees to the right, aimed at the rim's mirror image behind the board (slightly high) */
    HoopGeom m = *g;
    float p[3] = {2.6f, 2.1f, -0.84f - 2.6f}, yaw, v[3], el = 55.0f, s;
    Ball b;
    int i, first = 0;
    m.rim[2] = 2 * g->board_z - g->rim[2] - 0.07f;
    m.rim[1] += 0.1f;
    s = hoops_ideal_speed(&m, p, el, &yaw);
    hoops_velocity(s, el, yaw, v);
    ball_launch(&b, p, v);
    for (i = 0; i < 480; i++) {
        int e = ball_step(&b, g, 1.0f / 60.0f);
        if (!first) first = e & (HB_RIM | HB_BOARD);
    }
    CHECK(first == HB_BOARD && b.scored && !b.swish, "bank shot: first hit %d scored %d swish %d", first, b.scored, b.swish);
}

static void test_no_tunnel(const HoopGeom *g) {
    /* max power line drives straight at the front of the rim tube from several heights/angles */
    int k, through = 0, ok = 1;
    float worst = 1e9f;
    for (k = 0; k < 24; k++) {
        float dy = -0.05f + 0.1f * (k % 6) / 5.0f, dx = -0.15f + 0.3f * (k / 6) / 3.0f;
        float tgt[3] = {g->rim[0] + dx, g->rim[1] + dy, g->rim[2] - g->rim_r};
        float p[3] = {tgt[0], tgt[1], tgt[2] - 3.0f}, v[3] = {0, 0, 25.0f};   /* 25 m/s flat */
        Ball b;
        int i;
        ball_launch(&b, p, v);
        for (i = 0; i < 60; i++) {
            ball_step(&b, g, 1.0f / 60.0f);
            if (b.scored) through++;
        }
        if (b.min_rim_gap < worst) worst = b.min_rim_gap;
        if (!(b.touched & (HB_RIM | HB_BOARD))) ok = 0;
    }
    CHECK(ok, "every max-power line hits the rim or board");
    CHECK(through == 0, "no max-power line passes into the basket (%d)", through);
    CHECK(worst > -0.03f, "the ball never sinks into the rim tube (worst gap %.3f m)", worst);
    {   /* one huge dt is split into small sub-steps too */
        float p[3] = {0, g->rim[1], g->rim[2] - g->rim_r - 1.0f}, v[3] = {0, 0, 30.0f};
        Ball b;
        ball_launch(&b, p, v);
        ball_step(&b, g, 0.1f);
        CHECK((b.touched & HB_RIM) && b.p[2] < g->rim[2] - g->rim_r, "30 m/s in one 0.1 s step still bounces off (z %.2f)", b.p[2]);
    }
}

static void test_meter(void) {
    CHECK(fabsf(hoops_power_scale(HOOPS_SWEET) - HOOPS_SWEET_SCALE) < 1e-6f, "perfect power is the sweet scale");
    CHECK(fabsf(hoops_power_scale(HOOPS_SWEET + HOOPS_SWEET_W) - HOOPS_SWEET_SCALE) < 0.005f, "sweet window is forgiving");
    CHECK(hoops_power_scale(0.2f) < 0.85f && hoops_power_scale(1.0f) > 1.08f, "far off the meter is far off the target");
    CHECK(hoops_points(5.9f) == 2 && hoops_points(6.0f) == 3, "2 inside 6 m, 3 beyond");
}

/* Close-range shots: the game's elevation (hoops_shot_elev) keeps a positive launch speed and a
 * make from the minimum shooter distance, including the corner of the front boundary. */
static void test_close(const HoopGeom *g) {
    static const float SPOT[][2] = {{0, -1.3f}, {1.153f, -0.6f}, {-1.153f, -0.6f}, {0.9f, -0.95f}, {9.48f, -0.6f}};
    int k;
    for (k = 0; k < 5; k++) {
        float x = g->rim[0] + SPOT[k][0], z = g->rim[2] + SPOT[k][1], dx = g->rim[0] - x, dz = g->rim[2] - z;
        float d = sqrtf(dx * dx + dz * dz), p[3] = {x + dx / d * 0.25f, 2.15f, z + dz / d * 0.25f}, v[3], yaw, el, sp;
        Ball b;
        int i;
        el = hoops_shot_elev(g, p);
        sp = hoops_ideal_speed(g, p, el, &yaw);
        CHECK(sp > 0 && el <= HOOPS_MAX_ELEV, "spot %d: ideal launch speed %.2f at %.1f deg", k, sp, el);
        hoops_velocity(sp * hoops_power_scale(HOOPS_SWEET), el, yaw, v);
        ball_launch(&b, p, v);
        for (i = 0; i < 300 && !b.scored; i++) ball_step(&b, g, 1.0f / 60.0f);
        CHECK(b.scored, "spot %d (%.2f, %.2f): a perfect release goes in", k, SPOT[k][0], SPOT[k][1]);
    }
}

void test_hoops_all(void) {
    HoopGeom g;
    hoops_geom(&g, 0.15f);
    test_make(&g);
    test_rim_out(&g);
    test_bank(&g);
    test_no_tunnel(&g);
    test_meter();
    test_close(&g);
}
