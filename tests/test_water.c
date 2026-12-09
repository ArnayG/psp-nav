/* Swimmable water: water.bin reader/queries (water.c) and the swim / wade / dive / climb-out / bike-edge /
 * car-stop physics (phys.c) on synthetic water. */
#include "../src/world3d/phys.h"
#include "../src/world3d/water.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define TCHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* ---------------------------------------------------------------- blob builder */
typedef struct { uint8_t b[8192]; size_t n; } Buf;
static void put16(Buf *o, int v) { o->b[o->n++] = (uint8_t)(v & 0xff); o->b[o->n++] = (uint8_t)((v >> 8) & 0xff); }
static void put32(Buf *o, uint32_t v) { put16(o, (int)(v & 0xffff)); put16(o, (int)(v >> 16)); }
static void putf(Buf *o, float f) { uint32_t u; memcpy(&u, &f, 4); put32(o, u); }
static void pad4(Buf *o) { while (o->n & 3) o->b[o->n++] = 0; }
static void set32(Buf *o, size_t at, uint32_t v) { o->b[at] = v & 0xff; o->b[at + 1] = (v >> 8) & 0xff; o->b[at + 2] = (v >> 16) & 0xff; o->b[at + 3] = v >> 24; }

/* Two bodies: a pool (x 10..20, z 10..16) with a ladder, in chunk (0,0); a pond with a shore ramp filling
 * chunk (1,0) (x 128..256, z 0..128), its whole first mask row full. chunk_size 128. */
static size_t build_blob(Buf *o, int bad) {
    size_t dir, c0, c1;
    memset(o, 0, sizeof(*o));
    memcpy(o->b, "PNWT", 4); o->n = 4;
    put16(o, 1); put16(o, 0); putf(o, 128.0f); put32(o, 2); put32(o, 2); put32(o, 0); put32(o, 0); put32(o, 0);
    /* body 0: pool, surface 0.00, lit + hard edge, depth 1.6 edge 1.6, draw 18 cm, ladder (10.5, 13) */
    put16(o, 0); o->b[o->n++] = WK_POOL; o->b[o->n++] = WF_LIT | WF_HARD; o->b[o->n++] = 16; o->b[o->n++] = 16;
    o->b[o->n++] = 0; o->b[o->n++] = 18; o->b[o->n++] = 0; o->b[o->n++] = 0; put16(o, 84); put16(o, 104); put16(o, 0);
    /* body 1: pond, surface -0.50, depth 2.0, edge 0, shelf 4 m, seasonal */
    put16(o, -50); o->b[o->n++] = WK_POND; o->b[o->n++] = WF_SEASONAL; o->b[o->n++] = 20; o->b[o->n++] = 0;
    o->b[o->n++] = 40; o->b[o->n++] = 3; o->b[o->n++] = 0; o->b[o->n++] = 0; put16(o, -32768); put16(o, -32768); put16(o, 0);
    dir = o->n;
    o->n += 24;
    /* chunk (0,0): the pool, one ring, two triangles */
    c0 = o->n;
    put16(o, 1); put16(o, 0);
    put16(o, 0); put16(o, 0); put16(o, 1); put16(o, 4); put16(o, 4); put16(o, 2);
    put16(o, 4); pad4(o);
    put16(o, 80); put16(o, 80); put16(o, 160); put16(o, 80); put16(o, 160); put16(o, 128); put16(o, 80); put16(o, 128);
    put16(o, 80); put16(o, 80); put16(o, 160); put16(o, 80); put16(o, 160); put16(o, 128); put16(o, 80); put16(o, 128);
    put16(o, 0); put16(o, 1); put16(o, 2); put16(o, 0); put16(o, 2); put16(o, bad == 1 ? 9 : 3); pad4(o);
    /* chunk (1,0): the pond, ring = the chunk square grown by 8 m on the east/south/north, real shore on the west */
    c1 = o->n;
    put16(o, 1); put16(o, 0);
    put16(o, 1); put16(o, 1); put16(o, 1); put16(o, 4); put16(o, 0); put16(o, 0);
    put16(o, 0xffff); { int r; for (r = 1; r < 16; r++) put16(o, 0); }
    put16(o, 4); pad4(o);
    put16(o, 128 * 8); put16(o, -8 * 8); put16(o, 264 * 8); put16(o, -8 * 8); put16(o, 264 * 8); put16(o, 136 * 8); put16(o, 128 * 8); put16(o, 136 * 8);
    pad4(o);
    /* directory, sorted by (cx, cz) */
    {
        size_t save = o->n;
        o->n = dir;
        put16(o, bad == 2 ? 1 : 0); put16(o, 0); put32(o, (uint32_t)c0); put32(o, (uint32_t)(c1 - c0));
        put16(o, bad == 2 ? 0 : 1); put16(o, 0); put32(o, (uint32_t)c1); put32(o, (uint32_t)(save - c1));
        o->n = save;
    }
    if (bad == 3) set32(o, dir + 4, 2);   /* misaligned offset */
    return o->n;
}

