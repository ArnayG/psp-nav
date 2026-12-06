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

int  mesh_vsize(int fmt);
/* Offset/scale covering [bmin, bmax] (scale never 0). */
void mesh_frame(const float bmin[3], const float bmax[3], float o[3], float s[3]);
void mesh_encode(int fmt, void *dst, const Vertex *src, uint32_t n, const float o[3], const float s[3]);
void mesh_decode(int fmt, Vertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]);
/* Model matrix (column-major) that maps S16 positions to zone metres. */
void mesh_matrix(float m[16], const float o[3], const float s[3]);
#endif
