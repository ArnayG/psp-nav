/* The travel picker's destination list (see picker.h). Kept apart from the drawing code so it can be
 * unit-tested and later fed from a destination API in src/travel/ without touching the picker UI. */
#include "picker.h"
#include "palette.h"
#include "../app.h"
#include <string.h>

static void copy(char *d, size_t n, const char *s) {
    if (!s) s = "";
    strncpy(d, s, n - 1);
    d[n - 1] = 0;
}

/* The only place the picker reads destinations from. It is built from the loaded manifest zones (the
 * public data plus the data/private overlay) and data/universities.json. */
int dest_list(Dest *out, int max) {
    int n = 0, i, k;
    for (i = 0; i < g_app.nzones && n < max; i++) {
        const ZoneInfo *z = &g_app.zones[i];
        Dest *d = &out[n];
        char *c;
        size_t l;
        int linked = 0;
        for (k = 0; k < g_app.nuni; k++) if (g_app.uni[k].zone == i) linked = 1;
        if (linked) continue;                       /* listed once, as its university */
        memset(d, 0, sizeof(*d));
        copy(d->name, sizeof(d->name), z->name);
        l = strlen(d->name);
        if (l > 7 && !strcmp(d->name + l - 7, " Campus")) d->name[l - 7] = 0;   /* "Stanford Campus" */
        copy(d->where, sizeof(d->where), z->where);
        c = strstr(d->name, ", ");
        if (c) {                                    /* "Springfield, IL": the state goes to `where` */
            if (!d->where[0]) copy(d->where, sizeof(d->where), c + 2);
            *c = 0;
        }
        copy(d->airport, sizeof(d->airport), z->airport);
        d->cat = app_zone_group(i);
        d->zone = i;
        d->icon = d->cat == CAT_HOME ? ICON_HOME : d->cat == CAT_UNI ? ICON_UNI : ICON_STAR;
        d->color = d->cat == CAT_HOME ? COL_CARDINAL : d->cat == CAT_UNI ? RGB(60, 90, 160) : RGB(200, 150, 20);
        app_zone_home(i, &d->lat, &d->lon);
        n++;
    }
    for (k = 0; k < g_app.nuni && n < max; k++) {
        const University *u = &g_app.uni[k];
        Dest *d = &out[n++];
        memset(d, 0, sizeof(*d));
        copy(d->name, sizeof(d->name), u->name);
        copy(d->where, sizeof(d->where), u->where);
        copy(d->airport, sizeof(d->airport), u->airport);
        copy(d->abbr, sizeof(d->abbr), u->abbr);
        d->cat = CAT_UNI;
        d->zone = u->zone;
        d->icon = ICON_UNI;
        d->color = u->color;
        d->color2 = u->color2;
        if (u->zone >= 0) app_zone_home(u->zone, &d->lat, &d->lon);
        else { d->lat = u->lat; d->lon = u->lon; }
    }
    return n;
}

