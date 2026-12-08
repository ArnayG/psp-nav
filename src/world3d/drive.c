/* Drivable cars: session state, colliders, get in / out, input, engine sound, chase camera data.
 * Drawing and the HUD are in drive_draw.c. See drive.h. */
#include "drive.h"
#include "avatar.h"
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
    uint32_t door_abgr;     /* body paint around the driver door (sampled from the near mesh) */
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

/* Boarding sequence (one at a time). Times in seconds from the start; see drive.h. */
static struct {
    int kind, car, ctrl;                /* kind: BOARD_IN / BOARD_OUT while the door animates; ctrl: holding the controls */
    float t, tw, total, ctrl_end;
    float path[4][3];                   /* walk to the door (world), npath points */
    int npath;
    float plen;
    float spot[3], seat[3], out[3];     /* door spot, seated avatar origin, stand-up spot (world) */
    float spot_yaw, seat_yaw, out_yaw;
    int opened, shut;                   /* door sounds played */
} B;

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

static void door_geom_m(const ModelHeader *m, float *hx, float *hz, float *len, float *side, float *nose);

/* The most common colour on the body's driver-side panel below the window line: the door slab's paint. */
static uint32_t door_paint(const Vehicle *v) {
    const ModelHeader *m = &v->model->h;
    const ModelMesh *b = &v->model->meshes[0][0];
    uint32_t col[24];
    int cnt[24], nc = 0, best = -1, k;
    unsigned i;
    float hx, hz, len, side, nose, z0, z1;
    door_geom_m(m, &hx, &hz, &len, &side, &nose);
    z0 = fminf(hz, hz - nose * len);
    z1 = fmaxf(hz, hz - nose * len);
    for (i = 0; i < b->count; i++) {
        const Vertex *p = &b->vertices[i];
        if (fabsf(p->x - hx) > 0.16f || p->y < m->bmax[1] * 0.22f || p->y > m->bmax[1] * 0.55f || p->z < z0 || p->z > z1) continue;
        for (k = 0; k < nc && col[k] != p->abgr; k++) {}
        if (k == nc) { if (nc == 24) continue; col[nc] = p->abgr; cnt[nc++] = 0; }
        cnt[k]++;
    }
    for (k = 0; k < nc; k++) if (best < 0 || cnt[k] > cnt[best]) best = k;
    return best >= 0 ? col[best] | 0xff000000u : 0xff9a9590u;
}

uint32_t drive_door_paint(int i) { return i >= 0 && i < D.n ? D.car[i].door_abgr : 0xff9a9590u; }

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
        c->door_abgr = door_paint(&c->v);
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
    memset(&B, 0, sizeof(B));
}

int drive_count(void) { return D.n; }
const Vehicle *drive_car(int i) { return i >= 0 && i < D.n ? &D.car[i].v : NULL; }
int drive_driving(void) { return D.driving; }

