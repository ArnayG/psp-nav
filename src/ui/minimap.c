/* 3D-mode minimap: offscreen-texture vector map + live pins. Design notes in minimap.h. */
#include "minimap.h"
#include "ui.h"
#include "../app.h"
#include "../core/mat.h"
#include "../core/prof.h"
#include "../map2d/map.h"
#include "../map2d/tilecache.h"
#include "../world3d/drive.h"
#include "../world3d/daylight.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef __PSP__
#define MM_CACHE_BYTES (2u * 1024 * 1024)
#define MM_LOADS 1                /* tile reads per frame (each one is a Memory Stick read + mesh build) */
#else
#define MM_CACHE_BYTES (4u * 1024 * 1024)
#define MM_LOADS 4
#endif
#define MM_SEG 32                 /* disc triangle-fan segments */
#define MM_MARGIN 6.0f            /* screen px between the disc frame and the screen edge / status bar */
#define MM_TOP 14.0f              /* status bar height */
#define MM_TELEPORT 60.0f         /* a jump longer than this in one frame is a teleport: no speed spike */
#define MM_BUILDINGS_ZOOM 14.3f   /* buildings drawn at or above this equivalent map zoom */
#define MM_DZ_AHEAD 1.5f
#define MM_HOME_RANGE 3000.0f
#define MM_CENTRE_CLEAR 10.0f     /* px around the player arrow kept clear of pins */     /* homes farther than this from the player are not pinned on the rim */          /* use data tiles up to this many zoom levels above the drawn scale */

/* minimap palette: the map's colours, with buildings a touch darker so they read at 3 m per texel */
#define MM_COL_BG        ui_night_mix(COL_MAP_BG, RGB(70, 78, 98))
#define MM_COL_BUILDING  RGB(200, 188, 176)
#define MM_COL_FOOTWAY   RGB(255, 253, 248)   /* the map's salmon footways would swamp a campus disc */
#define MM_COL_PATH      RGB(236, 226, 206)
#define MM_COL_FRAME     COL_PANEL
#define MM_COL_HAIRLINE  ui_night_mix(RGBA(40, 36, 34, 150), RGBA(8, 10, 18, 170))
#define MM_COL_SHADOW    RGBA(0, 0, 0, 55)
#define MM_COL_CAR       RGB(36, 98, 196)

static struct {
    TileCache cache;
    int cache_on;
    int zi, region;
    MmTexView tex;
    int retry;                /* tiles were still loading at the last refresh: redraw the texture again */
    int no_target;            /* the backend has no render target: plain disc + pins */
    float radius, speed;      /* visible radius (m, smoothed), ground speed (m/s, smoothed) */
    float lx, lz;
    int have_last;
    int nrefresh;             /* texture redraws so far (log/debug) */
} S = {.zi = -1, .region = -1};

const char *minimap_mode_label(int mode) {
    return mode == MINIMAP_HEADING ? "Heading-up" : mode == MINIMAP_NORTH ? "North-up" : "Off";
}
const char *minimap_mode_value(int mode) {
    return mode == MINIMAP_HEADING ? "on" : mode == MINIMAP_NORTH ? "northup" : "off";
}

void minimap_release(void) {
    if (S.cache_on) tc_clear(&S.cache);
    S.tex.valid = 0;
    S.zi = -1;
    S.region = -1;
    S.have_last = 0;
    S.retry = 0;
}

/* ---- offscreen texture refresh ---- */

static int data_zoom(const RegionInfo *r, float ze) {
    int i, dz = -1, lo = 99;
    for (i = 0; i < r->ndz; i++) {
        if (r->data_zooms[i] < lo) lo = r->data_zooms[i];
        if (r->data_zooms[i] <= ze + MM_DZ_AHEAD && r->data_zooms[i] > dz) dz = r->data_zooms[i];
    }
    return dz >= 0 ? dz : lo;
}

/* Buildings in this private cache get the minimap colour once (the first building vertex tells). */
static void recolor(TileMesh *m) {
    int i;
    if (m->nfill <= m->nfill_nobuild || m->fill[m->nfill_nobuild].abgr != COL_BUILDING) return;
    for (i = m->nfill_nobuild; i < m->nfill; i++) m->fill[i].abgr = MM_COL_BUILDING;
    plat_cache_flush(m->fill + m->nfill_nobuild, (size_t)(m->nfill - m->nfill_nobuild) * sizeof(Vertex));
}

