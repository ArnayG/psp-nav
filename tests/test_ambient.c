/* Ambient life (src/world3d/ambient.c) regression tests, headless: the chunk cache is filled in memory
 * (pavement bits and collider rings, no pack file), rendering is stubbed. Review 4 findings 2-6 and 19.
 *   build/test_ambient <scratch dir>    (writes its ambient.json fixtures there) */
#include "../src/world3d/ambient.h"
#include "../src/world3d/daylight.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

App g_app;
static char g_dir[300];
const char *app_path(const char *rel) { return rel; }
void r_draw_tris(const Vertex *v, int n, int flags) { (void)v; (void)n; (void)flags; }
void r_blend(int on) { (void)on; }
const DaylightState *daylight_state(void) { return NULL; }

static int g_fail, g_checks;
#define CHECK(c, ...) do { g_checks++; if (!(c)) { g_fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); putchar(10); } } while (0)

/* ---------------------------------------------------------------- fixture world */
static ChunkCache g_cc;
static float flat(float x, float z) { (void)x; (void)z; return 0; }

static WChunk *add_chunk(int slot, int cx, int cz) {
    WChunk *w = &g_cc.slot[slot];
    memset(w, 0, sizeof(*w));
    w->used = 1; w->cx = cx; w->cz = cz;
    return w;
}
/* Pave the world rectangle [x0, x1) x [z0, z1) (1 m surface cells for 128 m chunks) in chunk w. */
static void pave(WChunk *w, float x0, float z0, float x1, float z1) {
    int gx, gz;
    for (gz = (int)floorf(z0); gz < (int)ceilf(z1); gz++)
        for (gx = (int)floorf(x0); gx < (int)ceilf(x1); gx++) {
            int ix = gx - w->cx * WC_SURFACE_GRID + WC_SURFACE_BORDER, iz = gz - w->cz * WC_SURFACE_GRID + WC_SURFACE_BORDER, bit;
            if (ix < 0 || iz < 0 || ix >= WC_SURFACE_SIDE || iz >= WC_SURFACE_SIDE) continue;
            bit = iz * WC_SURFACE_SIDE + ix;
            w->pavement[bit / 8] |= (uint8_t)(1u << (bit % 8));
        }
}
#define MAX_RINGS 2048
static WCol g_rings[MAX_RINGS];
static float g_ring_xz[MAX_RINGS][8];
static int g_nrings;
static WCol *box(float x0, float z0, float x1, float z1) {
    WCol *r = &g_rings[g_nrings];
    float *p = g_ring_xz[g_nrings++];
    p[0] = x0; p[1] = z0; p[2] = x1; p[3] = z0; p[4] = x1; p[5] = z1; p[6] = x0; p[7] = z1;
    memset(r, 0, sizeof(*r));
    r->xz = p; r->n = 4; r->x0 = x0; r->z0 = z0; r->x1 = x1; r->z1 = z1;
    return r;
}
static void reset_world(void) { memset(&g_cc, 0, sizeof(g_cc)); g_cc.chunk_size = 128; g_nrings = 0; }

static ZoneInfo *zone(double lat, double lon) {
    ZoneInfo *z = &g_app.zones[0];
    memset(z, 0, sizeof(*z));
    strcpy(z->id, "testzone");
    snprintf(z->dir, sizeof(z->dir), "%s/", g_dir);
    strcpy(z->category, "campus");
    z->origin_lat = lat; z->origin_lon = lon;
    z->chunk_size = 128;
    z->chunk_range[0] = -2; z->chunk_range[1] = -2; z->chunk_range[2] = 2; z->chunk_range[3] = 2;
    g_app.nzones = 1;
    return z;
}
static void write_fixture(const char *text) {
    char path[400];
    FILE *f;
    snprintf(path, sizeof(path), "%s/ambient.json", g_dir);
    f = fopen(path, "wb");
    if (!f) { perror(path); exit(2); }
    if (text) fputs(text, f);
    fclose(f);
    if (!text) remove(path);
}
static void begin(double lat, double lon) { am_end(); am_begin(zone(lat, lon), &g_cc, flat); am_set_night(0); }

