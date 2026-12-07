#include "wrender.h"
#include "daylight.h"
#include "../ui/draw2d.h"
#include "../ui/palette.h"
#include <math.h>

#define RAD 0.01745329252f
#define STARS 64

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
            ch = ch * step_cos - sh * step_sin;
            sh = next_sh;
        }
        last_lat = latitude;
        last_rot = rotation;
    }
    for (i = 0; i < STARS; i++) {
        const float *dir = directions[i];
        float x, y, size = i % 7 == 0 ? 2.6f : 1.6f;
        if (dir[1] < .04f || !direction_screen(clip, dir, &x, &y) || !on_screen(x, y, size))
            continue;
        x = floorf(x);
        y = floorf(y);
        d2_tri(x, y, x + size, y, x, y + size,
               opacity(UINT32_C(0xffe8dc), brightness * (.52f + .06f * (i % 7))));
    }
}

void wr_draw_sky(const ZoneInfo *z, const float clip[16], float yaw, float pitch) {
    const DaylightState *d = daylight_state();
    float a = yaw * RAD, x, y, below_horizon = 130 + 1870 * d->day_weight;
    float horizon[3] = {sinf(a), 0, -cosf(a)};
    uint32_t top = mix_rgb(d->sky_top, mix_rgb(z->sky, RGB(52, 104, 190), .75f), d->day_weight);
    uint32_t low = mix_rgb(d->sky_horizon, mix_rgb(z->fog, UINT32_MAX, .15f), d->day_weight);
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
    r_blend(1);
    if (d->star_brightness > .015f) {
        float lat = daylight_mode_get() == DAYLIGHT_AUTO ? (float)z->origin_lat : 37;
        stars(clip, lat, d->star_rotation, d->star_brightness);
    }
    if (d->sun_elevation > -1.0f)
        body(clip, d->sun_elevation, d->sun_azimuth, 9, RGB(255, 229, 174),
             fminf(1, (d->sun_elevation + 1) * .5f));
    if (d->moon_elevation > 0 && d->sun_elevation < 5)
        body(clip, d->moon_elevation, d->moon_azimuth, 6, RGB(213, 227, 255),
             d->moon_brightness * fminf(1, (5 - d->sun_elevation) / 8));
    d2_flush();
}
