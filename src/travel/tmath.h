/* Travel math (pure C, unit-tested): great-circle interpolation, region choice, airports, flight profile. */
#ifndef PN_TMATH_H
#define PN_TMATH_H

/* Point at fraction f (0..1) along the great circle from (lat1,lon1) to (lat2,lon2) (slerp on the sphere). */
void gc_interp(double lat1, double lon1, double lat2, double lon2, double f, double *lat, double *lon);

/* Choose the longitude equivalent closest to reference (continuous across the date line). */
double lon_near(double lon, double reference);

/* The equirectangular map cuts out the polar cap on routes that cross it.
 * before < after marks a cut, with a fully hidden switch at their midpoint. */
typedef struct { float before, after; } FlightPolarCut;
FlightPolarCut flight_polar_cut(double lat0, double lon0, double lat1, double lon1);
float flight_polar_sample(FlightPolarCut cut, float s, float *blackout);

/* Region choice: bbox[i] = {minLon, minLat, maxLon, maxLat}. Returns the index of the smallest bbox that
 * contains the point, else -1. region_nearest: the bbox closest to the point (0 distance if inside). */
int region_pick(const double (*bbox)[4], int n, double lat, double lon);
int region_nearest(const double (*bbox)[4], int n, double lat, double lon);

/* Built-in airport table (IATA code -> airport coordinates), with optional [lat, lon] fallback. 1 = found. */
int airport_lookup(const char *code, const double ll[2], double *lat, double *lon);

/* Flight timeline. t = seconds since departure. Returns the phase and writes:
 *   s    = fraction of the route flown (0..1)
 *   alt  = altitude as a fraction of cruise (0 on the ground, 1 at cruise)
 *   pitch_deg = nose up (+) / down (-) */
enum { FL_TAKEOFF, FL_CLIMB, FL_CRUISE, FL_DESCENT, FL_LANDED };
#define FLIGHT_SECONDS 15.0f
int flight_profile(float t, float *s, float *alt, float *pitch_deg);

/* Plane and chase-camera scale at altitude fraction alt: kg on the ground (true size against the runway),
 * growing to 1 (the cartoon cruise size) during the climb. */
float flight_scale(float alt, float kg);

/* Route fraction over time with runway-scale ground runs. The flight_profile speed curve is fine in the air
 * but rolls the plane a route-length-dependent distance on the ground, so the ends are replaced by fixed
 * kinematics in runway lengths: from rest at FLIGHT_RW_START runway lengths past the threshold, lift-off
 * FLIGHT_LIFT runway lengths later at FLIGHT_LIFT_T; touchdown FLIGHT_ROLLOUT runway lengths before the stop
 * point (FLIGHT_RW_STOP runway lengths past the far threshold), braking to rest at FLIGHT_STOP_T. The speed
 * blends into the scaled profile during the climb and descent. run0/run1 = runway length as a fraction of
 * the route at the origin / destination, each clamped to FLIGHT_RUN_MAX. tab holds FLIGHT_TAB_N samples. */
#define FLIGHT_RUN_MAX 0.15f
#define FLIGHT_RW_START 0.06f
#define FLIGHT_LIFT 0.55f
#define FLIGHT_LIFT_T 2.0f
#define FLIGHT_RW_STOP 0.72f
#define FLIGHT_ROLLOUT 0.5f
#define FLIGHT_TOUCH_T 14.55f
#define FLIGHT_STOP_T (FLIGHT_SECONDS + 1.0f)
#define FLIGHT_TAB_DT 0.05f
#define FLIGHT_TAB_N 322
void flight_route_table(float run0, float run1, float *tab);
float flight_route_at(const float *tab, float t);
#endif
