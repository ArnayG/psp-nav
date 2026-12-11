/* GPS interface. Backends: usb (PSP sceUsbGps: GPSemu or a real GPS-290), sim (GPX replay), fixed (manual). */
#ifndef PN_GPS_H
#define PN_GPS_H
#include "../platform/plat.h"

typedef struct {
    int valid;
    double lat, lon;
    float alt, speed_kmh, course_deg, hdop;
    int sats;
    double timestamp;          /* plat_time() of the sample */
} GpsFix;

enum { GPS_USB, GPS_SIM, GPS_FIXED, GPS_BACKEND_COUNT };

typedef struct {
    double sim_time_offset;    /* seconds into the GPX at start */
    float sim_speed_mps;       /* replay speed, default 1.4 */
    double fixed_lat, fixed_lon;
    const char *sim_gpx;
} GpsOpts;

int  gps_backend_from_name(const char *name);   /* -1 if unknown */
const char *gps_backend_name(int b);            /* "usb"/"sim"/"fixed" */
/* Move the Manual position (backend "fixed") to lat, lon: 1 when it moved, 0 for another backend. */
int  gps_set_fixed(double lat, double lon);
const char *gps_backend_label(int b);           /* "USB"/"Sim"/"Manual" */
int  gps_start(int backend, const GpsOpts *o);   /* 0 = ok; on failure backend stays selected, status says why */
void gps_stop(void);
int  gps_backend(void);
/* Call every frame. Returns 1 when a new sample arrived (written to *out). Input drives 'fixed'. */
int  gps_update(double now, const Input *in, int allow_dpad, GpsFix *out);
/* Short status for the HUD, e.g. "GPS 3D 8 sats", "No GPS: START > GPS source", "SIM". */
const char *gps_status(void);
int  gps_ok(void);                               /* backend running and has had a fix recently */

/* backend entry points */
int  gpsusb_start(char *status, int n);
int  gpsusb_poll(GpsFix *f, char *status, int n); /* 1 = new valid sample */
void gpsusb_stop(void);
int  gpssim_start(const char *gpx, double t0, float speed, char *status, int n);
int  gpssim_poll(double now, GpsFix *f);
void gpssim_stop(void);
/* exposed for tests */
int  gpssim_point_count(void);
int  gpssim_track_at(double d, double *lat, double *lon);   /* noise-free position d metres along the loop */
double gpssim_length_m(void);
#endif
