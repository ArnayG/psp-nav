/* 2D map mode: north-up vector map with fractional zoom, GPS dot, landmarks, go-to target, TP prompt. */
#include "map.h"
#include "tilecache.h"
#include "../app.h"
#include "../core/mat.h"
#include "../ui/ui.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __PSP__
#define TILE_BUDGET (7u * 1024 * 1024)
#define LOADS_PER_FRAME 3
#define MAX_VIEW_ZOOM 18.5f   /* keep overzoomed tiles inside the GE's +-2048 px guard band */
#else
#define TILE_BUDGET (8u * 1024 * 1024)
#define LOADS_PER_FRAME 8
#define MAX_VIEW_ZOOM 19.0f
#endif
#define TP_HOLD_S 0.7f
#define MAP_CY (SCR_H / 2 + 7)

typedef struct {
    Pak paks[MAX_REGIONS];
    int pak_ok[MAX_REGIONS];
    TileCache cache;
    double cx, cy;            /* view centre, Web Mercator at z0 (0..1) */
    float zoom;
    int follow;
    int list_open;
    ListNav nav;                          /* landmark list: tab = CAT_*, sel/first within the tab */
    int order[CAT_COUNT][MAX_LANDMARKS], count[CAT_COUNT];
    int tri_down; float tri_time; int tri_consumed;
    int tp_zone;
    Menu menu;
    double scale;             /* px per world unit */
} MapState;

static MapState M;

static void world_of(double lat, double lon, double *wx, double *wy) { geo_to_tile(lat, lon, 0, wx, wy); }
static void to_screen(double wx, double wy, float *sx, float *sy) {
    *sx = (float)((wx - M.cx) * M.scale + SCR_W / 2);
    *sy = (float)((wy - M.cy) * M.scale + MAP_CY);
}
static void ll_screen(double lat, double lon, float *sx, float *sy) {
    double wx, wy;
    world_of(lat, lon, &wx, &wy);
    to_screen(wx, wy, sx, sy);
}

static float zmin(void) {
    float z = 30;
    int i;
    for (i = 0; i < g_app.nregions; i++) if (g_app.regions[i].min_zoom < z) z = g_app.regions[i].min_zoom;
    return g_app.nregions ? z : 3;
}
static float zmax(void) {
    float z = 0;
    int i;
    for (i = 0; i < g_app.nregions; i++) if (g_app.regions[i].max_zoom > z) z = g_app.regions[i].max_zoom;
    if (!g_app.nregions) z = 19;
    return z > MAX_VIEW_ZOOM ? MAX_VIEW_ZOOM : z;
}

int map_init(void) {
    int i;
    double lat = 37.4419, lon = -122.1430;
    memset(&M, 0, sizeof(M));
    tc_init(&M.cache, TILE_BUDGET, LOADS_PER_FRAME);
    for (i = 0; i < g_app.nregions; i++) {
        RegionInfo *r = &g_app.regions[i];
        char rel[256];
        snprintf(rel, sizeof(rel), "%s%s", r->dir, r->pak);
        if (pak_open(&M.paks[i], app_path(rel), PAK_KIND_TILES) == 0) M.pak_ok[i] = 1;
        else if (!g_app.error[0]) snprintf(g_app.error, sizeof(g_app.error), "%s", M.paks[i].error);
    }
    if (g_app.nregions) {   /* start over the region holding the GPS fix, else the first one */
        int ri = g_app.fix.valid ? app_region_near(g_app.fix.lat, g_app.fix.lon) : 0;
        const RegionInfo *r = &g_app.regions[ri < 0 ? 0 : ri];
        lat = (r->bbox[1] + r->bbox[3]) / 2;
        lon = (r->bbox[0] + r->bbox[2]) / 2;
    }
    M.zoom = g_app.cfg.start_zoom;
    M.follow = 1;
    M.tp_zone = -1;
    world_of(lat, lon, &M.cx, &M.cy);
    M.menu.title = "PSP Nav";
    return 0;
}

void map_shutdown(void) {
    int i;
    tc_clear(&M.cache);
    for (i = 0; i < MAX_REGIONS; i++) if (M.pak_ok[i]) pak_close(&M.paks[i]);
}

void map_set_view(double lat, double lon, float zoom) {
    if (lat < 900) world_of(lat, lon, &M.cx, &M.cy);
    if (zoom > 0) M.zoom = zoom;
}
void map_follow(int on) { M.follow = on; }
void map_view_center(double *lat, double *lon) { geo_from_tile(M.cx, M.cy, 0, lat, lon); }
int map_view_region(void) {
    double la, lo;
    map_view_center(&la, &lo);
    return app_region_near(la, lo);
}
int map_tp_zone(void) { return M.tp_zone; }

/* ---- landmark list ---- */
static double ref_lat(void) { double la, lo; if (g_app.fix.valid) return g_app.fix.lat; geo_from_tile(M.cx, M.cy, 0, &la, &lo); return la; }
static double ref_lon(void) { double la, lo; if (g_app.fix.valid) return g_app.fix.lon; geo_from_tile(M.cx, M.cy, 0, &la, &lo); return lo; }

