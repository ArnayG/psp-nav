/* Free-roam physics tests: rope constraint, roof landing, wall sliding, no tunnelling, chunk roof heights. */
#include "../src/world3d/phys.h"
#include "../src/world3d/chase_camera.h"
#include "../src/world3d/camera_geometry.h"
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
static PEnv env(void) { return (PEnv){.ground = flat, .rings = g_rings, .nrings = 1}; }

static int inside_box(const Player *p) { return p->pos[0] > 0 && p->pos[0] < 10 && p->pos[2] > 0 && p->pos[2] < 10 && p->pos[1] < 11.9f; }

static void test_rope(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    float worst = 0, maxx = -1e9f, minx = 1e9f, peak_tension = 0;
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
        peak_tension = fmaxf(peak_tension, p.rope_tension);
        in.fire = 0;
        dx = p.pos[0] - p.anchor[0]; dy = p.pos[1] + 1.8f - p.anchor[1]; dz = p.pos[2] - p.anchor[2];
        L = sqrtf(dx * dx + dy * dy + dz * dz);
        if (L - p.rope_len > worst) worst = L - p.rope_len;
        if (p.pos[2] > maxx) maxx = p.pos[2];
        if (p.pos[2] < minx) minx = p.pos[2];
    }
    TCHECK(p.attached, "still attached while R held");
    TCHECK(peak_tension > 0 && peak_tension <= 1, "rope load supplies a normalized sound parameter");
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
        TCHECK(p.rope_tension == 0, "release clears rope tension");
        TCHECK(fabsf(p.vel[2] - v0[2]) < 0.2f, "release keeps horizontal momentum (%.2f vs %.2f)", p.vel[2], v0[2]);
        for (i = 0; i < 600 && !p.on_ground; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
        TCHECK(p.on_ground && fabsf(p.pos[1]) < 1e-4f, "falls back to the ground (y %.2f)", p.pos[1]);
        TCHECK(p.landing_speed > 0 && p.vel[1] == 0, "terrain landing captures downward speed before clamping");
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
    for (i = 0; i < 300 && !p.on_ground; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.on_ground && p.on_roof && fabsf(p.pos[1] - 12.0f) < 1e-4f, "lands on the roof at top (y %.3f roof %d)", p.pos[1], p.on_roof);
    TCHECK(p.landing_speed > 10 && p.vel[1] == 0, "roof landing captures downward speed before clamping");
    phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.landing_speed == 0, "roof impact is reported for one step");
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
    phys_step(&p, &in, &t, &e, PHYS_DT);    /* mid-air, no line: just a (wasted) jump press */
    in.jump = 0;
    TCHECK(!p.zipping && !p.attached, "mid-air cross without a line does not grapple");
    in.fire = 1; in.fire_held = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);    /* R: attach */
    in.fire = 0;
    in.jump = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);    /* on the line: zip */
    in.jump = 0;
    TCHECK(p.zipping, "cross on the line starts a zip");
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

/* ---- regression tests for the glitches found by tests/phys_stress.c on real zones ---- */
static float slope02(void *u, float x, float z) { (void)u; (void)x; return -0.2f * z; }   /* rises to the north */

