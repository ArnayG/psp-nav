/* 2D map mode: north-up vector map with fractional zoom, GPS dot, landmarks, go-to target, TP prompt. */
#include "map.h"
#include "tilecache.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../core/mat.h"
#include "../ui/ui.h"
#include "../ui/favorites.h"
#include "../ui/settings.h"
#include "../ui/appearance.h"
#include "../ui/credits.h"
#include "../core/tplist.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __PSP__
#include "../platform/psp/hw.h"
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

/* landmark list tabs: ★ Favorites, then the CAT_* groups (Homes / Universities / Landmarks) */
enum { LT_FAV, LT_COUNT = CAT_COUNT + 1 };

typedef struct {
    TilePaks paks;
    TileCache cache;
    double cx, cy;            /* view centre, Web Mercator at z0 (0..1) */
    float zoom;
    int follow, arrival_view;
    int list_open;
    ListNav nav;                          /* landmark list: tab = CAT_*, sel/first within the tab */
    int order[LT_COUNT][MAX_LANDMARKS], count[LT_COUNT];   /* LT_FAV, then CAT_* + 1 */
    int tri_down; float tri_time; int tri_consumed;
    int tp_zone, tp_kind;     /* presence_map_tp: what holding TRIANGLE enters */
    ViewSpot spot;            /* the 3D spot you came from (marker, CIRCLE goes back) */
    int view_zone;            /* zone under the crosshair (view centre), -1 none */
    char under[40];           /* what the crosshair is on: nearest landmark or map label, "" none */
    char tp_name[28];         /* a recent teleport being re-used keeps its name (map_tp_name) */
    char near[40];            /* the nearest named thing within ~150 px (recent teleport names), "" none */
    float under_d;            /* its distance from the crosshair in px (this frame's pick) */
    TpList recent;            /* START > RECENT TELEPORTS (core/tplist.h) */
    int recent_loaded;
    OptMenu menu;             /* START: Resume / Travel / Display / GPS / Controls / Audio / Quit */
    double scale;             /* px per world unit */
} MapState;

static MapState M;

#ifdef __PSP__
void map_psp_trim(void) {
    tc_clear(&M.cache);
    tc_close_paks(&M.paks);
}
#endif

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

/* World positions of the landmarks and zone outlines, kept between frames. geo_to_tile is pow, tan and
 * asinh in double, which the PSP's single-precision FPU runs in software: projecting every landmark (pins
 * and labels) and every zone polygon point each frame cost ~400 ms per map frame there. A cached point is
 * reprojected only when its lat/lon changes (dropped pins, a moved landmark). */
typedef struct { double lat, lon, wx, wy; int ok; } WorldPt;
static WorldPt g_lm_world[MAX_LANDMARKS];
static struct { WorldPt *pt; int n; double bmin[2], bmax[2]; } g_zone_world[MAX_ZONES];

static void world_cached(WorldPt *c, double lat, double lon) {
    if (c->ok && c->lat == lat && c->lon == lon) return;
    c->lat = lat; c->lon = lon; c->ok = 1;
    world_of(lat, lon, &c->wx, &c->wy);
}
static void lm_screen(int li, float *sx, float *sy) {
    WorldPt *c = &g_lm_world[li];
    world_cached(c, g_app.lm[li].lat, g_app.lm[li].lon);
    to_screen(c->wx, c->wy, sx, sy);
}
/* The zone's outline in world units with its bounding box; NULL without a polygon. */
static const WorldPt *zone_world(int zi, double bmin[2], double bmax[2]) {
    const ZoneInfo *z = &g_app.zones[zi];
    int k, dirty = 0;
    if (g_zone_world[zi].n != z->npoly) {
        free(g_zone_world[zi].pt);
        g_zone_world[zi].pt = z->npoly > 0 ? calloc((size_t)z->npoly, sizeof(WorldPt)) : NULL;
        g_zone_world[zi].n = g_zone_world[zi].pt ? z->npoly : 0;
        if (!g_zone_world[zi].pt) return NULL;
    }
    for (k = 0; k < g_zone_world[zi].n; k++) {
        WorldPt *c = &g_zone_world[zi].pt[k];
        if (!c->ok || c->lat != z->poly[2 * k] || c->lon != z->poly[2 * k + 1]) {
            world_cached(c, z->poly[2 * k], z->poly[2 * k + 1]);
            dirty = 1;
        }
    }
    if (dirty) {
        g_zone_world[zi].bmin[0] = g_zone_world[zi].bmin[1] = 1e9;
        g_zone_world[zi].bmax[0] = g_zone_world[zi].bmax[1] = -1e9;
        for (k = 0; k < g_zone_world[zi].n; k++) {
            const WorldPt *c = &g_zone_world[zi].pt[k];
            if (c->wx < g_zone_world[zi].bmin[0]) g_zone_world[zi].bmin[0] = c->wx;
            if (c->wy < g_zone_world[zi].bmin[1]) g_zone_world[zi].bmin[1] = c->wy;
            if (c->wx > g_zone_world[zi].bmax[0]) g_zone_world[zi].bmax[0] = c->wx;
            if (c->wy > g_zone_world[zi].bmax[1]) g_zone_world[zi].bmax[1] = c->wy;
        }
    }
    memcpy(bmin, g_zone_world[zi].bmin, sizeof(g_zone_world[zi].bmin));
    memcpy(bmax, g_zone_world[zi].bmax, sizeof(g_zone_world[zi].bmax));
    return g_zone_world[zi].pt;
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
    double lat = 37.4419, lon = -122.1430;
    memset(&M, 0, sizeof(M));
    tc_init(&M.cache, TILE_BUDGET, LOADS_PER_FRAME);
    if (g_app.nregions) {   /* start over the region holding the GPS fix, else the first one */
        int ri = g_app.fix.valid ? app_region_near(g_app.fix.lat, g_app.fix.lon) : 0;
        const RegionInfo *r = &g_app.regions[ri < 0 ? 0 : ri];
        lat = (r->bbox[1] + r->bbox[3]) / 2;
        lon = (r->bbox[0] + r->bbox[2]) / 2;
    }
    M.zoom = g_app.cfg.start_zoom;
    map_follow(1);
    M.tp_zone = -1;
    world_of(lat, lon, &M.cx, &M.cy);
    M.menu.title = "PSP Nav";
    return 0;
}

