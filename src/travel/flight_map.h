#ifndef PN_FLIGHT_MAP_H
#define PN_FLIGHT_MAP_H

#include "../platform/plat.h"
#include "../ui/palette.h"

#define FLIGHT_X_DEG 8.0f
#define FLIGHT_Z_DEG 10.0f
#define FLIGHT_WATER RGB(43, 93, 145)

typedef struct {
    float bmin[3], bmax[3];
    int t0, nt, l0, nl;
} FlightMapCell;

typedef struct {
    int nx, nz, west, south, version, wraps;
    float lon0, lat0, q;
    double xmin, ymin, xmax, ymax;
    Vertex *tv, *lv;
    FlightMapCell *cell;
} FlightMap;

/* Start with a zero-initialized map. A NULL buffer selects ocean-only fallback. */
int flight_map_decode(FlightMap *map, const uint8_t *buf, size_t size);
void flight_map_free(FlightMap *map);
void flight_map_project(const FlightMap *map, double lat, double lon, float *x, float *z);
int flight_map_grid_index(double value, int start, int count);

/* Sample the base vertex colours before distance haze. */
uint32_t flight_map_color_at(const FlightMap *map, double lat, double lon);

#endif
