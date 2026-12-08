/* Ambient life: see ambient.h. Model space for every figure faces -z with feet at y = 0 and is placed by
 * a yaw/scale/translate transform; geometry is lit with the ART.md RGB light model (warm key from the
 * south-west, cool fill) and then passed through the zone grade so it matches the graded chunks. */
#include "ambient.h"
#include "ambnav.h"
#include "grade.h"
#include "daylight.h"
#include "../core/json.h"
#include "../core/prof.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define TRI_BUDGET_DEF 600
#define TRI_BUDGET g_budget
#define MAX_OV (2400 * 3 + 96)    /* opaque vertices (a final item may overrun the budget slightly) */
#define MAX_BV 576                      /* blended vertices: shadows, water, a fading figure */
#define MAX_NPC 12
#define MAX_DRAWN 8
#define NPC_FULL_M 25.0f
#define NPC_FAR_M 60.0f
#define NPC_CAM_CLEAR 1.0f   /* m: figures whose bounds come this close to the camera are skipped */
#define NPC_DESPAWN_M 78.0f
#define MAX_FLOCK 3
#define FLOCK_BIRDS 7
#define MAX_SQ 3
#define MAX_PTS 512
#define TWO_PI 6.2831853f
#define DEG 0.01745329252f

/* ---------------------------------------------------------------- palette (docs/ART.md 3.1, 4.3) */
static uint32_t HX(uint32_t rgb) { return 0xff000000u | ((rgb & 0xff) << 16) | (rgb & 0xff00) | ((rgb >> 16) & 0xff); }
static const uint32_t SKIN[6] = {0xF1CCAA, 0xE2B48C, 0xC68E62, 0xA26B44, 0x7A4E31, 0x56372A};
static const uint32_t HAIR[6] = {0x2A221E, 0x3B2A20, 0x5A3E2A, 0x7E4A2C, 0xB89060, 0x8E8A84};
static const uint32_t NEUTRAL[4] = {0x2B2D33, 0xE9E4D8, 0x3B5B8C, 0x6E7B57};
static const uint32_t DOG[4] = {0xC8964E, 0x2E2C2C, 0xE6DED0, 0x7A5234};
enum { ZK_CAMPUS, ZK_MIDWEST, ZK_FLORIDA };
static const uint32_t ACCENT[3][3] = {
    {0xA3262A, 0x7A9A6B, 0xE3B04B},   /* California campus: cardinal, sage, gold (other schools: their colours) */
    {0x9C2F2A, 0x2E4A6E, 0x2A2A2E},   /* Midwest suburb */
    {0x2F8F8A, 0xE07A5F, 0xF2C14E},   /* Florida suburb */
};

/* ---------------------------------------------------------------- state */
enum { NK_WALK, NK_BIKE, NK_SIT, NK_LAWN, NK_JOG, NK_DOG, NK_CATCH, NK_MAIL, NK_N };
typedef char am_kinds_match[((int)NK_WALK == (int)AM_WALK && (int)NK_BIKE == (int)AM_BIKE && (int)NK_SIT == (int)AM_SIT && (int)NK_LAWN == (int)AM_LAWN && (int)NK_JOG == (int)AM_JOG && (int)NK_DOG == (int)AM_DOG && (int)NK_CATCH == (int)AM_CATCH && (int)NK_MAIL == (int)AM_MAIL) ? 1 : -1];
typedef struct {
    uint32_t skin, top, bottom, shoe, hair, pack, cap;
    uint8_t hair_style, has_pack, has_cap, short_sleeves, shorts, phone;
    float scale;
} Look;
typedef struct {
    int used, kind, seat;
    float x, y, z, yaw, want_yaw, speed, phase, think, turn_bias, idle;
    float dx, dz, dyaw, dphase;          /* the dog */
    uint32_t bike_col, dog_col;
    Look look, look2;                    /* look2: the partner of a pair playing catch */
    /* path following (nav.bin): the current chain's points in travel order, the next one to reach */
    int route, rc, rnode, rn, ri, rkind, rflags, st_n;
    float rwidth, lat, avoid, dodge, dodge_t, vcur, wait, fade, st_t, st_x, st_z, slowed;
    float rp[NAV_MAX_PTS * 2];
    float sq_t;                          /* > 0: squashed by the player's car or bike this long ago (s) */
} Npc;
typedef struct {
    float ox, oz, yaw, peck, hop;
    float x, y, z, vx, vy, vz, flap;
    uint32_t col, wing;
} Bird;
typedef struct { int used, flying; float x, z, y, t; Bird b[FLOCK_BIRDS]; int n; } Flock;
typedef struct {
    int used, state;                     /* 0 forage, 1 hop burst, 2 flee to the tree, 3 climb */
    float x, y, z, yaw, t, hop_t, tx, tz, hx, hz, hops;
    uint32_t col;
} Squirrel;
typedef struct { float x, z, a; int k; } APt;   /* bench / picnic (a = yaw rad; k 1 = generated, drawn here), fountain (a = r),
                                                 * flag (k 2 = generated: pole drawn here), play spot / bike / sprinkler / pool prop (a = yaw rad) */
#define MAX_PLAY 32
#define MAX_PROP 32

static struct {
    int on, kind, squirrels, demo, audit;   /* audit: PN_AMB_AUDIT=1 logs mover checks once a second; demo: PN_AMB_DEMO=1 lines everyone up in front of the player (captures) */
    ChunkCache *cc;
    AmGroundFn ground;
    uint32_t accent[3];
    float night, night_override, t, wind, hour;   /* hour: local solar time (daylight engine) */
    float px, py, pz, pspeed, ex, ez;
    Npc npc[MAX_NPC];
    Flock flock[MAX_FLOCK];
    Squirrel sq[MAX_SQ];
    APt bench[MAX_PTS], picnic[MAX_PTS], fount[64], flag[20];
    APt play[MAX_PLAY], bikes[MAX_PROP], sprink[MAX_PROP], pool[8];
    int nbench, npicnic, nfount, nflag, nplay, nbikes, nsprink, npool, npoi, morning_force;
    float students;                  /* share of campus people dressed as students (ambient.json life.students) */
    int mail;                        /* home zones: a mail carrier walks the sidewalks in the daytime */
    int sq_pops;                     /* squashed people that popped back up since am_squash_pops() */
    uint8_t seat_used[MAX_PTS * 6];   /* benches: 2 seats each from 0, picnic tables: 4 each from MAX_PTS * 2 */
    float lift;                      /* zone paint lift: benches stand on the terrain below the paint */
    float age, spawn_t;              /* simulated seconds in the zone; time to the next spawn attempt */
    int frames, next_kind, upd_start, hold_spawns;
    float xmin, xmax, zmin, zmax;    /* accepted ambient.json coordinates: the zone's chunk range + a chunk */
    uint32_t rng;
    AmCounters st;                   /* this update (A.stats keeps the last, peak and total) */
    AmStats stats;
    NavGraph nav;                    /* nav.bin: walkers and cyclists follow it when loaded */
} A;

static Vertex g_ov[2][MAX_OV] __attribute__((aligned(16)));
static Vertex g_bv[2][MAX_BV] __attribute__((aligned(16)));
static int g_no, g_nb, g_buf, g_budget = TRI_BUDGET_DEF;   /* PN_AMB_BUDGET overrides (desktop captures, <= 2400) */

static float rnd(void) {   /* xorshift32, [0, 1) */
    A.rng ^= A.rng << 13; A.rng ^= A.rng >> 17; A.rng ^= A.rng << 5;
    return (A.rng >> 8) * (1.0f / 16777216.0f);
}
static float rnd2(float a, float b) { return a + (b - a) * rnd(); }
static int rndi(int n) { int i = (int)(rnd() * n); return i >= n ? n - 1 : i; }
static float wrapa(float a) { while (a > 3.14159265f) a -= TWO_PI; while (a < -3.14159265f) a += TWO_PI; return a; }

/* ---------------------------------------------------------------- lighting */
static const float SUN[3] = {-0.4886f, 0.7330f, 0.4730f};   /* toward a 4 pm sun in the south-west */
static uint32_t scale_c(uint32_t c, float kr, float kg, float kb) {
    int r = (int)((c & 0xff) * kr), g = (int)(((c >> 8) & 0xff) * kg), b = (int)(((c >> 16) & 0xff) * kb);
    if (r > 255) r = 255;
    if (g > 255) g = 255;
    if (b > 255) b = 255;
    return (c & 0xff000000u) | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
}
/* ART.md 2.1: cool ambient + warm key + sky bounce + ground bounce, then the zone grade. */
static uint32_t lit(uint32_t c, float nx, float ny, float nz) {
    float d = nx * SUN[0] + ny * SUN[1] + nz * SUN[2], u = ny > 0 ? ny : 0, b = ny < 0 ? -ny : 0;
    if (d < 0) d = 0;
    return grade_abgr(scale_c(c, 1.10f * (0.56f + 0.50f * d + 0.044f * u + 0.032f * b),
                              1.10f * (0.60f + 0.465f * d + 0.056f * u + 0.028f * b),
                              1.10f * (0.70f + 0.40f * d + 0.076f * u + 0.020f * b)));
}

/* ---------------------------------------------------------------- emit */
static int g_tris;
static void put(Vertex *v, const float *p, uint32_t c) { v->abgr = c; v->x = p[0]; v->y = p[1]; v->z = p[2]; }
static void tri(const float *a, const float *b, const float *c, uint32_t col) {
    Vertex *v;
    if (g_no + 3 > MAX_OV) return;
    v = g_ov[g_buf] + g_no;
    put(v, a, col); put(v + 1, b, col); put(v + 2, c, col);
    g_no += 3;
    g_tris++;
}
static void btri(const float *a, const float *b, const float *c, uint32_t col) {
    Vertex *v;
    if (g_nb + 3 > MAX_BV) return;
    v = g_bv[g_buf] + g_nb;
    put(v, a, col); put(v + 1, b, col); put(v + 2, c, col);
    g_nb += 3;
    g_tris++;
}
static int g_alpha = 255;   /* < 255: quads go to the blended buffer at this alpha (a figure fading out) */
static void quad(const float *a, const float *b, const float *c, const float *d, uint32_t col) {
    if (g_alpha < 255) {
        uint32_t k = (col & 0x00ffffffu) | ((uint32_t)g_alpha << 24);
        btri(a, b, c, k); btri(a, c, d, k);
        return;
    }
    tri(a, b, c, col); tri(a, c, d, col);
}

/* Model transform: yaw (radians, forward = (sin, -cos)), uniform scale, translation. */
static struct { float c, s, k, x, y, z; } X;
static void xf(float yaw, float k, float x, float y, float z) { X.c = cosf(yaw); X.s = sinf(yaw); X.k = k; X.x = x; X.y = y; X.z = z; }
static float g_ky = 1.0f, g_kxz = 1.0f;   /* squash: extra height / footprint scale of the figure being drawn */
static void tw(const float *l, float *w) {
    w[0] = X.x + (l[0] * X.c - l[2] * X.s) * X.k * g_kxz;
    w[1] = X.y + l[1] * X.k * g_ky;
    w[2] = X.z + (l[0] * X.s + l[2] * X.c) * X.k * g_kxz;
}
/* Lit face from world corners; the normal is turned away from `ctr` (the solid's centre). */
static void face(const float *a, const float *b, const float *c, const float *d, const float *ctr, uint32_t col) {
    float e1[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]}, e2[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]}, n[3], l;
    n[0] = e1[1] * e2[2] - e1[2] * e2[1];
    n[1] = e1[2] * e2[0] - e1[0] * e2[2];
    n[2] = e1[0] * e2[1] - e1[1] * e2[0];
    l = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
    if (l < 1e-9f) return;
    if (n[0] * (a[0] - ctr[0]) + n[1] * (a[1] - ctr[1]) + n[2] * (a[2] - ctr[2]) < 0) l = -l;
    col = lit(col, n[0] / l, n[1] / l, n[2] / l);
    if (d) quad(a, b, c, d, col); else tri(a, b, c, col);
}

/* Tapered box from local p0 to p1: half-width/depth w0,d0 at p0 and w1,d1 at p1; caps bit 1 = p0 end,
 * bit 2 = p1 end (limbs hide their ends in the joints: 8 triangles without caps). */
static void beam(const float *p0, const float *p1, float w0, float d0, float w1, float d1, int caps, uint32_t col) {
    float a[3] = {p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]}, s[3], t[3], l, c[8][3], m[3], ctr[3];
    int i;
    l = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    if (l < 1e-5f) return;
    a[0] /= l; a[1] /= l; a[2] /= l;
    s[0] = 1 - a[0] * a[0]; s[1] = -a[0] * a[1]; s[2] = -a[0] * a[2];
    l = sqrtf(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]);
    if (l < 0.1f) { s[0] = -a[2] * a[0]; s[1] = -a[2] * a[1]; s[2] = 1 - a[2] * a[2]; l = sqrtf(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]); }
    s[0] /= l; s[1] /= l; s[2] /= l;
    t[0] = a[1] * s[2] - a[2] * s[1]; t[1] = a[2] * s[0] - a[0] * s[2]; t[2] = a[0] * s[1] - a[1] * s[0];
    for (i = 0; i < 8; i++) {
        const float *e = (i & 4) ? p1 : p0;
        float w = (i & 4) ? w1 : w0, d = (i & 4) ? d1 : d0;
        float u = (i & 1) ? w : -w, v = (i & 2) ? d : -d;
        m[0] = e[0] + s[0] * u + t[0] * v; m[1] = e[1] + s[1] * u + t[1] * v; m[2] = e[2] + s[2] * u + t[2] * v;
        tw(m, c[i]);
    }
    m[0] = (p0[0] + p1[0]) * 0.5f; m[1] = (p0[1] + p1[1]) * 0.5f; m[2] = (p0[2] + p1[2]) * 0.5f;
    tw(m, ctr);
    face(c[0], c[2], c[6], c[4], ctr, col);
    face(c[1], c[5], c[7], c[3], ctr, col);
    face(c[0], c[4], c[5], c[1], ctr, col);
    face(c[2], c[3], c[7], c[6], ctr, col);
    if (caps & 1) face(c[0], c[1], c[3], c[2], ctr, col);
    if (caps & 2) face(c[4], c[6], c[7], c[5], ctr, col);
}
/* Vertical hexagonal frustum (heads, hair): centre (x, z), radius r0 at y0 and r1 at y1, depth squash dz,
 * top cap always. 16 triangles. */
static void hexp(float x, float z, float y0, float y1, float r0, float r1, float dz, uint32_t col) {
    float lo[6][3], hi[6][3], m[3], ctr[3];
    int i;
    for (i = 0; i < 6; i++) {
        float a = i * (TWO_PI / 6) + 0.5236f, ca = cosf(a), sa = sinf(a) * dz;
        m[0] = x + ca * r0; m[1] = y0; m[2] = z + sa * r0; tw(m, lo[i]);
        m[0] = x + ca * r1; m[1] = y1; m[2] = z + sa * r1; tw(m, hi[i]);
    }
    m[0] = x; m[1] = (y0 + y1) * 0.5f; m[2] = z;
    tw(m, ctr);
    for (i = 0; i < 6; i++) face(lo[i], lo[(i + 1) % 6], hi[(i + 1) % 6], hi[i], ctr, col);
    m[1] = y0 - 1.0f; tw(m, ctr);   /* top: lit as an upward face */
    face(hi[0], hi[1], hi[2], hi[3], ctr, col);
    face(hi[0], hi[3], hi[4], hi[5], ctr, col);
}

/* ---------------------------------------------------------------- people */
typedef struct {
    float hip[2][3], knee[2][3], ankle[2][3], sh[2][3], elbow[2][3], hand[2][3];
    float pelvis[3], neck[3];
    float head_y, head_z, head_turn;     /* head base height / z offset (model space), turn (radians) */
    int feet;                            /* draw shoes (not when they are hidden on pedals) */
} Pose;

static void set3(float *d, float x, float y, float z) { d[0] = x; d[1] = y; d[2] = z; }

/* Walking or jogging at `ph` (radians, one cycle = two steps). The figure is lifted so its lowest foot
 * touches the ground, which gives the step bounce for free. */
static void pose_walk(Pose *p, float ph, int jog) {
    int k;
    float swing = jog ? 0.62f : 0.42f, lean = jog ? 0.10f : 0.02f, lo = 9, lift;
    for (k = 0; k < 2; k++) {
        float sg = k ? 1.0f : -1.0f, q = ph + (k ? 3.14159265f : 0), a = sinf(q) * swing;
        float bend = (jog ? 1.1f : 0.65f) * fmaxf(0.0f, sinf(q + 1.9f)) + 0.08f, b = a - bend;
        float arm = -sinf(q) * (jog ? 0.9f : 0.55f), eb = jog ? 1.35f : 0.35f + 0.15f * fmaxf(0.0f, -sinf(q));
        set3(p->hip[k], sg * 0.105f, 0.88f, 0);
        set3(p->knee[k], sg * 0.11f, 0.88f - 0.44f * cosf(a), -0.44f * sinf(a));
        set3(p->ankle[k], sg * 0.11f, p->knee[k][1] - 0.42f * cosf(b), p->knee[k][2] - 0.42f * sinf(b));
        if (p->ankle[k][1] < lo) lo = p->ankle[k][1];
        set3(p->sh[k], sg * 0.235f, 1.40f, -lean * 0.5f);
        set3(p->elbow[k], sg * 0.26f, 1.40f - 0.27f * cosf(arm), -lean * 0.5f - 0.27f * sinf(arm));
        set3(p->hand[k], sg * 0.25f, p->elbow[k][1] - 0.25f * cosf(arm + eb), p->elbow[k][2] - 0.25f * sinf(arm + eb));
    }
    lift = 0.06f - lo;
    for (k = 0; k < 2; k++) {
        p->hip[k][1] += lift; p->knee[k][1] += lift; p->ankle[k][1] += lift;
        p->sh[k][1] += lift; p->elbow[k][1] += lift; p->hand[k][1] += lift;
        p->sh[k][2] -= lean * 0.5f; p->elbow[k][2] -= lean * 0.5f; p->hand[k][2] -= lean * 0.5f;
    }
    set3(p->pelvis, 0, 0.86f + lift, 0);
    set3(p->neck, 0, 1.44f + lift, -lean * 1.0f);
    p->head_y = 1.48f + lift;
    p->head_z = -lean * 1.1f;
    p->feet = 1;
}

