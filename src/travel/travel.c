/* Travel picker + plane flight cutscene. See travel.h.
 *
 * World units for the flight: 1 unit = 0.1 degree of latitude (~11 km). The map is projected
 * equirectangularly around the file's lon0/lat0 (x east, z south, y up), the route is a great circle
 * (slerp in lat/lon, then projected, so it curves on the flat map like a real flight path).
 *
 * PSP notes: the GE does not reliably clip triangles at the near plane or far outside the guard band,
 * so map cells near the camera are clipped on the CPU against the near and side planes (same idea as
 * draw_nearclipped in world.c); far cells are drawn in place from the cached arrays (R_PERSIST). */
#include "travel.h"
#include "flight_map.h"
#ifdef __PSP__
#include "../platform/psp/hw.h"
#endif
#include "tmath.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../core/mat.h"
#include "../ui/ui.h"
#include "../world3d/daylight.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define D2R 0.01745329252f
#define CRUISE_Y 2.4f               /* cruise altitude (cartoon scale) */
#define WORLD_WIDTH (360.0f * FLIGHT_X_DEG)
#define NEAR_CLIP_R 34.0f           /* cells closer than this are CPU-clipped */
#define ZNEAR 0.1f                  /* at cruise; scales down with the chase camera near the ground */
#define ZFAR 230.0f
#define FOG_START 42.0f
#define FOG_END 190.0f
#define GROUND_EXTENT (1.4f * ZFAR)  /* covers the horizontal frustum corners */
#define TMPV_MAX 6144                /* transient vertices per flush (multiple of 6) */
#define NCLOUD 90
#define FADE_S 0.6f
#define END_HOLD_S 0.5f             /* rollout after touchdown before the fade */
/* Ground scale. The plane model is ~1.6 x 1.8 units (1 model unit ~ 20 m, a narrow-body jet). On the runway
 * it is drawn at PLANE_KG of its cruise size so it is true to scale against a real runway (RW_LEN x RW_WID
 * model units, ~2 km x 46 m), and the chase camera scales with it, so the plane fills the view either way. */
#define PLANE_KG 0.07f
#define PLANE_KG_MIN 0.02f          /* very short routes: smaller still, so the runway fits the route */
#define RW_LEN 100.0f
#define RW_WID 2.3f
#define GEAR_Y 0.185f               /* wheel contact below the model origin (engines clear the ground) */
#define RWV_MAX 288                 /* runway surface + markings, vertices per runway */

/* ------------------------------------------------------------------ labels
 * (the START > Travel picker itself lives in src/ui/picker.c) */
static const char *state_abbrev(const char *s) {
    static const char *T[] = {
        "Alabama", "AL", "Alaska", "AK", "Arizona", "AZ", "Arkansas", "AR", "California", "CA", "Colorado", "CO",
        "Connecticut", "CT", "Delaware", "DE", "Florida", "FL", "Georgia", "GA", "Hawaii", "HI", "Idaho", "ID",
        "Illinois", "IL", "Indiana", "IN", "Iowa", "IA", "Kansas", "KS", "Kentucky", "KY", "Louisiana", "LA",
        "Maine", "ME", "Maryland", "MD", "Massachusetts", "MA", "Michigan", "MI", "Minnesota", "MN",
        "Mississippi", "MS", "Missouri", "MO", "Montana", "MT", "Nebraska", "NE", "Nevada", "NV",
        "New Hampshire", "NH", "New Jersey", "NJ", "New Mexico", "NM", "New York", "NY", "North Carolina", "NC",
        "North Dakota", "ND", "Ohio", "OH", "Oklahoma", "OK", "Oregon", "OR", "Pennsylvania", "PA",
        "Rhode Island", "RI", "South Carolina", "SC", "South Dakota", "SD", "Tennessee", "TN", "Texas", "TX",
        "Utah", "UT", "Vermont", "VT", "Virginia", "VA", "Washington", "WA", "West Virginia", "WV",
        "Wisconsin", "WI", "Wyoming", "WY"};
    unsigned i;
    for (i = 0; i < sizeof(T) / sizeof(T[0]); i += 2) if (!strcmp(s, T[i])) return T[i + 1];
    return NULL;
}

void travel_label(int index, char *buf, int n) {
    const Destination *dest = travel_destination(index);
    char name[64], *c;
    size_t l;
    if (!dest) { if (n > 0) buf[0] = 0; return; }
    snprintf(name, sizeof(name), "%s", dest->name);
    l = strlen(name);
    if (l > 7 && !strcmp(name + l - 7, " Campus")) name[l - 7] = 0;
    c = strstr(name, ", ");
    if (c && state_abbrev(c + 2)) snprintf(c + 2, sizeof(name) - (size_t)(c + 2 - name), "%s", state_abbrev(c + 2));
    if (dest->airport[0] && n > 4 + (int)strlen(dest->airport))
        snprintf(buf, n, "%.*s (%s)", n - 4 - (int)strlen(dest->airport), name, dest->airport);
    else snprintf(buf, n, "%s", name);
}

/* ------------------------------------------------------------------ world map */
static FlightMap WM;

static void proj(double lat, double lon, float *x, float *z) {
    flight_map_project(&WM, lat, lon, x, z);
}

static void setv(Vertex *v, float x, float y, float z, uint32_t c) {
    *v = (Vertex){c, x, y, z};
}

typedef struct {
    const uint8_t *buf;
    size_t size;
    const uint8_t *biomes;
    size_t biome_size;
    int result;
} WorldMapLoad;

#ifdef __PSP__
static void wm_decode_job(void *arg) {
    WorldMapLoad *load = arg;
    if (plat_running())
        load->result = flight_map_decode(&WM, load->buf, load->size, load->biomes, load->biome_size);
}
#endif

static int wm_prepare(const uint8_t *buf, size_t size, const uint8_t *biomes, size_t biome_size) {
#ifdef __PSP__
    PspIoJob job = {0};
    WorldMapLoad load = { buf, size, biomes, biome_size, -1 };
    if (psp_io_submit(&job, wm_decode_job, &load) != 0) return -1;
    psp_io_collect(&job, 1);
    return load.result;
#else
    return flight_map_decode(&WM, buf, size, biomes, biome_size);
#endif
}

static int wm_load(void) {
    static const char *const paths[] = {"world/world.bin", "world/conus.bin"};
    size_t biome_size = 0, city_size = 0;
    uint8_t *biomes = plat_load_file(app_path("world/biomes.bin"), &biome_size);
    uint8_t *cities;
    int result = -1;
    unsigned i;
    for (i = 0; i < sizeof(paths) / sizeof(paths[0]); i++) {
        size_t size;
        uint8_t *buf = plat_load_file(app_path(paths[i]), &size);
        if (!buf) continue;
        result = wm_prepare(buf, size, biomes, biome_size);
        plat_free_aligned(buf);
        if (result == 0) break;
    }
    if (biomes) plat_free_aligned(biomes);
    if (result != 0) {
        plat_log("travel: world map missing or invalid, flying over the ocean");
        result = wm_prepare(NULL, 0, NULL, 0);
    }
    if (result == 0 && WM.tv) {
        cities = plat_load_file(app_path("world/places.bin"), &city_size);
        if (cities) {
            if (flight_map_decode_cities(&WM, cities, city_size) != 0)
                plat_log("travel: city light file invalid");
            plat_free_aligned(cities);
        }
    }
    return result;
}

/* ------------------------------------------------------------------ plane model */
#define PMAX 900
static Vertex g_pv[PMAX];       /* model-space positions, shaded colours (rewritten per frame) */
static uint32_t g_pbase[PMAX / 3];
static float g_pn[PMAX / 3][3]; /* face normals (model space) */
static int g_npv, g_npv_body;   /* body triangles first, then the landing gear */

