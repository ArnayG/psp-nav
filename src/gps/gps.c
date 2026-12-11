#include "gps.h"
#include "../core/geo.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

static int g_backend = -1, g_running;
static char g_status[64] = "No GPS";
static GpsFix g_fixed;
static double g_last_poll, g_last_fix;

static const char *names[] = {"usb", "sim", "fixed"};
static const char *labels[] = {"USB", "Sim", "Manual"};

int gps_backend_from_name(const char *n) {
    int i;
    if (!n) return -1;
    if (!strcmp(n, "manual")) return GPS_FIXED;
    for (i = 0; i < GPS_BACKEND_COUNT; i++) if (!strcmp(n, names[i])) return i;
    return -1;
}
const char *gps_backend_name(int b) { return b >= 0 && b < GPS_BACKEND_COUNT ? names[b] : "?"; }
const char *gps_backend_label(int b) { return b >= 0 && b < GPS_BACKEND_COUNT ? labels[b] : "?"; }
int gps_backend(void) { return g_backend; }
const char *gps_status(void) { return g_status; }

int gps_start(int b, const GpsOpts *o) {
    int r = -1;
    gps_stop();
    g_backend = b;
    g_last_fix = -100;
    g_last_poll = 0;
    switch (b) {
    case GPS_USB:
        r = gpsusb_start(g_status, sizeof(g_status));
        if (r != 0) plat_log("gps usb: %s", g_status);
        break;
    case GPS_SIM:
        r = gpssim_start(o && o->sim_gpx ? o->sim_gpx : "data/sim/walk.gpx", o ? o->sim_time_offset : 0,
                         o && o->sim_speed_mps > 0 ? o->sim_speed_mps : 1.4f, g_status, sizeof(g_status));
        if (r != 0) plat_log("gps sim: %s", g_status);
        break;
    case GPS_FIXED:
        memset(&g_fixed, 0, sizeof(g_fixed));
        g_fixed.valid = 1;
        g_fixed.lat = o ? o->fixed_lat : 37.4274;
        g_fixed.lon = o ? o->fixed_lon : -122.1702;
        g_fixed.hdop = 1.0f;
        g_fixed.sats = 0;
        snprintf(g_status, sizeof(g_status), "Manual position");
        r = 0;
        break;
    default:
        snprintf(g_status, sizeof(g_status), "No GPS: START > GPS source");
    }
    g_running = (r == 0);
    return r;
}

int gps_set_fixed(double lat, double lon) {
    if (g_backend != GPS_FIXED || !g_running) return 0;
    g_fixed.lat = lat;
    g_fixed.lon = lon;
    g_fixed.speed_kmh = 0;
    return 1;
}

void gps_stop(void) {
    if (g_running) {
        if (g_backend == GPS_USB) gpsusb_stop();
        else if (g_backend == GPS_SIM) gpssim_stop();
    }
    g_running = 0;
}

int gps_ok(void) {
    return g_running && (g_backend == GPS_FIXED || g_last_poll - g_last_fix < 5.0);
}

int gps_update(double now, const Input *in, int allow_dpad, GpsFix *out) {
    int got = 0;
    if (!g_running) return 0;
    if (g_backend == GPS_FIXED) {
        float dx = 0, dy = 0, sp = 1.4f, dt = (float)(now - g_last_poll);
        uint32_t h = in ? in->held : 0;
        if (g_last_poll == 0 || dt > 0.5f) dt = 0;
        if (h & BTN_X_UP) dy -= 1;
        if (h & BTN_X_DOWN) dy += 1;
        if (h & BTN_X_LEFT) dx -= 1;
        if (h & BTN_X_RIGHT) dx += 1;
        if (allow_dpad) {
            if (h & BTN_UP) dy -= 1;
            if (h & BTN_DOWN) dy += 1;
            if (h & BTN_LEFT) dx -= 1;
            if (h & BTN_RIGHT) dx += 1;
        }
        if (h & BTN_R) sp = 8.0f;
        g_last_poll = now;
        if (dx != 0 || dy != 0) {
            double m = sp * dt;
            float len = sqrtf(dx * dx + dy * dy);
            g_fixed.lat -= dy / len * m / 110574.0;
            g_fixed.lon += dx / len * m / (111320.0 * cos(g_fixed.lat * GEO_PI / 180.0));
            g_fixed.course_deg = (float)fmod(atan2(dx, -dy) * 180.0 / GEO_PI + 360.0, 360.0);
            g_fixed.speed_kmh = sp * 3.6f;
        } else g_fixed.speed_kmh = 0;
        g_fixed.timestamp = now;
        *out = g_fixed;
        g_last_fix = now;
        snprintf(g_status, sizeof(g_status), "Manual position");
        return 1;
    }
    if (now - g_last_poll < 0.2) return 0;    /* poll at most 5 Hz */
    g_last_poll = now;
    if (g_backend == GPS_USB) {
        got = gpsusb_poll(out, g_status, sizeof(g_status));
    } else if (g_backend == GPS_SIM) {
        got = gpssim_poll(now, out);
        if (got) snprintf(g_status, sizeof(g_status), "SIM GPS %d sats", out->sats);
    }
    if (got) { out->timestamp = now; g_last_fix = now; }
    return got;
}
