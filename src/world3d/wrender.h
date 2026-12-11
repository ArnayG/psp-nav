/* 3D chunk rendering: streaming policy, culling, LOD choice, CPU clipping, adaptive quality.
 *
 * Per frame: wr_update() (from world_update) streams chunks around the player and feeds the adaptive
 * controller; wr_draw() (from world_draw, with depth + fog set up) draws the visible chunks.
 *   cull     chunk bbox vs far distance and frustum, then each 32 m cell's bbox; LOD per chunk with
 *            hysteresis (lod.h); chunks sorted front to back, cells front to back inside each chunk
 *   submit   one plain range per visible cell (near: lod 0+1, far: lod 0+2), followed by the active
 *            material runs in material order. Unsampled runs apply the material mean when available.
 *            Emissive ranges use the night-only pass.
 *   clip     only cells that come within 1 m of the near plane, or are close (< 40 m) and cross a side
 *            plane, go through the CPU clipper (the PSP GE neither clips at the near plane nor keeps
 *            triangles past its +-2048 px guard band); everything else is drawn untouched
 * Distances: near_m from [gfx] near_dist (90), far_m from [gfx] far_dist (0 = zone fog_end + 20); both
 * shrink under load when [gfx] adaptive = 1, and the fog range scales with far_m so the edge stays hidden. */
#ifndef PN_WRENDER_H
#define PN_WRENDER_H
#include "chunks.h"
#include "../app.h"

void wr_daylight_sync(const ZoneInfo *z, int frame);
void wr_draw_sky(const ZoneInfo *z, const float clip[16], float yaw, float pitch);
uint32_t wr_fog_color(const ZoneInfo *z);
/* Night horizon glow toward the nearest town (degrees clockwise from north, < 0 = all round; 0..1). */
void wr_sky_city_glow(float azimuth, float strength);
float wr_far_m(const ZoneInfo *z);          /* current view/far-plane distance */
/* At night (lights on) the day draw distance: lit cells draw their emissive overlay past the night fog out to
 * here (lod_glow_far); by day = wr_far_m. Chunks load and the projection reaches this far. */
float wr_glow_far_m(const ZoneInfo *z);
float wr_near_m(void);                      /* current near-detail distance */
float wr_fog_start(const ZoneInfo *z);
float wr_fog_end(const ZoneInfo *z);
void  wr_update(ChunkCache *cc, const ZoneInfo *z, float px, float pz, int frame);
void  wr_set_materials(uint64_t available);
void  wr_set_material_means(const uint32_t means[PN_MATERIALS]);
#define WR_NEAR_PAD 1.0f
void  wr_draw(ChunkCache *cc, const float eye[3], const float planes[6][4], float near_pad, int frame);
/* Before wr_draw: tree (sway) triangles near the eye -> target segment are skipped (camera inside a canopy). */
void  wr_set_focus(const float eye[3], const float target[3]);
/* r_fog() that wrender remembers, so its additive light pass can fade to black and restore the fog after. */
void  wr_fog(int on, float start, float end, uint32_t colour);
#endif
