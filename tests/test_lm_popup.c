/* Tests: landmark proximity popups (src/ui/lm_trigger.c): trigger on entry, priority (tier, then distance /
 * radius), the one-slot queue, cooldown and re-arming, suppression, modes; and the real Stanford set
 * (data/landmarks/stanford.json) loads with sane tiers, radii and positions inside the zone; 3D label
 * decluttering (lbl_declutter). */
#include "../src/ui/landmark_popup.h"
#include "../src/app.h"
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

/* walk from (x0,z0) to (x1,z1) at v m/s, stepping 0.1 s; returns the candidate ids in the order they popped */
static int walk(LpState *s, double *t, float x0, float z0, float x1, float z1, float v, int mode, int *out, int max) {
    float len = sqrtf((x1 - x0) * (x1 - x0) + (z1 - z0) * (z1 - z0));
    int steps = (int)(len / (v * 0.1f)) + 1, i, n = 0;
    for (i = 0; i <= steps; i++) {
        float k = (float)i / (float)steps;
        int p = lp_update(s, x0 + (x1 - x0) * k, z0 + (z1 - z0) * k, *t, mode, 0, LP_DUR_S);
        if (p >= 0 && n < max) out[n++] = s->c[p].id;
        *t += 0.1;
    }
    return n;
}

static void stand(LpState *s, double *t, float x, float z, double secs, int mode, int *out, int *n, int max) {
    double end = *t + secs;
    for (; *t < end; *t += 0.1) {
        int p = lp_update(s, x, z, *t, mode, 0, LP_DUR_S);
        if (p >= 0 && *n < max) out[(*n)++] = s->c[p].id;
    }
}

static void test_basic(void) {
    LpState s;
    double t = 0;
    int got[8], n;
    lp_init(&s);
    CHECK(lp_add(&s, 100, 0, 20, 2, 7) == 0, "add");
    CHECK(lp_add(&s, 0, 0, 0, 1, 8) == -1, "zero radius rejected");
    /* outside: nothing; entering: pops once */
    CHECK(lp_update(&s, 50, 0, t, LP_ALL, 0, LP_DUR_S) == -1, "outside radius");
    n = walk(&s, &t, 50, 0, 150, 0, 1.4f, LP_ALL, got, 8);
    CHECK(n == 1 && got[0] == 7, "walking through pops once (n=%d)", n);
    CHECK(lp_current(&s, t) < 0, "banner gone after 4 s");
    /* turn around and walk back within the cooldown: no repeat */
    n = walk(&s, &t, 150, 0, 50, 0, 1.4f, LP_ALL, got, 8);
    CHECK(n == 0, "no repeat within the cooldown (n=%d)", n);
    /* after 5 minutes away (outside the radius) it pops again */
    t += LP_COOLDOWN_S;
    n = walk(&s, &t, 50, 0, 150, 0, 1.4f, LP_ALL, got, 8);
    CHECK(n == 1, "re-armed after the cooldown (n=%d)", n);
    /* standing inside for longer than the cooldown pops once (you never left) */
    t += LP_COOLDOWN_S;
    n = 0;
    stand(&s, &t, 100, 0, LP_COOLDOWN_S + 30, LP_ALL, got, &n, 8);
    CHECK(n == 1, "no re-pop while staying inside (n=%d)", n);
    /* going 300 m beyond the radius re-arms early */
    n = walk(&s, &t, 100, 0, 100, 400, 3.0f, LP_ALL, got, 8);
    n = walk(&s, &t, 100, 400, 100, 0, 3.0f, LP_ALL, got, 8);
    CHECK(n == 1, "re-armed after going far away (n=%d)", n);
    /* edge jitter does not count as leaving */
    lp_init(&s);
    t = 0;
    lp_add(&s, 0, 0, 20, 2, 1);
    n = 0;
    stand(&s, &t, 19, 0, 1, LP_ALL, got, &n, 8);
    stand(&s, &t, 22, 0, 1, LP_ALL, got, &n, 8);
    stand(&s, &t, 19, 0, 10, LP_ALL, got, &n, 8);
    CHECK(n == 1, "jitter on the edge pops once (n=%d)", n);
}

