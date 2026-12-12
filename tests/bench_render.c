/* Render-path bench (desktop, no GPU): loads a real chunks.pak and reports, for the worst-case campus
 * views, the triangles the old and the new render paths submit, an estimated PSP GE time, resident
 * chunk memory, and a streaming simulation (holes / missing near detail at bike and grapple speed with
 * a modelled Memory Stick).
 *
 *   build/bench_render <zone dir> [near_dist] [far_dist] [ptx]      (make -f Makefile.desktop bench)
 *
 * GE estimate: non-indexed triangle lists, 3 vertices per triangle, at GE_VPS vertices per second.
 * "old" = the previous renderer: every chunk within fog_end + 20 m (2D, bbox) that passes the frustum
 * test, all submeshes (no LOD, no sub-chunk culling). "new" = wrender.c exactly (it is linked here),
 * with the draw calls counted instead of drawn. */
#include "../src/world3d/chunks.h"
#include "../src/world3d/daylight.h"
#include "../src/world3d/wrender.h"
#include "../src/world3d/lod.h"
#include "../src/world3d/mesh.h"
#include "../src/world3d/skyline.h"
#include "../src/core/mat.h"
#include "../src/core/prof.h"
#include "../src/data/textures.h"
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define GE_VPS 1.5e6
#define MS_BPS (2.0 * 1024 * 1024)   /* Memory Stick Pro Duo through sceIo, conservative */
#define MS_SEEK 0.006                /* per-read latency, s */

App g_app;

/* ---- platform stubs: files (with a simulated async read), timing, no-op rendering that counts ---- */
static double g_sim_t;                /* simulated clock for async reads */
static long g_verts, g_full_light_verts;
static uint32_t g_tint = UINT32_MAX;
static unsigned g_bound, g_binds[PN_MATERIALS + 1], g_clipped_tex_verts;
static int g_bad_clip_uv;
typedef struct {
    int x, z, draws, tex_draws;
    uint64_t materials;
} ChunkStats;
typedef struct {
    const char *name;
    float yaw;
    int draws, tex_draws, binds, sampled;
    long verts;
    ChunkStats chunks[WC_SLOTS];
} SpotStats;
static const WChunk *g_draw_chunk, *g_profile_slots;
static SpotStats *g_spot_stats;

void wr_bench_chunk(const WChunk *w) { g_draw_chunk = w; }

static unsigned g_material_spans[WC_CELLS + 1];
void wr_bench_material_span(int runs) { g_material_spans[runs]++; }


static void count_submission(int textured) {
    ChunkStats *stats;
    if (!g_spot_stats) return;
    stats = &g_spot_stats->chunks[g_draw_chunk - g_profile_slots];
    stats->x = g_draw_chunk->cx;
    stats->z = g_draw_chunk->cz;
    stats->draws++;
    stats->tex_draws += textured;
    if (textured && g_bound) stats->materials |= UINT64_C(1) << (g_bound - 1);
}
int64_t plat_utc_time(void) { return 0; }
void r_world_light(uint32_t abgr) { g_tint = abgr; }
void r_begin_2d(void) {}
void r_blend(int on) { (void)on; }
void r_blend_add(int on) { (void)on; }
void r_fog(int on, float start, float end, uint32_t abgr) { (void)on; (void)start; (void)end; (void)abgr; }
void r_depth_write(int on) { (void)on; }
void r_depth(int on) { (void)on; }
void r_font_texture(const uint32_t *rgba) { (void)rgba; }
void r_draw_text_tris(const TVertex *v, int n) { (void)v; (void)n; }
void plat_log(const char *fmt, ...) { va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap); fputc('\n', stderr); }
void *plat_alloc_aligned(size_t size) { void *p = NULL; return posix_memalign(&p, 16, size ? size : 16) ? NULL : p; }
void plat_free_aligned(void *p) { free(p); }
void plat_cache_flush(const void *p, size_t size) { (void)p; (void)size; }
double plat_time(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
int plat_frame_index(void) { return 0; }
int r_mesh_format(void) { return MESH_S16; }
void r_draw_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) { (void)v; (void)fmt; (void)o; (void)s; count_submission(0); g_verts += n; if (g_tint == UINT32_MAX) g_full_light_verts += n; }
void r_draw_tris(const Vertex *v, int n, int flags) { (void)v; (void)flags; count_submission(0); g_verts += n; if (g_tint == UINT32_MAX) g_full_light_verts += n; }
void r_material_bind(unsigned id) { g_bound = id; g_binds[id]++; }
int r_draw_material_mesh(const void *v, int n, int fmt, const float o[3], const float s[3]) { count_submission(1); g_verts += n; return n; }
int r_draw_material_tris(const TVertex *v, int n) {
    int i;
    count_submission(1);
    g_verts += n;
    if (!g_bound) return n;
    g_clipped_tex_verts += n;
    for (i = 0; i < n; i++) {
        float u = v[i].x - v[i].u, t = 16.0f - v[i].y - v[i].v;
        if (fabsf(u - roundf(u)) > 0.003f || fabsf(t - roundf(t)) > 0.003f) g_bad_clip_uv = 1;
    }
    return n;
}
void r_set_model(const float *m) { (void)m; }
struct PlatFile { FILE *f; int pending, result; double done_t; };
PlatFile *plat_fopen(const char *path) { FILE *f = fopen(path, "rb"); PlatFile *p; if (!f) return NULL; p = calloc(1, sizeof(*p)); p->f = f; return p; }
int plat_fread_at(PlatFile *f, uint32_t off, void *dst, uint32_t n) { if (fseek(f->f, (long)off, SEEK_SET)) return -1; return (int)fread(dst, 1, n, f->f); }
void plat_fclose(PlatFile *f) { fclose(f->f); free(f); }
void *plat_load_file(const char *path, size_t *n) {
    FILE *f = fopen(path, "rb");
    long len;
    char *b;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); len = ftell(f); fseek(f, 0, SEEK_SET);
    b = plat_alloc_aligned((size_t)len + 1);
    if (fread(b, 1, (size_t)len, f) != (size_t)len) { fclose(f); free(b); return NULL; }
    b[len] = 0;
    fclose(f);
    if (n) *n = (size_t)len;
    return b;
}
int plat_fread_async(PlatFile *f, uint32_t off, void *dst, uint32_t n) {
    f->result = plat_fread_at(f, off, dst, n);
    f->pending = 1;
    f->done_t = g_sim_t + MS_SEEK + n / MS_BPS;
    return f->result < 0 ? -1 : 0;
}
int plat_fread_poll(PlatFile *f, int wait) {
    if (!f->pending) return -1;
    if (!wait && g_sim_t < f->done_t) return -2;
    f->pending = 0;
    return f->result;
}

