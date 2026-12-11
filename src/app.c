#include "app.h"
#include "core/json.h"
#include "travel/tmath.h"
#include "travel/destinations.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

App g_app;

const char *app_path(const char *rel) {
    static char buf[4][320];
    static int i;
    char *b = buf[i++ & 3];
    if (!strncmp(rel, "data/", 5)) rel += 5;   /* config values may say data/sim/walk.gpx */
    snprintf(b, sizeof(buf[0]), "%s%s", g_app.data_dir, rel);
    return b;
}

void app_toast(const char *msg) {
    snprintf(g_app.toast, sizeof(g_app.toast), "%s", msg);
    g_app.toast_until = g_app.now + 2.5;
}

static void copy(char *d, size_t n, const char *s) {
    if (!s) s = "";
    strncpy(d, s, n - 1);
    d[n - 1] = 0;
}

static void set_error(const char *fmt, const char *a, const char *b) {
    if (g_app.error[0]) return;  /* keep the first one */
    snprintf(g_app.error, sizeof(g_app.error), fmt, a, b);
    plat_log("error: %s", g_app.error);
}

static int g_slots_dropped;   /* catalogue rows the last load had no MAX_* slot for (app_slots_dropped) */

/* A loader loop stopped at its slot limit with `rest` still unread: log every row it drops, never silently. */
static void slots_full(const char *what, int max, const JNode *rest) {
    int n = 0;
    for (; rest; rest = rest->next) n++;
    if (!n) return;
    g_slots_dropped += n;
    plat_log("data: %s: %d row(s) past the %d-slot limit DROPPED (raise the MAX_* in app.h)", what, n, max);
}

int app_slots_dropped(void) { return g_slots_dropped; }

uint32_t app_parse_color(const char *hex, uint32_t def) {
    unsigned v;
    if (!hex || hex[0] != '#' || strlen(hex) < 7) return def;
    v = (unsigned)strtoul(hex + 1, NULL, 16);
    return 0xff000000u | ((v & 0xff) << 16) | (v & 0xff00) | ((v >> 16) & 0xff);
}

#define NICONS 11
static const char *const ICON_NAMES[NICONS] = {"pin", "star", "food", "book", "flag", "home", "heart", "university",
                                               "dorm", "tree", "art"};
static int icon_from_name(const char *s) {
    int i;
    for (i = 0; s && i < NICONS; i++) if (!strcmp(s, ICON_NAMES[i])) return i;
    return ICON_PIN;
}
static const char *icon_name(int i) { return i >= 0 && i < NICONS ? ICON_NAMES[i] : "pin"; }

/* Landmark category groups (app.h LMC_*): the tiered sets' categories plus the older free-form ones. */
static const struct { const char *cat; int lmc; } LM_CATS[] = {
    {"landmark", LMC_LANDMARK}, {"dorm", LMC_DORM}, {"dining", LMC_DINING}, {"food", LMC_DINING},
    {"athletics", LMC_ATHLETICS}, {"sports", LMC_ATHLETICS}, {"academic", LMC_ACADEMIC}, {"study", LMC_ACADEMIC},
    {"outdoors", LMC_OUTDOORS}, {"park", LMC_OUTDOORS}, {"art", LMC_ART},
};
int app_lm_cat(const Landmark *l) {
    size_t i;
    for (i = 0; i < sizeof(LM_CATS) / sizeof(LM_CATS[0]); i++) if (!strcmp(l->category, LM_CATS[i].cat)) return LM_CATS[i].lmc;
    return LMC_OTHER;
}
const char *app_lm_cat_label(int lmc) {
    static const char *const L[LMC_COUNT] = {"Landmark", "Dorm", "Dining", "Athletics", "Academic", "Outdoors",
                                             "Art", "Other"};
    return lmc >= 0 && lmc < LMC_COUNT ? L[lmc] : "Other";
}
/* Default icon / colour of a category when a file leaves them out (tools/build_landmarks.py CAT_STYLE). */
static int cat_icon(int lmc) {
    static const int I[LMC_COUNT] = {ICON_STAR, ICON_DORM, ICON_FOOD, ICON_FLAG, ICON_BOOK, ICON_TREE, ICON_ART, ICON_PIN};
    return I[lmc];
}
static uint32_t cat_color(int lmc) {
    static const char *const C[LMC_COUNT] = {"#c8961e", "#8c5a9e", "#c0622a", "#a3262a", "#2f5f9e", "#3f8a3f",
                                             "#b0407a", "#aa1515"};
    return app_parse_color(C[lmc], 0xff1515aau);
}

static int file_exists(const char *path) {
    PlatFile *f = plat_fopen(path);
    if (!f) return 0;
    plat_fclose(f);
    return 1;
}

static void read_tier_fields(Landmark *l, JNode *it) {
    double t = json_num(json_get(it, "tier"), 0), r = json_num(json_get(it, "radius"), 0);
    copy(l->shortname, sizeof(l->shortname), json_str(json_get(it, "short"), ""));
    copy(l->blurb, sizeof(l->blurb), json_str(json_get(it, "blurb"), ""));
    l->tier = t >= 1 && t <= 3 ? (int)t : 0;
    l->radius = r > 0 && r < 5000 ? (float)r : 0.0f;
}

int app_latlon_ok(double lat, double lon) {
    return isfinite(lat) && isfinite(lon) && fabs(lat) <= 90.0 && fabs(lon) <= 180.0;
}

