/* Desktop unit tests: geo math, JSON, pack/tile/chunk/heightfield parsing, GPS smoothing.
 * Usage: test_pspnav <testdata dir> [real data dir]   (testdata from tools/make_testdata.py) */
#include "../src/core/geo.h"
#include "../src/world3d/daylight.h"
#include "../src/core/json.h"
#include "../src/core/smooth.h"
#include "../src/data/pak.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_fail, g_pass;
int g_tfail, g_tpass;                       /* counters for the other test files */
void test_phys_all(const char *chunks_path);
void test_pitched_roofs(const char *path);
void test_chunk_tops(const char *chunks_path);
void test_travel_all(const char *test_data, const char *real_data);
void test_daylight_all(const char *tmpdir);
void test_lod_all(const char *tmpdir);
void test_overlay_all(const char *testdata);
void test_vehicle_all(void);
void test_hoops_all(void);
void test_minimap_all(void);
void test_lm_popup_all(const char *real_data);
void test_utf8_all(void);
void test_grade_all(void);
void test_optmenu_all(void);
void test_avatar_all(void);
void test_credits_all(void);
void test_water_all(void);
void test_sway_all(void);
void test_fclip_all(void);
void test_beam_all(void);
void test_presence_all(void);
void test_tplist_all(void);
void test_skyline_all(void);
#define CHECK(c, ...) do { if (c) g_pass++; else { g_fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)
#define NEAR(a, b, eps) (fabs((double)(a) - (double)(b)) <= (eps))

static void test_geo(void) {
    double tx, ty, la, lo;
    float x, z;
    GeoZone g;
    double poly[] = {37.4380, -122.1820, 37.4380, -122.1580, 37.4180, -122.1530, 37.4130, -122.1650, 37.4180, -122.1850};
    geo_to_tile(37.4274, -122.1702, 16, &tx, &ty);
    CHECK((int)tx == 10527 && (int)ty == 25410, "tile %f %f", tx, ty);
    geo_from_tile(tx, ty, 16, &la, &lo);
    CHECK(NEAR(la, 37.4274, 1e-9) && NEAR(lo, -122.1702, 1e-9), "tile roundtrip %f %f", la, lo);
    geo_zone_init(&g, 37.4274, -122.1702);
    geo_zone_fwd(&g, 37.42752, -122.16677, &x, &z);     /* Hoover: ~300 m east, slightly north */
    CHECK(NEAR(x, 302, 3) && z < 0 && z > -20, "zone fwd %f %f", x, z);
    geo_zone_inv(&g, x, z, &la, &lo);
    CHECK(NEAR(la, 37.42752, 1e-6) && NEAR(lo, -122.16677, 1e-6), "zone inv");
    CHECK(NEAR(geo_distance_m(37.4274, -122.1702, 37.4374, -122.1702), 1112, 3), "distance");
    CHECK(NEAR(geo_bearing_deg(37.4274, -122.1702, 37.4374, -122.1702), 0, 0.01), "bearing N");
    CHECK(NEAR(geo_bearing_deg(37.4274, -122.1702, 37.4274, -122.1602), 90, 0.1), "bearing E");
    CHECK(geo_point_in_poly(37.4274, -122.1702, poly, 5) == 1, "pip inside");
    CHECK(geo_point_in_poly(37.4450, -122.1610, poly, 5) == 0, "pip outside");
}

static void test_json(void) {
    char text[] = "{\"a\": [1, 2.5, -3e2], \"s\": \"x\\\"y\\u00e9\", \"t\": true, \"o\": {\"n\": null}}";
    char out[64];
    JDoc d;
    CHECK(json_parse(&d, text) == 0, "json parse: %s", d.error ? d.error : "");
    CHECK(json_get(d.root, "a")->n == 3 && NEAR(json_num(json_at(json_get(d.root, "a"), 2), 0), -300, 1e-9), "json array");
    CHECK(!strcmp(json_str(json_get(d.root, "s"), ""), "x\"y\xc3\xa9"), "json string escapes");
    CHECK(json_bool(json_get(d.root, "t"), 0) == 1, "json bool");
    CHECK(json_get(json_get(d.root, "o"), "n")->type == J_NULL, "json null");
    json_free(&d);
    {
        char bad[] = "{\"a\": [1, 2}";
        CHECK(json_parse(&d, bad) != 0 && d.error, "json error detected");
        json_free(&d);
    }
    json_escape(out, sizeof(out), 0, "Pin \"1\"");
    CHECK(!strcmp(out, "\"Pin \\\"1\\\"\""), "json escape: %s", out);
}