static void ptri(const float *a, const float *b, const float *c, const float *centre, uint32_t col) {
    float e1[3] = {b[0] - a[0], b[1] - a[1], b[2] - a[2]}, e2[3] = {c[0] - a[0], c[1] - a[1], c[2] - a[2]};
    float n[3] = {e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]};
    float l = sqrtf(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]), m[3];
    int t = g_npv / 3;
    if (g_npv + 3 > PMAX || l < 1e-9f) return;
    n[0] /= l; n[1] /= l; n[2] /= l;
    m[0] = (a[0] + b[0] + c[0]) / 3 - centre[0];
    m[1] = (a[1] + b[1] + c[1]) / 3 - centre[1];
    m[2] = (a[2] + b[2] + c[2]) / 3 - centre[2];
    if (n[0] * m[0] + n[1] * m[1] + n[2] * m[2] < 0) { n[0] = -n[0]; n[1] = -n[1]; n[2] = -n[2]; }   /* face outward */
    memcpy(g_pn[t], n, sizeof(n));
    g_pbase[t] = col;
    setv(&g_pv[g_npv++], a[0], a[1], a[2], col);
    setv(&g_pv[g_npv++], b[0], b[1], b[2], col);
    setv(&g_pv[g_npv++], c[0], c[1], c[2], col);
}
static void pquad(const float *a, const float *b, const float *c, const float *d, const float *centre, uint32_t col) {
    ptri(a, b, c, centre, col);
    ptri(a, c, d, centre, col);
}

/* tube along z: rings (z, r, y) with n sides; colfn picks a colour per face */
typedef uint32_t (*FaceCol)(int seg, int side);
static void tube(float cx, const float (*ring)[3], int nring, int sides, FaceCol fc) {
    int i, k;
    for (i = 0; i + 1 < nring; i++)
        for (k = 0; k < sides; k++) {
            float a0 = 6.2831853f * k / sides, a1 = 6.2831853f * (k + 1) / sides, p[4][3];
            float centre[3] = {cx, (ring[i][2] + ring[i + 1][2]) / 2, (ring[i][0] + ring[i + 1][0]) / 2};
            p[0][0] = cx + ring[i][1] * sinf(a0); p[0][1] = ring[i][2] + ring[i][1] * cosf(a0); p[0][2] = ring[i][0];
            p[1][0] = cx + ring[i][1] * sinf(a1); p[1][1] = ring[i][2] + ring[i][1] * cosf(a1); p[1][2] = ring[i][0];
            p[2][0] = cx + ring[i + 1][1] * sinf(a1); p[2][1] = ring[i + 1][2] + ring[i + 1][1] * cosf(a1); p[2][2] = ring[i + 1][0];
            p[3][0] = cx + ring[i + 1][1] * sinf(a0); p[3][1] = ring[i + 1][2] + ring[i + 1][1] * cosf(a0); p[3][2] = ring[i + 1][0];
            if (ring[i][1] < 1e-4f) ptri(p[0], p[2], p[3], centre, fc(i, k));
            else if (ring[i + 1][1] < 1e-4f) ptri(p[0], p[1], p[2], centre, fc(i, k));
            else pquad(p[0], p[1], p[2], p[3], centre, fc(i, k));
        }
}

/* slab from a planar quad outline (4 points, top surface) extruded down by th */
static void slab(const float (*q)[3], float th, uint32_t top, uint32_t bottom, uint32_t edge) {
    float b[4][3], centre[3] = {0, 0, 0};
    int i;
    for (i = 0; i < 4; i++) {
        b[i][0] = q[i][0]; b[i][1] = q[i][1] - th; b[i][2] = q[i][2];
        centre[0] += q[i][0] / 4; centre[1] += (q[i][1] - th * 0.5f) / 4; centre[2] += q[i][2] / 4;
    }
    pquad(q[0], q[1], q[2], q[3], centre, top);
    pquad(b[0], b[1], b[2], b[3], centre, bottom);
    for (i = 0; i < 4; i++) {
        int j = (i + 1) & 3;
        pquad(q[i], q[j], b[j], b[i], centre, edge);
    }
}

#define WHITE RGB(246, 246, 248)
#define CARD RGB(150, 24, 24)
static uint32_t fuse_col(int seg, int side) {
    if (seg == 1 && (side == 0 || side == 7 || side == 1 || side == 6)) return RGB(40, 50, 72);   /* cockpit */
    if (seg >= 2 && seg <= 4 && (side == 2 || side == 5)) return CARD;                          /* cheatline */
    if (side == 3 || side == 4) return RGB(214, 214, 220);                                       /* belly */
    if (seg >= 4) return side == 2 || side == 5 ? CARD : WHITE;                                   /* tail sweep */
    return WHITE;
}
static uint32_t eng_col(int seg, int side) { (void)side; return seg == 0 ? CARD : RGB(206, 208, 214); }

/* axis-aligned box (gear struts and wheels) */
static void pbox(float x, float y0, float y1, float z, float hx, float hz, uint32_t col) {
    float c[3] = {x, (y0 + y1) * 0.5f, z}, p[8][3];
    static const int F6[6][4] = {{0, 1, 2, 3}, {4, 5, 6, 7}, {0, 1, 5, 4}, {1, 2, 6, 5}, {2, 3, 7, 6}, {3, 0, 4, 7}};
    int i;
    for (i = 0; i < 8; i++) {
        p[i][0] = x + ((i & 3) == 1 || (i & 3) == 2 ? hx : -hx);
        p[i][1] = i < 4 ? y1 : y0;
        p[i][2] = z + ((i & 3) >= 2 ? hz : -hz);
    }
    for (i = 0; i < 6; i++) pquad(p[F6[i][0]], p[F6[i][1]], p[F6[i][2]], p[F6[i][3]], c, col);
}

static void build_plane(void) {
    static const float fus[8][3] = {   /* z, radius, y */
        {-0.80f, 0.0f, -0.01f}, {-0.70f, 0.055f, 0.0f}, {-0.58f, 0.09f, 0.0f}, {-0.45f, 0.095f, 0.0f},
        {0.38f, 0.095f, 0.0f}, {0.58f, 0.07f, 0.025f}, {0.78f, 0.03f, 0.06f}, {0.80f, 0.0f, 0.06f}};
    static const float eng[4][3] = {{-0.24f, 0.05f, 0}, {-0.22f, 0.058f, 0}, {0.04f, 0.05f, 0}, {0.08f, 0.0f, 0}};
    int s;
    g_npv = 0;
    tube(0, fus, 8, 8, fuse_col);
    for (s = -1; s <= 1; s += 2) {
        float w[4][3] = {{0.06f * s, -0.03f, -0.20f}, {0.88f * s, 0.03f, 0.14f}, {0.88f * s, 0.03f, 0.29f}, {0.06f * s, -0.03f, 0.17f}};
        float h[4][3] = {{0.03f * s, 0.035f, 0.52f}, {0.33f * s, 0.06f, 0.67f}, {0.33f * s, 0.06f, 0.77f}, {0.03f * s, 0.035f, 0.74f}};
        float wl[3][3] = {{0.88f * s, 0.03f, 0.14f}, {0.88f * s, 0.03f, 0.29f}, {0.91f * s, 0.15f, 0.30f}};
        float wc[3] = {0.80f * s, 0.06f, 0.24f};
        int i;
        slab((const float (*)[3])w, 0.024f, RGB(236, 237, 240), RGB(196, 198, 204), RGB(220, 220, 224));
        slab((const float (*)[3])h, 0.016f, WHITE, RGB(200, 200, 206), WHITE);
        ptri(wl[0], wl[1], wl[2], wc, CARD);
        /* engine under the wing, with a pylon */
        {
            float ring[4][3];
            for (i = 0; i < 4; i++) { ring[i][0] = eng[i][0]; ring[i][1] = eng[i][1]; ring[i][2] = -0.105f; }
            tube(0.33f * s, (const float (*)[3])ring, 4, 7, eng_col);
        }
        {   /* dark intake disc */
            float c0[3] = {0.33f * s, -0.105f, -0.235f}, back[3] = {0.33f * s, -0.105f, 0.2f};
            int k;
            for (k = 0; k < 7; k++) {
                float a0 = 6.2831853f * k / 7, a1 = 6.2831853f * (k + 1) / 7;
                float p0[3] = {0.33f * s + 0.05f * sinf(a0), -0.105f + 0.05f * cosf(a0), -0.235f};
                float p1[3] = {0.33f * s + 0.05f * sinf(a1), -0.105f + 0.05f * cosf(a1), -0.235f};
                ptri(c0, p0, p1, back, RGB(36, 36, 42));
            }
        }
        {
            float py[4][3] = {{0.33f * s, -0.03f, -0.12f}, {0.33f * s, -0.03f, 0.05f}, {0.33f * s, -0.06f, 0.05f}, {0.33f * s, -0.06f, -0.12f}};
            float pc[3] = {0.40f * s, -0.045f, -0.03f};
            pquad(py[0], py[1], py[2], py[3], pc, RGB(200, 200, 206));
        }
    }
    {   /* vertical fin: cardinal, thin slab standing on the tail */
        float f[4][3] = {{0.0f, 0.08f, 0.44f}, {0.0f, 0.44f, 0.68f}, {0.0f, 0.44f, 0.80f}, {0.0f, 0.08f, 0.79f}};
        float l[4][3], r[4][3], c[3] = {0, 0.26f, 0.66f};
        int i;
        for (i = 0; i < 4; i++) {
            memcpy(l[i], f[i], sizeof(f[i])); l[i][0] = -0.009f;
            memcpy(r[i], f[i], sizeof(f[i])); r[i][0] = 0.009f;
        }
        pquad(l[0], l[1], l[2], l[3], c, CARD);
        pquad(r[0], r[1], r[2], r[3], c, CARD);
        for (i = 0; i < 4; i++) { int j = (i + 1) & 3; pquad(l[i], l[j], r[j], r[i], c, i == 0 ? WHITE : CARD); }
    }
    g_npv_body = g_npv;
    {   /* landing gear (drawn near the ground only): nose leg, two main legs under the wing roots */
        const uint32_t strut = RGB(170, 172, 178), tyre = RGB(30, 30, 34);
        pbox(0, -GEAR_Y + 0.03f, -0.07f, -0.56f, 0.007f, 0.007f, strut);
        pbox(0, -GEAR_Y, -GEAR_Y + 0.045f, -0.56f, 0.014f, 0.022f, tyre);
        for (s = -1; s <= 1; s += 2) {
            pbox(0.13f * s, -GEAR_Y + 0.035f, -0.04f, 0.06f, 0.009f, 0.009f, strut);
            pbox(0.13f * s, -GEAR_Y, -GEAR_Y + 0.05f, 0.06f, 0.024f, 0.035f, tyre);
        }
    }
}

