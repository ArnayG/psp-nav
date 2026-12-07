#include "prof.h"
#include "../platform/plat.h"
#include <stdio.h>
#include <string.h>

int g_prof_overlay;

static double g_start[PROF_NT];
static double g_cur[PROF_NT], g_last[PROF_NT];
static int g_ccur[PC_COUNT], g_clast[PC_COUNT];
/* window */
static double g_wsum[PROF_NT], g_wmax_frame, g_wmax_busy, g_wmax_mmap;
static long g_wcsum[PC_COUNT];
static int g_wcmax[PC_COUNT], g_wn;

/* counters that are states (set each frame), not per-frame sums: carried over between frames */
static int is_state(int c) {
    return c == PC_CHUNKS_LOADED || c == PC_CACHE_KB || c == PC_TILE_KB || c == PC_NEAR_DIST || c == PC_FAR_DIST;
}

void prof_begin(int t) { g_start[t] = plat_time(); }
void prof_end(int t) { g_cur[t] += plat_time() - g_start[t]; }
void prof_add_time(int t, double s) { g_cur[t] += s; }
void prof_add(int c, int v) { g_ccur[c] += v; }
void prof_set(int c, int v) { g_ccur[c] = v; }

void prof_frame(void) {
    int i;
    double busy;
    memcpy(g_last, g_cur, sizeof(g_last));
    memcpy(g_clast, g_ccur, sizeof(g_clast));
    for (i = 0; i < PROF_NT; i++) { g_wsum[i] += g_cur[i]; g_cur[i] = 0; }
    for (i = 0; i < PC_COUNT; i++) {
        g_wcsum[i] += g_ccur[i];
        if (g_ccur[i] > g_wcmax[i]) g_wcmax[i] = g_ccur[i];
        if (!is_state(i)) g_ccur[i] = 0;
    }
    busy = g_last[PROF_FRAME] - g_last[PROF_VBLANK];
    if (g_last[PROF_FRAME] > g_wmax_frame) g_wmax_frame = g_last[PROF_FRAME];
    if (busy > g_wmax_busy) g_wmax_busy = busy;
    if (g_last[PROF_MMAP] > g_wmax_mmap) g_wmax_mmap = g_last[PROF_MMAP];
    g_wn++;
}

void prof_reset(void) {
    memset(g_start, 0, sizeof(g_start));
    memset(g_cur, 0, sizeof(g_cur));
    memset(g_last, 0, sizeof(g_last));
    memset(g_wsum, 0, sizeof(g_wsum));
    memset(g_wcsum, 0, sizeof(g_wcsum));
    memset(g_wcmax, 0, sizeof(g_wcmax));
    g_wmax_frame = g_wmax_busy = g_wmax_mmap = 0;
    g_wn = 0;
}

float prof_ms(int t) { return (float)(g_last[t] * 1000.0); }
int prof_count(int c) { return g_clast[c]; }
float prof_busy_ms(void) { return (float)((g_last[PROF_FRAME] - g_last[PROF_VBLANK]) * 1000.0); }

int prof_window_line(char *buf, int n) {
    double k;
    int r;
    if (g_wn == 0) { buf[0] = 0; return 0; }
    k = 1000.0 / g_wn;
#define A(t) (g_wsum[t] * k)
#define C(c) (int)(g_wcsum[c] / g_wn)
    r = snprintf(buf, n,
                 "perf f=%d n=%d ms: frame %.1f (max %.1f) busy %.1f (max %.1f) upd %.1f draw %.1f gpu %.1f vbl %.1f "
                 "cull %.2f clip %.2f stream %.2f tiles %.2f | vis %d near %d cells %d draws %d tris %d (max %d) clip %d "
                 "list %dKB (max %d) cache %dKB tiles %dKB loaded %d loads %d near_m %d far_m %d tex_tris %d tex_binds %d tex_draws %d tex_calls %d "
                 "mmap %.2f (max %.2f) amb %.2f amb_tris %d (max %d)",
                 plat_frame_index(), g_wn, A(PROF_FRAME), g_wmax_frame * 1000, A(PROF_FRAME) - A(PROF_VBLANK),
                 g_wmax_busy * 1000, A(PROF_UPDATE), A(PROF_DRAW), A(PROF_GPU), A(PROF_VBLANK), A(PROF_CULL),
                 A(PROF_CLIP), A(PROF_STREAM), A(PROF_TILES), C(PC_CHUNKS_VIS), C(PC_NEAR_CHUNKS), C(PC_CELLS),
                 C(PC_DRAWS), C(PC_TRIS), g_wcmax[PC_TRIS], C(PC_CLIP_TRIS), C(PC_LIST_BYTES) / 1024,
                 g_wcmax[PC_LIST_BYTES] / 1024, g_clast[PC_CACHE_KB], g_clast[PC_TILE_KB], g_clast[PC_CHUNKS_LOADED],
                 (int)g_wcsum[PC_LOADS], g_clast[PC_NEAR_DIST], g_clast[PC_FAR_DIST], C(PC_TEX_TRIS), C(PC_TEX_BINDS),
                 C(PC_TEX_DRAWS), C(PC_TEX_CALLS),
                 A(PROF_MMAP), g_wmax_mmap * 1000, A(PROF_AMB), C(PC_AMB_TRIS), g_wcmax[PC_AMB_TRIS]);
#undef A
#undef C
    memset(g_wsum, 0, sizeof(g_wsum));
    memset(g_wcsum, 0, sizeof(g_wcsum));
    memset(g_wcmax, 0, sizeof(g_wcmax));
    g_wmax_frame = g_wmax_busy = g_wmax_mmap = 0;
    g_wn = 0;
    return r;
}

unsigned prof_check_toggle(unsigned held, unsigned pressed) {
    const unsigned combo = BTN_L | BTN_R | BTN_SELECT;
    if ((held & combo) == combo && (pressed & combo)) {
        g_prof_overlay = !g_prof_overlay;
        return pressed & ~combo;     /* the game must not see SELECT (live/free toggle) or L/R presses */
    }
    return pressed;
}
