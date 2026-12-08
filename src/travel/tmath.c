#include "tmath.h"
#include <math.h>
#include <string.h>

#define D2R (3.14159265358979323846 / 180.0)

double lon_near(double lon, double reference) {
    double delta = remainder(lon - reference, 360.0);
    return reference + (delta == -180.0 ? 180.0 : delta);
}

void gc_interp(double lat1, double lon1, double lat2, double lon2, double f, double *lat, double *lon) {
    double p1 = lat1 * D2R, l1 = lon1 * D2R, p2 = lat2 * D2R, l2 = lon2 * D2R;
    double a[3] = {cos(p1) * cos(l1), cos(p1) * sin(l1), sin(p1)};
    double b[3] = {cos(p2) * cos(l2), cos(p2) * sin(l2), sin(p2)};
    double d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
    double t[3], v[3], n, w;
    int i;
    if (f <= 0) { *lat = lat1; *lon = lon1; return; }
    if (f >= 1) { *lat = lat2; *lon = lon2; return; }
    for (i = 0; i < 3; i++) t[i] = b[i] - d * a[i];
    n = sqrt(t[0] * t[0] + t[1] * t[1] + t[2] * t[2]);
    w = atan2(n, d) * f;
    if (n < 1e-12) {
        if (d > 0) { *lat = lat1; *lon = lon1; return; }
        /* Exact antipodes have infinitely many routes. Choose the eastward tangent. */
        t[0] = -sin(l1); t[1] = cos(l1); t[2] = 0;
        n = 1;
    }
    d = cos(w);
    w = sin(w) / n;
    for (i = 0; i < 3; i++) v[i] = d * a[i] + w * t[i];
    *lat = atan2(v[2], sqrt(v[0] * v[0] + v[1] * v[1])) / D2R;
    *lon = atan2(v[1], v[0]) / D2R;
}

FlightPolarCut flight_polar_cut(double lat0, double lon0, double lat1, double lon1) {
    const double pole = lat0 + lat1 >= 0 ? 1.0 : -1.0;
    double high_endpoint = fmax(pole * lat0, pole * lat1);
    double cap = fmax(86, high_endpoint + 0.1 * (90 - high_endpoint));
    double lo = 0, hi = 1, lat, lon, peak;
    FlightPolarCut cut = {0, 0};
    int i;
    /* Latitude in the pole's direction has at most one interior maximum on the short arc. */
    for (i = 0; i < 24; i++) {
        double a = (2 * lo + hi) / 3, b = (lo + 2 * hi) / 3, other;
        gc_interp(lat0, lon0, lat1, lon1, a, &lat, &lon);
        gc_interp(lat0, lon0, lat1, lon1, b, &other, &lon);
        if (pole * lat < pole * other) lo = a;
        else hi = b;
    }
    peak = (lo + hi) * 0.5;
    gc_interp(lat0, lon0, lat1, lon1, peak, &lat, &lon);
    if (lat * pole < cap || lat * pole <= high_endpoint + 1e-7) return cut;
    lo = 0; hi = peak;
    for (i = 0; i < 24; i++) {
        double mid = (lo + hi) * 0.5;
        gc_interp(lat0, lon0, lat1, lon1, mid, &lat, &lon);
        if (pole * lat < cap) lo = mid;
        else hi = mid;
    }
    cut.before = (float)lo;
    lo = peak; hi = 1;
    for (i = 0; i < 24; i++) {
        double mid = (lo + hi) * 0.5;
        gc_interp(lat0, lon0, lat1, lon1, mid, &lat, &lon);
        if (pole * lat >= cap) lo = mid;
        else hi = mid;
    }
    cut.after = (float)hi;
    return cut;
}

float flight_polar_sample(FlightPolarCut cut, float s, float *blackout) {
    *blackout = 0;
    if (cut.before >= cut.after) return s;
    if (s <= cut.before) {
        *blackout = fmaxf(0, 1 - (cut.before - s) / 0.05f);
        return s;
    }
    if (s >= cut.after) {
        *blackout = fmaxf(0, 1 - (s - cut.after) / 0.05f);
        return s;
    }
    *blackout = 1;
    return s < (cut.before + cut.after) * 0.5f ? cut.before : cut.after;
}

