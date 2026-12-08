#include "../src/app.h"
#include "../src/data/textures.h"
#include "../src/travel/destinations.h"
#include "../src/travel/tmath.h"
#include "../src/ui/picker.h"
#include "../src/ui/draw2d.h"
#include "../src/platform/psp/draw_account.h"
#include "../src/world3d/daylight.h"
#include "../src/world3d/mesh.h"
#include "../src/world3d/nightlights.h"
#include "../src/world3d/vehicle.h"
#include "../src/world3d/wrender.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

static int passed, failed;
#define CHECK(c, ...) do { if (c) passed++; else { failed++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define NEAR(a, b, eps) (fabs((double)(a) - (double)(b)) <= (eps))

static const VehiclePose origin = {{0, 0, 0}, 0, 0, 0};
static const PEnv flat = {0};

static float random_unit(uint32_t *state) {
    *state = *state * UINT32_C(1664525) + UINT32_C(1013904223);
    return (float)(*state >> 8) / 16777216.0f;
}

static int vehicle_is_finite(const Vehicle *v) {
    const float state[] = {
        v->pose.pos[0], v->pose.pos[1], v->pose.pos[2], v->pose.yaw_deg,
        v->pose.pitch_deg, v->pose.roll_deg, v->vx, v->vz, v->accumulator,
        v->yaw_rate, v->rpm, v->shift_timer, v->throttle_out, v->drift, v->spin,
        v->accel_long, v->accel_lat, v->impact, vehicle_speed(v),
    };
    unsigned i;
    for (i = 0; i < sizeof(state) / sizeof(state[0]); i++)
        if (!isfinite(state[i])) return 0;
    for (i = 0; i < MODEL_WHEELS; i++) {
        const VehicleWheel *w = &v->wheels[i];
        if (!isfinite(w->centre[0]) || !isfinite(w->centre[1]) || !isfinite(w->centre[2]) ||
            !isfinite(w->spin_deg) || !isfinite(w->steer_deg)) return 0;
    }
    return 1;
}

static void test_vehicle_stability(const RuntimeModel *model, const VehicleProfile *profile) {
    Vehicle v;
    VehicleInput input = {0};
    uint32_t seed = UINT32_C(0x52c2de75);
    double elapsed = 0, simulated = 0;
    int frame, spikes = 0;
    const char *mode = profile ? profile->id : "arcade";
    vehicle_init(&v, model, &origin, &flat);
    if (profile) vehicle_set_profile(&v, profile);
    for (frame = 0; simulated < 600.0 + VEHICLE_DT; frame++) {
        float dt = 0.004f + 0.046f * random_unit(&seed);
        if (frame % 127 == 0) {
            dt = 0.25f;
            spikes++;
        }
        /* Hold randomly chosen inputs long enough to build speed and lateral slip. */
        if (frame % 31 == 0) {
            float pedal = random_unit(&seed);
            input.throttle = pedal > 0.35f ? random_unit(&seed) : 0;
            input.brake = pedal < 0.25f ? random_unit(&seed) : 0;
            input.steer = 2 * random_unit(&seed) - 1;
            input.handbrake = random_unit(&seed) < 0.15f;
        }
        vehicle_step(&v, dt, &input, &flat);
        if (!vehicle_is_finite(&v)) {
            CHECK(0, "%s nonfinite state on frame %d at %.3f s (dt %.3f)", mode, frame, elapsed, dt);
            return;
        }
        elapsed += dt;
        /* Large frames contribute at most eight fixed ticks to the simulation. */
        simulated += fminf(dt, 8 * VEHICLE_DT);
    }
    CHECK(spikes > 100, "%s stays finite for %.2f simulated seconds, including %d dt spikes",
          mode, simulated, spikes);
}

static void step_ticks(Vehicle *v, const VehicleInput *input, int ticks) {
    int i;
    for (i = 0; i < ticks; i++) vehicle_step(v, VEHICLE_DT, input, &flat);
}

