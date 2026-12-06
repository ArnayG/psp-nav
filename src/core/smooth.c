#include "smooth.h"
#include "geo.h"
#include <math.h>
#include <string.h>

#define KZ 110574.0
#define MAX_V 20.0f          /* m/s: clamp the velocity state (GPS glitches) */
#define MAX_EXTRAP 1.0       /* s: never extrapolate further than this past the last sample */
#define GLIDE_TAU 0.3f       /* s: a correction is blended in over about this long */

void smooth_reset(SmoothFix *s) { memset(s, 0, sizeof(*s)); }

static double kx_at(double lat) { return 111320.0 * cos(lat * GEO_PI / 180.0); }

void smooth_snap(SmoothFix *s, const GpsFix *f) {
    float h = s->heading_deg;
    int hh = s->have_heading;
    smooth_reset(s);
    s->heading_deg = h;
    s->have_heading = hh;
    if (!f || !f->valid) return;
    s->valid = 1;
    s->ref_lat = s->lat = f->lat;
    s->ref_lon = s->lon = f->lon;
    s->px = s->pz = 25.0f;
    s->pvx = s->pvz = 4.0f;
    s->acc_m = 5.0f;
    s->t = f->timestamp;
    s->speed_kmh = f->speed_kmh;
    if (f->speed_kmh > 2.0f && f->course_deg >= 0 && f->course_deg <= 360.0f) {   /* seed the velocity */
        float v = f->speed_kmh / 3.6f, a = f->course_deg * (float)(GEO_PI / 180.0);
        s->vx = v * sinf(a);
        s->vz = -v * cosf(a);
    }
}

/* One axis: predict over dt with white-acceleration noise qa, then update with measurement m (var r). */
static void kf_axis(float *p, float *v, float *pp, float *pv, float *vv, float m, float r, float dt, float qa) {
    float dt2 = dt * dt, s, kp, kv, y, opp = *pp, opv = *pv;
    /* predict: x' = F x, P' = F P F^T + Q */
    *p += *v * dt;
    *pp = opp + 2 * dt * opv + dt2 * *vv + qa * dt2 * dt2 * 0.25f;
    *pv = opv + dt * *vv + qa * dt2 * dt * 0.5f;
    *vv = *vv + qa * dt2;
    /* update */
    s = *pp + r;
    kp = *pp / s;
    kv = *pv / s;
    y = m - *p;
    *p += kp * y;
    *v += kv * y;
    opp = *pp; opv = *pv;
    *pp = (1 - kp) * opp;
    *pv = (1 - kp) * opv;
    *vv = *vv - kv * opv;
    if (*v > MAX_V) *v = MAX_V;
    if (*v < -MAX_V) *v = -MAX_V;
}

void smooth_update(SmoothFix *s, const GpsFix *f, float smoothing) {
    float mx, mz, r, qa, dt, sigma;
    if (!f->valid || !(f->lat == f->lat) || !(f->lon == f->lon) || f->lat < -90 || f->lat > 90 || f->lon < -180 ||
        f->lon > 180)
        return;
    if (!s->valid) { smooth_snap(s, f); }
    else {
        mx = (float)((f->lon - s->ref_lon) * kx_at(s->ref_lat));
        mz = (float)(-(f->lat - s->ref_lat) * KZ);
        /* Big jump (> 200 m from where we think we are): restart instead of crawling there. */
        if ((mx - s->x) * (mx - s->x) + (mz - s->z) * (mz - s->z) > 200.0f * 200.0f) smooth_snap(s, f);
        else {
            dt = (float)(f->timestamp - s->t);
            if (dt < 0.01f) dt = 0.01f;
            if (dt > 5) { dt = 5; s->vx *= 0.2f; s->vz *= 0.2f; }   /* long gap: forget most of the motion */
            /* process noise: walking accelerations (m/s^2)^2; less with more smoothing */
            qa = (1.0f - smoothing) * 2.0f + 0.2f;
            /* measurement noise from HDOP (~4 m per unit HDOP for phone/GPS-290 quality) */
            sigma = (f->hdop > 0.5f ? f->hdop : 1.0f) * 4.0f;
            r = sigma * sigma * (0.3f + smoothing * 2.0f);
            {   /* remember where the dot is drawn now, so the correction glides in instead of jumping */
                float e = dt > (float)MAX_EXTRAP ? (float)MAX_EXTRAP : dt, g = expf(-dt / GLIDE_TAU);
                s->ox = s->x + s->vx * e + s->ox * g;
                s->oz = s->z + s->vz * e + s->oz * g;
            }
            kf_axis(&s->x, &s->vx, &s->px, &s->pxv, &s->pvx, mx, r, dt, qa);
            kf_axis(&s->z, &s->vz, &s->pz, &s->pzv, &s->pvz, mz, r, dt, qa);
            s->ox -= s->x;
            s->oz -= s->z;
            if (s->ox * s->ox + s->oz * s->oz > 15.0f * 15.0f) s->ox = s->oz = 0;
            if (f->speed_kmh >= 0 && f->speed_kmh < 0.7f) { s->vx *= 0.5f; s->vz *= 0.5f; }   /* standing still: no drift */
            s->lon = s->ref_lon + s->x / kx_at(s->ref_lat);
            s->lat = s->ref_lat - s->z / KZ;
            s->acc_m = sqrtf(0.5f * (s->px + s->pz)) + sigma * 0.5f;
            s->t = f->timestamp;
            s->speed_kmh += (f->speed_kmh - s->speed_kmh) * 0.5f;
            /* keep the reference near the fix so the flat-earth approximation stays good */
            if (fabsf(s->x) > 2000 || fabsf(s->z) > 2000) {
                double la = s->ref_lat - s->z / KZ, lo = s->ref_lon + s->x / kx_at(s->ref_lat);
                s->ref_lat = la; s->ref_lon = lo; s->x = s->z = 0;
            }
        }
    }
    if (f->speed_kmh > 2.0f && f->course_deg >= 0 && f->course_deg <= 360.0f) {
        if (!s->have_heading) { s->heading_deg = f->course_deg; s->have_heading = 1; }
        else {
            float d = fmodf(f->course_deg - s->heading_deg + 540.0f, 360.0f) - 180.0f;
            s->heading_deg = fmodf(s->heading_deg + d * 0.5f + 360.0f, 360.0f);
        }
    }
}

void smooth_tick(SmoothFix *s, double now) {
    double e;
    if (!s->valid) return;
    e = now - s->t;
    if (e < 0) e = 0;
    if (e > MAX_EXTRAP) e = MAX_EXTRAP;
    {
        float g = expf(-(float)(now - s->t) / GLIDE_TAU);
        if (now < s->t) g = 1;
        s->lon = s->ref_lon + (s->x + s->vx * e + s->ox * g) / kx_at(s->ref_lat);
        s->lat = s->ref_lat - (s->z + s->vz * e + s->oz * g) / KZ;
    }
}