static int load(Buf *b, int bad) {
    size_t n = build_blob(b, bad);
    void *m = malloc(n);
    memcpy(m, b->b, n);
    return wt_load_mem(m, n, 1);
}

static void test_reader(void) {
    static Buf b;
    PWater w;
    WaterPiece pc[4];
    TCHECK(load(&b, 0) == 0 && wt_loaded() && wt_body_count() == 2, "valid water.bin loads (2 bodies)");
    wt_set_month(0);
    TCHECK(wt_query(15, 13, &w) && w.kind == WK_POOL && fabsf(w.surface) < 1e-4f && fabsf(w.depth - 1.6f) < 1e-3f,
           "pool: in water, surface 0, hard edge 1.6 m everywhere (%.2f)", w.depth);
    TCHECK(wt_query(10.2f, 13, &w) && fabsf(w.depth - 1.6f) < 1e-3f, "pool wall: full depth right at the rim");
    TCHECK(fabsf(w.ladder_d - 0.3f) < 0.05f, "ladder distance (%.2f)", w.ladder_d);
    TCHECK(!wt_query(9.5f, 13, &w) && !wt_query(15, 17, &w) && !wt_query(-50, -50, &w), "outside the pool is dry");
    TCHECK(wt_query(129, 60, &w) && fabsf(w.depth - 0.5f) < 0.02f, "pond 1 m from the shore: 0.5 m (ramp to 2 m over 4 m), got %.2f", w.depth);
    TCHECK(wt_query(200, 60, &w) && fabsf(w.depth - 2.0f) < 1e-3f && fabsf(w.surface + 0.5f) < 1e-3f, "mid-pond: 2 m deep, surface -0.5");
    TCHECK(wt_query(250, 2, &w) && fabsf(w.depth - 2.0f) < 1e-3f, "clip edges 8 m out are not shore (depth %.2f)", w.depth);
    TCHECK(wt_chunk_pieces(1, 0, pc, 4) == 1 && pc[0].mask && pc[0].mask[0] == 0xffff, "pond chunk: mask row 0 full");
    TCHECK(wt_chunk_pieces(5, 5, pc, 4) == 0, "dry chunk has no pieces");
    wt_set_month(7);
    TCHECK(!wt_query(200, 60, &w) && wt_query(15, 13, &w), "seasonal pond is dry in July (the pool is not)");
    wt_set_month(1);
    TCHECK(wt_query(200, 60, &w), "seasonal pond holds water in January");
    wt_set_month(0);
    TCHECK(wt_month_from_utc(1796601600LL) == 12 && wt_month_from_utc(0) == 1 && wt_month_from_utc(1709251200LL) == 3,
           "UTC month (2026-12-07 -> 12, epoch -> 1, 2024-03-01 -> 3)");
    TCHECK(load(&b, 1) == -2 && !wt_loaded(), "triangle index out of range rejected");
    TCHECK(load(&b, 2) == -2, "unsorted chunk directory rejected");
    TCHECK(load(&b, 3) == -2, "misaligned chunk offset rejected");
    {
        size_t n = build_blob(&b, 0), k;
        int ok = 1;
        for (k = 0; k < n; k += 7) {   /* every truncation is rejected, never read past the end */
            void *m = malloc(k ? k : 1);
            memcpy(m, b.b, k);
            if (wt_load_mem(m, k, 1) == 0) ok = 0;
        }
        TCHECK(ok, "truncated files are rejected");
    }
    wt_free();
}

/* ---------------------------------------------------------------- physics on synthetic water */
/* Ground: a deck at y = 0.15 for x < 30; a natural pond from x = 40: the bank slopes down from 0 at x = 40
 * (the terrain under the pond is at the surface, -0.2, like a hydro-flattened DEM). Pool: x 0..10, z 0..6,
 * surface 0.0, depth 1.6, hard edge, ladder at (9.6, 3). Pond: x >= 40, surface -0.2, depth 2.5, shelf 5 m. */
