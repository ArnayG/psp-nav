/* 3D campus mode: streamed zone chunks, avatar, live-sync / free roam with gear (walk, bike, grapple),
 * landmarks, HUD.
 *
 * Controls (documented in docs/APP.md):
 *   stick            free roam: walk relative to the camera / bike: up pedal, down brake+reverse, x steer /
 *                    grapple: run on the ground, pump and steer while swinging
 *   SQUARE           gear: Walk -> Bike -> Grapple (Bike and Grapple switch to free roam)
 *   CROSS            jump (walk, grapple; small hop on the bike); grapple, while on the line: zip to the anchor
 *   R                walk: sprint / bike: sprint pedal / grapple: hold to fire and swing, release to fly
 *   L                grapple: reel the line in; walk/bike: L + stick orbits the camera
 *   d-pad L/R        orbit camera yaw;  d-pad U/D  tilt the view up / down (clamped)
 *   SELECT           toggle LIVE (follow GPS) / FREE ROAM; going back to LIVE re-syncs and resets the gear to Walk
 *                    (a jump of more than 50 m is the labelled "Return to my real location" transition)
 *   TRIANGLE         third person <-> first person
 *   START            menu: Open map / Return to my real location / Travel / Display / GPS / Controls / Audio / Quit
 *   TRIANGLE (near a parked car)  get in / get out.  Driving: stick steers, CROSS (or R) throttle,
 *                    SQUARE (or L) brake, then reverse once stopped, CIRCLE handbrake (drive.c)
 *
 * Physics (phys.c) runs at a fixed 1/60 s step with sub-steps for slow frames, so the PSP and desktop
 * behave the same. Only colliders of loaded chunks near the player are looked at; the grapple anchor
 * search runs at 10 Hz.
 *
 * Coordinates: zone metres, +x east, +z south, y up; yaw 0 = north (-z), clockwise (compass). */
#include "world.h"
#include "daylight.h"
#include "chunks.h"
#include "wrender.h"
#include "avatar.h"
#include "avatar_preview.h"
#include "grade.h"
#include "phys.h"
#include "ring_query.h"
#include "chase_camera.h"
#include "camera_geometry.h"
#include "drive.h"
#include "hoopgame.h"
#include "ambient.h"
#include "nightlights.h"
#include "water.h"
#include "skyline.h"
#include "fclip.h"
#include "beam.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../core/mat.h"
#include "../core/presence.h"
#include "../ui/ui.h"
#include "../ui/minimap.h"
#include "../ui/settings.h"
#include "../ui/landmark_popup.h"
#include "../ui/appearance.h"
#include "../ui/credits.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

#define DEG2RAD 0.01745329252f
#define BUDGET (10u * 1024 * 1024)
#define BATCH 65535                /* GE max vertices per draw (divisible by 3) */
#define AV_RADIUS PHYS_RADIUS      /* > near plane so first person never clips into walls */
#define EYE_H 1.65f
#define ZNEAR 0.5f
#define CAM_CLEAR 0.7f             /* corridor half-width kept for the camera boom in the ring query */
#define ANCHOR_MIN 2.5f            /* grapple ignores colliders smaller than this (cars, bins, mailboxes) */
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
    float board_sit;            /* getting in / out of a car: AV_SIT phase (drive.c boarding) */
    float board_feet[3];        /* where the get-out sequence leaves the avatar standing */
    float crank;                /* bike pedal angle */
    int live;                   /* 1 = live-sync to GPS, 0 = free roam */
    int first;                  /* first-person camera */
    float cam_yaw, cam_pitch, cam_dist;   /* cam_pitch: degrees below the horizon (+ = looking down) */
    float cam_at[3], cam_fov, cam_extra;  /* smoothed look-at point, FOV and distance kick */
    int cam_init;
    ChaseCamera chase;
    float cam_near_pad;
    double last_orbit;          /* time of last manual orbit; the camera re-follows after a while */
    float eye[3], at[3];
    float view[16], proj[16], clip[16], planes[6][4];
    float far_m;
    int drawn_chunks, drawn_verts;
    OptMenu menu;               /* START: Open map / Return to my real location / Travel / settings sections / Quit */
    int leaving;                /* GPS fix outside the zone while live */
    /* free-roam physics */
    Player P;
    float acc;                  /* fixed-step accumulator */
    const PRing *rings[RING_QUERY_MAX];
    int nrings;
    /* grapple aim */
    int have_target;
    float target[3];
    double next_aim;
    float rope_shot;            /* 0..1 line extension animation after firing */
    SfxHandle rope_creak;
    float step_distance;
    int near_car;               /* parked car in "get in" range, -1 if none */
    int near_hoop;              /* basketball hoop in "shoot hoops" range, -1 if none (hoopgame.c) */
    AvatarPreview preview;      /* START > Appearance: dedicated camera facing the avatar (avatar_preview.h) */
    int have_water;             /* water.bin loaded: swimming, wading (water.h) */
    double water_toast_at;      /* last "Can't bike in deep water" toast */
    int badge_logged;           /* PRES_* + 1 last logged ("view: badge ..."), 0 = none yet */
} W;

static const char *GEAR_NAME[GEAR_COUNT] = {"Walk", "Bike", "Grapple"};

static float wrap360(float a) { a = fmodf(a, 360.0f); return a < 0 ? a + 360.0f : a; }
static float angdiff(float to, float from) { return fmodf(to - from + 540.0f, 360.0f) - 180.0f; }
/* Standing height: the drawn terrain mesh (not a bilinear sample of the finer heightfield) plus the
 * ground paint lift, so feet and tyres sit on the visible road/lawn surface instead of 15 cm under it. */
static float ground(float x, float z) {
    float cell, mesh;
    if (!W.have_hf) return 0.0f;
    cell = W.hf.h.cell;
    mesh = W.zone && W.zone->terrain_mesh_m > 0 ? W.zone->terrain_mesh_m : 2 * cell;
    return phys_mesh_height(W.hf.dm, (int)W.hf.h.nx, (int)W.hf.h.nz, W.hf.h.x0, W.hf.h.z0, cell,
                            (int)(mesh / cell + 0.5f), x, z) + (W.zone ? W.zone->paint_lift_m : 0.15f);
}
static float ground_cb(void *u, float x, float z) { (void)u; return ground(x, z); }
static float ground_nl(float x, float z) { return ground(x, z); }
static void gps_target(float *x, float *z) { geo_zone_fwd(&W.zone->geo, g_app.fix.lat, g_app.fix.lon, x, z); }

static void stop_motion_sounds(void) {
    snd_stop(W.rope_creak);
    W.rope_creak = SFX_INVALID_HANDLE;
    drive_stop_sound();
    W.step_distance = 0;
}

static void footstep_distance(float dx, float dz, float x, float z, int on_roof) {
    const float stride = 0.85f;
    W.step_distance += sqrtf(dx * dx + dz * dz);
    while (W.step_distance >= stride) {
        int paved = on_roof || (W.have_chunks && cc_is_paved(&W.cc, x, z));
        if (W.P.swim == SWIM_WADE) {   /* wading (free roam or a live fix in the shallows): a soft slosh instead of a step */
            snd_play(SFX_SWIM_STROKE, 0.16f, 0.0f, 0.0f);
            W.step_distance -= stride;
            continue;
        }
        snd_play(SFX_FOOTSTEP, 0.3f,   /* quiet: full-volume steps were grating (user request) */ 0.0f, paved ? SFX_SURFACE_CONCRETE : SFX_SURFACE_GRASS);
        W.step_distance -= stride;
    }
}

static int roof_cb(void *u, float x, float z, float max_y, PRoofHit *hit) {
    (void)u;
    return W.have_chunks && cc_roof_sample(&W.cc, x, z, max_y, hit);
}

static PEnv env(void) {
    PEnv e;
    memset(&e, 0, sizeof(e));   /* optional callbacks (water, ...) stay NULL until wired */
    e.ground = ground_cb;
    e.u = NULL;
    e.rings = W.rings;
    e.nrings = W.nrings;
    e.roof = roof_cb;
    e.water = W.have_water ? wt_query_cb : NULL;
    return e;
}

/* Colliders of the loaded chunks around (x,z) whose bbox is within r. */
static void gather_rings(float x, float z, float r) {
    int dx, dz, i, cs = W.zone ? W.zone->chunk_size : 128, span = (int)(r / cs) + 1;
    int ccx = (int)floorf(x / cs), ccz = (int)floorf(z / cs);
    static RingQuery query;
    const PRing *parked[DRIVE_MAX];
    int nparked = drive_add_rings(parked, 0, DRIVE_MAX, x, z, r);
    ring_query_begin(&query, x, z, r);
    if (r == RING_R) {
        const Vehicle *v = drive_car(drive_driving());
        float vx = v ? v->vx : W.P.vel[0], vz = v ? v->vz : W.P.vel[2];
        ring_query_focus(&query, x + 0.2f * vx, z + 0.2f * vz, v ? 3.0f : AV_RADIUS, -INFINITY);
        if (v || !W.first || W.preview.active) {
            float yaw = W.cam_yaw * DEG2RAD, d = fmaxf(W.cam_dist + W.cam_extra, 1.2f);
            ring_query_focus(&query, x - sinf(yaw) * d, z + cosf(yaw) * d, CAM_CLEAR, -INFINITY);   /* the chase camera sweeps small props too */
        }
    }
    if (W.have_chunks) {
        for (dz = -span; dz <= span; dz++)
            for (dx = -span; dx <= span; dx++) {
                WChunk *w = cc_get(&W.cc, ccx + dx, ccz + dz);
                if (!w) continue;
                for (i = 0; i < w->ncols; i++) ring_query_add(&query, &w->cols[i]);
            }
    }
    for (i = 0; i < nparked; i++) ring_query_add(&query, parked[i]);
    W.nrings = ring_query_result(&query, W.rings);
}

static void resync(int snap) {
    float tx, tz;
    stop_motion_sounds();
    if (!g_app.fix.valid) { app_toast("No GPS fix yet"); return; }
    gps_target(&tx, &tz);
    if (snap || (tx - W.px) * (tx - W.px) + (tz - W.pz) * (tz - W.pz) > 50.0f * 50.0f) {
        W.px = tx;
        W.pz = tz;
        W.py = ground(tx, tz);
        W.cam_init = 0;
        gather_rings(W.px, W.pz, RING_R);
    }
    if (g_app.fix.have_heading) { W.yaw = g_app.fix.heading_deg; W.cam_yaw = W.yaw; }
    W.last_orbit = -100;
}

/* START menu: campus actions around the shared settings sections (src/ui/settings.c, as on the map). */
enum { WM_TO_MAP, WM_RESYNC, WM_TRAVEL, WM_CREDITS, WM_QUIT };
static void menu_labels(void) {
    double lat = g_app.cfg.fixed_lat, lon = g_app.cfg.fixed_lon;
    if (W.zone) geo_zone_inv(&W.zone->geo, W.px, W.pz, &lat, &lon);   /* Auto time of day: here */
    opt_clear(&W.menu);
    opt_action(&W.menu, WM_TO_MAP, "Open map");
    opt_action(&W.menu, WM_RESYNC, "Return to my real location");
    opt_action(&W.menu, WM_TRAVEL, "Travel...");
    settings_add(&W.menu, lat, lon, W.first);
    opt_action(&W.menu, WM_CREDITS, "About / Credits...");   /* in the separator's place: 16 rows */
    opt_action(&W.menu, WM_QUIT, "Quit");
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
    stop_motion_sounds();
    escape_buildings();
    W.py = ground(W.px, W.pz);
    phys_reset(&W.P, W.px, W.py, W.pz, W.yaw);
    W.acc = 0;
}

