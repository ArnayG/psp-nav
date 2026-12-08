#include "../src/world3d/daylight.h"
#include "../src/world3d/vehicle.h"
#include "../src/world3d/drive.h"
#include "../src/world3d/ring_query.h"
#include "../src/audio/audio_out.h"
#include "../src/platform/plat.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

extern int g_tpass, g_tfail;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static const VehiclePose start = {{0, 0, 0}, 0, 0, 0};
static const VehicleInput gas = {1, 0, 0, 0};
static const PEnv flat = {0};

static struct {
    float matrix[16];
    float parts[MODEL_PARTS + 1][16];
    const Vertex *verts[MODEL_PARTS + 1];
    int counts[MODEL_PARTS + 1];
    int calls, identity;
} draws;

void r_set_model(const float *m) {
    draws.identity = m == NULL;
    if (m) memcpy(draws.matrix, m, sizeof(draws.matrix));
}

void r_draw_tris(const Vertex *v, int n, int flags) {
    int i = draws.calls++;
    CHECK(i <= MODEL_PARTS && flags == R_PERSIST, "draw submits persistent model vertices");
    if (i > MODEL_PARTS) return;
    memcpy(draws.parts[i], draws.matrix, sizeof(draws.matrix));
    draws.verts[i] = v;
    draws.counts[i] = n;
}

static void drive(Vehicle *v, const PEnv *env, const VehicleInput *in, int ticks) {
    int i;
    for (i = 0; i < ticks; i++) vehicle_step(v, VEHICLE_DT, in, env);
}

static void test_speed(const RuntimeModel *m) {
    Vehicle v, split;
    VehicleInput brake = {0, 1, 0, 0};
    float speed_10s, top, z, stop;
    int i;
    vehicle_init(&v, m, &start, &flat);
    split = v;
    for (i = 0; i < 300; i++) vehicle_step(&split, 2 * VEHICLE_DT, &gas, &flat);
    drive(&v, &flat, &gas, 600);
    speed_10s = vehicle_speed(&v);
    CHECK(fabsf(split.pose.pos[2] - v.pose.pos[2]) < 1e-5f, "fixed timestep at 30 and 60 fps");
    CHECK(speed_10s > 12 && speed_10s < 17, "gentle acceleration, 10 s speed %.2f m/s", speed_10s);
    drive(&v, &flat, &gas, 5400);
    top = vehicle_speed(&v);
    CHECK(top * 3.6f > 145 && top * 3.6f <= 151, "top speed %.2f km/h", top * 3.6f);
    z = v.pose.pos[2];
    for (i = 0; i < 360 && vehicle_speed(&v) > 0.001f; i++)
        vehicle_step(&v, VEHICLE_DT, &brake, &flat);
    stop = z - v.pose.pos[2];
    CHECK(i < 360 && stop > 90 && stop < 110,
          "stop in %.2f m and %.2f s", stop, i * VEHICLE_DT);
    drive(&v, &flat, &brake, 600);
    CHECK(v.vz > 5.8f && v.vz < 6.01f, "brake reverses after stopping at %.2f m/s", v.vz);
    printf("  vehicle: %.1f km/h at 10 s, %.1f km/h top speed, %.1f m stopping distance\n",
           speed_10s * 3.6f, top * 3.6f, stop);
}

static void test_turn(const RuntimeModel *m) {
    Vehicle v;
    VehicleInput turn = {0.12f, 0, 1, 0};
    float rear_z = m->h.wheels[MODEL_RL].pos[2], first[2], distance, angle, radius;
    int i;
    vehicle_init(&v, m, &start, &flat);
    v.vz = -3.0f;
    first[0] = v.pose.pos[0];
    first[1] = v.pose.pos[2] - rear_z;
    for (i = 0; i < 240 && v.pose.yaw_deg < 90; i++) vehicle_step(&v, VEHICLE_DT, &turn, &flat);
    angle = v.pose.yaw_deg * 0.01745329252f;
    distance = hypotf(v.pose.pos[0] + sinf(angle) * rear_z - first[0],
                      v.pose.pos[2] - cosf(angle) * rear_z - first[1]);
    radius = distance / (2.0f * sinf(angle * 0.5f));
    CHECK(i < 240 && radius > 4.2f && radius < 4.7f, "low speed rear axle radius %.2f m", radius);
    CHECK(v.wheels[MODEL_FL].steer_deg > 29 && v.wheels[MODEL_RL].steer_deg == 0 &&
          v.wheels[MODEL_FL].spin_deg > 0, "front wheels steer and all wheels roll");
    vehicle_init(&v, m, &start, &flat);
    v.vz = -41.65f;
    vehicle_step(&v, VEHICLE_DT, &turn, &flat);
    CHECK(v.wheels[MODEL_FL].steer_deg < 1.0f, "top speed reduces the steering limit");
}

static void test_handbrake(const RuntimeModel *m) {
    const VehicleInput steer = {0, 0, 1, 0}, handbrake = {0, 0, 1, 1};
    Vehicle normal, slide;
    float angle, slip;
    vehicle_init(&normal, m, &start, &flat);
    normal.vz = -13;
    slide = normal;
    drive(&normal, &flat, &steer, 24);
    drive(&slide, &flat, &handbrake, 24);
    angle = slide.pose.yaw_deg * 0.01745329252f;
    slip = -cosf(angle) * slide.vx - sinf(angle) * slide.vz;
    CHECK(vehicle_speed(&normal) - vehicle_speed(&slide) > 1.8f && slip > 0.4f,
          "handbrake slows the car and develops lateral slip (%.2f m/s)", slip);
    CHECK(slide.wheels[MODEL_RL].spin_deg == 0 && slide.wheels[MODEL_FL].spin_deg > 0,
          "handbrake locks rear tires while front tires roll");
}

