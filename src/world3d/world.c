/* 3D campus mode: streamed zone chunks, avatar, live-sync / free roam with gear (walk, bike, grapple),
 * landmarks, HUD.
 *
 * Controls (documented in docs/APP.md):
 *   stick            free roam: walk relative to the camera / bike: up pedal, down brake+reverse, x steer /
 *                    grapple: run on the ground, pump and steer while swinging
 *   SQUARE           gear: Walk -> Bike -> Grapple (Bike and Grapple switch to free roam)
 *   CROSS            jump (walk, grapple; small hop on the bike); grapple mid-air: zip to the anchor
 *   R                walk: sprint / bike: sprint pedal / grapple: hold to fire and swing, release to fly
 *   L                grapple: reel the line in; walk/bike: L + stick orbits the camera
 *   d-pad L/R        orbit camera yaw;  d-pad U/D  tilt the view up / down (clamped)
 *   SELECT           toggle LIVE (follow GPS) / FREE ROAM; going back to LIVE re-syncs and resets the gear to Walk
 *   TRIANGLE         third person <-> first person
 *   START            menu: Back to map / Re-sync to GPS / Camera / GPS source / Quit
 *
 * Physics (phys.c) runs at a fixed 1/60 s step with sub-steps for slow frames, so the PSP and desktop
 * behave the same. Only colliders of loaded chunks near the player are looked at; the grapple anchor
 * search runs at 10 Hz.
 *
 * Coordinates: zone metres, +x east, +z south, y up; yaw 0 = north (-z), clockwise (compass). */
#include "world.h"
#include "chunks.h"
#include "wrender.h"
#include "avatar.h"
#include "phys.h"
#include "../app.h"
#include "../core/mat.h"
#include "../ui/ui.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define DEG2RAD 0.01745329252f
#define BUDGET (10u * 1024 * 1024)
#define BATCH 65535                /* GE max vertices per draw (divisible by 3) */
#define AV_RADIUS PHYS_RADIUS      /* > near plane so first person never clips into walls */
#define EYE_H 1.65f
#define ZNEAR 0.5f
#define MAX_RINGS 384
#define RING_R 48.0f               /* colliders gathered around the player for physics and the camera */
#define HAND_DRAW_Y 1.95f

static struct {
    int active, zi;
    ZoneInfo *zone;
    ChunkCache cc;
    Heightfield hf;
    int have_hf, have_chunks;
    char msg[160];              /* local on-screen error */
    float px, py, pz, yaw;      /* avatar feet position and facing (from P in free roam) */
    float speed, walk_phase;    /* m/s (for animation) */
    float crank;                /* bike pedal angle */
    int live;                   /* 1 = live-sync to GPS, 0 = free roam */
    int first;                  /* first-person camera */
    float cam_yaw, cam_pitch, cam_dist;   /* cam_pitch: degrees below the horizon (+ = looking down) */
    float cam_at[3], cam_fov, cam_extra;  /* smoothed look-at point, FOV and distance kick */
    int cam_init;
    double last_orbit;          /* time of last manual orbit; the camera re-follows after a while */
    float eye[3], at[3];
    float view[16], proj[16], clip[16], planes[6][4];
    float far_m;
    int drawn_chunks, drawn_verts;
    Menu menu;
    int leaving;                /* GPS fix outside the zone while live */
    /* free-roam physics */
    Player P;
    float acc;                  /* fixed-step accumulator */
    const PRing *rings[MAX_RINGS];
    int nrings;
    /* grapple aim */
    int have_target;
    float target[3];
    double next_aim;
    float rope_shot;            /* 0..1 line extension animation after firing */
} W;

static const char *GEAR_NAME[GEAR_COUNT] = {"Walk", "Bike", "Grapple"};

static float wrap360(float a) { a = fmodf(a, 360.0f); return a < 0 ? a + 360.0f : a; }
static float angdiff(float to, float from) { return fmodf(to - from + 540.0f, 360.0f) - 180.0f; }
static float ground(float x, float z) { return W.have_hf ? hf_sample(&W.hf, x, z) : 0.0f; }
static float ground_cb(void *u, float x, float z) { (void)u; return ground(x, z); }
static void gps_target(float *x, float *z) { geo_zone_fwd(&W.zone->geo, g_app.fix.lat, g_app.fix.lon, x, z); }

static PEnv env(void) {
    PEnv e;
    e.ground = ground_cb;
    e.u = NULL;
    e.rings = W.rings;
    e.nrings = W.nrings;
    return e;
}

/* Colliders of the loaded chunks around (x,z) whose bbox is within r. */
static void gather_rings(float x, float z, float r) {
    int dx, dz, i, cs = W.zone ? W.zone->chunk_size : 128, span = (int)(r / cs) + 1;
    int ccx = (int)floorf(x / cs), ccz = (int)floorf(z / cs);
    W.nrings = 0;
    if (!W.have_chunks) return;
    for (dz = -span; dz <= span; dz++)
        for (dx = -span; dx <= span; dx++) {
            WChunk *w = cc_get(&W.cc, ccx + dx, ccz + dz);
            if (!w) continue;
            for (i = 0; i < w->ncols && W.nrings < MAX_RINGS; i++) {
                const PRing *g = &w->cols[i];
                int k, dup = -1;
                if (g->x1 < x - r || g->x0 > x + r || g->z1 < z - r || g->z0 > z + r) continue;
                /* the same building is stored in every chunk it overlaps: keep one copy (one with a roof height) */
                for (k = 0; k < W.nrings && dup < 0; k++)
                    if (W.rings[k]->n == g->n && W.rings[k]->xz[0] == g->xz[0] && W.rings[k]->xz[1] == g->xz[1]) dup = k;
                if (dup < 0) W.rings[W.nrings++] = g;
                else if (g->has_top && !W.rings[dup]->has_top) W.rings[dup] = g;
            }
        }
}

static void resync(int snap) {
    float tx, tz;
    if (!g_app.fix.valid) { app_toast("No GPS fix yet"); return; }
    gps_target(&tx, &tz);
    if (snap || (tx - W.px) * (tx - W.px) + (tz - W.pz) * (tz - W.pz) > 50.0f * 50.0f) {
        W.px = tx;
        W.pz = tz;
        W.py = ground(tx, tz);
    }
    if (g_app.fix.have_heading) { W.yaw = g_app.fix.heading_deg; W.cam_yaw = W.yaw; }
    W.last_orbit = -100;
}