static void pose_sit(Pose *p, int lawn, int phone, float t) {
    int k;
    for (k = 0; k < 2; k++) {
        float sg = k ? 1.0f : -1.0f;
        if (!lawn) {
            set3(p->hip[k], sg * 0.11f, 0.50f, 0.02f);
            set3(p->knee[k], sg * 0.12f, 0.53f, -0.40f);
            set3(p->ankle[k], sg * 0.12f, 0.07f, -0.46f + (k ? 0.06f : 0));
            set3(p->sh[k], sg * 0.235f, 1.02f, 0.06f);
            if (phone) { set3(p->elbow[k], sg * 0.24f, 0.78f, -0.02f); set3(p->hand[k], sg * 0.06f, 0.86f, -0.24f); }
            else { set3(p->elbow[k], sg * 0.26f, 0.76f, -0.06f); set3(p->hand[k], sg * 0.17f, 0.60f, -0.28f); }
        } else {
            set3(p->hip[k], sg * 0.11f, 0.13f, 0.0f);
            set3(p->knee[k], sg * 0.13f, 0.40f, -0.32f);
            set3(p->ankle[k], sg * 0.13f, 0.07f, -0.58f);
            set3(p->sh[k], sg * 0.235f, 0.62f, 0.12f);
            set3(p->elbow[k], sg * 0.27f, 0.36f, 0.24f);
            set3(p->hand[k], sg * 0.28f, 0.05f, 0.33f);
        }
    }
    if (!lawn) { set3(p->pelvis, 0, 0.48f, 0.04f); set3(p->neck, 0, 1.05f, 0.07f); p->head_y = 1.09f; p->head_z = 0.06f; }
    else { set3(p->pelvis, 0, 0.11f, 0.03f); set3(p->neck, 0, 0.66f, 0.14f); p->head_y = 0.70f; p->head_z = 0.13f; }
    p->head_turn = phone ? 0 : 0.5f * sinf(t * 0.37f) * sinf(t * 0.11f);
    p->feet = 1;
}

/* Two-bone leg in the y-z plane, knee bending forward (-z) (as avatar.c). */
static void leg_ik(const float *hip, const float *foot, float l1, float l2, float *knee) {
    float dy = foot[1] - hip[1], dz = foot[2] - hip[2], d = sqrtf(dy * dy + dz * dz), a, b, ux, uy;
    if (d > l1 + l2 - 1e-3f) d = l1 + l2 - 1e-3f;
    if (d < 1e-3f) d = 1e-3f;
    a = (l1 * l1 - l2 * l2 + d * d) / (2 * d);
    b = l1 * l1 - a * a;
    b = b > 0 ? sqrtf(b) : 0;
    uy = dy / d; ux = dz / d;
    knee[0] = hip[0];
    knee[1] = hip[1] + uy * a + ux * b;
    knee[2] = hip[2] + ux * a - uy * b;
    if (knee[2] > hip[2] && knee[2] > foot[2]) { knee[1] = hip[1] + uy * a - ux * b; knee[2] = hip[2] + ux * a + uy * b; }
}

static void pose_bike(Pose *p, float crank) {
    int k;
    for (k = 0; k < 2; k++) {
        float sg = k ? 1.0f : -1.0f, ph = crank + (k ? 3.14159265f : 0);
        set3(p->hip[k], sg * 0.11f, 0.97f, 0.20f);
        set3(p->ankle[k], sg * 0.12f, 0.30f + 0.17f * cosf(ph) + 0.05f, 0.02f - 0.17f * sinf(ph));
        leg_ik(p->hip[k], p->ankle[k], 0.47f, 0.45f, p->knee[k]);
        set3(p->sh[k], sg * 0.22f, 1.40f, -0.04f);
        set3(p->elbow[k], sg * 0.25f, 1.22f, -0.22f);
        set3(p->hand[k], sg * 0.23f, 1.04f, -0.42f);
    }
    set3(p->pelvis, 0, 0.95f, 0.20f);
    set3(p->neck, 0, 1.44f, -0.04f);
    p->head_y = 1.47f;
    p->head_z = -0.09f;
    p->head_turn = 0;
    p->feet = 0;
}

/* Full figure: ~150 triangles (shoes, hands, tapered torso, hexagonal head and hair, eyes). */
static void draw_person(const Look *L, const Pose *p, int eyes) {
    int k;
    uint32_t fore = L->short_sleeves ? L->skin : L->top, shin = L->shorts ? L->skin : L->bottom;
    float hy = p->head_y, hz = p->head_z;
    for (k = 0; k < 2; k++) {
        float toe[3] = {p->ankle[k][0], p->ankle[k][1] - 0.02f, p->ankle[k][2] - 0.20f};
        float heel[3] = {p->ankle[k][0], p->ankle[k][1] - 0.02f, p->ankle[k][2] + 0.04f};
        beam(p->hip[k], p->knee[k], 0.085f, 0.095f, 0.07f, 0.08f, 0, L->bottom);
        beam(p->knee[k], p->ankle[k], 0.068f, 0.075f, 0.05f, 0.055f, 0, shin);
        if (p->feet) beam(heel, toe, 0.058f, 0.045f, 0.06f, 0.04f, 2, L->shoe);
        beam(p->sh[k], p->elbow[k], 0.062f, 0.068f, 0.055f, 0.06f, 1, L->top);
        beam(p->elbow[k], p->hand[k], 0.05f, 0.052f, 0.042f, 0.045f, 0, fore);
        {   /* hand: 1.25x, slightly beyond the forearm */
            float h1[3] = {p->hand[k][0] * 2 - p->elbow[k][0], p->hand[k][1] * 2 - p->elbow[k][1], p->hand[k][2] * 2 - p->elbow[k][2]};
            float hh[3] = {p->hand[k][0] + (h1[0] - p->hand[k][0]) * 0.36f, p->hand[k][1] + (h1[1] - p->hand[k][1]) * 0.36f,
                           p->hand[k][2] + (h1[2] - p->hand[k][2]) * 0.36f};
            beam(p->hand[k], hh, 0.048f, 0.03f, 0.05f, 0.03f, 2, L->skin);
        }
    }
    beam(p->pelvis, p->neck, 0.17f, 0.11f, 0.235f, 0.125f, 3, L->top);   /* torso, waist to shoulders */
    if (L->has_pack) {
        float b0[3] = {0, p->neck[1] - 0.42f, p->pelvis[2] * 0.3f + p->neck[2] * 0.7f + 0.20f};
        float b1[3] = {0, p->neck[1] - 0.06f, p->neck[2] + 0.20f};
        beam(b0, b1, 0.15f, 0.08f, 0.14f, 0.07f, 3, L->pack);
    }
    if (L->phone) {
        float a0[3] = {0, p->hand[0][1] + 0.02f, p->hand[0][2] - 0.03f}, a1[3] = {0, a0[1] + 0.11f, a0[2] - 0.02f};
        beam(a0, a1, 0.035f, 0.01f, 0.035f, 0.01f, 2, HX(0x22252B));
    }
    /* head (turned on its own yaw about the head centre), hair, eyes */
    {
        float save_c = X.c, save_s = X.s, save_x = X.x, save_z = X.z, cx, cz;
        if (p->head_turn != 0) {
            float c0 = cosf(p->head_turn), s0 = sinf(p->head_turn), nc = X.c * c0 - X.s * s0, ns = X.s * c0 + X.c * s0;
            cx = X.x - hz * X.s * X.k; cz = X.z + hz * X.c * X.k;   /* world position of the head axis */
            X.c = nc; X.s = ns;
            X.x = cx + hz * X.s * X.k; X.z = cz - hz * X.c * X.k;
        }
        hexp(0, hz, hy, hy + 0.29f, 0.135f, 0.125f, 1.05f, L->skin);
        switch (L->has_cap ? 5 : L->hair_style) {
        case 0: hexp(0, hz + 0.018f, hy + 0.16f, hy + 0.315f, 0.148f, 0.12f, 1.07f, L->hair); break;     /* short */
        case 1: hexp(0, hz + 0.01f, hy + 0.13f, hy + 0.34f, 0.168f, 0.14f, 1.08f, L->hair); break;      /* curly */
        case 2: {                                                                                     /* long */
            float a[3] = {0, hy + 0.26f, hz + 0.075f}, b[3] = {0, hy - 0.12f, hz + 0.10f};
            hexp(0, hz + 0.018f, hy + 0.17f, hy + 0.315f, 0.148f, 0.12f, 1.07f, L->hair);
            beam(a, b, 0.125f, 0.05f, 0.13f, 0.04f, 2, L->hair);
            break;
        }
        case 3: {                                                                                     /* bun */
            float a[3] = {0, hy + 0.27f, hz + 0.08f}, b[3] = {0, hy + 0.36f, hz + 0.11f};
            hexp(0, hz + 0.018f, hy + 0.17f, hy + 0.31f, 0.147f, 0.12f, 1.07f, L->hair);
            beam(a, b, 0.055f, 0.05f, 0.05f, 0.045f, 2, L->hair);
            break;
        }
        case 4: hexp(0, hz + 0.01f, hy + 0.20f, hy + 0.30f, 0.140f, 0.12f, 1.06f, L->hair); break;     /* buzz */
        default: {                                                                                    /* cap */
            float a[3] = {0, hy + 0.205f, hz - 0.06f}, b[3] = {0, hy + 0.19f, hz - 0.27f};
            if (L->has_cap == 2) { a[2] = hz + 0.06f; b[2] = hz + 0.26f; }
            hexp(0, hz + 0.01f, hy + 0.19f, hy + 0.33f, 0.150f, 0.11f, 1.07f, L->cap);
            beam(a, b, 0.105f, 0.012f, 0.10f, 0.012f, 2, L->cap);
            break;
        }
        }
        if (eyes) {
            float y0 = hy + 0.135f, y1 = hy + 0.175f, z = hz - 0.136f;
            uint32_t ec = HX(0x2A2220);
            for (k = 0; k < 2; k++) {
                float sg = k ? 1.0f : -1.0f, l0[3] = {sg * 0.035f, y0, z}, l1[3] = {sg * 0.065f, y0, z}, l2[3] = {sg * 0.065f, y1, z},
                      l3[3] = {sg * 0.035f, y1, z}, w0[3], w1[3], w2[3], w3[3];
                tw(l0, w0); tw(l1, w1); tw(l2, w2); tw(l3, w3);
                quad(w0, w1, w2, w3, ec);
            }
        }
        X.c = save_c; X.s = save_s; X.x = save_x; X.z = save_z;
    }
}

/* Bicycle (48 triangles): hexagonal wheels as flat discs, five frame tubes. */
static void draw_bike(uint32_t frame, float spin) {
    static const float RW = 0.34f;
    float wc[2][3] = {{0, RW, 0.53f}, {0, RW, -0.53f}};
    float crank[3] = {0, 0.30f, 0.02f}, seat[3] = {0, 0.90f, 0.20f}, hb[3] = {0, 0.62f, -0.46f}, ht[3] = {0, 0.94f, -0.42f};
    float st[3] = {0, 0.86f, 0.17f}, bar0[3] = {-0.25f, 1.03f, -0.44f}, bar1[3] = {0.25f, 1.03f, -0.44f};
    uint32_t tire = lit(HX(0x2A2A2E), 0.6f, 0.3f, 0.0f), metal = HX(0xA8AAAE);
    int w, i;
    for (w = 0; w < 2; w++) {
        float p[6][3];
        for (i = 0; i < 6; i++) {
            float a = spin + i * (TWO_PI / 6), l[3] = {0, wc[w][1] + cosf(a) * RW, wc[w][2] + sinf(a) * RW};
            tw(l, p[i]);
        }
        quad(p[0], p[1], p[2], p[3], tire);
        quad(p[0], p[3], p[4], p[5], tire);
    }
    beam(crank, seat, 0.028f, 0.028f, 0.028f, 0.028f, 0, frame);
    beam(crank, hb, 0.032f, 0.032f, 0.032f, 0.032f, 0, frame);
    beam(st, ht, 0.028f, 0.028f, 0.028f, 0.028f, 0, frame);
    beam(hb, wc[1], 0.022f, 0.025f, 0.022f, 0.025f, 0, metal);
    beam(crank, wc[0], 0.02f, 0.026f, 0.02f, 0.026f, 0, frame);
    beam(bar0, bar1, 0.016f, 0.016f, 0.016f, 0.016f, 0, metal);
}

/* Dog (~72 triangles) at the current transform: body, neck, head with snout and ears, four legs, tail. */
static void draw_dog(uint32_t col, float ph, float moving) {
    float body0[3] = {0, 0.50f, 0.25f}, body1[3] = {0, 0.53f, -0.21f}, n0[3] = {0, 0.53f, -0.19f}, n1[3] = {0, 0.69f, -0.29f};
    float h0[3] = {0, 0.71f, -0.25f}, h1[3] = {0, 0.66f, -0.49f};
    float t0[3] = {0, 0.55f, 0.25f}, t1[3] = {0.07f * sinf(ph * 4.0f), 0.74f + 0.03f * sinf(ph * 3.0f), 0.36f};
    uint32_t leg = scale_c(col, 0.88f, 0.88f, 0.9f);
    int k;
    beam(body0, body1, 0.085f, 0.11f, 0.095f, 0.12f, 3, col);
    beam(n0, n1, 0.055f, 0.06f, 0.05f, 0.055f, 0, col);
    beam(h0, h1, 0.075f, 0.075f, 0.05f, 0.045f, 2, col);
    for (k = 0; k < 2; k++) {   /* ears */
        float sg = k ? 1.0f : -1.0f, e0[3] = {sg * 0.035f, 0.76f, -0.26f}, e1[3] = {sg * 0.075f, 0.85f, -0.29f}, e2[3] = {sg * 0.06f, 0.75f, -0.33f}, a[3], b[3], c[3];
        tw(e0, a); tw(e1, b); tw(e2, c);
        tri(a, b, c, lit(scale_c(col, 0.8f, 0.8f, 0.82f), sg * 0.7f, 0.5f, 0));
    }
    beam(t0, t1, 0.025f, 0.03f, 0.018f, 0.02f, 0, col);
    for (k = 0; k < 4; k++) {
        float sx = (k & 1) ? 0.06f : -0.06f, z = k < 2 ? -0.16f : 0.19f, sw = moving * 0.4f * sinf(ph + ((k == 0 || k == 3) ? 0 : 3.14159f));
        float a[3] = {sx, 0.48f, z}, b[3] = {sx, 0.02f, z - 0.46f * sinf(sw)};
        b[1] = 0.48f - 0.46f * cosf(sw);
        beam(a, b, 0.03f, 0.035f, 0.025f, 0.028f, 0, leg);
    }
}

/* Impostor (12 triangles): six camera-facing quads; legs scissor along the walking direction. */
static void bb(const float *base, const float *R, float x0, float x1, float y0, float y1, float dx1, uint32_t col) {
    y0 *= g_ky; y1 *= g_ky; x0 *= g_kxz; x1 *= g_kxz;
    float a[3] = {base[0] + R[0] * x0, base[1] + y0, base[2] + R[2] * x0}, b[3] = {base[0] + R[0] * x1, base[1] + y0, base[2] + R[2] * x1};
    float c[3] = {base[0] + R[0] * (x1 + dx1), base[1] + y1, base[2] + R[2] * (x1 + dx1)}, d[3] = {base[0] + R[0] * (x0 + dx1), base[1] + y1, base[2] + R[2] * (x0 + dx1)};
    quad(a, b, c, d, col);
}
static void draw_impostor(const Npc *n, const float *eye) {
    const Look *L = &n->look;
    float base[3] = {n->x, n->y, n->z}, R[3], vx = eye[0] - n->x, vz = eye[2] - n->z, l = sqrtf(vx * vx + vz * vz) + 1e-4f, k = L->scale;
    float fwd = sinf(n->yaw) * (-vz / l) + -cosf(n->yaw) * (vx / l);   /* forward projected on the screen right */
    float sw = (n->kind == NK_WALK || n->kind == NK_DOG || n->kind == NK_JOG || n->kind == NK_MAIL) ? sinf(n->phase) * 0.22f * fwd : 0;
    uint32_t top = lit(L->top, vx / l, 0.2f, vz / l), bot = lit(L->bottom, vx / l, 0.1f, vz / l), sk = lit(L->skin, vx / l, 0.2f, vz / l);
    uint32_t hair = lit(L->has_cap ? L->cap : L->hair, vx / l, 0.5f, vz / l);
    R[0] = -vz / l; R[1] = 0; R[2] = vx / l;
    if (n->kind == NK_SIT || n->kind == NK_LAWN) {
        float y = n->kind == NK_SIT ? 0.0f : -0.38f;
        bb(base, R, -0.15f * k, 0.15f * k, 0.08f * k, (0.55f + y * 0.3f) * k, 0, bot);
        bb(base, R, -0.23f * k, 0.23f * k, (0.48f + y) * k, (1.06f + y) * k, 0, top);
        bb(base, R, -0.12f * k, 0.12f * k, (1.08f + y) * k, (1.37f + y) * k, 0, sk);
        bb(base, R, -0.14f * k, 0.14f * k, (1.27f + y) * k, (1.40f + y) * k, 0, hair);
        return;
    }
    if (n->kind == NK_BIKE) {
        float wf = fwd * 0.53f;
        uint32_t tire = HX(0x2A2A2E);
        bb(base, R, wf - 0.3f, wf + 0.3f, 0.04f, 0.64f, 0, tire);
        bb(base, R, -wf - 0.3f, -wf + 0.3f, 0.04f, 0.64f, 0, tire);
        bb(base, R, -0.12f * k, 0.12f * k, 0.45f * k, 0.97f * k, 0, bot);
        bb(base, R, -0.22f * k, 0.22f * k, 0.95f * k, 1.45f * k, -fwd * 0.12f, top);
        bb(base, R, -0.12f * k, 0.12f * k, 1.47f * k, 1.76f * k, 0, sk);
        bb(base, R, -0.14f * k, 0.14f * k, 1.66f * k, 1.80f * k, 0, hair);
        return;
    }
    bb(base, R, (-0.15f - sw) * k, (-0.02f - sw) * k, 0, 0.9f * k, sw * 2 * k, bot);
    bb(base, R, (0.02f + sw) * k, (0.15f + sw) * k, 0, 0.9f * k, -sw * 2 * k, bot);
    bb(base, R, -0.25f * k, 0.25f * k, 0.86f * k, 1.44f * k, 0, top);
    bb(base, R, -0.125f * k, 0.125f * k, 1.47f * k, 1.77f * k, 0, sk);
    bb(base, R, -0.145f * k, 0.145f * k, 1.66f * k, 1.80f * k, 0, hair);
    if (n->kind == NK_DOG) {
        float d[3] = {n->dx, n->y, n->dz};
        uint32_t dc = lit(n->dog_col, vx / l, 0.3f, vz / l);
        bb(d, R, -0.32f, 0.32f, 0.02f, 0.52f, 0, dc);
    } else bb(base, R, -0.09f * k, 0.09f * k, 0.86f * k, 0.90f * k, 0, bot);   /* belt: keeps 12 */
}

/* Blob shadow under a figure (hexagon, blended). */
static void shadow(float x, float y, float z, float r, float sz) {
    float c[3] = {x, y + 0.03f, z}, p[6][3];
    int i;
    for (i = 0; i < 6; i++) {
        float a = i * (TWO_PI / 6);
        p[i][0] = x + cosf(a) * r; p[i][1] = y + 0.03f; p[i][2] = z + sinf(a) * r * sz;
    }
    for (i = 0; i < 6; i++) btri(c, p[i], p[(i + 1) % 6], 0x50281e1eu);
}

/* ---------------------------------------------------------------- world queries
 * Every query of one am_update goes through a small lookup memo (cc_get scans WC_SLOTS slots), and the
 * collider rings of each chunk are bucketed once into a coarse grid so a probe tests only the rings near
 * it. The memo is reset at the start of each update (chunks stream between updates); the ring index is
 * keyed by the chunk's slot, cell and collider array and rebuilt (at most one chunk per update) when the
 * chunk changes. Fixed static storage: nothing is allocated per frame. */
