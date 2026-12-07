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
    {-12, ABGR(5, 9, 28), ABGR(24, 35, 62), ABGR(18, 27, 48), 48, 132, .39f, .04f, 0, 1},
    { -4, ABGR(28, 48, 104), ABGR(121, 92, 132), ABGR(78, 77, 111), 75, 180, .60f, .20f, 0, .20f},
    {  1, ABGR(55, 91, 157), ABGR(248, 152, 91), ABGR(181, 131, 119), 95, 215, .80f, .68f, 0, 0},
    { 10, ABGR(73, 143, 218), ABGR(203, 204, 213), ABGR(178, 190, 209), 112, 245, .94f, .92f, .72f, 0},
    { 20, ABGR(77, 128, 203), ABGR(208, 225, 238), ABGR(200, 220, 235), 120, 260, 1, 1, 1, 0}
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
        if (mode == DAYLIGHT_NIGHT) {
            state.moon_elevation = 35;
            state.moon_azimuth = 135;
            state.moon_brightness = .88f;
        }
    }
    e = state.sun_elevation;
    state.phase = e > 10 ? "day" : e >= -4 ? "evening" : e >= -12 ? "twilight" : "night";
    state.lights_on = e <= -2;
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
