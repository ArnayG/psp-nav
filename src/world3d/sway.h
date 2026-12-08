/* Tree wind sway (docs/ART.md 5). Pure C, unit-tested (tests/test_sway.c).
 *
 * Near-LOD tree submeshes (kind 4, lod 1) are split into trees at chunk load (each tree template starts
 * with its trunk, a thin vertical triangle fan at the tree's foot). Each tree gets a base height, a
 * height, a palm flag (trunk reaching past ~62% of the height: palms, sabals, slash pines) and a sway
 * direction/amplitude jittered from its position. Every vertex then gets a displacement D that grows with
 * the square of its height above the tree's foot, so the foot stays planted and the crown moves most.
 *
 * The chunk keeps a second, morph-target copy of those vertices as pairs (rest - D, rest + D). Drawing
 * blends the pair with t = 0.5 + 0.5 * s, s = sway_cell_weight() in -1..1 per 32 m cell (a slow sway with
 * gusts that roll downwind across the zone). The PSP GE does the blend itself (GU_VERTICES(2) +
 * sceGuMorphWeight); the desktop, and PSP cells that need the CPU clipper, blend on the CPU with
 * mesh_blend() into a per-frame scratch (identical result). No allocation per frame. */
#ifndef PN_SWAY_H
#define PN_SWAY_H
#include <stdint.h>
#include "../data/formats.h"

typedef struct {
    float base_y, height;       /* foot height and overall height (m) */
    float cx, cz;               /* trunk position */
    float dx, dz;               /* displacement direction * amplitude at the top (m) */
    float trunk_top;            /* height of the trunk top above the foot (m) */
    int palm;
} SwayTree;

/* Wind blows toward this direction (unit xz). */
#define SWAY_WIND_X 0.906f
#define SWAY_WIND_Z 0.423f

/* Group n/3 triangles (non-indexed, n vertices) into trees. tree_of_tri[i] gets the tree index of
 * triangle i (0-based, local to this call). Returns the number of trees written (<= max_trees; triangles
 * past the cap join the last tree). */
int  sway_segment(const Vertex *v, uint32_t n, uint16_t *tree_of_tri, SwayTree *trees, int max_trees);
/* Displacement of one vertex of tree t (deterministic in the position, so shared corners stay shut). */
void sway_offset(const SwayTree *t, float x, float y, float z, float d[3]);
/* Largest |D| any tree can get (cell bounds margin). */
#define SWAY_MAX_AMP 0.6f
/* Sway in -1..1 at time t (seconds, wrapped by the caller once per frame: sway_clock) for a cell centred at (x, z). */
float sway_cell_weight(float t, float x, float z);
float sway_clock(double time_s);   /* seconds mod 3600 as float */
#endif
