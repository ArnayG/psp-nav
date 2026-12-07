#include "vehicle.h"
#include <math.h>
#include <string.h>

#define RAD 0.01745329252f
#define MAX_SPEED (150.0f / 3.6f)
#define MAX_REVERSE 6.0f
#define SLOPE_LIMIT 0.52f
#define MOVE_SLICE 0.18f
#define WALL_GAP 0.002f

typedef struct { float x, z; } Vec2;
typedef struct { Vec2 left, forward; } Heading;
typedef struct { Vec2 centre; Heading axes; float half_x, half_z; } Footprint;
typedef struct { float time; Vec2 normal; int hit; } Sweep;

static Vec2 add(Vec2 a, Vec2 b) { return (Vec2){a.x + b.x, a.z + b.z}; }
static Vec2 sub(Vec2 a, Vec2 b) { return (Vec2){a.x - b.x, a.z - b.z}; }
static Vec2 scale(Vec2 a, float s) { return (Vec2){a.x * s, a.z * s}; }
static float dot(Vec2 a, Vec2 b) { return a.x * b.x + a.z * b.z; }
static float length(Vec2 a) { return sqrtf(dot(a, a)); }
static float clamp(float f, float lo, float hi) { return fminf(fmaxf(f, lo), hi); }

static float wrap(float a) {
    a = fmodf(a, 360.0f);
    return a < 0 ? a + 360.0f : a;
}

static Heading heading(float yaw_deg) {
    float s = sinf(yaw_deg * RAD), c = cosf(yaw_deg * RAD);
    return (Heading){{-c, -s}, {s, -c}};
}

static Vec2 offset(Heading h, float x, float z) {
    return add(scale(h.left, x), scale(h.forward, z));
}

static Vec2 position(const Vehicle *v) { return (Vec2){v->pose.pos[0], v->pose.pos[2]}; }

static void wheel_contacts(const Vehicle *v, const PEnv *env, Vec2 at, Heading h,
                           const VehicleWheel *old, VehicleWheel contacts[MODEL_WHEELS]) {
    int i;
    for (i = 0; i < MODEL_WHEELS; i++) {
        const ModelWheel *w = &v->model->h.wheels[i];
        Vec2 p = add(at, offset(h, w->pos[0], w->pos[2]));
        float y = old ? old[i].sample[1] - w->radius : v->pose.pos[1];
        contacts[i].sample[0] = p.x;
        contacts[i].sample[1] = phys_floor(env, p.x, p.z, y, NULL) + w->radius;
        contacts[i].sample[2] = p.z;
    }
}

static float axle_z(const ModelHeader *m, int left) {
    return (m->wheels[left].pos[2] + m->wheels[left + 1].pos[2]) * 0.5f;
}

static void suspension(const Vehicle *v, const VehicleWheel *contacts, float *base, float *pitch, float *roll) {
    const ModelHeader *m = &v->model->h;
    float track = (m->wheels[MODEL_FL].pos[0] - m->wheels[MODEL_FR].pos[0] +
                   m->wheels[MODEL_RL].pos[0] - m->wheels[MODEL_RR].pos[0]) * 0.5f;
    float heights[MODEL_WHEELS], sum = 0;
    int i;
    for (i = 0; i < MODEL_WHEELS; i++)
        heights[i] = contacts[i].sample[1] - m->wheels[i].pos[1];
    *pitch = (heights[0] + heights[1] - heights[2] - heights[3]) /
             (2.0f * (axle_z(m, MODEL_FL) - axle_z(m, MODEL_RL)));
    *roll = (heights[0] + heights[2] - heights[1] - heights[3]) / (2.0f * track);
    for (i = 0; i < MODEL_WHEELS; i++)
        sum += heights[i] - *pitch * m->wheels[i].pos[2] - *roll * m->wheels[i].pos[0];
    *base = sum * 0.25f;
}

static void fit_wheels(Vehicle *v, const PEnv *env) {
    float body[16];
    int i;
    vehicle_body_matrix(v, body);
    for (i = 0; i < MODEL_WHEELS; i++) {
        VehicleWheel *wheel = &v->wheels[i];
        const ModelWheel *w = &v->model->h.wheels[i];
        float x = body[12] + body[0] * w->pos[0] + body[4] * w->pos[1] + body[8] * w->pos[2];
        float z = body[14] + body[2] * w->pos[0] + body[6] * w->pos[1] + body[10] * w->pos[2];
        float y = wheel->sample[1] - w->radius;
        const float d = 0.16f;
        float dx = (phys_floor(env, x + d, z, y, NULL) - phys_floor(env, x - d, z, y, NULL)) / (2 * d);
        float dz = (phys_floor(env, x, z + d, y, NULL) - phys_floor(env, x, z - d, y, NULL)) / (2 * d);
        float inv = 1.0f / sqrtf(1.0f + dx * dx + dz * dz);
        wheel->normal[0] = -dx * inv;
        wheel->normal[1] = inv;
        wheel->normal[2] = -dz * inv;
        wheel->centre[0] = x;
        wheel->centre[1] = phys_floor(env, x - w->radius * wheel->normal[0],
                                       z - w->radius * wheel->normal[2], y, NULL) + w->radius * inv;
        wheel->centre[2] = z;
    }
}