static void menu_labels(void) {
    snprintf(W.menu.items[0], sizeof(W.menu.items[0]), "Back to map");
    snprintf(W.menu.items[1], sizeof(W.menu.items[1]), "Re-sync to GPS");
    snprintf(W.menu.items[2], sizeof(W.menu.items[2]), "Camera: %s", W.first ? "First person" : "Third person");
    snprintf(W.menu.items[3], sizeof(W.menu.items[3]), "GPS source: %s", gps_backend_label(gps_backend()));
    snprintf(W.menu.items[4], sizeof(W.menu.items[4]), "Travel...");
    snprintf(W.menu.items[5], sizeof(W.menu.items[5]), "Quit");
    W.menu.n = 6;
    W.menu.title = W.zone ? W.zone->name : "Campus";
}

/* Short on-screen message (path relative to the data dir); the full error goes to the log. */
static void add_msg(const char *rel, const char *err) {
    size_t n = strlen(W.msg);
    plat_log("campus: %s", err);
    snprintf(W.msg + n, sizeof(W.msg) - n, "%s%s %s", n ? "; " : "", strstr(err, "missing") ? "missing" : "bad", rel);
}

static void escape_buildings(void);

/* Free roam starts (or restarts) the physics body at the avatar's current spot. */
static void start_free_roam(void) {
    escape_buildings();
    W.py = ground(W.px, W.pz);
    phys_reset(&W.P, W.px, W.py, W.pz, W.yaw);
    W.acc = 0;
}

/* Live GPS sync only makes sense where you physically are: the fix must be inside this zone. */
static int live_ok(void) {
    if (g_app.fix.valid && W.zone && app_zone_at(g_app.fix.lat, g_app.fix.lon) != W.zi) {
        app_toast("Live GPS unavailable (you're not here)");
        return 0;
    }
    return 1;
}

void world_enter(int zi, const float *spawn) { world_enter_ex(zi, spawn, 0); }

void world_enter_ex(int zi, const float *spawn, int flags) {
    char err[128], rel[256];
    int in_zone;
    world_leave();
    memset(&W, 0, sizeof(W));
    W.first = g_app.cfg.camera_first;
    W.cam_pitch = 16.0f;
    W.cam_dist = 6.5f;
    W.cam_fov = 60.0f;
    W.last_orbit = -100;
    W.active = 1;
    W.far_m = 280;
    W.P.gear = GEAR_WALK;
    menu_labels();
    if (zi < 0 || zi >= g_app.nzones) {
        snprintf(W.msg, sizeof(W.msg), "No 3D zone loaded (check data/manifest.json)");
        return;
    }
    W.zi = zi;
    W.zone = &g_app.zones[zi];
    W.far_m = W.zone->fog_end + 20.0f;
    if (W.far_m < 60) W.far_m = 60;
    snprintf(rel, sizeof(rel), "%s%s", W.zone->dir, W.zone->height);
    if (hf_load(&W.hf, app_path(rel), err, sizeof(err)) == 0) W.have_hf = 1;
    else add_msg(rel, err);
    snprintf(rel, sizeof(rel), "%s%s", W.zone->dir, W.zone->pak);
    if (cc_open(&W.cc, app_path(rel), W.zone->chunk_size, W.zone->chunk_range, BUDGET, err, sizeof(err)) == 0)
        W.have_chunks = 1;
    else add_msg(rel, err);

    /* spawn: explicit > GPS fix inside this zone > zone default_spawn */
    in_zone = g_app.fix.valid && app_zone_at(g_app.fix.lat, g_app.fix.lon) == zi && !(flags & WORLD_FREE);
    if (spawn) {
        W.px = spawn[0]; W.pz = spawn[1]; W.yaw = spawn[2];
    } else if (in_zone) {
        gps_target(&W.px, &W.pz);
        W.yaw = g_app.fix.have_heading ? g_app.fix.heading_deg : 0;
        W.live = 1;
    } else {
        W.px = W.zone->spawn[0]; W.pz = W.zone->spawn[1]; W.yaw = W.zone->spawn[2];
        if (g_app.fix.valid) app_toast("GPS is outside campus: free roam");
    }
    W.yaw = wrap360(W.yaw);
    W.cam_yaw = W.yaw;
    W.py = ground(W.px, W.pz);
    if (W.have_chunks) cc_stream(&W.cc, W.px, W.pz, W.far_m, 96, plat_frame_index());
    gather_rings(W.px, W.pz, RING_R);
    if (!W.live) start_free_roam();
    if (spawn && (flags & WORLD_FACE)) {   /* appear outside the house, facing it */
        float fx = spawn[0], fz = spawn[1], dx = W.px - fx, dz = W.pz - fz;
        if (dx * dx + dz * dz < 4.0f) {      /* not inside a footprint: step back from the point */
            W.px = fx - sinf(W.yaw * DEG2RAD) * 9.0f;
            W.pz = fz + cosf(W.yaw * DEG2RAD) * 9.0f;
            start_free_roam();
            dx = W.px - fx; dz = W.pz - fz;
        } else {                             /* walked out of the house: back off a few more metres */
            float l = sqrtf(dx * dx + dz * dz);
            W.px += dx / l * 6.0f;
            W.pz += dz / l * 6.0f;
            start_free_roam();
            dx = W.px - fx; dz = W.pz - fz;
        }
        W.yaw = wrap360(atan2f(-dx, dz) / DEG2RAD);
        W.cam_yaw = W.yaw;
        start_free_roam();
    }
    {
        int i, k, n = 0, known = 0;
        for (i = 0; i < WC_SLOTS; i++)
            for (k = 0; k < W.cc.slot[i].ncols; k++) { n++; known += W.cc.slot[i].cols[k].has_top; }
        plat_log("campus: zone %s spawn %.1f,%.1f yaw %.0f (%s), %d chunks %.1f MB, roofs known %d/%d", W.zone->id, W.px,
                 W.pz, W.yaw, W.live ? "live" : "free", W.cc.loads, W.cc.bytes / 1048576.0, known, n);
    }
    menu_labels();
}

void world_leave(void) {
    if (!W.active) return;
    if (W.have_chunks) cc_close(&W.cc);
    if (W.have_hf) hf_free(&W.hf);
    W.have_chunks = W.have_hf = 0;
    W.active = 0;
}

/* 1 if (x,z) is inside any building footprint near it (2D, any height). */
static int inside_building(float x, float z) {
    int i;
    gather_rings(x, z, 2.0f);
    for (i = 0; i < W.nrings; i++) if (phys_in_ring(W.rings[i], x, z)) return 1;
    return 0;
}

