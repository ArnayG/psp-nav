/* Geographic math shared by the 2D map and 3D zones. See docs/FORMATS.md "Coordinates". */
#ifndef PN_GEO_H
#define PN_GEO_H

#define GEO_PI 3.14159265358979323846

/* Web Mercator: fractional tile coordinates at zoom z (z may be fractional for smooth zoom). */
void geo_to_tile(double lat, double lon, double z, double *tx, double *ty);
void geo_from_tile(double tx, double ty, double z, double *lat, double *lon);
/* Metres per tile-pixel-unit is latitude dependent; ground metres per tile at zoom z. */
double geo_tile_size_m(double lat, int z);

/* Zone-local equirectangular projection (metres, +x east, +z south). */
typedef struct { double lat0, lon0, kx, kz; } GeoZone;
void geo_zone_init(GeoZone *g, double lat0, double lon0);
void geo_zone_fwd(const GeoZone *g, double lat, double lon, float *x, float *z);
void geo_zone_inv(const GeoZone *g, float x, float z, double *lat, double *lon);

/* Great-circle distance (m) and initial bearing (deg, 0 = north, clockwise). */
double geo_distance_m(double lat1, double lon1, double lat2, double lon2);
double geo_bearing_deg(double lat1, double lon1, double lat2, double lon2);

/* Point-in-polygon; poly is interleaved [lat0, lon0, lat1, lon1, ...]. */
int geo_point_in_poly(double lat, double lon, const double *poly, int npts);

#endif
