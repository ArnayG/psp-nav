/* Tests: great-circle interpolation, region choice, flight timeline, sim routes + GPS smoothing. */
#include "../src/travel/tmath.h"
#include "../src/travel/destinations.h"
#include "../src/travel/flight_map.h"
#include "../src/app.h"
#include "../src/ui/picker.h"
#include "../src/core/geo.h"
#include "../src/core/smooth.h"
#include "../src/gps/gps.h"
#include "../src/core/config.h"
#include <stdlib.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define CHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define NEAR(a, b, eps) (fabs((double)(a) - (double)(b)) <= (eps))

static void test_great_circle(void) {
    double la, lo, a1, o1, a2, o2, d, dsum;
    int i;
    gc_interp(0, -10, 0, 10, 0.5, &la, &lo);
    CHECK(NEAR(la, 0, 1e-9) && NEAR(lo, 0, 1e-9), "gc equator midpoint %f %f", la, lo);
    gc_interp(45, 0, 45, 180, 0.5, &la, &lo);
    CHECK(NEAR(la, 90, 1e-6), "gc over the pole %f", la);
    gc_interp(37.6189, -122.375, 41.9742, -87.9073, 0, &la, &lo);
    CHECK(NEAR(la, 37.6189, 1e-9) && NEAR(lo, -122.375, 1e-9), "gc f=0");
    gc_interp(37.6189, -122.375, 41.9742, -87.9073, 1, &la, &lo);
    CHECK(NEAR(la, 41.9742, 1e-9) && NEAR(lo, -87.9073, 1e-9), "gc f=1");
    /* SFO -> ORD: every point lies on the great circle (distances add up) and splits it evenly */
    d = geo_distance_m(37.6189, -122.375, 41.9742, -87.9073);
    CHECK(NEAR(d / 1609.344, 1846, 25), "SFO-ORD distance %.0f mi", d / 1609.344);
    for (i = 1; i < 10; i++) {
        gc_interp(37.6189, -122.375, 41.9742, -87.9073, i / 10.0, &la, &lo);
        dsum = geo_distance_m(37.6189, -122.375, la, lo) + geo_distance_m(la, lo, 41.9742, -87.9073);
        CHECK(NEAR(dsum, d, 1.0), "gc point %d on the arc (%.2f m off)", i, dsum - d);
        CHECK(NEAR(geo_distance_m(37.6189, -122.375, la, lo), d * i / 10.0, 1.0), "gc point %d evenly spaced", i);
    }
    /* the arc bulges north of the straight lat/lon line (great circles do in the northern hemisphere) */
    gc_interp(37.6189, -122.375, 41.9742, -87.9073, 0.5, &la, &lo);
    CHECK(la > (37.6189 + 41.9742) / 2 + 1.0, "gc bulges north (%.2f)", la);
    /* ORD -> MCO heads south-east */
    gc_interp(41.9742, -87.9073, 28.4312, -81.3081, 0.1, &a1, &o1);
    gc_interp(41.9742, -87.9073, 28.4312, -81.3081, 0.2, &a2, &o2);
    CHECK(a2 < a1 && o2 > o1, "ORD-MCO heads south-east");
}

static void test_world_routes(void) {
    static const double routes[][4] = {
        {37.6189, -122.375, 40.0801, 116.5846},  /* transpacific */
        {40.0801, 116.5846, 37.6189, -122.375},  /* reverse direction */
        {42.3656, -71.0096, 51.4700, -0.4543},   /* transatlantic */
        {0, 0, 0, -180},                         /* exact antipodes */
        {0, 179, 0, -179},                       /* date line by the short arc */
    };
    unsigned i;
    for (i = 0; i < sizeof(routes) / sizeof(routes[0]); i++) {
        const double *r = routes[i];
        double end = lon_near(r[3], r[1]), last = r[1];
        double total = geo_distance_m(r[0], r[1], r[2], r[3]);
        int step, valid = 1;
        for (step = 0; step <= 100; step++) {
            double lat, lon, s = step / 100.0;
            gc_interp(r[0], r[1], r[2], end, s, &lat, &lon);
            lon = lon_near(lon, r[1] + s * (end - r[1]));
            if (!NEAR(geo_distance_m(r[0], r[1], lat, lon), total * s, 1.0) ||
                !NEAR(lon, last, 5.0)) valid = 0;
            last = lon;
        }
        CHECK(valid && NEAR(last, end, 1e-9), "world route %u stays continuous and evenly spaced", i);
    }
    CHECK(lon_near(-179, 179) == 181 && lon_near(179, -179) == -181, "wrap across both date-line edges");
}

