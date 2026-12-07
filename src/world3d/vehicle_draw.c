#include "vehicle.h"
#include "daylight.h"
#include "../core/mat.h"
#include "../platform/plat.h"
#include <math.h>

#define RAD 0.01745329252f

static void wheel_matrix(const Vehicle *v, int i, float out[16]) {
    const VehicleWheel *wheel = &v->wheels[i];
    const float *p = wheel->centre;
    float yaw[16], spin[16], a = wheel->spin_deg * RAD;
    mat_yaw_translate(yaw, v->pose.yaw_deg + wheel->steer_deg - 180.0f, p[0], p[1], p[2]);
    mat_identity(spin);
    spin[5] = spin[10] = cosf(a);
    spin[6] = sinf(a);
    spin[9] = -spin[6];
    mat_mul(out, yaw, spin);
}

void vehicle_draw(const Vehicle *v, int lod) {
    float matrix[16];
    const ModelMesh *lamps;
    const DaylightState *light = daylight_state();
    int part;
    if (lod != LOD_NEAR && lod != LOD_FAR) return;
    vehicle_body_matrix(v, matrix);
    for (part = 0; part < MODEL_PARTS; part++) {
        const ModelMesh *mesh = &v->model->meshes[part][lod - 1];
        if (part) wheel_matrix(v, part - 1, matrix);
        r_set_model(matrix);
        r_draw_tris(mesh->vertices, (int)mesh->count, R_PERSIST);
    }
    lamps = &v->model->lamps[lod - 1];
    if (light->lights_on && lamps->count) {
        vehicle_body_matrix(v, matrix);
        r_set_model(matrix);
        r_world_light(UINT32_MAX);
        r_draw_tris(lamps->vertices, (int)lamps->count, R_PERSIST);
        r_world_light(light->world_light);
    }
    r_set_model(NULL);
}
