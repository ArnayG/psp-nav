/* Tests: per-actor avatar animation state (src/world3d/avatar.c) and the Appearance preview camera
 * state (src/world3d/avatar_preview.c). Review 4 #7-#9: the HORSE opponent never inherits the player's
 * cheer or face, emote timing follows gameplay updates rather than mesh builds, zone re-entry clears the
 * transient pose but keeps the outfit, and the preview forces the avatar visible in every camera mode
 * and restores the gameplay camera on close. */
#include "../src/world3d/avatar.h"
#include "../src/world3d/avatar_preview.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

#define MAXV 2048
static Vertex g_a[MAXV], g_b[MAXV];

/* Build and copy one actor's mesh (the avatar's buffers alternate). */
static int snap(Vertex *out, const AvatarAnim *a, const AvatarLook *l, int pose) {
    int n = 0;
    const Vertex *v = avatar_build(a, l, pose, 0, &n);
    if (n > MAXV) n = MAXV;
    memcpy(out, v, (size_t)n * sizeof(Vertex));
    return n;
}
static int same_mesh(const Vertex *a, int na, const Vertex *b, int nb) {
    return na == nb && memcmp(a, b, (size_t)na * sizeof(Vertex)) == 0;
}
static void step(AvatarAnim *a, float secs, float dt) {
    float t;
    for (t = 0; t < secs - 1e-5f; t += dt) avatar_anim_update(a, dt);
}

static void test_two_actors(void) {
    AvatarAnim you, cpu, ref;
    AvatarLook look_you, look_cpu;
    AvatarState still;
    int ny, nc, nr;
    memset(&still, 0, sizeof(still));
    still.on_ground = 1;
    avatar_look_randomize(&look_you, 11);
    avatar_look_randomize(&look_cpu, 0x5eedu);
    avatar_anim_reset(&you);
    avatar_anim_reset(&cpu);
    avatar_anim_reset(&ref);
    avatar_anim_input(&you, &still);
    avatar_anim_input(&cpu, &still);
    avatar_anim_input(&ref, &still);
    /* a HORSE make by the player: only the player cheers */
    avatar_anim_emote(&you, AV_EMOTE_CHEER);
    step(&you, 0.4f, 1.0f / 60);
    step(&cpu, 0.4f, 1.0f / 60);
    step(&ref, 0.4f, 1.0f / 60);
    CHECK(you.emote == AV_EMOTE_CHEER, "player cheer active (%d)", you.emote);
    CHECK(cpu.emote == AV_EMOTE_NONE, "opponent inherited emote %d", cpu.emote);
    /* the same frame's meshes, player first as in hg_draw: the opponent matches an untouched actor */
    ny = snap(g_a, &you, &look_cpu, AV_WALK);
    nc = snap(g_b, &cpu, &look_cpu, AV_WALK);
    CHECK(!same_mesh(g_a, ny, g_b, nc), "cheering player and idle opponent built the same pose");
    nr = snap(g_a, &ref, &look_cpu, AV_WALK);
    CHECK(same_mesh(g_a, nr, g_b, nc), "opponent pose depends on the player's state");
    /* hiding the opponent (no builds) or building the player many times changes no timing */
    {
        float before = you.emote_t;
        int i;
        for (i = 0; i < 50; i++) (void)snap(g_a, &you, &look_you, AV_WALK);
        CHECK(you.emote_t == before, "mesh build advanced the emote clock (%f -> %f)", before, you.emote_t);
    }
    /* per-actor idle: the player walking does not reset the opponent's fidget clock */
    {
        AvatarState walk = still;
        walk.speed = 1.5f;
        avatar_anim_input(&you, &walk);
        step(&you, 5.0f, 1.0f / 30);
        step(&cpu, 5.0f, 1.0f / 30);
        CHECK(you.idle_t == 0 && cpu.idle_t > 5.0f, "idle clocks shared (you %f cpu %f)", you.idle_t, cpu.idle_t);
    }
    /* the opponent's own outfit is used, not the player's */
    nc = snap(g_a, &cpu, &look_cpu, AV_WALK);
    nr = snap(g_b, &cpu, &look_you, AV_WALK);
    CHECK(!same_mesh(g_a, nc, g_b, nr), "look argument ignored");
}

static void test_emote_timing(void) {
    AvatarAnim a;
    AvatarState still;
    float len = avatar_emote_length(AV_EMOTE_WAVE);
    memset(&still, 0, sizeof(still));
    still.on_ground = 1;
    avatar_anim_reset(&a);
    avatar_anim_input(&a, &still);
    CHECK(len > 1.0f && len < 2.0f, "wave length %f", len);
    /* wave, then several seconds in first person (updates, never drawn): over when you switch back */
    avatar_anim_emote(&a, AV_EMOTE_WAVE);
    step(&a, 3.0f, 1.0f / 60);
    CHECK(a.emote == AV_EMOTE_NONE, "wave resumed after 3 s offscreen (t %f)", a.emote_t);
    /* the same at 30 and 20 FPS: ends after the authored length, not a frame count */
    {
        static const float FPS[3] = {60, 30, 20};
        int i;
        for (i = 0; i < 3; i++) {
            float dt = 1.0f / FPS[i], t = 0;
            avatar_anim_emote(&a, AV_EMOTE_WAVE);
            while (a.emote && t < 5) { avatar_anim_update(&a, dt); t += dt; }
            CHECK(fabsf(t - len) <= dt + 1e-4f, "wave at %.0f FPS lasted %f s (want %f)", FPS[i], t, len);
        }
    }
    /* one long hitch (a zone load) still finishes it; a bad dt advances nothing */
    avatar_anim_emote(&a, AV_EMOTE_CHEER);
    avatar_anim_update(&a, 2.0f);
    CHECK(a.emote == AV_EMOTE_NONE, "cheer survived a 2 s gap");
    avatar_anim_emote(&a, AV_EMOTE_CHEER);
    avatar_anim_update(&a, NAN);
    avatar_anim_update(&a, -1.0f);
    CHECK(a.emote == AV_EMOTE_CHEER && a.emote_t == 0, "bad dt advanced the emote (%f)", a.emote_t);
}