/* Landmark list rows per group (Homes / Universities / Landmarks), each sorted by distance. Row 0 of
 * every tab is "Clear go-to target" while a target is set. */
#define LIST_VIS 8
#define LIST_ROW_H 24
static int list_rows(int tab) { return M.count[tab] ? M.count[tab] + (g_app.target >= 0) : 0; }
static int list_counts(int *c) { int t; for (t = 0; t < CAT_COUNT; t++) c[t] = list_rows(t); return CAT_COUNT; }

static void sort_list(void) {
    int i, j, t;
    double la = ref_lat(), lo = ref_lon();
    static double dist[MAX_LANDMARKS];
    memset(M.count, 0, sizeof(M.count));
    for (i = 0; i < g_app.nlm; i++) {
        t = app_lm_group(&g_app.lm[i]);
        dist[i] = geo_distance_m(la, lo, g_app.lm[i].lat, g_app.lm[i].lon);
        M.order[t][M.count[t]++] = i;
    }
    for (t = 0; t < CAT_COUNT; t++)
        for (i = 1; i < M.count[t]; i++) {   /* insertion sort by distance */
            int k = M.order[t][i];
            for (j = i - 1; j >= 0 && dist[M.order[t][j]] > dist[k]; j--) M.order[t][j + 1] = M.order[t][j];
            M.order[t][j + 1] = k;
        }
}

static void open_list(void) {
    int c[CAT_COUNT], t, best = -1;
    double bd = 1e30, la = ref_lat(), lo = ref_lon();
    sort_list();
    list_counts(c);
    /* open on the group of the nearest landmark (Landmarks around campus, Homes at home ...) */
    for (t = 0; t < CAT_COUNT; t++)
        if (M.count[t]) {
            const Landmark *l = &g_app.lm[M.order[t][0]];
            double d = geo_distance_m(la, lo, l->lat, l->lon);
            if (d < bd) { bd = d; best = t; }
        }
    M.nav.tab = best >= 0 ? best : ui_first_tab(c, CAT_COUNT, CAT_OTHER);
    M.nav.sel = M.nav.first = 0;
    M.list_open = 1;
}

/* Holding TRIANGLE outside every zone: say where TP works and how far away it is. */
static void tp_hint(void) {
    double la = ref_lat(), lo = ref_lon(), best = -1;
    char dist[24], msg[128];
    int zi, k;
    int bz = -1;
    if (g_app.nzones == 0) { app_toast("No 3D zone in data/manifest.json"); return; }
    for (zi = 0; zi < g_app.nzones; zi++) {   /* distance to the nearest polygon edge, in zone metres */
        const ZoneInfo *z = &g_app.zones[zi];
        float px, pz;
        if (geo_distance_m(la, lo, z->origin_lat, z->origin_lon) > 100000) continue;   /* other side of the country */
        geo_zone_fwd(&z->geo, la, lo, &px, &pz);
        for (k = 0; k < z->npoly; k++) {
            int j = (k + 1) % z->npoly;
            float ax, az, bx, bz, ex, ez, l2, t, dx, dz;
            double d;
            geo_zone_fwd(&z->geo, z->poly[2 * k], z->poly[2 * k + 1], &ax, &az);
            geo_zone_fwd(&z->geo, z->poly[2 * j], z->poly[2 * j + 1], &bx, &bz);
            ex = bx - ax; ez = bz - az; l2 = ex * ex + ez * ez;
            t = l2 > 0 ? ((px - ax) * ex + (pz - az) * ez) / l2 : 0;
            t = t < 0 ? 0 : t > 1 ? 1 : t;
            dx = px - (ax + ex * t); dz = pz - (az + ez * t);
            d = sqrt((double)dx * dx + (double)dz * dz);
            if (best < 0 || d < best) { best = d; bz = zi; }
        }
    }
    if (bz < 0) {
        app_toast("No 3D zone near here - START > Travel flies you to one");
        g_app.toast_until = g_app.now + 4.0;
        return;
    }
    app_format_dist(best, dist, sizeof(dist));
    snprintf(msg, sizeof(msg), "TP works in %s. You're %s away (START > Travel, or GPS source: Manual)",
             g_app.zones[bz].name, dist);
    app_toast(msg);
    g_app.toast_until = g_app.now + 5.0;
}

