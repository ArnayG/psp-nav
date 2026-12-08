/* Decode PNWM fill and coastline into the cached flight mesh. */
#include "flight_map.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define WM_HEADER_SIZE 24
#define WM_MAX_SIZE 300000
#define BIOME_HEADER "PNB1"
#define BIOME_SIZE (4 + FLIGHT_BIOME_COLS * FLIGHT_BIOME_ROWS)
#define CITY_HEADER "PNC1"
#define CITY_BYTES 6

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

static const uint8_t *biome_grid(const uint8_t *buf, size_t size) {
    return buf && size == BIOME_SIZE && !memcmp(buf, BIOME_HEADER, 4) ? buf + 4 : NULL;
}

static FlightBiome grid_biome(const uint8_t *grid, int x, int y) {
    unsigned value = grid[y * FLIGHT_BIOME_COLS + x];
    return value < FLIGHT_BIOME_COUNT ? (FlightBiome)value : FLIGHT_BIOME_UNKNOWN;
}

FlightBiome flight_biome_at(const uint8_t *buf, size_t size, double lat, double lon) {
    const uint8_t *grid = biome_grid(buf, size);
    int x, y;
    if (!grid || !isfinite(lat) || !isfinite(lon) || lat < -90 || lat > 90)
        return FLIGHT_BIOME_UNKNOWN;
    x = (int)(fmod(fmod(lon, 360) + 540, 360));
    y = lat == -90 ? FLIGHT_BIOME_ROWS - 1 : (int)(90 - lat);
    return grid_biome(grid, x, y);
}

/* Coarse colours for legacy installs and raster cells with no land samples. */
static FlightBiome fallback_biome(double lat, double lon) {
    static const struct { float lat, lon, dy, dx; FlightBiome biome; } regions[] = {
        {72, -42, 10, 15, FLIGHT_BIOME_ICE},     /* Greenland ice sheet */
        {35, -114, 5, 7, FLIGHT_BIOME_ARID},     /* Mojave and Sonoran deserts */
        {40, -115, 5, 6, FLIGHT_BIOME_STEPPE},   /* Great Basin */
        {42, -94, 6, 11, FLIGHT_BIOME_FARM},     /* Corn Belt */
        {24, 14, 11, 33, FLIGHT_BIOME_ARID},     /* Sahara and Arabia */
        {-25, 134, 10, 20, FLIGHT_BIOME_ARID},   /* inland Australia */
        {45, 88, 9, 31, FLIGHT_BIOME_STEPPE},    /* Central Asian steppe */
        {-6, -62, 12, 20, FLIGHT_BIOME_FOREST},  /* Amazon */
    };
    unsigned i;
    if (lat < -68 || lat > 83) return FLIGHT_BIOME_ICE;
    for (i = 0; i < sizeof(regions) / sizeof(regions[0]); i++) {
        float x = (lon - regions[i].lon) / regions[i].dx;
        float y = (lat - regions[i].lat) / regions[i].dy;
        if (x * x + y * y < 1) return regions[i].biome;
    }
    return fabs(lat) > 48 && fabs(lat) < 66 ? FLIGHT_BIOME_FOREST : FLIGHT_BIOME_GREEN;
}

static uint32_t biome_color(FlightBiome biome, int x, int y) {
    static const uint32_t colors[] = {
        RGB(106, 136, 86), RGB(55, 100, 69), RGB(101, 133, 79),
        RGB(155, 133, 86), RGB(195, 152, 99), RGB(124, 146, 81),
        RGB(232, 239, 242)
    };
    static const uint32_t fields[] = {
        RGB(111, 145, 77), RGB(125, 148, 83), RGB(146, 148, 85), RGB(132, 154, 93)
    };
    unsigned patch = ((unsigned)x * 1973u + (unsigned)y * 9277u) * 0x9e3779b9u;
    return biome == FLIGHT_BIOME_FARM ? fields[patch >> 30] : colors[biome];
}