#define LK_N 12
#define RI_N 6                 /* indexed chunks */
#define RI_G 8                 /* grid cells per chunk side (16 m for 128 m chunks) */
#define RI_POOL 3072           /* ring references per indexed chunk */
#define RI_PAD 1.6f            /* largest probe pad + step: rings are listed in every cell their padded bbox touches */
#define COORD_MAX 1.0e6f       /* beyond this no chunk index is computed (and nothing is loaded) */
static struct { int cx, cz; WChunk *w; } g_lk[LK_N];
static int g_nlk, g_lk_next, g_ri_builds;
typedef struct {
    const WChunk *w;
    const WCol *cols;
    int cx, cz, ncols, ok, stamp;
    uint16_t start[RI_G * RI_G + 1];
    uint16_t ref[RI_POOL];
} RingIndex;
static RingIndex g_ri[RI_N];
static int g_ri_stamp;

static WChunk *chunk_at(int cx, int cz) {
    int i;
    WChunk *w = NULL;
    for (i = 0; i < g_nlk; i++)
        if (g_lk[i].cx == cx && g_lk[i].cz == cz) return g_lk[i].w;
    for (i = 0; i < WC_SLOTS; i++) {   /* cc_get, counting the slots it visits */
        A.st.slot_visits++;
        if (A.cc->slot[i].used && A.cc->slot[i].cx == cx && A.cc->slot[i].cz == cz) { w = &A.cc->slot[i]; break; }
    }
    A.st.lookups++;
    i = g_nlk < LK_N ? g_nlk++ : (g_lk_next++ % LK_N);
    g_lk[i].cx = cx; g_lk[i].cz = cz; g_lk[i].w = w;
    return w;
}
static WChunk *chunk_at_cb(void *u, int cx, int cz) { (void)u; return chunk_at(cx, cz); }
static int in_range(float x, float z) { return fabsf(x) < COORD_MAX && fabsf(z) < COORD_MAX; }   /* also false for NaN */
static WChunk *chunk_of(float x, float z) {
    int cs = A.cc->chunk_size;
    if (!in_range(x, z)) return NULL;
    return chunk_at((int)floorf(x / cs), (int)floorf(z / cs));
}

static int ri_cell(float v, float o, float cs) {
    int c = (int)floorf((v - o) * (RI_G / cs));
    return c < 0 ? 0 : c >= RI_G ? RI_G - 1 : c;
}
static void ri_build(RingIndex *ix, const WChunk *w, float cs) {
    int count[RI_G * RI_G], pass, i, gx, gz, total = 0;
    float ox = w->cx * cs, oz = w->cz * cs;
    ix->w = w; ix->cols = w->cols; ix->ncols = w->ncols; ix->cx = w->cx; ix->cz = w->cz; ix->ok = 0;
    if (w->ncols > 0xffff) return;
    memset(count, 0, sizeof(count));
    for (i = 0; i < w->ncols; i++) {
        const PRing *r = &w->cols[i];
        int a = ri_cell(r->x0 - RI_PAD, ox, cs), b = ri_cell(r->x1 + RI_PAD, ox, cs);
        int c = ri_cell(r->z0 - RI_PAD, oz, cs), d = ri_cell(r->z1 + RI_PAD, oz, cs);
        for (gz = c; gz <= d; gz++) for (gx = a; gx <= b; gx++) count[gz * RI_G + gx]++;
        total += (b - a + 1) * (d - c + 1);
        if (total > RI_POOL) return;   /* too many: linear walk for this chunk */
    }
    for (pass = 0, ix->start[0] = 0; pass < RI_G * RI_G; pass++) ix->start[pass + 1] = (uint16_t)(ix->start[pass] + count[pass]);
    memset(count, 0, sizeof(count));
    for (i = 0; i < w->ncols; i++) {
        const PRing *r = &w->cols[i];
        int a = ri_cell(r->x0 - RI_PAD, ox, cs), b = ri_cell(r->x1 + RI_PAD, ox, cs);
        int c = ri_cell(r->z0 - RI_PAD, oz, cs), d = ri_cell(r->z1 + RI_PAD, oz, cs);
        for (gz = c; gz <= d; gz++)
            for (gx = a; gx <= b; gx++) {
                int k = gz * RI_G + gx;
                ix->ref[ix->start[k] + count[k]++] = (uint16_t)i;
            }
    }
    ix->ok = 1;
}
/* Ring candidates near (x, z) in chunk w: *list = NULL means "all rings 0..n-1". */
static int ring_candidates(const WChunk *w, float x, float z, const uint16_t **list) {
    int i, lru = 0;
    float cs = (float)A.cc->chunk_size;
    *list = NULL;
    if (w->ncols < 8) return w->ncols;          /* not worth indexing */
    for (i = 0; i < RI_N; i++) {
        RingIndex *ix = &g_ri[i];
        if (ix->w == w && ix->cols == w->cols && ix->ncols == w->ncols && ix->cx == w->cx && ix->cz == w->cz) {
            ix->stamp = ++g_ri_stamp;
            if (!ix->ok) return w->ncols;
            {
                int k = ri_cell(z, w->cz * cs, cs) * RI_G + ri_cell(x, w->cx * cs, cs);
                *list = ix->ref + ix->start[k];
                return ix->start[k + 1] - ix->start[k];
            }
        }
        if (ix->stamp < g_ri[lru].stamp) lru = i;
    }
    if (g_ri_builds > 0) return w->ncols;      /* one build per update keeps the cost flat */
    g_ri_builds++;
    A.st.index_builds++;
    ri_build(&g_ri[lru], w, cs);
    g_ri[lru].stamp = ++g_ri_stamp;
    return ring_candidates(w, x, z, list);
}

static float gnd(float x, float z) { return A.ground ? A.ground(x, z) : 0; }
static int paved(float x, float z) {
    if (!A.cc || !in_range(x, z)) return 0;
    A.st.probes++;
    return cc_is_paved_via(A.cc, x, z, chunk_at_cb, NULL);
}
static int loaded(float x, float z) { return A.cc && chunk_of(x, z) != NULL; }
/* Inside a collider of the chunk at (x, z), grown by `pad` metres (buildings, cars, trunks, bins). */
static int blocked(float x, float z, float pad) {
    int i, n;
    const uint16_t *list;
    WChunk *w;
    if (!A.cc) return 0;
    w = chunk_of(x, z);
    if (!w) return 1;
    n = ring_candidates(w, x, z, &list);
    for (i = 0; i < n; i++) {
        const PRing *r = &w->cols[list ? list[i] : i];
        A.st.ring_tests++;
        if (x < r->x0 - pad || x > r->x1 + pad || z < r->z0 - pad || z > r->z1 + pad) continue;
        if (phys_in_ring(r, x, z)) return 1;
        if (pad > 0 && (phys_in_ring(r, x + pad, z) || phys_in_ring(r, x - pad, z) || phys_in_ring(r, x, z + pad) ||
                        phys_in_ring(r, x, z - pad)))
            return 1;
    }
    return 0;
}
static int walkable(float x, float z) { return paved(x, z) && !blocked(x, z, 0.4f); }
static int lawn(float x, float z) { return loaded(x, z) && !paved(x, z) && !blocked(x, z, 1.5f); }

/* Segments a-b and c-d cross (proper or touching). */
static int seg_cross(float ax, float az, float bx, float bz, float cx, float cz, float dx, float dz) {
    float d1 = (bx - ax) * (cz - az) - (bz - az) * (cx - ax), d2 = (bx - ax) * (dz - az) - (bz - az) * (dx - ax);
    float d3 = (dx - cx) * (az - cz) - (dz - cz) * (ax - cx), d4 = (dx - cx) * (bz - cz) - (dz - cz) * (bx - cx);
    return ((d1 > 0) != (d2 > 0) || d1 == 0 || d2 == 0) && ((d3 > 0) != (d4 > 0) || d3 == 0 || d4 == 0) &&
           !(d1 == 0 && d2 == 0);   /* collinear: treat as not crossing (the distance test catches it) */
}
/* Can a figure step from (x0, z0) to (x1, z1)? The segment must cross no collider edge, the end must be
 * outside every collider and not move closer than `pad` to one, and stay on the paved ground unless it
 * already left it (recovering). Tested against the rings of both ends' chunks. */
#define STEP_PAD 0.3f
static int step_ok_chunk(const WChunk *w, float x0, float z0, float x1, float z1) {
    int i, n, k;
    const uint16_t *list;
    float bx0 = fminf(x0, x1) - STEP_PAD, bx1 = fmaxf(x0, x1) + STEP_PAD, bz0 = fminf(z0, z1) - STEP_PAD, bz1 = fmaxf(z0, z1) + STEP_PAD;
    n = ring_candidates(w, x1, z1, &list);
    for (i = 0; i < n; i++) {
        const PRing *r = &w->cols[list ? list[i] : i];
        A.st.ring_tests++;
        if (bx1 < r->x0 || bx0 > r->x1 || bz1 < r->z0 || bz0 > r->z1) continue;
        if (phys_in_ring(r, x1, z1)) return 0;
        for (k = 0; k < r->n; k++) {
            int j = k + 1 == r->n ? 0 : k + 1;
            if (seg_cross(x0, z0, x1, z1, r->xz[2 * k], r->xz[2 * k + 1], r->xz[2 * j], r->xz[2 * j + 1])) return 0;
        }
        {
            float d1 = phys_ring_dist(r, x1, z1);
            if (d1 < STEP_PAD && d1 < phys_ring_dist(r, x0, z0)) return 0;
        }
    }
    return 1;
}
/* `paint`: stay on the paved ground paint too (the wandering movers); path followers only avoid walls. */
static int step_ok(float x0, float z0, float x1, float z1, int paint) {
    WChunk *a, *b;
    if (!A.cc) return 1;
    if (!in_range(x1, z1)) return 0;
    a = chunk_of(x0, z0); b = chunk_of(x1, z1);
    if (!b) return 0;
    if (!step_ok_chunk(b, x0, z0, x1, z1)) return 0;
    if (a && a != b && !step_ok_chunk(a, x0, z0, x1, z1)) return 0;
    return !paint || paved(x1, z1) || !paved(x0, z0);
}
/* Move toward (x1, z1); a blocked step slides along x or z, else stays. 1 = moved as asked. */
static int try_move(Npc *n, float x1, float z1) {
    int paint = !n->route;
    A.st.steps++;
    if (step_ok(n->x, n->z, x1, z1, paint)) { n->x = x1; n->z = z1; return 1; }
    A.st.steps_blocked++;
    if (step_ok(n->x, n->z, x1, n->z, paint)) n->x = x1;
    else if (step_ok(n->x, n->z, n->x, z1, paint)) n->z = z1;
    return 0;
}

/* ---------------------------------------------------------------- data */
/* One ambient.json point list. Each row must be an array of exactly `fields` finite numbers, with the
 * position inside the zone's chunk range (plus a chunk), and per set: benches/picnic yaw within
 * +-720 degrees (stored as radians), fountains radius in (0, 50] and kind 0 or 1, flags kind 0 or 1.
 * Anything else is skipped (and counted). Walks the sibling list directly (json_at is a list walk). */
enum { PS_SEAT, PS_FOUNT, PS_FLAG };
static int load_points(const JNode *arr, APt *out, int max, int set, int *rejected) {
    int n = 0, fields = set == PS_FOUNT ? 4 : 3;
    const JNode *it;
    if (!arr || arr->type != J_ARR) return 0;
    for (it = arr->child; it && n < max; it = it->next) {
        double v[4];
        const JNode *f;
        int i = 0;
        if (it->type != J_ARR || it->n != fields) { (*rejected)++; continue; }
        for (f = it->child; f && i < 4; f = f->next, i++) {
            if (f->type != J_NUM || !isfinite(f->num)) break;
            v[i] = f->num;
        }
        if (i != fields || f) { (*rejected)++; continue; }
        if (!(v[0] >= A.xmin && v[0] <= A.xmax && v[1] >= A.zmin && v[1] <= A.zmax)) { (*rejected)++; continue; }
        if (set == PS_SEAT) {
            if (!(fabs(v[2]) <= 720.0)) { (*rejected)++; continue; }
            out[n].a = wrapa((float)v[2] * DEG);
            out[n].k = 0;
        } else if (set == PS_FOUNT) {
            if (!(v[2] > 0 && v[2] <= 50.0) || !(v[3] == 0.0 || v[3] == 1.0)) { (*rejected)++; continue; }
            out[n].a = (float)v[2];
            out[n].k = (int)v[3];
        } else {
            if (!(v[2] == 0.0 || v[2] == 1.0)) { (*rejected)++; continue; }
            out[n].a = 0;
            out[n].k = (int)v[2];
        }
        out[n].x = (float)v[0];
        out[n].z = (float)v[1];
        n++;
    }
    return n;
}

/* The newer ambient.json lists (FORMATS.md): rows of `fields` finite numbers (2..4): x, z, then a yaw in
 * degrees (|yaw| <= 720, stored as radians), then an integer kind 0..kmax. Same checks as load_points.
 * parse_row: 1 if row `it` is valid (filled into *o, kind k_store without a kind field). */
static int parse_row(const JNode *it, int fields, int kmax, int k_store, APt *o) {
    double v[4] = {0, 0, 0, 0};
    const JNode *f;
    int i = 0;
    if (it->type != J_ARR || it->n != fields) return 0;
    for (f = it->child; f && i < 4; f = f->next, i++) {
        if (f->type != J_NUM || !isfinite(f->num)) break;
        v[i] = f->num;
    }
    if (i != fields || f) return 0;
    if (!(v[0] >= A.xmin && v[0] <= A.xmax && v[1] >= A.zmin && v[1] <= A.zmax)) return 0;
    if (fields >= 3 && !(fabs(v[2]) <= 720.0)) return 0;
    if (fields >= 4 && !(v[3] >= 0 && v[3] <= kmax && v[3] == floor(v[3]))) return 0;
    o->x = (float)v[0];
    o->z = (float)v[1];
    o->a = fields >= 3 ? wrapa((float)v[2] * DEG) : 0;
    o->k = fields >= 4 ? (int)v[3] : k_store;
    return 1;
}
/* Appends the valid rows after `n` existing points (up to max); returns the new count. */
static int load_rows(const JNode *arr, APt *out, int n, int max, int fields, int kmax, int k_store, int *rejected) {
    const JNode *it;
    if (!arr || arr->type != J_ARR) return n;
    for (it = arr->child; it && n < max; it = it->next) {
        if (parse_row(it, fields, kmax, k_store, &out[n])) n++;
        else (*rejected)++;
    }
    return n;
}

/* ambient.json "pois" [x, z, kind] (entrances, cafes, bike racks, drinking water; on walk nodes): walkers
 * pause at the nav node there as at a fountain. The node flags live in the loaded nav.bin image, which is
 * our own allocation. */
static int mark_pois(const JNode *arr, int *rejected) {
    const JNode *it;
    int n = 0;
    if (!arr || arr->type != J_ARR || !A.nav.ok) return 0;
    for (it = arr->child; it; it = it->next) {
        APt p;
        int v;
        if (!parse_row(it, 3, 0, 0, &p)) { (*rejected)++; continue; }
        v = nav_nearest(&A.nav, p.x, p.z, NAV_MODE_WALK, 3.0f);
        if (v >= 0) { ((NavNode *)A.nav.node)[v].flags |= NAV_NF_POI; n++; }
    }
    return n;
}

/* Zone seed from the origin: quantized to 1e-5 degree in signed 32-bit integers (in range after the
 * clamp, so the conversion is defined for western and southern coordinates), mixed as unsigned and never
 * zero (xorshift has a fixed point at zero). */
uint32_t am_zone_seed(double lat, double lon) {
    int32_t qa, qo;
    uint32_t s;
    if (!isfinite(lat)) lat = 0;
    if (!isfinite(lon)) lon = 0;
    lat = lat < -90 ? -90 : lat > 90 ? 90 : lat;
    lon = lon < -180 ? -180 : lon > 180 ? 180 : lon;
    qa = (int32_t)(lat * 1e5);
    qo = (int32_t)(lon * 1e5);
    s = 0x9E3779B9u ^ (uint32_t)qa ^ ((uint32_t)qo << 7);
    return s ? s : 0x6D2B79F5u;
}

