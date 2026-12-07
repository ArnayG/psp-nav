/* START > Travel picker: destinations grouped in tabs (★ Favorites / Homes / Universities / Other), L/R switches
 * the group, SQUARE stars a place, a scrolling list with a highlight, distance from you on the right. See picker.h. */
#include "picker.h"
#include "ui.h"
#include "favorites.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../map2d/map.h"
#include "../travel/travel.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------------ picker state */
#define VIS 7
#define ROW_H 24
#define PW 376
#define PH (18 + 16 + 4 + VIS * ROW_H + 4 + 18)
static const char *const TAB_NAMES[GRP_COUNT] = {GLYPH_STAR " Favorites|" GLYPH_STAR, "Homes", "Universities|Unis", "Other"};

static struct {
    int open;
    Dest d[MAX_DESTS];
    int nd;
    int order[GRP_COUNT][MAX_DESTS], count[GRP_COUNT];
    int ntabs;                /* GRP_OTHER only while it has entries */
    double dist[MAX_DESTS];
    int here;                 /* zone the reference point is in, -1 */
    double ref_lat, ref_lon;
    int have_ref;
    ListNav nav;
} P;

static int name_cmp(const char *p, const char *q) {
    for (; *p && *q; p++, q++) {
        int a = tolower((unsigned char)*p), b = tolower((unsigned char)*q);
        if (a != b) return a - b;
    }
    return (unsigned char)*p - (unsigned char)*q;
}
static int dgroup(const Dest *d) { return d->cat == CAT_HOME ? GRP_HOME : d->cat == CAT_UNI ? GRP_UNI : GRP_OTHER; }
/* Homes, then universities A-Z (50+ schools), then other zones; homes/others keep manifest order. */
static int cmp_dest(const void *a, const void *b) {
    int ia = *(const int *)a, ib = *(const int *)b;
    const Dest *x = &P.d[ia], *y = &P.d[ib];
    int gx = dgroup(x), gy = dgroup(y);
    if (gx != gy) return gx - gy;
    if (gx == GRP_UNI) return name_cmp(x->name, y->name);
    return ia - ib;
}

/* (Re)build the groups after loading or after a favourite changed; keeps the tab and clamps the row. */
static void regroup(void) {
    int g;
    dest_group(P.d, P.nd, P.order, P.count);
    for (g = 0; g < GRP_COUNT; g++) qsort(P.order[g], (size_t)P.count[g], sizeof(int), cmp_dest);
    P.ntabs = P.count[GRP_OTHER] ? GRP_COUNT : GRP_OTHER;
    if (P.nav.tab < 0 || P.nav.tab >= P.ntabs) P.nav.tab = 0;
    if (P.nav.sel >= P.count[P.nav.tab]) P.nav.sel = P.count[P.nav.tab] ? P.count[P.nav.tab] - 1 : 0;
    ui_scroll_to(P.nav.sel, VIS, P.count[P.nav.tab], &P.nav.first);
}

void travel_pick_open(void) {
    int i;
    P.nd = dest_list(P.d, MAX_DESTS);
    P.have_ref = 1;
    if (g_app.fix.valid) { P.ref_lat = g_app.fix.lat; P.ref_lon = g_app.fix.lon; }
    else map_view_center(&P.ref_lat, &P.ref_lon);
    P.here = app_zone_at(P.ref_lat, P.ref_lon);
    for (i = 0; i < P.nd; i++) P.dist[i] = geo_distance_m(P.ref_lat, P.ref_lon, P.d[i].lat, P.d[i].lon);
    /* open on Favorites (else the first group with entries), at the top */
    P.nav.tab = 0;
    P.nav.sel = P.nav.first = 0;
    regroup();
    if (P.count[GRP_FAV] == 0) P.nav.tab = ui_first_tab(P.count, P.ntabs, GRP_HOME);
    P.open = 1;
}

int travel_pick_active(void) { return P.open; }

