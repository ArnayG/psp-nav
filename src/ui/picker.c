/* START > Travel picker: destinations grouped in tabs (Homes / Universities / Campus), L/R switches the
 * group, a scrolling list with a highlight, distance from you on the right. See picker.h. */
#include "picker.h"
#include "ui.h"
#include "../app.h"
#include "../map2d/map.h"
#include "../travel/travel.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void copy(char *d, size_t n, const char *s) {
    if (!s) s = "";
    strncpy(d, s, n - 1);
    d[n - 1] = 0;
}

/* ------------------------------------------------------------------ picker state */
#define VIS 7
#define ROW_H 24
#define PW 344
#define PH (18 + 16 + 4 + VIS * ROW_H + 4 + 18)
static const char *const TAB_NAMES[CAT_COUNT] = {"Homes", "Universities", "Campus"};

static struct {
    int open;
    Dest d[MAX_DESTS];
    int nd;
    int order[CAT_COUNT][MAX_DESTS], count[CAT_COUNT];
    double dist[MAX_DESTS];
    int here;                 /* zone the reference point is in, -1 */
    double ref_lat, ref_lon;
    int have_ref;
    ListNav nav;
    char marker_name[48];
    double marker_lat, marker_lon;
} P;

static int g_sort_cat;
static int cmp_dest(const void *a, const void *b) {
    const Dest *x = &P.d[*(const int *)a], *y = &P.d[*(const int *)b];
    if (g_sort_cat == CAT_UNI) {                                          /* A-Z: 50+ schools */
        const char *p = x->name, *q = y->name;
        for (; *p && *q; p++, q++) {
            int a = tolower((unsigned char)*p), b = tolower((unsigned char)*q);
            if (a != b) return a - b;
        }
        return (unsigned char)*p - (unsigned char)*q;
    }
    return (*(const int *)a) - (*(const int *)b);                         /* manifest order */
}

void travel_pick_open(void) {
    int i, c;
    P.nd = dest_list(P.d, MAX_DESTS);
    P.have_ref = 1;
    if (g_app.fix.valid) { P.ref_lat = g_app.fix.lat; P.ref_lon = g_app.fix.lon; }
    else map_view_center(&P.ref_lat, &P.ref_lon);
    P.here = app_zone_at(P.ref_lat, P.ref_lon);
    memset(P.count, 0, sizeof(P.count));
    for (i = 0; i < P.nd; i++) {
        c = P.d[i].cat;
        if (c < 0 || c >= CAT_COUNT) c = CAT_OTHER;
        P.order[c][P.count[c]++] = i;
        P.dist[i] = geo_distance_m(P.ref_lat, P.ref_lon, P.d[i].lat, P.d[i].lon);
    }
    for (c = 0; c < CAT_COUNT; c++) { g_sort_cat = c; qsort(P.order[c], (size_t)P.count[c], sizeof(int), cmp_dest); }
    /* open on Homes when there are any, else Universities, else Campus; keep the last tab otherwise */
    if (!P.open) {
        if (P.count[P.nav.tab] == 0 || P.nav.tab < 0 || P.nav.tab >= CAT_COUNT) P.nav.tab = ui_first_tab(P.count, CAT_COUNT, 0);
        if (P.nav.sel >= P.count[P.nav.tab]) P.nav.sel = 0;
        ui_scroll_to(P.nav.sel, VIS, P.count[P.nav.tab], &P.nav.first);
    }
    P.open = 1;
}

int travel_pick_active(void) { return P.open; }

const char *travel_pick_marker(double *lat, double *lon) {
    if (lat) *lat = P.marker_lat;
    if (lon) *lon = P.marker_lon;
    return P.marker_name;
}

int travel_pick_update(const Input *in) {
    if (!P.open) return -1;
    ui_list_nav(&P.nav, in, P.count, CAT_COUNT, VIS, (float)g_app.dt);
    if (in->pressed & BTN_CROSS) {
        const Dest *d;
        if (P.count[P.nav.tab] == 0) return -1;
        d = &P.d[P.order[P.nav.tab][P.nav.sel]];
        P.open = 0;
        if (d->zone >= 0) return d->zone;
        copy(P.marker_name, sizeof(P.marker_name), d->name);
        P.marker_lat = d->lat;
        P.marker_lon = d->lon;
        return TRAVEL_PICK_MARKER;
    }
    if (in->pressed & (BTN_CIRCLE | BTN_START)) { P.open = 0; return -2; }
    return -1;
}

