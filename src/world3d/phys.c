/* Free-roam player physics (see phys.h). Fixed timestep: callers step with PHYS_DT. */
#include "phys.h"
#include <math.h>
#include <string.h>

#define DEG2RAD 0.01745329252f
#define HAND_Y 1.8f           /* rope attaches this far above the feet */
#define SNAP_DOWN PHYS_STEP   /* stay glued to the floor over drops up to a step (slopes, stairs); bigger
                               * ledges are a short fall, not a one-frame teleport down */
#define COLLIDE_PASSES 4      /* wall resolution passes (stops early): corners between two buildings converge */
#define MAX_MOVE 0.25f        /* horizontal sub-step length: well under PHYS_RADIUS, so no tunnelling */
#define MAX_FALL 45.0f
#define WALK_GRADE 0.8391f     /* tan(40 degrees) */
#define AUTO_REEL_T 1.0f      /* s: right after firing, the line shortens to rope_target in about this time */
#define REEL_MAX 16.0f        /* m/s: ...but never faster than this (a 70 m line used to reel at 60 m/s) */
#define ROPE_CORR 0.3f        /* m: largest rope-constraint position correction per step */
#define MAX_SPEED 40.0f       /* m/s: hard cap on the player's speed outside a zip (swings, falls) */

void phys_defaults(Tunables *t) {
    t->walk_speed = 1.6f;
    t->sprint_speed = 5.5f;
    t->swim_speed = 1.2f;
    t->swim_sprint = 2.0f;
    t->bike_speed = 9.0f;
    t->bike_sprint = 13.0f;
    t->bike_accel = 4.0f;
    t->bike_brake = 8.0f;
    t->gravity = 14.0f;
    t->jump_speed = 5.5f;
    t->grapple_range = 70.0f;
    t->reel_speed = 6.0f;
    t->swing_force = 7.0f;
    t->zip_speed = 24.0f;
    t->air_control = 3.0f;
}

void phys_reset(Player *p, float x, float y, float z, float yaw) {
    int gear = p->gear;
    memset(p, 0, sizeof(*p));
    p->gear = gear;
    p->pos[0] = x; p->pos[1] = y; p->pos[2] = z;
    p->yaw = yaw;
    p->floor_y = y;
    p->on_ground = 1;
}

void phys_set_gear(Player *p, int gear) {
    float sp = sqrtf(p->vel[0] * p->vel[0] + p->vel[2] * p->vel[2]);
    p->gear = gear;
    p->attached = p->zipping = 0;
    p->rope_tension = 0;
    p->bike_v = gear == GEAR_BIKE ? sp : 0;
    p->lean = 0;
}

int phys_in_ring(const PRing *r, float x, float z) {
    const float *p = r->xz;
    int k, n = r->n, in = 0;
    if (x < r->x0 || x > r->x1 || z < r->z0 || z > r->z1) return 0;
    for (k = 0; k < n; k++) {
        int j = k + 1 == n ? 0 : k + 1;
        float ax = p[2 * k], az = p[2 * k + 1], bx = p[2 * j], bz = p[2 * j + 1];
        if (((az > z) != (bz > z)) && (x < (bx - ax) * (z - az) / (bz - az) + ax)) in = !in;
    }
    return in;
}

static float ground(const PEnv *e, float x, float z) { return e->ground ? e->ground(e->u, x, z) : 0.0f; }

static float ring_dist_sq(const PRing *r, float x, float z) {
    const float *p = r->xz;
    float bd = 1e30f;
    int k, n = r->n;
    for (k = 0; k < n; k++) {
        int j = k + 1 == n ? 0 : k + 1;
        float ax = p[2 * k], az = p[2 * k + 1], ex = p[2 * j] - ax, ez = p[2 * j + 1] - az;
        float l2 = ex * ex + ez * ez, t = l2 > 1e-8f ? ((x - ax) * ex + (z - az) * ez) / l2 : 0, qx, qz, d2;
        t = t < 0 ? 0 : t > 1 ? 1 : t;
        qx = ax + ex * t - x; qz = az + ez * t - z;
        d2 = qx * qx + qz * qz;
        if (d2 < bd) bd = d2;
    }
    return bd;
}

float phys_ring_dist(const PRing *r, float x, float z) { return sqrtf(ring_dist_sq(r, x, z)); }

float phys_mesh_height(const short *dm, int nx, int nz, float x0, float z0, float cell, int step, float x, float z) {
    int mnx, mnz, i, j;
    float mc, fx, fz, u, v, ha, hb, hc, hd;
    if (!dm || nx < 1 || nz < 1 || !(cell > 0)) return 0;
    if (step < 1) step = 1;
    mnx = (nx - 1) / step + 1; mnz = (nz - 1) / step + 1;
    if (mnx < 2 || mnz < 2) return dm[0] * 0.1f;
    mc = cell * step;
    fx = (x - x0) / mc; fz = (z - z0) / mc;
    if (!(fx > 0)) fx = 0;                       /* also NaN */
    if (!(fz > 0)) fz = 0;
    if (fx > mnx - 1.0001f) fx = mnx - 1.0001f;
    if (fz > mnz - 1.0001f) fz = mnz - 1.0001f;
    i = (int)fx; j = (int)fz; u = fx - i; v = fz - j;
#define MH(a, b) (dm[(size_t)((b) * step) * nx + (size_t)((a) * step)] * 0.1f)
    ha = MH(i, j); hb = MH(i + 1, j); hc = MH(i + 1, j + 1); hd = MH(i, j + 1);
#undef MH
    return u >= v ? ha + (hb - ha) * u + (hc - hb) * v : ha + (hc - hd) * u + (hd - ha) * v;
}

static PRoofHit floor_sample(const PEnv *e, float x, float z, float y, float facet_step, int *on_roof) {
    PRoofHit hit = {ground(e, x, z), 0, 0};
    float max_y = y + PHYS_STEP;
    int i, roof = 0;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        if (r->has_top != RING_TOP_FLAT || r->top <= hit.y || r->top > max_y) continue;
        if (x < r->x0 - PHYS_FOOT || x > r->x1 + PHYS_FOOT || z < r->z0 - PHYS_FOOT || z > r->z1 + PHYS_FOOT) continue;
        if (phys_in_ring(r, x, z) || phys_ring_dist(r, x, z) < PHYS_FOOT) { hit.y = r->top; roof = 1; }
    }
    if (e->roof && e->roof(e->u, x, z, y + facet_step, &hit)) roof = 1;
    if (on_roof) *on_roof = roof;
    return hit;
}

