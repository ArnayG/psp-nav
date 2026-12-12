/* Tests: the private data overlay (data/private/), categories and data/universities.json (app.c), and the
 * travel picker's destination list (ui/picker.c dest_list), on the synthetic test data from
 * tools/make_testdata.py: <td> has the overlay, <td>_public is the same tree without private/. */
#include "../src/app.h"
#include "../src/map2d/tilecache.h"
#include "../src/ui/picker.h"   /* Dest, dest_list (src/ui/dest.c) */
#include "../src/ui/favorites.h"
#include "../src/travel/destinations.h"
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
    if (zi >= 0) {
        const ZoneInfo *z = &g_app.zones[zi];
        char path[96];
        CHECK(z->nvehicles == 2, "retains valid vehicle placements only");
        CHECK(z->vehicles[0].x == 1 && z->vehicles[0].z == 2 && z->vehicles[0].yaw_deg == 90 &&
              model_relpath(&z->vehicles[0], path, sizeof(path)) == 0 &&
              !strcmp(path, "models/mercedes_190d.pnmd"), "default placement resolves to public model");
        CHECK(z->vehicles[1].yaw_deg == 340 && model_relpath(&z->vehicles[1], path, sizeof(path)) == 0 &&
              !strcmp(path, "private/models/mercedes_190d_fixture.pnmd"), "named variant resolves to private model");
    }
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

/* More zones/regions than the old 8-slot limit: 60 university campuses + 2 private homes all load,
 * link to their universities and reach the picker (zone assets are lazy, so only metadata is held). */
static void test_many_zones(const char *td) {
    char dir[256];
    static Dest d[MAX_DESTS];
    int n, i, linked = 0;
    snprintf(dir, sizeof(dir), "%s/many-zones", td);
    load(dir);
    CHECK(!g_app.error[0], "many-zones loads without error (%s)", g_app.error);
    CHECK(g_app.nzones == 62 && g_app.nregions == 60, "62 zones / 60 regions loaded (%d, %d)", g_app.nzones, g_app.nregions);
    CHECK(MAX_ZONES >= 72 && MAX_REGIONS >= 70, "slot limits cover 79 universities + Stanford + homes");
    CHECK(g_app.nuni == 60, "60 universities (%d)", g_app.nuni);
    for (i = 0; i < g_app.nuni; i++) linked += g_app.uni[i].zone >= 0 && g_app.uni[i].region >= 0 &&
                                               g_app.uni[i].zone == app_zone_by_id(g_app.uni[i].zone_id);
    CHECK(linked == 60, "every university links its zone and region (%d)", linked);
    n = dest_list(d, MAX_DESTS);
    CHECK(n == 62 && count_cat(d, n, CAT_UNI) == 60 && count_cat(d, n, CAT_HOME) == 2,
          "picker lists each campus once plus the homes (%d)", n);
    CHECK(app_zone_by_id("u_t59") == 59 && app_region_by_id("u_t59") == 59, "the last zone/region are addressable");
}


static int find_dest(const Dest *d, int n, const char *id) {
    int i;
    for (i = 0; i < n; i++) if (!strcmp(d[i].id, id)) return i;
    return -1;
}
static int find_lm(const char *name) {
    int i;
    for (i = 0; i < g_app.nlm; i++) if (!strcmp(g_app.lm[i].name, name)) return i;
    return -1;
}
static int in_group(int order[GRP_COUNT][MAX_DESTS], const int *count, int g, int di) {
    int i;
    for (i = 0; i < count[g]; i++) if (order[g][i] == di) return 1;
    return 0;
}

/* A full campus zone around a school that links a lite zone: one Universities row (the full zone), the
 * lite zone hidden, an unrelated campus zone in "Other". Then favourites: computed defaults (Stanford,
 * homes), toggling, the Favorites group, persistence to a user file, landmark keys. */
