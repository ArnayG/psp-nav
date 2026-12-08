/* Ambient life (src/world3d/ambient.c) regression tests, headless: the chunk cache is filled in memory
 * (pavement bits and collider rings, no pack file), rendering is stubbed. Review 4 findings 2-6 and 19.
 *   build/test_ambient <scratch dir>    (writes its ambient.json fixtures there) */
#include "../src/world3d/ambient.h"
#include "../src/world3d/daylight.h"
#include "../src/world3d/phys.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

App g_app;
static char g_dir[300];
const char *app_path(const char *rel) { return rel; }
static long g_drawn;   /* vertices submitted by am_draw */
void r_draw_tris(const Vertex *v, int n, int flags) { (void)v; (void)flags; g_drawn += n; }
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

/* ---------------------------------------------------------------- nav.bin path following */
/* Fixture graph: a building block (20..60 m square) with a sidewalk loop 5 m around it, a road loop
 * (bike, 7 m wide) 15 m around it, a crossing between them, and optionally a chain straight through
 * the building (to get a mover stuck). */
typedef struct { float x, z; } P2;
static P2 g_nn[64];
static struct { int a, b, kind, flags, width_q4, n; P2 v[8]; } g_ch[64];
static int g_nnn, g_nch;
static int nn_add(float x, float z) { g_nn[g_nnn].x = x; g_nn[g_nnn].z = z; return g_nnn++; }
static void ch_add(int a, int b, int kind, int flags, float width) {
    g_ch[g_nch].a = a; g_ch[g_nch].b = b; g_ch[g_nch].kind = kind; g_ch[g_nch].flags = flags;
    g_ch[g_nch].width_q4 = (int)(width * 4); g_ch[g_nch].n = 0; g_nch++;
}
static void write_nav(int left, int truncate) {
    char path[400];
    FILE *f;
    int i, k, nv = 0;
    unsigned char h[24] = {'P', 'N', 'N', 'V', 1, 0, 0, 0};
    for (i = 0; i < g_nch; i++) nv += g_ch[i].n;
    h[6] = (unsigned char)left;
    h[8] = (unsigned char)g_nnn; h[12] = (unsigned char)g_nch; h[16] = (unsigned char)nv;
    snprintf(path, sizeof(path), "%s/nav.bin", g_dir);
    f = fopen(path, "wb");
    if (!f) { perror(path); exit(2); }
    fwrite(h, 1, 24, f);
    for (i = 0; i < g_nnn; i++) {
        int16_t n[4] = {(int16_t)(g_nn[i].x * 8), (int16_t)(g_nn[i].z * 8), 0, 0};
        fwrite(n, 2, 4, f);
    }
    for (i = 0; i < g_nch; i++) {
        uint16_t ab[2] = {(uint16_t)g_ch[i].a, (uint16_t)g_ch[i].b};
        unsigned char r[4] = {(unsigned char)g_ch[i].n, (unsigned char)(g_ch[i].kind << 6 | g_ch[i].flags), (unsigned char)g_ch[i].width_q4, 0};
        fwrite(ab, 2, 2, f); fwrite(r, 1, 4, f);
    }
    for (i = 0; i < g_nch; i++) {
        float x = g_nn[g_ch[i].a].x, z = g_nn[g_ch[i].a].z;
        for (k = 0; k < g_ch[i].n; k++) {
            signed char d[2] = {(signed char)((g_ch[i].v[k].x - x) * 4), (signed char)((g_ch[i].v[k].z - z) * 4)};
            fwrite(d, 1, 2, f);
            x = g_ch[i].v[k].x; z = g_ch[i].v[k].z;
        }
    }
    if (nv & 1) fputc(0, f), fputc(0, f);
    fclose(f);
    (void)truncate;
}
static void remove_nav(void) { char path[400]; snprintf(path, sizeof(path), "%s/nav.bin", g_dir); remove(path); }