/* ------------------------------------------------------------------ flight state */
typedef struct { float x, y, z, r; } Cloud;
static struct {
    int active, dest;
    char code0[8], code1[8], city0[64], city1[64];
    double lat0, lon0, lat1, lon1;
    double miles;
    FlightPolarCut polar;
    int past_pole;
    float t, fade, skip;        /* skip > 0: skipping, counts the fade-out */
    float pos[3], yaw, pitch, roll, last_yaw;
    float eye[3], at[3], off[3], aoff[3];   /* camera = plane + smoothed offsets (no lag at 25 units/s) */
    int cam_init;
    float next_light_sample;
    float view[16], proj[16], clip[16], planes[6][4];
    Cloud cloud[NCLOUD];
    Vertex runway[2][RWV_MAX];
    int nrunway[2];
    float rwmin[2][3], rwmax[2][3];
    float kg, k;                /* ground scale, current plane/camera scale */
    float znear, pnear;         /* near plane of the ground pass (the CPU clipper's) and of the plane pass */
    float org[3], worldm[16];   /* render origin near the camera, model matrix for world-space vertices */
    float route[FLIGHT_TAB_N];  /* route fraction over time (flight_route_table) */
    int phase;
    SfxHandle engine;
} F;

static const float FLIGHT_THROTTLE[] = {
    [FL_TAKEOFF] = 1.0f, [FL_CLIMB] = 0.9f, [FL_CRUISE] = 0.65f,
    [FL_DESCENT] = 0.35f, [FL_LANDED] = 0.0f
};

static Vertex g_tmp[TMPV_MAX];
static int g_ntmp;
static void tmp_flush(void) { if (g_ntmp) r_draw_tris(g_tmp, g_ntmp, 0); g_ntmp = 0; }

static float smooth01(float a, float b, float x) { float t = (x - a) / (b - a); t = t < 0 ? 0 : t > 1 ? 1 : t; return t * t * (3 - 2 * t); }

static void project_route(float s, float *x, float *z) {
    double lat, lon;
    gc_interp(F.lat0, F.lon0, F.lat1, F.lon1, s, &lat, &lon);
    proj(lat, lon_near(lon, F.lon0 + s * (F.lon1 - F.lon0)), x, z);
}

/* Plane position at time t (route + altitude + cruise weave), world units. */
static void path_at(float t, float *p) {
    float s, alt, pitch, w, off, blackout;
    float x2, z2, dx, dz, l;
    flight_profile(t, &s, &alt, &pitch);
    s = flight_polar_sample(F.polar, flight_route_at(F.route, t), &blackout);
    project_route(s, &p[0], &p[2]);
    p[1] = GEAR_Y * flight_scale(alt, F.kg) + alt * CRUISE_Y;
    /* gentle S-weave in cruise (gives the bank something to do) */
    w = smooth01(4.5f, 6.0f, t) * (1.0f - smooth01(10.0f, 11.5f, t));
    if (w > 0 && F.polar.before == F.polar.after) {
        project_route(fminf(s + 0.01f, 1.0f), &x2, &z2);
        dx = x2 - p[0]; dz = z2 - p[2];
        l = sqrtf(dx * dx + dz * dz);
        if (l > 1e-5f) {
            off = 0.55f * sinf(0.9f * (t - 4.5f)) * w;
            p[0] += -dz / l * off;
            p[2] += dx / l * off;
        }
    }
}

/* Runway from threshold point (x, z) along heading yaw: asphalt, edge lines, threshold bars, aiming
 * points, centreline dashes (spaced wider than real ones so they do not strobe at take-off speed). All at
 * y = 0: the ground pass draws without depth, in order, so nothing z-fights on the 16-bit depth buffer. */
static void make_runway(int which, float x, float z, float yaw, float len, float wid) {
    Vertex *v = F.runway[which];
    float fx = sinf(yaw * D2R), fz = -cosf(yaw * D2R), rx = -fz, rz = fx, hw = wid * 0.5f, a, b, c;
    const uint32_t asphalt = RGB(64, 66, 70), paint = RGB(234, 234, 230);
    int n = 0, i, k;
#define RW_RECT(a0, a1, w0, w1, col) do { /* along a0..a1, across w0..w1 */                     \
        float q[4][2] = {{a0, w0}, {a1, w0}, {a1, w1}, {a0, w1}};                                  \
        int j_;                                                                                    \
        if (n + 6 > RWV_MAX) break;                                                                \
        for (j_ = 0; j_ < 4; j_++)                                                                 \
            setv(&v[n + (j_ < 3 ? j_ : 5)], x + fx * q[j_][0] + rx * q[j_][1], 0,                 \
                 z + fz * q[j_][0] + rz * q[j_][1], col);                                          \
        v[n + 3] = v[n]; v[n + 4] = v[n + 2];                                                      \
        n += 6;                                                                                    \
    } while (0)
    RW_RECT(0, len, -hw, hw, asphalt);
    RW_RECT(0, len, -hw * 0.95f, -hw * 0.91f, paint);           /* edge lines */
    RW_RECT(0, len, hw * 0.91f, hw * 0.95f, paint);
    for (k = 0; k < 2; k++) {                                    /* both ends: threshold bars, aiming points */
        float dir = k ? -1.0f : 1.0f, base = k ? len : 0;
        for (i = 0; i < 8; i++) {
            float w0 = -hw * 0.86f + i * hw * 0.23f + (i >= 4 ? hw * 0.12f : 0);
            RW_RECT(base + dir * 0.13f * wid, base + dir * 1.13f * wid, w0, w0 + hw * 0.13f, paint);
        }
        a = base + dir * 8.5f * wid; b = base + dir * 9.8f * wid;
        RW_RECT(a, b, -hw * 0.62f, -hw * 0.38f, paint);
        RW_RECT(a, b, hw * 0.38f, hw * 0.62f, paint);
    }
    for (c = 1.6f * wid; c + 1.4f * wid < len - 1.6f * wid; c += 2.6f * wid)
        RW_RECT(c, c + 1.4f * wid, -hw * 0.035f, hw * 0.035f, paint);
#undef RW_RECT
    F.nrunway[which] = n;
    for (k = 0; k < 3; k++) { F.rwmin[which][k] = 1e30f; F.rwmax[which][k] = -1e30f; }
    for (i = 0; i < 4; i++) {
        const float *q = &v[i == 3 ? 5 : i].x;
        for (k = 0; k < 3; k++) {
            if (q[k] < F.rwmin[which][k]) F.rwmin[which][k] = q[k];
            if (q[k] > F.rwmax[which][k]) F.rwmax[which][k] = q[k];
        }
    }
    F.rwmax[which][1] = 0.01f;
}