float phys_floor(const PEnv *e, float x, float z, float y, int *on_roof) {
    return floor_sample(e, x, z, y, PHYS_STEP, on_roof).y;
}

int phys_water(const PEnv *e, float x, float z, PWater *w) {
    return e && e->water && e->water(e->u, x, z, w);
}

/* Water under (x,z) for feet at height y: 1 when wet, with the water-adjusted floor (min(terrain or roof,
 * surface - depth)) and the depth over that floor. A roof above the water (a bridge deck) keeps you dry. */
static int water_at(const PEnv *e, float x, float z, float y, PWater *w, float *floor_out, float *depth_out) {
    int roof = 0;
    float fl = floor_sample(e, x, z, y, PHYS_STEP, &roof).y;
    if (!phys_water(e, x, z, w) || (roof && fl > w->surface - 0.05f)) {
        if (floor_out) *floor_out = fl;
        if (depth_out) *depth_out = 0;
        return 0;
    }
    if (w->surface - w->depth < fl) fl = w->surface - w->depth;
    if (floor_out) *floor_out = fl;
    if (depth_out) *depth_out = w->surface - fl;
    return 1;
}

int phys_swim_exit(const PEnv *e, const Player *p, float out[3]) {
    static const float DIST[2] = {PHYS_RADIUS + 0.35f, PHYS_RADIUS + 0.9f};
    float best = -2, yaw = p->yaw * DEG2RAD, surf = p->water_y;
    int k, d, found = 0;
    PWater here;
    int ladder = phys_water(e, p->pos[0], p->pos[2], &here) && here.ladder_d < 1.4f;
    for (d = 0; d < 2; d++)
        for (k = 0; k < 8; k++) {
            float a = yaw + k * (3.14159265f / 4), x = p->pos[0] + sinf(a) * DIST[d], z = p->pos[2] - cosf(a) * DIST[d];
            float fl, depth, align = cosf(k * (3.14159265f / 4)), nx, nz, cx = x, cz = z;
            PWater w;
            int wet = water_at(e, x, z, surf + SWIM_CLIMB + 0.7f, &w, &fl, &depth);
            if (wet && depth >= WADE_DEPTH) continue;                 /* still water there */
            if (fl > surf + SWIM_CLIMB + (ladder ? 0.7f : 0) || fl < surf - 0.6f) continue;
            if (phys_solid(e, x, fl + 0.5f, z) || phys_collide(e, &cx, &cz, fl, PHYS_RADIUS, &nx, &nz)) continue;
            if (align > best) { best = align; out[0] = x; out[1] = fl; out[2] = z; found = 1; }
        }
    return found;
}

int phys_car_water(const PEnv *e, float x, float z, float yaw_deg, float nose_len, float out[3], PWater *w) {
    float a = yaw_deg * DEG2RAD, fx = sinf(a), fz = -cosf(a), nx = x + fx * nose_len, nz = z + fz * nose_len;
    float ahead = nose_len < 0 ? -1.6f : 1.6f;                  /* the nose may face model -z */
    PWater w2;
    if (!phys_water(e, nx, nz, w) || w->depth < SWIM_DEPTH) return 0;
    out[0] = nx + fx * ahead; out[2] = nz + fz * ahead;        /* a stroke ahead of the bumper */
    if (!phys_water(e, out[0], out[2], &w2) || w2.depth < SWIM_DEPTH) { out[0] = nx; out[2] = nz; w2 = *w; }
    *w = w2;
    out[1] = w2.surface - SWIM_FEET;
    return 1;
}

int phys_solid_big(const PEnv *e, float x, float y, float z, float min_size) {
    int i;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        if (r->has_top && y >= r->top) continue;
        if (r->x1 - r->x0 < min_size && r->z1 - r->z0 < min_size) continue;
        if (phys_in_ring(r, x, z)) return 1;
    }
    return 0;
}

int phys_solid(const PEnv *e, float x, float y, float z) { return phys_solid_big(e, x, y, z, 0); }

static float above_ring(const PRing *r, float y) { return r->has_top && y > r->top ? y - r->top : 0; }

static float solid_dist_sq(const PRing *r, const float p[3], float dy) {
    return dy * dy + (phys_in_ring(r, p[0], p[2]) ? 0 : ring_dist_sq(r, p[0], p[2]));
}

/* Camera queries: a point inside a pitched building (in a facet-topped ring, under its roof) is inside the
 * solid, like a point below a flat ring top. The rings alone stop at the eave. */
static int under_pitched_roof(const PEnv *e, const float p[3]) {
    PRoofHit hit = {p[1], 0, 0};
    int i;
    if (!e->roof) return 0;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        if (r->has_top == RING_TOP_FACETS && p[1] >= r->top && phys_in_ring(r, p[0], p[2]))
            return e->roof(e->u, p[0], p[2], INFINITY, &hit);
    }
    return 0;
}

float phys_clearance(const PEnv *e, const float p[3], float limit) {
    float best = limit * limit;
    int i;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        float dx, dy, dz, d;
        if (r->x0 > p[0] + limit || r->x1 < p[0] - limit ||
            r->z0 > p[2] + limit || r->z1 < p[2] - limit) continue;
        dx = p[0] < r->x0 ? r->x0 - p[0] : p[0] > r->x1 ? p[0] - r->x1 : 0;
        dz = p[2] < r->z0 ? r->z0 - p[2] : p[2] > r->z1 ? p[2] - r->z1 : 0;
        dy = above_ring(r, p[1]);
        if (dx * dx + dy * dy + dz * dz >= best) continue;
        d = solid_dist_sq(r, p, dy);
        if (d < best) best = d;
    }
    if (!e->camera) return sqrtf(best);
    return best > 0 && under_pitched_roof(e, p) ? 0 : e->camera(e->u, p, NULL, sqrtf(best), 0);
}