int travel_pick_update(const Input *in) {
    if (!P.open) return -1;
    ui_list_nav(&P.nav, in, P.count, P.ntabs, VIS, (float)g_app.dt);
    if ((in->pressed & BTN_SQUARE) && P.count[P.nav.tab] > 0) {   /* star / unstar the highlighted place */
        const Dest *d = &P.d[P.order[P.nav.tab][P.nav.sel]];
        int on = fav_toggle_save(d->id, dest_fav_default(d), d->name);
        snd_play(on ? SFX_UI_CONFIRM : SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        regroup();
        return -1;
    }
    if (in->pressed & BTN_CROSS) {
        const Dest *d;
        if (P.count[P.nav.tab] == 0) return -1;
        snd_play(SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
        d = &P.d[P.order[P.nav.tab][P.nav.sel]];
        P.open = 0;
        return d->index;
    }
    if (in->pressed & (BTN_CIRCLE | BTN_START)) { snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f); P.open = 0; return -2; }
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
    float k = ui_open_k(&P, P.open);   /* 120 ms open, 80 ms close */
    uint32_t acc;
    if (k <= 0.0f) return;
    n = P.count[tab];
    y += (int)((1.0f - k) * 10);
    ly = y + 18 + 16 + 4;
    d2_begin();
    acc = ui_accent();
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (int)(110 * k)));
    ui_panel(x, y, PW, PH, acc, UI_BAR_TOP | UI_SHADOW, (int)(255 * (0.4f + 0.6f * k)));
    snprintf(buf, sizeof(buf), "%d place%s", P.nd, P.nd == 1 ? "" : "s");
    ui_panel_title(x, y, PW, "Travel: fly to", buf, acc, 255);
    ui_tabs(x, y + 18, PW, TAB_NAMES, P.count, P.ntabs, tab);
    if (n == 0) {
        const char *msg = !P.nd ? "No destinations: check data/manifest.json"
                        : tab == GRP_FAV ? "No favorites yet" : "Nothing in this group";
        d2_text_center(x + PW / 2, ly + VIS * ROW_H / 2 - 8, msg, COL_TEXT_DIM, 1);
        if (P.nd && tab == GRP_FAV)
            d2_text_center(x + PW / 2, ly + VIS * ROW_H / 2 + 6, "L/R: pick a place, " GLYPH_SQUARE " stars it", COL_TEXT_DIM, 1);
    }
    for (i = 0; i < VIS && P.nav.first + i < n; i++) {
        int row = P.nav.first + i, iy = ly + i * ROW_H, di = P.order[tab][row], sel = row == P.nav.sel;
        const Dest *d = &P.d[di];
        char nm[48], sub[64], dist[24];
        int here = d->zone >= 0 && d->zone == P.here, fav = dest_is_fav(d);
        if (sel) ui_row_sel(x + 4, iy, PW - 14, ROW_H - 2, acc, 255);
        else if (row & 1) d2_rect(x + 4, iy, PW - 14, ROW_H - 2, RGB(245, 241, 236));
        draw_badge(x + 20, iy + 11, d);
        if (here) snprintf(dist, sizeof(dist), "you're here");
        else fmt_far(P.dist[di], dist, sizeof(dist));
        ui_fit(nm, sizeof(nm), d->name, PW - 36 - 14 - d2_text_width(dist, 1) - 8 - (fav ? 12 : 0));
        d2_text(x + 34, iy + 3, nm, sel ? acc : COL_TEXT, 1);
        if (fav) d2_text(x + 34 + d2_text_width(nm, 1) + 4, iy + 3, GLYPH_STAR, COL_FAV, 1);
        d2_text(x + PW - 14 - d2_text_width(dist, 1), iy + 3, dist, here ? COL_OK : (sel ? acc : COL_TEXT_DIM), 1);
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
        d2_rect(x + 6, fy - 3, PW - 12, 1, RGB(226, 214, 204));
        snprintf(buf, sizeof(buf), GLYPH_CROSS " fly  " GLYPH_SQUARE " " GLYPH_STAR " favorite  " GLYPH_CIRCLE " back  L/R tabs");
        d2_text(x + 8, fy + 2, buf, COL_TEXT_DIM, 1);
        if (n > VIS) {
            snprintf(buf, sizeof(buf), "%d/%d", P.nav.sel + 1, n);
            d2_text(x + PW - 10 - d2_text_width(buf, 1), fy + 2, buf, COL_TEXT_DIM, 1);
        }
    }
    d2_flush();
}
