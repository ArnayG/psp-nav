#include "beam.h"
#include <math.h>

float beam_model_top(const WAnchor *a, int n, float x, float z) {
    float top = -INFINITY;
    int i;
    for (i = 0; i < n; i++) {
        float dx = a[i].x - x, dz = a[i].z - z;
        if (a[i].kind == ANCHOR_LANDMARK && dx * dx + dz * dz <= BEAM_MODEL_R * BEAM_MODEL_R && a[i].y > top) top = a[i].y;
    }
    return top;
}

int beam_span(float ground_y, float model_top, float cam_d, float *y0, float *y1, float *alpha) {
    float t = (cam_d - BEAM_FADE_NEAR) / (BEAM_FADE_FAR - BEAM_FADE_NEAR);
    if (t <= 0) return 0;
    if (t > 1) t = 1;
    *alpha = t * t * (3 - 2 * t);
    *y0 = model_top + BEAM_MODEL_GAP > ground_y ? model_top + BEAM_MODEL_GAP : ground_y;
    *y1 = *y0 + BEAM_LEN;
    return 1;
}
