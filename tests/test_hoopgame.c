/* Tests: hoops minigame flow (src/world3d/hoopgame.c) driven through its public API with the render,
 * audio calls stubbed out (avatar.c is linked for real):
 *   - zone.json hoop rows and saved counters are validated (bad rows / values are rejected)
 *   - the hoop prompt ignores a player on a platform above (or below) the court
 *   - every legal shooter spot, including sliding along the front boundary, has a solvable and
 *     makeable centred shot
 *   - the 60 s challenge lasts 60 s of play at 5/15/30/60 FPS, and a release just before the deadline
 *     still scores
 *   - counters saturate instead of overflowing, and a short save write leaves the old record readable
 * Build: make -f Makefile.desktop test (build/test_hoopgame <scratch dir>). */
#include "../src/world3d/hoopgame.h"
#include "../src/world3d/hoops.h"
#include "../src/world3d/avatar.h"
#include "../src/audio/audio_out.h"
#include "../src/platform/desktop/file_atomic.h"
#include "../src/app.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static int g_fail, g_pass;
#define CHECK(c, ...) do { if (c) g_pass++; else { g_fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* ---- stubs for what hoopgame.c draws / plays ---- */
static char g_dir[512];
App g_app;   /* avatar.c reads data_dir (left empty: no appearance.ini load) */
const char *app_path(const char *rel) {
    static char buf[4][700];
    static int i;
    char *b = buf[i++ & 3];
    snprintf(b, sizeof(buf[0]), "%s/%s", g_dir, rel);
    return b;
}
SfxHandle snd_play(SfxId id, float vol, float pan, float param) { SfxHandle h; (void)id; (void)vol; (void)pan; (void)param; memset(&h, 0, sizeof(h)); return h; }
void d2_rect(float x, float y, float w, float h, uint32_t c) { (void)x; (void)y; (void)w; (void)h; (void)c; }
int d2_text_width(const char *s, float scale) { return (int)(strlen(s) * 8 * scale); }
void d2_text(float x, float y, const char *s, uint32_t c, float scale) { (void)x; (void)y; (void)s; (void)c; (void)scale; }
void d2_text_halo(float x, float y, const char *s, uint32_t c, uint32_t h, float scale) { (void)x; (void)y; (void)s; (void)c; (void)h; (void)scale; }
void d2_text_center(float cx, float y, const char *s, uint32_t c, float scale) { (void)cx; (void)y; (void)s; (void)c; (void)scale; }
void hud_prompt(const char *text, uint32_t accent) { (void)text; (void)accent; }
void r_set_model(const float *m) { (void)m; }
void r_blend(int on) { (void)on; }
void r_draw_tris(const Vertex *v, int n, int flags) { (void)v; (void)n; (void)flags; }

/* ---- helpers ---- */
static void write_text(const char *rel, const char *text) {
    FILE *f = fopen(app_path(rel), "wb");
    if (!f) { printf("cannot write %s\n", app_path(rel)); exit(2); }
    fputs(text, f);
    fclose(f);
}
static char *read_text(const char *rel) {
    static char b[1024];
    FILE *f = fopen(app_path(rel), "rb");
    size_t n;
    if (!f) return NULL;
    n = fread(b, 1, sizeof(b) - 1, f);
    fclose(f);
    b[n] = 0;
    return b;
}
static int file_exists(const char *rel) { struct stat st; return stat(app_path(rel), &st) == 0; }

static float g_feet[3], g_yaw;
static void frame(uint32_t held, uint32_t pressed, float ax, float ay, float dt) {
    Input in;
    memset(&in, 0, sizeof(in));
    in.held = held | pressed;
    in.pressed = pressed;
    in.ax = ax; in.ay = ay;
    hg_update(&in, dt, g_feet, &g_yaw);
}

/* Hoop 1 of the fixture: origin (100, 0, 100), yaw 0, so world = origin + local. */
#define HX 100.0f
#define HZ 100.0f
static const char ZONE[] =
    "{ \"hoops\": [\n"
    "  [10, 2.0, 20, 90],\n"          /* 0: valid, court 2 m up (on a podium) */
    "  [\"1\", 0, 0, 0],\n"           /* string field */
    "  [1, 2, 3],\n"                  /* short row */
    "  [1, 2, 3, 4, 5],\n"            /* long row */
    "  null, {\"x\": 1}, [1, null, 3, 4], [true, 0, 0, 0],\n"
    "  [1e300, 0, 0, 0], [0, 0, -2e6, 0], [0, 1e5, 0, 0], [0, 0, 0, 1e9],\n"
    "  [100, 0, 100, 0]\n"            /* 1: valid, ground-level court */
    "] }\n";