static void test_zone_reentry(void) {
    AvatarLook custom, keep;
    AvatarAnim *p = avatar_player();
    AvatarState air;
    avatar_look_randomize(&custom, 99);
    avatar_look_set(&custom);
    keep = *avatar_look();
    memset(&air, 0, sizeof(air));
    air.vy = 3.0f;
    avatar_state(&air);
    avatar_emote(AV_EMOTE_CHEER);
    avatar_anim_update(p, 0.5f);
    CHECK(avatar_emote_active() && p->air_t > 0, "setup: cheering mid-air");
    /* world_enter_ex / world_leave: transient pose reset, outfit kept */
    avatar_anim_reset(p);
    CHECK(!avatar_emote_active() && p->emote_t == 0 && p->air_t == 0 && p->land_t == 0 && p->idle_t == 0,
          "transient pose survived re-entry");
    CHECK(p->st.on_ground && p->was_ground, "re-entry pose not standing");
    CHECK(memcmp(avatar_look(), &keep, sizeof(keep)) == 0, "re-entry changed the outfit");
    avatar_anim_update(p, 1.0f / 60);
    CHECK(p->land_t <= 0, "fresh pose played a landing squash");
}

static void test_preview(void) {
    static const struct { int first, hoops, driving; int view; const char *name; } MODES[] = {
        {1, 0, 0, AVP_VIEW_FIRST, "first person"},
        {0, 1, 0, AVP_VIEW_HOOPS, "hoops"},
        {0, 0, 1, AVP_VIEW_DRIVE, "driving"},
        {0, 0, 0, AVP_VIEW_CHASE, "chase"},
    };
    int i;
    for (i = 0; i < 4; i++) {
        AvatarPreview p;
        float yaw = 30, dist = 6.5f, pitch = -40;
        int fr;
        memset(&p, 0, sizeof(p));
        CHECK(avp_view(&p, MODES[i].first, MODES[i].hoops, MODES[i].driving) == MODES[i].view, "%s: gameplay view", MODES[i].name);
        CHECK(avp_avatar_visible(&p, MODES[i].first, 0, MODES[i].hoops, MODES[i].driving) == (MODES[i].hoops || !(MODES[i].first || MODES[i].driving)),
              "%s: gameplay visibility", MODES[i].name);
        for (fr = 0; fr < 5; fr++) {   /* Appearance open for a few updates */
            CHECK(avp_update(&p, 1, 100, &yaw, &dist, &pitch) == 0, "%s: open reported a close", MODES[i].name);
            CHECK(avp_view(&p, MODES[i].first, MODES[i].hoops, MODES[i].driving) == AVP_VIEW_PREVIEW, "%s: preview superseded", MODES[i].name);
            CHECK(avp_avatar_visible(&p, MODES[i].first, 1, MODES[i].hoops, MODES[i].driving), "%s: avatar hidden in preview", MODES[i].name);
        }
        CHECK(fabsf(yaw - 260) < 1e-3f && dist == AVP_DIST && pitch == AVP_PITCH, "%s: preview pose %f %f %f", MODES[i].name, yaw, dist, pitch);
        CHECK(avp_update(&p, 0, 100, &yaw, &dist, &pitch) == 1, "%s: close not reported", MODES[i].name);
        CHECK(yaw == 30 && dist == 6.5f && pitch == -40, "%s: orbit not restored (%f %f %f)", MODES[i].name, yaw, dist, pitch);
        CHECK(avp_view(&p, MODES[i].first, MODES[i].hoops, MODES[i].driving) == MODES[i].view, "%s: camera not restored", MODES[i].name);
        CHECK(avp_update(&p, 0, 100, &yaw, &dist, &pitch) == 0, "%s: closed twice", MODES[i].name);
    }
    {   /* zone teardown drops the preview without touching the camera; the car spot is on its left */
        AvatarPreview p;
        float yaw = 10, dist = 5, pitch = 3, feet[3] = {10, 2, 20}, s[3];
        memset(&p, 0, sizeof(p));
        avp_update(&p, 1, 0, &yaw, &dist, &pitch);
        avp_clear(&p);
        CHECK(!p.active && avp_view(&p, 1, 0, 0) == AVP_VIEW_FIRST, "teardown kept the preview");
        avp_spot(1, feet, 0, s);
        CHECK(fabsf(s[0] - (10 - AVP_CAR_SIDE)) < 1e-4f && fabsf(s[2] - 20) < 1e-4f, "car spot %f,%f", s[0], s[2]);
        avp_spot(1, feet, 90, s);
        CHECK(fabsf(s[0] - 10) < 1e-4f && fabsf(s[2] - (20 - AVP_CAR_SIDE)) < 1e-4f, "car spot at 90 deg %f,%f", s[0], s[2]);
        avp_spot(0, feet, 90, s);
        CHECK(s[0] == 10 && s[2] == 20, "on-foot spot moved");
    }
}

void test_avatar_all(void) {
    int before = g_tfail;
    AvatarLook l;
    avatar_look_randomize(&l, 1);
    avatar_look_set(&l);   /* never read data/user/appearance.ini from a test */
    test_two_actors();
    test_emote_timing();
    test_zone_reentry();
    test_preview();
    printf("avatar: %s\n", g_tfail == before ? "ok" : "FAILED");
}