static void test_collisions(const RuntimeModel *m) {
    /* 1 cm thick wall, far thinner than the distance moved in one tick at top speed. */
    static const float xz[] = {-30, -10.01f, 30, -10.01f, 30, -10, -30, -10};
    PRing wall = {xz, 4, 1, 10, -30, -10.01f, 30, -10};
    const PRing *rings[] = {&wall};
    PEnv env = {NULL, NULL, rings, 1, NULL, NULL};
    Vehicle v;
    VehiclePose approach = start;
    int i, hit = 0;
    vehicle_init(&v, m, &start, &env);
    v.vz = -41.65f;
    for (i = 0; i < 90; i++) {
        vehicle_step(&v, VEHICLE_DT, &gas, &env);
        hit |= v.wall_hit;
    }
    CHECK(hit && v.pose.pos[2] - m->h.bmax[2] >= -10.001f && v.pose.pos[2] < -7.6f,
          "top-speed hit stops outside thin wall at %.3f", v.pose.pos[2]);
    CHECK(vehicle_speed(&v) < 0.1f, "impact stops head-on motion");

    wall.top = 0.75f;     /* low prop uses the same collider representation */
    approach.yaw_deg = 35;
    vehicle_init(&v, m, &approach, &env);
    v.vx = 40 * sinf(35 * 0.01745329252f);
    v.vz = -40 * cosf(35 * 0.01745329252f);
    for (i = 0; i < 60 && !v.wall_hit; i++) vehicle_step(&v, VEHICLE_DT, &gas, &env);
    CHECK(v.wall_hit && v.vx > 15 && fabsf(v.vz) < 0.1f && vehicle_speed(&v) < 30,
          "oblique prop hit slides at reduced speed (%.2f, %.2f)", v.vx, v.vz);
    {
        float x = v.pose.pos[0];
        drive(&v, &env, &gas, 12);
        CHECK(v.pose.pos[0] > x + 0.3f, "continues moving along wall after impact");
    }
}

static void test_overlap_recovery(const RuntimeModel *m) {
    static const float xz[] = {-20, -10, 20, -10, 20, 0.1f, -20, 0.1f};
    const PRing wall = {xz, 4, 1, 10, -20, -10, 20, 0.1f};
    const PRing *rings[] = {&wall};
    PEnv env = {NULL, NULL, rings, 1, NULL, NULL};
    const VehicleInput reverse = {0, 1, 0, 0};
    Vehicle v;
    vehicle_init(&v, m, &start, &env);
    drive(&v, &env, &gas, 30);
    CHECK(v.pose.pos[2] == 0 && vehicle_speed(&v) == 0, "cannot drive deeper into initial overlap");
    drive(&v, &env, &reverse, 160);
    CHECK(v.pose.pos[2] > m->h.bmax[2] + 0.1f, "can reverse all the way out of an initial overlap");

    vehicle_init(&v, m, &start, &flat);
    v.pose.yaw_deg = 180;
    v.vz = 4;
    vehicle_step(&v, VEHICLE_DT, &gas, &env);
    CHECK(v.pose.pos[2] > 0 && vehicle_speed(&v) > 3, "newly streamed ring allows outward movement");
}

static void test_coasting_projection(const RuntimeModel *m) {
    VehicleProfile profile = *vprofile_default();
    int i;
    profile.grip_r = 0;   /* isolate projection from the rear tyre's lateral loss */
    for (i = 0; i < 2; i++) {
        Vehicle v;
        VehicleInput in = {0, i ? 0.3f : 0, 1, 0};
        float along = 20 - profile.brake_decel * in.brake * VEHICLE_DT;
        along -= ((0.5f * 1.2f * profile.cd_area * along * along) / profile.mass + profile.crr * 9.81f) * VEHICLE_DT;
        vehicle_init(&v, m, &start, &flat);
        vehicle_set_profile(&v, &profile);
        v.vx = -10;
        v.vz = -20;
        v.yaw_rate = 0.65f;
        vehicle_step(&v, VEHICLE_DT, &in, &flat);
        CHECK(v.pose.yaw_deg > 0.1f && fabsf(vehicle_speed(&v) - hypotf(along, 10)) < 0.001f,
              "coasting turn preserves speed after drag and braking (%.5f, expected %.5f)",
              vehicle_speed(&v), hypotf(along, 10));
    }
}

static void test_ring_query_capacity(void) {
    static RingQuery q;
    static PRing rings[440], with_roof, same_corner;
    static const float ahead_xz[] = {-0.1f, 44, 0.1f, 44, 0.1f, 44.1f, -0.1f, 44.1f};
    const PRing ahead = {ahead_xz, 4, 1, 4, -0.1f, 44, 0.1f, 44.1f};
    static float points[440][8], other_shape[8];
    const PRing *chosen[RING_QUERY_MAX];
    int i, n, nearby = 0, roof = 0, shared_corner = 0, focused = 0;
    ring_query_begin(&q, 0, 0, 48);
    ring_query_focus(&q, 0, 45, 0.3f, 1.2f);
    for (i = 0; i < 440; i++) {
        float x = (440 - i) * 0.1f;
        const float box[] = {x, -0.02f, x + 0.03f, -0.02f, x + 0.03f, 0.02f, x, 0.02f};
        memcpy(points[i], box, sizeof(box));
        rings[i] = (PRing){points[i], 4, 0, 0, x, -0.02f, x + 0.03f, 0.02f};
        ring_query_add(&q, &rings[i]);
    }
    with_roof = rings[439];
    with_roof.has_top = 1;
    with_roof.top = 3;
    ring_query_add(&q, &with_roof);
    same_corner = with_roof;
    memcpy(other_shape, points[439], sizeof(other_shape));
    other_shape[3] -= 0.03f;  /* another obstacle can share the first point and vertex count */
    same_corner.xz = other_shape;
    same_corner.z0 -= 0.03f;
    ring_query_add(&q, &same_corner);
    ring_query_add(&q, &ahead);
    n = ring_query_result(&q, chosen);
    for (i = 0; i < n; i++) {
        nearby += chosen[i]->x0 <= 38.4f;
        roof += chosen[i] == &with_roof;
        shared_corner += chosen[i] == &same_corner;
        focused += chosen[i] == &ahead;
    }
    CHECK(n == RING_QUERY_MAX && nearby == n && roof == 1 && shared_corner == 1 && focused == 1,
          "dense gather keeps nearer rings, merges roof copies and preserves distinct shapes");
}

