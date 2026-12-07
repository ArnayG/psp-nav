/* Ambient life (docs/ART.md section 6): people walking, biking, jogging, walking dogs and sitting on the
 * real benches; bird flocks on lawns that scatter, squirrels near trees (Stanford), flags waving on
 * flagpoles and moving water on fountains. Pure decoration: no collisions, nothing saved.
 *
 * Budget on the PSP path: <= 600 triangles a frame (people: 120-180 near, a 12-triangle impostor at
 * 25-60 m, nothing beyond; <= 8 people drawn) and well under 1.5 ms CPU. Everything is generated in C each
 * frame into two static vertex buffers (opaque + blended), drawn with two calls, already in world space.
 *
 * Data: walkers follow the zone's paved ground paint (cc_is_paved) and stay out of colliders; benches,
 * picnic tables, fountains and flagpoles come from the optional data/zones/<id>/ambient.json
 * (tools/zone_ambient.py). Switches: AMBIENT_DEFAULT (1) at build time, config.ini [gfx] ambient = on|off, PN_AMBIENT=0|1 in
 * the environment (overrides the config; desktop captures). */
#ifndef PN_AMBIENT_H
#define PN_AMBIENT_H
#include "chunks.h"
#include "../app.h"

#ifndef AMBIENT_DEFAULT
#define AMBIENT_DEFAULT 1
#endif

typedef float (*AmGroundFn)(float x, float z);

/* Zone entered (after cc_open): loads ambient.json from the zone dir if present. */
void am_begin(const ZoneInfo *z, ChunkCache *cc, AmGroundFn ground);
void am_end(void);
/* Night comes from daylight_state() (sun elevation): fewer people, no birds or squirrels. This forces a
 * value instead (0 = day .. 1 = night; < 0 = back to the daylight engine). */
void am_set_night(float k);
/* Once per frame (free roam, live, driving): the player's feet position and speed (m/s). Keeps its own
 * clock (plat_time), so it can be called from the draw pass. */
void am_update(float px, float py, float pz, float speed);
/* Inside the fogged 3D pass, depth on, after the chunks. */
void am_draw(const float eye[3], const float planes[6][4]);
#endif