/* Your own (or private) pin a zone-set entry should be merged into: same name and within LM_MERGE_M.
 * Entries from other zone sets and universities never merge: two campuses' "Main Quad" stay two rows. */
static int lm_merge_target(const char *name, double lat, double lon) {
    int i;
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *p = &g_app.lm[i];
        if ((p->src != LM_USER && p->src != LM_PRIVATE) || strcmp(p->name, name)) continue;
        if (geo_distance_m(p->lat, p->lon, lat, lon) <= LM_MERGE_M) return i;
    }
    return -1;
}

/* Parse one landmarks file and append its entries with the given source. Missing file: -1, no error.
 * A zone set (LM_ZONE, zone index zi) entry whose name matches one of your own pins within LM_MERGE_M is
 * merged into that pin instead: yours keeps its position, icon and colour and gains the tier, radius, short
 * name, blurb (and the category when it had none). Rows without a numeric, in-range lat/lon are skipped
 * (logged); the rest of the file still loads. */
static int load_landmarks_file(const char *rel, int src, int zi) {
    int bad = 0;
    char *text = plat_load_file(app_path(rel), NULL);
    JDoc d;
    JNode *arr, *it;
    if (!text) return -1;
    if (json_parse(&d, text) != 0) {
        char m[64];
        snprintf(m, sizeof(m), "%s at byte %d", d.error, d.err_pos);
        set_error("%s: %s", rel, m);
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    arr = json_get(d.root, "landmarks");
    if (arr && arr->type != J_ARR) { plat_log("%s: \"landmarks\" is not an array (ignored)", rel); arr = NULL; }
    for (it = arr ? arr->child : NULL; it && g_app.nlm < MAX_LANDMARKS; it = it->next) {
        Landmark *l = &g_app.lm[g_app.nlm];
        JNode *la = it->type == J_OBJ ? json_get(it, "lat") : NULL, *lo = it->type == J_OBJ ? json_get(it, "lon") : NULL;
        if (!la || !lo || la->type != J_NUM || lo->type != J_NUM || !app_latlon_ok(la->num, lo->num)) { bad++; continue; }
        if (src == LM_ZONE) {
            int prev = lm_merge_target(json_str(json_get(it, "name"), ""), la->num, lo->num);
            if (prev >= 0) {
                Landmark *p = &g_app.lm[prev];
                read_tier_fields(p, it);
                if (!p->category[0]) copy(p->category, sizeof(p->category), json_str(json_get(it, "category"), ""));
                continue;
            }
        }
        memset(l, 0, sizeof(*l));
        copy(l->name, sizeof(l->name), json_str(json_get(it, "name"), "Unnamed"));
        copy(l->category, sizeof(l->category), json_str(json_get(it, "category"), ""));
        copy(l->note, sizeof(l->note), json_str(json_get(it, "note"), ""));
        copy(l->where, sizeof(l->where), json_str(json_get(it, "where"), ""));
        read_tier_fields(l, it);
        l->lat = json_num(la, 0);
        l->lon = json_num(lo, 0);
        {   /* a tiered entry without an icon/colour takes its category's */
            const char *ic = json_str(json_get(it, "icon"), NULL), *co = json_str(json_get(it, "color"), NULL);
            int lmc = app_lm_cat(l);
            l->icon = ic ? icon_from_name(ic) : l->tier ? cat_icon(lmc) : ICON_PIN;
            l->color = app_parse_color(co, l->tier ? cat_color(lmc) : 0xff1515aau);
        }
        /* tier 3 entries are map pins only: no floating 3D label unless the file says so */
        l->show3d = json_bool(json_get(it, "show3d"), l->tier != 3);
        l->src = src;
        l->zid = src == LM_ZONE ? zi + 1 : 0;
        g_app.nlm++;
    }
    if (g_app.nlm >= MAX_LANDMARKS) slots_full(rel, MAX_LANDMARKS, it);
    if (bad) plat_log("%s: skipped %d landmark row(s) without a usable lat/lon", rel, bad);
    json_free(&d);
    plat_free_aligned(text);
    return 0;
}

/* Short map label from a name: the uppercase initials ("Georgia Institute of Technology" -> "GIT"). */
static void initials(char *out, size_t n, const char *name) {
    size_t k = 0;
    int start = 1;
    for (; *name && k + 1 < n && k < 5; name++) {
        unsigned char ch = (unsigned char)*name;
        if (ch == ' ' || ch == '-') { start = 1; continue; }
        if (start && ch >= 'A' && ch <= 'Z') out[k++] = (char)ch;
        start = 0;
    }
    out[k] = 0;
}

/* Asset IDs are path components and must fit their runtime fields including the NUL. */
static int valid_id(const char *id, size_t capacity) {
    size_t i;
    for (i = 0; i < capacity && id[i]; i++) {
        char c = id[i];
        if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) continue;
        if (i == 0 || (c != '_' && c != '-')) return 0;
    }
    return i > 0 && i < capacity;
}

static void copy_id(char *dest, size_t capacity, const char *id) {
    if (valid_id(id, capacity)) copy(dest, capacity, id);
}

/* Campus listing gate (docs/UNIVERSITIES.md "Listing a campus"). A universities.json row with
 * "listed": false is a campus that isn't perfected yet: the app drops it as if it were absent (no marker,
 * picker row, zone outline, minimap pin, TP prompt or GPS zone detection). A row without the key is listed
 * (older data, fixtures). [debug] show_unlisted_campuses = 1 or PN_SHOW_UNLISTED=1 loads them anyway, for
 * agents' test harnesses; PN_SHOW_UNLISTED=0 forces the gate on. */
