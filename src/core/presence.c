/* Real location vs viewing: the decisions behind the badge, "Return to my real location", "Back to 3D"
 * and the map's TP prompt (presence.h). */
#include "presence.h"
#include <stddef.h>

int presence_state(int live, int view_zone, int real_zone, int fix_valid) {
    if (live) return PRES_LIVE;
    if (!fix_valid || (view_zone >= 0 && real_zone == view_zone)) return PRES_FREE;
    return PRES_VISIT;
}

const char *presence_badge(int state) {
    return state == PRES_LIVE ? "LIVE" : state == PRES_VISIT ? "VISITING" : "FREE ROAM";
}
const char *presence_pill(int state) {
    return state == PRES_LIVE ? "LIVE" : state == PRES_VISIT ? "VISIT" : "FREE";
}

int presence_return_plan(int view_zone, int real_zone, int fix_valid) {
    if (!fix_valid) return RET_NOFIX;
    if (real_zone < 0) return RET_MAP;
    return view_zone >= 0 && real_zone == view_zone ? RET_HERE : RET_ZONE;
}

int presence_resume_live(const ViewSpot *s, int real_zone, int fix_valid) {
    return s != NULL && s->have && s->live && fix_valid && real_zone == s->zone;
}

int presence_map_tp(int follow, int fix_fresh, int real_zone, int view_zone, int arrival_view, int *zone) {
    int z = -1, kind;
    (void)arrival_view;
    if (follow && fix_fresh && real_zone >= 0) { kind = TP_REAL; z = real_zone; }
    else if (follow) { kind = view_zone >= 0 ? TP_VIEW : TP_NONE; z = view_zone; }   /* following, stale fix: the zone in view */
    else if (view_zone >= 0) { kind = TP_VIEW; z = view_zone; }
    else kind = TP_OUTSIDE;
    if (zone) *zone = z;
    return kind;
}