static float heading_between(const float *a, const float *b, float def) {
    float dx = b[0] - a[0], dz = b[2] - a[2];
    if (dx * dx + dz * dz < 1e-10f) return def;
    return atan2f(dx, -dz) / D2R;
}

int travel_dest(void) { return F.dest; }

static void dest_city(int index, char *buf, int n) {
    char lab[64], *p;
    travel_label(index, lab, sizeof(lab));
    p = strstr(lab, " (");
    if (p) *p = 0;
    snprintf(buf, n, "%s", lab);
}

int travel_begin(int from, double from_lat, double from_lon, int dest) {
    const Destination *origin = travel_destination(from), *target = travel_destination(dest);
    unsigned rng = 2024u + (unsigned)dest * 77u;
    const Input no_input = {0};
    int i;
    float p0[3], p1[3];
    memset(&F, 0, sizeof(F));
    F.dest = dest;
    if (!target) return 1;
    snprintf(F.code1, sizeof(F.code1), "%s", target->airport[0] ? target->airport : "---");
    dest_city(dest, F.city1, sizeof(F.city1));
    F.lat1 = target->airport_lat;
    F.lon1 = target->airport_lon;
    if (origin) {
        snprintf(F.code0, sizeof(F.code0), "%s", origin->airport[0] ? origin->airport : "---");
        dest_city(from, F.city0, sizeof(F.city0));
        F.lat0 = origin->airport_lat;
        F.lon0 = origin->airport_lon;
    } else {
        snprintf(F.code0, sizeof(F.code0), "YOU");
        snprintf(F.city0, sizeof(F.city0), "Here");
        F.lat0 = from_lat;
        F.lon0 = from_lon;
    }
    /* At the pole longitude is arbitrary. Use the adjacent meridian for the runway and endpoint. */
    if (fabs(F.lat0) == 90 || fabs(F.lat1) == 90) {
        double lat, lon;
        gc_interp(F.lat0, F.lon0, F.lat1, F.lon1, fabs(F.lat0) == 90 ? 0.001 : 0.999, &lat, &lon);
        if (fabs(F.lat0) == 90) F.lon0 = lon;
        if (fabs(F.lat1) == 90) F.lon1 = lon;
    }
    F.lon1 = lon_near(F.lon1, F.lon0);
    F.miles = geo_distance_m(F.lat0, F.lon0, F.lat1, F.lon1) / 1609.344;
    if (from == dest || F.miles < 30 ||           /* nothing to fly */
        (origin && origin->airport[0] && !strcmp(origin->airport, target->airport))) return 1;
    if (wm_load() != 0) return 1;
    F.polar = flight_polar_cut(F.lat0, F.lon0, F.lat1, F.lon1);
    build_plane();
    F.active = 1;
    {   /* ground scale and runways: a real runway's length, as long as the route allows (route units per unit
         * of route fraction at each end, measured over the first / last 0.2 %) */
        float d0, d1, run0, run1, len0, len1, yaw1;
        project_route(0, &p0[0], &p0[2]); project_route(0.002f, &p1[0], &p1[2]);
        d0 = hypotf(p1[0] - p0[0], p1[2] - p0[2]) / 0.002f;
        F.yaw = F.last_yaw = heading_between(p0, p1, 0);
        project_route(0.998f, &p0[0], &p0[2]); project_route(1, &p1[0], &p1[2]);
        d1 = hypotf(p1[0] - p0[0], p1[2] - p0[2]) / 0.002f;
        yaw1 = heading_between(p0, p1, F.yaw);
        F.kg = fminf(PLANE_KG, FLIGHT_RUN_MAX * fminf(d0, d1) / RW_LEN);
        if (F.kg < PLANE_KG_MIN) F.kg = PLANE_KG_MIN;
        run0 = fminf(FLIGHT_RUN_MAX, RW_LEN * F.kg / fmaxf(d0, 1e-3f));
        run1 = fminf(FLIGHT_RUN_MAX, RW_LEN * F.kg / fmaxf(d1, 1e-3f));
        flight_route_table(run0, run1, F.route);
        len0 = run0 * d0;
        len1 = run1 * d1;
        /* take-off: rolling starts FLIGHT_RW_START runway lengths past the threshold at the route start */
        project_route(0, &p0[0], &p0[2]);
        make_runway(0, p0[0] - sinf(F.yaw * D2R) * FLIGHT_RW_START * len0, p0[2] + cosf(F.yaw * D2R) * FLIGHT_RW_START * len0,
                    F.yaw, len0, RW_WID * F.kg);
        /* landing: the rollout stops at the route end, FLIGHT_RW_STOP runway lengths past the threshold */
        make_runway(1, p1[0] - sinf(yaw1 * D2R) * FLIGHT_RW_STOP * len1, p1[2] + cosf(yaw1 * D2R) * FLIGHT_RW_STOP * len1,
                    yaw1, len1, RW_WID * F.kg);
        F.k = F.kg;
    }
    /* clouds scattered along the cruise part of the route, below the plane */
    for (i = 0; i < NCLOUD; i++) {
        float t, p[3], side;
        rng = rng * 1103515245u + 12345u;
        t = 3.2f + (float)((rng >> 8) & 0xffff) / 65535.0f * 9.6f;
        path_at(t, p);
        rng = rng * 1103515245u + 12345u;
        side = ((float)((rng >> 8) & 0xffff) / 65535.0f - 0.5f) * 26.0f;
        rng = rng * 1103515245u + 12345u;
        F.cloud[i].x = p[0] + side * 0.7f + (((rng >> 8) & 0xff) / 255.0f - 0.5f) * 6;
        F.cloud[i].z = p[2] + side;
        F.cloud[i].y = CRUISE_Y * (0.45f + ((rng >> 4) & 0xf) / 15.0f * 0.2f);
        F.cloud[i].r = 0.5f + ((rng >> 16) & 0xff) / 255.0f * 0.9f;
    }
    travel_update(&no_input, 0);
    plat_log("travel: %s -> %s, %.0f mi", F.code0, F.code1, F.miles);
    F.engine = snd_play(SFX_JET_ENGINE, 1.0f, 0.0f, FLIGHT_THROTTLE[FL_TAKEOFF]);
    return 0;
}

void travel_end(void) {
    snd_stop(F.engine);
    F.engine = SFX_INVALID_HANDLE;
    flight_map_free(&WM);
    F.active = 0;
}

