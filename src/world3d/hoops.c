/* Basketball physics for the hoops minigame: see hoops.h. */
#include "hoops.h"
#include <math.h>
#include <string.h>

#define E_RIM 0.52f
#define F_RIM 0.12f            /* tangential velocity lost per rim hit */
#define E_BOARD 0.62f
#define F_BOARD 0.10f
#define E_POLE 0.40f
#define E_FLOOR 0.74f
#define F_FLOOR 0.12f
#define ROLL_DECEL 0.55f       /* m/s^2 rolling resistance on the court */
#define NET_DRAG 5.5f          /* 1/s horizontal drag inside the net */
#define NET_VDRAG 1.6f         /* 1/s vertical drag inside the net */

void hoops_geom(HoopGeom *g, float base_drop) {
    /* basketball_hoop prop: rim ring x +-0.24 / inner 0.21 around (0, 3.05, -0.84), board face
     * z -0.583, x +-0.76, y 3.01..3.90, post r 0.09 to 3.49, net down to 2.73 (bottom r 0.12) */
    memset(g, 0, sizeof(*g));
    g->rim[0] = 0.0f;
    g->rim[1] = 3.05f - base_drop;
    g->rim[2] = -0.84f;
    g->rim_r = 0.225f;
    g->tube_r = 0.012f;
    g->board_z = -0.583f;
    g->board_t = 0.04f;
    g->board_x = 0.76f;
    g->board_y0 = 3.01f - base_drop;
    g->board_y1 = 3.90f - base_drop;
    g->pole_r = 0.09f;
    g->pole_h = 3.49f - base_drop;
    g->net_h = 0.32f;
    g->net_r1 = 0.15f;
}

void ball_launch(Ball *b, const float p[3], const float v[3]) {
    memset(b, 0, sizeof(*b));
    memcpy(b->p, p, sizeof(b->p));
    memcpy(b->v, v, sizeof(b->v));
    b->min_rim_gap = 1e9f;
}

/* Push the ball out along unit normal n by depth and bounce the normal velocity. */
static float bounce(Ball *b, const float n[3], float depth, float e, float f) {
    float vn, vt[3];
    int k;
    for (k = 0; k < 3; k++) b->p[k] += n[k] * depth;
    vn = b->v[0] * n[0] + b->v[1] * n[1] + b->v[2] * n[2];
    if (vn >= 0) return 0;
    for (k = 0; k < 3; k++) vt[k] = b->v[k] - vn * n[k];
    for (k = 0; k < 3; k++) b->v[k] = -e * vn * n[k] + vt[k] * (1.0f - f);
    return -vn;
}

static float hit(Ball *b, float s) { if (s > b->hit) b->hit = s; return s; }

static int rim_collide(Ball *b, const HoopGeom *g) {
    float q[3] = {b->p[0] - g->rim[0], b->p[1] - g->rim[1], b->p[2] - g->rim[2]};
    float d = sqrtf(q[0] * q[0] + q[2] * q[2]), c[3], n[3], dist, lim = BALL_R + g->tube_r;
    if (d > 1e-5f) { c[0] = q[0] / d * g->rim_r; c[2] = q[2] / d * g->rim_r; }
    else { c[0] = g->rim_r; c[2] = 0; }
    c[1] = 0;
    n[0] = q[0] - c[0]; n[1] = q[1]; n[2] = q[2] - c[2];
    dist = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
    if (dist - lim < b->min_rim_gap) b->min_rim_gap = dist - lim;
    if (dist >= lim || dist < 1e-6f) return 0;
    n[0] /= dist; n[1] /= dist; n[2] /= dist;
    hit(b, bounce(b, n, lim - dist, E_RIM, F_RIM));
    return HB_RIM;
}