/* ---------------------------------------------------------------- #2 loader validation */
static void test_loader(void) {
    float x, z, a;
    int k, n;
    reset_world();
    write_fixture("{\"format\":1,"
                  "\"benches\":[[10,20,90],[1,2],[1,\"x\",3],[1,2,3,4],[1e300,0,0],[99999,0,0],[5,5,1000],{\"a\":1},[3,4,-45]],"
                  "\"picnic\":[[0,0,0]],"
                  "\"fountains\":[[1,1,2.2,0],[1,1,2.2,1.5],[1,1,2.2,7],[1,1,-1,0],[1,1,1e10,1],[2,2,3,1],[1,1,2,3000000000]],"
                  "\"flags\":[[0,0,1],[0,0,2],[0,0,0.5],[0,0,-1e12],[4,4,0],[null,0,0]]}");
    begin(37.4, -122.1);
    n = am_points(0, 0, &x, &z, &a, &k);
    CHECK(n == 2, "benches: %d valid rows, want 2", n);
    CHECK(x == 10 && z == 20 && fabsf(a - 1.5707963f) < 1e-4f, "bench 0 = %g %g %g", x, z, a);
    am_points(0, 1, &x, &z, &a, &k);
    CHECK(x == 3 && z == 4 && fabsf(a + 0.7853982f) < 1e-4f, "bench 1 = %g %g %g", x, z, a);
    CHECK(am_points(1, 0, &x, &z, &a, &k) == 1, "picnic rows");
    n = am_points(2, 0, &x, &z, &a, &k);
    CHECK(n == 2 && k == 0 && fabsf(a - 2.2f) < 1e-5f, "fountains: %d, kind %d r %g", n, k, a);
    am_points(2, 1, &x, &z, &a, &k);
    CHECK(k == 1 && a == 3, "fountain 1 kind %d r %g", k, a);
    n = am_points(3, 0, &x, &z, &a, &k);
    CHECK(n == 2 && k == 1, "flags: %d, kind %d", n, k);
    am_points(3, 1, &x, &z, &a, &k);
    CHECK(k == 0 && x == 4, "flag 1 kind %d", k);
    CHECK(am_stats()->rejected == 16, "rejected rows %d, want 16", am_stats()->rejected);

    write_fixture("{\"format\":2,\"benches\":[[1,1,0]]}");
    begin(37.4, -122.1);
    CHECK(am_points(0, 0, &x, &z, &a, &k) == 0, "unsupported format must load nothing");
    write_fixture("{\"benches\":[[1,1,0]]}");
    begin(37.4, -122.1);
    CHECK(am_points(0, 0, &x, &z, &a, &k) == 0, "missing format must load nothing");
    write_fixture("[[1,1,0]]");
    begin(37.4, -122.1);
    CHECK(am_points(0, 0, &x, &z, &a, &k) == 0, "non-object root must load nothing");
    write_fixture("{\"format\":1,\"benches\":{\"0\":[1,1,0]},\"flags\":[[1,1,1]]}");
    begin(37.4, -122.1);
    CHECK(am_points(0, 0, &x, &z, &a, &k) == 0 && am_points(3, 0, &x, &z, &a, &k) == 1, "object member list must be skipped");
    write_fixture(NULL);
}

/* ---------------------------------------------------------------- #3 seed */
typedef struct { AmNpc n[12]; } Snap;
static void snap(Snap *s) { int i; memset(s, 0, sizeof(*s)); for (i = 0; i < 12; i++) am_npc_get(i, &s->n[i]); }
static int npc_count(int kind) { int i, c = 0; AmNpc n; for (i = 0; i < 12; i++) if (am_npc_get(i, &n) && (kind < 0 || n.kind == kind)) c++; return c; }