int travel_update(const Input *in, double dt) {
    float fdt = (float)dt, s, alt, pitch, p[3], p2[3], yaw, dyaw, a;
    int old_phase = F.phase;
    if (!F.active) return TRAVEL_DONE;
    if ((in->pressed & (BTN_CROSS | BTN_START)) && F.skip <= 0 && F.fade <= 0) F.skip = 0.0001f;
    F.t += fdt;
    if (F.skip > 0) {
        F.skip += fdt;
        if (F.skip >= FADE_S * 0.75f) return TRAVEL_DONE;
    } else if (F.t > FLIGHT_SECONDS + END_HOLD_S) {
        F.fade += fdt;
        if (F.fade >= FADE_S) return TRAVEL_DONE;
    }
    F.phase = flight_profile(F.t, &s, &alt, &pitch);
    s = flight_route_at(F.route, F.t);
    if (F.phase != old_phase) snd_loop_param(F.engine, FLIGHT_THROTTLE[F.phase]);
    path_at(F.t, p);
    path_at(F.t + 0.05f, p2);
    if (F.polar.before < F.polar.after) {
        float cut = (F.polar.before + F.polar.after) * 0.5f;
        float ahead = flight_route_at(F.route, F.t + 0.05f);
        if (s < cut && ahead >= cut) memcpy(p2, p, sizeof(p2));
        if (s >= cut && !F.past_pole) {
            float a0[3], a1[3], end = fminf(F.polar.after + 0.005f, 1);
            project_route(F.polar.after, &a0[0], &a0[2]);
            project_route(end, &a1[0], &a1[2]);
            F.past_pole = 1;
            F.cam_init = 0;
            F.roll = 0;
            F.last_yaw = F.yaw = heading_between(a0, a1, F.yaw + 180.0f);
        }
    }
    yaw = heading_between(p, p2, F.yaw);
    memcpy(F.pos, p, sizeof(p));
    if (F.t >= F.next_light_sample) {
        int64_t utc = plat_utc_time();
        if (utc >= 0) {
            double lon = lon_near(WM.lon0 + p[0] / FLIGHT_X_DEG, 0);
            double lat = fmax(-90, fmin(90, WM.lat0 - p[2] / FLIGHT_Z_DEG));
            daylight_update(utc, lat, lon);
        }
        F.next_light_sample = F.t + 0.25f;
    }
    dyaw = fmodf(yaw - F.last_yaw + 540.0f, 360.0f) - 180.0f;
    F.last_yaw = yaw;
    F.yaw = yaw;
    F.pitch += (pitch - F.pitch) * (1.0f - expf(-4.0f * fdt));
    {
        float want = fdt > 0 ? dyaw / fdt * 5.0f : 0;
        if (want > 28) want = 28;
        if (want < -28) want = -28;
        if (alt < 0.2f) want *= alt / 0.2f;   /* wings level near the ground */
        F.roll += (want - F.roll) * (1.0f - expf(-3.0f * fdt));
    }
    /* chase camera: low and close on the runway, higher and further back in cruise. Offsets are kept in
     * plane-size units (F.k), so the camera zooms with the plane's scale without lagging behind it. */
    a = smooth01(0.0f, 1.0f, alt);
    F.k = flight_scale(alt, F.kg);
    {
        float fx = sinf(F.yaw * D2R), fz = -cosf(F.yaw * D2R), rx = -fz, rz = fx;
        float D = 3.0f + 3.2f * a, H = 0.75f + 2.0f * a, L = (0.6f + 0.8f * a) * sinf(0.23f * F.t + 0.6f);
        float k = F.cam_init ? 1.0f - expf(-3.0f * fdt) : 1.0f, dist = 0;
        float eye[3] = {-fx * D + rx * L, H, -fz * D + rz * L}, at[3] = {fx * 1.4f, -0.25f * a, fz * 1.4f};
        int i;
        for (i = 0; i < 3; i++) {
            F.off[i] += (eye[i] - F.off[i]) * k;
            F.aoff[i] += (at[i] - F.aoff[i]) * (F.cam_init ? 1.0f - expf(-6.0f * fdt) : 1.0f);
            F.eye[i] = p[i] + F.off[i] * F.k;
            F.at[i] = p[i] + F.aoff[i] * F.k;
            dist += F.off[i] * F.off[i];
        }
        if (F.eye[1] < 0.35f * F.k) F.eye[1] = 0.35f * F.k;
        /* Near planes. The plane pass follows the camera distance (the depth range ratio stays as at cruise).
         * The ground pass can use a larger one: no ground point in view is closer than ~0.7 x the eye height,
         * and the CPU clipper keeps vertices beyond 1.5 x near. A larger near keeps the 24-bit GE projection's
         * depth well inside the range at the fog end (the GE culls triangles with a vertex outside it). */
        F.pnear = ZNEAR * F.k * fminf(1.0f, sqrtf(dist) / 3.0f);
        F.znear = fminf(ZNEAR, 0.3f * F.eye[1]);
        F.cam_init = 1;
    }
    return TRAVEL_FLYING;
}

/* ---- CPU clipping of near triangles / lines against the near + side planes ---- */
static float pd(int k, const Vertex *v) { return F.planes[k][0] * v->x + F.planes[k][1] * v->y + F.planes[k][2] * v->z + F.planes[k][3]; }
static void vlerp(Vertex *o, const Vertex *a, const Vertex *b, float t) {
    int c;
    uint32_t r = 0;
    o->x = a->x + (b->x - a->x) * t; o->y = a->y + (b->y - a->y) * t; o->z = a->z + (b->z - a->z) * t;
    for (c = 0; c < 32; c += 8) {
        int ca = (a->abgr >> c) & 0xff, cb = (b->abgr >> c) & 0xff;
        r |= (uint32_t)(ca + (int)((cb - ca) * t)) << c;
    }
    o->abgr = r;
}
static const int CLIP_PLANES[] = {4, 0, 1, 2, 3, 5};   /* near, sides, far */

static void clip_tri(const Vertex *t, int nplanes) {
    Vertex a[10], b[10], *in = a, *out = b, *sw;
    int n = 3, pi, i;
    float d0 = pd(4, &t[0]), d1 = pd(4, &t[1]), d2 = pd(4, &t[2]);
    if (d0 < 0 && d1 < 0 && d2 < 0) return;
    memcpy(a, t, 3 * sizeof(Vertex));
    for (pi = 0; pi < nplanes && n >= 3; pi++) {
        int k = CLIP_PLANES[pi], m = 0;
        float off = pi == 0 ? -F.znear * 0.5f : pi == 5 ? -0.1f : 0.0f;  /* stay inside the depth range */
        for (i = 0; i < n; i++) {
            const Vertex *p = &in[i], *q = &in[(i + 1) % n];
            float dp = pd(k, p) + off, dq = pd(k, q) + off;
            if (dp >= 0) out[m++] = *p;
            if ((dp >= 0) != (dq >= 0) && m < 10) vlerp(&out[m++], p, q, dp / (dp - dq));
        }
        n = m;
        sw = in; in = out; out = sw;
    }
    for (i = 1; i + 1 < n; i++) {
        if (g_ntmp + 3 > TMPV_MAX) tmp_flush();
        g_tmp[g_ntmp++] = in[0];
        g_tmp[g_ntmp++] = in[i];
        g_tmp[g_ntmp++] = in[i + 1];
    }
}

static Vertex g_ltmp[2048];
static int g_nltmp;
static void ltmp_flush(void) { if (g_nltmp) r_draw_lines(g_ltmp, g_nltmp, 0); g_nltmp = 0; }
static void clip_line(const Vertex *a0, const Vertex *b0) {
    Vertex a = *a0, b = *b0;
    int pi;
    for (pi = 0; pi < 5; pi++) {
        int k = CLIP_PLANES[pi];
        float off = pi == 0 ? -F.znear * 0.5f : 0.0f, da = pd(k, &a) + off, db = pd(k, &b) + off;
        if (da < 0 && db < 0) return;
        if (da < 0) vlerp(&a, &a, &b, da / (da - db));
        else if (db < 0) vlerp(&b, &a, &b, da / (da - db));
    }
    if (g_nltmp + 2 > 2048) ltmp_flush();
    g_ltmp[g_nltmp++] = a;
    g_ltmp[g_nltmp++] = b;
}

static int near_ground_cell(const FlightMapCell *c, float eye_x) {
    float dx = eye_x < c->bmin[0] ? c->bmin[0] - eye_x : eye_x > c->bmax[0] ? eye_x - c->bmax[0] : 0;
    float dz = F.eye[2] < c->bmin[2] ? c->bmin[2] - F.eye[2] : F.eye[2] > c->bmax[2] ? F.eye[2] - c->bmax[2] : 0;
    return dx * dx + dz * dz < NEAR_CLIP_R * NEAR_CLIP_R;
}

typedef struct { float xmin, xmax, zmin, zmax; } GroundBounds;