static void test_destinations(const char *root, int with_overlay) {
    int n, index;
    char *saved;
    const Destination *list, *dest;
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/travel-%s/", root, with_overlay ? "overlay" : "public");
    CHECK(app_load_data() == 0, "load destination fixtures");
    list = travel_destinations(&n);
    CHECK(n == 4 + 2 * with_overlay, "one linked campus and all destination types (%d)", n);
    CHECK(list[0].category == (with_overlay ? CAT_HOME : CAT_UNI), "category order");
    CHECK(app_zone_by_id("campus_lidar") < 0 && travel_destination_by_id("campus_lidar") < 0,
          "preview-only campus starts hidden");
    dest = travel_destination(travel_destination_by_id("marker"));
    CHECK(dest && dest->zone == -1 && dest->region == -1 &&
          dest->marker_color == 0xff563412u && NEAR(dest->airport_lat, 40.5, 1e-9) &&
          NEAR(dest->airport_lon, 177.5, 1e-9), "marker-only university with data-supplied airport");
    dest = travel_destination(travel_destination_by_id("region"));
    CHECK(dest && dest->zone == -1 && dest->region == app_region_by_id("u_region") && dest->region >= 0,
          "region-only university");
    index = travel_destination_by_id("zone");
    dest = travel_destination(index);
    CHECK(dest && dest->zone == app_zone_by_id("u_zone") && dest->zone >= 0 &&
          dest->region == app_region_by_id("testregion") && travel_destination_by_id("u_zone") == index,
          "linked zone and its region, with zone-id alias");
    {
        float spawn[3];
        double lat, lon, x, y;
        int region = app_region_by_id("testregion");
        int lite = app_zone_by_id("u_zone");
        int marker = travel_destination_by_id("marker");
        TravelOrigin origin;
        const double *bounds = g_app.regions[region].tile_bounds;
        geo_to_tile(10, -10, 16, &x, &y);
        CHECK(NEAR(bounds[0] * 65536, x, 1e-8) && NEAR(bounds[1] * 65536, y, 1e-8),
              "metadata stores normalized northwest Mercator corner");
        geo_to_tile(-10, 10, 16, &x, &y);
        CHECK(NEAR(bounds[2] * 65536, x, 1e-8) && NEAR(bounds[3] * 65536, y, 1e-8),
              "metadata stores normalized southeast Mercator corner");
        CHECK(g_app.nregions == 2 + with_overlay && !g_app.regions[region].priv &&
              g_app.zones[lite].region == g_app.uni[2].region,
              "public region wins independently of lookup caller");
        CHECK(!app_zone_arrival(lite, spawn, &lat, &lon) &&
              spawn[0] == 8.5f && spawn[1] == -3 && spawn[2] == 47,
              "lite campus arrives at the generated walkable spawn with authored yaw");
        g_app.fix.valid = 1;
        g_app.fix.lat = 0;
        g_app.fix.lon = 0;
        origin = travel_origin(-1, 40, 178.001, marker, 40, 178);
        CHECK(origin.index == marker && origin.lat == 40 && origin.lon == 178,
              "depart from the map-only arrival despite a fixed GPS elsewhere");
        origin = travel_origin(lite, 0, 0, -1, 0, 0);
        CHECK(origin.index == index && origin.lat > 1 && origin.lon > 2,
              "depart from the active remote campus despite a fixed GPS elsewhere");
    }
    dest = travel_destination(travel_destination_by_id("campus"));
    CHECK(dest && !strcmp(dest->name, "campus"), "a public id keeps its public zone (the overlay can't shadow it)");
    {
        int i, nl = 0;
        for (i = 0; i < g_app.nlm; i++) nl += g_app.lm[i].src != LM_UNI;
        CHECK(nl == 1 + with_overlay, "merge landmarks when overlay exists (%d)", nl);
    }
    if (!with_overlay) return;
    dest = travel_destination(travel_destination_by_id("test-home"));
    CHECK(dest && dest->category == CAT_HOME && !strcmp(dest->where, "Synthetic Region") &&
          dest->region == app_region_by_id("private-test") && dest->region >= 0 &&
          NEAR(dest->lat, 10.5, 1e-9) && NEAR(dest->airport_lon, 21.0, 1e-9), "private home and airport fallback");
    CHECK(dest && dest->zone >= 0 && !strncmp(g_app.zones[dest->zone].dir, "private/zones/", 14),
          "overlay zone assets resolve under private");
    index = app_region_by_id("private-test");
    CHECK(index >= 0 && !strcmp(g_app.regions[index].dir, "private/regions/private-test/"),
          "overlay region assets resolve under private");
    CHECK(app_save_landmarks() == 0, "save public landmarks");
    saved = plat_load_file(app_path("landmarks.json"), NULL);
    CHECK(saved && strstr(saved, "Public POI") && !strstr(saved, "Overlay POI"), "private landmarks never saved publicly");
    if (saved) plat_free_aligned(saved);
}