void am_begin(const ZoneInfo *z, ChunkCache *cc, AmGroundFn ground) {
    char rel[200];
    size_t sz;
    char *text;
    const char *env = getenv("PN_AMBIENT");
    int i;
    nav_free(&A.nav);
    memset(&A, 0, sizeof(A));
    A.on = AMBIENT_DEFAULT && g_app.cfg.ambient;
    A.night_override = -1;
    if (env) A.on = atoi(env) != 0;
    A.demo = getenv("PN_AMB_DEMO") ? atoi(getenv("PN_AMB_DEMO")) : 0;
    A.audit = getenv("PN_AMB_AUDIT") ? atoi(getenv("PN_AMB_AUDIT")) : 0;
    g_budget = getenv("PN_AMB_BUDGET") ? atoi(getenv("PN_AMB_BUDGET")) : TRI_BUDGET_DEF;
    if (g_budget < 0 || g_budget > 2400) g_budget = TRI_BUDGET_DEF;
    if (!z || !A.on) { A.on = 0; return; }
    A.cc = cc;
    A.ground = ground;
    A.lift = z->paint_lift_m;
    A.rng = am_zone_seed(z->origin_lat, z->origin_lon);
    {   /* ambient.json points must lie in the zone's chunk range, give or take a chunk */
        float cs = (float)(z->chunk_size > 0 ? z->chunk_size : 128);
        A.xmin = (z->chunk_range[0] - 1) * cs; A.zmin = (z->chunk_range[1] - 1) * cs;
        A.xmax = (z->chunk_range[2] + 2) * cs; A.zmax = (z->chunk_range[3] + 2) * cs;
        if (A.xmin < -COORD_MAX) A.xmin = -COORD_MAX;
        if (A.zmin < -COORD_MAX) A.zmin = -COORD_MAX;
        if (A.xmax > COORD_MAX) A.xmax = COORD_MAX;
        if (A.zmax > COORD_MAX) A.zmax = COORD_MAX;
    }
    A.kind = strstr(z->style, "florida") ? ZK_FLORIDA : strstr(z->style, "midwest") || !strcmp(z->category, "home") ? ZK_MIDWEST : ZK_CAMPUS;
    A.squirrels = strstr(z->id, "stanford") != NULL || !strcmp(z->style, "stanford");
    for (i = 0; i < 3; i++) A.accent[i] = HX(ACCENT[A.kind][i]);
    if (A.kind == ZK_CAMPUS && !A.squirrels)       /* other universities: their own two colours */
        for (i = 0; i < g_app.nuni; i++)
            if (g_app.uni[i].zone == (int)(z - g_app.zones) && g_app.uni[i].color) {
                A.accent[0] = g_app.uni[i].color | 0xff000000u;
                if (g_app.uni[i].color2) A.accent[2] = g_app.uni[i].color2 | 0xff000000u;
            }
    A.wind = rnd2(0, TWO_PI);
    A.students = A.kind == ZK_CAMPUS ? 0.8f : 0.0f;
    A.morning_force = getenv("PN_AMB_MORNING") ? atoi(getenv("PN_AMB_MORNING")) : -1;   /* 1/0: sprinklers on/off (captures) */
    if (!getenv("PN_AMB_NAV") || atoi(getenv("PN_AMB_NAV")) != 0) {   /* PN_AMB_NAV=0: the old wandering, for comparisons */
        snprintf(rel, sizeof(rel), "%snav.bin", z->dir);
        text = plat_load_file(app_path(rel), &sz);
        if (text && !nav_load(&A.nav, text, sz)) plat_free_aligned(text);
    }
    snprintf(rel, sizeof(rel), "%sambient.json", z->dir);
    text = plat_load_file(app_path(rel), &sz);
    if (text) {
        JDoc d;
        if (json_parse(&d, text) == 0) {
            const JNode *fmt = d.root && d.root->type == J_OBJ ? json_get(d.root, "format") : NULL;
            if (fmt && fmt->type == J_NUM && fmt->num == 1.0) {   /* docs/FORMATS.md: format 1 */
                A.nbench = load_points(json_get(d.root, "benches"), A.bench, MAX_PTS, PS_SEAT, &A.stats.rejected);
                A.npicnic = load_points(json_get(d.root, "picnic"), A.picnic, MAX_PTS, PS_SEAT, &A.stats.rejected);
                A.nfount = load_points(json_get(d.root, "fountains"), A.fount, 64, PS_FOUNT, &A.stats.rejected);
                A.nflag = load_points(json_get(d.root, "flags"), A.flag, 16, PS_FLAG, &A.stats.rejected);
                /* generated where OSM is sparse (tools/zone_ambient.py): drawn here, not baked in the pack */
                A.nbench = load_rows(json_get(d.root, "benches_gen"), A.bench, A.nbench, MAX_PTS, 3, 0, 1, &A.stats.rejected);
                A.nflag = load_rows(json_get(d.root, "flags_gen"), A.flag, A.nflag, 20, 2, 0, 2, &A.stats.rejected);
                A.nplay = load_rows(json_get(d.root, "play"), A.play, 0, MAX_PLAY, 4, 1, 0, &A.stats.rejected);
                A.nbikes = load_rows(json_get(d.root, "bikes"), A.bikes, 0, MAX_PROP, 4, 1, 0, &A.stats.rejected);
                A.nsprink = load_rows(json_get(d.root, "sprinklers"), A.sprink, 0, MAX_PROP, 3, 0, 0, &A.stats.rejected);
                A.npool = load_rows(json_get(d.root, "pool"), A.pool, 0, 8, 4, 1, 0, &A.stats.rejected);
                A.npoi = mark_pois(json_get(d.root, "pois"), &A.stats.rejected);
                {
                    const JNode *life = json_get(d.root, "life"), *v;
                    if (life && life->type == J_OBJ) {
                        v = json_get(life, "students");
                        if (v && v->type == J_NUM && v->num >= 0 && v->num <= 1) A.students = (float)v->num;
                        v = json_get(life, "mail");
                        if (v && v->type == J_NUM) A.mail = v->num != 0;
                    }
                }
                if (A.stats.rejected) plat_log("ambient: %d invalid ambient.json rows skipped", A.stats.rejected);
            } else plat_log("ambient: %sambient.json: unsupported format, ignored", z->dir);
            json_free(&d);
        }
        plat_free_aligned(text);
    }
    plat_log("ambient: %s kind %d, %d benches, %d picnic, %d fountains, %d flags, %d play, %d bikes, %d sprinklers, %d pool, %d pois, students %.2f%s, nav %d nodes %d chains%s",
             z->id, A.kind, A.nbench, A.npicnic, A.nfount, A.nflag, A.nplay, A.nbikes, A.nsprink, A.npool, A.npoi, A.students,
             A.mail ? ", mail" : "", A.nav.nn, A.nav.nc, A.nav.ok && A.nav.left ? " (left traffic)" : "");
}

void am_end(void) { A.on = 0; A.cc = NULL; nav_free(&A.nav); }
void am_set_night(float k) { A.night_override = k < 0 ? -1 : k > 1 ? 1 : k; }

/* ---------------------------------------------------------------- spawning */
/* School colours on a campus: the two of tools/universities.yaml (accent 0 and 2); elsewhere any accent. */
static uint32_t school_col(void) { return A.kind == ZK_CAMPUS ? A.accent[rnd() < 0.6f ? 0 : 2] : A.accent[rndi(3)]; }
static void make_look(Look *L, int kind) {
    uint32_t acc = A.accent[rndi(3)];
    float r = rnd();
    /* campus: students (backpacks, school colours) at the campus's share, the rest staff and visitors */
    int student = A.kind == ZK_CAMPUS && kind != NK_JOG && rnd() < A.students;
    memset(L, 0, sizeof(*L));
    L->skin = HX(SKIN[rndi(6)]);
    L->hair = HX(HAIR[rnd() < 0.08f ? 5 : rndi(5)]);
    L->hair_style = (uint8_t)rndi(5);
    L->top = r < 0.5f ? acc : HX(NEUTRAL[rndi(4)]);
    L->bottom = rnd() < 0.55f ? HX(0x3B5B8C) : rnd() < 0.5f ? HX(0x2B2D33) : HX(0xBDB09A);   /* denim, charcoal, khaki */
    L->shoe = rnd() < 0.5f ? HX(0xE9E4D8) : A.accent[rndi(3)];
    L->short_sleeves = rnd() < 0.55f;
    L->shorts = rnd() < 0.3f;
    L->scale = rnd2(0.93f, 1.07f);
    if (A.kind == ZK_CAMPUS && kind != NK_JOG) {
        if (student) { if (rnd() < 0.45f) L->top = school_col(); }
        else {
            L->top = HX(NEUTRAL[rndi(4)]);
            L->shorts = 0;
            L->short_sleeves = rnd() < 0.35f;
            if (rnd() < 0.3f) L->hair = HX(HAIR[5]);       /* older staff and visitors */
        }
    }
    if (kind == NK_WALK || kind == NK_BIKE) {
        L->has_pack = A.kind == ZK_CAMPUS ? student && rnd() < 0.75f : 0;
        L->pack = rnd() < 0.5f ? HX(NEUTRAL[rndi(4)]) : A.accent[rndi(3)];
    }
    if (rnd() < 0.18f) { L->has_cap = rnd() < 0.7f ? 1 : 2; L->cap = rnd() < 0.5f ? (student ? school_col() : A.accent[rndi(3)]) : HX(NEUTRAL[rndi(4)]); }
    if (kind == NK_JOG) {
        L->top = rnd() < 0.7f ? A.accent[rndi(3)] : HX(0xE9E4D8);
        L->bottom = HX(0x2B2D33);
        L->shorts = 1;
        L->short_sleeves = 1;
        L->shoe = A.accent[rndi(3)];
        if (L->hair_style == 2) L->hair_style = 3;   /* long hair tied up */
    }
    if (kind == NK_SIT || kind == NK_LAWN) L->phone = rnd() < 0.35f;
    if (kind == NK_CATCH) { L->shorts = rnd() < 0.6f; L->short_sleeves = 1; L->has_pack = 0; L->phone = 0; }
    if (kind == NK_MAIL) {   /* letter carrier: light blue shirt, navy shorts, satchel, sun hat */
        L->top = HX(0x9DB4CC); L->bottom = HX(0x26344F); L->shorts = 1; L->short_sleeves = 1;
        L->shoe = HX(0x22201E); L->has_pack = 1; L->pack = HX(0x5A4632);
        L->has_cap = 1; L->cap = HX(0x2C3A57); L->phone = 0;
    }
    {   /* per-instance jitter: value +-6% (ART.md 1.6) */
        float k = rnd2(0.94f, 1.06f);
        L->top = scale_c(L->top, k, k, k);
        L->bottom = scale_c(L->bottom, k, k, k);
    }
}

/* Where to try a spawn (angle about the player, distance). First fill: mostly inside the camera's view,
 * 8-45 m. Later: out of view (behind or beside the camera) 22-50 m, or at the far edge in view, where a
 * newcomer is a 12-triangle impostor a few pixels tall. */
static void spawn_spot(int fill, float *a, float *d) {   /* fill 2: out of view only (a respawn) */
    float fwd = atan2f(A.pz - A.ez, A.px - A.ex), r = rnd();
    if (fill == 2) { *a = fwd + 3.14159f + rnd2(-1.9f, 1.9f); *d = rnd2(22, 50); }
    else if (fill) { *a = r < 0.65f ? fwd + rnd2(-0.8f, 0.8f) : rnd2(0, TWO_PI); *d = rnd2(8, 45); }
    else if (r < 0.6f) { *a = fwd + 3.14159f + rnd2(-1.9f, 1.9f); *d = rnd2(22, 50); }
    else { *a = fwd + rnd2(-0.8f, 0.8f); *d = rnd2(50, 58); }
}

/* Another person within 6 m: spread people out instead of spawning them in clumps. */
static int crowded(float x, float z) {
    int i;
    for (i = 0; i < MAX_NPC; i++)
        if (A.npc[i].used && (A.npc[i].x - x) * (A.npc[i].x - x) + (A.npc[i].z - z) * (A.npc[i].z - z) < 36.0f) return 1;
    return 0;
}

static int spawn_nav(Npc *n, int kind, int fill);
static void init_mover(Npc *n, int kind, float x, float z, float yaw) {
    memset(n, 0, sizeof(*n));
    n->used = 1; n->kind = kind; n->seat = -1; n->rc = -1;
    n->x = x; n->z = z; n->y = gnd(x, z);
    n->yaw = n->want_yaw = yaw;
    n->speed = kind == NK_BIKE ? rnd2(3.8f, 5.2f) : kind == NK_JOG ? rnd2(2.6f, 3.2f) : kind == NK_DOG ? rnd2(1.0f, 1.25f) :
               kind == NK_MAIL ? rnd2(1.05f, 1.2f) : rnd2(1.15f, 1.45f);
    n->phase = rnd2(0, TWO_PI);
    n->turn_bias = rnd2(-0.3f, 0.3f);
    make_look(&n->look, kind);
    n->bike_col = rnd() < 0.5f ? A.accent[rndi(3)] : HX(NEUTRAL[rndi(4)]);
    n->dog_col = HX(DOG[rndi(4)]);
    n->dx = x + sinf(yaw) * 1.4f; n->dz = z - cosf(yaw) * 1.4f; n->dyaw = yaw;
}

/* Start a mover on the pavement 20-58 m away (closer on the first fill), facing along the paved ground.
 * With a nav graph movers start on it instead (and only there). */
static int spawn_mover(Npc *n, int kind, int fill) {
    int tries;
    if (A.nav.ok) return spawn_nav(n, kind, fill);
    for (tries = 0; tries < 4; tries++) {
        float a, d, x, z, y0 = rnd2(0, TWO_PI);
        spawn_spot(fill, &a, &d);
        x = A.px + cosf(a) * d; z = A.pz + sinf(a) * d;
        int k;
        if (!walkable(x, z) || crowded(x, z)) continue;
        for (k = 0; k < 8; k++) {
            float yaw = y0 + k * (TWO_PI / 8);
            if (walkable(x + sinf(yaw) * 3, z - cosf(yaw) * 3) && walkable(x + sinf(yaw) * 6, z - cosf(yaw) * 6)) {
                init_mover(n, kind, x, z, yaw);
                return 1;
            }
        }
    }
    return 0;
}

static int spawn_sitter(Npc *n, int fill) {
    int tries;
    for (tries = 0; tries < 6; tries++) {
        int pic = A.npicnic && (!A.nbench || rnd() < 0.4f), i, s;
        const APt *p;
        float lx, lz, yaw, c, sn, d;
        if (!A.nbench && !A.npicnic) break;
        i = rndi(pic ? A.npicnic : A.nbench);
        p = pic ? &A.picnic[i] : &A.bench[i];
        d = sqrtf((p->x - A.px) * (p->x - A.px) + (p->z - A.pz) * (p->z - A.pz));
        if (d > 58 || d < (fill ? 6 : 26) || !loaded(p->x, p->z)) continue;
        s = rndi(pic ? 4 : 2);
        if (A.seat_used[(pic ? MAX_PTS * 2 : 0) + i * 2 + (pic ? i * 2 : 0) + s]) continue;
        if (pic) { lx = (s & 1) ? 0.45f : -0.45f; lz = (s & 2) ? 0.675f : -0.675f; yaw = p->a + ((s & 2) ? 0 : 3.14159265f); }
        else { lx = s ? 0.42f : -0.42f; lz = 0.0f; yaw = p->a; }
        c = cosf(p->a); sn = sinf(p->a);
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = NK_SIT;
        n->seat = (pic ? MAX_PTS * 2 : 0) + i * 2 + (pic ? i * 2 : 0) + s;
        A.seat_used[n->seat] = 1;
        n->x = p->x + lx * c - lz * sn;
        n->z = p->z + lx * sn + lz * c;
        n->y = gnd(p->x, p->z) - A.lift;   /* the bench stands on the terrain, under the paint lift */
        n->yaw = n->want_yaw = yaw;
        n->phase = rnd2(0, 100);
        make_look(&n->look, NK_SIT);
        return 1;
    }
    return 0;
}

static int spawn_lawn_sitter(Npc *n, int fill) {
    int tries;
    for (tries = 0; tries < 4; tries++) {
        float a, d, x, z;
        spawn_spot(fill, &a, &d);
        x = A.px + cosf(a) * d; z = A.pz + sinf(a) * d;
        if (crowded(x, z) || !lawn(x, z) || !(paved(x + 5, z) || paved(x - 5, z) || paved(x, z + 5) || paved(x, z - 5))) continue;
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = NK_LAWN; n->seat = -1;
        n->x = x; n->z = z; n->y = gnd(x, z);
        n->yaw = n->want_yaw = rnd2(0, TWO_PI);
        n->phase = rnd2(0, 100);
        make_look(&n->look, NK_LAWN);
        return 1;
    }
    return 0;
}

/* A pair playing catch on a park or pitch spot (ambient.json "play"): two people 9-14 m apart along the
 * spot's long axis throwing a frisbee (kind 0) or a ball (kind 1) back and forth. x/z is the pair's
 * centre, yaw the axis, phase the flight clock (one throw per AM_THROW_S), seat the spot kind. */
#define AM_THROW_S 1.6f
static int spawn_catch(Npc *n, int fill) {
    int tries;
    if (!A.nplay) return 0;
    for (tries = 0; tries < 4; tries++) {
        const APt *p = &A.play[rndi(A.nplay)];
        float d = sqrtf((p->x - A.px) * (p->x - A.px) + (p->z - A.pz) * (p->z - A.pz));
        int i, busy = 0;
        if (d > 58 || d < (fill ? 10 : 24) || !loaded(p->x, p->z)) continue;
        for (i = 0; i < MAX_NPC; i++)
            if (A.npc[i].used && A.npc[i].kind == NK_CATCH && fabsf(A.npc[i].x - p->x) < 1 && fabsf(A.npc[i].z - p->z) < 1) busy = 1;
        if (busy) continue;
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = NK_CATCH; n->seat = -1;
        n->x = p->x; n->z = p->z; n->y = gnd(p->x, p->z);
        n->yaw = n->want_yaw = p->a;
        n->speed = p->k == 1 ? rnd2(10, 13) : rnd2(9, 12);   /* the gap between the two (m) */
        n->phase = rnd2(0, 10);
        n->rkind = p->k;                                      /* 0 frisbee, 1 ball */
        n->bike_col = p->k ? HX(0xE9E4D8) : school_col();     /* frisbee in school colours */
        make_look(&n->look, NK_CATCH);
        make_look(&n->look2, NK_CATCH);
        return 1;
    }
    return 0;
}
/* The two players' feet (i 0/1) and where the thrown thing is (0..1 of the flight, + height). */
static void catch_pos(const Npc *n, int i, float *x, float *z) {
    float h = n->speed * 0.5f * (i ? 1.0f : -1.0f);
    *x = n->x + sinf(n->yaw) * h; *z = n->z - cosf(n->yaw) * h;
}

/* ---------------------------------------------------------------- squash (Crossy Road style)
 * The player's car (or a moving bike) running over a walker or cyclist flattens them like a pancake:
 * over AM_SQ_FLAT s the figure goes to 6 % of its height and 140 % of its footprint, lying along the
 * vehicle's travel direction with a dust puff; it stays flat until AM_SQ_HOLD, pops up with a stretch
 * (130 % tall, then 100 %) and walks on 35 % faster. Only free-roam movers; at most AM_SQ_MAX flat. */
#define AM_SQ_FLAT 0.08f
#define AM_SQ_HOLD 3.0f
#define AM_SQ_END 3.3f
#define AM_SQ_MAX 8
void am_squash_scale(float t, float *ky, float *kxz) {
    float u;
    if (t <= 0 || t >= AM_SQ_END) { *ky = 1; *kxz = 1; return; }
    if (t < AM_SQ_FLAT) { u = t / AM_SQ_FLAT; *ky = 1.0f - 0.94f * u; *kxz = 1.0f + 0.4f * u; }
    else if (t < AM_SQ_HOLD) { *ky = 0.06f; *kxz = 1.4f; }
    else if (t < AM_SQ_HOLD + 0.12f) { u = (t - AM_SQ_HOLD) / 0.12f; *ky = 0.06f + 1.24f * u; *kxz = 1.4f - 0.5f * u; }
    else { u = (t - AM_SQ_HOLD - 0.12f) / (AM_SQ_END - AM_SQ_HOLD - 0.12f); *ky = 1.3f - 0.3f * u; *kxz = 0.9f + 0.1f * u; }
}
int am_squash_check(float x, float z, float yaw_deg, float half_w, float half_l, float speed) {
    float fx = sinf(yaw_deg * DEG), fz = -cosf(yaw_deg * DEG);
    int i, flat = 0, hits = 0;
    if (!A.on || !(speed > AM_SQ_MIN_SPEED)) return 0;
    for (i = 0; i < MAX_NPC; i++) flat += A.npc[i].used && A.npc[i].sq_t > 0;
    for (i = 0; i < MAX_NPC && flat < AM_SQ_MAX; i++) {
        Npc *n = &A.npc[i];
        float dx, dz, along, lat;
        if (!n->used || n->sq_t > 0 || n->fade > 0) continue;
        if (n->kind == NK_SIT || n->kind == NK_LAWN || n->kind == NK_CATCH) continue;   /* seated, playing: not on the road */
        dx = n->x - x; dz = n->z - z;
        along = dx * fx + dz * fz; lat = dx * -fz + dz * fx;
        if (fabsf(along) > half_l + 0.25f || fabsf(lat) > half_w + 0.25f) continue;
        n->sq_t = 1e-4f;
        n->yaw = n->want_yaw = yaw_deg * DEG;
        n->wait = 0;
        flat++; hits++;
    }
    return hits;
}
int am_squash_pops(void) { int k = A.sq_pops; A.sq_pops = 0; return k; }

static void free_npc(Npc *n) {
    if (n->seat >= 0) A.seat_used[n->seat] = 0;
    n->used = 0;
}