static int move_contacts(Vehicle *v, const PEnv *env, Vec2 at, Heading h) {
    VehicleWheel contacts[MODEL_WHEELS];
    float base, pitch, roll;
    int i;
    wheel_contacts(v, env, at, h, v->wheels, contacts);
    suspension(v, contacts, &base, &pitch, &roll);
    if (pitch * pitch + roll * roll > SLOPE_LIMIT * SLOPE_LIMIT) {
        float old_pitch, old_roll;
        suspension(v, v->wheels, &base, &old_pitch, &old_roll);
        if (pitch * pitch + roll * roll >= old_pitch * old_pitch + old_roll * old_roll)
            return 0;
    }
    for (i = 0; i < MODEL_WHEELS; i++) {
        const float *old = v->wheels[i].sample, *next = contacts[i].sample;
        float distance = length((Vec2){next[0] - old[0], next[2] - old[2]});
        /* Reject steps/cliffs even when averaging across the four wheels hides them. */
        if (fabsf(next[1] - old[1]) > 0.06f + SLOPE_LIMIT * distance) return 0;
    }
    v->pose.pos[0] = at.x;
    v->pose.pos[2] = at.z;
    for (i = 0; i < MODEL_WHEELS; i++)
        memcpy(v->wheels[i].sample, contacts[i].sample, sizeof(contacts[i].sample));
    return 1;
}

static Footprint footprint(const Vehicle *v, Vec2 at, Heading h, float pad) {
    const ModelHeader *m = &v->model->h;
    float cx = (m->bmin[0] + m->bmax[0]) * 0.5f, cz = (m->bmin[2] + m->bmax[2]) * 0.5f;
    return (Footprint){add(at, offset(h, cx, cz)), h,
                       (m->bmax[0] - m->bmin[0]) * 0.5f + pad,
                       (m->bmax[2] - m->bmin[2]) * 0.5f + pad};
}

/* Clip the time interval in which the translating box overlaps an edge's projection on one axis. */
static int sweep_axis(Vec2 a, Vec2 b, Vec2 axis, float radius, Vec2 delta,
                      float *enter, float *leave, Vec2 *normal) {
    float lo = fminf(dot(a, axis), dot(b, axis)) - radius;
    float hi = fmaxf(dot(a, axis), dot(b, axis)) + radius;
    float speed = dot(delta, axis), t0, t1;
    if (fabsf(speed) < 1e-7f) return lo < 0 && hi > 0;
    t0 = lo / speed;
    t1 = hi / speed;
    if (fminf(t0, t1) > *enter) {
        *enter = fminf(t0, t1);
        *normal = scale(axis, speed > 0 ? -1.0f : 1.0f);
    }
    *leave = fminf(*leave, fmaxf(t0, t1));
    return *enter <= *leave;
}

static Vec2 closest_on_edge(Vec2 a, Vec2 b) {
    Vec2 edge = sub(b, a);
    float len2 = dot(edge, edge);
    if (len2 < 1e-12f) return a;
    return add(a, scale(edge, clamp(-dot(a, edge) / len2, 0, 1)));
}