static void test_merge_and_favorites(const char *td) {
    char dir[256], path[300], key[FAV_KEY];
    static Dest d[MAX_DESTS];
    static int order[GRP_COUNT][MAX_DESTS];
    int count[GRP_COUNT], n, st, mu, ho, ot, li;
    snprintf(dir, sizeof(dir), "%s/merge-campus", td);
    load(dir);
    fav_reset();
    CHECK(!g_app.error[0], "merge-campus loads (%s)", g_app.error);
    n = dest_list(d, MAX_DESTS);
    st = find_dest(d, n, "stanford");
    mu = find_dest(d, n, "museum");
    ho = find_dest(d, n, "home_a");
    ot = find_dest(d, n, "other");
    CHECK(n == 4, "stanford + other college + museum + home, no duplicate (%d)", n);
    CHECK(st >= 0 && d[st].cat == CAT_UNI && d[st].zone == app_zone_by_id("fullcampus"),
          "Stanford is a university linking the full campus zone (zone %d)", st >= 0 ? d[st].zone : -9);
    CHECK(find_dest(d, n, "fullcampus") < 0 && find_dest(d, n, "u_lite") < 0, "no separate campus / lite rows");
    CHECK(st >= 0 && g_app.uni[0].region == app_region_by_id("full"), "the school takes the full zone's region");
    CHECK(mu >= 0 && d[mu].cat == CAT_OTHER, "an unrelated campus zone is in Other");
    CHECK(ho >= 0 && d[ho].cat == CAT_HOME && ot >= 0, "home and map-only college listed");

    /* defaults: Stanford and homes, nothing stored */
    CHECK(st >= 0 && dest_fav_default(&d[st]) && dest_is_fav(&d[st]), "Stanford is a default favourite");
    CHECK(ho >= 0 && dest_fav_default(&d[ho]) && dest_is_fav(&d[ho]), "homes are default favourites");
    CHECK(ot >= 0 && mu >= 0 && !dest_is_fav(&d[ot]) && !dest_is_fav(&d[mu]), "others are not");
    CHECK(fav_count() == 0, "defaults are computed, not stored");
    dest_group(d, n, order, count);
    CHECK(count[GRP_FAV] == 2 && count[GRP_HOME] == 1 && count[GRP_UNI] == 2 && count[GRP_OTHER] == 1,
          "groups fav/home/uni/other %d/%d/%d/%d", count[GRP_FAV], count[GRP_HOME], count[GRP_UNI], count[GRP_OTHER]);
    CHECK(in_group(order, count, GRP_FAV, st) && in_group(order, count, GRP_UNI, st), "a favourite also stays in its group");

    /* toggling: unstar a default, star another */
    CHECK(fav_toggle(d[st].id, dest_fav_default(&d[st])) == 0 && !dest_is_fav(&d[st]), "unstar Stanford");
    CHECK(fav_toggle(d[ot].id, dest_fav_default(&d[ot])) == 1 && dest_is_fav(&d[ot]), "star Other College");
    CHECK(fav_toggle(d[mu].id, 0) == 1 && fav_toggle(d[mu].id, 0) == 0, "toggle twice = back off");
    dest_group(d, n, order, count);
    CHECK(count[GRP_FAV] == 2 && in_group(order, count, GRP_FAV, ot) && !in_group(order, count, GRP_FAV, st),
          "Favorites group follows the toggles (%d)", count[GRP_FAV]);

    /* persistence: the user file holds exactly the choices; a reload restores them */
    snprintf(path, sizeof(path), "%s/user/favorites.json", dir);
    {
        char udir[280];
        snprintf(udir, sizeof(udir), "%s/user", dir);
        remove(path);
        CHECK(fav_save(path, udir) == 0, "favorites.json saved (dir created)");
    }
    fav_reset();
    CHECK(dest_is_fav(&d[st]) && !dest_is_fav(&d[ot]), "reset = back to the defaults");
    CHECK(fav_load(path) == 0 && fav_count() == 3, "reload (%d choices)", fav_count());
    CHECK(!dest_is_fav(&d[st]) && dest_is_fav(&d[ot]) && !dest_is_fav(&d[mu]) && dest_is_fav(&d[ho]),
          "choices survive a reload, incl. un-starring a default");
    {
        char *text = plat_load_file(path, NULL);
        CHECK(text && strstr(text, "\"stanford\": false") && strstr(text, "\"other\": true") && !strstr(text, "home_a"),
              "the file holds only the user's choices: %s", text ? text : "(none)");
        if (text) plat_free_aligned(text);
    }
    remove(path);
    CHECK(fav_load(path) == -1 && fav_count() == 0, "missing file: defaults only");

    /* landmarks share the keys: the school marker = university id, a home landmark = its home zone */
    li = find_lm("Stanford University");
    fav_lm_key(li, key, sizeof(key));
    CHECK(li >= 0 && !strcmp(key, "stanford") && fav_lm_default(li) && fav_lm(li), "Stanford marker key %s", key);
    li = find_lm("Home A");
    fav_lm_key(li, key, sizeof(key));
    CHECK(li >= 0 && !strcmp(key, "home_a") && fav_lm(li), "home landmark keyed by its zone (%s)", key);
    li = find_lm("Fountain");
    fav_lm_key(li, key, sizeof(key));
    CHECK(li >= 0 && !strcmp(key, "lm:Fountain") && !fav_lm(li), "plain landmark key %s, not a default", key);
    fav_toggle(key, 0);
    CHECK(fav_lm(li), "starred landmark");
    fav_toggle("stanford", 1);
    CHECK(!fav_lm(find_lm("Stanford University")) && !dest_is_fav(&d[st]), "unstarring in one list unstars both");
    {   /* malformed file: ignored, no crash */
        const char *bad = "{ \"favorites\": { \"x\": tru", *mixed = "{ \"favorites\": { \"a\": true, \"b\": 3, \"c\": false } }";
        plat_write_file(path, bad, strlen(bad));
        CHECK(fav_load(path) == -1 && fav_count() == 0, "malformed favorites.json ignored");
        plat_write_file(path, mixed, strlen(mixed));
        CHECK(fav_load(path) == 0 && fav_count() == 2 && fav_get("a", 0) && !fav_get("c", 1) && !fav_get("b", 0),
              "only boolean entries load");
        remove(path);
    }
    fav_reset();
}