/* ---------------------------------------------------------------- path following (nav.bin)
 * A mover on the graph holds its current chain's points in travel order (rp, rn points, aiming at
 * index ri) and steers straight at the next point, shifted sideways by its own lane: the cyclist's lane
 * offset (right of travel, left in left-traffic zones), a walker's small personal offset, and the local
 * avoidance offset (the player, other people, small props). At the chain's end node it picks the next
 * chain (no U-turns except at dead ends), sometimes pausing at a bench or a POI first. A mover that makes
 * less than AM_STUCK_M of progress in AM_STUCK_S is re-routed to the nearest node; still stuck, it fades
 * out and respawns out of view. Costs per mover and update: a few multiplies, one collider-checked step,
 * a prop probe every AM_PROBE_S (more only when that probe is blocked). */
#define AM_STUCK_S 2.0f
#define AM_STUCK_M 0.3f
#define AM_FADE_S 0.6f
#define AM_PROBE_S 0.3f
static float g_pts[NAV_MAX_PTS * 2];

static int nav_mode_of(int kind) { return kind == NK_BIKE ? NAV_MODE_BIKE : NAV_MODE_WALK; }
static int chain_ok(int kind, const NavChain *c, int from) {
    int k = nav_kind(c);
    if (kind == NK_BIKE) return k == NAV_BIKE && (!(nav_flags(c) & NAV_EF_ONEWAY) || c->a == from);
    return k == NAV_WALK || k == NAV_CROSS;
}
static float chain_weight(const Npc *n, const NavChain *c, float turn_cos) {
    int k = nav_kind(c), f = nav_flags(c);
    float w = 1.0f;
    if (n->kind == NK_BIKE) return 0.3f + 0.85f * (1.0f + turn_cos);   /* cyclists mostly ride on */
    if (k == NAV_CROSS) w = n->kind == NK_WALK ? 0.45f : 0.3f;
    else if (n->kind == NK_DOG && A.kind != ZK_CAMPUS) w = (f & (NAV_EF_SIDEWALK | NAV_EF_DERIVED)) ? 3.0f : 0.6f;   /* the street sidewalk */
    else if (n->kind == NK_DOG) w = (f & (NAV_EF_PATH | NAV_EF_LAWN)) ? 3.0f : 0.7f;
    else if (n->kind == NK_MAIL) w = (f & (NAV_EF_SIDEWALK | NAV_EF_DERIVED)) ? 4.0f : 0.25f;
    else if (n->kind == NK_JOG && (f & NAV_EF_STEPS)) w = 0.1f;
    return w * (0.55f + 0.45f * (1.0f + turn_cos));
}
static float lane_of(const Npc *n) {
    float l;
    if (n->rkind != NAV_BIKE) return 0;
    l = n->rwidth * 0.25f;                     /* half the half-width: the middle of the lane */
    l = l < 0.6f ? 0.6f : l > 2.5f ? 2.5f : l;
    return A.nav.left ? -l : l;
}
static void route_set(Npc *n, int ci, int from) {
    const NavChain *c = &A.nav.chain[ci];
    n->rn = nav_chain_pts(&A.nav, ci, from, n->rp);
    n->rc = ci; n->ri = 1;
    n->rnode = c->a == from ? c->b : c->a;
    n->rkind = nav_kind(c); n->rflags = nav_flags(c); n->rwidth = c->width * 0.25f;
    n->route = 1;
}
/* Head for node v from where the mover stands (spawn by placement, re-route). */
static void route_to_node(Npc *n, int v) {
    n->rp[0] = n->x; n->rp[1] = n->z; n->rp[2] = nav_nx(&A.nav, v); n->rp[3] = nav_nz(&A.nav, v);
    n->rn = 2; n->ri = 1; n->rc = -1; n->rnode = v; n->route = 1;
    n->rkind = n->kind == NK_BIKE ? NAV_BIKE : NAV_WALK; n->rflags = 0;
    if (n->rwidth <= 0) n->rwidth = n->kind == NK_BIKE ? 6.0f : 2.0f;
}
/* At the end node: choose the next chain. 0 = nowhere to go. */
static int route_next(Npc *n) {
    int v = n->rnode, cand[16], nc = 0, i;
    float w[16], tot = 0, ix = n->rp[2 * (n->rn - 1)] - n->rp[2 * (n->rn - 2)], iz = n->rp[2 * (n->rn - 1) + 1] - n->rp[2 * (n->rn - 2) + 1];
    float il = sqrtf(ix * ix + iz * iz) + 1e-4f;
    uint32_t k, s = A.nav.adj_start[v], e = A.nav.adj_start[v + 1];
    for (k = s; k < e && nc < 16; k++) {
        int ci = A.nav.adj[k], np;
        const NavChain *c = &A.nav.chain[ci];
        float ox, oz, ol;
        if (ci == n->rc || !chain_ok(n->kind, c, v)) continue;
        np = nav_chain_pts(&A.nav, ci, v, g_pts);
        if (np < 2) continue;
        ox = g_pts[2] - g_pts[0]; oz = g_pts[3] - g_pts[1]; ol = sqrtf(ox * ox + oz * oz) + 1e-4f;
        cand[nc] = ci;
        w[nc] = chain_weight(n, c, (ix * ox + iz * oz) / (il * ol));
        tot += w[nc++];
    }
    if (!nc) {   /* dead end: back the way it came, if that is allowed */
        if (n->rc >= 0 && chain_ok(n->kind, &A.nav.chain[n->rc], v)) { route_set(n, n->rc, v); return 1; }
        return 0;
    }
    {
        float r = rnd() * tot;
        for (i = 0; i < nc - 1 && r >= w[i]; i++) r -= w[i];
    }
    route_set(n, cand[i], v);
    return 1;
}
static int reroute(Npc *n) {
    int v = nav_nearest(&A.nav, n->x, n->z, nav_mode_of(n->kind), 40.0f);
    A.st.reroutes++;
    if (v < 0) return 0;
    n->lat = n->avoid = n->dodge = 0;
    route_to_node(n, v);
    return 1;
}

/* Start a mover on the graph: near a spawn spot, on a random point of a chain it may use. */
static int spawn_nav(Npc *n, int kind, int fill) {
    int tries;
    for (tries = 0; tries < 5; tries++) {
        float a, d, x, z, px, pz, t, sx, sz, sl, dd, off;
        int v, deg, ci, np, sg, pick, k;
        spawn_spot(fill, &a, &d);
        x = A.px + cosf(a) * d; z = A.pz + sinf(a) * d;
        v = nav_nearest(&A.nav, x, z, nav_mode_of(kind), 24.0f);
        if (v < 0) continue;
        deg = nav_degree(&A.nav, v);
        for (pick = -1, k = 0; k < deg && pick < 0; k++) {
            int cj = A.nav.adj[A.nav.adj_start[v] + (uint32_t)((k + rndi(deg)) % deg)];
            if (chain_ok(kind, &A.nav.chain[cj], v)) pick = cj;
        }
        if (pick < 0) continue;
        ci = pick;
        np = nav_chain_pts(&A.nav, ci, v, g_pts);
        if (np < 2) continue;
        sg = rndi(np - 1); t = rnd();
        sx = g_pts[2 * sg + 2] - g_pts[2 * sg]; sz = g_pts[2 * sg + 3] - g_pts[2 * sg + 1];
        sl = sqrtf(sx * sx + sz * sz);
        if (sl < 0.2f) continue;
        init_mover(n, kind, 0, 0, atan2f(sx, -sz));
        route_set(n, ci, v);
        n->ri = sg + 1;
        n->lat = kind == NK_BIKE ? rnd2(-0.2f, 0.2f) : rnd2(-0.35f, 0.35f);
        off = n->lat + lane_of(n);
        px = g_pts[2 * sg] + sx * t - sz / sl * off; pz = g_pts[2 * sg + 1] + sz * t + sx / sl * off;
        dd = sqrtf((px - A.px) * (px - A.px) + (pz - A.pz) * (pz - A.pz));
        if (dd < (fill == 1 ? 6.0f : 18.0f) || dd > 62.0f || !loaded(px, pz) || blocked(px, pz, 0.4f) || crowded(px, pz)) {
            n->used = 0;
            continue;
        }
        n->x = px; n->z = pz; n->y = gnd(px, pz);
        n->dx = px + sinf(n->yaw) * 1.4f; n->dz = pz - cosf(n->yaw) * 1.4f;
        n->vcur = n->speed; n->st_x = px; n->st_z = pz;
        A.st.nav_spawns++;
        return 1;
    }
    return 0;
}

/* The mover's lateral avoidance target: away from the player and other people ahead on its line, and
 * around a collider (small props are not cut out of the graph) found by a probe ahead. */
static float avoid_target(Npc *n, float ux, float uz, float *slow, float dt) {
    float want = 0, rx = -uz, rz = ux, lim;
    int i;
    *slow = 1;
    for (i = -1; i < MAX_NPC; i++) {
        const Npc *o = i < 0 ? NULL : &A.npc[i];
        float ox, oz, ah, la;
        if (o && (o == n || !o->used || o->fade > 0)) continue;
        ox = (o ? o->x : A.px) - n->x; oz = (o ? o->z : A.pz) - n->z;
        ah = ox * ux + oz * uz; la = ox * rx + oz * rz;
        if (ah <= 0 || ah > 3.5f || fabsf(la) > 1.1f) continue;
        want += (la > 0 ? -1.1f : 1.1f) * (1.15f - ah / 3.5f);
        if (ah < 1.5f && (i < 0 || n->kind != NK_BIKE)) *slow = i < 0 ? 0.35f : 0.5f;
        if (i < 0 && ah < 1.5f) n->slowed = 1;
    }
    n->dodge_t -= dt;
    if (n->dodge_t <= 0) {   /* probe ahead on the current offset for a prop in the way */
        float look = n->kind == NK_BIKE ? 3.0f : 1.6f, cur = n->avoid;
        n->dodge_t = AM_PROBE_S;
        if (blocked(n->x + ux * look + rx * cur, n->z + uz * look + rz * cur, 0.3f)) {
            static const float TRY[4] = {0.9f, -0.9f, 1.6f, -1.6f};
            int k;
            n->dodge = 0;
            for (k = 0; k < 4; k++)
                if (!blocked(n->x + ux * look + rx * (cur + TRY[k]), n->z + uz * look + rz * (cur + TRY[k]), 0.3f)) { n->dodge = TRY[k]; break; }
            n->dodge_t = 1.0f;
        } else if (n->dodge != 0 && fabsf(n->avoid - n->dodge) < 0.1f) n->dodge *= 0.5f;
    }
    want += n->dodge;
    lim = n->kind == NK_BIKE ? 1.2f : 0.5f * n->rwidth + 0.6f;
    lim = lim < 0.7f ? 0.7f : lim > 1.8f ? 1.8f : lim;
    return want < -lim ? -lim : want > lim ? lim : want;
}

static void update_nav(Npc *n, float dt, float d) {
    float ux, uz, tx, tz, dx, dz, dist, slow, vt, rate, sx, sz, sl, off;
    int guard;
    if (n->fade > 0) {   /* stuck for good: fading out, then a fresh start out of view */
        n->fade -= dt;
        if (n->fade <= 0) { int k = n->kind; free_npc(n); spawn_nav(n, k, 2); }
        return;
    }
    if (n->wait > 0) {   /* pausing at a bench or a POI */
        n->wait -= dt;
        n->st_t = 0; n->st_x = n->x; n->st_z = n->z;
        return;
    }
    for (guard = 0;; guard++) {   /* aim a look-ahead along the current segment, on the lane; pass finished segments */
        float ax = n->rp[2 * n->ri - 2], az = n->rp[2 * n->ri - 1], pr, look = n->kind == NK_BIKE ? 3.0f : 1.2f;
        sx = n->rp[2 * n->ri] - ax; sz = n->rp[2 * n->ri + 1] - az;
        sl = sqrtf(sx * sx + sz * sz);
        if (sl < 1e-3f) { sx = sinf(n->yaw); sz = -cosf(n->yaw); sl = 1; }
        pr = ((n->x - ax) * sx + (n->z - az) * sz) / sl;   /* progress along the segment */
        off = n->lat + n->avoid + lane_of(n);
        {
            float at = pr + look > sl ? sl : pr + look < 0 ? 0 : pr + look;
            tx = ax + sx / sl * at - sz / sl * off; tz = az + sz / sl * at + sx / sl * off;
        }
        dx = tx - n->x; dz = tz - n->z; dist = sqrtf(dx * dx + dz * dz);
        if (guard >= 3 || pr < sl - (n->kind == NK_BIKE ? 1.2f : 0.5f)) break;
        if (++n->ri < n->rn) continue;
        {   /* at the end node: maybe a pause, then the next chain */
            int nf = A.nav.node[n->rnode].flags;
            if (n->kind == NK_WALK && (nf & (NAV_NF_BENCH | NAV_NF_POI)) && rnd() < 0.35f) n->wait = rnd2(4, 9);
            else if (n->kind == NK_DOG && (n->rflags & NAV_EF_LAWN) && rnd() < 0.15f) n->wait = rnd2(2, 5);
            else if (n->kind == NK_MAIL && rnd() < 0.6f) n->wait = rnd2(2, 4);   /* a mailbox */
            if (!route_next(n)) { n->ri = n->rn - 1; n->st_n = n->st_n < 1 ? 1 : n->st_n; n->st_t = AM_STUCK_S; break; }
            if (n->wait > 0) return;
        }
    }
    ux = dist > 1e-4f ? dx / dist : sx / sl; uz = dist > 1e-4f ? dz / dist : sz / sl;
    n->slowed = 0;
    {
        float at = avoid_target(n, ux, uz, &slow, dt), dv = at - n->avoid, m = 1.5f * dt;
        n->avoid += dv > m ? m : dv < -m ? -m : dv;
    }
    vt = n->speed * slow;
    if (n->kind == NK_BIKE && (A.nav.node[n->rnode].flags & NAV_NF_JUNCTION)) {   /* slow into a junction */
        float ex = n->rp[2 * (n->rn - 1)] - n->x, ez = n->rp[2 * (n->rn - 1) + 1] - n->z;
        if (ex * ex + ez * ez < 81.0f) vt *= 0.5f;
    }
    {
        float dv = vt - n->vcur, m = (n->kind == NK_BIKE ? 1.6f : 2.5f) * dt;
        n->vcur += dv > m ? m : dv < -m ? -m : dv;
    }
    if (d < 1.1f) {   /* never stand inside the player */
        float px = n->x - A.px, pz = n->z - A.pz;
        try_move(n, A.px + px / (d + 1e-4f) * 1.1f, A.pz + pz / (d + 1e-4f) * 1.1f);
    }
    {
        float step = n->vcur * dt;
        if (step > dist + 0.5f) step = dist + 0.5f;
        if (step > 0) try_move(n, n->x + ux * step, n->z + uz * step);
    }
    n->want_yaw = atan2f(ux, -uz);
    {
        float dy = wrapa(n->want_yaw - n->yaw);
        rate = (n->kind == NK_BIKE ? 2.4f : 4.0f) * dt;
        n->yaw = wrapa(n->yaw + (dy > rate ? rate : dy < -rate ? -rate : dy));
    }
    n->phase += n->vcur * dt * (n->kind == NK_BIKE ? TWO_PI / 4.2f : n->kind == NK_JOG ? TWO_PI / 1.9f : TWO_PI / 1.35f);
    /* stuck recovery: progress over each AM_STUCK_S window (not while the player holds it up) */
    n->st_t += dt;
    if (n->slowed) { n->st_t = 0; n->st_x = n->x; n->st_z = n->z; }
    if (n->st_t >= AM_STUCK_S) {
        float mx = n->x - n->st_x, mz = n->z - n->st_z;
        if (mx * mx + mz * mz < AM_STUCK_M * AM_STUCK_M) {
            if (++n->st_n == 1) { if (!reroute(n)) n->st_n = 2; }
            if (n->st_n >= 2) { n->fade = AM_FADE_S; A.st.fades++; }
        } else n->st_n = 0;
        n->st_t = 0; n->st_x = n->x; n->st_z = n->z;
    }
}

static void populate(int fill) {
    int want[NK_N] = {0}, have[NK_N] = {0}, i, j, k, total = 0;
    float dens = 1.0f - 0.75f * A.night;
    if (A.kind == ZK_CAMPUS) {
        want[NK_WALK] = 6; want[NK_BIKE] = 2; want[NK_SIT] = (A.nbench + A.npicnic) ? 2 : 0; want[NK_LAWN] = 1;
        want[NK_CATCH] = A.nplay && A.night < 0.3f;
    } else {   /* suburb: joggers, an occasional dog walker, kids playing catch in the park, the mail */
        want[NK_JOG] = 2; want[NK_DOG] = 1; want[NK_WALK] = 1; want[NK_BIKE] = 1;
        want[NK_CATCH] = A.nplay && A.night < 0.3f;
        want[NK_MAIL] = A.mail && A.night < 0.2f;
    }
    for (k = 0; k < NK_N; k++) want[k] = (int)(want[k] * dens + 0.5f);
    for (i = 0; i < MAX_NPC; i++) if (A.npc[i].used) { have[A.npc[i].kind]++; total++; }
    A.st.populates++;
    if (fill) A.st.fill_populates++;
    for (j = 0; j < NK_N; j++) {
        /* after the fill: one attempt per call, and the next call starts at the kind after the one tried
         * (placed or not), so an unplaceable kind cannot starve the kinds behind it */
        k = fill ? j : (A.next_kind + j) % NK_N;
        if (have[k] >= want[k] || total >= MAX_NPC) continue;
        for (i = 0; i < MAX_NPC && A.npc[i].used; i++) {}
        if (i == MAX_NPC) return;
        A.st.spawn_attempts++;
        if (k == NK_SIT) spawn_sitter(&A.npc[i], fill);
        else if (k == NK_LAWN) spawn_lawn_sitter(&A.npc[i], fill);
        else if (k == NK_CATCH) spawn_catch(&A.npc[i], fill);
        else spawn_mover(&A.npc[i], k, fill);
        if (!fill) { A.next_kind = (k + 1) % NK_N; return; }
        if (A.npc[i].used) total++;
    }
}

/* Capture aid: a row of every kind of figure 4-9 m ahead of the player (facing yaw `fy`), standing still
 * but animated, plus a flock and a squirrel. */