static void test_priority_queue(void) {
    LpState s;
    double t = 0;
    int got[8], n = 0;
    /* a big tier 1 area (the Quad), a tier 1 church inside it, a tier 2 statue and a tier 3 bench */
    lp_init(&s);
    lp_add(&s, 0, 0, 100, 1, 10);     /* Quad */
    lp_add(&s, 0, 60, 40, 1, 11);     /* MemChu */
    lp_add(&s, 10, 10, 15, 2, 12);    /* statue */
    lp_add(&s, 12, 10, 12, 3, 13);    /* bench */
    /* standing at the statue: Quad, statue and bench are all in range; tier 1 first, then the queue
     * (one slot) holds the better of the rest (the statue); the bench comes after (all in range) */
    stand(&s, &t, 10, 10, 20, LP_ALL, got, &n, 8);
    CHECK(n == 3 && got[0] == 10 && got[1] == 12 && got[2] == 13, "tier order Quad > statue > bench (%d: %d %d %d)",
          n, got[0], got[1], got[2]);
    /* same tier: the smaller distance / radius wins: at (0, 55) MemChu (5/40) beats the Quad (55/100) */
    lp_init(&s);
    lp_add(&s, 0, 0, 100, 1, 10);
    lp_add(&s, 0, 60, 40, 1, 11);
    t = 0; n = 0;
    stand(&s, &t, 0, 55, 0.2, LP_ALL, got, &n, 8);
    CHECK(n == 1 && got[0] == 11, "closest (relative) wins among equal tiers");
    /* the queued one is dropped if you left it before the banner ended */
    lp_init(&s);
    lp_add(&s, 0, 0, 100, 1, 10);
    lp_add(&s, 30, 0, 10, 2, 12);
    t = 0; n = 0;
    stand(&s, &t, 30, 0, 0.5, LP_ALL, got, &n, 8);      /* Quad pops, statue queued */
    CHECK(n == 1 && got[0] == 10 && s.queued >= 0, "statue waits in the queue");
    stand(&s, &t, -50, 0, 6, LP_ALL, got, &n, 8);       /* walk off before the Quad banner ends */
    CHECK(n == 1, "queued popup dropped once out of range (n=%d)", n);
    /* the dropped one is still armed: coming back pops it */
    stand(&s, &t, 30, 0, 1, LP_ALL, got, &n, 8);
    CHECK(n == 2 && got[1] == 12, "dropped popup still armed (n=%d)", n);
    /* at most one waits: three candidates while a banner shows -> only the best is queued */
    lp_init(&s);
    lp_add(&s, 0, 0, 100, 1, 1);
    lp_add(&s, 5, 0, 20, 2, 2);
    lp_add(&s, -5, 0, 20, 3, 3);
    t = 0; n = 0;
    stand(&s, &t, 0, 0, 0.3, LP_ALL, got, &n, 8);
    CHECK(n == 1 && s.queued >= 0 && s.c[s.queued].id == 2, "queue holds the best one only");
    CHECK(s.cur_until - s.cur_start > 3.9 && s.cur_until - s.cur_start < 4.1, "tier 1 shows 4 s");
    stand(&s, &t, 0, 0, 10, LP_ALL, got, &n, 8);
    CHECK(n == 3 && got[2] == 3, "then the rest, one at a time (n=%d)", n);
    CHECK(s.cur_until - s.cur_start <= LP_DUR_FAST_S + 1e-6, "tier 3 toast is short");
}

