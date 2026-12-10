#include "config.h"
#include "../platform/plat.h"
#include <ctype.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void config_defaults(Config *c) {
    memset(c, 0, sizeof(*c));
    strcpy(c->gps_backend, "usb");
    strcpy(c->sim_gpx, "auto");
    c->smoothing = 0.35f;
    c->metric = 0;
    c->start_zoom = 15;
    c->walk_speed = 1.6f;
    c->sprint_speed = 5.5f;
    c->camera_first = 0;
    c->minimap = 1;
    c->fixed_lat = 37.4274;
    c->fixed_lon = -122.1702;
    phys_defaults(&c->tun);
    c->near_dist = 90;
    c->far_dist = 0;
    c->adaptive = 1;
    c->textures = 1;
    c->ambient = 1;
    strcpy(c->texture_set, "default");
    c->time_of_day = CONFIG_TOD_AUTO;
    c->volume = 100;
}

static const char *const TOD_NAMES[CONFIG_TOD_COUNT] = {"auto", "day", "evening", "night"};
const char *config_tod_name(int tod) { return TOD_NAMES[tod >= 0 && tod < CONFIG_TOD_COUNT ? tod : 0]; }
int config_tod_parse(const char *s) {
    int i;
    for (i = 0; s && i < CONFIG_TOD_COUNT; i++) if (!strcmp(s, TOD_NAMES[i])) return i;
    return CONFIG_TOD_AUTO;
}

static char *trim(char *s) {
    char *e;
    while (isspace((unsigned char)*s)) s++;
    e = s + strlen(s);
    while (e > s && isspace((unsigned char)e[-1])) *--e = 0;
    return s;
}

/* finite and inside [lo, hi] (rejects inf/nan/garbage); out-of-range values keep the default */
static int in_range(const char *v, double lo, double hi) {
    double d = atof(v);
    return d == d && d >= lo && d <= hi;
}

static void copy(char *dst, size_t n, const char *src) {
    strncpy(dst, src, n - 1);
    dst[n - 1] = 0;
}

int config_preview_has(const Config *c, const char *id) {
    int i;
    if (!id || !*id) return 0;
    for (i = 0; i < c->npreview; i++) if (!strcmp(c->preview[i], id)) return 1;
    return 0;
}

int config_preview_parse(Config *c, const char *v) {
    static const char ok[] = "abcdefghijklmnopqrstuvwxyz0123456789_-";
    c->npreview = c->preview_dropped = 0;
    while (v && *v) {
        size_t n, lead;
        v += strspn(v, " \t,");
        n = strcspn(v, ",");
        if (!n) break;
        lead = n;
        while (lead > 0 && isspace((unsigned char)v[lead - 1])) lead--;   /* trailing blanks before the comma */
        if (lead && lead < CONFIG_PREVIEW_ID && strspn(v, ok) >= lead && c->npreview < CONFIG_PREVIEW_MAX) {
            char id[CONFIG_PREVIEW_ID];
            memcpy(id, v, lead);
            id[lead] = 0;
            if (!config_preview_has(c, id)) memcpy(c->preview[c->npreview++], id, lead + 1);
        } else if (lead) c->preview_dropped++;
        v += n;
    }
    return c->npreview;
}