static float slope(void *u, float x, float z) {
    (void)u;
    return 0.15f * x - 0.16f * z + 0.06f * sinf(0.5f * z);
}

static float cliff(void *u, float x, float z) {
    (void)u; (void)x;
    return z < -5 ? 1.1f : 0;
}

static void test_ground(const RuntimeModel *m) {
    Vehicle v;
    PEnv env = {slope, NULL, NULL, 0, NULL, NULL};
    VehicleInput turn = {1, 0, 0.2f, 0};
    float worst = 0;
    int i, j;
    vehicle_init(&v, m, &start, &env);
    CHECK(v.pose.pitch_deg > 5 && v.pose.roll_deg < -5, "suspension aligns to slope");
    {
        float body[16], mesh[16];
        const ModelWheel *w = &m->h.wheels[MODEL_FL];
        const VehicleWheel *wheel = &v.wheels[MODEL_FL];
        const float *p = wheel->centre, *n = wheel->normal;
        float anchor_x, anchor_z, contact_y;
        vehicle_body_matrix(&v, body);
        vehicle_wheel_matrix(&v, MODEL_FL, mesh);
        anchor_x = body[12] + body[0] * w->pos[0] + body[4] * w->pos[1] + body[8] * w->pos[2];
        anchor_z = body[14] + body[2] * w->pos[0] + body[6] * w->pos[1] + body[10] * w->pos[2];
        contact_y = slope(NULL, p[0] - w->radius * n[0], p[2] - w->radius * n[2]);
        CHECK(fabsf(p[0] - anchor_x) < 1e-4f && fabsf(p[2] - anchor_z) < 1e-4f,
              "hub stays aligned with the chassis anchor on a grade");
        CHECK(fabsf(p[1] - w->radius * n[1] - contact_y) < 1e-4f &&
              fabsf(mesh[4] - n[0]) < 1e-4f && fabsf(mesh[6] - n[2]) < 1e-4f && mesh[6] > 0.1f,
              "tyre matrix follows the contact plane and the radius meets the ground");
    }
    for (i = 0; i < 400; i++) {
        vehicle_step(&v, VEHICLE_DT, &turn, &env);
        for (j = 0; j < MODEL_WHEELS; j++) {
            const float *p = v.wheels[j].centre;
            worst = fmaxf(worst, fabsf(p[1] - m->h.wheels[j].radius - slope(NULL, p[0], p[2])));
        }
    }
    CHECK(worst < 0.02f && vehicle_speed(&v) > 8, "four wheel contacts on slope (max error %.4f m)", worst);

    env.ground = cliff;
    vehicle_init(&v, m, &start, &env);
    drive(&v, &env, &gas, 600);
    CHECK(v.wheels[MODEL_FL].centre[2] >= -5 && v.pose.pos[2] < -3.5f && vehicle_speed(&v) < 0.5f,
          "cannot drive up a heightfield cliff");

    {
        static const float xz[] = {-5, -5, 5, -5, 5, 5, -5, 5};
        const PRing roof = {xz, 4, 1, 3, -5, -5, 5, 5};
        const PRing *rings[] = {&roof};
        VehiclePose roof_start = start;
        roof_start.pos[1] = 3;
        env = (PEnv){NULL, NULL, rings, 1};
        vehicle_init(&v, m, &roof_start, &env);
        drive(&v, &env, &gas, 60);
        CHECK(v.pose.pos[2] < -0.8f && fabsf(v.pose.pos[1] - 3) < 0.001f,
              "roof is traversable when already on top");
    }
}

static void test_exit(const RuntimeModel *m) {
    static const float xz[] = {-2, -0.5f, -1.3f, -0.5f, -1.3f, 0.2f, -2, 0.2f};
    static const float blocked_xz[] = {-4, -3, -0.95f, -3, -0.95f, 3, -4, 3};
    const PRing prop = {xz, 4, 1, 1, -2, -0.5f, -1.3f, 0.2f};
    const PRing wall = {blocked_xz, 4, 0, 0, -4, -3, -0.95f, 3};
    const PRing *rings[] = {&prop};
    PEnv env = {NULL, NULL, rings, 1, NULL, NULL};
    Vehicle v;
    float p[3] = {0}, x, z;
    vehicle_init(&v, m, &start, &env);
    CHECK(vehicle_exit_point(&v, &env, p), "found driver-side exit with preferred exit blocked");
    x = p[0]; z = p[2];
    CHECK(x < -1.4f && fabsf(p[1]) < 0.001f && !phys_solid(&env, x, p[1], z) &&
          !phys_collide(&env, &x, &z, p[1], PHYS_RADIUS, NULL, NULL), "exit outside collider with player clearance");
    rings[0] = &wall;
    CHECK(!vehicle_exit_point(&v, &env, p), "fully blocked driver side has no exit");
}