/* Free roam must not start inside a building (spawn points, GPS drift): walk out on a spiral. */
static void escape_buildings(void) {
    float r, a;
    if (!W.have_chunks || !inside_building(W.px, W.pz)) { gather_rings(W.px, W.pz, RING_R); return; }
    for (r = 2; r <= 80; r += 2)
        for (a = 0; a < 6.2831853f; a += 0.5f / (r * 0.25f + 1)) {
            float x = W.px + cosf(a) * r, z = W.pz + sinf(a) * r, x2 = x, z2 = z;
            PEnv e;
            gather_rings(x, z, 4.0f);
            e = env();
            phys_collide(&e, &x2, &z2, ground(x, z), AV_RADIUS, NULL, NULL);
            if (!inside_building(x2, z2)) {
                W.px = x2; W.pz = z2; W.py = ground(x2, z2);
                plat_log("campus: moved spawn out of a building by %.0f m", r);
                gather_rings(W.px, W.pz, RING_R);
                return;
            }
        }
    gather_rings(W.px, W.pz, RING_R);
}

/* ---- grapple aim: best anchor ahead of the camera (roof corners/edges, landmark tops, treetops) ---- */
static void consider(float x, float y, float z, float penalty, float *best, float *bx, float *by, float *bz) {
    const Tunables *t = &g_app.cfg.tun;
    float hx = x - W.P.pos[0], hz = z - W.P.pos[2], hy = y - (W.P.pos[1] + 1.8f);
    float hd2 = hx * hx + hz * hz, d, bearing, adiff, elev, sc;
    if (y < W.P.pos[1] + 2.5f || hd2 < 2.0f * 2.0f) return;          /* must be above you, not straight up */
    d = sqrtf(hd2 + hy * hy);
    if (d > t->grapple_range || d < 5.0f) return;
    bearing = atan2f(hx, -hz) / DEG2RAD;
    adiff = fabsf(angdiff(bearing, W.cam_yaw));
    if (adiff > 50.0f) return;                                         /* ahead of the camera */
    elev = atan2f(hy, sqrtf(hd2)) / DEG2RAD;
    sc = adiff + d * 0.35f + fabsf(elev - 40.0f) * 0.3f + penalty;
    if (W.have_target && fabsf(x - W.target[0]) < 0.01f && fabsf(z - W.target[2]) < 0.01f && fabsf(y - W.target[1]) < 0.01f)
        sc -= 6.0f;                                                    /* hysteresis: don't flicker */
    if (sc < *best) { *best = sc; *bx = x; *by = y; *bz = z; }
}

static void find_anchor(void) {
    int dx, dz, i, k, cs = W.zone ? W.zone->chunk_size : 128;
    int ccx = (int)floorf(W.P.pos[0] / cs), ccz = (int)floorf(W.P.pos[2] / cs);
    float best = 1e30f, bx = 0, by = 0, bz = 0;
    if (!W.have_chunks) { W.have_target = 0; return; }
    for (dz = -1; dz <= 1; dz++)
        for (dx = -1; dx <= 1; dx++) {
            WChunk *w = cc_get(&W.cc, ccx + dx, ccz + dz);
            if (!w) continue;
            for (i = 0; i < w->ncols; i++) {
                const PRing *g = &w->cols[i];
                if (!g->has_top) continue;
                if (g->x1 < W.P.pos[0] - 75 || g->x0 > W.P.pos[0] + 75 || g->z1 < W.P.pos[2] - 75 || g->z0 > W.P.pos[2] + 75) continue;
                for (k = 0; k < g->n; k++) {
                    int j = k + 1 == g->n ? 0 : k + 1;
                    float ax = g->xz[2 * k], az = g->xz[2 * k + 1], ex = g->xz[2 * j] - ax, ez = g->xz[2 * j + 1] - az;
                    consider(ax, g->top, az, 0, &best, &bx, &by, &bz);                       /* corner */
                    if (ex * ex + ez * ez > 8.0f * 8.0f)
                        consider(ax + ex * 0.5f, g->top, az + ez * 0.5f, 2.0f, &best, &bx, &by, &bz);   /* long edge */
                }
            }
            for (i = 0; i < w->nanchors; i++)
                consider(w->anchors[i].x, w->anchors[i].y, w->anchors[i].z, w->anchors[i].kind == ANCHOR_TREE ? 12.0f : -4.0f,
                         &best, &bx, &by, &bz);
        }
    W.have_target = best < 1e29f;
    if (W.have_target) { W.target[0] = bx; W.target[1] = by; W.target[2] = bz; }
}

static void set_gear(int gear) {
    char msg[64];
    if (gear != GEAR_WALK && W.live) {           /* GPS can't ride a bike: switch to free roam */
        W.live = 0;
        W.leaving = 0;
        start_free_roam();
    }
    phys_set_gear(&W.P, gear);
    W.have_target = 0;
    W.next_aim = 0;
    snprintf(msg, sizeof(msg), "%s%s", GEAR_NAME[gear], gear == GEAR_WALK ? "" : " - free roam");
    app_toast(msg);
}