static void test_travel_only(const char *root) {
    Dest picker[MAX_DESTS];
    int zi, home, n, i, campus_rows = 0, home_rows = 0;
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/travel-overlay/", root);
    config_preview_parse(&g_app.cfg, "campus_lidar");
    CHECK(app_load_data() == 0, "load travel-only zones");
    zi = app_zone_by_id("campus_lidar");
    home = app_zone_by_id("home_lidar");
    CHECK(zi >= 0 && app_zone_at(0, 0) == app_zone_by_id("campus") &&
          app_zone_in_region(app_region_by_id("testregion")) == app_zone_by_id("campus"),
          "GPS and region entry skip the overlapping preview campus");
    CHECK(home >= 0 && app_zone_at(10, 20) == app_zone_by_id("test-home") &&
          app_zone_at(10.5, 20.5) < 0 && app_zone_in_region(app_region_by_id("private-test")) == app_zone_by_id("test-home"),
          "GPS and region entry skip the overlapping home and travel-only region");
    n = dest_list(picker, MAX_DESTS);
    for (i = 0; i < n; i++) {
        const Dest *d = &picker[i];
        if (!strcmp(d->id, "campus_lidar")) {
            campus_rows++;
            CHECK(d->zone == zi && d->cat == CAT_UNI && !strcmp(d->name, "Campus (LiDAR method)"),
                  "preview campus is its own Universities destination");
        } else if (!strcmp(d->id, "home_lidar")) {
            home_rows++;
            CHECK(d->zone == home && d->cat == CAT_HOME && !strcmp(d->name, "Synthetic LiDAR Home, Example"),
                  "private LiDAR home preserves its configured name");
        }
    }
    CHECK(campus_rows == 1 && home_rows == 1, "picker lists each travel-only variant once");
}

static void test_regions(void) {
    /* paloalto, a big bay-area box that contains it, and two synthetic boxes (Denver, Orlando) */
    static const double b[4][4] = {{-122.205, 37.385, -122.095, 37.47}, {-123.0, 37.0, -121.5, 38.2},
                                   {-105.1, 39.65, -104.85, 39.85}, {-81.45, 28.4, -81.25, 28.65}};
    CHECK(region_pick(b, 4, 37.4274, -122.1702) == 0, "smallest containing region wins");
    CHECK(region_pick(b, 4, 37.8, -122.4) == 1, "big region when outside the small one");
    CHECK(region_pick(b, 4, 39.75, -104.99) == 2, "denver box");
    CHECK(region_pick(b, 4, 28.54, -81.38) == 3, "orlando box");
    CHECK(region_pick(b, 4, 35.0, -100.0) == -1, "no region in Texas");
    CHECK(region_nearest(b, 4, 35.0, -100.0) == 2, "nearest to the panhandle is Denver (%d)", region_nearest(b, 4, 35.0, -100.0));
    CHECK(region_nearest(b, 4, 30.3, -81.6) == 3, "nearest to Jacksonville is Orlando");
    CHECK(region_nearest(b, 4, 39.75, -104.99) == 2, "inside = nearest");
    CHECK(region_pick(b, 0, 0, 0) == -1 && region_nearest(b, 0, 0, 0) == -1, "no regions");
}