int app_show_unlisted(void) {
    const char *e = getenv("PN_SHOW_UNLISTED");
    if (e && *e) return strcmp(e, "0") != 0;
    return g_app.cfg.show_unlisted;
}
/* A row is listed when its "listed" key says so (no key: listed), or, in a personal install, when its id is in
 * [campuses] preview (config.h). PN_SHOW_UNLISTED, when set, overrides everything: 1 shows every campus,
 * 0 is the player's public view (the preview list is ignored too). */
static int entry_listed(const JNode *row, const char *id) {
    const char *e = getenv("PN_SHOW_UNLISTED");
    if (json_bool(json_get(row, "listed"), 1)) return 1;
    if (e && *e) return strcmp(e, "0") != 0;
    return g_app.cfg.show_unlisted || config_preview_has(&g_app.cfg, id);
}

static int g_unlisted;   /* unlisted universities hidden by the last load (for the log line) */

/* Before anything links to them: drop the public lite zones (category "university") of unlisted schools,
 * found by the row's "zone" and by the u_<id> convention, and their map regions unless a kept zone (a full
 * campus or a private home) sits in that region. Full campus zones such as Stanford and homes never drop. */
static void hide_unlisted(void) {
    unsigned char dropz[MAX_ZONES] = {0}, dropr[MAX_REGIONS] = {0}, used[MAX_REGIONS] = {0};
    char *text;
    JDoc d;
    JNode *arr, *it;
    int i, n;
    g_unlisted = 0;
    if (app_show_unlisted() || !(text = plat_load_file(app_path("universities.json"), NULL))) return;
    if (json_parse(&d, text) == 0 && (arr = json_get(d.root, "universities")) && arr->type == J_ARR) {
        for (it = arr->child; it; it = it->next) {
            const char *id = it->type == J_OBJ ? json_str(json_get(it, "id"), "") : "", *ids[3];
            char own[40];
            int k;
            if (!*id || entry_listed(it, id)) continue;
            snprintf(own, sizeof(own), "u_%s", id);
            ids[0] = own;
            ids[1] = json_str(json_get(it, "zone"), "");
            ids[2] = json_str(json_get(it, "region"), "");
            for (k = 0; k < 3; k++) {
                int zi = *ids[k] ? app_zone_by_id(ids[k]) : -1, ri = app_region_by_id(ids[k]);
                if (zi >= 0 && !g_app.zones[zi].priv && !strcmp(g_app.zones[zi].category, "university")) dropz[zi] = 1;
                if (ri >= 0 && !g_app.regions[ri].priv) dropr[ri] = 1;
            }
            g_unlisted++;
        }
    }
    json_free(&d);
    plat_free_aligned(text);
    for (i = 0; i < g_app.nzones; i++)
        if (!dropz[i] && g_app.zones[i].region >= 0) used[g_app.zones[i].region] = 1;
    for (i = n = 0; i < g_app.nzones; i++)
        if (!dropz[i]) { if (n != i) g_app.zones[n] = g_app.zones[i]; n++; }
    g_app.nzones = n;
    for (i = n = 0; i < g_app.nregions; i++)
        if (!dropr[i] || used[i]) { if (n != i) g_app.regions[n] = g_app.regions[i]; n++; }
    g_app.nregions = n;
}