static void test_reverse(const RuntimeModel *m) {
    const VehicleInput brake = {0, 1, 0, 0}, gas = {1, 0, 0, 0}, turn = {0, 1, 1, 0};
    Vehicle v, turning;
    float z;
    vehicle_init(&v, m, &origin, &flat);
    v.vz = -8;
    step_ticks(&v, &brake, 20);
    CHECK(v.vz < -4 && v.vz > -8 && v.pose.pos[2] < 0, "brake first slows forward motion");
    z = v.pose.pos[2];
    step_ticks(&v, &brake, 600);
    CHECK(v.vz > 5.8f && v.vz <= 6.01f && v.pose.pos[2] > z + 20, "held brake backs up at limited speed");
    turning = v;
    step_ticks(&turning, &turn, 15);
    CHECK(remainderf(turning.pose.yaw_deg, 360) < -5, "right steer turns the nose left in reverse");
    step_ticks(&v, &gas, 20);
    CHECK(v.vz > 0 && v.vz < 5, "throttle slows reverse motion before moving forward");
    step_ticks(&v, &gas, 180);
    CHECK(v.vz < -2, "continued throttle returns to forward motion");
}

static void test_handbrake_yaw(const RuntimeModel *m) {
    int dir;
    for (dir = -1; dir <= 1; dir += 2) {
        const VehicleInput steer = {0, 0, (float)dir, 0}, handbrake = {0, 0, (float)dir, 1};
        Vehicle normal, slide;
        float normal_yaw, slide_yaw;
        vehicle_init(&normal, m, &origin, &flat);
        normal.vz = -16;
        slide = normal;
        step_ticks(&normal, &steer, 12);
        step_ticks(&slide, &handbrake, 12);
        normal_yaw = dir * remainderf(normal.pose.yaw_deg, 360);
        slide_yaw = dir * remainderf(slide.pose.yaw_deg, 360);
        CHECK(normal_yaw > 0 && slide_yaw > normal_yaw + 0.5f,
              "handbrake amplifies steering yaw for direction %d (%.2f vs %.2f deg)", dir, slide_yaw, normal_yaw);
    }
}

static void test_wall_exit(const RuntimeModel *m) {
    const VehiclePose start = {{10, 0, 20}, 90, 0, 0};
    float open[3], point[3], x, z, wall_x, wall_z;
    float ring[8];
    PRing wall;
    const PRing *walls[] = {&wall};
    const PEnv env = {.rings = walls, .nrings = 1};
    Vehicle v;
    vehicle_init(&v, m, &start, &flat);
    if (!vehicle_exit_point(&v, &flat, open)) {
        CHECK(0, "open ground allows an exit for the rotated vehicle");
        return;
    }
    /* The wall misses the preferred point itself but intersects the player's radius. */
    wall_x = open[0] + 0.3f;
    wall_z = open[2] - 0.15f;
    memcpy(ring, (float[]){wall_x, wall_z, wall_x + 0.2f, wall_z,
                           wall_x + 0.2f, wall_z + 0.3f, wall_x, wall_z + 0.3f}, sizeof(ring));
    wall = (PRing){ring, 4, 0, 0, wall_x, wall_z, wall_x + 0.2f, wall_z + 0.3f};
    x = open[0]; z = open[2];
    CHECK(!phys_solid(&env, x, open[1] + 0.01f, z) &&
          phys_collide(&env, &x, &z, open[1], PHYS_RADIUS, NULL, NULL), "wall requires radius clearance");
    if (!vehicle_exit_point(&v, &env, point)) {
        CHECK(0, "rotated vehicle has space to exit beside the wall");
        return;
    }
    x = point[0]; z = point[2];
    CHECK(NEAR(point[1], 0, 0.001) && (z - start.pos[2]) * (open[2] - start.pos[2]) > 0 &&
          hypotf(x - open[0], z - open[2]) > 0.1f &&
          !phys_solid(&env, x, point[1] + 0.01f, z) &&
          !phys_collide(&env, &x, &z, point[1], PHYS_RADIUS, NULL, NULL),
          "fallback exit is on the driver side with clear feet and player radius");
}

