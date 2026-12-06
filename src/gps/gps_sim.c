/* Sim backend: replays a GPX track at walking speed, looping, with linear interpolation and a little
 * deterministic noise so the smoothing filter has something to do.
 *
 * The routes (data/sim/<zone>.gpx, tools/make_sim_route.py) are closed loops routed along OSM ways, so
 * the straight segments between points stay on the footway/road and the loop never teleports. The noise
 * is mostly a slow drift (like real GPS multipath) plus a little jitter: about +-1.5 m in total. */
#include "gps.h"
#include "../core/geo.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXPTS 4096
static double g_lat[MAXPTS], g_lon[MAXPTS], g_cum[MAXPTS];
static int g_n;
static double g_t0, g_start, g_total;
static float g_speed;
static unsigned g_rng = 12345;
static float g_nx, g_nz;           /* slowly drifting noise, metres */

int gpssim_point_count(void) { return g_n; }

static float noise(void) { g_rng = g_rng * 1103515245u + 12345u; return ((g_rng >> 16) & 0x7fff) / 32767.0f * 2.0f - 1.0f; }

static int attr(const char *tag, const char *end, const char *name, double *v) {
    const char *p = tag;
    size_t nl = strlen(name);
    while ((p = strstr(p, name)) && p < end) {
        if ((p == tag || p[-1] == ' ' || p[-1] == '\t' || p[-1] == '\n') && p[nl] == '=') {
            p += nl + 1;
            if (*p == '"' || *p == '\'') p++;
            *v = atof(p);
            return 1;
        }
        p += nl;
    }
    return 0;
}

int gpssim_start(const char *gpx, double t0, float speed, char *status, int n) {
    char *text = plat_load_file(gpx, NULL), *p;
    int i;
    g_n = 0;
    if (!text) { snprintf(status, n, "No GPS: sim file missing"); return -1; }
    for (p = text; (p = strstr(p, "<trkpt")) && g_n < MAXPTS; p += 6) {
        char *end = strchr(p, '>');
        double la, lo;
        if (!end) break;
        if (attr(p, end, "lat", &la) && attr(p, end, "lon", &lo) && la == la && lo == lo && la >= -90 && la <= 90 &&
            lo >= -180 && lo <= 180 && !(g_n > 0 && la == g_lat[g_n - 1] && lo == g_lon[g_n - 1])) {
            g_lat[g_n] = la; g_lon[g_n] = lo; g_n++;
        }
    }
    plat_free_aligned(text);
    if (g_n < 1) { snprintf(status, n, "No GPS: sim track empty"); return -1; }
    if (g_n == 1) { g_lat[1] = g_lat[0]; g_lon[1] = g_lon[0]; g_n = 2; }   /* one spot: a stationary fix */
    g_cum[0] = 0;
    for (i = 1; i < g_n; i++) g_cum[i] = g_cum[i - 1] + geo_distance_m(g_lat[i - 1], g_lon[i - 1], g_lat[i], g_lon[i]);
    g_total = g_cum[g_n - 1];
    g_t0 = t0;
    g_start = -1;
    g_nx = g_nz = 0;
    g_rng = 12345;
    g_speed = speed;
    snprintf(status, n, "SIM GPS");
    plat_log("gps sim: %d points, %.0f m", g_n, g_total);
    return 0;
}

int gpssim_poll(double now, GpsFix *f) {
    double d;
    int lo = 0, hi;
    float t;
    if (g_n < 2) return 0;
    if (g_start < 0 || now < g_start) g_start = now;
    if (g_total < 0.01) d = 0;                /* stationary track: no division by a zero length */
    else {
        d = fmod((now - g_start + g_t0) * g_speed, g_total);
        if (d < 0 || d != d) d = 0;
    }
    hi = g_n - 1;
    while (hi - lo > 1) { int m = (lo + hi) / 2; if (g_cum[m] <= d) lo = m; else hi = m; }
    t = (float)((d - g_cum[lo]) / (g_cum[hi] - g_cum[lo] + 1e-9));
    memset(f, 0, sizeof(*f));
    f->valid = 1;
    g_nx += (noise() * 1.2f - g_nx) * 0.15f;
    g_nz += (noise() * 1.2f - g_nz) * 0.15f;
    f->lat = g_lat[lo] + (g_lat[hi] - g_lat[lo]) * t - (g_nz + noise() * 0.3f) / 110574.0;
    f->lon = g_lon[lo] + (g_lon[hi] - g_lon[lo]) * t + (g_nx + noise() * 0.3f) / (111320.0 * cos(g_lat[lo] * GEO_PI / 180.0));
    f->alt = 20;
    f->speed_kmh = g_total < 0.01 ? 0 : g_speed * 3.6f + noise() * 0.3f;
    if (!(f->lat == f->lat) || !(f->lon == f->lon)) { f->valid = 0; return 0; }
    f->course_deg = (float)geo_bearing_deg(g_lat[lo], g_lon[lo], g_lat[hi], g_lon[hi]);
    f->hdop = 1.2f;
    f->sats = 9;
    return 1;
}

void gpssim_stop(void) { g_n = 0; }

/* Exact (noise-free) track position at a distance along the loop; for tests and the HUD. */
int gpssim_track_at(double d, double *lat, double *lon) {
    int lo = 0, hi;
    double t;
    if (g_n < 2) return 0;
    if (g_total < 0.01) { *lat = g_lat[0]; *lon = g_lon[0]; return 1; }
    d = fmod(d, g_total);
    if (d < 0) d += g_total;
    hi = g_n - 1;
    while (hi - lo > 1) { int m = (lo + hi) / 2; if (g_cum[m] <= d) lo = m; else hi = m; }
    t = (d - g_cum[lo]) / (g_cum[hi] - g_cum[lo] + 1e-9);
    *lat = g_lat[lo] + (g_lat[hi] - g_lat[lo]) * t;
    *lon = g_lon[lo] + (g_lon[hi] - g_lon[lo]) * t;
    return 1;
}
double gpssim_length_m(void) { return g_n >= 2 ? g_total : 0; }