/* Entry root of |offset + dir * t|^2 = radius^2. Use the product of the roots to avoid
 * subtracting nearly equal numbers at close contacts. The caller checks the feature's extent. */
static float sweep_root(float a, float b, float c, float best) {
    float disc;
    if (a == 0 || b >= 0 || c < 0) return best;
    disc = b * b - a * c;
    if (disc < 0) return best;
    return c / (-b + sqrtf(disc));
}

float phys_sphere_cast(const PEnv *e, const float p[3], const float v[3], float length, float radius) {
    float endx = p[0] + v[0] * length, endz = p[2] + v[2] * length;
    float x0 = fminf(p[0], endx) - radius, x1 = fmaxf(p[0], endx) + radius;
    float z0 = fminf(p[2], endz) - radius, z1 = fmaxf(p[2], endz) + radius;
    float ymin = p[1] + fminf(0, v[1] * length) - radius;
    float ymax = p[1] + fmaxf(0, v[1] * length) + radius;
    float rr = radius * radius, vh = v[0] * v[0] + v[2] * v[2], best = length;
    int i;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        float h = p[1] - r->top;
        int k, roof_reachable;
        if (r->x1 < x0 || r->x0 > x1 || r->z1 < z0 || r->z0 > z1 ||
            (r->has_top && r->top < ymin)) continue;
        if (p[0] >= r->x0 - radius && p[0] <= r->x1 + radius &&
            p[2] >= r->z0 - radius && p[2] <= r->z1 + radius &&
            solid_dist_sq(r, p, above_ring(r, p[1])) < rr) return 0;
        roof_reachable = r->has_top && r->top <= ymax;

        /* The roof interior, offset straight up by the sphere radius. */
        if (roof_reachable && v[1] < 0 && h >= radius) {
            float t = (radius - h) / v[1];
            if (t < best && phys_in_ring(r, p[0] + v[0] * t, p[2] + v[2] * t)) best = t;
        }
        for (k = 0; k < r->n; k++) {
            int j = k + 1 == r->n ? 0 : k + 1;
            float ax = r->xz[2 * k], az = r->xz[2 * k + 1];
            float bx = r->xz[2 * j], bz = r->xz[2 * j + 1];
            float dx, dz, ex, ez, len, u, w, du, dw, t, b, c;
            if ((ax < x0 && bx < x0) || (ax > x1 && bx > x1) ||
                (az < z0 && bz < z0) || (az > z1 && bz > z1)) continue;
            dx = p[0] - ax; dz = p[2] - az;
            b = dx * v[0] + dz * v[2];
            c = dx * dx + dz * dz - rr;

            /* Rounded vertical corner and the sphere at its roof vertex. */
            t = sweep_root(vh, b, c, best);
            if (t < best && (!roof_reachable || h + v[1] * t <= 0)) best = t;
            if (roof_reachable) {
                t = sweep_root(vh + v[1] * v[1], b + h * v[1], c + h * h, best);
                if (t < best) best = t;
            }

            ex = bx - ax; ez = bz - az;
            len = sqrtf(ex * ex + ez * ez);
            if (len < 1e-6f) continue;
            ex /= len; ez /= len;
            u = dx * ex + dz * ez; w = dz * ex - dx * ez;
            du = v[0] * ex + v[2] * ez; dw = v[2] * ex - v[0] * ez;
            /* Offset wall face, in coordinates along and across the edge. */
            if (dw != 0) {
                t = ((dw < 0 ? radius : -radius) - w) / dw;
                if (t >= 0 && t < best && u + du * t >= 0 && u + du * t <= len &&
                    (!roof_reachable || h + v[1] * t <= 0)) best = t;
            }
            /* Rounded horizontal edge where the wall meets the roof. */
            if (roof_reachable) {
                t = sweep_root(dw * dw + v[1] * v[1], w * dw + h * v[1], w * w + h * h - rr, best);
                if (t < best && u + du * t >= 0 && u + du * t <= len) best = t;
            }
        }
    }
    if (!e->camera || best <= 0) return best;
    return under_pitched_roof(e, p) ? 0 : e->camera(e->u, p, v, best, radius);
}

/* Is this ring a wall for feet at height y? Above (or just below) its roof it is not. */
static int is_wall(const PRing *r, float y) { return !r->has_top || y < r->top - PHYS_STEP; }

int phys_collide(const PEnv *e, float *x, float *z, float y, float radius, float *nx, float *nz) {
    int pass, i, k, moved = 0, any = 1;
    float sx = *x, sz = *z;
    for (pass = 0; pass < COLLIDE_PASSES && any; pass++)
        for (any = 0, i = 0; i < e->nrings; i++) {
            const PRing *r = e->rings[i];
            const float *p = r->xz;
            int n = r->n;
            if (!is_wall(r, y)) continue;
            if (*x < r->x0 - radius || *x > r->x1 + radius || *z < r->z0 - radius || *z > r->z1 + radius) continue;
            if (phys_in_ring(r, *x, *z)) {
                /* centre ended up inside: move out through the nearest edge */
                float bd = 1e30f, bqx = *x, bqz = *z;
                for (k = 0; k < n; k++) {
                    int j = k + 1 == n ? 0 : k + 1;
                    float ax = p[2 * k], az = p[2 * k + 1], ex = p[2 * j] - ax, ez = p[2 * j + 1] - az;
                    float l2 = ex * ex + ez * ez, t = l2 > 1e-8f ? ((*x - ax) * ex + (*z - az) * ez) / l2 : 0, qx, qz, d2;
                    t = t < 0 ? 0 : t > 1 ? 1 : t;
                    qx = ax + ex * t; qz = az + ez * t;
                    d2 = (qx - *x) * (qx - *x) + (qz - *z) * (qz - *z);
                    if (d2 < bd) { bd = d2; bqx = qx; bqz = qz; }
                }
                {
                    float d = sqrtf(bd);
                    if (d > 1e-5f) { *x = bqx + (bqx - *x) / d * radius; *z = bqz + (bqz - *z) / d * radius; }
                    moved = any = 1;
                }
                continue;
            }
            for (k = 0; k < n; k++) {
                int j = k + 1 == n ? 0 : k + 1;
                float ax = p[2 * k], az = p[2 * k + 1], ex = p[2 * j] - ax, ez = p[2 * j + 1] - az;
                float l2 = ex * ex + ez * ez, t, qx, qz, ddx, ddz, d2;
                t = l2 > 1e-8f ? ((*x - ax) * ex + (*z - az) * ez) / l2 : 0;
                t = t < 0 ? 0 : t > 1 ? 1 : t;
                qx = ax + ex * t; qz = az + ez * t;
                ddx = *x - qx; ddz = *z - qz;
                d2 = ddx * ddx + ddz * ddz;
                if (d2 < radius * radius) {
                    float d = sqrtf(d2);
                    if (d < 1e-5f) { ddx = -ez; ddz = ex; d = sqrtf(l2) + 1e-6f; }
                    *x = qx + ddx / d * radius;
                    *z = qz + ddz / d * radius;
                    moved = any = 1;
                }
            }
        }
    if (moved) {
        float dx = *x - sx, dz = *z - sz, l = sqrtf(dx * dx + dz * dz);
        if (nx) *nx = l > 1e-6f ? dx / l : 0;
        if (nz) *nz = l > 1e-6f ? dz / l : 0;
    }
    return moved;
}