int world_update(const Input *in, double dt) {
    float fdt = (float)dt, oldx = W.px, oldz = W.pz;
    int orbit_stick, gear = W.P.gear;
    if (!W.active) return WORLD_NONE;

    if (W.menu.open) {
        int r = menu_update(&W.menu, in);
        if (r == 0) { W.menu.open = 0; return WORLD_TO_MAP; }
        if (r == 1 && live_ok()) { W.live = 1; phys_set_gear(&W.P, GEAR_WALK); resync(1); W.menu.open = 0; }
        if (r == 2) { W.first = !W.first; menu_labels(); }
        if (r == 3) {
            int b = (gps_backend() + 1) % GPS_BACKEND_COUNT;
            app_switch_gps(b);
            menu_labels();
        }
        if (r == 4) { W.menu.open = 0; return WORLD_TRAVEL; }
        if (r == 5) return WORLD_QUIT;
        return WORLD_NONE;
    }
    if (in->pressed & BTN_START) { menu_labels(); menu_open(&W.menu); return WORLD_NONE; }
    if (in->pressed & BTN_TRIANGLE) W.first = !W.first;
    if (in->pressed & BTN_SQUARE && W.zone) { set_gear((gear + 1) % GEAR_COUNT); gear = W.P.gear; }
    if ((in->pressed & BTN_SELECT) && (W.live || live_ok())) {
        W.live = !W.live;
        if (W.live) {
            phys_set_gear(&W.P, GEAR_WALK);
            gear = GEAR_WALK;
            resync(0);
            app_toast("Live: following GPS (gear: Walk)");
        } else { start_free_roam(); app_toast("Free roam"); }
    }

    /* camera: d-pad, or L + stick (L is the reel while grappling) */
    orbit_stick = (in->held & BTN_L) && gear != GEAR_GRAPPLE;
    {
        float oy = 0, op = 0;
        if (in->held & BTN_LEFT) oy -= 1;
        if (in->held & BTN_RIGHT) oy += 1;
        if (in->held & BTN_UP) op -= 1;      /* up = tilt the view up toward the horizon / sky */
        if (in->held & BTN_DOWN) op += 1;    /* down = look further down */
        if (orbit_stick) { oy += in->ax; op += in->ay; }
        if (oy != 0 || op != 0) {
            W.cam_yaw = wrap360(W.cam_yaw + oy * 90.0f * fdt);
            W.cam_pitch += op * 45.0f * fdt;
            W.last_orbit = g_app.now;
        }
        if (W.first) { if (W.cam_pitch > 60) W.cam_pitch = 60; if (W.cam_pitch < -60) W.cam_pitch = -60; }
        else { if (W.cam_pitch > 60) W.cam_pitch = 60; if (W.cam_pitch < -10) W.cam_pitch = -10; }
    }

    if (W.live) {
        if (g_app.fix.valid) {
            float tx, tz, k = 1.0f - expf(-2.5f * fdt);
            gps_target(&tx, &tz);
            if ((tx - W.px) * (tx - W.px) + (tz - W.pz) * (tz - W.pz) > 80.0f * 80.0f) { W.px = tx; W.pz = tz; }
            else { W.px += (tx - W.px) * k; W.pz += (tz - W.pz) * k; }
            if (g_app.fix.have_heading) W.yaw = wrap360(W.yaw + angdiff(g_app.fix.heading_deg, W.yaw) * k);
            W.leaving = app_zone_at(g_app.fix.lat, g_app.fix.lon) != W.zi;
        }
        /* camera drifts back behind the walking direction 3 s after a manual orbit */
        if (g_app.now - W.last_orbit > 3.0) W.cam_yaw = wrap360(W.cam_yaw + angdiff(W.yaw, W.cam_yaw) * (1.0f - expf(-1.5f * fdt)));
        {   /* keep the avatar on the ground */
            float gy = ground(W.px, W.pz);
            W.py += (gy - W.py) * (1.0f - expf(-15.0f * fdt));
            if (fabsf(gy - W.py) > 3) W.py = gy;
        }
        gather_rings(W.px, W.pz, RING_R);
    } else {
        PInput pi;
        PEnv e;
        int steps = 0, first = 1, jump_edge, fire_edge;
        W.leaving = 0;
        memset(&pi, 0, sizeof(pi));
        if (!orbit_stick) { pi.ax = in->ax; pi.ay = in->ay; }
        pi.cam_yaw = W.cam_yaw;
        pi.sprint = (in->held & BTN_R) != 0;
        pi.fire_held = (in->held & BTN_R) != 0;
        pi.reel = gear == GEAR_GRAPPLE && (in->held & BTN_L);
        /* grapple aim at 10 Hz (and right away when R is pressed) */
        if (gear == GEAR_GRAPPLE && !W.P.attached && (g_app.now >= W.next_aim || (in->pressed & BTN_R))) {
            find_anchor();
            W.next_aim = g_app.now + 0.1;
        }
        if (gear != GEAR_GRAPPLE) W.have_target = 0;
        pi.have_target = W.have_target;
        memcpy(pi.target, W.target, sizeof(pi.target));
        gather_rings(W.P.pos[0], W.P.pos[2], RING_R);
        e = env();
        W.acc += fdt;
        if (W.acc > 8 * PHYS_DT) W.acc = 8 * PHYS_DT;      /* very slow frame: drop time, keep it stable */
        {   /* a press on a frame that runs no physics step (render > 60 Hz) waits for the next step */
            static int pend_jump, pend_fire;
            pend_jump |= (in->pressed & BTN_CROSS) != 0;
            pend_fire |= (in->pressed & BTN_R) != 0;
            jump_edge = pend_jump; fire_edge = pend_fire;
            if (W.acc >= PHYS_DT - 1e-6f) pend_jump = pend_fire = 0;   /* consumed by the step below */
        }
        while (W.acc >= PHYS_DT - 1e-6f) {
            int was_attached = W.P.attached, was_roof = W.P.on_roof;
            pi.jump = first && jump_edge;
            pi.fire = first && fire_edge;
            phys_step(&W.P, &pi, &g_app.cfg.tun, &e, PHYS_DT);
            if (!was_attached && W.P.attached) {
                W.rope_shot = 0;
                plat_log("grapple: attach %.1f,%.1f,%.1f from %.1f,%.1f,%.1f%s", W.P.anchor[0], W.P.anchor[1], W.P.anchor[2],
                         W.P.pos[0], W.P.pos[1], W.P.pos[2], W.P.zipping ? " (zip)" : "");
            }
            if (was_attached && !W.P.attached) plat_log("grapple: release at %.1f,%.1f,%.1f v %.1f,%.1f,%.1f", W.P.pos[0],
                                                         W.P.pos[1], W.P.pos[2], W.P.vel[0], W.P.vel[1], W.P.vel[2]);
            if (!was_roof && W.P.on_roof) plat_log("campus: on a roof at %.1f,%.1f,%.1f", W.P.pos[0], W.P.pos[1], W.P.pos[2]);
            W.acc -= PHYS_DT;
            first = 0;
            steps++;
        }
        (void)steps;
        if (in->pressed & BTN_R && gear == GEAR_GRAPPLE && !W.have_target && !W.P.attached) app_toast("No anchor in range - look toward a roof");
        W.px = W.P.pos[0]; W.py = W.P.pos[1]; W.pz = W.P.pos[2];
        W.yaw = W.P.yaw;
        if (W.rope_shot < 1) W.rope_shot += fdt * 8.0f;
        /* camera follows the direction of travel on the bike and in flight, unless you just orbited it */
        if (g_app.now - W.last_orbit > 1.2) {
            float hs = sqrtf(W.P.vel[0] * W.P.vel[0] + W.P.vel[2] * W.P.vel[2]);
            if (gear == GEAR_BIKE && W.P.bike_v > 1.0f)
                W.cam_yaw = wrap360(W.cam_yaw + angdiff(W.P.yaw, W.cam_yaw) * (1.0f - expf(-2.5f * fdt)));
            else if (gear == GEAR_GRAPPLE && !W.P.on_ground && hs > 4.0f)
                W.cam_yaw = wrap360(W.cam_yaw + angdiff(atan2f(W.P.vel[0], -W.P.vel[2]) / DEG2RAD, W.cam_yaw) * (1.0f - expf(-1.2f * fdt)));
        }
    }
    {
        float d = sqrtf((W.px - oldx) * (W.px - oldx) + (W.pz - oldz) * (W.pz - oldz));
        float sp = fdt > 0 ? d / fdt : 0;
        W.speed += (sp - W.speed) * (1.0f - expf(-8.0f * fdt));
        if (W.speed > 0.2f) W.walk_phase += fdt * (3.0f + W.speed * 2.2f);
        else W.walk_phase *= 0.9f;
        if (gear == GEAR_BIKE) W.crank += W.P.bike_v * fdt * 2.4f;
    }
    if (W.have_chunks) wr_update(&W.cc, W.zone, W.px, W.pz, plat_frame_index());
    return WORLD_NONE;
}

