#ifndef PN_CAMERA_GEOMETRY_H
#define PN_CAMERA_GEOMETRY_H

#include "chunks.h"

/* What the chase camera collides with beyond the rings: the drawn terrain mesh (heightfield sampled every
 * terrain_step cells, raised by paint_lift like world.c ground()) and the pitched roofs of loaded chunks.
 * Either pointer may be NULL (NULL heightfield: flat ground at y = 0). */
typedef struct {
    const Heightfield *heightfield;
    const ChunkCache *chunks;
    int terrain_step;
    float paint_lift;
} CameraGeometry;

/* PEnv.camera callback (u = CameraGeometry): see phys.h. */
float camera_geometry_query(void *u, const float p[3], const float dir[3], float best, float radius);

#endif