/* Footways and paths in a freshly built line mesh get the minimap colours. */
static void recolor_lines(TileMesh *m) {
    int i;
    for (i = 0; i < m->nlines; i++) {
        uint32_t c = m->lines[i].abgr;
        if (c == COL_FOOTWAY) m->lines[i].abgr = MM_COL_FOOTWAY;
        else if (c == COL_PATH) m->lines[i].abgr = MM_COL_PATH;
    }
    if (m->nlines) plat_cache_flush(m->lines, (size_t)m->nlines * sizeof(Vertex));
}

#define MM_MAXT 16
/* Draw the north-up map around (px, pz) into the render target. Returns 0 when some tiles are still
 * loading (the caller redraws next frame), 1 when complete. */
static int refresh(const ZoneInfo *z, float px, float pz, float radius) {
    TileMesh *vis[MM_MAXT];
    float vx[MM_MAXT], vy[MM_MAXT];
    int nvis = 0, complete = 1, dz, n, x, y, x0, x1, y0, y1, i, bucket, build;
    double lat, lon, cwx, cwy, mpu, scale, half;
    float ze, tpm;
    const RegionInfo *r;
    Vertex bg[6];

    S.tex.valid = 1;
    S.tex.cx = px; S.tex.cz = pz;
    S.tex.radius_m = radius;
    S.tex.half_m = radius * MM_TEX_SCALE;
    half = S.tex.half_m;
    geo_zone_inv(&z->geo, px, pz, &lat, &lon);
    geo_to_tile(lat, lon, 0, &cwx, &cwy);
    mpu = 40075016.686 * cos(lat * 3.14159265358979 / 180.0);
    tpm = (float)(MM_TEX / (2.0 * half));                  /* texels per metre */
    scale = tpm * mpu;                                     /* texels per Mercator unit */
    ze = mm_equiv_zoom(tpm, lat);

    if (!r_target_begin()) { S.no_target = 1; return 1; }
    for (i = 0; i < 6; i++) { bg[i].abgr = MM_COL_BG; bg[i].z = 0; }
    bg[0].x = 0; bg[0].y = 0; bg[1].x = MM_TEX; bg[1].y = 0; bg[2].x = MM_TEX; bg[2].y = MM_TEX;
    bg[3].x = 0; bg[3].y = 0; bg[4].x = MM_TEX; bg[4].y = MM_TEX; bg[5].x = 0; bg[5].y = MM_TEX;
    r_draw_tris(bg, 6, 0);

    if (S.region < 0 || S.region >= g_app.nregions) {
        r_target_end();
        return 1;   /* no 2D data here: a plain disc with pins */
    }
    r = &g_app.regions[S.region];
    dz = data_zoom(r, ze);
    n = 1 << dz;
    x0 = (int)floor((cwx - MM_TEX * 0.5 / scale) * n); x1 = (int)floor((cwx + MM_TEX * 0.5 / scale) * n);
    y0 = (int)floor((cwy - MM_TEX * 0.5 / scale) * n); y1 = (int)floor((cwy + MM_TEX * 0.5 / scale) * n);
    tc_begin_frame(&S.cache);
    for (y = y0; y <= y1; y++)
        for (x = x0; x <= x1; x++) {
            int absent = 0;
            TileMesh *m = nvis < MM_MAXT ? map_get_tile(&S.cache, S.region, dz, x, y, &absent) : NULL;
            if (!m) { if (!absent) complete = 0; continue; }
            recolor(m);
            vis[nvis] = m;
            vx[nvis] = (float)(((double)x / n - cwx) * scale + MM_TEX * 0.5);
            vy[nvis] = (float)(((double)y / n - cwy) * scale + MM_TEX * 0.5);
            nvis++;
        }
    {
        float ts = (float)(scale / n / VT_EXTENT);
        float m4[16];
        build = ze >= MM_BUILDINGS_ZOOM;
        bucket = TC_MINIMAP_BUCKET + (int)floorf(ze * 2.0f + 0.5f);
        for (i = 0; i < nvis; i++) {
            int nf = build ? vis[i]->nfill : vis[i]->nfill_nobuild;
            if (!nf) continue;
            mat_translate_scale(m4, vx[i], vy[i], 0, ts, ts, 1);
            r_set_model(m4);
            r_draw_tris(vis[i]->fill, nf, R_PERSIST);
        }
        for (i = 0; i < nvis; i++) {
            const Vertex *before = vis[i]->lines;
            int before_bucket = vis[i]->lines_bucket;
            tc_build_lines(&S.cache, vis[i], bucket);
            if (vis[i]->lines != before || vis[i]->lines_bucket != before_bucket) recolor_lines(vis[i]);
            if (vis[i]->lines_bucket != bucket) complete = 0;   /* rebuild budget hit: finish next frame */
            if (!vis[i]->nlines) continue;
            mat_translate_scale(m4, vx[i], vy[i], 0, ts, ts, 1);
            r_set_model(m4);
            r_draw_tris(vis[i]->lines, vis[i]->nlines, R_PERSIST);
        }
        r_set_model(NULL);
    }
    r_target_end();
    return complete;
}