static void test_polar_transition(void) {
    FlightPolarCut cut = flight_polar_cut(60, 0, 60, 180);
    float s, fade, last = 0, last_fade = 0;
    double lat, lon, last_lon = 0;
    int i, jumps = 0;
    CHECK(cut.before > 0.4f && cut.before < 0.5f && cut.after > 0.5f && cut.after < 0.6f,
          "northern crossing is bracketed before and after the pole");
    for (i = 0; i <= 600; i++) {
        s = flight_polar_sample(cut, i / 600.0f, &fade);
        gc_interp(60, 0, 60, 180, s, &lat, &lon);
        if (i && fabs(lon_near(lon, last_lon) - last_lon) > 90) {
            CHECK(fade == 1 && last_fade == 1, "longitude discontinuity is fully hidden");
            jumps++;
        }
        CHECK(s >= last && lat <= 86.0001, "visible route samples stay below the polar cap");
        last = s;
        last_fade = fade;
        last_lon = lon;
    }
    CHECK(jumps == 1 && s == 1 && fade == 0, "one transition and original endpoints preserved");
    cut = flight_polar_cut(-64, 10, -62, -169.5);
    CHECK(cut.before < cut.after, "near-pole southern crossing also fades");
    cut = flight_polar_cut(45, 179, 46, -179);
    CHECK(flight_polar_sample(cut, 0.5f, &fade) == 0.5f && fade == 0, "ordinary date-line crossing is continuous");
}