static void setup_camera(void) {
    float a = W.cam_yaw * DEG2RAD, p = W.cam_pitch * DEG2RAD, up[3] = {0, 1, 0};
    float fx = sinf(a), fz = -cosf(a), dt = (float)g_app.dt, hs, want_fov, want_extra;
    int gear = W.live ? GEAR_WALK : W.P.gear;
    PEnv e = env();
    hs = W.live ? W.speed : sqrtf(W.P.vel[0] * W.P.vel[0] + W.P.vel[2] * W.P.vel[2] + W.P.vel[1] * W.P.vel[1] * 0.3f);
    /* speed kick: wider FOV and a longer boom when fast (bike, swinging) */
    want_fov = 60.0f + (gear != GEAR_WALK && hs > 4 ? (hs - 4) * 1.1f : 0);
    if (want_fov > 74) want_fov = 74;
    want_extra = gear != GEAR_WALK ? (hs * 0.15f > 2.5f ? 2.5f : hs * 0.15f) : 0;
    W.cam_fov += (want_fov - W.cam_fov) * (1.0f - expf(-3.0f * dt));
    W.cam_extra += (want_extra - W.cam_extra) * (1.0f - expf(-3.0f * dt));
    {   /* smoothed look-at point: trails the avatar a little, snaps after teleports */
        float tx = W.px, ty = W.py + (gear == GEAR_BIKE ? 1.3f : 1.4f), tz = W.pz;
        float k = 1.0f - expf(-(gear == GEAR_WALK ? 14.0f : 9.0f) * dt);
        float jx = tx - W.cam_at[0], jy = ty - W.cam_at[1], jz = tz - W.cam_at[2];
        if (!W.cam_init || jx * jx + jy * jy + jz * jz > 30.0f * 30.0f || dt <= 0) { k = 1; W.cam_init = 1; }
        W.cam_at[0] += jx * k; W.cam_at[1] += jy * k; W.cam_at[2] += jz * k;
    }
    if (W.first) {
        W.eye[0] = W.px; W.eye[1] = W.py + (gear == GEAR_BIKE ? 1.55f : EYE_H); W.eye[2] = W.pz;
        W.at[0] = W.px + fx * cosf(p); W.at[1] = W.eye[1] - sinf(p); W.at[2] = W.pz + fz * cosf(p);
    } else {
        float g, d = W.cam_dist + W.cam_extra, s;
        memcpy(W.at, W.cam_at, sizeof(W.at));
        /* pull the camera in front of walls between it and the avatar (0.5 m steps, roof-height aware) */
        for (s = 0.5f; s <= d; s += 0.5f) {
            float q = s + 0.4f;
            if (phys_solid(&e, W.at[0] - fx * cosf(p) * q, W.at[1] + sinf(p) * q - 0.3f, W.at[2] - fz * cosf(p) * q)) { d = s; break; }
        }
        if (d < 1.2f) d = 1.2f;
        W.eye[0] = W.at[0] - fx * cosf(p) * d;
        W.eye[1] = W.at[1] + sinf(p) * d;
        W.eye[2] = W.at[2] - fz * cosf(p) * d;
        g = ground(W.eye[0], W.eye[2]) + 1.0f;
        if (W.eye[1] < g) W.eye[1] = g;
        if (phys_solid(&e, W.eye[0], W.eye[1], W.eye[2])) {   /* never inside a building: go over the avatar */
            W.eye[0] = W.at[0] - fx * 1.2f; W.eye[2] = W.at[2] - fz * 1.2f; W.eye[1] = W.at[1] + 0.8f;
        }
    }
    mat_perspective(W.proj, W.cam_fov, (float)SCR_W / SCR_H, ZNEAR, W.far_m);
    mat_look_at(W.view, W.eye, W.at, up);
    mat_mul(W.clip, W.proj, W.view);
    mat_frustum_planes(W.clip, W.planes);
}

/* Chunk drawing (culling, LOD, CPU near/side-plane clipping) lives in wrender.c. The grapple line and
 * the hill ring below are clipped here the same way: the GE does not clip at the near plane. */
#define NEARCLIP_D 1.0f

/* Model matrix: lean (roll about the forward axis, + = right), then yaw, then translate. */
static void model_yaw_roll(float m[16], float yaw, float roll, float x, float y, float z) {
    float ym[16], rm[16], r = -roll * DEG2RAD;
    mat_yaw_translate(ym, yaw, x, y, z);
    mat_identity(rm);
    rm[0] = cosf(r); rm[1] = sinf(r); rm[4] = -sinf(r); rm[5] = cosf(r);
    mat_mul(m, ym, rm);
}

static void draw_avatar(void) {
    float m[16];
    int n, pose = AV_WALK, gear = W.live ? GEAR_WALK : W.P.gear;
    const Vertex *v;
    if (gear == GEAR_BIKE) {
        model_yaw_roll(m, W.yaw, W.P.lean, W.px, W.py, W.pz);
        r_set_model(m);
        v = bike_mesh(&n);
        r_draw_tris(v, n, R_PERSIST);
        v = avatar_pose_mesh(AV_RIDE, W.crank, &n);
        r_draw_tris(v, n, R_PERSIST);
        r_set_model(NULL);
        return;
    }
    if (!W.live && W.P.attached && !W.P.on_ground) pose = AV_HANG;
    else if (!W.live && !W.P.on_ground && W.py - W.P.floor_y > 0.4f) pose = AV_FALL;
    v = avatar_pose_mesh(pose, pose == AV_WALK ? (W.speed > 0.2f ? W.walk_phase : 0) : (float)g_app.now * 4.0f, &n);
    mat_yaw_translate(m, W.yaw, W.px, W.py, W.pz);
    r_set_model(m);
    r_draw_tris(v, n, R_PERSIST);
    r_set_model(NULL);
}

/* Clip segment a-b to the part in front of the near-clip plane (the GE doesn't clip at the near plane). */
static int clip_seg(float *a, float *b) {
    const float *pl = W.planes[4];
    float da = pl[0] * a[0] + pl[1] * a[1] + pl[2] * a[2] + pl[3] - NEARCLIP_D;
    float db = pl[0] * b[0] + pl[1] * b[1] + pl[2] * b[2] + pl[3] - NEARCLIP_D;
    int k;
    if (da < 0 && db < 0) return 0;
    if (da < 0) { float t = da / (da - db); for (k = 0; k < 3; k++) a[k] += (b[k] - a[k]) * t; }
    else if (db < 0) { float t = da / (da - db); for (k = 0; k < 3; k++) b[k] = a[k] + (b[k] - a[k]) * t; }
    return 1;
}

