/* LOD / render-path tests: LOD choice with hysteresis, the adaptive quality controller, the compact
 * vertex codec, and the chunk cache's cell/LOD layout, lod 1 residency (drop, strip, upgrade) on a
 * synthetic pack with lod 0/1/2 submeshes. */
#include "../src/world3d/lod.h"
#include "../src/world3d/mesh.h"
#include "../src/world3d/chunks.h"
#include "../src/world3d/wr_batch.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define TCHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static void test_lod_choose(void) {
    float nd = 90, h = lod_hysteresis(nd);
    int s = 0, flips = 0, i;
    TCHECK(h >= 8 && h < 20, "hysteresis %f", h);
    TCHECK(lod_choose(0, 89.9f, nd) == 1, "far -> near inside near_dist");
    TCHECK(lod_choose(0, 90.5f, nd) == 0, "stays far just outside");
    TCHECK(lod_choose(1, 90.5f, nd) == 1, "near stays near inside the hysteresis band");
    TCHECK(lod_choose(1, nd + h + 0.1f, nd) == 0, "near -> far beyond the band");
    /* a camera jittering +-3 m around the boundary must not flip every frame */
    for (i = 0; i < 200; i++) {
        float d = nd + ((i & 1) ? 3.0f : -3.0f);
        int n = lod_choose(s, d, nd);
        flips += n != s;
        s = n;
    }
    TCHECK(flips == 1, "jitter at the boundary flips once (got %d)", flips);
    {
        float p[3] = {0, 0, 0}, bmin[3] = {3, -1, 4}, bmax[3] = {10, 1, 10};
        TCHECK(fabsf(lod_box_dist(p, bmin, bmax) - 5.0f) < 1e-4f, "box distance");
        p[0] = 5; p[1] = 50; p[2] = 5;
        TCHECK(lod_box_dist_xz(p, bmin, bmax) == 0 && fabsf(lod_box_dist(p, bmin, bmax) - 49) < 1e-4f, "box distance above");
    }
}

static void test_adapt(void) {
    Adapt a;
    int i, r, shrunk = 0;
    adapt_init(&a, 90, 280, 33.3f);
    for (i = 0; i < ADAPT_OVER_FRAMES - 1; i++) TCHECK(adapt_step(&a, 50) == 0, "no change before %d slow frames", ADAPT_OVER_FRAMES);
    TCHECK(adapt_step(&a, 50) == -1 && a.near_m < 90 && a.far_m == 280, "slow frames shrink near first (%f %f)", a.near_m, a.far_m);
    /* a single spike (stream load) does not count */
    adapt_init(&a, 90, 280, 33.3f);
    for (i = 0; i < 200; i++) TCHECK(adapt_step(&a, (i % 5) == 0 ? 60 : 20) == 0, "isolated spikes ignored");
    /* sustained overload walks down to the floors and stops */
    adapt_init(&a, 90, 280, 33.3f);
    for (i = 0; i < 2000; i++) shrunk += adapt_step(&a, 80) == -1;
    TCHECK(a.near_m == a.near_min && a.far_m == a.far_min, "floors reached (%f %f)", a.near_m, a.far_m);
    TCHECK(a.near_min >= 40 && a.far_min >= 160, "floors keep it playable");
    TCHECK(shrunk >= 3, "several shrink steps (%d)", shrunk);
    /* in-budget (but not well under) frames neither shrink nor grow */
    for (i = 0; i < 1000; i++) TCHECK(adapt_step(&a, 25) == 0, "no change in the dead band");
    /* recovery is slow: needs ADAPT_UNDER_FRAMES frames well under budget per step, far first */
    for (i = 0, r = 0; i < ADAPT_UNDER_FRAMES - 1; i++) r |= adapt_step(&a, 10);
    TCHECK(r == 0, "no growth before %d fast frames", ADAPT_UNDER_FRAMES);
    TCHECK(adapt_step(&a, 10) == 1 && a.far_m > a.far_min && a.near_m == a.near_min, "grows far first");
    for (i = 0; i < 20000; i++) adapt_step(&a, 10);
    TCHECK(a.near_m == 90 && a.far_m == 280, "fully recovered (%f %f)", a.near_m, a.far_m);
    adapt_init(&a, 90, 280, 33.3f);
    a.textures_visible = a.textures = 1;
    for (i = 0; i < ADAPT_OVER_FRAMES; i++) r = adapt_step(&a, 50);
    TCHECK(r == -1 && !a.textures && a.near_m == 90 && a.far_m == 280, "texture sampling sheds first");
    for (i = 0; i < ADAPT_COOLDOWN + ADAPT_UNDER_FRAMES; i++) r = adapt_step(&a, 10);
    TCHECK(r == 1 && a.textures, "texture sampling recovers after sustained fast frames");
    a.textures_visible = 0;
    for (i = 0; i < ADAPT_OVER_FRAMES; i++) r = adapt_step(&a, 50);
    TCHECK(r == -1 && a.textures && a.near_m < 90, "legacy geometry can reduce distance immediately");

}

