/* USB GPS backend (PSP only): Sony GPS-290 receiver, or the GPSemu plugin which hooks sceUsbGps* as
 * soon as the sceUSBGps_Driver module starts and feeds phone GPS over Wi-Fi.
 *
 * Start sequence: load USB ACC module, load USB GPS module, start bus/acc/gps drivers, sceUsbGpsOpen.
 * Every step is checked; failures (expected in PPSSPP, or with no receiver) leave a reason in the
 * status string and undo only what succeeded. Nothing here may crash. */
#include "gps.h"
#include <pspkernel.h>
#include <psputility.h>
#include <psputility_usbmodules.h>
#include <pspusb.h>
#include <pspusbacc.h>
#include <pspusbgps.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

/* GPSemu fills only 24 satellite slots with a short count; never trust more than that. */
#define MAX_SATS_TRUSTED 24

enum { ST_ACC_MOD = 1, ST_GPS_MOD = 2, ST_BUS = 4, ST_ACC = 8, ST_GPS = 16, ST_OPEN = 32 };
static int g_steps;
static SceUsbGpsPositionData g_pos __attribute__((aligned(64)));
static SceUsbGpsSatelliteData g_sat __attribute__((aligned(64)));

/* Module load returns 0 or "already loaded" (0x80020139 SCE_KERNEL_ERROR_EXCLUSIVE_LOAD). */
static int load_ok(int r) { return r >= 0 || (unsigned)r == 0x80020139u; }
/* sceUsbStart: 0, or 0x80243002-ish "already started" codes are fine too. */
static int start_ok(int r) { return r >= 0 || (unsigned)r == 0x80243002u; }

int gpsusb_start(char *status, int n) {
    int r;
    g_steps = 0;
    r = sceUtilityLoadUsbModule(PSP_USB_MODULE_ACC);
    if (!load_ok(r)) { snprintf(status, n, "USB ACC module load failed (%08x)", (unsigned)r); goto fail; }
    g_steps |= ST_ACC_MOD;
    r = sceUtilityLoadUsbModule(PSP_USB_MODULE_GPS);
    if (!load_ok(r)) { snprintf(status, n, "USB GPS module load failed (%08x)", (unsigned)r); goto fail; }
    g_steps |= ST_GPS_MOD;
    r = sceUsbStart(PSP_USBBUS_DRIVERNAME, 0, 0);
    if (!start_ok(r)) { snprintf(status, n, "USB bus start failed (%08x)", (unsigned)r); goto fail; }
    g_steps |= ST_BUS;
    r = sceUsbStart(PSP_USBACC_DRIVERNAME, 0, 0);
    if (!start_ok(r)) { snprintf(status, n, "USB acc start failed (%08x)", (unsigned)r); goto fail; }
    g_steps |= ST_ACC;
    r = sceUsbStart(PSP_USBGPS_DRIVERNAME, 0, 0);
    if (!start_ok(r)) { snprintf(status, n, "USB GPS driver start failed (%08x)", (unsigned)r); goto fail; }
    g_steps |= ST_GPS;
    r = sceUsbGpsOpen();
    if (r < 0 && (unsigned)r != PSP_USBGPS_ERROR_ALREADY_OPENED) {
        snprintf(status, n, "sceUsbGpsOpen failed (%08x)", (unsigned)r);
        goto fail;
    }
    g_steps |= ST_OPEN;
    snprintf(status, n, "GPS starting...");
    return 0;
fail:
    gpsusb_stop();
    return -1;
}

static int finite_f(float v) { return v == v && v > -1e30f && v < 1e30f; }

int gpsusb_poll(GpsFix *f, char *status, int n) {
    u32 state = 0;
    int r, i, nsv, used = 0;
    if (!(g_steps & ST_OPEN)) { snprintf(status, n, "No GPS: START > GPS source"); return 0; }
    r = sceUsbGpsGetState(&state);
    if (r < 0) { snprintf(status, n, "GPS state error (%08x)", (unsigned)r); return 0; }
    if (state != PSP_USBGPS_STATE_WORKING) {
        snprintf(status, n, state == PSP_USBGPS_STATE_BUSY ? "GPS initializing..." : "GPS receiver not ready");
        return 0;
    }
    memset(&g_pos, 0, sizeof(g_pos));
    memset(&g_sat, 0, sizeof(g_sat));
    r = sceUsbGpsGetData(&g_pos, &g_sat);
    if (r < 0) { snprintf(status, n, "GPS read error (%08x)", (unsigned)r); return 0; }
    nsv = g_sat.num_sv_view;
    if (nsv > MAX_SATS_TRUSTED) nsv = MAX_SATS_TRUSTED;
    for (i = 0; i < nsv; i++)
        if (g_sat.sv_view[i].used == PSP_USBGPS_SATELLITE_USED && g_sat.sv_view[i].id != 0) used++;
    if (g_pos.mode < PSP_USBGPS_POSITION_MODE_2D || !finite_f(g_pos.latitude) || !finite_f(g_pos.longitude) ||
        g_pos.latitude < -90 || g_pos.latitude > 90 || g_pos.longitude < -180 || g_pos.longitude > 180 ||
        (g_pos.latitude == 0 && g_pos.longitude == 0)) {
        snprintf(status, n, "GPS searching... %d sats", nsv);
        return 0;
    }
    memset(f, 0, sizeof(*f));
    f->valid = 1;
    f->lat = g_pos.latitude;
    f->lon = g_pos.longitude;
    f->alt = finite_f(g_pos.altitude) ? g_pos.altitude : 0;
    f->speed_kmh = finite_f(g_pos.speed) && g_pos.speed >= 0 ? g_pos.speed : 0;
    f->course_deg = finite_f(g_pos.course) ? fmodf(g_pos.course + 360.0f, 360.0f) : -1;
    f->hdop = finite_f(g_pos.hdop) && g_pos.hdop > 0 ? g_pos.hdop : 5.0f;
    f->sats = used ? used : nsv;
    snprintf(status, n, "GPS %s %d sats", g_pos.mode >= PSP_USBGPS_POSITION_MODE_3D ? "3D" : "2D", f->sats);
    return 1;
}

void gpsusb_stop(void) {
    if (g_steps & ST_OPEN) sceUsbGpsClose();
    if (g_steps & ST_GPS) sceUsbStop(PSP_USBGPS_DRIVERNAME, 0, 0);
    if (g_steps & ST_ACC) sceUsbStop(PSP_USBACC_DRIVERNAME, 0, 0);
    if (g_steps & ST_BUS) sceUsbStop(PSP_USBBUS_DRIVERNAME, 0, 0);
    if (g_steps & ST_GPS_MOD) sceUtilityUnloadUsbModule(PSP_USB_MODULE_GPS);
    if (g_steps & ST_ACC_MOD) sceUtilityUnloadUsbModule(PSP_USB_MODULE_ACC);
    g_steps = 0;
}