/* Unit circle, clockwise from up: x = sin, y = -cos. Filled once, so the per-frame disc, rings and
 * markers need no trig (the PSP's sinf/cosf cost ~0.3 us each and the frame alone has ~600 of them). */
static float g_us[MM_SEG + 1], g_uc[MM_SEG + 1];
static void unit_circle(void) {
    int i;
    if (g_uc[0] == 1.0f) return;
    for (i = 0; i <= MM_SEG; i++) {
        float a = (float)(i % MM_SEG) / MM_SEG * 6.2831853f;
        g_us[i] = sinf(a);
        g_uc[i] = cosf(a);
    }
}
static void tab_disc(float cx, float cy, float r, int step, uint32_t c) {
    int i;
    for (i = 0; i < MM_SEG; i += step)
        d2_tri(cx, cy, cx + g_us[i] * r, cy - g_uc[i] * r, cx + g_us[i + step] * r, cy - g_uc[i + step] * r, c);
}
static void tab_ring(float cx, float cy, float r0, float r1, uint32_t c) {
    int i;
    for (i = 0; i < MM_SEG; i++) {
        float ax = g_us[i], ay = -g_uc[i], bx = g_us[i + 1], by = -g_uc[i + 1];
        d2_tri(cx + ax * r0, cy + ay * r0, cx + ax * r1, cy + ay * r1, cx + bx * r1, cy + by * r1, c);
        d2_tri(cx + ax * r0, cy + ay * r0, cx + bx * r1, cy + by * r1, cx + bx * r0, cy + by * r0, c);
    }
}

/* ---- pins ---- */

static void car_icon(float x, float y, float ang_deg, uint32_t body) {
    float a = ang_deg * 0.01745329252f, c = cosf(a), s = sinf(a);
    /* local: x right, y forward-down; the nose points up (-y) at ang 0 */
    static const float B[4][2] = {{-2.2f, -4.0f}, {2.2f, -4.0f}, {2.2f, 4.0f}, {-2.2f, 4.0f}};
    static const float O[4][2] = {{-3.2f, -5.0f}, {3.2f, -5.0f}, {3.2f, 5.0f}, {-3.2f, 5.0f}};
    static const float G[4][2] = {{-1.6f, -2.2f}, {1.6f, -2.2f}, {1.6f, -0.6f}, {-1.6f, -0.6f}};
    const float (*Q[3])[2] = {O, B, G};
    const uint32_t col[3] = {RGB(255, 255, 255), body, RGB(196, 222, 250)};
    int k, i;
    for (k = 0; k < 3; k++) {
        float q[4][2];
        for (i = 0; i < 4; i++) {
            q[i][0] = x + Q[k][i][0] * c - Q[k][i][1] * s;
            q[i][1] = y + Q[k][i][0] * s + Q[k][i][1] * c;
        }
        d2_tri(q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1], col[k]);
        d2_tri(q[0][0], q[0][1], q[2][0], q[2][1], q[3][0], q[3][1], col[k]);
    }
}

/* Edge arrow on the rim pointing outward at ang (clockwise from up), with a white halo. */
static void edge_arrow(float cx, float cy, float r, float ang, uint32_t col) {
    float a = ang * 0.01745329252f, x = cx + sinf(a) * r, y = cy - cosf(a) * r;
    d2_arrow(x, y, 6.2f, ang, RGB(255, 255, 255));
    d2_arrow(x, y, 4.6f, ang, col);
}