static void test_vehicles(void) {
    RuntimeModel model;
    VehicleProfiles profiles;
    const char *error = NULL;
    if (model_load(&model, "data/models/mercedes_190d.pnmd", &error) != 0) {
        CHECK(0, "load vehicle model: %s", error ? error : "unknown error");
        return;
    }
    test_vehicle_stability(&model, NULL);
    if (vprofile_load(&profiles, "data/models/vehicles.json") > 0)
        test_vehicle_stability(&model, vprofile_find(&profiles, "mercedes_190d"));
    else CHECK(0, "load handling profiles");
    test_reverse(&model);
    test_handbrake_yaw(&model);
    test_wall_exit(&model);
    model_close(&model);
}

static void test_destinations(const char *dir) {
    static Dest rows[MAX_DESTS];
    static const int leading_zones[] = {1, 4, -1, 2, 3, 0};
    static const int leading_groups[] = {CAT_HOME, CAT_HOME, CAT_UNI, CAT_UNI, CAT_UNI, CAT_OTHER};
    int n, i, linked_rows = 0;
    memset(&g_app, 0, sizeof(g_app));
    snprintf(g_app.data_dir, sizeof(g_app.data_dir), "%s/", dir);
    CHECK(app_load_data() == 0 && g_app.nzones == 80 && g_app.nregions == 0 && g_app.nuni == 2,
          "80 public zones and empty private overlay load (%s)", g_app.error);
    n = dest_list(rows, MAX_DESTS);
    CHECK(n == 81, "all 80 zones and one map-only university reach the picker (%d rows)", n);
    if (n != 81) return;
    for (i = 0; i < n; i++) {
        int zone = i < 6 ? leading_zones[i] : i - 1;
        int group = i < 6 ? leading_groups[i] : CAT_OTHER;
        CHECK(rows[i].index == i && rows[i].cat == group && rows[i].zone == zone,
              "row %d has stable category and source order (zone %d, group %d)", i, rows[i].zone, rows[i].cat);
        if (zone >= 0) {
            char key[16];
            snprintf(key, sizeof(key), "zone-%02d", zone);
            CHECK(!g_app.zones[zone].priv && travel_destination_by_id(key) == i,
                  "row %d maps back to public zone %s", i, key);
        }
        linked_rows += rows[i].zone == 2;
    }
    CHECK(!strcmp(rows[0].name, "Zulu") && !strcmp(rows[0].where, "CA") &&
          !strcmp(rows[4].name, "Standalone"), "picker formats zone names after grouping");
    CHECK(linked_rows == 1 && travel_destination_by_id("inside") == 3 &&
          !strcmp(rows[3].name, "Alpha University") && !strcmp(rows[3].abbr, "AU") &&
          rows[3].icon == ICON_UNI && rows[3].color == UINT32_C(0xff563412) &&
          NEAR(rows[3].lat, 10, 1e-9) && NEAR(rows[3].lon, 2, 1e-9),
          "university inside a zone replaces its row and uses the zone arrival point");
    rows[3].index = -10;
    CHECK(dest_list(rows, 3) == 3 && rows[2].index == 2 && rows[3].index == -10,
          "limited picker list returns an unchanged prefix and respects output capacity");
}

