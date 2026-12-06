/* Free-roam player physics (see phys.h). Fixed timestep: callers step with PHYS_DT. */
#include "phys.h"
#include <math.h>
#include <string.h>

#define DEG2RAD 0.01745329252f
#define HAND_Y 1.8f           /* rope attaches this far above the feet */
#define SNAP_DOWN 0.6f        /* stay glued to the floor over drops smaller than this (slopes, stairs) */
#define MAX_MOVE 0.25f        /* horizontal sub-step length: well under PHYS_RADIUS, so no tunnelling */
#define MAX_FALL 45.0f
#define AUTO_REEL_T 1.0f      /* s: right after firing, the line shortens to rope_target in about this time */

void phys_defaults(Tunables *t) {
    t->walk_speed = 1.6f;
    t->sprint_speed = 5.5f;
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

float phys_floor(const PEnv *e, float x, float z, float y, int *on_roof) {
    float best = ground(e, x, z);
    int i, roof = 0;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        if (!r->has_top || r->top <= best || r->top > y + PHYS_STEP) continue;
        if (phys_in_ring(r, x, z)) { best = r->top; roof = 1; }
    }
    if (on_roof) *on_roof = roof;
    return best;
}

int phys_solid(const PEnv *e, float x, float y, float z) {
    int i;
    for (i = 0; i < e->nrings; i++) {
        const PRing *r = e->rings[i];
        if (r->has_top && y >= r->top) continue;
        if (phys_in_ring(r, x, z)) return 1;
    }
    return 0;
}

/* Is this ring a wall for feet at height y? Above (or just below) its roof it is not. */
static int is_wall(const PRing *r, float y) { return !r->has_top || y < r->top - PHYS_STEP; }