static void demo_lineup(float fy) {
    static const int K[6] = {NK_WALK, NK_JOG, NK_BIKE, NK_DOG, NK_LAWN, NK_SIT};
    float fx = sinf(fy), fz = -cosf(fy), rx = cosf(fy), rz = sinf(fy);
    int i;
    for (i = 0; i < 6; i++) {
        Npc *n = &A.npc[i];
        float side = (i - 2.5f) * 1.5f, ahead = 4.5f + (i & 1) * 1.5f;
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = K[i]; n->seat = -1;
        n->x = A.px + fx * ahead + rx * side; n->z = A.pz + fz * ahead + rz * side; n->y = gnd(n->x, n->z);
        n->yaw = n->want_yaw = fy + (A.demo == 3 ? 1.5708f : 3.14159f + (i - 2.5f) * 0.5f);   /* 3: side view */
        n->speed = K[i] == NK_BIKE ? 4.5f : K[i] == NK_JOG ? 2.9f : 1.3f;
        n->phase = i * 1.3f;
        make_look(&n->look, K[i]);
        n->bike_col = A.accent[i % 3];
        n->dog_col = HX(DOG[i % 4]);
        n->dx = n->x + sinf(n->yaw) * 1.4f; n->dz = n->z - cosf(n->yaw) * 1.4f; n->dyaw = n->yaw;
        if (K[i] == NK_SIT) { n->kind = NK_LAWN; n->look.phone = 1; }
    }
    {   /* a pair playing catch across the view, further out; and the mail carrier in suburbs */
        Npc *n = &A.npc[6];
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = NK_CATCH; n->seat = -1;
        n->x = A.px + fx * 11.0f; n->z = A.pz + fz * 11.0f; n->y = gnd(n->x, n->z);
        n->yaw = n->want_yaw = fy + 1.5708f;
        n->speed = 8.0f; n->phase = 0.9f; n->rkind = A.kind == ZK_CAMPUS ? 0 : 1;
        n->bike_col = A.kind == ZK_CAMPUS ? school_col() : HX(0xE9E4D8);
        make_look(&n->look, NK_CATCH);
        make_look(&n->look2, NK_CATCH);
        if (A.kind != ZK_CAMPUS) {
            n = &A.npc[7];
            memset(n, 0, sizeof(*n));
            n->used = 1; n->kind = NK_MAIL; n->seat = -1;
            n->x = A.px + fx * 5.0f + rx * 4.5f; n->z = A.pz + fz * 5.0f + rz * 4.5f; n->y = gnd(n->x, n->z);
            n->yaw = n->want_yaw = fy + 3.14159f - 0.6f; n->speed = 1.1f; n->phase = 0.4f;
            make_look(&n->look, NK_MAIL);
        }
    }
    {
        Flock *f = &A.flock[0];
        memset(f, 0, sizeof(*f));
        f->used = 1; f->x = A.px + fx * 3.0f - rx * 3.5f; f->z = A.pz + fz * 3.0f - rz * 3.5f; f->y = gnd(f->x, f->z); f->n = 6;
        for (i = 0; i < f->n; i++) {
            Bird *b = &f->b[i];
            b->ox = rnd2(-1, 1); b->oz = rnd2(-1, 1); b->yaw = rnd2(0, TWO_PI); b->peck = rnd2(0, 3); b->hop = 9;
            b->col = HX(i & 1 ? 0x8C90A0 : 0x8A6A4C); b->wing = HX(i & 1 ? 0x6E7282 : 0x6B5038);
        }
    }
    {
        Squirrel *q = &A.sq[0];
        memset(q, 0, sizeof(*q));
        q->used = 1; q->x = A.px + fx * 3.2f + rx * 3.2f; q->z = A.pz + fz * 3.2f + rz * 3.2f; q->y = gnd(q->x, q->z);
        q->yaw = fy + 2.0f; q->t = 99; q->tx = q->x + 3; q->tz = q->z; q->col = HX(0x9C6A44);
    }
}

/* ---------------------------------------------------------------- update */
/* Steering replans are the expensive part of an update (up to ten headings, two pavement + collider
 * probes each), so each update allows at most AM_STEERS_PER_UPDATE of them and AM_STEER_PROBES walkable
 * probes in all; a mover over the budget keeps its heading and replans on a later update. The NPC loop
 * starts at a rotating index so the budget is shared fairly. */
static int g_steers_left, g_steer_probes_left;
static int steer_walkable(float x, float z) { g_steer_probes_left--; return walkable(x, z); }
static void steer(Npc *n) {
    static const float TRY[] = {0, 0.4f, -0.4f, 0.8f, -0.8f, 1.3f, -1.3f, 1.9f, -1.9f, 3.14159f};
    float look = n->kind == NK_BIKE ? 5.0f : 2.6f, best = n->yaw;
    int k, flip = rnd() < 0.5f, found = 0;
    float base = n->yaw + n->turn_bias * 0.15f;
    g_steers_left--;
    A.st.steers++;
    for (k = 0; k < 10; k++) {
        float a = base + (flip ? -TRY[k] : TRY[k]);
        if (g_steer_probes_left < 2) { n->think = 0.05f; return; }   /* out of budget: finish next time */
        if (steer_walkable(n->x + sinf(a) * look, n->z - cosf(a) * look) &&
            steer_walkable(n->x + sinf(a) * look * 0.5f, n->z - cosf(a) * look * 0.5f)) {
            best = a; found = 1;
            break;
        }
    }
    if (!found) best = n->yaw + 3.14159f;
    if (rnd() < 0.05f) n->turn_bias = rnd2(-0.4f, 0.4f);
    n->want_yaw = best;
}

static void dog_follow(Npc *n, float dt) {   /* the dog trots ahead on its leash, sniffing left and right */
    float fx = sinf(n->yaw), fz = -cosf(n->yaw), v = n->vcur;
    float tx = n->x + fx * 1.5f + cosf(n->yaw) * 0.45f * sinf(A.t * 0.7f + n->phase * 0.05f);
    float tz = n->z + fz * 1.5f + sinf(n->yaw) * 0.45f * sinf(A.t * 0.7f + n->phase * 0.05f);
    float ex = tx - n->dx, ez = tz - n->dz, el = sqrtf(ex * ex + ez * ez), mv = fminf(el, (v * 1.3f + el * 1.5f) * dt);
    if (el > 1e-3f) {
        n->dx += ex / el * mv; n->dz += ez / el * mv;
        n->dyaw = wrapa(n->dyaw + wrapa(atan2f(ex, -ez) - n->dyaw) * fminf(1.0f, 6.0f * dt));
    }
    n->dphase += (mv / (dt + 1e-5f)) * dt * TWO_PI / 0.55f;
}

static void update_npc(Npc *n, float dt) {
    float dx = n->x - A.px, dz = n->z - A.pz, d2 = dx * dx + dz * dz, d = sqrtf(d2);
    if (d > NPC_DESPAWN_M || (A.cc && !loaded(n->x, n->z))) { free_npc(n); return; }
    if (n->kind == NK_SIT || n->kind == NK_LAWN || n->kind == NK_CATCH) { n->phase += dt; return; }
    if (n->sq_t > 0) {   /* squashed flat: lie there, pop back up, then walk on a bit faster */
        n->sq_t += dt;
        if (n->sq_t >= AM_SQ_END) { n->sq_t = 0; n->speed *= 1.35f; n->vcur = n->speed; n->st_t = 0; n->st_x = n->x; n->st_z = n->z; A.sq_pops++; }
        return;
    }
    if (n->route && !A.demo) {
        update_nav(n, dt, d);
        if (n->used && d < 62) n->y += (gnd(n->x, n->z) - n->y) * (1.0f - expf(-12.0f * dt));
        if (n->used && n->kind == NK_DOG) dog_follow(n, dt);
        return;
    }
    n->think -= dt;
    if (n->think <= 0 && !A.demo) {
        if (g_steers_left > 0 && g_steer_probes_left >= 2) {
            n->think = rnd2(0.22f, 0.36f);
            steer(n);
        } else A.st.steers_deferred++;
    }
    /* avoid the player: veer away when they are ahead and close, slow down when very close */
    {
        float fx = sinf(n->yaw), fz = -cosf(n->yaw), ahead = -(dx * fx + dz * fz), v = n->speed;
        if (d < 4.5f && ahead > 0) {
            float side = fx * (-dz) - fz * (-dx);    /* > 0: the player is to the right */
            n->want_yaw = n->yaw + (side > 0 ? -0.9f : 0.9f) * (1.0f - d / 4.5f) * 1.6f;
            n->think = 0.4f;
        }
        if (d < 1.1f) {   /* never stand inside the player, nor be pushed into a wall or off the path */
            float nx = A.px + dx / (d + 1e-4f) * 1.1f, nz = A.pz + dz / (d + 1e-4f) * 1.1f;
            if (A.demo) { n->x = nx; n->z = nz; } else try_move(n, nx, nz);
        }
        if (d < 1.8f && ahead > 0) v *= 0.4f;
        {
            float dy = wrapa(n->want_yaw - n->yaw), rate = (n->kind == NK_BIKE ? 1.4f : 2.6f) * dt;
            n->yaw = wrapa(n->yaw + (dy > rate ? rate : dy < -rate ? -rate : dy));
        }
        if (A.demo) { n->yaw = n->want_yaw = n->yaw; v = A.demo == 2 ? v : 0; n->phase += n->speed * dt * (n->kind == NK_BIKE ? TWO_PI / 4.2f : n->kind == NK_JOG ? TWO_PI / 1.9f : TWO_PI / 1.35f); }
        if (A.demo) { n->x += sinf(n->yaw) * v * dt; n->z -= cosf(n->yaw) * v * dt; }
        else if (v * dt > 0 && !try_move(n, n->x + sinf(n->yaw) * v * dt, n->z - cosf(n->yaw) * v * dt)) {
            /* blocked between the steering probes (a thin wall, a tight bend): turn away and hold the turn */
            n->want_yaw = n->yaw + (n->turn_bias >= 0 ? 1.2f : -1.2f);
            if (n->think < 0.4f) n->think = 0.4f;
            v = 0;
        }
        n->phase += v * dt * (n->kind == NK_BIKE ? TWO_PI / 4.2f : n->kind == NK_JOG ? TWO_PI / 1.9f : TWO_PI / 1.35f);
        if (d < 62) n->y += (gnd(n->x, n->z) - n->y) * (1.0f - expf(-12.0f * dt));
        (void)fx; (void)fz;
        if (n->kind == NK_DOG) { n->vcur = v; dog_follow(n, dt); }
    }
}

static void spawn_flock(Flock *f) {
    int tries, i;
    for (tries = 0; tries < 3; tries++) {
        float a = rnd2(0, TWO_PI), d = rnd2(14, 40), x = A.px + cosf(a) * d, z = A.pz + sinf(a) * d;
        int pigeon = rnd() < 0.5f, crow = !pigeon && rnd() < 0.4f;
        if (!lawn(x, z)) continue;
        memset(f, 0, sizeof(*f));
        f->used = 1; f->x = x; f->z = z; f->y = gnd(x, z);
        f->n = 4 + rndi(FLOCK_BIRDS - 3);
        for (i = 0; i < f->n; i++) {
            Bird *b = &f->b[i];
            b->ox = rnd2(-1.6f, 1.6f); b->oz = rnd2(-1.6f, 1.6f);
            b->yaw = rnd2(0, TWO_PI); b->peck = rnd2(0, 10); b->hop = rnd2(0.5f, 3);
            b->col = HX(pigeon ? 0x8C90A0 : crow ? 0x2E2E36 : 0x8A6A4C);
            b->wing = HX(pigeon ? 0x6E7282 : crow ? 0x24242A : 0x6B5038);
            b->col = scale_c(b->col, rnd2(0.94f, 1.06f), rnd2(0.94f, 1.06f), rnd2(0.94f, 1.06f));
        }
        return;
    }
}

static void update_flock(Flock *f, float dt) {
    float dx = f->x - A.px, dz = f->z - A.pz, d = sqrtf(dx * dx + dz * dz);
    int i;
    if (!f->flying) {
        if (d > 64 || A.night > 0.5f) { f->used = 0; return; }
        if (d < 4.0f + (A.pspeed > 3 ? 3.0f : 0)) {      /* scatter */
            f->flying = 1;
            for (i = 0; i < f->n; i++) {
                Bird *b = &f->b[i];
                float bx = f->x + b->ox - A.px, bz = f->z + b->oz - A.pz, bl = sqrtf(bx * bx + bz * bz) + 1e-3f, a = rnd2(-0.7f, 0.7f);
                float ux = bx / bl, uz = bz / bl, sp = rnd2(3.0f, 4.5f);
                b->x = f->x + b->ox; b->z = f->z + b->oz; b->y = f->y;
                b->vx = (ux * cosf(a) - uz * sinf(a)) * sp; b->vz = (ux * sinf(a) + uz * cosf(a)) * sp;
                b->vy = rnd2(3.0f, 4.5f);
                b->flap = rnd2(0, TWO_PI);
                b->peck = rnd2(0, 0.25f);    /* take-off delay */
            }
            f->t = 0;
            return;
        }
        for (i = 0; i < f->n; i++) {     /* pecking and the odd hop */
            Bird *b = &f->b[i];
            b->peck += dt;
            b->hop -= dt;
            if (b->hop < 0) {
                float a = rnd2(-1.2f, 1.2f);
                b->yaw += a;
                b->ox += sinf(b->yaw) * 0.18f; b->oz -= cosf(b->yaw) * 0.18f;
                if (b->ox * b->ox + b->oz * b->oz > 6.0f) b->yaw += 3.14159f;
                b->hop = rnd2(0.8f, 3.5f);
            }
        }
        return;
    }
    f->t += dt;
    for (i = 0; i < f->n; i++) {
        Bird *b = &f->b[i];
        if (f->t < b->peck) continue;
        b->vy += (1.2f - b->vy) * dt * 0.8f;
        b->vx *= 1.0f + 0.25f * dt; b->vz *= 1.0f + 0.25f * dt;
        b->x += b->vx * dt; b->y += b->vy * dt; b->z += b->vz * dt;
        b->flap += dt * 16.0f;
        b->yaw = atan2f(b->vx, -b->vz);
    }
    if (f->t > 6.0f) f->used = 0;
}

static void spawn_squirrel(Squirrel *s) {
    int cs = A.cc->chunk_size, ccx = (int)floorf(A.px / cs), ccz = (int)floorf(A.pz / cs), tries;
    for (tries = 0; tries < 3; tries++) {
        WChunk *w = cc_get(A.cc, ccx + rndi(3) - 1, ccz + rndi(3) - 1);
        const WAnchor *t;
        float a, x, z, d;
        int i;
        if (!w || !w->nanchors) continue;
        i = rndi(w->nanchors);
        t = &w->anchors[i];
        if (t->kind != ANCHOR_TREE) continue;
        d = sqrtf((t->x - A.px) * (t->x - A.px) + (t->z - A.pz) * (t->z - A.pz));
        if (d < 12 || d > 34) continue;
        a = rnd2(0, TWO_PI);
        x = t->x + cosf(a) * rnd2(1.2f, 3.5f);
        z = t->z + sinf(a) * rnd2(1.2f, 3.5f);
        if (!lawn(x, z)) continue;
        memset(s, 0, sizeof(*s));
        s->used = 1; s->x = x; s->z = z; s->y = gnd(x, z); s->tx = t->x; s->tz = t->z;
        s->yaw = rnd2(0, TWO_PI); s->t = rnd2(0.5f, 2.5f);
        s->col = HX(rnd() < 0.5f ? 0x8C8478 : 0x9C6A44);
        return;
    }
}

static void update_squirrel(Squirrel *s, float dt) {
    float dx = s->x - A.px, dz = s->z - A.pz, d = sqrtf(dx * dx + dz * dz);
    if (d > 45 || A.night > 0.5f) { s->used = 0; return; }
    if (s->state < 2 && d < 5.0f) { s->state = 2; s->hop_t = 0; }
    s->t -= dt;
    if (s->state == 0 && s->t <= 0) {          /* start a burst of hops, staying near the tree */
        float ax = s->tx - s->x, az = s->tz - s->z;
        s->state = 1; s->hops = (float)(3 + rndi(4)); s->hop_t = 0;
        s->yaw = (ax * ax + az * az > 16.0f ? atan2f(ax, -az) : s->yaw) + rnd2(-1.0f, 1.0f);
    }
    if (s->state == 1 || s->state == 2) {
        float sp = s->state == 2 ? 4.5f : 1.8f, ph;
        if (s->state == 2) {
            float ax = s->tx - s->x, az = s->tz - s->z;
            s->yaw = atan2f(ax, -az);
            if (ax * ax + az * az < 0.25f) { s->state = 3; s->t = 1.8f; }
        }
        s->x += sinf(s->yaw) * sp * dt; s->z -= cosf(s->yaw) * sp * dt;
        s->hop_t += dt;
        ph = fmodf(s->hop_t, 0.2f) / 0.2f;
        s->y = gnd(s->x, s->z) + 0.13f * 4 * ph * (1 - ph);
        if (s->state == 1 && s->hop_t > s->hops * 0.2f) { s->state = 0; s->t = rnd2(0.8f, 3.0f); s->y = gnd(s->x, s->z); }
    } else if (s->state == 3) {                 /* up the trunk and gone */
        s->y += 2.5f * dt;
        if (s->t <= 0) s->used = 0;
    }
}

/* Spawn schedule, in simulated seconds (it was 2 / 40 / every 7 frames at 60 FPS): first attempt after
 * AM_START_S, the initial fill until AM_FILL_S with one fill pass per AM_FILL_STEP_S, then one spawn
 * attempt per AM_RESPAWN_S. At most AM_MAX_PASSES passes per update (a slow frame drops the rest). */
#define AM_START_S (2.0f / 60.0f)
#define AM_FILL_S (40.0f / 60.0f)
#define AM_FILL_STEP_S (1.0f / 60.0f)
#define AM_RESPAWN_S (7.0f / 60.0f)
#define AM_MAX_PASSES 3

static void count_peak(void) {
    AmCounters *p = &A.stats.peak, *t = &A.stats.total, *c = &A.st;
#define PK(f) do { if (c->f > p->f) p->f = c->f; t->f += c->f; } while (0)
    PK(probes); PK(lookups); PK(slot_visits); PK(ring_tests); PK(steers); PK(steers_deferred);
    PK(steps); PK(steps_blocked); PK(index_builds); PK(populates); PK(fill_populates); PK(spawn_attempts);
    PK(reroutes); PK(fades); PK(nav_spawns);
#undef PK
    A.stats.last = *c;
}