/* the block world: 3 x 3 chunks, nothing paved (movers must not need the paint), the building ring */
static WCol *g_bld;
static void block_world(int wall_chain) {
    int i, j, s = 0, sw[4], rd[4], k;
    static const float SQ[4][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}};
    reset_world();
    for (j = -1; j <= 1; j++)
        for (i = -1; i <= 1; i++) add_chunk(100 + s++, i, j);
    g_bld = box(20, 20, 60, 60);
    for (s = 0; s < 9; s++) if (g_cc.slot[100 + s].cx == 0 && g_cc.slot[100 + s].cz == 0) { g_cc.slot[100 + s].cols = g_bld; g_cc.slot[100 + s].ncols = 1; }
    g_nnn = g_nch = 0;
    for (k = 0; k < 4; k++) sw[k] = nn_add(15 + SQ[k][0] * 50, 15 + SQ[k][1] * 50);   /* sidewalk loop corners */
    for (k = 0; k < 4; k++) rd[k] = nn_add(5 + SQ[k][0] * 70, 5 + SQ[k][1] * 70);     /* road loop corners */
    for (k = 0; k < 4; k++) {
        ch_add(sw[k], sw[(k + 1) % 4], 0, 2, 2.0f);
        g_ch[g_nch - 1].v[0].x = (g_nn[sw[k]].x + g_nn[sw[(k + 1) % 4]].x) * 0.5f;   /* a midpoint vertex */
        g_ch[g_nch - 1].v[0].z = (g_nn[sw[k]].z + g_nn[sw[(k + 1) % 4]].z) * 0.5f;
        g_ch[g_nch - 1].n = 1;
        ch_add(rd[k], rd[(k + 1) % 4], 1, 0, 7.0f);
    }
    ch_add(sw[0], rd[0], 2, 0, 3.0f);   /* a crossing to the road corner (walkers only) */
    if (wall_chain) {   /* straight through the building: from the sidewalk's west midpoint to the east one */
        int a = nn_add(15, 40), b = nn_add(65, 40);
        ch_add(a, b, 0, 1, 2.0f);
    }
}
static float seg_dist(float px, float pz, float ax, float az, float bx, float bz, float *side) {
    float dx = bx - ax, dz = bz - az, l2 = dx * dx + dz * dz, t = l2 > 0 ? ((px - ax) * dx + (pz - az) * dz) / l2 : 0, qx, qz;
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    qx = ax + dx * t; qz = az + dz * t;
    if (side) *side = (px - ax) * (-dz) + (pz - az) * dx;   /* > 0: right of a->b (x east, z south) */
    return sqrtf((px - qx) * (px - qx) + (pz - qz) * (pz - qz));
}
/* distance to the nearest edge of a square loop [lo, hi]^2 */
static float loop_dist(float x, float z, float lo, float hi) {
    float d = 1e9f, t;
    t = seg_dist(x, z, lo, lo, hi, lo, NULL); if (t < d) d = t;
    t = seg_dist(x, z, hi, lo, hi, hi, NULL); if (t < d) d = t;
    t = seg_dist(x, z, hi, hi, lo, hi, NULL); if (t < d) d = t;
    t = seg_dist(x, z, lo, hi, lo, lo, NULL); if (t < d) d = t;
    return d;
}