static void test_modes_suppress(void) {
    LpState s;
    double t = 0;
    int got[8], n = 0, i;
    lp_init(&s);
    lp_add(&s, 0, 0, 50, 1, 1);
    lp_add(&s, 200, 0, 30, 2, 2);
    lp_add(&s, 400, 0, 30, 3, 3);
    /* Off: nothing */
    n = walk(&s, &t, -100, 0, 500, 0, 5, LP_OFF, got, 8);
    CHECK(n == 0, "off: no popups");
    /* Major only: tier 1 only */
    lp_init(&s);
    lp_add(&s, 0, 0, 50, 1, 1);
    lp_add(&s, 200, 0, 30, 2, 2);
    lp_add(&s, 400, 0, 30, 3, 3);
    t = 0;
    n = walk(&s, &t, -100, 0, 500, 0, 2, LP_MAJOR, got, 8);
    CHECK(n == 1 && got[0] == 1, "major only: tier 1 (n=%d)", n);
    /* suppressed (flying / menu / minigame): nothing triggers and nothing is consumed */
    lp_init(&s);
    lp_add(&s, 0, 0, 50, 2, 1);
    t = 0;
    for (i = 0; i < 50; i++, t += 0.1) CHECK(lp_update(&s, 0, 0, t, LP_ALL, 1, LP_DUR_S) == -1, "suppressed");
    CHECK(s.c[0].last < 0, "suppression does not use up the landmark");
    CHECK(lp_update(&s, 0, 0, t, LP_ALL, 0, LP_DUR_S) == 0, "pops once landed");
    /* switching to Off hides the banner at once */
    lp_update(&s, 0, 0, t + 0.1, LP_OFF, 0, LP_DUR_S);
    CHECK(lp_current(&s, t + 0.2) < 0, "off hides the banner");
    /* fast driving: shorter banner */
    lp_init(&s);
    lp_add(&s, 0, 0, 80, 2, 1);
    lp_update(&s, 0, 0, 0, LP_ALL, 0, LP_DUR_FAST_S);
    CHECK(fabs(s.cur_until - LP_DUR_FAST_S) < 1e-6, "fast: short banner");
    /* mode names */
    CHECK(lp_mode_from_name("off") == LP_OFF && lp_mode_from_name("major") == LP_MAJOR && lp_mode_from_name("x") == LP_ALL,
          "mode names");
    CHECK(!strcmp(lp_mode_value(LP_MAJOR), "major") && !strcmp(lp_mode_label(LP_MAJOR), "Major only"), "mode labels");
    /* capacity */
    lp_init(&s);
    for (i = 0; i < LP_MAX + 5; i++) lp_add(&s, (float)i, 0, 5, 2, i);
    CHECK(s.n == LP_MAX, "capacity");
}

/* The shipped Stanford set: loaded through the app (merge, tiers, radii) and inside the zone. */
static void test_real_set(const char *real) {
    int i, n = 0, t1 = 0, have[6] = {0}, zi;
    static const char *const must[6] = {"Hoover Tower", "Memorial Church", "Florence Moore Hall", "Tresidder Memorial Union",
                                        "White Plaza", "Main Quad"};
    char saved[sizeof(g_app.data_dir)];
    if (!real) return;
    memcpy(saved, g_app.data_dir, sizeof(saved));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", real);
    if (app_load_data() != 0 && g_app.nzones == 0) { memcpy(g_app.data_dir, saved, sizeof(saved)); return; }
    zi = app_zone_by_id("stanford");
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        int k;
        if (l->src != LM_ZONE && l->tier == 0) continue;
        n++;
        t1 += l->tier == 1;
        CHECK(l->tier >= 1 && l->tier <= 3, "%s: tier %d", l->name, l->tier);
        CHECK(l->radius >= 10 && l->radius <= 200, "%s: radius %.0f", l->name, l->radius);
        CHECK(l->blurb[0] && strlen(l->blurb) < sizeof(l->blurb) - 1, "%s: blurb", l->name);
        CHECK(l->shortname[0], "%s: short name", l->name);
        CHECK(l->icon != ICON_HOME, "%s: no home icon on a public landmark", l->name);
        for (k = 0; k < 6; k++) if (!strcmp(l->name, must[k])) have[k] = 1;
        if (zi >= 0 && strcmp(l->name, "The Dish") && strcmp(l->name, "Stanford Golf Course")) {
            float x, z;   /* within 200 m of the zone polygon (a few big areas straddle its edge) */
            const ZoneInfo *zz = &g_app.zones[zi];
            geo_zone_fwd(&zz->geo, l->lat, l->lon, &x, &z);
            CHECK(fabsf(x) < 2200 && fabsf(z) < 2200, "%s inside the zone (%.0f, %.0f)", l->name, x, z);
        }
    }
    CHECK(n >= 60 && n <= 120, "Stanford set size %d", n);
    CHECK(t1 >= 12, "tier 1 count %d", t1);
    for (i = 0; i < 6; i++) CHECK(have[i], "has %s", must[i]);
    /* the popup candidates for the zone: every tiered landmark inside it */
    if (zi >= 0) {
        landmark_popup_zone(zi);
        {
            float x, z;
            CHECK(landmark_zone_xz(0, &x, &z) == 1, "cached zone positions");
        }
        landmark_popup_zone(-1);
    }
    memcpy(g_app.data_dir, saved, sizeof(saved));
}

