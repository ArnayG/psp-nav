#include "avatar.h"
#include "../ui/palette.h"
#include <math.h>
#include <string.h>

#define AV_MAX 640
/* Two buffers so the one the GPU may still read this frame is never rewritten. */
static Vertex g_buf[2][AV_MAX] __attribute__((aligned(16)));
static int g_n, g_which;

static uint32_t shade(uint32_t c, float k) {
    int r = (int)((c & 0xff) * k), g = (int)(((c >> 8) & 0xff) * k), b = (int)(((c >> 16) & 0xff) * k);
    if (r > 255) r = 255;
    if (g > 255) g = 255;
    if (b > 255) b = 255;
    return 0xff000000u | (b << 16) | (g << 8) | r;
}

static void put(Vertex *v, float x, float y, float z, uint32_t c) { v->abgr = c; v->x = x; v->y = y; v->z = z; }

/* Box centred at (cx, *, cz) spanning y0..y1, optionally swung about the top edge by `swing` radians
 * (rotation about the x axis, positive = forward/-z at the bottom). Baked light: top bright, sides vary. */
static void box(Vertex *out, float cx, float cz, float hw, float hd, float y0, float y1, float swing, uint32_t col) {
    float p[8][3];
    static const int F[6][4] = {{4, 5, 6, 7}, {3, 2, 1, 0}, {0, 1, 5, 4}, {2, 3, 7, 6}, {1, 2, 6, 5}, {3, 0, 4, 7}};
    static const float K[6] = {1.1f, 0.5f, 0.75f, 0.95f, 0.85f, 0.7f}; /* top, bottom, north, south, east, west */
    int i, f, o = 0;
    float cs = cosf(swing), sn = sinf(swing);
    for (i = 0; i < 8; i++) {
        float x = (i & 1) ^ ((i >> 1) & 1) ? hw : -hw;
        float z = (i & 2) ? hd : -hd;
        float y = (i & 4) ? y1 : y0;
        /* rotate about the pivot at (y1) around x axis */
        float dy = y - y1, dz = z;
        p[i][0] = cx + x;
        p[i][1] = y1 + dy * cs - dz * sn;
        p[i][2] = cz + dy * sn + dz * cs;
    }
    for (f = 0; f < 6; f++) {
        uint32_t c = shade(col, K[f]);
        const int *q = F[f];
        put(&out[o++], p[q[0]][0], p[q[0]][1], p[q[0]][2], c);
        put(&out[o++], p[q[1]][0], p[q[1]][1], p[q[1]][2], c);
        put(&out[o++], p[q[2]][0], p[q[2]][1], p[q[2]][2], c);
        put(&out[o++], p[q[0]][0], p[q[0]][1], p[q[0]][2], c);
        put(&out[o++], p[q[2]][0], p[q[2]][1], p[q[2]][2], c);
        put(&out[o++], p[q[3]][0], p[q[3]][1], p[q[3]][2], c);
    }
}

const Vertex *avatar_mesh(float phase, int *n) {
    Vertex *v;
    float s = sinf(phase) * 0.6f;
    g_which ^= 1;
    v = g_buf[g_which];
    g_n = 0;
    box(v + g_n, -0.12f, 0, 0.09f, 0.11f, 0.0f, 0.85f, s, COL_AVATAR_DARK); g_n += 36;     /* legs */
    box(v + g_n, 0.12f, 0, 0.09f, 0.11f, 0.0f, 0.85f, -s, COL_AVATAR_DARK); g_n += 36;
    box(v + g_n, 0, 0, 0.24f, 0.14f, 0.85f, 1.45f, 0, COL_AVATAR); g_n += 36;              /* torso */
    box(v + g_n, -0.32f, 0, 0.07f, 0.08f, 0.82f, 1.42f, -s * 0.8f, shade(COL_AVATAR, 0.85f)); g_n += 36; /* arms */
    box(v + g_n, 0.32f, 0, 0.07f, 0.08f, 0.82f, 1.42f, s * 0.8f, shade(COL_AVATAR, 0.85f)); g_n += 36;
    box(v + g_n, 0, 0, 0.13f, 0.13f, 1.48f, 1.76f, 0, COL_AVATAR_SKIN); g_n += 36;         /* head */
    box(v + g_n, 0, 0.01f, 0.14f, 0.14f, 1.70f, 1.80f, 0, COL_AVATAR_DARK); g_n += 36;     /* hair */
    box(v + g_n, 0, -0.14f, 0.05f, 0.02f, 1.58f, 1.64f, 0, COL_AVATAR_DARK); g_n += 36;    /* "face" marker: shows which way is forward */
    plat_cache_flush(v, (size_t)g_n * sizeof(Vertex));
    *n = g_n;
    return v;
}