static void test_nav_follow(void) {
    int left, f;
    for (left = 0; left < 2; left++) {
        AmNpc n;
        int w, b, off_walk = 0, off_bike = 0, wrong_side = 0, samples = 0;
        float wx0, wz0, moved_w = 0, moved_b = 0, lx, lz, bx, bz, lane_sum = 0;
        block_world(0);
        write_nav(left, 0);
        write_fixture(NULL);
        begin(37.4, -122.1);
        CHECK(am_nav_nodes() == 8, "nav fixture loaded %d nodes", am_nav_nodes());
        am_hold_spawns(1);
        w = am_npc_place(AM_WALK, 40, 14, 1.57f, 1.3f);
        b = am_npc_place(AM_BIKE, 40, 5, 1.57f, 4.5f);
        am_npc_get(w, &n); wx0 = n.x; wz0 = n.z; lx = n.x; lz = n.z;
        am_npc_get(b, &n); bx = n.x; bz = n.z;
        CHECK(n.route, "placed cyclist is not on the graph");
        for (f = 0; f < 60 * 60; f++) {
            float d, side;
            am_update(40, 0, 40, 0, 1 / 60.0f);
            if (!am_npc_get(w, &n)) break;
            moved_w += sqrtf((n.x - lx) * (n.x - lx) + (n.z - lz) * (n.z - lz)); lx = n.x; lz = n.z;
            if (f > 300 && loop_dist(n.x, n.z, 15, 65) > 1.2f && seg_dist(n.x, n.z, 15, 15, 5, 5, NULL) > 1.2f && loop_dist(n.x, n.z, 5, 75) > 1.2f) off_walk++;
            if (phys_in_ring(g_bld, n.x, n.z)) off_walk += 1000;
            if (!am_npc_get(b, &n)) break;
            moved_b += sqrtf((n.x - bx) * (n.x - bx) + (n.z - bz) * (n.z - bz)); bx = n.x; bz = n.z;
            d = loop_dist(n.x, n.z, 5, 75);
            if (f > 300) {
                /* travel direction from yaw: forward (sin, -cos); right of it = (cos, sin) */
                float rx = cosf(n.yaw), rz = sinf(n.yaw), cx = n.x - 40, cz = n.z - 40, r = sqrtf(cx * cx + cz * cz) + 1e-4f;
                float out = (cx * rx + cz * rz) / r;   /* > 0: the right side faces away from the block centre */
                (void)side;
                if (d > 3.2f) off_bike++;
                samples++; lane_sum += d;
                /* going round the loop, the lane is outside (right-hand traffic) when the right side faces out
                 * and the cyclist is outside the centre line */
                {
                    float m = fmaxf(fabsf(n.x - 40), fabsf(n.z - 40));   /* square "radius": 35 on the centre line */
                    if (d > 0.4f && d < 3.2f && ((m > 35) != (out > 0)) != (left != 0)) wrong_side++;
                }
            }
        }
        printf("ambient nav (%s traffic): walker %.0f m, cyclist %.0f m, mean lane offset %.2f m\n", left ? "left" : "right",
               moved_w, moved_b, samples ? lane_sum / samples : 0);
        CHECK(moved_w > 40, "walker made %.1f m in 60 s on the graph", moved_w);
        CHECK(moved_b > 150, "cyclist made %.1f m in 60 s on the graph", moved_b);
        CHECK(off_walk == 0, "walker off its edges / in the building (%d frames, %s)", off_walk, left ? "left" : "right");
        CHECK(off_bike == 0, "cyclist off the road (%d frames)", off_bike);
        CHECK(wrong_side < samples / 10, "cyclist on the wrong side of the road %d / %d frames (%s traffic)", wrong_side, samples, left ? "left" : "right");
        CHECK(samples && lane_sum / samples > 1.0f && lane_sum / samples < 2.6f, "lane offset %.2f", samples ? lane_sum / samples : 0);
        (void)wx0; (void)wz0;
    }
    remove_nav();
}

static void test_nav_stuck(void) {
    int f, inside = 0, gone = 0, rerouted = 0;
    AmNpc n;
    int id;
    block_world(1);
    write_nav(0, 0);
    write_fixture(NULL);
    begin(37.4, -122.1);
    am_hold_spawns(1);
    id = am_npc_place(AM_WALK, 15.5f, 40, 1.57f, 1.3f);   /* at the wall chain's west end, facing east into the wall */
    for (f = 0; f < 60 * 30; f++) {
        am_update(0, 0, -30, 0, 1 / 60.0f);
        if (!am_npc_get(id, &n)) { gone = 1; break; }
        if (phys_in_ring(g_bld, n.x, n.z)) inside++;
    }
    rerouted = am_stats()->total.reroutes;
    printf("ambient nav stuck: %d reroutes, %d fades, gone %d\n", rerouted, am_stats()->total.fades, gone);
    CHECK(inside == 0, "walker inside the building %d frames", inside);
    CHECK(rerouted + am_stats()->total.fades > 0 || gone, "a blocked walker was never re-routed or faded");
    /* a walker boxed in by props (a pen it cannot leave): re-routed after 2 s, faded after 4 s, then
     * respawned elsewhere out of view; never inside a collider meanwhile */
    block_world(0);
    box(37.0f, 8.0f, 43.0f, 8.4f); box(37.0f, 11.6f, 43.0f, 12.0f); box(37.0f, 8.0f, 37.4f, 12.0f); box(42.6f, 8.0f, 43.0f, 12.0f);
    for (f = 0; f < WC_SLOTS; f++) if (g_cc.slot[f].used && g_cc.slot[f].cols == g_bld) g_cc.slot[f].ncols = 5;
    write_nav(0, 0);
    begin(37.4, -122.1);
    am_hold_spawns(1);
    id = am_npc_place(AM_WALK, 40, 10, 1.57f, 1.3f);
    {
        int r_at = -1, f_at = -1, in_pen = 0, k;
        for (f = 0; f < 60 * 8; f++) {
            am_update(40, 0, 40, 0, 1 / 60.0f);
            if (r_at < 0 && am_stats()->total.reroutes > 0) r_at = f;
            if (f_at < 0 && am_stats()->total.fades > 0) f_at = f;
            if (am_npc_get(id, &n)) for (k = 0; k < 5; k++) if (phys_in_ring(&g_rings[k], n.x, n.z)) in_pen++;
        }
        am_npc_get(id, &n);
        printf("ambient nav pen: re-routed at %.2f s, faded at %.2f s, now at %.1f %.1f (used %d)\n", r_at / 60.0f, f_at / 60.0f, n.x, n.z, n.used);
        /* the first window may still see it walk into the pen wall; then 2 s windows without 0.3 m */
        CHECK(r_at >= 110 && r_at <= 250, "re-route within two 2 s windows (frame %d)", r_at);
        CHECK(f_at - r_at >= 115 && f_at - r_at <= 125, "fade one window after the re-route (frames %d -> %d)", r_at, f_at);
        CHECK(in_pen == 0, "walker inside a collider %d frames", in_pen);
        CHECK(!n.used || n.x < 37 || n.x > 43 || n.z < 8 || n.z > 12, "the faded walker came back inside the pen");
        CHECK(!n.used || n.route, "the respawned walker is off the graph");
    }
    remove_nav();
}

