/* 3D campus mode. */
#ifndef PN_WORLD_H
#define PN_WORLD_H
#include "../platform/plat.h"

enum { WORLD_NONE, WORLD_TO_MAP, WORLD_QUIT, WORLD_TRAVEL };
/* Enter zone `zi` (index into g_app.zones). spawn: optional {x, z, yaw_deg} override (else GPS fix,
 * else zone default_spawn). Never fails hard: missing files show an on-screen message. */
void world_enter(int zi, const float *spawn);
/* Flags for world_enter_ex: WORLD_FREE starts in free roam even when the GPS fix is in the zone;
 * WORLD_FACE treats spawn {x, z} as a point to face (a house): you appear just outside it, facing it. */
enum { WORLD_FREE = 1, WORLD_FACE = 2 };
void world_enter_ex(int zi, const float *spawn, int flags);
void world_leave(void);                  /* frees chunk cache + heightfield */
int  world_update(const Input *in, double dt, int overlay_open);
void world_draw(void);
#endif