/* ---- posed avatar and bike: limbs as oriented boxes ("beams") between two points ---- */

/* Box from p0 to p1 with half-sizes hw (sideways) and hd; faces shaded by a fixed sun in model space. */
static int beam(Vertex *out, const float *p0, const float *p1, float hw, float hd, uint32_t col) {
    float a[3] = {p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]}, s[3], t[3], l, c[8][3];
    static const int F[6][4] = {{0, 1, 3, 2}, {4, 6, 7, 5}, {0, 2, 6, 4}, {1, 5, 7, 3}, {0, 4, 5, 1}, {2, 3, 7, 6}};
    static const float SUN[3] = {0.38f, 0.83f, 0.41f};
    int i, f, o = 0;
    l = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    if (l < 1e-5f) return 0;
    a[0] /= l; a[1] /= l; a[2] /= l;
    /* side axis: world x made perpendicular to the beam (z if the beam runs along x) */
    s[0] = 1 - a[0] * a[0]; s[1] = -a[0] * a[1]; s[2] = -a[0] * a[2];
    l = sqrtf(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]);
    if (l < 0.1f) { s[0] = -a[2] * a[0]; s[1] = -a[2] * a[1]; s[2] = 1 - a[2] * a[2]; l = sqrtf(s[0] * s[0] + s[1] * s[1] + s[2] * s[2]); }
    s[0] /= l; s[1] /= l; s[2] /= l;
    t[0] = a[1] * s[2] - a[2] * s[1]; t[1] = a[2] * s[0] - a[0] * s[2]; t[2] = a[0] * s[1] - a[1] * s[0];
    for (i = 0; i < 8; i++) {
        const float *e = (i & 4) ? p1 : p0;
        float u = (i & 1) ? hw : -hw, w = (i & 2) ? hd : -hd;
        c[i][0] = e[0] + s[0] * u + t[0] * w;
        c[i][1] = e[1] + s[1] * u + t[1] * w;
        c[i][2] = e[2] + s[2] * u + t[2] * w;
    }
    for (f = 0; f < 6; f++) {
        const int *q = F[f];
        float e1[3], e2[3], n[3], nl, k;
        uint32_t cc;
        for (i = 0; i < 3; i++) { e1[i] = c[q[1]][i] - c[q[0]][i]; e2[i] = c[q[2]][i] - c[q[0]][i]; }
        n[0] = e1[1] * e2[2] - e1[2] * e2[1]; n[1] = e1[2] * e2[0] - e1[0] * e2[2]; n[2] = e1[0] * e2[1] - e1[1] * e2[0];
        nl = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]) + 1e-9f;
        k = (n[0] * SUN[0] + n[1] * SUN[1] + n[2] * SUN[2]) / nl;
        k = 0.62f + 0.45f * (k > 0 ? k : -k * 0.25f);
        cc = shade(col, k);
        put(&out[o++], c[q[0]][0], c[q[0]][1], c[q[0]][2], cc);
        put(&out[o++], c[q[1]][0], c[q[1]][1], c[q[1]][2], cc);
        put(&out[o++], c[q[2]][0], c[q[2]][1], c[q[2]][2], cc);
        put(&out[o++], c[q[0]][0], c[q[0]][1], c[q[0]][2], cc);
        put(&out[o++], c[q[2]][0], c[q[2]][1], c[q[2]][2], cc);
        put(&out[o++], c[q[3]][0], c[q[3]][1], c[q[3]][2], cc);
    }
    return o;
}

/* Bike layout (shared by the bike mesh and the riding pose). */
#define WHEEL_R 0.34f
static const float B_REAR[3] = {0, WHEEL_R, 0.52f}, B_FRONT[3] = {0, WHEEL_R, -0.55f};
static const float B_CRANK[3] = {0, 0.30f, 0.02f}, B_SEAT[3] = {0, 0.93f, 0.22f}, B_BAR[3] = {0, 1.02f, -0.44f};
#define CRANK_R 0.17f

