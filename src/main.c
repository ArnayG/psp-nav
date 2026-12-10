/* PSP Nav: app loop + mode state machine (MAP <-> CAMPUS). */
#include "app.h"
#include "audio/audio_out.h"
#include "data/textures.h"
#include "map2d/map.h"
#include "world3d/world.h"
#include "world3d/wrender.h"
#include "travel/travel.h"
#include "ui/ui.h"
#include "world3d/daylight.h"
#include "ui/favorites.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __PSP__
#include "platform/psp/hw.h"
#include "ui/minimap.h"
#define PSP_FALLBACK_DATA "ms0:/PSP/GAME/PSPNAV/data/"
#endif

typedef struct { uint32_t mask; int f0, f1; float x, y; } Hold;   /* mask 0 = analog stick at x,y */
static Hold g_holds[32];
static int g_nholds;

static uint32_t btn_from_name(const char *s) {
    static const struct { const char *n; uint32_t b; } T[] = {
        {"up", BTN_UP}, {"down", BTN_DOWN}, {"left", BTN_LEFT}, {"right", BTN_RIGHT},
        {"cross", BTN_CROSS}, {"circle", BTN_CIRCLE}, {"square", BTN_SQUARE}, {"triangle", BTN_TRIANGLE},
        {"l", BTN_L}, {"r", BTN_R}, {"start", BTN_START}, {"select", BTN_SELECT}};
    unsigned i;
    for (i = 0; i < sizeof(T) / sizeof(T[0]); i++) if (!strcmp(s, T[i].n)) return T[i].b;
    return 0;
}

static int g_zone = -1;   /* zone shown in campus mode */
static int g_map_destination = -1;
static double g_arrival_lat, g_arrival_lon;
static TravelOrigin g_picker_origin;

/* Arrive in zone zi without live GPS: free roam at its home (facing the house) or default_spawn. */
static void arrive_zone(int zi) {
    double la, lo;
    float sp[3];
    int face_house = app_zone_arrival(zi, sp, &la, &lo);
    app_sim_select_zone(zi, 1);           /* the sim walks the route of the zone you're in */
#ifdef __PSP__
    psp_loading("Loading campus");
    map_psp_trim();
#endif
    world_enter_ex(zi, sp, WORLD_FREE | (face_house ? WORLD_FACE : 0));
    g_zone = zi;
    g_map_destination = -1;
    g_app.mode = MODE_CAMPUS;
    map_set_view(la, lo, 16.5f);          /* the 2D map recentres on that region */
    map_follow(0);
    g_app.fade_until = g_app.now + 0.8;
}

static void arrive(int index) {
    const Destination *dest = travel_destination(index);
    const RegionInfo *region;
    float zoom = 16.5f;
    double lat, lon;
    if (!dest) { g_app.mode = MODE_MAP; return; }
    if (dest->zone >= 0) { arrive_zone(dest->zone); return; }
    lat = dest->lat;
    lon = dest->lon;
    if (dest->region >= 0) {
        region = &g_app.regions[dest->region];
        if (lon < region->bbox[0] || lon > region->bbox[2] || lat < region->bbox[1] || lat > region->bbox[3]) {
            lat = (region->bbox[1] + region->bbox[3]) / 2;
            lon = (region->bbox[0] + region->bbox[2]) / 2;
        }
        if (zoom > region->max_zoom) zoom = region->max_zoom;
        if (zoom < region->min_zoom) zoom = region->min_zoom;
    }
    {
        char msg[128];
        snprintf(msg, sizeof(msg), "%s: %s", dest->name, dest->region >= 0 ? "no 3D campus yet, shown on the map" : "no 3D campus or offline map yet");
        app_toast(msg);
    }
    g_zone = -1;
    g_app.mode = MODE_MAP;
    map_set_arrival_view(lat, lon, zoom);
    g_map_destination = index;
    g_arrival_lat = lat;
    g_arrival_lon = lon;
    g_app.fade_until = g_app.now + 0.8;
}

static TravelOrigin departure(void) {
    double lat, lon;
    map_view_center(&lat, &lon);
    return travel_origin(g_app.mode == MODE_CAMPUS ? g_zone : -1, lat, lon,
                         g_map_destination, g_arrival_lat, g_arrival_lon);
}

