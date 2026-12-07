/* Ambient-life navigation graph: data/zones/<id>/nav.bin (docs/FORMATS.md "nav.bin", tools/zone_nav.py).
 * Nodes are junctions and chain ends; a chain is a polyline between two nodes (walk, bike or crossing).
 * Loaded once per zone into one allocation (the file plus a CSR adjacency, per-chain vertex offsets and a
 * coarse grid for nearest-node queries); read-only afterwards, nothing allocated per frame. */
#ifndef PN_AMBNAV_H
#define PN_AMBNAV_H
#include <stddef.h>
#include <stdint.h>

enum { NAV_WALK = 0, NAV_BIKE = 1, NAV_CROSS = 2 };                 /* chain kind */
#define NAV_EF_PATH 1        /* mapped footway / path (not a sidewalk) */
#define NAV_EF_SIDEWALK 2
#define NAV_EF_DERIVED 4     /* sidewalk derived beside a road without a mapped one */
#define NAV_EF_LAWN 8        /* runs along a lawn edge */
#define NAV_EF_ONEWAY 16     /* bike: a -> b only */
#define NAV_EF_STEPS 32
#define NAV_NF_BENCH 1       /* node flags: a bench or picnic table nearby */
#define NAV_NF_POI 2         /* fountain, artwork, drinking water, flagpole nearby */
#define NAV_NF_JUNCTION 4    /* bike junction (3+ bike chains): cyclists slow down */
#define NAV_HF_LEFT 1        /* header flag: left-hand traffic */
#define NAV_MAX_PTS 52       /* points of one decoded chain (the tool keeps <= 48 interior ones) */
#define NAV_MODE_WALK 1      /* node mode bits: has walk/crossing chains, has bike chains */
#define NAV_MODE_BIKE 2

typedef struct { int16_t x, z, y; uint8_t flags, pad; } NavNode;    /* x, z in 1/8 m; y in dm */
typedef struct { uint16_t a, b; uint8_t nv, kf, width, pad; } NavChain;   /* kf = kind << 6 | flags */

typedef struct {
    int ok, left, nn, nc, nv;
    const NavNode *node;
    const NavChain *chain;
    const int8_t *vert;              /* nv x (dx, dz) quarter-metre steps */
    uint32_t *adj_start, *voff, *cell_start;
    uint16_t *adj, *cell_node;
    uint8_t *mode;
    float gx0, gz0, gcell;
    int gw, gh;
    void *file, *mem;
} NavGraph;

/* Parse and index a nav.bin image (the graph keeps `file`, which must stay allocated; nav_free releases
 * it with plat_free_aligned). Returns 1 if valid, else 0 (and logs why). */
int  nav_load(NavGraph *g, void *file, size_t size);
void nav_free(NavGraph *g);
static inline float nav_nx(const NavGraph *g, int i) { return g->node[i].x * 0.125f; }
static inline float nav_nz(const NavGraph *g, int i) { return g->node[i].z * 0.125f; }
static inline int nav_kind(const NavChain *c) { return c->kf >> 6; }
static inline int nav_flags(const NavChain *c) { return c->kf & 63; }
/* Chain c's points in travel order starting from node `from` (one of its ends): writes up to NAV_MAX_PTS
 * (x, z) pairs into xz and returns the count (>= 2), or 0 if `from` is not an end. */
int  nav_chain_pts(const NavGraph *g, int c, int from, float *xz);
/* Nearest node with any of the `mode` bits within r metres of (x, z), or -1. */
int  nav_nearest(const NavGraph *g, float x, float z, int mode, float r);
/* The chains at node i: count, and list via adj[adj_start[i] .. adj_start[i + 1]). */
static inline int nav_degree(const NavGraph *g, int i) { return (int)(g->adj_start[i + 1] - g->adj_start[i]); }
#endif