static void drop_pin(void) {
    Landmark *l;
    int n = 1, i;
    char name[48];
    if (!g_app.fix.valid) { app_toast("No GPS fix - can't drop a pin"); return; }
    if (!g_app.fix_fresh) { app_toast("GPS signal lost - can't drop a pin"); return; }
    if (g_app.nlm >= MAX_LANDMARKS) { app_toast("Landmark list is full"); return; }
    for (;;) {   /* first unused "Pin N" */
        int used = 0;
        snprintf(name, sizeof(name), "Pin %d", n);
        for (i = 0; i < g_app.nlm; i++) if (!strcmp(g_app.lm[i].name, name)) used = 1;
        if (!used) break;
        n++;
    }
    l = &g_app.lm[g_app.nlm++];
    memset(l, 0, sizeof(*l));
    snprintf(l->name, sizeof(l->name), "%s", name);
    snprintf(l->category, sizeof(l->category), "pin");
    l->lat = g_app.fix.lat;
    l->lon = g_app.fix.lon;
    l->icon = ICON_PIN;
    l->color = RGB(200, 40, 40);
    l->show3d = 1;
    if (app_save_landmarks() == 0) {
        char msg[80];
        snprintf(msg, sizeof(msg), "Dropped %s (saved)", name);
        app_toast(msg);
    } else app_toast("Pin added, but landmarks.json not saved");
}

static void update_menu_items(void) {
    M.menu.n = 5;
    snprintf(M.menu.items[0], sizeof(M.menu.items[0]), "Resume");
    snprintf(M.menu.items[1], sizeof(M.menu.items[1]), "Travel...");
    snprintf(M.menu.items[2], sizeof(M.menu.items[2]), "GPS source: %s", gps_backend_label(gps_backend()));
    snprintf(M.menu.items[3], sizeof(M.menu.items[3]), "Units: %s", g_app.cfg.metric ? "metric" : "imperial");
    snprintf(M.menu.items[4], sizeof(M.menu.items[4]), "Quit");
}

static int g_had_fix;
static void do_follow(double dt) {
    if (M.follow && g_app.fix.valid) {
        double wx, wy, k = g_had_fix ? 1.0 - exp(-8.0 * dt) : 1.0;   /* snap on the first fix */
        world_of(g_app.fix.lat, g_app.fix.lon, &wx, &wy);
        M.cx += (wx - M.cx) * k;
        M.cy += (wy - M.cy) * k;
    }
    g_had_fix = g_app.fix.valid;
}

int map_update(const Input *in, double dt) {
    float pan = 260.0f * (float)dt;
    int zone;
    double ozoom = M.zoom;

    if (M.menu.open) {
        int r = menu_update(&M.menu, in);
        if (r == 0) M.menu.open = 0;
        else if (r == 1) { M.menu.open = 0; return MAP_TRAVEL; }
        else if (r == 2) {
            int b = (gps_backend() + 1) % GPS_BACKEND_COUNT;
            app_switch_gps(b);
            update_menu_items();
        } else if (r == 3) {
            g_app.cfg.metric = !g_app.cfg.metric;
            config_save_value(g_app.config_path, "ui", "units", g_app.cfg.metric ? "metric" : "imperial");
            update_menu_items();
        } else if (r == 4) return MAP_QUIT;
        do_follow(dt);
        return MAP_NONE;
    }
    if (in->pressed & BTN_START) { update_menu_items(); menu_open(&M.menu); M.tri_down = 0; return MAP_NONE; }

    /* TP / list on triangle */
    zone = g_app.fix.valid && g_app.fix_fresh ? app_zone_at(g_app.fix.lat, g_app.fix.lon) : -1;   /* no TP on a stale fix */
    M.tp_zone = zone;
    if (M.list_open) {
        int c[CAT_COUNT], off = g_app.target >= 0;   /* row 0 = clear target while one is set */
        list_counts(c);
        ui_list_nav(&M.nav, in, c, CAT_COUNT, LIST_VIS, (float)dt);
        if ((in->pressed & BTN_CROSS) && c[M.nav.tab] > 0) {
            if (off && M.nav.sel == 0) { g_app.target = -1; app_toast("Go-to cleared"); }
            else {
                int li = M.order[M.nav.tab][M.nav.sel - off];
                g_app.target = li;
                if (!M.follow || !g_app.fix.valid) world_of(g_app.lm[li].lat, g_app.lm[li].lon, &M.cx, &M.cy), M.follow = 0;
            }
            M.list_open = 0;
        }
        if (in->pressed & (BTN_CIRCLE | BTN_TRIANGLE)) M.list_open = 0;
        M.tri_down = 0;
        do_follow(dt);
        return MAP_NONE;
    }
    if (in->pressed & BTN_TRIANGLE) { M.tri_down = 1; M.tri_time = 0; }
    if (M.tri_down) {
        if (in->held & BTN_TRIANGLE) {
            M.tri_time += (float)dt;
            if (zone >= 0 && M.tri_time >= TP_HOLD_S) { M.tri_down = 0; return MAP_TP; }
            if (zone < 0 && M.tri_time >= TP_HOLD_S) { M.tri_down = 0; tp_hint(); }   /* outside every zone */
        } else {
            M.tri_down = 0;
            if (M.tri_time < TP_HOLD_S) open_list();
        }
    }

    if (in->pressed & BTN_SQUARE) drop_pin();
    if (in->pressed & BTN_CROSS) {
        M.follow = 1;
        if (!g_app.fix.valid) app_toast("Waiting for GPS fix");
    }
    if (in->held & BTN_L) M.zoom -= 1.6f * (float)dt;
    if (in->held & BTN_R) M.zoom += 1.6f * (float)dt;
    if (M.zoom < zmin()) M.zoom = zmin();
    if (M.zoom > zmax()) M.zoom = zmax();
    (void)ozoom;
    M.scale = 256.0 * pow(2.0, M.zoom);
    if (in->ax != 0 || in->ay != 0) {
        M.follow = 0;
        M.cx += in->ax * pan / M.scale;
        M.cy += in->ay * pan / M.scale;
    }
    do_follow(dt);
    if (M.cx < 0) M.cx = 0;
    if (M.cx > 1) M.cx = 1;
    if (M.cy < 0) M.cy = 0;
    if (M.cy > 1) M.cy = 1;

    /* arrival */
    if (g_app.target >= 0 && g_app.fix.valid &&
        geo_distance_m(g_app.fix.lat, g_app.fix.lon, g_app.lm[g_app.target].lat, g_app.lm[g_app.target].lon) < 12) {
        char msg[80];
        snprintf(msg, sizeof(msg), "Arrived at %s", g_app.lm[g_app.target].name);
        app_toast(msg);
        g_app.target = -1;
    }
    return MAP_NONE;
}

