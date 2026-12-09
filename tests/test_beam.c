/* Landmark beams (src/world3d/beam.c): on a modelled tower the beam starts above the model (Berkeley's
 * Campanile read as a blue stripe down its shaft, campus-fidelity sbs_game_after_05), and it fades out as
 * the camera comes within ~150 m. */
#include "../src/world3d/beam.h"
#include <math.h>
#include <stdio.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

void test_beam_all(void) {
    /* a 94 m tower top next to the pin, a treetop taller still, another landmark's spire 30 m away */
    const WAnchor a[] = {{3, 94, -2, ANCHOR_LANDMARK}, {1, 61, 1, ANCHOR_LANDMARK}, {2, 120, 0, ANCHOR_TREE},
                         {30, 140, 0, ANCHOR_LANDMARK}};
    float top, y0 = 0, y1 = 0, al = 0;
    top = beam_model_top(a, 4, 0, 0);
    CHECK(fabsf(top - 94) < 1e-4f, "model top: the highest landmark part within reach, not trees or neighbours (%.1f)", top);
    CHECK(beam_model_top(a, 4, 200, 0) == -INFINITY, "no model near the pin: -inf");
    CHECK(beam_model_top(a, 0, 0, 0) == -INFINITY, "no anchors: -inf");

    /* far away: full strength, the foot above the model, never overlapping it */
    CHECK(beam_span(40, top, 400, &y0, &y1, &al) && al == 1.0f, "400 m away: full strength (%.2f)", al);
    CHECK(y0 >= top + 1 && fabsf(y1 - y0 - BEAM_LEN) < 1e-3f, "beam starts above the tower (foot %.1f, top %.1f)", y0, top);
    /* no model: on the ground as before */
    CHECK(beam_span(40, -INFINITY, 400, &y0, &y1, &al) && y0 == 40 && y1 == 40 + BEAM_LEN, "no model: from the ground");
    /* a model lower than the ground (a sunken plaza's anchor) never pushes the foot underground */
    CHECK(beam_span(40, 30, 400, &y0, &y1, &al) && y0 == 40, "model top under the ground: foot stays on the ground");
    /* fades in from BEAM_FADE_NEAR to BEAM_FADE_FAR, monotonically */
    CHECK(!beam_span(40, top, 30, &y0, &y1, &al), "30 m away: no beam");
    CHECK(!beam_span(40, top, BEAM_FADE_NEAR, &y0, &y1, &al), "at the fade start: no beam");
    {
        float d, last = 0;
        int ok = 1;
        for (d = BEAM_FADE_NEAR + 1; d <= 200; d += 1) {
            if (!beam_span(40, top, d, &y0, &y1, &al) || al < last - 1e-6f || al <= 0 || al > 1) ok = 0;
            last = al;
        }
        CHECK(ok && last == 1.0f, "alpha rises smoothly to 1 by %.0f m", BEAM_FADE_FAR);
    }
    CHECK(beam_span(40, top, 110, &y0, &y1, &al) && al > 0.2f && al < 0.8f, "110 m: half faded (%.2f)", al);
}
