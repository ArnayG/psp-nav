/* The travel picker's destination list (see picker.h). Kept apart from the drawing code so it can be
 * unit-tested; the data comes from the destination API in src/travel/destinations.c. */
#include "picker.h"
#include "favorites.h"
#include "palette.h"
#include "../app.h"
#include "../travel/destinations.h"
#include <string.h>

static void copy(char *d, size_t n, const char *s) {
    if (!s) s = "";
    strncpy(d, s, n - 1);
    d[n - 1] = 0;
}

/* The only place the picker reads destinations from: the destination API (src/travel/destinations.c),
 * which is built from the loaded manifest zones (public + the data/private overlay) and
 * data/universities.json. This adds the picker's presentation (short name, badge, colours). */
int dest_list(Dest *out, int max) {
    int n = 0, i, count;
    const Destination *src = travel_destinations(&count);
    for (i = 0; i < count && n < max; i++) {
        const Destination *s = &src[i];
        Dest *d = &out[n++];
        char *c;
        size_t l;
        memset(d, 0, sizeof(*d));
        d->index = i;
        copy(d->id, sizeof(d->id), s->id);
        copy(d->name, sizeof(d->name), s->name);
        copy(d->where, sizeof(d->where), s->where);
        copy(d->airport, sizeof(d->airport), s->airport);
        d->cat = s->category;
        d->zone = s->zone;
        d->lat = s->lat;
        d->lon = s->lon;
        if (s->uni >= 0) {
            const University *u = &g_app.uni[s->uni];
            copy(d->abbr, sizeof(d->abbr), u->abbr);
            d->icon = ICON_UNI;
            d->color = u->color;
            d->color2 = u->color2;
            continue;
        }
        if (s->zone < 0 || !g_app.zones[s->zone].travel_only) {
            l = strlen(d->name);
            if (l > 7 && !strcmp(d->name + l - 7, " Campus")) d->name[l - 7] = 0;   /* "Stanford Campus" */
            c = strstr(d->name, ", ");
            if (c) {                                    /* "Springfield, IL": the state goes to `where` */
                if (!d->where[0]) copy(d->where, sizeof(d->where), c + 2);
                *c = 0;
            }
        }
        d->icon = d->cat == CAT_HOME ? ICON_HOME : d->cat == CAT_UNI ? ICON_UNI : ICON_STAR;
        d->color = d->cat == CAT_HOME ? COL_CARDINAL : d->cat == CAT_UNI ? RGB(60, 90, 160) : RGB(200, 150, 20);
    }
    return n;
}

int dest_fav_default(const Dest *d) { return d->cat == CAT_HOME || !strcmp(d->id, FAV_DEFAULT_ID); }
int dest_is_fav(const Dest *d) { return fav_get(d->id, dest_fav_default(d)); }

void dest_group(const Dest *d, int n, int order[GRP_COUNT][MAX_DESTS], int count[GRP_COUNT]) {
    int i, g;
    memset(count, 0, sizeof(int) * GRP_COUNT);
    for (i = 0; i < n && i < MAX_DESTS; i++) {
        g = d[i].cat == CAT_HOME ? GRP_HOME : d[i].cat == CAT_UNI ? GRP_UNI : GRP_OTHER;
        order[g][count[g]++] = i;
        if (dest_is_fav(&d[i])) order[GRP_FAV][count[GRP_FAV]++] = i;
    }
}