static void test_glitches(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i;
    float worst, px, pz;
    phys_defaults(&t);

    /* walking off a roof edge: the body used to be pushed 0.24 m sideways in one frame once it dropped
     * below the roof (it was still 0.6 m deep in the wall below); now it stays on until mostly clear */
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    phys_reset(&p, 9.0f, 12.0f, 5, 90);
    p.on_roof = 1;
    in.ax = 1;
    worst = 0; px = p.pos[0];
    for (i = 0; i < 120; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        if (fabsf(p.pos[0] - px) > worst) worst = fabsf(p.pos[0] - px);
        px = p.pos[0];
    }
    TCHECK(worst < 0.08f, "no sideways snap stepping off a roof edge (max %.3f m/step)", worst);
    TCHECK(p.pos[0] > 10.5f, "...and the walker does fall off (x %.2f)", p.pos[0]);

    /* the roof still holds you with your centre within PHYS_FOOT of the edge */
    {
        int roof;
        float f = phys_floor(&e, 10.3f, 5, 12.0f, &roof);
        TCHECK(roof && f == 12.0f, "roof support reaches past the edge (%.2f %d)", f, roof);
        f = phys_floor(&e, 10.6f, 5, 12.0f, &roof);
        TCHECK(!roof && f == 0.0f, "...but not further than PHYS_FOOT (%.2f %d)", f, roof);
    }

    /* drops bigger than a step are a fall, not a one-frame teleport down */
    {
        static const float LOW[] = {20, 0, 30, 0, 30, 10, 20, 10};
        static PRing low = {LOW, 4, 1, 0.5f, 20, 0, 30, 10};
        const PRing *rs[1] = {&low};
        PEnv e2 = e;
        float maxdy = 0, py;
        e2.rings = rs; e2.nrings = 1;
        memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
        phys_reset(&p, 29.0f, 0.5f, 5, 90);
        in.ax = 1;
        py = p.pos[1];
        for (i = 0; i < 120; i++) { phys_step(&p, &in, &t, &e2, PHYS_DT); if (py - p.pos[1] > maxdy) maxdy = py - p.pos[1]; py = p.pos[1]; }
        TCHECK(maxdy < 0.2f && p.pos[1] == 0.0f, "0.5 m ledge: falls down smoothly (max drop %.3f m/step)", maxdy);
    }

    /* long grapple line: the auto-reel used to run at (length - target) / 1 s (60 m/s on a 70 m line) and
     * drag the body by position, >1 m per frame, building up 100+ m/s; now capped and velocity driven */
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_GRAPPLE;
    phys_reset(&p, -60, 0, 60, 0);
    in.have_target = 1; in.target[0] = -60; in.target[1] = 40; in.target[2] = 0;   /* 72 m away */
    in.fire = 1; in.fire_held = 1;
    worst = 0; px = p.pos[0]; pz = p.pos[2];
    {
        float vmax = 0, py = p.pos[1];
        for (i = 0; i < 300; i++) {
            float d, v;
            phys_step(&p, &in, &t, &e, PHYS_DT);
            in.fire = 0;
            d = sqrtf((p.pos[0] - px) * (p.pos[0] - px) + (p.pos[1] - py) * (p.pos[1] - py) + (p.pos[2] - pz) * (p.pos[2] - pz));
            v = sqrtf(p.vel[0] * p.vel[0] + p.vel[1] * p.vel[1] + p.vel[2] * p.vel[2]);
            if (d > worst) worst = d;
            if (v > vmax) vmax = v;
            px = p.pos[0]; py = p.pos[1]; pz = p.pos[2];
        }
        TCHECK(p.reel_rate <= 16.0f + 1e-3f, "auto-reel speed capped (%.1f m/s)", p.reel_rate);
        TCHECK(worst < 0.75f, "no rope yank: max %.2f m per step", worst);
        TCHECK(vmax <= 40.0f + 1e-3f, "speed stays under the cap (%.1f m/s)", vmax);
    }

    /* rope through a building corner: the correction is spread over steps, never metres at once */
    {
        memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
        p.gear = GEAR_GRAPPLE;
        phys_reset(&p, -1.0f, 4.0f, 14.0f, 0);
        p.on_ground = 0;
        p.attached = 1; p.anchor[0] = 14; p.anchor[1] = 13; p.anchor[2] = -4;   /* line runs through the box */
        p.rope_len = p.rope_target = 12; p.reel_rate = 4;
        in.fire_held = 1;
        worst = 0; px = p.pos[0]; pz = p.pos[2];
        for (i = 0; i < 60; i++) {
            float d;
            phys_step(&p, &in, &t, &e, PHYS_DT);
            d = sqrtf((p.pos[0] - px) * (p.pos[0] - px) + (p.pos[2] - pz) * (p.pos[2] - pz));
            if (d > worst) worst = d;
            px = p.pos[0]; pz = p.pos[2];
            TCHECK(!inside_box(&p), "rope never pulls the body into the building (step %d)", i);
        }
        TCHECK(worst < 0.75f, "rope round a corner: max %.2f m per step", worst);
    }

    /* bike nose-first into a wall: the front wheel stays out (it used to poke 0.3 m into cars) */
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_BIKE;
    phys_reset(&p, -6, 0, 5, 90);
    p.bike_v = 9;
    in.ay = -1; in.cam_yaw = 90;
    for (i = 0; i < 120; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.pos[0] + BIKE_FRONT <= -BIKE_WHEEL_R + 0.02f, "front wheel stays out of the wall (wheel x %.2f)", p.pos[0] + BIKE_FRONT);
    /* glancing scrape: the bike turns along the wall and keeps most of its speed */
    phys_reset(&p, -1.5f, 0, 1, 160);           /* 20 deg off the wall line */
    p.bike_v = 9;
    in.cam_yaw = 160;
    for (i = 0; i < 40; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.bike_v > 6 && p.pos[2] > 3, "glancing scrape keeps speed along the wall (v %.1f z %.1f)", p.bike_v, p.pos[2]);

    /* bike on a 20 % slope: pitched with the ground, both tyres on it */
    {
        PEnv e3 = e;
        e3.ground = slope02; e3.nrings = 0;
        memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
        p.gear = GEAR_BIKE;
        phys_reset(&p, 0, 0, 0, 0);                      /* facing north = uphill */
        for (i = 0; i < 60; i++) phys_step(&p, &in, &t, &e3, PHYS_DT);
        {
            float pr = p.pitch * 0.01745329f, fz = p.pos[2];
            float front_y = p.ride_y + sinf(pr) * BIKE_FRONT, rear_y = p.ride_y - sinf(pr) * BIKE_REAR;
            float gf = slope02(NULL, 0, fz - BIKE_FRONT), gr = slope02(NULL, 0, fz + BIKE_REAR);
            TCHECK(fabsf(p.pitch - 11.31f) < 0.5f, "pitch follows a 20%% slope (%.2f deg)", p.pitch);
            TCHECK(fabsf(front_y - gf) < 0.03f && fabsf(rear_y - gr) < 0.03f, "both tyres on the slope (front %.3f/%.3f rear %.3f/%.3f)",
                   front_y, gf, rear_y, gr);
        }
    }

    /* corner between two buildings that touch: resolves without leaving the body inside either */
    {
        static const float B2[] = {10, 2, 20, 2, 20, 12, 10, 12};
        static PRing b2 = {B2, 4, 1, 6, 10, 2, 20, 12};
        const PRing *rs[2] = {&g_box, &b2};
        float x = 9.8f, z = 10.3f;
        PEnv e2 = e;
        e2.rings = rs; e2.nrings = 2;
        phys_collide(&e2, &x, &z, 0, PHYS_RADIUS, NULL, NULL);
        TCHECK(phys_ring_dist(&g_box, x, z) >= PHYS_RADIUS - 0.01f && phys_ring_dist(&b2, x, z) >= PHYS_RADIUS - 0.01f &&
               !phys_in_ring(&g_box, x, z) && !phys_in_ring(&b2, x, z), "inner corner of two buildings resolves (%.2f, %.2f)", x, z);
    }

    /* camera ignores small props, the grapple's LOS test too */
    {
        static const float MB[] = {0, 0, 0.3f, 0, 0.3f, 0.6f, 0, 0.6f};
        static PRing mb = {MB, 4, 1, 1.35f, 0, 0, 0.3f, 0.6f};
        const PRing *rs[1] = {&mb};
        PEnv e2 = e;
        e2.rings = rs; e2.nrings = 1;
        TCHECK(phys_solid(&e2, 0.15f, 1.0f, 0.3f) && !phys_solid_big(&e2, 0.15f, 1.0f, 0.3f, 1.2f), "small props: solid, but not for the camera");
    }

    /* terrain sampler matches the drawn mesh: triangles split along (i,j)-(i+1,j+1), every 2nd node */
    {
        static const short dm[9] = {0, 0, 100, 0, 0, 0, 0, 0, 0};   /* 3x3, cell 4, node (2,0) = 10 m */
        float h1 = phys_mesh_height(dm, 3, 3, 0, 0, 4, 2, 6, 2);     /* u .75 v .25: upper triangle */
        float h2 = phys_mesh_height(dm, 3, 3, 0, 0, 4, 2, 2, 6);     /* u .25 v .75: lower triangle */
        TCHECK(fabsf(h1 - 5.0f) < 1e-4f && fabsf(h2 - 0.0f) < 1e-4f, "mesh-exact terrain height (%.3f %.3f)", h1, h2);
        TCHECK(phys_mesh_height(dm, 3, 3, 0, 0, 4, 2, -50, -50) == 0 && phys_mesh_height(NULL, 3, 3, 0, 0, 4, 2, 1, 1) == 0,
               "edge clamp and no data");
    }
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

static int sample_roof(void *cache, float x, float z, float max_y, PRoofHit *hit) {
    return cc_roof_sample(cache, x, z, max_y, hit);
}

static int camera_roof(void *u, float x, float z, float max_y, PRoofHit *hit) {
    const CameraGeometry *geometry = u;
    return sample_roof((void *)geometry->chunks, x, z, max_y, hit);
}

static void test_gable_camera(ChunkCache *c, const PRing *ring) {
    CameraGeometry geometry = {NULL, c, 1, 0};
    const PRing *rings[] = {ring};
    const PEnv e = {.ground = flat, .u = &geometry, .rings = rings, .nrings = 1, .roof = camera_roof, .camera = camera_geometry_query};
    const float rear[] = {0, 0, 1};
    int i;
    for (i = -4; i <= 4; i++) {
        ChaseCamera cam = {0};
        float pivot[] = {128.0f + i * 0.25f, 11, 0}, eye[3];
        float a = -i * 0.02f, dir[] = {sinf(a), 0, cosf(a)};
        float near = chase_camera_step(&cam, &e, pivot, dir, 10, 1.8f, .5f, .6f, PHYS_DT, eye);
        TCHECK(eye[2] < 3.8f && near < .2f, "orbit catches gable above the eave at seam offset %d", i);
        TCHECK(phys_clearance(&e, eye, 1) >= (near + CHASE_NEAR_PAD) * 1.8f,
               "gable leaves room for padded near-plane corners");
        pivot[1] = 12.5f;
        TCHECK(phys_sphere_cast(&e, pivot, dir, 10, .25f) == 10, "orbital ray clears the ridge");
    }
    TCHECK(phys_sphere_cast(&e, (float[]){128, 14, 8}, (float[]){0, -1, 0}, 6, .25f) < 1.8f,
           "descending camera contacts the pitched surface at the seam");
    TCHECK(phys_clearance(&e, (float[]){128, 11, 3.8f}, 1) < .21f &&
           phys_sphere_cast(&e, (float[]){128, 11, 8}, rear, 3, .25f) == 0,
           "gable face reduces eye clearance and detects a start inside the roof");
}

void test_pitched_roofs(const char *path) {
    static ChunkCache c;
    const int range[] = {-2, 0, 1, 0};
    char err[128];
    const PRing *rings[5];
    PEnv e = {.ground = flat, .u = &c, .rings = rings, .nrings = 5, .roof = sample_roof};
    Player p = {0};
    Tunables t;
    PInput in = {0};
    WChunk *w, *old, *damaged;
    int i, on_roof, sliding = 0, steep_grounded = 0;
    float peak = 0, pitch = 0;
    if (cc_open(&c, path, 128, range, 4u << 20, err, sizeof(err)) != 0) {
        TCHECK(0, "open pitched roof fixture: %s", err);
        return;
    }
    for (i = 1; i <= 5; i++) cc_update(&c, 64, 32, 200, i);
    w = cc_get(&c, 0, 0);
    old = cc_get(&c, -1, 0);
    damaged = cc_get(&c, -2, 0);
    TCHECK(w && w->ncols == 3 && old && old->ncols == 1 && damaged && damaged->ncols == 1,
           "stream both minor versions and chunk with a truncated companion");
    if (!w || w->ncols != 3 || !old || old->ncols != 1 || !damaged || damaged->ncols != 1) {
        cc_close(&c);
        return;
    }
    for (i = 0; i < w->ncols; i++) rings[i] = &w->cols[i];
    rings[3] = &old->cols[0];
    rings[4] = &damaged->cols[0];
    test_gable_camera(&c, rings[0]);

    TCHECK(phys_floor(&e, 126, 8, 20, &on_roof) == 11 && on_roof, "west gable plane");
    TCHECK(phys_floor(&e, 130, 8, 20, NULL) == 11, "east gable plane in neighbouring chunk");
    TCHECK(fabsf(phys_floor(&e, 127.99f, 8, 20, NULL) - 12) < 0.01f &&
           phys_floor(&e, 128, 8, 20, NULL) == 12, "continuous gable ridge across chunk seam");
    TCHECK(phys_floor(&e, 127, 8, 10, &on_roof) == 0 && !on_roof, "no floor above step reach");
    TCHECK(fabsf(phys_floor(&e, 124.5f, 8, 20, NULL) - 10.25f) < 0.001f, "gable eave uses its plane");
    TCHECK(phys_floor(&e, 39, 48, 20, NULL) == 10.5f, "hip end plane");
    TCHECK(phys_floor(&e, 44, 46, 20, NULL) == 11, "hip long plane");
    TCHECK(phys_floor(&e, 44, 48, 20, NULL) == 12, "hip ridge");
    TCHECK(phys_floor(&e, 37.8f, 48, 20, NULL) == 0, "replaced legacy cap is absent outside the hip");
    TCHECK(phys_floor(&e, -15, 8, 20, &on_roof) == 12 && on_roof, "old chunk retains its flat roof");
    TCHECK(phys_floor(&e, -143, 8, 20, &on_roof) == 12 && on_roof, "invalid companion retains the whole legacy cap");
    TCHECK(phys_floor(&e, 44, 50, 20, NULL) == 16 && phys_floor(&e, 44, 50, 12, NULL) == 11,
           "stacked roof planes use the highest reachable surface");

    phys_defaults(&t);
    phys_reset(&p, 126, 16, 8, 90);
    p.on_ground = 0;
    for (i = 0; i < 120 && !p.on_ground; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.on_ground && p.on_roof && p.pos[1] == 11, "airborne player lands on gable plane");

    phys_reset(&p, 124.5f, 10.25f, 8, 90);
    phys_set_gear(&p, GEAR_BIKE);
    in.ay = -1;
    for (i = 0; i < 125; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        peak = fmaxf(peak, p.pos[1]);
        pitch = fmaxf(pitch, p.pitch);
    }
    TCHECK(p.on_ground && p.on_roof && p.pos[0] > 128 && peak > 11.95f && pitch > 20,
           "bike pedals over the ridge (x %.2f, max y %.2f, max pitch %.2f)", p.pos[0], peak, pitch);

    phys_set_gear(&p, GEAR_WALK);
    phys_reset(&p, 70, 17, 56, 0);
    p.on_ground = 0;
    in.ay = 0;
    for (i = 0; i < 240 && !(p.on_ground && p.pos[1] == 0); i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        if (p.on_roof) {
            sliding |= p.vel[0] < -0.1f;
            steep_grounded |= p.on_ground;
        }
    }
    TCHECK(sliding && !steep_grounded, "steep roof makes contact and slides downhill without traction");
    TCHECK(p.on_ground && p.pos[1] == 0 && p.pos[0] < 65, "steep slide carries player over the eave");
    cc_close(&c);
}

/* Footstep surface cue on the SYNTHETIC test zone only (its path at z = 0 is painted, z = 5 is
 * bare terrain); real zones (test_chunk_tops on the built data zones) have arbitrary paint there. */
static void test_pavement(const char *path) {
    ChunkCache c;
    char err[128];
    int range[4] = {-64, -64, 64, 64};
    if (cc_open(&c, path, 128, range, 64u << 20, err, sizeof(err)) != 0) { TCHECK(0, "cc_open %s: %s", path, err); return; }
    cc_stream(&c, 0, 0, 300, 64, 1);
    TCHECK(cc_is_paved(&c, 25, 1) && cc_is_paved(&c, 25, -1), "painted path is paved across the chunk boundary");
    TCHECK(!cc_is_paved(&c, 25, 5), "unpainted terrain uses the grass cue");
    cc_close(&c);
}

static void test_chase_corridor(void) {
    static const float left[] = {-2, -10, -0.72f, -10, -0.72f, 10, -2, 10};
    static const float right[] = {0.72f, -10, 2, -10, 2, 10, 0.72f, 10};
    static const PRing walls[] = {
        {left, 4, 0, 0, -2, -10, -0.72f, 10},
        {right, 4, 1, 3, 0.72f, -10, 2, 10}
    };
    const PRing *rings[] = {&walls[0], &walls[1]};
    PEnv e = {.ground = flat, .rings = rings, .nrings = 2};
    ChaseCamera cam = {0};
    const float pivot[] = {0, 1.4f, 0}, rear[] = {0, 0, 1}, side[] = {-1, 0, 0};
    const float corner_scale = 1.85f;
    float eye[3], near, pulled, expected;
    int i;

    near = chase_camera_step(&cam, &e, pivot, rear, 6, corner_scale, 0.5f, 0.6f, PHYS_DT, eye);
    TCHECK(cam.distance == 6 && !cam.hide_avatar, "clear boom down corridor");
    TCHECK(near >= 0.11f && near < 0.5f && (near + CHASE_NEAR_PAD) * corner_scale < 0.72f,
           "parallel wall narrows near plane to %.3f m", near);

    chase_camera_step(&cam, &e, pivot, side, 6, corner_scale, 0.5f, 0.6f, PHYS_DT, eye);
    pulled = cam.distance;
    TCHECK(fabsf(pulled - 0.43f) < 1e-5f && fabsf(eye[0] + pulled) < 1e-5f && cam.hide_avatar,
           "orbit contracts immediately; wall safety takes priority at %.3f m", pulled);
    for (i = 0; i < 4; i++) {
        chase_camera_step(&cam, &e, pivot, rear, 6, corner_scale, 0.5f, 0.6f, PHYS_DT, eye);
        chase_camera_step(&cam, &e, pivot, side, 6, corner_scale, 0.5f, 0.6f, PHYS_DT, eye);
    }
    TCHECK(cam.distance == pulled, "alternating hits and misses at a corner hold the boom steady");
    chase_camera_step(&cam, &e, pivot, rear, 6, corner_scale, 0.5f, 0.6f, 0.08f, eye);
    TCHECK(cam.distance == pulled, "recovery hold absorbs brief openings");
    for (i = 0; i < 18; i++)
        chase_camera_step(&cam, &e, pivot, rear, 6, corner_scale, 0.5f, 0.6f, PHYS_DT, eye);
    expected = pulled + (6 - pulled) * (1 - expf(-1));
    TCHECK(fabsf(cam.distance - expected) < 1e-4f && !cam.hide_avatar,
           "restores 63%% of the boom in 0.3 s (%.3f m)", cam.distance);
}

static void test_chase_arch(void) {
    /* Two piers frame an opening. A thin prop just past it clips only a boom at its height. */
    static const float left[] = {-1.4f, 3, -0.8f, 3, -0.8f, 4, -1.4f, 4};
    static const float right[] = {0.8f, 3, 1.4f, 3, 1.4f, 4, 0.8f, 4};
    static const float prop[] = {-0.18f, 4.12f, 0.18f, 4.12f, 0.18f, 4.14f, -0.18f, 4.14f};
    static const PRing arch[] = {
        {left, 4, 1, 3, -1.4f, 3, -0.8f, 4},
        {right, 4, 1, 3, 0.8f, 3, 1.4f, 4},
        {prop, 4, 1, 1.6f, -0.18f, 4.12f, 0.18f, 4.14f}
    };
    const PRing *rings[] = {&arch[0], &arch[1], &arch[2]};
    PEnv e = {.ground = flat, .rings = rings, .nrings = 3};
    ChaseCamera cam = {0};
    const float low[] = {0, 1.4f, 0}, high[] = {0, 2, 0}, rear[] = {0, 0, 1};
    const float grazes_pier[] = {0.65f, 1.4f, 0}, roof[] = {1, 4, 3.5f}, down[] = {0, -1, 0};
    const float roof_edge[] = {0.65f, 4, 3.5f}, above[] = {1, 3.26f, 0};
    const float inside[] = {1, 1.4f, 3.5f};
    float eye[3], hit, near;

    near = chase_camera_step(&cam, &e, high, rear, 9, 1.85f, 0.5f, 0.6f, PHYS_DT, eye);
    TCHECK(cam.distance == 9 && fabsf(near - 0.5f) < 1e-6f, "boom clears arch opening and restores full near plane");
    chase_camera_step(&cam, &e, low, rear, 9, 1.85f, 0.5f, 0.6f, PHYS_DT, eye);
    TCHECK(fabsf(eye[2] - 3.83f) < 1e-5f && !cam.hide_avatar,
           "continuous cast stops before a 2 cm prop and keeps the avatar visible (%.3f m)", eye[2]);
    hit = phys_sphere_cast(&e, grazes_pier, rear, 9, 0.25f);
    TCHECK(fabsf(hit - 2.8f) < 1e-5f, "sphere grazes the rounded pier corner (%.3f m)", hit);
    hit = phys_sphere_cast(&e, roof, down, 3, 0.25f);
    TCHECK(fabsf(hit - 0.75f) < 1e-5f, "downward cast hits roof face (%.3f m)", hit);
    hit = phys_sphere_cast(&e, roof_edge, down, 3, 0.25f);
    TCHECK(fabsf(hit - 0.8f) < 1e-5f, "downward cast hits rounded roof edge (%.3f m)", hit);
    TCHECK(phys_sphere_cast(&e, above, rear, 9, 0.25f) == 9, "clears top of pier with radius to spare");
    TCHECK(phys_sphere_cast(&e, inside, rear, 9, 0.25f) == 0, "initial overlap reports immediate contact");
}

static float camera_ground(void *u, float x, float z) {
    const CameraGeometry *g = u;
    const Heightfield *h = g->heightfield;
    return phys_mesh_height(h->dm, h->h.nx, h->h.nz, h->h.x0, h->h.z0, h->h.cell, g->terrain_step, x, z);
}

static void test_chase_ridge(void) {
    int16_t dm[21 * 21] = {0};
    Heightfield h = {.h = {.nx = 21, .nz = 21, .cell = 1}, .dm = dm};
    CameraGeometry geometry = {&h, NULL, 1, 0};
    const float wall[] = {10.4f, 4, 10.5f, 4, 10.5f, 8, 10.4f, 8};
    const PRing ring = {wall, 4, RING_TOP_FLAT, 4, 10.4f, 4, 10.5f, 8};
    const PRing *rings[] = {&ring};
    const PEnv e = {.ground = camera_ground, .u = &geometry, .rings = rings, .nrings = 1, .camera = camera_geometry_query};
    const float pivot[] = {6, 1.5f, 6}, straight[] = {1, 0, 0};
    const float aspect = 480.0f / 272, tangent = .6f, desired = 9;
    float scale = sqrtf(1 + tangent * tangent * (1 + aspect * aspect));
    int j, fps;
    for (j = 0; j < 21; j++) dm[j * 21 + 9] = 27;
    TCHECK(camera_ground(&geometry, 6, 6) == 0 && camera_ground(&geometry, 15, 6) == 0,
           "terrain ridge fixture has clear endpoints");
    TCHECK(phys_sphere_cast(&e, pivot, straight, desired, .25f) < 3,
           "first ridge contact shortens the boom ahead of the wall");
    for (fps = 20; fps <= 60; fps += 40) {
        ChaseCamera cam = {0};
        float closest = desired;
        int f;
        for (f = 0; f <= fps * 4; f++) {
            float t = (float)f / fps;
            float a = fmaxf(0, 1 - fabsf(t - 1)) * 1.57079633f;
            float dir[] = {sinf(a), 0, cosf(a)}, eye[3];
            float near = chase_camera_step(&cam, &e, pivot, dir, desired, scale, .5f, .6f, 1.0f / fps, eye);
            int x, y;
            closest = fminf(closest, cam.distance);
            TCHECK(eye[1] > camera_ground(&geometry, eye[0], eye[2]), "eye above drawn ridge at %d FPS", fps);
            for (x = -1; x <= 1; x += 2)
                for (y = -1; y <= 1; y += 2) {
                    float px = eye[0] - near * dir[0] + x * near * tangent * aspect * dir[2];
                    float pz = eye[2] - near * dir[2] - x * near * tangent * aspect * dir[0];
                    float py = eye[1] + y * near * tangent;
                    TCHECK(py > camera_ground(&geometry, px, pz) && !phys_solid(&e, px, py, pz),
                           "near-plane corner clears terrain and wall at %d FPS", fps);
                }
        }
        TCHECK(closest < 3 && cam.distance > desired - .02f, "pull-in and recovery at %d FPS", fps);
    }
}

void test_phys_all(const char *chunks_path) {
    test_rope();
    test_roof();
    test_walls();
    test_bike();
    test_glitches();
    test_chase_corridor();
    test_chase_arch();
    test_chase_ridge();
    if (chunks_path) { test_chunk_tops(chunks_path); test_pavement(chunks_path); }
}