static void test_tiles(const char *path, int expect_label) {
    Pak p;
    uint32_t i;
    int found_label = 0, layers = 0, feats = 0;
    if (pak_open(&p, path, PAK_KIND_TILES) != 0) { CHECK(0, "pak_open %s: %s", path, p.error); return; }
    CHECK(p.hdr.count > 0, "tile count");
    for (i = 0; i < p.hdr.count; i++) {
        const PakEntry *e = &p.entries[i];
        const PakEntry *f = pak_find(&p, e->k0, e->k1, e->k2);
        void *blob;
        const char *err = "";
        CHECK(f == e, "pak_find entry %u", i);
        CHECK(e->offset % 16 == 0, "blob alignment");
        if (i > 0) CHECK(memcmp(&p.entries[i - 1], e, 12) != 0, "unique keys");
        blob = pak_read(&p, e);
        CHECK(blob != NULL, "pak_read");
        if (!blob) continue;
        CHECK(vt_validate(blob, e->size, &err) == 0, "tile %u/%u/%u invalid: %s", e->k0, e->k1, e->k2, err);
        {
            const VtHeader *h = blob;
            uint32_t off = sizeof(VtHeader);
            VtLayerIter it;
            VtFeature ft;
            CHECK(h->z == e->k0 && h->x == e->k1 && h->y == e->k2, "tile header key");
            while (vt_next_layer(blob, e->size, &off, &it)) {
                layers++;
                while (vt_next_feature(&it, &ft)) {
                    const uint8_t *cur = ft.parts;
                    const int16_t *xy;
                    int k, np;
                    feats++;
                    for (k = 0; k < ft.part_count; k++) {
                        np = vt_next_part(&cur, &xy);
                        if (it.layer.geom == VT_GEOM_TRI) CHECK(np % 3 == 0, "tri part multiple of 3");
                    }
                    if (it.layer.kind == VT_LAYER_PLACE && !strcmp(ft.name, "Main Quad")) found_label = 1;
                }
            }
        }
        plat_free_aligned(blob);
    }
    CHECK(pak_find(&p, 99, 0, 0) == NULL, "missing key");
    if (expect_label) CHECK(found_label, "Main Quad label in tiles");
    printf("  tiles %s: %u tiles, %d layers, %d features\n", path, p.hdr.count, layers, feats);
    pak_close(&p);
}

static void test_chunks(const char *path, int expect_hole) {
    Pak p;
    uint32_t i, chunks = 0;
    long verts = 0, cols = 0;
    if (pak_open(&p, path, PAK_KIND_CHUNKS) != 0) { CHECK(0, "pak_open %s: %s", path, p.error); return; }
    CHECK(pak_open(&(Pak){0}, path, PAK_KIND_TILES) != 0, "kind mismatch rejected");
    for (i = 0; i < p.hdr.count; i++) {
        const PakEntry *e = &p.entries[i];
        uint8_t *blob;
        const char *err = "";
        ChunkHeader h;
        const uint8_t *q;
        int s;
        if (e->k2 != 0) continue;
        chunks++;
        blob = pak_read(&p, e);
        if (!blob) { CHECK(0, "chunk read"); continue; }
        CHECK(chunk_validate(blob, e->size, &err) == 0, "chunk invalid: %s", err);
        memcpy(&h, blob, sizeof(h));
        CHECK(h.cx == (int)e->k0 - 32768 && h.cz == (int)e->k1 - 32768, "chunk key %d %d", h.cx, h.cz);
        CHECK(h.bmin[0] <= h.bmax[0] && h.bmin[1] <= h.bmax[1] && h.bmin[2] <= h.bmax[2], "bbox order");
        q = blob + sizeof(ChunkHeader);
        for (s = 0; s < h.submesh_count; s++) {
            SubMesh sm;
            uint32_t k, stride, uv;
            memcpy(&sm, q, sizeof(sm));
            CHECK((sm.prim == PNCK_TRI || (h.version == PNCK_VERSION && sm.prim == PNCK_TEX_TRI)) &&
                  sm.vertex_count % 3 == 0, "submesh prim/count");
            stride = chunk_vertex_size(sm.prim);
            uv = sm.prim == PNCK_TEX_TRI ? 4 : 0;       /* TVertexDisk: int16 u, v then a Vertex */
            for (k = 0; k < sm.vertex_count; k += 97) {
                Vertex v;
                memcpy(&v, q + sizeof(SubMesh) + k * stride + uv, sizeof(v));
                CHECK(v.x >= h.bmin[0] - 0.01f && v.x <= h.bmax[0] + 0.01f && v.y >= h.bmin[1] - 0.01f &&
                      v.y <= h.bmax[1] + 0.01f, "vertex inside bbox");
            }
            verts += sm.vertex_count;
            q += sizeof(SubMesh) + sm.vertex_count * stride;
        }
        cols += h.collider_count;
        plat_free_aligned(blob);
    }
    if (expect_hole) CHECK(pak_find(&p, 2 + 32768, -3 + 32768, 0) == NULL, "test hole chunk absent");
    printf("  chunks %s: %u chunks, %ld verts, %ld colliders\n", path, chunks, verts, cols);
    pak_close(&p);
}

