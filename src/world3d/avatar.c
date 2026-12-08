/* Player avatar, see avatar.h and docs/ART.md section 4.
 *
 * Every frame a pose function fills a Rig (joint positions plus head angles, brows, props) and build()
 * turns it into geometry: tapered beams for limbs and torso, oriented boxes for hands, shoes, hair, cap
 * and bag, a faceted 8-sided head with a vertex-colour face. A final pass applies squash/stretch and the
 * light: warm on faces toward the sun, cool blue-violet on faces away, a little sky on upward faces. */
#include "avatar.h"
#include "../ui/palette.h"
#include "../app.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define AV_MAX 1800
/* Two buffers so the one the GPU may still read this frame is never rewritten. */
static Vertex g_buf[2][AV_MAX] __attribute__((aligned(16)));
static int g_n, g_which;
static Vertex *g_v;

#define PI 3.14159265f
#define EMISSIVE 0xfe000000u   /* alpha tag: skip lighting (eye glints, phone screen); reset to 255 */

/* ------------------------------------------------------------------ appearance */

static const char *const FIELD_NAME[AVL_FIELDS] = {"Skin", "Hair", "Hair colour", "Top", "Top colour", "Cap", "Bag",
                                                   "Legs", "Sneakers"};
static const char *const SKIN_N[] = {"Fair", "Light", "Tan", "Medium", "Brown", "Deep"};
static const uint32_t SKIN_C[] = {RGB(241, 204, 170), RGB(226, 180, 140), RGB(198, 142, 98), RGB(162, 107, 68),
                                  RGB(122, 78, 49), RGB(86, 55, 42)};
enum { HAIR_SHORT, HAIR_CURLY, HAIR_BUN, HAIR_BUZZ, HAIR_LONG };
static const char *const HAIR_N[] = {"Short", "Curly", "Bun", "Buzz", "Long"};
static const char *const HAIRC_N[] = {"Black", "Brown", "Chestnut", "Auburn", "Blonde", "Grey"};
static const uint32_t HAIRC_C[] = {RGB(38, 32, 34), RGB(74, 50, 36), RGB(110, 66, 38), RGB(140, 58, 34),
                                   RGB(214, 176, 104), RGB(170, 168, 166)};
enum { TOP_HOODIE, TOP_TEE, TOP_JACKET, TOP_JERSEY };
static const char *const TOP_N[] = {"Hoodie", "Tee", "Jacket", "Jersey"};
/* accents (ART.md 3.1) + neutrals (4.3) */
static const char *const COL_N[] = {"Cardinal", "Teal", "Navy", "Coral", "Sun yellow", "Sage", "Olive", "Charcoal",
                                    "Cream", "Denim"};
static const uint32_t COL_C[] = {RGB(163, 38, 42), RGB(47, 143, 138), RGB(46, 74, 110), RGB(224, 122, 95),
                                 RGB(242, 193, 78), RGB(122, 154, 107), RGB(110, 123, 87), RGB(43, 45, 51),
                                 RGB(233, 228, 216), RGB(59, 91, 140)};
enum { CAP_NONE, CAP_FWD, CAP_BACK };
static const char *const CAP_N[] = {"None", "Forward", "Backward"};
enum { BAG_NONE, BAG_DAY, BAG_SLING };
static const char *const BAG_N[] = {"None", "Day pack", "Sling"};
enum { LEGS_JEANS, LEGS_JOGGERS, LEGS_SHORTS, LEGS_KHAKI };
static const char *const LEGS_N[] = {"Jeans", "Joggers", "Shorts", "Khakis"};
static const uint32_t LEGS_C[] = {RGB(52, 74, 112), RGB(56, 58, 66), RGB(74, 86, 104), RGB(176, 156, 118)};
static const char *const SHOE_N[] = {"Coral", "Teal", "Sun yellow", "White", "Cardinal", "Black"};
static const uint32_t SHOE_C[] = {RGB(232, 110, 84), RGB(40, 160, 152), RGB(246, 196, 64), RGB(236, 234, 228),
                                  RGB(178, 40, 44), RGB(40, 40, 44)};

#define NOPT(a) ((int)(sizeof(a) / sizeof((a)[0])))
static const char *const *const OPT_N[AVL_FIELDS] = {SKIN_N, HAIR_N, HAIRC_N, TOP_N, COL_N, CAP_N, BAG_N, LEGS_N, SHOE_N};
static const int OPT_COUNT[AVL_FIELDS] = {NOPT(SKIN_N), NOPT(HAIR_N), NOPT(HAIRC_N), NOPT(TOP_N), NOPT(COL_N),
                                          NOPT(CAP_N), NOPT(BAG_N), NOPT(LEGS_N), NOPT(SHOE_N)};
static const char *const FIELD_KEY[AVL_FIELDS] = {"skin", "hair", "hair_colour", "top", "top_colour", "cap", "bag",
                                                  "legs", "shoes"};

/* default: the old cardinal figure, now a cardinal hoodie, jeans and coral sneakers */
static AvatarLook g_look = {{1, HAIR_SHORT, 1, TOP_HOODIE, 0, CAP_NONE, BAG_DAY, LEGS_JEANS, 0}};
static int g_look_loaded;

int avatar_look_field_count(int f) { return f >= 0 && f < AVL_FIELDS ? OPT_COUNT[f] : 0; }
const char *avatar_look_field_name(int f) { return f >= 0 && f < AVL_FIELDS ? FIELD_NAME[f] : ""; }
const char *avatar_look_option_name(int f, int o) {
    if (f < 0 || f >= AVL_FIELDS || o < 0 || o >= OPT_COUNT[f]) return "";
    return OPT_N[f][o];
}

static void look_clamp(AvatarLook *l) {
    int f;
    for (f = 0; f < AVL_FIELDS; f++)
        if (l->v[f] >= OPT_COUNT[f]) l->v[f] = 0;
}

static void ensure_loaded(void) {
    if (g_look_loaded) return;
    g_look_loaded = 1;
    if (g_app.data_dir[0]) avatar_look_load(app_path("user/appearance.ini"));
}

const AvatarLook *avatar_look(void) { ensure_loaded(); return &g_look; }
void avatar_look_set(const AvatarLook *l) { g_look_loaded = 1; g_look = *l; look_clamp(&g_look); }

void avatar_look_randomize(AvatarLook *l, unsigned seed) {
    int f;
    for (f = 0; f < AVL_FIELDS; f++) {
        seed = seed * 1103515245u + 12345u;
        l->v[f] = (unsigned char)((seed >> 16) % (unsigned)OPT_COUNT[f]);
    }
}

int avatar_look_load(const char *path) {
    size_t size = 0;
    char *b = plat_load_file(path, &size), *p, *e;
    int f;
    if (!b) return -1;
    for (p = b; p < b + size; p = e + 1) {
        char key[24];
        int val;
        for (e = p; e < b + size && *e != '\n'; e++) {}
        if (e - p > 0 && e - p < 60) {
            char line[64];
            memcpy(line, p, (size_t)(e - p));
            line[e - p] = 0;
            if (sscanf(line, " %23[a-z_] = %d", key, &val) == 2)
                for (f = 0; f < AVL_FIELDS; f++)
                    if (!strcmp(key, FIELD_KEY[f]) && val >= 0 && val < OPT_COUNT[f]) g_look.v[f] = (unsigned char)val;
        }
    }
    plat_free_aligned(b);
    return 0;
}

int avatar_look_save(const char *path, const char *dir) {
    char b[512];
    int n = snprintf(b, sizeof(b), "; PSP Nav avatar (START > Appearance)\n"), f;
    for (f = 0; f < AVL_FIELDS && n < (int)sizeof(b); f++) n += snprintf(b + n, sizeof(b) - (size_t)n, "%s = %d\n", FIELD_KEY[f], g_look.v[f]);
    if (n >= (int)sizeof(b)) return -1;
    if (dir) plat_mkdir(dir);
    return plat_write_file(path, b, (size_t)n);
}

