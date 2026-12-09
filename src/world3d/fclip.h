/* Frustum clip for the transient overlay quads in world.c (landmark beams, home light shafts).
 *
 * The PSP GE does not clip at the near plane, and it mangles triangles with vertices behind the camera or
 * past its +-2048 px guard band: a beam standing behind the camera came out mirrored as a thin vertical
 * sliver across the view (release QA 2026-12-08). wrender.c, water_draw.c and nightlights.c clip their own
 * triangles; this is the same Sutherland-Hodgman clip for plain coloured polygons. */
#ifndef PN_FCLIP_H
#define PN_FCLIP_H
#include "../data/formats.h"

/* Clip the convex polygon in[0..n-1] (n <= 4) against the near plane (planes[4], moved forward by
 * near_margin metres) and the four side planes (planes[0..3], mat_frustum_planes order), interpolating all
 * four colour channels, and append it to out as a triangle fan. Returns the number of vertices written (a
 * multiple of 3): 0 when the polygon is wholly outside or the clipped fan would not fit in cap. Every output
 * vertex is inside all five planes, so it projects on screen (well inside the guard band). */
int fclip_poly(const float planes[6][4], float near_margin, const Vertex *in, int n, Vertex *out, int cap);

#endif