static LblCand lc(int id, float sx, float sy, int rank, float d, int was) {
    LblCand c;
    memset(&c, 0, sizeof(c));
    c.id = id; c.sx = sx; c.sy = sy; c.hw = 40; c.rank = rank; c.d = d; c.was = was;
    return c;
}
static int shown(const LblCand *c, int n, int id) {
    int i;
    for (i = 0; i < n; i++) if (c[i].id == id) return c[i].show;
    return -1;
}

/* 3D label decluttering: the Rodin Garden / The Oval pile-up, ranking, hysteresis, avoid areas */
static void test_declutter(void) {
    LblCand c[4];
    float mm[1][4] = {{390, 0, 480, 110}};
    /* two overlapping labels: the nearer stays at its pin, the farther stacks above */
    c[0] = lc(0, 100, 100, 0, 400, 0); c[1] = lc(1, 120, 95, 0, 300, 0);
    lbl_declutter(c, 2, NULL, 0, 16);
    CHECK(shown(c, 2, 1) == 1 && shown(c, 2, 0) == 2, "nearer at pin, farther stacked: %d %d", shown(c, 2, 1), shown(c, 2, 0));
    /* a third one in the same spot goes below; a fourth has nowhere to go: hidden */
    c[0] = lc(0, 100, 100, 0, 400, 0); c[1] = lc(1, 120, 95, 0, 300, 0); c[2] = lc(2, 110, 98, 0, 500, 0);
    c[3] = lc(3, 105, 99, 0, 600, 0);
    lbl_declutter(c, 4, NULL, 0, 16);
    CHECK(shown(c, 4, 2) == 3 && shown(c, 4, 3) == 0, "third label below, fourth hidden: %d %d", shown(c, 4, 2), shown(c, 4, 3));
    {   /* and the placed boxes do not overlap */
        int a_, b_, bad = 0;
        for (a_ = 0; a_ < 4; a_++) for (b_ = a_ + 1; b_ < 4; b_++) {
            const LblCand *p = &c[a_], *q = &c[b_];
            if (!p->show || !q->show) continue;
            if (p->sx - p->hw < q->sx + q->hw && p->sx + p->hw > q->sx - q->hw &&
                p->sy + LBL_UP + p->off < q->sy + LBL_DOWN + q->off && p->sy + LBL_DOWN + p->off > q->sy + LBL_UP + q->off) bad++;
        }
        CHECK(bad == 0, "%d placed label boxes overlap", bad);
    }
    /* tier beats distance */
    c[0] = lc(0, 100, 100, 1, 50, 0); c[1] = lc(1, 110, 100, 0, 600, 0);
    lbl_declutter(c, 2, NULL, 0, 16);
    CHECK(shown(c, 2, 1) == 1 && shown(c, 2, 0) == 2, "major label wins the pin");
    /* hysteresis: the incumbent keeps its place against a slightly nearer newcomer ... */
    c[0] = lc(0, 100, 100, 0, 300, 1); c[1] = lc(1, 110, 100, 0, 250, 0);
    lbl_declutter(c, 2, NULL, 0, 16);
    CHECK(shown(c, 2, 0) == 1, "incumbent keeps the pin against a 17%% nearer label");
    /* ... but not against a much nearer one */
    c[0] = lc(0, 100, 100, 0, 300, 1); c[1] = lc(1, 110, 100, 0, 120, 0);
    lbl_declutter(c, 2, NULL, 0, 16);
    CHECK(shown(c, 2, 1) == 1, "a much nearer label takes over");
    /* a stacked label stays stacked while the space at its pin frees up and returns */
    c[0] = lc(0, 100, 100, 0, 400, 2);
    lbl_declutter(c, 1, NULL, 0, 16);
    CHECK(shown(c, 1, 0) == 2, "stacked label keeps its placement");
    /* minimap area: a label under it (pin box and stacked box both inside) is hidden */
    c[0] = lc(0, 430, 60, 0, 100, 0);
    lbl_declutter(c, 1, (const float (*)[4])mm, 1, 16);
    CHECK(shown(c, 1, 0) == 0, "label under the minimap hidden");
    c[0] = lc(0, 300, 60, 0, 100, 0);
    lbl_declutter(c, 1, (const float (*)[4])mm, 1, 16);
    CHECK(shown(c, 1, 0) == 1, "label clear of the minimap shown");
    /* top of the screen: stacking may not climb under the status bar */
    c[0] = lc(0, 100, 40, 0, 400, 0); c[1] = lc(1, 110, 40, 0, 300, 0);
    lbl_declutter(c, 2, NULL, 0, 16);
    CHECK(shown(c, 2, 0) == 3, "near the status bar the loser goes below: %d", shown(c, 2, 0));
    CHECK(c[0].id != 0 || c[0].off > 0, "below offset positive");
    /* non-overlapping labels all shown */
    c[0] = lc(0, 50, 100, 2, 40, 0); c[1] = lc(1, 200, 100, 1, 100, 0); c[2] = lc(2, 350, 150, 0, 600, 0);
    lbl_declutter(c, 3, NULL, 0, 16);
    CHECK(shown(c, 3, 0) == 1 && shown(c, 3, 1) == 1 && shown(c, 3, 2) == 1, "separate labels all shown");
}

