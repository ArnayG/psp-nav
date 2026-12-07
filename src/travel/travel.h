/* Travel picker and worldwide plane-flight sequence. */
#ifndef PN_TRAVEL_H
#define PN_TRAVEL_H
#include "../platform/plat.h"
#include "destinations.h"

/* ---- picker (drawn over the map or the campus; implemented in src/ui/picker.c) ---- */
void travel_pick_open(const TravelOrigin *origin);
int  travel_pick_active(void);
/* The picked destination index (>= 0, travel/destinations.h) with CROSS; -2 when closed (CIRCLE/START),
 * -1 otherwise. A destination without a 3D zone still gets a flight and lands on the 2D map. */
int  travel_pick_update(const Input *in);
void travel_pick_draw(void);
/* Short label for a destination index, e.g. "Stanford (SFO)", "Springfield, IL (SPI)". */
void travel_label(int index, char *buf, int n);

/* ---- flight ---- */
enum { TRAVEL_FLYING, TRAVEL_DONE };
/* Start a flight to destination `dest` from destination `from` (-1 = unknown: from_lat/lon, e.g. the map centre).
 * Returns 0 when flying, 1 when no flight is needed (same airport): arrive right away. */
int  travel_begin(int from, double from_lat, double from_lon, int dest);
int  travel_update(const Input *in, double dt);   /* TRAVEL_DONE once landed (or skipped) and faded out */
void travel_draw(void);
void travel_end(void);                           /* frees the map meshes */
int  travel_dest(void);
#endif