static int board_collide(Ball *b, const HoopGeom *g) {
    float c[3], n[3], dist;
    c[0] = fmaxf(-g->board_x, fminf(g->board_x, b->p[0]));
    c[1] = fmaxf(g->board_y0, fminf(g->board_y1, b->p[1]));
    c[2] = fmaxf(g->board_z, fminf(g->board_z + g->board_t, b->p[2]));
    n[0] = b->p[0] - c[0]; n[1] = b->p[1] - c[1]; n[2] = b->p[2] - c[2];
    dist = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
    if (dist >= BALL_R) return 0;
    if (dist < 1e-6f) { n[0] = 0; n[1] = 0; n[2] = -1; }   /* centre inside: out the front */
    else { n[0] /= dist; n[1] /= dist; n[2] /= dist; }
    hit(b, bounce(b, n, BALL_R - dist, E_BOARD, F_BOARD));
    return HB_BOARD;
}

static int pole_collide(Ball *b, const HoopGeom *g) {
    float d = sqrtf(b->p[0] * b->p[0] + b->p[2] * b->p[2]), lim = BALL_R + g->pole_r, n[3];
    if (b->p[1] > g->pole_h + BALL_R || d >= lim) return 0;
    if (d < 1e-5f) { n[0] = 0; n[2] = -1; } else { n[0] = b->p[0] / d; n[2] = b->p[2] / d; }
    n[1] = 0;
    hit(b, bounce(b, n, lim - d, E_POLE, 0.1f));
    return HB_POLE;
}

static int floor_collide(Ball *b, float h) {
    float n[3] = {0, 1, 0}, s;
    if (b->p[1] >= BALL_R) return 0;
    if (b->v[1] > -0.6f) {                   /* too slow to bounce: roll */
        b->p[1] = BALL_R;
        if (b->v[1] < 0) b->v[1] = 0;
        {
            float sp = sqrtf(b->v[0] * b->v[0] + b->v[2] * b->v[2]), k;
            if (sp > 1e-4f) {
                k = fmaxf(0.0f, sp - ROLL_DECEL * h) / sp;
                b->v[0] *= k; b->v[2] *= k;
            }
        }
        return 0;
    }
    s = hit(b, bounce(b, n, BALL_R - b->p[1], E_FLOOR, F_FLOOR));
    b->bounces++;
    return s > 0.6f ? HB_FLOOR : 0;
}

/* Inside the net funnel: drag, and a soft wall that keeps the ball in (it slides down and out). */
static int net_zone(Ball *b, const HoopGeom *g, float h) {
    float y = g->rim[1] - b->p[1], qx, qz, d, r, k;
    if (y <= 0 || y > g->net_h) { b->in_net = 0; return 0; }
    qx = b->p[0] - g->rim[0]; qz = b->p[2] - g->rim[2];
    d = sqrtf(qx * qx + qz * qz);
    r = g->rim_r + (g->net_r1 - g->rim_r) * (y / g->net_h);
    if (!b->in_net && d > r) return 0;      /* outside the net: it's soft, ignore it */
    k = expf(-NET_DRAG * h);
    b->v[0] *= k; b->v[2] *= k;
    if (b->v[1] < 0) b->v[1] *= expf(-NET_VDRAG * h);
    if (d > r - BALL_R * 0.5f && d > 1e-5f) {      /* squeeze toward the axis */
        float push = (d - (r - BALL_R * 0.5f)) * 0.5f;
        b->p[0] -= qx / d * push; b->p[2] -= qz / d * push;
    }
    if (!b->in_net) { b->in_net = 1; return HB_NET; }
    return 0;
}