int phys_collide(const PEnv *e, float *x, float *z, float y, float radius, float *nx, float *nz) {
    int pass, i, k, moved = 0;
    float sx = *x, sz = *z;
    for (pass = 0; pass < 2; pass++)
        for (i = 0; i < e->nrings; i++) {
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
                    moved = 1;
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
                    moved = 1;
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
    if (in->ay < -0.1f) {                                    /* pedal */
        float thr = -in->ay;
        if (v < 0) v += t->bike_brake * thr * dt;
        else if (v < top) { v += t->bike_accel * thr * (1.0f - 0.5f * v / top) * dt; if (v > top) v = top; }
    } else if (in->ay > 0.1f) {                              /* brake, then slowly reverse */
        if (v > 0) { v -= t->bike_brake * in->ay * dt; if (v < 0) v = 0; }
        else { v -= 1.5f * in->ay * dt; if (v < -2.5f) v = -2.5f; }
    } else {                                                 /* coast */
        float drag = 0.5f + 0.008f * v * v;
        if (v > 0) { v -= drag * dt; if (v < 0) v = 0; } else if (v < 0) { v += drag * dt; if (v > 0) v = 0; }
    }
    if (v > top) v -= 2.0f * dt;                             /* sprint released: settle back */
    if (p->on_ground) {                                      /* gentle slope effect */
        float slope = (ground(e, p->pos[0] + fx, p->pos[2] + fz) - ground(e, p->pos[0] - fx, p->pos[2] - fz)) * 0.5f;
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

void phys_step(Player *p, const PInput *in, const Tunables *t, const PEnv *e, float dt) {
    float a = in->cam_yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a), rx = cosf(a), rz = sinf(a);
    float wx = rx * in->ax - fx * in->ay, wz = rz * in->ax - fz * in->ay;   /* wish direction (|w| <= ~1.4) */
    float oy = p->pos[1], dx, dz, dist;
    int steps, s, roof;
    float wl = sqrtf(wx * wx + wz * wz);
    if (wl > 1) { wx /= wl; wz /= wl; }
    p->wall_hit = 0;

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
            if (p->on_ground) { p->vel[1] += 3.0f; p->on_ground = 0; }
        }
        if (p->attached && !p->zipping && !in->fire_held) p->attached = 0;   /* release R: fly */
        if (in->jump) {
            if (p->on_ground) { p->vel[1] = t->jump_speed; p->on_ground = 0; }
            else if (!p->zipping && (p->attached || in->have_target)) {     /* mid-air: zip to the anchor */
                if (!p->attached) memcpy(p->anchor, in->target, sizeof(p->anchor));
                p->attached = 1;
                p->zipping = 1;
                p->zip_time = 0;
            }
        }
    } else if (in->jump && p->on_ground) {
        p->vel[1] = p->gear == GEAR_BIKE ? t->jump_speed * 0.7f : t->jump_speed;
        p->on_ground = 0;
    }

    /* ---- forces / velocity ---- */
    if (p->gear == GEAR_BIKE) {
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
        p->vel[0] = approach(p->vel[0], wx * sp, 12.0f, dt);
        p->vel[2] = approach(p->vel[2], wz * sp, 12.0f, dt);
    } else {
        p->vel[0] += wx * t->air_control * dt;
        p->vel[2] += wz * t->air_control * dt;
    }
    if (!p->zipping) {
        p->vel[1] -= t->gravity * dt;
        if (p->vel[1] < -MAX_FALL) p->vel[1] = -MAX_FALL;
    }
    if (!p->on_ground) { float k = 1.0f - 0.03f * dt; p->vel[0] *= k; p->vel[2] *= k; }

    /* ---- integrate: horizontal in short sub-steps against walls, then vertical ---- */
    dx = p->vel[0] * dt; dz = p->vel[2] * dt;
    dist = sqrtf(dx * dx + dz * dz);
    if (!(dist < 1e4f)) { p->vel[0] = p->vel[2] = 0; dx = dz = dist = 0; }   /* non-finite speed: stop, don't explode */
    steps = dist < 64.0f ? (int)(dist / MAX_MOVE) + 1 : 257;   /* also catches inf/NaN (bad tunables) */
    for (s = 1; s <= steps; s++) {
        float nx = 0, nz = 0, y = oy + p->vel[1] * dt * s / steps;
        p->pos[0] += dx / steps;
        p->pos[2] += dz / steps;
        if (phys_collide(e, &p->pos[0], &p->pos[2], y < oy ? y : oy, PHYS_RADIUS, &nx, &nz)) {
            float vn = p->vel[0] * nx + p->vel[2] * nz;
            p->wall_hit = 1;
            if (vn < 0) { p->vel[0] -= vn * nx; p->vel[2] -= vn * nz; }   /* slide along the wall */
            if (p->gear == GEAR_BIKE) {                                   /* scrape: lose speed */
                float ya = p->yaw * DEG2RAD, along = p->vel[0] * sinf(ya) - p->vel[2] * cosf(ya);
                p->bike_v = along * 0.97f;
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
            float cdx = tx - p->pos[0], cdz = tz - p->pos[2];
            float cd = sqrtf(cdx * cdx + cdz * cdz);
            int n = cd < 64.0f ? (int)(cd / MAX_MOVE) + 1 : 257, k;
            p->pos[1] = p->anchor[1] + uy * p->rope_len - HAND_Y;
            /* remove outward speed; while the line is being reeled in, it pulls inward at the reel speed,
             * which the pendulum turns into swing speed */
            {
                float pull = in->reel ? t->reel_speed : p->rope_len > p->rope_target + 1e-3f ? p->reel_rate * 0.3f : 0;
                if (vr > -pull) { float dv = vr + pull; p->vel[0] -= dv * ux; p->vel[1] -= dv * uy; p->vel[2] -= dv * uz; }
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
        float fl = phys_floor(e, p->pos[0], p->pos[2], oy > p->pos[1] ? oy : p->pos[1], &roof);
        p->floor_y = fl;
        if (p->pos[1] <= fl) {
            p->pos[1] = fl;
            if (p->vel[1] < 0) p->vel[1] = 0;
            if (!p->on_ground && p->gear != GEAR_BIKE && !p->attached) {   /* landing: lose some slide */
                p->vel[0] *= 0.6f; p->vel[2] *= 0.6f;
            }
            if (p->zipping) p->zipping = p->attached = 0;
            p->on_ground = 1;
            p->on_roof = roof;
        } else if (p->on_ground && p->vel[1] <= 0 && !p->attached && p->pos[1] - fl < SNAP_DOWN) {
            p->pos[1] = fl;                     /* follow slopes and small steps down */
            p->vel[1] = 0;
            p->on_roof = roof;
        } else {
            p->on_ground = 0;
            p->on_roof = 0;
        }
    }

    if (p->gear == GEAR_BIKE) {
        if (!p->on_ground) p->lean = approach(p->lean, 0, 3.0f, dt);
    } else {
        face_velocity(p, p->attached ? 4.0f : 10.0f, dt);
    }
}