/* Five simulated minutes of a full scene on the graph with the player walking about: nobody inside a
 * collider, every mover on the graph, people actually spawn and move. */
static void test_nav_long_run(void) {
    int f, bad = 0, routed = 0, movers = 0, i;
    float t = 0;
    block_world(0);
    write_nav(0, 0);
    write_fixture("{\"format\":1,\"benches\":[[16,30,90]],\"picnic\":[],\"fountains\":[],\"flags\":[]}");
    begin(37.4, -122.1);
    for (f = 0; f < 60 * 300; f++, t += 1 / 60.0f) {
        float px = 40 + 45 * cosf(t * 0.05f), pz = 40 + 45 * sinf(t * 0.05f);
        AmNpc n;
        am_update(px, 0, pz, 1.2f, 1 / 60.0f);
        if (f % 30) continue;
        for (i = 0; i < 12; i++) {
            if (!am_npc_get(i, &n) || n.kind == AM_SIT || n.kind == AM_LAWN) continue;
            movers++;
            if (n.route) routed++;
            if (phys_in_ring(g_bld, n.x, n.z)) bad++;
        }
    }
    printf("ambient nav long run: %d mover samples, %d on the graph, %d spawns, %d reroutes, %d fades\n", movers, routed,
           am_stats()->total.nav_spawns, am_stats()->total.reroutes, am_stats()->total.fades);
    CHECK(movers > 100, "too few movers in 5 min on the graph (%d samples)", movers);
    CHECK(routed == movers, "movers off the graph: %d of %d", movers - routed, movers);
    CHECK(bad == 0, "movers inside the building footprint: %d samples", bad);
    CHECK(am_stats()->peak.ring_tests <= 1500 && am_stats()->peak.probes <= AM_STEER_PROBES + 12 * 6, "nav update cost: %d ring tests %d probes",
          am_stats()->peak.ring_tests, am_stats()->peak.probes);
    write_fixture(NULL);
    remove_nav();
}

static void test_nav_fallback(void) {
    int i, routed = 0, movers = 0;
    AmNpc n;
    remove_nav();
    paved_world(); begin(37.4, -122.1); run(5, 5, 1 / 60.0f, 120);
    CHECK(am_nav_nodes() == 0, "no nav.bin, yet a graph is loaded");
    for (i = 0; i < 12; i++) if (am_npc_get(i, &n) && (n.kind == AM_WALK || n.kind == AM_BIKE)) { movers++; routed += n.route; }
    CHECK(movers > 0 && routed == 0, "without nav.bin movers wander the paint (%d movers, %d routed)", movers, routed);
    /* a corrupt file (bad chain index) is ignored the same way */
    block_world(0);
    g_ch[0].b = 200;
    write_nav(0, 0);
    paved_world(); begin(37.4, -122.1); run(5, 5, 1 / 60.0f, 120);
    CHECK(am_nav_nodes() == 0, "corrupt nav.bin was loaded");
    for (i = 0, movers = 0; i < 12; i++) if (am_npc_get(i, &n) && (n.kind == AM_WALK || n.kind == AM_BIKE)) movers++;
    CHECK(movers > 0, "corrupt nav.bin: no wandering movers either");
    remove_nav();
}