static Sweep sweep(const Vehicle *v, const PEnv *env, Footprint box, Vec2 delta) {
    Vec2 l = box.axes.left, f = box.axes.forward;
    float ex = fabsf(l.x) * box.half_x + fabsf(f.x) * box.half_z;
    float ez = fabsf(l.z) * box.half_x + fabsf(f.z) * box.half_z;
    float low = INFINITY;
    Sweep hit = {1.0f, {0, 0}, 0};
    int i, j;
    for (i = 0; i < MODEL_WHEELS; i++)
        low = fminf(low, v->wheels[i].sample[1] - v->model->h.wheels[i].radius);
    for (i = 0; i < env->nrings; i++) {
        const PRing *r = env->rings[i];
        if (r->has_top && r->top <= low + v->model->h.bmin[1] + WALL_GAP) continue;
        if (box.centre.x + ex + fmaxf(0, delta.x) < r->x0 ||
            box.centre.x - ex + fminf(0, delta.x) > r->x1 ||
            box.centre.z + ez + fmaxf(0, delta.z) < r->z0 ||
            box.centre.z - ez + fminf(0, delta.z) > r->z1) continue;
        if (phys_in_ring(r, box.centre.x, box.centre.z)) {
            float best = INFINITY;
            Vec2 away = {0, 0};
            /* A streamed ring may enclose the car. Find the nearest boundary point. */
            for (j = 0; j < r->n; j++) {
                int k = (j + 1) % r->n;
                Vec2 a = sub((Vec2){r->xz[2*j], r->xz[2*j+1]}, box.centre);
                Vec2 b = sub((Vec2){r->xz[2*k], r->xz[2*k+1]}, box.centre);
                Vec2 closest = closest_on_edge(a, b);
                float d2 = dot(closest, closest);
                if (d2 < best) {
                    if (d2 < 1e-12f) {
                        Vec2 edge = sub(b, a);
                        float len = length(edge);
                        if (len < 1e-6f) continue;
                        closest = (Vec2){edge.z / len, -edge.x / len};
                        if (phys_in_ring(r, box.centre.x + closest.x * 0.001f, box.centre.z + closest.z * 0.001f))
                            closest = scale(closest, -1);
                    }
                    best = d2;
                    away = closest;
                }
            }
            if (dot(delta, away) > 0) continue;
            return (Sweep){0, {0, 0}, 1};
        }
        for (j = 0; j < r->n; j++) {
            int k = j + 1 == r->n ? 0 : j + 1;
            Vec2 a = sub((Vec2){r->xz[2*j], r->xz[2*j+1]}, box.centre);
            Vec2 b = sub((Vec2){r->xz[2*k], r->xz[2*k+1]}, box.centre);
            Vec2 edge = sub(b, a), axis, normal = {0, 0};
            float edge_len, radius, enter = -INFINITY, leave = INFINITY;
            if (!sweep_axis(a, b, l, box.half_x, delta, &enter, &leave, &normal) ||
                !sweep_axis(a, b, f, box.half_z, delta, &enter, &leave, &normal)) continue;
            edge_len = length(edge);
            if (edge_len > 1e-6f) {
                axis = (Vec2){edge.z / edge_len, -edge.x / edge_len};
                radius = fabsf(dot(l, axis)) * box.half_x + fabsf(dot(f, axis)) * box.half_z;
                if (!sweep_axis(a, b, axis, radius, delta, &enter, &leave, &normal)) continue;
            }
            if (enter < 0 && leave > 0 && dot(delta, closest_on_edge(a, b)) < 0) {
                /* This edge already overlaps the footprint. Allow an outward translation,
                 * but keep testing future contacts with other edges. */
                continue;
            }
            if (leave > 0 && enter <= hit.time) {
                hit = (Sweep){fmaxf(0, enter), normal, 1};
            }
        }
    }
    return hit;
}

/* Sweep a translating OBB continuously. Terrain samples use shorter intervals to reject cliff
 * transitions. Project the remaining movement and velocity onto the contact tangent. */
static Vec2 move(Vehicle *v, const PEnv *env, Heading h, Vec2 delta, Vec2 velocity) {
    int pass;
    for (pass = 0; pass < 3; pass++) {
        Vec2 start = position(v), travelled;
        Sweep hit;
        float dist = length(delta);
        int i, slices;
        if (dist < 1e-6f) break;
        hit = sweep(v, env, footprint(v, start, h, 0), delta);
        travelled = scale(delta, hit.hit ? fmaxf(0, hit.time - WALL_GAP / dist) : 1.0f);
        slices = (int)ceilf(length(travelled) / MOVE_SLICE);
        for (i = 1; i <= slices; i++) {
            if (!move_contacts(v, env, add(start, scale(travelled, (float)i / slices)), h))
                return (Vec2){0, 0};
        }
        if (!hit.hit) break;
        v->wall_hit = 1;
        if (dot(hit.normal, hit.normal) < 0.5f) return (Vec2){0, 0};
        velocity = scale(sub(velocity, scale(hit.normal, fminf(0, dot(velocity, hit.normal)))), 0.86f);
        delta = scale(sub(delta, scale(hit.normal, fminf(0, dot(delta, hit.normal)))),
                      (1.0f - hit.time) * 0.86f);
    }
    return velocity;
}

