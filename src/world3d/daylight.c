#include "daylight.h"
#include <math.h>
#include <string.h>

#define RAD 0.017453292519943295
#define ABGR(r,g,b) (UINT32_C(0xff000000) | ((uint32_t)(b) << 16) | ((uint32_t)(g) << 8) | (r))

typedef struct {
    float elevation;
    uint32_t top, horizon, fog;
    float fog_start, fog_end, ambient, diffuse, day, stars;
} Palette;

/* The two warm keys keep colour near the horizon through sunset and sunrise. */
static const Palette palette[] = {
    /* docs/ART.md 3.2: night #0E1530 / #28305A, fog #1E2440 (never pure black, still navigable) */
    {-12, ABGR(14, 21, 48), ABGR(40, 48, 90), ABGR(30, 36, 64), 58, 150, .50f, .05f, 0, 1},
    /* twilight: pink-violet horizon #C77B83 under #2C3A78 */
    { -4, ABGR(44, 58, 120), ABGR(199, 123, 131), ABGR(122, 106, 142), 78, 185, .62f, .20f, 0, .25f},
    /* golden hour: orange horizon #FFB27A under deep blue #4E6FB8 */
    {  1, ABGR(78, 111, 184), ABGR(255, 178, 122), ABGR(243, 183, 138), 95, 215, .80f, .68f, 0, 0},
    { 10, ABGR(73, 143, 218), ABGR(236, 212, 190), ABGR(178, 190, 209), 112, 245, .94f, .92f, .72f, 0},
    /* day: ART.md 3.2 warm peach-blue horizon #F2E2C8 (golden-hour bias), not a cool blue-white */
    { 20, ABGR(77, 128, 203), ABGR(242, 226, 200), ABGR(200, 220, 235), 120, 260, 1, 1, 1, 0}
};
static const char *const names[] = {"auto", "day", "evening", "night"};
static DaylightMode mode;
static DaylightState state;
static int initialized, have_sample;
static int64_t last_utc;
static double last_lat, last_lon;

static double wrap(double degrees) {
    degrees = fmod(degrees, 360.0);
    return degrees < 0 ? degrees + 360 : degrees;
}

static void horizontal(double ra, double dec, double sidereal, double lat,
                       float *elevation, float *azimuth) {
    double h = (sidereal - ra) * RAD, p = lat * RAD, d = dec * RAD;
    double east = -cos(d) * sin(h);
    double north = cos(p) * sin(d) - sin(p) * cos(d) * cos(h);
    double up = sin(p) * sin(d) + cos(p) * cos(d) * cos(h);
    *elevation = (float)(atan2(up, hypot(east, north)) / RAD);
    *azimuth = (float)wrap(atan2(east, north) / RAD);
}

static float clamp01(float v) { return v < 0 ? 0 : v > 1 ? 1 : v; }

/* Share of the baked lit windows that stay on through the night: all of them in the evening, about
 * half by 1 am, a third in the small hours, back up before dawn. */
static float window_share(float hour) {
    if (hour >= 16 && hour < 22) return 1;
    if (hour >= 22) return 1 - .45f * (hour - 22) / 3;          /* 22:00 1.0 .. 01:00 .55 */
    if (hour < 1) return .70f - .15f * hour;
    if (hour < 4.5f) return .55f - .20f * (hour - 1) / 3.5f;    /* .55 .. .35 */
    if (hour < 7) return .35f + .35f * (hour - 4.5f) / 2.5f;    /* early risers */
    return .7f;
}

static void astronomy(int64_t utc, double lat, double lon) {
    /* Low-precision solar ecliptic coordinates and mean sidereal time, days since J2000. */
    double d = (double)utc / 86400.0 - 10957.5;
    double g = wrap(357.529 + .98560028 * d) * RAD;
    double longitude = wrap(280.459 + .98564736 * d + 1.915 * sin(g) + .020 * sin(2 * g));
    double l = longitude * RAD, ob = (23.439 - .00000036 * d) * RAD;
    double sidereal = wrap(280.46061837 + 360.98564736629 * d + lon);
    double ra = atan2(cos(ob) * sin(l), cos(l)) / RAD;
    double dec = asin(sin(ob) * sin(l)) / RAD;
    double moon_l, moon_b;
    horizontal(ra, dec, sidereal, lat, &state.sun_elevation, &state.sun_azimuth);

    /* Mean lunar orbit plus its largest longitude correction. Sufficient for a sky sprite. */
    moon_l = wrap(218.316 + 13.176396 * d + 6.289 * sin(wrap(134.963 + 13.064993 * d) * RAD));
    moon_b = 5.128 * sin(wrap(93.272 + 13.229350 * d) * RAD) * RAD;
    l = moon_l * RAD;
    ra = atan2(sin(l) * cos(ob) - tan(moon_b) * sin(ob), cos(l)) / RAD;
    dec = asin(sin(moon_b) * cos(ob) + cos(moon_b) * sin(ob) * sin(l)) / RAD;
    horizontal(ra, dec, sidereal, lat, &state.moon_elevation, &state.moon_azimuth);
    state.moon_brightness = (float)(.5 - .5 * cos((moon_l - longitude) * RAD));
    state.star_rotation = (float)sidereal;
    state.local_hour = (float)wrap(((double)utc / 3600.0 + lon / 15.0) * 15.0) / 15.0f;
}