static void test_draw(const RuntimeModel *m) {
    Vehicle v;
    int lod, i;
    vehicle_init(&v, m, &start, &flat);
    v.wheels[MODEL_FL].steer_deg = 30;
    v.wheels[MODEL_FL].spin_deg = 90;
    for (lod = LOD_NEAR; lod <= LOD_FAR; lod++) {
        memset(&draws, 0, sizeof(draws));
        vehicle_draw(&v, lod);
        CHECK(draws.calls == MODEL_PARTS && draws.identity, "draws five parts and restores model matrix");
        for (i = 0; i < MODEL_PARTS; i++) {
            const ModelMesh *mesh = &m->meshes[i][lod - 1];
            CHECK(draws.verts[i] == mesh->vertices && draws.counts[i] == (int)mesh->count,
                  "part %d draws the requested LOD", i);
        }
        CHECK(fabsf(draws.parts[1][4] - 0.5f) < 1e-5f && fabsf(draws.parts[1][5]) < 1e-5f &&
              fabsf(draws.parts[1][13] - v.wheels[MODEL_FL].centre[1]) < 1e-5f,
              "steering and spin pivot around the sampled wheel centre");
    }
}

static void test_lamp_draw(void) {
    static const Vertex lamp[3] = {{0xffffffffu, 0, 0, 1}, {0xffffffffu, 1, 0, 1}, {0xffffffffu, 1, 1, 1}};
    const SubMesh mesh = {0, VT_GEOM_TRI, LOD_NEAR, 3};
    const uint32_t material[] = {MODEL_MATERIAL_EMISSIVE, 0};
    const uint16_t count = 2 * MODEL_PARTS + 1;
    size_t size = 0;
    char *blob = plat_load_file("data/models/mercedes_190d.pnmd", &size);
    size_t extension = sizeof(mesh) + sizeof(material) + sizeof(lamp);
    char *extended = plat_alloc_aligned(size + extension);
    RuntimeModel model;
    const char *err;
    Vehicle v;
    if (!blob || !extended) {
        CHECK(0, "allocate model fixture");
        plat_free_aligned(blob);
        plat_free_aligned(extended);
        return;
    }
    memcpy(extended, blob, size);
    memcpy(extended + offsetof(ModelHeader, submesh_count), &count, sizeof(count));
    memcpy(extended + size, &mesh, sizeof(mesh));
    memcpy(extended + size + sizeof(mesh), material, sizeof(material));
    memcpy(extended + size + sizeof(mesh) + sizeof(material), lamp, sizeof(lamp));
    plat_free_aligned(blob);
    CHECK(model_parse(&model, extended, size + extension, &err) == 0 &&
          model.lamps[0].count == 3 && model.lamps[1].count == 0, "load emissive PNMD body record");
    if (!model.lamps[0].count) { plat_free_aligned(extended); return; }
    vehicle_init(&v, &model, &start, &flat);
    daylight_mode_set(DAYLIGHT_DAY);
    memset(&draws, 0, sizeof(draws));
    vehicle_draw(&v, LOD_NEAR);
    CHECK(draws.calls == MODEL_PARTS, "vehicle lamp hidden by day");
    daylight_mode_set(DAYLIGHT_NIGHT);
    memset(&draws, 0, sizeof(draws));
    vehicle_draw(&v, LOD_NEAR);
    CHECK(draws.calls == MODEL_PARTS + 1 && draws.verts[MODEL_PARTS] == model.lamps[0].vertices &&
          !memcmp(draws.parts[0], draws.parts[MODEL_PARTS], sizeof(draws.parts[0])) && draws.identity,
          "night lamp uses the vehicle body transform");
    memset(&draws, 0, sizeof(draws));
    vehicle_draw(&v, LOD_FAR);
    CHECK(draws.calls == MODEL_PARTS, "one lamp LOD does not bleed into the other");
    plat_free_aligned(extended);
    daylight_mode_set(DAYLIGHT_AUTO);
}

/* ---- per-model handling profiles (data/models/vehicles.json) ---- */
typedef struct { float t60, t100, top, v05, stop, yaw_hb, beta_hb, beta_pow; } Handling;

static Handling measure(const RuntimeModel *m, const VehicleProfile *p) {
    Vehicle v;
    VehicleInput full = {1, 0, 0, 0}, brake = {0, 1, 0, 0};
    Handling r = {99, 99, 0, 0, 0, 0, 0, 0};
    float z;
    int i;
    vehicle_init(&v, m, &start, &flat);
    vehicle_set_profile(&v, p);
    for (i = 1; i <= 60 * 120; i++) {
        vehicle_step(&v, VEHICLE_DT, &full, &flat);
        if (i == 30) r.v05 = vehicle_speed(&v);
        if (r.t60 > 98 && vehicle_speed(&v) >= 26.82f) r.t60 = i * VEHICLE_DT;
        if (r.t100 > 98 && vehicle_speed(&v) >= 100 / 3.6f) r.t100 = i * VEHICLE_DT;
    }
    r.top = vehicle_speed(&v) * 3.6f;
    /* brake from 100 km/h */
    vehicle_init(&v, m, &start, &flat);
    vehicle_set_profile(&v, p);
    v.vz = -100 / 3.6f;
    z = v.pose.pos[2];
    for (i = 0; i < 600 && vehicle_speed(&v) > 0.05f; i++) vehicle_step(&v, VEHICLE_DT, &brake, &flat);
    r.stop = z - v.pose.pos[2];
    /* handbrake turn at 60 km/h: yaw rotated in 1.5 s and the peak slip angle */
    {
        VehicleInput hb = {0, 0, 1, 1};
        vehicle_init(&v, m, &start, &flat);
        vehicle_set_profile(&v, p);
        v.vz = -60 / 3.6f;
        v.gear = 2 < p->ngears ? 2 : p->ngears - 1;
        for (i = 0; i < 90; i++) {
            float h = v.pose.yaw_deg * 0.01745329252f, fwd = v.vx * sinf(h) - v.vz * cosf(h);
            float lat = -v.vx * cosf(h) - v.vz * sinf(h), b = fabsf(atan2f(lat, fmaxf(fabsf(fwd), 1)));
            vehicle_step(&v, VEHICLE_DT, &hb, &flat);
            if (b > r.beta_hb) r.beta_hb = b;
        }
        r.yaw_hb = v.pose.yaw_deg;
    }
    /* power oversteer: full throttle and full lock from 40 km/h in second gear */
    {
        VehicleInput pw = {1, 0, 1, 0};
        vehicle_init(&v, m, &start, &flat);
        vehicle_set_profile(&v, p);
        v.vz = -40 / 3.6f;
        v.gear = p->ngears > 1 ? 1 : 0;
        for (i = 0; i < 120; i++) {
            float h = v.pose.yaw_deg * 0.01745329252f, fwd = v.vx * sinf(h) - v.vz * cosf(h);
            float lat = -v.vx * cosf(h) - v.vz * sinf(h), b = fabsf(atan2f(lat, fmaxf(fabsf(fwd), 1)));
            vehicle_step(&v, VEHICLE_DT, &pw, &flat);
            if (b > r.beta_pow) r.beta_pow = b;
        }
    }
    printf("  %-14s 0-60 %.1f s, 0-100 %.1f s, %.0f km/h top, %.1f m/s at 0.5 s, 100-0 %.0f m, "
           "handbrake yaw %.0f deg slip %.0f deg, power slip %.0f deg\n", p->id, r.t60, r.t100, r.top,
           r.v05, r.stop, r.yaw_hb, r.beta_hb / 0.01745f, r.beta_pow / 0.01745f);
    return r;
}

