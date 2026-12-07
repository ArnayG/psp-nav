#include "../src/core/config.h"
#include "../src/world3d/daylight.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(ok, ...) do { \
    if (ok) g_tpass++; else { g_tfail++; printf("FAIL daylight:%d: ", __LINE__); \
    printf(__VA_ARGS__); putchar('\n'); } \
} while (0)

typedef struct {
    const char *name;
    double lat, lon;
    int64_t utc_midnight;
    int rise_min, set_min, rise_az, set_az;
} Site;

/* June 21 and December 6, 2026. Local reference times from timeanddate.com, converted to UTC.
 * Negative offsets are on the previous UTC day. Offsets >= 24 hours are on the next UTC day. */
#define JUNE21 INT64_C(1782000000)
#define DEC6   INT64_C(1796515200)
static const Site sites[] = {
    {"Stanford", 37.4274, -122.1702, JUNE21, 12 * 60 + 48, 27 * 60 + 32, 59, 301},
    {"London", 51.5074, -0.1278, JUNE21, 3 * 60 + 43, 20 * 60 + 21, 49, 311},
    {"Beijing", 39.9042, 116.4074, JUNE21, -3 * 60 - 15, 11 * 60 + 46, 58, 302},
    {"Stanford", 37.4274, -122.1702, DEC6, 15 * 60 + 9, 24 * 60 + 50, 118, 242},
    {"London", 51.5074, -0.1278, DEC6, 7 * 60 + 50, 15 * 60 + 52, 127, 233},
    {"Beijing", 39.9042, 116.4074, DEC6, -39, 8 * 60 + 49, 119, 241}
};

static DaylightState sample(const Site *site, int offset_seconds) {
    daylight_update(site->utc_midnight + offset_seconds, site->lat, site->lon);
    return *daylight_state();
}

static void event(const Site *site, int expected, int azimuth, int rising) {
    int lo = expected * 60 - 1800, hi = expected * 60 + 1800;
    DaylightState state;
    /* Sunrise/sunset convention includes atmospheric refraction and the solar radius. */
    while (hi - lo > 1) {
        int mid = (lo + hi) / 2;
        state = sample(site, mid);
        if ((state.sun_elevation > -.833f) == rising) hi = mid;
        else lo = mid;
    }
    state = sample(site, hi);
    CHECK(abs(hi - expected * 60) <= 600 && fabsf(state.sun_elevation + .833f) < .02f,
          "%s %s offset %.1f minutes", site->name, rising ? "sunrise" : "sunset", (hi - expected * 60) / 60.0);
    CHECK(fabsf(state.sun_azimuth - azimuth) < 2, "%s solar bearing %.1f", site->name, state.sun_azimuth);
}

static void transitions(const Site *site, int centre, int rising) {
    const char *const phase_names[] = {"night", "twilight", "evening", "day"};
    int dir = rising ? 1 : -1, i, valid = 1, seen = 0, prev_phase = rising ? 0 : 3;
    DaylightState prev = sample(site, (centre - 150) * 60);
    for (i = -149; i <= 150; i++) {
        DaylightState d = sample(site, (centre + i) * 60);
        int phase = d.sun_elevation > 10 ? 3 : d.sun_elevation >= -4 ? 2 : d.sun_elevation >= -12 ? 1 : 0;
        seen |= 1 << phase;
        valid &= !strcmp(d.phase, phase_names[phase]) && dir * (phase - prev_phase) >= 0 &&
                 dir * (d.sun_elevation - prev.sun_elevation) > 0 &&
                 dir * (d.ambient - prev.ambient) >= 0 && dir * (d.diffuse - prev.diffuse) >= 0 &&
                 dir * (d.fog_end - prev.fog_end) >= 0 && dir * (d.fog_start - prev.fog_start) >= 0 &&
                 dir * ((int)prev.lights_on - (int)d.lights_on) >= 0 &&
                 fabsf(d.ambient - prev.ambient) < .03f && fabsf(d.diffuse - prev.diffuse) < .05f &&
                 fabsf(d.fog_end - prev.fog_end) < 4.0f;
        prev = d;
        prev_phase = phase;
    }
    CHECK(valid && seen == 15, "%s traverses all four phases smoothly at %s", site->name, rising ? "dawn" : "dusk");
}

static void fixed_modes(void) {
    DaylightMode m;
    DaylightState presets[3];
    for (m = DAYLIGHT_DAY; m <= DAYLIGHT_NIGHT; m++) {
        const DaylightState *d;
        daylight_mode_set(m);
        presets[m - 1] = sample(&sites[0], sites[0].rise_min * 60);
        daylight_update(0, -72, 110);
        d = daylight_state();
        CHECK(daylight_mode_get() == m && daylight_mode_parse(daylight_mode_name(m)) == m &&
              !strcmp(d->phase, daylight_mode_name(m)) && d->sun_elevation == presets[m - 1].sun_elevation &&
              d->sun_azimuth == presets[m - 1].sun_azimuth && d->world_light == presets[m - 1].world_light &&
              d->sky_top == presets[m - 1].sky_top && d->fog_end == presets[m - 1].fog_end &&
              d->lights_on == (m == DAYLIGHT_NIGHT), "fixed %s is location/time-independent", daylight_mode_name(m));
    }
    CHECK(presets[0].world_light == UINT32_MAX && presets[0].fog_end > presets[1].fog_end &&
          presets[1].fog_end > presets[2].fog_end && presets[2].star_brightness == 1 &&
          presets[2].moon_elevation > 0, "daylight, sunset and moonlit presets");
}

void test_daylight_all(const char *dir) {
    Config cfg;
    char path[512];
    unsigned i;
    daylight_mode_set(DAYLIGHT_AUTO);
    for (i = 0; i < sizeof(sites) / sizeof(sites[0]); i++) {
        event(&sites[i], sites[i].rise_min, sites[i].rise_az, 1);
        event(&sites[i], sites[i].set_min, sites[i].set_az, 0);
        transitions(&sites[i], sites[i].rise_min, 1);
        transitions(&sites[i], sites[i].set_min, 0);
    }
    {
        DaylightState london = sample(&sites[1], 12 * 3600);
        DaylightState beijing = sample(&sites[2], 12 * 3600);
        CHECK(!strcmp(london.phase, "day") && beijing.sun_elevation < 0,
              "a zone change replaces the solar position at the same UTC instant");
    }
    fixed_modes();
    config_defaults(&cfg);
    CHECK(cfg.time_of_day == DAYLIGHT_AUTO && daylight_mode_parse("unknown") == DAYLIGHT_AUTO,
          "default and invalid values use auto");
    snprintf(path, sizeof(path), "%s/daylight.ini", dir);
    CHECK(config_save_value(path, "gfx", "time_of_day", "evening") == 0 &&
          config_load(&cfg, path) == 0 && cfg.time_of_day == DAYLIGHT_EVENING, "config round trip");
    remove(path);
    {
        int i, same = CONFIG_TOD_COUNT == 4;
        for (i = 0; i < CONFIG_TOD_COUNT; i++)
            same &= !strcmp(config_tod_name(i), daylight_mode_name((DaylightMode)i)) &&
                    config_tod_parse(daylight_mode_name((DaylightMode)i)) == i;
        CHECK(same, "config CONFIG_TOD_* values and names match DaylightMode");
    }
    daylight_mode_set(DAYLIGHT_AUTO);
}