typedef struct { float cx, cy, r, ppm, rot, px, pz, rc, rs, reach2; } Frame;   /* rc/rs: cos/sin of rot */

/* Landmark positions in the current zone's metres, computed once per zone (geo_zone_fwd works in
 * doubles, which the PSP does in software: 190 landmarks x 3 passes cost ~1 ms a frame). */
static struct { int zi, n; float x[MAX_LANDMARKS], z[MAX_LANDMARKS]; signed char kind[MAX_LANDMARKS];
                float hx, hz; } L = {-1, -1};
static void landmarks_for(const ZoneInfo *z, int zi) {
    int i;
    if (L.zi == zi && L.n == g_app.nlm) return;
    L.zi = zi;
    L.n = g_app.nlm;
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        geo_zone_fwd(&z->geo, l->lat, l->lon, &L.x[i], &L.z[i]);
        L.kind[i] = (signed char)(l->icon == ICON_HOME ? 2 : l->src == LM_UNI || l->icon == ICON_UNI ? 1 : 0);
    }
    if (z->has_home) geo_zone_fwd(&z->geo, z->home_lat, z->home_lon, &L.hx, &L.hz);
}

/* Screen position of zone point (x, z); returns 1 if inside the disc (minus inset). */
static int place(const Frame *f, float x, float z, float inset, float *sx, float *sy, float *ang) {
    float ox, oy, ex, ey, dx = x - f->px, dz = z - f->pz;
    int out;
    ox = (dx * f->rc + dz * f->rs) * f->ppm;      /* = mm_to_screen with the rotation precomputed */
    oy = (-dx * f->rs + dz * f->rc) * f->ppm;
    {   /* a pin under the player arrow (the home you spawn at, the car beside you) slides out next to it */
        float d2 = ox * ox + oy * oy;
        if (d2 < MM_CENTRE_CLEAR * MM_CENTRE_CLEAR) {
            float k;
            if (d2 < 0.25f) { ox = 0.7071f; oy = -0.7071f; d2 = 1; }   /* on top of you: up and to the right */
            k = MM_CENTRE_CLEAR / sqrtf(d2);
            ox *= k; oy *= k;
        }
    }
    out = mm_edge_clamp(ox, oy, f->r - inset, &ex, &ey, ang);
    *sx = f->cx + ex;
    *sy = f->cy + ey;
    return !out;
}

static void draw_pins(const Frame *f, const ZoneInfo *z) {
    int i, home_lm = 0, pass;
    float sx, sy, ang, t = (float)g_app.now;
    /* parked cars (the driven one is the player arrow) */
    for (i = 0; i < drive_count(); i++) {
        const Vehicle *v = drive_car(i);
        if (!v || i == drive_driving()) continue;
        if (place(f, v->pose.pos[0], v->pose.pos[2], 4, &sx, &sy, &ang))
            car_icon(sx, sy, v->pose.yaw_deg - f->rot, MM_COL_CAR);
    }
    /* landmarks: ordinary ones first, then universities, then homes on top; the target last */
    for (pass = 0; pass < 3; pass++)
        for (i = 0; i < L.n; i++) {
            const Landmark *l = &g_app.lm[i];
            float x = L.x[i], zz = L.z[i], dx = x - f->px, dz = zz - f->pz, d2 = dx * dx + dz * dz, s;
            if (L.kind[i] != pass || i == g_app.target) continue;
            if (l->tier >= 3) continue;   /* tier 3 landmarks are 2D-map pins only */
            if (pass == 2) {   /* homes elsewhere in the world (other zones) are not this zone's business */
                if (d2 > MM_HOME_RANGE * MM_HOME_RANGE) continue;
                home_lm = 1;
            } else if (d2 > f->reach2) continue;   /* cheap reject before the screen maths */
            s = pass == 2 ? 5.4f : pass == 1 ? 4.0f : 3.2f;
            if (place(f, x, zz, s + 1, &sx, &sy, &ang)) ui_icon(sx, sy, l->icon, l->color, l->color2, s);
            else if (pass == 2) {   /* home off the disc: a small house pin on the rim */
                place(f, x, zz, 5.5f, &sx, &sy, &ang);
                ui_icon(sx, sy, ICON_HOME, l->color, 0, 3.6f);
            }
        }
    /* a home zone whose arrival point has no home landmark near it still gets its house */
    if (!home_lm && z->has_home && !strcmp(z->category, "home")) {
        if (place(f, L.hx, L.hz, 5.6f, &sx, &sy, &ang)) ui_icon(sx, sy, ICON_HOME, COL_CARDINAL, 0, 5.4f);
        else ui_icon(sx, sy, ICON_HOME, COL_CARDINAL, 0, 3.6f);
    }
    /* go-to target: pulsing ring when on the disc, an edge arrow pointing at it when off */
    if (g_app.target >= 0 && g_app.target < g_app.nlm) {
        const Landmark *l = &g_app.lm[g_app.target];
        float x = L.x[g_app.target], zz = L.z[g_app.target], pr = 6.5f + 1.0f * sinf(t * 5.0f);
        if (place(f, x, zz, 6, &sx, &sy, &ang)) {
            tab_ring(sx, sy, pr, pr + 1.6f, COL_CARDINAL);
            ui_icon(sx, sy, l->icon, l->color, l->color2, 4.4f);
        } else edge_arrow(f->cx, f->cy, f->r - 5.5f, ang, COL_CARDINAL);
    }
}