/* ---------------------------------------------------------------- new lists: generated benches/flags, play, props, life */
static void test_life_lists(void) {
    float x, z, a;
    int k, n, i, catchers = 0, mail = 0;
    paved_world();
    write_fixture("{\"format\":1,\"benches\":[[10,20,90]],\"benches_gen\":[[30,5,0],[1,2,3,4],[1e9,0,0]],"
                  "\"flags\":[[0,0,0]],\"flags_gen\":[[12,12],[1,1,1]],"
                  "\"play\":[[20,20,45,0],[25,-20,0,1],[0,0,0,2],[0,0,0,0.5]],"
                  "\"bikes\":[[5,5,10,1]],\"sprinklers\":[[8,8,180],[8,8]],\"pool\":[[3,3,0,0],[4,4,0,1],[4,4,0,9]],"
                  "\"pois\":[[0,0,1],[\"x\",0,0]],\"life\":{\"students\":0.65,\"mail\":1}}");
    begin(37.4, -122.1);
    n = am_points(0, 1, &x, &z, &a, &k);
    CHECK(n == 2 && k == 1 && x == 30, "benches + generated: %d, gen kind %d", n, k);
    am_points(0, 0, &x, &z, &a, &k);
    CHECK(k == 0, "OSM bench kind %d", k);
    n = am_points(3, 1, &x, &z, &a, &k);
    CHECK(n == 2 && k == 2 && x == 12, "flags + generated: %d kind %d", n, k);
    n = am_points(4, 1, &x, &z, &a, &k);
    CHECK(n == 2 && k == 1, "play spots %d kind %d", n, k);
    CHECK(am_points(5, 0, &x, &z, &a, &k) == 1 && k == 1, "kid's bike");
    CHECK(am_points(6, 0, &x, &z, &a, &k) == 1 && fabsf(a - 3.14159265f) < 1e-3f, "sprinkler yaw %g", a);
    CHECK(am_points(7, 0, &x, &z, &a, &k) == 2, "pool props");
    CHECK(am_stats()->rejected == 7, "rejected rows %d, want 7 (pois need a nav graph)", am_stats()->rejected);
    /* a campus with play spots gets a pair playing catch in the daytime */
    run(0, 0, 1 / 30.0f, 30 * 20);
    for (i = 0; i < 12; i++) { AmNpc m; if (am_npc_get(i, &m)) { catchers += m.kind == AM_CATCH; mail += m.kind == AM_MAIL; } }
    CHECK(catchers == 1, "catch pairs on campus: %d", catchers);
    CHECK(mail == 0, "mail carrier on a campus");
    {   /* draw with every prop in view: within the triangle budget, nothing allocated */
        static const float eye[3] = {0, 1.6f, 0}, pl[6][4] = {{0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}};
        am_set_night(0);
        am_draw(eye, pl);
    }
    write_fixture(NULL);
}

