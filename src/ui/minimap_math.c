/* Minimap maths (no rendering, no globals): unit-tested in tests/test_minimap.c. See minimap.h. */
#include "minimap.h"
#include <math.h>

#define MM_DEG2RAD 0.01745329252f

void mm_to_screen(float dx, float dz, float rot_deg, float ppm, float *sx, float *sy) {
    float a = rot_deg * MM_DEG2RAD, c = cosf(a), s = sinf(a);
    *sx = (dx * c + dz * s) * ppm;
    *sy = (-dx * s + dz * c) * ppm;
}

void mm_from_screen(float sx, float sy, float rot_deg, float ppm, float *dx, float *dz) {
    float a = rot_deg * MM_DEG2RAD, c = cosf(a), s = sinf(a);
    if (ppm <= 0) { *dx = *dz = 0; return; }
    *dx = (sx * c - sy * s) / ppm;
    *dz = (sx * s + sy * c) / ppm;
}

int mm_edge_clamp(float sx, float sy, float r, float *ex, float *ey, float *ang_deg) {
    float d = sqrtf(sx * sx + sy * sy);
    *ang_deg = d > 1e-6f ? atan2f(sx, -sy) / MM_DEG2RAD : 0.0f;
    if (*ang_deg < 0) *ang_deg += 360.0f;
    if (d <= r) { *ex = sx; *ey = sy; return 0; }
    *ex = sx * r / d;
    *ey = sy * r / d;
    return 1;
}

float mm_radius_for_speed(float speed) {
    float r;
    if (!(speed > MM_WALK_SPEED)) return MM_RADIUS_WALK;   /* also NaN */
    r = MM_RADIUS_WALK + (speed - MM_WALK_SPEED) * MM_RADIUS_PER_MS;
    return r > MM_RADIUS_MAX ? MM_RADIUS_MAX : r;
}

float mm_smooth(float cur, float target, float rate, float dt) {
    if (!(dt > 0) || !(cur > 0)) return target;
    return cur + (target - cur) * (1.0f - expf(-rate * dt));
}

int mm_needs_refresh(const MmTexView *t, float px, float pz, float radius_m) {
    float dx, dz;
    if (!t->valid || t->half_m <= 0) return 1;
    dx = px - t->cx; dz = pz - t->cz;
    /* the visible circle (radius_m around the player) must stay inside the rendered square */
    if (sqrtf(dx * dx + dz * dz) > t->radius_m * MM_SLACK_MOVE) return 1;
    if (radius_m > t->radius_m * MM_SLACK_GROW || radius_m < t->radius_m * MM_SLACK_SHRINK) return 1;
    return 0;
}

void mm_uv(const MmTexView *t, float wx, float wz, float *u, float *v) {
    *u = (wx - t->cx) / (2.0f * t->half_m) + 0.5f;
    *v = (wz - t->cz) / (2.0f * t->half_m) + 0.5f;
}

float mm_equiv_zoom(float px_per_m, double lat_deg) {
    double mpu = 40075016.686 * cos(lat_deg * 3.14159265358979 / 180.0);   /* metres per Mercator unit */
    if (px_per_m <= 0 || mpu <= 0) return 0;
    return (float)(log((double)px_per_m * mpu / 256.0) / log(2.0));
}