static void test_mesh_codec(void) {
    Vertex v[4] = {{0xff102030u, -64.0f, -3.5f, 12.25f}, {0xffffffffu, 63.9f, 87.0f, -50.0f},
                   {0xff000000u, 0.0f, 0.0f, 0.0f}, {0xff7f80c0u, 10.123f, 20.456f, 30.789f}};
    float bmin[3] = {-64, -3.5f, -50}, bmax[3] = {63.9f, 87, 31.0f}, o[3], s[3];
    MeshV16 q[4];
    Vertex d[4];
    int i, k, ok = 1, cok = 1;
    TCHECK(mesh_vsize(MESH_S16) == 8 && mesh_vsize(MESH_F32) == 16, "vertex sizes");
    mesh_frame(bmin, bmax, o, s);
    mesh_encode(MESH_S16, q, v, 4, o, s);
    mesh_decode(MESH_S16, d, q, 4, o, s);
    for (i = 0; i < 4; i++) {
        for (k = 0; k < 3; k++) if (fabsf((&d[i].x)[k] - (&v[i].x)[k]) > 0.004f) ok = 0;
        for (k = 0; k < 24; k += 8) {
            int a = (v[i].abgr >> k) & 0xff, b = (d[i].abgr >> k) & 0xff;
            if (abs(a - b) > 5) cok = 0;
        }
    }
    TCHECK(ok, "s16 positions within 4 mm over a 128 m chunk");
    TCHECK(cok, "565 colours within 5/255");
    {   /* the model matrix maps q/32768 to the same position */
        float m[16], x = q[1].x / 32768.0f, y = q[1].y / 32768.0f, z = q[1].z / 32768.0f;
        mesh_matrix(m, o, s);
        TCHECK(fabsf(m[0] * x + m[12] - d[1].x) < 1e-3f && fabsf(m[5] * y + m[13] - d[1].y) < 1e-3f &&
               fabsf(m[10] * z + m[14] - d[1].z) < 1e-3f, "mesh_matrix matches mesh_decode");
    }
}

static void test_texture_codec(void) {
    const float bmin[3] = {-64, 0, -64}, bmax[3] = {64, 12, 64};
    TVertex v[3] = {{-200.195f, 15.75f, 0xff102030u, -64.0f, 0.2f, 12.25f},
                    {-199.113f, 18.138f, 0xffffffffu, 63.9f, 4.0f, -50.0f},
                    {-180.937f, 16.007f, 0xff000000u, 0.0f, 12.0f, 0.0f}};
    TVertex dec[3];
    MeshTV16 compact[3];
    MeshTVWide wide[3];
    float o[3], s[3];
    int i;
    mesh_frame(bmin, bmax, o, s);
    TCHECK(mesh_uv_fits(v), "negative and large common UV origins fit the compact format");
    mesh_encode_tex(MESH_T16, compact, v, o, s);
    mesh_decode_tex(MESH_T16, dec, compact, 3, o, s);
    for (i = 0; i < 3; i++) {
        TCHECK(fabsf(dec[i].u - (v[i].u + 201)) <= 0.000489f &&
               fabsf(dec[i].v - (v[i].v - 15)) <= 0.000489f, "UV error within half a quantization step");
        TCHECK(fabsf(dec[i].x - v[i].x) < 0.004f && fabsf(dec[i].y - v[i].y) < 0.004f &&
               fabsf(dec[i].z - v[i].z) < 0.004f, "textured s16 positions within 4 mm");
    }
    v[2].u = 85.25f;
    TCHECK(!mesh_uv_fits(v), "long UV span uses float UVs");
    mesh_encode_tex(MESH_TWIDE, wide, v, o, s);
    mesh_decode_tex(MESH_TWIDE, dec, wide, 3, o, s);
    TCHECK(dec[2].u == v[2].u + 201 && fabsf(dec[2].y - v[2].y) < 0.004f,
           "wide UVs preserve repetition and compact positions");
}