static void test_great_circle_edges(void) {
    static const double near_antipodes[][4] = {
        {0, 0, 0, 179.99999},
        {0, 0, 0, -179.99999},
        {32, 44, -31.99999, -136},
    };
    unsigned i;
    int j, dir;
    for (i = 0; i < sizeof(near_antipodes) / sizeof(near_antipodes[0]); i++) {
        const double *r = near_antipodes[i];
        for (j = 1; j < 8; j++) {
            double f = j / 8.0, lat, lon, rev_lat, rev_lon;
            gc_interp(r[0], r[1], r[2], r[3], f, &lat, &lon);
            gc_interp(r[2], r[3], r[0], r[1], 1 - f, &rev_lat, &rev_lon);
            CHECK(isfinite(lat) && isfinite(lon) && NEAR(lat, rev_lat, 1e-6) &&
                  NEAR(remainder(lon - rev_lon, 360), 0, 1e-6),
                  "nearly antipodal route %u agrees in both directions at %.3f", i, f);
            if (i < 2)
                CHECK(NEAR(lat, 0, 1e-8) && NEAR(lon, f * r[3], 1e-6),
                      "equatorial near-antipodes take the shorter arc at %.3f", f);
            else
                CHECK(NEAR(lon, j < 3 ? r[1] : r[3], 1e-6) &&
                      NEAR(lat, j < 3 ? 32 + f * 179.99999 : 148 - f * 179.99999, 1e-6),
                      "near-antipodes on a meridian travel over the north pole at %.3f", f);
        }
    }
    for (j = 0; j <= 8; j++) {
        double lat, lon;
        gc_interp(34.5, -179.5, 34.5, -179.5, j / 8.0, &lat, &lon);
        CHECK(NEAR(lat, 34.5, 1e-10) && NEAR(lon, -179.5, 1e-10),
              "identical endpoints stay fixed at sample %d", j);
    }
    for (dir = -1; dir <= 1; dir += 2) {
        double last = dir * 179.0;
        for (j = 0; j <= 8; j++) {
            double lat, lon, f = j / 8.0;
            gc_interp(0, dir * 179.0, 0, -dir * 179.0, f, &lat, &lon);
            lon = lon_near(lon, last);
            CHECK(NEAR(lat, 0, 1e-9) && NEAR(lon, dir * (179 + 2 * f), 1e-9),
                  "short date-line crossing in direction %d at %.3f (%.9f)", dir, f, lon);
            last = lon;
        }
    }
}

/* Record the renderer submissions and active material without a graphics context. */
static unsigned bound_material, bind_count[PN_MATERIALS + 1];
static int draw_count[3], order[3], submitted, sampled_draws, sampled_count;
static int sampling = 1;
static float sampled_x[3];
static const uint32_t colors[] = {0xff38220c, 0xff432d17, 0xff4e3822};

static void record_triangle(uint32_t color, int n, unsigned material) {
    int i;
    for (i = 0; i < 3 && color != colors[i]; i++) {}
    CHECK(i < 3 && n == 3, "one triangle with its original vertex color (%08x, %d vertices)", color, n);
    if (i >= 3) return;
    CHECK(material == (sampling && i == 1 ? 2u : 0u), "triangle %d draws with material %u", i, material);
    draw_count[i]++;
    if (submitted < 3) order[submitted++] = i;
}

void r_set_model(const float *m) { (void)m; }

static int additive, sky_columns, pool_vertices, halo_vertices;
void r_blend_add(int on) { additive = on; }
void r_blend(int on) { (void)on; }
void r_depth(int on) { (void)on; }
void r_fog(int on, float start, float end, uint32_t abgr) { (void)on; (void)start; (void)end; (void)abgr; }
void d2_begin(void) {}
void d2_flush(void) {}
void d2_rect(float x, float y, float w, float h, uint32_t c) { (void)x; (void)y; (void)w; (void)h; (void)c; }
void d2_tri(float x0, float y0, float x1, float y1, float x2, float y2, uint32_t c) {
    (void)x0; (void)y0; (void)x1; (void)y1; (void)x2; (void)y2; (void)c;
}
void d2_tri3(const float *xy, const uint32_t *c) {
    int i;
    (void)c;
    if (!additive) return;
    for (i = 0; i < 6; i++) CHECK(isfinite(xy[i]), "horizon vertex has valid projection");
    sky_columns++;
}

void r_material_bind(unsigned id) {
    if (id <= PN_MATERIALS) bind_count[id]++;
    bound_material = id;
}

void r_draw_tris(const Vertex *v, int n, int flags) {
    int i;
    (void)flags;
    if (additive) {
        for (i = 0; i < n; i++) {
            if (v[i].y < 1) pool_vertices++;
            else halo_vertices++;
        }
        return;
    }
    record_triangle(v[0].abgr, n, bound_material);
}

