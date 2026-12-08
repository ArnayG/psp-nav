/* Static mesh vertex formats for cached chunk geometry (pure C, unit-tested).
 *
 * MESH_F32: the file's Vertex {u32 abgr; float x,y,z} (16 B). Desktop default.
 * MESH_S16: {u16 rgb565; s16 x,y,z} (8 B) = GU_COLOR_5650 | GU_VERTEX_16BIT on the PSP. Positions are
 *           normalised per chunk: p = o + s * (q / 32768), which the GE applies through the model matrix
 *           (scale s, translate o). Halves memory and GE vertex fetch; colour loses alpha (chunks draw
 *           opaque) and drops to 5/6/5 bits; position step is s/32768 (about 2 mm for a 128 m chunk). */
#ifndef PN_MESH_H
#define PN_MESH_H
#include <stdint.h>
#include "../data/formats.h"

enum { MESH_F32 = 0, MESH_S16 = 1 };
typedef struct { uint16_t c; int16_t x, y, z; } MeshV16;   /* 8 B */
enum { MESH_TF32, MESH_T16, MESH_TWIDE };
#define MESH_UV_STEPS 1024.0f
typedef struct { uint16_t u, v; MeshV16 p; } MeshTV16;   /* 12 B */
typedef struct { float u, v; MeshV16 p; } MeshTVWide;     /* 16 B */
PN_STATIC_ASSERT(sizeof(MeshTV16) == 12, mesh_tv16);
PN_STATIC_ASSERT(sizeof(MeshTVWide) == 16, mesh_tvwide);

int  mesh_vsize(int fmt);
int  mesh_tvsize(int fmt);
int  mesh_uv_fits(const TVertex *tri);
void mesh_encode_tex(int fmt, void *dst, const TVertex *tri, const float o[3], const float s[3]);
void mesh_decode_tex(int fmt, TVertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]);
/* Offset/scale covering [bmin, bmax] (scale never 0). */
void mesh_frame(const float bmin[3], const float bmax[3], float o[3], float s[3]);
void mesh_encode(int fmt, void *dst, const Vertex *src, uint32_t n, const float o[3], const float s[3]);
void mesh_decode(int fmt, Vertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]);
/* Morph pairs (two vertices of format fmt per output vertex, docs/ART.md 5 wind sway): dst[i] =
 * lerp(pair[i][0], pair[i][1], 0.5 + 0.5 * s), s in -1..1 (identical to the PSP GE morph blend). */
void mesh_blend(int fmt, void *dst, const void *pairs, uint32_t n, float s);
/* The same blend, decoded to zone-metre Vertex (the CPU clipper's input). */
void mesh_decode_pairs(int fmt, Vertex *dst, const void *pairs, uint32_t n, const float o[3], const float s[3], float sw);
/* Model matrix (column-major) that maps S16 positions to zone metres. */
void mesh_matrix(float m[16], const float o[3], const float s[3]);
#endif