int drive_add_rings(const PRing **rings, int n, int max, float x, float z, float r) {
    int i;
    for (i = 0; i < D.n && n < max; i++) {
        const PRing *g = &D.car[i].ring;
        if (i == D.driving || (B.ctrl && i == B.car)) continue;   /* the car being boarded: the camera may pass */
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
    memset(&B, 0, sizeof(B));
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

/* ---------------------------------------------------------------- boarding */

static float smooth01(float x) { x = clampf(x, 0, 1); return x * x * (3 - 2 * x); }
static float wrap180(float a) { return fmodf(a + 540.0f, 360.0f) - 180.0f; }
static float yaw_to(const float a[3], const float b[3]) { return atan2f(b[0] - a[0], -(b[2] - a[2])) / RAD; }
static void lerp3(float *o, const float *a, const float *b, float k) {
    int i;
    for (i = 0; i < 3; i++) o[i] = a[i] + (b[i] - a[i]) * k;
}
static void to_world(const Vehicle *v, float x, float y, float z, float out[3]) {
    float m[16];
    int i;
    vehicle_body_matrix(v, m);
    for (i = 0; i < 3; i++) out[i] = m[12 + i] + m[i] * x + m[4 + i] * y + m[8 + i] * z;
}
static void to_model(const Vehicle *v, const float w[3], float *x, float *z) {
    float yaw = v->pose.yaw_deg * RAD, s = sinf(yaw), c = cosf(yaw);
    float dx = w[0] - v->pose.pos[0], dz = w[2] - v->pose.pos[2];
    *x = -c * dx - s * dz;     /* model +x = (-c, -s), +z = (s, -c) (vehicle.c heading) */
    *z = s * dx - c * dz;
}

void drive_door_geom(const Vehicle *v, float *hx, float *hz, float *len, float *side, float *nose) {
    door_geom_m(&v->model->h, hx, hz, len, side, nose);
}
static void door_geom_m(const ModelHeader *m, float *hx, float *hz, float *len, float *side, float *nose) {
    float l = clampf(0.235f * (m->bmax[2] - m->bmin[2]), 0.95f, 1.25f);
    float sd = m->seat[0] >= (m->bmin[0] + m->bmax[0]) * 0.5f ? 1.0f : -1.0f;
    float ns = m->wheels[MODEL_FL].pos[2] >= m->wheels[MODEL_RL].pos[2] ? 1.0f : -1.0f;
    float rear = m->seat[2] - ns * 0.30f;
    *hx = (sd > 0 ? m->bmax[0] : m->bmin[0]) - sd * 0.03f;
    *hz = rear + ns * l;
    *len = l;
    *side = sd;
    *nose = ns;
}

/* Does the xz segment a-b cross the box |x| < hx, |z - cz| < hz (model space)? */
static int seg_hits_box(float ax, float az, float bx, float bz, float hx, float cz, float hz) {
    float t0 = 0, t1 = 1, d[2] = {bx - ax, bz - az}, o[2] = {ax, az - cz}, h[2] = {hx, hz};
    int k;
    for (k = 0; k < 2; k++) {
        if (fabsf(d[k]) < 1e-6f) { if (fabsf(o[k]) >= h[k]) return 0; continue; }
        {
            float u0 = (-h[k] - o[k]) / d[k], u1 = (h[k] - o[k]) / d[k];
            if (u0 > u1) { float t = u0; u0 = u1; u1 = t; }
            if (u0 > t0) t0 = u0;
            if (u1 < t1) t1 = u1;
            if (t0 > t1) return 0;
        }
    }
    return 1;
}

static float path_len(void) {
    float l = 0;
    int i;
    for (i = 1; i < B.npath; i++) {
        float dx = B.path[i][0] - B.path[i - 1][0], dz = B.path[i][2] - B.path[i - 1][2];
        l += sqrtf(dx * dx + dz * dz);
    }
    return l;
}

/* Seated avatar origin: hips on the seat point, sunk lower if the (big) head would show through the roof. */
static float seat_origin_y(const ModelHeader *m) {
    return fminf(m->seat[1] - AV_SIT_HIP, m->bmax[1] - 0.20f - AV_SIT_TOP);
}

int drive_board_in(int i, const float feet[3]) {
    const Vehicle *v;
    const ModelHeader *m;
    float hx, hz, len, side, nose, sx, sz, px, pz, ex, cz, ez;
    if (i < 0 || i >= D.n || D.driving >= 0 || B.kind) return -1;
    v = &D.car[i].v;
    m = &v->model->h;
    drive_door_geom(v, &hx, &hz, &len, &side, &nose);
    memset(&B, 0, sizeof(B));
    B.kind = BOARD_IN;
    B.ctrl = 1;
    B.car = i;
    /* door spot: just outside the door, at the handle (behind the swing) */
    sx = hx + side * 0.45f;
    sz = m->seat[2] - nose * 0.22f;
    to_world(v, sx, 0, sz, B.spot);
    B.spot[1] = feet[1];
    to_world(v, m->seat[0], seat_origin_y(m), m->seat[2], B.seat);
    B.seat_yaw = v->pose.yaw_deg + (nose < 0 ? 180.0f : 0);
    /* walk there, around the nose or tail if the car is in the way */
    memcpy(B.path[0], feet, sizeof(float) * 3);
    B.npath = 1;
    to_model(v, feet, &px, &pz);
    ex = fmaxf(fabsf(m->bmin[0]), fabsf(m->bmax[0])) + 0.4f;
    cz = (m->bmin[2] + m->bmax[2]) * 0.5f;
    ez = (m->bmax[2] - m->bmin[2]) * 0.5f + 0.4f;
    if (seg_hits_box(px, pz, sx, sz, ex - 0.15f, cz, ez - 0.15f)) {
        float zc = pz >= cz ? cz + ez : cz - ez;
        if (px * side < 0) {   /* far side: the corner on this side first */
            to_world(v, -side * ex, 0, zc, B.path[B.npath]);
            B.path[B.npath++][1] = feet[1];
        }
        to_world(v, side * ex, 0, zc, B.path[B.npath]);
        B.path[B.npath++][1] = feet[1];
    }
    memcpy(B.path[B.npath++], B.spot, sizeof(B.spot));
    B.plen = path_len();
    B.tw = B.plen < 0.08f ? 0 : clampf(B.plen / BOARD_WALK_SPEED, 0.15f, BOARD_WALK_MAX);
    B.spot_yaw = yaw_to(B.spot, B.seat);
    B.total = B.ctrl_end = B.tw + 0.80f;
    plat_log("drive: board in car %d (walk %.1f m, %.2f s)", i, B.plen, B.total);
    return 0;
}

int drive_board_out(const PEnv *env, float feet[3]) {
    int i = D.driving, r;
    const Vehicle *v;
    const ModelHeader *m;
    float hx, hz, len, side, nose;
    if (i < 0 || B.kind) return -1;
    r = drive_get_out(env, feet);
    if (r) return r;
    v = &D.car[i].v;
    m = &v->model->h;
    drive_door_geom(v, &hx, &hz, &len, &side, &nose);
    memset(&B, 0, sizeof(B));
    B.kind = BOARD_OUT;
    B.ctrl = 1;
    B.car = i;
    to_world(v, m->seat[0], seat_origin_y(m), m->seat[2], B.seat);
    memcpy(B.out, feet, sizeof(B.out));
    B.seat_yaw = v->pose.yaw_deg + (nose < 0 ? 180.0f : 0);
    /* stand facing out from the door, turned a little toward the nose */
    B.out_yaw = B.seat_yaw + wrap180(yaw_to(B.seat, B.out) - B.seat_yaw) * 0.55f;
    B.ctrl_end = 0.54f;
    B.total = 0.86f;
    plat_log("drive: board out of car %d", i);
    return 0;
}

/* Door opening for the current sequence time. */
static float door_at(float t) {
    float o0, c0;
    if (B.kind == BOARD_IN) o0 = B.tw, c0 = B.tw + 0.50f;
    else o0 = 0, c0 = 0.56f;
    if (t < o0) return 0;
    if (t < c0) { float k = clampf((t - o0) / 0.25f, 0, 1); return 1 - (1 - k) * (1 - k) * (1 - k); }   /* ease-out swing */
    { float k = clampf((t - c0) / 0.28f, 0, 1); return 1 - k * k; }                                       /* pulled shut */
}

int drive_board_update(float dt, int skip) {
    if (!B.kind) return BOARD_NONE;
    if (skip) B.t = B.ctrl ? fmaxf(B.t, B.ctrl_end) : B.total;
    else B.t += clampf(dt, 0, 0.1f);
    if (!B.opened && door_at(B.t) > 0.05f && B.t < B.total) {
        B.opened = 1;
        snd_play(SFX_UI_CLICK, 0.55f, 0, 0);        /* door latch */
    }
    if (B.opened && !B.shut && B.t >= B.total - 0.02f) {
        B.shut = 1;
        snd_play(SFX_LANDING, 0.45f, 0, 0);          /* door thunk */
    }
    if (B.ctrl && B.t >= B.ctrl_end) {
        B.ctrl = 0;
        if (B.kind == BOARD_IN) {
            int car = B.car;
            B.kind = BOARD_NONE;
            drive_get_in(car);                       /* clears B */
            return BOARD_NONE;
        }
    }
    if (B.t >= B.total) {
        if (B.opened && !B.shut) snd_play(SFX_LANDING, 0.45f, 0, 0);
        memset(&B, 0, sizeof(B));
        return BOARD_NONE;
    }
    return B.ctrl ? B.kind : BOARD_NONE;
}

int drive_board_kind(void) { return B.ctrl ? B.kind : BOARD_NONE; }

float drive_door_open(int i) { return B.kind && i == B.car ? door_at(B.t) : 0; }

int drive_board_pose(BoardPose *p) {
    float t = B.t;
    if (!B.kind) return 0;   /* after the controls return (out), this is the final standing pose */
    memset(p, 0, sizeof(*p));
    if (B.kind == BOARD_IN) {
        if (t < B.tw) {   /* walk along the path */
            float want = B.plen * clampf(t / B.tw, 0, 1), acc = 0;
            int i;
            memcpy(p->feet, B.path[B.npath - 1], sizeof(p->feet));
            p->yaw = B.spot_yaw;
            for (i = 1; i < B.npath; i++) {
                float dx = B.path[i][0] - B.path[i - 1][0], dz = B.path[i][2] - B.path[i - 1][2];
                float l = sqrtf(dx * dx + dz * dz);
                if (acc + l >= want && l > 1e-4f) {
                    lerp3(p->feet, B.path[i - 1], B.path[i], (want - acc) / l);
                    p->yaw = atan2f(dx, -dz) / RAD;
                    break;
                }
                acc += l;
            }
            p->walk = B.plen / B.tw;
            /* turn toward the car over the last stretch */
            if (t > B.tw - 0.12f) p->yaw += wrap180(B.spot_yaw - p->yaw) * clampf((t - (B.tw - 0.12f)) / 0.12f, 0, 1);
        } else {
            float k = smooth01((t - B.tw - 0.12f) / 0.42f);
            lerp3(p->feet, B.spot, B.seat, k);
            p->feet[1] = B.spot[1] + (B.seat[1] - B.spot[1]) * smooth01((t - B.tw - 0.18f) / 0.36f);
            p->yaw = B.spot_yaw + wrap180(B.seat_yaw - B.spot_yaw) * smooth01((t - B.tw - 0.08f) / 0.38f);
            p->sit = smooth01((t - B.tw - 0.12f) / 0.40f);
        }
    } else {
        float k = smooth01((t - 0.10f) / 0.42f);
        lerp3(p->feet, B.seat, B.out, k);
        p->feet[1] = B.seat[1] + (B.out[1] - B.seat[1]) * smooth01((t - 0.06f) / 0.32f);
        p->yaw = B.seat_yaw + wrap180(B.out_yaw - B.seat_yaw) * smooth01((t - 0.08f) / 0.40f);
        p->sit = 1 - smooth01((t - 0.10f) / 0.40f);
    }
    return 1;
}

/* Drove into deep water: the car stops dead where it is (it rides the terrain, so it never sinks) and the
 * driver is out at once, without the speed or door-room checks (world.c puts them in the water). */
int drive_water_stop(void) {
    Car *c;
    if (D.driving < 0) return -1;
    c = &D.car[D.driving];
    c->v.vx = c->v.vz = 0;
    c->v.yaw_rate = 0;
    c->v.gear = 0;
    update_ring(c);
    D.driving = -1;
    D.impact_shake = D.shake_t = 0;
    drive_stop_sound();
    return 0;
}