static void test_flight(void) {
    float s, alt, pitch, last = -1, t, maxalt = 0;
    int ph, mono = 1, phases = 0, lastph = -1;
    double la, lo;
    for (t = 0; t <= FLIGHT_SECONDS + 1; t += 0.05f) {
        ph = flight_profile(t, &s, &alt, &pitch);
        if (s < last - 1e-6f) mono = 0;
        last = s;
        if (alt > maxalt) maxalt = alt;
        if (ph != lastph) { phases++; lastph = ph; }
    }
    CHECK(mono, "route fraction never goes backwards");
    CHECK(NEAR(last, 1, 1e-5), "lands at the destination (%f)", last);
    CHECK(phases == 5, "takeoff, climb, cruise, descent, landed (%d)", phases);
    CHECK(NEAR(maxalt, 1, 1e-3), "reaches cruise");
    flight_profile(0, &s, &alt, &pitch);
    CHECK(s == 0 && alt == 0, "starts on the runway");
    flight_profile(0.8f, &s, &alt, &pitch);
    CHECK(alt == 0 && s > 0 && s < 0.02f, "takeoff roll on the ground");
    flight_profile(8, &s, &alt, &pitch);
    CHECK(alt == 1 && pitch == 0, "level cruise");
    flight_profile(FLIGHT_SECONDS, &s, &alt, &pitch);
    CHECK(alt < 0.01f, "touched down");
    CHECK(FLIGHT_SECONDS >= 12 && FLIGHT_SECONDS <= 18, "12-18 s flight");
    /* plane scale: true size on the runway, cruise size from mid-climb, growing smoothly */
    CHECK(flight_scale(0, 0.07f) == 0.07f && flight_scale(1, 0.07f) == 1.0f, "scale: ground and cruise");
    {
        float k, lastk = 0.07f, a;
        int smooth = 1;
        for (a = 0; a <= 1.0001f; a += 0.01f) {
            k = flight_scale(a, 0.07f);
            if (k < lastk || k - lastk > 0.05f) smooth = 0;
            lastk = k;
        }
        CHECK(smooth, "scale grows monotonically without jumps");
    }
    {   /* runway-scale ground runs for a long route, a typical one, and the shortest (run clamped) */
        static float tab[FLIGHT_TAB_N];
        static const float runs[] = {0.001f, 0.026f, 0.15f, 0.4f};
        unsigned r;
        for (r = 0; r < sizeof(runs) / sizeof(runs[0]); r++) {
            float run = fminf(runs[r], FLIGHT_RUN_MAX), last_s = 0, last_v = 0, s2, v, jump = 0;
            int mono = 1;
            flight_route_table(runs[r], runs[r], tab);
            for (t = 0.01f; t <= FLIGHT_STOP_T + 0.5f; t += 0.01f) {
                s2 = flight_route_at(tab, t);
                v = (s2 - last_s) / 0.01f / run;   /* runway lengths per second */
                if (s2 < last_s) mono = 0;
                if (t > 0.05f && fabsf(v - last_v) > jump) jump = fabsf(v - last_v);
                last_s = s2; last_v = v;
            }
            CHECK(mono && flight_route_at(tab, 0) == 0 && flight_route_at(tab, FLIGHT_STOP_T) == 1,
                  "route run %.3f: monotonic from the start to the stop point", runs[r]);
            CHECK(NEAR(flight_route_at(tab, FLIGHT_LIFT_T) / run, FLIGHT_LIFT, 0.003),
                  "route run %.3f: lifts off %.3f runway lengths down the strip", runs[r], flight_route_at(tab, FLIGHT_LIFT_T) / run);
            CHECK(NEAR((1 - flight_route_at(tab, FLIGHT_TOUCH_T)) / run, FLIGHT_ROLLOUT, 0.01),
                  "route run %.3f: touches down %.3f runway lengths before the stop", runs[r], (1 - flight_route_at(tab, FLIGHT_TOUCH_T)) / run);
            CHECK(FLIGHT_RW_START + FLIGHT_LIFT < 1 && FLIGHT_RW_STOP - FLIGHT_ROLLOUT > 0, "lift-off and touchdown over the runway");
            CHECK(NEAR(flight_route_at(tab, 1.0f) / run, 0.5f * 2 * FLIGHT_LIFT / (FLIGHT_LIFT_T * FLIGHT_LIFT_T), 0.003),
                  "route run %.3f: same take-off roll for any route length", runs[r]);
            CHECK(jump < 0.02f / run + 0.5f, "route run %.3f: no speed jumps (%.3f)", runs[r], jump);
        }
    }
    CHECK(airport_lookup("ORD", NULL, &la, &lo) && NEAR(la, 41.97, 0.05), "ORD airport");
    CHECK(airport_lookup("MCO", NULL, &la, &lo) && airport_lookup("SFO", NULL, &la, &lo), "MCO/SFO airports");
    CHECK(!airport_lookup("XYZ", NULL, &la, &lo) && !airport_lookup(NULL, NULL, &la, &lo), "unknown airport");
    CHECK(airport_lookup("XYZ", (double[]){10, 120}, &la, &lo) && la == 10 && lo == 120, "airport data fallback");
    CHECK(!airport_lookup("XYZ", (double[]){NAN, 120}, &la, &lo), "invalid airport coordinates rejected");
    CHECK(airport_lookup("SFO", (double[]){10, 120}, &la, &lo) && NEAR(la, 37.6189, 1e-9),
          "built-in airport takes precedence");
}

/* Replay a sim route through the filter like main.c does (5 Hz fixes, 60 Hz smooth_tick) and compare
 * the displayed position with the noise-free track. */
