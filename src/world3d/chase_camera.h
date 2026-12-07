#ifndef PN_CHASE_CAMERA_H
#define PN_CHASE_CAMERA_H

#include "phys.h"

/* Extra CPU clipping margin in front of the chase projection's near plane. */
#define CHASE_NEAR_PAD 0.02f

typedef struct {
    float distance;
    float recovery_hold;
    int initialized;
    int hide_avatar;
} ChaseCamera;

/* State starts zeroed. dir is the unit vector from pivot to the desired eye.
 * corner_scale is the distance to a near-plane corner at unit depth. */
float chase_camera_step(ChaseCamera *cam, const PEnv *e, const float pivot[3], const float dir[3],
                        float desired, float corner_scale, float normal_near, float avatar_min,
                        float dt, float eye[3]);

#endif
