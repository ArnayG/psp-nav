/* START > Travel destination picker (UI layer). The travel_pick_* API is declared in travel/travel.h.
 *
 * Destinations are read through dest_list() only, so the picker doesn't care where they come from
 * (the destination API in src/travel/destinations.c: manifest zones incl. the private overlay, and
 * data/universities.json). */
#ifndef PN_PICKER_H
#define PN_PICKER_H
#include <stdint.h>

#define MAX_DESTS 208   /* >= MAX_ZONES + MAX_UNIS (app.h): every zone and university */

typedef struct {
    char id[32];            /* destination id: university id or zone id (the favourites key) */
    char name[48];          /* "Stanford", "MIT" ... */
    char where[32];         /* "California", "Massachusetts" */
    char airport[8];        /* IATA code, may be empty */
    char abbr[12];          /* short badge text (universities) */
    int cat;                /* CAT_HOME | CAT_UNI | CAT_OTHER (shown as "Other") */
    int index;              /* destination index (travel/destinations.h): what the picker returns */
    int zone;               /* zone index, -1 = no 3D zone (the flight lands on the map at lat/lon) */
    int icon;               /* ICON_* */
    double lat, lon;        /* arrival point / marker */
    uint32_t color, color2; /* badge colours (ABGR); color2 0 = white ring */
} Dest;

/* Fill out[] with every destination (unordered); returns the count. */
int dest_list(Dest *out, int max);

/* Picker groups (tabs): ★ Favorites first, then Homes / Universities, and Other (any zone that is neither
 * a home nor a university), which is shown only when it has entries. */
enum { GRP_FAV, GRP_HOME, GRP_UNI, GRP_OTHER, GRP_COUNT };
int dest_fav_default(const Dest *d);   /* computed default: homes and Stanford */
int dest_is_fav(const Dest *d);        /* stored choice (favorites.h), else the default */
/* Group d[0..n) into order[g][...] (indices into d, in d order; a favourite is in GRP_FAV and in its own
 * group) and count[g]. */
void dest_group(const Dest *d, int n, int order[GRP_COUNT][MAX_DESTS], int count[GRP_COUNT]);
#endif