void am_update(float px, float py, float pz, float speed, float dt) {
    int i, passes;
    if (!A.on) return;
    prof_begin(PROF_AMB);
    if (!(dt > 0)) dt = 0;          /* also NaN */
    if (dt > 0.1f) dt = 0.1f;
    memset(&A.st, 0, sizeof(A.st));
    g_nlk = 0; g_ri_builds = 0;     /* chunks may have streamed since the last update */
    g_steers_left = AM_STEERS_PER_UPDATE;
    g_steer_probes_left = AM_STEER_PROBES;
    A.t += dt;
    A.age += dt;
    A.px = px; A.py = py; A.pz = pz; A.pspeed = speed;
    {   /* night from the daylight engine: fewer people after dusk, no birds or squirrels */
        const DaylightState *ds = daylight_state();
        float k = ds ? (4.0f - ds->sun_elevation) / 10.0f : 0;
        A.night = k < 0 ? 0 : k > 1 ? 1 : k;
        if (A.night_override >= 0) A.night = A.night_override;
        A.hour = ds ? ds->local_hour : 15.0f;
    }
    A.wind += dt * 0.02f * sinf(A.t * 0.013f);
    for (i = 0; i < MAX_NPC; i++) {
        Npc *n = &A.npc[(A.upd_start + i) % MAX_NPC];
        if (n->used) update_npc(n, dt);
    }
    A.upd_start = (A.upd_start + 1) % MAX_NPC;
    for (i = 0; i < MAX_FLOCK; i++) if (A.flock[i].used) update_flock(&A.flock[i], dt);
    for (i = 0; i < MAX_SQ; i++) if (A.sq[i].used) update_squirrel(&A.sq[i], dt);
    A.frames++;
    if (A.demo && A.frames < 8) { if (A.frames == 6) demo_lineup(atan2f(A.px - A.ex, -(A.pz - A.ez))); A.spawn_t = 1e30f; }
    if (A.age > AM_START_S && !A.hold_spawns) {
        A.spawn_t -= dt;
        for (passes = 0; A.spawn_t <= 0 && passes < AM_MAX_PASSES; passes++) {
            int fill = A.age < AM_FILL_S;
            populate(fill);
            if (A.night < 0.5f) {
                for (i = 0; i < (A.kind == ZK_CAMPUS ? 3 : 2); i++)
                    if (!A.flock[i].used) { spawn_flock(&A.flock[i]); break; }
                if (A.squirrels && A.cc)
                    for (i = 0; i < MAX_SQ; i++)
                        if (!A.sq[i].used) { spawn_squirrel(&A.sq[i]); break; }
            }
            A.spawn_t += fill ? AM_FILL_STEP_S : AM_RESPAWN_S;
        }
        if (A.spawn_t < 0) A.spawn_t = 0;   /* passes dropped on a slow update are not owed */
    }
    count_peak();
    if (A.audit && A.frames % 60 == 0) {   /* PN_AMB_AUDIT=1: once a (60-update) second, for long checks */
        int mv = 0, rt = 0, in = 0, held = 0;
        for (i = 0; i < MAX_NPC; i++) {
            const Npc *n = &A.npc[i];
            if (!n->used || n->kind == NK_SIT || n->kind == NK_LAWN) continue;
            mv++; rt += n->route; held += n->st_n > 0;
            if (blocked(n->x, n->z, 0)) in++;
        }
        plat_log("ambient audit: t %.0f s, %d movers (%d on paths), %d inside a collider, %d held; total %d reroutes %d fades %d nav spawns",
                 A.age, mv, rt, in, held, A.stats.total.reroutes, A.stats.total.fades, A.stats.total.nav_spawns);
    }
    prof_end(PROF_AMB);
}

/* ---------------------------------------------------------------- diagnostics / tests */
const AmStats *am_stats(void) { return &A.stats; }
void am_hold_spawns(int on) { A.hold_spawns = on; }
int am_npc_get(int i, AmNpc *out) {
    const Npc *n;
    if (i < 0 || i >= MAX_NPC) return 0;
    n = &A.npc[i];
    if (out) {
        out->used = n->used; out->kind = n->kind; out->seat = n->seat; out->x = n->x; out->z = n->z; out->yaw = n->yaw;
        out->route = n->route; out->fade = n->fade; out->lane = n->route ? n->rkind : -1; out->squash = n->sq_t;
    }
    return n->used;
}
int am_npc_place(int kind, float x, float z, float yaw, float speed) {
    int i;
    for (i = 0; i < MAX_NPC && A.npc[i].used; i++) {}
    if (i == MAX_NPC || !A.on) return -1;
    {
        Npc *n = &A.npc[i];
        memset(n, 0, sizeof(*n));
        n->used = 1; n->kind = kind; n->seat = -1;
        n->x = x; n->z = z; n->y = gnd(x, z);
        n->yaw = n->want_yaw = yaw;
        n->speed = speed;
        make_look(&n->look, kind);
        n->dx = x; n->dz = z; n->dyaw = yaw;
        n->rc = -1; n->vcur = speed; n->st_x = x; n->st_z = z;
        if (kind == NK_CATCH) { n->speed = speed > 4 ? speed : 11.0f; make_look(&n->look2, kind); n->bike_col = school_col(); }
        else if (A.nav.ok && kind != NK_SIT && kind != NK_LAWN) {   /* on the graph: head for the nearest node */
            int v = nav_nearest(&A.nav, x, z, nav_mode_of(kind), 40.0f);
            if (v >= 0) route_to_node(n, v);
        }
    }
    return i;
}
int am_nav_nodes(void) { return A.nav.ok ? A.nav.nn : 0; }
int am_points(int set, int i, float *x, float *z, float *a, int *k) {
    static const APt *const P[8] = {A.bench, A.picnic, A.fount, A.flag, A.play, A.bikes, A.sprink, A.pool};
    const int N[8] = {A.nbench, A.npicnic, A.nfount, A.nflag, A.nplay, A.nbikes, A.nsprink, A.npool};
    const APt *p;
    int n;
    if (set < 0 || set > 7) return 0;
    p = P[set]; n = N[set];
    if (i >= 0 && i < n) { *x = p[i].x; *z = p[i].z; *a = p[i].a; *k = p[i].k; }
    return n;
}

/* ---------------------------------------------------------------- draw */
static const float (*g_pl)[4];
static float vis(float x, float y, float z, float r) {   /* -1 outside or too close to the near plane, else distance to it */
    int k;
    float s;
    for (k = 0; k < 4; k++)
        if (g_pl[k][0] * x + g_pl[k][1] * y + g_pl[k][2] * z + g_pl[k][3] < -r) return -1;
    s = g_pl[4][0] * x + g_pl[4][1] * y + g_pl[4][2] * z + g_pl[4][3];
    return s < r + 0.05f ? -1 : s;
}

static void dust_puff(const Npc *n) {   /* a ring of six fading blended triangles, the first 0.45 s */
    float t = n->sq_t, r = 0.35f + 1.2f * t, y = n->y + 0.04f + 0.2f * t;
    uint32_t c = grade_abgr(((uint32_t)(90.0f * (1.0f - t / 0.45f)) << 24) | 0x00DCE2E6u);
    int k;
    if (t > 0.45f) return;
    for (k = 0; k < 6; k++) {
        float a = k * (TWO_PI / 6) + n->x, cx = n->x + cosf(a) * r, cz = n->z + sinf(a) * r;
        float p0[3] = {cx - 0.12f, y, cz}, p1[3] = {cx + 0.12f, y, cz}, p2[3] = {cx, y + 0.16f, cz};
        btri(p0, p1, p2, c);
    }
}
static void draw_npc_full(const Npc *n, float d) {
    Pose p;
    memset(&p, 0, sizeof(p));
    xf(n->yaw, n->look.scale, n->x, n->y, n->z);
    switch (n->kind) {
    case NK_SIT: pose_sit(&p, 0, n->look.phone, n->phase); break;
    case NK_LAWN: pose_sit(&p, 1, n->look.phone, n->phase); break;
    case NK_BIKE: pose_bike(&p, n->phase); break;
    default: pose_walk(&p, n->phase, n->kind == NK_JOG); break;
    }
    draw_person(&n->look, &p, d < 12);
    if (n->kind == NK_BIKE) { xf(n->yaw, 1.0f, n->x, n->y, n->z); draw_bike(n->bike_col, -n->phase * 1.7f); }
    if (n->kind == NK_DOG) {
        float hand[3], collar[3], a[3] = {p.hand[1][0], p.hand[1][1], p.hand[1][2]}, l[3];
        tw(a, hand);
        xf(n->dyaw, 0.9f, n->dx, gnd(n->dx, n->dz), n->dz);
        draw_dog(n->dog_col, n->dphase, 1.0f);
        l[0] = 0; l[1] = 0.5f; l[2] = -0.25f;
        tw(l, collar);
        {   /* leash: a thin sagging ribbon in two segments */
            float mid[3] = {(hand[0] + collar[0]) * 0.5f, (hand[1] + collar[1]) * 0.5f - 0.18f, (hand[2] + collar[2]) * 0.5f};
            float e = 0.012f, a0[3] = {hand[0], hand[1] - e, hand[2]}, a1[3] = {hand[0], hand[1] + e, hand[2]};
            float m0[3] = {mid[0], mid[1] - e, mid[2]}, m1[3] = {mid[0], mid[1] + e, mid[2]};
            float c0[3] = {collar[0], collar[1] - e, collar[2]}, c1[3] = {collar[0], collar[1] + e, collar[2]};
            uint32_t lc = A.accent[0];
            quad(a0, m0, m1, a1, lc);
            quad(m0, c0, c1, m1, lc);
        }
    }
    if (d < 30) shadow(n->x, n->y, n->z, n->kind == NK_BIKE ? 0.45f : 0.36f, n->kind == NK_BIKE ? 1.0f : 0.8f);
}

static void draw_bird(const Bird *b, float x, float y, float z, int flying, float peck) {
    float nose[3] = {0, 0.12f - peck * 0.08f, -0.15f}, tail[3] = {0, 0.11f, 0.17f}, L[3] = {-0.07f, 0.09f, 0}, R[3] = {0.07f, 0.09f, 0};
    float top[3] = {0, 0.17f - peck * 0.03f, -0.03f}, w[5][3];
    xf(b->yaw, 1.25f, x, y, z);
    tw(nose, w[0]); tw(tail, w[1]); tw(L, w[2]); tw(R, w[3]); tw(top, w[4]);
    {
        uint32_t c1 = lit(b->col, -0.5f, 0.8f, 0.1f), c2 = lit(b->col, 0.5f, 0.8f, 0.1f), c3 = lit(b->wing, 0, 0.9f, 0.4f);
        tri(w[0], w[2], w[4], c1);
        tri(w[0], w[4], w[3], c2);
        tri(w[2], w[1], w[4], c3);
        tri(w[4], w[1], w[3], c3);
    }
    {   /* head: a small raised pyramid at the front */
        float hb0[3] = {-0.035f, 0.13f - peck * 0.08f, -0.10f}, hb1[3] = {0.035f, 0.13f - peck * 0.08f, -0.10f};
        float ht[3] = {0, 0.21f - peck * 0.12f, -0.14f}, hn[3] = {0, 0.15f - peck * 0.11f, -0.22f}, a[3], bq[3], c[3], d[3];
        uint32_t hc = lit(b->col, 0, 0.6f, -0.5f), bk = HX(0xC9A040);
        tw(hb0, a); tw(hb1, bq); tw(ht, c); tw(hn, d);
        tri(a, bq, c, hc);
        tri(a, c, d, scale_c(hc, 0.9f, 0.9f, 0.95f));
        tri(bq, d, c, bk == 0 ? hc : scale_c(hc, 0.95f, 0.95f, 1.0f));
    }
    if (flying) {
        float fl = sinf(b->flap) * 0.9f, s0[3] = {-0.05f, 0.13f, -0.05f}, s1[3] = {-0.05f, 0.13f, 0.08f};
        float t0[3] = {-0.30f * cosf(fl), 0.13f + 0.30f * sinf(fl), 0.04f}, a[3], bq[3], c[3];
        uint32_t wc = lit(b->wing, 0, 0.9f, 0.3f);
        tw(s0, a); tw(s1, bq); tw(t0, c); tri(a, bq, c, wc);
        s0[0] = s1[0] = 0.05f; t0[0] = 0.30f * cosf(fl);
        tw(s0, a); tw(s1, bq); tw(t0, c); tri(a, bq, c, wc);
    }
}

static void draw_squirrel(const Squirrel *s) {
    float up = s->state == 0 && fmodf(A.t + s->x, 4.0f) < 1.4f ? 1.0f : 0.0f;   /* sits up now and then */
    float b0[3] = {0, 0.08f, 0.08f}, b1[3] = {0, 0.14f + up * 0.10f, -0.07f + up * 0.05f};
    float h0[3] = {0, 0.15f + up * 0.12f, -0.07f + up * 0.05f}, h1[3] = {0, 0.19f + up * 0.13f, -0.15f + up * 0.04f};
    float t0[3] = {0, 0.09f, 0.10f}, t1[3] = {0, 0.27f, 0.19f + 0.03f * sinf(A.t * 5.0f)};
    float yaw = s->yaw;
    if (s->state == 3) {   /* climbing: body vertical on the trunk */
        b0[1] = 0.0f; b0[2] = 0.0f; b1[1] = 0.20f; b1[2] = 0.0f; h0[1] = 0.20f; h1[1] = 0.28f; h1[2] = -0.03f; t0[1] = 0.0f; t1[1] = -0.20f; t1[2] = 0.08f;
    }
    xf(yaw, 1.0f, s->x, s->y, s->z);
    beam(b0, b1, 0.05f, 0.055f, 0.045f, 0.05f, 3, s->col);
    beam(h0, h1, 0.04f, 0.04f, 0.03f, 0.03f, 2, s->col);
    {   /* bushy tail: up from the rump, then curling forward over the back */
        float t2[3] = {0, t1[1] + 0.07f, t1[2] - 0.08f};
        uint32_t tc = scale_c(s->col, 1.10f, 1.07f, 1.04f);
        if (s->state == 3) { t2[1] = t1[1] - 0.05f; t2[2] = t1[2] + 0.05f; }
        beam(t0, t1, 0.03f, 0.04f, 0.055f, 0.065f, 0, tc);
        beam(t1, t2, 0.055f, 0.065f, 0.04f, 0.05f, 2, tc);
    }
}

/* Flag on a flagpole (pipeline pole: 9 m, radius 0.04 at the top). A 5 x 4 cloth grid waving downwind. */
static void draw_flag(const APt *f, float y0) {
    const int NC = 4, NR = 5;
    float wx = cosf(A.wind), wz = sinf(A.wind), px = -wz, pz = wx, Lf = 1.9f, H = 1.2f, top = y0 + 8.85f;
    float g[5][6][3];
    int r, c;
    for (r = 0; r <= NR; r++)
        for (c = 0; c <= NC; c++) {
            float u = (float)c / NC, along = 0.05f + u * Lf * (1.0f - 0.04f * u);
            float wave = u * (0.16f + 0.05f * sinf(A.t * 0.9f)) * sinf(A.t * 6.0f - u * 4.5f + r * 0.15f);
            g[c][r][0] = f->x + wx * along + px * wave;
            g[c][r][1] = top - (float)r / NR * H - u * u * 0.10f;
            g[c][r][2] = f->z + wz * along + pz * wave;
        }
    for (r = 0; r < NR; r++)
        for (c = 0; c < NC; c++) {
            uint32_t col;
            float sh = 0.86f + 0.16f * cosf(A.t * 6.0f - (c + 0.5f) / NC * 4.5f);
            if (f->k == 1) col = (c < 2 && r < 3) ? HX(0x3C3B6E) : (r & 1) ? HX(0xF2EEE4) : HX(0xB22234);   /* stars and stripes, simplified */
            else if (A.kind == ZK_CAMPUS) col = r == 2 ? A.accent[2] : A.accent[0];   /* school colours, no logo */
            else col = r == 2 ? HX(0xF2EEE4) : A.accent[0];
            col = grade_abgr(scale_c(col, sh * 1.05f, sh, sh * 0.96f));
            quad(g[c][r], g[c + 1][r], g[c + 1][r + 1], g[c][r + 1], col);
        }
}

/* Moving water on a fountain: kind 0 = the pipeline's generic basin (radius 2.2: water at +0.25, jet top
 * at +1.0); kind 1 = a mapped fountain area: a ring of arcing jets. Blended, ~60 triangles. */
static void drop(const float *p, const float *R, float s, uint32_t col) {
    float a[3] = {p[0], p[1] - s * 1.6f, p[2]}, b[3] = {p[0] + R[0] * s, p[1], p[2] + R[2] * s};
    float c[3] = {p[0], p[1] + s * 1.6f, p[2]}, d[3] = {p[0] - R[0] * s, p[1], p[2] - R[2] * s};
    btri(a, b, c, col);
    btri(a, c, d, col);
}
static void draw_fountain(const APt *f, const float *eye) {
    float base = gnd(f->x, f->z) - A.lift - 0.05f, R[3], vx = eye[0] - f->x, vz = eye[2] - f->z, l = sqrtf(vx * vx + vz * vz) + 1e-3f;
    uint32_t wcol = grade_abgr(0xB0F4E8D6u), spray = grade_abgr(0xD0FFF8EEu);
    int j, k, nj = f->k ? 8 : 6;
    float r = f->k ? f->a * 0.55f : 1.25f, h = f->k ? fminf(0.9f + f->a * 0.25f, 3.2f) : 1.3f;
    float y0 = base + (f->k ? 0.35f : 1.0f), yw = base + (f->k ? 0.30f : 0.25f);
    R[0] = -vz / l; R[1] = 0; R[2] = vx / l;
    if (!f->k) {   /* central column */
        float a[3] = {f->x - R[0] * 0.07f, y0, f->z - R[2] * 0.07f}, b[3] = {f->x + R[0] * 0.07f, y0, f->z + R[2] * 0.07f};
        float tp = y0 + h * (0.92f + 0.08f * sinf(A.t * 9.0f)), c[3] = {f->x + R[0] * 0.03f, tp, f->z + R[2] * 0.03f}, d[3] = {f->x - R[0] * 0.03f, tp, f->z - R[2] * 0.03f};
        btri(a, b, c, spray);
        btri(a, c, d, spray);
    }
    for (j = 0; j < nj; j++) {
        float ang = j * (TWO_PI / nj) + 0.3f, cx = cosf(ang), cz = sinf(ang);
        for (k = 0; k < 4; k++) {
            float t = fmodf(A.t * 0.9f + k * 0.25f + j * 0.37f, 1.0f), p[3], rad;
            if (f->k) {   /* from the ring inward and up */
                rad = r * (1.0f - t * 0.85f);
                p[1] = y0 + 4 * h * t * (1 - t);
            } else {      /* from the column top outward and down into the basin */
                rad = r * t;
                p[1] = y0 + h - (h + (y0 - yw)) * t * t + 0.25f * t * (1 - t);
            }
            p[0] = f->x + cx * rad; p[2] = f->z + cz * rad;
            drop(p, R, 0.07f + 0.03f * (1 - t), k & 1 ? spray : wcol);
        }
        {   /* ripple where the stream lands */
            float t = fmodf(A.t * 0.8f + j * 0.21f, 1.0f), rr = 0.12f + 0.3f * t, lx = f->x + cx * (f->k ? r * 0.15f : r), lz = f->z + cz * (f->k ? r * 0.15f : r);
            float a[3] = {lx - rr, yw + 0.02f, lz}, b[3] = {lx, yw + 0.02f, lz - rr}, c[3] = {lx + rr, yw + 0.02f, lz}, d[3] = {lx, yw + 0.02f, lz + rr};
            uint32_t rc = (wcol & 0x00ffffffu) | ((uint32_t)(150 * (1 - t)) << 24);
            btri(a, b, c, rc);
            btri(a, c, d, rc);
        }
    }
}


/* ---------------------------------------------------------------- props drawn here (not baked in the pack) */
/* Bench added where OSM maps few (ambient.json benches_gen), ~20 triangles: slatted seat and back, two
 * end frames. Model space as a sitter: they face -z, the back is at +z. */
static void draw_bench_gen(const APt *b) {
    uint32_t wood = HX(0x8A6440), iron = HX(0x34363A);
    float s0[3] = {-0.85f, 0.44f, 0.0f}, s1[3] = {0.85f, 0.44f, 0.0f}, b0[3] = {-0.85f, 0.74f, 0.24f}, b1[3] = {0.85f, 0.74f, 0.24f};
    int k;
    xf(b->a, 1.0f, b->x, gnd(b->x, b->z) - A.lift, b->z);
    beam(s0, s1, 0.21f, 0.03f, 0.21f, 0.03f, 0, wood);
    beam(b0, b1, 0.025f, 0.12f, 0.025f, 0.12f, 0, wood);
    for (k = 0; k < 2; k++) {
        float x = k ? 0.72f : -0.72f, l[4][3] = {{x, 0, -0.2f}, {x, 0, 0.22f}, {x, 0.86f, 0.26f}, {x, 0.42f, -0.2f}}, w[4][3];
        int i;
        for (i = 0; i < 4; i++) tw(l[i], w[i]);
        quad(w[0], w[1], w[2], w[3], lit(iron, k ? X.c : -X.c, 0.2f, k ? X.s : -X.s));
    }
}