/* data/universities.json (optional): g_app.uni[] plus one LM_UNI landmark each. */
static void load_universities(void) {
    char *text = plat_load_file(app_path("universities.json"), NULL);
    JDoc d;
    JNode *arr, *it, *n;
    g_app.nuni = 0;
    if (!text) return;
    if (json_parse(&d, text) != 0) {
        plat_log("universities.json: %s at byte %d (ignored)", d.error, d.err_pos);
        json_free(&d);
        plat_free_aligned(text);
        return;
    }
    arr = json_get(d.root, "universities");
    for (it = arr ? arr->child : NULL; it && g_app.nuni < MAX_UNIS; it = it->next) {
        University *u = &g_app.uni[g_app.nuni];
        JNode *la = json_get(it, "lat"), *lo = json_get(it, "lon");
        const char *id = json_str(json_get(it, "id"), "");
        if (!la || !lo || it->type != J_OBJ) continue;
        if (!valid_id(id, sizeof(u->id)) || id[0] < 'a' || id[0] > 'z') {
            plat_log("universities.json: invalid university ID");
            continue;
        }
        if (!entry_listed(it, id)) continue;   /* not perfected yet: no marker, no picker row (app_show_unlisted) */
        memset(u, 0, sizeof(*u));
        copy(u->id, sizeof(u->id), id);
        copy(u->name, sizeof(u->name), json_str(json_get(it, "name"), u->id));
        copy(u->where, sizeof(u->where), json_str(json_get(it, "where"), ""));
        copy(u->abbr, sizeof(u->abbr), json_str(json_get(it, "abbr"), ""));
        if (!u->abbr[0]) initials(u->abbr, sizeof(u->abbr), u->name);
        copy(u->airport, sizeof(u->airport), json_str(json_get(it, "airport"), ""));
        copy_id(u->zone_id, sizeof(u->zone_id), json_str(json_get(it, "zone"), ""));
        copy_id(u->region_id, sizeof(u->region_id), json_str(json_get(it, "region"), ""));
        u->lat = json_num(la, 0);
        u->lon = json_num(lo, 0);
        if (!(u->lat >= -90 && u->lat <= 90 && u->lon >= -180 && u->lon <= 180)) continue;
        n = json_get(it, "airport_ll");
        if (n && n->type == J_ARR && n->n >= 2) {
            u->has_airport_ll = 1;
            u->airport_lat = json_num(json_at(n, 0), 0);
            u->airport_lon = json_num(json_at(n, 1), 0);
        }
        n = json_get(it, "colors");
        u->color = app_parse_color(json_str(json_at(n, 0), NULL), 0xff1515aau);
        u->color2 = app_parse_color(json_str(json_at(n, 1), NULL), 0xffffffffu);
        u->zone = app_zone_by_id(u->zone_id[0] ? u->zone_id : NULL);
        if (u->zone >= 0 && g_app.zones[u->zone].travel_only) u->zone = -1;
        if (u->zone < 0) u->zone = app_zone_at(u->lat, u->lon);   /* e.g. a full campus zone that holds it */
        u->region = -1;
        {
            int zi, full = -1;
            /* A full campus zone (zone.json category "campus", e.g. stanford in paloalto) around the school
             * wins over a lite university zone: the school links it, so the picker shows one Stanford row
             * in Universities and no separate "Campus" entry (travel_destinations_load). */
            for (zi = 0; zi < g_app.nzones && full < 0; zi++)
                if (!g_app.zones[zi].travel_only && app_zone_group(zi) == CAT_OTHER && g_app.zones[zi].npoly >= 3 &&
                    geo_point_in_poly(u->lat, u->lon, g_app.zones[zi].poly, g_app.zones[zi].npoly)) full = zi;
            if (full >= 0 && full != u->zone) { u->zone = full; u->region = g_app.zones[full].region; }
            if (u->region < 0) u->region = app_region_by_id(u->region_id);
            if (u->region < 0 && u->zone >= 0) u->region = g_app.zones[u->zone].region;
        }
        u->lm = -1;
        if (g_app.nlm < MAX_LANDMARKS) {
            Landmark *l = &g_app.lm[g_app.nlm];
            memset(l, 0, sizeof(*l));
            copy(l->name, sizeof(l->name), u->name);
            copy(l->category, sizeof(l->category), "university");
            copy(l->where, sizeof(l->where), u->where);
            copy(l->abbr, sizeof(l->abbr), u->abbr);
            l->lat = u->lat;
            l->lon = u->lon;
            l->icon = ICON_UNI;
            l->color = u->color;
            l->color2 = u->color2;
            l->show3d = 1;
            l->src = LM_UNI;
            u->lm = g_app.nlm++;
        }
        g_app.nuni++;
    }
    {   /* rows past MAX_UNIS: only the ones this load would show count as dropped */
        int over = 0;
        for (; it; it = it->next)
            over += it->type == J_OBJ && entry_listed(it, json_str(json_get(it, "id"), ""));
        if (over) {
            g_slots_dropped += over;
            plat_log("data: universities.json: %d row(s) past the %d-slot limit DROPPED (raise MAX_UNIS in app.h)",
                     over, MAX_UNIS);
        }
    }
    json_free(&d);
    plat_free_aligned(text);
}

int app_load_landmarks(void) {
    int r;
    g_app.nlm = 0;
    r = load_landmarks_file("landmarks.json", LM_USER, -1);
    load_landmarks_file("private/landmarks.json", LM_PRIVATE, -1);   /* the private overlay, if present */
    {   /* each zone's tiered set, if it has one: data/landmarks/<zone>.json (private zones: under private/) */
        int zi;
        char rel[96];
        for (zi = 0; zi < g_app.nzones; zi++) {
            snprintf(rel, sizeof(rel), "%slandmarks/%s.json", g_app.zones[zi].priv ? "private/" : "", g_app.zones[zi].id);
            load_landmarks_file(rel, LM_ZONE, zi);
        }
    }
    load_universities();
    return r;
}

int app_lm_group(const Landmark *l) {
    if (l->src == LM_UNI || !strcmp(l->category, "university")) return CAT_UNI;
    if (!strcmp(l->category, "home") || l->icon == ICON_HOME) return CAT_HOME;
    return CAT_OTHER;
}

int app_zone_group(int zi) {
    const char *c = g_app.zones[zi].category;
    if (!strcmp(c, "home")) return CAT_HOME;
    if (!strcmp(c, "university")) return CAT_UNI;
    return CAT_OTHER;
}

int app_zone_airport(int zi, double *lat, double *lon) {
    const ZoneInfo *z;
    if (zi < 0 || zi >= g_app.nzones) return 0;
    z = &g_app.zones[zi];
    if (z->has_airport_ll) { *lat = z->airport_lat; *lon = z->airport_lon; return 1; }
    return airport_lookup(z->airport, NULL, lat, lon);
}

