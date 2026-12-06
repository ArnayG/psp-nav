/* Tests: the private data overlay (data/private/), categories and data/universities.json (app.c), and the
 * travel picker's destination list (ui/picker.c dest_list), on the synthetic test data from
 * tools/make_testdata.py: <td> has the overlay, <td>_public is the same tree without private/. */
#include "../src/app.h"
#include "../src/ui/picker.h"   /* Dest, dest_list (src/ui/dest.c) */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static void load(const char *dir) {
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
    app_load_data();
}

static int count_src(int src) {
    int i, n = 0;
    for (i = 0; i < g_app.nlm; i++) n += g_app.lm[i].src == src;
    return n;
}

static int count_cat(const Dest *d, int n, int cat) {
    int i, k = 0;
    for (i = 0; i < n; i++) k += d[i].cat == cat;
    return k;
}

static void test_with_overlay(const char *td) {
    int zi, ri, i, n;
    static Dest d[MAX_DESTS];
    load(td);
    CHECK(!g_app.error[0], "loads without error (%s)", g_app.error);
    CHECK(g_app.nzones == 2 && g_app.nregions == 2, "public + private zones/regions (%d, %d)", g_app.nzones, g_app.nregions);
    zi = app_zone_by_id("testhome");
    CHECK(zi >= 0 && g_app.zones[zi].priv, "testhome comes from the overlay");
    if (zi >= 0) {
        const ZoneInfo *z = &g_app.zones[zi];
        double la, lo;
        CHECK(!strcmp(z->dir, "private/zones/testhome/"), "private zone dir (%s)", z->dir);
        CHECK(!strcmp(z->category, "home") && app_zone_group(zi) == CAT_HOME, "category home (%s)", z->category);
        CHECK(!strcmp(z->where, "Colorado"), "where");
        CHECK(app_zone_airport(zi, &la, &lo) && fabs(la - 39.8561) < 1e-6, "airport_ll beats the code table");
        CHECK(z->region >= 0 && g_app.regions[z->region].priv && !strcmp(g_app.regions[z->region].id, "testtown"),
              "home zone linked to its private region");
    }
    ri = 0;
    for (i = 0; i < g_app.nregions; i++) if (!strcmp(g_app.regions[i].id, "testtown")) ri = i;
    CHECK(!strcmp(g_app.regions[ri].dir, "private/regions/testtown/"), "private region dir (%s)", g_app.regions[ri].dir);
    zi = app_zone_by_id("testzone");
    CHECK(zi >= 0 && !g_app.zones[zi].priv && !strcmp(g_app.zones[zi].category, "campus"), "public zone, default category");
    /* landmarks: public, then private, then universities */
    CHECK(count_src(LM_USER) >= 1 && count_src(LM_PRIVATE) == 1 && count_src(LM_UNI) == 3,
          "landmark sources %d/%d/%d", count_src(LM_USER), count_src(LM_PRIVATE), count_src(LM_UNI));
    CHECK(g_app.nuni == 3 && g_app.uni[0].zone == app_zone_by_id("testzone") && g_app.uni[1].zone < 0, "universities linked");
    CHECK(!strcmp(g_app.uni[2].abbr, "FAI"), "abbr from initials (%s)", g_app.uni[2].abbr);
    for (i = 0; i < g_app.nlm; i++)
        if (g_app.lm[i].src == LM_PRIVATE) CHECK(app_lm_group(&g_app.lm[i]) == CAT_HOME, "private home landmark grouped as Home");
        else if (g_app.lm[i].src == LM_UNI) CHECK(app_lm_group(&g_app.lm[i]) == CAT_UNI && g_app.lm[i].icon == ICON_UNI, "university grouped");
    /* sim route of the private zone */
    g_app.sim_auto = 1; g_app.sim_zone = -1;
    CHECK(app_sim_select_zone(app_zone_by_id("testhome"), 0) == 1 && strstr(g_app.sim_path, "private/sim/testhome.gpx"),
          "private sim route (%s)", g_app.sim_path);
    /* the picker's destinations: 1 home, 3 universities (testzone is listed once, as Test University) */
    n = dest_list(d, MAX_DESTS);
    CHECK(n == 4, "destinations %d", n);
    CHECK(count_cat(d, n, CAT_HOME) == 1 && count_cat(d, n, CAT_UNI) == 3 && count_cat(d, n, CAT_OTHER) == 0,
          "destination groups %d/%d/%d", count_cat(d, n, CAT_HOME), count_cat(d, n, CAT_UNI), count_cat(d, n, CAT_OTHER));
    for (i = 0; i < n; i++) {
        if (d[i].cat == CAT_HOME) CHECK(!strcmp(d[i].name, "Test Home") && !strcmp(d[i].where, "Colorado") && d[i].zone >= 0,
                                        "home destination '%s' '%s'", d[i].name, d[i].where);
        if (!strcmp(d[i].name, "Map Only College")) CHECK(d[i].zone < 0 && fabs(d[i].lat - 42.3601) < 1e-6, "map-only university");
    }
}

/* Saving pins must never copy private or generated entries into the public landmarks.json. */
static void test_save_public_only(const char *td) {
    char path[600], *text;
    load(td);
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s_save/", td);   /* write into a scratch copy */
    snprintf(path, sizeof(path), "%s_save", td);
    {
        char cmd[700];
        snprintf(cmd, sizeof(cmd), "mkdir -p '%s'", path);
        if (system(cmd) != 0) { CHECK(0, "mkdir %s", path); return; }
    }
    CHECK(app_save_landmarks() == 0, "save");
    snprintf(path, sizeof(path), "%s_save/landmarks.json", td);
    text = plat_load_file(path, NULL);
    CHECK(text != NULL, "saved file readable");
    if (text) {
        CHECK(strstr(text, g_app.lm[0].name) != NULL, "public landmarks kept");
        CHECK(strstr(text, "Test Home") == NULL, "private landmark not written to the public file");
        CHECK(strstr(text, "Test University") == NULL && strstr(text, "Map Only College") == NULL, "universities not written");
        plat_free_aligned(text);
    }
}

static void test_public_only(const char *td) {
    char dir[600];
    int i, n;
    static Dest d[MAX_DESTS];
    snprintf(dir, sizeof(dir), "%s_public", td);
    load(dir);
    CHECK(!g_app.error[0], "public tree loads without error (%s)", g_app.error);
    CHECK(g_app.nzones == 1 && g_app.nregions == 1 && app_zone_by_id("testhome") < 0, "no private zones");
    CHECK(count_src(LM_PRIVATE) == 0, "no private landmarks");
    for (i = 0; i < g_app.nlm; i++) CHECK(app_lm_group(&g_app.lm[i]) != CAT_HOME, "no homes anywhere (%s)", g_app.lm[i].name);
    n = dest_list(d, MAX_DESTS);
    CHECK(count_cat(d, n, CAT_HOME) == 0 && n == 3, "no home destinations (%d)", n);
}

static void test_no_universities(void) {
    /* no data at all (and so no universities.json, no overlay): an error banner, no crash */
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s", "/nonexistent-dir/");
    app_load_data();
    CHECK(g_app.error[0] != 0 && g_app.nzones == 0 && g_app.nuni == 0, "missing data reports an error, no crash");
}

void test_overlay_all(const char *td) {
    test_with_overlay(td);
    test_save_public_only(td);
    test_public_only(td);
    test_no_universities();
    memset(&g_app, 0, sizeof(g_app));
}