static float ground(void *u, float x, float z) { (void)u; (void)z; return x < 30 ? 0.15f : x < 40 ? 0.15f - (x - 30) * 0.035f : -0.2f; }
static int water(void *u, float x, float z, PWater *w) {
    (void)u;
    if (x > 0 && x < 10 && z > 0 && z < 6) {
        w->surface = 0; w->depth = 1.6f; w->kind = WK_POOL; w->flags = WF_HARD; w->body = 0;
        w->ladder_d = sqrtf((x - 9.6f) * (x - 9.6f) + (z - 3) * (z - 3));
        return 1;
    }
    if (x >= 40) {
        w->surface = -0.2f; w->depth = fminf(2.5f, (x - 40) / 5.0f * 2.5f); w->kind = WK_POND; w->flags = 0; w->body = 1; w->ladder_d = 1e9f;
        return 1;
    }
    return 0;
}
static PEnv env(void) { PEnv e = {.ground = ground, .water = water}; return e; }

static void steps(Player *p, PInput *in, const Tunables *t, const PEnv *e, int n) {
    int i;
    for (i = 0; i < n; i++) { phys_step(p, in, t, e, PHYS_DT); in->jump = in->fire = 0; }
}

static void test_swim(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i, entered = 0, splash = 0, strokes = 0;
    float deepest = 0, hs;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_WALK;
    phys_reset(&p, 5, 0.15f, -3, 180);           /* on the deck north of the pool, walking south into it */
    in.cam_yaw = 180; in.ay = -1;
    for (i = 0; i < 240; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        splash |= p.splash == 1;
        if (p.swim == SWIM_SWIM && !entered) entered = i;
    }
    TCHECK(entered > 0 && splash, "walking off the deck into the pool: swimming, with a splash (step %d)", entered);
    TCHECK(p.swim == SWIM_SWIM && fabsf(p.pos[1] + SWIM_FEET - p.water_y) < 0.08f, "afloat: waterline at the surface (feet %.2f)", p.pos[1]);
    TCHECK(p.pos[2] < 6 - 0.3f, "the far pool wall holds the swimmer (z %.2f)", p.pos[2]);
    TCHECK(p.landing_speed == 0 && !p.on_ground, "no landing thud, not on the ground");
    /* swim speed, then sprint */
    phys_reset(&p, 5, -SWIM_FEET, 1.5f, 90);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.cam_yaw = 90; in.ay = -1;                 /* east, along the pool (x 5 -> 10) */
    p.pos[0] = 1.5f;
    steps(&p, &in, &t, &e, 60);
    hs = sqrtf(p.vel[0] * p.vel[0] + p.vel[2] * p.vel[2]);
    TCHECK(fabsf(hs - t.swim_speed) < 0.15f, "swims at ~1.2 m/s (%.2f)", hs);
    phys_reset(&p, 1.5f, -SWIM_FEET, 1.5f, 90);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.sprint = 1;
    for (i = 0; i < 90; i++) { phys_step(&p, &in, &t, &e, PHYS_DT); strokes += p.stroke; }
    hs = sqrtf(p.vel[0] * p.vel[0] + p.vel[2] * p.vel[2]);
    TCHECK(fabsf(hs - t.swim_sprint) < 0.2f, "R sprints at ~2 m/s (%.2f)", hs);
    TCHECK(strokes >= 2, "strokes play while swimming (%d)", strokes);
    in.sprint = 0;
    /* dive and resurface (in the 2.5 m pond) */
    phys_reset(&p, 60, -0.2f - SWIM_FEET, 3, 90);
    p.swim = SWIM_SWIM; p.water_y = -0.2f;
    in.ax = in.ay = 0;
    steps(&p, &in, &t, &e, 10);
    in.jump = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);
    in.jump = 0;
    TCHECK(p.splash == 3 && p.dive_t > 0, "X in open water starts a dive");
    for (i = 0; i < 200; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        deepest = fmaxf(deepest, p.water_y - (p.pos[1] + SWIM_FEET));
    }
    TCHECK(deepest > 1.3f && deepest < 1.65f, "the dive goes ~1.5 m down (%.2f)", deepest);
    TCHECK(p.dive_t == 0 && fabsf(p.pos[1] + SWIM_FEET + 0.2f) < 0.1f && p.swim == SWIM_SWIM, "and resurfaces (waterline %.2f)", p.pos[1] + SWIM_FEET);
    /* in the 1.6 m pool the dive stops above the bottom */
    phys_reset(&p, 5, -SWIM_FEET, 3, 90);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.jump = 1;
    deepest = 0;
    for (i = 0; i < 200; i++) { phys_step(&p, &in, &t, &e, PHYS_DT); in.jump = 0; deepest = fmaxf(deepest, -(p.pos[1] + SWIM_FEET)); }
    TCHECK(deepest > 1.0f && deepest < 1.6f - 0.39f, "pool dive: down to the bottom, not through it (%.2f)", deepest);
    /* climb out with X at the wall */
    phys_reset(&p, 0.8f, -SWIM_FEET, 3, 270);    /* by the west wall, facing west */
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.jump = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);
    in.jump = 0;
    TCHECK(p.swim == SWIM_NONE && p.on_ground && fabsf(p.pos[1] - 0.15f) < 0.01f && p.pos[0] < 0, "X at the wall climbs onto the deck (%.2f,%.2f)", p.pos[0], p.pos[1]);
    TCHECK(p.splash == 2, "climbing out splashes");
    /* swimming into the wall without X stays in */
    phys_reset(&p, 2, -SWIM_FEET, 3, 270);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.cam_yaw = 270; in.ay = -1;
    steps(&p, &in, &t, &e, 240);
    TCHECK(p.swim == SWIM_SWIM && p.pos[0] > 0, "swimming into the wall: still in the pool (x %.2f)", p.pos[0]);
    /* the ladder: swimming into it climbs out */
    phys_reset(&p, 8, -SWIM_FEET, 3, 90);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.cam_yaw = 90; in.ay = -1;
    steps(&p, &in, &t, &e, 240);
    TCHECK(p.swim == SWIM_NONE && p.pos[0] > 10 && fabsf(p.pos[1] - 0.15f) < 0.01f, "swimming into the ladder climbs out (%.2f,%.2f)", p.pos[0], p.pos[1]);
    in.ay = 0;
}

