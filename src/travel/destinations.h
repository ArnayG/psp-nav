/* Destination API: every place the travel picker can fly to, built from the loaded data (manifest zones
 * incl. the private overlay, and data/universities.json via g_app.uni). The picker (src/ui/dest.c) and
 * the flight (travel.c) both read it; indices are stable until the next travel_destinations_load(). */
#ifndef PN_DESTINATIONS_H
#define PN_DESTINATIONS_H
#include <stdint.h>

typedef struct {
    char id[32], name[64], where[48], airport[8];
    int category;                   /* CAT_HOME | CAT_UNI | CAT_OTHER (app.h) */
    double lat, lon;                /* arrival point: zone home, or the university marker */
    double airport_lat, airport_lon;/* flight endpoint (falls back to lat/lon) */
    int zone, region;               /* -1 when unavailable */
    int uni;                        /* index into g_app.uni, -1 for plain zones */
    uint32_t marker_color;          /* ABGR for university markers, 0 for zone-only entries */
} Destination;

/* Rebuilt after manifest loading (app_load_data). Ordered by category, then source order. */
void travel_destinations_load(void);
const Destination *travel_destinations(int *count);
const Destination *travel_destination(int index);
int travel_destination_by_id(const char *id);   /* zone id or university id, -1 unknown */
int travel_destination_for_zone(int zone);

typedef struct {
    int index;  /* departure destination, or -1 to depart from the coordinates */
    double lat, lon;
} TravelOrigin;
TravelOrigin travel_origin(int zone, double map_lat, double map_lon,
                           int arrival, double arrival_lat, double arrival_lon);

#endif