/* The grapple line: a camera-facing strip of quads (GU lines are 1 px), sagging a little when slack. */
static void draw_rope(void) {
    enum { SEG = 10 };
    Vertex v[SEG * 6];
    float pts[SEG + 1][3], hand[3], len, slack, ext;
    int i, nv = 0;
    uint32_t col = RGB(236, 234, 226);
    if (W.live || W.P.gear != GEAR_GRAPPLE || !W.P.attached) return;
    hand[0] = W.px; hand[1] = W.py + HAND_DRAW_Y; hand[2] = W.pz;
    len = sqrtf((W.P.anchor[0] - hand[0]) * (W.P.anchor[0] - hand[0]) + (W.P.anchor[1] - hand[1]) * (W.P.anchor[1] - hand[1]) +
                (W.P.anchor[2] - hand[2]) * (W.P.anchor[2] - hand[2]));
    slack = W.P.zipping ? 0 : W.P.rope_len - len;
    if (slack < 0) slack = 0;
    if (slack > 3) slack = 3;
    ext = W.rope_shot > 1 ? 1 : W.rope_shot;    /* the line shoots out over a few frames */
    for (i = 0; i <= SEG; i++) {
        float t = (float)i / SEG * ext;
        pts[i][0] = hand[0] + (W.P.anchor[0] - hand[0]) * t;
        pts[i][1] = hand[1] + (W.P.anchor[1] - hand[1]) * t - slack * 4.0f * t * (1 - t);
        pts[i][2] = hand[2] + (W.P.anchor[2] - hand[2]) * t;
    }
    for (i = 0; i < SEG; i++) {
        float a[3], b[3], d[3], c[3], sd[3], sl, wa, wb, ea, eb;
        int k;
        memcpy(a, pts[i], sizeof(a));
        memcpy(b, pts[i + 1], sizeof(b));
        if (!clip_seg(a, b)) continue;
        for (k = 0; k < 3; k++) { d[k] = b[k] - a[k]; c[k] = (a[k] + b[k]) * 0.5f - W.eye[k]; }
        sd[0] = d[1] * c[2] - d[2] * c[1]; sd[1] = d[2] * c[0] - d[0] * c[2]; sd[2] = d[0] * c[1] - d[1] * c[0];
        sl = sqrtf(sd[0] * sd[0] + sd[1] * sd[1] + sd[2] * sd[2]);
        if (sl < 1e-6f) continue;
        /* width grows with distance so the line stays ~1.5 px wide */
        ea = sqrtf((a[0] - W.eye[0]) * (a[0] - W.eye[0]) + (a[1] - W.eye[1]) * (a[1] - W.eye[1]) + (a[2] - W.eye[2]) * (a[2] - W.eye[2]));
        eb = sqrtf((b[0] - W.eye[0]) * (b[0] - W.eye[0]) + (b[1] - W.eye[1]) * (b[1] - W.eye[1]) + (b[2] - W.eye[2]) * (b[2] - W.eye[2]));
        wa = ea * 0.0045f; if (wa < 0.025f) wa = 0.025f;
        wb = eb * 0.0045f; if (wb < 0.025f) wb = 0.025f;
#define RV(P, S, W_) v[nv].abgr = col; v[nv].x = P[0] + sd[0] / sl * S * W_; v[nv].y = P[1] + sd[1] / sl * S * W_; v[nv].z = P[2] + sd[2] / sl * S * W_; nv++
        RV(a, 1, wa); RV(b, 1, wb); RV(b, -1, wb);
        RV(a, 1, wa); RV(b, -1, wb); RV(a, -1, wa);
#undef RV
    }
    if (nv) r_draw_tris(v, nv, 0);
}

static uint32_t lerp_col(uint32_t a, uint32_t b, float t) {
    uint32_t o = 0;
    int k;
    if (t < 0) t = 0;
    if (t > 1) t = 1;
    for (k = 0; k < 32; k += 8) {
        float ca = (float)((a >> k) & 0xff), cb = (float)((b >> k) & 0xff);
        o |= (uint32_t)(ca + (cb - ca) * t + 0.5f) << k;
    }
    return o;
}

/* Sky: vertical gradient from deep blue overhead to the zone's sky colour to horizon haze (fog colour),
 * drawn as a full-screen 2D strip behind the scene and placed by where the horizon is on screen. */
static void draw_sky(void) {
    float hx, hy, a = W.cam_yaw * DEG2RAD, sy[4];
    uint32_t sc[4], fog = W.zone->fog, sky = W.zone->sky;
    int i;
    if (!mat_project(W.clip, W.eye[0] + sinf(a) * 2000.0f, W.eye[1], W.eye[2] - cosf(a) * 2000.0f, &hx, &hy, NULL))
        hy = W.cam_pitch < 0 ? SCR_H : 0;
    sy[0] = hy - 300; sc[0] = lerp_col(sky, RGB(52, 104, 190), 0.75f);
    sy[1] = hy - 90;  sc[1] = sky;
    sy[2] = hy;       sc[2] = lerp_col(fog, RGB(255, 255, 255), 0.15f);
    sy[3] = hy + 2000; sc[3] = fog;
    d2_begin();
    if (sy[0] > 0) d2_rect(0, 0, SCR_W, sy[0], sc[0]);
    for (i = 0; i < 3; i++) {
        float y0 = sy[i], y1 = sy[i + 1], c0 = 0, c1 = 1;
        float xy[6];
        uint32_t cc[3], ca, cb;
        if (y1 <= 0 || y0 >= SCR_H) continue;
        if (y0 < 0) { c0 = -y0 / (y1 - y0); y0 = 0; }
        if (y1 > SCR_H) { c1 = (SCR_H - sy[i]) / (sy[i + 1] - sy[i]); y1 = SCR_H; }
        ca = lerp_col(sc[i], sc[i + 1], c0);
        cb = lerp_col(sc[i], sc[i + 1], c1);
        xy[0] = 0; xy[1] = y0; xy[2] = SCR_W; xy[3] = y0; xy[4] = SCR_W; xy[5] = y1;
        cc[0] = ca; cc[1] = ca; cc[2] = cb;
        d2_tri3(xy, cc);
        xy[0] = 0; xy[1] = y0; xy[2] = SCR_W; xy[3] = y1; xy[4] = 0; xy[5] = y1;
        cc[0] = ca; cc[1] = cb; cc[2] = cb;
        d2_tri3(xy, cc);
    }
    d2_flush();
}

