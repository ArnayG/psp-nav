/* Night lights: the cheap fake lighting drawn on top of the chunks after dark.
 *
 *   pools   a vertex-coloured additive disc on the ground under each street lamp, lantern, coach or porch
 *           light and floodlight (drawn only at night, nearest first, within POOL_M)
 *   glows   a small camera-facing additive halo on each lamp head (farther than the pools)
 *   car     the driven car's headlight cone on the road ahead, its head and tail lamp glows
 *   sky     the city glow azimuth for wr_draw_sky (lights.bin header)
 *
 * Data: <zone dir>/lights.bin (docs/FORMATS.md "Night lights"), written by tools/zone_lights.py. A zone
 * without the file just has no pools; the baked lamp lenses, windows and floodlights still glow.
 * Everything here is skipped in daylight; the 3D pass must have fog and depth set up as for the chunks.
 */
#ifndef PN_NIGHTLIGHTS_H
#define PN_NIGHTLIGHTS_H
#include <stdint.h>

enum { NL_STREET, NL_LANTERN, NL_COACH, NL_PORCH, NL_FLOOD, NL_POOL, NL_KINDS };

typedef struct {
    float x, y, z;        /* the lamp head (zone metres) */
    float ground;         /* ground (or water) height under it */
    uint8_t kind, radius_dm, pad[2];
} NightLight;             /* 20 bytes, also the on-disk record */

typedef float (*NlGround)(float x, float z);

/* Load (replacing any previous set). Returns the light count, 0 if the file is missing, -1 if corrupt. */
int  nl_load(const char *path);
/* Parse a lights.bin image in memory (copied). Same return values as nl_load. */
int  nl_parse(const void *blob, uint32_t size);
void nl_free(void);
int  nl_count(void);
const NightLight *nl_get(int i);
/* City glow on the horizon: azimuth in degrees (clockwise from north, < 0 = all around), strength 0..1. */
void nl_city_glow(float *azimuth, float *strength);

/* World pass, after the chunks (fog/depth as for them). ground: terrain height for the pool rims. */
void nl_draw(const float eye[3], const float planes[6][4], NlGround ground);
/* Headlights of the car you drive (call after nl_draw, only for the driven car). body: the car's body
 * matrix (column-major, local -> zone metres); bmin/bmax: its model box; front_sign: +1 when the nose is
 * toward local +z, -1 toward -z. */
void nl_draw_car(const float eye[3], const float body[16], const float bmin[3], const float bmax[3],
                 float front_sign, const float planes[6][4], NlGround ground);
/* World-light multiplier for the player and avatar: a lift so they stay readable on a dark street. */
uint32_t nl_actor_light(uint32_t world_light);
/* Vertices drawn by the last nl_draw + nl_draw_car (perf counter). */
int  nl_last_verts(void);
/* Triangles sent through clipping and complete effects omitted for lack of vertex space. */
void nl_last_budget(int *clipped_tris, int *omitted_pools, int *omitted_halos);
#endif