/* Parked bike (ambient.json bikes; kind 1 = a kid's bike, smaller and brighter), standing still. */
static void draw_parked_bike(const APt *b, int i) {
    static const uint32_t KID[4] = {0xD8343A, 0xE86FA8, 0x2F7DD1, 0x7CC242};
    uint32_t col = b->k ? HX(KID[(i * 7) % 4]) : HX(NEUTRAL[i % 4]);
    xf(b->a, b->k ? 0.72f : 1.0f, b->x, gnd(b->x, b->z), b->z);
    draw_bike(col, 0.3f + i);
}

/* Pool props (ambient.json pool): kind 0 a sun umbrella on the deck, kind 1 a float bobbing on the water. */
static void draw_pool_prop(const APt *p, int i) {
    float y = gnd(p->x, p->z);
    if (p->k == 0) {
        float a[3] = {0, 0, 0}, b[3] = {0, 2.25f, 0}, apex[3], rim[6][3];
        uint32_t c0 = A.accent[0], c1 = HX(0xF2EEE4);
        int k;
        xf(p->a, 1.0f, p->x, y - A.lift, p->z);
        beam(a, b, 0.025f, 0.025f, 0.02f, 0.02f, 0, HX(0xD8D4CC));
        { float l[3] = {0, 2.48f, 0}; tw(l, apex); }
        for (k = 0; k < 6; k++) { float l[3] = {cosf(k * TWO_PI / 6) * 1.35f, 2.06f, sinf(k * TWO_PI / 6) * 1.35f}; tw(l, rim[k]); }
        for (k = 0; k < 6; k++) tri(apex, rim[k], rim[(k + 1) % 6], lit(k & 1 ? c1 : c0, 0, 0.9f, 0.3f));
    } else {
        float bob = 0.02f * sinf(A.t * 1.3f + i), yaw = p->a + 0.05f * A.t, in[6][3], out[6][3];
        uint32_t col = lit(i & 1 ? HX(0xF2C14E) : HX(0xE07A5F), 0, 1, 0);
        int k;
        xf(yaw, 1.0f, p->x + 0.25f * sinf(A.t * 0.07f + i), y + 0.04f + bob, p->z + 0.25f * cosf(A.t * 0.05f + i));
        for (k = 0; k < 6; k++) {
            float ca = cosf(k * TWO_PI / 6), sa = sinf(k * TWO_PI / 6), li[3] = {ca * 0.28f, 0.10f, sa * 0.28f}, lo[3] = {ca * 0.56f, 0.07f, sa * 0.56f};
            tw(li, in[k]); tw(lo, out[k]);
        }
        for (k = 0; k < 6; k++) quad(in[k], out[k], out[(k + 1) % 6], in[(k + 1) % 6], col);
    }
}

/* Morning lawn sprinkler (ambient.json sprinklers): an oscillating bar throwing a curtain of drops that
 * sweeps side to side across the lawn. Blended, 30 triangles. */
static int sprinklers_on(void) {
    if (A.morning_force >= 0) return A.morning_force;
    return A.night < 0.3f && A.hour >= 5.5f && A.hour <= 10.5f;
}
static void draw_sprinkler(const APt *p, const float *eye, int i) {
    float ax = sinf(p->a), az = -cosf(p->a), lx = cosf(p->a), lz = sinf(p->a), y0 = gnd(p->x, p->z) + 0.08f;
    float th = 1.05f * sinf(A.t * 0.55f + i * 1.7f), vx = eye[0] - p->x, vz = eye[2] - p->z, l = sqrtf(vx * vx + vz * vz) + 1e-3f, R[3];
    uint32_t wcol = grade_abgr(0x90F4E8D6u), spray = grade_abgr(0xB0FFF8EEu);
    int j, k;
    R[0] = -vz / l; R[1] = 0; R[2] = vx / l;
    for (j = 0; j < 5; j++) {
        float fan = (j - 2) * 0.22f;
        for (k = 0; k < 3; k++) {
            float u = fmodf(A.t * 1.1f + k / 3.0f + j * 0.13f, 1.0f), D = 4.6f * u, p3[3];
            p3[0] = p->x + lx * sinf(th) * D + ax * fan * D;
            p3[2] = p->z + lz * sinf(th) * D + az * fan * D;
            p3[1] = y0 + 2.0f * 4.0f * u * (1.0f - u) * (0.45f + 0.55f * cosf(th));
            drop(p3, R, 0.05f + 0.03f * u, k & 1 ? spray : wcol);
        }
    }
}

/* Catch: the two players and the frisbee or ball in flight (see spawn_catch). The thrower follows
 * through, the catcher reaches up as it arrives; they swap every AM_THROW_S. */
static void pose_catch(Pose *p, float f, int throwing, int catching, float t) {
    float reach = catching ? fminf(1.0f, (f - 0.55f) / 0.3f) : 0, follow = throwing ? fmaxf(0.0f, 1.0f - f / 0.25f) : 0;
    pose_walk(p, 0, 0);
    p->head_turn = 0.15f * sinf(t * 0.8f);
    if (reach > 0) {   /* both hands up in front, at the chest-head height where it arrives */
        int k;
        for (k = 0; k < 2; k++) {
            float sg = k ? 1.0f : -1.0f;
            set3(p->elbow[k], sg * 0.24f, 1.30f + 0.05f * reach, -0.18f * reach);
            set3(p->hand[k], sg * 0.14f, 1.30f + 0.22f * reach, -0.40f * reach);
        }
    }
    if (follow > 0) {  /* throwing arm swept out in front */
        set3(p->elbow[1], 0.20f, 1.32f, -0.24f);
        set3(p->hand[1], 0.02f - 0.25f * (1 - follow), 1.28f, -0.48f);
    }
}
static void catch_object(const Npc *n, float *o) {   /* where the frisbee or ball is now */
    float f = fmodf(n->phase, AM_THROW_S) / AM_THROW_S, x0, z0, x1, z1;
    int from = (int)(n->phase / AM_THROW_S) & 1;
    catch_pos(n, from, &x0, &z0);
    catch_pos(n, !from, &x1, &z1);
    o[0] = x0 + (x1 - x0) * f; o[2] = z0 + (z1 - z0) * f;
    o[1] = n->y + 1.35f + (n->rkind ? 3.2f * 4 * f * (1 - f) : 0.9f * sinf(3.14159f * f));
}
static void draw_catch(const Npc *n, int full, const float *eye) {
    float f = fmodf(n->phase, AM_THROW_S) / AM_THROW_S, o[3];
    int from = (int)(n->phase / AM_THROW_S) & 1, i;
    for (i = 0; i < 2; i++) {
        float x, z, y;
        catch_pos(n, i, &x, &z);
        y = gnd(x, z);
        if (full) {
            Pose p;
            memset(&p, 0, sizeof(p));
            xf(n->yaw + (i ? 3.14159265f : 0), (i ? n->look2 : n->look).scale, x, y, z);
            pose_catch(&p, f, i == from, i != from, A.t + i);
            draw_person(i ? &n->look2 : &n->look, &p, 0);
            shadow(x, y, z, 0.36f, 0.8f);
        } else {
            Npc t = *n;
            t.kind = NK_WALK; t.x = x; t.z = z; t.y = y; t.yaw = n->yaw + (i ? 3.14159265f : 0); t.phase = 0;
            if (i) t.look = n->look2;
            draw_impostor(&t, eye);
        }
    }
    catch_object(n, o);
    if (vis(o[0], o[1], o[2], 0.3f) < 0) return;
    if (n->rkind == 0) {   /* frisbee: a flat spinning hexagon */
        float d[6][3];
        int k;
        for (k = 0; k < 6; k++) { float a = k * (TWO_PI / 6) + A.t * 12; set3(d[k], o[0] + cosf(a) * 0.14f, o[1], o[2] + sinf(a) * 0.14f); }
        quad(d[0], d[1], d[2], d[3], lit(n->bike_col, 0, 1, 0));
        quad(d[0], d[3], d[4], d[5], lit(n->bike_col, 0, 1, 0));
    } else {               /* ball: two crossed squares */
        float a[3] = {o[0] - 0.06f, o[1] - 0.06f, o[2]}, b[3] = {o[0] + 0.06f, o[1] - 0.06f, o[2]}, c[3] = {o[0] + 0.06f, o[1] + 0.06f, o[2]}, d[3] = {o[0] - 0.06f, o[1] + 0.06f, o[2]};
        float e[3] = {o[0], o[1] - 0.06f, o[2] - 0.06f}, g[3] = {o[0], o[1] - 0.06f, o[2] + 0.06f}, h[3] = {o[0], o[1] + 0.06f, o[2] + 0.06f}, k2[3] = {o[0], o[1] + 0.06f, o[2] - 0.06f};
        uint32_t bc = lit(n->bike_col, 0.3f, 0.8f, 0.3f);
        quad(a, b, c, d, bc);
        quad(e, g, h, k2, bc);
    }
}

/* Props nearest the eye first, at most `max` within `range` m, while the static budget lasts. */
#define STATIC_TRIS 150
typedef struct { float d; int i; } Cand;
static int nearest_props(const APt *pts, int n, const float *eye, float range, int max, Cand *out) {
    int i, j, m = 0;
    for (i = 0; i < n; i++) {
        float dx = pts[i].x - eye[0], dz = pts[i].z - eye[2], d = dx * dx + dz * dz;
        if (d > range * range) continue;
        if (m == max && d >= out[m - 1].d) continue;
        if (m < max) m++;
        for (j = m - 1; j > 0 && out[j - 1].d > d; j--) out[j] = out[j - 1];
        out[j].d = d; out[j].i = i;
    }
    return m;
}

void am_draw(const float eye[3], const float planes[6][4]) {
    Cand c[MAX_NPC], pc[8];
    int nc = 0, i, j, budget_left, m;
    if (!A.on) return;
    prof_begin(PROF_AMB);
    A.ex = eye[0]; A.ez = eye[2];
    g_pl = planes;
    g_buf ^= 1;
    g_no = g_nb = 0;
    g_tris = 0;
    /* props that are part of the scene first (generated benches, flagpoles, parked bikes, pool props), so they
     * never pop with the crowd: nearest first, within STATIC_TRIS */
    m = nearest_props(A.bench, A.nbench, eye, 45.0f, 8, pc);
    for (i = 0; i < m && g_tris + 20 <= STATIC_TRIS; i++) {
        const APt *b = &A.bench[pc[i].i];
        if (b->k == 1 && vis(b->x, gnd(b->x, b->z) + 0.5f, b->z, 1.2f) >= 0) draw_bench_gen(b);
    }
    for (i = 0; i < A.nflag && g_tris + 8 <= STATIC_TRIS; i++) {
        const APt *f = &A.flag[i];
        float dx = f->x - eye[0], dz = f->z - eye[2], y0, a[3] = {0, 0, 0}, b[3] = {0, 9.0f, 0};
        if (f->k != 2 || dx * dx + dz * dz > 110.0f * 110.0f) continue;
        y0 = gnd(f->x, f->z) - A.lift;
        if (vis(f->x, y0 + 4.5f, f->z, 4.6f) < 0) continue;
        xf(0, 1.0f, f->x, y0, f->z);
        beam(a, b, 0.06f, 0.06f, 0.04f, 0.04f, 2, HX(0xC8CCD0));
    }
    m = nearest_props(A.bikes, A.nbikes, eye, 30.0f, 2, pc);
    for (i = 0; i < m && g_tris + 48 <= STATIC_TRIS + 40; i++) {
        const APt *b = &A.bikes[pc[i].i];
        if (vis(b->x, gnd(b->x, b->z) + 0.5f, b->z, 1.0f) >= 0) draw_parked_bike(b, pc[i].i);
    }
    m = nearest_props(A.pool, A.npool, eye, 40.0f, 4, pc);
    for (i = 0; i < m && g_tris + 14 <= STATIC_TRIS + 40; i++) {
        const APt *p = &A.pool[pc[i].i];
        if (vis(p->x, gnd(p->x, p->z) + 1.0f, p->z, 1.6f) >= 0) draw_pool_prop(p, pc[i].i);
    }
    /* people: nearest visible first, <= 8; impostors reserved, then upgraded to full figures */
    for (i = 0; i < MAX_NPC; i++) {
        const Npc *n = &A.npc[i];
        float dx, dz, d;
        if (!n->used) continue;
        dx = n->x - eye[0]; dz = n->z - eye[2];
        d = sqrtf(dx * dx + dz * dz);
        if (d > NPC_FAR_M || vis(n->x, n->y + 0.9f, n->z, n->kind == NK_DOG ? 2.0f : n->kind == NK_CATCH ? n->speed * 0.5f + 1.5f : 1.2f) < 0) continue;
        /* skip a figure right next to the chase camera (within NPC_CAM_CLEAR of its bounds): it filled the
         * bottom of the screen as a head or a near-plane-sliced shell, between the camera and the player */
        if (n->kind != NK_CATCH) {
            float r = n->kind == NK_BIKE || n->kind == NK_DOG || n->kind == NK_LAWN ? 0.9f : 0.35f;
            float top = n->kind == NK_SIT || n->kind == NK_LAWN ? 1.3f : 1.8f;
            float dh = d > r ? d - r : 0, dv = eye[1] < n->y ? n->y - eye[1] : eye[1] > n->y + top ? eye[1] - n->y - top : 0;
            if (dh * dh + dv * dv < NPC_CAM_CLEAR * NPC_CAM_CLEAR) continue;
        }
        for (j = nc; j > 0 && c[j - 1].d > d; j--) c[j] = c[j - 1];
        c[j].d = d; c[j].i = i;
        nc++;
    }
    if (nc > MAX_DRAWN) nc = MAX_DRAWN;
    for (i = 0, j = 0; i < nc; i++) j += A.npc[c[i].i].kind == NK_CATCH ? 2 : 1;
    budget_left = TRI_BUDGET - g_tris - 12 * j - 110;   /* 110: keep room for birds, a flag and a fountain */
    for (i = 0; i < nc; i++) {
        const Npc *n = &A.npc[c[i].i];
        int full_cost = n->kind == NK_DOG ? 240 : n->kind == NK_BIKE ? 190 : n->kind == NK_CATCH ? 320 : 165;
        if (n->kind == NK_CATCH) {
            int before = g_tris, full = c[i].d < NPC_FULL_M + 5 && budget_left >= full_cost - 24;
            draw_catch(n, full, eye);
            if (full) budget_left -= (g_tris - before) - 24;
            continue;
        }
        if (n->fade > 0) {   /* stuck, fading out: a blended impostor */
            g_alpha = (int)(255.0f * n->fade / AM_FADE_S);
            if (g_alpha > 254) g_alpha = 254;
            draw_impostor(n, eye);
            g_alpha = 255;
            continue;
        }
        if (n->sq_t > 0) { am_squash_scale(n->sq_t, &g_ky, &g_kxz); dust_puff(n); }
        if (c[i].d < NPC_FULL_M && budget_left >= full_cost - 12) {
            int before = g_tris;
            draw_npc_full(n, c[i].d);
            budget_left -= (g_tris - before) - 12;
        } else draw_impostor(n, eye);
        g_ky = g_kxz = 1.0f;
    }
    /* fountains (nearest within 55 m), flags, birds, squirrels: while the budget lasts */
    {
        int best = -1;
        float bd = 55;
        for (i = 0; i < A.nfount; i++) {
            float dx = A.fount[i].x - eye[0], dz = A.fount[i].z - eye[2], d = sqrtf(dx * dx + dz * dz);
            if (d < bd && vis(A.fount[i].x, gnd(A.fount[i].x, A.fount[i].z) + 1.5f, A.fount[i].z, A.fount[i].a + 2) >= 0) { bd = d; best = i; }
        }
        if (best >= 0 && g_tris + 70 <= TRI_BUDGET) draw_fountain(&A.fount[best], eye);
    }
    if (A.nsprink && sprinklers_on()) {
        m = nearest_props(A.sprink, A.nsprink, eye, 40.0f, 3, pc);
        for (i = 0; i < m && g_tris + 30 <= TRI_BUDGET; i++) {
            const APt *p = &A.sprink[pc[i].i];
            if (vis(p->x, gnd(p->x, p->z) + 1.0f, p->z, 4.8f) >= 0) draw_sprinkler(p, eye, pc[i].i);
        }
    }
    for (i = 0; i < A.nflag; i++) {
        const APt *f = &A.flag[i];
        float dx = f->x - eye[0], dz = f->z - eye[2], y0;
        if (dx * dx + dz * dz > 110.0f * 110.0f || g_tris + 40 > TRI_BUDGET) continue;
        y0 = gnd(f->x, f->z) - A.lift;
        if (vis(f->x, y0 + 8.2f, f->z, 2.2f) < 0) continue;
        draw_flag(f, y0);
    }
    for (i = 0; i < MAX_FLOCK; i++) {
        const Flock *f = &A.flock[i];
        float dx, dz;
        if (!f->used) continue;
        dx = f->x - eye[0]; dz = f->z - eye[2];
        if (dx * dx + dz * dz > 48.0f * 48.0f || g_tris + f->n * 9 > TRI_BUDGET) continue;
        if (!f->flying && vis(f->x, f->y, f->z, 2.5f) < 0) continue;
        for (j = 0; j < f->n; j++) {
            const Bird *b = &f->b[j];
            if (f->flying && f->t >= b->peck) { if (vis(b->x, b->y, b->z, 0.5f) >= 0) draw_bird(b, b->x, b->y, b->z, 1, 0); }
            else {
                float pk = fmodf(b->peck, 1.7f) < 0.25f ? 1.0f : 0.0f, x = f->x + b->ox, z = f->z + b->oz;
                draw_bird(b, x, gnd(x, z) - 0.02f, z, 0, pk);
            }
        }
    }
    for (i = 0; i < MAX_SQ; i++) {
        const Squirrel *s = &A.sq[i];
        float dx, dz;
        if (!s->used) continue;
        dx = s->x - eye[0]; dz = s->z - eye[2];
        if (dx * dx + dz * dz > 26.0f * 26.0f || g_tris + 40 > TRI_BUDGET || vis(s->x, s->y, s->z, 0.5f) < 0) continue;
        draw_squirrel(s);
    }
    if (g_no) {
        plat_cache_flush(g_ov[g_buf], (size_t)g_no * sizeof(Vertex));
        r_draw_tris(g_ov[g_buf], g_no, R_PERSIST);
    }
    if (g_nb) {
        plat_cache_flush(g_bv[g_buf], (size_t)g_nb * sizeof(Vertex));
        r_blend(1);
        r_draw_tris(g_bv[g_buf], g_nb, R_PERSIST);
        r_blend(0);
    }
    prof_add(PC_AMB_TRIS, g_tris);
    prof_end(PROF_AMB);
}
