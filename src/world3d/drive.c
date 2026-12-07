/* Drivable cars: session state, colliders, get in / out, input, engine sound, chase camera data.
 * Drawing and the HUD are in drive_draw.c. See drive.h. */
#include "drive.h"
#include "../audio/audio_out.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define RAD 0.01745329252f

typedef struct {
    Vehicle v;
    int model;
    float xz[8];
    PRing ring;
} Car;

static struct {
    Car car[DRIVE_MAX];
    int n, driving;
    RuntimeModel models[DRIVE_MODELS];
    char model_path[DRIVE_MODELS][96];
    int nmodels;
    VehicleProfiles profiles;
    float steer;
    SfxHandle engine, screech;
    float shake_t, impact_shake;
    float skid[DRIVE_SKIDS][12];
    int nskid, skid_next;
    float skid_last[2][3];
    int skid_on[2];
} D = {.driving = -1};

static float clampf(float f, float lo, float hi) { return f < lo ? lo : f > hi ? hi : f; }

/* Collider ring for a car: its oriented footprint, roof height on top (you can stand on a roof). */
static void update_ring(Car *c) {
    const ModelHeader *m = &c->v.model->h;
    float yaw = c->v.pose.yaw_deg * RAD, s = sinf(yaw), co = cosf(yaw);
    float lx = -co, lz = -s, fx = s, fz = -co;     /* model +x (left) and +z (forward) in the zone */
    float xs[2] = {m->bmin[0], m->bmax[0]}, zs[2] = {m->bmin[2], m->bmax[2]};
    static const int order[4][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}};
    int k;
    PRing *r = &c->ring;
    r->x0 = r->z0 = 1e9f;
    r->x1 = r->z1 = -1e9f;
    for (k = 0; k < 4; k++) {
        float x = xs[order[k][0]], z = zs[order[k][1]];
        float wx = c->v.pose.pos[0] + lx * x + fx * z, wz = c->v.pose.pos[2] + lz * x + fz * z;
        c->xz[2 * k] = wx;
        c->xz[2 * k + 1] = wz;
        if (wx < r->x0) r->x0 = wx;
        if (wx > r->x1) r->x1 = wx;
        if (wz < r->z0) r->z0 = wz;
        if (wz > r->z1) r->z1 = wz;
    }
    r->xz = c->xz;
    r->n = 4;
    r->has_top = 1;
    r->top = c->v.pose.pos[1] + m->bmax[1] * 0.92f;
}

static int load_model(const char *rel, const char *(*path)(const char *)) {
    int i;
    const char *err = NULL;
    for (i = 0; i < D.nmodels; i++)
        if (!strcmp(D.model_path[i], rel)) return i;
    if (D.nmodels >= DRIVE_MODELS) return -1;
    if (model_load(&D.models[D.nmodels], path(rel), &err)) {
        plat_log("drive: %s: %s", rel, err ? err : "load failed");
        return -1;
    }
    snprintf(D.model_path[D.nmodels], sizeof(D.model_path[0]), "%s", rel);
    return D.nmodels++;
}

int drive_begin(const VehiclePlacement *p, int n, const char *(*path)(const char *rel), const PEnv *env) {
    int i;
    drive_end();
    if (vprofile_load(&D.profiles, path("models/vehicles.json")) < 0)
        plat_log("drive: no models/vehicles.json, default handling");
    for (i = 0; i < n && D.n < DRIVE_MAX; i++) {
        char rel[96];
        int mi;
        VehiclePose pose;
        Car *c = &D.car[D.n];
        if (model_relpath(&p[i], rel, sizeof(rel)) || (mi = load_model(rel, path)) < 0) continue;
        memset(&pose, 0, sizeof(pose));
        pose.pos[0] = p[i].x;
        pose.pos[2] = p[i].z;
        pose.pos[1] = env && env->ground ? env->ground(env->u, p[i].x, p[i].z) : 0;
        pose.yaw_deg = p[i].yaw_deg;
        memset(c, 0, sizeof(*c));
        vehicle_init(&c->v, &D.models[mi], &pose, env);
        vehicle_set_profile(&c->v, vprofile_find(&D.profiles, p[i].model));
        c->model = mi;
        update_ring(c);
        D.n++;
        plat_log("drive: %s at %.1f,%.1f yaw %.0f", rel, p[i].x, p[i].z, p[i].yaw_deg);
    }
    return D.n;
}