/* ---- drawing ---- */
static int data_zoom_for(const RegionInfo *r, float zoom) {
    int i, dz = r->data_zooms[0];
    for (i = 0; i < r->ndz; i++) if (r->data_zooms[i] <= zoom + 0.001f && r->data_zooms[i] > dz) dz = r->data_zooms[i];
    for (i = 0; i < r->ndz; i++) if (r->data_zooms[i] < dz && zoom < dz) dz = r->data_zooms[i];
    return dz;
}

typedef struct { TileMesh *m; float sx, sy, px; } Visible;
#define MAXVIS 96
static Visible g_vis[MAXVIS];
static int g_nvis;

static void tile_model(float sx, float sy, float px) {
    float m[16];
    mat_translate_scale(m, sx, sy, 0, px / VT_EXTENT, px / VT_EXTENT, 1);
    r_set_model(m);
}

static void collect_tiles(void) {
    int ri;
    g_nvis = 0;
    for (ri = 0; ri < g_app.nregions; ri++) {
        const RegionInfo *r = &g_app.regions[ri];
        int dz, x0, x1, y0, y1, x, y, n;
        double tpx, wx0, wy0, wx1, wy1;
        if (!M.pak_ok[ri]) continue;
        dz = data_zoom_for(r, M.zoom);
        n = 1 << dz;
        tpx = M.scale / n;
        wx0 = M.cx - (SCR_W / 2) / M.scale; wx1 = M.cx + (SCR_W / 2) / M.scale;
        wy0 = M.cy - MAP_CY / M.scale; wy1 = M.cy + (SCR_H - MAP_CY) / M.scale;
        x0 = (int)floor(wx0 * n); x1 = (int)floor(wx1 * n);
        y0 = (int)floor(wy0 * n); y1 = (int)floor(wy1 * n);
        {   /* only tiles inside the region's bbox exist: clip the search to it (and to the world) */
            double bx0, by0, bx1, by1;
            geo_to_tile(r->bbox[3], r->bbox[0], dz, &bx0, &by0);
            geo_to_tile(r->bbox[1], r->bbox[2], dz, &bx1, &by1);
            if (x0 < (int)floor(bx0)) x0 = (int)floor(bx0);
            if (x1 > (int)floor(bx1)) x1 = (int)floor(bx1);
            if (y0 < (int)floor(by0)) y0 = (int)floor(by0);
            if (y1 > (int)floor(by1)) y1 = (int)floor(by1);
            if (x0 < 0) x0 = 0;
            if (y0 < 0) y0 = 0;
            if (x1 > n - 1) x1 = n - 1;
            if (y1 > n - 1) y1 = n - 1;
            if (x1 - x0 > 24 || y1 - y0 > 24) continue;   /* far zoomed out vs the data zoom: skip, never scan */
        }
        for (y = y0; y <= y1; y++)
            for (x = x0; x <= x1; x++) {
                int absent;
                float sx, sy;
                TileMesh *m = tc_get(&M.cache, &M.paks[ri], ri, dz, x, y, &absent);
                to_screen((double)x / n, (double)y / n, &sx, &sy);
                if (!m && !absent) {
                    /* not loaded yet: fall back to a cached ancestor at a lower data zoom */
                    int i;
                    for (i = r->ndz - 1; i >= 0 && !m; i--) {
                        int pz = r->data_zooms[i], sh = dz - pz;
                        if (pz >= dz) continue;
                        m = tc_peek(&M.cache, ri, pz, x >> sh, y >> sh);
                        if (m) {
                            int k, dup = 0;
                            for (k = 0; k < g_nvis; k++) if (g_vis[k].m == m) dup = 1;
                            if (dup) { m = NULL; break; }
                            m->last_used = M.cache.frame;
                            to_screen((double)(x >> sh) / (1 << pz), (double)(y >> sh) / (1 << pz), &sx, &sy);
                            if (g_nvis < MAXVIS) {   /* ancestors first so real tiles draw over them */
                                memmove(&g_vis[1], &g_vis[0], g_nvis * sizeof(Visible));
                                g_vis[0].m = m; g_vis[0].sx = sx; g_vis[0].sy = sy;
                                g_vis[0].px = (float)(M.scale / (1 << pz));
                                g_nvis++;
                            }
                            m = NULL;
                        }
                    }
                    continue;
                }
                if (m && g_nvis < MAXVIS) {
                    g_vis[g_nvis].m = m; g_vis[g_nvis].sx = sx; g_vis[g_nvis].sy = sy; g_vis[g_nvis].px = (float)tpx;
                    g_nvis++;
                }
            }
    }
}


