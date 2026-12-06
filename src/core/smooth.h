/* GPS smoothing: per-axis constant-velocity Kalman filter in local metres (state = position + velocity),
 * measurement noise from HDOP. A random-walk (position-only) filter trails a walker by v*dt*(1-k)/k
 * (~1.5 m at 5 Hz); the velocity state removes that lag for steady walking. Between GPS samples
 * smooth_tick() extrapolates along the filtered velocity so the dot and the avatar move every frame
 * instead of stepping at 5 Hz. */
#ifndef PN_SMOOTH_H
#define PN_SMOOTH_H
#include "../gps/gps.h"

typedef struct {
    int valid;
    double lat, lon;        /* filtered position, extrapolated to the last smooth_tick() time */
    float heading_deg;      /* from course while moving > 2 km/h, else held */
    int have_heading;
    float speed_kmh;
    float acc_m;            /* 1-sigma estimate, for the accuracy halo */
    double t;               /* time of last GPS update */
    /* internal */
    double ref_lat, ref_lon;
    float x, z, px, pz;     /* position (metres from ref) and its variance */
    float vx, vz;           /* velocity, m/s (+x east, +z south) */
    float pxv, pzv, pvx, pvz; /* position-velocity covariance and velocity variance */
    float ox, oz;           /* display offset left by the last correction; decays so the dot glides */
} SmoothFix;

void smooth_reset(SmoothFix *s);
/* smoothing: 0 = raw, 0.95 = very smooth (config [gps] smoothing). */
void smooth_update(SmoothFix *s, const GpsFix *f, float smoothing);
/* Call every frame: moves lat/lon along the filtered velocity to time `now` (at most 1 s past the
 * last sample, so a lost signal stops the dot instead of letting it wander off). */
void smooth_tick(SmoothFix *s, double now);
/* Snap filter to a position (e.g. after switching GPS backends). */
void smooth_snap(SmoothFix *s, const GpsFix *f);
#endif