/* ------------------------------------------------------------------ geometry helpers */

typedef float V3[3];
static void v_set(float *o, float x, float y, float z) { o[0] = x; o[1] = y; o[2] = z; }
static void v_sub(float *o, const float *a, const float *b) { o[0] = a[0] - b[0]; o[1] = a[1] - b[1]; o[2] = a[2] - b[2]; }
static void v_mad(float *o, const float *a, const float *d, float s) { o[0] = a[0] + d[0] * s; o[1] = a[1] + d[1] * s; o[2] = a[2] + d[2] * s; }
static void v_lerp(float *o, const float *a, const float *b, float t) { o[0] = a[0] + (b[0] - a[0]) * t; o[1] = a[1] + (b[1] - a[1]) * t; o[2] = a[2] + (b[2] - a[2]) * t; }
static float v_len(const float *a) { return sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]); }
static void v_norm(float *a) { float l = v_len(a); if (l > 1e-6f) { a[0] /= l; a[1] /= l; a[2] /= l; } }
static void v_cross(float *o, const float *a, const float *b) {
    float x = a[1] * b[2] - a[2] * b[1], y = a[2] * b[0] - a[0] * b[2], z = a[0] * b[1] - a[1] * b[0];
    o[0] = x; o[1] = y; o[2] = z;
}

static uint32_t mix(uint32_t a, uint32_t b, float t) {
    int r = (int)((a & 0xff) + (((int)(b & 0xff)) - (int)(a & 0xff)) * t);
    int g = (int)(((a >> 8) & 0xff) + (((int)((b >> 8) & 0xff)) - (int)((a >> 8) & 0xff)) * t);
    int bl = (int)(((a >> 16) & 0xff) + (((int)((b >> 16) & 0xff)) - (int)((a >> 16) & 0xff)) * t);
    return (a & 0xff000000u) | ((uint32_t)bl << 16) | ((uint32_t)g << 8) | (uint32_t)r;
}
static uint32_t scale(uint32_t c, float k) { return mix(c & 0xff000000u, c, k); }

static void emit(const float *p, uint32_t c) {
    Vertex *v;
    if (g_n >= AV_MAX) return;
    v = &g_v[g_n++];
    v->abgr = c; v->x = p[0]; v->y = p[1]; v->z = p[2];
}
static void tri(const float *a, const float *b, const float *c, uint32_t col) {
    if (g_n + 3 > AV_MAX) return;
    emit(a, col); emit(b, col); emit(c, col);
}
static void quad4(const float *a, const float *b, const float *c, const float *d, uint32_t col) {
    tri(a, b, c, col); tri(a, c, d, col);
}

/* Oriented box: centre c, unit axes ax ay az, half sizes. Faces wound outward. */
static void obox(const float *c, const float *ax, const float *ay, const float *az, float hx, float hy, float hz, uint32_t col) {
    V3 p[8];
    int i;
    static const int F[6][4] = {{0, 2, 3, 1}, {4, 5, 7, 6}, {0, 1, 5, 4}, {2, 6, 7, 3}, {0, 4, 6, 2}, {1, 3, 7, 5}};
    for (i = 0; i < 8; i++) {
        float sx = (i & 1) ? hx : -hx, sy = (i & 2) ? hy : -hy, sz = (i & 4) ? hz : -hz;
        p[i][0] = c[0] + ax[0] * sx + ay[0] * sy + az[0] * sz;
        p[i][1] = c[1] + ax[1] * sx + ay[1] * sy + az[1] * sz;
        p[i][2] = c[2] + ax[2] * sx + ay[2] * sy + az[2] * sz;
    }
    {   /* left-handed axes mirror the box: reverse the winding so faces stay outward */
        V3 xy;
        int lh;
        v_cross(xy, ax, ay);
        lh = xy[0] * az[0] + xy[1] * az[1] + xy[2] * az[2] < 0;
        for (i = 0; i < 6; i++) {
            if (lh) quad4(p[F[i][0]], p[F[i][3]], p[F[i][2]], p[F[i][1]], col);
            else quad4(p[F[i][0]], p[F[i][1]], p[F[i][2]], p[F[i][3]], col);
        }
    }
}
static const float AX[3] = {1, 0, 0}, AY[3] = {0, 1, 0}, AZ[3] = {0, 0, 1};

/* Tapered beam p0 -> p1: half width/depth w0,d0 at p0 and w1,d1 at p1. Side axis = `side` made
 * perpendicular to the beam (falls back to z when parallel). */
static void tbeam_side(const float *p0, const float *p1, float w0, float d0, float w1, float d1, const float *side, uint32_t col) {
    V3 a, s, t, c[8];
    float d;
    int i;
    static const int F[6][4] = {{0, 1, 3, 2}, {4, 6, 7, 5}, {0, 2, 6, 4}, {1, 5, 7, 3}, {0, 4, 5, 1}, {2, 3, 7, 6}};
    v_sub(a, p1, p0);
    if (v_len(a) < 1e-5f) return;
    v_norm(a);
    d = side[0] * a[0] + side[1] * a[1] + side[2] * a[2];
    v_mad(s, side, a, -d);
    if (v_len(s) < 0.1f) { v_set(s, -a[2] * a[0], -a[2] * a[1], 1 - a[2] * a[2]); }
    v_norm(s);
    v_cross(t, a, s);
    for (i = 0; i < 8; i++) {
        const float *e = (i & 4) ? p1 : p0;
        float w = (i & 4) ? w1 : w0, dd = (i & 4) ? d1 : d0;
        float u = (i & 1) ? w : -w, v = (i & 2) ? dd : -dd;
        c[i][0] = e[0] + s[0] * u + t[0] * v;
        c[i][1] = e[1] + s[1] * u + t[1] * v;
        c[i][2] = e[2] + s[2] * u + t[2] * v;
    }
    for (i = 0; i < 6; i++) quad4(c[F[i][0]], c[F[i][3]], c[F[i][2]], c[F[i][1]], col);   /* (s, t, a) is right-handed */
}
static void tbeam(const float *p0, const float *p1, float w0, float d0, float w1, float d1, uint32_t col) {
    tbeam_side(p0, p1, w0, d0, w1, d1, AX, col);
}

/* ---- head frame: local (x right, y up, z back) -> model ---- */
static V3 g_hc, g_hx, g_hy, g_hz;
static void head_frame(const float *c, float yaw, float pitch) {
    float cy = cosf(yaw), sy = sinf(yaw), cp = cosf(pitch), sp = sinf(pitch);
    /* pitch (+ = look down: the face (-z) tips toward -y), then yaw (+ = turn left) */
    float x[3] = {1, 0, 0}, y[3] = {0, cp, -sp}, z[3] = {0, sp, cp};
    int i;
    float *o[3] = {g_hx, g_hy, g_hz};
    const float *in[3] = {x, y, z};
    for (i = 0; i < 3; i++) {
        o[i][0] = in[i][0] * cy + in[i][2] * sy;
        o[i][1] = in[i][1];
        o[i][2] = -in[i][0] * sy + in[i][2] * cy;
    }
    v_set(g_hc, c[0], c[1], c[2]);
}
static void hp(float *o, float x, float y, float z) {
    o[0] = g_hc[0] + g_hx[0] * x + g_hy[0] * y + g_hz[0] * z;
    o[1] = g_hc[1] + g_hx[1] * x + g_hy[1] * y + g_hz[1] * z;
    o[2] = g_hc[2] + g_hx[2] * x + g_hy[2] * y + g_hz[2] * z;
}
static void hbox(float x, float y, float z, float hx, float hy, float hz, uint32_t col) {
    V3 c;
    hp(c, x, y, z);
    obox(c, g_hx, g_hy, g_hz, hx, hy, hz, col);
}
/* Flat face decal on the head front (facing -z local). */
static void hdecal(float x, float y, float z, float hx, float hy, uint32_t col) {
    V3 a, b, c, d;
    hp(a, x - hx, y - hy, z); hp(b, x + hx, y - hy, z); hp(c, x + hx, y + hy, z); hp(d, x - hx, y + hy, z);
    quad4(a, d, c, b, col);   /* faces -z (the face side) */
}