/* Live GPS sync only makes sense where you physically are: the fix must be inside this zone. */
static int live_ok(void) {
    if (g_app.fix.valid && W.zone && app_real_zone() != W.zi) {
        char msg[128];
        int rz = app_real_zone();
        snprintf(msg, sizeof(msg), "You're %s%s, not here. START > Return to my real location",
                 rz >= 0 ? "in " : "", rz >= 0 ? g_app.zones[rz].name : "away from this campus");
        app_toast(msg);
        return 0;
    }
    return 1;
}

static void apply_gear(int gear);

/* Metres from the avatar to the GPS fix in this zone (-1 without a fix). */
static float real_dist(void) {
    float tx, tz;
    if (!g_app.fix.valid || !W.zone) return -1;
    gps_target(&tx, &tz);
    return sqrtf((tx - W.px) * (tx - W.px) + (tz - W.pz) * (tz - W.pz));
}

int world_zone(void) { return W.active && W.zone ? W.zi : -1; }
int world_live(void) { return W.active && W.live; }

void world_save_spot(ViewSpot *s) {
    memset(s, 0, sizeof(*s));
    if (!W.active || !W.zone) return;
    s->have = 1;
    s->zone = W.zi;
    s->live = W.live;
    s->gear = W.P.gear;
    s->first = W.first;
    s->x = W.px; s->y = W.py; s->z = W.pz;
    s->yaw = W.yaw;
    s->cam_yaw = W.cam_yaw;
    geo_zone_inv(&W.zone->geo, W.px, W.pz, &s->lat, &s->lon);
    plat_log("view: left zone %s at %.1f,%.1f yaw %.0f (%s)", W.zone->id, W.px, W.pz, W.yaw, W.live ? "live" : "free");
}

void world_restore_spot(const ViewSpot *s, int live) {
    float sp[3];
    if (!s || !s->have) return;
    if (live) { world_enter(s->zone, NULL); return; }   /* you left it following the GPS: follow it again */
    sp[0] = s->x; sp[1] = s->z; sp[2] = s->yaw;
    world_enter_ex(s->zone, sp, WORLD_FREE);
    if (!W.zone) return;
    /* exactly where you were: undo the building escape (a roof is inside a footprint) and keep the height */
    W.px = s->x; W.pz = s->z; W.yaw = s->yaw;
    if (s->y > ground(s->x, s->z) + 0.3f) W.py = s->y;
    phys_reset(&W.P, W.px, W.py, W.pz, W.yaw);
    gather_rings(W.px, W.pz, RING_R);
    W.cam_yaw = s->cam_yaw;
    W.first = s->first;
    W.cam_init = 0;
    if (s->gear != GEAR_WALK) phys_set_gear(&W.P, s->gear);
    plat_log("view: back in zone %s at %.1f,%.1f yaw %.0f (free)", W.zone->id, W.px, W.pz, W.yaw);
}

static int inside_building(float x, float z);
static int deep_water(float x, float z) {
    PWater w;
    return W.have_water && wt_query(x, z, &w) && w.depth >= SWIM_DEPTH;
}

/* A teleport landed in deep water (escape_buildings already left any building): walk out on a spiral to
 * the nearest dry, open point. Returns the distance moved (0 = it was fine). */
static float escape_water(void) {
    float r, a;
    if (!deep_water(W.px, W.pz)) return 0;
    for (r = 3; r <= 200; r += 3)
        for (a = 0; a < 6.2831853f; a += 0.6f / (r * 0.2f + 1)) {
            float x = W.px + cosf(a) * r, z = W.pz + sinf(a) * r;
            if (!deep_water(x, z) && !inside_building(x, z)) {
                W.px = x; W.pz = z; W.py = ground(x, z);
                gather_rings(W.px, W.pz, RING_R);
                return r;
            }
        }
    gather_rings(W.px, W.pz, RING_R);
    return 0;   /* no shore in reach: you swim */
}

float world_teleport(int zi, double lat, double lon, float yaw) {
    float sp[3], moved, dx, dz;
    const char *why = "";
    if (zi < 0 || zi >= g_app.nzones) return -1;
    geo_zone_fwd(&g_app.zones[zi].geo, lat, lon, &sp[0], &sp[1]);
    sp[2] = yaw;
    world_enter_ex(zi, sp, WORLD_FREE);   /* free roam at the point; escape_buildings walks out of a footprint */
    if (!W.zone) return -1;
    dx = W.px - sp[0]; dz = W.pz - sp[1];
    if (dx * dx + dz * dz > 0.25f) why = " out of a building";
    moved = escape_water();
    if (moved > 0) why = " out of deep water";
    if (moved > 0) start_free_roam();
    dx = W.px - sp[0]; dz = W.pz - sp[1];
    moved = sqrtf(dx * dx + dz * dz);
    W.cam_yaw = W.yaw;
    W.cam_init = 0;
    plat_log("view: teleport target %.1f,%.1f landed %.1f,%.1f,%.1f in zone %s (nudged %.1f m%s)", sp[0], sp[1], W.px, W.py,
             W.pz, W.zone->id, moved, why);
    if (moved > 1.0f) {
        char msg[80];
        snprintf(msg, sizeof(msg), "Moved %.0f m%s to stand", moved, why);
        app_toast(msg);
    }
    return moved;
}

void world_go_live(void) {
    if (!W.active || !W.zone) return;
    if (drive_driving() >= 0) { app_toast("Get out of the car first (" GLYPH_TRIANGLE ")"); return; }
    if (!g_app.fix.valid) { app_toast("No GPS fix yet"); return; }
    W.live = 1;
    W.leaving = 0;
    apply_gear(GEAR_WALK);
    resync(1);
    {
        float tx, tz;
        gps_target(&tx, &tz);
        plat_log("view: live at %.1f,%.1f (GPS fix %.1f,%.1f) in zone %s", W.px, W.pz, tx, tz, W.zone->id);
    }
}

void world_enter(int zi, const float *spawn) { world_enter_ex(zi, spawn, 0); }

void world_enter_ex(int zi, const float *spawn, int flags) {
    char err[128], rel[256];
    int in_zone;
    world_leave();
    memset(&W, 0, sizeof(W));
    avatar_anim_reset(avatar_player());   /* fresh pose every visit (no carried-over cheer); the outfit stays */
    ui_set_zone(zi);   /* HUD accent: this zone's region / school colour */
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
    landmark_popup_zone(zi);   /* proximity popups + cached landmark positions for the 3D labels */
    wr_daylight_sync(W.zone, plat_frame_index());
    W.far_m = wr_far_m(W.zone);
    snprintf(rel, sizeof(rel), "%s%s", W.zone->dir, W.zone->height);
    if (hf_load(&W.hf, app_path(rel), err, sizeof(err)) == 0) W.have_hf = 1;
    else add_msg(rel, err);
    snprintf(rel, sizeof(rel), "%s%s", W.zone->dir, W.zone->pak);
    grade_select(W.zone->id, W.zone->style, W.zone->category);   /* before any chunk decodes */
    if (cc_open(&W.cc, app_path(rel), W.zone->chunk_size, W.zone->chunk_range, BUDGET, err, sizeof(err)) == 0)
        W.have_chunks = 1;
    else add_msg(rel, err);
    {   /* night lights: pools, lamp glows and the city glow azimuth (optional file) */
        float az, k;
        snprintf(rel, sizeof(rel), "%slights.bin", W.zone->dir);
        nl_load(app_path(rel));
        nl_city_glow(&az, &k);
        wr_sky_city_glow(az, k);
    }
    {   /* swimmable water: pools, ponds, lakes, rivers (optional file, tools/zone_water.py) */
        int64_t utc = plat_utc_time();
        snprintf(rel, sizeof(rel), "%swater.bin", W.zone->dir);
        W.have_water = wt_load(app_path(rel)) == 0;
        wt_set_ground(ground_nl);   /* water never sits under the chunk's painted water */
        wt_set_month(utc > 0 ? wt_month_from_utc(utc) : 0);   /* seasonal water (Lake Lagunita) */
    }
    snprintf(rel, sizeof(rel), "%sskyline.bin", W.zone->dir);   /* hero skyline past the fog (optional file) */
    sk_load(app_path(rel));
    W.near_car = -1;
    {   /* the zone's drivable cars, parked at their placements (a fresh session every visit) */
        PEnv e = env();
        e.nrings = 0;
        drive_begin(W.zone->vehicles, W.zone->nvehicles, app_path, &e);
    }
    {   /* the zone's basketball hoops (zone.json "hoops") for the hoops minigame */
        char zj[200];
        snprintf(zj, sizeof(zj), "%szone.json", W.zone->dir);
        hg_begin(app_path(zj), W.zone->paint_lift_m);
        W.near_hoop = -1;
        credits_load(app_path(zj));   /* data sources: arrival toast + About / Credits */
    }
    am_begin(W.zone, W.have_chunks ? &W.cc : NULL, ground);   /* ambient life: people, birds, flags */

    /* spawn: explicit > GPS fix inside this zone > zone default_spawn */
    in_zone = g_app.fix.valid && app_zone_at(g_app.fix.lat, g_app.fix.lon) == zi && !(flags & WORLD_FREE);
    if (spawn) {
        W.px = spawn[0]; W.pz = spawn[1]; W.yaw = spawn[2];
    } else if (in_zone) {
        gps_target(&W.px, &W.pz);
        W.yaw = g_app.fix.have_heading ? g_app.fix.heading_deg : W.zone->spawn[2];   /* no heading: the zone's arrival view */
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
            for (k = 0; k < W.cc.slot[i].ncols; k++) { n++; known += W.cc.slot[i].cols[k].has_top != 0; }
        plat_log("campus: zone %s spawn %.1f,%.1f yaw %.0f (%s), %d chunks %.1f MB, roofs known %d/%d", W.zone->id, W.px,
                 W.pz, W.yaw, W.live ? "live" : "free", W.cc.loads, W.cc.bytes / 1048576.0, known, n);
    }
    menu_labels();
    credits_arrive();
}

void world_leave(void) {
    if (!W.active) return;
    ui_set_zone(-1);
    landmark_popup_zone(-1);
    stop_motion_sounds();
    avp_clear(&W.preview);
    avatar_anim_reset(avatar_player());
    drive_end();
    hg_end();
    am_end();
    nl_free();
    wt_free();
    sk_free();
    wt_set_ground(NULL);
    W.have_water = 0;
    minimap_release();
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
/* An anchor must be in the open: not buried in a taller neighbouring block (a roof corner tucked against
 * a higher wing), and the line from the hand must not pass through a building on the way (rings near
 * the player, sampled every metre). */
static int anchor_clear(float x, float y, float z) {
    PEnv e = env();
    float hx = W.P.pos[0], hy = W.P.pos[1] + 1.8f, hz = W.P.pos[2];
    float dx = x - hx, dy = y - hy, dz = z - hz, L = sqrtf(dx * dx + dy * dy + dz * dz);
    int i, n;
    for (i = 0; i < W.nrings; i++) {
        const PRing *r = W.rings[i];
        if (r->has_top && r->top <= y + 0.3f) continue;
        if (x < r->x0 - 0.3f || x > r->x1 + 0.3f || z < r->z0 - 0.3f || z > r->z1 + 0.3f) continue;
        if (phys_in_ring(r, x, z) || phys_ring_dist(r, x, z) < 0.3f) return 0;
    }
    n = (int)(L - 1.0f);                 /* stop a metre short: the anchor itself sits on a ring edge */
    if (n > 80) n = 80;
    for (i = 1; i <= n; i++) {
        float t = (float)i / (L > 1e-3f ? L : 1.0f);
        if (phys_solid_big(&e, hx + dx * t, hy + dy * t, hz + dz * t, ANCHOR_MIN)) return 0;
    }
    return 1;
}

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
    if (sc < *best && anchor_clear(x, y, z)) { *best = sc; *bx = x; *by = y; *bz = z; }
}

