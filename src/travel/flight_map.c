/* Decode PNWM fill and coastline into the cached flight mesh. */
#include "flight_map.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define WM_HEADER_SIZE 24
#define WM_MAX_SIZE 300000

void flight_map_project(const FlightMap *map, double lat, double lon, float *x, float *z) {
    *x = (float)((lon - map->lon0) * FLIGHT_X_DEG);
    *z = (float)(-(lat - map->lat0) * FLIGHT_Z_DEG);
}

int flight_map_grid_index(double value, int start, int count) {
    int i = (int)floor((value - start) / 2);
    return i < 0 ? 0 : i >= count ? count - 1 : i;
}

static int cell_of(const FlightMap *map, double lat, double lon) {
    return flight_map_grid_index(lat, map->south, map->nz) * map->nx + flight_map_grid_index(lon, map->west, map->nx);
}

/* The vector basemap has no landcover. Blend across latitude bands for a coarse climate tint. */
static uint32_t land_col(int kind, double lat) {
    static const struct { float lat; uint32_t color; } palette[] = {
        { 0, RGB(55, 111, 73)}, {14, RGB(68, 124, 77)}, {27, RGB(197, 163, 107)},
        {32, RGB(177, 155, 97)}, {40, RGB(107, 141, 83)}, {55, RGB(76, 116, 83)},
        {66, RGB(134, 147, 127)}, {78, RGB(220, 230, 231)}, {90, RGB(239, 245, 249)}
    };
    float latitude = (float)fabs(lat);
    unsigned i = 1;
    if (kind == 3) return FLIGHT_WATER;
    while (i + 1 < sizeof(palette) / sizeof(palette[0]) && latitude > palette[i].lat) i++;
    {
        float t = (latitude - palette[i - 1].lat) / (palette[i].lat - palette[i - 1].lat);
        uint32_t a = palette[i - 1].color, b = palette[i].color, color = RGB(0, 0, 0);
        int shift;
        for (shift = 0; shift < 24; shift += 8) {
            int from = (a >> shift) & 255, to = (b >> shift) & 255;
            color |= (uint32_t)(from + (to - from) * t + 0.5f) << shift;
        }
        return color;
    }
}
static uint32_t line_col(int kind) {
    if (kind == 4) return RGB(164, 194, 183);
    if (kind == 6) return RGB(160, 30, 30);
    return RGB(128, 108, 84);
}
/* pass 0: count per cell; pass 1: write */
static int wm_walk(FlightMap *map, const uint8_t *buf, size_t size, int pass) {
    uint16_t nl;
    size_t off = WM_HEADER_SIZE;
    int li;
    memcpy(&nl, buf + 6, 2);
    for (li = 0; li < nl; li++) {
        uint8_t kind, geom;
        uint16_t np;
        uint32_t bs;
        size_t p, end;
        int pi;
        if (size - off < 8) return -1;
        kind = buf[off];
        geom = buf[off + 1];
        if (geom != 2 && geom != 3) return -1;
        memcpy(&np, buf + off + 2, 2);
        memcpy(&bs, buf + off + 4, 4);
        p = off + 8;
        if (bs > size - p || (bs & 1)) return -1;
        end = p + bs;
        for (pi = 0; pi < np; pi++) {
            uint16_t cnt;
            const int16_t *xy;
            int k;
            if (end - p < 2) return -1;
            memcpy(&cnt, buf + p, 2);
            xy = (const int16_t *)(buf + p + 2);   /* 2-byte aligned: the buffer is 16-byte aligned, offsets even */
            p += 2 + (size_t)cnt * 4;
            if (p > end || (geom == 3 ? cnt < 3 || cnt % 3 : cnt < 2)) return -1;
#define LON(i) (map->lon0 + xy[2 * (i)] * map->q)
#define LAT(i) (map->lat0 + xy[2 * (i) + 1] * map->q)
            if (pass == 0) {
                for (k = 0; k < cnt; k++)
                    if (LON(k) < map->xmin - map->q || LON(k) > map->xmax + map->q ||
                        LAT(k) < map->ymin - map->q || LAT(k) > map->ymax + map->q) return -1;
            }
            if (geom == 3) {
                for (k = 0; k + 2 < cnt; k += 3) {
                    double cla = (LAT(k) + LAT(k + 1) + LAT(k + 2)) / 3, clo = (LON(k) + LON(k + 1) + LON(k + 2)) / 3;
                    FlightMapCell *c = &map->cell[cell_of(map, cla, clo)];
                    int j;
                    if (pass == 0) { c->nt += 3; continue; }
                    for (j = 0; j < 3; j++) {
                        float x, z;
                        flight_map_project(map, LAT(k + j), LON(k + j), &x, &z);
                        map->tv[c->t0 + c->nt++] = (Vertex){land_col(kind, LAT(k + j)), x, 0, z};
                    }
                }
            } else if (geom == 2) {
                for (k = 0; k + 1 < cnt; k++) {
                    FlightMapCell *c = &map->cell[cell_of(map, (LAT(k) + LAT(k + 1)) / 2, (LON(k) + LON(k + 1)) / 2)];
                    float x, z;
                    if (pass == 0) { c->nl += 2; continue; }
                    flight_map_project(map, LAT(k), LON(k), &x, &z);
                    map->lv[c->l0 + c->nl++] = (Vertex){line_col(kind), x, 0.02f, z};
                    flight_map_project(map, LAT(k + 1), LON(k + 1), &x, &z);
                    map->lv[c->l0 + c->nl++] = (Vertex){line_col(kind), x, 0.02f, z};
                }
            }
#undef LON
#undef LAT
        }
        if (p != end) return -1;
        off = end;
    }
    return off == size ? 0 : -1;
}