void vehicle_init(Vehicle *v, const RuntimeModel *model, const VehiclePose *pose, const PEnv *env) {
    VehiclePose initial = *pose;
    float base, pitch, roll;
    memset(v, 0, sizeof(*v));
    v->model = model;
    v->pose = initial;
    v->pose.yaw_deg = wrap(initial.yaw_deg);
    wheel_contacts(v, env, position(v), heading(v->pose.yaw_deg), NULL, v->wheels);
    suspension(v, v->wheels, &base, &pitch, &roll);
    v->pose.pos[1] = base;
    v->pose.pitch_deg = atanf(pitch) / RAD;
    v->pose.roll_deg = atanf(roll) / RAD;
    fit_wheels(v, env);
}

static float decelerate(float speed, float amount) {
    return copysignf(fmaxf(0.0f, fabsf(speed) - amount * VEHICLE_DT), speed);
}

static void tick(Vehicle *v, const VehicleInput *in, const PEnv *env) {
    const ModelHeader *m = &v->model->h;
    float rear_z = axle_z(m, MODEL_RL), wheelbase = axle_z(m, MODEL_FL) - rear_z;
    Heading h = heading(v->pose.yaw_deg), next;
    Vec2 start = position(v), velocity = {v->vx, v->vz}, delta;
    float along = dot(velocity, h.forward), lateral = dot(velocity, h.left);
    float speed = fabsf(along), yaw_change, steer, base, pitch, roll;
    float throttle = clamp(in->throttle, 0, 1), brake = clamp(in->brake, 0, 1);
    int i;

    along = decelerate(along, 0.12f + 0.000315f * along * along);
    if (brake > 0) {
        if (along > 0 || in->handbrake) along = decelerate(along, 8.0f * brake);
        else along -= 1.65f * brake * VEHICLE_DT;
    } else if (throttle > 0) {
        if (along < 0) along = decelerate(along, 6.0f * throttle);
        else along += throttle * (2.1f / (1.0f + speed / 20.0f)) * VEHICLE_DT;
    }
    if (in->handbrake) along = decelerate(along, 5.0f);
    along = clamp(along, -MAX_REVERSE, MAX_SPEED);
    lateral *= in->handbrake ? 0.975f : 0.79f;

    steer = clamp(in->steer, -1, 1) *
            fminf(0.54f, atanf(6.5f * wheelbase / fmaxf(1.0f, along * along)));
    yaw_change = along * tanf(steer) / wheelbase * VEHICLE_DT;
    if (in->handbrake) yaw_change *= 1.23f;
    next = heading(v->pose.yaw_deg + yaw_change / RAD);
    if (fabsf(yaw_change) > 1e-7f) {
        float rx = fmaxf(fabsf(m->bmin[0]), fabsf(m->bmax[0]));
        float rz = fmaxf(fabsf(m->bmin[2]), fabsf(m->bmax[2]));
        /* The mid-angle OBB, padded by maximum corner motion, encloses the rotation arc. */
        float pad = sqrtf(rx * rx + rz * rz) * fabsf(yaw_change) * 0.5f;
        Heading middle = heading(v->pose.yaw_deg + yaw_change / (2.0f * RAD));
        if (sweep(v, env, footprint(v, start, middle, pad), (Vec2){0, 0}).hit ||
            !move_contacts(v, env, start, next)) {
            yaw_change = 0;
            next = h;
        }
    }
    v->pose.yaw_deg = wrap(v->pose.yaw_deg + yaw_change / RAD);
    /* The bicycle model tracks the rear axle. Move the body centre by its offset from that axle. */
    velocity = offset(heading(v->pose.yaw_deg - yaw_change / (2.0f * RAD)), lateral, along);
    if (in->handbrake) velocity = add(scale(velocity, 0.55f), scale(offset(h, lateral, along), 0.45f));
    delta = sub(scale(velocity, VEHICLE_DT), scale(sub(next.forward, h.forward), rear_z));
    velocity = move(v, env, next, delta, velocity);
    v->vx = velocity.x;
    v->vz = velocity.z;

    suspension(v, v->wheels, &base, &pitch, &roll);
    v->pose.pos[1] += (base - v->pose.pos[1]) * 0.19f;
    v->pose.pitch_deg += (atanf(pitch) / RAD - v->pose.pitch_deg) * 0.16f;
    v->pose.roll_deg += (atanf(roll) / RAD - v->pose.roll_deg) * 0.16f;
    for (i = 0; i < MODEL_WHEELS; i++) {
        float distance = dot(sub(position(v), start), next.forward);
        v->wheels[i].steer_deg = i < MODEL_RL ? steer / RAD : 0;
        if (!in->handbrake || i < MODEL_RL)
            v->wheels[i].spin_deg = wrap(v->wheels[i].spin_deg + distance / (m->wheels[i].radius * RAD));
    }
}