void drive_stop_sound(void) {
    snd_stop(D.engine);
    snd_stop(D.screech);
    D.engine = D.screech = SFX_INVALID_HANDLE;
}

int drive_skids(const float (**quads)[12], int *first) {
    *quads = (const float (*)[12])D.skid;
    *first = D.nskid < DRIVE_SKIDS ? 0 : D.skid_next;
    return D.nskid;
}

/* Lay rubber behind the rear wheels while sliding: a quad per ~0.35 m of travel per wheel. */
static void skid_marks(const Vehicle *v, float slide) {
    int w;
    for (w = 0; w < 2; w++) {
        const VehicleWheel *wh = &v->wheels[MODEL_RL + w];
        float radius = v->model->h.wheels[MODEL_RL + w].radius;
        float p[3] = {wh->centre[0] - radius * wh->normal[0],
                      wh->centre[1] - radius * wh->normal[1] + 0.03f,
                      wh->centre[2] - radius * wh->normal[2]};
        float dx, dz, l, nx, nz, *q;
        if (slide < 0.3f) { D.skid_on[w] = 0; continue; }
        if (!D.skid_on[w]) { memcpy(D.skid_last[w], p, sizeof(p)); D.skid_on[w] = 1; continue; }
        dx = p[0] - D.skid_last[w][0];
        dz = p[2] - D.skid_last[w][2];
        l = sqrtf(dx * dx + dz * dz);
        if (l < 0.35f) continue;
        if (l > 3.0f) { memcpy(D.skid_last[w], p, sizeof(p)); continue; }   /* teleport / crash jump */
        nx = -dz / l * 0.11f;
        nz = dx / l * 0.11f;
        q = D.skid[D.skid_next];
        q[0] = D.skid_last[w][0] - nx; q[1] = D.skid_last[w][1]; q[2] = D.skid_last[w][2] - nz;
        q[3] = D.skid_last[w][0] + nx; q[4] = D.skid_last[w][1]; q[5] = D.skid_last[w][2] + nz;
        q[6] = p[0] + nx; q[7] = p[1]; q[8] = p[2] + nz;
        q[9] = p[0] - nx; q[10] = p[1]; q[11] = p[2] - nz;
        D.skid_next = (D.skid_next + 1) % DRIVE_SKIDS;
        if (D.nskid < DRIVE_SKIDS) D.nskid++;
        memcpy(D.skid_last[w], p, sizeof(p));
    }
}

void drive_end(void) {
    int i;
    drive_stop_sound();
    for (i = 0; i < D.nmodels; i++) model_close(&D.models[i]);
    D.nmodels = D.n = 0;
    D.nskid = D.skid_next = 0;
    D.skid_on[0] = D.skid_on[1] = 0;
    D.driving = -1;
    D.impact_shake = D.shake_t = 0;
    D.steer = 0;
}

int drive_count(void) { return D.n; }
const Vehicle *drive_car(int i) { return i >= 0 && i < D.n ? &D.car[i].v : NULL; }
int drive_driving(void) { return D.driving; }

int drive_add_rings(const PRing **rings, int n, int max, float x, float z, float r) {
    int i;
    for (i = 0; i < D.n && n < max; i++) {
        const PRing *g = &D.car[i].ring;
        if (i == D.driving) continue;
        if (g->x1 < x - r || g->x0 > x + r || g->z1 < z - r || g->z0 > z + r) continue;
        rings[n++] = g;
    }
    return n;
}

