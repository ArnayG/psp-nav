/* Level-of-detail choice and adaptive quality (pure C, unit-tested).
 *
 * Per chunk: SubMesh lod 0 is always drawn, lod 1 (near detail) only while the chunk is "near", lod 2
 * (far stand-ins) only while it is "far". A chunk turns near when the 3D distance from the eye to its
 * bounding box drops below near_m, and turns far again only beyond near_m + hysteresis, so a camera
 * hovering at the boundary does not swap the meshes every frame.
 *
 * Adaptive quality: if the frame's busy time (CPU + GPU wait, i.e. frame time minus vblank wait) stays
 * over budget for ADAPT_OVER_FRAMES frames in a row, textures are shed, then near_m and far_m shrink.
 * Distances grow back slowly only after ADAPT_UNDER_FRAMES consecutive frames well under budget. */
#ifndef PN_LOD_H
#define PN_LOD_H

float lod_hysteresis(float near_m);                        /* metres of slack beyond near_m */
int   lod_choose(int cur_near, float dist, float near_m);  /* 1 = near (lod 0+1), 0 = far (lod 0+2) */
/* Distance to an axis-aligned box (0 inside). */
float lod_box_dist(const float p[3], const float bmin[3], const float bmax[3]);
float lod_box_dist_xz(const float p[3], const float bmin[3], const float bmax[3]);

/* Night glow (wrender.c): the night palette's fog is short, so past the night far distance a cell still draws
 * its emissive overlay (lit dials, floodlit washes, signs; additive, fading to black, never to the fog
 * colour) out to LOD_GLOW_REACH x the day draw distance, and lit landmarks read across a quad at 150-300 m.
 * Only far-LOD chunks are added (the cache's byte budget evicts the farthest first). */
#define LOD_GLOW_REACH 1.4f                                        /* x the day draw distance (240 -> 336 m) */
#define LOD_GLOW_FADE_M 60.0f                                      /* glow is gone this far past glow_far */
float lod_glow_far(float far_m, float day_far_m, int lights_on);   /* = far_m by day */
/* A cell at distance d: 0 = skip, 1 = draw everything, 2 = only its emissive overlay (past far_m). */
int   lod_cell_pass(float d, float far_m, float glow_far, int emissive);
/* Fog range of the additive glow pass: full strength to the world's fog end (or half the glow distance,
 * the farther), black at glow_far + fade. */
void  lod_glow_fog(float fog_end, float glow_far, float *start, float *end);

#define ADAPT_OVER_FRAMES 6
#define ADAPT_UNDER_FRAMES 90
#define ADAPT_COOLDOWN 20
typedef struct {
    float near_cfg, far_cfg;     /* configured (upper limits) */
    float near_min, far_min;     /* floors */
    float near_m, far_m;         /* current */
    float budget_ms;             /* e.g. 33.3 for 30 fps */
    int textures_visible, textures;
    int over, under, cooldown;
    int shrinks, grows;          /* stats */
} Adapt;
void adapt_init(Adapt *a, float near_cfg, float far_cfg, float budget_ms);
/* Feed one frame's busy time. Returns -1 when it shrank, +1 when it grew, 0 otherwise. */
int  adapt_step(Adapt *a, float busy_ms);
#endif