static void test_wade(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i, waded = 0, swam = 0;
    float wade_speed = 0;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_WALK;
    phys_reset(&p, 38, ground(NULL, 38, 0), 3, 90);
    in.cam_yaw = 90; in.ay = -1;                 /* walk east into the pond */
    for (i = 0; i < 600 && !swam; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        if (p.swim == SWIM_WADE && p.water_depth > 0.7f && !waded) {
            waded = 1;
            wade_speed = sqrtf(p.vel[0] * p.vel[0] + p.vel[2] * p.vel[2]);
        }
        if (p.swim == SWIM_SWIM) swam = 1;
    }
    TCHECK(waded && wade_speed < t.walk_speed * 0.8f, "wading slows walking (%.2f m/s at 0.7 m)", wade_speed);
    TCHECK(swam && p.pos[0] > 40 + 5 * SWIM_DEPTH / 2.5f - 0.5f, "deeper than 1.1 m: swimming (x %.1f)", p.pos[0]);
    in.cam_yaw = 270;                            /* swim back west to the shallows */
    for (i = 0; i < 900 && p.swim == SWIM_SWIM; i++) phys_step(&p, &in, &t, &e, PHYS_DT);
    TCHECK(p.swim != SWIM_SWIM && p.on_ground, "the shallow edge: standing again, walking out");
    steps(&p, &in, &t, &e, 400);
    TCHECK(p.swim == SWIM_NONE && p.pos[0] < 40, "walked out onto the bank (x %.1f)", p.pos[0]);
}

static void test_bike_edge(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    int i, blocked = 0;
    float slow = 99;
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_BIKE;
    phys_reset(&p, 30, 0.15f, 3, 90);           /* ride east down the bank into the pond */
    in.ay = -1;
    for (i = 0; i < 900; i++) {
        phys_step(&p, &in, &t, &e, PHYS_DT);
        blocked |= p.water_block;
        if (p.swim == SWIM_WADE && p.water_depth > 0.8f) slow = fminf(slow, p.bike_v);
    }
    TCHECK(blocked && p.gear == GEAR_BIKE && p.swim != SWIM_SWIM, "the bike stops at the edge of deep water");
    TCHECK(p.pos[0] < 40 + 5 * SWIM_DEPTH / 2.5f, "and never rolls in (x %.2f)", p.pos[0]);
    TCHECK(slow < 4.6f, "wading slows the bike (%.1f m/s)", slow);
    /* falling into the pool on the bike: off the bike, swimming */
    phys_reset(&p, 5, 3.0f, 3, 90);
    p.gear = GEAR_BIKE;
    in.ay = 0;
    steps(&p, &in, &t, &e, 120);
    TCHECK(p.gear == GEAR_WALK && p.swim == SWIM_SWIM, "fell in on the bike: swimming (gear %d)", p.gear);
}