static float approach(float v, float target, float rate, float dt) { return v + (target - v) * (1.0f - expf(-rate * dt)); }
static float wrap360(float a) { a = fmodf(a, 360.0f); return a < 0 ? a + 360.0f : a; }
static float angdiff(float to, float from) { return fmodf(to - from + 540.0f, 360.0f) - 180.0f; }

/* Turn the facing toward the horizontal velocity. */
static void face_velocity(Player *p, float rate, float dt) {
    float sp2 = p->vel[0] * p->vel[0] + p->vel[2] * p->vel[2];
    if (sp2 > 0.25f) {
        float want = atan2f(p->vel[0], -p->vel[2]) / DEG2RAD;
        p->yaw = wrap360(p->yaw + angdiff(want, p->yaw) * (1.0f - expf(-rate * dt)));
    }
}

static void bike_controls(Player *p, const PInput *in, const Tunables *t, const PEnv *e, float dt) {
    float top = in->sprint ? t->bike_sprint : t->bike_speed, v = p->bike_v, a = p->yaw * DEG2RAD;
    float fx = sinf(a), fz = -cosf(a), rate, lean_t, spd = fabsf(v);
    if (in->ay < -PHYS_BIKE_DEADZONE) {                       /* pedal */
        float thr = -in->ay;
        if (v < 0) v += t->bike_brake * thr * dt;
        else if (v < top) { v += t->bike_accel * thr * (1.0f - 0.5f * v / top) * dt; if (v > top) v = top; }
    } else if (in->ay > PHYS_BIKE_DEADZONE) {                 /* brake, then slowly reverse */
        if (v > 0) { v -= t->bike_brake * in->ay * dt; if (v < 0) v = 0; }
        else { v -= 1.5f * in->ay * dt; if (v < -2.5f) v = -2.5f; }
    } else {                                                 /* coast */
        float drag = 0.5f + 0.008f * v * v;
        if (v > 0) { v -= drag * dt; if (v < 0) v = 0; } else if (v < 0) { v += drag * dt; if (v > 0) v = 0; }
    }
    if (v > top) v -= 2.0f * dt;                             /* sprint released: settle back */
    if (p->swim == SWIM_WADE && p->water_depth > WADE_DEPTH) {   /* wading: the water holds the wheels back */
        float cap = 4.5f - 3.0f * (p->water_depth - WADE_DEPTH) / (SWIM_DEPTH - WADE_DEPTH);
        if (v > cap) { v -= 7.0f * dt; if (v < cap) v = cap; }
        if (v < -cap * 0.5f) v = -cap * 0.5f;
    }
    if (p->on_ground) {                                      /* gentle slope effect */
        float slope;
        if (p->on_roof) {
            PRoofHit hit = floor_sample(e, p->pos[0], p->pos[2], p->pos[1], PHYS_STEP, NULL);
            slope = fx * hit.dx + fz * hit.dz;
        } else {
            slope = (ground(e, p->pos[0] + fx, p->pos[2] + fz) - ground(e, p->pos[0] - fx, p->pos[2] - fz)) * 0.5f;
        }
        if (slope > 0.4f) slope = 0.4f;
        if (slope < -0.4f) slope = -0.4f;
        v -= t->gravity * slope * 0.35f * dt;
    }
    /* steering: the faster you go, the slower you can turn */
    rate = in->ax * 120.0f / (1.0f + 0.12f * spd);
    if (v < -0.1f) rate = -rate;
    if (p->on_ground) p->yaw = wrap360(p->yaw + rate * dt);
    lean_t = in->ax * (spd > 5 ? 1.0f : spd / 5.0f) * 22.0f;
    p->lean = approach(p->lean, lean_t, 6.0f, dt);
    p->bike_v = v;
    if (p->on_ground) {
        a = p->yaw * DEG2RAD;
        p->vel[0] = sinf(a) * v;
        p->vel[2] = -cosf(a) * v;
    }
}

/* Tyres on the ground: the floor under each wheel contact (terrain or roof) gives the frame's pitch and
 * the origin height, so on a slope neither wheel sinks in nor floats. A wheel over a ledge (floor more
 * than a step below) is treated as level with the other. In the air the bike levels out. */
