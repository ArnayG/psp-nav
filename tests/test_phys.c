/* Free-roam physics tests: rope constraint, roof landing, wall sliding, no tunnelling, chunk roof heights. */
#include "../src/world3d/phys.h"
#include "../src/world3d/chunks.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define TCHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* A 10 x 10 m building (x 0..10, z 0..10) with a 12 m roof, on flat ground at y = 0. */
static const float BOX[] = {0, 0, 10, 0, 10, 10, 0, 10};
static PRing g_box = {BOX, 4, 1, 12.0f, 0, 0, 10, 10};
static const PRing *g_rings[1] = {&g_box};
static float flat(void *u, float x, float z) { (void)u; (void)x; (void)z; return 0; }
static PEnv env(void) { PEnv e; e.ground = flat; e.u = NULL; e.rings = g_rings; e.nrings = 1; return e; }

static int inside_box(const Player *p) { return p->pos[0] > 0 && p->pos[0] < 10 && p->pos[2] > 0 && p->pos[2] < 10 && p->pos[1] < 11.9f; }

static void test_rope(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    float worst = 0, maxx = -1e9f, minx = 1e9f;
    int i;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_GRAPPLE;
    phys_reset(&p, -30, 0, 30, 0);
    in.have_target = 1; in.target[0] = -30; in.target[1] = 40; in.target[2] = 50;   /* high anchor, open ground */
    in.fire = 1; in.fire_held = 1;
    for (i = 0; i < 600; i++) {                       /* 10 s of swinging, R held */
        float dx, dy, dz, L;
        phys_step(&p, &in, &t, &e, PHYS_DT);
        in.fire = 0;
        dx = p.pos[0] - p.anchor[0]; dy = p.pos[1] + 1.8f - p.anchor[1]; dz = p.pos[2] - p.anchor[2];
        L = sqrtf(dx * dx + dy * dy + dz * dz);
        if (L - p.rope_len > worst) worst = L - p.rope_len;
        if (p.pos[2] > maxx) maxx = p.pos[2];
        if (p.pos[2] < minx) minx = p.pos[2];
    }
    TCHECK(p.attached, "still attached while R held");
    TCHECK(worst < 0.02f, "rope length constraint holds (max stretch %.3f m)", worst);
    TCHECK(maxx - minx > 5, "pendulum actually swings (%.1f m)", maxx - minx);
    /* reel in with L */
    {
        float l0 = p.rope_len;
        in.reel = 1;
        for (i = 0; i < 60; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
        TCHECK(p.rope_len < l0 - 4, "L reels the line in (%.1f -> %.1f)", l0, p.rope_len);
        in.reel = 0;
    }
    /* release R: ballistic, momentum kept */
    {
        float v0[3];
        in.fire_held = 0;
        memcpy(v0, p.vel, sizeof(v0));
        phys_step(&p, &in, &t, &e, PHYS_DT);
        TCHECK(!p.attached, "release R detaches");
        TCHECK(fabsf(p.vel[2] - v0[2]) < 0.2f, "release keeps horizontal momentum (%.2f vs %.2f)", p.vel[2], v0[2]);
        for (i = 0; i < 600 && !p.on_ground; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
        TCHECK(p.on_ground && fabsf(p.pos[1]) < 1e-4f, "falls back to the ground (y %.2f)", p.pos[1]);
    }
}

static void test_roof(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_GRAPPLE;
    phys_reset(&p, 5, 20, 5, 0);
    p.on_ground = 0;
    for (i = 0; i < 300; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.on_ground && p.on_roof && fabsf(p.pos[1] - 12.0f) < 1e-4f, "lands on the roof at top (y %.3f roof %d)", p.pos[1], p.on_roof);
    /* walk on the roof, then off its east edge: falls to the ground outside */
    p.gear = GEAR_WALK;
    in.ax = 1; in.cam_yaw = 0; in.sprint = 1;
    for (i = 0; i < 30; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.on_roof && fabsf(p.pos[1] - 12.0f) < 1e-4f && p.pos[0] > 5.5f, "walks on the roof (x %.2f y %.2f)", p.pos[0], p.pos[1]);
    for (i = 0; i < 240; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.pos[0] > 10 && p.on_ground && !p.on_roof && fabsf(p.pos[1]) < 1e-4f, "walks off the edge and falls (x %.2f y %.2f)", p.pos[0], p.pos[1]);
    /* zip to a roof corner from the ground and end up standing on the roof */
    memset(&in, 0, sizeof(in));
    p.gear = GEAR_GRAPPLE;
    phys_reset(&p, 20, 0, 5, 270);
    in.have_target = 1; in.target[0] = 10; in.target[1] = 12; in.target[2] = 5;
    in.jump = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);    /* jump */
    in.jump = 0;
    for (i = 0; i < 10; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    in.jump = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);    /* mid-air: zip */
    in.jump = 0;
    TCHECK(p.zipping, "mid-air cross starts a zip");
    for (i = 0; i < 300; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.on_roof && fabsf(p.pos[1] - 12.0f) < 1e-4f, "zip ends on the roof (x %.2f y %.2f)", p.pos[0], p.pos[1]);
}

static void test_walls(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i, ever_inside = 0;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    /* bike at sprint speed straight into the west wall: never inside, loses speed */
    p.gear = GEAR_BIKE;
    phys_reset(&p, -30, 0, 5, 90);
    p.bike_v = 13;
    in.ay = -1; in.sprint = 1; in.cam_yaw = 90;
    for (i = 0; i < 240; i++) { phys_step(&p, &in, &t, &e, PHYS_DT); ever_inside |= inside_box(&p); }
    TCHECK(!ever_inside && p.pos[0] <= -PHYS_RADIUS + 0.01f, "no tunnelling at 13 m/s (x %.3f)", p.pos[0]);
    TCHECK(fabsf(p.bike_v) < 1.0f, "head-on wall hit stops the bike (v %.2f)", p.bike_v);
    /* a much faster object (zip speed x2) still can't pass through */
    phys_reset(&p, -30, 0, 5, 90);
    p.gear = GEAR_WALK;
    ever_inside = 0;
    memset(&in, 0, sizeof(in));
    for (i = 0; i < 120; i++) { p.vel[0] = 50; p.vel[2] = 0; phys_step(&p, &in, &t, &e, PHYS_DT); ever_inside |= inside_box(&p); }
    TCHECK(!ever_inside, "no tunnelling at 50 m/s");
    /* glancing hit while flying: horizontal motion into the wall stops, sliding along it continues */
    phys_reset(&p, -3, 3, 2, 45);
    p.gear = GEAR_GRAPPLE;
    p.on_ground = 0;
    p.vel[0] = 10; p.vel[2] = 6; p.vel[1] = 2;
    for (i = 0; i < 30; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.pos[0] <= -PHYS_RADIUS + 0.01f && p.pos[2] > 4 && fabsf(p.vel[0]) < 0.5f && p.vel[2] > 3,
           "slides along the wall (x %.2f z %.2f vx %.2f vz %.2f)", p.pos[0], p.pos[2], p.vel[0], p.vel[2]);
}

static void test_bike(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i;
    float yaw0;
    phys_defaults(&t);
    e.nrings = 0;
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_BIKE;
    phys_reset(&p, 0, 0, 0, 0);
    in.ay = -1;
    for (i = 0; i < 900; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(fabsf(p.bike_v - t.bike_speed) < 0.05f, "top speed %.2f", p.bike_v);
    in.sprint = 1;
    for (i = 0; i < 900; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(fabsf(p.bike_v - t.bike_sprint) < 0.05f, "sprint speed %.2f", p.bike_v);
    in.ax = 1;
    yaw0 = p.yaw;
    phys_step(&p, &in, &t, &e, PHYS_DT);
    {
        float fast = fmodf(p.yaw - yaw0 + 360, 360);
        Player q = p;
        q.bike_v = 2;
        yaw0 = q.yaw;
        in.sprint = 0; in.ay = 0;
        phys_step(&q, &in, &t, &e, PHYS_DT);
        TCHECK(fmodf(q.yaw - yaw0 + 360, 360) > fast * 1.5f, "turn rate falls with speed");
    }
    in.ax = 0; in.ay = 1; in.sprint = 0;
    for (i = 0; i < 300; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.bike_v < 0 && p.bike_v >= -2.5f, "brakes then slowly reverses (v %.2f)", p.bike_v);
}

/* Roof heights for colliders with top_dm = 0 come from building vertices (this or a neighbour chunk).
 * Some rings at the edge of the streamed area keep has_top = 0 until their mesh chunk loads. */
void test_chunk_tops(const char *path) {
    ChunkCache c;
    char err[128];
    int range[4] = {-64, -64, 64, 64}, i, k, n = 0, known = 0, ok = 1;
    if (cc_open(&c, path, 128, range, 64u << 20, err, sizeof(err)) != 0) { TCHECK(0, "cc_open %s: %s", path, err); return; }
    cc_stream(&c, 0, 0, 300, 64, 1);
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &c.slot[i];
        if (!w->used) continue;
        for (k = 0; k < w->ncols; k++) {
            n++;
            if (w->cols[k].has_top) {
                known++;
                if (!(w->cols[k].top > -100 && w->cols[k].top < 300)) ok = 0;
            }
            if (w->cols[k].x0 > w->cols[k].x1) ok = 0;
        }
    }
    TCHECK(n > 0, "colliders loaded");
    TCHECK(known * 100 >= n * 85, "roof height known for %d of %d colliders", known, n);
    TCHECK(ok, "roof heights plausible");
    cc_close(&c);
}

void test_phys_all(const char *chunks_path) {
    test_rope();
    test_roof();
    test_walls();
    test_bike();
    if (chunks_path) test_chunk_tops(chunks_path);
}