/* label placement with collision avoidance */
#define MAXRECT 160
typedef struct { float x0, y0, x1, y1; } Rect;
static Rect g_rects[MAXRECT];
static int g_nrects;

static int place_rect(float x0, float y0, float x1, float y1) {
    int i;
    if (x0 < 2 || y0 < 16 || x1 > SCR_W - 2 || y1 > SCR_H - 12) return 0;
    for (i = 0; i < g_nrects; i++)
        if (x0 < g_rects[i].x1 && x1 > g_rects[i].x0 && y0 < g_rects[i].y1 && y1 > g_rects[i].y0) return 0;
    if (g_nrects < MAXRECT) {
        g_rects[g_nrects].x0 = x0; g_rects[g_nrects].y0 = y0; g_rects[g_nrects].x1 = x1; g_rects[g_nrects].y1 = y1;
        g_nrects++;
    }
    return 1;
}

static void ascii_name(char *dst, int n, const char *src, int maxch) {
    /* keep it short: labels longer than maxch chars are cut */
    int i = 0;
    while (*src && i < n - 1 && i < maxch) dst[i++] = *src++;
    dst[i] = 0;
}

typedef struct { float x, y; int prio; uint32_t col; const char *name; } LabelCand;
#define MAXCAND 400
static LabelCand g_cand[MAXCAND];

static int cand_cmp(const void *a, const void *b) {
    return ((const LabelCand *)a)->prio - ((const LabelCand *)b)->prio;
}

static void draw_labels(void) {
    int i, j, nc = 0, nplaced = 0;
    static int placed[MAXRECT];
    for (i = 0; i < g_nvis; i++) {
        TileMesh *m = g_vis[i].m;
        float k = g_vis[i].px / VT_EXTENT;
        if (m->z < data_zoom_for(&g_app.regions[m->region], M.zoom)) continue;   /* skip fallback ancestors */
        for (j = 0; j < m->nlabels && nc < MAXCAND; j++) {
            TileLabel *l = &m->labels[j];
            if (M.zoom < l->min_zoom) continue;
            g_cand[nc].x = g_vis[i].sx + l->x * k;
            g_cand[nc].y = g_vis[i].sy + l->y * k;
            g_cand[nc].prio = l->prio;
            g_cand[nc].col = l->kind == VT_LAYER_WATERWAY ? COL_LABEL_WATER : COL_LABEL;
            g_cand[nc].name = l->name;
            nc++;
        }
    }
    qsort(g_cand, nc, sizeof(LabelCand), cand_cmp);
    for (i = 0; i < nc; i++) {
        char buf[28];
        float w, x0, y0;
        int dup = 0;
        ascii_name(buf, sizeof(buf), g_cand[i].name, 24);
        for (j = 0; j < nplaced; j++) {   /* same name already placed nearby (road spanning tiles): skip */
            const LabelCand *q = &g_cand[placed[j]];
            if (fabsf(q->x - g_cand[i].x) < 220 && fabsf(q->y - g_cand[i].y) < 140 && !strcmp(q->name, g_cand[i].name)) { dup = 1; break; }
        }
        if (dup) continue;
        w = (float)d2_text_width(buf, 1);
        {   /* try centred, then above, then below the anchor */
            static const float dy[3] = {-4, -16, 8};
            int t, ok = 0;
            x0 = g_cand[i].x - w / 2;
            for (t = 0; t < 3 && !ok; t++) {
                y0 = g_cand[i].y + dy[t];
                ok = place_rect(x0 - 2, y0 - 2, x0 + w + 2, y0 + 10);
            }
            if (!ok) continue;
        }
        if (nplaced < MAXRECT) placed[nplaced++] = i;
        if (g_cand[i].prio <= 1) d2_text_halo(x0, y0, buf, COL_CARDINAL, COL_LABEL_HALO, 1);
        else d2_text_halo(x0, y0, buf, g_cand[i].col, COL_LABEL_HALO, 1);
    }
}