static void test_sim_route(const char *gpx) {
    char st[64];
    SmoothFix s;
    GpsFix f;
    double now, sum = 0, worst = 0, last_poll = -1, prev_lat = 0, prev_lon = 0, maxstep = 0;
    int n = 0, i, over3 = 0;
    if (gpssim_start(gpx, 0, 1.4f, st, sizeof(st)) != 0) { printf("  (no %s, sim route test skipped)\n", gpx); return; }
    {   /* the route: closed loop, points <= 8.5 m apart */
        double L = gpssim_length_m(), la0, lo0, la1, lo1, d;
        gpssim_track_at(0, &la0, &lo0);
        gpssim_track_at(L - 0.01, &la1, &lo1);
        CHECK(geo_distance_m(la0, lo0, la1, lo1) < 1.0, "%s is a closed loop", gpx);
        for (d = 0; d < L; d += 4) {
            gpssim_track_at(d, &la1, &lo1);
            if (d > 0 && geo_distance_m(la0, lo0, la1, lo1) > maxstep) maxstep = geo_distance_m(la0, lo0, la1, lo1);
            la0 = la1; lo0 = lo1;
        }
        CHECK(maxstep < 4.2, "route has no jumps (%.1f m per 4 m)", maxstep);
    }
    smooth_reset(&s);
    for (i = 0; i < 60 * 600; i++) {   /* 10 minutes */
        now = i / 60.0;
        if (last_poll < 0 || now - last_poll >= 0.2) {
            last_poll = now;
            if (gpssim_poll(now, &f)) { f.timestamp = now; smooth_update(&s, &f, 0.35f); }
        }
        smooth_tick(&s, now);
        if (now > 5) {   /* after the filter settles */
            double la, lo, e, step;
            gpssim_track_at(now * 1.4, &la, &lo);
            e = geo_distance_m(s.lat, s.lon, la, lo);
            sum += e; n++;
            if (e > worst) worst = e;
            if (e > 3) over3++;
            step = geo_distance_m(s.lat, s.lon, prev_lat, prev_lon);
            CHECK(step < 0.2, "dot moves smoothly (%.2f m in one frame at %.1f s)", step, now);
        }
        prev_lat = s.lat; prev_lon = s.lon;
    }
    printf("  sim %s: shown position vs true track over 10 min: mean %.2f m, max %.2f m, >3 m %.1f%%\n", gpx, sum / n,
           worst, 100.0 * over3 / n);
    CHECK(sum / n < 1.5, "mean tracking error %.2f m", sum / n);
    CHECK(worst < 5.0, "max tracking error %.2f m", worst);
    CHECK(over3 < n / 50, "rarely more than 3 m off (%d/%d)", over3, n);
    gpssim_stop();
}

/* Review fixes: NaN/inf inputs must never reach map or physics state. */
static void test_robustness(const char *test_data) {
    double tx, ty, d;
    char st[64], path[512];
    GpsFix f;
    Config c;
    FILE *fp;
    int fd, i, ok = 1;
    d = geo_distance_m(0.08, 0, -0.08, 180);
    CHECK(d == d && NEAR(d / 1000, 20015, 5), "antipode distance %f", d);
    geo_to_tile(-90, 0, 10, &tx, &ty);
    CHECK(tx == tx && ty == ty && ty <= 1024 && ty >= 0, "south pole clamps to the tile range (%f)", ty);
    geo_to_tile(90, 0, 10, &tx, &ty);
    CHECK(ty >= 0 && ty < 1, "north pole clamps (%f)", ty);
    geo_to_tile(0.0 / 0.0, 0, 10, &tx, &ty);
    CHECK(ty == ty, "NaN latitude stays finite");
    /* a GPX with two identical points: stationary fix, never NaN */
    snprintf(path, sizeof(path), "%s/pspnav_test_XXXXXX", test_data);
    fd = mkstemp(path);
    fp = fd >= 0 ? fdopen(fd, "w") : NULL;
    if (fp) {
        fprintf(fp, "<gpx><trkpt lat=\"37.4\" lon=\"-122.1\"/><trkpt lat=\"37.4\" lon=\"-122.1\"/>"
                    "<trkpt lat=\"nan\" lon=\"inf\"/><trkpt lat=\"95\" lon=\"0\"/></gpx>");
        fclose(fp);
        CHECK(gpssim_start(path, 0, 1.4f, st, sizeof(st)) == 0, "stationary track accepted");
        for (i = 0; i < 5; i++) {
            if (!gpssim_poll(i * 0.2, &f) || !(f.lat == f.lat) || !(f.lon == f.lon) || fabs(f.lat - 37.4) > 1e-3) ok = 0;
        }
        CHECK(ok, "stationary track gives a finite fix at the point");
        gpssim_stop();
        /* bad tunables keep their defaults */
        fp = fopen(path, "w");
        fprintf(fp, "[game]\nzip_speed = inf\ngravity = nan\nwalk_speed = -3\nbike_speed = 1e30\njump_speed = 7\n[gps]\nsmoothing = nan\n");
        fclose(fp);
        config_defaults(&c);
        config_load(&c, path);
        CHECK(c.tun.zip_speed == c.tun.zip_speed && c.tun.zip_speed < 1000, "zip_speed = inf rejected (%f)", c.tun.zip_speed);
        CHECK(c.tun.gravity == c.tun.gravity && c.tun.gravity > 0, "gravity = nan rejected");
        CHECK(c.walk_speed > 0 && c.tun.bike_speed < 1000, "negative / huge speeds rejected");
        CHECK(NEAR(c.tun.jump_speed, 7, 1e-6), "valid tunable kept");
        CHECK(c.smoothing == c.smoothing, "smoothing = nan rejected");
        remove(path);
    }
}