/* A profiled car that hit a tree with one front corner stops, backs off and steers around it. */
static void test_profile_crash(const RuntimeModel *m, const VehicleProfile *p) {
    float t = -8.0f, x = -(m->h.bmin[0] + 0.15f);   /* trunk in front of the right front corner (model -x) */
    float xz[] = {x - 0.2f, t - 0.4f, x + 0.2f, t - 0.4f, x + 0.2f, t, x - 0.2f, t};
    PRing trunk = {xz, 4, 1, 12, x - 0.2f, t - 0.4f, x + 0.2f, t};
    const PRing *rings[] = {&trunk};
    PEnv env = {NULL, NULL, rings, 1, NULL, NULL};
    VehicleInput full = {1, 0, 0, 0}, away = {1, 0, -1, 0}, back = {0, 1, 0, 0};
    Vehicle v;
    int i, hit = 0;
    vehicle_init(&v, m, &start, &env);
    vehicle_set_profile(&v, p);
    v.vz = -20;
    for (i = 0; i < 120; i++) { vehicle_step(&v, VEHICLE_DT, &full, &env); hit |= v.wall_hit; }
    CHECK(hit && vehicle_speed(&v) < 1.0f && v.pose.pos[2] + m->h.bmax[2] * -1 > t - 0.01f,
          "%s stops against the trunk (%.2f m/s)", p->id, vehicle_speed(&v));
    for (i = 0; i < 60; i++) vehicle_step(&v, VEHICLE_DT, &back, &env);   /* back off a little */
    for (i = 0; i < 75; i++) vehicle_step(&v, VEHICLE_DT, &away, &env);
    for (i = 0; i < 120; i++) vehicle_step(&v, VEHICLE_DT, &full, &env);
    CHECK(v.pose.yaw_deg > 270 && v.pose.yaw_deg < 358 && v.pose.pos[2] < t - 2.0f,
          "%s steers off the trunk and drives on (yaw %.0f, z %.1f)", p->id, v.pose.yaw_deg, v.pose.pos[2]);
}

/* Arcade handbrake: a tap while steering kicks the rear out; holding it spins the car round; letting
 * go and countersteering recovers; at walking pace it only stops the car. Yaw is unwrapped. */
typedef struct { float yaw; float rate; float beta; float speed; } HbState;
static HbState hb_run(const RuntimeModel *m, const VehicleProfile *p, float v0, float hold_s, float total_s,
                      int recover) {
    Vehicle v;
    VehicleInput in = {0, 0, 1, 1};
    HbState r;
    float last = 0, acc = 0, h, fwd, lat;
    int i;
    vehicle_init(&v, m, &start, &flat);
    vehicle_set_profile(&v, p);
    v.vz = -v0;
    v.gear = p->ngears > 2 ? 2 : p->ngears - 1;
    for (i = 0; i < (int)(total_s * 60); i++) {
        float t = i * VEHICLE_DT, d;
        in.handbrake = t < hold_s;
        if (recover && t >= hold_s) {        /* countersteer against the slide, then straighten with a little gas */
            h = v.pose.yaw_deg * 0.01745329252f;
            lat = -v.vx * cosf(h) - v.vz * sinf(h);
            in.steer = t < hold_s + 0.6f ? (lat > 0 ? -0.6f : 0.6f) * (fabsf(lat) > 0.5f) : 0;
            in.throttle = 0.3f;
        }
        vehicle_step(&v, VEHICLE_DT, &in, &flat);
        d = fmodf(v.pose.yaw_deg - last + 540.0f, 360.0f) - 180.0f;
        acc += d;
        last = v.pose.yaw_deg;
    }
    h = v.pose.yaw_deg * 0.01745329252f;
    fwd = v.vx * sinf(h) - v.vz * cosf(h);
    lat = -v.vx * cosf(h) - v.vz * sinf(h);
    r.yaw = acc;
    r.rate = v.yaw_rate;
    r.beta = atan2f(fabsf(lat), fmaxf(fabsf(fwd), 1.0f));
    r.speed = vehicle_speed(&v);
    return r;
}