static void test_asset_id_boundaries(const char *td) {
    static const char good[] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    static const char too_long[] = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    char dir[256];
    snprintf(dir, sizeof(dir), "%s/id-boundary", td);
    load(dir);
    CHECK(g_app.nregions == 1 && g_app.nzones == 1 &&
          app_zone_by_id(good) == 0 && app_region_by_id(good) == 0 &&
          app_zone_by_id(too_long) < 0 && app_region_by_id(too_long) < 0,
          "maximum-length IDs resolve without truncation aliases");
    CHECK(g_app.nuni == 1 && strlen(g_app.uni[0].id) == 23,
          "overlength university entry is rejected");
}

static void test_tile_pak_bound(const char *td) {
    static TileCache cache;
    TilePaks paks = {0};
    Pak probe;
    PakEntry key;
    TileMesh *first = NULL;
    int i, k, absent, count = 0;
    load(td);
    if (pak_open(&probe, app_path("regions/testregion/tiles.pak"), PAK_KIND_TILES) != 0 || !probe.hdr.count) {
        CHECK(0, "tile pack fixture is present");
        return;
    }
    key = probe.entries[0];
    pak_close(&probe);
    for (i = 1; i < 8; i++) g_app.regions[i] = g_app.regions[0];
    g_app.nregions = 8;
    tc_init(&cache, 1024 * 1024, 0);
    CHECK(!tc_get_region(&paks, &cache, 0, key.k0, key.k1, key.k2, &absent) && !paks.clock,
          "an exhausted tile budget does not open a pack");
    cache.load_budget = 8;
    for (i = 0; i < 7; i++) {
        TileMesh *m = tc_get_region(&paks, &cache, i, key.k0, key.k1, key.k2, &absent);
        CHECK(m != NULL, "overlapping region %d can read its tile", i);
        if (!i) first = m;
    }
    for (k = 0; k < TILE_PAK_MAX; k++) count += paks.slots[k].used != 0;
    CHECK(count == 6 && paks.clock == 7 && first &&
          tc_get_region(&paks, &cache, 0, key.k0, key.k1, key.k2, &absent) == first && paks.clock == 7,
          "six indexes stay open and a mesh survives eviction without a reopen");
    strcpy(g_app.regions[7].dir, "regions/nonexistent/");
    CHECK(!tc_get_region(&paks, &cache, 7, key.k0, key.k1, key.k2, &absent) && !absent,
          "an open failure is treated as temporary");
    g_app.regions[7] = g_app.regions[1];
    g_app.now += 2;
    tc_begin_frame(&cache);
    CHECK(tc_get_region(&paks, &cache, 7, key.k0, key.k1, key.k2, &absent) != NULL,
          "tile pack recovers after an open failure");
    tc_close_paks(&paks);
    tc_clear(&cache);
}