static void put(const char *path, const char *text) {
    FILE *f = fopen(path, "w");
    if (f) { fputs(text, f); fclose(f); }
}
static int find_lm(const char *name, int zid) {
    int i;
    for (i = 0; i < g_app.nlm; i++) if (!strcmp(g_app.lm[i].name, name) && g_app.lm[i].zid == zid) return i;
    return -1;
}
static int cand_has(int id) {
    const LpState *s = landmark_popup_state();
    int k;
    for (k = 0; k < s->n; k++) if (s->c[k].id == id) return 1;
    return 0;
}

/* review 4 #14 + #15: two neighbouring campuses with a same-named landmark, a local pin of that name, and
 * rows with unusable coordinates (null, string, boolean, out of range, missing). */
static void test_zone_sets(void) {
    char saved[sizeof(g_app.data_dir)];
    int saved_nz = g_app.nzones, a, b, mine, i;
    ZoneInfo zs[2];
    memcpy(saved, g_app.data_dir, sizeof(saved));
    memcpy(zs, g_app.zones, sizeof(zs));
    mkdir("build", 0755); mkdir("build/lm_fixture", 0755); mkdir("build/lm_fixture/landmarks", 0755);
    put("build/lm_fixture/landmarks.json",
        "{\"landmarks\": [ {\"name\": \"Main Quad\", \"lat\": 10.0001, \"lon\": 20.0001, \"icon\": \"heart\"},"
        " {\"name\": \"Bad null\", \"lat\": null, \"lon\": 20},"
        " {\"name\": \"Bad str\", \"lat\": \"10\", \"lon\": \"20\"},"
        " {\"name\": \"Bad bool\", \"lat\": true, \"lon\": 20},"
        " {\"name\": \"Bad range\", \"lat\": 95, \"lon\": 20}, {\"name\": \"Bad lon\", \"lat\": 10, \"lon\": -200},"
        " {\"name\": \"No lon\", \"lat\": 10}, 7,"
        " {\"name\": \"Good pin\", \"lat\": 10.002, \"lon\": 20.002} ] }");
    put("build/lm_fixture/landmarks/za.json",
        "{\"landmarks\": [ {\"name\": \"Main Quad\", \"short\": \"Quad A\", \"lat\": 10.0, \"lon\": 20.0, \"category\": \"landmark\","
        " \"tier\": 1, \"radius\": 80, \"blurb\": \"Campus A quad\"},"
        " {\"name\": \"Bad zone row\", \"lat\": null, \"lon\": 20.0, \"tier\": 1, \"radius\": 50} ] }");
    put("build/lm_fixture/landmarks/zb.json",
        "{\"landmarks\": [ {\"name\": \"Main Quad\", \"short\": \"Quad B\", \"lat\": 10.02, \"lon\": 20.0, \"category\": \"landmark\","
        " \"tier\": 1, \"radius\": 80, \"blurb\": \"Campus B quad\"} ] }");
    put("build/lm_fixture/universities.json", "{\"universities\": []}");
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "build/lm_fixture/");
    memset(g_app.zones, 0, 2 * sizeof(ZoneInfo));
    snprintf(g_app.zones[0].id, sizeof(g_app.zones[0].id), "za");
    snprintf(g_app.zones[1].id, sizeof(g_app.zones[1].id), "zb");
    geo_zone_init(&g_app.zones[0].geo, 10.0, 20.0);
    geo_zone_init(&g_app.zones[1].geo, 10.02, 20.0);   /* ~2.2 km north: inside each other's reach */
    g_app.nzones = 2;
    app_load_landmarks();
    mine = find_lm("Main Quad", 0);
    a = find_lm("Main Quad", 1);
    b = find_lm("Main Quad", 2);
    /* #14: campus A's entry merged into the local pin 15 m away; campus B kept its own row and text */
    CHECK(mine >= 0 && g_app.lm[mine].tier == 1 && !strcmp(g_app.lm[mine].shortname, "Quad A") && g_app.lm[mine].icon == ICON_HEART,
          "local pin gains campus A's text and keeps its icon");
    CHECK(a < 0, "campus A's same-named entry merged, not duplicated");
    CHECK(b >= 0 && !strcmp(g_app.lm[b].shortname, "Quad B") && fabs(g_app.lm[b].lat - 10.02) < 1e-9,
          "campus B's Main Quad keeps its own position and text");
    CHECK(mine >= 0 && fabs(g_app.lm[mine].lat - 10.0001) < 1e-9, "campus B did not move the merged pin");
    /* each campus pops its own */
    landmark_popup_zone(0);
    CHECK(mine >= 0 && cand_has(mine) && b >= 0 && !cand_has(b), "campus A candidates: its quad only");
    CHECK(b >= 0 && !landmark_label_visible(b, 10), "campus B's quad has no label on campus A");
    landmark_popup_zone(1);
    CHECK(b >= 0 && cand_has(b), "campus B candidates include its quad");
    {   /* walking onto each quad pops that campus's text */
        LpState st;
        double t = 0;
        int k = -1, j;
        float x, z;
        geo_zone_fwd(&g_app.zones[1].geo, 10.02, 20.0, &x, &z);
        memcpy(&st, landmark_popup_state(), sizeof(st));
        for (j = 0; j < 20 && k < 0; j++, t += 0.1) k = lp_update(&st, x, z, t, LP_ALL, 0, LP_DUR_S);
        CHECK(k >= 0 && st.c[k].id == b, "on campus B the quad popup is campus B's");
    }
    /* #15: only the good rows loaded */
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        CHECK(strncmp(l->name, "Bad", 3) && strcmp(l->name, "No lon"), "invalid row loaded: %s", l->name);
        CHECK(app_latlon_ok(l->lat, l->lon) && (l->lat != 0 || l->lon != 0), "%s has a usable position", l->name);
    }
    CHECK(find_lm("Good pin", 0) >= 0, "the valid row beside the bad ones survives");
    CHECK(!app_latlon_ok(91, 0) && !app_latlon_ok(0, 181) && !app_latlon_ok(NAN, 0) && app_latlon_ok(-90, 180), "app_latlon_ok bounds");
    landmark_popup_zone(-1);
    memcpy(g_app.zones, zs, sizeof(zs));
    g_app.nzones = saved_nz;
    memcpy(g_app.data_dir, saved, sizeof(saved));
    g_app.nlm = 0;
}