static void draw_zone_outlines(void) {
    int i, k;
    if (M.zoom < 12.5f) return;
    for (i = 0; i < g_app.nzones; i++) {
        const ZoneInfo *z = &g_app.zones[i];
        for (k = 0; k < z->npoly; k++) {
            int k2 = (k + 1) % z->npoly;
            float x0, y0, x1, y1;
            ll_screen(z->poly[2 * k], z->poly[2 * k + 1], &x0, &y0);
            ll_screen(z->poly[2 * k2], z->poly[2 * k2 + 1], &x1, &y1);
            d2_line(x0, y0, x1, y1, 2, RGBA(140, 21, 21, 110));
        }
    }
}

static void draw_gps(void) {
    float sx, sy, mpp, r;
    if (!g_app.fix.valid) return;
    ll_screen(g_app.fix.lat, g_app.fix.lon, &sx, &sy);
    mpp = (float)(40075016.686 * cos(g_app.fix.lat * GEO_PI / 180.0) / M.scale);
    r = g_app.fix.acc_m / mpp;
    if (r > 6 && r < 400) d2_circle(sx, sy, r, COL_GPS_HALO);
    if (g_app.fix.have_heading) {
        float a = g_app.fix.heading_deg * 3.14159265f / 180.0f, half = 0.45f, len = 34;
        int i;
        for (i = 0; i < 6; i++) {
            float a0 = a - half + i * (2 * half / 6), a1 = a0 + 2 * half / 6;
            float xy[6] = {sx, sy, sx + sinf(a0) * len, sy - cosf(a0) * len, sx + sinf(a1) * len, sy - cosf(a1) * len};
            uint32_t c3[3] = {COL_GPS_CONE, RGBA(30, 120, 230, 0), RGBA(30, 120, 230, 0)};
            d2_tri3(xy, c3);
        }
    }
    d2_circle(sx, sy, 7, RGB(255, 255, 255));
    d2_circle(sx, sy, 5, g_app.fix_fresh ? COL_GPS_DOT : RGB(150, 150, 150));   /* grey = last known position */
}

static void draw_target_line(void) {
    const Landmark *t;
    float x0, y0, x1, y1, dx, dy, len, s;
    if (g_app.target < 0) return;
    t = &g_app.lm[g_app.target];
    if (g_app.fix.valid) ll_screen(g_app.fix.lat, g_app.fix.lon, &x0, &y0);
    else { x0 = SCR_W / 2; y0 = MAP_CY; }
    ll_screen(t->lat, t->lon, &x1, &y1);
    dx = x1 - x0; dy = y1 - y0;
    len = sqrtf(dx * dx + dy * dy);
    if (len < 1) return;
    if (len > 3000) { dx *= 3000 / len; dy *= 3000 / len; len = 3000; }
    for (s = 0; s < len; s += 14) {   /* dashed */
        float e = s + 8 > len ? len : s + 8;
        d2_line(x0 + dx * s / len, y0 + dy * s / len, x0 + dx * e / len, y0 + dy * e / len, 3, RGBA(140, 21, 21, 200));
    }
}

static void draw_landmarks(void) {
    int i;
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        float sx, sy, s = M.zoom >= 15 ? 7 : 5;
        ll_screen(l->lat, l->lon, &sx, &sy);
        if (sx < -20 || sy < -20 || sx > SCR_W + 20 || sy > SCR_H + 20) continue;
        if (i == g_app.target) d2_ring(sx, sy, s + 3, s + 5, 1, COL_CARDINAL);
        ui_icon(sx, sy, l->icon, l->color, l->color2, s);
        place_rect(sx - s - 2, sy - s - 2, sx + s + 2, sy + s + 2);
    }
    if (M.zoom >= 14)
        for (i = 0; i < g_app.nlm; i++) {
            const Landmark *l = &g_app.lm[i];
            char buf[28];
            float sx, sy, w;
            ll_screen(l->lat, l->lon, &sx, &sy);
            ascii_name(buf, sizeof(buf), l->name, 24);
            w = (float)d2_text_width(buf, 1);
            if (place_rect(sx + 10, sy - 5, sx + 12 + w, sy + 5)) d2_text_halo(sx + 11, sy - 4, buf, COL_CARDINAL, COL_LABEL_HALO, 1);
            else if (place_rect(sx - 12 - w, sy - 5, sx - 10, sy + 5)) d2_text_halo(sx - 11 - w, sy - 4, buf, COL_CARDINAL, COL_LABEL_HALO, 1);
        }
}