void flight_map_free(FlightMap *map) {
    if (map->tv) plat_free_aligned(map->tv);
    if (map->lv) plat_free_aligned(map->lv);
    free(map->cell);
    memset(map, 0, sizeof(*map));
}

static int decode(FlightMap *map, const uint8_t *buf, size_t size) {
    int i, t = 0, l = 0;
    uint16_t version = 2;
    uint32_t span = 180 | (90u << 16);
    if (buf) {
        if (size < WM_HEADER_SIZE || size > WM_MAX_SIZE || memcmp(buf, "PNWM", 4)) return -1;
        memcpy(&version, buf + 4, 2);
        memcpy(&map->lon0, buf + 8, 4);
        memcpy(&map->lat0, buf + 12, 4);
        memcpy(&map->q, buf + 16, 4);
        memcpy(&span, buf + 20, 4);
        if (!isfinite(map->lon0) || !isfinite(map->lat0) || !(map->q > 0 && map->q <= 1)) return -1;
    }
    map->version = version;
    if (version == 1 && span == 0) {
        map->xmin = -127.5; map->xmax = -65;
        map->ymin = 23; map->ymax = 50.5;
    } else if (version == 2) {
        map->xmin = map->lon0 - (span & 0xffff); map->xmax = map->lon0 + (span & 0xffff);
        map->ymin = map->lat0 - (span >> 16); map->ymax = map->lat0 + (span >> 16);
    } else return -1;
    if (map->xmin < -180 || map->xmax > 180 || map->xmin >= map->xmax ||
        map->ymin < -90 || map->ymax > 90 || map->ymin >= map->ymax) return -1;
    map->wraps = map->xmin == -180 && map->xmax == 180;
    map->west = 2 * (int)floor(map->xmin / 2);
    map->south = 2 * (int)floor(map->ymin / 2);
    map->nx = (int)ceil((map->xmax - map->west) / 2);
    map->nz = (int)ceil((map->ymax - map->south) / 2);
    if (!buf) return 0;  /* Ocean alone needs no cached vertices or cells. */
    map->cell = calloc((size_t)map->nx * map->nz, sizeof(*map->cell));
    if (!map->cell || wm_walk(map, buf, size, 0) != 0) return -1;
    for (i = 0; i < map->nx * map->nz; i++) {
        FlightMapCell *c = &map->cell[i];
        c->t0 = t; t += c->nt; c->nt = 0;
        c->l0 = l; l += c->nl; c->nl = 0;
    }
    if (t) map->tv = plat_alloc_aligned((size_t)t * sizeof(Vertex));
    if (l) map->lv = plat_alloc_aligned((size_t)l * sizeof(Vertex));
    if ((t && !map->tv) || (l && !map->lv) || wm_walk(map, buf, size, 1) != 0) return -1;
    for (i = 0; i < map->nx * map->nz; i++) {
        FlightMapCell *c = &map->cell[i];
        int k;
        c->bmin[0] = c->bmin[2] = 1e9f; c->bmax[0] = c->bmax[2] = -1e9f;
        c->bmin[1] = 0; c->bmax[1] = 0.05f;
        for (k = 0; k < c->nt + c->nl; k++) {
            const Vertex *v = k < c->nt ? &map->tv[c->t0 + k] : &map->lv[c->l0 + k - c->nt];
            if (v->x < c->bmin[0]) c->bmin[0] = v->x;
            if (v->x > c->bmax[0]) c->bmax[0] = v->x;
            if (v->z < c->bmin[2]) c->bmin[2] = v->z;
            if (v->z > c->bmax[2]) c->bmax[2] = v->z;
        }
    }
    if (t) plat_cache_flush(map->tv, (size_t)t * sizeof(Vertex));
    if (l) plat_cache_flush(map->lv, (size_t)l * sizeof(Vertex));
    plat_log("travel: world map %d tri verts, %d line verts (%.0f KB)", t, l, (t + l) * 16 / 1024.0);
    return 0;
}

