/* Lightweight per-frame profiler: CPU section timers and counters, a rolling window for logging,
 * and an on-screen overlay (L+R+SELECT, or config.ini [debug] perf = 1).
 *
 * Frame anatomy (the platform layer brackets these itself):
 *   PROF_UPDATE  previous plat_frame_end() return -> plat_frame_begin()  (input, GPS, game update, streaming)
 *   PROF_DRAW    plat_frame_begin() -> plat_frame_end() entry             (CPU building the display list)
 *   PROF_GPU     time blocked in sceGuSync (PSP) / glFinish (desktop) after the list is closed
 *   PROF_VBLANK  time blocked waiting for vblank / swap
 *   PROF_FRAME   wall time of the whole frame
 * Sub-sections measured inside those by the code that owns them:
 *   PROF_CULL    3D visibility: chunk/cell culling, LOD choice, sorting (inside DRAW)
 *   PROF_CLIP    CPU near/side-plane clipping (inside DRAW)
 *   PROF_STREAM  chunk streaming: read completion, parse, vertex conversion (inside UPDATE)
 *   PROF_TILES   2D map tile mesh builds: fill/labels on load, road quads per zoom bucket
 *   PROF_MMAP    3D-mode minimap: whole minimap_draw (pins, disc, texture refreshes incl. its tile builds)
 *   PROF_AMB     ambient life (ambient.c): people/birds update (inside UPDATE) plus mesh building (inside DRAW)
 * Section timers nest freely; each id accumulates over the frame. All timing uses plat_time(). */
#ifndef PN_PROF_H
#define PN_PROF_H

enum { PROF_UPDATE, PROF_DRAW, PROF_GPU, PROF_VBLANK, PROF_FRAME, PROF_CULL, PROF_CLIP, PROF_STREAM, PROF_TILES,
       PROF_MMAP, PROF_AMB, PROF_NT };
enum {
    PC_CHUNKS_VIS,   /* chunks with at least one visible cell */
    PC_CELLS,        /* cells drawn (sub-chunk frustum culling unit) */
    PC_DRAWS,        /* chunk draw submissions (plain, material and clip runs) */
    PC_TRIS,         /* 3D triangles submitted (chunks + clipped output) */
    PC_CLIP_TRIS,    /* triangles that went through the CPU clipper */
    PC_NEAR_CHUNKS,  /* visible chunks drawn with near detail (lod 0+1) */
    PC_CHUNKS_LOADED,
    PC_CACHE_KB,     /* chunk cache resident KB */
    PC_TILE_KB,      /* map tile cache resident KB */
    PC_LIST_BYTES,   /* display list bytes used this frame (PSP) */
    PC_LOADS,        /* chunk loads completed this frame */
    PC_NEAR_DIST,    /* current near distance, m (adaptive) */
    PC_FAR_DIST,     /* current far distance, m (adaptive) */
    PC_TEX_TRIS,     /* chunk triangles submitted with material sampling enabled */
    PC_TEX_BINDS,    /* world material binds */
    PC_TEX_DRAWS,    /* textured geometry submissions, with or without sampling */
    PC_TEX_CALLS,    /* textured submissions using a cached PSP list */
    PC_AMB_TRIS,     /* ambient life triangles (people, birds, flags, water; not in PC_TRIS) */
    PC_COUNT
};

void   prof_begin(int t);
void   prof_end(int t);
void   prof_add_time(int t, double seconds);
void   prof_add(int c, int v);
void   prof_set(int c, int v);
/* Called once per frame by the platform layer, after the frame is presented. */
void   prof_frame(void);
void   prof_reset(void);
/* Last completed frame: section time in ms / counter value. */
float  prof_ms(int t);
int    prof_count(int c);
/* Busy time of the last frame in ms: frame wall time minus vblank wait. */
float  prof_busy_ms(void);
/* Rolling window (since the last call): one log line of averages and maxima, then reset. */
int    prof_window_line(char *buf, int n);

/* Overlay: drawn by the platform layer at the end of every frame while enabled. */
extern int g_prof_overlay;
void   prof_hud_draw(void);              /* in prof_hud.c (needs ui/draw2d) */
/* L+R+SELECT toggles the overlay; returns the input mask with SELECT's press swallowed when it fired. */
unsigned prof_check_toggle(unsigned held, unsigned pressed);
#endif