int region_pick(const double (*bbox)[4], int n, double lat, double lon) {
    int i, best = -1;
    double ba = 1e30;
    for (i = 0; i < n; i++) {
        const double *b = bbox[i];
        double area = (b[2] - b[0]) * (b[3] - b[1]);
        if (lon >= b[0] && lon <= b[2] && lat >= b[1] && lat <= b[3] && area < ba) { ba = area; best = i; }
    }
    return best;
}

int region_nearest(const double (*bbox)[4], int n, double lat, double lon) {
    int i, best = -1;
    double bd = 1e30;
    for (i = 0; i < n; i++) {
        const double *b = bbox[i];
        double dx = lon < b[0] ? b[0] - lon : lon > b[2] ? lon - b[2] : 0;
        double dy = lat < b[1] ? b[1] - lat : lat > b[3] ? lat - b[3] : 0;
        double d;
        dx *= cos(lat * D2R);
        d = dx * dx + dy * dy;
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

int airport_lookup(const char *code, const double ll[2], double *lat, double *lon) {
    static const struct { const char *c; double la, lo; } T[] = {
        {"SFO", 37.6189, -122.3750}, {"SJC", 37.3626, -121.9291}, {"OAK", 37.7126, -122.2197},
        {"ORD", 41.9742, -87.9073},  {"BOS", 42.3656, -71.0096},
        {"ATL", 33.6407, -84.4277},  {"JFK", 40.6413, -73.7781},  {"LAX", 33.9416, -118.4085},
        {"SEA", 47.4502, -122.3088}, {"DEN", 39.8561, -104.6737}, {"MCO", 28.4312, -81.3081}};
    unsigned i;
    for (i = 0; code && i < sizeof(T) / sizeof(T[0]); i++)
        if (!strcmp(code, T[i].c)) { *lat = T[i].la; *lon = T[i].lo; return 1; }
    if (ll && ll[0] >= -90 && ll[0] <= 90 && ll[1] >= -180 && ll[1] <= 180) {
        *lat = ll[0]; *lon = ll[1];
        return 1;
    }
    return 0;
}

static float smoothstep(float a, float b, float x) {
    float t = (x - a) / (b - a);
    t = t < 0 ? 0 : t > 1 ? 1 : t;
    return t * t * (3 - 2 * t);
}

/* Timeline (seconds): 0-2 takeoff roll and lift-off (rotation at 1.75 s, wheels up at 2), 2-4.5 climb, 4.5-11.5 cruise, 11.5-14.5 descent,
 * 14.5-15 flare and touchdown. The route fraction follows a speed curve: slow on the runway, fast in cruise. */
int flight_profile(float t, float *s, float *alt, float *pitch) {
    /* speed weights per second: integrate a piecewise speed curve, normalised to 1 at FLIGHT_SECONDS */
    static const float K[5] = {0.0f, 2.0f, 4.5f, 11.5f, 15.0f};
    float total, flown, x, a;
    int ph;
    /* speed(t): ramps 0->1 over 0..4.5 s, 1 in cruise, ramps 1->0.15 over 11.5..15 s */
#define SPEED_INT(T) ((T) <= K[2] ? 0.5f * (T) * (T) / K[2] : \
                      (T) <= K[3] ? 0.5f * K[2] + ((T) - K[2]) : \
                      0.5f * K[2] + (K[3] - K[2]) + ((T) - K[3]) - 0.425f * ((T) - K[3]) * ((T) - K[3]) / (K[4] - K[3]))
    if (t < 0) t = 0;
    x = t > K[4] ? K[4] : t;
    total = SPEED_INT(K[4]);
    flown = SPEED_INT(x);
#undef SPEED_INT
    *s = flown / total;
    if (*s > 1) *s = 1;
    a = smoothstep(1.9f, K[2], t) * (1.0f - smoothstep(K[3], 14.6f, t));
    *alt = a;
    if (t < 1.75f) { ph = FL_TAKEOFF; *pitch = 0; }
    else if (t < K[2]) { ph = t < K[1] ? FL_TAKEOFF : FL_CLIMB; *pitch = 14.0f * (1.0f - smoothstep(3.2f, K[2], t)); }
    else if (t < K[3]) { ph = FL_CRUISE; *pitch = 0; }
    else if (t < K[4]) { ph = FL_DESCENT; *pitch = t < 14.4f ? -6.0f * (1.0f - smoothstep(13.5f, 14.4f, t)) : 5.0f; }
    else { ph = FL_LANDED; *pitch = 0; }
    return ph;
}

float flight_scale(float alt, float kg) {
    return kg + (1.0f - kg) * smoothstep(0.02f, 0.55f, alt);
}

/* speed (route fraction per second) at t; c scales the profile part */
static float route_speed(float t, float run0, float run1, float c) {
    const float a = 2.0f * FLIGHT_LIFT / (FLIGHT_LIFT_T * FLIGHT_LIFT_T);
    const float td = FLIGHT_STOP_T - FLIGHT_TOUCH_T, b = 2.0f * FLIGHT_ROLLOUT / (td * td);
    float tau = FLIGHT_STOP_T - t, w0 = smoothstep(FLIGHT_LIFT_T, 4.5f, t), w1 = 1.0f - smoothstep(11.8f, FLIGHT_TOUCH_T, t);
    float vg = run0 * a * (t < FLIGHT_LIFT_T ? t : FLIGHT_LIFT_T);           /* accelerate, then hold lift-off speed */
    float vl = run1 * b * (tau < 0 ? 0 : tau < td ? tau : td);              /* steady approach, then brake */
    float s0, s1, alt, pitch;
    flight_profile(t - 0.005f, &s0, &alt, &pitch);
    flight_profile(t + 0.005f, &s1, &alt, &pitch);
    return vg * (1.0f - w0) + c * (s1 - s0) / 0.01f * w0 * w1 + vl * (1.0f - w1);
}

void flight_route_table(float run0, float run1, float *tab) {
    const int sub = 8;
    double ground = 0, air = 0, c, acc = 0;
    int i, k;
    run0 = run0 < 0 ? 0 : run0 > FLIGHT_RUN_MAX ? FLIGHT_RUN_MAX : run0;
    run1 = run1 < 0 ? 0 : run1 > FLIGHT_RUN_MAX ? FLIGHT_RUN_MAX : run1;
    /* split the integral into the ground kinematics (c = 0) and the profile part, then scale the profile so
     * the whole flight covers exactly the route (midpoint rule; the ground parts are linear in t so exact) */
    for (i = 0; i < (FLIGHT_TAB_N - 1) * sub; i++) {
        float t = (i + 0.5f) * FLIGHT_TAB_DT / sub, g = route_speed(t, run0, run1, 0);
        ground += g * FLIGHT_TAB_DT / sub;
        air += (route_speed(t, run0, run1, 1) - g) * FLIGHT_TAB_DT / sub;
    }
    c = air > 1e-9 ? (1.0 - ground) / air : 0;
    tab[0] = 0;
    for (i = 1; i < FLIGHT_TAB_N; i++) {
        for (k = 0; k < sub; k++)
            acc += route_speed(((i - 1) * sub + k + 0.5f) * FLIGHT_TAB_DT / sub, run0, run1, (float)c) * FLIGHT_TAB_DT / sub;
        tab[i] = acc > 1 ? 1.0f : (float)acc;
    }
    tab[FLIGHT_TAB_N - 1] = 1;
}

float flight_route_at(const float *tab, float t) {
    float x = t / FLIGHT_TAB_DT;
    int i;
    if (x <= 0) return 0;
    if (x >= FLIGHT_TAB_N - 1) return 1;
    i = (int)x;
    return tab[i] + (tab[i + 1] - tab[i]) * (x - i);
}