static void test_texture_batch(void) {
    static WRBatch batch;
    WTexRun first = {.first = 12, .count = 6, .material = 4};
    WTexRun next = {.first = 18, .count = 3, .material = 4};
    uint32_t word;
    unsigned a, b;

    wr_batch_add(&batch, 64, 36, 2);
    wr_batch_add(&batch, 4, 35, 2);
    wr_batch_add(&batch, 4, 15, 2);
    wr_batch_add(&batch, 4, 2, 2);
    TCHECK(batch.used == (wr_material_bit(4) | wr_material_bit(64)), "bucket by material including ID 64");
    word = batch.cells[3][0];
    a = wr_batch_take(&word);
    b = wr_batch_take(&word);
    TCHECK(a == 2 && b == 15 && !word && batch.cells[3][1] == (1u << 3) &&
           batch.cells[63][1] == (1u << 4), "material buckets enumerate cells in original order");
    batch.used = 0;
    wr_batch_add(&batch, 4, 39, 2);
    TCHECK(!batch.cells[3][0] && batch.cells[3][1] == (1u << 7), "frame reset drops stale cells");

    TCHECK(wr_batch_merge(&first, first.count, &next), "same material and adjacent vertices merge");
    TCHECK(!wr_batch_merge(&next, next.count, &first), "reverse order stays separate");
    next.first += 3;
    TCHECK(!wr_batch_merge(&first, first.count, &next), "a gap stays separate");
    next.first = 18;
    next.material = 5;
    TCHECK(!wr_batch_merge(&first, first.count, &next), "different materials stay separate");
    next.material = 4;
    next.count = R_DRAW_MAX_VERTICES;
    TCHECK(!wr_batch_merge(&first, first.count, &next), "merge respects the GE count limit");
}

