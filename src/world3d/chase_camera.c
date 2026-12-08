#include "chase_camera.h"
#include <math.h>

#define CAST_RADIUS 0.25f
#define WALL_MARGIN 0.04f
#define RECOVERY_TIME 0.30f
#define RECOVERY_HOLD 0.08f
#define DISTANCE_DEADBAND 0.08f
#define MIN_NEAR 0.11f
#define NEAR_MARGIN 0.002f

float chase_camera_step(ChaseCamera *cam, const PEnv *e, const float pivot[3], const float dir[3],
                        float desired, float corner_scale, float normal_near, float avatar_min,
                        float dt, float eye[3]) {
    float radius = fmaxf(CAST_RADIUS, (MIN_NEAR + CHASE_NEAR_PAD + NEAR_MARGIN) * corner_scale);
    float hit = phys_sphere_cast(e, pivot, dir, desired, radius);
    int blocked = hit < desired, i;
    float safe = blocked ? fmaxf(0, hit - WALL_MARGIN) : desired;
    float near, clearance;

    if (!cam->initialized || safe <= cam->distance) {
        cam->recovery_hold = blocked ? RECOVERY_HOLD : 0;
        cam->distance = safe;
        cam->initialized = 1;
    } else {
        float room = safe - cam->distance;
        float ease_dt = fmaxf(0, dt - cam->recovery_hold);
        cam->recovery_hold = fmaxf(0, cam->recovery_hold - dt);
        if (ease_dt > 0 && (!blocked || room > DISTANCE_DEADBAND)) {
            if (!blocked && room < 0.01f) cam->distance = safe;
            else cam->distance += room * (1.0f - expf(-ease_dt / RECOVERY_TIME));
        }
    }

    for (i = 0; i < 3; i++) eye[i] = pivot[i] + dir[i] * cam->distance;
    /* A point-clearance query reuses the cast's candidates. The entire near rectangle,
     * including the CPU clipping pad, fits in the free sphere around the eye. */
    clearance = phys_clearance(e, eye, (normal_near + CHASE_NEAR_PAD + NEAR_MARGIN) * corner_scale);
    near = fmaxf(MIN_NEAR, fminf(normal_near, clearance / corner_scale - CHASE_NEAR_PAD - NEAR_MARGIN));

    /* Keep collision authoritative when even the nominal avatar clearance will not fit. */
    if (cam->distance < avatar_min) cam->hide_avatar = 1;
    else if (cam->distance >= avatar_min + DISTANCE_DEADBAND) cam->hide_avatar = 0;
    return near;
}