static void draw_scale_bar(void) {
    static const float nice_m[] = {5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000};
    static const float nice_ft[] = {10, 20, 50, 100, 200, 500, 1000, 2640, 5280, 10560, 26400, 52800};
    double la, lo, mpp;
    float px = 0, v = 0;
    int i;
    char buf[24];
    geo_from_tile(M.cx, M.cy, 0, &la, &lo);
    mpp = 40075016.686 * cos(la * GEO_PI / 180.0) / M.scale;
    for (i = 0; i < 12; i++) {
        float m = g_app.cfg.metric ? nice_m[i] : nice_ft[i] * 0.3048f;
        if (m / mpp > 90) break;
        px = (float)(m / mpp);
        v = g_app.cfg.metric ? nice_m[i] : nice_ft[i];
    }
    if (px <= 0) return;
    if (g_app.cfg.metric) { if (v >= 1000) snprintf(buf, sizeof(buf), "%g km", v / 1000); else snprintf(buf, sizeof(buf), "%g m", v); }
    else { if (v >= 2640) snprintf(buf, sizeof(buf), "%g mi", v / 5280); else snprintf(buf, sizeof(buf), "%g ft", v); }
    d2_rect(4, SCR_H - 22, px + 8, 18, RGBA(255, 255, 255, 170));
    d2_rect(8, SCR_H - 9, px, 2, COL_TEXT);
    d2_rect(8, SCR_H - 13, 2, 6, COL_TEXT);
    d2_rect(8 + px - 2, SCR_H - 13, 2, 6, COL_TEXT);
    d2_text(10, SCR_H - 20, buf, COL_TEXT, 1);
}

static void draw_list(void) {
    static const char *const tabs[CAT_COUNT] = {"Homes", "Universities", "Landmarks"};
    int c[CAT_COUNT], i, x = SCR_W - 286, y = 17, w = 282, tab = M.nav.tab, off = g_app.target >= 0, n;
    int ly = y + 18 + 16 + 2, h = 18 + 16 + 2 + LIST_VIS * LIST_ROW_H + 18;
    double la = ref_lat(), lo = ref_lon();
    char buf[64];
    list_counts(c);
    n = c[tab];
    d2_rect(x - 1, y - 1, w + 2, h + 2, RGBA(0, 0, 0, 50));
    d2_rect(x, y, w, h, COL_PANEL);
    d2_rect(x, y, w, 18, COL_CARDINAL);
    d2_text(x + 8, y + 5, "Landmarks", COL_TEXT_LIGHT, 1);
    d2_text(x + w - 8 - d2_text_width(g_app.fix.valid ? "from GPS" : "from map", 1), y + 5,
            g_app.fix.valid ? "from GPS" : "from map", RGB(240, 200, 200), 1);
    {
        int shown[CAT_COUNT], t;
        for (t = 0; t < CAT_COUNT; t++) shown[t] = M.count[t];
        ui_tabs(x, y + 18, w, tabs, shown, CAT_COUNT, tab);
    }
    if (n == 0) d2_text_center(x + w / 2, ly + LIST_VIS * LIST_ROW_H / 2 - 4, "Nothing here yet", COL_TEXT_DIM, 1);
    for (i = 0; i < LIST_VIS && M.nav.first + i < n; i++) {
        int row = M.nav.first + i, iy = ly + i * LIST_ROW_H, sel = row == M.nav.sel;
        uint32_t tc = sel ? COL_CARDINAL : COL_TEXT;
        if (sel) { d2_rect(x + 4, iy, w - 14, LIST_ROW_H - 2, RGBA(140, 21, 21, 34)); d2_rect(x + 4, iy, 3, LIST_ROW_H - 2, COL_CARDINAL); }
        else if (row & 1) d2_rect(x + 4, iy, w - 14, LIST_ROW_H - 2, RGB(245, 241, 236));
        if (off && row == 0) {
            d2_text(x + 30, iy + 8, "Clear go-to target", tc, 1);
            d2_text(x + 13, iy + 8, GLYPH_CROSS, COL_TEXT_DIM, 1);
        } else {
            int li = M.order[tab][row - off];
            const Landmark *l = &g_app.lm[li];
            char nm[48], dist[16];
            const char *sub = l->where[0] ? l->where : l->note[0] ? l->note : l->category;
            ui_icon(x + 17, iy + 11, l->icon, l->color, l->color2, 7);
            app_format_dist(geo_distance_m(la, lo, l->lat, l->lon), dist, sizeof(dist));
            ui_fit(nm, sizeof(nm), l->name, w - 30 - 12 - d2_text_width(dist, 1) - 8 - (li == g_app.target ? 12 : 0));
            d2_text(x + 30, iy + 3, nm, tc, 1);
            d2_text(x + w - 12 - d2_text_width(dist, 1), iy + 3, dist, sel ? COL_CARDINAL : COL_TEXT_DIM, 1);
            if (li == g_app.target) d2_text(x + 30 + d2_text_width(nm, 1) + 4, iy + 3, GLYPH_ARROW_UP, COL_CARDINAL, 1);
            if (sub[0]) {
                ui_fit(buf, sizeof(buf), sub, w - 30 - 12);
                d2_text(x + 30, iy + 13, buf, COL_TEXT_DIM, 1);
            }
        }
    }
    ui_scrollbar(x + w - 7, ly, LIST_VIS * LIST_ROW_H - 2, M.nav.first, LIST_VIS, n);
    {
        int fy = y + h - 16;
        d2_rect(x, fy - 2, w, 1, RGB(226, 218, 210));
        d2_text(x + 8, fy + 3, GLYPH_CROSS " go to  " GLYPH_CIRCLE " close  L/R group", COL_TEXT_DIM, 1);
        if (n > LIST_VIS) {
            snprintf(buf, sizeof(buf), "%d/%d", M.nav.sel + 1, n);
            d2_text(x + w - 10 - d2_text_width(buf, 1), fy + 3, buf, COL_TEXT_DIM, 1);
        }
    }
}

