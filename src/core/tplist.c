/* Recent teleports (tplist.h). No drawing: unit-tested in tests/test_presence.c. */
#include "tplist.h"
#include "geo.h"
#include "json.h"
#include "../platform/plat.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void tpl_push(TpList *l, const char *name, double lat, double lon) {
    TpSpot t;
    int i, at = -1;
    for (i = 0; i < l->n && at < 0; i++)
        if (geo_distance_m(l->s[i].lat, l->s[i].lon, lat, lon) < TP_SAME_M) at = i;
    if (at < 0) at = l->n < TP_RECENT_MAX ? l->n++ : TP_RECENT_MAX - 1;   /* full: the oldest goes */
    memset(&t, 0, sizeof(t));
    snprintf(t.name, sizeof(t.name), "%s", name && name[0] ? name : "Spot");
    t.lat = lat;
    t.lon = lon;
    memmove(&l->s[1], &l->s[0], sizeof(TpSpot) * (size_t)at);   /* shift [0, at) down one, newest first */
    l->s[0] = t;
}

int tpl_load(TpList *l, const char *path) {
    char *text = plat_load_file(path, NULL);
    JDoc d;
    JNode *a;
    int i, n = 0;
    memset(l, 0, sizeof(*l));
    if (!text) return -1;
    if (json_parse(&d, text) != 0) { plat_free_aligned(text); return -1; }
    a = json_get(d.root, "recent");
    for (i = 0; a && a->type == J_ARR && json_at(a, i) && n < TP_RECENT_MAX; i++) {
        JNode *e = json_at(a, i);
        double la = json_num(json_get(e, "lat"), 1000), lo = json_num(json_get(e, "lon"), 1000);
        if (la < -90 || la > 90 || lo < -180 || lo > 180) continue;
        snprintf(l->s[n].name, sizeof(l->s[n].name), "%s", json_str(json_get(e, "name"), "Spot"));
        l->s[n].lat = la;
        l->s[n].lon = lo;
        n++;
    }
    l->n = n;
    json_free(&d);
    plat_free_aligned(text);
    return 0;
}

int tpl_save(const TpList *l, const char *path, const char *dir) {
    char b[1024];
    int len = 0, i;
    if (dir) plat_mkdir(dir);
    len += snprintf(b + len, sizeof(b) - (size_t)len, "{ \"format\": 1, \"recent\": [");
    for (i = 0; i < l->n; i++) {
        len += snprintf(b + len, sizeof(b) - (size_t)len, "%s\n  { \"name\": ", i ? "," : "");
        len = json_escape(b, (int)sizeof(b), len, l->s[i].name);
        len += snprintf(b + len, sizeof(b) - (size_t)len, ", \"lat\": %.7f, \"lon\": %.7f }", l->s[i].lat, l->s[i].lon);
    }
    len += snprintf(b + len, sizeof(b) - (size_t)len, "%s] }\n", l->n ? "\n" : " ");
    return len < (int)sizeof(b) ? plat_write_file(path, b, (size_t)len) : -1;
}