/* Distant low hills: a ring of hazy silhouettes around the camera, higher to the south-west (the
 * foothills). No depth writes, so the scene simply draws over it. Segments close to the camera's side
 * are skipped (they would cross the near plane, which the GE doesn't clip). */
static void draw_hills(void) {
    enum { SEG = 48 };
    Vertex v[SEG * 6];
    float R = W.far_m * 0.86f, base = ground(W.px, W.pz) - 12.0f, a = W.cam_yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a);
    uint32_t top = lerp_col(W.zone->fog, RGB(96, 128, 112), 0.42f), bot = W.zone->fog;
    int i, nv = 0;
    for (i = 0; i < SEG; i++) {
        float t0 = i * 6.2831853f / SEG, t1 = (i + 1) * 6.2831853f / SEG, h0, h1;
        float x0 = sinf(t0), z0 = -cosf(t0), x1 = sinf(t1), z1 = -cosf(t1);
        if (x0 * fx + z0 * fz < 0.35f || x1 * fx + z1 * fz < 0.35f) continue;
#define HILL(t) (16.0f + 7.0f * sinf(3 * (t) + 1.0f) + 5.0f * sinf(7 * (t) + 2.0f) + 2.5f * sinf(13 * (t)) + \
                 18.0f * (cosf((t) - 3.93f) > 0 ? cosf((t) - 3.93f) : 0))
        h0 = HILL(t0); h1 = HILL(t1);
#undef HILL
#define HV(X, Y, Z, C) v[nv].abgr = C; v[nv].x = X; v[nv].y = Y; v[nv].z = Z; nv++
        HV(W.eye[0] + x0 * R, base, W.eye[2] + z0 * R, bot);
        HV(W.eye[0] + x1 * R, base, W.eye[2] + z1 * R, bot);
        HV(W.eye[0] + x1 * R, base + h1, W.eye[2] + z1 * R, top);
        HV(W.eye[0] + x0 * R, base, W.eye[2] + z0 * R, bot);
        HV(W.eye[0] + x1 * R, base + h1, W.eye[2] + z1 * R, top);
        HV(W.eye[0] + x0 * R, base + h0, W.eye[2] + z0 * R, top);
#undef HV
    }
    if (nv) { r_depth(0); r_draw_tris(v, nv, 0); r_depth(1); }
}

/* Gear badge (bottom left, above the hint bar): icon + label, plus speed on the bike. */
static void draw_gear_badge(int gear) {
    float x = 4, y = SCR_H - 36;
    char lab[32];
    uint32_t ic = COL_TEXT_LIGHT;
    snprintf(lab, sizeof(lab), "%s", gear == GEAR_WALK ? "WALK" : gear == GEAR_BIKE ? "BIKE" : "GRAPPLE");
    d2_rect(x, y, 22 + d2_text_width(lab, 1) + 8, 20, COL_PANEL_DARK);
    d2_rect(x, y, 3, 20, COL_CARDINAL_LT);
    if (gear == GEAR_WALK) {
        d2_circle(x + 13, y + 5, 2.5f, ic);
        d2_line(x + 13, y + 7, x + 13, y + 13, 2, ic);
        d2_line(x + 13, y + 13, x + 10, y + 18, 2, ic);
        d2_line(x + 13, y + 13, x + 16, y + 18, 2, ic);
        d2_line(x + 9, y + 10, x + 17, y + 9, 2, ic);
    } else if (gear == GEAR_BIKE) {
        d2_ring(x + 8, y + 13, 2.5f, 4.2f, 1, ic);
        d2_ring(x + 18, y + 13, 2.5f, 4.2f, 1, ic);
        d2_line(x + 8, y + 13, x + 12, y + 7, 1.5f, ic);
        d2_line(x + 12, y + 7, x + 17, y + 7, 1.5f, ic);
        d2_line(x + 18, y + 13, x + 16, y + 5, 1.5f, ic);
        d2_line(x + 12, y + 7, x + 13, y + 13, 1.5f, ic);
    } else {
        d2_line(x + 7, y + 18, x + 17, y + 4, 1.5f, ic);    /* line */
        d2_line(x + 17, y + 4, x + 13, y + 4, 2, ic);       /* hook */
        d2_line(x + 17, y + 4, x + 17, y + 8, 2, ic);
        d2_circle(x + 7, y + 18, 2, COL_CARDINAL_LT);
    }
    d2_text(x + 24, y + 6, lab, COL_TEXT_LIGHT, 1);
    if (gear == GEAR_BIKE) {
        char sp[24];
        float v = fabsf(W.P.bike_v);
        if (g_app.cfg.metric) snprintf(sp, sizeof(sp), "%.0f km/h", v * 3.6f);
        else snprintf(sp, sizeof(sp), "%.0f mph", v * 2.237f);
        d2_rect(x + 22 + d2_text_width(lab, 1) + 12, y, d2_text_width(sp, 1) + 10, 20, COL_PANEL_DARK);
        d2_text(x + 22 + d2_text_width(lab, 1) + 17, y + 6, sp, COL_TEXT_LIGHT, 1);
    }
}

/* Grapple reticle: bright on the chosen anchor, dim in the middle of the view when there is none. */
static void draw_reticle(void) {
    float sx, sy;
    if (W.live || W.P.gear != GEAR_GRAPPLE) return;
    if (W.P.attached) {
        if (mat_project(W.clip, W.P.anchor[0], W.P.anchor[1], W.P.anchor[2], &sx, &sy, NULL)) {
            d2_ring(sx, sy, 3, 5, 1, W.P.zipping ? COL_WARN : COL_CARDINAL_LT);
        }
        return;
    }
    if (W.have_target && mat_project(W.clip, W.target[0], W.target[1], W.target[2], &sx, &sy, NULL) &&
        sx > -20 && sx < SCR_W + 20 && sy > -20 && sy < SCR_H + 20) {
        float pulse = 9.0f + 1.5f * sinf((float)g_app.now * 8.0f);
        d2_ring(sx, sy, pulse - 2.5f, pulse, 1, RGBA(255, 255, 255, 235));
        d2_ring(sx, sy, pulse, pulse + 1.2f, 1, COL_CARDINAL);
        d2_rect(sx - 1, sy - 1, 2, 2, COL_CARDINAL);
        d2_text_halo(sx + 13, sy - 4, "R", COL_CARDINAL, COL_LABEL_HALO, 1);
    } else {
        d2_ring(SCR_W / 2, SCR_H * 0.42f, 7, 8.5f, 1, RGBA(255, 255, 255, 90));
        d2_rect(SCR_W / 2 - 1, SCR_H * 0.42f - 1, 2, 2, RGBA(255, 255, 255, 90));
    }
}