static void test_handbrake_feel(const RuntimeModel *m, const VehicleProfile *p) {
    const float mph40 = 40 * 0.44704f;
    int vette = !strcmp(p->id, "corvette_c6"), mx = !strcmp(p->id, "tesla_model_x");
    HbState tap = hb_run(m, p, mph40, 0.25f, 1.0f, 0);
    HbState hold = hb_run(m, p, mph40, 3.0f, 3.0f, 0);
    HbState rec = hb_run(m, p, mph40, 0.25f, 3.5f, 1);
    HbState slow = hb_run(m, p, 3.0f, 2.0f, 2.0f, 0);
    printf("  %-14s handbrake tap at 40 mph: %.0f deg in 1 s; held: %.0f deg; recovered: rate %.2f slip %.0f deg at %.1f m/s;"
           " at 3 m/s: %.0f deg, %.1f m/s\n", p->id, tap.yaw, hold.yaw, rec.rate, rec.beta / 0.01745f, rec.speed, slow.yaw, slow.speed);
    CHECK(tap.yaw >= (vette ? 60 : mx ? 35 : 35) && tap.yaw <= 120, "%s tap rotates %.0f deg in 1 s", p->id, tap.yaw);
    if (vette) CHECK(hold.yaw >= 175, "Corvette held handbrake at full lock spins round (%.0f deg)", hold.yaw);
    CHECK(fabsf(rec.rate) < 0.15f && rec.beta < 0.12f && rec.speed > 5.0f, "%s recovers after release + countersteer (rate %.2f, slip %.2f)",
          p->id, rec.rate, rec.beta);
    CHECK(fabsf(slow.yaw) < 15 && slow.speed < 0.2f, "%s low-speed handbrake just stops (%.0f deg, %.1f m/s)",
          p->id, slow.yaw, slow.speed);
}

static void test_profiles(void) {
    static const char *ids[] = {"mercedes_190d", "tesla_model_3", "tesla_model_x", "corvette_c6"};
    VehicleProfiles s;
    Handling h[4];
    char json[] = "{\"vehicles\": {\"x\": {\"mass_kg\": 1000, \"drive\": \"awd\", \"electric\": true,"
                  " \"torque_curve\": [[0, 300], [1000, 100]], \"gears\": [9], \"sound\": \"v8\"}}}";
    int i, n = vprofile_parse(&s, json);
    CHECK(n == 1 && s.p[0].awd && s.p[0].electric && s.p[0].ngears == 1 && s.p[0].sound == VSOUND_V8,
          "parse a minimal profile");
    CHECK(fabsf(vprofile_torque(&s.p[0], 500) - 200) < 0.01f && vprofile_torque(&s.p[0], 5000) == 100,
          "torque curve interpolation");
    CHECK(vprofile_find(&s, "nope") == vprofile_default() && vprofile_find(&s, "x") == &s.p[0],
          "unknown model falls back to the default profile");
    CHECK(vprofile_load(&s, "data/models/missing.json") < 0 && s.n == 0, "missing file is empty");
    n = vprofile_load(&s, "data/models/vehicles.json");
    CHECK(n >= 4, "load vehicles.json: %d profiles", n);
    for (i = 0; i < 4; i++) {
        char path[64];
        RuntimeModel m;
        const char *err = NULL;
        const VehicleProfile *p = vprofile_find(&s, ids[i]);
        CHECK(p != vprofile_default() && !strcmp(p->id, ids[i]), "profile %s present", ids[i]);
        snprintf(path, sizeof(path), "data/models/%s.pnmd", ids[i]);
        if (model_load(&m, path, &err)) { CHECK(0, "load %s: %s", path, err); return; }
        h[i] = measure(&m, p);
        test_profile_crash(&m, p);
        test_handbrake_feel(&m, p);
        model_close(&m);
    }
    CHECK(s.p[0].sound == VSOUND_DIESEL && vprofile_find(&s, "corvette_c6")->sound == VSOUND_V8 &&
          vprofile_find(&s, "tesla_model_3")->sound == VSOUND_ELECTRIC, "sound families");
    /* Mercedes: slow and charming */
    CHECK(h[0].t60 > 13 && h[0].t60 < 22, "190D 0-60 %.1f s", h[0].t60);
    CHECK(h[0].top > 145 && h[0].top < 170, "190D top %.0f km/h", h[0].top);
    /* Teslas: instant torque */
    CHECK(h[1].t60 < 5.5f && h[2].t60 < 6.0f, "Tesla 0-60 %.1f / %.1f s", h[1].t60, h[2].t60);
    CHECK(h[1].v05 > 2.0f * h[0].v05 && h[1].v05 >= h[3].v05 * 0.9f, "Tesla instant torque %.1f vs %.1f m/s at 0.5 s",
          h[1].v05, h[0].v05);
    /* Corvette: quick, fast and tail-happy */
    CHECK(h[3].t60 < 5.5f && h[3].top > 230, "Corvette 0-60 %.1f s, top %.0f km/h", h[3].t60, h[3].top);
    CHECK(h[3].beta_pow > 0.15f && h[3].beta_pow > 2 * h[1].beta_pow && h[3].beta_pow > 2 * h[0].beta_pow,
          "Corvette power oversteer slip %.2f rad (190D %.2f, Model 3 %.2f)", h[3].beta_pow, h[0].beta_pow, h[1].beta_pow);
    CHECK(h[3].beta_hb > h[1].beta_hb && h[3].beta_hb > 0.25f, "Corvette handbrake slide %.2f rad (Model 3 %.2f)",
          h[3].beta_hb, h[1].beta_hb);
    for (i = 0; i < 4; i++)
        CHECK(h[i].stop > 25 && h[i].stop < 70, "%s 100-0 in %.0f m", ids[i], h[i].stop);
}

/* ---- drive.c: get in / out state machine and per-visit persistence ---- */
static int snd_live, snd_started;
SfxHandle snd_play(SfxId id, float vol, float pan, float param) {
    (void)vol; (void)pan; (void)param;
    if (id >= SFX_ENGINE_V8 && id <= SFX_ENGINE_ELECTRIC) { snd_live++; snd_started++; return 7; }
    return 9;
}
void snd_loop_param(SfxHandle h, float param) { (void)h; (void)param; }
void snd_stop(SfxHandle h) { if (h == 7 && snd_live > 0) snd_live--; }

