#include "wrender.h"
#include "daylight.h"
#include "../ui/draw2d.h"
#include "../ui/palette.h"
#include <math.h>

#define RAD 0.01745329252f
#define STARS 96
#define GLOW_STEPS 12          /* horizon glow columns across the view */

static float g_city_az = -1, g_city_k = .35f;

void wr_sky_city_glow(float azimuth, float strength) {
    g_city_az = azimuth;
    g_city_k = strength < 0 ? 0 : strength > 1 ? 1 : strength;
}

static uint32_t mix_rgb(uint32_t a, uint32_t b, float t) {
    uint32_t out = UINT32_C(0xff000000);
    int i;
    for (i = 0; i < 24; i += 8) {
        int ca = (a >> i) & 255, cb = (b >> i) & 255;
        out |= (uint32_t)(ca + (cb - ca) * t + .5f) << i;
    }
    return out;
}

uint32_t wr_fog_color(const ZoneInfo *z) {
    const DaylightState *d = daylight_state();
    return mix_rgb(d->fog, z->fog, d->day_weight);
}

/* Transform a direction with w=0 to keep the sky fixed as the camera translates. */
static int direction_screen(const float m[16], const float v[3], float *x, float *y) {
    float w = m[3] * v[0] + m[7] * v[1] + m[11] * v[2];
    if (w < .05f) return 0;
    *x = SCR_W * .5f * (1 + (m[0] * v[0] + m[4] * v[1] + m[8] * v[2]) / w);
    *y = SCR_H * .5f * (1 - (m[1] * v[0] + m[5] * v[1] + m[9] * v[2]) / w);
    return 1;
}

static void gradient(float top, float bottom, uint32_t a, uint32_t b) {
    float y0 = fmaxf(top, 0), y1 = fminf(bottom, SCR_H);
    if (y1 > y0) {
        uint32_t ca = mix_rgb(a, b, (y0 - top) / (bottom - top));
        uint32_t cb = mix_rgb(a, b, (y1 - top) / (bottom - top));
        d2_tri3((float[]){0, y0, SCR_W, y0, SCR_W, y1}, (uint32_t[]){ca, ca, cb});
        d2_tri3((float[]){0, y0, SCR_W, y1, 0, y1}, (uint32_t[]){ca, cb, cb});
    }
}

static uint32_t scale_rgb(uint32_t rgb, float k) {
    uint32_t out = UINT32_C(0xff000000);
    int i;
    for (i = 0; i < 24; i += 8) {
        float c = ((rgb >> i) & 255) * k;
        out |= (uint32_t)(c > 255 ? 255 : c) << i;
    }
    return out;
}

static uint32_t opacity(uint32_t rgb, float alpha) {
    return (rgb & UINT32_C(0xffffff)) | ((uint32_t)(alpha * 255 + .5f) << 24);
}

static int on_screen(float x, float y, float radius) {
    return x >= -radius && x <= SCR_W + radius && y >= -radius && y <= SCR_H + radius;
}

static void body(const float clip[16], float elevation, float azimuth, float size,
                 uint32_t rgb, float alpha) {
    static const float ring[8][2] = {
        {1, 0}, {.7071f, .7071f}, {0, 1}, {-.7071f, .7071f},
        {-1, 0}, {-.7071f, -.7071f}, {0, -1}, {.7071f, -.7071f}
    };
    float e = elevation * RAD, a = azimuth * RAD, x, y;
    float v[3] = {cosf(e) * sinf(a), sinf(e), -cosf(e) * cosf(a)};
    uint32_t color = opacity(rgb, alpha);
    int i;
    if (alpha <= 0 || !direction_screen(clip, v, &x, &y) || !on_screen(x, y, size)) return;
    for (i = 0; i < 8; i++) {
        const float *p = ring[i], *q = ring[(i + 1) % 8];
        d2_tri(x, y, x + p[0] * size, y + p[1] * size,
               x + q[0] * size, y + q[1] * size, color);
    }
}

