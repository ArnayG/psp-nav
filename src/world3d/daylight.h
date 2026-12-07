#ifndef PN_DAYLIGHT_H
#define PN_DAYLIGHT_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    DAYLIGHT_AUTO, DAYLIGHT_DAY, DAYLIGHT_EVENING, DAYLIGHT_NIGHT
} DaylightMode;

typedef struct {
    float sun_elevation, sun_azimuth; /* degrees, azimuth clockwise from north */
    const char *phase;                /* day, evening, twilight, night */
    uint32_t sky_top, sky_horizon, fog; /* opaque ABGR */
    float fog_start, fog_end;          /* metres at the reference zone scale */
    float ambient, diffuse;          /* multipliers of the baked ambient and direct terms */
    bool lights_on;
    uint32_t world_light;            /* combined RGB multiplier for baked colours */
    float day_weight;                 /* weight of the zone's authored daytime palette */
    float moon_elevation, moon_azimuth, moon_brightness;
    float star_rotation, star_brightness; /* local sidereal angle (degrees), opacity */
    /* Night look (docs/TIME_OF_DAY.md "Night look"). local_hour is local solar time in auto mode and
     * a representative hour for the presets (day 15, evening 19, night 23). */
    float local_hour;
    float night;                     /* 0 at sun elevation +2 deg .. 1 at -12 deg (light pools, sky glow) */
    float window_share;              /* 0..1 share of the baked lit windows to draw (fewer late at night) */
    float window_glow;               /* 0..1 brightness of lit windows (dimmer against a dusk sky) */
} DaylightState;

void daylight_mode_set(DaylightMode mode);
DaylightMode daylight_mode_get(void);
const char *daylight_mode_name(DaylightMode mode);
DaylightMode daylight_mode_parse(const char *name);

/* UTC Unix seconds, geographic latitude and east-positive longitude in degrees. */
void daylight_update(int64_t utc_time, double lat, double lon);
const DaylightState *daylight_state(void);

#endif