/* One tile pack with a single road tile at (z, x, y), the road called name. */
static int write_road_pak(const char *path, int z, int x, int y, const char *name) {
    uint8_t tile[256], pak[16 + 20 + 12 + sizeof(tile)];
    uint32_t nt = 0, nl = (uint32_t)strlen(name), body, v;
    uint16_t s;
    FILE *f;
#define PUT(buf, n, val, bytes) do { v = (uint32_t)(val); memcpy(buf + n, &v, bytes); n += bytes; } while (0)
    memcpy(tile, "PNVT", 4); nt = 4;
    PUT(tile, nt, 1, 2); PUT(tile, nt, 1, 2);                       /* version, one layer */
    PUT(tile, nt, z, 4); PUT(tile, nt, x, 4); PUT(tile, nt, y, 4);
    PUT(tile, nt, VT_LAYER_ROAD, 1); PUT(tile, nt, VT_GEOM_LINE, 1); PUT(tile, nt, 1, 2);
    body = nt; nt += 4;                                             /* layer size, patched below */
    PUT(tile, nt, ROAD_RESIDENTIAL, 2); PUT(tile, nt, 0, 1); PUT(tile, nt, nl, 1);
    memcpy(tile + nt, name, nl); nt += nl + (nl & 1);
    if (nl & 1) tile[nt - 1] = 0;
    PUT(tile, nt, 1, 2); PUT(tile, nt, 2, 2);                       /* one part, two points */
    s = 200; memcpy(tile + nt, &s, 2); nt += 2; s = 2048; memcpy(tile + nt, &s, 2); nt += 2;
    s = 3900; memcpy(tile + nt, &s, 2); nt += 2; s = 2048; memcpy(tile + nt, &s, 2); nt += 2;
    v = nt - body - 4; memcpy(tile + body, &v, 4);
    memset(pak, 0, sizeof(pak));
    memcpy(pak, "PNPK", 4);
    s = 1; memcpy(pak + 4, &s, 2); s = PAK_KIND_TILES; memcpy(pak + 6, &s, 2);
    v = 1; memcpy(pak + 8, &v, 4);
    {
        uint32_t e[5] = {(uint32_t)z, (uint32_t)x, (uint32_t)y, 48, nt};
        memcpy(pak + 16, e, sizeof(e));
    }
    memcpy(pak + 48, tile, nt);
#undef PUT
    if (!(f = fopen(path, "wb"))) return -1;
    v = fwrite(pak, 1, 48 + nt, f) == 48 + nt;
    return fclose(f) == 0 && v ? 0 : -1;
}

static const char *first_label(const TileMesh *m) { return m && m->nlabels > 0 ? m->labels[0].name : ""; }

/* Two regions whose packs hold the same tile key with different road names: a public one from
 * manifest.json and a private one from private/manifest.json. Every lookup (2D map cache, minimap cache
 * on the shared packs, after the travel trim, after a pack slot is recycled) must show that region's own
 * name, never the other region's. Guards the "home region shows another region's street names" report. */