static void stars(const float clip[16], float latitude, float rotation, float brightness) {
    static float last_lat = 1000, last_rot;
    static float directions[STARS][3];
    int i;
    if (last_lat != latitude || last_rot != rotation) {
        float p = latitude * RAD, sp = sinf(p), cp = cosf(p);
        float sh = sinf(rotation * RAD), ch = cosf(rotation * RAD);
        /* Equatorial Fibonacci sphere, rotated to the local sidereal angle. */
        const float step_sin = .6754903f, step_cos = -.7373689f;
        for (i = 0; i < STARS; i++) {
            float z = 1 - 2 * (i + .5f) / STARS, r = sqrtf(1 - z * z);
            float meridian = r * ch, next_sh = sh * step_cos + ch * step_sin;
            directions[i][0] = -r * sh;
            directions[i][1] = cp * meridian + sp * z;
            directions[i][2] = sp * meridian - cp * z;
            {   /* break the spiral's regularity: a small fixed jitter per star */
                unsigned h = (unsigned)i * 2654435761u;
                float jx = ((h >> 8) & 255) / 255.0f - .5f, jy = ((h >> 16) & 255) / 255.0f - .5f;
                float *dv = directions[i], len;
                dv[0] += jx * .16f; dv[1] += jy * .10f; dv[2] -= jx * .08f;
                len = sqrtf(dv[0] * dv[0] + dv[1] * dv[1] + dv[2] * dv[2]);
                dv[0] /= len; dv[1] /= len; dv[2] /= len;
            }
            ch = ch * step_cos - sh * step_sin;
            sh = next_sh;
        }
        last_lat = latitude;
        last_rot = rotation;
    }
    for (i = 0; i < STARS; i++) {
        const float *dir = directions[i];
        unsigned h = (unsigned)i * 2246822519u;
        float x, y, size = i % 11 == 0 ? 2.6f : 1.6f, a;
        uint32_t tint = (h >> 12) % 5 == 0 ? UINT32_C(0xffd8c8) : (h >> 12) % 7 == 0 ? UINT32_C(0xc8dcff)
                                                                                       : UINT32_C(0xffe8dc);
        if (dir[1] < .06f || !direction_screen(clip, dir, &x, &y) || !on_screen(x, y, size))
            continue;
        x = floorf(x);
        y = floorf(y);
        a = .40f + .40f * ((h >> 20) & 255) / 255.0f;                       /* magnitude */
        a *= .82f + .18f * sinf((float)plat_time() * (1.3f + (i % 5) * .4f) + i);   /* twinkle */
        a *= dir[1] < .25f ? (dir[1] - .06f) / .19f : 1;                    /* haze near the horizon */
        d2_tri(x, y, x + size, y, x, y + size, opacity(tint, brightness * a));
        if (size > 2) d2_tri(x + size, y + size, x + size, y, x, y + size, opacity(tint, brightness * a * .7f));
    }
}

/* Soft additive halo around a sky body (moon): bright core fading to nothing. */
static void halo(const float clip[16], float elevation, float azimuth, float size, uint32_t rgb, float k) {
    float e = elevation * RAD, a = azimuth * RAD, x, y;
    float v[3] = {cosf(e) * sinf(a), sinf(e), -cosf(e) * cosf(a)};
    uint32_t core = scale_rgb(rgb, k);
    int i;
    if (k <= 0 || !direction_screen(clip, v, &x, &y) || !on_screen(x, y, size)) return;
    for (i = 0; i < 12; i++) {
        float a0 = i * .5235988f, a1 = (i + 1) * .5235988f;
        float xy[6] = {x, y, x + cosf(a0) * size, y + sinf(a0) * size, x + cosf(a1) * size, y + sinf(a1) * size};
        uint32_t c3[3] = {core, UINT32_C(0xff000000), UINT32_C(0xff000000)};
        d2_tri3(xy, c3);
    }
}

/* Light on the horizon, additive: the city glow at night (sodium orange, strongest toward the town the
 * zone names in lights.bin) and the afterglow on the sun's side at dusk. Drawn in columns across the view. */
static float lobe(float azimuth, float centre, float power) {
    float c = cosf((azimuth - centre) * RAD);
    return c > 0 ? powf(c, power) : 0;
}

