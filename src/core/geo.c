#include "geo.h"
#include <math.h>

#define DEG2RAD(d) ((d) * (GEO_PI / 180.0))
#define RAD2DEG(r) ((r) * (180.0 / GEO_PI))
#define EARTH_R 6371008.8

#define MERC_MAX_LAT 85.0511287798   /* Web Mercator limit, same clamp as tools/build_tiles.py */

void geo_to_tile(double lat, double lon, double z, double *tx, double *ty) {
    double n = pow(2.0, z), lr;
    if (!(lat == lat)) lat = 0;              /* NaN: keep map state finite */
    if (!(lon == lon)) lon = 0;
    if (lat > MERC_MAX_LAT) lat = MERC_MAX_LAT;
    if (lat < -MERC_MAX_LAT) lat = -MERC_MAX_LAT;
    lr = DEG2RAD(lat);
    *tx = (lon + 180.0) / 360.0 * n;
    *ty = (1.0 - asinh(tan(lr)) / GEO_PI) / 2.0 * n;
}

void geo_from_tile(double tx, double ty, double z, double *lat, double *lon) {
    double n = pow(2.0, z);
    *lon = tx / n * 360.0 - 180.0;
    *lat = RAD2DEG(atan(sinh(GEO_PI * (1.0 - 2.0 * ty / n))));
}

double geo_tile_size_m(double lat, int z) {
    return 40075016.686 * cos(DEG2RAD(lat)) / (double)(1u << z);
}

void geo_zone_init(GeoZone *g, double lat0, double lon0) {
    g->lat0 = lat0; g->lon0 = lon0;
    g->kx = 111320.0 * cos(DEG2RAD(lat0));
    g->kz = 110574.0;
}

void geo_zone_fwd(const GeoZone *g, double lat, double lon, float *x, float *z) {
    *x = (float)((lon - g->lon0) * g->kx);
    *z = (float)(-(lat - g->lat0) * g->kz);
}

void geo_zone_inv(const GeoZone *g, float x, float z, double *lat, double *lon) {
    *lon = g->lon0 + x / g->kx;
    *lat = g->lat0 - z / g->kz;
}

double geo_distance_m(double lat1, double lon1, double lat2, double lon2) {
    double p1 = DEG2RAD(lat1), p2 = DEG2RAD(lat2);
    double dp = p2 - p1, dl = DEG2RAD(lon2 - lon1);
    double a = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2);
    if (a > 1) a = 1;                        /* rounding near antipodes */
    if (a < 0) a = 0;
    return 2.0 * EARTH_R * atan2(sqrt(a), sqrt(1.0 - a));
}

double geo_bearing_deg(double lat1, double lon1, double lat2, double lon2) {
    double p1 = DEG2RAD(lat1), p2 = DEG2RAD(lat2), dl = DEG2RAD(lon2 - lon1);
    double y = sin(dl) * cos(p2);
    double x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl);
    double b = RAD2DEG(atan2(y, x));
    return b < 0 ? b + 360.0 : b;
}

int geo_point_in_poly(double lat, double lon, const double *poly, int npts) {
    int i, j, in = 0;
    for (i = 0, j = npts - 1; i < npts; j = i++) {
        double yi = poly[2 * i], xi = poly[2 * i + 1], yj = poly[2 * j], xj = poly[2 * j + 1];
        if (((yi > lat) != (yj > lat)) && (lon < (xj - xi) * (lat - yi) / (yj - yi) + xi)) in = !in;
    }
    return in;
}