static void paved_world(void) {   /* 3 x 3 chunks around the origin, paved everywhere, a few buildings */
    int i, j, s = 0;
    reset_world();
    for (j = -1; j <= 1; j++)
        for (i = -1; i <= 1; i++) {
            WChunk *w = add_chunk(100 + s++, i, j);
            pave(w, i * 128.0f - 8, j * 128.0f - 8, i * 128.0f + 136, j * 128.0f + 136);
            w->cols = box(i * 128.0f + 30, j * 128.0f + 30, i * 128.0f + 50, j * 128.0f + 60);
            w->ncols = 1;
        }
}
static void run(float px, float pz, float dt, int n) { int i; for (i = 0; i < n; i++) am_update(px, 0, pz, 0, dt); }

static void test_seed(void) {
    static const double LL[][2] = {{37.4275, -122.1697}, {-33.9575, 18.4612}, {-37.7963, 144.9614}, {-22.8615, -43.2232},
                                   {0, 0}, {90, -180}, {-90, 180}};
    Snap a, b;
    int i;
    for (i = 0; i < (int)(sizeof(LL) / sizeof(LL[0])); i++) {
        uint32_t s = am_zone_seed(LL[i][0], LL[i][1]);
        CHECK(s != 0 && s == am_zone_seed(LL[i][0], LL[i][1]), "seed %g %g = %08x", LL[i][0], LL[i][1], s);
    }
    CHECK(am_zone_seed(NAN, INFINITY) != 0 && am_zone_seed(1e300, -1e300) != 0, "non-finite origin seed");
    CHECK(am_zone_seed(40.0, 10.0) == (0x9E3779B9u ^ 4000000u ^ (1000000u << 7)), "eastern/northern seed unchanged");
    CHECK(am_zone_seed(37.4275, -122.1697) != am_zone_seed(-33.9575, 18.4612), "different zones, different seeds");
    /* repeated visits to a western and a southern zone start the same way */
    for (i = 0; i < 2; i++) {
        double lat = i ? -33.9575 : 37.4275, lon = i ? 18.4612 : -122.1697;
        paved_world(); begin(lat, lon); run(5, 5, 1 / 60.0f, 90); snap(&a);
        paved_world(); begin(lat, lon); run(5, 5, 1 / 60.0f, 90); snap(&b);
        CHECK(npc_count(-1) > 0, "zone %d: nobody spawned", i);
        CHECK(!memcmp(&a, &b, sizeof(a)), "zone %d: repeated visit differs", i);
    }
}

/* ---------------------------------------------------------------- #4 spawn rotation */
static void test_spawn_rotation(void) {
    int i;
    reset_world();
    for (i = 0; i < 9; i++) add_chunk(110 + i, i % 3 - 1, i / 3 - 1);
    write_fixture("{\"format\":1,\"benches\":[[200,10,0],[205,12,0]],\"picnic\":[],\"fountains\":[],\"flags\":[]}");
    begin(37.4, -122.1);
    run(-100, 10, 1 / 60.0f, 120);   /* fill period passes 300 m from the benches; no pavement: no movers */
    CHECK(npc_count(AM_SIT) == 0, "seated during fill despite the distance");
    run(170, 10, 1 / 60.0f, 600);    /* 30 m away: a free seat must be taken although walkers cannot spawn */
    CHECK(npc_count(AM_SIT) > 0, "bench sitter never respawned behind an unplaceable walker quota");
    CHECK(npc_count(AM_WALK) == 0 && npc_count(AM_BIKE) == 0, "movers spawned without pavement");
    write_fixture(NULL);
}

/* ---------------------------------------------------------------- #5 movement checks */
static int crossed_wall(float z0, float z1, float wall) { return (z0 > wall) != (z1 > wall); }