int ball_step(Ball *b, const HoopGeom *g, float dt) {
    float sp = sqrtf(b->v[0] * b->v[0] + b->v[1] * b->v[1] + b->v[2] * b->v[2]);
    int n = (int)ceilf((sp * dt + 0.5f * HOOPS_G * dt * dt) / HOOPS_SUBSTEP), i, ev = 0, e;
    float h;
    if (n < 1) n = 1;
    if (n > 256) n = 256;
    h = dt / n;
    b->hit = 0;
    for (i = 0; i < n; i++) {
        float py = b->p[1];
        b->v[1] -= HOOPS_G * h;
        b->p[0] += b->v[0] * h; b->p[1] += b->v[1] * h; b->p[2] += b->v[2] * h;
        e = rim_collide(b, g) | board_collide(b, g) | pole_collide(b, g);
        e |= floor_collide(b, h) | net_zone(b, g, h);
        b->touched |= e & (HB_RIM | HB_BOARD | HB_POLE | HB_FLOOR);
        ev |= e;
        if (!b->scored && py > g->rim[1] && b->p[1] <= g->rim[1] && b->v[1] < 0 && b->bounces == 0) {
            float qx = b->p[0] - g->rim[0], qz = b->p[2] - g->rim[2];
            if (qx * qx + qz * qz < g->rim_r * g->rim_r) {
                b->scored = 1;
                b->swish = !(b->touched & (HB_RIM | HB_BOARD));
                ev |= HB_SCORE | (b->swish ? HB_SWISH : 0);
            }
        }
    }
    return ev;
}

int ball_resting(const Ball *b) {
    return b->p[1] <= BALL_R + 0.01f && b->v[0] * b->v[0] + b->v[1] * b->v[1] + b->v[2] * b->v[2] < 0.3f * 0.3f;
}

float hoops_arc_deg(float dist) {
    float a = 60.0f - 1.5f * dist;
    return a < 48.0f ? 48.0f : a > 58.0f ? 58.0f : a;
}

float hoops_shot_elev(const HoopGeom *g, const float p[3]) {
    float dx = g->rim[0] - p[0], dz = g->rim[2] - p[2], D = sqrtf(dx * dx + dz * dz);
    float H = g->rim[1] - p[1], el = hoops_arc_deg(D), m;
    if (!(D > 0.05f)) return HOOPS_MAX_ELEV;
    /* path slope at the rim = 2H/D - tan(el): ask for at least HOOPS_MIN_DESCENT degrees going down */
    m = atanf(2.0f * H / D + tanf(HOOPS_MIN_DESCENT * 0.017453293f)) * 57.29578f;
    if (m > el) el = m;
    return el > HOOPS_MAX_ELEV ? HOOPS_MAX_ELEV : el;
}

float hoops_dist(const HoopGeom *g, float x, float z) {
    return sqrtf((x - g->rim[0]) * (x - g->rim[0]) + (z - g->rim[2]) * (z - g->rim[2]));
}

float hoops_ideal_speed(const HoopGeom *g, const float p[3], float elev_deg, float *yaw_deg) {
    float dx = g->rim[0] - p[0], dz = g->rim[2] - p[2], D = sqrtf(dx * dx + dz * dz);
    float H = g->rim[1] - p[1], th = elev_deg * 0.017453293f, c = cosf(th), den;
    if (yaw_deg) *yaw_deg = atan2f(dx, -dz) * 57.29578f;
    den = 2.0f * c * c * (D * tanf(th) - H);
    if (D < 0.05f || den <= 0) return 0;
    return sqrtf(HOOPS_G * D * D / den);
}

void hoops_velocity(float speed, float elev_deg, float yaw_deg, float v[3]) {
    float th = elev_deg * 0.017453293f, a = yaw_deg * 0.017453293f, h = speed * cosf(th);
    v[0] = h * sinf(a);
    v[1] = speed * sinf(th);
    v[2] = -h * cosf(a);
}

float hoops_power_scale(float power) {
    float e = power - HOOPS_SWEET, a = fabsf(e), s;
    if (a <= HOOPS_SWEET_W) s = 0.05f * a;
    else s = 0.05f * HOOPS_SWEET_W + 0.42f * (a - HOOPS_SWEET_W);
    return HOOPS_SWEET_SCALE + (e < 0 ? -s : s);
}

int hoops_points(float dist) { return dist >= HOOPS_THREE_M ? 3 : 2; }