/* Faceted 8-sided head: rings (y, radius scale), a flat face toward -z. */
#define HEAD_RX 0.150f
#define HEAD_RY 0.170f
#define HEAD_RZ 0.158f
static void head_mesh(uint32_t skin) {
    static const float RY[3] = {-0.62f, 0.08f, 0.62f}, RS[3] = {0.78f, 1.0f, 0.86f};
    V3 ring[3][8], top, bot;
    int r, i;
    for (r = 0; r < 3; r++)
        for (i = 0; i < 8; i++) {
            float a = (i + 0.5f) * (2 * PI / 8);
            hp(ring[r][i], sinf(a) * HEAD_RX * RS[r], RY[r] * HEAD_RY, -cosf(a) * HEAD_RZ * RS[r]);
        }
    hp(top, 0, HEAD_RY, 0.01f);
    hp(bot, 0, -HEAD_RY, -0.03f);   /* chin a touch forward */
    for (i = 0; i < 8; i++) {
        int j = (i + 1) & 7;
        tri(top, ring[2][j], ring[2][i], skin);
        tri(bot, ring[0][i], ring[0][j], skin);
        for (r = 0; r < 2; r++) quad4(ring[r][i], ring[r + 1][i], ring[r + 1][j], ring[r][j], skin);
    }
}

/* ------------------------------------------------------------------ rig */

typedef struct {
    V3 pelvis, chest, head;
    float head_yaw, head_pitch;
    V3 sh[2], el[2], ha[2];
    V3 hip[2], kn[2], ft[2];
    float brow;      /* 0 rest, 1 raised */
    int phone;       /* right hand holds a phone */
    int fist;        /* hands closed (pumping) */
    int seated;      /* on the bike: shoes flat on the pedals */
} Rig;

/* Two-bone limb in the plane holding `bend` (unit, the way the middle joint should go). */
static void ik2(const float *a, const float *c, float l1, float l2, const float *bend, float *mid) {
    V3 d, perp;
    float len, x, h, k;
    v_sub(d, c, a);
    len = v_len(d);
    if (len > l1 + l2 - 1e-3f) len = l1 + l2 - 1e-3f;
    if (len < 1e-3f) { v_mad(mid, a, bend, l1); return; }
    v_norm(d);
    x = (l1 * l1 - l2 * l2 + len * len) / (2 * len);
    h = l1 * l1 - x * x;
    h = h > 0 ? sqrtf(h) : 0;
    k = bend[0] * d[0] + bend[1] * d[1] + bend[2] * d[2];
    v_mad(perp, bend, d, -k);
    v_norm(perp);
    mid[0] = a[0] + d[0] * x + perp[0] * h;
    mid[1] = a[1] + d[1] * x + perp[1] * h;
    mid[2] = a[2] + d[2] * x + perp[2] * h;
}

#define THIGH 0.42f
#define SHIN 0.40f
#define UPARM 0.27f
#define FOREARM 0.25f
static const float KNEE_BEND[3] = {0, 0, -1};

/* Rotate p about pivot around the x axis: + = the top tips forward (toward -z). */
static void tip_fwd(float *p, const float *pivot, float a) {
    float y = p[1] - pivot[1], z = p[2] - pivot[2], c = cosf(a), s = sinf(a);
    p[1] = pivot[1] + y * c + z * s;
    p[2] = pivot[2] - y * s + z * c;
}

/* Upper body above the pelvis: chest, head, shoulders, arms. lean tips it forward about the pelvis. */
static void upper_body(Rig *r, float lean) {
    int k;
    v_set(r->chest, r->pelvis[0], r->pelvis[1] + 0.47f, r->pelvis[2]);
    v_set(r->head, r->pelvis[0], r->pelvis[1] + 0.69f, r->pelvis[2] - 0.01f);
    for (k = 0; k < 2; k++) v_set(r->sh[k], r->chest[0] + (k ? 0.235f : -0.235f), r->chest[1] - 0.04f, r->chest[2]);
    if (lean != 0) {
        tip_fwd(r->chest, r->pelvis, lean);
        tip_fwd(r->head, r->pelvis, lean);
        for (k = 0; k < 2; k++) tip_fwd(r->sh[k], r->pelvis, lean);
    }
}

/* Arm from the shoulder: swing (+ = forward), out (abduction), elbow bend (rad). */
static void arm_swing(Rig *r, int k, float swing, float out, float bend) {
    float sg = k ? 1.0f : -1.0f;
    V3 d1, d2;
    v_set(d1, sinf(out) * sg, -cosf(swing) * cosf(out), -sinf(swing) * cosf(out));
    v_mad(r->el[k], r->sh[k], d1, UPARM);
    v_set(d2, sinf(out) * sg * 0.6f, -cosf(swing + bend), -sinf(swing + bend));
    v_norm(d2);
    v_mad(r->ha[k], r->el[k], d2, FOREARM);
}
/* Arm reaching for a hand target (elbow solved; elbows point back/out). */
static void arm_to(Rig *r, int k, const float *hand) {
    V3 bend;
    v_set(bend, k ? 0.5f : -0.5f, -0.3f, 0.8f);
    v_norm(bend);
    ik2(r->sh[k], hand, UPARM, FOREARM, bend, r->el[k]);
    {
        V3 d;
        v_sub(d, hand, r->el[k]);
        v_norm(d);
        v_mad(r->ha[k], r->el[k], d, FOREARM);
    }
}
static void legs_to(Rig *r, const float *f0, const float *f1, float stance) {
    int k;
    for (k = 0; k < 2; k++) {
        v_set(r->hip[k], r->pelvis[0] + (k ? stance : -stance), r->pelvis[1] - 0.04f, r->pelvis[2]);
        v_set(r->ft[k], (k ? f1 : f0)[0], (k ? f1 : f0)[1], (k ? f1 : f0)[2]);
        ik2(r->hip[k], r->ft[k], THIGH, SHIN, KNEE_BEND, r->kn[k]);
    }
}

/* ------------------------------------------------------------------ animation state */

/* The actor being built (set by avatar_build for the duration of one mesh) and the player's own state. */
static const AvatarAnim *A;
static const AvatarLook *g_cur_look;
static AvatarAnim g_player;
static int g_player_init;

static const float EMOTE_LEN[AV_EMOTE_COUNT] = {0, 1.3f, 1.5f, 1.1f, 0.55f};

static float clamp01(float x) { return x < 0 ? 0 : x > 1 ? 1 : x; }
static float smooth(float x) { x = clamp01(x); return x * x * (3 - 2 * x); }
/* 0 -> 1 -> 0 envelope over [0, len] with ramps of `ramp` seconds */
static float env(float t, float len, float ramp) { return smooth(t / ramp) * smooth((len - t) / ramp); }

void avatar_anim_reset(AvatarAnim *a) {
    memset(a, 0, sizeof(*a));
    a->blink_t = 2.5f;
    a->was_ground = 1;
    a->st.on_ground = 1;
}
void avatar_anim_input(AvatarAnim *a, const AvatarState *s) { a->st = *s; }
void avatar_anim_emote(AvatarAnim *a, int e) {
    if (e <= AV_EMOTE_NONE || e >= AV_EMOTE_COUNT) return;
    a->emote = e;
    a->emote_t = 0;
    a->idle_t = 0;
}
float avatar_emote_length(int e) { return e > AV_EMOTE_NONE && e < AV_EMOTE_COUNT ? EMOTE_LEN[e] : 0; }