int drive_nearest(float x, float y, float z) {
    int i, best = -1;
    float bd = DRIVE_REACH;
    if (D.driving >= 0) return -1;
    for (i = 0; i < D.n; i++) {
        const Car *c = &D.car[i];
        float d = phys_in_ring(&c->ring, x, z) ? 0 : phys_ring_dist(&c->ring, x, z);
        if (d <= bd && fabsf(y - c->v.pose.pos[1]) < 2.5f) { bd = d; best = i; }
    }
    return best;
}

static SfxId engine_sfx(const VehicleProfile *p) {
    return p->sound == VSOUND_V8 ? SFX_ENGINE_V8 : p->sound == VSOUND_ELECTRIC ? SFX_ENGINE_ELECTRIC : SFX_ENGINE_DIESEL;
}

int drive_get_in(int i) {
    if (i < 0 || i >= D.n || D.driving >= 0) return -1;
    D.driving = i;
    D.steer = 0;
    D.car[i].v.accumulator = 0;
    return 0;
}

int drive_get_out(const PEnv *env, float feet[3]) {
    Car *c;
    if (D.driving < 0) return -1;
    c = &D.car[D.driving];
    if (vehicle_speed(&c->v) > DRIVE_EXIT_SPEED) return -1;
    if (!vehicle_exit_point(&c->v, env, feet)) return -2;
    c->v.vx = c->v.vz = 0;
    c->v.yaw_rate = 0;
    c->v.gear = 0;
    update_ring(c);
    D.driving = -1;
    D.impact_shake = D.shake_t = 0;
    drive_stop_sound();
    return 0;
}

void drive_input(const Input *in, float dt, VehicleInput *out) {
    float want = clampf(in->ax, -1, 1), rate;
    memset(out, 0, sizeof(*out));
    if (in->held & BTN_LEFT) want = -1;
    if (in->held & BTN_RIGHT) want = 1;
    /* steering wheel: quick to turn, quicker to centre, never a step */
    rate = (fabsf(want) < fabsf(D.steer) || want * D.steer < 0) ? 7.0f : (in->held & BTN_CIRCLE) ? 10.0f : 3.5f;
    if (fabsf(want - D.steer) <= rate * dt) D.steer = want;
    else D.steer += want > D.steer ? rate * dt : -rate * dt;
    out->steer = D.steer;
    out->throttle = (in->held & (BTN_CROSS | BTN_R)) ? 1.0f : in->ay < -0.5f ? clampf((-in->ay - 0.5f) * 2.2f, 0, 1) : 0;
    out->brake = (in->held & (BTN_SQUARE | BTN_L)) ? 1.0f : in->ay > 0.5f ? clampf((in->ay - 0.5f) * 2.2f, 0, 1) : 0;
    out->handbrake = (in->held & BTN_CIRCLE) != 0;
}