static void test_tile_region_switch(const char *td) {
    static TileCache map, mini;
    TilePaks paks = {0};
    char dir[256], path[320];
    const int z = 16, x = 34100, y = 22300;
    int i, absent, pub, home;
    TileMesh *m;
    static const char *const mk[] = {"", "/regions", "/regions/pubtown", "/private", "/private/regions",
                                      "/private/regions/hometown"};
    snprintf(dir, sizeof(dir), "%s/label-switch", td);
    for (i = 0; i < (int)(sizeof(mk) / sizeof(mk[0])); i++) {
        snprintf(path, sizeof(path), "%s%s", dir, mk[i]);
        plat_mkdir(path);
    }
    {
        static const struct { const char *rel, *text; } F[] = {
            {"manifest.json", "{\"format\": 1, \"regions\": [\"pubtown\"], \"zones\": []}"},
            {"private/manifest.json", "{\"format\": 1, \"regions\": [\"hometown\"], \"zones\": []}"},
            {"regions/pubtown/region.json", "{\"id\": \"pubtown\", \"name\": \"Pub Town\", \"bbox\": [7.0, 47.0, 7.5, 47.5], \"data_zooms\": [16]}"},
            {"private/regions/hometown/region.json", "{\"id\": \"hometown\", \"name\": \"Home Town\", \"bbox\": [7.0, 47.0, 7.5, 47.5], \"data_zooms\": [16]}"},
        };
        for (i = 0; i < 4; i++) {
            FILE *f;
            snprintf(path, sizeof(path), "%s/%s", dir, F[i].rel);
            if ((f = fopen(path, "w"))) { fputs(F[i].text, f); fclose(f); }
        }
    }
    snprintf(path, sizeof(path), "%s/regions/pubtown/tiles.pak", dir);
    CHECK(write_road_pak(path, z, x, y, "Public Road") == 0, "public label fixture written");
    snprintf(path, sizeof(path), "%s/private/regions/hometown/tiles.pak", dir);
    CHECK(write_road_pak(path, z, x, y, "Home Lane") == 0, "private label fixture written");

    load(dir);
    pub = app_region_by_id("pubtown");
    home = app_region_by_id("hometown");
    CHECK(g_app.nregions == 2 && pub == 0 && home == 1 && !g_app.regions[pub].priv && g_app.regions[home].priv &&
          !strcmp(g_app.regions[home].dir, "private/regions/hometown/"),
          "public and private regions keep their own IDs and folders");
    if (pub < 0 || home < 0) return;

    tc_init(&map, 1024 * 1024, 8);
    tc_init(&mini, 256 * 1024, 8);
    m = tc_get_region(&paks, &map, pub, z, x, y, &absent);
    CHECK(!strcmp(first_label(m), "Public Road"), "public region tile shows its own road (got '%s')", first_label(m));
    m = tc_get_region(&paks, &map, home, z, x, y, &absent);
    CHECK(!strcmp(first_label(m), "Home Lane"), "same key in the home region shows the home road (got '%s')", first_label(m));
    CHECK(!strcmp(first_label(tc_peek(&map, pub, z, x, y)), "Public Road"), "the public tile is not overwritten");
    m = tc_get_region(&paks, &mini, home, z, x, y, &absent);
    CHECK(!strcmp(first_label(m), "Home Lane"), "minimap cache on the shared packs shows the home road");

    /* travel: both caches cleared, packs closed, then the home region is drawn first */
    tc_clear(&mini);
    tc_clear(&map);
    tc_close_paks(&paks);
    tc_begin_frame(&map);
    m = tc_get_region(&paks, &map, home, z, x, y, &absent);
    CHECK(!strcmp(first_label(m), "Home Lane"), "after the travel trim the home region shows the home road");
    m = tc_get_region(&paks, &map, pub, z, x, y, &absent);
    CHECK(!strcmp(first_label(m), "Public Road"), "switching back shows the public road");

    /* recycle every pack slot (copies of both regions), then read each region again */
    for (i = 2; i < 2 + TILE_PAK_MAX; i++) g_app.regions[i] = g_app.regions[i & 1 ? home : pub];
    g_app.nregions = 2 + TILE_PAK_MAX;
    tc_clear(&map);
    for (i = 2; i < g_app.nregions; i++) {
        tc_begin_frame(&map);
        m = tc_get_region(&paks, &map, i, z, x, y, &absent);
        CHECK(!strcmp(first_label(m), i & 1 ? "Home Lane" : "Public Road"), "recycled slot %d reads its region's road", i);
    }
    tc_clear(&map);
    tc_begin_frame(&map);
    CHECK(!strcmp(first_label(tc_get_region(&paks, &map, home, z, x, y, &absent)), "Home Lane") &&
          !strcmp(first_label(tc_get_region(&paks, &map, pub, z, x, y, &absent)), "Public Road"),
          "reopened packs still read their own region");
    tc_clear(&map);
    tc_clear(&mini);
    tc_close_paks(&paks);
}

/* The campus listing gate (app.c hide_unlisted): universities.json "listed": false hides a campus from
 * every list a player can reach (markers, picker, zone outline / minimap / TP prompt / GPS detection all
 * read g_app.zones and g_app.lm), keeps a region a private home still uses, and leaves a row without the key
 * (and the full campus zone) alone. [debug] show_unlisted_campuses and PN_SHOW_UNLISTED bring them back. */