static const char *data_path(const char *rel) {
    static char buf[256];
    snprintf(buf, sizeof(buf), "data/%s", rel);
    return buf;
}

static void test_drive(void) {
    VehiclePlacement pl[3];
    const PRing *rings[8];
    Input in;
    float feet[3], x0, z0, x1, z1;
    int i, n;
    memset(pl, 0, sizeof(pl));
    strcpy(pl[0].model, "mercedes_190d"); strcpy(pl[0].variant, "default"); pl[0].x = 0; pl[0].z = 0; pl[0].yaw_deg = 0;
    strcpy(pl[1].model, "corvette_c6"); strcpy(pl[1].variant, "default"); pl[1].x = 20; pl[1].z = 0; pl[1].yaw_deg = 90;
    strcpy(pl[2].model, "no_such_car"); strcpy(pl[2].variant, "default"); pl[2].x = 40;
    n = drive_begin(pl, 3, data_path, &flat);
    CHECK(n == 2 && drive_count() == 2 && drive_driving() == -1, "two cars parked, the missing model skipped (%d)", n);
    CHECK(drive_car(1)->profile && !strcmp(drive_car(1)->profile->id, "corvette_c6"), "per-model profile attached");
    CHECK(drive_nearest(1.9f, 0, 0) == 0 && drive_nearest(21, 0, 3.0f) == 1, "get-in prompt beside a car");
    CHECK(drive_nearest(6.5f, 0, 0) == -1 && drive_nearest(1.9f, 4.0f, 0) == -1, "no prompt far away or on a roof above");
    CHECK(drive_add_rings(rings, 0, 8, 0, 0, 50) == 2, "both parked cars collide on foot");
    CHECK(drive_get_in(5) < 0 && drive_driving() == -1, "bad index refused");
    CHECK(drive_get_in(0) == 0 && drive_driving() == 0, "get in");
    CHECK(drive_get_in(1) < 0 && drive_nearest(21, 0, 3.0f) == -1, "no second car / prompt while driving");
    CHECK(drive_add_rings(rings, 0, 8, 0, 0, 50) == 1 && rings[0] != NULL, "the driven car leaves the collider list");
    x0 = drive_car(0)->pose.pos[0];
    z0 = drive_car(0)->pose.pos[2];
    memset(&in, 0, sizeof(in));
    in.held = BTN_CROSS;
    for (i = 0; i < 180; i++) drive_update(&in, VEHICLE_DT, &flat, 0);
    CHECK(snd_live == 1 && snd_started == 1, "one engine loop while driving (%d live)", snd_live);
    CHECK(drive_car(0)->pose.pos[2] < z0 - 5, "drove north %.1f m", z0 - drive_car(0)->pose.pos[2]);
    CHECK(drive_get_out(&flat, feet) == -1 && drive_driving() == 0, "can't get out at speed");
    in.held = BTN_SQUARE;
    for (i = 0; i < 600 && vehicle_speed(drive_car(0)) > 0.3f; i++) drive_update(&in, VEHICLE_DT, &flat, 0);
    x1 = drive_car(0)->pose.pos[0];
    z1 = drive_car(0)->pose.pos[2];
    CHECK(drive_get_out(&flat, feet) == 0 && drive_driving() == -1 && snd_live == 0, "get out once stopped, engine off");
    CHECK(hypotf(feet[0] - x1, feet[2] - z1) > 1.0f && hypotf(feet[0] - x1, feet[2] - z1) < 3.0f,
          "out beside the door (%.1f m)", hypotf(feet[0] - x1, feet[2] - z1));
    in.held = BTN_CROSS;
    drive_update(&in, VEHICLE_DT, &flat, 0);
    CHECK(drive_car(0)->pose.pos[2] == z1, "a parked car ignores input");
    CHECK(drive_add_rings(rings, 0, 8, x1, z1, 3) == 1 && drive_add_rings(rings, 0, 8, x0, z0 + 3, 1) == 0,
          "the collider moved with the car");
    CHECK(drive_nearest(feet[0], feet[1], feet[2]) == 0, "get back in where it was left");
    /* re-entering the zone: every car back at its placement, no duplicates */
    n = drive_begin(pl, 3, data_path, &flat);
    CHECK(n == 2 && fabsf(drive_car(0)->pose.pos[2] - z0) < 1e-4f && fabsf(drive_car(0)->pose.pos[0] - x0) < 1e-4f,
          "zone re-entry restores the placement (%d cars)", n);
    drive_end();
    CHECK(drive_count() == 0 && drive_car(0) == NULL && drive_driving() == -1, "leaving the zone forgets the cars");
}

static void test_crash_shake_reset(void) {
    static const float xz[] = {-30, -10.1f, 30, -10.1f, 30, -10, -30, -10};
    const PRing wall = {xz, 4, 1, 10, -30, -10.1f, 30, -10};
    const PRing *rings[] = {&wall};
    const PEnv env = {NULL, NULL, rings, 1, NULL, NULL};
    VehiclePlacement p[2] = {{0}};
    Input in = {0};
    DriveCam camera;
    float feet[3];
    int i;
    strcpy(p[0].model, "mercedes_190d");
    strcpy(p[0].variant, "default");
    p[1] = p[0];
    p[1].x = 10;
    if (drive_begin(p, 2, data_path, &env) != 2 || drive_get_in(0)) {
        CHECK(0, "set up both crash camera cars");
        return;
    }
    in.held = BTN_CROSS;
    for (i = 0; i < 400; i++) {
        drive_update(&in, VEHICLE_DT, &env, 0);
        if (drive_car(0)->impact > 2) break;
    }
    CHECK(drive_camera(0, &camera) && fabsf(camera.shake[1]) > 0.01f, "crash produces a camera jolt");
    CHECK(drive_get_out(&env, feet) == 0 && drive_get_in(1) == 0 &&
          drive_camera(0, &camera) && fabsf(camera.shake[1]) < 1e-6f,
          "next car does not inherit the crash jolt");
    drive_end();
}