/* ---- per frame ---- */


void minimap_draw(const MinimapPose *p, int mode) {
    const ZoneInfo *z;
    float dt = (float)g_app.dt, R = MM_SCREEN_R, cx, cy, d;
    Frame f;
    int i;
    if (mode == MINIMAP_OFF || !p || p->zi < 0 || p->zi >= g_app.nzones) return;
    prof_begin(PROF_MMAP);
    z = &g_app.zones[p->zi];
    if (!S.cache_on) { tc_init(&S.cache, MM_CACHE_BYTES, MM_LOADS); S.cache_on = 1; }
    if (p->zi != S.zi) {   /* new zone: its region's tiles, a fresh texture, no speed carried over */
        double la, lo;
        int reg = z->region;
        if (reg < 0) { geo_zone_inv(&z->geo, p->x, p->z, &la, &lo); reg = app_region_near(la, lo); }
        if (reg != S.region) tc_clear(&S.cache);
        S.region = reg;
        S.zi = p->zi;
        S.tex.valid = 0;
        S.have_last = 0;
    }

    /* speed from the pose itself (walk, bike, grapple, car, live GPS alike), zoom from the speed */
    d = S.have_last ? sqrtf((p->x - S.lx) * (p->x - S.lx) + (p->z - S.lz) * (p->z - S.lz)) : 0;
    if (!S.have_last || d > MM_TELEPORT) S.speed = 0;
    else if (dt > 0) S.speed = mm_smooth(S.speed, d / dt, 3.0f, dt);
    S.lx = p->x; S.lz = p->z; S.have_last = 1;
    S.radius = mm_smooth(S.radius, mm_radius_for_speed(S.speed), 1.0f, dt);

    cx = SCR_W - MM_MARGIN - R - 2;
    cy = MM_TOP + MM_MARGIN + R + 2;
    f.cx = cx; f.cy = cy; f.r = R;
    f.ppm = R / S.radius;
    f.rot = mode == MINIMAP_NORTH ? 0.0f : p->view;
    f.px = p->x; f.pz = p->z;
    f.rc = cosf(f.rot * 0.01745329252f);
    f.rs = sinf(f.rot * 0.01745329252f);
    f.reach2 = S.radius * S.radius * 1.1f;
    unit_circle();
    landmarks_for(z, p->zi);

    d2_flush();
    if (!S.no_target && (S.retry || mm_needs_refresh(&S.tex, p->x, p->z, S.radius)))
        S.retry = !refresh(z, p->x, p->z, S.radius), S.nrefresh++;
    d2_begin();

    /* drop shadow, then the map disc: a fan whose UVs follow the rotation and the player offset */
    tab_disc(cx + 1, cy + 2, R + 3.5f, 1, MM_COL_SHADOW);
    if (S.no_target || !S.tex.valid) tab_disc(cx, cy, R, 1, MM_COL_BG);
    d2_flush();
    if (!S.no_target && S.tex.valid) {
        TVertex v[MM_SEG * 3];
        float u0, v0, ru[MM_SEG + 1], rv[MM_SEG + 1], rx[MM_SEG + 1], ry[MM_SEG + 1];
        float k = 1.0f / (f.ppm * 2.0f * S.tex.half_m);   /* screen px -> uv */
        /* night HUD: the bright cream map is the biggest glare source, so it dims and cools with the
         * panels (ui_night, smoothed); roads and buildings keep their contrast against the ground */
        float nk = ui_night();
        uint32_t tint = RGBA((int)(255 - 100 * nk), (int)(255 - 90 * nk), (int)(255 - 58 * nk), 244);
        mm_uv(&S.tex, p->x, p->z, &u0, &v0);
        for (i = 0; i <= MM_SEG; i++) {   /* = mm_from_screen + mm_uv with the rotation precomputed */
            float ox = g_us[i] * R, oy = -g_uc[i] * R;
            ru[i] = u0 + (ox * f.rc - oy * f.rs) * k;
            rv[i] = v0 + (ox * f.rs + oy * f.rc) * k;
            rx[i] = cx + ox; ry[i] = cy + oy;
        }
        for (i = 0; i < MM_SEG; i++) {
            TVertex *t = &v[i * 3];
            t[0].u = u0; t[0].v = v0; t[0].x = cx; t[0].y = cy;
            t[1].u = ru[i]; t[1].v = rv[i]; t[1].x = rx[i]; t[1].y = ry[i];
            t[2].u = ru[i + 1]; t[2].v = rv[i + 1]; t[2].x = rx[i + 1]; t[2].y = ry[i + 1];
            t[0].abgr = t[1].abgr = t[2].abgr = tint;
            t[0].z = t[1].z = t[2].z = 0;
        }
        r_draw_target_tris(v, MM_SEG * 3);
    }

    draw_pins(&f, z);

    {   /* view cone (camera direction) and the player arrow, fixed in the centre */
        float va = (p->view - f.rot) * 0.01745329252f, hw = 0.55f, cr = R * 0.62f;
        float xy[6];
        uint32_t c3[3] = {RGBA(255, 255, 255, 120), RGBA(255, 255, 255, 0), RGBA(255, 255, 255, 0)};
        xy[0] = cx; xy[1] = cy;
        xy[2] = cx + sinf(va - hw) * cr; xy[3] = cy - cosf(va - hw) * cr;
        xy[4] = cx + sinf(va + hw) * cr; xy[5] = cy - cosf(va + hw) * cr;
        d2_tri3(xy, c3);
        d2_arrow(cx, cy, 8.2f, p->facing - f.rot, RGB(255, 255, 255));
        d2_arrow(cx, cy, 6.0f, p->facing - f.rot, COL_CARDINAL);
    }

    /* frame: dark hairline, light rim, LIVE / FREE pill at the bottom, N marker riding the rim (on top) */
    tab_ring(cx, cy, R + 2.6f, R + 3.4f, MM_COL_HAIRLINE);
    tab_ring(cx, cy, R - 0.4f, R + 2.6f, MM_COL_FRAME);
    {
        const char *lab = p->live ? "LIVE" : "FREE";
        /* a small label panel just below the disc, clear of the N marker wherever it rides */
        int w = p->live ? 44 : 38, x = (int)(cx - w * 0.5f), y = (int)(cy + R + 5);
        uint32_t bar = p->live ? COL_OK : ui_accent();
        ui_panel(x, y, w, 12, bar, UI_BAR_LEFT | UI_SHADOW, 245);
        if (p->live) { d2_rect(x + 5, y + 4, 4, 4, COL_OK); d2_text(x + 11, y + 2, lab, ui_night_mix(RGB(40, 110, 56), RGB(140, 210, 150)), 1); }
        else d2_text(x + 4 + (w - 4 - 32) / 2, y + 2, lab, COL_TEXT, 1);
    }
    {
        float nx = cx - f.rs * (R + 1.1f), ny = cy - f.rc * (R + 1.1f);   /* north is at -rot */
        tab_disc(nx, ny, 6.2f, 2, RGB(255, 255, 255));
        tab_disc(nx, ny, 5.2f, 2, ui_accent());
        d2_text(nx - 3.5f, ny - 3.5f, "N", COL_TEXT_LIGHT, 1);
    }
#ifndef __PSP__
    if (plat_frame_index() % 30 == 0 && getenv("PN_MMDBG"))   /* desktop: zoom / redraw trace */
        plat_log("minimap: radius %.0f m speed %.1f m/s redraws %d", S.radius, S.speed, S.nrefresh);
#endif
    prof_end(PROF_MMAP);
}