/* ---- synthetic pack: 3 chunks in a row along +x, each with lod 0 terrain, lod 1 detail, lod 2 stand-in ---- */
static void put(FILE *f, const void *p, size_t n) { fwrite(p, 1, n, f); }
static void quad(Vertex *v, float x0, float z0, float sz, float y, uint32_t c) {
    Vertex a = {c, x0, y, z0}, b = {c, x0 + sz, y, z0}, cc = {c, x0 + sz, y, z0 + sz}, d = {c, x0, y, z0 + sz};
    v[0] = a; v[1] = b; v[2] = cc; v[3] = a; v[4] = cc; v[5] = d;
}
/* per chunk: lod0 = 16x16 ground quads (8 m), lod1 = 64 small boxes-as-quads, lod2 = 4 big quads */
#define N0 (16 * 16 * 6)
#define N1 (64 * 6)
#define N2 (4 * 6)
#define LIGHT_VERTS (5 * 6)   /* three emissive LODs, one lit-window run and one glow body */
static size_t g_win_at;       /* offset of the lit-window SubMesh in the last chunk_blob() */
static size_t chunk_blob(uint8_t *out, int cx, int textured) {
    static Vertex v0[N0], v1[N1], v2[N2];
    ChunkHeader h;
    SubMesh s;
    size_t o = 0;
    int i, j;
    float ox = cx * 128.0f;
    for (i = 0; i < 16; i++) for (j = 0; j < 16; j++) quad(&v0[(i * 16 + j) * 6], ox + j * 8, i * 8, 8, 0, 0xff00ff00u);
    for (i = 0; i < 64; i++) quad(&v1[i * 6], ox + (i % 8) * 16 + 4, (i / 8) * 16 + 4, 2, 3, 0xff0000ffu);
    for (i = 0; i < 4; i++) quad(&v2[i * 6], ox + (i % 2) * 64 + 8, (i / 2) * 64 + 8, 48, 2, 0xffff0000u);
    memset(&h, 0, sizeof(h));
    memcpy(h.magic, "PNCK", 4);
    h.version = textured ? PNCK_VERSION : 1; h.submesh_count = 8; h.cx = (int16_t)cx; h.cz = 0; h.collider_count = 1;
    h.bmin[0] = ox; h.bmin[1] = 0; h.bmin[2] = 0; h.bmax[0] = ox + 128; h.bmax[1] = 8; h.bmax[2] = 128;
    memcpy(out + o, &h, sizeof(h)); o += sizeof(h);
    s.kind = 1; s.prim = 3; s.lod = 0; s.vertex_count = N0; memcpy(out + o, &s, 8); o += 8; memcpy(out + o, v0, sizeof(v0)); o += sizeof(v0);
    s.kind = 7; s.prim = textured ? PNCK_TEX_TRI : PNCK_TRI; s.lod = textured ? 64 : 1; s.vertex_count = N1;
    memcpy(out + o, &s, sizeof(s)); o += sizeof(s);
    for (i = 0; i < N1; i++) {
        if (textured) {   /* int16 UVs in 1/256 repeats, shifted per triangle by whole repeats */
            const Vertex *t0 = &v1[i - i % 3];
            int16_t uv[] = {(int16_t)((v1[i].x - floorf(t0->x / 2) * 2) / 2 * PNCK_UV_SCALE),
                            (int16_t)((v1[i].z - floorf(t0->z / 2) * 2) / 2 * PNCK_UV_SCALE)};
            memcpy(out + o, uv, sizeof(uv)); o += sizeof(uv);
        }
        memcpy(out + o, &v1[i], sizeof(Vertex)); o += sizeof(Vertex);
    }
    s.kind = 2; s.prim = 3; s.lod = 2; s.vertex_count = N2; memcpy(out + o, &s, 8); o += 8; memcpy(out + o, v2, sizeof(v2)); o += sizeof(v2);
    for (i = 0; i < 3; i++) {
        Vertex lamp[6];
        quad(lamp, ox + 8, 8, 4, 4 + i, 0xff00ffffu);
        s = (SubMesh){SUB_EMISSIVE, PNCK_TRI, (uint16_t)i, 6};
        memcpy(out + o, &s, sizeof(s)); o += sizeof(s);
        memcpy(out + o, lamp, sizeof(lamp)); o += sizeof(lamp);
    }
    {   /* a lit landmark's far body: lod 0 emissive with alpha 0, bucketed after the emissive ranges */
        Vertex body[6];
        quad(body, ox + 8, 8, 4, 8, 0x00203040u);
        s = (SubMesh){SUB_EMISSIVE, PNCK_TRI, 0, 6};
        memcpy(out + o, &s, sizeof(s)); o += sizeof(s);
        memcpy(out + o, body, sizeof(body)); o += sizeof(body);
    }
    {   /* lit windows: near only, between the ordinary and the emissive ranges. The pane straddles the
         * x = 32 m cell edge: its two triangles' centroids fall in different cells (review 4 #21). */
        Vertex pane[6];
        quad(pane, ox + 30, 8, 4, 7, 0xff80c0ffu);
        s = (SubMesh){SUB_WINDOW, PNCK_TRI, LOD_NEAR, 6};
        g_win_at = o;
        memcpy(out + o, &s, sizeof(s)); o += sizeof(s);
        memcpy(out + o, pane, sizeof(pane)); o += sizeof(pane);
    }
    {
        uint16_t n = 4;
        int16_t top = 30;
        float xz[8] = {ox + 10, 10, ox + 20, 10, ox + 20, 20, ox + 10, 20};
        memcpy(out + o, &n, 2); memcpy(out + o + 2, &top, 2); memcpy(out + o + 4, xz, 32); o += 36;
    }
    return o;
}
static int write_pak(const char *path) {
    static uint8_t blob[3][N0 * 16 + N1 * 20 + N2 * 16 + 640];
    size_t sz[3], off = 16 + 3 * 20;
    FILE *f = fopen(path, "wb");
    PakHeader ph;
    int i;
    if (!f) return -1;
    memset(&ph, 0, sizeof(ph));
    memcpy(ph.magic, "PNPK", 4); ph.version = 1; ph.kind = PAK_KIND_CHUNKS; ph.count = 3;
    put(f, &ph, sizeof(ph));
    off = (off + 15) & ~(size_t)15;
    for (i = 0; i < 3; i++) {
        PakEntry e;
        sz[i] = chunk_blob(blob[i], i, i != 1);
        e.k0 = (uint32_t)(i + 32768); e.k1 = 32768; e.k2 = 0; e.offset = (uint32_t)off; e.size = (uint32_t)sz[i];
        put(f, &e, sizeof(e));
        off = (off + sz[i] + 15) & ~(size_t)15;
    }
    for (i = 0; i < 3; i++) {
        long pos = ftell(f), pad = ((pos + 15) & ~15L) - pos;
        static const uint8_t zero[16];
        put(f, zero, (size_t)pad);
        put(f, blob[i], sz[i]);
    }
    fclose(f);
    return 0;
}

static uint32_t view_verts(const WChunk *w, int near_view) {
    uint32_t n = 0;
    int k;
    for (k = 0; k < WC_CELLS; k++) {
        const WCell *c = &w->cell[k];
        unsigned r;
        n += wc_count(c, near_view);
        for (r = 0; near_view && r < c->tex_count; r++) n += w->runs[c->tex_first + r].count;
    }
    return n;
}