/* review 4 #20: the label pass sees this frame's banner only */
static void test_obstruction(void) {
    LpState s;
    float r[4] = {10, 17, 300, 60}, q[4];
    lp_init(&s);
    lp_add(&s, 0, 0, 50, 1, 0);
    CHECK(lp_update(&s, 0, 0, 1.0, LP_ALL, 0, LP_DUR_S) == 0, "popup up");
    CHECK(lp_visible(&s, 1.5, 0) == 0, "visible while shown");
    CHECK(lp_visible(&s, 1.5, 1) == -1, "hidden (START menu / minigame): not visible");
    CHECK(lp_visible(&s, 1.0 + LP_DUR_S + 0.1, 0) == -1, "gone after its time");
    lp_update(&s, 0, 0, 1.6, LP_OFF, 0, LP_DUR_S);
    CHECK(lp_visible(&s, 1.7, 0) == -1, "switched off: not visible");
    landmark_popup_obstruct(r);
    CHECK(landmark_popup_covers(20, 20, 30, 30) && landmark_popup_rect(q) && q[2] == 300, "obstruction recorded");
    landmark_popup_obstruct(NULL);   /* what landmark_popup_frame does when nothing shows this frame */
    CHECK(!landmark_popup_covers(20, 20, 30, 30) && !landmark_popup_rect(q), "no stale obstruction once hidden");
    landmark_popup_obstruct(r);
    landmark_popup_zone(-1);         /* campus change */
    CHECK(!landmark_popup_covers(20, 20, 30, 30), "zone change clears the obstruction");
}

void test_lm_popup_all(const char *real_data) {
    test_obstruction();
    test_zone_sets();
    test_declutter();
    test_basic();
    test_priority_queue();
    test_modes_suppress();
    test_real_set(real_data);
}
