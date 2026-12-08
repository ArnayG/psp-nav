/* Ambient life (docs/ART.md section 6): people walking, biking, jogging, walking dogs and sitting on the
 * real benches; bird flocks on lawns that scatter, squirrels near trees (Stanford), flags waving on
 * flagpoles and moving water on fountains. Pure decoration: no collisions, nothing saved.
 *
 * Budget on the PSP path: <= 600 triangles a frame (people: 120-180 near, a 12-triangle impostor at
 * 25-60 m, nothing beyond; <= 8 people drawn) and well under 1.5 ms CPU. Everything is generated in C each
 * frame into two static vertex buffers (opaque + blended), drawn with two calls, already in world space.
 *
 * Data: with data/zones/<id>/nav.bin (tools/zone_nav.py, src/world3d/ambnav.h) walkers, joggers and dog
 * walkers follow its walk edges (sidewalks, footpaths, crossings) and cyclists its bike edges in the
 * traffic-side lane; without it they wander the zone's paved ground paint (cc_is_paved). Either way they
 * stay out of colliders; benches,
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
/* Once per simulation update (free roam, live, driving, menus): the player's feet position, speed (m/s)
 * and the simulation step `dt` (s; clamped to 0..0.1). Spawning is scheduled in simulated seconds, so
 * fixed-step automation and 30/60 FPS see the same schedule. Not called from the draw pass. */
void am_update(float px, float py, float pz, float speed, float dt);
/* Inside the fogged 3D pass, depth on, after the chunks. */
void am_draw(const float eye[3], const float planes[6][4]);

/* Squash (Crossy Road style): the player's vehicle at (x, z), heading yaw_deg (forward = sin, -cos), its
 * half width / half length (m) and speed (m/s). Walkers, joggers, dog walkers, cyclists and the mail
 * carrier inside that box (+0.25 m) go flat for 3 s, then pop back up and walk on. Call once per update;
 * returns how many were squashed now. Below AM_SQ_MIN_SPEED nothing happens (at most 8 flat at once). */
#define AM_SQ_MIN_SPEED 2.0f
int  am_squash_check(float x, float z, float yaw_deg, float half_w, float half_l, float speed);
int  am_squash_pops(void);                       /* how many popped back up since the last call */
void am_squash_scale(float t, float *ky, float *kxz);   /* figure height / footprint scale t s after the hit */
/* The game's hook (amb_squash.c): the driven car's box, or a bike moving faster than 3 m/s (0.7 m), plus
 * the squish and boing sounds. */
void am_squash_player(float px, float pz, float yaw_deg, float bike_speed);

/* ---- diagnostics and tests (cheap counters, always on) */
#define AM_STEERS_PER_UPDATE 3    /* steering replans per update, the rest wait for a later update */
#define AM_STEER_PROBES 40        /* walkable probes for those replans per update */
typedef struct {
    int probes;          /* pavement probes (steering, spawning, stepping) */
    int lookups;         /* chunk lookups that missed the per-update memo and scanned the cache */
    int slot_visits;     /* cache slots those scans visited */
    int ring_tests;      /* collider rings tested */
    int steers, steers_deferred, steps, steps_blocked, index_builds;
    int populates, fill_populates, spawn_attempts;
    int reroutes, fades, nav_spawns;   /* path following: stuck re-routes, stuck fade-outs, spawns on the graph */
} AmCounters;
typedef struct { AmCounters last, peak, total; int rejected; /* invalid ambient.json rows */ } AmStats;
typedef struct { int used, kind, seat; float x, z, yaw; int route, lane; float fade, squash; } AmNpc;   /* lane: chain kind or -1; squash: s since squashed (0 = upright) */
enum { AM_WALK, AM_BIKE, AM_SIT, AM_LAWN, AM_JOG, AM_DOG, AM_CATCH, AM_MAIL };   /* AmNpc.kind (catch: a pair throwing a frisbee or a ball) */
const AmStats *am_stats(void);
uint32_t am_zone_seed(double lat, double lon);   /* the ambient RNG seed of a zone origin (never 0) */
void am_hold_spawns(int on);                     /* tests: no automatic spawning */
int  am_npc_get(int i, AmNpc *out);              /* i < 12; returns used */
int  am_npc_place(int kind, float x, float z, float yaw, float speed);   /* tests: slot or -1 (with nav: routed) */
int  am_nav_nodes(void);                         /* nodes of the loaded nav.bin, 0 = none (wandering movers) */
/* Loaded ambient.json points: set 0 benches (k 1 = generated, drawn here), 1 picnic, 2 fountains, 3 flags
 * (k 2 = generated, pole drawn here), 4 play spots, 5 parked bikes, 6 sprinklers, 7 pool props; returns
 * the count and fills point i if it exists (a = yaw radians, radius for fountains). */
int  am_points(int set, int i, float *x, float *z, float *a, int *k);
#endif