/* Every kept triangle is inside its cell's bbox, cells tile the chunk, ranges don't overlap. */
static int check_layout(const WChunk *w) {
    static Vertex dec[N0 + N1 + N2 + LIGHT_VERTS];
    uint32_t total = w->tex_offset / mesh_vsize(w->fmt), next = 0, next_tex = 0, next_run = 0, i;
    int stride = mesh_tvsize(w->tex_fmt);
    int k, j;
    if (total > N0 + N1 + N2 + LIGHT_VERTS) return 0;
    mesh_decode(w->fmt, dec, w->vbuf, total, w->mo, w->ms);
    for (k = 0; k < WC_CELLS; k++) {
        const WCell *c = &w->cell[k];
        uint32_t n = c->n_near + c->n_always + c->n_far;
        if (c->start != next) return 0;
        for (i = c->start; i < c->start + n; i++)
            for (j = 0; j < 3; j++)
                if ((&dec[i].x)[j] < c->bmin[j] - 0.01f || (&dec[i].x)[j] > c->bmax[j] + 0.01f) return 0;
        /* lod order inside the cell: near detail (blue, y 3) first, far stand-ins (red, y 2) last */
        for (i = c->start; i < c->start + c->n_near; i++) if (fabsf(dec[i].y - 3) > 0.01f) return 0;
        for (i = c->start + c->n_near + c->n_always; i < c->start + n; i++) if (fabsf(dec[i].y - 2) > 0.01f) return 0;
        i = c->start + n;
        if (c->light_win && fabsf(dec[i].y - 7) > .01f) return 0;
        i += c->light_win;
        if (c->light_near && fabsf(dec[i].y - 5) > .01f) return 0;
        i += c->light_near;
        if (c->light_always && fabsf(dec[i].y - 4) > .01f) return 0;
        i += c->light_always;
        if (c->light_far && fabsf(dec[i].y - 6) > .01f) return 0;
        i += c->light_far;
        if (i != wc_body_first(c) || (c->glow_body && fabsf(dec[i].y - 8) > .01f)) return 0;   /* the buffer drops alpha (565) */
        next += n + c->light_win + c->light_near + c->light_always + c->light_far + c->glow_body;
        if (c->tex_first != next_run) return 0;
        for (i = 0; i < c->tex_count; i++, next_run++) {
            TVertex t;
            const WTexRun *r = &w->runs[next_run];
            const char *p = (const char *)w->vbuf + w->tex_offset + (size_t)r->first * stride;
            if (r->first != next_tex || r->material != 64 || !r->count) return 0;
            mesh_decode_tex(w->tex_fmt, &t, p, 1, w->mo, w->ms);
            if (fabsf(t.y - 3.0f) > 0.01f) return 0;
            next_tex += r->count;
        }
    }
    return next == total && w->tex_offset + next_tex * stride + next_run * sizeof(WTexRun) == w->vbytes;
}