void map_shutdown(void) {
    int i;
    tc_clear(&M.cache);
    tc_close_paks(&M.paks);
    for (i = 0; i < MAX_ZONES; i++) { free(g_zone_world[i].pt); g_zone_world[i].pt = NULL; g_zone_world[i].n = 0; }
}

TileMesh *map_get_tile(TileCache *cache, int ri, int z, int x, int y, int *absent) {
    return tc_get_region(&M.paks, cache, ri, z, x, y, absent);
}

void map_set_view(double lat, double lon, float zoom) {
    M.arrival_view = 0;
    if (lat < 900) world_of(lat, lon, &M.cx, &M.cy);
    if (zoom > 0) M.zoom = zoom;
}
void map_set_arrival_view(double lat, double lon, float zoom) {
    map_set_view(lat, lon, zoom);
    M.arrival_view = 1;
    map_follow(0);
}

void map_follow(int on) {
    M.follow = on;
    if (on) M.arrival_view = 0;
}
void map_view_center(double *lat, double *lon) { geo_from_tile(M.cx, M.cy, 0, lat, lon); }
int map_view_region(void) {
    double la, lo;
    map_view_center(&la, &lo);
    return M.arrival_view ? app_region_at(la, lo) : app_region_near(la, lo);
}
int map_tp_zone(void) { return M.tp_zone; }
int map_tp_kind(void) { return M.tp_kind; }
const char *map_under_name(void) { return M.under; }
void map_tp_name(char *out, int n) {   /* the name for the teleport MAP_TP just asked for (read once) */
    if (M.tp_name[0]) snprintf(out, n, "%s", M.tp_name);
    else map_spot_name(out, n);
    M.tp_name[0] = 0;
}
void map_spot_name(char *out, int n) {   /* a recent teleport's name: what is under it, near it, its zone */
    if (M.under[0]) snprintf(out, n, "%s", M.under);
    else if (M.near[0]) snprintf(out, n, "Near %s", M.near);
    else if (M.view_zone >= 0) snprintf(out, n, "%s", g_app.zones[M.view_zone].name);
    else snprintf(out, n, "Map spot");
}
static void recent_load(void) {
    if (M.recent_loaded) return;
    M.recent_loaded = 1;
    tpl_load(&M.recent, app_path(TP_FILE));
}
void map_recent_push(const char *name, double lat, double lon) {
    recent_load();
    tpl_push(&M.recent, name, lat, lon);
    if (tpl_save(&M.recent, app_path(TP_FILE), app_path(TP_DIR)) != 0) plat_log("map: could not save %s", TP_FILE);
}
void map_goto(double lat, double lon) {   /* automation (--map-goto) and recent teleports: crosshair on a point */
    map_set_view(lat, lon, -1);
    map_follow(0);
}
void map_set_spot(const ViewSpot *s) {
    if (s && s->have) M.spot = *s;
    else memset(&M.spot, 0, sizeof(M.spot));
}
void map_return_real(void) {
    if (!g_app.fix.valid) { app_toast("Waiting for GPS fix - START > GPS source"); return; }
    map_follow(1);
    app_toast("Returning to your location...");
    g_app.toast_until = g_app.now + 1.6;
    plat_log("view: map follows your real location");
}

/* ---- landmark list ---- */
static double ref_lat(void) { double la, lo; if (g_app.fix.valid) return g_app.fix.lat; geo_from_tile(M.cx, M.cy, 0, &la, &lo); return la; }
static double ref_lon(void) { double la, lo; if (g_app.fix.valid) return g_app.fix.lon; geo_from_tile(M.cx, M.cy, 0, &la, &lo); return lo; }

/* Landmark list rows per tab (★ Favorites / Homes / Universities / Landmarks), each sorted by distance.
 * A favourite is listed in Favorites and in its own group. Row 0 of every tab is "Clear go-to target"
 * while a target is set. */
#define LIST_VIS 8
#define LIST_ROW_H 24
static int list_rows(int tab) { return M.count[tab] ? M.count[tab] + (g_app.target >= 0) : 0; }
static int list_counts(int *c) { int t; for (t = 0; t < LT_COUNT; t++) c[t] = list_rows(t); return LT_COUNT; }

static void sort_list(void) {
    int i, j, t;
    double la = ref_lat(), lo = ref_lon();
    static double dist[MAX_LANDMARKS];
    memset(M.count, 0, sizeof(M.count));
    for (i = 0; i < g_app.nlm; i++) {
        t = app_lm_group(&g_app.lm[i]) + 1;
        dist[i] = geo_distance_m(la, lo, g_app.lm[i].lat, g_app.lm[i].lon);
        M.order[t][M.count[t]++] = i;
        if (fav_lm(i)) M.order[LT_FAV][M.count[LT_FAV]++] = i;
    }
    for (t = 0; t < LT_COUNT; t++) {
        static double key[MAX_LANDMARKS];
        for (i = 0; i < g_app.nlm; i++)   /* Landmarks tab: grouped by category (Landmarks, Dorms, Dining ...) */
            key[i] = dist[i] + (t == CAT_OTHER + 1 ? app_lm_cat(&g_app.lm[i]) * 1e9 : 0);
        for (i = 1; i < M.count[t]; i++) {   /* insertion sort by distance */
            int k = M.order[t][i];
            for (j = i - 1; j >= 0 && key[M.order[t][j]] > key[k]; j--) M.order[t][j + 1] = M.order[t][j];
            M.order[t][j + 1] = k;
        }
    }
}

static void open_list(void) {
    int c[LT_COUNT], t, best = -1;
    double bd = 1e30, la = ref_lat(), lo = ref_lon();
    sort_list();
    list_counts(c);
    /* open on Favorites; with none, on the group of the nearest landmark (Landmarks around campus ...) */
    for (t = 1; t < LT_COUNT; t++)
        if (M.count[t]) {
            const Landmark *l = &g_app.lm[M.order[t][0]];
            double d = geo_distance_m(la, lo, l->lat, l->lon);
            if (d < bd) { bd = d; best = t; }
        }
    M.nav.tab = M.count[LT_FAV] ? LT_FAV : best >= 0 ? best : ui_first_tab(c, LT_COUNT, CAT_OTHER + 1);
    M.nav.sel = M.nav.first = 0;
    M.list_open = 1;
}