/* ---------------------------------------------------------------- squash: hit test and timeline */
static void test_squash(void) {
    float ky, kxz;
    int a, b, s, hits, i;
    AmNpc n;
    paved_world();
    write_fixture(NULL);
    begin(37.4, -122.1);
    am_hold_spawns(1);
    a = am_npc_place(AM_WALK, 5.0f, -30.0f, 0, 1.3f);      /* in the lane of a car heading north (yaw 0) */
    b = am_npc_place(AM_WALK, 8.0f, -30.0f, 0, 1.3f);      /* 3 m to the side: missed */
    s = am_npc_place(AM_SIT, 5.0f, -31.0f, 0, 0);          /* seated: never squashed */
    CHECK(a >= 0 && b >= 0 && s >= 0, "placed %d %d %d", a, b, s);
    CHECK(am_squash_check(5.0f, -30.5f, 0, 0.9f, 2.3f, 1.5f) == 0, "squashed below the minimum speed");
    hits = am_squash_check(5.0f, -30.5f, 0, 0.9f, 2.3f, 12.0f);
    CHECK(hits == 1, "car over one walker: %d hits", hits);
    am_npc_get(a, &n); CHECK(n.squash > 0, "walker not flat");
    am_npc_get(b, &n); CHECK(n.squash == 0, "walker beside the car went flat");
    am_npc_get(s, &n); CHECK(n.squash == 0, "sitter went flat");
    CHECK(am_squash_check(5.0f, -30.5f, 0, 0.9f, 2.3f, 12.0f) == 0, "squashed twice");
    /* a bike (0.7 m box) clips the second one when it rides past at 5 m/s, along its side (yaw 90 = east) */
    CHECK(am_squash_check(7.5f, -30.0f, 90, 0.7f, 0.7f, 5.0f) == 1, "bike missed the walker 0.5 m away");
    /* timeline: flat within 0.08 s, flat at 2.5 s, stretched past 1 just after 3 s, upright after 3.3 s */
    am_squash_scale(0.04f, &ky, &kxz); CHECK(ky < 1 && ky > 0.06f && kxz > 1, "mid-flatten %g %g", ky, kxz);
    am_squash_scale(0.08f, &ky, &kxz); CHECK(fabsf(ky - 0.06f) < 1e-3f && fabsf(kxz - 1.4f) < 1e-3f, "flat %g %g", ky, kxz);
    am_squash_scale(2.5f, &ky, &kxz); CHECK(ky == 0.06f && kxz == 1.4f, "still flat %g", ky);
    am_squash_scale(3.12f, &ky, &kxz); CHECK(fabsf(ky - 1.3f) < 1e-3f, "boing stretch %g", ky);
    am_squash_scale(3.31f, &ky, &kxz); CHECK(ky == 1 && kxz == 1, "upright %g", ky);
    {   /* the walker stays put while flat, then pops up and walks on */
        float x0, z0;
        am_npc_get(a, &n); x0 = n.x; z0 = n.z;
        run(0, -10, 1 / 30.0f, 30 * 2);
        am_npc_get(a, &n);
        CHECK(n.used && n.squash > 1.9f && n.x == x0 && n.z == z0, "flat walker moved or vanished (%g)", n.squash);
        run(0, -10, 1 / 30.0f, 45);
        am_npc_get(a, &n);
        CHECK(n.used && n.squash == 0, "walker never popped back up (%g)", n.squash);
        CHECK(am_squash_pops() == 2, "pop count");
        run(0, -10, 1 / 30.0f, 60);
        am_npc_get(a, &n);
        CHECK(fabsf(n.x - x0) + fabsf(n.z - z0) > 0.5f, "walker did not walk on after popping up");
    }
    for (i = 0; i < 12; i++) am_npc_place(AM_WALK, 20.0f + (i % 3) * 0.3f, -40.0f, 0, 1.3f);
    hits = am_squash_check(20.3f, -40.0f, 0, 1.0f, 2.5f, 10.0f);
    for (i = 0, s = 0; i < 12; i++) s += am_npc_get(i, &n) && n.squash > 0;
    CHECK(s <= 8, "%d flat at once (cap 8)", s);
    {   /* draw a flat crowd: within budget, nothing allocated */
        static const float eye[3] = {20, 1.6f, -30}, pl[6][4] = {{0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}};
        am_draw(eye, pl);
    }
    am_hold_spawns(0);
}

/* ---------------------------------------------------------------- figures next to the chase camera are skipped */
static void test_near_camera(void) {
    static const float pl[6][4] = {{0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}, {0, 0, 0, 1e6f}};
    float far_eye[3] = {5, 1.6f, -36}, near_eye[3] = {5.6f, 1.6f, -30}, none_eye[3] = {5, 1.6f, 60};
    long far_n, near_n, none_n;
    int w;
    paved_world();
    write_fixture(NULL);
    begin(37.4, -122.1);
    am_hold_spawns(1);
    w = am_npc_place(AM_WALK, 5.0f, -30.0f, 0, 0);
    CHECK(w >= 0, "placed walker");
    g_drawn = 0; am_draw(none_eye, pl); none_n = g_drawn;     /* everything else in the scene: the walker is 90 m away */
    g_drawn = 0; am_draw(far_eye, pl); far_n = g_drawn;
    g_drawn = 0; am_draw(near_eye, pl); near_n = g_drawn;
    CHECK(far_n > none_n, "walker 6 m from the camera not drawn (%ld vs %ld)", far_n, none_n);
    CHECK(near_n <= none_n, "walker 0.6 m from the camera still drawn (%ld vs %ld)", near_n, none_n);
    am_hold_spawns(0);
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
    test_nav_follow();
    test_nav_stuck();
    test_nav_long_run();
    test_nav_fallback();
    test_life_lists();
    test_squash();
    test_near_camera();
    am_end();
    printf("test_ambient: %d checks, %d failed\n", g_checks, g_fail);
    return g_fail ? 1 : 0;
}