static void open_travel(void) {
    g_picker_origin = departure();
    travel_pick_open(&g_picker_origin);
}

static void start_travel(int index, const TravelOrigin *source) {
    TravelOrigin origin;
    if (!travel_destination(index)) return;
    origin = source ? *source : departure();
    if (g_app.mode == MODE_CAMPUS) world_leave();
#ifdef __PSP__
    psp_loading("Loading Travel");
    map_psp_trim();
#endif
    if (travel_begin(origin.index, origin.lat, origin.lon, index) == 0) g_app.mode = MODE_TRAVEL;
    else { travel_end(); arrive(index); }
}

static int exists(const char *path) {
    PlatFile *f = plat_fopen(path);
    if (!f) return 0;
    plat_fclose(f);
    return 1;
}

static void resolve_data_dir(const char *argv0, const char *override) {
    char exe[160], cand[176], probe[200];
    if (override) {
        size_t n = strlen(override);
        snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s%s", override, n && override[n - 1] != '/' ? "/" : "");
        return;
    }
    plat_exe_dir(argv0, exe, sizeof(exe));
    snprintf(cand, sizeof(cand), "%sdata/", exe);
    snprintf(probe, sizeof(probe), "%sconfig.ini", cand);
    if (exe[0] && exists(probe)) { snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s", cand); return; }
    snprintf(probe, sizeof(probe), "%smanifest.json", cand);
    if (exe[0] && exists(probe)) { snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s", cand); return; }
#ifdef PSP_FALLBACK_DATA
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s", PSP_FALLBACK_DATA);
#else
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "data/");
#endif
}

int main(int argc, char **argv) {
    PlatOpts po;
    const char *data_override = NULL, *mode = "map", *gps_override = NULL, *zone_arg = NULL, *travel_arg = NULL;
    int have_simtime = 0;
    double lat = 0, lon = 0;
    int have_latlon = 0, have_spawn = 0, travel_index, i;
    float zoom = -1, spawn[3] = {0, 0, 0};
    double last;
    void *texture_blob = NULL;
    Input in;
#ifdef __PSP__
    int hw_diagnostics = 0;
#endif

    memset(&po, 0, sizeof(po));
    memset(&g_app, 0, sizeof(g_app));
    g_app.target = -1;
    g_app.gps_opts.sim_speed_mps = 1.4f;
    for (i = 1; i < argc; i++) {
        const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
#define ARG(name) (!strcmp(a, name) && v && (i++, 1))
        if (ARG("--data")) data_override = v;
        else if (ARG("--frames")) po.frames = atoi(v);
        else if (ARG("--screenshot")) po.screenshot = v;
        else if (ARG("--scale")) po.scale = atoi(v);
        else if (!strcmp(a, "--hidden")) po.hidden = 1;
#ifdef __PSP__
        else if (!strcmp(a, "--hw-diagnostics")) hw_diagnostics = 1;
#else
        else if (!strcmp(a, "--headless")) po.headless = 1;
#endif
        else if (ARG("--mode")) mode = v;
        else if (ARG("--latlon")) { have_latlon = sscanf(v, "%lf,%lf", &lat, &lon) == 2; }
        else if (ARG("--zoom")) zoom = (float)atof(v);
        else if (ARG("--spawn")) { have_spawn = sscanf(v, "%f,%f,%f", &spawn[0], &spawn[1], &spawn[2]) >= 2; }
        else if (ARG("--gps")) gps_override = v;
        else if (ARG("--sim-time")) { g_app.gps_opts.sim_time_offset = atof(v); have_simtime = 1; }
        else if (ARG("--zone")) zone_arg = v;
        else if (ARG("--travel")) travel_arg = v;
        else if (ARG("--sim-speed")) g_app.gps_opts.sim_speed_mps = (float)atof(v);
        else if (ARG("--stick") && g_nholds < 32) {
            /* --stick 0,-1:30:90  (stick at x,y from frame 30 to 90; +y = down) */
            Hold *h = &g_holds[g_nholds];
            if (sscanf(v, "%f,%f:%d:%d", &h->x, &h->y, &h->f0, &h->f1) == 4) { h->mask = 0; g_nholds++; }
        }
        else if (ARG("--hold") && g_nholds < 32) {
            /* --hold triangle:30:90  (button held from frame 30 to 90) */
            char name[16] = "";
            int f0 = 0, f1 = 0;
            if (sscanf(v, "%15[a-z]:%d:%d", name, &f0, &f1) == 3 && btn_from_name(name)) {
                g_holds[g_nholds].mask = btn_from_name(name);
                g_holds[g_nholds].f0 = f0;
                g_holds[g_nholds].f1 = f1;
                g_nholds++;
            }
        }
#undef ARG
    }

#ifdef __PSP__
    psp_boot_options(argc > 0 ? argv[0] : NULL, hw_diagnostics);
#endif
    if (plat_init(&po) != 0) return 1;
    /* Launch policy: hidden-window and headless runs (screenshots, autotests, agents) never open a real
     * audio device; the desktop backend mixes them into SDL's dummy driver (PN_MUTE=1 does too). */
    if (audio_out_start(SFX_RATE, po.hidden || po.headless ? AUDIO_OUT_OFFLINE : AUDIO_OUT_DEFAULT) < 0)
        plat_log("audio: unavailable");
    if (!po.headless) d2_init();
#ifdef __PSP__
    while (plat_running()) {
        if (psp_service() < 0) continue;
        plat_poll_input(&in);
        if (!psp_diagnostics(&in)) break;
    }
    if (!plat_running()) goto shutdown;
    psp_loading("Loading PSP Nav");
#endif
    resolve_data_dir(argc > 0 ? argv[0] : NULL, data_override);
    snprintf(g_app.config_path, sizeof(g_app.config_path), "%sconfig.ini", g_app.data_dir);
    config_defaults(&g_app.cfg);
    if (config_load(&g_app.cfg, g_app.config_path) != 0) plat_log("config: %s missing, using defaults", g_app.config_path);
    daylight_mode_set((DaylightMode)g_app.cfg.time_of_day);
    audio_out_set_volume(g_app.cfg.volume / 100.0f);
    if (!po.headless) {
        static PntxSet set;
        char rel[64];
        const char *path;
        snprintf(rel, sizeof(rel), "textures/%s.ptx", g_app.cfg.texture_set);
        path = app_path(rel);
        texture_blob = ptx_load(&set, path);
        if (texture_blob) {
            if (g_app.cfg.textures) wr_set_materials(r_materials_upload(&set));
            else {
                plat_free_aligned(texture_blob);
                texture_blob = NULL;
            }
        } else {
            plat_log("gfx: missing or invalid texture set %s", path);
            snprintf(rel, sizeof(rel), "textures/%s.mean", g_app.cfg.texture_set);
            ptx_load_means(set.mean_rgb, app_path(rel));
        }
        wr_set_material_means(set.mean_rgb);
    }
    plat_log("PSP Nav (%s), data dir: %s", plat_name(), g_app.data_dir);
    app_load_data();
#ifdef __PSP__
    plat_log("data: %d regions, %d zones, %d landmarks", g_app.nregions, g_app.nzones, g_app.nlm);
#endif
    fav_load(app_path(FAV_FILE));   /* the user's favourites (gitignored data/user/), if any */

    /* sim route: "auto" = data/sim/<zone>.gpx of the zone in view (Stanford's at start, or the zone holding
     * --latlon / the zone given with --zone / --travel); a file name pins one route */
    g_app.sim_zone = -1;
    g_app.sim_auto = !g_app.cfg.sim_gpx[0] || !strcmp(g_app.cfg.sim_gpx, "auto");
    snprintf(g_app.sim_path, sizeof(g_app.sim_path), "%s", app_path(g_app.sim_auto ? "sim/walk.gpx" : g_app.cfg.sim_gpx));
    g_app.gps_opts.sim_gpx = g_app.sim_path;
    if (!have_simtime) g_app.gps_opts.sim_time_offset = g_app.cfg.sim_start;
    if (g_app.sim_auto && g_app.nzones) {
        int zi = zone_arg ? app_zone_by_id(zone_arg) : -1;
        if (zi < 0 && have_latlon) zi = app_zone_at(lat, lon);
        if (zi < 0 && have_latlon) zi = app_zone_in_region(app_region_at(lat, lon));
        if (zi < 0) zi = 0;
        if (!app_sim_select_zone(zi, 0))   /* this zone has no route: any zone that has one */
            for (i = 0; i < g_app.nzones && g_app.sim_zone < 0; i++) app_sim_select_zone(i, 0);
    }
    g_app.gps_opts.fixed_lat = have_latlon ? lat : g_app.cfg.fixed_lat;
    g_app.gps_opts.fixed_lon = have_latlon ? lon : g_app.cfg.fixed_lon;
    {
        int b = gps_backend_from_name(gps_override ? gps_override : g_app.cfg.gps_backend);
        if (b < 0) b = GPS_USB;
        gps_start(b, &g_app.gps_opts);
    }

    g_app.mode = MODE_MAP;
    {   /* prime the GPS so --mode campus can spawn at the fix (sim/fixed answer immediately) */
        GpsFix f0;
        Input none;
        memset(&none, 0, sizeof(none));
        g_app.now = po.frames > 0 ? 0 : plat_time();
        if (gps_update(g_app.now + 0.25, &none, 0, &f0)) { g_app.raw = f0; smooth_update(&g_app.fix, &f0, g_app.cfg.smoothing); }
    }
    map_init();   /* after the GPS prime: it starts over the region holding the fix */
    if (have_latlon) map_set_view(lat, lon, zoom > 0 ? zoom : g_app.cfg.start_zoom);
    else if (zoom > 0) map_set_view(1000, 1000, zoom);   /* keep default centre, set zoom */
    if (have_latlon) map_follow(0);

    if (zone_arg && app_zone_by_id(zone_arg) < 0) app_toast("--zone: unknown zone id");
    travel_index = travel_destination_by_id(travel_arg);
    if (travel_arg && travel_index < 0) app_toast("--travel: unknown destination id");
    if (!plat_running()) goto shutdown;
    if (travel_index >= 0) {
        start_travel(travel_index, NULL);
    } else if (zone_arg && app_zone_by_id(zone_arg) >= 0) {
        int zi = app_zone_by_id(zone_arg);
        if (have_spawn || (g_app.fix.valid && app_zone_at(g_app.fix.lat, g_app.fix.lon) == zi)) {
#ifdef __PSP__
            psp_loading("Loading campus");
#endif
            g_app.mode = MODE_CAMPUS;
            g_zone = zi;
            world_enter(zi, have_spawn ? spawn : NULL);
        } else arrive_zone(zi);
    } else if (!strcmp(mode, "campus")) {
        int zi = g_app.fix.valid && !have_spawn ? app_zone_at(g_app.fix.lat, g_app.fix.lon) : -1;
        if (zi < 0) {
            for (zi = 0; zi < g_app.nzones && g_app.zones[zi].travel_only; zi++) {}
        }
        if (zi < g_app.nzones) {
#ifdef __PSP__
            psp_loading("Loading campus");
#endif
            g_app.mode = MODE_CAMPUS;
            g_zone = zi;
            world_enter(g_zone, have_spawn ? spawn : NULL);
        } else app_toast("No 3D zone in data");
    }

#ifdef __PSP__
    psp_loading(NULL);
#endif
    last = plat_time();
    while (plat_running() && !g_app.quit) {
#ifdef __PSP__
        int power = psp_service();
        if (power < 0) continue;
        if (power > 0) {
            last = plat_time();
            minimap_release();
            if (gps_backend() == GPS_USB) {
                memset(&g_app.fix, 0, sizeof(g_app.fix));
                memset(&g_app.raw, 0, sizeof(g_app.raw));
                g_app.fix_fresh = 0;
                gps_start(GPS_USB, &g_app.gps_opts);
            }
        }
#endif
        double now = plat_time();
        uint32_t inj = 0;
        GpsFix f;
        int r;
        g_app.dt = now - last;
        if (g_app.dt > 0.1) g_app.dt = 0.1;
        if (po.frames > 0) g_app.dt = 1.0 / 60.0;   /* deterministic automation runs */
        last = now;
        g_app.now = po.frames > 0 ? plat_frame_index() / 60.0 : now;
        plat_inject_stick(0, 0, 0);
        for (i = 0; i < g_nholds; i++)
            if (plat_frame_index() >= g_holds[i].f0 && plat_frame_index() < g_holds[i].f1) {
                if (g_holds[i].mask) inj |= g_holds[i].mask;
                else plat_inject_stick(1, g_holds[i].x, g_holds[i].y);
            }
        plat_inject_buttons(inj);
        plat_poll_input(&in);

#ifdef __PSP__
        if (psp_diagnostics(&in)) {
            if (gps_backend() == GPS_USB) {
                GpsFix sample;
                if (gps_update(g_app.now, NULL, 0, &sample)) {
                    g_app.raw = sample;
                    smooth_update(&g_app.fix, &sample, g_app.cfg.smoothing);
                }
            }
            continue;
        }
#endif
        if (gps_update(g_app.now, &in, g_app.mode == MODE_MAP && !travel_pick_active(), &f)) {
            g_app.raw = f;
            smooth_update(&g_app.fix, &f, g_app.cfg.smoothing);
        }
        smooth_tick(&g_app.fix, g_app.now);   /* the dot moves every frame, not in 5 Hz steps */
        g_app.fix_fresh = g_app.fix.valid && gps_ok();

        if (travel_pick_active()) {           /* the picker takes the input; the mode below keeps animating */
            int pick = travel_pick_update(&in);
            memset(&in, 0, sizeof(in));
            if (pick >= 0) start_travel(pick, &g_picker_origin);
        }
        if (g_app.mode == MODE_MAP) {
            r = map_update(&in, g_app.dt);
            if (r == MAP_QUIT) g_app.quit = 1;
            else if (r == MAP_TRAVEL) open_travel();
            else if (r == MAP_TP && map_tp_zone() >= 0) {
                g_app.mode = MODE_CAMPUS;
                g_zone = map_tp_zone();
                snd_play(SFX_TP_WARP, 1.0f, 0.0f, 0.0f);
#ifdef __PSP__
                psp_loading("Loading campus");
                map_psp_trim();
#endif
                world_enter(g_zone, NULL);
            }
            if (g_app.mode == MODE_MAP) {     /* the sim replays the route of the region in view */
                double la, lo;
                map_view_center(&la, &lo);
                app_sim_select_zone(app_zone_in_region(app_region_at(la, lo)), 1);
            }
        } else if (g_app.mode == MODE_CAMPUS) {
            r = world_update(&in, g_app.dt, travel_pick_active());
            if (r == WORLD_QUIT) g_app.quit = 1;
            else if (r == WORLD_TRAVEL) open_travel();
            else if (r == WORLD_TO_MAP) {
                world_leave();
                g_app.mode = MODE_MAP;
                if (g_zone >= 0 && !(g_app.fix.valid && app_zone_at(g_app.fix.lat, g_app.fix.lon) == g_zone)) {
                    double la, lo;            /* you travelled here: show this place, not the far-away GPS */
                    app_zone_home(g_zone, &la, &lo);
                    map_set_view(la, lo, 16.0f);
                    map_follow(0);
                } else map_follow(1);
            }
        } else {
            r = travel_update(&in, g_app.dt);
            if (r == TRAVEL_DONE) {
                int dz = travel_dest();
                travel_end();
                snd_play(SFX_AIRPORT_CHIME, 1.0f, 0.0f, 0.0f);
                arrive(dz);
            }
        }

#ifdef __PSP__
        psp_loading(NULL);
#endif
        if (!plat_running() || g_app.quit) break;
        if (!po.headless) {
            if (g_app.mode == MODE_MAP) map_draw();
            else if (g_app.mode == MODE_CAMPUS) world_draw();
            else travel_draw();
            travel_pick_draw();
            if (g_app.now < g_app.fade_until && g_app.mode != MODE_TRAVEL) {   /* fade in after travel */
                float a = (float)((g_app.fade_until - g_app.now) / 0.8);
                d2_begin();
                d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (unsigned)((a > 1 ? 1 : a) * 255)));
                d2_flush();
            }
        }
        plat_frame_end();
    }

shutdown:
#ifdef __PSP__
    psp_loading(NULL);
    plat_request_quit();
    plat_log("shutdown: start");
#endif
    if (g_app.mode == MODE_CAMPUS) world_leave();
    travel_end();
#ifdef __PSP__
    plat_log("shutdown: world and Travel drained");
#endif
    map_shutdown();
#ifdef __PSP__
    plat_log("shutdown: map drained");
#endif
    gps_stop();
    audio_out_stop();
    if (texture_blob) plat_free_aligned(texture_blob);
    plat_shutdown();
    return 0;
}
