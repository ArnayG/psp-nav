/* Tests: great-circle interpolation, region choice, flight timeline, sim routes + GPS smoothing. */
#include "../src/travel/tmath.h"
#include "../src/travel/destinations.h"
#include "../src/app.h"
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
    CHECK(n == 4 + with_overlay, "one linked campus and all destination types (%d)", n);
    CHECK(list[0].category == (with_overlay ? CAT_HOME : CAT_UNI), "category order");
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

void test_travel_all(const char *test_data, const char *real_data) {
    test_robustness(test_data);
    char p[512];
    test_great_circle();
    test_world_routes();
    test_destinations(test_data, 0);
    test_destinations(test_data, 1);
    test_regions();
    test_flight();
    if (real_data) {
        snprintf(p, sizeof(p), "%s/sim/stanford.gpx", real_data);
        test_sim_route(p);
    }
}