static void draw_ground_copy(const GroundBounds *bounds, float shift, int lines) {
    float eye_x = F.eye[0] - shift;
    double west = WM.lon0 + (bounds->xmin - shift) / FLIGHT_X_DEG - 2;
    double east = WM.lon0 + (bounds->xmax - shift) / FLIGHT_X_DEG + 2;
    double south = WM.lat0 - bounds->zmax / FLIGHT_Z_DEG - 2;
    double north = WM.lat0 - bounds->zmin / FLIGHT_Z_DEG + 2;
    int x0 = 0, x1 = WM.nx - 1, z0 = 0, z1 = WM.nz - 1;
    float plane_d[6], model[16];
    const Vertex *vertices = lines ? WM.lv : WM.tv;
    void (*draw)(const Vertex *, int, int) = lines ? r_draw_lines : r_draw_tris;
    void (*flush)(void) = lines ? ltmp_flush : tmp_flush;
    int first = 0, n = 0;
    int x, z, k;
    if (!vertices || east < WM.xmin || west > WM.xmax || north < WM.ymin || south > WM.ymax) return;
    if (WM.version == 2) {     /* v2 line parts, like triangles, are cell-local */
        x0 = flight_map_grid_index(west, WM.west, WM.nx);
        x1 = flight_map_grid_index(east, WM.west, WM.nx);
        z0 = flight_map_grid_index(south, WM.south, WM.nz);
        z1 = flight_map_grid_index(north, WM.south, WM.nz);
    }
    memcpy(model, F.worldm, sizeof(model));
    model[12] += shift;
    r_set_model(model);
    for (k = 0; k < 6; k++) {
        plane_d[k] = F.planes[k][3];
        F.planes[k][3] += shift * F.planes[k][0];
    }
    for (z = z0; z <= z1; z++) {
        for (x = x0; x <= x1; x++) {
            const FlightMapCell *c = &WM.cell[z * WM.nx + x];
            int count = lines ? c->nl : c->nt;
            int start = lines ? c->l0 : c->t0;
            int near;
            if (!count || !mat_aabb_visible((const float (*)[4])F.planes, c->bmin, c->bmax)) continue;
            near = near_ground_cell(c, eye_x);
            if (n && (near || start != first + n)) {
                draw(vertices + first, n, R_PERSIST);
                n = 0;
            }
            if (near) {
                const Vertex *v = vertices + start;
                if (lines) for (k = 0; k < count; k += 2) clip_line(v + k, v + k + 1);
                else for (k = 0; k < count; k += 3) clip_tri(v + k, 5);
            } else {
                /* Adjacent far cells share one persistent draw without copying vertices. */
                if (!n) {
                    flush();
                    first = start;
                }
                n += count;
            }
        }
    }
    if (n) draw(vertices + first, n, R_PERSIST);
    flush();
    for (k = 0; k < 6; k++) F.planes[k][3] = plane_d[k];
    r_set_model(F.worldm);
}

/* Runways last in the (depth-off) ground pass, over the land and any map lines. */
static void draw_runways(void) {
    int w, k;
    for (w = 0; w < 2; w++) {
        if (!mat_aabb_visible((const float (*)[4])F.planes, F.rwmin[w], F.rwmax[w])) continue;
        for (k = 0; k + 2 < F.nrunway[w]; k += 3) clip_tri(&F.runway[w][k], 5);
    }
    tmp_flush();
}

static void draw_ground(void) {
    int j, k, center = WM.wraps ? (int)floorf(F.eye[0] / WORLD_WIDTH + 0.5f) : 0;
    int copies = WM.wraps ? 1 : 0;
    float x0 = F.eye[0] - GROUND_EXTENT, x1 = F.eye[0] + GROUND_EXTENT;
    float z0 = F.eye[2] - GROUND_EXTENT, z1 = F.eye[2] + GROUND_EXTENT;
    GroundBounds bounds = {x1, x0, z1, z0};

    /* Ocean and inland cutouts share one plane under the existing PNWM land mesh. It is drawn as square
     * rings around the camera, each twice the size of the last, so no triangle spans a large depth ratio:
     * the PSP interpolates fog affinely in screen space, and one sea quad seen from the zoomed-in runway
     * camera (0.1 to 190 units) came out fully fogged right down to the shore. */
    {
        float a = 0, b = fmaxf(F.eye[1], 0.02f), ex = F.eye[0], ez = F.eye[2];
        static const float SQ[4][2] = {{-1, -1}, {1, -1}, {1, 1}, {-1, 1}};
        Vertex t[3];
        int side;
        while (a < GROUND_EXTENT) {
            for (side = 0; side < 4; side++) {
                const float *p = SQ[side], *q = SQ[(side + 1) & 3];
                float lo[3] = {ex + fminf(p[0], q[0]) * b, 0, ez + fminf(p[1], q[1]) * b};
                float hi[3] = {ex + fmaxf(p[0], q[0]) * b, 0, ez + fmaxf(p[1], q[1]) * b};
                Vertex po, qo, pi, qi;
                if (!mat_aabb_visible((const float (*)[4])F.planes, lo, hi)) continue;   /* behind / beside */
                setv(&po, ex + p[0] * b, 0, ez + p[1] * b, FLIGHT_WATER);
                setv(&qo, ex + q[0] * b, 0, ez + q[1] * b, FLIGHT_WATER);
                setv(&pi, ex + p[0] * a, 0, ez + p[1] * a, FLIGHT_WATER);
                setv(&qi, ex + q[0] * a, 0, ez + q[1] * a, FLIGHT_WATER);
                t[0] = po; t[1] = qo; t[2] = qi;
                clip_tri(t, 6);
                if (a > 0) { t[0] = po; t[1] = qi; t[2] = pi; clip_tri(t, 6); }
            }
            a = b;
            b = fminf(b * 2.0f, GROUND_EXTENT);
        }
    }
    if (!g_ntmp) return;
    /* The clipped sea gives a tight cell range for the ground in this view. */
    for (k = 0; k < g_ntmp; k++) {
        const Vertex *v = &g_tmp[k];
        if (v->x < bounds.xmin) bounds.xmin = v->x;
        if (v->x > bounds.xmax) bounds.xmax = v->x;
        if (v->z < bounds.zmin) bounds.zmin = v->z;
        if (v->z > bounds.zmax) bounds.zmax = v->z;
    }
    tmp_flush();
    for (j = center - copies; j <= center + copies; j++) draw_ground_copy(&bounds, j * WORLD_WIDTH, 0);
    for (j = center - copies; j <= center + copies; j++) draw_ground_copy(&bounds, j * WORLD_WIDTH, 1);
    draw_runways();
}

/* Each visible city is a small camera-facing quad, batched before the clouds. */
static void draw_city_lights(float night) {
    const float scale = 2.0f / (SCR_H * F.proj[5]);
    float shift = WM.wraps ? WORLD_WIDTH * floorf(F.eye[0] / WORLD_WIDTH + 0.5f) : 0;
    int i;
    if (night <= 0 || !WM.city_count) return;
    for (i = 0; i < WM.city_count; i++) {
        const FlightCity *city = &WM.cities[i];
        const float y = 0.03f, z = city->z;
        float x = city->x + shift, sx, sy, depth, radius, alpha;
        float rx, ry, rz, ux, uy, uz;
        uint32_t color;
        Vertex *v;
        if (WM.wraps) {
            if (x - F.eye[0] > WORLD_WIDTH * 0.5f) x -= WORLD_WIDTH;
            if (F.eye[0] - x > WORLD_WIDTH * 0.5f) x += WORLD_WIDTH;
        }
        if (fabsf(x - F.eye[0]) >= 115 || fabsf(z - F.eye[2]) >= 115) continue;   /* cheap reject: 1,024 cities */
        if (!mat_project(F.clip, x, y, z, &sx, &sy, &depth) || depth < 1 || depth >= 115 ||
            sx < 0 || sx >= SCR_W || sy < 0 || sy >= SCR_H) continue;
        if (g_ntmp + 6 > TMPV_MAX) tmp_flush();
        radius = (0.8f + 0.45f * city->size) * depth * scale;
        alpha = night * (1 - smooth01(45, 115, depth));
        color = RGBA(255, 198, 108, (unsigned)((90 + 50 * city->size) * alpha));
        rx = F.view[0] * radius; ry = F.view[4] * radius; rz = F.view[8] * radius;
        ux = F.view[1] * radius; uy = F.view[5] * radius; uz = F.view[9] * radius;
        v = &g_tmp[g_ntmp];
        setv(&v[0], x - rx - ux, y - ry - uy, z - rz - uz, color);
        setv(&v[1], x + rx - ux, y + ry - uy, z + rz - uz, color);
        setv(&v[2], x + rx + ux, y + ry + uy, z + rz + uz, color);
        v[3] = v[0]; v[4] = v[2];
        setv(&v[5], x - rx + ux, y - ry + uy, z - rz + uz, color);
        g_ntmp += 6;
    }
    tmp_flush();
}

