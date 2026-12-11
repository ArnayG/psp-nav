/* Real location vs viewing (src/core/presence.c): the HUD badge, "Return to my real location", "Back to
 * 3D" after the map, and the map's TP prompt. User feedback 2026-12-10: "going to the map and then back
 * to where i am in real life is really confusing". The end-to-end runs are tests/view_e2e.sh. */
#include "../src/core/presence.h"
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

void test_presence_all(void) {
    enum { STANFORD = 0, BERKELEY = 1 };
    ViewSpot s;
    int z = 99;

    /* badge: LIVE follows you; free roam where you are is FREE ROAM; anywhere else is VISITING */
    CHECK(presence_state(1, STANFORD, STANFORD, 1) == PRES_LIVE, "live at Stanford: LIVE");
    CHECK(presence_state(0, STANFORD, STANFORD, 1) == PRES_FREE, "free roam on your own campus: FREE ROAM");
    CHECK(presence_state(0, BERKELEY, STANFORD, 1) == PRES_VISIT, "travelled to Berkeley, really at Stanford: VISITING");
    CHECK(presence_state(0, STANFORD, -1, 1) == PRES_VISIT, "fix outside every zone: VISITING");
    CHECK(presence_state(0, STANFORD, -1, 0) == PRES_FREE, "no fix: nobody knows, FREE ROAM (not VISITING)");
    CHECK(!strcmp(presence_badge(PRES_LIVE), "LIVE") && !strcmp(presence_badge(PRES_FREE), "FREE ROAM") &&
          !strcmp(presence_badge(PRES_VISIT), "VISITING"), "badge texts");
    CHECK(!strcmp(presence_pill(PRES_VISIT), "VISIT") && !strcmp(presence_pill(PRES_FREE), "FREE"), "minimap pill texts");

    /* "Return to my real location" */
    CHECK(presence_return_plan(STANFORD, STANFORD, 1) == RET_HERE, "same zone: fade and snap, no reload");
    CHECK(presence_return_plan(BERKELEY, STANFORD, 1) == RET_ZONE, "another zone: ask 'travel back?'");
    CHECK(presence_return_plan(STANFORD, -1, 1) == RET_MAP, "fix on no campus: show it on the map");
    CHECK(presence_return_plan(-1, STANFORD, 1) == RET_ZONE, "from the map with the fix on a campus: travel back there");
    CHECK(presence_return_plan(STANFORD, STANFORD, 0) == RET_NOFIX, "no fix: nothing to return to");

    /* leaving the map: back to exactly the spot, never a silent re-sync */
    memset(&s, 0, sizeof(s));
    CHECK(!presence_resume_live(&s, STANFORD, 1), "no spot: nothing to resume");
    CHECK(!presence_resume_live(NULL, STANFORD, 1), "NULL spot");
    s.have = 1; s.zone = STANFORD; s.live = 0; s.x = 120; s.z = -40;
    CHECK(!presence_resume_live(&s, STANFORD, 1), "left in free roam on your own campus: stays free roam (no re-sync)");
    CHECK(!presence_resume_live(&s, BERKELEY, 1), "free roam, fix elsewhere: free roam");
    s.live = 1;
    CHECK(presence_resume_live(&s, STANFORD, 1), "left LIVE and still here: LIVE again");
    CHECK(!presence_resume_live(&s, BERKELEY, 1), "left LIVE but the fix moved to another zone: free roam at the spot");
    CHECK(!presence_resume_live(&s, STANFORD, 0), "left LIVE, fix lost: free roam at the spot");

    /* the map's TRIANGLE: your location when following you, else the zone you are looking at */
    CHECK(presence_map_tp(1, 1, STANFORD, STANFORD, 0, &z) == TP_REAL && z == STANFORD, "following you at Stanford: 3D at your location");
    CHECK(presence_map_tp(0, 1, STANFORD, BERKELEY, 0, &z) == TP_VIEW && z == BERKELEY,
          "looking at Berkeley, really at Stanford: explore Berkeley (not 'TP into Stanford')");
    CHECK(presence_map_tp(0, 1, STANFORD, STANFORD, 0, &z) == TP_VIEW && z == STANFORD, "panned within your campus: explore that spot");
    CHECK(presence_map_tp(1, 0, STANFORD, STANFORD, 0, &z) == TP_VIEW, "stale fix: no LIVE entry, explore the view");
    CHECK(presence_map_tp(0, 1, STANFORD, -1, 0, &z) == TP_OUTSIDE && z == -1, "crosshair on no zone: set the position there");
    CHECK(presence_map_tp(0, 1, -1, -1, 1, &z) == TP_OUTSIDE, "map-only arrival: the crosshair still counts");
    CHECK(presence_map_tp(0, 1, -1, BERKELEY, 1, &z) == TP_VIEW && z == BERKELEY, "map-only arrival over a zone: teleport into it");
    CHECK(presence_map_tp(1, 1, -1, -1, 0, &z) == TP_NONE && z == -1, "following you off campus: nothing to teleport to");
}
