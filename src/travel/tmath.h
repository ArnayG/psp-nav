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
#endif