static void draw_clouds(float night) {
    float rx = F.view[0], ry = F.view[4], rz = F.view[8], ux = F.view[1], uy = F.view[5], uz = F.view[9];
    uint32_t core = RGBA(255 - (int)(178 * night), 255 - (int)(174 * night), 255 - (int)(152 * night), 215);
    uint32_t edge = RGBA(236 - (int)(173 * night), 242 - (int)(175 * night), 250 - (int)(157 * night), 70);
    int i, k, j;
    for (i = 0; i < NCLOUD; i++) {
        const Cloud *c = &F.cloud[i];
        float sx, sy, depth;
        if (!mat_project(F.clip, c->x, c->y, c->z, &sx, &sy, &depth)) continue;
        if (depth < 2.5f || depth > 140 || sx < -200 || sx > SCR_W + 200 || sy < -150 || sy > SCR_H + 150) continue;
        for (j = 0; j < 3; j++) {   /* three puffs per cloud */
            float ox = (j - 1) * c->r * 0.9f, oy = j == 1 ? c->r * 0.25f : 0, r = c->r * (j == 1 ? 1.0f : 0.7f);
            float cx = c->x + rx * ox + ux * oy, cy = c->y + ry * ox + uy * oy, cz = c->z + rz * ox + uz * oy;
            uint32_t ci = core, co = edge;
            if (depth > 90) { ci = WITH_ALPHA(ci, (unsigned)(215 * (140 - depth) / 50)); co = WITH_ALPHA(co, (unsigned)(70 * (140 - depth) / 50)); }
            for (k = 0; k < 8; k++) {
                float a0 = 6.2831853f * k / 8, a1 = 6.2831853f * (k + 1) / 8;
                float c0 = cosf(a0) * r, s0 = sinf(a0) * r * 0.6f, c1 = cosf(a1) * r, s1 = sinf(a1) * r * 0.6f;
                if (g_ntmp + 3 > TMPV_MAX) tmp_flush();
                setv(&g_tmp[g_ntmp++], cx, cy, cz, ci);
                setv(&g_tmp[g_ntmp++], cx + rx * c0 + ux * s0, cy + ry * c0 + uy * s0, cz + rz * c0 + uz * s0, co);
                setv(&g_tmp[g_ntmp++], cx + rx * c1 + ux * s1, cy + ry * c1 + uy * s1, cz + rz * c1 + uz * s1, co);
            }
        }
    }
    tmp_flush();
}

static void draw_plane(uint32_t world_light) {
    float f[3], r[3], u[3], m[16], L[3] = {-0.35f, 0.82f, 0.45f}, lm[3], cr = cosf(F.roll * D2R), sr = sinf(F.roll * D2R);
    float cp = cosf(F.pitch * D2R), sp = sinf(F.pitch * D2R), l;
    int t;
    f[0] = sinf(F.yaw * D2R) * cp; f[1] = sp; f[2] = -cosf(F.yaw * D2R) * cp;
    r[0] = -f[2]; r[1] = 0; r[2] = f[0];   /* f x up */
    l = sqrtf(r[0] * r[0] + r[2] * r[2]); r[0] /= l; r[2] /= l;
    u[0] = r[1] * f[2] - r[2] * f[1]; u[1] = r[2] * f[0] - r[0] * f[2]; u[2] = r[0] * f[1] - r[1] * f[0];
    {   /* roll: positive = right wing down */
        float r2[3], u2[3];
        int i;
        for (i = 0; i < 3; i++) { r2[i] = r[i] * cr - u[i] * sr; u2[i] = u[i] * cr + r[i] * sr; }
        memcpy(r, r2, sizeof(r)); memcpy(u, u2, sizeof(u));
    }
    l = sqrtf(L[0] * L[0] + L[1] * L[1] + L[2] * L[2]);
    L[0] /= l; L[1] /= l; L[2] /= l;
    lm[0] = r[0] * L[0] + r[1] * L[1] + r[2] * L[2];
    lm[1] = u[0] * L[0] + u[1] * L[1] + u[2] * L[2];
    lm[2] = -(f[0] * L[0] + f[1] * L[1] + f[2] * L[2]);   /* model +z = backward */
    for (t = 0; t < g_npv / 3; t++) {
        float d = g_pn[t][0] * lm[0] + g_pn[t][1] * lm[1] + g_pn[t][2] * lm[2], k = 0.58f + 0.5f * (d > 0 ? d : 0);
        uint32_t c = g_pbase[t], o;
        int cr8 = (int)((c & 0xff) * k), cg8 = (int)(((c >> 8) & 0xff) * k), cb8 = (int)(((c >> 16) & 0xff) * k);
        o = RGB(cr8 > 255 ? 255 : cr8, cg8 > 255 ? 255 : cg8, cb8 > 255 ? 255 : cb8);
        g_pv[t * 3].abgr = g_pv[t * 3 + 1].abgr = g_pv[t * 3 + 2].abgr = o;
    }
    {   /* soft shadow on the ground under the plane: a cross of two blobs along the fuselage and the wings,
         * spreading and fading with height (y = 0 like the runway; the ground pass has no depth) */
        float h = (F.pos[1] - GEAR_Y * F.k) / F.k, spread = 1.0f + h * 0.1f;
        float hx = sinf(F.yaw * D2R) * F.k * spread, hz = -cosf(F.yaw * D2R) * F.k * spread;
        float ax[2][2] = {{0.8f, 0.12f}, {0.2f, 0.92f}};   /* {along, across} radii, model units */
        unsigned al = (unsigned)(80 / (1.0f + F.pos[1] * 1.5f) / (1.0f + h * 0.15f));
        int k, b;
        Vertex tri[3];
        for (b = 0; b < 2; b++)
            for (k = 0; k < 10; k++) {
                float a0 = 6.2831853f * k / 10, a1 = 6.2831853f * (k + 1) / 10;
                float u0 = cosf(a0) * ax[b][0], v0 = sinf(a0) * ax[b][1], u1 = cosf(a1) * ax[b][0], v1 = sinf(a1) * ax[b][1];
                setv(&tri[0], F.pos[0], 0, F.pos[2], RGBA(0, 0, 0, al));
                setv(&tri[1], F.pos[0] + hx * u0 - hz * v0, 0, F.pos[2] + hz * u0 + hx * v0, RGBA(0, 0, 0, 0));
                setv(&tri[2], F.pos[0] + hx * u1 - hz * v1, 0, F.pos[2] + hz * u1 + hx * v1, RGBA(0, 0, 0, 0));
                clip_tri(tri, 5);
            }
        r_blend(1);
        r_depth(0);
        tmp_flush();
        r_depth(1);
        r_blend(0);
    }
    m[0] = r[0] * F.k; m[1] = r[1] * F.k; m[2] = r[2] * F.k; m[3] = 0;
    m[4] = u[0] * F.k; m[5] = u[1] * F.k; m[6] = u[2] * F.k; m[7] = 0;
    m[8] = -f[0] * F.k; m[9] = -f[1] * F.k; m[10] = -f[2] * F.k; m[11] = 0;
    m[12] = F.pos[0] - F.org[0]; m[13] = F.pos[1] - F.org[1]; m[14] = F.pos[2] - F.org[2]; m[15] = 1;
    {   /* own depth range for the plane: near in step with the zoomed camera */
        float pr[16];
        mat_perspective(pr, 55.0f, (float)SCR_W / SCR_H, F.pnear, ZFAR * F.k);
        r_set_projection(pr);
    }
    {   /* the plane dims with the ground at night, but less, so it stays readable */
        uint32_t pl = 0xff000000u;
        int c;
        for (c = 0; c < 24; c += 8) pl |= (uint32_t)((((world_light >> c) & 255) * 3 + 255 * 2) / 5) << c;
        r_world_light(pl);
    }
    r_set_model(m);
    r_draw_tris(g_pv, F.pos[1] < 0.2f * CRUISE_Y ? g_npv : g_npv_body, 0);   /* gear down low */
    r_set_model(F.worldm);
    r_world_light(UINT32_MAX);
}

static void fmt_miles(double mi, char *buf, int n) {
    int m = (int)(mi + 0.5);
    if (m >= 1000) snprintf(buf, n, "%d,%03d mi", m / 1000, m % 1000);
    else snprintf(buf, n, "%d mi", m);
}

static void label3d(double lat, double lon, const char *code, const char *city) {
    float x, z, sx, sy, depth;
    proj(lat, lon, &x, &z);
    if (!mat_project(F.clip, x, 0.05f, z, &sx, &sy, &depth) || depth < 5.0f) return;   /* not over the plane */
    if (sx < -40 || sx > SCR_W + 40 || sy < 20 || sy > SCR_H - 30) return;
    d2_circle(sx, sy, 3.5f, RGB(255, 255, 255));
    d2_circle(sx, sy, 2.2f, COL_CARDINAL);
    d2_text_halo(sx + 6, sy - 10, code, COL_CARDINAL, COL_LABEL_HALO, 1);
    d2_text_halo(sx + 6, sy, city, COL_TEXT, COL_LABEL_HALO, 1);
}

