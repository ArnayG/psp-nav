/* Favourites store (see favorites.h). No drawing here, so it is unit-tested (tests/test_overlay.c). */
#include "favorites.h"
#include "../app.h"
#include "../core/json.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static struct { char key[FAV_KEY]; signed char on; } g_fav[FAV_MAX];
static int g_nfav;

static int find(const char *key) {
    int i;
    for (i = 0; key && i < g_nfav; i++) if (!strcmp(g_fav[i].key, key)) return i;
    return -1;
}

static void set(const char *key, int on) {
    int i = find(key);
    if (!key || !key[0] || strlen(key) >= FAV_KEY) return;
    if (i < 0) {
        if (g_nfav >= FAV_MAX) return;
        i = g_nfav++;
        snprintf(g_fav[i].key, sizeof(g_fav[i].key), "%s", key);
    }
    g_fav[i].on = (signed char)(on != 0);
}

void fav_reset(void) { g_nfav = 0; }
int fav_count(void) { return g_nfav; }

int fav_get(const char *key, int def) {
    int i = find(key);
    return i >= 0 ? g_fav[i].on : def != 0;
}

int fav_toggle(const char *key, int def) {
    int on = !fav_get(key, def);
    set(key, on);
    return on;
}

int fav_load(const char *path) {
    char *text = plat_load_file(path, NULL);
    JDoc d;
    JNode *o, *it;
    fav_reset();
    if (!text) return -1;
    if (json_parse(&d, text) != 0) {
        plat_log("favorites: %s at byte %d (ignored)", d.error, d.err_pos);
        json_free(&d);
        plat_free_aligned(text);
        return -1;
    }
    o = json_get(d.root, "favorites");
    for (it = o && o->type == J_OBJ ? o->child : NULL; it; it = it->next)
        if (it->key && it->type == J_BOOL) set(it->key, it->num != 0);
    json_free(&d);
    plat_free_aligned(text);
    return 0;
}

int fav_save(const char *path, const char *dir) {
    int cap = 64 + g_nfav * (FAV_KEY * 2 + 16), len = 0, i, r;
    char *b = malloc((size_t)cap);
    if (!b) return -1;
    if (dir) plat_mkdir(dir);
    len += snprintf(b + len, (size_t)(cap - len), "{ \"format\": 1, \"favorites\": {");
    for (i = 0; i < g_nfav; i++) {
        len += snprintf(b + len, (size_t)(cap - len), "%s\n  ", i ? "," : "");
        len = json_escape(b, cap, len, g_fav[i].key);
        len += snprintf(b + len, (size_t)(cap - len), ": %s", g_fav[i].on ? "true" : "false");
    }
    len += snprintf(b + len, (size_t)(cap - len), "%s} }\n", g_nfav ? "\n" : " ");
    r = len < cap ? plat_write_file(path, b, (size_t)len) : -1;
    free(b);
    return r;
}

/* ---- landmarks ---- */
static int lm_uni(int li) {
    int k;
    for (k = 0; k < g_app.nuni; k++) if (g_app.uni[k].lm == li) return k;
    return -1;
}

static int lm_home_zone(int li) {
    const Landmark *l = &g_app.lm[li];
    int zi;
    if (app_lm_group(l) != CAT_HOME) return -1;
    for (zi = 0; zi < g_app.nzones; zi++) {
        const ZoneInfo *z = &g_app.zones[zi];
        if (!z->travel_only && app_zone_group(zi) == CAT_HOME && z->npoly >= 3 && geo_point_in_poly(l->lat, l->lon, z->poly, z->npoly)) return zi;
    }
    return -1;
}

void fav_lm_key(int li, char *out, int n) {
    int k, zi;
    if (n <= 0) return;
    out[0] = 0;
    if (li < 0 || li >= g_app.nlm) return;
    if ((k = lm_uni(li)) >= 0 && g_app.uni[k].id[0]) { snprintf(out, (size_t)n, "%s", g_app.uni[k].id); return; }
    if ((zi = lm_home_zone(li)) >= 0) { snprintf(out, (size_t)n, "%s", g_app.zones[zi].id); return; }
    snprintf(out, (size_t)n, "lm:%s", g_app.lm[li].name);
}

int fav_lm_default(int li) {
    int k;
    if (li < 0 || li >= g_app.nlm) return 0;
    if (app_lm_group(&g_app.lm[li]) == CAT_HOME) return 1;
    k = lm_uni(li);
    return k >= 0 && !strcmp(g_app.uni[k].id, FAV_DEFAULT_ID);
}

int fav_lm(int li) {
    char key[FAV_KEY];
    fav_lm_key(li, key, sizeof(key));
    return fav_get(key, fav_lm_default(li));
}

int fav_toggle_save(const char *key, int def, const char *name) {
    int on = fav_toggle(key, def);
    (void)name;   /* the row's star is the feedback; a toast would hide behind the picker */
    if (fav_save(app_path(FAV_FILE), app_path(FAV_DIR)) != 0) app_toast("Could not save data/user/favorites.json");
    return on;
}
