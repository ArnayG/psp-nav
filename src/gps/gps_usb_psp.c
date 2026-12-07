/* USB GPS backend (PSP only): Sony GPS-290 receiver, or the GPSemu plugin which hooks sceUsbGps* as
 * soon as the sceUSBGps_Driver module starts and feeds phone GPS over Wi-Fi.
 *
 * Start sequence: load USB ACC module, load USB GPS module, start bus/acc/gps drivers, sceUsbGpsOpen.
 * Every step is checked; failures (expected in PPSSPP, or with no receiver) leave a reason in the
 * status string and undo only what succeeded. Nothing here may crash. */
#include "gps.h"
#include "../platform/psp/hw.h"
#include <pspkernel.h>
#include <psputility.h>
#include <psputility_usbmodules.h>
#include <pspusb.h>
#include <pspusbacc.h>
#include <pspusbgps.h>
#include <psprtc.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

/* GPSemu fills only 24 satellite slots with a short count; never trust more than that. */
#define MAX_SATS_TRUSTED 24

enum { ST_ACC_MOD = 1, ST_GPS_MOD = 2, ST_BUS = 4, ST_ACC = 8, ST_GPS = 16, ST_OPEN = 32 };
static int owned, borrowed, last_state = -1, last_error;
static u64 last_tick;
static double last_progress;
static int needs_progress = 1;
static SceUsbGpsPositionData g_pos;
static SceUsbGpsSatelliteData g_sat;

static int usb_result(const char *step, int result, double start) {
    plat_log("USB %s = %08x (%.1f ms)", step, (unsigned)result, 1000 * (plat_time() - start));
    return result;
}

static int load_module(int id, int flag, const char *step) {
    double start = plat_time();
    int r = usb_result(step, sceUtilityLoadUsbModule(id), start);
    if (r == 0) owned |= flag;
    else if ((unsigned)r == 0x80020139u || (unsigned)r == 0x80111102u) borrowed |= flag;
    else return r < 0 ? r : -1;
    return 0;
}

static int start_driver(const char *name, int flag) {
    double start = plat_time();
    int r = usb_result(name, sceUsbStart(name, 0, 0), start);
    if (r == 0) owned |= flag;
    else if ((unsigned)r == 0x80243001u) {
        start = plat_time();
        int state = usb_result("verify started driver", sceUsbGetDrvState(name), start);
        if (state != 1) return r;
        borrowed |= flag;
    } else return r < 0 ? r : -1;
    return 0;
}

int gpsusb_start(char *status, int n) {
    const char *step = "load ACC module";
    int r;
    psp_memory_log("before USB GPS");
    last_state = -1;
    last_error = 0;
    needs_progress = 1;
    last_progress = plat_time();
    r = load_module(PSP_USB_MODULE_ACC, ST_ACC_MOD, step);
    if (r < 0) goto fail;
    step = "load GPS module";
    r = load_module(PSP_USB_MODULE_GPS, ST_GPS_MOD, step);
    if (r < 0) goto fail;
    step = "start USB bus";
    r = start_driver(PSP_USBBUS_DRIVERNAME, ST_BUS);
    if (r < 0) goto fail;
    step = "start USB ACC";
    r = start_driver(PSP_USBACC_DRIVERNAME, ST_ACC);
    if (r < 0) goto fail;
    step = "start USB GPS";
    r = start_driver(PSP_USBGPS_DRIVERNAME, ST_GPS);
    if (r < 0) goto fail;
    step = "open GPS";
    double start = plat_time();
    r = usb_result(step, sceUsbGpsOpen(), start);
    if (r == 0) owned |= ST_OPEN;
    else if ((unsigned)r == PSP_USBGPS_ERROR_ALREADY_OPENED) borrowed |= ST_OPEN;
    else goto fail;
    plat_log("USB GPS resources: acquired %02x borrowed %02x", owned, borrowed);
    psp_memory_log("after USB GPS");
    snprintf(status, n, "GPS starting...");
    return 0;
fail:
    if (r >= 0) r = -1;
    last_error = r;
    psp_hw_error(step, r);
    snprintf(status, n, "USB: %s (%08x)", step, (unsigned)r);
    gpsusb_stop();
    return -1;
}