/* ---- profile-driven handling (data/models/vehicles.json) ----
 * Arcade model on top of the same collision/terrain code as tick(): forward speed from the engine
 * torque curve through the gearbox (auto shifting), limited by the driven axle's grip; aero drag and
 * rolling resistance; yaw rate chasing the bicycle-model rate (capped by front grip); world-frame
 * velocity whose sideways part the rear tyres remove at a limited rate, so a car whose rear grip drops
 * (handbrake, throttle on a RWD car) keeps sliding: that is the drift. */
#define G 9.81f
#define REVERSE_MAX 7.0f
#define HB_RELEASE_S 0.3f     /* rear grip comes back over this long after the handbrake is let go */
#define HB_SLIDE_SPEED 4.0f   /* below this the handbrake only stops the car */
#define HB_YAW_MAX 2.6f       /* rad/s held-handbrake rotation at full lock (x per-car strength) */
#define HB_KICK 1.4f          /* rad/s yaw kick on the pull at 65 km/h (x strength) */

static float gear_ratio(const VehicleProfile *p, int gear) {
    return p->gears[gear < 0 ? 0 : gear] * p->final_drive;
}

static float wheel_rpm(const VehicleProfile *p, float speed, int gear) {
    return fabsf(speed) / p->tyre_r * gear_ratio(p, gear) * 9.5493f;
}