static float anchor_height(const PRing *ring, float x, float z) {
    PRoofHit hit = {ring->top - PHYS_STEP, 0, 0};
    if (ring->has_top == RING_TOP_FACETS && cc_roof_sample(&W.cc, x, z, INFINITY, &hit)) return hit.y;
    return ring->top;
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
                if (g->x1 - g->x0 < ANCHOR_MIN && g->z1 - g->z0 < ANCHOR_MIN) continue;   /* cars, bins, posts */
                if (g->x1 < W.P.pos[0] - 75 || g->x0 > W.P.pos[0] + 75 || g->z1 < W.P.pos[2] - 75 || g->z0 > W.P.pos[2] + 75) continue;
                for (k = 0; k < g->n; k++) {
                    int j = k + 1 == g->n ? 0 : k + 1;
                    float ax = g->xz[2 * k], az = g->xz[2 * k + 1], ex = g->xz[2 * j] - ax, ez = g->xz[2 * j + 1] - az;
                    consider(ax, anchor_height(g, ax, az), az, 0, &best, &bx, &by, &bz);   /* corner */
                    if (ex * ex + ez * ez > 8.0f * 8.0f) {
                        float x = ax + ex * 0.5f, z = az + ez * 0.5f;
                        consider(x, anchor_height(g, x, z), z, 2.0f, &best, &bx, &by, &bz); /* long edge */
                    }
                }
            }
            for (i = 0; i < w->nanchors; i++)
                consider(w->anchors[i].x, w->anchors[i].y, w->anchors[i].z, w->anchors[i].kind == ANCHOR_TREE ? 12.0f : -4.0f,
                         &best, &bx, &by, &bz);
        }
    W.have_target = best < 1e29f;
    if (W.have_target) { W.target[0] = bx; W.target[1] = by; W.target[2] = bz; }
}

static void apply_gear(int gear) {
    if (gear != W.P.gear) {
        stop_motion_sounds();
        snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
        if (gear == GEAR_BIKE) snd_play(SFX_BIKE_BELL, 1.0f, 0.0f, 0.0f);
    }
    phys_set_gear(&W.P, gear);
}

static void set_gear(int gear) {
    char msg[64];
    if (gear != GEAR_WALK && W.live) {           /* GPS can't ride a bike: switch to free roam */
        W.live = 0;
        W.leaving = 0;
        start_free_roam();
    }
    apply_gear(gear);
    W.have_target = 0;
    W.next_aim = 0;
    snprintf(msg, sizeof(msg), "%s%s", GEAR_NAME[gear], gear == GEAR_WALK ? "" : " - free roam");
    app_toast(msg);
}

/* ---- water (water.h, phys.c): splashes, strokes, the bike stopping at deep water ---- */
static void water_events(int gear, int quiet) {
    if (W.P.splash == 1) {   /* into deep water */
        snd_play(SFX_SPLASH, 0.5f, 0.0f, fminf(1.0f, fabsf(W.P.vel[1]) / 8.0f));
        if (gear == GEAR_BIKE && W.P.gear != GEAR_BIKE) app_toast("Can't bike in deep water - swimming");
        else app_toast("Swimming - " GLYPH_CROSS " dive / climb out");
        plat_log("water: swimming at %.1f,%.1f (surface %.2f, depth %.1f)", W.P.pos[0], W.P.pos[2], W.P.water_y, W.P.water_depth);
    } else if (W.P.splash == 2) {
        snd_play(SFX_SPLASH, 0.3f, 0.0f, 0.15f);
        plat_log("water: out at %.1f,%.1f,%.1f", W.P.pos[0], W.P.pos[1], W.P.pos[2]);
    } else if (W.P.splash == 3) {
        snd_play(SFX_SPLASH, 0.35f, 0.0f, 0.4f);
    }
    if (W.P.stroke && !quiet) snd_play(SFX_SWIM_STROKE, 0.2f, 0.0f, 0.0f);
    if (W.P.water_block && g_app.now - W.water_toast_at > 2.5) {
        app_toast("Can't bike in deep water");
        W.water_toast_at = g_app.now;
    }
}

/* The driven car's nose reached deep water: it stops there and the driver swims out ahead of it. */
static int car_into_water(const Vehicle *v) {
    PEnv e = env();
    const ModelHeader *h = &v->model->h;
    PWater w2;
    float out[3];
    if (!W.have_water || !phys_car_water(&e, v->pose.pos[0], v->pose.pos[2], v->pose.yaw_deg,
                        (h->wheels[MODEL_FL].pos[2] >= h->wheels[MODEL_RL].pos[2] ? h->bmax[2] : h->bmin[2]) * 0.92f, out, &w2))
        return 0;
    drive_water_stop();
    W.px = out[0]; W.pz = out[2]; W.py = out[1];
    phys_reset(&W.P, W.px, W.py, W.pz, v->pose.yaw_deg);
    W.P.swim = SWIM_SWIM;
    W.P.water_y = w2.surface;
    W.P.water_depth = w2.depth;
    W.yaw = v->pose.yaw_deg;
    W.acc = 0;
    W.cam_init = 0;
    gather_rings(W.px, W.pz, RING_R);
    snd_play(SFX_SPLASH, 0.55f, 0.0f, 0.8f);
    app_toast("The car stopped at the water - swimming");
    plat_log("drive: into deep water at %.1f,%.1f: car stopped, swimming", out[0], out[2]);
    return 1;
}

/* ---- driving (drive.c): get in / out, and the per-frame update while driving ---- */
static void get_in(void) {
    float feet[3] = {W.px, W.py, W.pz};
    if (W.P.gear != GEAR_WALK) phys_set_gear(&W.P, GEAR_WALK);
    stop_motion_sounds();
    if (W.live) {                       /* you can't drive at your real GPS position */
        W.live = 0;
        W.leaving = 0;
        app_toast("Driving - free roam");
    }
    if (drive_board_in(W.near_car, feet) == 0)   /* walk to the door, open it, sit in (board_frame) */
        plat_log("drive: getting in car %d", W.near_car);
    W.near_car = -1;
    W.have_target = 0;
}

static void board_place(float fdt) {
    BoardPose bp;
    if (!drive_board_pose(&bp)) return;
    W.px = bp.feet[0]; W.py = bp.feet[1]; W.pz = bp.feet[2];
    W.yaw = wrap360(bp.yaw);
    W.board_sit = bp.sit;
    W.speed = bp.walk;
    if (bp.walk > 0) W.walk_phase += fdt * (3.0f + bp.walk * 2.2f);
    W.P.pos[0] = W.px; W.P.pos[1] = W.py; W.P.pos[2] = W.pz;
    W.P.vel[0] = W.P.vel[1] = W.P.vel[2] = 0;
    W.P.on_ground = 1;
}

/* The get-in / get-out sequence holds the controls (drive.c boarding): the avatar follows the scripted
 * placement, the camera keeps its usual smoothing (no cut), triangle skips to the end. */
static int board_frame(const Input *in, float fdt, int overlay_open) {
    int kind = drive_board_kind();
    if (overlay_open) return WORLD_NONE;
    if (drive_board_update(fdt, (in->pressed & BTN_TRIANGLE) != 0) == BOARD_NONE) {
        if (kind == BOARD_IN && drive_driving() >= 0) {
            gather_rings(W.px, W.pz, RING_R);  /* drop the car's parked collider before the chase cast */
            W.last_orbit = -100;               /* the camera swings in behind the car */
            plat_log("drive: got in car %d", drive_driving());
        } else if (kind == BOARD_OUT) {
            board_place(0);   /* the final standing pose (also after a skip) */
            phys_reset(&W.P, W.board_feet[0], W.board_feet[1], W.board_feet[2], W.yaw);
            W.px = W.board_feet[0]; W.py = W.board_feet[1]; W.pz = W.board_feet[2];
            W.acc = 0;
            gather_rings(W.px, W.pz, RING_R);
            plat_log("drive: got out at %.1f,%.1f,%.1f", W.px, W.py, W.pz);
        }
        W.board_sit = 0;
        return WORLD_NONE;
    }
    board_place(fdt);
    gather_rings(W.px, W.pz, RING_R);   /* the boarded car is left out (the camera may pass over it) */
    if (W.have_chunks) wr_update(&W.cc, W.zone, W.px, W.pz, plat_frame_index());
    return WORLD_NONE;
}

/* ---- hoops minigame (hoopgame.c): start, and the per-frame update while playing ---- */
static void start_hoops(void) {
    if (W.P.gear != GEAR_WALK) phys_set_gear(&W.P, GEAR_WALK);
    stop_motion_sounds();
    if (W.live) {                       /* the shooter moves around the court: free roam */
        W.live = 0;
        W.leaving = 0;
        app_toast("Hoops - free roam");
    }
    hg_start(W.near_hoop, W.px, W.pz);
    W.near_hoop = -1;
    W.near_car = -1;
    W.have_target = 0;
}

static int hoops_frame(const Input *in, float fdt, int overlay_open) {
    float feet[3], yaw;
    int left;
    if (overlay_open) return WORLD_NONE;
    left = hg_update(in, fdt, feet, &yaw);
    W.px = feet[0]; W.pz = feet[2];
    W.py = ground(W.px, W.pz);
    W.yaw = wrap360(yaw);
    W.speed = 0;
    if (left) {
        phys_reset(&W.P, W.px, W.py, W.pz, W.yaw);
        W.acc = 0;
        W.cam_yaw = W.yaw;
        W.last_orbit = -100;
        gather_rings(W.px, W.pz, RING_R);
    } else {
        W.P.pos[0] = W.px; W.P.pos[1] = W.py; W.P.pos[2] = W.pz;
        W.P.vel[0] = W.P.vel[1] = W.P.vel[2] = 0;
    }
    if (W.have_chunks) wr_update(&W.cc, W.zone, W.px, W.pz, plat_frame_index());
    return WORLD_NONE;
}

static void orbit_camera(float yaw, float pitch, float dt, int first) {
    float min_pitch = first ? -60.0f : -10.0f;
    if (yaw != 0 || pitch != 0) {
        W.cam_yaw = wrap360(W.cam_yaw + yaw * 90.0f * dt);
        W.cam_pitch += pitch * 45.0f * dt;
        W.last_orbit = g_app.now;
    }
    W.cam_pitch = fminf(60.0f, fmaxf(min_pitch, W.cam_pitch));
}