static void draw_hints(int gear) {
    const char *h;
    char buf[96];
    d2_rect(0, SCR_H - 12, SCR_W, 12, COL_PANEL_DARK);
    if (W.live)
        h = GLYPH_SQUARE " gear  " GLYPH_TRIANGLE " view  SELECT free roam  START menu";
    else if (gear == GEAR_BIKE)
        h = "stick: " GLYPH_ARROW_UP "pedal steer  R sprint  " GLYPH_CROSS " hop  " GLYPH_SQUARE " gear  SELECT live";
    else if (gear == GEAR_GRAPPLE)
        h = "R hold swing  L reel  " GLYPH_CROSS " jump/zip  " GLYPH_SQUARE " gear  SELECT live";
    else
        h = "R sprint  " GLYPH_CROSS " jump  " GLYPH_SQUARE " gear  " GLYPH_TRIANGLE " view  SELECT live";
    snprintf(buf, sizeof(buf), "%s", h);
    d2_text(4, SCR_H - 10, buf, COL_TEXT_LIGHT, 1);
}

/* Landmark beams (3D) – vertical crossed quads, transient vertices. */
static void draw_beams(void) {
    Vertex v[12 * 16];
    int i, nv = 0;
    for (i = 0; i < g_app.nlm && nv + 12 <= (int)(sizeof(v) / sizeof(v[0])); i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, y0, y1 = 0, w = 0.8f, d2;
        uint32_t c, ct;
        if (!l->show3d) continue;
        geo_zone_fwd(&W.zone->geo, l->lat, l->lon, &x, &z);
        d2 = (x - W.px) * (x - W.px) + (z - W.pz) * (z - W.pz);
        if (d2 > W.far_m * W.far_m * 4) continue;
        y0 = ground(x, z);
        y1 = y0 + 70.0f;
        c = WITH_ALPHA(l->color, 170);
        ct = WITH_ALPHA(l->color, 20);
#define V(X, Y, Z, C) v[nv].abgr = C; v[nv].x = X; v[nv].y = Y; v[nv].z = Z; nv++
        V(x - w, y0, z, c); V(x + w, y0, z, c); V(x + w, y1, z, ct);
        V(x - w, y0, z, c); V(x + w, y1, z, ct); V(x - w, y1, z, ct);
        V(x, y0, z - w, c); V(x, y0, z + w, c); V(x, y1, z + w, ct);
        V(x, y0, z - w, c); V(x, y1, z + w, ct); V(x, y1, z - w, ct);
#undef V
    }
    if (nv) {
        r_blend(1);
        r_draw_tris(v, nv, 0);
        r_blend(0);
    }
}

static void draw_labels(void) {
    int i;
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, sx, sy, dep, d;
        char dist[24];
        if (!l->show3d) continue;
        geo_zone_fwd(&W.zone->geo, l->lat, l->lon, &x, &z);
        d = sqrtf((x - W.px) * (x - W.px) + (z - W.pz) * (z - W.pz));
        if (d > 1500) continue;
        if (!mat_project(W.clip, x, ground(x, z) + (d < 60 ? 8.0f : 25.0f), z, &sx, &sy, &dep)) continue;
        if (sx < -60 || sx > SCR_W + 60 || sy < 16 || sy > SCR_H - 20) continue;
        app_format_dist(d, dist, sizeof(dist));
        d2_circle(sx, sy, 4, l->color);
        d2_circle(sx, sy, 2, RGB(255, 255, 255));
        d2_text_halo(sx - d2_text_width(l->name, 1) * 0.5f, sy - 14, l->name, COL_TEXT, COL_LABEL_HALO, 1);
        d2_text_halo(sx - d2_text_width(dist, 1) * 0.5f, sy + 7, dist, COL_CARDINAL, COL_LABEL_HALO, 1);
    }
}

void world_draw(void) {
    uint32_t sky = W.zone ? W.zone->fog : RGB(150, 200, 240);
    char label[96];
    int gear = W.live ? GEAR_WALK : W.P.gear;
    plat_frame_begin(sky);
    if (W.zone) {
        W.far_m = wr_far_m(W.zone);   /* adaptive view distance (wrender.c) */
        setup_camera();
        draw_sky();
        r_set_projection(W.proj);
        r_set_view(W.view);
        r_set_model(NULL);
        r_depth(1);
        r_blend(0);
        r_cull(0);
        r_fog(0, 0, 0, 0);
        draw_hills();
        r_fog(1, wr_fog_start(W.zone), wr_fog_end(W.zone), W.zone->fog);
        wr_draw(&W.cc, W.eye, W.planes, plat_frame_index());
        if (!W.first) draw_avatar();
        draw_rope();
        draw_beams();
        r_fog(0, 0, 0, 0);
    }

    d2_begin();
    if (W.zone) draw_labels();
    {
        char place[64];
        if (W.zone) app_place_name(place, sizeof(place), (int)(W.zone - g_app.zones), W.zone->region);
        else snprintf(place, sizeof(place), "Campus");
        snprintf(label, sizeof(label), "%s  %s", place, W.live ? "LIVE" : "FREE ROAM");
    }
    if (d2_text_width(label, 1) > SCR_W - 30 - d2_text_width(gps_status(), 1))   /* too long: zone name only */
        snprintf(label, sizeof(label), "%s  %s", W.zone ? W.zone->name : "Campus", W.live ? "LIVE" : "FREE");
    hud_status_bar(label);
    hud_compass(SCR_W - 22, 42, 13, W.cam_yaw);
    if (W.zone) draw_reticle();
    if (W.live && !g_app.fix.valid) hud_prompt("Waiting for GPS fix...  SELECT: free roam", COL_WARN);
    else if (W.leaving) hud_prompt("Leaving campus - START for map", COL_CARDINAL);
    if (W.msg[0]) {
        char l1[60];
        int two = strlen(W.msg) > 58;
        snprintf(l1, sizeof(l1), "%.58s", W.msg);
        d2_rect(0, 18, SCR_W, two ? 37 : 26, RGBA(160, 30, 30, 220));
        d2_text(6, 22, "3D data problem (drawing what exists):", COL_TEXT_LIGHT, 1);
        d2_text(6, 33, l1, COL_TEXT_LIGHT, 1);
        if (two) d2_text(6, 44, W.msg + 58, COL_TEXT_LIGHT, 1);
    } else if (W.have_chunks && W.cc.loads == 0) {
        hud_prompt("No 3D chunks near this spot", COL_WARN);
    }
    if (W.zone) draw_gear_badge(gear);
    draw_hints(gear);
    menu_draw(&W.menu);
    hud_overlays();
    d2_flush();
}