/* Two-bone leg in the y-z plane: knee bends forward (-z). */
static void leg_ik(const float *hip, const float *foot, float l1, float l2, float *knee) {
    float dy = foot[1] - hip[1], dz = foot[2] - hip[2], d = sqrtf(dy * dy + dz * dz), a, b, ux, uy;
    if (d > l1 + l2 - 1e-3f) d = l1 + l2 - 1e-3f;
    if (d < 1e-3f) d = 1e-3f;
    a = (l1 * l1 - l2 * l2 + d * d) / (2 * d);
    b = l1 * l1 - a * a;
    b = b > 0 ? sqrtf(b) : 0;
    uy = dy / d; ux = dz / d;              /* unit hip->foot in (z, y) */
    knee[0] = hip[0];
    knee[1] = hip[1] + uy * a + ux * b;    /* perpendicular (z,y) -> (-y, z) picks the forward bend */
    knee[2] = hip[2] + ux * a - uy * b;
    if (knee[2] > hip[2] && knee[2] > foot[2]) { knee[1] = hip[1] + uy * a - ux * b; knee[2] = hip[2] + ux * a + uy * b; }
}

const Vertex *avatar_pose_mesh(int pose, float phase, int *n) {
    Vertex *v;
    int k;
    uint32_t arm = shade(COL_AVATAR, 0.85f);
    if (pose == AV_WALK) return avatar_mesh(phase, n);
    g_which ^= 1;
    v = g_buf[g_which];
    g_n = 0;
    if (pose == AV_RIDE) {
        float pelvis[3] = {0, 0.97f, 0.20f}, neck[3] = {0, 1.47f, -0.04f};
        float h0[3] = {0, 1.50f, -0.07f}, h1[3] = {0, 1.78f, -0.12f};
        for (k = 0; k < 2; k++) {
            float sx = k ? 0.12f : -0.12f, ph = phase + (k ? 3.14159265f : 0);
            float hip[3] = {sx, 0.97f, 0.20f}, foot[3], knee[3];
            float sh[3] = {k ? 0.28f : -0.28f, 1.40f, -0.02f}, hand[3] = {k ? 0.24f : -0.24f, B_BAR[1], B_BAR[2] + 0.02f};
            foot[0] = sx; foot[1] = B_CRANK[1] + CRANK_R * cosf(ph); foot[2] = B_CRANK[2] - CRANK_R * sinf(ph);
            leg_ik(hip, foot, 0.47f, 0.47f, knee);
            g_n += beam(v + g_n, hip, knee, 0.085f, 0.1f, COL_AVATAR_DARK);
            g_n += beam(v + g_n, knee, foot, 0.075f, 0.085f, COL_AVATAR_DARK);
            g_n += beam(v + g_n, sh, hand, 0.065f, 0.07f, arm);
        }
        g_n += beam(v + g_n, pelvis, neck, 0.23f, 0.13f, COL_AVATAR);
        g_n += beam(v + g_n, h0, h1, 0.13f, 0.13f, COL_AVATAR_SKIN);
        h0[1] = 1.72f; h1[1] = 1.82f; h0[2] = h1[2] = -0.11f + 0.01f;
        g_n += beam(v + g_n, h0, h1, 0.14f, 0.14f, COL_AVATAR_DARK);   /* hair */
    } else {
        /* hanging (arms up to the line) or falling (arms out); legs swing a little */
        float s = sinf(phase) * 0.25f;
        for (k = 0; k < 2; k++) {
            float sx = k ? 0.12f : -0.12f, sgn = k ? 1.0f : -1.0f;
            float hip[3] = {sx, 0.88f, 0}, knee[3] = {sx, 0.45f, -0.12f + s * sgn}, foot[3] = {sx, 0.02f, 0.05f + s * sgn};
            float sh[3] = {0.30f * sgn, 1.40f, 0}, hand[3];
            if (pose == AV_HANG) { hand[0] = 0.10f * sgn; hand[1] = 1.95f; hand[2] = -0.05f; }
            else { hand[0] = 0.85f * sgn; hand[1] = 1.55f; hand[2] = 0.05f; }
            g_n += beam(v + g_n, hip, knee, 0.085f, 0.1f, COL_AVATAR_DARK);
            g_n += beam(v + g_n, knee, foot, 0.075f, 0.085f, COL_AVATAR_DARK);
            g_n += beam(v + g_n, sh, hand, 0.065f, 0.07f, arm);
        }
        {
            float a0[3] = {0, 0.85f, 0}, a1[3] = {0, 1.45f, 0}, h0[3] = {0, 1.48f, 0}, h1[3] = {0, 1.76f, 0};
            g_n += beam(v + g_n, a0, a1, 0.24f, 0.14f, COL_AVATAR);
            g_n += beam(v + g_n, h0, h1, 0.13f, 0.13f, COL_AVATAR_SKIN);
            h0[1] = 1.70f; h1[1] = 1.80f; h0[2] = h1[2] = 0.01f;
            g_n += beam(v + g_n, h0, h1, 0.14f, 0.14f, COL_AVATAR_DARK);
            h0[1] = 1.58f; h1[1] = 1.64f; h0[2] = h1[2] = -0.14f;
            g_n += beam(v + g_n, h0, h1, 0.05f, 0.02f, COL_AVATAR_DARK);   /* face marker */
        }
    }
    plat_cache_flush(v, (size_t)g_n * sizeof(Vertex));
    *n = g_n;
    return v;
}