int app_save_landmarks(void) {
    int cap = 256 + g_app.nlm * 400, len = 0, i, r, last = -1;
    char *b = malloc(cap);
    if (!b) return -1;
    for (i = 0; i < g_app.nlm; i++) if (g_app.lm[i].src == LM_USER) last = i;
#define CAT(s) len += snprintf(b + len, len < cap ? cap - len : 0, "%s", s)
    CAT("{ \"landmarks\": [\n");
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        char tmp[96];
        uint32_t c = l->color;
        if (l->src != LM_USER) continue;   /* private and generated entries never reach the public file */
        CAT("  { \"name\": ");
        len = json_escape(b, cap, len, l->name);
        snprintf(tmp, sizeof(tmp), ", \"lat\": %.6f, \"lon\": %.6f", l->lat, l->lon);
        CAT(tmp);
        if (l->category[0]) { CAT(", \"category\": "); len = json_escape(b, cap, len, l->category); }
        snprintf(tmp, sizeof(tmp), ", \"icon\": \"%s\", \"color\": \"#%02x%02x%02x\"", icon_name(l->icon),
                 (unsigned)(c & 0xff), (unsigned)((c >> 8) & 0xff), (unsigned)((c >> 16) & 0xff));
        CAT(tmp);
        if (l->note[0]) { CAT(", \"note\": "); len = json_escape(b, cap, len, l->note); }
        if (l->where[0]) { CAT(", \"where\": "); len = json_escape(b, cap, len, l->where); }
        CAT(l->show3d ? ", \"show3d\": true }" : ", \"show3d\": false }");
        CAT(i < last ? ",\n" : "\n");
    }
    CAT("] }\n");
#undef CAT
    r = len < cap ? plat_write_file(app_path("landmarks.json"), b, (size_t)len) : -1;
    free(b);
    return r;
}

static uint32_t rgb_arr(const JNode *a, uint32_t def) {
    if (!a || a->type != J_ARR || a->n < 3) return def;
    return 0xff000000u | ((uint32_t)json_num(json_at(a, 2), 0) << 16) | ((uint32_t)json_num(json_at(a, 1), 0) << 8) |
           (uint32_t)json_num(json_at(a, 0), 0);
}