void drive_update(const Input *in, float dt, const PEnv *env, int quiet) {
    Car *c;
    VehicleInput vi;
    const VehicleProfile *p;
    float param;
    if (D.driving < 0) return;
    c = &D.car[D.driving];
    p = c->v.profile ? c->v.profile : vprofile_default();
    if (quiet) memset(&vi, 0, sizeof(vi)), vi.brake = vehicle_speed(&c->v) > 0.5f ? 0.3f : 0;
    else drive_input(in, dt, &vi);
    vehicle_step(&c->v, dt, &vi, env);
    update_ring(c);
    if (c->v.impact > 2.0f) {
        D.impact_shake = clampf(c->v.impact / 12.0f, 0.2f, 1.0f);
        snd_play(SFX_LANDING, clampf(c->v.impact / 10.0f, 0.3f, 1.0f), 0, 0);
        plat_log("drive: impact %.1f m/s at %.1f,%.1f", c->v.impact, c->v.pose.pos[0], c->v.pose.pos[2]);
    }
    /* engine loop: rpm through the rev range (electric: motor speed); revs flare with throttle */
    if (p->electric) param = clampf(vehicle_speed(&c->v) / (p->top_speed * 0.7f), 0, 1) * 0.85f + c->v.throttle_out * 0.15f;
    else param = clampf((c->v.rpm - p->idle_rpm) / (p->redline_rpm - p->idle_rpm), 0, 1) * 0.9f + c->v.throttle_out * 0.1f;
    {   /* tyres: handbrake slides, drifts and burnouts screech and leave marks */
        float sp = vehicle_speed(&c->v), slide = c->v.drift;
        if (c->v.hb > 0 && sp > 4.0f) slide = fmaxf(slide, c->v.hb * clampf(sp / 14.0f, 0, 1) * 0.8f);
        slide = fmaxf(slide, c->v.spin * 0.8f);
        if (sp < 1.5f) slide = 0;
        skid_marks(&c->v, slide);
        if (quiet || slide < 0.08f) {
            snd_stop(D.screech);
            D.screech = SFX_INVALID_HANDLE;
        } else if (D.screech == SFX_INVALID_HANDLE) {
            if (slide > 0.15f) D.screech = snd_play(SFX_TYRE_SCREECH, 0.75f, 0, clampf(slide, 0, 1));
        } else snd_loop_param(D.screech, clampf(slide, 0, 1));
    }
    if (quiet) drive_stop_sound();
    else if (D.engine == SFX_INVALID_HANDLE) {
        float vol = p->electric ? p->max_vol : 0.5f * (p->idle_vol + p->max_vol);
        D.engine = snd_play(engine_sfx(p), clampf(vol, 0.05f, 1.0f), 0, param);
    } else snd_loop_param(D.engine, param);
}

int drive_camera(float dt, DriveCam *cam) {
    const Car *c;
    const VehicleProfile *p;
    const ModelHeader *m;
    float speed, frac, len, kmh, shake;
    if (D.driving < 0) return 0;
    c = &D.car[D.driving];
    p = c->v.profile ? c->v.profile : vprofile_default();
    m = &c->v.model->h;
    speed = vehicle_speed(&c->v);
    kmh = speed * 3.6f;
    frac = clampf(speed / fmaxf(p->top_speed * 0.42f, 10.0f), 0, 1);
    len = m->bmax[2] - m->bmin[2];
    cam->at[0] = c->v.pose.pos[0];
    cam->at[1] = c->v.pose.pos[1] + m->bmax[1] * 0.85f;
    cam->at[2] = c->v.pose.pos[2];
    cam->yaw = c->v.pose.yaw_deg;
    if (speed > 4.0f) {   /* follow the direction of travel more than the nose: a drift shows sideways */
        float vel_yaw = atan2f(c->v.vx, -c->v.vz) / RAD, d = fmodf(vel_yaw - cam->yaw + 540.0f, 360.0f) - 180.0f;
        if (vehicle_speed(&c->v) > 0 && fabsf(d) < 120.0f) cam->yaw += d * 0.6f * clampf((speed - 4.0f) / 6.0f, 0, 1);
    }
    cam->speed = speed;
    cam->dist = len * 0.9f + 1.4f + fminf(speed * 0.03f, 1.2f);
    cam->fov = 62.0f + p->fov_kick * frac * frac +
               p->launch_kick * clampf(c->v.accel_long / 6.0f, 0, 1) * 6.0f;
    /* shake: engine/road buzz at high speed (by profile) plus a jolt after impacts */
    D.shake_t += dt;
    D.impact_shake *= expf(-4.0f * dt);
    shake = p->shake * clampf((kmh - 80.0f) / 140.0f, 0, 1) * 0.07f + D.impact_shake * 0.25f;
    cam->shake[0] = shake * sinf(D.shake_t * 37.0f) * cosf(D.shake_t * 13.0f);
    cam->shake[1] = shake * sinf(D.shake_t * 41.0f + 1.3f);
    cam->shake[2] = shake * cosf(D.shake_t * 29.0f + 0.7f);
    return 1;
}