static float mix(float a, float b, float t) { return a + (b - a) * t; }
static uint32_t mix_rgb(uint32_t a, uint32_t b, float t) {
    uint32_t out = UINT32_C(0xff000000);
    int i;
    for (i = 0; i < 24; i += 8)
        out |= (uint32_t)(mix((a >> i) & 255, (b >> i) & 255, t) + .5f) << i;
    return out;
}

static void evaluate(int64_t utc, double lat, double lon) {
    int i = 0;
    const Palette *a, *b;
    float e, t, light, cool, warm;
    state.moon_elevation = -90;
    state.moon_azimuth = state.moon_brightness = state.star_rotation = 0;
    if (mode == DAYLIGHT_AUTO && have_sample) {
        astronomy(utc, lat, lon);
    } else {
        state.sun_elevation = mode == DAYLIGHT_NIGHT ? -24 : mode == DAYLIGHT_EVENING ? 1 : 65;
        state.sun_azimuth = mode == DAYLIGHT_EVENING ? 270 : 180;
        state.local_hour = mode == DAYLIGHT_NIGHT ? 23 : mode == DAYLIGHT_EVENING ? 19 : 15;
        if (mode == DAYLIGHT_NIGHT) {
            state.moon_elevation = 35;
            state.moon_azimuth = 135;
            state.moon_brightness = .88f;
        }
    }
    e = state.sun_elevation;
    state.phase = e > 10 ? "day" : e >= -4 ? "evening" : e >= -12 ? "twilight" : "night";
    state.lights_on = e <= -2;
    state.night = clamp01((2 - e) / 14);
    /* Indoor lights come on around sunset, before the street lights, and dim against a bright sky. */
    state.window_glow = clamp01((4 - e) / 8);
    state.window_share = state.window_glow > 0 ? window_share(state.local_hour) * clamp01(.35f + (4 - e) / 6) : 0;
    if (state.window_glow > 0) state.window_glow = .62f + .38f * state.window_glow;
    while (i < 3 && e > palette[i + 1].elevation) i++;
    a = &palette[i];
    b = a + 1;
    t = (e - a->elevation) / (b->elevation - a->elevation);
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    t = t * t * (3 - 2 * t);
    state.sky_top = mix_rgb(a->top, b->top, t);
    state.sky_horizon = mix_rgb(a->horizon, b->horizon, t);
    state.fog = mix_rgb(a->fog, b->fog, t);
    state.fog_start = mix(a->fog_start, b->fog_start, t);
    state.fog_end = mix(a->fog_end, b->fog_end, t);
    state.ambient = mix(a->ambient, b->ambient, t);
    state.diffuse = mix(a->diffuse, b->diffuse, t);
    state.day_weight = mix(a->day, b->day, t);
    state.star_brightness = mix(a->stars, b->stars, t);
    light = 255 * (.55f * state.ambient + .45f * state.diffuse);
    cool = state.star_brightness;
    warm = (1 - state.day_weight) * (1 - cool);
    state.world_light = ABGR((uint32_t)(light * (1 - .26f * cool) + .5f),
                             (uint32_t)(light * (1 - .10f * cool - .11f * warm) + .5f),
                             (uint32_t)(light * (1 - .25f * warm) + .5f));
    initialized = 1;
}

void daylight_mode_set(DaylightMode value) {
    mode = (unsigned)value <= DAYLIGHT_NIGHT ? value : DAYLIGHT_AUTO;
    evaluate(last_utc, last_lat, last_lon);
}
DaylightMode daylight_mode_get(void) { return mode; }
const char *daylight_mode_name(DaylightMode value) {
    return names[(unsigned)value <= DAYLIGHT_NIGHT ? value : DAYLIGHT_AUTO];
}
DaylightMode daylight_mode_parse(const char *name) {
    int i;
    for (i = DAYLIGHT_DAY; name && i <= DAYLIGHT_NIGHT; i++)
        if (!strcmp(name, names[i])) return (DaylightMode)i;
    return DAYLIGHT_AUTO;
}
void daylight_update(int64_t utc_time, double lat, double lon) {
    last_utc = utc_time;
    last_lat = lat >= -90 && lat <= 90 ? lat : 0;
    last_lon = lon >= -180 && lon <= 180 ? lon : 0;
    have_sample = 1;
    evaluate(last_utc, last_lat, last_lon);
}
const DaylightState *daylight_state(void) {
    if (!initialized) evaluate(0, 0, 0);
    return &state;
}