static int count_lm_named(const char *name) {
    int i, n = 0;
    for (i = 0; i < g_app.nlm; i++) n += !strcmp(g_app.lm[i].name, name);
    return n;
}
static void test_unlisted(const char *td) {
    char dir[256];
    static Dest d[MAX_DESTS];
    int n, pass;
    snprintf(dir, sizeof(dir), "%s/unlisted", td);
    unsetenv("PN_SHOW_UNLISTED");
    load(dir);
    CHECK(!g_app.error[0], "unlisted loads (%s)", g_app.error);
    CHECK(!app_show_unlisted(), "the override is off by default");
    CHECK(g_app.nzones == 3 && app_zone_by_id("fullcampus") >= 0 && app_zone_by_id("u_shown") >= 0 &&
          app_zone_by_id("home_b") >= 0, "full campus, listed campus and home kept (%d zones)", g_app.nzones);
    CHECK(app_zone_by_id("u_hid") < 0 && app_zone_by_id("u_hid2") < 0, "unlisted campus zones dropped");
    CHECK(app_region_by_id("u_hid") < 0 && app_region_by_id("full") >= 0 && app_region_by_id("u_shown") >= 0,
          "an unlisted campus's own map region dropped");
    CHECK(app_region_by_id("u_hid2") >= 0 && g_app.zones[app_zone_by_id("home_b")].region == app_region_by_id("u_hid2"),
          "a region a private home sits in stays (and the home relinks to it)");
    CHECK(g_app.zones[app_zone_by_id("u_shown")].region == app_region_by_id("u_shown") &&
          g_app.zones[app_zone_by_id("fullcampus")].region == app_region_by_id("full"), "kept zones relink");
    CHECK(g_app.nuni == 3 && count_lm_named("Stanford University") == 1 && count_lm_named("Shown U") == 1 &&
          count_lm_named("Legacy College") == 1, "listed + legacy universities load (%d)", g_app.nuni);
    CHECK(count_lm_named("Hidden U") == 0 && count_lm_named("Hidden Two") == 0 && count_lm_named("Ghost College") == 0,
          "no map marker for an unlisted school");
    CHECK(count_lm_named("Hidden Quad") == 0, "an unlisted campus's landmark set doesn't load");
    CHECK(app_zone_at(40, -80) < 0 && app_zone_at(42, -85) < 0, "no GPS zone detection / TP prompt inside them");
    CHECK(app_zone_at(45, -90) == app_zone_by_id("u_shown"), "a listed campus is still detected");
    n = dest_list(d, MAX_DESTS);
    CHECK(find_dest(d, n, "hid") < 0 && find_dest(d, n, "hid2") < 0 && find_dest(d, n, "ghost") < 0 &&
          find_dest(d, n, "u_hid") < 0 && find_dest(d, n, "u_hid2") < 0, "travel picker has no unlisted rows");
    CHECK(find_dest(d, n, "stanford") >= 0 && find_dest(d, n, "shown") >= 0 && find_dest(d, n, "legacy") >= 0,
          "listed rows stay in the picker (%d)", n);
    CHECK(travel_destination_by_id("hid") < 0 && travel_destination_by_id("u_hid") < 0 &&
          travel_destination_by_id("stanford") >= 0, "no flight to an unlisted campus");

    for (pass = 0; pass < 2; pass++) {   /* the override: config key, then the environment */
        memset(&g_app, 0, sizeof(g_app));
        snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
        if (pass == 0) g_app.cfg.show_unlisted = 1;
        else setenv("PN_SHOW_UNLISTED", "1", 1);
        app_load_data();
        CHECK(app_show_unlisted(), "override %d on", pass);
        CHECK(g_app.nzones == 5 && app_zone_by_id("u_hid") >= 0 && app_region_by_id("u_hid") >= 0 && g_app.nuni == 6,
              "override %d: everything loads (%d zones, %d universities)", pass, g_app.nzones, g_app.nuni);
        CHECK(app_zone_at(40, -80) == app_zone_by_id("u_hid") && count_lm_named("Hidden U") == 1 &&
              count_lm_named("Hidden Quad") == 1, "override %d: zone detection and markers", pass);
        n = dest_list(d, MAX_DESTS);
        CHECK(find_dest(d, n, "hid") >= 0 && find_dest(d, n, "ghost") >= 0 && travel_destination_by_id("hid") >= 0,
              "override %d: picker and flights list them", pass);
    }
    setenv("PN_SHOW_UNLISTED", "0", 1);   /* the environment can force the gate on over the config key */
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
    g_app.cfg.show_unlisted = 1;
    app_load_data();
    CHECK(!app_show_unlisted() && app_zone_by_id("u_hid") < 0, "PN_SHOW_UNLISTED=0 beats the config key");
    unsetenv("PN_SHOW_UNLISTED");

    /* personal preview tier: [campuses] preview = hid treats that one campus as listed, nothing else */
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
    config_preview_parse(&g_app.cfg, "hid");
    app_load_data();
    CHECK(!app_show_unlisted(), "preview is not the test override");
    CHECK(app_zone_by_id("u_hid") >= 0 && app_region_by_id("u_hid") >= 0 && g_app.nzones == 4,
          "preview: its zone and region load (%d zones)", g_app.nzones);
    CHECK(app_zone_at(40, -80) == app_zone_by_id("u_hid"), "preview: GPS zone detection / TP prompt");
    CHECK(count_lm_named("Hidden U") == 1 && count_lm_named("Hidden Quad") == 1 && g_app.nuni == 4,
          "preview: map marker and landmark set (%d universities)", g_app.nuni);
    CHECK(app_zone_by_id("u_hid2") < 0 && count_lm_named("Hidden Two") == 0 && count_lm_named("Ghost College") == 0,
          "preview: campuses not in the list stay hidden");
    n = dest_list(d, MAX_DESTS);
    CHECK(find_dest(d, n, "hid") >= 0 && travel_destination_by_id("hid") >= 0 && find_dest(d, n, "ghost") < 0,
          "preview: picker row and flight for the previewed campus only");
    setenv("PN_SHOW_UNLISTED", "0", 1);   /* the player's public view ignores the preview list */
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
    config_preview_parse(&g_app.cfg, "hid");
    app_load_data();
    CHECK(app_zone_by_id("u_hid") < 0 && count_lm_named("Hidden U") == 0, "PN_SHOW_UNLISTED=0 beats the preview list");
    unsetenv("PN_SHOW_UNLISTED");
    {   /* preview parsing: separators, blanks, duplicates, bad ids, id length and count limits */
        static Config c;
        static char big[8192];
        char id[CONFIG_PREVIEW_ID + 8];
        int k, len = 0;
        config_defaults(&c);
        CHECK(c.npreview == 0 && !config_preview_has(&c, "hid"), "preview defaults empty");
        CHECK(config_preview_parse(&c, " harvard, yale ,,ut-austin,uw_madison, ") == 4 && c.preview_dropped == 0 &&
              config_preview_has(&c, "yale") && config_preview_has(&c, "ut-austin") && config_preview_has(&c, "uw_madison") &&
              !config_preview_has(&c, "") && !config_preview_has(&c, NULL), "preview list: commas and blanks");
        CHECK(config_preview_parse(&c, "yale,yale,Yale,a b,../x,ok") == 2 && c.preview_dropped == 3 &&
              config_preview_has(&c, "ok") && !config_preview_has(&c, "Yale"), "duplicates folded, bad ids skipped (%d, %d)",
              c.npreview, c.preview_dropped);
        memset(id, 'a', sizeof(id)); id[CONFIG_PREVIEW_ID - 1] = 0;          /* longest id that fits */
        CHECK(config_preview_parse(&c, id) == 1 && strlen(c.preview[0]) == CONFIG_PREVIEW_ID - 1, "an id of %d chars fits",
              CONFIG_PREVIEW_ID - 1);
        id[CONFIG_PREVIEW_ID - 1] = 'a'; id[CONFIG_PREVIEW_ID] = 0;          /* one longer: skipped, not truncated */
        CHECK(config_preview_parse(&c, id) == 0 && c.preview_dropped == 1, "an id of %d chars is skipped", CONFIG_PREVIEW_ID);
        for (k = 0; k < CONFIG_PREVIEW_MAX + 10; k++) len += snprintf(big + len, sizeof(big) - len, "c%d,", k);
        CHECK(config_preview_parse(&c, big) == CONFIG_PREVIEW_MAX && c.preview_dropped == 10 &&
              config_preview_has(&c, "c0") && config_preview_has(&c, "c63") && !config_preview_has(&c, "c64"),
              "at most %d ids, the rest counted as dropped", CONFIG_PREVIEW_MAX);
        {
            char path[300];
            const char *ini = "[campuses]\npreview = a,b ; old\npreview = hid, shown  # personal\n[debug]\npreview = nope\n";
            snprintf(path, sizeof(path), "%s/preview-config.ini", dir);
            plat_write_file(path, ini, strlen(ini));
            config_defaults(&c);
            CHECK(config_load(&c, path) == 0 && c.npreview == 2 && config_preview_has(&c, "hid") &&
                  config_preview_has(&c, "shown") && !config_preview_has(&c, "a") && !config_preview_has(&c, "nope"),
                  "[campuses] preview parses; a later line replaces, other sections ignored");
            remove(path);
        }
    }
    {   /* config.ini parsing */
        Config c;
        char path[300];
        const char *ini = "[debug]\nshow_unlisted_campuses = 1 ; agents\n";
        snprintf(path, sizeof(path), "%s/unlisted-config.ini", dir);
        plat_write_file(path, ini, strlen(ini));
        config_defaults(&c);
        CHECK(c.show_unlisted == 0, "show_unlisted_campuses defaults off");
        CHECK(config_load(&c, path) == 0 && c.show_unlisted == 1, "[debug] show_unlisted_campuses = 1 parses");
        remove(path);
    }
}