void avatar_anim_update(AvatarAnim *a, float dt) {
    int ground = a->st.on_ground || (a->st.speed == 0 && a->st.vy == 0 && !a->st.reach);
    if (!(dt > 0)) dt = 0;            /* also NaN */
    if (dt > 5.0f) dt = 5.0f;         /* a long hitch (zone load) still finishes any gesture; bounded */
    a->t += dt;
    if (a->t > 3600.0f) a->t -= 3600.0f;   /* keep float precision for the breathing / blink clocks */
    if (a->emote) {
        a->emote_t += dt;
        if (a->emote_t >= EMOTE_LEN[a->emote]) { a->emote = AV_EMOTE_NONE; a->emote_t = 0; }
    }
    if (ground && !a->was_ground && a->air_t > 0.2f) a->land_t = 0.16f;
    a->was_ground = ground;
    a->air_t = ground ? 0 : a->air_t + dt;
    if (a->land_t > 0) a->land_t -= dt;
    if (ground && a->st.speed < 0.25f && !a->emote) a->idle_t += dt;
    else a->idle_t = 0;
    a->blink_t -= dt;
    if (a->blink_t < -0.12f) a->blink_t = 2.0f + (float)((int)(a->t * 7.3f) % 30) * 0.1f;
}

AvatarAnim *avatar_player(void) {
    if (!g_player_init) { g_player_init = 1; avatar_anim_reset(&g_player); }
    return &g_player;
}
void avatar_state(const AvatarState *s) { avatar_anim_input(avatar_player(), s); }
void avatar_emote(int e) { avatar_anim_emote(avatar_player(), e); }
int avatar_emote_active(void) { return avatar_player()->emote != AV_EMOTE_NONE; }

/* ------------------------------------------------------------------ poses */

static void pose_stand(Rig *r, float t) {
    float breathe = sinf(t * 1.7f) * 0.006f;
    V3 f0 = {-0.11f, 0.075f, 0.0f}, f1 = {0.11f, 0.075f, 0.0f};
    v_set(r->pelvis, 0, 0.89f, 0);
    upper_body(r, 0.02f);
    r->chest[1] += breathe;
    r->head[1] += breathe;
    r->sh[0][1] += breathe; r->sh[1][1] += breathe;
    arm_swing(r, 0, 0.04f, 0.12f, 0.18f);
    arm_swing(r, 1, 0.04f, 0.12f, 0.18f);
    legs_to(r, f0, f1, 0.1f);
}

static void pose_walk(Rig *r, float ph, float t) {
    float ws = A->st.walk_speed > 0 ? A->st.walk_speed : 1.6f, ss = A->st.sprint_speed > ws ? A->st.sprint_speed : 5.5f;
    float a = clamp01(A->st.speed / ws), s = clamp01((A->st.speed - ws * 1.1f) / (ss - ws * 1.1f));
    float stride = (0.21f + 0.17f * s) * a, lift = (0.08f + 0.07f * s) * a;
    float bounce = (0.022f + 0.03f * s) * a, lean = 0.04f + 0.21f * s;
    V3 f[2];
    int k;
    v_set(r->pelvis, sinf(ph) * 0.016f * a, 0.89f - 0.03f * s + bounce * 0.5f * cosf(2 * ph), 0.02f * s);
    for (k = 0; k < 2; k++) {
        float pk = ph + (k ? PI : 0), c = cosf(pk);
        v_set(f[k], (k ? 0.11f : -0.11f), 0.075f + (c > 0 ? c * lift : 0), -sinf(pk) * stride + 0.03f * s);
    }
    upper_body(r, lean);
    for (k = 0; k < 2; k++) {   /* arms counter-swing: the left arm goes with the right leg */
        float pk = ph + (k ? 0 : PI);
        arm_swing(r, k, -sinf(pk) * (0.45f + 0.3f * s) * a + 0.04f + lean * 0.3f, 0.12f, 0.18f + 1.2f * s - 0.1f * sinf(pk) * a);
    }
    r->fist = s > 0.5f;
    legs_to(r, f[0], f[1], 0.1f);
    (void)t;
}

/* After a few seconds standing still: look around, stretch, check the phone (one at a time). */
static void idle_fidget(Rig *r, float t) {
    const float START = 4.0f, LEN = 3.6f, GAP = 4.5f;
    float u, e;
    int which;
    if (A->idle_t < START) return;
    u = fmodf(A->idle_t - START, LEN + GAP);
    which = (int)((A->idle_t - START) / (LEN + GAP)) % 3;
    if (u > LEN) return;
    e = env(u, LEN, 0.5f);
    if (which == 0) {           /* look around */
        r->head_yaw = sinf(u / LEN * 2 * PI) * 0.75f * e;
        r->head_pitch = -0.08f * e;
        r->brow = 0.4f * e;
    } else if (which == 1) {    /* stretch: arms overhead, rise on the toes */
        V3 h0, h1;
        v_set(h0, -0.10f, r->chest[1] + 0.62f, -0.02f);
        v_set(h1, 0.10f, r->chest[1] + 0.62f, -0.02f);
        v_lerp(h0, r->ha[0], h0, e);
        v_lerp(h1, r->ha[1], h1, e);
        arm_to(r, 0, h0);
        arm_to(r, 1, h1);
        r->head_pitch = -0.25f * e;
        r->brow = e;
    } else {                    /* check the phone */
        V3 h;
        v_set(h, 0.06f, r->chest[1] - 0.22f, r->chest[2] - 0.26f);
        v_lerp(h, r->ha[1], h, e);
        arm_to(r, 1, h);
        r->head_pitch = 0.42f * e;
        r->phone = e > 0.3f;
    }
    (void)t;
}

static void apply_emote(Rig *r) {
    float u = A->emote_t, L = EMOTE_LEN[A->emote], e = env(u, L, 0.18f);
    V3 h;
    switch (A->emote) {
    case AV_EMOTE_CHEER: {      /* two fist pumps, a little hop */
        float pump = 0.5f + 0.5f * cosf(u * 2 * PI * 2.2f);
        v_set(h, 0.16f, r->chest[1] + 0.45f + 0.15f * pump, -0.05f);
        v_lerp(h, r->ha[1], h, e);
        arm_to(r, 1, h);
        v_set(h, -0.25f, r->chest[1] - 0.15f, -0.18f);
        v_lerp(h, r->ha[0], h, e * 0.8f);
        arm_to(r, 0, h);
        r->fist = 1;
        r->brow = e;
        r->head_pitch = -0.2f * e;
        break;
    }
    case AV_EMOTE_WAVE:
        v_set(h, 0.30f + 0.08f * sinf(u * 2 * PI * 2.5f), r->chest[1] + 0.32f, -0.08f);
        v_lerp(h, r->ha[1], h, e);
        arm_to(r, 1, h);
        r->brow = 0.6f * e;
        break;
    case AV_EMOTE_SHRUG: {
        int k;
        for (k = 0; k < 2; k++) {
            r->sh[k][1] += 0.06f * e;
            v_set(h, k ? 0.36f : -0.36f, r->chest[1] - 0.28f, -0.16f);
            v_lerp(h, r->ha[k], h, e);
            arm_to(r, k, h);
        }
        r->head_yaw = 0.15f * e;
        r->brow = e;
        break;
    }
    default: break;
    }
}