static void test_load(void) {
    HgState s;
    int n;
    mkdir(app_path("user"), 0777);
    write_text("user/minigames.json",
               "{ \"hoops\": { \"best_streak\": 1000000000, \"best_timed\": 1000000001, "
               "\"horse_wins\": 2.5, \"horse_losses\": \"7\" } }");
    write_text("zone.json", ZONE);
    n = hg_begin(app_path("zone.json"), 0.15f);
    CHECK(n == 2, "only the two valid hoop rows load (got %d)", n);
    hg_state(&s);
    CHECK(s.best_streak == 1000000000, "max counter loads exactly (%d)", s.best_streak);
    CHECK(s.best_timed == 0 && s.horse_wins == 0 && s.horse_losses == 0,
          "over-range / fractional / string counters read as 0 (%d %d %d)", s.best_timed, s.horse_wins, s.horse_losses);
    write_text("user/minigames.json", "{ \"hoops\": { \"best_streak\": -1, \"best_timed\": 37, \"horse_wins\": 1e300, \"horse_losses\": 3 } }");
    hg_begin(app_path("zone.json"), 0.15f);
    hg_state(&s);
    CHECK(s.best_streak == 0 && s.best_timed == 37 && s.horse_wins == 0 && s.horse_losses == 3,
          "negative / infinite counters rejected, valid kept (%d %d %d %d)", s.best_streak, s.best_timed, s.horse_wins, s.horse_losses);
    write_text("user/minigames.json", "{ \"hoops\": [1, 2] }");
    hg_begin(app_path("zone.json"), 0.15f);
    hg_state(&s);
    CHECK(s.best_streak == 0 && s.best_timed == 0, "non-object hoops record reads as empty");
}

static void test_near_floor(void) {
    /* hoop 1 court front: local (0, -2.2) = world (100, 97.8); hoop 0 (yaw 90): world (12.2, 20) */
    CHECK(hg_near(HX, 0.0f, HZ - 2.2f) == 1, "prompt on the court");
    CHECK(hg_near(HX, 0.15f, HZ - 2.2f) == 1, "prompt beside the painted court (terrain under the paint)");
    CHECK(hg_near(HX, 4.5f, HZ - 2.2f) == -1, "no prompt on a platform 4.5 m above the court");
    CHECK(hg_near(HX, 1.5f, HZ - 2.2f) == -1, "no prompt on a 1.5 m ledge above the court");
    CHECK(hg_near(HX, -3.0f, HZ - 2.2f) == -1, "no prompt from an underpass below the court");
    CHECK(hg_near(12.2f, 2.0f, 20.0f) == 0, "prompt on the raised court");
    CHECK(hg_near(12.2f, 0.0f, 20.0f) == -1, "no prompt from the ground below the raised court");
}

/* Perfect, centred release from local spot (x, z) as the game takes it. */
static int makeable(const HoopGeom *g, float x, float z, float *speed) {
    float dx = g->rim[0] - x, dz = g->rim[2] - z, d = sqrtf(dx * dx + dz * dz);
    float p[3] = {x + dx / d * 0.25f, 2.15f, z + dz / d * 0.25f}, v[3], yaw, el, sp;
    Ball b;
    int i;
    el = hoops_shot_elev(g, p);
    sp = hoops_ideal_speed(g, p, el, &yaw);
    *speed = sp;
    if (!(sp > 0)) return 0;
    hoops_velocity(sp * hoops_power_scale(HOOPS_SWEET), el, yaw, v);
    ball_launch(&b, p, v);
    for (i = 0; i < 300 && !b.scored; i++) ball_step(&b, g, 1.0f / 60.0f);
    return b.scored;
}