int config_load(Config *c, const char *path) {
    char *text = plat_load_file(path, NULL), *line, *next, sect[32] = "";
    if (!text) return -1;
    for (line = text; line && *line; line = next) {
        char *eq, *k, *v, *cm;
        next = strchr(line, '\n');
        if (next) *next++ = 0;
        cm = strpbrk(line, ";#");
        if (cm) *cm = 0;
        line = trim(line);
        if (*line == '[') {
            char *e = strchr(line, ']');
            if (e) *e = 0;
            copy(sect, sizeof(sect), line + 1);
            continue;
        }
        eq = strchr(line, '=');
        if (!eq) continue;
        *eq = 0;
        k = trim(line);
        v = trim(eq + 1);
        if (!strcmp(sect, "gps")) {
            if (!strcmp(k, "backend")) copy(c->gps_backend, sizeof(c->gps_backend), v);
            else if (!strcmp(k, "sim_gpx")) copy(c->sim_gpx, sizeof(c->sim_gpx), v);
            else if (!strcmp(k, "sim_start")) { if (in_range(v, 0, 1e7)) c->sim_start = atof(v); }
            else if (!strcmp(k, "smoothing")) { if (in_range(v, -1e9, 1e9)) c->smoothing = (float)atof(v); }
            else if (!strcmp(k, "fixed_lat")) { if (in_range(v, -85, 85)) c->fixed_lat = atof(v); }
            else if (!strcmp(k, "fixed_lon")) { if (in_range(v, -180, 180)) c->fixed_lon = atof(v); }
        } else if (!strcmp(sect, "ui")) {
            if (!strcmp(k, "units")) c->metric = !strcmp(v, "metric");
            else if (!strcmp(k, "start_zoom")) { if (in_range(v, 1, 22)) c->start_zoom = (float)atof(v); }
            else if (!strcmp(k, "minimap")) {
                if (!strcmp(v, "on")) c->minimap = 1;
                else if (!strcmp(v, "northup")) c->minimap = 2;
                else if (!strcmp(v, "off")) c->minimap = 0;
            }
            else if (!strcmp(k, "landmark_popups"))
                c->lm_popups = !strcmp(v, "off") ? 2 : !strcmp(v, "major") ? 1 : 0;
        } else if (!strcmp(sect, "gfx")) {
            if (!strcmp(k, "time_of_day")) c->time_of_day = config_tod_parse(v);
            else if (!strcmp(k, "near_dist")) { if (in_range(v, 0, 10000)) c->near_dist = (float)atof(v); }
            else if (!strcmp(k, "far_dist")) { if (in_range(v, 0, 100000)) c->far_dist = (float)atof(v); }
            else if (!strcmp(k, "adaptive")) c->adaptive = atof(v) != 0;
            else if (!strcmp(k, "ambient")) c->ambient = strcmp(v, "off") != 0 && strcmp(v, "0") != 0;
            else if (!strcmp(k, "textures")) {
                if (!strcmp(v, "on")) c->textures = 1;
                else if (!strcmp(v, "off")) c->textures = 0;
            } else if (!strcmp(k, "texture_set") && *v && strlen(v) < sizeof(c->texture_set) &&
                       v[strspn(v, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")] == 0)
                copy(c->texture_set, sizeof(c->texture_set), v);
        } else if (!strcmp(sect, "audio")) {
            if (!strcmp(k, "volume")) { if (in_range(v, 0, 100)) c->volume = (int)(atof(v) + 0.5); }
        } else if (!strcmp(sect, "debug")) {
            if (!strcmp(k, "perf")) c->debug_perf = atof(v) != 0;
            else if (!strcmp(k, "show_unlisted_campuses")) c->show_unlisted = atof(v) != 0;
        } else if (!strcmp(sect, "campuses")) {
            if (!strcmp(k, "preview")) config_preview_parse(c, v);
        } else if (!strcmp(sect, "game")) {
            if (!strcmp(k, "walk_speed")) { if (in_range(v, 0.1, 20)) c->walk_speed = (float)atof(v); }
            else if (!strcmp(k, "sprint_speed")) { if (in_range(v, 0.1, 40)) c->sprint_speed = (float)atof(v); }
            else if (!strcmp(k, "camera")) c->camera_first = !strcmp(v, "first");
            else {
                static const struct { const char *k; size_t off; } T[] = {
                    {"bike_speed", offsetof(Tunables, bike_speed)}, {"bike_sprint", offsetof(Tunables, bike_sprint)},
                    {"bike_accel", offsetof(Tunables, bike_accel)}, {"bike_brake", offsetof(Tunables, bike_brake)},
                    {"gravity", offsetof(Tunables, gravity)}, {"jump_speed", offsetof(Tunables, jump_speed)},
                    {"grapple_range", offsetof(Tunables, grapple_range)}, {"reel_speed", offsetof(Tunables, reel_speed)},
                    {"swing_force", offsetof(Tunables, swing_force)}, {"zip_speed", offsetof(Tunables, zip_speed)},
                    {"air_control", offsetof(Tunables, air_control)}};
                unsigned i;
                for (i = 0; i < sizeof(T) / sizeof(T[0]); i++)
                    if (!strcmp(k, T[i].k) && in_range(v, 0.01, 200)) *(float *)((char *)&c->tun + T[i].off) = (float)atof(v);
            }
        }
    }
    plat_free_aligned(text);
    c->tun.walk_speed = c->walk_speed;
    c->tun.sprint_speed = c->sprint_speed;
    if (!(c->smoothing >= 0)) c->smoothing = 0;   /* also NaN */
    if (c->smoothing > 0.95f) c->smoothing = 0.95f;
    return 0;
}

int config_save_value(const char *path, const char *section, const char *key, const char *value) {
    size_t n = 0, cap, o = 0;
    char *text = plat_load_file(path, &n), *out, *line, *next, sect[32] = "";
    int done = 0, in_sect = 0, had_sect = 0, r;
    cap = n + strlen(section) + strlen(key) + strlen(value) + 64;
    out = malloc(cap);
    if (!out) { if (text) plat_free_aligned(text); return -1; }
#define EMIT(s) do { size_t L = strlen(s); memcpy(out + o, s, L); o += L; } while (0)
    for (line = text; line && *line; line = next) {
        char buf[256], *t;
        next = strchr(line, '\n');
        if (next) *next++ = 0;
        copy(buf, sizeof(buf), line);
        t = trim(buf);
        if (*t == '[') {
            if (in_sect && !done) { EMIT(key); EMIT(" = "); EMIT(value); EMIT("\n"); done = 1; }
            {
                char *e = strchr(t, ']');
                if (e) *e = 0;
                copy(sect, sizeof(sect), t + 1);
            }
            in_sect = !strcmp(sect, section);
            if (in_sect) had_sect = 1;
        } else if (in_sect && !done) {
            char *eq = strchr(t, '=');
            if (eq) {
                char k[64];
                size_t kl = (size_t)(eq - t);
                if (kl >= sizeof(k)) kl = sizeof(k) - 1;
                memcpy(k, t, kl);
                k[kl] = 0;
                if (!strcmp(trim(k), key)) {
                    /* keep a trailing comment if any */
                    char *cm = strpbrk(line, ";#");
                    EMIT(key); EMIT(" = "); EMIT(value);
                    if (cm) { EMIT("   "); EMIT(cm); }
                    EMIT("\n");
                    done = 1;
                    continue;
                }
            }
        }
        EMIT(line);
        EMIT("\n");
    }
    if (!done) {
        if (!had_sect) { EMIT("["); EMIT(section); EMIT("]\n"); }
        else if (!in_sect) { /* section existed earlier but we passed it: append a new block */
            EMIT("["); EMIT(section); EMIT("]\n");
        }
        EMIT(key); EMIT(" = "); EMIT(value); EMIT("\n");
    }
#undef EMIT
    r = plat_write_file(path, out, o);
    free(out);
    if (text) plat_free_aligned(text);
    return r;
}