static void test_ground_colors(const char *data) {
    FlightMap map = {0};
    static uint8_t test_grid[4 + FLIGHT_BIOME_COLS * FLIGHT_BIOME_ROWS];
    static const uint8_t cities[] = {'P', 'N', 'C', '1', 0x00, 0xc0, 0x00, 0x14, 3, 0};
    char path[512];
    size_t size;
    uint8_t *bytes;
    uint32_t kansas, sahara, antarctica, mojave, iowa, greenland, band;
    double lat, lon, miles;
    int loaded;

    snprintf(path, sizeof(path), "%s/world/world.bin", data);
    bytes = plat_load_file(path, &size);
    loaded = bytes && flight_map_decode(&map, bytes, size, NULL, 0) == 0;
    CHECK(loaded, "decode the shipped PNWM flight map");
    if (!loaded) {
        if (bytes) plat_free_aligned(bytes);
        return;
    }

    CHECK(flight_map_color_at(&map, 0, -150) == FLIGHT_WATER, "mid-Pacific is blue water");
    CHECK(flight_map_color_at(&map, 47.6, -87) == FLIGHT_WATER, "Lake Superior is blue water");
    kansas = flight_map_color_at(&map, 38.5, -98);
    CHECK(kansas != FLIGHT_WATER && ((kansas >> 8) & 255) > (kansas & 255), "central Kansas is green land");
    CHECK(flight_map_color_at(&map, 38.5, 262) == kansas, "Kansas land colour wraps at the date line");
    sahara = flight_map_color_at(&map, 27, 15);
    CHECK(sahara != FLIGHT_WATER && (sahara & 255) > ((sahara >> 8) & 255), "the Sahara is tan land");
    antarctica = flight_map_color_at(&map, -84, 40);
    CHECK(antarctica != FLIGHT_WATER && (antarctica & 255) > 220, "Antarctica has pale ice tint");

    mojave = flight_map_color_at(&map, 35.2, -116.1);
    iowa = flight_map_color_at(&map, 42.4, -93.5);
    greenland = flight_map_color_at(&map, 72.5, -42.2);
    CHECK((mojave & 255) > ((mojave >> 8) & 255) + 20, "Mojave fallback is arid");
    CHECK(((iowa >> 8) & 255) > (iowa & 255) && iowa != kansas, "Iowa farmland has varied green tones");
    CHECK((greenland & 255) > 220, "Greenland interior is ice");

    /* Reproduce the SJC–IND band viewpoint used in the GL capture. */
    miles = geo_distance_m(37.3626, -121.9291, 39.7173, -86.2944) / 1609.344;
    gc_interp(37.3626, -121.9291, 39.7173, -86.2944, 1880 / miles, &lat, &lon);
    band = flight_map_color_at(&map, lat, lon);
    CHECK(band != FLIGHT_WATER && (band & 255) < 160, "the 1,880-mile sample is green inland ground");
    CHECK(!map.lv, "independent v2 coastlines never reach the flight draw pass");

    memcpy(test_grid, "PNB1", 4);
    test_grid[4 + 54 * 360 + 63] = FLIGHT_BIOME_ARID;
    test_grid[4 + 47 * 360 + 86] = FLIGHT_BIOME_FARM;
    test_grid[4 + 17 * 360 + 137] = FLIGHT_BIOME_ICE;
    CHECK(flight_biome_at(test_grid, sizeof(test_grid), 35.2, -116.1) == FLIGHT_BIOME_ARID, "Mojave raster lookup");
    CHECK(flight_biome_at(test_grid, sizeof(test_grid), 42.4, -93.5) == FLIGHT_BIOME_FARM, "Iowa raster lookup");
    CHECK(flight_biome_at(test_grid, sizeof(test_grid), 72.5, 317.8) == FLIGHT_BIOME_ICE, "wrapped Greenland raster lookup");
    memset(test_grid + 4, FLIGHT_BIOME_FOREST, sizeof(test_grid) - 4);
    CHECK(flight_map_decode(&map, bytes, size, test_grid, sizeof(test_grid)) == 0, "decode flight with a biome asset");
    CHECK((flight_map_color_at(&map, 42.4, -93.5) & 255) == 55, "cached flight vertices use the decoded raster");
    CHECK(flight_map_decode_cities(&map, cities, sizeof(cities)) == 0 && map.city_count == 1 &&
          map.cities[0].x == -1024 && map.cities[0].z == -400 && map.cities[0].size == 3,
          "baked city size and coordinates survive projection");
    CHECK(flight_map_decode_cities(&map, cities, sizeof(cities) - 1) != 0 && !map.city_count,
          "truncated city asset leaves the light pass empty");
    plat_free_aligned(bytes);
    flight_map_free(&map);

    /* the shipped land-cover and city sidecars (tools/build_world.py, MODIS 2012 + Natural Earth 1:50m) */
    snprintf(path, sizeof(path), "%s/world/biomes.bin", data);
    bytes = plat_load_file(path, &size);
    if (bytes) {
        CHECK(flight_biome_at(bytes, size, 35.2, -116.1) == FLIGHT_BIOME_ARID, "shipped biomes: Mojave is arid");
        CHECK(flight_biome_at(bytes, size, 42.4, -93.5) == FLIGHT_BIOME_FARM, "shipped biomes: Iowa is farmland");
        CHECK(flight_biome_at(bytes, size, 39.5, -106.5) == FLIGHT_BIOME_FOREST, "shipped biomes: Colorado Rockies are forest");
        CHECK(flight_biome_at(bytes, size, 72.5, -42.2) == FLIGHT_BIOME_ICE, "shipped biomes: Greenland is ice");
        CHECK(flight_biome_at(bytes, size, -4.5, -62.5) == FLIGHT_BIOME_FOREST, "shipped biomes: Amazon is forest");
        plat_free_aligned(bytes);
    }
    snprintf(path, sizeof(path), "%s/world/places.bin", data);
    bytes = plat_load_file(path, &size);
    if (bytes) {
        FlightMap all = {0};
        int us = 0, i;
        all.xmin = -180; all.xmax = 180; all.ymin = -90; all.ymax = 90;
        CHECK(flight_map_decode_cities(&all, bytes, size) == 0 && all.city_count > 500, "shipped city lights decode (%d)", all.city_count);
        for (i = 0; i < all.city_count; i++)
            if (all.cities[i].x > -125 * FLIGHT_X_DEG && all.cities[i].x < -66 * FLIGHT_X_DEG &&
                all.cities[i].z > -50 * FLIGHT_Z_DEG && all.cities[i].z < -24 * FLIGHT_Z_DEG) us++;
        CHECK(us >= 60, "shipped city lights cover the contiguous US (%d)", us);
        plat_free_aligned(bytes);
    }
}

void test_travel_all(const char *test_data, const char *real_data) {
    test_robustness(test_data);
    char p[512];
    test_great_circle();
    test_world_routes();
    test_destinations(test_data, 0);
    test_destinations(test_data, 1);
    test_travel_only(test_data);
    test_regions();
    test_flight();
    test_polar_transition();
    test_ground_colors(real_data ? real_data : test_data);
    if (real_data) {
        snprintf(p, sizeof(p), "%s/sim/stanford.gpx", real_data);
        test_sim_route(p);
    }
}