static void test_spots(void) {
    HoopGeom g;
    HgState s;
    int dir, f, bad_region = 0, bad_speed = 0, bad_make = 0, samples = 0, front = 0;
    float min_d = 1e9f, min_sp = 1e9f;
    hoops_geom(&g, 0.15f);
    hg_start(1, HX, HZ - 2.2f);
    /* stick right then left while pushing toward the rim: slides into the radial / front corner */
    for (dir = 0; dir < 4; dir++) {
        float ax = dir & 1 ? -1.0f : 1.0f, ay = dir < 2 ? -0.6f : 0.0f;
        for (f = 0; f < 900; f++) {
            float x, z, d, sp;
            frame(BTN_L, 0, ax, ay, 1.0f / 60.0f);
            hg_state(&s);
            x = s.spot[0]; z = s.spot[1];
            d = hoops_dist(&g, x, z);
            if (d < min_d) min_d = d;
            if (d < 1.3f - 1e-3f || d > 9.5f + 1e-3f || z > g.rim[2] - 0.6f + 1e-4f) bad_region++;
            if (fabsf(z - (g.rim[2] - 0.6f)) < 1e-3f) front++;
            if (f % 15 == 0) {
                samples++;
                if (!makeable(&g, x, z, &sp)) {
                    if (!(sp > 0)) bad_speed++;
                    else bad_make++;
                    if (bad_make + bad_speed < 4) printf("  spot (%.2f, %.2f) d %.2f speed %.2f not makeable\n", x, z, d, sp);
                }
                if (sp < min_sp) min_sp = sp;
            }
        }
    }
    CHECK(front > 100, "the stick reached the front boundary (%d frames on it)", front);
    CHECK(bad_region == 0, "every spot stays in the legal region (%d outside, min d %.3f)", bad_region, min_d);
    CHECK(bad_speed == 0 && min_sp > 0, "every legal spot has a positive ideal launch speed (%d zero, min %.2f)", bad_speed, min_sp);
    CHECK(bad_make == 0, "a perfect centred shot goes in from every sampled spot (%d of %d miss)", bad_make, samples);
    /* the corner itself, both sides */
    {
        float lo = sqrtf(1.3f * 1.3f - 0.6f * 0.6f), sp;
        CHECK(makeable(&g, lo, g.rim[2] - 0.6f, &sp) && makeable(&g, -lo, g.rim[2] - 0.6f, &sp), "front/radial corners are makeable");
    }
    frame(0, BTN_CIRCLE, 0, 0, 1.0f / 60.0f);
}

/* Air ball: tap cross (one frame of charge). */
static void brick(float dt) { frame(0, BTN_CROSS, 0, 0, dt); frame(0, 0, 0, 0, dt); }

static void test_timed(void) {
    static const float FPS[] = {5, 15, 30, 60};
    int k;
    HgState s;
    for (k = 0; k < 4; k++) {
        float dt = 1.0f / FPS[k], t = 0;
        int f;
        hg_start(1, HX, HZ - 4.84f);
        frame(0, BTN_SQUARE, 0, 0, dt);           /* -> 60 s challenge */
        hg_state(&s);
        CHECK(s.mode == 1, "square switches to the challenge");
        frame(0, BTN_CROSS, 0, 0, dt);
        frame(0, 0, 0, 0, dt);                    /* release: the clock starts */
        for (f = 0; f < 100000; f++) {
            frame(0, 0, 0, 0, dt);
            t += dt;
            hg_state(&s);
            if (s.over) break;
        }
        CHECK(s.over && fabsf(t - 60.0f) <= dt + 1e-3f, "%.0f FPS: the minute lasts %.2f s of play", FPS[k], t);
        frame(0, BTN_CIRCLE, 0, 0, dt);
    }
    {   /* a release just before the deadline is still scored after the buzzer */
        float dt = 1.0f / 30.0f;
        int f, m, released = 0;
        float at_release = -1;
        hg_start(1, HX, HZ - 4.84f);
        frame(0, BTN_SQUARE, 0, 0, dt);
        brick(dt);
        for (f = 0; f < 100000; f++) {
            hg_state(&s);
            if (s.holding && s.time_left <= 18 * dt + 0.15f) break;
            frame(0, 0, 0, 0, dt);
        }
        frame(0, BTN_CROSS, 0, 0, dt);           /* charge 18 frames: power 0.706 (sweet 0.72 +- 0.07) */
        for (m = 0; m < 17; m++) frame(BTN_CROSS, 0, 0, 0, dt);
        hg_state(&s);
        at_release = s.time_left;
        frame(0, 0, 0, 0, dt);                   /* release */
        hg_state(&s);
        released = s.in_flight;
        for (f = 0; f < 600 && !s.over; f++) { frame(0, 0, 0, 0, dt); hg_state(&s); }
        CHECK(released && at_release > 0, "released before the deadline (%.3f s left, in flight %d)", at_release, released);
        CHECK(s.over && s.makes == 1 && s.score >= 2, "the buzzer-beater counts: makes %d score %d over %d", s.makes, s.score, s.over);
        CHECK(s.best_timed == s.score, "the new best is recorded (%d)", s.best_timed);
        frame(0, BTN_CIRCLE, 0, 0, dt);
    }
}