#define BIKE_MAX 1536
static Vertex g_bike[BIKE_MAX] __attribute__((aligned(16)));
static int g_bike_n;

static void wheel(const float *c, uint32_t tire, uint32_t hub) {
    int i, seg = 12;
    for (i = 0; i < seg; i++) {
        float a0 = i * 6.2831853f / seg, a1 = (i + 1) * 6.2831853f / seg;
        float p0[3] = {c[0], c[1] + cosf(a0) * WHEEL_R, c[2] + sinf(a0) * WHEEL_R};
        float p1[3] = {c[0], c[1] + cosf(a1) * WHEEL_R, c[2] + sinf(a1) * WHEEL_R};
        g_bike_n += beam(g_bike + g_bike_n, p0, p1, 0.035f, 0.035f, tire);
    }
    for (i = 0; i < 3; i++) {   /* spokes */
        float a = i * 3.14159265f / 3;
        float p0[3] = {c[0], c[1] + cosf(a) * WHEEL_R * 0.92f, c[2] + sinf(a) * WHEEL_R * 0.92f};
        float p1[3] = {c[0], c[1] - cosf(a) * WHEEL_R * 0.92f, c[2] - sinf(a) * WHEEL_R * 0.92f};
        g_bike_n += beam(g_bike + g_bike_n, p0, p1, 0.006f, 0.006f, hub);
    }
}

const Vertex *bike_mesh(int *n) {
    if (!g_bike_n) {
        uint32_t frame = RGB(28, 118, 150), dark = RGB(30, 30, 32), metal = RGB(170, 172, 176);
        float seat_tube_top[3] = {0, 0.86f, 0.18f}, head_top[3] = {0, 0.92f, -0.40f}, head_bot[3] = {0, 0.62f, -0.47f};
        float fork_end[3] = {0, WHEEL_R, -0.55f};
        float s0[3] = {0, 0.95f, 0.30f}, s1[3] = {0.0f, 0.95f, 0.08f};
        float bl[3] = {-0.27f, B_BAR[1], B_BAR[2]}, br[3] = {0.27f, B_BAR[1], B_BAR[2]}, stem[3] = {0, B_BAR[1], B_BAR[2]};
        float cl[3] = {-0.07f, B_CRANK[1], B_CRANK[2]}, cr[3] = {0.07f, B_CRANK[1], B_CRANK[2]};
        wheel(B_REAR, dark, metal);
        wheel(B_FRONT, dark, metal);
        g_bike_n += beam(g_bike + g_bike_n, B_CRANK, seat_tube_top, 0.03f, 0.03f, frame);     /* seat tube */
        g_bike_n += beam(g_bike + g_bike_n, B_CRANK, head_bot, 0.035f, 0.035f, frame);        /* down tube */
        g_bike_n += beam(g_bike + g_bike_n, seat_tube_top, head_top, 0.03f, 0.03f, frame);    /* top tube */
        g_bike_n += beam(g_bike + g_bike_n, head_bot, head_top, 0.035f, 0.035f, frame);       /* head tube */
        g_bike_n += beam(g_bike + g_bike_n, B_CRANK, B_REAR, 0.022f, 0.03f, frame);           /* chain stay */
        g_bike_n += beam(g_bike + g_bike_n, seat_tube_top, B_REAR, 0.02f, 0.025f, frame);     /* seat stay */
        g_bike_n += beam(g_bike + g_bike_n, head_bot, fork_end, 0.025f, 0.03f, metal);         /* fork */
        g_bike_n += beam(g_bike + g_bike_n, head_top, stem, 0.02f, 0.02f, metal);              /* stem */
        g_bike_n += beam(g_bike + g_bike_n, bl, br, 0.018f, 0.018f, metal);                    /* handlebar */
        g_bike_n += beam(g_bike + g_bike_n, seat_tube_top, B_SEAT, 0.015f, 0.015f, metal);     /* seat post */
        g_bike_n += beam(g_bike + g_bike_n, s0, s1, 0.075f, 0.03f, dark);                      /* saddle */
        g_bike_n += beam(g_bike + g_bike_n, cl, cr, 0.05f, 0.05f, dark);                       /* crank hub */
        plat_cache_flush(g_bike, (size_t)g_bike_n * sizeof(Vertex));
    }
    *n = g_bike_n;
    return g_bike;
}