static void horizon_glow(const DaylightState *d, const float clip[16], float yaw) {
    float city = d->night * (.35f + .65f * g_city_k), dusk;
    float e = d->sun_elevation;
    float xs[GLOW_STEPS + 1], ys[GLOW_STEPS + 1];
    uint32_t cs[GLOW_STEPS + 1];
    int i, ok[GLOW_STEPS + 1];
    dusk = e > 6 || e < -11 ? 0 : e > 0 ? (6 - e) / 6 : (e + 11) / 11;
    if (city < .02f && dusk < .02f) return;
    for (i = 0; i <= GLOW_STEPS; i++) {
        float az = yaw - 70 + 140.0f * i / GLOW_STEPS, a = az * RAD, k_city, k_dusk, r, g, b;
        float v[3] = {sinf(a), 0, -cosf(a)};
        ok[i] = direction_screen(clip, v, &xs[i], &ys[i]);
        k_city = city * (g_city_az < 0 ? .55f : .22f + .78f * lobe(az, g_city_az, 2));
        k_dusk = dusk * (.25f + .75f * lobe(az, d->sun_azimuth, 3));
        r = 120 * k_city + 150 * k_dusk;
        g = 64 * k_city + 70 * k_dusk;
        b = 30 * k_city + 40 * k_dusk;
        cs[i] = UINT32_C(0xff000000) | (uint32_t)(b > 255 ? 255 : b) << 16 | (uint32_t)(g > 255 ? 255 : g) << 8 |
                (uint32_t)(r > 255 ? 255 : r);
    }
    for (i = 0; i < GLOW_STEPS; i++) {
        float h0 = 46 + 40 * dusk, x0, x1, y0, y1;
        uint32_t black = UINT32_C(0xff000000);
        if (!ok[i] || !ok[i + 1]) continue;
        x0 = xs[i]; x1 = xs[i + 1]; y0 = ys[i]; y1 = ys[i + 1];
        if (x1 < -40 || x0 > SCR_W + 40) continue;
        d2_tri3((float[]){x0, y0 - h0, x1, y1 - h0, x1, y1}, (uint32_t[]){black, black, cs[i + 1]});
        d2_tri3((float[]){x0, y0 - h0, x1, y1, x0, y0}, (uint32_t[]){black, cs[i + 1], cs[i]});
        d2_tri3((float[]){x0, y0, x1, y1, x1, y1 + 14}, (uint32_t[]){cs[i], cs[i + 1], black});
        d2_tri3((float[]){x0, y0, x1, y1 + 14, x0, y0 + 14}, (uint32_t[]){cs[i], black, black});
    }
}

void wr_draw_sky(const ZoneInfo *z, const float clip[16], float yaw, float pitch) {
    const DaylightState *d = daylight_state();
    float a = yaw * RAD, x, y, below_horizon = 130 + 1870 * d->day_weight;
    float horizon[3] = {sinf(a), 0, -cosf(a)};
    uint32_t top = mix_rgb(d->sky_top, mix_rgb(z->sky, RGB(52, 104, 190), .75f), d->day_weight);
    /* By day the zone's own horizon (its fog, a touch lighter) leans toward the ART.md 3.2 peach #F2E2C8. */
    uint32_t low = mix_rgb(d->sky_horizon, mix_rgb(mix_rgb(z->fog, UINT32_MAX, .15f), RGB(242, 226, 200), .40f),
                           d->day_weight);
    uint32_t mid = mix_rgb(mix_rgb(top, low, .48f), z->sky, d->day_weight);
    uint32_t fog = wr_fog_color(z);
    if (!direction_screen(clip, horizon, &x, &y)) y = pitch < 0 ? SCR_H : 0;
    d2_begin();
    r_blend(0);
    if (y > 300) d2_rect(0, 0, SCR_W, fminf(y - 300, SCR_H), top);
    gradient(y - 300, y - 90, top, mid);
    gradient(y - 90, y, mid, low);
    gradient(y, y + below_horizon, low, fog);
    if (y + below_horizon < SCR_H) {
        float start = fmaxf(y + below_horizon, 0);
        d2_rect(0, start, SCR_W, SCR_H - start, fog);
    }
    d2_flush();
    if (d->night > .02f || (d->sun_elevation < 6 && d->sun_elevation > -11)) {
        r_blend_add(1);
        horizon_glow(d, clip, yaw);
        if (d->moon_elevation > 0 && d->sun_elevation < 5)
            halo(clip, d->moon_elevation, d->moon_azimuth, 26, RGB(70, 80, 108),
                 d->moon_brightness * fminf(1, (5 - d->sun_elevation) / 8));
        d2_flush();
        r_blend_add(0);
        r_depth(0);
    }
    r_blend(1);
    if (d->star_brightness > .015f) {
        float lat = daylight_mode_get() == DAYLIGHT_AUTO ? (float)z->origin_lat : 37;
        stars(clip, lat, d->star_rotation, d->star_brightness);
    }
    if (d->sun_elevation > -1.0f)
        body(clip, d->sun_elevation, d->sun_azimuth, 9, RGB(255, 229, 174),
             fminf(1, (d->sun_elevation + 1) * .5f));
    if (d->moon_elevation > 0 && d->sun_elevation < 5)
        body(clip, d->moon_elevation, d->moon_azimuth, 7, RGB(226, 234, 255),
             d->moon_brightness * fminf(1, (5 - d->sun_elevation) / 8));
    d2_flush();
}