/* Holding TRIANGLE outside every zone: say where TP works and how far away it is. */
static void tp_hint(void) {
    double la, lo, best = -1;
    char dist[24], msg[128];
    int zi, k;
    int bz = -1;
    if (g_app.nzones == 0) { app_toast("No 3D zone in data/manifest.json"); return; }
    map_view_center(&la, &lo);   /* about the place you are looking at */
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
    snprintf(msg, sizeof(msg), "No 3D campus here. %s is %s away: pan there, or START > Travel",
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
    snd_play(SFX_MAP_PIN, 1.0f, 0.0f, 0.0f);
    if (app_save_landmarks() == 0) {
        char msg[80];
        snprintf(msg, sizeof(msg), "Dropped %s (saved)", name);
        app_toast(msg);
    } else app_toast("Pin added, but landmarks.json not saved");
}

/* START > Save crosshair as favorite: a pin of yours at the crosshair (named after what is under it), starred
 * so it is in the landmark list's Favorites tab and the travel picker. */
static void save_spot_favorite(void) {
    Landmark *l;
    char name[48], key[FAV_KEY], msg[96];
    double la, lo;
    int n = 1, i, used;
    if (g_app.nlm >= MAX_LANDMARKS) { app_toast("Landmark list is full"); return; }
    map_view_center(&la, &lo);
    do {   /* "<what is under it>", else "Spot N"; never a name already in the list */
        if (M.under[0] && n == 1) snprintf(name, sizeof(name), "%s", M.under);
        else if (M.under[0]) snprintf(name, sizeof(name), "%.30s %d", M.under, n);
        else snprintf(name, sizeof(name), "Spot %d", n);
        for (i = 0, used = 0; i < g_app.nlm; i++) if (!strcmp(g_app.lm[i].name, name)) used = 1;
        n++;
    } while (used);
    l = &g_app.lm[g_app.nlm++];
    memset(l, 0, sizeof(*l));
    snprintf(l->name, sizeof(l->name), "%s", name);
    snprintf(l->category, sizeof(l->category), "pin");
    l->lat = la;
    l->lon = lo;
    l->icon = ICON_STAR;
    l->color = RGB(200, 150, 30);
    l->show3d = 1;
    fav_lm_key(g_app.nlm - 1, key, sizeof(key));
    if (!fav_lm(g_app.nlm - 1)) fav_toggle_save(key, fav_lm_default(g_app.nlm - 1), name);
    snd_play(SFX_MAP_PIN, 1.0f, 0.0f, 0.0f);
    snprintf(msg, sizeof(msg), app_save_landmarks() == 0 ? "Saved %s to Favorites" : "%s starred, but landmarks.json not saved", name);
    app_toast(msg);
    plat_log("map: favorite spot '%s' at %.6f,%.6f", name, la, lo);
}

/* START menu: actions around the shared settings sections (src/ui/settings.c). */
enum { MI_RESUME, MI_TRAVEL, MI_CREDITS, MI_QUIT, MI_BACK3D, MI_REAL, MI_TP_HERE, MI_FAV_SPOT, MI_RECENT0 = 40 };

static void update_menu_items(void) {
    OptMenu *m = &M.menu;
    opt_clear(m);
    opt_action(m, MI_RESUME, "Resume");
    if (M.spot.have) opt_action(m, MI_BACK3D, "Back to 3D view");
    opt_action(m, MI_REAL, "Return to my real location");
    if (!M.follow) {   /* VIEWING: the crosshair is the target */
        opt_action(m, MI_TP_HERE, "Teleport to crosshair");
        opt_action(m, MI_FAV_SPOT, "Save crosshair as favorite");
    }
    recent_load();
    if (M.recent.n) {
        int i;
        opt_header(m, "Recent teleports");
        for (i = 0; i < M.recent.n; i++) opt_action(m, MI_RECENT0 + i, M.recent.s[i].name);
    }
    opt_action(m, MI_TRAVEL, "Travel...");
    settings_add(m, ref_lat(), ref_lon(), g_app.cfg.camera_first);
    opt_action(m, MI_CREDITS, "About / Credits...");
    opt_header(m, "");
    opt_action(m, MI_QUIT, "Quit");
}

/* Apply one START-menu pick; returns a MAP_* result (MAP_NONE to stay on the map). */
static int menu_pick(int id, int dir) {
    if (id == MI_RESUME) M.menu.open = 0;
    else if (id == MI_BACK3D) { M.menu.open = 0; return MAP_BACK3D; }
    else if (id == MI_REAL) { M.menu.open = 0; map_return_real(); }
    else if (id == MI_TP_HERE || (id >= MI_RECENT0 && id < MI_RECENT0 + M.recent.n)) {
        double la, lo;
        int zone;
        M.menu.open = 0;
        if (id != MI_TP_HERE) {
            const TpSpot *t = &M.recent.s[id - MI_RECENT0];
            snprintf(M.tp_name, sizeof(M.tp_name), "%s", t->name);
            map_goto(t->lat, t->lon);
        }
        map_view_center(&la, &lo);
        M.tp_kind = presence_map_tp(0, g_app.fix_fresh, app_real_zone(), app_zone_at(la, lo), M.arrival_view, &zone);
        M.tp_zone = zone;
        return MAP_TP;
    }
    else if (id == MI_FAV_SPOT) { M.menu.open = 0; save_spot_favorite(); }
    else if (id == MI_TRAVEL) { M.menu.open = 0; return MAP_TRAVEL; }
    else if (id == MI_CREDITS) { credits_clear(); credits_open(); }   /* the map's sources, not the last zone's */
    else if (id == MI_QUIT) return MAP_QUIT;
    else settings_apply(id, dir, &g_app.cfg.camera_first);
    return MAP_NONE;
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
        int dir, r;
        if (appearance_update(in)) return MAP_NONE;   /* START > Appearance panel open */
        if (credits_update(in)) return MAP_NONE;      /* START > About / Credits panel open */
        r = opt_update(&M.menu, in, &dir);
        if (r >= 0) {
            int res = menu_pick(r, dir);
            if (res != MAP_NONE) return res;
        }
        if (M.menu.open) update_menu_items();   /* every frame: the Auto clock ticks */
        do_follow(dt);
        return MAP_NONE;
    }
    if (in->pressed & BTN_START) { update_menu_items(); opt_open(&M.menu); M.tri_down = 0; return MAP_NONE; }

    /* TP / list on triangle */
    {   /* TRIANGLE enters your real position when the map follows you, else the zone you are looking at */
        double la, lo;
        map_view_center(&la, &lo);
        M.view_zone = app_zone_at(la, lo);
        M.tp_kind = presence_map_tp(M.follow && g_app.fix.valid, g_app.fix_fresh, app_real_zone(), M.view_zone,
                                    M.arrival_view, &zone);
    }
    M.tp_zone = zone;
    if (M.list_open) {
        int c[LT_COUNT], off = g_app.target >= 0;   /* row 0 = clear target while one is set */
        list_counts(c);
        ui_list_nav(&M.nav, in, c, LT_COUNT, LIST_VIS, (float)dt);
        if ((in->pressed & BTN_SQUARE) && c[M.nav.tab] > 0 && !(off && M.nav.sel == 0)) {   /* star / unstar */
            int li = M.order[M.nav.tab][M.nav.sel - off], on;
            char key[FAV_KEY];
            fav_lm_key(li, key, sizeof(key));
            on = fav_toggle_save(key, fav_lm_default(li), g_app.lm[li].name);
            snd_play(on ? SFX_UI_CONFIRM : SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
            sort_list();
            list_counts(c);
            if (M.nav.sel >= c[M.nav.tab]) M.nav.sel = c[M.nav.tab] ? c[M.nav.tab] - 1 : 0;
            ui_scroll_to(M.nav.sel, LIST_VIS, c[M.nav.tab], &M.nav.first);
        }
        if ((in->pressed & BTN_CROSS) && c[M.nav.tab] > 0) {
            snd_play(SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
            if (off && M.nav.sel == 0) { g_app.target = -1; app_toast("Go-to cleared"); }
            else {
                int li = M.order[M.nav.tab][M.nav.sel - off];
                g_app.target = li;
                if (!M.follow || !g_app.fix.valid) world_of(g_app.lm[li].lat, g_app.lm[li].lon, &M.cx, &M.cy), M.follow = 0;
            }
            M.list_open = 0;
        }
        if (M.list_open && (in->pressed & (BTN_CIRCLE | BTN_TRIANGLE))) {
            snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
            M.list_open = 0;
        }
        M.tri_down = 0;
        do_follow(dt);
        return MAP_NONE;
    }
    if (in->pressed & BTN_TRIANGLE) { M.tri_down = 1; M.tri_time = 0; }
    if (M.tri_down) {
        if (in->held & BTN_TRIANGLE) {
            M.tri_time += (float)dt;
            if (M.tp_kind != TP_NONE && M.tri_time >= TP_HOLD_S) { M.tri_down = 0; return MAP_TP; }
            if (M.tp_kind == TP_NONE && M.tri_time >= TP_HOLD_S) {   /* following you, off every campus */
                M.tri_down = 0;
                if (M.arrival_view) app_toast("No 3D campus here yet - START > Travel flies you to one");
                else tp_hint();
            }
        } else {
            M.tri_down = 0;
            if (M.tri_time < TP_HOLD_S) open_list();
        }
    }

    if (in->pressed & BTN_SQUARE) drop_pin();
    if (in->pressed & (BTN_CROSS | BTN_SELECT)) {   /* my real location (SELECT = live, as in 3D) */
        double wx, wy;
        if (g_app.fix.valid) world_of(g_app.fix.lat, g_app.fix.lon, &wx, &wy);
        if (g_app.fix.valid && !M.follow && (fabs(wx - M.cx) + fabs(wy - M.cy)) * M.scale > 40) map_return_real();
        else map_follow(1);
        if (!g_app.fix.valid) app_toast("Waiting for GPS fix - START > GPS source");
    }
    if ((in->pressed & BTN_CIRCLE) && M.spot.have) return MAP_BACK3D;   /* back to the 3D spot you left */
    {   /* R with the stick: fine pan (a quarter speed) for placing the crosshair; R alone zooms in */
        int stick = in->ax != 0 || in->ay != 0;
        if (in->held & BTN_L) M.zoom -= 1.6f * (float)dt;
        if ((in->held & BTN_R) && !stick) M.zoom += 1.6f * (float)dt;
        if ((in->held & BTN_R) && stick) pan *= 0.25f;
    }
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
    double wx0 = M.cx - (SCR_W / 2) / M.scale, wx1 = M.cx + (SCR_W / 2) / M.scale;
    double wy0 = M.cy - MAP_CY / M.scale, wy1 = M.cy + (SCR_H - MAP_CY) / M.scale;
    g_nvis = 0;
    for (ri = 0; ri < g_app.nregions; ri++) {
        const RegionInfo *r = &g_app.regions[ri];
        int dz, x0, x1, y0, y1, x, y, n;
        double tpx;
        const double *b = r->tile_bounds;
        if (b[0] > wx1 || b[2] < wx0 || b[1] > wy1 || b[3] < wy0) continue;
        dz = data_zoom_for(r, M.zoom);
        n = 1 << dz;
        tpx = M.scale / n;
        x0 = (int)floor(wx0 * n); x1 = (int)floor(wx1 * n);
        y0 = (int)floor(wy0 * n); y1 = (int)floor(wy1 * n);
        {   /* only tiles inside the region's bbox exist: clip the search to it (and to the world) */
            if (x0 < (int)floor(b[0] * n)) x0 = (int)floor(b[0] * n);
            if (x1 > (int)floor(b[2] * n)) x1 = (int)floor(b[2] * n);
            if (y0 < (int)floor(b[1] * n)) y0 = (int)floor(b[1] * n);
            if (y1 > (int)floor(b[3] * n)) y1 = (int)floor(b[3] * n);
            if (x0 < 0) x0 = 0;
            if (y0 < 0) y0 = 0;
            if (x1 > n - 1) x1 = n - 1;
            if (y1 > n - 1) y1 = n - 1;
            if (x1 - x0 > 24 || y1 - y0 > 24) continue;   /* far zoomed out vs the data zoom: skip, never scan */
        }
        if (x0 > x1 || y0 > y1) continue;
        for (y = y0; y <= y1; y++)
            for (x = x0; x <= x1; x++) {
                int absent;
                float sx, sy;
                TileMesh *m = map_get_tile(&M.cache, ri, dz, x, y, &absent);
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

/* The crosshair readout: the nearest landmark pin (within 14 px) or map label (within 24 px) to the view centre. */
static char g_under[40], g_near[40];
static float g_under_d, g_near_d;
static void under_candidate(float sx, float sy, const char *name, float reach, float bias) {
    float dx = sx - SCR_W / 2.0f, dy = sy - MAP_CY, d = sqrtf(dx * dx + dy * dy);
    if (d < 150 && d - bias < g_near_d && name && name[0]) { g_near_d = d - bias; ascii_name(g_near, sizeof(g_near), name, 22); }
    if (d > reach || d - bias >= g_under_d || !name || !name[0]) return;
    g_under_d = d - bias;
    ascii_name(g_under, sizeof(g_under), name, 30);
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
            under_candidate(g_cand[nc].x, g_cand[nc].y, l->name, 24, 0);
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
    double vx0 = M.cx - (SCR_W / 2) / M.scale, vx1 = M.cx + (SCR_W / 2) / M.scale;
    double vy0 = M.cy - MAP_CY / M.scale, vy1 = M.cy + (SCR_H - MAP_CY) / M.scale;
    for (i = 0; i < g_app.nzones; i++) {
        double bmin[2], bmax[2];
        const WorldPt *p = zone_world(i, bmin, bmax);
        int n = g_app.zones[i].npoly;
        if (!p || bmin[0] > vx1 || bmax[0] < vx0 || bmin[1] > vy1 || bmax[1] < vy0) continue;   /* off screen */
        for (k = 0; k < n; k++) {
            int k2 = (k + 1) % n;
            float x0, y0, x1, y1;
            to_screen(p[k].wx, p[k].wy, &x0, &y0);
            to_screen(p[k2].wx, p[k2].wy, &x1, &y1);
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

/* Map area that stays clear of the status bar, the hint bar and the scale bar. */
#define VIEW_X0 10.0f
#define VIEW_Y0 24.0f
#define VIEW_X1 (SCR_W - 10.0f)
#define VIEW_Y1 (SCR_H - 70.0f)   /* above the TP prompt */
#define PROMPT_Y (SCR_H - 60)       /* the TP prompt, clear of the scale bar and the hint bar */

/* The 3D spot you came from: an accent arrow facing where you faced, labelled "3D view". */
static void draw_spot(void) {
    float sx, sy, rx = -1e9f, ry = -1e9f;
    uint32_t acc = ui_accent();
    if (!M.spot.have) return;
    ll_screen(M.spot.lat, M.spot.lon, &sx, &sy);
    if (g_app.fix.valid) ll_screen(g_app.fix.lat, g_app.fix.lon, &rx, &ry);
    if ((sx - rx) * (sx - rx) + (sy - ry) * (sy - ry) < 12 * 12) return;   /* on your real position: the dot says it */
    if (sx < -20 || sy < -20 || sx > SCR_W + 20 || sy > SCR_H + 20) return;
    d2_circle(sx, sy, 9, RGBA(255, 255, 255, 230));
    d2_arrow(sx, sy, 8.5f, M.spot.yaw, acc);
    d2_text_halo(sx - 10 - d2_text_width("3D view", 1), sy - 4, "3D view", acc, COL_LABEL_HALO, 1);   /* left: You is right */
}
static void reserve_markers(void) {   /* keep landmark labels off the You / 3D view markers (drawn on top later) */
    float sx, sy;
    if (g_app.fix.valid) {
        ll_screen(g_app.fix.lat, g_app.fix.lon, &sx, &sy);
        place_rect(sx - 8, sy - 8, sx + 12 + d2_text_width(M.spot.have ? "You / 3D view" : "You", 1), sy + 8);
    }
    if (M.spot.have) {
        ll_screen(M.spot.lat, M.spot.lon, &sx, &sy);
        place_rect(sx - 12 - d2_text_width("3D view", 1), sy - 10, sx + 10, sy + 10);
    }
}

/* "You" beside your real position; off screen, a blue arrow on the edge pointing at it with the distance. */
static void draw_you(void) {
    float sx, sy, cx = SCR_W / 2.0f, cy = MAP_CY, dx, dy, k = 1;
    char d[24], buf[40];
    double la, lo;
    if (!g_app.fix.valid) return;
    ll_screen(g_app.fix.lat, g_app.fix.lon, &sx, &sy);
    if (sx >= VIEW_X0 - 12 && sx <= VIEW_X1 + 12 && sy >= VIEW_Y0 - 12 && sy <= SCR_H - 30) {
        float px, py;
        int both = 0;   /* the 3D spot is right on you (draw_spot skipped it): say so here */
        if (M.spot.have && !M.spot.live) {
            ll_screen(M.spot.lat, M.spot.lon, &px, &py);
            both = (px - sx) * (px - sx) + (py - sy) * (py - sy) < 12 * 12;
        }
        d2_text_halo(sx + 10, sy - 4, both ? "You / 3D view" : "You", COL_REAL, COL_LABEL_HALO, 1);
        return;
    }
    dx = sx - cx; dy = sy - cy;
    if (dx > 0 && cx + dx * k > VIEW_X1) k = (VIEW_X1 - cx) / dx;
    if (dx < 0 && cx + dx * k < VIEW_X0) k = (VIEW_X0 - cx) / dx;
    if (dy > 0 && cy + dy * k > VIEW_Y1) k = (VIEW_Y1 - cy) / dy;
    if (dy < 0 && cy + dy * k < VIEW_Y0) k = (VIEW_Y0 - cy) / dy;
    sx = cx + dx * k; sy = cy + dy * k;
    {
        float ang = atan2f(dx, -dy) * 57.29578f;
        int w;
        map_view_center(&la, &lo);
        app_format_dist(geo_distance_m(la, lo, g_app.fix.lat, g_app.fix.lon), d, sizeof(d));
        snprintf(buf, sizeof(buf), "You %s", d);
        w = d2_text_width(buf, 1);
        d2_arrow(sx, sy, 8.0f, ang, RGB(255, 255, 255));
        d2_arrow(sx, sy, 6.0f, ang, COL_REAL);
        /* the label sits inward of the arrow, inside the screen */
        {
            float lx = dx > 0 ? sx - w - 10 : sx + 10, ly = sy + (dy > 0 ? -16 : 8);
            if (lx < 4) lx = 4;
            if (lx + w > SCR_W - 4) lx = SCR_W - 4 - w;
            ui_panel(lx - 4, ly - 2, w + 8, 12, COL_REAL, UI_BAR_LEFT | UI_SHADOW, 235);
            d2_text(lx, ly, buf, RGB(20, 80, 170), 1);
            place_rect(lx - 4, ly - 2, lx + w + 4, ly + 10);
        }
    }
}

/* Bottom hint bar: the same dark strip as in 3D. */
static void draw_hints(void) {
    char h[96];
    const char *back = M.spot.have ? GLYPH_CIRCLE " 3D  " : "";
    d2_rect(0, SCR_H - 12, SCR_W, 12, COL_PANEL_DARK);
    if (!M.follow)   /* VIEWING: the crosshair is a teleport target */
        snprintf(h, sizeof(h), "%s" GLYPH_CROSS " me  " GLYPH_TRIANGLE " hold: teleport  R+stick fine  L/R zoom  START", back);
    else
        snprintf(h, sizeof(h), "%s" GLYPH_CROSS " my location  " GLYPH_TRIANGLE " list  " GLYPH_SQUARE " pin  L/R zoom  START menu",
                 M.spot.have ? GLYPH_CIRCLE " back to 3D  " : "");
    if (d2_text_width(h, 1) > SCR_W - 6) {
        if (!M.follow) snprintf(h, sizeof(h), "%s" GLYPH_CROSS " me  " GLYPH_TRIANGLE " hold: teleport  R+stick fine  START", back);
        else snprintf(h, sizeof(h), "%s" GLYPH_CROSS " my location  " GLYPH_TRIANGLE " list  " GLYPH_SQUARE " pin  START menu",
                      M.spot.have ? GLYPH_CIRCLE " back to 3D  " : "");
    }
    d2_text(4, SCR_H - 10, h, COL_TEXT_LIGHT, 1);
}

/* VIEWING: a crosshair on the view centre (the teleport target) and what is under it. */
#define READOUT_X (SCR_W / 2 + 14)
#define READOUT_W 176
static void draw_crosshair(void) {
    float cx = SCR_W / 2.0f, cy = MAP_CY;
    uint32_t ink = RGB(40, 36, 34), halo = RGBA(255, 255, 255, 220);
    char l2[48], l3[40], d[24];
    int y = (int)cy - 16, h, w, tw;
    if (M.follow) return;
    d2_rect(cx - 11, cy - 2, 8, 4, halo); d2_rect(cx + 3, cy - 2, 8, 4, halo);   /* halo, then ink: a gap in the middle */
    d2_rect(cx - 2, cy - 11, 4, 8, halo); d2_rect(cx - 2, cy + 3, 4, 8, halo);
    d2_rect(cx - 10, cy - 1, 7, 2, ink); d2_rect(cx + 3, cy - 1, 7, 2, ink);
    d2_rect(cx - 1, cy - 10, 2, 7, ink); d2_rect(cx - 1, cy + 3, 2, 7, ink);
    d2_rect(cx - 1, cy - 1, 2, 2, COL_CARDINAL);
    if (M.view_zone >= 0) ui_fit(l2, sizeof(l2), g_app.zones[M.view_zone].name, READOUT_W - 12);
    else snprintf(l2, sizeof(l2), "outside 3D areas");
    l3[0] = 0;
    if (g_app.fix.valid) {
        double la, lo;
        map_view_center(&la, &lo);
        app_format_dist(geo_distance_m(la, lo, g_app.fix.lat, g_app.fix.lon), d, sizeof(d));
        snprintf(l3, sizeof(l3), "%s from You", d);
    }
    h = 6 + (M.under[0] ? 11 : 0) + 11 + (l3[0] ? 11 : 0);
    w = d2_text_width(l2, 1);
    if (M.under[0] && (tw = d2_text_width(M.under, 1)) > w) w = tw;
    if (l3[0] && (tw = d2_text_width(l3, 1)) > w) w = tw;
    w += 12;
    if (w > READOUT_W) w = READOUT_W;
    ui_panel(READOUT_X, y, w, h, M.view_zone >= 0 ? ui_accent() : COL_TEXT_DIM, UI_BAR_LEFT | UI_SHADOW, 235);
    y += 4;
    if (M.under[0]) {
        char nm[40];
        ui_fit(nm, sizeof(nm), M.under, READOUT_W - 12);
        d2_text(READOUT_X + 7, y, nm, COL_TEXT, 1);
        y += 11;
    }
    d2_text(READOUT_X + 7, y, l2, M.view_zone >= 0 ? ui_accent() : COL_TEXT_DIM, 1);
    y += 11;
    if (l3[0]) d2_text(READOUT_X + 7, y, l3, COL_REAL, 1);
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

/* Tiered landmarks thin out with zoom so the map doesn't clutter: tier 1 always, tier 2 from mid zoom,
 * tier 3 only zoomed in (labels a little later than pins). Untiered ones (your pins, universities, homes)
 * behave as tier 1. */
#define LM_Z_TIER2 15.6f
#define LM_Z_TIER3 17.0f
static int lm_pin_shown(const Landmark *l) {
    return l->tier <= 1 || (l->tier == 2 ? M.zoom >= LM_Z_TIER2 : M.zoom >= LM_Z_TIER3);
}
static int lm_label_shown(const Landmark *l) {
    return l->tier <= 1 ? M.zoom >= 14 : l->tier == 2 ? M.zoom >= LM_Z_TIER2 + 0.6f : M.zoom >= LM_Z_TIER3 + 0.5f;
}
static void draw_landmarks(void) {
    int i, pass;
    for (pass = 3; pass >= 0; pass--)   /* tier 3 pins first, so tier 1 sits on top */
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        float sx, sy, s = M.zoom >= 15 ? 7 : 5;
        if ((l->tier < 0 ? 0 : l->tier > 3 ? 3 : l->tier) != pass || (!lm_pin_shown(l) && i != g_app.target)) continue;
        if (l->tier >= 2) s = l->tier == 2 ? (M.zoom >= 17 ? 6 : 5) : 4.5f;
        lm_screen(i, &sx, &sy);
        if (sx < -20 || sy < -20 || sx > SCR_W + 20 || sy > SCR_H + 20) continue;
        if (i == g_app.target) d2_ring(sx, sy, s + 3, s + 5, 1, COL_CARDINAL);
        ui_icon(sx, sy, l->icon, l->color, l->color2, s);
        under_candidate(sx, sy, l->shortname[0] ? l->shortname : l->name, 14, 10);   /* a pin beats a label */
        place_rect(sx - s - 2, sy - s - 2, sx + s + 2, sy + s + 2);
    }
    for (pass = 0; pass <= 3; pass++)   /* labels: major ones claim their space first */
        for (i = 0; i < g_app.nlm; i++) {
            const Landmark *l = &g_app.lm[i];
            char buf[28];
            float sx, sy, w;
            if ((l->tier < 0 ? 0 : l->tier > 3 ? 3 : l->tier) != pass || !lm_label_shown(l)) continue;
            lm_screen(i, &sx, &sy);
            if (sx < -60 || sy < -20 || sx > SCR_W + 60 || sy > SCR_H + 20) continue;
            ascii_name(buf, sizeof(buf), l->shortname[0] ? l->shortname : l->name, 24);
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
    d2_rect(4, SCR_H - 34, px + 8, 18, RGBA(255, 255, 255, 170));   /* above the hint bar */
    d2_rect(8, SCR_H - 21, px, 2, COL_TEXT);
    d2_rect(8, SCR_H - 25, 2, 6, COL_TEXT);
    d2_rect(8 + px - 2, SCR_H - 25, 2, 6, COL_TEXT);
    d2_text(10, SCR_H - 32, buf, COL_TEXT, 1);
}

static void draw_list(void) {
    static const char *const tabs[LT_COUNT] = {GLYPH_STAR " Favorites|" GLYPH_STAR, "Homes", "Universities|Unis", "Landmarks"};
    int c[LT_COUNT], i, x = SCR_W - 300, y = 17, w = 296, tab = M.nav.tab, off = g_app.target >= 0, n;
    int ly = y + 18 + 16 + 2, h = 18 + 16 + 2 + LIST_VIS * LIST_ROW_H + 18;
    double la = ref_lat(), lo = ref_lon();
    char buf[64];
    float k = ui_open_k(&M.nav, M.list_open);   /* 120 ms slide in, 80 ms out */
    uint32_t acc = ui_accent();
    if (k <= 0.0f) return;
    y -= (int)((1.0f - k) * 10);
    ly = y + 18 + 16 + 2;
    list_counts(c);
    n = c[tab];
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, (int)(255 * (0.4f + 0.6f * k)));
    ui_panel_title(x, y, w, "Landmarks", g_app.fix.valid ? "from GPS" : "from map", acc, 255);
    {
        int shown[LT_COUNT], t;
        for (t = 0; t < LT_COUNT; t++) shown[t] = M.count[t];
        ui_tabs(x, y + 18, w, tabs, shown, LT_COUNT, tab);
    }
    if (n == 0 && tab == LT_FAV) {
        d2_text_center(x + w / 2, ly + LIST_VIS * LIST_ROW_H / 2 - 8, "No favorites yet", COL_TEXT_DIM, 1);
        d2_text_center(x + w / 2, ly + LIST_VIS * LIST_ROW_H / 2 + 6, GLYPH_SQUARE " on a landmark stars it", COL_TEXT_DIM, 1);
    } else if (n == 0) d2_text_center(x + w / 2, ly + LIST_VIS * LIST_ROW_H / 2 - 4, "Nothing here yet", COL_TEXT_DIM, 1);
    for (i = 0; i < LIST_VIS && M.nav.first + i < n; i++) {
        int row = M.nav.first + i, iy = ly + i * LIST_ROW_H, sel = row == M.nav.sel;
        uint32_t tc = sel ? acc : COL_TEXT;
        if (sel) ui_row_sel(x + 4, iy, w - 14, LIST_ROW_H - 2, acc, 255);
        else if (row & 1) d2_rect(x + 4, iy, w - 14, LIST_ROW_H - 2, RGB(245, 241, 236));
        if (off && row == 0) {
            d2_text(x + 30, iy + 8, "Clear go-to target", tc, 1);
            d2_text(x + 13, iy + 8, GLYPH_CROSS, COL_TEXT_DIM, 1);
        } else {
            int li = M.order[tab][row - off];
            const Landmark *l = &g_app.lm[li];
            char nm[48], dist[16];
            const char *sub = l->where[0] ? l->where : l->note[0] ? l->note : l->category;
            char cat_sub[128];
            if (l->tier > 0) {   /* tiered sets: "Dorm: Freshman-heavy dorm cluster ..." */
                snprintf(cat_sub, sizeof(cat_sub), "%s: %s", app_lm_cat_label(app_lm_cat(l)), l->blurb[0] ? l->blurb : l->note);
                sub = cat_sub;
            }
            int fav = fav_lm(li), nx;
            ui_icon(x + 17, iy + 11, l->icon, l->color, l->color2, 7);
            app_format_dist(geo_distance_m(la, lo, l->lat, l->lon), dist, sizeof(dist));
            ui_fit(nm, sizeof(nm), l->name, w - 30 - 12 - d2_text_width(dist, 1) - 8 - (li == g_app.target ? 12 : 0) - (fav ? 12 : 0));
            d2_text(x + 30, iy + 3, nm, tc, 1);
            d2_text(x + w - 12 - d2_text_width(dist, 1), iy + 3, dist, sel ? acc : COL_TEXT_DIM, 1);
            nx = x + 30 + d2_text_width(nm, 1) + 4;
            if (fav) { d2_text(nx, iy + 3, GLYPH_STAR, COL_FAV, 1); nx += 12; }
            if (li == g_app.target) d2_text(nx, iy + 3, GLYPH_ARROW_UP, acc, 1);
            if (sub[0]) {
                ui_fit(buf, sizeof(buf), sub, w - 30 - 12);
                d2_text(x + 30, iy + 13, buf, COL_TEXT_DIM, 1);
            }
        }
    }
    ui_scrollbar(x + w - 7, ly, LIST_VIS * LIST_ROW_H - 2, M.nav.first, LIST_VIS, n);
    {
        int fy = y + h - 16;
        d2_rect(x + 6, fy - 2, w - 12, 1, RGB(226, 214, 204));
        d2_text(x + 8, fy + 3, GLYPH_CROSS " go to  " GLYPH_SQUARE " " GLYPH_STAR " favorite  " GLYPH_CIRCLE " close", COL_TEXT_DIM, 1);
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
    place_rect(0, SCR_H - 36, SCR_W, SCR_H);   /* hint bar, scale bar, attribution */
    if (M.tp_kind != TP_NONE) place_rect(60, PROMPT_Y - 4, SCR_W - 60, PROMPT_Y + 22);   /* keep the TP prompt clear */
    if (!M.follow) {   /* the crosshair and its readout */
        place_rect(SCR_W / 2 - 12, MAP_CY - 12, SCR_W / 2 + 12, MAP_CY + 12);
        place_rect(READOUT_X, MAP_CY - 18, READOUT_X + READOUT_W, MAP_CY + 20);
    }
    g_under[0] = g_near[0] = 0;
    g_under_d = g_near_d = 1e9f;
    reserve_markers();
    if (g_app.target >= 0) place_rect(SCR_W - 200, 16, SCR_W, 50);           /* go-to badge */
    draw_landmarks();
    draw_labels();
    draw_spot();   /* real vs viewing, on top: the 3D spot you came from, and You (or an edge arrow to you) */
    draw_you();
    snprintf(M.under, sizeof(M.under), "%s", g_under);
    snprintf(M.near, sizeof(M.near), "%s", g_near);
    draw_crosshair();

    /* HUD */
    {   /* zone (if the view centre or the fix is in one) and region names, zoom, follow */
        double la, lo;
        int ri = map_view_region(), zi;
        map_view_center(&la, &lo);
        zi = app_zone_at(la, lo);
        if (zi < 0 && M.follow && g_app.fix.valid) zi = app_zone_at(g_app.fix.lat, g_app.fix.lon);
        char place[96];
        int live = M.follow && g_app.fix.valid;
        const char *badge = live ? "LIVE" : "VIEWING";
        int room = SCR_W - 30 - d2_text_width(gps_status(), 1) - d2_text_width(badge, 1) - 16;
        snprintf(buf, sizeof(buf), "%s  z%.1f", app_place_name(place, sizeof(place), zi, ri), M.zoom);
        if (d2_text_width(buf, 1) > room) snprintf(buf, sizeof(buf), "%s", place);   /* too long: drop the zoom */
        if (d2_text_width(buf, 1) > room)   /* still too long: drop the zone */
            snprintf(buf, sizeof(buf), "%s  z%.1f", ri >= 0 ? g_app.regions[ri].name : "", M.zoom);
        if (d2_text_width(buf, 1) > room) ui_fit(buf, sizeof(buf), ri >= 0 ? g_app.regions[ri].name : "", room);
        hud_status_bar_badge(buf, badge, live ? COL_OK : ui_accent());
    }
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
        d2_rect(SCR_W - w - 8, SCR_H - 24, w + 8, 12, RGBA(255, 255, 255, 180));
        d2_text(SCR_W - w - 4, SCR_H - 22, attr, COL_TEXT_DIM, 1);
    }
    draw_hints();
    if (M.tp_kind != TP_NONE && !M.list_open && !M.menu.open) {
        char nm[40];
        float rx = SCR_W / 2.0f, ry = M.follow ? SCR_H / 2.0f - 10 : MAP_CY;   /* the hold ring sits on the crosshair */
        if (M.tp_kind == TP_REAL) snprintf(buf, sizeof(buf), "Hold " GLYPH_TRIANGLE " for 3D at your location");
        else if (M.tp_kind == TP_VIEW) {
            ui_fit(nm, sizeof(nm), g_app.zones[M.tp_zone].name, 210);
            snprintf(buf, sizeof(buf), "Hold " GLYPH_TRIANGLE " to teleport here (%s)", nm);
        } else if (gps_backend() == GPS_FIXED) snprintf(buf, sizeof(buf), "No 3D here - hold " GLYPH_TRIANGLE " to set your position");
        else snprintf(buf, sizeof(buf), "No 3D here - hold " GLYPH_TRIANGLE " for the nearest campus");
        hud_prompt_y(buf, M.tp_kind == TP_OUTSIDE ? COL_TEXT_DIM : ui_accent(), PROMPT_Y);
        if (M.tri_down && M.tri_time > 0.05f) {
            float f = M.tri_time / TP_HOLD_S;
            d2_circle(rx, ry, 24, RGBA(255, 255, 255, 170));
            d2_ring(rx, ry, 17, 23, f > 1 ? 1 : f, COL_CARDINAL);
            d2_text_center(rx, ry - 4, "TP", COL_CARDINAL, 1);
        }
    }
    draw_list();   /* draws nothing once its close easing is done */
    if (!appearance_active() && !credits_is_open()) opt_draw(&M.menu);
    appearance_draw();
    credits_draw();
    hud_overlays();
    d2_flush();
}