static void draw_hud(float s) {
    char buf[64], mi[24];
    double left = F.miles * (1.0 - s);
    float x0 = 112, x1 = SCR_W - 112, px = x0 + (x1 - x0) * s;
    const char *phase;
    int alt_ft = (int)(F.pos[1] / CRUISE_Y * 35000.0f) / 500 * 500;
    /* top panel: codes and route progress */
    d2_rect(0, 0, SCR_W, 42, COL_PANEL_DARK);
    d2_text(12, 6, F.code0, COL_TEXT_LIGHT, 2);
    snprintf(buf, sizeof(buf), "%.13s", F.city0);
    d2_text(12, 26, buf, RGB(220, 210, 205), 1);
    d2_text(SCR_W - 12 - d2_text_width(F.code1, 2), 6, F.code1, COL_TEXT_LIGHT, 2);
    snprintf(buf, sizeof(buf), "%.13s", F.city1);
    d2_text(SCR_W - 12 - d2_text_width(buf, 1), 26, buf, RGB(220, 210, 205), 1);
    d2_rect(x0, 13, x1 - x0, 3, RGBA(255, 255, 255, 90));
    d2_rect(x0, 13, px - x0, 3, COL_CARDINAL_LT);
    d2_circle(x0, 14.5f, 3, RGB(255, 255, 255));
    d2_circle(x1, 14.5f, 3, RGB(255, 255, 255));
    d2_arrow(px, 14.5f, 7, 90, RGB(255, 255, 255));
    if (F.phase == FL_TAKEOFF) phase = F.pos[1] < 0.12f ? "Taking off" : "Lift-off";
    else if (F.phase == FL_CLIMB) phase = "Climbing";
    else if (F.phase == FL_CRUISE) phase = "Cruising";
    else if (F.phase == FL_DESCENT) phase = "Descending";
    else phase = "Landed";
    if (alt_ft > 0 && F.phase != FL_LANDED) snprintf(buf, sizeof(buf), "%s  %d,%03d ft", phase, alt_ft / 1000, alt_ft % 1000);
    else snprintf(buf, sizeof(buf), "%s", phase);
    d2_text_center(SCR_W / 2, 24, buf, COL_TEXT_LIGHT, 1);
    /* bottom panel: distance, ETA, skip hint */
    d2_rect(0, SCR_H - 18, SCR_W, 18, COL_PANEL_DARK);
    fmt_miles(left, mi, sizeof(mi));
    if (F.phase == FL_LANDED) snprintf(buf, sizeof(buf), "Welcome to %.51s", F.city1);
    else {
        int eta = (int)(left / 480.0 * 60.0 + (F.phase == FL_DESCENT ? 4 : 12));   /* 480 mph + taxi */
        snprintf(buf, sizeof(buf), "%s to go   ETA %dh %02dm", mi, eta / 60, eta % 60);
    }
    d2_text(8, SCR_H - 13, buf, COL_TEXT_LIGHT, 1);
    d2_text(SCR_W - 8 - d2_text_width(GLYPH_CROSS "/START skip", 1), SCR_H - 13, GLYPH_CROSS "/START skip", RGB(220, 210, 205), 1);
}

void travel_draw(void) {
    const DaylightState *light;
    float s, alt, pitch, up[3] = {0, 1, 0}, hy, sxh;
    float fx = sinf(F.yaw * D2R), fz = -cosf(F.yaw * D2R);
    if (!F.active) { plat_frame_begin(RGB(0, 0, 0)); return; }
    flight_profile(F.t, &s, &alt, &pitch);   /* the HUD keeps the profile's progress (the runway rolls are short) */
    mat_perspective(F.proj, 55.0f, (float)SCR_W / SCR_H, F.znear, 2.0f * FOG_END);
    mat_look_at(F.view, F.eye, F.at, up);
    mat_mul(F.clip, F.proj, F.view);
    mat_frustum_planes(F.clip, F.planes);
    {   /* Far clip plane straight from the camera, at the fog end, well short of the projection's far plane.
         * Taken from the matrix it cancels badly once the near plane is small (off by ~1 unit at |x| ~ 1000),
         * and near the far plane depth gets within float / 24-bit GE precision of 1 (1 - z/w ~
         * 2 n (far - d) / (far d)), where the GE drops whole ground fan triangles: holes of sky colour.
         * Beyond FOG_END the ground is all fog, the clear colour, so nothing is lost by clipping there. */
        float d[3] = {F.at[0] - F.eye[0], F.at[1] - F.eye[1], F.at[2] - F.eye[2]};
        float l = sqrtf(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        if (l > 1e-9f) {
            int i;
            for (i = 0; i < 3; i++) F.planes[5][i] = -d[i] / l;
            F.planes[5][3] = (d[0] * F.eye[0] + d[1] * F.eye[1] + d[2] * F.eye[2]) / l + FOG_END + 1.0f;
        }
    }
    light = daylight_state();
    plat_frame_begin(light->fog);
    r_world_light(UINT32_MAX);
    /* sky gradient down to the horizon line */
    d2_begin();
    if (!mat_project(F.clip, F.eye[0] + fx * 2000, F.eye[1], F.eye[2] + fz * 2000, &sxh, &hy, NULL)) hy = SCR_H * 0.3f;
    if (hy > 0) {
        float xy[12] = {0, 0, SCR_W, 0, SCR_W, hy, 0, 0, SCR_W, hy, 0, hy};
        uint32_t c1[3] = {light->sky_top, light->sky_top, light->fog}, c2[3] = {light->sky_top, light->fog, light->fog};
        d2_tri3(xy, c1);
        d2_tri3(xy + 6, c2);
    }
    d2_flush();
    {   /* The GE takes matrices as 24-bit floats (16-bit mantissa): a view translation of ~1000 would be off
         * by ~0.03, more than the zoomed-in camera's whole view of the runway. So the GE sees the view
         * relative to an origin near the camera, and world vertices get the model translation -origin, which
         * is exact on a 1/4 grid (|x| < 4096); the GE then subtracts in full float. The CPU (clipping,
         * culling, projection of labels) keeps working in world space with F.view / F.clip. */
        float eye[3], at[3], view[16];
        int i;
        F.org[0] = floorf(F.eye[0] * 4.0f + 0.5f) * 0.25f;
        F.org[1] = 0;
        F.org[2] = floorf(F.eye[2] * 4.0f + 0.5f) * 0.25f;
        for (i = 0; i < 3; i++) { eye[i] = F.eye[i] - F.org[i]; at[i] = F.at[i] - F.org[i]; }
        mat_look_at(view, eye, at, up);
        mat_identity(F.worldm);
        F.worldm[12] = -F.org[0];
        F.worldm[14] = -F.org[2];
        r_set_projection(F.proj);
        r_set_view(view);
        r_set_model(F.worldm);
    }
    r_cull(0);
    r_depth(0);
    r_blend(0);
    r_fog(1, FOG_START, FOG_END, light->fog);
    r_world_light(light->world_light);
    draw_ground();
    r_world_light(UINT32_MAX);
    r_blend(1);
    draw_city_lights(light->night);
    draw_clouds(light->night);
    r_depth(1);
    r_blend(0);
    draw_plane(light->world_light);
    r_fog(0, 0, 0, 0);
    d2_begin();
    label3d(F.lat0, F.lon0, F.code0, F.city0);
    label3d(F.lat1, F.lon1, F.code1, F.city1);
    draw_hud(s);
    {   /* fade: in over the first 0.5 s, out at the end or when skipping */
        float a = F.t < 0.5f ? 1.0f - F.t / 0.5f : 0.0f;
        float blackout;
        flight_polar_sample(F.polar, flight_route_at(F.route, F.t), &blackout);
        a = fmaxf(a, blackout);
        if (F.skip > 0) a = fmaxf(a, F.skip / (FADE_S * 0.75f));
        if (F.fade > 0) a = fmaxf(a, F.fade / FADE_S);
        if (a > 1) a = 1;
        if (a > 0) d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (unsigned)(a * 255)));
    }
    hud_overlays();
    d2_flush();
    (void)sxh;
}