static void profile_tick(Vehicle *v, const VehicleInput *in, const PEnv *env) {
    const VehicleProfile *p = v->profile;
    const ModelHeader *m = &v->model->h;
    float rear_z = axle_z(m, MODEL_RL), wheelbase = axle_z(m, MODEL_FL) - rear_z;
    float throttle = clamp(in->throttle, 0, 1), brake = clamp(in->brake, 0, 1);
    float steer_in = clamp(in->steer, -1, 1);
    Heading h = heading(v->pose.yaw_deg), next;
    Vec2 start = position(v), velocity = {v->vx, v->vz}, delta;
    float along = dot(velocity, h.forward), lateral = dot(velocity, h.left), speed = fabsf(along);
    float drive_f = 0, traction, load_rear, rear_g = 1, lock, steer, r_kin, r_target, cap, rate;
    float hb_grip, hb_strength, slide_speed = length(velocity); /* lateral motion sustains a slide */
    float beta, old_along, yaw_change, base, pitch, roll, rpm_wheel, mg = p->mass * G;
    int i, reversing = along < -0.3f || (v->gear < 0 && along < 0.5f);
    if (wheelbase < 0.5f) wheelbase = 0.5f;

    /* ---- gearbox and engine ---- */
    if (v->gear < 0 && throttle > 0 && along > -0.5f) v->gear = 0;
    if (v->gear >= 0 && brake > 0 && throttle == 0 && along < 0.4f) v->gear = -1;
    if (v->shift_timer > 0) v->shift_timer -= VEHICLE_DT;
    if (v->gear >= 0 && p->ngears > 1 && v->shift_timer <= 0) {
        float r = wheel_rpm(p, along, v->gear);
        if (r > p->redline_rpm * 0.94f && v->gear < p->ngears - 1 && throttle > 0.05f) {
            v->gear++;
            v->shift_timer = p->shift_s;
        } else if (v->gear > 0 && wheel_rpm(p, along, v->gear - 1) < p->redline_rpm * (throttle > 0.5f ? 0.72f : 0.5f)) {
            v->gear--;
            v->shift_timer = p->shift_s * 0.5f;
        }
    }
    rpm_wheel = wheel_rpm(p, along, v->gear);
    {   /* clutch slip below the wheel speed: launch revs; electric motors run with the wheels */
        float floor_rpm = p->electric ? 0 : p->idle_rpm + throttle * (p->redline_rpm - p->idle_rpm) *
                          (v->gear <= 0 ? 0.42f : 0.15f);
        float want = fmaxf(rpm_wheel, floor_rpm), lim = p->redline_rpm * 1.02f;
        if (v->shift_timer > 0) want = fmaxf(want * 0.82f, p->idle_rpm);
        if (v->spin > 0.05f) want += v->spin * (p->redline_rpm - want) * 0.6f;
        v->rpm += (fminf(want, lim) - v->rpm) * (want > v->rpm ? 0.35f : 0.2f);
    }
    v->throttle_out += ((v->shift_timer > 0 ? 0.2f : throttle) - v->throttle_out) * 0.2f;

    /* ---- longitudinal forces ---- */
    load_rear = mg * (1 - p->weight_front) + p->mass * v->accel_long * p->com_h / wheelbase;
    load_rear = clamp(load_rear, mg * 0.2f, mg * 0.9f);
    traction = p->awd ? mg * (p->grip_f * p->front_share + p->grip_r * (1 - p->front_share)) * 1.05f
             : p->front_share >= 1.0f ? (mg - load_rear) * p->grip_f : load_rear * p->grip_r;
    if (throttle > 0 && v->shift_timer <= 0 && !reversing) {
        float rpm_t = clamp(fmaxf(rpm_wheel, p->electric ? 0 : p->idle_rpm), 0, p->redline_rpm);
        if (rpm_wheel > p->redline_rpm) drive_f = 0;          /* limiter */
        else drive_f = throttle * vprofile_torque(p, rpm_t) * gear_ratio(p, v->gear) * p->eff / p->tyre_r;
        if (p->electric) drive_f = fminf(drive_f, throttle * p->mass * 7.5f);   /* traction control */
    }
    v->spin += ((drive_f > traction ? fminf((drive_f - traction) / traction * 1.6f, 1) : 0) - v->spin) * 0.15f;
    if (drive_f > traction) drive_f = traction + (drive_f - traction) * 0.15f;
    old_along = along;
    if (reversing) {
        if (brake > 0) along -= brake * 3.2f * VEHICLE_DT;
        if (throttle > 0) along = decelerate(along, p->brake_decel * throttle);
        along = fmaxf(along, -REVERSE_MAX);
    } else {
        along += drive_f / p->mass * VEHICLE_DT;
        if (brake > 0) along = decelerate(along, p->brake_decel * brake);
    }
    /* handbrake: the rear wheels lock at once and free up over ~0.3 s after release */
    if (in->handbrake) v->hb = 1.0f;
    else v->hb = fmaxf(0.0f, v->hb - VEHICLE_DT / HB_RELEASE_S);
    if (v->hb > 0) along = decelerate(along, p->brake_decel * (slide_speed > HB_SLIDE_SPEED ? 0.38f : 0.9f) * v->hb);
    along = decelerate(along, (0.5f * 1.2f * p->cd_area * along * along) / p->mass + p->crr * G);
    along = clamp(along, -REVERSE_MAX, p->top_speed);

    /* ---- rear grip: handbrake, power oversteer, an established slide ---- */
    beta = atan2f(lateral, fmaxf(fabsf(along), 1.0f));
    /* locked rear wheels keep ~15-27 % of their side grip (profile handbrake_grip 0.3 -> 0.18) */
    hb_grip = 0.12f + 0.2f * p->handbrake_grip;
    hb_strength = 1.15f - 0.6f * p->handbrake_grip;          /* Corvette ~1.0, Teslas ~0.7 */
    if (v->hb > 0 && slide_speed > HB_SLIDE_SPEED) rear_g = fminf(rear_g, 1.0f + (hb_grip - 1.0f) * v->hb);
    if (!p->awd && p->front_share < 1.0f) {
        float push = v->spin * 1.4f + throttle * fabsf(steer_in) * clamp(speed / 9.0f, 0, 1) * 0.75f;
        rear_g = fminf(rear_g, 1.0f - p->power_oversteer * clamp(push, 0, 1));
    }
    if (fabsf(beta) > 0.12f && speed > 5.0f) {   /* an established slide: throttle keeps a RWD rear loose */
        float keep = p->drift_grip + (1 - p->drift_grip) * (1 - throttle) * 0.35f;
        if (!p->awd && p->front_share < 1.0f) keep -= 0.25f * throttle * (1.0f - p->drift_grip);
        rear_g = fminf(rear_g, keep);
    }
    v->drift += ((speed > 4 ? clamp((fabsf(beta) - 0.06f) * 3.5f, 0, 1) : 0) - v->drift) * 0.1f;

    /* ---- steering and yaw ---- */
    lock = p->high_lock_deg + (p->lock_deg - p->high_lock_deg) / (1.0f + (speed / 12.0f) * (speed / 12.0f));
    steer = steer_in * lock * RAD;
    r_kin = along * tanf(steer) / wheelbase;
    cap = fmaxf(p->grip_f, 0.3f) * G / fmaxf(speed, 1.0f);           /* front tyres: max lateral accel */
    r_kin = clamp(r_kin, -cap, cap);
    r_target = r_kin * (1.0f + 2.2f * (1.0f - rear_g));
    if (v->drift > 0.05f)                                           /* countersteer assist: realign */
        r_target -= p->countersteer * 2.2f * beta * v->drift * (1.0f - 0.5f * fabsf(steer_in)) * (1.0f - v->hb);
    rate = (5.0f + 14.0f * p->yaw_damping) * (0.3f + 0.7f * rear_g);
    if (v->hb > 0 && slide_speed > HB_SLIDE_SPEED) {
        /* the rear swings round: rotation is no longer limited by the front tyres' grip */
        float sf = clamp((slide_speed - HB_SLIDE_SPEED) / 8.0f, 0, 1);
        float r_hb = steer_in * HB_YAW_MAX * hb_strength * sf * (v->gear >= 0 ? 1.0f : -1.0f);
        r_target += (r_hb - r_target) * v->hb;
        rate = fmaxf(rate * 0.5f, 7.0f);
        if (in->handbrake && v->hb_kick > 0 && fabsf(steer_in) > 0.3f) {   /* the pull: an instant kick */
            v->yaw_rate += steer_in * HB_KICK * hb_strength * clamp(slide_speed / 18.0f, 0, 1.3f) * (v->gear >= 0 ? 1.0f : -1.0f);
            v->hb_kick = 0;
        }
    }
    if (in->handbrake && !v->hb_held) v->hb_kick = 0.3f;      /* steering may come a moment after the pull */
    else if (v->hb_kick > 0) v->hb_kick -= VEHICLE_DT;
    if (!in->handbrake) v->hb_kick = 0;
    v->hb_held = in->handbrake;
    if (slide_speed < 2.5f) { r_target = r_kin; rate = 30; }
    v->yaw_rate += (r_target - v->yaw_rate) * (1.0f - expf(-rate * VEHICLE_DT));
    yaw_change = v->yaw_rate * VEHICLE_DT;
    next = heading(v->pose.yaw_deg + yaw_change / RAD);
    if (fabsf(yaw_change) > 1e-7f) {
        /* Per tick the corners move centimetres, so testing the middle and end boxes (not a padded
         * arc) is enough, and a car resting against a wall or a tree can still turn away from it. */
        Heading middle = heading(v->pose.yaw_deg + yaw_change / (2.0f * RAD));
        if (sweep(v, env, footprint(v, start, middle, 0), (Vec2){0, 0}).hit ||
            sweep(v, env, footprint(v, start, next, 0), (Vec2){0, 0}).hit ||
            !move_contacts(v, env, start, next)) {
            yaw_change = 0;
            v->yaw_rate *= -0.2f;
            next = h;
        }
    }
    v->pose.yaw_deg = wrap(v->pose.yaw_deg + yaw_change / RAD);

    /* ---- the velocity keeps its world direction; rear tyres bleed off the sideways part ---- */
    velocity = offset(h, lateral, along);
    along = dot(velocity, next.forward);
    lateral = dot(velocity, next.left);
    {
        float grip_rate = 16.0f * rear_g, cap_v = p->grip_r * G * (0.25f + 0.75f * rear_g) * VEHICLE_DT;
        float lose = fminf(fabsf(lateral) * (1.0f - expf(-grip_rate * VEHICLE_DT)), cap_v);
        if (slide_speed < 2.5f) lose = fabsf(lateral);
        lateral = copysignf(fmaxf(0, fabsf(lateral) - lose), lateral);
    }
    velocity = offset(next, lateral, along);
    {   /* pivot about the rear axle when gripping, about the middle when sliding */
        float pivot = rear_z * (1.0f - v->drift);
        delta = sub(scale(velocity, VEHICLE_DT), scale(sub(next.forward, h.forward), pivot));
    }
    {
        float before = length(velocity);
        int earlier = v->wall_hit;
        v->wall_hit = 0;
        velocity = move(v, env, next, delta, velocity);
        if (v->wall_hit) {
            float lost = before - length(velocity);
            if (lost > v->impact) v->impact = lost;
            v->yaw_rate *= 0.6f;
        }
        v->wall_hit |= earlier;
    }
    v->vx = velocity.x;
    v->vz = velocity.z;

    /* ---- body: terrain pose plus squat/dive and roll from the accelerations ---- */
    {
        float al = (dot(velocity, next.forward) - old_along) / VEHICLE_DT, at = along * v->yaw_rate;
        v->accel_long += (clamp(al, -15, 15) - v->accel_long) * 0.08f;
        v->accel_lat += (clamp(at, -15, 15) - v->accel_lat) * 0.08f;
    }
    suspension(v, v->wheels, &base, &pitch, &roll);
    v->pose.pos[1] += (base - v->pose.pos[1]) * 0.19f;
    v->pose.pitch_deg += (atanf(pitch) / RAD + v->accel_long / G * p->pitch_per_g - v->pose.pitch_deg) * 0.16f;
    v->pose.roll_deg += (atanf(roll) / RAD - v->accel_lat / G * p->roll_per_g - v->pose.roll_deg) * 0.16f;
    for (i = 0; i < MODEL_WHEELS; i++) {
        float distance = dot(sub(position(v), start), next.forward);
        int driven = p->awd || (i >= MODEL_RL) == (p->front_share < 1.0f);
        v->wheels[i].steer_deg = i < MODEL_RL ? steer / RAD : 0;
        if (driven && v->spin > 0.05f) distance += v->spin * 0.25f;
        if (!in->handbrake || i < MODEL_RL)
            v->wheels[i].spin_deg = wrap(v->wheels[i].spin_deg + distance / (m->wheels[i].radius * RAD));
    }
}