static void test_saturate_and_save(void) {
    HgState s;
    int f;
    float dt = 1.0f / 60.0f;
    const char *txt;
    /* a loss in HORSE with the loss counter at its maximum: saturates, saves, reloads */
    write_text("user/minigames.json",
               "{ \"hoops\": { \"best_streak\": 4, \"best_timed\": 9, \"horse_wins\": 2, \"horse_losses\": 1000000000 } }");
    hg_begin(app_path("zone.json"), 0.15f);
    hg_start(1, HX, HZ - 4.84f);
    frame(0, BTN_SQUARE, 0, 0, dt);
    frame(0, BTN_SQUARE, 0, 0, dt);              /* -> HORSE */
    hg_state(&s);
    CHECK(s.mode == 2, "square twice switches to HORSE");
    for (f = 0; f < 60 * 1200; f++) {
        hg_state(&s);
        if (s.over) break;
        if (s.holding) brick(dt);                /* always miss: the CPU wins */
        else frame(0, 0, 0, 0, dt);
    }
    hg_state(&s);
    CHECK(s.over && s.horse_losses == 1000000000 && s.horse_wins == 2,
          "HORSE loss at the counter maximum saturates (over %d, losses %d)", s.over, s.horse_losses);
    frame(0, BTN_CIRCLE, 0, 0, dt);
    hg_begin(app_path("zone.json"), 0.15f);
    hg_state(&s);
    CHECK(s.horse_losses == 1000000000 && s.best_streak == 4 && s.best_timed == 9, "saved record reloads (%d %d %d)",
          s.horse_losses, s.best_streak, s.best_timed);
    CHECK(!file_exists("user/minigames.json.tmp"), "no temp file left after a good save");

    /* an injected short write leaves the previous record intact */
    txt = "{ \"format\": 1, \"hoops\": { \"best_streak\": 99, \"best_timed\": 99, \"horse_wins\": 99, \"horse_losses\": 99 } }\n";
    {
        char before[1024];
        snprintf(before, sizeof(before), "%s", read_text("user/minigames.json"));
        CHECK(pn_write_file_atomic(app_path("user/minigames.json"), txt, strlen(txt), 20) != 0, "short write reports failure");
        CHECK(read_text("user/minigames.json") && !strcmp(read_text("user/minigames.json"), before), "old record untouched after a short write");
        CHECK(!file_exists("user/minigames.json.tmp"), "short write removes its temp file");
        hg_begin(app_path("zone.json"), 0.15f);
        hg_state(&s);
        CHECK(s.horse_losses == 1000000000 && s.best_streak == 4, "old record still loads after the failed save");
        CHECK(pn_write_file_atomic(app_path("user/minigames.json"), txt, strlen(txt), (size_t)-1) == 0, "full write succeeds");
        hg_begin(app_path("zone.json"), 0.15f);
        hg_state(&s);
        CHECK(s.best_streak == 99 && s.horse_losses == 99, "full write replaces the record");
        CHECK(pn_write_file_atomic(app_path("no_such_dir/x.json"), txt, strlen(txt), (size_t)-1) != 0, "write into a missing directory fails");
    }
    hg_end();
}

int main(int argc, char **argv) {
    snprintf(g_dir, sizeof(g_dir), "%s", argc > 1 ? argv[1] : "build/hoopgame-test");
    mkdir(g_dir, 0777);
    test_load();
    test_near_floor();
    test_spots();
    test_timed();
    test_saturate_and_save();
    printf("hoopgame: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