static void test_height(const char *path, int synthetic) {
    Heightfield hf;
    char err[128];
    if (hf_load(&hf, path, err, sizeof(err)) != 0) { CHECK(0, "%s", err); return; }
    if (synthetic) {   /* make_testdata height_at(x,z) = 3 sin(x/90) cos(z/110) + 0.004 (x - z) */
        float x = 40, z = -64;
        float want = 3.0f * sinf(x / 90.0f) * cosf(z / 110.0f) + 0.004f * (x - z);
        CHECK(NEAR(hf_sample(&hf, x, z), want, 0.06), "hf grid sample %f vs %f", hf_sample(&hf, x, z), want);
        CHECK(NEAR(hf_sample(&hf, 0, 0), 0, 0.06), "hf origin");
        CHECK(NEAR(hf_sample(&hf, -99999, 0), hf_sample(&hf, hf.h.x0, 0), 1e-4), "hf edge clamp");
    }
    printf("  height %s: %ux%u cell %.1f\n", path, hf.h.nx, hf.h.nz, hf.h.cell);
    hf_free(&hf);
    CHECK(hf_load(&hf, "/nonexistent/height.bin", err, sizeof(err)) != 0, "missing heightfield handled");
}

static void test_smooth(void) {
    SmoothFix s;
    GpsFix f;
    int i;
    unsigned r = 1;
    double err;
    smooth_reset(&s);
    memset(&f, 0, sizeof(f));
    f.valid = 1; f.hdop = 1.5f; f.speed_kmh = 0.5f; f.course_deg = 90;
    for (i = 0; i < 100; i++) {
        r = r * 1103515245u + 12345u;
        f.lat = 37.4274 + (((r >> 16) & 0xff) / 255.0 - 0.5) * 2 * 8 / 110574.0;   /* +-8 m noise */
        r = r * 1103515245u + 12345u;
        f.lon = -122.1702 + (((r >> 16) & 0xff) / 255.0 - 0.5) * 2 * 8 / 88000.0;
        f.timestamp = i * 0.2;
        smooth_update(&s, &f, 0.35f);
    }
    err = geo_distance_m(s.lat, s.lon, 37.4274, -122.1702);
    CHECK(s.valid && err < 3.0, "smoothing converges (%.2f m)", err);
    CHECK(!s.have_heading, "no heading while slow");
    f.speed_kmh = 5; f.course_deg = 45; f.timestamp += 0.2;
    smooth_update(&s, &f, 0.35f);
    CHECK(s.have_heading && NEAR(s.heading_deg, 45, 0.1), "heading from course when moving");
    f.speed_kmh = 0.5f; f.course_deg = 200; f.timestamp += 0.2;
    smooth_update(&s, &f, 0.35f);
    CHECK(NEAR(s.heading_deg, 45, 0.1), "heading held when slow");
}

int main(int argc, char **argv) {
    char p[512];
    const char *td = argc > 1 ? argv[1] : "data-test";
    test_geo();
    test_json();
    test_smooth();
    snprintf(p, sizeof(p), "%s/regions/testregion/tiles.pak", td); test_tiles(p, 1);
    snprintf(p, sizeof(p), "%s/zones/testzone/chunks.pak", td); test_chunks(p, 1);
    snprintf(p, sizeof(p), "%s/zones/testzone/height.bin", td); test_height(p, 1);
    snprintf(p, sizeof(p), "%s/zones/testzone/chunks.pak", td); test_phys_all(p);
    snprintf(p, sizeof(p), "%s/pitched_roofs.pak", td); test_chunks(p, 0); test_pitched_roofs(p);
    test_lod_all(td);
    test_daylight_all(td);
    if (argc > 2) {   /* optional: validate real pipeline output too */
        FILE *f;
        snprintf(p, sizeof(p), "%s/regions/paloalto/tiles.pak", argv[2]);
        if ((f = fopen(p, "rb"))) { fclose(f); test_tiles(p, 0); }
        snprintf(p, sizeof(p), "%s/zones/stanford/chunks.pak", argv[2]);
        if ((f = fopen(p, "rb"))) { fclose(f); test_chunks(p, 0); test_chunk_tops(p); }
        snprintf(p, sizeof(p), "%s/zones/stanford/height.bin", argv[2]);
        if ((f = fopen(p, "rb"))) { fclose(f); test_height(p, 0); }
    }
    test_travel_all(td, argc > 2 ? argv[2] : NULL);
    test_overlay_all(td);
    test_vehicle_all();
    test_hoops_all();
    test_minimap_all();
    test_lm_popup_all(argc > 2 ? argv[2] : NULL);
    test_utf8_all();
    test_grade_all();
    test_optmenu_all();
    test_avatar_all();
    test_credits_all();
    test_water_all();
    test_sway_all();
    test_fclip_all();
    test_beam_all();
    test_presence_all();
    test_tplist_all();
    test_skyline_all();
    g_pass += g_tpass; g_fail += g_tfail;
    printf("%d passed, %d failed\n", g_pass, g_fail);
    return g_fail ? 1 : 0;
}