int flight_map_decode(FlightMap *map, const uint8_t *buf, size_t size) {
    flight_map_free(map);
    if (decode(map, buf, size) == 0) return 0;
    flight_map_free(map);
    return -1;
}

static float edge(const Vertex *a, const Vertex *b, float x, float z) {
    return (b->x - a->x) * (z - a->z) - (b->z - a->z) * (x - a->x);
}

uint32_t flight_map_color_at(const FlightMap *map, double lat, double lon) {
    const FlightMapCell *cell;
    float x, z;
    int i;
    if (!map->cell || !isfinite(lat) || !isfinite(lon) || lat < map->ymin || lat > map->ymax)
        return FLIGHT_WATER;
    if (map->wraps) {
        lon = fmod(lon, 360.0);
        if (lon < -180) lon += 360;
        if (lon > 180) lon -= 360;
    }
    if (lon < map->xmin || lon > map->xmax) return FLIGHT_WATER;
    flight_map_project(map, lat, lon, &x, &z);
    cell = &map->cell[cell_of(map, lat, lon)];
    /* Later fills (such as PNWM v1 lakes) cover earlier fills. */
    for (i = cell->nt; i > 0; i -= 3) {
        const Vertex *v = &map->tv[cell->t0 + i - 3];
        float a = edge(v + 1, v + 2, x, z), b = edge(v + 2, v, x, z), c = edge(v, v + 1, x, z);
        float sum = a + b + c;
        uint32_t color = RGB(0, 0, 0);
        int shift;
        /* The projection flips north into -z, so valid triangles have negative area. */
        if (sum >= 0 || a > 0 || b > 0 || c > 0) continue;
        for (shift = 0; shift < 24; shift += 8) {
            float channel = a * ((v[0].abgr >> shift) & 255) +
                            b * ((v[1].abgr >> shift) & 255) +
                            c * ((v[2].abgr >> shift) & 255);
            color |= (uint32_t)(channel / sum + 0.5f) << shift;
        }
        return color;
    }
    return FLIGHT_WATER;
}