/* "2,140 mi" / "3,444 km" with a thousands separator; short forms below 10. */
static void fmt_far(double m, char *buf, int n) {
    double v = g_app.cfg.metric ? m / 1000.0 : m / 1609.344;
    const char *u = g_app.cfg.metric ? "km" : "mi";
    if (v < 0.1) { app_format_dist(m, buf, n); return; }
    if (v < 10) snprintf(buf, (size_t)n, "%.1f %s", v, u);
    else if (v < 1000) snprintf(buf, (size_t)n, "%d %s", (int)(v + 0.5), u);
    else snprintf(buf, (size_t)n, "%d,%03d %s", (int)(v + 0.5) / 1000, (int)(v + 0.5) % 1000, u);
}

static void draw_badge(float cx, float cy, const Dest *d) {
    ui_icon(cx, cy, d->icon, d->color, d->color2, 8);
}

void travel_pick_draw(void) {
    int x = (SCR_W - PW) / 2, y = (SCR_H - PH) / 2 + 4, i, tab = P.nav.tab, n;
    int ly = y + 18 + 16 + 4;
    char buf[64];
    if (!P.open) return;
    n = P.count[tab];
    d2_begin();
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, 110));
    d2_rect(x - 1, y - 1, PW + 2, PH + 2, RGBA(0, 0, 0, 60));      /* soft edge */
    d2_rect(x, y, PW, PH, COL_PANEL);
    d2_rect(x, y, PW, 18, COL_CARDINAL);
    d2_text(x + 8, y + 5, "Travel: fly to", COL_TEXT_LIGHT, 1);
    snprintf(buf, sizeof(buf), "%d place%s", P.nd, P.nd == 1 ? "" : "s");
    d2_text(x + PW - 8 - d2_text_width(buf, 1), y + 5, buf, RGB(240, 200, 200), 1);
    {
        int counts[CAT_COUNT];
        memcpy(counts, P.count, sizeof(counts));
        ui_tabs(x, y + 18, PW, TAB_NAMES, counts, CAT_COUNT, tab);
    }
    if (n == 0) {
        const char *msg = P.nd ? "Nothing in this group" : "No destinations: check data/manifest.json";
        d2_text_center(x + PW / 2, ly + VIS * ROW_H / 2 - 4, msg, COL_TEXT_DIM, 1);
    }
    for (i = 0; i < VIS && P.nav.first + i < n; i++) {
        int row = P.nav.first + i, iy = ly + i * ROW_H, di = P.order[tab][row], sel = row == P.nav.sel;
        const Dest *d = &P.d[di];
        char nm[48], sub[64], dist[24];
        int here = d->zone >= 0 && d->zone == P.here;
        if (sel) {
            d2_rect(x + 4, iy, PW - 14, ROW_H - 2, RGBA(140, 21, 21, 34));
            d2_rect(x + 4, iy, 3, ROW_H - 2, COL_CARDINAL);
        } else if (row & 1) d2_rect(x + 4, iy, PW - 14, ROW_H - 2, RGB(245, 241, 236));
        draw_badge(x + 20, iy + 11, d);
        if (here) snprintf(dist, sizeof(dist), "you're here");
        else fmt_far(P.dist[di], dist, sizeof(dist));
        ui_fit(nm, sizeof(nm), d->name, PW - 36 - 14 - d2_text_width(dist, 1) - 8);
        d2_text(x + 34, iy + 3, nm, sel ? COL_CARDINAL : COL_TEXT, 1);
        d2_text(x + PW - 14 - d2_text_width(dist, 1), iy + 3, dist, here ? COL_OK : (sel ? COL_CARDINAL : COL_TEXT_DIM), 1);
        if (d->where[0] && d->airport[0]) snprintf(sub, sizeof(sub), "%s - %s", d->where, d->airport);
        else snprintf(sub, sizeof(sub), "%s%s", d->where, d->airport);
        if (d->zone < 0) {   /* no 3D campus yet: the flight ends on the map */
            size_t l = strlen(sub);
            snprintf(sub + l, sizeof(sub) - l, "%smap only", l ? "  " : "");
        }
        ui_fit(buf, sizeof(buf), sub, PW - 36 - 14);
        d2_text(x + 34, iy + 13, buf, COL_TEXT_DIM, 1);
    }
    ui_scrollbar(x + PW - 7, ly, VIS * ROW_H - 2, P.nav.first, VIS, n);
    {
        int fy = y + PH - 16;
        d2_rect(x, fy - 3, PW, 1, RGB(226, 218, 210));
        snprintf(buf, sizeof(buf), GLYPH_CROSS " fly  " GLYPH_CIRCLE " cancel  L/R group");
        d2_text(x + 8, fy + 2, buf, COL_TEXT_DIM, 1);
        if (n > VIS) {
            snprintf(buf, sizeof(buf), "%d/%d", P.nav.sel + 1, n);
            d2_text(x + PW - 10 - d2_text_width(buf, 1), fy + 2, buf, COL_TEXT_DIM, 1);
        }
    }
    d2_flush();
}
