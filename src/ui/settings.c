/* Shared START-menu settings (see settings.h). */
#include "settings.h"
#include "minimap.h"
#include "landmark_popup.h"
#include "appearance.h"
#include "../world3d/daylight.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include <stdio.h>

/* "evening, 7:42 pm local": the phase Auto gives at lat/lon (the daylight engine) and the clock */
static void tod_auto_note(char *out, int n, double lat, double lon) {
    const DaylightState *st;
    const char *ph;
    int h, m;
    daylight_update(plat_utc_time(), lat, lon);
    st = daylight_state();
    ph = st && st->phase ? st->phase : "day";
    if (plat_local_time(&h, &m) == 0)
        snprintf(out, (size_t)n, "%s, %d:%02d %s local", ph, (h + 11) % 12 + 1, m, h < 12 ? "am" : "pm");
    else snprintf(out, (size_t)n, "%s", ph);
}

void settings_add(OptMenu *m, double lat, double lon, int camera_first) {
    static const char *const tod[CONFIG_TOD_COUNT] = {"Auto", "Day", "Evening", "Night"};
    char note[32], vol[8];
    int t = g_app.cfg.time_of_day;
    if (t < 0 || t >= CONFIG_TOD_COUNT) t = CONFIG_TOD_AUTO;
    opt_header(m, "DISPLAY");
    if (t == CONFIG_TOD_AUTO) tod_auto_note(note, sizeof(note), lat, lon);
    opt_value(m, SET_TOD, "Time of day", tod[t], t == CONFIG_TOD_AUTO ? note : NULL);
    opt_value(m, SET_UNITS, "Units", g_app.cfg.metric ? "Metric" : "Imperial", NULL);
    opt_value(m, SET_MINIMAP, "Campus minimap", minimap_mode_label(g_app.cfg.minimap), NULL);
    opt_value(m, SET_LM_POPUPS, "Landmark popups", lp_mode_label(g_app.cfg.lm_popups), NULL);
    opt_header(m, "GPS");
    opt_value(m, SET_GPS, "Source", gps_backend_label(gps_backend()), NULL);
    opt_header(m, "GAME");   /* camera, look and sound in one section (the campus menu fits 272 px unscrolled; more rows scroll) */
    opt_value(m, SET_CAMERA, "Camera", camera_first ? "First person" : "Third person", NULL);
    opt_action(m, SET_APPEARANCE, "Appearance...");
    snprintf(vol, sizeof(vol), "%d%%", g_app.cfg.volume);
    opt_value(m, SET_VOLUME, "Volume", g_app.cfg.volume ? vol : "Off", NULL);
}

static void save(const char *sect, const char *key, const char *val) {
    if (config_save_value(g_app.config_path, sect, key, val) != 0) app_toast("Could not save config.ini");
}

int settings_apply(int id, int dir, int *camera_first) {
    char buf[8];
    switch (id) {
    case SET_TOD:
        g_app.cfg.time_of_day = (g_app.cfg.time_of_day + dir + CONFIG_TOD_COUNT) % CONFIG_TOD_COUNT;
        daylight_mode_set((DaylightMode)g_app.cfg.time_of_day);
        save("gfx", "time_of_day", config_tod_name(g_app.cfg.time_of_day));
        return 1;
    case SET_UNITS:
        g_app.cfg.metric = !g_app.cfg.metric;
        save("ui", "units", g_app.cfg.metric ? "metric" : "imperial");
        return 1;
    case SET_MINIMAP:   /* Heading-up > North-up > Off */
        g_app.cfg.minimap = (g_app.cfg.minimap + dir + MINIMAP_MODES) % MINIMAP_MODES;
        save("ui", "minimap", minimap_mode_value(g_app.cfg.minimap));
        return 1;
    case SET_LM_POPUPS:   /* All > Major only > Off */
        g_app.cfg.lm_popups = (g_app.cfg.lm_popups + dir + LP_MODES) % LP_MODES;
        save("ui", "landmark_popups", lp_mode_value(g_app.cfg.lm_popups));
        return 1;
    case SET_GPS:
        app_switch_gps((gps_backend() + dir + GPS_BACKEND_COUNT) % GPS_BACKEND_COUNT);
        return 1;
    case SET_APPEARANCE:
        appearance_open();
        return 1;
    case SET_CAMERA:
        *camera_first = !*camera_first;
        g_app.cfg.camera_first = *camera_first;
        save("game", "camera", *camera_first ? "first" : "third");
        return 1;
    case SET_VOLUME: {
        int v = g_app.cfg.volume + dir * 10;
        v = v < 0 ? 0 : v > 100 ? 100 : v;
        if (v != g_app.cfg.volume) {
            g_app.cfg.volume = v;
            audio_out_set_volume(v / 100.0f);
            snprintf(buf, sizeof(buf), "%d", v);
            save("audio", "volume", buf);
        }
        return 1;
    }
    }
    return 0;
}