int r_draw_material_tris(const TVertex *v, int n) {
    int i;
    sampled_draws += bound_material != 0;
    CHECK(n > 0 && n % 3 == 0, "draw contains complete triangles");
    for (i = 0; i + 2 < n; i += 3) {
        if (bound_material && sampled_count < 3) sampled_x[sampled_count++] = v[i].x;
        record_triangle(v[i].abgr, 3, bound_material);
    }
    return n;
}

void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    CHECK(fmt == MESH_F32, "test renderer receives float plain vertices");
    if (fmt == MESH_F32) r_draw_tris(v, n, 0);
}

int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) {
    CHECK(fmt == MESH_TF32, "test renderer receives float textured vertices");
    return fmt == MESH_TF32 ? r_draw_material_tris(v, n) : 0;
}

static uint64_t test_texture_reader(const char *dir) {
    PntxSet set;
    char path[512];
    uint64_t material_mask = 0;
    void *blob;
    unsigned id, level;
    snprintf(path, sizeof(path), "%s/sparse.ptx", dir);
    blob = ptx_load(&set, path);
    CHECK(blob != NULL, "load sparse PNTX texture set");
    if (!blob) return 0;
    for (id = 1; id <= PN_MATERIALS; id++)
        if (set.material[id].levels) material_mask |= UINT64_C(1) << (id - 1);
    CHECK(material_mask == UINT64_C(2), "only material 2 is present in the sparse set");
    CHECK(set.material[2].bits == 4 && set.material[2].levels == 2, "PNTX decodes 4-bit texture and two mip levels");
    for (level = 0; level < 2 && level < set.material[2].levels; level++) {
        uint32_t rgba[32 * 32];
        unsigned x, y, width = 32 >> level;
        int valid = 1;
        if (set.material[2].mip[level].width != width || set.material[2].mip[level].height != width) {
            CHECK(0, "PNTX mip %u is %ux%u", level, width, width);
            continue;
        }
        ptx_expand(&set.material[2], level, rgba);
        for (y = 0; y < width; y++) {
            for (x = 0; x < width; x++) {
                unsigned index = ((level ? 2 * x + y + 1 : x + 3 * y) % 16);
                uint32_t expected = 0xff000000u | (index << 16) | ((255 - index * 16) << 8) | index * 16;
                if (rgba[y * width + x] != expected) valid = 0;
            }
        }
        CHECK(valid, "PNTX mip %u expands with the expected palette and pixel order", level);
    }
    CHECK(set.mean_rgb[1] == UINT32_C(0xff088778), "sparse fixture mean uses base texels and opaque alpha");
    plat_free_aligned(blob);
    return material_mask;
}

static void test_texture_means(const char *stem) {
    PntxSet set;
    uint32_t companion[PN_MATERIALS];
    char path[512];
    unsigned id;
    void *blob;
    snprintf(path, sizeof(path), "%s.ptx", stem);
    blob = ptx_load(&set, path);
    CHECK(blob != NULL, "load materials from %s", path);
    if (!blob) return;
    for (id = 1; id <= PN_MATERIALS; id++) {
        const PntxMaterial *m = &set.material[id];
        uint32_t expected = 0;
        if (m->levels) {
            uint32_t pixels[128 * 64];
            unsigned shift, n = m->mip[0].width * m->mip[0].height;
            ptx_expand(m, 0, pixels);
            expected = UINT32_C(0xff000000);
            for (shift = 0; shift < 24; shift += 8) {
                unsigned i, sum = 0;
                for (i = 0; i < n; i++) sum += (pixels[i] >> shift) & 255;
                expected |= (uint32_t)lround((double)sum / n) << shift;
            }
        }
        CHECK(set.mean_rgb[id - 1] == expected, "%s material %u mean matches its base tile", stem, id);
    }
    snprintf(path, sizeof(path), "%s.mean", stem);
    CHECK(ptx_load_means(companion, path) == 0 && memcmp(companion, set.mean_rgb, sizeof(companion)) == 0,
          "%s companion matches all material means", stem);
    plat_free_aligned(blob);
}