static void bike_ground_pose(Player *p, const PEnv *e, float dt) {
    float a = p->yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a), want = 0, y = p->pos[1];
    if (p->on_ground) {
        float drop_f = PHYS_STEP, drop_r = PHYS_STEP, tilt = 30, gf, gr;
        if (p->on_roof && e->roof) {
            /* A tyre can be farther uphill than a regular step even on a walkable facet. */
            drop_f = fmaxf(drop_f, BIKE_FRONT * WALK_GRADE);
            drop_r = fmaxf(drop_r, BIKE_REAR * WALK_GRADE);
            tilt = 40;
        }
        gf = floor_sample(e, p->pos[0] + fx * BIKE_FRONT, p->pos[2] + fz * BIKE_FRONT, y, drop_f, NULL).y;
        gr = floor_sample(e, p->pos[0] - fx * BIKE_REAR, p->pos[2] - fz * BIKE_REAR, y, drop_r, NULL).y;
        if (gf < y - drop_f) gf = y;
        if (gr < y - drop_r) gr = y;
        want = atan2f(gf - gr, BIKE_FRONT + BIKE_REAR) / DEG2RAD;
        if (want > tilt) want = tilt;
        if (want < -tilt) want = -tilt;
        p->pitch = approach(p->pitch, want, 25.0f, dt);
        {   /* origin height on the line through both contacts; never below the floor at the origin */
            float line = gr + (gf - gr) * BIKE_REAR / (BIKE_FRONT + BIKE_REAR);
            p->ride_y = line > y ? line : y;
        }
    } else {
        p->pitch = approach(p->pitch, 0, 3.0f, dt);
        p->ride_y = y;
    }
}

/* The bike is 1.8 m long but the body circle sits at its middle: also keep a circle round each wheel
 * out of walls (moving the whole bike), so the front wheel can't poke into a car or a wall. */
static int bike_wheels_collide(Player *p, const PEnv *e, float y, float *nx, float *nz) {
    float a = p->yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a), sx = 0, sz = 0;
    static const float OFF[2] = {BIKE_FRONT + 0.05f, -(BIKE_REAR + 0.05f)};
    int k, hit = 0;
    for (k = 0; k < 2; k++) {
        float wx = p->pos[0] + fx * OFF[k], wz = p->pos[2] + fz * OFF[k], ox = wx, oz = wz;
        if (phys_collide(e, &wx, &wz, y, BIKE_WHEEL_R, NULL, NULL)) {
            p->pos[0] += wx - ox; p->pos[2] += wz - oz;
            sx += wx - ox; sz += wz - oz;
            hit = 1;
        }
    }
    if (hit) {
        float l = sqrtf(sx * sx + sz * sz);
        if (l > 1e-6f) { *nx = sx / l; *nz = sz / l; }
    }
    return hit;
}

/* Dive profile: how far below the surface the swimmer's body is t seconds into a dive (0 when done). */
#define DIVE_LEN 2.2f
#define SWIM_BODY 0.4f      /* the swimmer's waterline point stays this far above the bottom */
static float dive_depth(float t) {
    if (t <= 0 || t >= DIVE_LEN) return 0;
    if (t < 0.55f) { float u = t / 0.55f; return SWIM_DIVE * u * (2 - u); }
    if (t < 1.05f) return SWIM_DIVE;
    { float u = (t - 1.05f) / (DIVE_LEN - 1.05f); return SWIM_DIVE * (1 - u * u * (3 - 2 * u)); }
}

/* Water state at the start of a step: wading / swimming, entering (splash) and leaving the water. */
static void water_state(Player *p, const PEnv *e) {
    PWater w;
    float fl, depth;
    int wet = e->water && water_at(e, p->pos[0], p->pos[2], fmaxf(p->pos[1], p->water_y), &w, &fl, &depth);
    if (!wet) {
        if (p->swim == SWIM_SWIM) p->splash = 2;
        p->swim = SWIM_NONE;
        p->water_depth = 0;
        p->dive_t = 0;
        return;
    }
    p->water_y = w.surface;
    p->water_depth = depth;
    if (p->attached || p->zipping) {                  /* the line lifts you out */
        if (p->pos[1] > w.surface - 0.6f) { p->swim = depth >= WADE_DEPTH ? SWIM_WADE : SWIM_NONE; p->dive_t = 0; }
        return;
    }
    if (p->swim == SWIM_SWIM) {
        if (depth < SWIM_DEPTH - 0.1f && p->dive_t <= 0) { p->swim = SWIM_WADE; p->splash = 2; }   /* stood up in the shallows */
    } else if (depth >= SWIM_DEPTH && p->pos[1] < w.surface - 0.5f) {
        p->swim = SWIM_SWIM;
        p->splash = 1;
        p->dive_t = 0;
        p->on_ground = p->on_roof = 0;
        p->landing_speed = 0;
        if (p->gear == GEAR_BIKE) phys_set_gear(p, GEAR_WALK);   /* rode or fell in: the bike can't swim */
    } else {
        p->swim = depth >= WADE_DEPTH ? SWIM_WADE : SWIM_NONE;
    }
}

/* Live GPS sync has no physics step: the water state at the GPS position, with the free-roam thresholds
 * (and their shallows hysteresis) and the same float height, so a GPS fix inside a pool swims there. */
int phys_live_water(const PEnv *e, int prev, float x, float z, float y, float *feet_y, float *surface, float *depth) {
    PWater w;
    float fl, d;
    int swim;
    if (!phys_water(e, x, z, &w) || !water_at(e, x, z, fmaxf(y, w.surface), &w, &fl, &d)) return SWIM_NONE;
    swim = d >= (prev == SWIM_SWIM ? SWIM_DEPTH - 0.1f : SWIM_DEPTH) ? SWIM_SWIM : d >= WADE_DEPTH ? SWIM_WADE : SWIM_NONE;
    if (surface) *surface = w.surface;
    if (depth) *depth = d;
    if (feet_y) *feet_y = swim == SWIM_SWIM ? fmaxf(w.surface - SWIM_FEET, fl + SWIM_BODY - SWIM_FEET) : fl;
    return swim;
}

/* Swimming: stroke toward the stick at swim speed (R sprints, a crawl), float with the head above the
 * surface, X dives briefly or climbs out at a bank. Water drag instead of gravity. */
