/* Physics stress test on real zone data: bots walk, sprint, ride and grapple into the buildings and props
 * of a built zone and every step is checked for the glitches players notice:
 *   INSIDE    centre inside a wall collider (clipped through a wall)
 *   OVERLAP   body more than 10 cm into a wall
 *   TELEPORT  horizontal move in one step much bigger than the speed allows (snaps)
 *   POP       sudden upward jump of more than a step without a jump/zip
 *   UNDER     feet below the terrain surface
 *   STUCK     holding the stick on open ground, no wall touched, but not moving
 *
 *   make -f Makefile.desktop phys-stress ZONE=data/private/zones/<zone> [X=.. Z=.. R=..]
 *   build/phys_stress ZONE_DIR [x z radius trials seed]
 * Exit status 1 on INSIDE / OVERLAP / UNDER / STUCK. TELEPORT and POP are warnings: a few small ones remain by
 * design (mantling onto a ledge within reach, the last few cm of push stepping off a roof edge). */
#include "../src/world3d/phys.h"
#include "../src/world3d/chunks.h"
#include "../src/data/pak.h"
#include "../src/core/json.h"
#include "../src/platform/plat.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAXR 512
static ChunkCache g_cc;
static Heightfield g_hf;
static int g_cs = 128, g_step = 2;
static float g_lift = 0.15f;
static const PRing *g_rings[MAXR];
static int g_nrings;

static float ground_cb(void *u, float x, float z) {
    (void)u;
    return phys_mesh_height(g_hf.dm, (int)g_hf.h.nx, (int)g_hf.h.nz, g_hf.h.x0, g_hf.h.z0, g_hf.h.cell, g_step, x, z) + g_lift;
}

static void gather(float x, float z, float r) {
    int dx, dz, i, k, span = (int)(r / g_cs) + 1, ccx = (int)floorf(x / g_cs), ccz = (int)floorf(z / g_cs);
    g_nrings = 0;
    for (dz = -span; dz <= span; dz++)
        for (dx = -span; dx <= span; dx++) {
            WChunk *w = cc_get(&g_cc, ccx + dx, ccz + dz);
            if (!w) continue;
            for (i = 0; i < w->ncols && g_nrings < MAXR; i++) {
                const PRing *g = &w->cols[i];
                int dup = -1;
                if (g->x1 < x - r || g->x0 > x + r || g->z1 < z - r || g->z0 > z + r) continue;
                for (k = 0; k < g_nrings && dup < 0; k++)
                    if (g_rings[k]->n == g->n && g_rings[k]->xz[0] == g->xz[0] && g_rings[k]->xz[1] == g->xz[1]) dup = k;
                if (dup < 0) g_rings[g_nrings++] = g;
                else if (g->has_top && !g_rings[dup]->has_top) g_rings[dup] = g;
            }
        }
}

static int roof_cb(void *u, float x, float z, float max_y, PRoofHit *hit) {
    return cc_roof_sample(u, x, z, max_y, hit);
}

static PEnv env(void) { return (PEnv){.ground = ground_cb, .u = &g_cc, .rings = g_rings, .nrings = g_nrings, .roof = roof_cb}; }
static float frand(void) { return (float)rand() / (float)RAND_MAX; }

enum { F_INSIDE, F_OVERLAP, F_TELEPORT, F_POP, F_UNDER, F_STUCK, F_N };
static const char *FN[F_N] = {"INSIDE", "OVERLAP", "TELEPORT", "POP", "UNDER", "STUCK"};
static const char *GN[] = {"walk", "bike", "grapple"};
static int g_count[F_N][GEAR_COUNT], g_shown[F_N], g_trace = -1;

static void report(int f, const Player *p, int trial, int step, float val) {
    g_count[f][p->gear]++;
    if (g_shown[f]++ < 6)
        printf("  %-8s %-7s trial %4d step %3d at %.2f %.2f %.2f  (%.3f)%s\n", FN[f], GN[p->gear], trial, step, p->pos[0], p->pos[1],
               p->pos[2], val, p->on_roof ? " roof" : "");
}

