/* Map "teleport anywhere": recent teleports (src/core/tplist.c) - newest first, a repeat of a nearby spot
 * moves to the front, at most TP_RECENT_MAX, and the data/user/teleports.json round trip. The landing
 * itself (exact spot, nudged out of buildings, cross-zone, outside every zone) is tests/view_e2e.sh. */
#include "../src/core/tplist.h"
#include "../src/platform/plat.h"
#include <stdio.h>
#include <string.h>
#include <math.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

void test_tplist_all(void) {
    TpList l, r;
    int i;
    const double d = 0.0005;   /* ~55 m of latitude: a different spot */
    memset(&l, 0, sizeof(l));
    tpl_push(&l, "The Oval", 37.4295, -122.1695);
    tpl_push(&l, "Hoover Tower", 37.4276, -122.1670);
    CHECK(l.n == 2 && !strcmp(l.s[0].name, "Hoover Tower") && !strcmp(l.s[1].name, "The Oval"), "newest first");
    tpl_push(&l, "Near The Oval", 37.42955, -122.16955);   /* ~7 m from The Oval: the same spot */
    CHECK(l.n == 2 && !strcmp(l.s[0].name, "Near The Oval") && !strcmp(l.s[1].name, "Hoover Tower"),
          "a teleport within %.0f m of an earlier one moves it to the front (n=%d, [0]=%s)", TP_SAME_M, l.n, l.s[0].name);
    CHECK(fabs(l.s[0].lat - 37.42955) < 1e-9, "the moved entry takes the new exact point");
    for (i = 0; i < 6; i++) {
        char nm[16];
        snprintf(nm, sizeof(nm), "Spot %d", i);
        tpl_push(&l, nm, 37.40 + d * i, -122.20);
    }
    CHECK(l.n == TP_RECENT_MAX, "at most %d recent teleports (n=%d)", TP_RECENT_MAX, l.n);
    CHECK(!strcmp(l.s[0].name, "Spot 5") && !strcmp(l.s[TP_RECENT_MAX - 1].name, "Spot 1"), "the oldest drop off");
    tpl_push(&l, "Spot 3 again", 37.40 + d * 3, -122.20);   /* from the middle of a full list */
    CHECK(l.n == TP_RECENT_MAX && !strcmp(l.s[0].name, "Spot 3 again") && !strcmp(l.s[1].name, "Spot 5") &&
          !strcmp(l.s[2].name, "Spot 4") && !strcmp(l.s[3].name, "Spot 2"), "a middle repeat moves up, the rest keep order");
    tpl_push(&l, "A \"quoted\" name that is far too long for a row", 1.0, 2.0);
    CHECK(strlen(l.s[0].name) < sizeof(l.s[0].name), "long names are cut to the row");

    plat_mkdir("build");
    CHECK(tpl_save(&l, "build/test_tp/teleports.json", "build/test_tp") == 0, "save");
    CHECK(tpl_load(&r, "build/test_tp/teleports.json") == 0 && r.n == l.n, "load (n=%d)", r.n);
    for (i = 0; i < r.n && i < l.n; i++)
        CHECK(!strcmp(r.s[i].name, l.s[i].name) && fabs(r.s[i].lat - l.s[i].lat) < 1e-6 && fabs(r.s[i].lon - l.s[i].lon) < 1e-6,
              "round trip row %d (%s)", i, r.s[i].name);
    CHECK(tpl_load(&r, "build/test_tp/missing.json") == -1 && r.n == 0, "missing file: empty list");
    plat_write_file("build/test_tp/bad.json", "{ \"recent\": [ { \"name\": \"x\", \"lat\": 99, \"lon\": 0 }, { \"lat\": 1, \"lon\": 2 } ] }", 78);
    CHECK(tpl_load(&r, "build/test_tp/bad.json") == 0 && r.n == 1 && !strcmp(r.s[0].name, "Spot"),
          "out-of-range rows skipped, unnamed rows get a name (n=%d)", r.n);
    l.n = 0;
    CHECK(tpl_save(&l, "build/test_tp/empty.json", NULL) == 0 && tpl_load(&r, "build/test_tp/empty.json") == 0 && r.n == 0, "empty list round trip");
}