static void swim_controls(Player *p, const PInput *in, const Tunables *t, const PEnv *e, float wx, float wz, float dt) {
    float sp = in->sprint && p->gear != GEAR_GRAPPLE ? t->swim_sprint : t->swim_speed, target, origin, fl, depth, hs;
    PWater w;
    p->vel[0] = approach(p->vel[0], wx * sp, 2.5f, dt);
    p->vel[2] = approach(p->vel[2], wz * sp, 2.5f, dt);
    if (p->dive_t > 0) {
        p->dive_t += dt;
        if (p->dive_t >= DIVE_LEN) p->dive_t = 0;
    }
    origin = p->pos[1] + SWIM_FEET;                    /* the swimmer's waterline point */
    target = p->water_y - dive_depth(p->dive_t);
    water_at(e, p->pos[0], p->pos[2], p->water_y, &w, &fl, &depth);
    if (target < fl + SWIM_BODY && p->dive_t > 0) target = fl + SWIM_BODY;   /* the bottom: the body lies above it */
    p->vel[1] = approach(p->vel[1], (target - origin) * (p->dive_t > 0 ? 3.5f : 4.0f), 6.0f, dt);
    hs = sqrtf(p->vel[0] * p->vel[0] + p->vel[2] * p->vel[2]);
    {   /* stroke rhythm: one sound per stroke while moving, slow sculling while treading */
        float ph = p->stroke_phase, rate = hs > 0.25f ? 3.2f + hs * 1.6f : 2.4f;
        p->stroke_phase = fmodf(ph + rate * dt, 6.2831853f);
        if (hs > 0.25f && (p->stroke_phase < ph || (ph < 3.14159265f && p->stroke_phase >= 3.14159265f))) p->stroke = 1;   /* each arm */
    }
}