int main(int argc, char **argv) {
    char path[512], err[128];
    void *js;
    size_t n;
    JDoc doc;
    JNode *root;
    int range[4] = {-64, -64, 64, 64}, trial, trials, total = 0, f, g;
    float cx, cz, rad;
    if (argc < 2) { fprintf(stderr, "usage: %s ZONE_DIR [x z radius trials seed]\n", argv[0]); return 2; }
    snprintf(path, sizeof(path), "%s/zone.json", argv[1]);
    js = plat_load_file(path, &n);
    if (!js || json_parse(&doc, (char *)js) || !(root = doc.root)) { fprintf(stderr, "cannot read %s\n", path); return 2; }
    g_cs = (int)json_num(json_get(root, "chunk_size"), 128);
    for (f = 0; f < 4; f++) range[f] = (int)json_num(json_at(json_get(root, "chunk_range"), f), range[f]);
    {
        float mesh = (float)json_num(json_get(root, "terrain_mesh_m"), 0);
        g_lift = (float)json_num(json_get(root, "paint_lift_m"), 0.15);
        snprintf(path, sizeof(path), "%s/height.bin", argv[1]);
        if (hf_load(&g_hf, path, err, sizeof(err))) { fprintf(stderr, "%s\n", err); return 2; }
        g_step = mesh > 0 ? (int)(mesh / g_hf.h.cell + 0.5f) : 2;
    }
    cx = argc > 2 ? (float)atof(argv[2]) : (float)json_num(json_at(json_get(root, "default_spawn"), 0), 0);
    cz = argc > 3 ? (float)atof(argv[3]) : (float)json_num(json_at(json_get(root, "default_spawn"), 2), 0);
    rad = argc > 4 ? (float)atof(argv[4]) : 120;
    trials = argc > 5 ? atoi(argv[5]) : 600;
    srand(argc > 6 ? (unsigned)atoi(argv[6]) : 1);
    if (argc > 7) g_trace = atoi(argv[7]);   /* print every step of this trial */
    snprintf(path, sizeof(path), "%s/chunks.pak", argv[1]);
    if (cc_open(&g_cc, path, g_cs, range, 96u << 20, err, sizeof(err))) { fprintf(stderr, "cc_open: %s\n", err); return 2; }
    cc_stream(&g_cc, cx, cz, rad + 200, 400, 1);

    for (trial = 0; trial < trials; trial++) {
        Tunables t; Player p; PInput in; PEnv e;
        const PRing *tgt = NULL;
        float sx = 0, sz = 0, tx, tz, dirx, dirz, l, still = 0, moved = 0;
        int s, k, tries;
        phys_defaults(&t);
        memset(&p, 0, sizeof(p)); memset(&in, 0, sizeof(in));
        /* a building (or prop) near a random point, and a start 3-14 m outside it */
        for (tries = 0; tries < 50 && !tgt; tries++) {
            float px = cx + (frand() * 2 - 1) * rad, pz = cz + (frand() * 2 - 1) * rad, a;
            gather(px, pz, 40);
            if (!g_nrings) continue;
            tgt = g_rings[rand() % g_nrings];
            tx = (tgt->x0 + tgt->x1) * 0.5f; tz = (tgt->z0 + tgt->z1) * 0.5f;
            a = frand() * 6.2831853f;
            l = 0.5f * sqrtf((tgt->x1 - tgt->x0) * (tgt->x1 - tgt->x0) + (tgt->z1 - tgt->z0) * (tgt->z1 - tgt->z0)) + 3 + frand() * 11;
            sx = tx + cosf(a) * l; sz = tz + sinf(a) * l;
            gather(sx, sz, 48);
            e = env();
            if (phys_solid(&e, sx, ground_cb(NULL, sx, sz) + 0.5f, sz)) tgt = NULL;
            else { float x2 = sx, z2 = sz; if (phys_collide(&e, &x2, &z2, ground_cb(NULL, sx, sz), PHYS_RADIUS, NULL, NULL)) tgt = NULL; }
        }
        if (!tgt) continue;
        total++;
        p.gear = trial % 3;
        dirx = tx - sx; dirz = tz - sz; l = sqrtf(dirx * dirx + dirz * dirz); dirx /= l; dirz /= l;
        {   /* aim up to +-50 degrees off the centre so bots hit corners and slide along walls */
            float off = (frand() * 2 - 1) * 0.87f, c = cosf(off), sn = sinf(off), x2 = dirx * c - dirz * sn;
            dirz = dirx * sn + dirz * c; dirx = x2;
        }
        phys_reset(&p, sx, ground_cb(NULL, sx, sz), sz, atan2f(dirx, -dirz) / 0.01745329f);
        in.cam_yaw = 0;
        if (p.gear == GEAR_BIKE) { in.ay = -1; in.ax = (frand() * 2 - 1) * 0.15f; in.sprint = frand() < 0.5f; }
        else { in.ax = dirx; in.ay = dirz; in.sprint = p.gear == GEAR_WALK ? frand() < 0.7f : 0; }
        if (p.gear == GEAR_GRAPPLE && tgt->has_top && tgt->top > p.pos[1] + 2.5f && l < 60) {   /* fire at a roof corner, then zip onto the roof */
            k = rand() % tgt->n;
            in.have_target = 1;
            in.target[0] = tgt->xz[2 * k]; in.target[1] = tgt->top; in.target[2] = tgt->xz[2 * k + 1];
            in.fire = 1; in.fire_held = 1;
        }
        for (s = 0; s < 420; s++) {
            float ox = p.pos[0], oy = p.pos[1], oz = p.pos[2], ovy = p.vel[1] > 0 ? p.vel[1] : 0, ov = sqrtf(p.vel[0] * p.vel[0] + p.vel[2] * p.vel[2]), d, v, gy;
            int was_zip = p.zipping;
            gather(p.pos[0], p.pos[2], 48);
            e = env();
            in.jump = (p.gear == GEAR_GRAPPLE && s == 70) || frand() < 0.01f;
            phys_step(&p, &in, &t, &e, PHYS_DT);
            in.fire = 0;
            if (trial == g_trace && getenv("RINGS"))
                for (k = 0; k < g_nrings; k++) {
                    const PRing *r = g_rings[k];
                    int q;
                    if (phys_ring_dist(r, p.pos[0], p.pos[2]) > 3 && !phys_in_ring(r, p.pos[0], p.pos[2])) continue;
                    printf("      ring %d top %d %.2f n %d:", k, r->has_top, r->top, r->n);
                    for (q = 0; q < r->n && q < 12; q++) printf(" (%.1f,%.1f)", r->xz[2 * q], r->xz[2 * q + 1]);
                    printf("\n");
                }
            if (trial == g_trace)
                printf("    %3d pos %.2f %.2f %.2f vel %.1f %.1f %.1f att %d zip %d rope %.1f->%.1f rate %.1f g%d\n", s, p.pos[0], p.pos[1], p.pos[2],
                       p.vel[0], p.vel[1], p.vel[2], p.attached, p.zipping, p.rope_len, p.rope_target, p.reel_rate, p.on_ground);
            if (p.gear == GEAR_GRAPPLE && s == 150) { in.fire_held = 0; in.have_target = 0; in.ax = -dirz; in.ay = dirx; }   /* walk along the roof and off */
            for (k = 0; k < g_nrings; k++) {
                const PRing *r = g_rings[k];
                float dd;
                if (r->has_top && p.pos[1] >= r->top - PHYS_STEP) continue;
                if (p.pos[0] < r->x0 - PHYS_RADIUS || p.pos[0] > r->x1 + PHYS_RADIUS || p.pos[2] < r->z0 - PHYS_RADIUS || p.pos[2] > r->z1 + PHYS_RADIUS) continue;
                if (phys_in_ring(r, p.pos[0], p.pos[2])) { report(F_INSIDE, &p, trial, s, r->has_top ? r->top : -1); break; }
                dd = phys_ring_dist(r, p.pos[0], p.pos[2]);
                if (dd < PHYS_RADIUS - 0.1f) { report(F_OVERLAP, &p, trial, s, PHYS_RADIUS - dd); break; }
                if (p.gear == GEAR_BIKE) {   /* wheels too */
                    float ya = p.yaw * 0.01745329f, fx = sinf(ya), fz = -cosf(ya), wf, wr;
                    wf = phys_ring_dist(r, p.pos[0] + fx * BIKE_FRONT, p.pos[2] + fz * BIKE_FRONT);
                    wr = phys_ring_dist(r, p.pos[0] - fx * BIKE_REAR, p.pos[2] - fz * BIKE_REAR);
                    if (phys_in_ring(r, p.pos[0] + fx * BIKE_FRONT, p.pos[2] + fz * BIKE_FRONT) || wf < BIKE_WHEEL_R - 0.15f ||
                        phys_in_ring(r, p.pos[0] - fx * BIKE_REAR, p.pos[2] - fz * BIKE_REAR) || wr < BIKE_WHEEL_R - 0.15f) {
                        report(F_OVERLAP, &p, trial, s, BIKE_WHEEL_R - (wf < wr ? wf : wr)); break;
                    }
                }
            }
            d = sqrtf((p.pos[0] - ox) * (p.pos[0] - ox) + (p.pos[2] - oz) * (p.pos[2] - oz));
            v = sqrtf(p.vel[0] * p.vel[0] + p.vel[2] * p.vel[2]);
            if (d > (ov > v ? ov : v) * PHYS_DT * 1.5f + 0.08f + (p.attached ? 0.3f : 0) && !was_zip && !p.zipping)   /* + capped rope correction */ report(F_TELEPORT, &p, trial, s, d);
            if (p.pos[1] - oy > (p.vel[1] > ovy ? p.vel[1] : ovy) * PHYS_DT * 1.5f + 0.1f && !was_zip && !p.zipping && !(p.on_ground && p.pos[1] - oy <= PHYS_STEP + 1e-3f)) report(F_POP, &p, trial, s, p.pos[1] - oy);
            gy = ground_cb(NULL, p.pos[0], p.pos[2]);
            if (p.pos[1] < gy - 1e-3f) report(F_UNDER, &p, trial, s, gy - p.pos[1]);
            /* stuck: on the ground, stick held, nothing touched, yet not moving (over half a second) */
            if (p.gear != GEAR_GRAPPLE && p.on_ground && !p.wall_hit && s > 60) {
                moved += d; still += PHYS_DT;
                if (still >= 0.5f) { if (moved < 0.1f) report(F_STUCK, &p, trial, s, moved); still = moved = 0; }
            } else still = moved = 0;
        }
    }
    printf("%d trials around %.0f,%.0f r %.0f\n", total, cx, cz, rad);
    for (f = 0, n = 0; f < F_N; f++) {
        printf("  %-8s", FN[f]);
        for (g = 0; g < GEAR_COUNT; g++) {
            printf("  %s %d", GN[g], g_count[f][g]);
            if (f != F_TELEPORT && f != F_POP) n += (size_t)g_count[f][g];   /* those two: warnings (ledge mantles, edge pushes) */
        }
        printf("\n");
    }
    cc_close(&g_cc);
    return n ? 1 : 0;
}