static void test_mixed_pack(const char *dir, uint64_t material_mask) {
    static ChunkCache cache;
    const int range[] = {-1, 0, 1, 0};
    const float eye[] = {100, 0, 8};
    const float planes[6][4] = {{1, 0, 0, 10}, {-1, 0, 0, 200}, {0, 1, 0, 10},
                                {0, -1, 0, 10}, {0, 0, 1, 10}, {0, 0, -1, 20}};
    char path[512], error[128];
    snprintf(path, sizeof(path), "%s/mixed.pak", dir);
    if (cc_open(&cache, path, 128, range, 1024 * 1024, error, sizeof(error)) != 0) {
        CHECK(0, "open mixed PNCK pack: %s", error);
        return;
    }
    cache.near_load = 180;
    CHECK(cc_stream(&cache, eye[0], eye[2], 180, 3, 1) == 3 &&
          cc_get(&cache, -1, 0) && cc_get(&cache, 0, 0) && cc_get(&cache, 1, 0), "v1 and v2 chunks stream from the same pack");
    g_app.cfg.near_dist = 125;
    g_app.cfg.textures = 1;
    wr_set_materials(material_mask);
    wr_draw(&cache, eye, planes, WR_NEAR_PAD, 1);
    CHECK(draw_count[0] == 1 && draw_count[1] == 3 && draw_count[2] == 1,
          "legacy, sampled and missing-material triangle totals (%d/%d/%d)",
          draw_count[0], draw_count[1], draw_count[2]);
    CHECK(sampled_draws == 2 && bind_count[2] == 1 && bind_count[64] == 0 && bound_material == 0,
          "three sampled triangles in two chunks use two draws and one bind");
    CHECK(sampled_count == 3 && sampled_x[0] == 132 && sampled_x[1] == 164 && sampled_x[2] == -4,
          "batching preserves front-to-back cell and chunk order");
    {
        int sampled[3];
        memcpy(sampled, order, sizeof(order));
        submitted = 0;
        sampling = g_app.cfg.textures = 0;
        wr_draw(&cache, eye, planes, WR_NEAR_PAD, 2);
        CHECK(submitted == 3 && memcmp(sampled, order, sizeof(order)) == 0,
              "coplanar material draw precedence is independent of sampling");
    }
    cc_close(&cache);
}

static void test_horizon_projection(void) {
    const ZoneInfo zone = {0};
    /* w = sin(az) + .8 cos(az), and the projected x/y stay centred.
     * Five endpoints fail projection, leaving seven complete columns. */
    const float clip[16] = {[3] = 1, [7] = -2, [11] = -.8f};
    daylight_mode_set(DAYLIGHT_NIGHT);
    daylight_update(0, 0, 0);
    wr_draw_sky(&zone, clip, -20, 0);
    CHECK(sky_columns == 7 * 4, "only fully projected horizon columns emit triangles (%d)", sky_columns);
}