/* Squash/stretch factor (y scale) from jumps, landings, the cheer hop and stepping out of a car. */
static float squash(void) {
    float sy = 1.0f;
    if (A->land_t > 0) sy -= 0.12f * sinf(A->land_t / 0.16f * PI);
    else if (!A->was_ground && A->st.vy > 1.0f) sy = 1.05f;
    if (A->emote == AV_EMOTE_STEP_OUT) sy *= 0.82f + 0.18f * smooth(A->emote_t / EMOTE_LEN[AV_EMOTE_STEP_OUT]);
    return sy;
}

/* ------------------------------------------------------------------ build */

static uint32_t look_col(int field) {
    const AvatarLook *l = g_cur_look;
    switch (field) {
    case AVL_SKIN: return SKIN_C[l->v[AVL_SKIN]];
    case AVL_HAIR_COL: return HAIRC_C[l->v[AVL_HAIR_COL]];
    case AVL_TOP_COL: return COL_C[l->v[AVL_TOP_COL]];
    case AVL_LEGS: return LEGS_C[l->v[AVL_LEGS]];
    case AVL_SHOES: return SHOE_C[l->v[AVL_SHOES]];
    }
    return RGB(128, 128, 128);
}

static void shoe(const float *ankle, int seated, uint32_t col) {
    V3 c, ay = {0, 1, 0}, az = {0, 0, 1};
    uint32_t sole = RGB(240, 238, 230);
    (void)seated;
    v_set(c, ankle[0], ankle[1] - 0.025f, ankle[2] - 0.045f);
    obox(c, AX, ay, az, 0.062f, 0.042f, 0.125f, col);
    c[1] -= 0.05f;
    obox(c, AX, ay, az, 0.066f, 0.014f, 0.13f, sole);
}

static void hand_box(const float *el, const float *ha, int fist, uint32_t skin) {
    V3 d, side, up, c;
    v_sub(d, ha, el);
    v_norm(d);
    v_set(side, 1, 0, 0);
    v_cross(up, d, side);
    if (v_len(up) < 0.1f) { v_set(side, 0, 0, 1); v_cross(up, d, side); }
    v_norm(up);
    v_cross(side, up, d);
    v_mad(c, ha, d, fist ? 0.035f : 0.05f);
    obox(c, side, d, up, 0.052f, fist ? 0.05f : 0.07f, 0.04f, skin);
}