static void test_cache_lod(const char *dir, int fmt) {
    char path[512], err[128];
    ChunkCache c;
    int range[4] = {0, 0, 2, 0}, f;
    WChunk *a, *b;
    snprintf(path, sizeof(path), "%s/lodtest.pak", dir);
    if (write_pak(path) != 0) { TCHECK(0, "write %s", path); return; }
    if (cc_open(&c, path, 128, range, 8u << 20, err, sizeof(err)) != 0) { TCHECK(0, "cc_open: %s", err); return; }
    c.fmt = fmt;
    c.near_load = 60;
    /* standing in chunk 0 near its west edge: chunk 0 near, chunk 1 (>= 118 m away) and 2 far */
    TCHECK(cc_stream(&c, 10, 64, 400, 10, 1) == 3, "3 chunks loaded");
    a = cc_get(&c, 0, 0);
    b = cc_get(&c, 2, 0);
    TCHECK(a && b && cc_get(&c, 1, 0), "chunks present");
    if (!a || !b) { cc_close(&c); return; }
    TCHECK(a->has_near && a->file_near_verts == N1 + 12, "near chunk keeps lod 1");
    TCHECK(!b->has_near && b->file_near_verts == N1 + 12, "far chunk drops lod 1 but knows it exists");
    TCHECK(view_verts(a, 1) == N0 + N1 && view_verts(a, 0) == N0 + N2, "near chunk: near view %u, far view %u",
           view_verts(a, 1), view_verts(a, 0));
    TCHECK(view_verts(b, 0) == N0 + N2 && view_verts(b, 1) == N0, "far chunk: far view lod 0+2 (%u)", view_verts(b, 0));
    TCHECK(a->vbytes == (uint32_t)(N0 + N2 + LIGHT_VERTS) * mesh_vsize(fmt) +
                        N1 * mesh_tvsize(fmt == MESH_S16 ? MESH_T16 : MESH_TF32) + WC_CELLS * sizeof(WTexRun) &&
           b->vbytes == (uint32_t)(N0 + N2 + LIGHT_VERTS - 12) * mesh_vsize(fmt) && !b->runs,
           "memory: only what is needed is kept (%u / %u bytes)", a->vbytes, b->vbytes);
    TCHECK(check_layout(a) && check_layout(b), "cell layout and lod order");
    TCHECK(a->cell[0].light_always == 6 && a->cell[0].glow_body == 6 && b->cell[0].glow_body == 6,
           "alpha-0 emissive triangles are glow bodies, not lights (%u %u)", a->cell[0].light_always, a->cell[0].glow_body);
    {   /* packs built before whole-pane windows can hold half a pane (3 vertices): they must still load */
        static uint8_t blob[N0 * 16 + N1 * 20 + N2 * 16 + 640];
        size_t sz = chunk_blob(blob, 0, 0), cut = g_win_at + sizeof(SubMesh) + 3 * sizeof(Vertex);
        SubMesh s;
        const char *err = "";
        memcpy(&s, blob + g_win_at, sizeof(s));
        s.vertex_count = 3;
        memcpy(blob + g_win_at, &s, sizeof(s));
        memmove(blob + cut, blob + cut + 3 * sizeof(Vertex), sz - cut - 3 * sizeof(Vertex));
        TCHECK(chunk_validate(blob, (uint32_t)(sz - 3 * sizeof(Vertex)), &err) == 0,
               "legacy half-pane window submesh still validates (%s)", err);
    }
    {   /* the straddling pane lands whole in one cell, and every share draws all of it or none of it */
        int cells_with = 0, k, whole = 1;
        float share;
        uint32_t prev = 0;
        for (k = 0; k < WC_CELLS; k++) {
            const WCell *ce = &a->cell[k];
            if (!ce->light_win) continue;
            cells_with++;
            whole &= ce->light_win == 6;
            for (share = 0; share <= 1.0001f; share += 0.05f) {
                uint32_t n = wc_window_verts(ce, share);
                whole &= (n == 0 || n == 6) && n >= prev;
                prev = n;
            }
            whole &= wc_window_verts(ce, 0) == 0 && wc_window_verts(ce, 1) == 6;
        }
        TCHECK(cells_with == 1 && whole, "a lit pane is never split across cells or halved by window_share");
    }
    TCHECK(a->ncols == 1 && a->cols[0].has_top && fabsf(a->cols[0].top - 3.0f) < 1e-4f && a->cols[0].xz[0] == 10,
           "colliders copied out of the blob");
    /* walk east to chunk 2: chunk 2 gets an lod 1 upgrade (async path), chunk 0 is stripped */
    for (f = 2; f < 40; f++) cc_update(&c, 300, 64, 400, f);
    a = cc_get(&c, 0, 0);
    b = cc_get(&c, 2, 0);
    TCHECK(b && b->has_near && b->runs && view_verts(b, 1) == N0 + N1 && check_layout(b), "upgrade brought lod 1 in");
    TCHECK(a && !a->has_near && !a->runs && view_verts(a, 0) == N0 + N2 && !a->cell[0].light_near && !a->cell[0].light_win &&
           a->cell[0].light_always == 6 && a->cell[0].light_far == 6 && a->cell[0].glow_body == 6 && check_layout(a),
           "moving away stripped lod 1 (the glow body stays)");
    TCHECK(c.upgrades >= 1 && c.downgrades >= 1, "upgrade/strip counters (%d %d)", c.upgrades, c.downgrades);
    {   /* resident byte count matches the slots */
        uint32_t sum = 0;
        int i;
        for (i = 0; i < WC_SLOTS; i++) if (c.slot[i].used) sum += c.slot[i].size;
        TCHECK(sum == c.bytes, "byte accounting %u vs %u", sum, c.bytes);
    }
    /* far away: everything beyond the radius + margin is unloaded */
    for (f = 40; f < 80; f++) cc_update(&c, 2000, 64, 200, f);
    TCHECK(c.bytes == 0 && !cc_get(&c, 0, 0), "unloaded when far away (%u bytes left)", c.bytes);
    cc_close(&c);
    remove(path);
}


/* ---- robustness (review 2026-12-06 #1, #2, #7): many corrupt chunks, an oversized index entry, and
 * collider rings that must outlive their chunk until the next cc_update ---- */
