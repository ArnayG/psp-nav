/* Travel: the START > Travel picker and the plane-flight sequence between zones.
 *
 * The flight is a ~15 s skippable cutscene: a low-poly plane (white, cardinal tail and cheatline) flies a
 * great-circle arc over a tilted 3D map of the continental US (data/world/conus.bin, Natural Earth),
 * with a takeoff roll and climb, a cruise above passing clouds with a little banking, a descent and a
 * touchdown. The HUD shows the airport codes, a progress bar, miles to go and a fake ETA. CROSS or START
 * skips. When it ends, main.c enters the destination zone in free roam at its "home". */
#ifndef PN_TRAVEL_H
#define PN_TRAVEL_H
#include "../platform/plat.h"

/* ---- picker (drawn over the map or the campus; implemented in src/ui/picker.c) ---- */
void travel_pick_open(void);
int  travel_pick_active(void);
/* With CROSS: the picked zone index (>= 0), or TRAVEL_PICK_MARKER for a destination without a 3D zone
 * (travel_pick_marker() says where). -2 when closed (CIRCLE/START), -1 otherwise. */
#define TRAVEL_PICK_MARKER (-3)
int  travel_pick_update(const Input *in);
void travel_pick_draw(void);
/* The last TRAVEL_PICK_MARKER pick: name and position (e.g. a university without a campus zone). */
const char *travel_pick_marker(double *lat, double *lon);
/* Short travel label for a zone, e.g. "Stanford (SFO)", "Springfield, IL (SPI)". */
void travel_label(int zi, char *buf, int n);

/* ---- flight ---- */
enum { TRAVEL_FLYING, TRAVEL_DONE };
/* Start a flight to zone `dest` from zone `from` (-1 = unknown: from_lat/lon, e.g. the map centre).
 * Returns 0 when flying, 1 when no flight is needed (same airport): arrive right away. */
int  travel_begin(int from, double from_lat, double from_lon, int dest);
int  travel_update(const Input *in, double dt);   /* TRAVEL_DONE once landed (or skipped) and faded out */
void travel_draw(void);
void travel_end(void);                           /* frees the map meshes */
int  travel_dest(void);
#endif
