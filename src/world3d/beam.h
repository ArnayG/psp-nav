/* Landmark beams (world.c draw_beams): where the translucent navigation beam of a tier-1 landmark runs and
 * how strong it is. A beam standing on a modelled tower (Berkeley's Campanile) lined up with the shaft and
 * read as a coloured stripe down it, so the beam starts above the model's top, and it fades out as the
 * camera comes within BEAM_FADE_FAR of the landmark (up close you see the landmark itself and its label). */
#ifndef PN_BEAM_H
#define PN_BEAM_H
#include "chunks.h"

#define BEAM_LEN 70.0f         /* beam height over its foot (m) */
#define BEAM_FADE_NEAR 70.0f   /* camera this close (horizontal m): no beam */
#define BEAM_FADE_FAR 150.0f   /* this far or more: full strength */
#define BEAM_MODEL_R 12.0f     /* landmark model tops (ANCHOR_LANDMARK) this close to the pin count */
#define BEAM_MODEL_GAP 4.0f    /* the beam starts this far above the model's top */

/* Highest landmark-model top (ANCHOR_LANDMARK anchors of loaded chunks) within BEAM_MODEL_R of (x,z), or
 * -INFINITY when there is none. */
float beam_model_top(const WAnchor *a, int n, float x, float z);
/* The beam of a landmark on the ground at ground_y with its model top at model_top (-INFINITY: no model),
 * seen from cam_d metres away (horizontal): 1 with its foot *y0, top *y1 and opacity scale *alpha (0..1],
 * or 0 when it is faded out. */
int beam_span(float ground_y, float model_top, float cam_d, float *y0, float *y1, float *alpha);
#endif
