/* 3D campus mode. */
#ifndef PN_WORLD_H
#define PN_WORLD_H
#include "../platform/plat.h"
#include "../core/presence.h"

/* WORLD_RETURN: "Return to my real location" (START, or SELECT far from the fix): main.c runs the
 * labelled transition (core/presence.h presence_return_plan). */
enum { WORLD_NONE, WORLD_TO_MAP, WORLD_QUIT, WORLD_TRAVEL, WORLD_RETURN };
/* Enter zone `zi` (index into g_app.zones). spawn: optional {x, z, yaw_deg} override (else GPS fix,
 * else zone default_spawn). Never fails hard: missing files show an on-screen message. */
void world_enter(int zi, const float *spawn);
/* Flags for world_enter_ex: WORLD_FREE starts in free roam even when the GPS fix is in the zone;
 * WORLD_FACE treats spawn {x, z} as a point to face (a house): you appear just outside it, facing it. */
enum { WORLD_FREE = 1, WORLD_FACE = 2 };
void world_enter_ex(int zi, const float *spawn, int flags);
void world_leave(void);                  /* frees chunk cache + heightfield */
int  world_zone(void);                   /* zone shown, -1 when not in 3D */
int  world_live(void);                   /* 1 = following the GPS fix */
/* The spot you are standing on (zone, x/y/z, facing, camera, gear, LIVE or free), for "Back to 3D". */
void world_save_spot(ViewSpot *s);
/* Re-enter the saved spot: live = 1 follows the GPS again (presence_resume_live), else free roam at exactly
 * that spot, height and camera. Never re-syncs on its own. */
void world_restore_spot(const ViewSpot *s, int live);
/* Snap to the GPS fix in this zone and follow it (the end of "Return to my real location"). */
void world_go_live(void);
/* Teleport into zone zi at exactly (lat, lon), free roam, facing yaw, snapped to the ground. A point inside
 * a building or in deep water moves to the nearest open, dry ground. Returns the metres moved (-1 = no zone). */
float world_teleport(int zi, double lat, double lon, float yaw);
int  world_update(const Input *in, double dt, int overlay_open);
void world_draw(void);
#endif