void psp_gps_diagnostics(char *status, size_t size) {
    snprintf(status, size, "GPS owned %02x borrowed %02x state %d err %08x",
             owned, borrowed, last_state, (unsigned)last_error);
}

static void poll_error(const char *step, int error) {
    if (last_error != error) psp_hw_error(step, error);
    last_error = error;
}

static int finite_f(float v) { return v == v && v > -1e30f && v < 1e30f; }

int gpsusb_poll(GpsFix *f, char *status, int n) {
    u32 state = 0;
    int r, i, nsv, used = 0;
    if (!((owned | borrowed) & ST_OPEN)) { snprintf(status, n, "No GPS: START > GPS source"); return 0; }
    r = sceUsbGpsGetState(&state);
    if (r < 0) { poll_error("GPS state", r); snprintf(status, n, "GPS state error (%08x)", (unsigned)r); return 0; }
    if ((int)state != last_state) {
        plat_log("USB GPS receiver state %d -> %u", last_state, (unsigned)state);
        last_state = state;
    }
    if (state != PSP_USBGPS_STATE_WORKING) {
        snprintf(status, n, state == PSP_USBGPS_STATE_BUSY ? "GPS initializing..." : "GPS receiver not ready");
        return 0;
    }
    memset(&g_pos, 0, sizeof(g_pos));
    memset(&g_sat, 0, sizeof(g_sat));
    r = sceUsbGpsGetData(&g_pos, &g_sat);
    if (r < 0) { poll_error("GPS read", r); snprintf(status, n, "GPS read error (%08x)", (unsigned)r); return 0; }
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
    u64 tick;
    double now = plat_time();
    if (g_pos.datetime.year < 1980 || sceRtcCheckValid(&g_pos.datetime) != 0 ||
        sceRtcGetTick(&g_pos.datetime, &tick) < 0) {
        snprintf(status, n, "GPS invalid receiver time");
        return 0;
    }
    if (needs_progress) {
        plat_log("USB GPS receiver clock baseline %llu", (unsigned long long)tick);
        last_tick = tick;
        last_progress = now;
        needs_progress = 0;
        snprintf(status, n, "GPS checking receiver clock");
        return 0;
    }
    if (tick <= last_tick) {
        if (now - last_progress >= 5) {
            snprintf(status, n, "GPS stalled - relaunch if it persists");
            if (!last_error) poll_error("GPS receiver clock stalled", -1);
        }
        return 0;
    }
    if (now - last_progress >= 5)
        plat_log("USB GPS receiver clock recovered %llu", (unsigned long long)tick);
    last_tick = tick;
    last_progress = now;
    last_error = 0;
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
    double start;
    int result;
#define RELEASE(flag, step, call) do { \
    if (owned & (flag)) { \
        start = plat_time(); \
        result = usb_result(step, (call), start); \
        psp_hw_error(step, result); \
    } \
} while (0)
    RELEASE(ST_OPEN, "close GPS", sceUsbGpsClose());
    RELEASE(ST_GPS, "stop USB GPS", sceUsbStop(PSP_USBGPS_DRIVERNAME, 0, 0));
    RELEASE(ST_ACC, "stop USB ACC", sceUsbStop(PSP_USBACC_DRIVERNAME, 0, 0));
    RELEASE(ST_BUS, "stop USB bus", sceUsbStop(PSP_USBBUS_DRIVERNAME, 0, 0));
    RELEASE(ST_GPS_MOD, "unload GPS module", sceUtilityUnloadUsbModule(PSP_USB_MODULE_GPS));
    RELEASE(ST_ACC_MOD, "unload ACC module", sceUtilityUnloadUsbModule(PSP_USB_MODULE_ACC));
#undef RELEASE
    owned = borrowed = 0;
    last_state = -1;
}