static void test_grapple_from_water(void) {
    Tunables t; Player p; PInput in; PEnv e = env();
    phys_defaults(&t);
    memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
    p.gear = GEAR_GRAPPLE;
    phys_reset(&p, 5, -SWIM_FEET, 3, 0);
    p.swim = SWIM_SWIM; p.water_y = 0;
    in.have_target = 1; in.target[0] = 5; in.target[1] = 20; in.target[2] = -10;
    in.fire = 1; in.fire_held = 1;
    phys_step(&p, &in, &t, &e, PHYS_DT);
    in.fire = 0;
    TCHECK(p.attached, "R fires the grapple from the water");
    steps(&p, &in, &t, &e, 90);
    TCHECK(p.pos[1] > 0.0f && p.swim != SWIM_SWIM, "the line lifts the swimmer out (y %.1f)", p.pos[1]);
}

static void test_car_water(void) {
    PEnv e = env();
    PWater w;
    float out[3];
    TCHECK(!phys_car_water(&e, 20, 3, 90, 2.0f, out, &w), "car on the deck: dry");
    TCHECK(!phys_car_water(&e, 38, 3, 90, 2.0f, out, &w), "nose in the shallows: keeps driving");
    TCHECK(phys_car_water(&e, 41, 3, 90, 2.0f, out, &w) && out[0] > 43 && fabsf(out[1] - (-0.2f - SWIM_FEET)) < 1e-3f,
           "nose in deep water: stop, the driver swims out ahead (%.1f,%.2f)", out[0], out[1]);
    TCHECK(phys_car_water(&e, 46, 3, 270, -2.0f, out, &w) && out[0] > 46, "nose facing model -z handled");
    /* the car itself rides the terrain: phys_floor ignores water */
    TCHECK(fabsf(phys_floor(&e, 60, 3, 0, NULL) - (-0.2f)) < 1e-4f, "cars don't sink: phys_floor ignores water");
}

/* Live GPS sync runs no physics step: phys_live_water gives a fix the free-roam water state (release QA
 * 2026-12-08: a live fix inside a pool stood on the water in the walk pose). */
static void test_live_water(void) {
    PEnv e = env();
    float feet = 99, surf = 99, depth = 99;
    int s;
    s = phys_live_water(&e, SWIM_NONE, 20, 3, 0.15f, &feet, &surf, &depth);
    TCHECK(s == SWIM_NONE && feet == 99, "live fix on the deck: dry, feet left to the caller");
    s = phys_live_water(&e, SWIM_NONE, 5, 3, 0.15f, &feet, &surf, &depth);
    TCHECK(s == SWIM_SWIM && fabsf(surf) < 1e-4f && fabsf(depth - 1.6f) < 1e-4f, "live fix in the pool: swimming (state %d)", s);
    TCHECK(fabsf(feet + SWIM_FEET) < 1e-4f, "afloat like free roam: waterline at the surface (feet %.2f)", feet);
    s = phys_live_water(&e, SWIM_SWIM, 5, 3, feet, &feet, NULL, NULL);
    TCHECK(s == SWIM_SWIM && fabsf(feet + SWIM_FEET) < 1e-4f, "still swimming from the floating height");
    s = phys_live_water(&e, SWIM_NONE, 41, 3, 0, &feet, &surf, &depth);
    TCHECK(s == SWIM_WADE && fabsf(feet - (-0.7f)) < 1e-3f, "pond shallows: wading on the bottom (state %d, feet %.2f)", s, feet);
    s = phys_live_water(&e, SWIM_NONE, 42.1f, 3, 0, NULL, NULL, &depth);
    TCHECK(s == SWIM_WADE && depth < SWIM_DEPTH, "just under swim depth, walking in: wading");
    s = phys_live_water(&e, SWIM_SWIM, 42.1f, 3, 0, NULL, NULL, NULL);
    TCHECK(s == SWIM_SWIM, "same spot swimming out: keeps swimming (shallows hysteresis, no GPS-jitter flicker)");
    s = phys_live_water(&e, SWIM_SWIM, 40.2f, 3, 0, NULL, NULL, NULL);
    TCHECK(s == SWIM_NONE, "out on the bank: dry");
}

void test_water_all(void) {
    test_reader();
    test_swim();
    test_wade();
    test_bike_edge();
    test_grapple_from_water();
    test_car_water();
    test_live_water();
}
