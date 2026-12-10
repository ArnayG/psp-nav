/* Destination API (see destinations.h). No parsing here: it reads g_app.zones and g_app.uni. */
#include "destinations.h"
#include "tmath.h"
#include "../app.h"
#include <stdio.h>
#include <string.h>

static Destination destinations[MAX_ZONES + MAX_UNIS];
static int count;

const Destination *travel_destinations(int *n) {
    if (n) *n = count;
    return destinations;
}

const Destination *travel_destination(int index) {
    return index >= 0 && index < count ? &destinations[index] : NULL;
}

int travel_destination_for_zone(int zone) {
    int i;
    for (i = 0; zone >= 0 && i < count; i++)
        if (destinations[i].zone == zone) return i;
    return -1;
}

int travel_destination_by_id(const char *id) {
    int i, zone_dest;
    if (!id) return -1;
    zone_dest = travel_destination_for_zone(app_zone_by_id(id));
    if (zone_dest >= 0) return zone_dest;   /* --travel <zone id> keeps working */
    for (i = 0; i < count; i++)
        if (!strcmp(destinations[i].id, id)) return i;
    return -1;
}

static int named_by_university(int zone) {
    int k;
    for (k = 0; k < g_app.nuni; k++)
        if (g_app.uni[k].zone_id[0] && !strcmp(g_app.uni[k].zone_id, g_app.zones[zone].id)) return 1;
    return 0;
}

void travel_destinations_load(void) {
    int i, k;
    count = 0;
    for (k = 0; k < g_app.nuni && count < MAX_ZONES + MAX_UNIS; k++) {   /* universities first: they own linked zones */
        const University *u = &g_app.uni[k];
        Destination *d = &destinations[count++];
        memset(d, 0, sizeof(*d));
        snprintf(d->id, sizeof(d->id), "%s", u->id);
        snprintf(d->name, sizeof(d->name), "%s", u->name);
        snprintf(d->where, sizeof(d->where), "%s", u->where);
        snprintf(d->airport, sizeof(d->airport), "%s", u->airport);
        d->category = CAT_UNI;
        d->zone = u->zone;
        d->region = u->region;
        d->uni = k;
        d->marker_color = u->color;
        if (u->zone >= 0) app_zone_home(u->zone, &d->lat, &d->lon);
        else { d->lat = u->lat; d->lon = u->lon; }
        if (u->has_airport_ll) { d->airport_lat = u->airport_lat; d->airport_lon = u->airport_lon; }
        else if (!(u->zone >= 0 && app_zone_airport(u->zone, &d->airport_lat, &d->airport_lon)) &&
                 !airport_lookup(u->airport, NULL, &d->airport_lat, &d->airport_lon)) {
            d->airport_lat = d->lat;
            d->airport_lon = d->lon;
        }
    }
    for (i = 0; i < g_app.nzones && count < MAX_ZONES + MAX_UNIS; i++) {
        const ZoneInfo *z = &g_app.zones[i];
        Destination *d;
        if (travel_destination_for_zone(i) >= 0) continue;   /* one row for a linked university and its zone */
        if (!z->travel_only && named_by_university(i)) continue;   /* a lite campus zone whose school links a full zone instead */
        d = &destinations[count++];
        memset(d, 0, sizeof(*d));
        snprintf(d->id, sizeof(d->id), "%s", z->id);
        snprintf(d->name, sizeof(d->name), "%s", z->name);
        snprintf(d->where, sizeof(d->where), "%s", z->where);
        snprintf(d->airport, sizeof(d->airport), "%s", z->airport);
        d->category = app_zone_group(i);
        d->zone = i;
        d->region = z->region;
        d->uni = -1;
        app_zone_home(i, &d->lat, &d->lon);
        if (!app_zone_airport(i, &d->airport_lat, &d->airport_lon)) {
            d->airport_lat = d->lat;
            d->airport_lon = d->lon;
        }
    }
    for (i = 1; i < count; i++) {   /* stable insertion sort by category */
        Destination t = destinations[i];
        int j = i;
        while (j > 0 && destinations[j - 1].category > t.category) { destinations[j] = destinations[j - 1]; j--; }
        destinations[j] = t;
    }
}

TravelOrigin travel_origin(int zone, double map_lat, double map_lon,
                           int arrival, double arrival_lat, double arrival_lon) {
    TravelOrigin origin = {-1, map_lat, map_lon};
    double best = 1000;
    int i;
    if (zone >= 0) {
        float spawn[3];
        origin.index = travel_destination_for_zone(zone);
        app_zone_arrival(zone, spawn, &origin.lat, &origin.lon);
        return origin;
    }
    if (travel_destination(arrival) && geo_distance_m(map_lat, map_lon, arrival_lat, arrival_lon) < best)
        return (TravelOrigin){arrival, arrival_lat, arrival_lon};

    zone = app_zone_at(map_lat, map_lon);
    if (zone < 0) zone = app_zone_in_region(app_region_at(map_lat, map_lon));
    if (zone >= 0) {
        origin.index = travel_destination_for_zone(zone);
        return origin;
    }
    for (i = 0; i < count; i++) {
        double distance;
        if (!destinations[i].marker_color) continue;
        distance = geo_distance_m(map_lat, map_lon, destinations[i].lat, destinations[i].lon);
        if (distance < best) { best = distance; origin.index = i; }
    }
    return origin;
}