/* ---- views ---- */
static Heightfield g_hf;
static ZoneInfo g_zone;
typedef struct { float eye[3], clip[16]; float planes[6][4]; } View;
static void make_view(View *v, float x, float y, float z, float yaw, float pitch, float fov, float far_m) {
    float proj[16], view[16], at[3], up[3] = {0, 1, 0}, a = yaw * 0.0174533f, p = pitch * 0.0174533f;
    v->eye[0] = x; v->eye[1] = y; v->eye[2] = z;
    at[0] = x + sinf(a) * cosf(p); at[1] = y - sinf(p); at[2] = z - cosf(a) * cosf(p);
    mat_perspective(proj, fov, 480.0f / 272.0f, 0.5f, far_m);
    mat_look_at(view, v->eye, at, up);
    mat_mul(v->clip, proj, view);
    mat_frustum_planes(v->clip, v->planes);
}

/* old renderer: chunk-level distance + frustum, every vertex of the chunk */
static long old_verts(ChunkCache *c, const View *v, float far_m, int *nchunks) {
    long n = 0;
    int i, k;
    *nchunks = 0;
    for (i = 0; i < WC_SLOTS; i++) {
        WChunk *w = &c->slot[i];
        if (!w->used || lod_box_dist_xz(v->eye, w->bmin, w->bmax) > far_m) continue;
        if (!mat_aabb_visible(v->planes, w->bmin, w->bmax)) continue;
        (*nchunks)++;
        for (k = 0; k < WC_CELLS; k++) {
            const WCell *c = &w->cell[k];
            unsigned r;
            n += c->n_near + c->n_always + c->n_far;
            for (r = c->tex_first; r < (unsigned)c->tex_first + c->tex_count; r++) n += w->runs[r].count;
        }
    }
    return n;
}