static void build(const Rig *r) {
    const AvatarLook *l = g_cur_look;
    uint32_t skin = look_col(AVL_SKIN), hair = look_col(AVL_HAIR_COL), top = look_col(AVL_TOP_COL);
    uint32_t legs = look_col(AVL_LEGS), shoes = look_col(AVL_SHOES);
    uint32_t top_dk = scale(top, 0.78f), inner = RGB(233, 228, 216);
    int style = l->v[AVL_TOP], k, long_sleeve = style == TOP_HOODIE || style == TOP_JACKET;
    V3 up, fwd, rt, c, neck;
    if (style == TOP_JACKET && l->v[AVL_TOP_COL] == 8) inner = RGB(43, 45, 51);   /* cream jacket: dark tee */

    /* torso frame */
    v_sub(up, r->chest, r->pelvis);
    v_norm(up);
    v_set(rt, 1, 0, 0);
    v_cross(fwd, up, rt);   /* = -z when upright */
    v_norm(fwd);

    /* legs */
    for (k = 0; k < 2; k++) {
        uint32_t shin = l->v[AVL_LEGS] == LEGS_SHORTS ? skin : legs;
        V3 mid;
        tbeam(r->hip[k], r->kn[k], 0.088f, 0.095f, 0.072f, 0.078f, legs);
        if (l->v[AVL_LEGS] == LEGS_SHORTS) {   /* hem just above the knee, then bare shin */
            v_lerp(mid, r->hip[k], r->kn[k], 0.82f);
            tbeam(mid, r->kn[k], 0.076f, 0.082f, 0.074f, 0.08f, legs);
        }
        tbeam(r->kn[k], r->ft[k], l->v[AVL_LEGS] == LEGS_SHORTS ? 0.058f : 0.07f, 0.07f,
              l->v[AVL_LEGS] == LEGS_JOGGERS ? 0.05f : 0.062f, 0.062f, shin);
        shoe(r->ft[k], r->seated, shoes);
    }

    /* torso: tapered, hips to chest */
    {
        float wb = style == TOP_HOODIE ? 0.205f : 0.19f, wt = style == TOP_HOODIE ? 0.262f : 0.25f;
        V3 hem;
        v_mad(hem, r->pelvis, up, -0.05f);
        tbeam(hem, r->chest, wb, 0.125f, wt, 0.14f, top);
        /* belt line (legs colour) just under the hem so tops don't float */
        v_mad(c, r->pelvis, up, -0.07f);
        tbeam(c, hem, 0.19f, 0.118f, 0.195f, 0.12f, legs);
    }
    if (style == TOP_HOODIE) {
        V3 p0, p1;
        /* hood bunched behind the neck */
        v_mad(c, r->chest, up, 0.01f);
        v_mad(c, c, fwd, -0.12f);
        obox(c, rt, up, fwd, 0.15f, 0.065f, 0.06f, top_dk);
        /* kangaroo pocket */
        v_mad(p0, r->pelvis, up, 0.06f);
        v_mad(p0, p0, fwd, 0.13f);
        v_mad(p1, p0, up, 0.13f);
        tbeam(p0, p1, 0.13f, 0.01f, 0.12f, 0.01f, top_dk);
        /* drawstrings */
        v_mad(p0, r->chest, fwd, 0.145f); v_mad(p0, p0, up, -0.04f); p0[0] -= 0.05f;
        v_mad(p1, p0, up, -0.12f);
        tbeam(p0, p1, 0.008f, 0.006f, 0.008f, 0.006f, inner);
        p0[0] += 0.1f; p1[0] += 0.1f;
        tbeam(p0, p1, 0.008f, 0.006f, 0.008f, 0.006f, inner);
    } else if (style == TOP_JACKET) {
        V3 p0, p1;   /* open front: the tee shows in a strip, collar behind the neck */
        v_mad(p0, r->pelvis, fwd, 0.13f);
        v_mad(p1, r->chest, fwd, 0.142f);
        v_mad(p1, p1, up, -0.02f);
        tbeam(p0, p1, 0.06f, 0.006f, 0.07f, 0.006f, inner);
        v_mad(c, r->chest, fwd, -0.06f);
        obox(c, rt, up, fwd, 0.13f, 0.035f, 0.1f, top_dk);
    } else if (style == TOP_JERSEY) {
        V3 p0, p1;   /* contrasting side panels and a number-less chest band (no logos) */
        v_mad(p0, r->chest, up, -0.12f);
        v_mad(p0, p0, fwd, 0.142f);
        v_mad(p1, p0, up, -0.06f);
        tbeam(p0, p1, 0.2f, 0.006f, 0.19f, 0.006f, inner);
    }
    /* bag */
    if (l->v[AVL_BAG] != BAG_NONE) {
        uint32_t bag = l->v[AVL_TOP_COL] == 1 ? RGB(46, 74, 110) : RGB(47, 143, 138);   /* teal pack (navy on a teal top) */
        uint32_t strap = scale(bag, 0.7f);
        V3 p0, p1;
        if (l->v[AVL_BAG] == BAG_DAY) {
            v_lerp(c, r->pelvis, r->chest, 0.55f);
            v_mad(c, c, fwd, -0.2f);
            obox(c, rt, up, fwd, 0.16f, 0.2f, 0.07f, bag);
            v_mad(c, c, fwd, -0.075f);
            v_mad(c, c, up, -0.06f);
            obox(c, rt, up, fwd, 0.11f, 0.09f, 0.025f, scale(bag, 0.85f));   /* front pocket */
            for (k = 0; k < 2; k++) {
                v_mad(p0, r->chest, fwd, 0.145f); p0[0] += k ? 0.11f : -0.11f;
                v_mad(p1, p0, up, -0.3f);
                tbeam(p0, p1, 0.022f, 0.006f, 0.022f, 0.006f, strap);
            }
        } else {
            v_mad(p0, r->chest, fwd, 0.148f); p0[0] += 0.14f;
            v_mad(p1, r->pelvis, fwd, 0.135f); p1[0] -= 0.13f;
            tbeam_side(p0, p1, 0.022f, 0.006f, 0.022f, 0.006f, AZ, strap);
            v_mad(c, r->pelvis, fwd, -0.15f); c[0] -= 0.1f; c[1] += 0.12f;
            obox(c, rt, up, fwd, 0.1f, 0.08f, 0.05f, bag);
        }
    }

    /* arms and hands */
    for (k = 0; k < 2; k++) {
        V3 cuff;
        tbeam(r->sh[k], r->el[k], 0.07f, 0.072f, 0.06f, 0.062f, long_sleeve || style == TOP_JERSEY ? top : top);
        if (long_sleeve) {
            tbeam(r->el[k], r->ha[k], 0.058f, 0.06f, 0.052f, 0.054f, top);
            v_lerp(cuff, r->el[k], r->ha[k], 0.86f);
            tbeam(cuff, r->ha[k], 0.056f, 0.058f, 0.056f, 0.058f, top_dk);
        } else {
            tbeam(r->el[k], r->ha[k], 0.05f, 0.052f, 0.045f, 0.047f, skin);
        }
        hand_box(r->el[k], r->ha[k], r->fist, skin);
    }
    if (r->phone) {
        V3 d, c2;
        v_sub(d, r->ha[1], r->el[1]);
        v_norm(d);
        v_mad(c2, r->ha[1], d, 0.06f);
        c2[1] += 0.03f;
        obox(c2, AX, AY, AZ, 0.035f, 0.06f, 0.008f, RGB(30, 30, 34));
        c2[2] -= 0.009f;   /* the screen faces the head: it is on the back of the phone relative to -z */
        c2[2] += 0.018f;
        obox(c2, AX, AY, AZ, 0.028f, 0.05f, 0.002f, EMISSIVE | (RGB(170, 220, 255) & 0xffffffu));
    }

    /* neck and head */
    v_lerp(neck, r->chest, r->head, 0.6f);
    tbeam(r->chest, neck, 0.06f, 0.06f, 0.058f, 0.058f, skin);
    head_frame(r->head, r->head_yaw, r->head_pitch);
    head_mesh(skin);
    {
        float fz = -HEAD_RZ * 0.925f - 0.004f, by = 0.058f + 0.022f * r->brow;
        int blink = A->blink_t < 0;
        uint32_t eye = RGB(36, 30, 44), blush = mix(skin, RGB(232, 120, 110), 0.35f), lip = mix(skin, RGB(150, 60, 60), 0.4f);
        for (k = 0; k < 2; k++) {
            float x = k ? 0.05f : -0.05f;
            hdecal(x, 0.012f, fz, 0.021f, blink ? 0.005f : 0.028f, eye);
            if (!blink) hdecal(x + 0.008f, 0.024f, fz - 0.002f, 0.007f, 0.007f, EMISSIVE | 0xffffff);
            hdecal(x + (k ? 0.004f : -0.004f), by, fz + 0.004f, 0.03f, 0.009f, scale(hair, 0.9f));
            hdecal(k ? 0.088f : -0.088f, -0.04f, fz + 0.012f, 0.022f, 0.013f, blush);
        }
        hdecal(0, -0.085f, fz + 0.01f, A->emote == AV_EMOTE_CHEER ? 0.03f : 0.026f, A->emote == AV_EMOTE_CHEER ? 0.016f : 0.006f, lip);
        hbox(0, -0.025f, fz + 0.002f, 0.016f, 0.026f, 0.018f, scale(skin, 0.94f));   /* nose */
        hbox(-HEAD_RX - 0.008f, -0.01f, 0.01f, 0.014f, 0.035f, 0.025f, skin);        /* ears */
        hbox(HEAD_RX + 0.008f, -0.01f, 0.01f, 0.014f, 0.035f, 0.025f, skin);
    }
    /* hair (chunky slabs) and cap */
    {
        int hs = l->v[AVL_HAIR], cap = l->v[AVL_CAP];
        float topy = HEAD_RY * 0.80f, thick = hs == HAIR_BUZZ ? 0.022f : 0.05f;
        if (!cap || hs == HAIR_LONG || hs == HAIR_CURLY) {
            if (!cap) hbox(0, topy, 0.012f, HEAD_RX * 1.06f, thick, HEAD_RZ * 1.05f, hair);
        }
        hbox(0, 0.03f, HEAD_RZ * 0.72f, HEAD_RX * 1.04f, hs == HAIR_BUZZ ? 0.08f : 0.115f, 0.06f, hair);   /* back */
        hbox(-HEAD_RX * 0.93f, 0.05f, 0.02f, 0.03f, 0.075f, HEAD_RZ * 0.8f, hair);                      /* sides */
        hbox(HEAD_RX * 0.93f, 0.05f, 0.02f, 0.03f, 0.075f, HEAD_RZ * 0.8f, hair);
        if (!cap && hs != HAIR_BUZZ)   /* fringe, swept a little to one side */
            hbox(-0.02f, HEAD_RY * 0.6f, -HEAD_RZ * 0.84f, HEAD_RX * 0.86f, 0.035f, 0.04f, hair);
        if (hs == HAIR_CURLY && !cap) {
            static const float CP[6][2] = {{-0.08f, -0.06f}, {0.02f, -0.09f}, {0.1f, -0.03f}, {-0.1f, 0.06f}, {0.0f, 0.04f}, {0.09f, 0.08f}};
            for (k = 0; k < 6; k++) hbox(CP[k][0], topy + 0.05f, CP[k][1], 0.045f, 0.04f, 0.045f, scale(hair, k & 1 ? 0.92f : 1.06f));
        }
        if (hs == HAIR_BUN) hbox(0, HEAD_RY * 0.95f, HEAD_RZ * 0.55f, 0.06f, 0.055f, 0.06f, hair);
        if (hs == HAIR_LONG) {
            hbox(0, -0.14f, HEAD_RZ * 0.8f, HEAD_RX * 1.0f, 0.13f, 0.05f, hair);
            hbox(-HEAD_RX * 0.95f, -0.1f, 0.0f, 0.03f, 0.1f, 0.07f, hair);
            hbox(HEAD_RX * 0.95f, -0.1f, 0.0f, 0.03f, 0.1f, 0.07f, hair);
        }
        if (cap) {
            uint32_t cc = l->v[AVL_TOP_COL] == 0 ? RGB(46, 74, 110) : RGB(163, 38, 42);
            float bz = cap == CAP_FWD ? -HEAD_RZ * 1.22f : HEAD_RZ * 1.22f;
            hbox(0, topy + 0.01f, 0.0f, HEAD_RX * 1.1f, 0.062f, HEAD_RZ * 1.1f, cc);
            hbox(0, topy + 0.075f, 0.0f, 0.016f, 0.01f, 0.016f, scale(cc, 0.75f));   /* button */
            hbox(0, topy - 0.04f, bz, HEAD_RX * 0.86f, 0.012f, 0.085f, scale(cc, 0.82f));
        }
    }
}

