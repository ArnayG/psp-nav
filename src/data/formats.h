/* Binary data formats v1. Mirror of docs/FORMATS.md; keep in sync with tools/pnfmt.py. */
#ifndef PN_FORMATS_H
#define PN_FORMATS_H
#include <stdint.h>

#define PN_FMT_VERSION 1

/* ---- generic pack ---- */
#define PAK_KIND_TILES  1
#define PAK_KIND_CHUNKS 2
typedef struct { char magic[4]; uint16_t version, kind; uint32_t count, reserved; } PakHeader;   /* 16 */
typedef struct { uint32_t k0, k1, k2, offset, size; } PakEntry;                                   /* 20 */

/* ---- vector tiles ---- */
#define VT_EXTENT 4096
enum { VT_GEOM_POINT = 1, VT_GEOM_LINE = 2, VT_GEOM_TRI = 3 };
enum { VT_LAYER_WATER = 1, VT_LAYER_LANDUSE, VT_LAYER_WATERWAY, VT_LAYER_BUILDING, VT_LAYER_ROAD, VT_LAYER_PLACE };
enum { ROAD_MOTORWAY = 1, ROAD_TRUNK, ROAD_PRIMARY, ROAD_SECONDARY, ROAD_TERTIARY, ROAD_RESIDENTIAL,
       ROAD_SERVICE, ROAD_FOOTWAY, ROAD_PATH, ROAD_CYCLEWAY, ROAD_RAIL, ROAD_LINK };
enum { LU_PARK = 1, LU_GRASS, LU_FOREST, LU_RESIDENTIAL, LU_COMMERCIAL, LU_INDUSTRIAL, LU_UNIVERSITY,
       LU_SPORTS, LU_CEMETERY, LU_PARKING, LU_FARMLAND, LU_GOLF };
enum { PLACE_CITY = 1, PLACE_TOWN, PLACE_SUBURB, PLACE_POI, PLACE_STREET };
typedef struct { char magic[4]; uint16_t version, layer_count; uint32_t z, x, y; } VtHeader;      /* 20 */
typedef struct { uint8_t kind, geom; uint16_t feature_count; uint32_t byte_size; } VtLayer;       /* 8 */

/* ---- zone chunks ---- */
enum { SUB_TERRAIN = 1, SUB_BUILDING, SUB_GROUND, SUB_TREE, SUB_WATER, SUB_LANDMARK, SUB_PROP };
typedef struct { uint32_t abgr; float x, y, z; } Vertex;                                          /* 16 */
typedef struct { char magic[4]; uint16_t version, submesh_count; int16_t cx, cz;
                 uint16_t collider_count, pad; float bmin[3], bmax[3]; } ChunkHeader;              /* 40 */
enum { LOD_ALWAYS = 0, LOD_NEAR = 1, LOD_FAR = 2 };
typedef struct { uint8_t kind, prim; uint16_t lod; uint32_t vertex_count; } SubMesh;              /* 8 */

/* ---- heightfield ---- */
typedef struct { char magic[4]; uint16_t version, pad; float x0, z0, cell; uint32_t nx, nz; } HfHeader; /* 28 */

#define PN_STATIC_ASSERT(c, m) typedef char pn_static_assert_##m[(c) ? 1 : -1]
PN_STATIC_ASSERT(sizeof(PakHeader) == 16, pak_header);
PN_STATIC_ASSERT(sizeof(PakEntry) == 20, pak_entry);
PN_STATIC_ASSERT(sizeof(VtHeader) == 20, vt_header);
PN_STATIC_ASSERT(sizeof(VtLayer) == 8, vt_layer);
PN_STATIC_ASSERT(sizeof(Vertex) == 16, vertex);
PN_STATIC_ASSERT(sizeof(ChunkHeader) == 40, chunk_header);
PN_STATIC_ASSERT(sizeof(SubMesh) == 8, submesh);
PN_STATIC_ASSERT(sizeof(HfHeader) == 28, hf_header);

#endif
