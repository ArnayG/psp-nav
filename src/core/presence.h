/* Where you really are (the GPS / manual fix) versus where you are looking or visiting (the 3D spot, the
 * map view). Pure decisions, no drawing or app state, so the desktop tests can drive every transition.
 * docs/APP.md "Real location vs viewing". */
#ifndef PN_PRESENCE_H
#define PN_PRESENCE_H

/* The badge the HUD shows (status bar pill, minimap pill). */
enum { PRES_LIVE, PRES_FREE, PRES_VISIT };
/* live: the 3D avatar follows the fix. view_zone: the zone shown. real_zone: zone holding the fix (-1 none).
 * Free roam in the zone you are really in is FREE ROAM; anywhere else (or a fix outside every zone) is
 * VISITING. Without a fix nobody knows: FREE ROAM. */
int presence_state(int live, int view_zone, int real_zone, int fix_valid);
const char *presence_badge(int state);   /* "LIVE", "FREE ROAM", "VISITING" */
const char *presence_pill(int state);    /* short form for the minimap: "LIVE", "FREE", "VISIT" */

/* "Return to my real location": what it does from a 3D zone (view_zone >= 0) or the map (-1). */
enum {
    RET_NOFIX,   /* no fix yet: say so, change nothing */
    RET_HERE,    /* the fix is in the zone on screen: fade, snap to it, LIVE */
    RET_ZONE,    /* the fix is in another zone: "You're in <zone>; travel back?", then enter it LIVE */
    RET_MAP      /* the fix is outside every zone: show it on the 2D map (following) */
};
int presence_return_plan(int view_zone, int real_zone, int fix_valid);

/* The 3D spot you left for the map; "Back to 3D" puts you there again. */
typedef struct {
    int have;                 /* 0 = nothing to go back to */
    int zone, live, gear, first;
    float x, y, z, yaw, cam_yaw;   /* zone metres; y = feet height (a roof stays a roof) */
    double lat, lon;          /* the same point, for the map marker */
} ViewSpot;
/* Back to the 3D spot: 1 = re-enter following the fix (only when you left it LIVE and the fix is still in
 * that zone), 0 = free roam at exactly the saved spot. Leaving the map never re-syncs you otherwise. */
int presence_resume_live(const ViewSpot *s, int real_zone, int fix_valid);

/* What holding TRIANGLE on the map does. Following you on a campus: 3D at your real position (TP_REAL).
 * Following you anywhere else: nothing to do (TP_NONE). Otherwise it teleports to EXACTLY the crosshair at
 * the view centre: free roam there when a zone holds it (TP_VIEW), else the manual position moves there
 * (TP_OUTSIDE, "No 3D here - position set"). *zone = zone to enter (-1 unless TP_REAL / TP_VIEW).
 * arrival_view (a map-only destination) changes nothing any more: the crosshair is what counts. */
enum { TP_NONE, TP_REAL, TP_VIEW, TP_OUTSIDE };
int presence_map_tp(int follow, int fix_fresh, int real_zone, int view_zone, int arrival_view, int *zone);
#endif