/* Squash/stretch about the feet, then light every triangle (warm sun, cool shade, sky on top). */
static void finish(float sy) {
    static const float SUN[3] = {0.38f, 0.83f, 0.41f};
    float sxz = sy != 1.0f ? 1.0f / sqrtf(sy) : 1.0f;
    int i;
    for (i = 0; i < g_n; i++) { g_v[i].x *= sxz; g_v[i].y *= sy; g_v[i].z *= sxz; }
    for (i = 0; i + 2 < g_n; i += 3) {
        Vertex *v = &g_v[i];
        float e1[3] = {v[1].x - v[0].x, v[1].y - v[0].y, v[1].z - v[0].z};
        float e2[3] = {v[2].x - v[0].x, v[2].y - v[0].y, v[2].z - v[0].z};
        float n[3], k, lit, r, g, b;
        uint32_t c = v[0].abgr, out;
        int j;
        if ((c & 0xff000000u) == EMISSIVE) { c |= 0xff000000u; v[0].abgr = v[1].abgr = v[2].abgr = c; continue; }
        v_cross(n, e1, e2);
        v_norm(n);
        k = n[0] * SUN[0] + n[1] * SUN[1] + n[2] * SUN[2];
        lit = k > 0 ? 0.70f + 0.42f * k : 0.70f + 0.12f * k;
        r = (float)(c & 0xff) * lit;
        g = (float)((c >> 8) & 0xff) * lit;
        b = (float)((c >> 16) & 0xff) * lit;
        if (k > 0) { r *= 1.0f + 0.07f * k; g *= 1.0f + 0.025f * k; b *= 1.0f - 0.06f * k; }   /* warm key */
        else { r *= 1.0f + 0.08f * k; b += -k * 14.0f + 4.0f; }                               /* cool shade */
        if (n[1] > 0.3f) { b += 8.0f * n[1]; g += 3.0f * n[1]; }                              /* sky bounce */
        if (n[1] < -0.5f) { r *= 0.86f; g *= 0.86f; b *= 0.9f; }                              /* underside AO */
        out = 0xff000000u | ((uint32_t)(b > 255 ? 255 : b < 0 ? 0 : b) << 16) | ((uint32_t)(g > 255 ? 255 : g < 0 ? 0 : g) << 8) |
              (uint32_t)(r > 255 ? 255 : r < 0 ? 0 : r);
        for (j = 0; j < 3; j++) v[j].abgr = out;
    }
}

static const Vertex *begin(void) {
    g_which ^= 1;
    g_v = g_buf[g_which];
    g_n = 0;
    return g_v;
}
static const Vertex *end(int *n, float sy) {
    finish(sy);
    plat_cache_flush(g_v, (size_t)g_n * sizeof(Vertex));
    *n = g_n;
    return g_v;
}

/* Bike layout (shared by the bike mesh and the riding pose). */
#define WHEEL_R 0.34f
static const float B_REAR[3] = {0, WHEEL_R, 0.52f}, B_FRONT[3] = {0, WHEEL_R, -0.55f};
static const float B_CRANK[3] = {0, 0.30f, 0.02f}, B_SEAT[3] = {0, 0.93f, 0.22f}, B_BAR[3] = {0, 1.02f, -0.44f};
#define CRANK_R 0.17f

static const Vertex *build_walk(float phase, int *n) {
    Rig r;
    float t = A->t;
    memset(&r, 0, sizeof(r));
    begin();
    if (A->st.speed > 0.25f) pose_walk(&r, phase, t);
    else {
        pose_stand(&r, t);
        idle_fidget(&r, t);
    }
    if (!A->st.on_ground && A->air_t > 0.08f && A->st.speed >= 0) {   /* small hop: tuck the feet */
        int k;
        for (k = 0; k < 2; k++) { r.ft[k][1] += 0.12f; r.ft[k][2] += 0.06f; ik2(r.hip[k], r.ft[k], THIGH, SHIN, KNEE_BEND, r.kn[k]); }
    }
    if (A->emote) apply_emote(&r);
    build(&r);
    return end(n, squash());
}

/* Swimming (model origin = the waterline point, facing -z). AV_SWIM: the body lies along the surface with
 * the head out; breaststroke (both arms sweep out and back, frog kick), or with AvatarState.sprint a front
 * crawl (alternating arms over the top, flutter kick). AV_TREAD: upright treading water, head above the
 * surface, hands sculling and an eggbeater kick. phase = stroke phase (radians). */
static void swim_leg(Rig *r, int k, const float *foot) {
    static const float DOWN[3] = {0, -1, 0.15f};
    V3 bend = {DOWN[0], DOWN[1], DOWN[2]};
    v_norm(bend);
    v_set(r->hip[k], r->pelvis[0] + (k ? 0.1f : -0.1f), r->pelvis[1], r->pelvis[2] + 0.03f);
    v_set(r->ft[k], foot[0], foot[1], foot[2]);
    ik2(r->hip[k], r->ft[k], THIGH, SHIN, bend, r->kn[k]);
}

static const Vertex *build_swim(int pose, float phase, int *n) {
    Rig r;
    int k;
    float t = A->t;
    memset(&r, 0, sizeof(r));
    begin();
    if (pose == AV_TREAD) {
        V3 f[2], h;
        float bob = sinf(t * 1.9f) * 0.025f;
        v_set(r.pelvis, 0, -0.64f + bob, 0.04f);
        upper_body(&r, 0.10f);
        for (k = 0; k < 2; k++) {
            float sg = k ? 1.0f : -1.0f, ph = phase + (k ? PI : 0);
            v_set(h, sg * (0.34f + 0.07f * sinf(phase * 1.0f)), r.chest[1] - 0.26f, -0.18f + 0.09f * cosf(phase));
            arm_to(&r, k, h);
            v_set(f[k], sg * (0.18f + 0.07f * cosf(ph)), r.pelvis[1] - 0.72f + 0.06f * sinf(ph), 0.05f + 0.12f * sinf(ph));
        }
        legs_to(&r, f[0], f[1], 0.1f);
        r.head_pitch = -0.05f;
    } else if (A->st.sprint) {   /* front crawl */
        float roll = sinf(phase) * 0.06f;
        V3 f;
        v_set(r.pelvis, 0, -0.24f, 0.30f);
        upper_body(&r, 1.32f);
        for (k = 0; k < 2; k++) {
            float th = phase + (k ? PI : 0), sg = k ? 1.0f : -1.0f;
            V3 h;
            v_set(h, r.sh[k][0] + sg * 0.06f, r.sh[k][1] - 0.46f * sinf(th) + (sinf(th) < 0 ? 0.08f : 0), r.sh[k][2] - 0.46f * cosf(th));
            arm_to(&r, k, h);
            v_set(f, sg * 0.1f, r.pelvis[1] - 0.08f + 0.09f * sinf(phase * 3.0f + (k ? PI : 0)), r.pelvis[2] + 0.84f);
            swim_leg(&r, k, f);
            r.sh[k][1] += sg * roll;
        }
        r.head_yaw = sinf(phase) * 0.35f;   /* breathe to the side */
        r.head_pitch = 0.25f;
    } else {                     /* breaststroke */
        float u = fmodf(phase, 2 * PI) / (2 * PI), out, back, lift, kick;
        /* arms: glide forward (0-.3), sweep out (.3-.55), pull in (.55-.7), shoot forward (.7-1) */
        if (u < 0.3f) { out = 0.08f; back = 0.0f; }
        else if (u < 0.55f) { float s2 = smooth((u - 0.3f) / 0.25f); out = 0.08f + 0.34f * s2; back = 0.22f * s2; }
        else if (u < 0.7f) { float s2 = smooth((u - 0.55f) / 0.15f); out = 0.42f - 0.30f * s2; back = 0.22f + 0.18f * s2; }
        else { float s2 = smooth((u - 0.7f) / 0.3f); out = 0.12f - 0.04f * s2; back = 0.40f * (1 - s2); }
        lift = u > 0.55f && u < 0.8f ? 0.06f : 0;            /* head rises to breathe after the pull */
        kick = u > 0.6f && u < 0.85f ? smooth((u - 0.6f) / 0.25f) : u >= 0.85f || u < 0.1f ? 1.0f : 1.0f - smooth((u - 0.1f) / 0.5f);
        v_set(r.pelvis, 0, -0.25f + lift * 0.5f, 0.28f);
        upper_body(&r, 1.22f - lift);
        for (k = 0; k < 2; k++) {
            float sg = k ? 1.0f : -1.0f;
            V3 h, f;
            v_set(h, sg * out, r.sh[k][1] - 0.10f - 0.12f * back, r.sh[k][2] - 0.48f + back);
            arm_to(&r, k, h);
            /* frog kick: knees draw up and out, then the feet snap together behind */
            v_set(f, sg * (0.10f + 0.20f * (1 - kick)), r.pelvis[1] - 0.10f - 0.06f * (1 - kick), r.pelvis[2] + 0.50f + 0.34f * kick);
            swim_leg(&r, k, f);
        }
        r.head_pitch = 0.15f - lift * 2.0f;
    }
    build(&r);
    return end(n, 1.0f);
}