static int load_zone(const char *id, int priv) {
    ZoneInfo *z = &g_app.zones[g_app.nzones];
    char rel[112], *text;
    JDoc d;
    JNode *r, *n, *it;
    int i;
    memset(z, 0, sizeof(*z));
    snprintf(rel, sizeof(rel), "%szones/%s/zone.json", priv ? "private/" : "", id);
    text = plat_load_file(app_path(rel), NULL);
    if (!text) { set_error("missing %s%s", app_path(rel), ""); return -1; }
    if (json_parse(&d, text) != 0) {
        set_error("%s: %s", rel, d.error);
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    r = d.root;
    if ((int)json_num(json_get(r, "format"), 1) != 1) set_error("%s: unsupported format%s", rel, "");
    if (strcmp(id, json_str(json_get(r, "id"), id))) {
        set_error("%s: ID differs from manifest%s", rel, "");
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    copy(z->id, sizeof(z->id), id);
    copy(z->name, sizeof(z->name), json_str(json_get(r, "name"), id));
    snprintf(z->dir, sizeof(z->dir), "%szones/%s/", priv ? "private/" : "", id);
    z->priv = priv;
    z->travel_only = json_bool(json_get(r, "travel_only"), 0);
    if (!priv && !entry_listed(r, id)) {
        json_free(&d);
        plat_free_aligned(text);
        return 0;
    }
    n = json_get(r, "origin");
    z->origin_lat = json_num(json_at(n, 0), 37.4274);
    z->origin_lon = json_num(json_at(n, 1), -122.1702);
    z->y_ref_m = (float)json_num(json_get(r, "y_ref_m"), 0);
    z->terrain_mesh_m = (float)json_num(json_get(r, "terrain_mesh_m"), 0);
    if (!(z->terrain_mesh_m >= 0 && z->terrain_mesh_m <= 256)) z->terrain_mesh_m = 0;
    z->paint_lift_m = (float)json_num(json_get(r, "paint_lift_m"), 0.15);
    if (!(z->paint_lift_m >= 0 && z->paint_lift_m <= 1)) z->paint_lift_m = 0.15f;
    n = json_get(r, "polygon");
    for (it = n ? n->child : NULL; it && z->npoly < MAX_POLY; it = it->next) {
        z->poly[z->npoly * 2] = json_num(json_at(it, 0), 0);
        z->poly[z->npoly * 2 + 1] = json_num(json_at(it, 1), 0);
        z->npoly++;
    }
    z->chunk_size = (int)json_num(json_get(r, "chunk_size"), 128);
    if (z->chunk_size <= 0) z->chunk_size = 128;
    n = json_get(r, "chunk_range");
    for (i = 0; i < 4; i++) z->chunk_range[i] = (int)json_num(json_at(n, i), i < 2 ? -8 : 8);
    copy(z->pak, sizeof(z->pak), json_str(json_get(r, "pak"), "chunks.pak"));
    copy(z->height, sizeof(z->height), json_str(json_get(r, "height"), "height.bin"));
    z->sky = rgb_arr(json_get(r, "sky_rgb"), 0xfff0c896u);
    z->fog = rgb_arr(json_get(r, "fog_rgb"), 0xffebdcc8u);
    z->fog_start = (float)json_num(json_get(r, "fog_start"), 120);
    z->fog_end = (float)json_num(json_get(r, "fog_end"), 260);
    n = json_get(r, "default_spawn");
    for (i = 0; i < 3; i++) z->spawn[i] = (float)json_num(json_at(n, i), 0);
    n = json_get(r, "vehicles");
    for (it = n && n->type == J_ARR ? n->child : NULL;
         it && z->nvehicles < MAX_ZONE_VEHICLES; it = it->next) {
        if (!model_placement(&z->vehicles[z->nvehicles], it)) z->nvehicles++;
    }
    geo_zone_init(&z->geo, z->origin_lat, z->origin_lon);
    copy(z->style, sizeof(z->style), json_str(json_get(r, "style"), ""));
    copy_id(z->region_id, sizeof(z->region_id), json_str(json_get(r, "region"), ""));
    copy(z->airport, sizeof(z->airport), json_str(json_get(r, "airport"), ""));
    copy(z->category, sizeof(z->category), json_str(json_get(r, "category"), "campus"));
    copy(z->where, sizeof(z->where), json_str(json_get(r, "where"), ""));
    n = json_get(r, "airport_ll");
    if (n && n->type == J_ARR && n->n >= 2) {
        z->has_airport_ll = 1;
        z->airport_lat = json_num(json_at(n, 0), 0);
        z->airport_lon = json_num(json_at(n, 1), 0);
    }
    n = json_get(r, "home");
    if (n && n->type == J_ARR && n->n >= 2) {
        z->has_home = 1;
        z->home_lat = json_num(json_at(n, 0), z->origin_lat);
        z->home_lon = json_num(json_at(n, 1), z->origin_lon);
    }
    z->region = -1;
    json_free(&d);
    plat_free_aligned(text);
    g_app.nzones++;
    return 0;
}

static int load_region(const char *id, int priv) {
    RegionInfo *g = &g_app.regions[g_app.nregions];
    char rel[112], *text;
    JDoc d;
    JNode *r, *n, *it;
    int i;
    memset(g, 0, sizeof(*g));
    snprintf(rel, sizeof(rel), "%sregions/%s/region.json", priv ? "private/" : "", id);
    text = plat_load_file(app_path(rel), NULL);
    if (!text) { set_error("missing %s%s", app_path(rel), ""); return -1; }
    if (json_parse(&d, text) != 0) {
        set_error("%s: %s", rel, d.error);
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    r = d.root;
    if (strcmp(id, json_str(json_get(r, "id"), id))) {
        set_error("%s: ID differs from manifest%s", rel, "");
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    copy(g->id, sizeof(g->id), id);
    copy(g->name, sizeof(g->name), json_str(json_get(r, "name"), id));
    snprintf(g->dir, sizeof(g->dir), "%sregions/%s/", priv ? "private/" : "", id);
    g->priv = priv;
    copy(g->pak, sizeof(g->pak), json_str(json_get(r, "pak"), "tiles.pak"));
    copy(g->attribution, sizeof(g->attribution), json_str(json_get(r, "attribution"), "\xc2\xa9 OpenStreetMap contributors"));
    n = json_get(r, "bbox");
    for (i = 0; i < 4; i++) g->bbox[i] = json_num(json_at(n, i), 0);
    geo_to_tile(g->bbox[3], g->bbox[0], 0, &g->tile_bounds[0], &g->tile_bounds[1]);
    geo_to_tile(g->bbox[1], g->bbox[2], 0, &g->tile_bounds[2], &g->tile_bounds[3]);
    n = json_get(r, "data_zooms");
    for (it = n ? n->child : NULL; it && g->ndz < 8; it = it->next) {
        double z = json_num(it, -1);
        if (z >= 0 && z <= 22) g->data_zooms[g->ndz++] = (int)z;   /* tile x/y are shifted by the zoom */
    }
    if (!g->ndz) g->data_zooms[g->ndz++] = 14;
    g->min_zoom = (float)json_num(json_get(r, "min_view_zoom"), 11);
    g->max_zoom = (float)json_num(json_get(r, "max_view_zoom"), 19);
    if (!(g->min_zoom >= 1 && g->min_zoom <= 22)) g->min_zoom = 11;
    if (!(g->max_zoom >= g->min_zoom && g->max_zoom <= 22)) g->max_zoom = g->min_zoom > 19 ? g->min_zoom : 19;
    for (i = 0; i < g->ndz; i++)   /* a data zoom more than 6 levels below the view would mean thousands of tiles */
        if (g->data_zooms[i] < (int)g->min_zoom - 6) g->data_zooms[i] = (int)g->min_zoom - 6 < 0 ? 0 : (int)g->min_zoom - 6;
    json_free(&d);
    plat_free_aligned(text);
    g_app.nregions++;
    return 0;
}

/* Load the regions and zones one manifest lists. The private overlay's entries resolve under private/. */
static void load_manifest(const char *rel, int priv) {
    char *text = plat_load_file(app_path(rel), NULL);
    JDoc d;
    JNode *n, *it;
    if (!text) {
        if (!priv) set_error("No map data: missing %s", app_path(rel), "");   /* the overlay is optional */
        return;
    }
    if (json_parse(&d, text) != 0) {
        set_error("%s: %s", rel, d.error);
    } else {
        if ((int)json_num(json_get(d.root, "format"), 1) != 1) set_error("%s: unsupported format%s", rel, "");
        n = json_get(d.root, "regions");
        for (it = n ? n->child : NULL; it && g_app.nregions < MAX_REGIONS; it = it->next) {
            if (it->type != J_STR) continue;
            if (!valid_id(it->str, sizeof(g_app.regions[0].id)))
                set_error("%s: invalid region ID%s", rel, "");
            else if (app_region_by_id(it->str) >= 0)
                plat_log("%s: duplicate region ID %s (keeping first definition)", rel, it->str);
            else load_region(it->str, priv);
        }
        if (g_app.nregions >= MAX_REGIONS) slots_full("manifest regions", MAX_REGIONS, it);
        n = json_get(d.root, "zones");
        for (it = n ? n->child : NULL; it && g_app.nzones < MAX_ZONES; it = it->next) {
            if (it->type != J_STR) continue;
            if (!valid_id(it->str, sizeof(g_app.zones[0].id)))
                set_error("%s: invalid zone ID%s", rel, "");
            else if (app_zone_by_id(it->str) >= 0)
                plat_log("%s: duplicate zone ID %s (keeping first definition)", rel, it->str);
            else load_zone(it->str, priv);
        }
        if (g_app.nzones >= MAX_ZONES) slots_full("manifest zones", MAX_ZONES, it);
    }
    json_free(&d);
    plat_free_aligned(text);
}

static int no_route = -1;   /* the map asks every frame: probe a zone without a route only once */

/* link zones to regions: the "region" key, else the region whose bbox holds the zone origin */
static void link_zone_regions(void) {
    int zi;
    for (zi = 0; zi < g_app.nzones; zi++) {
        ZoneInfo *z = &g_app.zones[zi];
        z->region = app_region_by_id(z->region_id);
        if (z->region < 0) z->region = app_region_at(z->origin_lat, z->origin_lon);
    }
}

int app_load_data(void) {
    g_app.nregions = g_app.nzones = 0;
    g_slots_dropped = 0;
    no_route = -1;
    load_manifest("manifest.json", 0);
    if (file_exists(app_path("private/manifest.json"))) load_manifest("private/manifest.json", 1);
    link_zone_regions();
    hide_unlisted();       /* campuses not yet listed (universities.json "listed": false) */
    link_zone_regions();   /* indices moved */
    app_load_landmarks();
    travel_destinations_load();   /* the travel picker and the flights read this list */
    {
        int i, np = 0;
        for (i = 0; i < g_app.nzones; i++) np += g_app.zones[i].priv;
        for (i = 0; i < g_app.nregions; i++) np += g_app.regions[i].priv;
        plat_log("data: %s  regions=%d zones=%d landmarks=%d universities=%d%s", g_app.data_dir, g_app.nregions,
                 g_app.nzones, g_app.nlm, g_app.nuni, np ? "  (private overlay loaded)" : "");
        if (g_unlisted) plat_log("data: %d unlisted campus(es) hidden ([debug] show_unlisted_campuses = 1 shows them)",
                                 g_unlisted);
        else if (app_show_unlisted()) plat_log("data: showing unlisted campuses (test override)");
        if (g_slots_dropped) {   /* on screen too: a campus missing from the picker must never be a mystery */
            char m[96];
            snprintf(m, sizeof(m), "Data: %d entries past the slot limits were dropped (see log)", g_slots_dropped);
            app_toast(m);
            g_app.toast_until = g_app.now + 12.0;
        }
        if (g_app.cfg.npreview || g_app.cfg.preview_dropped)
            plat_log("data: [campuses] preview lists %d campus(es)%s (personal install)", g_app.cfg.npreview,
                     g_app.cfg.preview_dropped ? ", some ids skipped (bad or past the limit)" : "");
    }
    return g_app.error[0] ? -1 : 0;
}

int app_zone_at(double lat, double lon) {
    int i;
    for (i = 0; i < g_app.nzones; i++)
        if (!g_app.zones[i].travel_only && g_app.zones[i].npoly >= 3 &&
            geo_point_in_poly(lat, lon, g_app.zones[i].poly, g_app.zones[i].npoly)) return i;
    return -1;
}

int app_zone_nearest(double lat, double lon, double *dist_m) {
    int zi, k, best_zi = -1;
    double best = 1e30;
    for (zi = 0; zi < g_app.nzones; zi++) {
        const ZoneInfo *z = &g_app.zones[zi];
        double d = geo_distance_m(lat, lon, z->origin_lat, z->origin_lon);
        if (z->travel_only || z->npoly < 3) continue;
        if (geo_point_in_poly(lat, lon, z->poly, z->npoly)) d = 0;
        else if (d < 100000) {   /* close enough for the zone's flat metres: distance to the outline */
            float px, pz;
            geo_zone_fwd(&z->geo, lat, lon, &px, &pz);
            for (k = 0, d = 1e30; k < z->npoly; k++) {
                int j = (k + 1) % z->npoly;
                float ax, az, bx, bz, ex, ez, l2, t, dx, dz;
                double e;
                geo_zone_fwd(&z->geo, z->poly[2 * k], z->poly[2 * k + 1], &ax, &az);
                geo_zone_fwd(&z->geo, z->poly[2 * j], z->poly[2 * j + 1], &bx, &bz);
                ex = bx - ax; ez = bz - az; l2 = ex * ex + ez * ez;
                t = l2 > 0 ? ((px - ax) * ex + (pz - az) * ez) / l2 : 0;
                t = t < 0 ? 0 : t > 1 ? 1 : t;
                dx = px - (ax + ex * t); dz = pz - (az + ez * t);
                e = sqrt((double)dx * dx + (double)dz * dz);
                if (e < d) d = e;
            }
        }
        if (d < best) { best = d; best_zi = zi; }
    }
    if (dist_m) *dist_m = best_zi >= 0 ? best : -1;
    return best_zi;
}

int app_real_zone(void) {
    static double la = 1e9, lo = 1e9;
    static int zi = -1, nz = -1;
    if (!g_app.fix.valid) return -1;
    if (nz != g_app.nzones || fabs(g_app.fix.lat - la) > 2e-5 || fabs(g_app.fix.lon - lo) > 2e-5) {   /* ~2 m */
        la = g_app.fix.lat;
        lo = g_app.fix.lon;
        nz = g_app.nzones;
        zi = app_zone_at(la, lo);
    }
    return zi;
}

int app_zone_by_id(const char *id) {
    int i;
    for (i = 0; id && i < g_app.nzones; i++) if (!strcmp(g_app.zones[i].id, id)) return i;
    return -1;
}

int app_region_by_id(const char *id) {
    int i;
    for (i = 0; id && *id && i < g_app.nregions; i++) if (!strcmp(g_app.regions[i].id, id)) return i;
    return -1;
}

static int region_boxes(double (*b)[4]) {
    int i;
    for (i = 0; i < g_app.nregions; i++) memcpy(b[i], g_app.regions[i].bbox, sizeof(b[i]));
    return g_app.nregions;
}
int app_region_at(double lat, double lon) {
    double b[MAX_REGIONS][4];
    return region_pick((const double (*)[4])b, region_boxes(b), lat, lon);
}
int app_region_near(double lat, double lon) {
    double b[MAX_REGIONS][4];
    return region_nearest((const double (*)[4])b, region_boxes(b), lat, lon);
}
int app_zone_in_region(int region) {
    int i;
    for (i = 0; region >= 0 && i < g_app.nzones; i++)
        if (!g_app.zones[i].travel_only && g_app.zones[i].region == region) return i;
    return -1;
}

char *app_place_name(char *out, int n, int zi, int ri) {
    const char *z = (zi >= 0 && zi < g_app.nzones) ? g_app.zones[zi].name : "";
    const char *r = (ri >= 0 && ri < g_app.nregions) ? g_app.regions[ri].name : "";
    if (n <= 0) return out;
    if (!*z || !*r || strcmp(z, r) == 0) snprintf(out, (size_t)n, "%s", *z ? z : r);
    else snprintf(out, (size_t)n, "%s, %s", z, r);
    return out;
}

void app_zone_home(int zi, double *lat, double *lon) {
    const ZoneInfo *z = &g_app.zones[zi];
    if (z->has_home) { *lat = z->home_lat; *lon = z->home_lon; }
    else geo_zone_inv(&z->geo, z->spawn[0], z->spawn[1], lat, lon);
}

int app_zone_arrival(int zi, float spawn[3], double *lat, double *lon) {
    const ZoneInfo *z = &g_app.zones[zi];
    int face_house = z->has_home && app_zone_group(zi) == CAT_HOME;
    memcpy(spawn, z->spawn, sizeof(z->spawn));
    if (face_house) {
        *lat = z->home_lat;
        *lon = z->home_lon;
        geo_zone_fwd(&z->geo, *lat, *lon, &spawn[0], &spawn[1]);
    } else geo_zone_inv(&z->geo, spawn[0], spawn[1], lat, lon);
    return face_house;
}

int app_sim_select_zone(int zi, int restart) {
    char rel[80];
    const char *p;
    if (!g_app.sim_auto || zi < 0 || zi >= g_app.nzones || zi == g_app.sim_zone || zi == no_route) return 0;
    snprintf(rel, sizeof(rel), "%ssim/%s.gpx", g_app.zones[zi].priv ? "private/" : "", g_app.zones[zi].id);
    p = app_path(rel);
    if (!file_exists(p)) { no_route = zi; return 0; }   /* no route for this zone (yet): keep the current one */
    no_route = -1;
    snprintf(g_app.sim_path, sizeof(g_app.sim_path), "%s", p);
    g_app.gps_opts.sim_gpx = g_app.sim_path;
    g_app.sim_zone = zi;
    plat_log("sim: route %s", g_app.sim_path);
    if (restart && gps_backend() == GPS_SIM) {
        g_app.gps_opts.sim_time_offset = 0;
        gps_start(GPS_SIM, &g_app.gps_opts);
        smooth_reset(&g_app.fix);
    }
    return 1;
}

void app_format_dist(double m, char *buf, int n) {
    if (g_app.cfg.metric) {
        if (m < 1000) snprintf(buf, n, "%d m", (int)(m + 0.5));
        else snprintf(buf, n, "%.1f km", m / 1000.0);
    } else {
        double ft = m * 3.28084;
        if (ft < 1000) snprintf(buf, n, "%d ft", (int)(ft / 10 + 0.5) * 10);
        else snprintf(buf, n, "%.1f mi", m / 1609.344);
    }
}

int app_switch_gps(int backend) {
    int r;
    g_app.gps_opts.fixed_lat = g_app.fix.valid ? g_app.fix.lat : g_app.cfg.fixed_lat;
    g_app.gps_opts.fixed_lon = g_app.fix.valid ? g_app.fix.lon : g_app.cfg.fixed_lon;
    r = gps_start(backend, &g_app.gps_opts);
    smooth_reset(&g_app.fix);
    snprintf(g_app.cfg.gps_backend, sizeof(g_app.cfg.gps_backend), "%s", gps_backend_name(backend));
    if (config_save_value(g_app.config_path, "gps", "backend", gps_backend_name(backend)) != 0)
        app_toast("Could not save config.ini");
    return r;
}
