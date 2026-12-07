/* On-screen profiler overlay (top-left panel). Drawn by the platform layer just before the frame is
 * closed, so it sits over everything, in both modes. */
#include "prof.h"
#include "../app.h"
#include "../ui/draw2d.h"
#include "../ui/palette.h"
#include <stdio.h>

void prof_hud_draw(void) {
    static int cfg_checked;
    static float avg_frame, avg_busy;
    char l[7][64];
    int i, n = 7;
    float y = 20;
    if (!cfg_checked) { cfg_checked = 1; if (g_app.cfg.debug_perf) g_prof_overlay = 1; }
    if (!g_prof_overlay) return;
    avg_frame += (prof_ms(PROF_FRAME) - avg_frame) * 0.1f;
    avg_busy += (prof_busy_ms() - avg_busy) * 0.1f;
    snprintf(l[0], 64, "%4.1f fps  busy %4.1f ms  mm %.1f", avg_frame > 0 ? 1000.0f / avg_frame : 0, avg_busy,
             prof_ms(PROF_MMAP));
    snprintf(l[1], 64, "upd %4.1f draw %4.1f gpu %4.1f", prof_ms(PROF_UPDATE), prof_ms(PROF_DRAW), prof_ms(PROF_GPU));
    snprintf(l[2], 64, "cull %.1f clip %.1f strm %.1f tile %.1f", prof_ms(PROF_CULL), prof_ms(PROF_CLIP),
             prof_ms(PROF_STREAM), prof_ms(PROF_TILES));
    snprintf(l[3], 64, "vis %d near %d cells %d draws %d", prof_count(PC_CHUNKS_VIS), prof_count(PC_NEAR_CHUNKS),
             prof_count(PC_CELLS), prof_count(PC_DRAWS));
    snprintf(l[4], 64, "tris %d clip %d list %dK amb %d %.1f", prof_count(PC_TRIS), prof_count(PC_CLIP_TRIS),
             prof_count(PC_LIST_BYTES) / 1024, prof_count(PC_AMB_TRIS), prof_ms(PROF_AMB));
    snprintf(l[5], 64, "chunks %d %dK tiles %dK lod %d/%dm", prof_count(PC_CHUNKS_LOADED), prof_count(PC_CACHE_KB),
             prof_count(PC_TILE_KB), prof_count(PC_NEAR_DIST), prof_count(PC_FAR_DIST));
    snprintf(l[6], 64, "tex draws %d binds %d calls %d", prof_count(PC_TEX_DRAWS),
             prof_count(PC_TEX_BINDS), prof_count(PC_TEX_CALLS));
    d2_begin();
    d2_rect(2, y - 2, 262, n * 10 + 4, RGBA(0, 0, 0, 170));
    for (i = 0; i < n; i++) d2_text(5, y + i * 10, l[i], i == 0 && avg_busy > 33.3f ? COL_WARN : COL_TEXT_LIGHT, 1);
    d2_flush();
}