void map_draw(void) {
    int i;
    char buf[96];
    M.scale = 256.0 * pow(2.0, M.zoom);
    tc_begin_frame(&M.cache);
    plat_frame_begin(COL_MAP_BG);
    collect_tiles();

    /* map geometry: one model matrix per tile, cached meshes drawn as-is */
    r_begin_2d();
    r_blend(0);
    for (i = 0; i < g_nvis; i++) {
        TileMesh *m = g_vis[i].m;
        int nf = M.zoom >= 14.5f ? m->nfill : m->nfill_nobuild;
        tile_model(g_vis[i].sx, g_vis[i].sy, g_vis[i].px);
        if (nf) r_draw_tris(m->fill, nf, R_PERSIST);
    }
    for (i = 0; i < g_nvis; i++) {
        TileMesh *m = g_vis[i].m;
        int bucket = (int)floorf(M.zoom * 2.0f + 0.5f);
        tc_build_lines(&M.cache, m, bucket);
        tile_model(g_vis[i].sx, g_vis[i].sy, g_vis[i].px);
        if (m->nlines) r_draw_tris(m->lines, m->nlines, R_PERSIST);
    }
    r_set_model(NULL);

    d2_begin();
    g_nrects = 0;
    place_rect(0, 0, SCR_W, 14);   /* status bar */
    draw_zone_outlines();
    draw_target_line();
    draw_gps();
    if (g_app.fix.valid) {
        float sx, sy;
        ll_screen(g_app.fix.lat, g_app.fix.lon, &sx, &sy);
        place_rect(sx - 8, sy - 8, sx + 8, sy + 8);
    }
    if (M.tp_zone >= 0) place_rect(60, SCR_H - 50, SCR_W - 60, SCR_H - 24);   /* keep the TP prompt clear */
    if (g_app.target >= 0) place_rect(SCR_W - 200, 16, SCR_W, 50);           /* go-to badge */
    draw_landmarks();
    draw_labels();

    /* HUD */
    {   /* zone (if the view centre or the fix is in one) and region names, zoom, follow */
        double la, lo;
        int ri = map_view_region(), zi;
        map_view_center(&la, &lo);
        zi = app_zone_at(la, lo);
        if (zi < 0 && M.follow && g_app.fix.valid) zi = app_zone_at(g_app.fix.lat, g_app.fix.lon);
        char place[96];
        snprintf(buf, sizeof(buf), "%s  z%.1f%s", app_place_name(place, sizeof(place), zi, ri), M.zoom, M.follow ? " FOLLOW" : "");
        if (d2_text_width(buf, 1) > SCR_W - 30 - d2_text_width(gps_status(), 1))   /* too long: drop the zone */
            snprintf(buf, sizeof(buf), "%s  z%.1f%s", ri >= 0 ? g_app.regions[ri].name : "", M.zoom, M.follow ? " F" : "");
    }
    hud_status_bar(buf);
    if (g_app.target >= 0) {
        const Landmark *t = &g_app.lm[g_app.target];
        char dist[16];
        double la = ref_lat(), lo = ref_lon();
        app_format_dist(geo_distance_m(la, lo, t->lat, t->lon), dist, sizeof(dist));
        hud_target(SCR_W - 4, 18, (float)geo_bearing_deg(la, lo, t->lat, t->lon), t->name, dist);
    }
    draw_scale_bar();
    {
        int ri = map_view_region();
        const char *attr = ri >= 0 ? g_app.regions[ri].attribution : "\xc2\xa9 OpenStreetMap contributors";
        int w = d2_text_width(attr, 1);
        d2_rect(SCR_W - w - 8, SCR_H - 12, w + 8, 12, RGBA(255, 255, 255, 180));
        d2_text(SCR_W - w - 4, SCR_H - 10, attr, COL_TEXT_DIM, 1);
    }
    if (M.tp_zone >= 0 && !M.list_open && !M.menu.open) {
        snprintf(buf, sizeof(buf), "Hold " GLYPH_TRIANGLE " to TP into %s", g_app.zones[M.tp_zone].name);
        hud_prompt(buf, COL_CARDINAL);
        if (M.tri_down && M.tri_time > 0.05f) {
            float f = M.tri_time / TP_HOLD_S;
            d2_circle(SCR_W / 2, SCR_H / 2 - 10, 24, RGBA(255, 255, 255, 170));
            d2_ring(SCR_W / 2, SCR_H / 2 - 10, 17, 23, f > 1 ? 1 : f, COL_CARDINAL);
            d2_text_center(SCR_W / 2, SCR_H / 2 - 14, "TP", COL_CARDINAL, 1);
        }
    }
    if (M.list_open) draw_list();
    menu_draw(&M.menu);
    hud_overlays();
    d2_flush();
}