static uint32_t land_col(const uint8_t *grid, int kind, double lat, double lon) {
    /* The raster uses pixel centres. Bilinear palette sampling gives shared
     * vertices identical colours across PNWM cells and across +/-180 degrees. */
    double gx = lon + 179.5, gy = 89.5 - lat;
    int x = (int)floor(gx), y = (int)floor(gy);
    float fx = (float)(gx - x), fy = (float)(gy - y);
    uint32_t c[4], result = RGB(0, 0, 0);
    int i, shift;
    if (kind == 3) return FLIGHT_WATER;
    for (i = 0; i < 4; i++) {
        int col = (x + (i & 1) + FLIGHT_BIOME_COLS) % FLIGHT_BIOME_COLS;
        int row = y + (i >> 1);
        FlightBiome biome;
        if (row < 0) row = 0;
        if (row >= FLIGHT_BIOME_ROWS) row = FLIGHT_BIOME_ROWS - 1;
        biome = grid ? grid_biome(grid, col, row) : FLIGHT_BIOME_UNKNOWN;
        if (biome == FLIGHT_BIOME_UNKNOWN) biome = fallback_biome(89.5 - row, col - 179.5);
        c[i] = biome_color(biome, col, row);
    }
    for (shift = 0; shift < 24; shift += 8) {
        float north = (1 - fx) * ((c[0] >> shift) & 255) + fx * ((c[1] >> shift) & 255);
        float south = (1 - fx) * ((c[2] >> shift) & 255) + fx * ((c[3] >> shift) & 255);
        result |= (uint32_t)((1 - fy) * north + fy * south + 0.5f) << shift;
    }
    return result;
}
static uint32_t line_col(int kind) {
    if (kind == 4) return RGB(164, 194, 183);
    if (kind == 6) return RGB(160, 30, 30);
    return RGB(128, 108, 84);
}
/* pass 0: count per cell; pass 1: write */
static int wm_walk(FlightMap *map, const uint8_t *buf, size_t size, const uint8_t *grid, int pass) {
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
                        map->tv[c->t0 + c->nt++] = (Vertex){land_col(grid, kind, LAT(k + j), LON(k + j)), x, 0, z};
                    }
                }
            } else if (geom == 2) {
                /* The global fill already defines the shore. Its independently
                 * simplified coastline can streak across the fill and ocean. */
                if (map->version == 2 && kind == 4) continue;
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

static int decode(FlightMap *map, const uint8_t *buf, size_t size, const uint8_t *grid) {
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
    if (!map->cell || wm_walk(map, buf, size, grid, 0) != 0) return -1;
    for (i = 0; i < map->nx * map->nz; i++) {
        FlightMapCell *c = &map->cell[i];
        c->t0 = t; t += c->nt; c->nt = 0;
        c->l0 = l; l += c->nl; c->nl = 0;
    }
    if (t) map->tv = plat_alloc_aligned((size_t)t * sizeof(Vertex));
    if (l) map->lv = plat_alloc_aligned((size_t)l * sizeof(Vertex));
    if ((t && !map->tv) || (l && !map->lv) || wm_walk(map, buf, size, grid, 1) != 0) return -1;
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

int flight_map_decode(FlightMap *map, const uint8_t *buf, size_t size,
                      const uint8_t *biomes, size_t biome_size) {
    flight_map_free(map);
    if (decode(map, buf, size, biome_grid(biomes, biome_size)) == 0) return 0;
    flight_map_free(map);
    return -1;
}

int flight_map_decode_cities(FlightMap *map, const uint8_t *buf, size_t size) {
    size_t offset;
    map->city_count = 0;
    if (!buf || size < 4 || size > 4 + CITY_BYTES * FLIGHT_MAX_CITIES ||
        (size - 4) % CITY_BYTES || memcmp(buf, CITY_HEADER, 4)) return -1;
    for (offset = 4; offset < size; offset += CITY_BYTES) {
        int16_t xy[2];
        uint16_t rank;
        double lon, lat;
        memcpy(xy, buf + offset, sizeof(xy));
        memcpy(&rank, buf + offset + sizeof(xy), sizeof(rank));
        lon = xy[0] / 128.0;
        lat = xy[1] / 128.0;
        if (lon < -180 || lon > 180 || lat < -90 || lat > 90 || rank < 1 || rank > 3) {
            map->city_count = 0;
            return -1;
        }
        if (lon >= map->xmin && lon <= map->xmax && lat >= map->ymin && lat <= map->ymax) {
            FlightCity *city = &map->cities[map->city_count++];
            flight_map_project(map, lat, lon, &city->x, &city->z);
            city->size = rank;
        }
    }
    return 0;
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