static const Vertex *build_pose(int pose, float phase, int *n) {
    Rig r;
    int k;
    if (pose == AV_WALK) return build_walk(phase, n);
    if (pose == AV_SWIM || pose == AV_TREAD) return build_swim(pose, phase, n);
    memset(&r, 0, sizeof(r));
    begin();
    if (pose == AV_RIDE) {
        int stand = A->st.sprint;   /* out of the saddle on a sprint */
        V3 f[2], hand;
        v_set(r.pelvis, 0, stand ? 1.08f : 0.98f, stand ? 0.08f : 0.20f);
        upper_body(&r, stand ? 0.62f : 0.42f);
        for (k = 0; k < 2; k++) {
            float ph = phase + (k ? PI : 0);
            v_set(f[k], k ? 0.12f : -0.12f, B_CRANK[1] + CRANK_R * cosf(ph) + 0.06f, B_CRANK[2] - CRANK_R * sinf(ph));
            v_set(hand, k ? 0.25f : -0.25f, B_BAR[1] + 0.02f, B_BAR[2] + 0.03f);
            arm_to(&r, k, hand);
        }
        if (stand) {   /* rock the bike side to side: shoulders sway with the pedals */
            float sw = sinf(phase) * 0.03f;
            for (k = 0; k < 2; k++) r.sh[k][0] += sw;
            r.head[0] += sw;
        }
        r.head_pitch = -0.25f;
        r.seated = 1;
        legs_to(&r, f[0], f[1], 0.11f);
        r.fist = 1;
    } else if (pose == AV_SIT) {
        /* getting into / out of a car seat: phase 0 = standing, 1 = seated (hips at AV_SIT_HIP above the
         * origin, feet forward on the floor, hands on the wheel). The body dips forward mid-way. */
        float s = smooth(phase), lean = 0.32f * sinf(s * PI) + 0.10f * s;
        V3 f0, f1, h;
        v_set(r.pelvis, 0, 0.89f + (AV_SIT_HIP - 0.89f) * s, 0.06f * s);
        upper_body(&r, lean);
        v_set(f0, -0.12f, 0.06f * s, -0.46f * s);
        v_set(f1, 0.12f, 0.06f * s, -0.46f * s);
        for (k = 0; k < 2; k++) {   /* hands: hanging at the sides -> on the wheel */
            float sg = k ? 1.0f : -1.0f;
            v_set(h, sg * (0.27f - 0.08f * s), r.sh[k][1] - 0.50f + 0.40f * s, r.sh[k][2] - 0.38f * s);
            arm_to(&r, k, h);
        }
        r.head_pitch = -0.1f * s;
        r.seated = s > 0.5f;
        legs_to(&r, f0, f1, 0.1f);
    } else {
        /* hanging (arms up to the line) or falling (arms out); legs swing a little */
        float s = sinf(phase) * 0.25f;
        V3 f0, f1;
        v_set(r.pelvis, 0, 0.9f, 0);
        upper_body(&r, 0.0f);
        v_set(f0, -0.12f, 0.08f, 0.05f + s);
        v_set(f1, 0.12f, 0.12f, 0.05f - s);
        if (pose == AV_HANG) {
            V3 h0 = {-0.10f, 1.95f, -0.05f}, h1 = {0.10f, 1.95f, -0.05f};
            if (A->st.reach) {   /* the lead hand points along the line to the anchor */
                V3 d;
                v_sub(d, A->st.anchor, r.sh[1]);
                v_norm(d);
                v_mad(h1, r.sh[1], d, (UPARM + FOREARM) * 0.97f);
                v_lerp(h0, h0, h1, 0.6f);
                h0[0] -= 0.12f;
            }
            arm_to(&r, 0, h0);
            arm_to(&r, 1, h1);
            r.fist = 1;
            r.head_pitch = -0.3f;
        } else {
            arm_swing(&r, 0, 0.1f, 1.25f + s * 0.3f, 0.3f);
            arm_swing(&r, 1, 0.1f, 1.25f - s * 0.3f, 0.3f);
            r.brow = 1;
            f0[1] += 0.1f; f0[2] -= 0.1f;
        }
        legs_to(&r, f0, f1, 0.1f);
    }
    build(&r);
    return end(n, pose == AV_FALL ? 1.05f : 1.0f);
}

const Vertex *avatar_build(const AvatarAnim *a, const AvatarLook *look, int pose, float phase, int *n) {
    const Vertex *v;
    A = a;
    g_cur_look = look ? look : avatar_look();
    v = build_pose(pose, phase, n);
    A = NULL;
    g_cur_look = NULL;
    return v;
}
const Vertex *avatar_mesh(float phase, int *n) { return avatar_build(avatar_player(), avatar_look(), AV_WALK, phase, n); }
const Vertex *avatar_pose_mesh(int pose, float phase, int *n) { return avatar_build(avatar_player(), avatar_look(), pose, phase, n); }

/* ------------------------------------------------------------------ bike */

/* Box from p0 to p1 with half-sizes hw (sideways) and hd; faces shaded by a fixed sun in model space. */
static uint32_t shade_k(uint32_t c, float k) {
    int r = (int)((c & 0xff) * k), g = (int)(((c >> 8) & 0xff) * k), b = (int)(((c >> 16) & 0xff) * k);
    if (r > 255) r = 255;
    if (g > 255) g = 255;
    if (b > 255) b = 255;
    return 0xff000000u | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
}
static void put(Vertex *v, float x, float y, float z, uint32_t c) { v->abgr = c; v->x = x; v->y = y; v->z = z; }
static int beam(Vertex *out, const float *p0, const float *p1, float hw, float hd, uint32_t col) {
    float a[3] = {p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]}, s[3], t[3], l, c[8][3];
    static const int F[6][4] = {{0, 1, 3, 2}, {4, 6, 7, 5}, {0, 2, 6, 4}, {1, 5, 7, 3}, {0, 4, 5, 1}, {2, 3, 7, 6}};
    static const float SUN[3] = {0.38f, 0.83f, 0.41f};
    int i, f, o = 0;
    l = sqrtf(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    if (l < 1e-5f) return 0;
    a[0] /= l; a[1] /= l; a[2] /= l;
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
        cc = shade_k(col, k);
        put(&out[o++], c[q[0]][0], c[q[0]][1], c[q[0]][2], cc);
        put(&out[o++], c[q[1]][0], c[q[1]][1], c[q[1]][2], cc);
        put(&out[o++], c[q[2]][0], c[q[2]][1], c[q[2]][2], cc);
        put(&out[o++], c[q[0]][0], c[q[0]][1], c[q[0]][2], cc);
        put(&out[o++], c[q[2]][0], c[q[2]][1], c[q[2]][2], cc);
        put(&out[o++], c[q[3]][0], c[q[3]][1], c[q[3]][2], cc);
    }
    return o;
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