/* Rows past a MAX_* slot limit are counted and logged (and toasted), never dropped silently: MAX_UNIS + 3 listed
 * universities and 2 unlisted ones past the end -> MAX_UNIS loaded, 3 dropped (the unlisted ones would not show). */
static void test_slot_overflow(const char *td) {
    char dir[256], path[320];
    FILE *f;
    int i;
    snprintf(dir, sizeof(dir), "%s/slots", td);
    plat_mkdir(dir);
    snprintf(path, sizeof(path), "%s/manifest.json", dir);
    if ((f = fopen(path, "w"))) { fputs("{\"format\": 1, \"regions\": [], \"zones\": []}", f); fclose(f); }
    snprintf(path, sizeof(path), "%s/universities.json", dir);
    if (!(f = fopen(path, "w"))) { CHECK(0, "write %s", path); return; }
    fputs("{\"format\": 1, \"universities\": [", f);
    for (i = 0; i < MAX_UNIS + 5; i++)
        fprintf(f, "%s{\"id\": \"u%03d\", \"name\": \"U %d\", \"lat\": 40.%03d, \"lon\": -75.0%s}", i ? ", " : "", i, i, i,
                i >= MAX_UNIS + 3 ? ", \"listed\": false" : "");
    fputs("]}", f);
    fclose(f);
    unsetenv("PN_SHOW_UNLISTED");
    load(dir);
    CHECK(!g_app.error[0], "slot fixture loads (%s)", g_app.error);
    CHECK(g_app.nuni == MAX_UNIS, "universities fill MAX_UNIS (%d)", g_app.nuni);
    CHECK(app_slots_dropped() == 3, "the 3 listed rows past MAX_UNIS are reported dropped (%d)", app_slots_dropped());
    CHECK(strstr(g_app.toast, "dropped") != NULL, "the drop is toasted (%s)", g_app.toast);
    snprintf(dir, sizeof(dir), "%s/many-zones", td);
    load(dir);
    CHECK(app_slots_dropped() == 0, "a catalogue inside the limits drops nothing (%d)", app_slots_dropped());
}

void test_overlay_all(const char *td) {
    test_slot_overflow(td);
    test_many_zones(td);
    test_asset_id_boundaries(td);
    test_tile_pak_bound(td);
    test_tile_region_switch(td);
    test_merge_and_favorites(td);
    test_unlisted(td);
    test_with_overlay(td);
    test_save_public_only(td);
    test_public_only(td);
    test_no_universities();
    memset(&g_app, 0, sizeof(g_app));
}