static void test_thin_wall(float dt) {
    int trial, f, bad = 0, stopped = 0;
    for (trial = 0; trial < 8; trial++) {
        WChunk *w;
        AmNpc n = {0};
        float lastz;
        int id;
        reset_world();
        w = add_chunk(5, 0, -1);
        pave(w, -10, -128, 138, 0);
        w->cols = box(-20, -60.05f, 150, -59.95f);   /* 10 cm wall across the whole paved area */
        w->ncols = 1;
        add_chunk(6, 0, 0);
        begin(37.4, -122.1);
        am_hold_spawns(1);
        id = am_npc_place(AM_BIKE, 5 + trial * 0.3f, -56.3f + trial * 0.17f, 0.02f * (trial - 4), 5.2f);
        lastz = -56.3f + trial * 0.17f;
        for (f = 0; f < (int)(6.0f / dt); f++) {
            am_update(40, 0, -40, 0, dt);   /* the player is well off to the side */
            if (!am_npc_get(id, &n)) break;
            if (crossed_wall(lastz, n.z, -60.0f) || (n.z > -60.05f && n.z < -59.95f)) bad++;
            lastz = n.z;
        }
        if (n.z > -60) stopped++;
    }
    CHECK(bad == 0, "cyclist went through a thin wall at %g FPS (%d frames)", 1 / dt, bad);
    CHECK(stopped == 8, "cyclist ended past the wall at %g FPS", 1 / dt);
}

static void test_narrow_path(float dt) {
    int f, side;
    for (side = 0; side < 2; side++) {
        WChunk *w;
        AmNpc n = {0};
        int id, bad = 0, off = 0;
        reset_world();
        w = add_chunk(9, 0, -1);
        add_chunk(10, 0, 0);
        pave(w, 63, -128, 65, 0);                 /* 2 m path, x 63..65 */
        w->cols = box(65.0f, -128, 70, 0);        /* building flush with its east edge */
        w->ncols = 1;
        begin(37.4, -122.1);
        am_hold_spawns(1);
        id = am_npc_place(AM_WALK, 64.0f, -40, 0, 1.4f);
        for (f = 0; f < (int)(10.0f / dt); f++) {
            /* the player stands on the path beside the wall (or the other edge) as the walker passes */
            am_update(side ? 64.8f : 63.2f, 0, -46, 0, dt);
            if (!am_npc_get(id, &n)) break;
            if (n.x >= 65.0f) bad++;
            if (n.x < 63.0f) off++;
        }
        CHECK(bad == 0, "walker entered the wall at %g FPS (player side %d, %d frames)", 1 / dt, side, bad);
        CHECK(off == 0, "walker left the path at %g FPS (player side %d, %d frames)", 1 / dt, side, off);
    }
}

/* ---------------------------------------------------------------- #6 simulated time */
static void test_sim_time(void) {
    AmCounters c30, c60;
    Snap a, b;
    int i;
    write_fixture("{\"format\":1,\"benches\":[[20,20,0],[25,22,0]],\"picnic\":[],\"fountains\":[],\"flags\":[]}");
    paved_world(); begin(37.4, -122.1); run(5, 5, 1 / 30.0f, 300); c30 = am_stats()->total;
    paved_world(); begin(37.4, -122.1); run(5, 5, 1 / 60.0f, 600); c60 = am_stats()->total;
    CHECK(abs(c30.fill_populates - c60.fill_populates) <= 1, "fill passes 30 FPS %d vs 60 FPS %d", c30.fill_populates, c60.fill_populates);
    CHECK(abs(c30.populates - c60.populates) <= 2, "spawn passes in 10 s: 30 FPS %d vs 60 FPS %d", c30.populates, c60.populates);
    CHECK(c60.populates > 100 && c60.populates < 130, "spawn passes in 10 s at 60 FPS: %d", c60.populates);
    /* a fixed-step run gives the same scene whatever the wall-clock time between updates */
    paved_world(); begin(37.4, -122.1); run(5, 5, 1 / 60.0f, 120); snap(&a);
    paved_world(); begin(37.4, -122.1);
    for (i = 0; i < 120; i++) {
        struct timespec ts = {0, 2000000};
        nanosleep(&ts, NULL);
        am_update(5, 0, 5, 0, 1 / 60.0f);
    }
    snap(&b);
    CHECK(!memcmp(&a, &b, sizeof(a)), "fixed-step scene depends on wall-clock time");
    write_fixture(NULL);
}