static void test_night_budget(void) {
    enum { LIGHTS = 32 };
    unsigned char blob[20 + 20 * LIGHTS] = {'P', 'N', 'L', 'T', 1, 0};
    const float glow_y = 4;
    const float flat_eye[] = {0, 2, -7}, far_eye[] = {0, 2, -35};
    int frame, i, peak = 0, max_clipped = 0, saw_full_caps = 0, saw_omission = 0;
    daylight_mode_set(DAYLIGHT_NIGHT);
    daylight_update(0, 0, 0);
    for (i = 0; i < LIGHTS; i++) memcpy(blob + 20 + i * 20 + 4, &glow_y, sizeof(glow_y));
    for (frame = -1; frame < 17; frame++) {
        float shift = -.4f + .05f * frame;
        float side = frame < 0 ? 20 : 4.6f;
        const float planes[6][4] = {
            {.7071f, -.7071f, 0, (side + shift) * .7071f}, {-1, 0, 0, side - shift},
            {0, 0, 1, side + shift}, {0, 0, -1, side - shift}, {0, 1, 0, 10}, {0, -1, 0, 10},
        };
        int full_pool, simple_pool, halo, clipped, dropped_pools, dropped_halos, nfull, nsimple;
        blob[8] = 1;
        CHECK(nl_parse(blob, sizeof(blob)) == 1, "load single night-light reference");
        pool_vertices = halo_vertices = 0;
        nl_draw(flat_eye, planes, NULL);
        full_pool = pool_vertices;
        halo = halo_vertices;
        pool_vertices = halo_vertices = 0;
        nl_draw(far_eye, planes, NULL);
        simple_pool = pool_vertices;

        blob[8] = LIGHTS;
        CHECK(nl_parse(blob, sizeof(blob)) == LIGHTS, "load dense night-light fixture");
        pool_vertices = halo_vertices = 0;
        nl_draw(flat_eye, planes, NULL);
        nl_last_budget(&clipped, &dropped_pools, &dropped_halos);
        CHECK(nl_last_verts() == pool_vertices + halo_vertices && nl_last_verts() <= 2400,
              "night draw fits its clipped vertex budget");
        CHECK(halo > 0 && halo_vertices == (LIGHTS - dropped_halos) * halo, "halos submit whole meshes");
        for (nfull = 20 - dropped_pools; nfull >= 0; nfull--) {
            nsimple = 20 - dropped_pools - nfull;
            if (pool_vertices == nfull * full_pool + nsimple * simple_pool) break;
        }
        CHECK(full_pool > simple_pool && simple_pool > 0 && nfull >= 0, "pools submit whole meshes");
        saw_full_caps |= !dropped_pools && !dropped_halos;
        saw_omission |= dropped_halos > 0 || dropped_pools > 0;
        if (nl_last_verts() > peak) peak = nl_last_verts();
        if (clipped > max_clipped) max_clipped = clipped;
    }
    CHECK(saw_full_caps && saw_omission && peak > 2000 && max_clipped > 0,
          "pan exercises budget omissions and clipping (%d vertices, %d clipped triangles)", peak, max_clipped);
    printf("Night-light pan: peak %d vertices, %d triangles sent through clipping, full caps %d\n",
           peak, max_clipped, saw_full_caps);
    nl_free();
    daylight_mode_set(DAYLIGHT_AUTO);
}

static void test_psp_draw_account(void) {
    unsigned direct[4] = {0}, calls[4] = {0}, direct_drops = 0, call_drops = 0;
    int i;
    const int strides[] = {12, 16, 24};
    for (i = 0; i < 3; i++) {
        int d = psp_account_draw(1, 21, strides[i], direct, &direct_drops);
        int c = psp_account_draw(1, 21, strides[i], calls, &call_drops);
        CHECK(d == 21 && c == d, "accepted direct and call spans report all vertices");
        d = psp_account_draw(0, 21, strides[i], direct, &direct_drops);
        c = psp_account_draw(0, 21, strides[i], calls, &call_drops);
        CHECK(d == 0 && c == d, "full command list reports no submitted vertices");
    }
    CHECK(!memcmp(direct, calls, sizeof(direct)) && direct[1] == 21 && direct[2] == 21 && direct[3] == 21 &&
          direct_drops == 3 && call_drops == direct_drops, "both submission paths charge the same stride and drops");
}

static void test_capped_light_file(const char *dir) {
    char path[512];
    int n;
    snprintf(path, sizeof(path), "%s/capped_lights.bin", dir);
    n = nl_load(path);
    CHECK(n == 16384 && nl_get(n - 1)->x == 500, "runtime accepts a capped writer file and retains the sparse area");
    nl_free();
}

int main(int argc, char **argv) {
    char path[512];
    if (argc != 2) {
        fprintf(stderr, "Usage: %s <coverage fixture directory>\n", argv[0]);
        return 2;
    }
    test_vehicles();
    test_destinations(argv[1]);
    test_great_circle_edges();
    test_mixed_pack(argv[1], test_texture_reader(argv[1]));
    snprintf(path, sizeof(path), "%s/panels", argv[1]);
    test_texture_means(path);
    test_texture_means("data/textures/default");
    test_texture_means("data/textures/world");
    test_night_budget();
    test_capped_light_file(argv[1]);
    test_horizon_projection();
    test_psp_draw_account();
    printf("Recent modules: %d passed, %d failed\n", passed, failed);
    return failed != 0;
}