void vehicle_set_profile(Vehicle *v, const VehicleProfile *p) {
    v->profile = p;
    v->gear = 0;
    v->rpm = p ? p->idle_rpm : 0;
}

void vehicle_step(Vehicle *v, float dt, const VehicleInput *input, const PEnv *env) {
    int steps;
    v->wall_hit = 0;
    v->impact = 0;
    if (!(dt > 0)) return;
    v->accumulator += fminf(dt, 8 * VEHICLE_DT);
    for (steps = 0; steps < 8 && v->accumulator >= VEHICLE_DT; steps++) {
        if (v->profile) profile_tick(v, input, env);
        else tick(v, input, env);
        v->accumulator -= VEHICLE_DT;
    }
    if (steps) fit_wheels(v, env);
}

const VehiclePose *vehicle_pose(const Vehicle *v) { return &v->pose; }
float vehicle_speed(const Vehicle *v) { return length((Vec2){v->vx, v->vz}); }

void vehicle_body_matrix(const Vehicle *v, float out[16]) {
    Heading h = heading(v->pose.yaw_deg);
    float p = v->pose.pitch_deg * RAD, r = v->pose.roll_deg * RAD;
    float cp = cosf(p), sp = sinf(p), cr = cosf(r), sr = sinf(r);
    Vec2 up_xz = scale(h.forward, -sp);
    Vec2 left = add(scale(h.left, cr), scale(up_xz, sr));
    Vec2 up = sub(scale(up_xz, cr), scale(h.left, sr));
    out[0] = left.x; out[1] = cp * sr; out[2] = left.z; out[3] = 0;
    out[4] = up.x; out[5] = cp * cr; out[6] = up.z; out[7] = 0;
    out[8] = h.forward.x * cp; out[9] = sp; out[10] = h.forward.z * cp; out[11] = 0;
    out[12] = v->pose.pos[0]; out[13] = v->pose.pos[1]; out[14] = v->pose.pos[2]; out[15] = 1;
}