static int write_pak_grid(const char *path, int n, int nbad, int huge) {
    static uint8_t blob[N0 * 16 + N1 * 16 + N2 * 16 + 512];
    static uint8_t zero[16];
    FILE *f = fopen(path, "wb");
    PakHeader ph;
    size_t sz, off;
    int i;
    if (!f) return -1;
    memset(&ph, 0, sizeof(ph));
    memcpy(ph.magic, "PNPK", 4); ph.version = 1; ph.kind = PAK_KIND_CHUNKS; ph.count = (uint32_t)n;
    put(f, &ph, sizeof(ph));
    sz = chunk_blob(blob, 0, 0);             /* same geometry for every chunk; keys differ (sorted by k0, k1) */
    off = (16 + (size_t)n * 20 + 15) & ~(size_t)15;
    for (i = 0; i < n; i++) {             /* key order: cx major, cz minor */
        PakEntry e;
        e.k0 = (uint32_t)(i / 8 + 32768); e.k1 = (uint32_t)(i % 8 + 32768); e.k2 = 0;
        e.offset = (uint32_t)off; e.size = (uint32_t)sz;
        if (huge && i == 0) e.size = 0xfffffff0u;   /* corrupt index: would wrap stage_cap + 16 */
        put(f, &e, sizeof(e));
        off = (off + sz + 15) & ~(size_t)15;
    }
    for (i = 0; i < n; i++) {
        long pos = ftell(f), pad = ((pos + 15) & ~15L) - pos;
        put(f, zero, (size_t)pad);
        if (i < nbad) { blob[0] = 'X'; put(f, blob, sz); blob[0] = 'P'; }   /* bad magic */
        else put(f, blob, sz);
    }
    fclose(f);
    return 0;
}

static void test_cache_robust(const char *dir) {
    char path[512], err[128];
    ChunkCache c;
    int range[4] = {0, 0, 7, 7}, r, f, loaded = 0, i;
    snprintf(path, sizeof(path), "%s/robust.pak", dir);
    /* 64 chunks around the spawn, the first 40 corrupt: entry must not hang and must load the rest */
    if (write_pak_grid(path, 64, 40, 0) != 0) { TCHECK(0, "write %s", path); return; }
    if (cc_open(&c, path, 128, range, 64u << 20, err, sizeof(err)) != 0) { TCHECK(0, "cc_open: %s", err); return; }
    r = cc_stream(&c, 512, 512, 2000, 96, 1);
    TCHECK(r == 24 && c.nbad == 40, "40 bad chunks skipped, 24 loaded, no hang (%d loaded, %d bad)", r, c.nbad);
    for (f = 2; f < 10; f++) cc_update(&c, 512, 512, 2000, f);
    TCHECK(!c.pending || c.nbad == 40, "async streaming does not retry bad chunks");
    cc_close(&c);
    /* an index entry claiming ~4 GB is rejected at open and never sizes or reaches a read */
    if (write_pak_grid(path, 8, 0, 1) != 0) { TCHECK(0, "write %s", path); return; }
    if (cc_open(&c, path, 128, range, 64u << 20, err, sizeof(err)) != 0) { TCHECK(0, "cc_open: %s", err); return; }
    TCHECK(c.nbad == 1 && c.stage_cap < (1u << 20), "oversized entry marked bad (stage %u B)", (unsigned)c.stage_cap);
    TCHECK(cc_stream(&c, 64, 64, 2000, 96, 1) == 7 && !cc_get(&c, 0, 0), "the other 7 chunks load");
    /* rings gathered this frame stay valid after their chunk is evicted, until the next cc_update */
    {
        WChunk *w = cc_get(&c, 0, 1);
        const PRing *ring = w && w->ncols ? &w->cols[0] : NULL;
        float x0 = ring ? ring->xz[0] : 0;
        TCHECK(ring != NULL, "ring present");
        cc_update(&c, 50000, 50000, 200, 100);          /* teleport far away: unloads one chunk per call */
        for (f = 101; f < 120 && cc_get(&c, 0, 1); f++) cc_update(&c, 50000, 50000, 200, f);
        TCHECK(!cc_get(&c, 0, 1), "chunk evicted");
        for (i = 0; i < c.ngrave; i++) if (c.grave[i] == (const WCol *)ring) loaded = 1;
        TCHECK(loaded && ring && ring->xz[0] == x0, "evicted chunk's rings still readable this frame");
        cc_update(&c, 50000, 50000, 200, 200);
        TCHECK(c.ngrave <= 1, "released at the next update (%d left)", c.ngrave);
    }
    cc_close(&c);
    remove(path);
}

/* Night glow: lit landmarks (emissive overlay only) draw past the short night fog, out to the day distance,
 * fading to black there; by day nothing changes. */