static int drive_frame(const Input *in, float fdt, int overlay_open) {
    const Vehicle *v = drive_car(drive_driving());
    Input controls = *in;
    PEnv e;
    if (in->pressed & BTN_TRIANGLE) {
        float feet[3];
        int r;
        gather_rings(v->pose.pos[0], v->pose.pos[2], 12.0f);
        e = env();
        r = drive_board_out(&e, feet);   /* the car parks; the door opens and the avatar rises out */
        if (r == 0) {
            memcpy(W.board_feet, feet, sizeof(W.board_feet));
            W.speed = 0;
            board_place(0);
            gather_rings(W.px, W.pz, RING_R);
            return WORLD_NONE;
        }
        app_toast(r == -1 ? "Slow down to get out" : "No room to get out here");
    }
    if (in->pressed & BTN_SELECT) app_toast("Get out of the car first (" GLYPH_TRIANGLE ")");
    if (!overlay_open && (in->held & BTN_L) && (in->ax != 0 || in->ay != 0)) {
        orbit_camera(in->ax, in->ay, fdt, 0);  /* d-pad steering remains available in the car */
        controls.ax = controls.ay = 0;
        controls.held &= ~BTN_L;
    }
    gather_rings(v->pose.pos[0], v->pose.pos[2], RING_R);     /* leaves the driven car out */
    e = env();
    drive_update(&controls, fdt, &e, overlay_open);
    if (car_into_water(v)) return WORLD_NONE;
    W.px = v->pose.pos[0]; W.py = v->pose.pos[1]; W.pz = v->pose.pos[2];
    W.yaw = v->pose.yaw_deg;
    W.P.pos[0] = W.px; W.P.pos[1] = W.py; W.P.pos[2] = W.pz;
    W.P.vel[0] = v->vx; W.P.vel[1] = 0; W.P.vel[2] = v->vz;
    W.speed = vehicle_speed(v);
    W.leaving = 0;
    if (W.have_chunks) wr_update(&W.cc, W.zone, W.px, W.pz, plat_frame_index());
    return WORLD_NONE;
}

/* Avatar animation runs on gameplay time, once per update and whether or not the actor is drawn: the
 * player from the last update's motion (seated in a car = standing still), and the HORSE opponent. */
static void update_actors(float fdt) {
    AvatarState st;
    int gear = W.live ? GEAR_WALK : W.P.gear;
    memset(&st, 0, sizeof(st));
    st.walk_speed = g_app.cfg.tun.walk_speed;
    st.sprint_speed = g_app.cfg.tun.sprint_speed;
    if (drive_driving() < 0) {   /* walk/sprint blend, jumps and landings, the grapple reach */
        float c = cosf(W.yaw * DEG2RAD), sn = sinf(W.yaw * DEG2RAD), dx = W.P.anchor[0] - W.px, dz = W.P.anchor[2] - W.pz;
        st.speed = W.speed;
        st.sprint = gear == GEAR_BIKE ? W.P.bike_v > g_app.cfg.tun.bike_speed * 1.05f : W.speed > st.walk_speed * 1.3f;
        st.on_ground = W.live || W.P.on_ground || hg_active() || W.P.swim == SWIM_SWIM;
        if (W.P.swim == SWIM_SWIM) st.sprint = W.speed > 1.55f;   /* the crawl */
        st.vy = W.live || hg_active() ? 0 : W.P.vel[1];
        st.reach = !W.live && W.P.attached;
        st.anchor[0] = c * dx + sn * dz;      /* world -> model space (inverse of mat_yaw_translate) */
        st.anchor[1] = W.P.anchor[1] - W.py;
        st.anchor[2] = -sn * dx + c * dz;
    } else st.on_ground = 1;
    avatar_anim_input(avatar_player(), &st);
    avatar_anim_update(avatar_player(), fdt);
    hg_actor_update(fdt);
}