void vehicle_seat_point(const Vehicle *v, float point[3]) {
    float m[16];
    const float *seat = v->model->h.seat;
    int i;
    vehicle_body_matrix(v, m);
    for (i = 0; i < 3; i++)
        point[i] = m[12+i] + m[i] * seat[0] + m[4+i] * seat[1] + m[8+i] * seat[2];
}

int vehicle_exit_point(const Vehicle *v, const PEnv *env, float point[3]) {
    static const float fore_aft[] = {0, -0.65f, 0.65f, -1.3f, 1.3f};
    const ModelHeader *m = &v->model->h;
    Heading h = heading(v->pose.yaw_deg);
    float side = m->exit[0] >= (m->bmin[0] + m->bmax[0]) * 0.5f ? 1 : -1;
    float edge = side > 0 ? m->bmax[0] : m->bmin[0];
    float lateral = fmaxf(fabsf(m->exit[0] - edge), PHYS_RADIUS + 0.04f);
    float floor_hint = v->pose.pos[1] + m->exit[1];
    int row, i;
    for (row = 0; row < 3; row++) {
        for (i = 0; i < (int)(sizeof(fore_aft) / sizeof(fore_aft[0])); i++) {
            Vec2 p = add(position(v), offset(h, edge + side * (lateral + row * 0.4f),
                                             m->exit[2] + fore_aft[i]));
            float y = phys_floor(env, p.x, p.z, floor_hint, NULL), x = p.x, z = p.z;
            if (fabsf(y - floor_hint) > 0.55f || phys_solid(env, x, y + 0.01f, z) ||
                phys_collide(env, &x, &z, y, PHYS_RADIUS, NULL, NULL)) continue;
            point[0] = p.x; point[1] = y; point[2] = p.z;
            return 1;
        }
    }
    return 0;
}