void phys_step(Player *p, const PInput *in, const Tunables *t, const PEnv *e, float dt) {
    float a = in->cam_yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a), rx = cosf(a), rz = sinf(a);
    float wx = rx * in->ax - fx * in->ay, wz = rz * in->ax - fz * in->ay;   /* wish direction (|w| <= ~1.4) */
    float oy = p->pos[1], dx, dz, dist;
    int steps, s, roof, jump = in->jump, swimming;
    float wl = sqrtf(wx * wx + wz * wz);
    if (wl > 1) { wx /= wl; wz /= wl; }
    p->wall_hit = 0;
    p->landing_speed = 0;
    p->rope_tension = 0;
    p->splash = 0;
    p->water_block = 0;
    p->stroke = 0;
    water_state(p, e);
    swimming = p->swim == SWIM_SWIM && !p->attached && !p->zipping;
    if (swimming && jump) {                           /* X: climb out at a bank / ladder, else dive */
        float out[3];
        if (p->dive_t <= 0 && phys_swim_exit(e, p, out)) {
            p->pos[0] = out[0]; p->pos[1] = out[1]; p->pos[2] = out[2];
            p->vel[0] = p->vel[1] = p->vel[2] = 0;
            p->swim = SWIM_NONE;
            p->on_ground = 1;
            p->floor_y = out[1];
            p->splash = 2;
            return;
        }
        if (p->dive_t <= 0) { p->dive_t = 1e-4f; p->splash = 3; }
        jump = 0;
    }

    /* ---- actions ---- */
    if (p->gear == GEAR_GRAPPLE) {
        if (in->fire && in->have_target && !p->attached) {
            float hx = p->pos[0], hy = p->pos[1] + HAND_Y, hz = p->pos[2];
            float d = sqrtf((in->target[0] - hx) * (in->target[0] - hx) + (in->target[1] - hy) * (in->target[1] - hy) +
                            (in->target[2] - hz) * (in->target[2] - hz));
            float clear = in->target[1] - p->floor_y - HAND_Y - 1.0f;   /* longest line whose arc clears the floor */
            memcpy(p->anchor, in->target, sizeof(p->anchor));
            p->attached = 1;
            p->zipping = 0;
            p->rope_len = d > 2.0f ? d : 2.0f;
            p->rope_target = clear < d * 0.9f ? clear : d * 0.9f;   /* the line reels in fast to this, lifting you */
            if (p->rope_target < 2.0f) p->rope_target = 2.0f;
            p->reel_rate = (p->rope_len - p->rope_target) / AUTO_REEL_T;
            if (p->reel_rate < 4.0f) p->reel_rate = 4.0f;
            if (p->reel_rate > REEL_MAX) p->reel_rate = REEL_MAX;
            if (p->on_ground || swimming) { p->vel[1] += 3.0f; p->on_ground = 0; swimming = 0; p->dive_t = 0; }
        }
        if (p->attached && !p->zipping && !in->fire_held) p->attached = 0;   /* release R: fly */
        if (jump) {
            if (p->on_ground) { p->vel[1] = t->jump_speed; p->on_ground = 0; }
            else if (p->attached && !p->zipping) {   /* on the line (R held): zip to the anchor. Never from a
                                                       * bare reticle target, so X is always just a jump (user) */
                p->zipping = 1;
                p->zip_time = 0;
            }
        }
    } else if (jump && p->on_ground) {
        p->vel[1] = p->gear == GEAR_BIKE ? t->jump_speed * 0.7f : t->jump_speed;
        p->on_ground = 0;
    }

    /* ---- forces / velocity ---- */
    if (swimming) {
        swim_controls(p, in, t, e, wx, wz, dt);
    } else if (p->gear == GEAR_BIKE) {
        bike_controls(p, in, t, e, dt);
    } else if (p->zipping) {
        float tx = p->anchor[0] - p->pos[0], ty = p->anchor[1] + 0.5f - p->pos[1], tz = p->anchor[2] - p->pos[2];
        float d = sqrtf(tx * tx + ty * ty + tz * tz);
        p->zip_time += dt;
        if (d < 1.0f || p->zip_time > 2.5f) {
            float hl = sqrtf(tx * tx + tz * tz);
            if (hl < 0.3f) {                     /* arrived from straight below: keep going the way we face */
                tx = sinf(p->yaw * DEG2RAD); tz = -cosf(p->yaw * DEG2RAD); hl = 1;
            }
            p->zipping = p->attached = 0;
            /* pop up and keep a little forward speed so you land on the roof past the edge */
            p->vel[0] = hl > 1e-3f ? tx / hl * 4.0f : 0;
            p->vel[2] = hl > 1e-3f ? tz / hl * 4.0f : 0;
            p->vel[1] = 4.5f;
        } else {
            p->vel[0] = tx / d * t->zip_speed;
            p->vel[1] = ty / d * t->zip_speed;
            p->vel[2] = tz / d * t->zip_speed;
            p->rope_tension = 1.0f;
        }
    } else if (p->attached) {
        p->vel[0] += wx * t->swing_force * dt;               /* pump / steer */
        p->vel[2] += wz * t->swing_force * dt;
        if (in->reel) {
            p->rope_len -= t->reel_speed * dt;
            if (p->rope_target > p->rope_len) p->rope_target = p->rope_len;
            if (p->rope_len < 2.0f) {            /* reeled all the way in: climb over the edge */
                p->rope_len = 2.0f;
                p->zipping = 1;
                p->zip_time = 0;
            }
        }
        if (p->rope_len > p->rope_target) {                  /* auto-reel after firing */
            p->rope_len -= p->reel_rate * dt;
            if (p->rope_len < p->rope_target) p->rope_len = p->rope_target;
        }
    } else if (p->on_ground) {
        float sp = p->gear == GEAR_WALK ? (in->sprint ? t->sprint_speed : t->walk_speed) : t->sprint_speed;
        if (p->swim == SWIM_WADE && p->water_depth > WADE_DEPTH)   /* wading: slower the deeper it gets */
            sp *= 1.0f - 0.6f * fminf(1.0f, (p->water_depth - WADE_DEPTH) / (SWIM_DEPTH - WADE_DEPTH));
        p->vel[0] = approach(p->vel[0], wx * sp, 12.0f, dt);
        p->vel[2] = approach(p->vel[2], wz * sp, 12.0f, dt);
    } else {
        p->vel[0] += wx * t->air_control * dt;
        p->vel[2] += wz * t->air_control * dt;
    }
    if (!p->zipping && !swimming) {
        p->vel[1] -= t->gravity * dt;
        if (p->vel[1] < -MAX_FALL) p->vel[1] = -MAX_FALL;
    }
    if (!p->on_ground && !swimming) { float k = 1.0f - 0.03f * dt; p->vel[0] *= k; p->vel[2] *= k; }
    if (!p->zipping) {
        float s2 = p->vel[0] * p->vel[0] + p->vel[1] * p->vel[1] + p->vel[2] * p->vel[2];
        if (s2 > MAX_SPEED * MAX_SPEED) {
            float k = MAX_SPEED / sqrtf(s2);
            p->vel[0] *= k; p->vel[1] *= k; p->vel[2] *= k;
        }
    }

    /* ---- integrate: horizontal in short sub-steps against walls, then vertical ---- */
    dx = p->vel[0] * dt; dz = p->vel[2] * dt;
    dist = sqrtf(dx * dx + dz * dz);
    if (!(dist < 1e4f)) { p->vel[0] = p->vel[2] = 0; dx = dz = dist = 0; }   /* non-finite speed: stop, don't explode */
    steps = dist < 64.0f ? (int)(dist / MAX_MOVE) + 1 : 257;   /* also catches inf/NaN (bad tunables) */
    for (s = 1; s <= steps; s++) {
        float nx = 0, nz = 0, y = oy + p->vel[1] * dt * s / steps, sx = p->pos[0], sz = p->pos[2];
        p->pos[0] += dx / steps;
        p->pos[2] += dz / steps;
        if (e->water && (swimming || p->gear == GEAR_BIKE)) {
            PWater w;
            float fl, depth;
            if (swimming) {   /* a pool wall or a steep bank: the floor ahead is far above the feet */
                water_at(e, p->pos[0], p->pos[2], p->water_y, &w, &fl, &depth);
                if (fl > fmaxf(p->pos[1], y) + 0.6f) {
                    float out[3];
                    PWater here;
                    if (phys_water(e, sx, sz, &here) && here.ladder_d < 1.0f && phys_swim_exit(e, p, out)) {   /* walked into the ladder */
                        p->pos[0] = out[0]; p->pos[1] = out[1]; p->pos[2] = out[2];
                        p->vel[0] = p->vel[1] = p->vel[2] = 0;
                        p->swim = SWIM_NONE;
                        p->on_ground = 1;
                        p->floor_y = out[1];
                        p->splash = 2;
                        return;
                    }
                    p->pos[0] = sx; p->pos[2] = sz;
                    p->vel[0] *= 0.2f; p->vel[2] *= 0.2f;
                    p->wall_hit = 1;
                    break;
                }
            } else if (p->on_ground) {   /* bike: the front wheel stops at deep water */
                float ya = p->yaw * DEG2RAD, sg = p->bike_v < 0 ? -BIKE_REAR : BIKE_FRONT;
                float qx = p->pos[0] + sinf(ya) * sg, qz = p->pos[2] - cosf(ya) * sg;
                if (water_at(e, qx, qz, p->pos[1] + PHYS_STEP, &w, &fl, &depth) && depth >= SWIM_DEPTH) {
                    p->pos[0] = sx; p->pos[2] = sz;
                    p->vel[0] = p->vel[2] = 0;
                    p->bike_v = 0;
                    p->water_block = 1;
                    break;
                }
            }
        }
        if (phys_collide(e, &p->pos[0], &p->pos[2], y < oy ? y : oy, PHYS_RADIUS, &nx, &nz) |
            (p->gear == GEAR_BIKE && bike_wheels_collide(p, e, y < oy ? y : oy, &nx, &nz))) {
            float vn = p->vel[0] * nx + p->vel[2] * nz;
            p->wall_hit = 1;
            if (vn < 0) { p->vel[0] -= vn * nx; p->vel[2] -= vn * nz; }   /* slide along the wall */
            if (p->gear == GEAR_BIKE) {   /* scrape: steer along the wall and lose a little speed */
                float sp = sqrtf(p->vel[0] * p->vel[0] + p->vel[2] * p->vel[2]);
                float ya = p->yaw * DEG2RAD, along = p->vel[0] * sinf(ya) - p->vel[2] * cosf(ya);
                if (sp > 0.3f && along > 0) {
                    float want = atan2f(p->vel[0], -p->vel[2]) / DEG2RAD;
                    p->yaw = wrap360(p->yaw + angdiff(want, p->yaw) * 0.25f);
                    p->bike_v = sp * 0.985f;
                } else {
                    p->bike_v = along * 0.97f;
                }
            }
            dx = p->vel[0] * dt;   /* remaining sub-steps follow the new (sliding) velocity */
            dz = p->vel[2] * dt;
        }
    }
    p->pos[1] += p->vel[1] * dt;

    /* rope: inequality constraint |hand - anchor| <= rope_len, removes outward radial speed */
    if (p->attached && !p->zipping) {
        float hx = p->pos[0] - p->anchor[0], hy = p->pos[1] + HAND_Y - p->anchor[1], hz = p->pos[2] - p->anchor[2];
        float L = sqrtf(hx * hx + hy * hy + hz * hz);
        if (L > p->rope_len && L > 1e-4f) {
            float ux = hx / L, uy = hy / L, uz = hz / L, vr = p->vel[0] * ux + p->vel[1] * uy + p->vel[2] * uz;
            float tx = p->anchor[0] + ux * p->rope_len, tz = p->anchor[2] + uz * p->rope_len;
            float cdx = tx - p->pos[0], cdz = tz - p->pos[2], cdy = p->anchor[1] + uy * p->rope_len - HAND_Y - p->pos[1];
            float cd = sqrtf(cdx * cdx + cdy * cdy + cdz * cdz);
            int n, k;
            /* at most ROPE_CORR per step: where the line runs through a corner (ropes don't wrap) the full
             * correction used to drag the body around it by metres in one frame; the rest follows over
             * the next steps, driven by the velocity fix below */
            if (cd > ROPE_CORR) { float s = ROPE_CORR / cd; cdx *= s; cdy *= s; cdz *= s; }
            cd = sqrtf(cdx * cdx + cdz * cdz);
            n = cd < 64.0f ? (int)(cd / MAX_MOVE) + 1 : 257;
            p->pos[1] += cdy;
            /* remove outward speed; while the line is being reeled in, it pulls inward at the reel speed,
             * which the pendulum turns into swing speed */
            {
                /* the full reel speed goes into velocity, so the body moves by its velocity rather than
                 * being dragged by position corrections (which looked like teleports) */
                float pull = in->reel ? t->reel_speed : p->rope_len > p->rope_target + 1e-3f ? p->reel_rate : 0;
                if (vr > -pull) {
                    float dv = vr + pull;
                    /* Full creak at three times the impulse needed to support the player's weight. */
                    float full_tension = 3.0f * t->gravity * dt;
                    p->rope_tension = dv < full_tension ? dv / full_tension : 1.0f;
                    p->vel[0] -= dv * ux; p->vel[1] -= dv * uy; p->vel[2] -= dv * uz;
                }
            }
            /* move to the rope sphere in short steps so the correction never pushes us through a wall */
            for (k = 0; k < n; k++) {
                float nx = 0, nz = 0;
                p->pos[0] += cdx / n;
                p->pos[2] += cdz / n;
                if (phys_collide(e, &p->pos[0], &p->pos[2], p->pos[1], PHYS_RADIUS, &nx, &nz)) {
                    float vn = p->vel[0] * nx + p->vel[2] * nz;
                    p->wall_hit = 1;
                    if (vn < 0) { p->vel[0] -= vn * nx; p->vel[2] -= vn * nz; }
                }
            }
        }
    }

    /* ---- floor: terrain or a roof we were above ---- */
    {
        PRoofHit hit = floor_sample(e, p->pos[0], p->pos[2], fmaxf(oy, p->pos[1]), PHYS_STEP, &roof);
        float grade2 = hit.dx * hit.dx + hit.dz * hit.dz;
        float fl = hit.y;
        PWater w;
        int deep = 0;
        if (phys_water(e, p->pos[0], p->pos[2], &w) && !(roof && fl > w.surface - 0.05f)) {
            if (w.surface - w.depth < fl) {
                fl = w.surface - w.depth;           /* the water's bottom */
                grade2 = 0;
                roof = 0;
            }
            deep = w.surface - fl >= SWIM_DEPTH;
        }
        if (swimming && p->swim == SWIM_SWIM) {      /* afloat: never on the ground, never below the bottom */
            p->floor_y = fl;
            if (p->pos[1] + SWIM_FEET < fl + SWIM_BODY) {   /* the swimming body (not the hanging feet) stays off the bottom */
                p->pos[1] = fl + SWIM_BODY - SWIM_FEET;
                if (p->vel[1] < 0) p->vel[1] = 0;
            }
            p->on_ground = p->on_roof = 0;
            p->pitch = 0;
            p->ride_y = p->pos[1];
            face_velocity(p, 4.0f, dt);
            return;
        }
        int snap = (p->on_ground || (p->on_roof && roof)) && p->vel[1] <= 0 &&
                   !p->attached && p->pos[1] - fl < SNAP_DOWN;
        p->floor_y = fl;
        if (p->pos[1] <= fl || snap) {
            if (!p->on_ground && !p->on_roof) {
                if (p->vel[1] < 0 && !deep) p->landing_speed = -p->vel[1];   /* into deep water: a splash, not a thud */
                if (p->gear != GEAR_BIKE && !p->attached) {
                    p->vel[0] *= 0.6f; p->vel[2] *= 0.6f;
                }
            }
            p->pos[1] = fl;
            if (p->vel[1] < 0) p->vel[1] = 0;
            if (p->zipping) p->zipping = p->attached = 0;
            p->on_ground = grade2 <= WALK_GRADE * WALK_GRADE;
            p->on_roof = roof;
            if (!p->on_ground) {
                /* Project gravity onto the contact plane. Keep contact during the slide
                 * while withholding jump, walking traction and bike traction. */
                float slide = t->gravity * dt / (1 + grade2);
                p->vel[0] -= slide * hit.dx;
                p->vel[2] -= slide * hit.dz;
                p->vel[1] = fminf(0, p->vel[0] * hit.dx + p->vel[2] * hit.dz);
            }
        } else {
            p->on_ground = 0;
            p->on_roof = 0;
        }
    }

    if (p->gear == GEAR_BIKE) {
        if (!p->on_ground) p->lean = approach(p->lean, 0, 3.0f, dt);
        bike_ground_pose(p, e, dt);
    } else {
        p->pitch = 0;
        p->ride_y = p->pos[1];
        face_velocity(p, p->attached ? 4.0f : 10.0f, dt);
    }
}
