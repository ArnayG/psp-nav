/* Procedural low-poly avatar (cardinal red), built once in model space facing north (-z), feet at y=0. */
#ifndef PN_AVATAR_H
#define PN_AVATAR_H
#include "../platform/plat.h"
/* Returns the vertex array (persistent, cache-flushed) and count. phase animates the legs/arms (0 = rest). */
const Vertex *avatar_mesh(float phase, int *n);

enum { AV_WALK, AV_RIDE, AV_HANG, AV_FALL };
/* Posed avatar: AV_WALK = avatar_mesh; AV_RIDE = seated on the bike (phase = pedal crank angle, the
 * bike's seat/pedals/handlebar from bike_mesh line up); AV_HANG = arms up holding the grapple line
 * (hands at about y = 1.95); AV_FALL = airborne, arms out. Call at most once per frame. */
const Vertex *avatar_pose_mesh(int pose, float phase, int *n);
/* Low-poly bike in model space (facing -z, wheels on y = 0). Built once, persistent. */
const Vertex *bike_mesh(int *n);
#endif