static int g_frame = 10;
static long new_verts(ChunkCache *c, const View *v, int *cells, int *clip_tris) {
    int r;
    g_verts = 0;
    for (r = 0; r < 3; r++) {          /* settle the LOD hysteresis state */
        g_verts = 0;
        wr_draw(c, v->eye, (const float (*)[4])v->planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
    }
    *cells = prof_count(PC_CELLS);
    *clip_tris = prof_count(PC_CLIP_TRIS);
    return g_verts;
}

/* Old-style resident set: whole blobs of every chunk within fog_end + 20 of the player (10 MB cap). */
static uint32_t old_bytes(ChunkCache *c, float x, float z, float r) {
    uint32_t b = 0;
    int ix, iz, cs = c->chunk_size;
    for (iz = c->range[1]; iz <= c->range[3]; iz++)
        for (ix = c->range[0]; ix <= c->range[2]; ix++) {
            float dx = x < ix * cs ? ix * cs - x : x > (ix + 1) * cs ? x - (ix + 1) * cs : 0;
            float dz = z < iz * cs ? iz * cs - z : z > (iz + 1) * cs ? z - (iz + 1) * cs : 0;
            const PakEntry *e;
            if (dx * dx + dz * dz > r * r) continue;
            e = pak_find(&c->pak, (uint32_t)(ix + 32768), (uint32_t)(iz + 32768), 0);
            if (e) b += e->size;
        }
    return b > 10u << 20 ? 10u << 20 : b;
}

typedef struct { const char *name; float x, z, yfix, pitch, fov; int sweep; float yaw; } Spot;

static double texture_estimate(long verts, int sampled, int binds);

/* Hero skyline (skyline.bin next to the pak, if any): its vertices are part of the new path's GE. */
static long g_sky_worst;
static long sky_verts(const View *v, float far_m) {
    static Vertex buf[SK_MAX_TRIS * 3];
    return sk_build(v->eye, v->planes, far_m, 0xffe2d5c8u, UINT32_MAX, buf, SK_MAX_TRIS * 3);
}

static void bench_spot(const char *pak, const Spot *s, SpotStats *stats) {
    char err[128];
    ChunkCache all, real;
    int range[4] = {-14, -13, 13, 15}, i, best_i = 0;
    float far_old = g_zone.fog_end + 20, far_new = wr_far_m(&g_zone), near_m = wr_near_m();
    float far_view = wr_glow_far_m(&g_zone);   /* = far_new by day; at night lit cells draw out to here */
    float gy = hf_sample(&g_hf, s->x, s->z), eye_y = s->yfix > 0 ? s->yfix : gy + 3.2f;
    long worst_old = 0, worst_new = 0;
    int wo_ch = 0, wn_cells = 0, wn_clip = 0, steps = s->sweep ? 16 : 1;
    if (cc_open(&all, pak, 128, range, 1u << 30, err, sizeof(err)) != 0) { printf("%s\n", err); exit(1); }
    all.near_load = 1e9f;   /* every chunk with all its lods: enough to count both renderers */
    cc_stream(&all, s->x, s->z, (far_old > far_view ? far_old : far_view) + 16, 999, 1);
    for (i = 0; i < steps; i++) {
        View v;
        float yaw = s->sweep ? i * 22.5f : s->yaw;
        long o, n;
        int ch, cells, clip;
        make_view(&v, s->x, eye_y, s->z, yaw, s->pitch, s->fov, far_view);
        o = old_verts(&all, &v, far_old, &ch);
        n = new_verts(&all, &v, &cells, &clip);
        {
            long sk = sky_verts(&v, far_new);
            n += sk;
            if (sk > g_sky_worst) g_sky_worst = sk;
        }
        if (n > worst_new) { worst_new = n; best_i = i; wn_cells = cells; wn_clip = clip; }
        if (o > worst_old) { worst_old = o; wo_ch = ch; }
    }
    if (stats) {
        View v;
        stats->name = s->name;
        stats->yaw = s->sweep ? best_i * 22.5f : s->yaw;
        make_view(&v, s->x, eye_y, s->z, stats->yaw, s->pitch, s->fov, far_view);
        g_profile_slots = all.slot;
        g_spot_stats = stats;
        g_verts = 0;
        wr_draw(&all, v.eye, v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
        g_spot_stats = NULL;
        g_profile_slots = NULL;
        stats->verts = g_verts;
        stats->draws = prof_count(PC_DRAWS);
        stats->tex_draws = prof_count(PC_TEX_DRAWS);
        stats->binds = prof_count(PC_TEX_BINDS);
        stats->sampled = prof_count(PC_TEX_TRIS);
    }
    cc_close(&all);
    /* resident memory with the real policy (lod 1 only within near + 50 m, S16 vertices) */
    if (cc_open(&real, pak, 128, range, 1u << 30, err, sizeof(err)) != 0) { printf("%s\n", err); exit(1); }
    real.near_load = near_m + 50;
    cc_stream(&real, s->x, s->z, far_new + 16, 999, 1);
    /* At GE_VPS each triangle costs 0.002 ms. Keep all three decimals for the sweep gate. */
    printf("| %-22s | %7ld | %7.3f | %3d | %7ld | %7.3f | %4d | %5d | %5.2f | %5.2f |   %3.0f |\n", s->name,
           worst_old / 3, worst_old / GE_VPS * 1000, wo_ch, worst_new / 3, worst_new / GE_VPS * 1000, wn_cells, wn_clip / 3 * 3 / 3,
           old_bytes(&real, s->x, s->z, far_old) / 1048576.0, real.bytes / 1048576.0, s->sweep ? best_i * 22.5f : s->yaw);
    cc_close(&real);
    if (sk_count()) {
        View v;
        make_view(&v, s->x, eye_y, s->z, s->sweep ? best_i * 22.5f : s->yaw, s->pitch, s->fov, far_new);
        fprintf(stderr, "skyline %-22s worst-yaw %ld tris (%.3f ms), any yaw up to %ld tris (%.3f ms)\n", s->name,
                sky_verts(&v, far_new) / 3, sky_verts(&v, far_new) / GE_VPS * 1000, g_sky_worst / 3, g_sky_worst / GE_VPS * 1000);
    }
    g_sky_worst = 0;
}

static void print_spot_stats(const SpotStats *stats) {
    int i;
    printf("\n%s yaw %.1f: %d draws (%d textured), %d binds, %d sampled tris, %.2f ms estimated GE.\n",
           stats->name, stats->yaw, stats->draws, stats->tex_draws, stats->binds, stats->sampled,
           texture_estimate(stats->verts, stats->sampled, stats->binds));
    printf("  Chunk (x,z)     Draws  Textured draws  Sampled materials\n");
    for (i = 0; i < WC_SLOTS; i++) {
        const ChunkStats *c = &stats->chunks[i];
        if (!c->draws) continue;
        printf("  (%4d,%4d)     %5d  %14d  %17d\n", c->x, c->z, c->draws, c->tex_draws,
               __builtin_popcountll(c->materials));
    }
}

/* Ride a straight line at `speed` for `secs` at 30 fps; count frames with a visible chunk missing (hole)
 * or a near chunk drawn without its lod 1 (detail late), and the worst frame's stream CPU time. */
static void bench_stream(const char *pak, const char *name, float x0, float z0, float yaw, float speed, float secs) {
    char err[128];
    ChunkCache c;
    int range[4] = {-14, -13, 13, 15}, f, frames = (int)(secs * 30), holes = 0, late = 0, loads = 0;
    float far_m = wr_far_m(&g_zone), near_m = wr_near_m(), a = yaw * 0.0174533f;
    double worst = 0, sum = 0;
    if (cc_open(&c, pak, 128, range, 10u << 20, err, sizeof(err)) != 0) { printf("%s\n", err); exit(1); }
    c.near_load = near_m + 50;
    cc_stream(&c, x0, z0, far_m + 16, 999, 1);
    g_sim_t = 0;
    for (f = 0; f < frames; f++) {
        float x = x0 + sinf(a) * speed * f / 30.0f, z = z0 - cosf(a) * speed * f / 30.0f;
        View v;
        int i, ix, iz, cs = 128, hole = 0, lt = 0;
        double t0 = plat_time();
        g_sim_t = f / 30.0;
        loads += cc_update(&c, x, z, far_m + 16, 100 + f);
        t0 = plat_time() - t0;
        sum += t0;
        if (t0 > worst) worst = t0;
        make_view(&v, x - sinf(a) * 6, hf_sample(&g_hf, x, z) + 3.2f, z + cosf(a) * 6, yaw, 12, 74, far_m);
        for (iz = c.range[1]; iz <= c.range[3]; iz++)
            for (ix = c.range[0]; ix <= c.range[2]; ix++) {
                float bmin[3] = {ix * cs, -50, iz * cs}, bmax[3] = {(ix + 1) * cs, 150, (iz + 1) * cs};
                WChunk *w;
                if (lod_box_dist_xz(v.eye, bmin, bmax) > far_m - 40 || !mat_aabb_visible(v.planes, bmin, bmax)) continue;
                if (!pak_find(&c.pak, (uint32_t)(ix + 32768), (uint32_t)(iz + 32768), 0)) continue;
                w = cc_get(&c, ix, iz);
                if (!w) { hole = 1; continue; }   /* inside the unfogged part of the view and not loaded */
                if (w->file_near_verts && !w->has_near && lod_box_dist(v.eye, w->bmin, w->bmax) < near_m) lt = 1;
            }
        holes += hole;
        late += lt;
        g_verts = 0;
        wr_draw(&c, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, 100 + f);
        for (i = 0; i < 1; i++) prof_frame();
    }
    printf("| %-26s | %4.1f m/s | %5d | %5d | %5d | %5d | %5.2f | %4.1f MB |\n", name, speed, frames, holes, late, loads,
           worst * 1000, c.bytes / 1048576.0);
    (void)sum;
    cc_close(&c);
}

/* Streaming along a polyline route (zone metres, one "x z" pair per line), e.g. a drive at car speed:
 *   PN_BENCH_ROUTE=route.txt PN_BENCH_SPEED=15 build/bench_render <zone dir> [near] [far]
 * The camera follows 6 m behind on the route heading. Reports holes / late lod 1 like bench_stream and
 * the worst desktop cc_update time, plus the longest run of frames with a hole. */
static void bench_route(const char *pak, const char *route, float speed) {
    static float rx[20000], rz[20000];
    char err[128], line[128];
    ChunkCache c;
    FILE *f = fopen(route, "r");
    int n = 0, range[4], f_, frames, holes = 0, late = 0, loads = 0, run = 0, worst_run = 0, i;
    float far_m = wr_far_m(&g_zone), near_m = wr_near_m(), total = 0, s = 0, acc = 0, x0 = 1e9f, z0 = 1e9f, x1 = -1e9f, z1 = -1e9f;
    double worst = 0;
    if (!f) { printf("cannot read %s\n", route); exit(1); }
    while (n < 20000 && fgets(line, sizeof(line), f))
        if (sscanf(line, "%f %f", &rx[n], &rz[n]) == 2) {
            if (rx[n] < x0) x0 = rx[n]; if (rx[n] > x1) x1 = rx[n];
            if (rz[n] < z0) z0 = rz[n]; if (rz[n] > z1) z1 = rz[n];
            if (n) total += hypotf(rx[n] - rx[n - 1], rz[n] - rz[n - 1]);
            n++;
        }
    fclose(f);
    if (n < 2) { printf("route needs 2+ points\n"); exit(1); }
    range[0] = (int)floorf((x0 - far_m) / 128) - 1; range[1] = (int)floorf((z0 - far_m) / 128) - 1;
    range[2] = (int)floorf((x1 + far_m) / 128) + 1; range[3] = (int)floorf((z1 + far_m) / 128) + 1;
    if (cc_open(&c, pak, 128, range, 10u << 20, err, sizeof(err)) != 0) { printf("%s\n", err); exit(1); }
    c.near_load = near_m + 50;
    cc_stream(&c, rx[0], rz[0], far_m + 16, 999, 1);
    frames = (int)(total / speed * 30);
    g_sim_t = 0;
    for (f_ = 0, i = 0; f_ < frames; f_++) {
        float x, z, t, hx, hz, hl, yaw;
        View v;
        int ix, iz, cs = 128, hole = 0, lt = 0;
        double t0;
        s = speed * f_ / 30.0f - acc;           /* distance into segment i */
        while (i < n - 2 && s > hypotf(rx[i + 1] - rx[i], rz[i + 1] - rz[i])) {
            float seg = hypotf(rx[i + 1] - rx[i], rz[i + 1] - rz[i]);
            s -= seg; acc += seg; i++;
        }
        hx = rx[i + 1] - rx[i]; hz = rz[i + 1] - rz[i]; hl = hypotf(hx, hz); if (hl < 1e-3f) hl = 1e-3f;
        t = s / hl; if (t > 1) t = 1;
        x = rx[i] + hx * t; z = rz[i] + hz * t;
        yaw = atan2f(hx, -hz) * 57.29578f;
        g_sim_t = f_ / 30.0;
        t0 = plat_time();
        loads += cc_update(&c, x, z, far_m + 16, 100 + f_);
        t0 = plat_time() - t0;
        if (t0 > worst) worst = t0;
        make_view(&v, x - hx / hl * 6, hf_sample(&g_hf, x, z) + 3.2f, z - hz / hl * 6, yaw, 12, 74, far_m);
        for (iz = c.range[1]; iz <= c.range[3]; iz++)
            for (ix = c.range[0]; ix <= c.range[2]; ix++) {
                float bmin[3] = {ix * cs, -50, iz * cs}, bmax[3] = {(ix + 1) * cs, 150, (iz + 1) * cs};
                WChunk *w;
                if (lod_box_dist_xz(v.eye, bmin, bmax) > far_m - 40 || !mat_aabb_visible(v.planes, bmin, bmax)) continue;
                if (!pak_find(&c.pak, (uint32_t)(ix + 32768), (uint32_t)(iz + 32768), 0)) continue;
                w = cc_get(&c, ix, iz);
                if (!w) { hole = 1; continue; }
                if (w->file_near_verts && !w->has_near && lod_box_dist(v.eye, w->bmin, w->bmax) < near_m) {
                    lt = 1;
                    if (getenv("PN_BENCH_VERBOSE") && !(late % 8))
                        printf("  late chunk %d,%d (box %.0f m, centre %.0f m)\n", ix, iz, lod_box_dist(v.eye, w->bmin, w->bmax),
                               hypotf((ix + 0.5f) * cs - x, (iz + 0.5f) * cs - z));
                }
            }
        holes += hole;
        if (lt && getenv("PN_BENCH_VERBOSE") && !(late % 8)) printf("  late lod1 at frame %d (%.0f, %.0f)\n", f_, x, z);
        late += lt;
        if (hole && !run && getenv("PN_BENCH_VERBOSE")) printf("  hole run from frame %d at (%.0f, %.0f)\n", f_, x, z);
        run = hole ? run + 1 : 0;
        if (run > worst_run) worst_run = run;
        g_verts = 0;
        wr_draw(&c, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, 100 + f_);
        prof_frame();
    }
    printf("route %s: %.0f m at %.1f m/s, %d frames, holes %d (longest %d frames = %.0f ms), late lod1 %d, loads %d, "
           "worst cc_update %.2f ms (desktop), cache %.1f MB\n", route, total, speed, frames, holes, worst_run,
           worst_run * 1000.0 / 30, late, loads, worst * 1000, c.bytes / 1048576.0);
    cc_close(&c);
}

/* The vertex term follows docs/PERF.md. Add one screen of fill and the reported
 * PSPBench cache flush cost per material bind. 160 MP/s is a rounded, fog-derated
 * 8-bit indexed rate (270 MP/s without fog), and 514 MP/s is its flat-fill rate. */
static double texture_estimate(long verts, int sampled, int binds) {
    double pixels_per_second = sampled ? 160e6 : 514e6;
    return 1000.0 * (verts / GE_VPS + 480 * 272 / pixels_per_second) + binds * 0.007;
}

static int texture_precision(const char *pak, const int range[4], const WChunk *compact, float *uv, float *xyz) {
    static ChunkCache reference;
    char err[128];
    const WChunk *original;
    unsigned r, nruns = 0;
    if (cc_open(&reference, pak, 128, range, 8u << 20, err, sizeof(err)) != 0) return 0;
    reference.fmt = MESH_F32;
    cc_stream(&reference, 32, 15, 150, 1, g_frame++);
    original = cc_get(&reference, 0, -1);
    if (!original || !original->runs) { cc_close(&reference); return 0; }
    for (r = 0; r < WC_CELLS; r++) nruns += original->cell[r].tex_count;
    for (r = 0; r < nruns; r++) {
        const WTexRun *run = &original->runs[r], *packed = &compact->runs[r];
        const TVertex *v = (const TVertex *)((const char *)original->vbuf + original->tex_offset) + run->first;
        const MeshTV16 *q = (const MeshTV16 *)((const char *)compact->vbuf + compact->tex_offset) + packed->first;
        uint32_t i;
        if (run->material != packed->material || run->count != packed->count) {
            cc_close(&reference);
            return 0;
        }
        for (i = 0; i < run->count; i++) {
            TVertex d;
            mesh_decode_tex(MESH_T16, &d, q + i, 1, compact->mo, compact->ms);
            *uv = fmaxf(*uv, fmaxf(fabsf(v[i].u - d.u), fabsf(v[i].v - d.v)));
            *xyz = fmaxf(*xyz, fmaxf(fabsf(v[i].x - d.x),
                                    fmaxf(fabsf(v[i].y - d.y), fabsf(v[i].z - d.z))));
        }
    }
    cc_close(&reference);
    return *uv < 0.000489f && *xyz < 0.004f;
}

static unsigned report_material_spans(const WChunk *w, unsigned views) {
    unsigned cells[PN_MATERIALS] = {0}, old = 0, trimmed = 0, multi = 0, i, j;
    for (i = 0; i < WC_CELLS; i++)
        for (j = 0; j < w->cell[i].tex_count; j++)
            cells[w->runs[w->cell[i].tex_first + j].material - 1]++;
    for (i = 0; i < PN_MATERIALS; i++) {
        old += cells[i] * (cells[i] + 1) / 2;
        trimmed += cells[i];
    }
    for (i = 2; i <= WC_CELLS; i++) multi += g_material_spans[i];
    printf("PSP list candidates: %u reserved intervals, %u cell runs, %u single and %u merged eligible submissions across %u views.\n",
           old, trimmed, g_material_spans[1], multi, views);
    return trimmed;
}

static int bench_dense_cells(const char *root, ChunkCache *cache) {
    char path[512], err[128];
    const int range[4] = {0, 0, 0, 0};
    enum { VIEWS = 32 };
    snprintf(path, sizeof(path), "%s/dense-cells.pak", root);
    if (cc_open(cache, path, 128, range, 8u << 20, err, sizeof(err)) != 0) {
        fprintf(stderr, "%s\n", err);
        return 1;
    }
    if (cc_stream(cache, 64, 64, 180, 1, g_frame++) != 1) { cc_close(cache); return 1; }
    WChunk *w = cc_get(cache, 0, 0);
    wr_set_materials(1);
    memset(g_material_spans, 0, sizeof(g_material_spans));
    for (int i = 0; i < VIEWS; i++) {
        View v;
        float yaw = 360.0f * i / VIEWS, radians = yaw * 0.01745329252f;
        make_view(&v, 64 - 92 * sinf(radians), 42, 64 + 92 * cosf(radians), yaw, -25, 95, 240);
        wr_draw(cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
    }
    unsigned n = report_material_spans(w, VIEWS);
    cc_close(cache);
    return n != WC_CELLS || !g_material_spans[1] || !g_material_spans[2];
}

static int bench_textures(const char *root) {
    static const int counts[] = {18804, 19356};
    const int timing_frames = 20000;
    static ChunkCache cache;
    PntxSet set;
    char path[512], err[128];
    int range[4] = {0, -1, 0, -1};
    float uv_error = 0, xyz_error = 0;
    unsigned job;
    printf("| triangles | textures | draws | sampled tris | binds | cached bytes | vertex GE ms | GE incl. fill ms |\n"
           "|---:|---|---:|---:|---:|---:|---:|---:|\n");
    g_app.cfg.near_dist = 90;
    g_app.cfg.textures = 1;
    for (job = 0; job < sizeof(counts) / sizeof(counts[0]); job++) {
        uint64_t mask = 0;
        void *blob;
        View v;
        int on, id, ok = 1, daytime_draws = 0;
        WChunk *w;
        snprintf(path, sizeof(path), "%s/%d/textures/default.ptx", root, counts[job]);
        blob = ptx_load(&set, path);
        if (!blob) { fprintf(stderr, "Could not read %s\n", path); return 1; }
        for (id = 1; id <= PN_MATERIALS; id++)
            if (set.material[id].levels) mask |= UINT64_C(1) << (id - 1);
        plat_free_aligned(blob);
        snprintf(path, sizeof(path), "%s/%d/zones/wall/chunks.pak", root, counts[job]);
        if (cc_open(&cache, path, 128, range, 8u << 20, err, sizeof(err)) != 0) {
            fprintf(stderr, "%s\n", err);
            return 1;
        }
        cc_stream(&cache, 32, 15, 150, 1, g_frame++);
        w = cc_get(&cache, 0, -1);
        if (!w || w->tex_fmt != MESH_T16) { cc_close(&cache); return 1; }
        ok &= texture_precision(path, range, w, &uv_error, &xyz_error);
        g_app.cfg.textures = 1;
        wr_set_materials(mask);
        make_view(&v, 20, 8, 27, 0, 0, 90, 240);
        for (on = 0; on <= 1; on++) {
            int binds, sampled, repeat;
            double start;
            g_app.cfg.textures = on;
            memset(g_binds, 0, sizeof(g_binds));
            start = plat_time();
            for (repeat = 0; repeat < timing_frames; repeat++) {
                g_verts = 0;
                wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
                prof_frame();
            }
            printf("Renderer and profiler CPU: %.6f ms/frame (desktop).\n", (plat_time() - start) * 1000 / timing_frames);
            binds = prof_count(PC_TEX_BINDS);
            sampled = prof_count(PC_TEX_TRIS);
            daytime_draws = prof_count(PC_DRAWS);
            ok &= daytime_draws == 4 && daytime_draws == prof_count(PC_TEX_DRAWS);   /* fallback draws merge in material order too */
            printf("| %ld | %s | %d | %d | %d | %u | %.2f | %.2f |\n", g_verts / 3,
                   on ? "on" : "off", prof_count(PC_DRAWS), sampled, binds, cache.bytes,
                   1000.0 * g_verts / GE_VPS, texture_estimate(g_verts, sampled, binds));
            ok &= g_verts == counts[job] * 3 && sampled == on * counts[job] && binds == on * 4 && !g_bound;
            for (id = 1; id <= PN_MATERIALS; id++) ok &= g_binds[id] == (unsigned)(id <= 4 ? on * timing_frames : 0);
        }
        memset(g_material_spans, 0, sizeof(g_material_spans));
        wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
        report_material_spans(w, 1);
        {
            long submitted;
            int light_draws;
            daylight_mode_set(DAYLIGHT_NIGHT);
            r_world_light(daylight_state()->world_light);
            g_verts = g_full_light_verts = 0;
            wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
            prof_frame();
            submitted = g_verts - counts[job] * 3;
            light_draws = prof_count(PC_DRAWS) - daytime_draws;
            ok &= submitted == 32 * 6 && g_full_light_verts == submitted && light_draws == 2 &&
                  g_tint == daylight_state()->world_light;
            printf("Night overlay: %ld verts, %d draws, %.3f ms modeled GE vertex cost.\n",
                   submitted, light_draws, submitted / GE_VPS * 1000);
            daylight_mode_set(DAYLIGHT_DAY);
            r_world_light(UINT32_MAX);
        }
        /* Missing material still draws baked vertex colour. */
        wr_set_materials(mask & ~UINT64_C(1));
        g_verts = 0;
        wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
        ok &= g_verts == counts[job] * 3 && prof_count(PC_TEX_BINDS) == 3 &&
              prof_count(PC_TEX_TRIS) == counts[job] - (counts[job] / 8 + (counts[job] % 8 != 0)) * 2;
        wr_set_materials(mask);
        /* Force the CPU near clip plane through the slanted wall and check interpolated UV phase. */
        make_view(&v, 32, 8, -18.4f, 70, 0, 115, 240);
        g_clipped_tex_verts = 0;
        g_bad_clip_uv = 0;
        wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
        ok &= g_clipped_tex_verts > 0 && !g_bad_clip_uv;
        make_view(&v, 32, 8, 110, 0, 0, 65, 240);
        g_verts = 0;
        wr_draw(&cache, v.eye, (const float (*)[4])v.planes, WR_NEAR_PAD, g_frame++);
        prof_frame();
        ok &= g_verts == 8 * 3 && !prof_count(PC_TEX_BINDS) && !prof_count(PC_TEX_TRIS);
        cc_close(&cache);
        if (!ok) {
            fprintf(stderr, "Texture count, material batching, clipping or far-LOD check failed (%d tris, %u clipped vertices)\n",
                    counts[job], g_clipped_tex_verts);
            return 1;
        }
    }
    {
        View v;
        int yaw, pitch;
        long sky_verts = 0;
        daylight_mode_set(DAYLIGHT_NIGHT);
        for (yaw = 0; yaw < 360; yaw += 10) {
            for (pitch = -75; pitch <= 75; pitch += 5) {
                make_view(&v, 0, 0, 0, yaw, pitch, 80, 240);
                g_verts = 0;
                wr_draw_sky(&g_zone, v.clip, yaw, pitch);
                if (g_verts > sky_verts) sky_verts = g_verts;
            }
        }
        printf("Night sky sweep: at most %ld verts, %.3f ms modeled GE vertex cost "
               "(%.3f ms with the fixture overlays).\n", sky_verts, sky_verts / GE_VPS * 1000,
               (sky_verts + 32 * 6) / GE_VPS * 1000);
        daylight_mode_set(DAYLIGHT_DAY);
    }
    printf("Compact mesh max error vs float: %.6f repeats (%.4f texel at 128 px), %.3f mm in XYZ.\n",
           uv_error, uv_error * 128, xyz_error * 1000);
    return bench_dense_cells(root, &cache);
}

int main(int argc, char **argv) {
    char p[512], err[128];
    const char *dir = argc > 1 ? argv[1] : "data/zones/stanford";
    const char *ptx = argc > 4 ? argv[4] : "data/textures/world.ptx";
    PntxSet set;
    void *blob;
    uint64_t materials = 0;
    unsigned id;
    daylight_mode_set(DAYLIGHT_DAY);
    if (!strcmp(dir, "--textures")) return bench_textures(argc > 2 ? argv[2] : "build/texture-bench");
    g_app.cfg.near_dist = argc > 2 ? (float)atof(argv[2]) : 90;
    g_app.cfg.far_dist = argc > 3 ? (float)atof(argv[3]) : 0;
    g_app.cfg.adaptive = 0;
    g_zone.fog_start = 120;
    g_zone.fog_end = 220;
    snprintf(p, sizeof(p), "%s/height.bin", dir);
    if (hf_load(&g_hf, p, err, sizeof(err)) != 0) { printf("%s\n", err); return 1; }
    snprintf(p, sizeof(p), "%s/chunks.pak", dir);
    blob = ptx_load(&set, ptx);
    if (!blob) { fprintf(stderr, "Could not read %s\n", ptx); return 1; }
    for (id = 1; id <= PN_MATERIALS; id++)
        if (set.material[id].levels) materials |= UINT64_C(1) << (id - 1);
    plat_free_aligned(blob);
    g_app.cfg.textures = 1;
    wr_set_materials(materials);
    if (getenv("PN_BENCH_ROUTE")) {          /* streaming along a route only (bench_route) */
        bench_route(p, getenv("PN_BENCH_ROUTE"), getenv("PN_BENCH_SPEED") ? (float)atof(getenv("PN_BENCH_SPEED")) : 15);
        return 0;
    }
    snprintf(p, sizeof(p), "%s/skyline.bin", dir);
    sk_load(p);                              /* optional; PN_NO_SKYLINE=1 benches without it */
    snprintf(p, sizeof(p), "%s/chunks.pak", dir);
    printf("zone %s  near %.0f m  far %.0f m (old far %.0f m)  GE %.1fM verts/s\n\n", dir, wr_near_m(),
           wr_far_m(&g_zone), g_zone.fog_end + 20, GE_VPS / 1e6);
    printf("| view (worst yaw)       | old tri | GE ms | chk | new tri | GE ms | cells | clipT | oldMB | newMB | yaw   |\n");
    printf("|---|---|---|---|---|---|---|---|---|---|---|\n");
    if (getenv("PN_BENCH_NIGHT") && atoi(getenv("PN_BENCH_NIGHT"))) {   /* night: lit windows, glow past the fog */
        daylight_mode_set(DAYLIGHT_NIGHT);
        printf("night: far %.0f m, lit landmarks to %.0f m\n", wr_far_m(&g_zone), wr_glow_far_m(&g_zone));
    }
    if (getenv("PN_BENCH_SPOTS")) {          /* any zone: "x,z;x,z;..." eye level, 16-yaw sweep */
        const char *q = getenv("PN_BENCH_SPOTS");
        unsigned n = 0;
        for (;;) {
            char name[80];
            int len = 0;
            Spot s = {name, 0, 0, 0, 12, 60, 1, 0};
            if (n == 16 || sscanf(q, "%f,%f%n", &s.x, &s.z, &len) != 2 ||
                !isfinite(s.x) || !isfinite(s.z) || len > (int)sizeof(name) - 6 ||
                (q[len] != ';' && q[len] != '\0')) {
                fprintf(stderr, "Invalid PN_BENCH_SPOTS entry %u (limit: 16 spots)\n", n + 1);
                return 1;
            }
            /* Echo the requested coordinates so nearby spots retain distinct row labels. */
            snprintf(name, sizeof(name), "spot %.*s", len, q);
            bench_spot(p, &s, NULL);
            n++;
            if (!q[len]) return 0;
            q += len + 1;
        }
    }
    {
        static const Spot S[] = {
            {"Main Quad (inner)", -15, -35, 0, 12, 60, 1, 0},
            {"Quad front / Oval", 10, -190, 0, 12, 60, 1, 0},
            {"Hoover top (grapple)", 290, -22, 81, 20, 66, 1, 0},
            {"Hoover top, level", 290, -22, 81, 2, 66, 1, 0},
            {"Palm Drive, bike 13m/s", 182, -705, 0, 10, 74, 0, 194},
            {"Eng Quad", -380, -110, 0, 12, 60, 1, 0},
            {"Green Library", 245, 120, 0, 12, 60, 1, 0},
        };
        SpotStats stats[2] = {{0}};
        unsigned i;
        for (i = 0; i < sizeof(S) / sizeof(S[0]); i++) bench_spot(p, &S[i], i < 2 ? &stats[i] : NULL);
        for (i = 0; i < 2; i++) print_spot_stats(&stats[i]);
    }
    printf("\nstreaming (30 fps, %.1f MB/s + %.0f ms per read; hole = a chunk in the unfogged view not loaded)\n\n",
           MS_BPS / 1048576.0, MS_SEEK * 1000);
    printf("| run                        | speed    | frames | holes | late lod1 | loads | worst stream ms (desktop) | cache |\n");
    printf("|---|---|---|---|---|---|---|---|\n");
    bench_stream(p, "Palm Drive to the Oval, bike", 300, -1300, 330 - 180 + 15, 13, 60);
    bench_stream(p, "Palm Drive, grapple", 300, -1300, 165, 30, 30);
    bench_stream(p, "Campus E-W, grapple", -1500, 0, 90, 30, 90);
    return 0;
}