/* Get in / out as an animated sequence (drive.c boarding): timing, the door, skipping, routing. */
static void test_boarding(void) {
    VehiclePlacement pl[1];
    BoardPose bp;
    const PRing *rings[4];
    float feet[3], t, maxdoor = 0, end_d;
    int i, k, n;
    memset(pl, 0, sizeof(pl));
    strcpy(pl[0].model, "tesla_model_3"); strcpy(pl[0].variant, "default");
    n = drive_begin(pl, 1, data_path, &flat);
    CHECK(n == 1, "boarding car parked");
    if (n != 1) return;
    /* near side (+x is the driver side of a left-hand-drive car), a little behind the door */
    feet[0] = -2.2f; feet[1] = 0; feet[2] = 1.0f;   /* yaw 0: model +x = world -x */
    CHECK(drive_board_in(0, feet) == 0 && drive_board_kind() == BOARD_IN && drive_driving() < 0, "boarding starts on foot");
    CHECK(drive_board_in(0, feet) < 0, "one sequence at a time");
    CHECK(drive_add_rings(rings, 0, 4, 0, 0, 50) == 0, "the boarded car lets the camera pass");
    for (t = 0, i = 0; i < 200 && drive_board_kind() == BOARD_IN; i++) {
        CHECK(drive_board_pose(&bp) && bp.sit >= 0 && bp.sit <= 1, "pose while boarding");
        if (drive_door_open(0) > maxdoor) maxdoor = drive_door_open(0);
        drive_board_update(1.0f / 60, 0);
        t += 1.0f / 60;
    }
    CHECK(drive_driving() == 0 && t > 0.75f && t < 1.3f, "in: driving after %.2f s", t);
    CHECK(maxdoor > 0.99f && drive_door_open(0) == 0, "the door swung open and is shut (max %.2f)", maxdoor);
    /* out: parked at once, controls back after ~0.55 s, the door closes after that */
    CHECK(drive_board_out(&flat, feet) == 0 && drive_driving() < 0 && drive_board_kind() == BOARD_OUT, "out starts");
    for (t = 0, i = 0; i < 200 && drive_board_kind() == BOARD_OUT; i++) { drive_board_update(1.0f / 60, 0); t += 1.0f / 60; }
    CHECK(t > 0.4f && t < 0.7f && drive_door_open(0) > 0.5f, "out: controls back after %.2f s, door still open", t);
    CHECK(drive_board_pose(&bp) && bp.sit == 0 && fabsf(bp.feet[0] - feet[0]) < 1e-4f && fabsf(bp.feet[2] - feet[2]) < 1e-4f,
          "out: standing at the exit point");
    CHECK(drive_add_rings(rings, 0, 4, 0, 0, 50) == 1, "the parked car collides again once you stand");
    for (i = 0; i < 60; i++) drive_board_update(1.0f / 60, 0);
    CHECK(drive_door_open(0) == 0 && drive_board_pose(&bp) == 0, "door shut, sequence over");
    /* skip: triangle again ends the get-in at once */
    CHECK(drive_board_in(0, feet) == 0, "board again");
    drive_board_update(1.0f / 60, 0);
    CHECK(drive_board_update(1.0f / 60, 1) == BOARD_NONE && drive_driving() == 0, "skip gets straight in");
    CHECK(drive_board_out(&flat, feet) == 0 && drive_board_update(0, 1) == BOARD_NONE && drive_driving() < 0,
          "skip stands straight up");
    for (i = 0; i < 60; i++) drive_board_update(1.0f / 60, 0);
    /* far side: the walk goes around the car, never through it */
    feet[0] = 2.4f; feet[2] = 0.3f;
    CHECK(drive_board_in(0, feet) == 0, "board from the passenger side");
    for (i = 0, k = 1; i < 60 && drive_board_kind() == BOARD_IN; i++) {
        const ModelHeader *h = &drive_car(0)->model->h;
        drive_board_pose(&bp);
        if (bp.walk > 0 && fabsf(bp.feet[0]) < h->bmax[0] - 0.05f && fabsf(bp.feet[2]) < h->bmax[2] - 0.05f) k = 0;
        drive_board_update(1.0f / 60, 0);
    }
    CHECK(k, "walk path stays outside the body");
    drive_board_update(0, 1);
    end_d = drive_driving() == 0;
    CHECK(end_d, "far-side boarding ends in the car");
    drive_end();
    CHECK(drive_board_kind() == BOARD_NONE && drive_door_open(0) == 0, "drive_end clears boarding");
}

void test_vehicle_all(void) {
    const char *err = NULL;
    RuntimeModel m;
    if (model_load(&m, "data/models/mercedes_190d.pnmd", &err)) {
        CHECK(0, "load exported PNMD: %s", err);
        return;
    }
    CHECK(m.meshes[0][0].count > m.meshes[0][1].count &&
          m.meshes[1][0].count > m.meshes[1][1].count, "body and wheels have separate LOD");
    test_speed(&m);
    test_turn(&m);
    test_handbrake(&m);
    test_collisions(&m);
    test_overlap_recovery(&m);
    test_coasting_projection(&m);
    test_ring_query_capacity();
    test_ground(&m);
    test_exit(&m);
    test_draw(&m);
    test_lamp_draw();
    model_close(&m);
    test_profiles();
    test_drive();
    test_boarding();
    test_crash_shake_reset();
}