int world_update(const Input *in, double dt, int overlay_open) {
    float fdt = (float)dt, oldx = W.px, oldz = W.pz;
    int orbit_stick, gear = W.P.gear;
    if (!W.active) return WORLD_NONE;
    {   /* the presence badge, logged when it changes (desktop e2e checks: tests/view_e2e.sh) */
        int pres = presence_state(W.live, W.zone ? W.zi : -1, app_real_zone(), g_app.fix.valid);
        if (pres + 1 != W.badge_logged) {
            W.badge_logged = pres + 1;
            plat_log("view: badge %s", presence_badge(pres));
        }
    }
    update_actors(fdt);
    if (W.zone) am_update(W.px, W.py, W.pz, W.speed, fdt);   /* ambient life: simulation time, before any early return */
    if (W.zone) am_squash_player(W.px, W.pz, W.yaw, W.P.gear == GEAR_BIKE ? W.P.bike_v : 0);   /* run-over people go flat */

    credits_tick();
    if (credits_update(in)) return WORLD_NONE;   /* About / Credits panel over the paused menu */
    if (W.menu.open) {
        int dir, r, open = appearance_update(in);   /* outfit picker: the preview camera faces the avatar */
        int was = W.preview.active;
        if (avp_update(&W.preview, open, W.yaw, &W.cam_yaw, &W.cam_dist, &W.cam_pitch)) {
            W.cam_init = 0;   /* the gameplay camera resumes from the restored orbit */
            plat_log("appearance: preview closed, camera restored");
        } else if (!was && W.preview.active)
            plat_log("appearance: preview open (%s)", hg_active() ? "hoops" : drive_driving() >= 0 ? "driving" : W.first ? "first person" : "third person");
        if (open) {   /* the preview boom collides like the chase camera, also from first person */
            gather_rings(W.px, W.pz, RING_R);
            return WORLD_NONE;
        }
        r = opt_update(&W.menu, in, &dir);
        if (r == WM_TO_MAP) { W.menu.open = 0; return WORLD_TO_MAP; }
        if (r == WM_RESYNC && drive_driving() >= 0) app_toast("Get out of the car first (" GLYPH_TRIANGLE ")");
        else if (r == WM_RESYNC) { W.menu.open = 0; return WORLD_RETURN; }   /* main.c: fade, or "travel back?" */
        if (r == WM_TRAVEL) { W.menu.open = 0; return WORLD_TRAVEL; }
        if (r == WM_CREDITS) credits_open();
        if (r == WM_QUIT) return WORLD_QUIT;
        if (r >= 0) settings_apply(r, dir, &W.first);
        if (W.menu.open) menu_labels();   /* every frame: the Auto clock ticks */
        return WORLD_NONE;
    }
    if (in->pressed & BTN_START) {
        stop_motion_sounds();
        menu_labels();
        opt_open(&W.menu);
        return WORLD_NONE;
    }
    if (overlay_open) stop_motion_sounds();
    {   /* landmark popups (on foot, bike or in a car); held back in grapple flight, the minigame, overlays */
        int flying = !W.live && drive_driving() < 0 && !hg_active() && !W.P.on_ground;
        landmark_popup_update(W.px, W.pz, W.speed, flying || hg_active() || overlay_open);
    }
    if (drive_board_kind() != BOARD_NONE) return board_frame(in, fdt, overlay_open);
    drive_board_update(fdt, 0);   /* the door swinging shut behind you after getting out */
    if (drive_driving() >= 0) return drive_frame(in, fdt, overlay_open);
    if (hg_active()) return hoops_frame(in, fdt, overlay_open);
    W.near_car = W.live || (W.P.on_ground && !W.P.attached) ? drive_nearest(W.px, W.py, W.pz) : -1;
    W.near_hoop = W.near_car < 0 && (W.live || (W.P.on_ground && !W.P.attached)) ? hg_near(W.px, W.py, W.pz) : -1;
    if (in->pressed & BTN_TRIANGLE) {
        if (W.near_car >= 0) { get_in(); return WORLD_NONE; }
        if (W.near_hoop >= 0) { start_hoops(); return WORLD_NONE; }
        W.first = !W.first;
    }
    if (in->pressed & BTN_SQUARE && W.zone) {
        int next = (gear + 1) % GEAR_COUNT;
        if (!W.live && W.P.swim == SWIM_SWIM && next == GEAR_BIKE) next = GEAR_GRAPPLE;   /* no bike in deep water */
        set_gear(next);
        gear = W.P.gear;
    }
    if ((in->pressed & BTN_SELECT) && !W.live && live_ok() && real_dist() > 50.0f)
        return WORLD_RETURN;   /* far from your real spot: the labelled return transition, not a hard cut */
    if ((in->pressed & BTN_SELECT) && (W.live || live_ok())) {
        W.live = !W.live;
        if (W.live) {
            apply_gear(GEAR_WALK);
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
        orbit_camera(oy, op, fdt, W.first);
    }

    if (W.live) {
        if (g_app.fix.valid) {
            float tx, tz, k = 1.0f - expf(-2.5f * fdt);
            gps_target(&tx, &tz);
            float dx = tx - W.px, dz = tz - W.pz;
            if (dx * dx + dz * dz > 80.0f * 80.0f) {
                stop_motion_sounds();
                W.px = tx;
                W.pz = tz;
            } else {
                W.px += dx * k;
                W.pz += dz * k;
                if (!overlay_open && (dx * dx + dz * dz) * k * k > (0.15f * fdt) * (0.15f * fdt))
                    footstep_distance(dx * k, dz * k, W.px, W.pz, 0);
            }
            if (g_app.fix.have_heading) W.yaw = wrap360(W.yaw + angdiff(g_app.fix.heading_deg, W.yaw) * k);
            W.leaving = app_zone_at(g_app.fix.lat, g_app.fix.lon) != W.zi;
        }
        /* camera drifts back behind the walking direction 3 s after a manual orbit */
        if (g_app.now - W.last_orbit > 3.0) W.cam_yaw = wrap360(W.cam_yaw + angdiff(W.yaw, W.cam_yaw) * (1.0f - expf(-1.5f * fdt)));
        gather_rings(W.px, W.pz, RING_R);
        {   /* keep the avatar on the ground, or afloat when the GPS fix is in a pool or lake (the free-roam
             * water check, phys_live_water): swim pose, head above the surface */
            float gy = ground(W.px, W.pz), surf = 0, depth = 0;
            int was = W.P.swim;
            if (W.have_water) {
                PEnv e = env();
                W.P.swim = phys_live_water(&e, W.P.swim, W.px, W.pz, W.py, &gy, &surf, &depth);
            } else W.P.swim = SWIM_NONE;
            W.P.attached = W.P.zipping = 0;
            W.P.dive_t = 0;
            if (W.P.swim != SWIM_NONE) { W.P.water_y = surf; W.P.water_depth = depth; }
            else W.P.water_depth = 0;
            if (W.P.swim == SWIM_SWIM) {   /* the stroke rhythm phys.c keeps in free roam */
                float rate = W.speed > 0.25f ? 3.2f + W.speed * 1.6f : 2.4f;
                W.P.stroke_phase = fmodf(W.P.stroke_phase + rate * fdt, 6.2831853f);
            }
            if (W.P.swim == SWIM_SWIM && was != SWIM_SWIM) {
                if (!overlay_open) snd_play(SFX_SPLASH, 0.6f, 0.0f, 0.0f);
                plat_log("water: live fix in deep water at %.1f,%.1f (surface %.2f, depth %.1f)", W.px, W.pz, surf, depth);
            }
            W.py += (gy - W.py) * (1.0f - expf(-15.0f * fdt));
            if (fabsf(gy - W.py) > 3) W.py = gy;
        }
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
            float px = W.P.pos[0], pz = W.P.pos[2];
            pi.jump = first && jump_edge;
            pi.fire = first && fire_edge;
            phys_step(&W.P, &pi, &g_app.cfg.tun, &e, PHYS_DT);
            if (!was_attached && W.P.attached) {
                W.rope_shot = 0;
                snd_play(SFX_GRAPPLE_FIRE, 1.0f, 0.0f, 0.0f);
                if (!overlay_open) W.rope_creak = snd_play(SFX_ROPE_CREAK, 1.0f, 0.0f, W.P.rope_tension);
                plat_log("grapple: attach %.1f,%.1f,%.1f from %.1f,%.1f,%.1f%s", W.P.anchor[0], W.P.anchor[1], W.P.anchor[2],
                         W.P.pos[0], W.P.pos[1], W.P.pos[2], W.P.zipping ? " (zip)" : "");
            }
            if (was_attached && !W.P.attached) {
                snd_stop(W.rope_creak);
                W.rope_creak = SFX_INVALID_HANDLE;
                plat_log("grapple: release at %.1f,%.1f,%.1f v %.1f,%.1f,%.1f", W.P.pos[0],
                         W.P.pos[1], W.P.pos[2], W.P.vel[0], W.P.vel[1], W.P.vel[2]);
            }
            if (W.P.landing_speed > 0)
                snd_play(SFX_LANDING, fminf(W.P.landing_speed / 12.0f, 1.0f), 0.0f, 0.0f);
            if (W.P.splash || W.P.stroke || W.P.water_block) water_events(gear, overlay_open);
            if (!overlay_open && W.P.on_ground && !W.P.attached && gear != GEAR_BIKE)
                footstep_distance(W.P.pos[0] - px, W.P.pos[2] - pz, W.P.pos[0], W.P.pos[2], W.P.on_roof);
            if (!was_roof && W.P.on_roof) plat_log("campus: on a roof at %.1f,%.1f,%.1f", W.P.pos[0], W.P.pos[1], W.P.pos[2]);
            W.acc -= PHYS_DT;
            first = 0;
            steps++;
        }
        /* No coasting ratchet: the freewheel tick was annoying (user request), so the bike never starts one. */
        if (!overlay_open && W.P.attached) {
            if (W.rope_creak == SFX_INVALID_HANDLE)    /* resume after closing the menu */
                W.rope_creak = snd_play(SFX_ROPE_CREAK, 1.0f, 0.0f, W.P.rope_tension);
            else if (steps) snd_loop_param(W.rope_creak, W.P.rope_tension);
        }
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

/* The far plane: the draw distance, or at night the glow distance (lit landmarks past the fog, wrender.c). */
static float proj_far(void) {
    float g = W.zone ? wr_glow_far_m(W.zone) : W.far_m;
    return g > W.far_m ? g : W.far_m;
}

static void setup_camera(void) {
    float a, p, up[3] = {0, 1, 0}, near = ZNEAR;
    float fx, fz, dt = (float)g_app.dt, hs, want_fov, want_extra;
    int gear = W.live ? GEAR_WALK : W.P.gear, first, view;
    DriveCam dc;
    int driving = drive_camera(dt, &dc);
    view = avp_view(&W.preview, W.first, hg_active(), driving);
    first = view == AVP_VIEW_FIRST;
    if (view == AVP_VIEW_PREVIEW) driving = 0;   /* the preview orbits the avatar; car camera suspended */
    W.cam_near_pad = WR_NEAR_PAD;
    if (view == AVP_VIEW_HOOPS && hg_camera(dt, W.eye, W.at)) {   /* hoops: behind the shooter, facing the hoop */
        W.cam_fov += (60.0f - W.cam_fov) * (1.0f - expf(-3.0f * dt));
        W.cam_yaw = wrap360(atan2f(W.at[0] - W.eye[0], -(W.at[2] - W.eye[2])) / DEG2RAD);
        W.cam_init = 0;
        mat_perspective(W.proj, W.cam_fov, (float)SCR_W / SCR_H, ZNEAR, proj_far());
        mat_look_at(W.view, W.eye, W.at, up);
        mat_mul(W.clip, W.proj, W.view);
        mat_frustum_planes(W.clip, W.planes);
        return;
    }
    if (driving) {
        if (g_app.now - W.last_orbit > 1.2) {  /* follow the car with a little lag so drifts show */
            float k = 1.0f - expf(-(dc.speed > 1.5f ? 5.0f : 2.0f) * dt);
            W.cam_yaw = wrap360(W.cam_yaw + angdiff(dc.yaw, W.cam_yaw) * (dt > 0 ? k : 1));
            W.cam_pitch += (11.0f - W.cam_pitch) * (1.0f - expf(-3.0f * dt));
        }
    }
    a = W.cam_yaw * DEG2RAD;
    p = W.cam_pitch * DEG2RAD;
    fx = sinf(a);
    fz = -cosf(a);
    hs = W.live ? W.speed : sqrtf(W.P.vel[0] * W.P.vel[0] + W.P.vel[2] * W.P.vel[2] + W.P.vel[1] * W.P.vel[1] * 0.3f);
    /* speed kick: wider FOV and a longer boom when fast (bike, swinging) */
    want_fov = 60.0f + (gear != GEAR_WALK && hs > 4 ? (hs - 4) * 1.1f : 0);
    if (want_fov > 74) want_fov = 74;
    want_extra = gear != GEAR_WALK ? (hs * 0.15f > 2.5f ? 2.5f : hs * 0.15f) : 0;
    if (view == AVP_VIEW_PREVIEW) { want_fov = 60.0f; want_extra = 0; }
    if (driving) { want_fov = fminf(dc.fov, 75.0f); want_extra = dc.dist - W.cam_dist; }
    W.cam_fov += (want_fov - W.cam_fov) * (1.0f - expf(-3.0f * dt));
    W.cam_extra += (want_extra - W.cam_extra) * (1.0f - expf(-3.0f * dt));
    if (first) {
        W.cam_init = 0;
        W.eye[0] = W.px; W.eye[1] = W.py + (gear == GEAR_BIKE ? 1.55f : EYE_H); W.eye[2] = W.pz;
        if (W.P.swim == SWIM_SWIM) W.eye[1] = W.py + SWIM_FEET + 0.12f;   /* eyes just above the water */
        W.at[0] = W.px + fx * cosf(p); W.at[1] = W.eye[1] - sinf(p); W.at[2] = W.pz + fz * cosf(p);
    } else {
        PEnv e = env();
        float pivot[3] = {W.px, W.py + (gear == GEAR_BIKE ? 1.3f : 1.4f), W.pz};
        if (W.P.swim == SWIM_SWIM) pivot[1] = fmaxf(W.P.water_y + 0.45f, W.py + SWIM_FEET + 0.45f);
        float boom[3] = {-fx * cosf(p), sinf(p), -fz * cosf(p)};
        float desired[3], dir[3], dist, d = W.cam_dist + W.cam_extra;
        float tangent = tanf(W.cam_fov * (0.5f * DEG2RAD)), aspect = (float)SCR_W / SCR_H;
        float corner_scale = sqrtf(1 + tangent * tangent * (1 + aspect * aspect));
        float k = 1.0f - expf(-(gear == GEAR_WALK ? 14.0f : 9.0f) * dt);
        float lag[3];
        int i;
        if (view == AVP_VIEW_PREVIEW && drive_driving() >= 0) {   /* the avatar stands beside the car */
            float feet[3] = {W.px, W.py, W.pz};
            avp_spot(1, feet, W.yaw, pivot);
            pivot[1] = ground(pivot[0], pivot[2]) + 1.2f;
        }
        if (driving) { memcpy(pivot, dc.at, sizeof(pivot)); k = 1.0f - expf(-16.0f * dt); }
        for (i = 0; i < 3; i++) lag[i] = pivot[i] - W.cam_at[i];
        if (!W.cam_init || lag[0] * lag[0] + lag[1] * lag[1] + lag[2] * lag[2] > 30.0f * 30.0f || dt <= 0) {
            k = 1;
            W.cam_init = 1;
            W.chase = (ChaseCamera){0};
        }
        /* Build the desired eye after orbit, terrain lift and car shake. Any subsequent
         * change to the eye must stay on the checked segment from the current pivot. */
        for (i = 0; i < 3; i++) {
            W.cam_at[i] += lag[i] * k;
            desired[i] = W.cam_at[i] + boom[i] * d + (driving ? dc.shake[i] : 0);
        }
        desired[1] = fmaxf(desired[1], ground(desired[0], desired[2]) + 1.0f);
        for (i = 0; i < 3; i++) dir[i] = desired[i] - pivot[i];
        dist = sqrtf(dir[0] * dir[0] + dir[1] * dir[1] + dir[2] * dir[2]);
        for (i = 0; i < 3; i++) dir[i] = dist > 1e-4f ? dir[i] / dist : boom[i];
        /* The camera also collides with the drawn terrain mesh and pitched roofs (as ground() samples it). */
        CameraGeometry geometry = {W.have_hf ? &W.hf : NULL, W.have_chunks ? &W.cc : NULL, 1,
                                   W.zone ? W.zone->paint_lift_m : 0.15f};
        if (W.have_hf && W.hf.h.cell > 0)
            geometry.terrain_step = (int)((W.zone && W.zone->terrain_mesh_m > 0 ? W.zone->terrain_mesh_m
                                                                             : 2 * W.hf.h.cell) / W.hf.h.cell + 0.5f);
        e.u = &geometry;
        e.camera = camera_geometry_query;
        near = chase_camera_step(&W.chase, &e, pivot, dir, dist, corner_scale, ZNEAR,
                                 gear == GEAR_BIKE ? 1.0f : 0.6f, dt, W.eye);
        W.cam_near_pad = CHASE_NEAR_PAD;
        /* Preserve the orbit's view direction, including when the boom collapses to zero. */
        for (i = 0; i < 3; i++) W.at[i] = W.eye[i] + (W.cam_at[i] - desired[i]);
    }
    mat_perspective(W.proj, W.cam_fov, (float)SCR_W / SCR_H, near, proj_far());
    mat_look_at(W.view, W.eye, W.at, up);
    mat_mul(W.clip, W.proj, W.view);
    mat_frustum_planes(W.clip, W.planes);
}

/* Chunk drawing (culling, LOD, CPU near/side-plane clipping) lives in wrender.c. The grapple line and
 * the hill ring below are clipped here the same way: the GE does not clip at the near plane. */
#define NEARCLIP_D 1.0f

/* Model matrix: lean (roll about the forward axis, + = right), then pitch (+ = nose up, about the
 * wheel axis line), then yaw, then translate. */
static void model_yaw_roll(float m[16], float yaw, float pitch, float roll, float x, float y, float z) {
    float ym[16], rm[16], pm[16], t[16], r = -roll * DEG2RAD, q = pitch * DEG2RAD;
    mat_yaw_translate(ym, yaw, x, y, z);
    mat_identity(rm);
    rm[0] = cosf(r); rm[1] = sinf(r); rm[4] = -sinf(r); rm[5] = cosf(r);
    mat_identity(pm);                  /* nose (-z) up: y' = y cos - z sin, z' = y sin + z cos */
    pm[5] = cosf(q); pm[6] = sinf(q); pm[9] = -sinf(q); pm[10] = cosf(q);
    mat_mul(t, pm, rm);
    mat_mul(m, ym, t);
}

static void draw_avatar(void) {
    float m[16];
    int n, pose = AV_WALK, gear = W.live ? GEAR_WALK : W.P.gear;
    const Vertex *v;
    /* animation state is advanced in update_actors(); building the mesh only reads it */
    if (drive_driving() >= 0) {   /* Appearance preview from the car: standing beside it */
        float feet[3] = {W.px, W.py, W.pz}, spot[3];
        avp_spot(1, feet, W.yaw, spot);
        spot[1] = ground(spot[0], spot[2]);
        v = avatar_pose_mesh(AV_WALK, 0, &n);
        mat_yaw_translate(m, W.yaw, spot[0], spot[1], spot[2]);
        r_set_model(m);
        r_draw_tris(v, n, R_PERSIST);
        r_set_model(NULL);
        return;
    }
    if (drive_board_kind() != BOARD_NONE && W.board_sit > 0.001f) {   /* sitting into / rising out of a car */
        v = avatar_pose_mesh(AV_SIT, W.board_sit, &n);
        mat_yaw_translate(m, W.yaw, W.px, W.py, W.pz);
        r_set_model(m);
        r_draw_tris(v, n, R_PERSIST);
        r_set_model(NULL);
        return;
    }
    if (gear == GEAR_BIKE) {
        model_yaw_roll(m, W.yaw, W.P.pitch, W.P.lean, W.px, W.P.ride_y > W.py ? W.P.ride_y : W.py, W.pz);
        r_set_model(m);
        v = bike_mesh(&n);
        r_draw_tris(v, n, R_PERSIST);
        v = avatar_pose_mesh(AV_RIDE, W.crank, &n);
        r_draw_tris(v, n, R_PERSIST);
        r_set_model(NULL);
        return;
    }
    if (W.P.swim == SWIM_SWIM && !W.P.attached) {   /* swimming (free roam, or a live fix in deep water): posed about the waterline point */
        float oy = W.py + SWIM_FEET, pitch = W.P.dive_t > 0 ? fmaxf(-50.0f, fminf(30.0f, W.P.vel[1] * 22.0f)) : 0;
        int swim = W.speed > 0.25f || W.P.dive_t > 0;
        v = avatar_pose_mesh(swim ? AV_SWIM : AV_TREAD, W.P.stroke_phase, &n);
        model_yaw_roll(m, W.yaw, pitch, 0, W.px, oy, W.pz);
        r_set_model(m);
        r_draw_tris(v, n, R_PERSIST);
        r_set_model(NULL);
        return;
    }
    if (hg_arms_up()) pose = AV_HANG;   /* shooting: ball overhead */
    else if (!W.live && W.P.attached && !W.P.on_ground) pose = AV_HANG;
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

/* Distant low hills: a ring of hazy silhouettes around the camera, higher to the south-west (the
 * foothills). No depth writes, so the scene simply draws over it. Segments close to the camera's side
 * are skipped (they would cross the near plane, which the GE doesn't clip). */
static void draw_hills(void) {
    enum { SEG = 144 };   /* 2.5 deg segments: 48 drew the 13x ripple as a stair-stepped silhouette */
    static Vertex v[SEG * 6];
    float R = W.far_m * 0.86f, base = ground(W.px, W.pz) - 12.0f, a = W.cam_yaw * DEG2RAD, fx = sinf(a), fz = -cosf(a);
    uint32_t bot = wr_fog_color(W.zone);
    uint32_t top = lerp_col(bot, RGB(96, 128, 112), .42f * daylight_state()->ambient);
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
    int x = 4, y = SCR_H - 35, lw;
    char lab[32];
    uint32_t acc = ui_accent();
    int swim = W.P.swim == SWIM_SWIM;
    snprintf(lab, sizeof(lab), "%s", swim ? "SWIM" : gear == GEAR_WALK ? "WALK" : gear == GEAR_BIKE ? "BIKE" : "GRAPPLE");
    lw = d2_text_width(lab, 1);
    ui_panel(x, y, 22 + lw + 8, 19, acc, UI_BAR_LEFT | UI_SHADOW, 255);
    if (swim) ui_icon_px(x + 6, y + 4, UI_PX_SWIM, COL_TEXT, acc);
    else ui_icon_px(x + 6, y + 4, gear == GEAR_WALK ? UI_PX_WALK : gear == GEAR_BIKE ? UI_PX_BIKE : UI_PX_GRAPPLE, COL_TEXT, acc);
    d2_text(x + 22, y + 6, lab, COL_TEXT, 1);
    if (gear == GEAR_BIKE) {
        char sp[24];
        float v = fabsf(W.P.bike_v);
        if (g_app.cfg.metric) snprintf(sp, sizeof(sp), "%.0f km/h", v * 3.6f);
        else snprintf(sp, sizeof(sp), "%.0f mph", v * 2.237f);
        ui_panel(x + 22 + lw + 11, y, d2_text_width(sp, 1) + 12, 19, acc, UI_SHADOW, 255);
        d2_text(x + 22 + lw + 17, y + 6, sp, acc, 1);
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
    if (hg_active())
        h = hg_hints();
    else if (drive_driving() >= 0)
        h = "stick steer  " GLYPH_CROSS " gas  " GLYPH_SQUARE " brake/rev  " GLYPH_CIRCLE " handbrake  " GLYPH_TRIANGLE " get out";
    else if (W.live)
        h = GLYPH_SQUARE " gear  " GLYPH_TRIANGLE " view  SELECT free roam  START menu";
    else if (W.P.swim == SWIM_SWIM && !W.P.attached)
        h = "stick swim  R sprint  " GLYPH_CROSS " dive / climb out  " GLYPH_SQUARE " gear  " GLYPH_TRIANGLE " view";
    else if (gear == GEAR_BIKE)
        h = "stick: " GLYPH_ARROW_UP "pedal steer  R sprint  " GLYPH_CROSS " hop  " GLYPH_SQUARE " gear  SELECT live";
    else if (gear == GEAR_GRAPPLE)
        h = "R hold swing  L reel  " GLYPH_CROSS " jump/zip  " GLYPH_SQUARE " gear  SELECT live";
    else
        h = "R sprint  " GLYPH_CROSS " jump  " GLYPH_SQUARE " gear  " GLYPH_TRIANGLE " view  SELECT live";
    snprintf(buf, sizeof(buf), "%s", h);
    if (!W.live && g_app.fix.valid && app_real_zone() != W.zi) {   /* visiting: SELECT can't go live here */
        char *sel = strstr(buf, "SELECT live");
        if (sel) snprintf(sel, sizeof(buf) - (size_t)(sel - buf), "START menu");
    }
    d2_text(4, SCR_H - 10, buf, COL_TEXT_LIGHT, 1);
}

/* Landmark beams (3D) - vertical crossed quads, transient vertices, clipped on the CPU (fclip.h): a beam
 * behind or beside the camera (70 m tall, so its top is far past the guard band from close by) came out of
 * the GE as a mirrored sliver across the view. The campus you stand in gets no beam (its pin is the campus
 * centroid, mid-scene; draw_labels skips it too). A beam on a modelled landmark starts above the model's
 * top (a tower's beam lined up with its shaft as a stripe down it), and it fades out as the camera comes
 * within ~150 m (beam.h). The model top is remembered once a chunk with it has been loaded, so the beam
 * doesn't drop onto the far stand-in. */
#define BEAM_VERTS (12 * 7 * 3)   /* a clipped quad is at most a 9-gon: 7 triangles */
static int own_campus_lm(void);
static float g_beam_top[MAX_LANDMARKS];   /* highest landmark-model top found near each pin (-inf: none yet) */
static int g_beam_zone = -1;

static float beam_top(int i, float x, float z) {
    int cs = W.zone ? W.zone->chunk_size : 128, cx, cz, k;
    if (g_beam_zone != W.zi) {
        for (k = 0; k < MAX_LANDMARKS; k++) g_beam_top[k] = -INFINITY;
        g_beam_zone = W.zi;
    }
    if (W.have_chunks)
        for (cz = (int)floorf((z - BEAM_MODEL_R) / cs); cz <= (int)floorf((z + BEAM_MODEL_R) / cs); cz++)
            for (cx = (int)floorf((x - BEAM_MODEL_R) / cs); cx <= (int)floorf((x + BEAM_MODEL_R) / cs); cx++) {
                const WChunk *w = cc_get(&W.cc, cx, cz);
                float t = w ? beam_model_top(w->anchors, w->nanchors, x, z) : -INFINITY;
                if (t > g_beam_top[i]) g_beam_top[i] = t;
            }
    return g_beam_top[i];
}

static void draw_beams(void) {
    static Vertex v[BEAM_VERTS];
    int i, nv = 0, own = own_campus_lm();
    for (i = 0; i < g_app.nlm && nv + 2 * 7 * 3 <= BEAM_VERTS; i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, y0, y1, al, w = 0.8f, d2;
        uint32_t c, ct;
        if (!l->show3d || l->icon == ICON_HOME || i == own) continue;   /* homes get draw_home_markers() */
        if (l->tier > 1) continue;                            /* beams only for major (tier 1) and your own pins */
        if (!landmark_zone_xz(i, &x, &z)) geo_zone_fwd(&W.zone->geo, l->lat, l->lon, &x, &z);
        d2 = (x - W.px) * (x - W.px) + (z - W.pz) * (z - W.pz);
        if (d2 > W.far_m * W.far_m * 4) continue;
        if (!beam_span(ground(x, z), beam_top(i, x, z),
                       sqrtf((x - W.eye[0]) * (x - W.eye[0]) + (z - W.eye[2]) * (z - W.eye[2])), &y0, &y1, &al)) continue;
        c = WITH_ALPHA(l->color, (int)(170 * al + 0.5f));
        ct = WITH_ALPHA(l->color, (int)(20 * al + 0.5f));
        {
#define V(X, Y, Z, C) {(C), (X), (Y), (Z)}
            const Vertex q[2][4] = {
                {V(x - w, y0, z, c), V(x + w, y0, z, c), V(x + w, y1, z, ct), V(x - w, y1, z, ct)},
                {V(x, y0, z - w, c), V(x, y0, z + w, c), V(x, y1, z + w, ct), V(x, y1, z - w, ct)}};
#undef V
            nv += fclip_poly((const float (*)[4])W.planes, NEARCLIP_D, q[0], 4, v + nv, BEAM_VERTS - nv);
            nv += fclip_poly((const float (*)[4])W.planes, NEARCLIP_D, q[1], 4, v + nv, BEAM_VERTS - nv);
        }
    }
    if (nv) {
        r_blend(1);
        r_draw_tris(v, nv, 0);
        r_blend(0);
    }
}

/* Shade an ABGR colour by k (0..1.3), keeping alpha. */
static uint32_t shade_c(uint32_t c, float k) {
    int r = (int)((c & 255) * k), g = (int)(((c >> 8) & 255) * k), b = (int)(((c >> 16) & 255) * k);
    if (r > 255) r = 255;
    if (g > 255) g = 255;
    if (b > 255) b = 255;
    return (c & 0xff000000u) | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
}

/* Home markers (3D): a small floating low-poly house in the landmark colour with a gold roof and a
 * cream door, turning slowly and bobbing above the home, plus a soft gold light shaft down to the
 * roofs. It grows with distance so it stays findable across the neighbourhood (art style: flat
 * baked shading, no textures). 20 tris + 4 for the shaft per home, transient vertices. */
#define HOME_ICON_TOP 30.0f        /* screen y the icon top must stay below (HUD bar + label room) */
static float g_home_sx[MAX_LANDMARKS], g_home_sy[MAX_LANDMARKS];
static int g_home_ok[MAX_LANDMARKS];
#define SHAFT_VERTS (2 * 2 * 7 * 3)   /* two homes, two clipped quads each */
static void draw_home_markers(void) {
    Vertex v[2 * 72];
    int i, nv = 0, nb = 0;
    static Vertex b[SHAFT_VERTS];
    memset(g_home_ok, 0, sizeof(g_home_ok));
    for (i = 0; i < g_app.nlm && nv + 60 <= 2 * 72; i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, d, s, y, ang, ca, sa, hw, hd, he, hr, ov;
        uint32_t body, roof, door;
        float P[10][3];
        int k, nv0;
        if (!l->show3d || l->icon != ICON_HOME) continue;
        geo_zone_fwd(&W.zone->geo, l->lat, l->lon, &x, &z);
        d = sqrtf((x - W.px) * (x - W.px) + (z - W.pz) * (z - W.pz));
        if (d > W.far_m * 3.0f) continue;
        nv0 = nv;
        s = 1.0f + (d > 40.0f ? (d - 40.0f) / 70.0f : 0.0f);
        if (s > 5.0f) s = 5.0f;
        y = ground(x, z) + 10.8f + 3.0f * (s - 1.0f) + 0.45f * s * sinf((float)g_app.now * 1.7f);
        {
            /* keep the icon in frame: near the home the chase camera looks down, so a marker floating
             * over the roof would sit above the top of the screen. Lower it (never below 3 m over the
             * ground) until its top clears the HUD bar; the label (draw_labels) hangs under it. */
            float sx, sy, lo = ground(x, z) + 3.0f, hi = y;
            int it;
            if (mat_project(W.clip, x, y + 2.75f * s, z, &sx, &sy, NULL) && sy < HOME_ICON_TOP) {
                for (it = 0; it < 10; it++) {
                    float mid = 0.5f * (lo + hi);
                    if (mat_project(W.clip, x, mid + 2.75f * s, z, &sx, &sy, NULL) && sy >= HOME_ICON_TOP) lo = mid;
                    else hi = mid;
                }
                y = lo;
            }
            g_home_ok[i] = mat_project(W.clip, x, y, z, &g_home_sx[i], &g_home_sy[i], NULL);
        }
        ang = (float)g_app.now * 0.6f;
        ca = cosf(ang); sa = sinf(ang);
        hw = 1.15f * s; hd = 0.85f * s; he = 1.6f * s; hr = 2.75f * s; ov = 0.22f * s;
        body = WITH_ALPHA(l->color, 255);
        roof = RGB(255, 196, 64);
        door = RGB(246, 238, 220);
        /* local corners: 0-3 base, 4-7 eave (with overhang for the roof), 8-9 ridge ends */
        {
            const float L[10][3] = {
                {-hw, 0, -hd}, {hw, 0, -hd}, {hw, 0, hd}, {-hw, 0, hd},
                {-hw - ov, he - ov * 0.8f, -hd - ov}, {hw + ov, he - ov * 0.8f, -hd - ov},
                {hw + ov, he - ov * 0.8f, hd + ov}, {-hw - ov, he - ov * 0.8f, hd + ov},
                {-hw - ov, hr, 0}, {hw + ov, hr, 0}};
            for (k = 0; k < 10; k++) {
                P[k][0] = x + L[k][0] * ca - L[k][2] * sa;
                P[k][1] = y + L[k][1];
                P[k][2] = z + L[k][0] * sa + L[k][2] * ca;
            }
        }
#define V(Q, C) v[nv].abgr = (C); v[nv].x = (Q)[0]; v[nv].y = (Q)[1]; v[nv].z = (Q)[2]; nv++
#define VP(X, Y, Z, C) v[nv].abgr = (C); v[nv].x = (X); v[nv].y = (Y); v[nv].z = (Z); nv++
#define QUAD(A, B, C_, D, COL) V(A, COL); V(B, COL); V(C_, COL); V(A, COL); V(C_, COL); V(D, COL)
        {
            /* walls: shade by the face direction against a fixed south-west sun (like the baked art) */
            float e0[3], e1[3], e2[3], e3[3];
            int f;
            for (f = 0; f < 4; f++) {
                int a = f, c = (f + 1) % 4;
                float nx = (P[a][2] - P[c][2]), nz = (P[c][0] - P[a][0]);     /* outward-ish normal */
                float ln = sqrtf(nx * nx + nz * nz) + 1e-6f;
                float k_ = 0.72f + 0.30f * (-(nx / ln) * 0.64f + (nz / ln) * 0.77f > 0 ? (-(nx / ln) * 0.64f + (nz / ln) * 0.77f) : 0);
                e0[0] = P[a][0]; e0[1] = y; e0[2] = P[a][2];
                e1[0] = P[c][0]; e1[1] = y; e1[2] = P[c][2];
                e2[0] = P[c][0]; e2[1] = y + he; e2[2] = P[c][2];
                e3[0] = P[a][0]; e3[1] = y + he; e3[2] = P[a][2];
                QUAD(e0, e1, e2, e3, shade_c(body, k_));
            }
            /* gable triangles (x ends) */
            e0[0] = P[0][0]; e0[1] = y + he; e0[2] = P[0][2];
            e1[0] = P[3][0]; e1[1] = y + he; e1[2] = P[3][2];
            VP((P[0][0] + P[3][0]) * 0.5f, y + hr, (P[0][2] + P[3][2]) * 0.5f, shade_c(body, 0.8f));
            V(e0, shade_c(body, 0.8f)); V(e1, shade_c(body, 0.8f));
            e0[0] = P[1][0]; e0[2] = P[1][2];
            e1[0] = P[2][0]; e1[2] = P[2][2];
            VP((P[1][0] + P[2][0]) * 0.5f, y + hr, (P[1][2] + P[2][2]) * 0.5f, shade_c(body, 0.95f));
            V(e0, shade_c(body, 0.95f)); V(e1, shade_c(body, 0.95f));
            /* roof slopes, underside of the base */
            QUAD(P[4], P[5], P[9], P[8], roof);
            QUAD(P[7], P[6], P[9], P[8], shade_c(roof, 0.82f));
            QUAD(P[0], P[1], P[2], P[3], shade_c(body, 0.55f));
            /* cream doors on the two long faces, 3 cm proud */
            for (f = 0; f < 2; f++) {
                float sz = f ? hd + 0.03f * s : -hd - 0.03f * s;
                float dw = 0.28f * s, dh = 0.95f * s;
                float q[4][3];
                const float lx[4] = {-dw, dw, dw, -dw}, ly[4] = {0, 0, dh, dh};
                for (k = 0; k < 4; k++) {
                    q[k][0] = x + lx[k] * ca - sz * sa;
                    q[k][1] = y + ly[k];
                    q[k][2] = z + lx[k] * sa + sz * ca;
                }
                QUAD(q[0], q[1], q[2], q[3], door);
            }
        }
        {
            /* the icon is drawn without the depth test (it may hang in front of the roof near the home),
             * so keep only the triangles facing the camera: front faces of a convex shape never overlap.
             * Normals are oriented away from the icon centre, so the winding above does not matter. */
            float cx = x, cy = y + he * 0.6f, cz = z;
            int t, w = nv0;
            for (t = nv0; t + 2 < nv; t += 3) {
                const Vertex *a = &v[t], *b_ = &v[t + 1], *c = &v[t + 2];
                float ux = b_->x - a->x, uy = b_->y - a->y, uz = b_->z - a->z;
                float wx = c->x - a->x, wy = c->y - a->y, wz = c->z - a->z;
                float nx = uy * wz - uz * wy, ny = uz * wx - ux * wz, nz = ux * wy - uy * wx;
                float mx = (a->x + b_->x + c->x) / 3, my = (a->y + b_->y + c->y) / 3, mz = (a->z + b_->z + c->z) / 3;
                float o = nx * (mx - cx) + ny * (my - cy) + nz * (mz - cz);
                float e = nx * (W.eye[0] - mx) + ny * (W.eye[1] - my) + nz * (W.eye[2] - mz);
                if ((o >= 0) == (e > 0)) {
                    if (w != t) { v[w] = *a; v[w + 1] = *b_; v[w + 2] = *c; }
                    w += 3;
                }
            }
            nv = w;
        }
        /* light shaft from under the icon down to the ground: crossed quads fading out (clipped like the
         * beams: standing at home puts the shaft beside the camera) */
        if (nb + 2 * 7 * 3 <= SHAFT_VERTS) {
            float w = 0.22f * s, y0 = ground(x, z), y1 = y;
            uint32_t ct = RGBA(255, 214, 110, 120), cb = RGBA(255, 214, 110, 0);
#define VB(X, Y, Z, C) {(C), (X), (Y), (Z)}
            const Vertex q[2][4] = {
                {VB(x - w, y1, z, ct), VB(x + w, y1, z, ct), VB(x + w, y0, z, cb), VB(x - w, y0, z, cb)},
                {VB(x, y1, z - w, ct), VB(x, y1, z + w, ct), VB(x, y0, z + w, cb), VB(x, y0, z - w, cb)}};
#undef VB
            nb += fclip_poly((const float (*)[4])W.planes, NEARCLIP_D, q[0], 4, b + nb, SHAFT_VERTS - nb);
            nb += fclip_poly((const float (*)[4])W.planes, NEARCLIP_D, q[1], 4, b + nb, SHAFT_VERTS - nb);
        }
#undef QUAD
#undef VP
#undef V
    }
    if (nb) {
        r_blend(1);
        r_draw_tris(b, nb, 0);
        r_blend(0);
    }
    if (nv) {
        r_depth(0);
        r_draw_tris(v, nv, 0);
        r_depth(1);
    }
}

/* Floating labels: tier 1-2 (and homes, own pins) in range, decluttered in screen space (lbl_declutter in
 * ui/lm_trigger.c: major and nearer win, the loser stacks above or below its pin or fades out) and kept clear of the
 * minimap / compass and the popup banner. Per-landmark fade state lives here. */
static float g_lbl_a[MAX_LANDMARKS];             /* label opacity 0..1 */
static unsigned char g_lbl_show[MAX_LANDMARKS];  /* last placement: 0 hidden, 1 at the pin, 2 above, 3 below */
static float g_lbl_off[MAX_LANDMARKS];           /* last stacked offset (px), for fading out in place */
#define LBL_FADE 6.0f                            /* opacity per second (in ~0.17 s, out ~0.17 s) */

static uint32_t lbl_alpha(uint32_t c, float a) {
    return (c & 0x00ffffffu) | ((uint32_t)((float)(c >> 24) * a) << 24);
}

/* The landmark of the campus whose zone we are standing in (its pin would float mid-scene), or -1. */
static int own_campus_lm(void) {
    int u;
    for (u = 0; u < g_app.nuni; u++)
        if (g_app.uni[u].zone == W.zi && g_app.uni[u].lm >= 0) return g_app.uni[u].lm;
    return -1;
}

static void draw_labels(void) {
    LblCand c[LBL_MAX];
    float avoid[2][4], dt = (float)g_app.dt;
    int i, n = 0, na = 0, own = W.zone ? own_campus_lm() : -1;
    if (g_app.cfg.minimap != MINIMAP_OFF) {   /* disc (68 px) + frame + LIVE/FREE tag below it */
        avoid[na][0] = SCR_W - 6 - 2 * MM_SCREEN_R - 10; avoid[na][1] = 0;
        avoid[na][2] = SCR_W; avoid[na][3] = 14 + 6 + 2 * MM_SCREEN_R + 4 + 16 + (W.live ? 0 : 16); na++;   /* + "You" chip */
    } else {                                  /* compass at (SCR_W - 22, 42), r 13 */
        avoid[na][0] = SCR_W - 40; avoid[na][1] = 0; avoid[na][2] = SCR_W; avoid[na][3] = 60; na++;
    }
    if (landmark_popup_rect(avoid[na])) na++;
    for (i = 0; i < g_app.nlm && n < LBL_MAX; i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, sx, sy, dep, d;
        char dist[24];
        const char *nm = l->shortname[0] ? l->shortname : l->name;
        int wn, wd;
        if (!l->show3d || i == own) continue;
        if (!landmark_zone_xz(i, &x, &z)) geo_zone_fwd(&W.zone->geo, l->lat, l->lon, &x, &z);
        d = sqrtf((x - W.px) * (x - W.px) + (z - W.pz) * (z - W.pz));
        if (!landmark_label_visible(i, d)) continue;   /* tier 1 to 700 m, tier 2 to 160 m */
        if (l->icon == ICON_HOME && g_home_ok[i]) {          /* hang the label under the home icon */
            sx = g_home_sx[i];
            sy = g_home_sy[i] + 20.0f;
        } else if (!mat_project(W.clip, x, ground(x, z) + (d < 60 ? 8.0f : 25.0f), z, &sx, &sy, &dep)) continue;
        if (sx < -60 || sx > SCR_W + 60 || sy < 16 || sy > SCR_H - 20) continue;
        app_format_dist(d, dist, sizeof(dist));
        wn = d2_text_width(nm, 1); wd = d2_text_width(dist, 1);
        c[n].id = i; c[n].sx = sx; c[n].sy = sy; c[n].d = d;
        c[n].hw = (float)(wn > wd ? wn : wd) * 0.5f + 4;   /* + gap */
        c[n].rank = (l->icon == ICON_HOME || l->tier <= 1) ? 0 : l->tier >= 3 ? 2 : 1;
        c[n].was = i < MAX_LANDMARKS && g_lbl_a[i] > 0.5f ? g_lbl_show[i] : 0;
        n++;
    }
    lbl_declutter(c, n, (const float (*)[4])avoid, na, 16);
    {   /* landmarks that dropped out of range / off screen this frame: no fade data, just reset */
        static unsigned char seen[MAX_LANDMARKS];
        int k;
        for (k = 0; k < g_app.nlm && k < MAX_LANDMARKS; k++) seen[k] = 0;
        for (k = 0; k < n; k++) seen[c[k].id] = 1;
        for (k = 0; k < g_app.nlm && k < MAX_LANDMARKS; k++) if (!seen[k]) { g_lbl_a[k] = 0; g_lbl_show[k] = 0; }
    }
    for (i = 0; i < n; i++) {
        const Landmark *l = &g_app.lm[c[i].id];
        const char *nm = l->shortname[0] ? l->shortname : l->name;
        char dist[24];
        int id = c[i].id, place;
        float a, off, sx = c[i].sx, sy = c[i].sy;
        if (c[i].show) {
            if (g_lbl_a[id] <= 0.01f || g_lbl_show[id] == c[i].show) g_lbl_show[id] = (unsigned char)c[i].show;
            else if (c[i].show != g_lbl_show[id]) {   /* moving between pin and stacked: fade out, then back in */
                g_lbl_a[id] -= LBL_FADE * dt;
                if (g_lbl_a[id] <= 0) { g_lbl_a[id] = 0; g_lbl_show[id] = (unsigned char)c[i].show; }
                goto draw;
            }
            g_lbl_a[id] += LBL_FADE * dt;
            if (g_lbl_a[id] > 1) g_lbl_a[id] = 1;
        } else {
            g_lbl_a[id] -= LBL_FADE * dt;
            if (g_lbl_a[id] < 0) g_lbl_a[id] = 0;
        }
    draw:
        a = g_lbl_a[id];
        place = g_lbl_show[id];
        if (a <= 0.01f || !place) continue;
        if (c[i].show >= 2) g_lbl_off[id] = c[i].off;
        off = place >= 2 ? g_lbl_off[id] : 0.0f;
        app_format_dist(c[i].d, dist, sizeof(dist));
        if (place == 2) d2_rect(sx - 0.5f, sy + off + LBL_DOWN, 1, -off - LBL_DOWN - 4, lbl_alpha(l->color, a));   /* leader up */
        if (place == 3) d2_rect(sx - 0.5f, sy + 4, 1, off + LBL_UP - 4, lbl_alpha(l->color, a));                  /* leader down */
        d2_circle(sx, sy, 4, lbl_alpha(l->color, a));
        d2_circle(sx, sy, 2, lbl_alpha(RGB(255, 255, 255), a));
        d2_text_halo(sx - d2_text_width(nm, 1) * 0.5f, sy + off - 14, nm, lbl_alpha(COL_TEXT, a), lbl_alpha(COL_LABEL_HALO, a), 1);
        d2_text_halo(sx - d2_text_width(dist, 1) * 0.5f, sy + off + 7, dist, lbl_alpha(ui_night_mix(COL_CARDINAL, RGB(240, 156, 142)), a), lbl_alpha(COL_LABEL_HALO, a), 1);
    }
}

/* Diving: the swimmer's head is under the surface (the tint shows in third person too). */
static int diving_under(void) {
    return !W.live && W.P.swim == SWIM_SWIM && W.P.dive_t > 0.2f && W.py + SWIM_FEET + 0.25f < W.P.water_y;
}

void world_draw(void) {
    uint32_t fog = RGB(150, 200, 240), uw_fog = 0;
    char label[96];
    int gear = W.live ? GEAR_WALK : W.P.gear, under = 0;
    int pres = presence_state(W.live, W.zone ? W.zi : -1, app_real_zone(), g_app.fix.valid);
    float uw_start = 0, uw_end = 0;
    if (W.zone) {
        wr_daylight_sync(W.zone, plat_frame_index());
        fog = wr_fog_color(W.zone);
        under = W.have_water && wt_underwater(W.eye, &uw_fog, &uw_start, &uw_end);   /* last frame's eye */
        if (under) fog = uw_fog;
    }
    plat_frame_begin(fog);
    if (W.zone) {
        W.far_m = wr_far_m(W.zone);   /* adaptive view distance (wrender.c) */
        setup_camera();
        wr_draw_sky(W.zone, W.clip, W.cam_yaw, W.cam_pitch);
        r_set_projection(W.proj);
        r_set_view(W.view);
        r_set_model(NULL);
        r_depth(1);
        r_blend(0);
        r_cull(0);
        r_fog(0, 0, 0, 0);
        draw_hills();
        if (!under) sk_draw(W.eye, W.planes, W.far_m, fog, daylight_state()->world_light);   /* hero skyline */
        if (under) wr_fog(1, uw_start, uw_end, fog);   /* under water: short blue-green fog */
        else wr_fog(1, wr_fog_start(W.zone), wr_fog_end(W.zone), fog);
        r_world_light(daylight_state()->world_light);
        wr_set_focus(W.eye, W.cam_init ? W.cam_at : W.eye);   /* chase boom (eye -> pivot): canopies in it are skipped */
        wr_draw(&W.cc, W.eye, W.planes, W.cam_near_pad, plat_frame_index());
        if (avp_avatar_visible(&W.preview, W.first, W.chase.hide_avatar, hg_active(), drive_driving() >= 0)) {
            r_world_light(nl_actor_light(daylight_state()->world_light));   /* readable on a dark street */
            draw_avatar();
            r_world_light(daylight_state()->world_light);
        }
        drive_draw(W.eye, (const float (*)[4])W.planes, W.far_m);
        hg_draw(W.eye, (const float (*)[4])W.planes);
        am_draw(W.eye, (const float (*)[4])W.planes);
        if (W.have_water)   /* translucent animated surface over the chunks' water paint */
            wt_draw(W.eye, (const float (*)[4])W.planes, (float)g_app.now, daylight_state()->lights_on ? daylight_state()->night : 0,
                    daylight_state()->world_light);
        if (daylight_state()->lights_on) {   /* light pools, lamp glows, the driven car's headlights */
            int dv = drive_driving();
            nl_draw(W.eye, (const float (*)[4])W.planes, ground_nl);
            if (dv >= 0) {
                const Vehicle *v = drive_car(dv);
                const ModelHeader *h = &v->model->h;
                float m16[16];
                vehicle_body_matrix(v, m16);
                nl_draw_car(W.eye, m16, h->bmin, h->bmax, h->wheels[MODEL_FL].pos[2] >= h->wheels[MODEL_RL].pos[2] ? 1.0f : -1.0f,
                            (const float (*)[4])W.planes, ground_nl);
            }
            if (under) r_fog(1, uw_start, uw_end, fog);
            else r_fog(1, wr_fog_start(W.zone), wr_fog_end(W.zone), fog);
        }
        r_world_light(UINT32_MAX);
        draw_rope();
        draw_beams();
        r_fog(0, 0, 0, 0);
        draw_home_markers();      /* unfogged: the home icon stays readable from afar */
    }

    d2_begin();
    if (W.zone && (under || diving_under())) d2_rect(0, 0, SCR_W, SCR_H, under ? RGBA(24, 110, 120, 60) : RGBA(24, 110, 120, 90));
    landmark_popup_frame(W.menu.open || hg_active());   /* this frame's banner, before labels dodge it */
    if (W.zone) draw_labels();
    {   /* status bar: place + the presence pill (LIVE / FREE ROAM / VISITING, core/presence.h) */
        char place[64];
        const char *badge = presence_badge(pres);
        int room = SCR_W - 30 - d2_text_width(gps_status(), 1) - d2_text_width(badge, 1) - 16;
        if (W.zone) app_place_name(place, sizeof(place), (int)(W.zone - g_app.zones), W.zone->region);
        else snprintf(place, sizeof(place), "Campus");
        snprintf(label, sizeof(label), "%s", place);
        if (d2_text_width(label, 1) > room)   /* too long: zone name only */
            snprintf(label, sizeof(label), "%s", W.zone ? W.zone->name : "Campus");
        hud_status_bar_badge(label, badge, ui_presence_col(pres));
    }
    if (W.zone && g_app.cfg.minimap != MINIMAP_OFF) {
        MinimapPose mp = {W.zi, W.px, W.pz, W.yaw, W.cam_yaw, W.live, pres, 0, 0, 0};
        if (pres == PRES_FREE && g_app.fix.valid) { mp.real_on = 1; gps_target(&mp.rx, &mp.rz); }
        minimap_draw(&mp, g_app.cfg.minimap);
    } else hud_compass(SCR_W - 22, 42, 13, W.cam_yaw);
    if (W.zone && !W.live && g_app.fix.valid && !W.menu.open) {   /* where you really are, under the minimap */
        char you[48], d[24];
        float cy = g_app.cfg.minimap != MINIMAP_OFF ? 14 + 6 + 2 * MM_SCREEN_R + 4 + 17 : 60;
        int rz = app_real_zone();
        if (pres == PRES_FREE) {
            float tx, tz;
            gps_target(&tx, &tz);
            app_format_dist(real_dist(), d, sizeof(d));
            snprintf(you, sizeof(you), "You %s", d);
            hud_you_chip(SCR_W - 4, cy, 1, wrap360(atan2f(tx - W.px, -(tz - W.pz)) / DEG2RAD - W.cam_yaw), you);
        } else {
            double la, lo;
            geo_zone_inv(&W.zone->geo, W.px, W.pz, &la, &lo);
            app_format_dist(geo_distance_m(la, lo, g_app.fix.lat, g_app.fix.lon), d, sizeof(d));
            if (rz >= 0) { char nm[24]; ui_fit(nm, sizeof(nm), g_app.zones[rz].name, 150); snprintf(you, sizeof(you), "You: %s", nm); }
            else snprintf(you, sizeof(you), "You: %s away", d);
            hud_you_chip(SCR_W - 4, cy, 0, 0, you);
        }
    }
    if (W.zone) draw_reticle();
    if (W.live && !g_app.fix.valid) hud_prompt("Waiting for GPS fix...  SELECT: free roam", COL_WARN);
    else if (W.leaving) hud_prompt("Leaving campus - START > Open map", ui_accent());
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
    if (W.zone && drive_driving() >= 0) drive_hud(g_app.cfg.metric, -1);
    else if (W.zone && hg_active()) hg_hud(W.clip);
    else if (W.zone) {
        draw_gear_badge(gear);
        if (W.near_car >= 0 && !W.menu.open) drive_hud(g_app.cfg.metric, W.near_car);
        else if (W.near_hoop >= 0 && !W.menu.open) hg_prompt();
    }
    draw_hints(gear);
    if (!appearance_active() && !credits_is_open()) opt_draw(&W.menu);
    appearance_draw();
    credits_draw();
    landmark_popup_draw(W.menu.open || hg_active());
    hud_overlays();
    d2_flush();
}
