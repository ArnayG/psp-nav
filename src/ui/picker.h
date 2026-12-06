/* START > Travel destination picker (UI layer). The travel_pick_* API is declared in travel/travel.h.
 *
 * Destinations are read through dest_list() only, so the picker doesn't care where they come from
 * (manifest zones incl. the private overlay, data/universities.json, or a destination API in src/travel/). */
#ifndef PN_PICKER_H
#define PN_PICKER_H
#include <stdint.h>

#define MAX_DESTS 80

typedef struct {
    char name[48];          /* "Stanford", "MIT" ... */
    char where[32];         /* "California", "Massachusetts" */
    char airport[8];        /* IATA code, may be empty */
    char abbr[12];          /* short badge text (universities) */
    int cat;                /* CAT_HOME | CAT_UNI | CAT_OTHER (shown as "Campus") */
    int zone;               /* zone index to fly to, -1 = no 3D zone (arrive on the map at lat/lon) */
    int icon;               /* ICON_* */
    double lat, lon;        /* arrival point / marker */
    uint32_t color, color2; /* badge colours (ABGR); color2 0 = white ring */
} Dest;

/* Fill out[] with every destination (unordered); returns the count. */
int dest_list(Dest *out, int max);
#endif