static void test_glow_far(void) {
    float s, e, g = 240 * LOD_GLOW_REACH;
    TCHECK(lod_glow_far(147, 240, 0) == 147, "by day the glow distance is the draw distance");
    TCHECK(lod_glow_far(147, 240, 1) == g && g > 300, "at night it reaches past the day draw distance");
    TCHECK(lod_glow_far(400, 240, 1) == 400, "never shorter than the draw distance");
    TCHECK(lod_cell_pass(100, 147, g, 0) == 1 && lod_cell_pass(100, 147, g, 1) == 1, "inside: everything");
    TCHECK(lod_cell_pass(250, 147, g, 1) == 2, "past the night fog: the lit overlay only");
    TCHECK(lod_cell_pass(250, 147, g, 0) == 0, "past the night fog: unlit cells are skipped");
    TCHECK(lod_cell_pass(g + 1, 147, g, 1) == 0, "past the glow distance: skipped");
    TCHECK(lod_cell_pass(200, 147, 147, 1) == 0, "by day: nothing past the draw distance");
    lod_glow_fog(127, g, &s, &e);
    TCHECK(s == g * 0.5f && e == g + LOD_GLOW_FADE_M, "glow fog: full to half the glow distance, black past it");
    TCHECK(1 - (263 - s) / (e - s) > 0.5f, "UT Tower from Littlefield Fountain (263 m) keeps half its glow");
    TCHECK(1 - (g - s) / (e - s) > 0.2f, "a dial at the glow distance keeps a fifth of its light");
    lod_glow_fog(300, 50, &s, &e);
    TCHECK(e > s, "a degenerate range stays ordered");
}

/* The night glow ring (past core_r) loads after the core, only into free memory, and never evicts. */
static void test_glow_ring(const char *dir) {
    char path[512], err[128];
    ChunkCache c;
    int range[4] = {0, 0, 2, 0}, f;
    uint32_t core_bytes, ring_bytes;
    WChunk *a, *b, *r;
    snprintf(path, sizeof(path), "%s/lodtest.pak", dir);
    if (write_pak(path) != 0 || cc_open(&c, path, 128, range, 8u << 20, err, sizeof(err)) != 0) {
        TCHECK(0, "open %s", path);
        return;
    }
    c.fmt = MESH_S16;
    c.near_load = 60;
    c.core_r = 100;                       /* standing at x 10: chunks 0 and 1 are core, chunk 2 (>= 246 m) is ring */
    TCHECK(cc_stream(&c, 10, 64, 400, 1, 1) == 1 && cc_get(&c, 0, 0), "the core loads first");
    TCHECK(cc_stream(&c, 10, 64, 400, 1, 2) == 1 && cc_get(&c, 1, 0) && !cc_get(&c, 2, 0), "then the rest of the core");
    TCHECK(cc_stream(&c, 10, 64, 400, 1, 3) == 1 && cc_get(&c, 2, 0), "the ring last, with room to spare");
    a = cc_get(&c, 0, 0);
    b = cc_get(&c, 1, 0);
    r = cc_get(&c, 2, 0);
    core_bytes = a && b ? a->size + b->size : 0;
    ring_bytes = r ? r->size : 0;
    cc_close(&c);
    /* a cache that holds the core and a little more: the ring never gets in and nothing is evicted for it */
    if (cc_open(&c, path, 128, range, core_bytes + ring_bytes - 1, err, sizeof(err)) != 0) { TCHECK(0, "reopen: %s", err); return; }
    c.fmt = MESH_S16;
    c.near_load = 60;
    c.core_r = 100;
    f = cc_stream(&c, 10, 64, 400, 4, 1);
    TCHECK(cc_get(&c, 0, 0) && cc_get(&c, 1, 0) && !cc_get(&c, 2, 0), "the core fits, the ring does not (%d loads, %u + %u / %u)",
           f, core_bytes, ring_bytes, c.budget);
    for (f = 2; f < 40; f++) cc_update(&c, 10, 64, 400, f);
    TCHECK(cc_get(&c, 0, 0) && cc_get(&c, 1, 0) && !cc_get(&c, 2, 0) && c.unloads == 0,
           "a full cache keeps its core: the ring waits (unloads %d)", c.unloads);
    cc_close(&c);
}

void test_lod_all(const char *tmpdir) {
    test_lod_choose();
    test_glow_far();
    test_adapt();
    test_mesh_codec();
    test_texture_codec();
    test_texture_batch();
    test_cache_lod(tmpdir, MESH_F32);
    test_cache_lod(tmpdir, MESH_S16);
    test_cache_robust(tmpdir);
    test_glow_ring(tmpdir);
}