/* ---------------------------------------------------------------- #19 probe and slot budget */
static void test_probe_budget(void) {
    int i, j, f, s;
    AmCounters pk;
    reset_world();
    for (s = 0; s < 4; s++) {   /* four chunks meet at the origin; the last slots, so a scan visits them all */
        int cx = (s & 1) ? 0 : -1, cz = (s & 2) ? 0 : -1;
        WChunk *w = add_chunk(WC_SLOTS - 1 - s, cx, cz);
        w->cols = &g_rings[g_nrings];
        for (j = 0; j < 20; j++)
            for (i = 0; i < 20; i++)   /* 400 small colliders per chunk, dense near the corner */
                box(cx * 128.0f + 3 + i * 6.2f, cz * 128.0f + 3 + j * 6.2f, cx * 128.0f + 4 + i * 6.2f, cz * 128.0f + 4 + j * 6.2f);
        w->ncols = 400;
        pave(w, -6, -6, 6, 6);   /* only a small paved square at the seam: every replan fails */
    }
    begin(37.4, -122.1);
    am_hold_spawns(1);
    for (i = 0; i < 10; i++) am_npc_place(i & 1 ? AM_BIKE : AM_WALK, -2.5f + (i % 5) * 1.2f, -1.5f + (i / 5) * 3.0f, i * 0.6f, 1.3f);
    memset(&pk, 0, sizeof(pk));
    for (f = 0; f < 240; f++) {
        const AmCounters *c = &am_stats()->last;
        am_update(30, 0, 30, 0, 1 / 60.0f);
#define PK(x) if (c->x > pk.x) pk.x = c->x
        PK(probes); PK(steers);   /* from the first update: all ten movers want to replan at once */
        if (f < 10) continue;      /* the four ring indexes are built one per update first */
        PK(lookups); PK(slot_visits); PK(ring_tests);
#undef PK
    }
    printf("ambient seam: peak per update: %d probes, %d steers, %d cache scans (%d slot visits), %d ring tests; "
           "%d replans deferred in all\n", pk.probes, pk.steers, pk.lookups, pk.slot_visits, pk.ring_tests, am_stats()->total.steers_deferred);
    CHECK(pk.steers <= AM_STEERS_PER_UPDATE, "steers per update %d", pk.steers);
    CHECK(am_stats()->total.steers_deferred > 0, "no replans were deferred with 10 failing movers");
    CHECK(pk.probes <= AM_STEER_PROBES + 12 * 6, "pavement probes per update %d", pk.probes);
    CHECK(pk.lookups <= 12 && pk.slot_visits <= 12 * WC_SLOTS, "cache scans per update %d (%d slots)", pk.lookups, pk.slot_visits);
    CHECK(pk.ring_tests <= 1500, "collider ring tests per update %d", pk.ring_tests);
    CHECK(am_stats()->peak.index_builds <= 1, "ring index builds per update %d", am_stats()->peak.index_builds);
}

int main(int argc, char **argv) {
    snprintf(g_dir, sizeof(g_dir), "%s", argc > 1 ? argv[1] : "build/ambient-test");
    unsetenv("PN_AMBIENT"); unsetenv("PN_AMB_DEMO"); unsetenv("PN_AMB_BUDGET");
    g_app.cfg.ambient = 1;
    {   /* the scratch dir */
        char cmd[400];
        snprintf(cmd, sizeof(cmd), "mkdir -p '%s'", g_dir);
        if (system(cmd) != 0) return 2;
    }
    test_loader();
    test_seed();
    test_spawn_rotation();
    test_thin_wall(1 / 20.0f);
    test_thin_wall(1 / 60.0f);
    test_narrow_path(1 / 20.0f);
    test_narrow_path(1 / 60.0f);
    test_sim_time();
    test_probe_budget();
    am_end();
    printf("test_ambient: %d checks, %d failed\n", g_checks, g_fail);
    return g_fail ? 1 : 0;
}
