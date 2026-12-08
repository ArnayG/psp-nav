/* Camera-only collision surfaces: the drawn terrain mesh and the pitched roof faces (PNRF facets plus the
 * gable walls between a facet ring's eave and its roof). The rings still model every wall up to the eave;
 * these close what the rings leave open, so a boom pulled in over a ridge or across a gable cannot end up
 * inside the visible surface (review 5, findings 1 and 2). Pure queries: no allocation, no state. */
#include "camera_geometry.h"
#include <math.h>
#include <string.h>

typedef void (*Visit)(void *query, const float a[3], const float b[3], const float c[3]);

static int cell_at(float value, float origin, float size, int count) {
    int i = (int)floorf((value - origin) / size);
    return i < 0 ? 0 : i >= count ? count - 1 : i;
}

static void terrain(const CameraGeometry *g, const float lo[3], const float hi[3],
                    Visit visit, void *query) {
    const Heightfield *h = g->heightfield;
    int step = g->terrain_step, i, j, i0, i1, j0, j1, nx, nz;
    float x0, z0, size;
    if (!h) {
        const float a[3] = {lo[0], 0, lo[2]}, b[3] = {hi[0], 0, lo[2]};
        const float c[3] = {hi[0], 0, hi[2]}, d[3] = {lo[0], 0, hi[2]};
        if (lo[1] <= 0 && hi[1] >= 0) {
            visit(query, a, b, c);
            visit(query, a, c, d);
        }
        return;
    }
    if (step < 1) step = 1;
    nx = ((int)h->h.nx - 1) / step;
    nz = ((int)h->h.nz - 1) / step;
    if (nx < 1 || nz < 1) return;
    size = h->h.cell * step;
    x0 = h->h.x0; z0 = h->h.z0;
    i0 = cell_at(lo[0] - 0.001f, x0, size, nx); i1 = cell_at(hi[0], x0, size, nx);
    j0 = cell_at(lo[2] - 0.001f, z0, size, nz); j1 = cell_at(hi[2], z0, size, nz);
    for (j = j0; j <= j1; j++)
        for (i = i0; i <= i1; i++) {
            size_t p = (size_t)(j * step) * h->h.nx + i * step, row = (size_t)h->h.nx * step;
            float x = x0 + i * size, z = z0 + j * size;
            float a[3] = {x, h->dm[p] * 0.1f + g->paint_lift, z};
            float b[3] = {x + size, h->dm[p + step] * 0.1f + g->paint_lift, z};
            float c[3] = {x + size, h->dm[p + row + step] * 0.1f + g->paint_lift, z + size};
            float d[3] = {x, h->dm[p + row] * 0.1f + g->paint_lift, z + size};
            if (fmaxf(fmaxf(a[1], b[1]), fmaxf(c[1], d[1])) < lo[1] ||
                fminf(fminf(a[1], b[1]), fminf(c[1], d[1])) > hi[1]) continue;
            visit(query, a, b, c);
            visit(query, a, c, d);
        }
}

/* Clip a wall edge to a convex roof footprint. Its part above the eave closes the gable,
 * including under an overhang, without extending vertical walls down from the roof's edges. */
static void gable(const float *a, const float *b, float eave, float roof[][3], int n, float dx, float dz,
                  const float lo[3], const float hi[3], Visit visit, void *query) {
    float start = 0, end = 1, ex = b[0] - a[0], ez = b[1] - a[1];
    float base[2][3], top[2][3], y0, dy, t;
    int i;
    if (fminf(a[0], b[0]) > hi[0] || fmaxf(a[0], b[0]) < lo[0] ||
        fminf(a[1], b[1]) > hi[2] || fmaxf(a[1], b[1]) < lo[2]) return;
    for (i = 0; i < n; i++) {
        const float *p = roof[i], *q = roof[(i + 1) % n];
        float fx = q[0] - p[0], fz = q[2] - p[2];
        float side = fx * (a[1] - p[2]) - fz * (a[0] - p[0]) + 0.01f * (fabsf(fx) + fabsf(fz));
        float rate = fx * ez - fz * ex;
        if (rate > 0) start = fmaxf(start, -side / rate);
        else if (rate < 0) end = fminf(end, -side / rate);
        else if (side < 0) return;
        if (start >= end) return;
    }
    y0 = roof[0][1] + dx * (a[0] - roof[0][0]) + dz * (a[1] - roof[0][2]);
    dy = dx * ex + dz * ez;
    if (dy > 0) start = fmaxf(start, (eave - y0) / dy);
    else if (dy < 0) end = fminf(end, (eave - y0) / dy);
    else if (y0 <= eave) return;
    if (start >= end || fmaxf(y0 + start * dy, y0 + end * dy) < lo[1]) return;
    for (i = 0; i < 2; i++) {
        t = i ? end : start;
        base[i][0] = top[i][0] = a[0] + ex * t;
        base[i][2] = top[i][2] = a[1] + ez * t;
        base[i][1] = eave;
        top[i][1] = y0 + dy * t;
    }
    visit(query, base[0], base[1], top[0]);
    visit(query, top[0], base[1], top[1]);
}

static void roofs(const WChunk *w, int size, const float lo[3], const float hi[3],
                  Visit visit, void *query) {
    const uint8_t *data = (const uint8_t *)(w->roof_grid + w->roof_cell[WC_CELLS]);
    float ox = (float)w->cx * size, oz = (float)w->cz * size, cell = (float)size / WC_GRID;
    int ix0 = cell_at(lo[0] - 0.01f, ox, cell, WC_GRID), ix1 = cell_at(hi[0] + 0.01f, ox, cell, WC_GRID);
    int iz0 = cell_at(lo[2] - 0.01f, oz, cell, WC_GRID), iz1 = cell_at(hi[2] + 0.01f, oz, cell, WC_GRID);
    int ix, iz;
    for (iz = iz0; iz <= iz1; iz++)
        for (ix = ix0; ix <= ix1; ix++) {
            int current = iz * WC_GRID + ix;
            uint32_t i;
            for (i = w->roof_cell[current]; i < w->roof_cell[current + 1]; i++) {
                const uint8_t *p = data + w->roof_grid[i];
                RoofFacet facet;
                int16_t xz[PNRF_MAX_POINTS][2];
                float roof[PNRF_MAX_POINTS][3], x0, x1, z0, z1, y0, y1, dx, dz;
                int j;
                memcpy(&facet, p, sizeof(facet));
                memcpy(xz, p + sizeof(facet), facet.n * sizeof(*xz));
                x0 = x1 = xz[0][0]; z0 = z1 = xz[0][1];
                for (j = 1; j < facet.n; j++) {
                    x0 = fminf(x0, xz[j][0]); x1 = fmaxf(x1, xz[j][0]);
                    z0 = fminf(z0, xz[j][1]); z1 = fmaxf(z1, xz[j][1]);
                }
                /* Each facet is indexed in several cells. Visit it in the first queried cell only. */
                if (ix > ix0 && ix > cell_at(x0 - 1, 0, cell * 100, WC_GRID)) continue;
                if (iz > iz0 && iz > cell_at(z0 - 1, 0, cell * 100, WC_GRID)) continue;
                x0 = ox + x0 * 0.01f; x1 = ox + x1 * 0.01f;
                z0 = oz + z0 * 0.01f; z1 = oz + z1 * 0.01f;
                if (x0 > hi[0] || x1 < lo[0] || z0 > hi[2] || z1 < lo[2]) continue;
                dx = facet.dx / 65536.0f; dz = facet.dz / 65536.0f;
                y0 = y1 = facet.y_dm * 0.1f;
                for (j = 0; j < facet.n; j++) {
                    roof[j][0] = ox + xz[j][0] * 0.01f;
                    roof[j][1] = facet.y_dm * 0.1f +
                        0.01f * (dx * (xz[j][0] - xz[0][0]) + dz * (xz[j][1] - xz[0][1]));
                    roof[j][2] = oz + xz[j][1] * 0.01f;
                    y0 = fminf(y0, roof[j][1]); y1 = fmaxf(y1, roof[j][1]);
                }
                if (y1 < lo[1]) continue;
                if (y0 <= hi[1])
                    for (j = 1; j + 1 < facet.n; j++) visit(query, roof[0], roof[j], roof[j + 1]);
                for (j = 0; j < w->ncols; j++) {
                    const PRing *r = &w->cols[j];
                    int k;
                    if (r->has_top != RING_TOP_FACETS || r->top >= y1 || r->top > hi[1] ||
                        r->x1 < fmaxf(lo[0], x0) || r->x0 > fminf(hi[0], x1) ||
                        r->z1 < fmaxf(lo[2], z0) || r->z0 > fminf(hi[2], z1)) continue;
                    for (k = 0; k < r->n; k++)
                        gable(r->xz + 2 * k, r->xz + 2 * ((k + 1) % r->n), r->top, roof, facet.n,
                              dx, dz, lo, hi, visit, query);
                }
            }
        }
}

static void visit_surfaces(const CameraGeometry *g, int with_terrain, const float lo[3], const float hi[3],
                           Visit visit, void *query) {
    const ChunkCache *c = g->chunks;
    int cx0, cx1, cz0, cz1, i;
    if (with_terrain) terrain(g, lo, hi, visit, query);
    if (!c) return;
    cx0 = (int)floorf((lo[0] - 0.01f) / c->chunk_size); cx1 = (int)floorf((hi[0] + 0.01f) / c->chunk_size);
    cz0 = (int)floorf((lo[2] - 0.01f) / c->chunk_size); cz1 = (int)floorf((hi[2] + 0.01f) / c->chunk_size);
    for (i = 0; i < WC_SLOTS; i++) {
        const WChunk *w = &c->slot[i];
        if (w->used && w->roof_grid && w->cx >= cx0 && w->cx <= cx1 && w->cz >= cz0 && w->cz <= cz1)
            roofs(w, c->chunk_size, lo, hi, visit, query);
    }
}

/* ---- sphere sweep / point distance against the visited triangles ---- */

/* Entry root of |offset + dir * t|^2 = radius^2, via the product of the roots (no cancellation at close
 * contacts). The caller checks the feature's extent. */
static float sweep_root(float a, float b, float c, float best) {
    float disc;
    if (a == 0 || b >= 0 || c < 0) return best;
    disc = b * b - a * c;
    if (disc < 0) return best;
    return c / (-b + sqrtf(disc));
}

typedef struct {
    const float *p, *dir;   /* dir NULL: point distance */
    float best, rr;         /* sweep: contact distance and radius^2; distance: rr = best distance^2 */
} Query;

static float dot3(const float a[3], const float b[3]) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

static void cross3(float out[3], const float a[3], const float b[3]) {
    out[0] = a[1] * b[2] - a[2] * b[1];
    out[1] = a[2] * b[0] - a[0] * b[2];
    out[2] = a[0] * b[1] - a[1] * b[0];
}

/* Does the point (offset + dir * t from each vertex) project inside the triangle? Either winding. */
static int within_triangle(const float normal[3], float edge[3][3], float offset[3][3], const float *dir, float t) {
    int i, k;
    for (i = 0; i < 3; i++) {
        float v[3], cross[3];
        for (k = 0; k < 3; k++) v[k] = offset[i][k] + (dir ? dir[k] * t : 0);
        cross3(cross, edge[i], v);
        if (dot3(cross, normal) < 0) return 0;
    }
    return 1;
}

static void triangle(void *query, const float a[3], const float b[3], const float c[3]) {
    Query *q = query;
    const float *v[3] = {a, b, c};
    float edge[3][3], offset[3][3], normal[3], nn, h;
    int i, k;
    if (q->dir && q->best <= 0) return;
    for (i = 0; i < 3; i++)
        for (k = 0; k < 3; k++) {
            edge[i][k] = v[(i + 1) % 3][k] - v[i][k];
            offset[i][k] = q->p[k] - v[i][k];
        }
    cross3(normal, edge[0], edge[1]);
    nn = dot3(normal, normal);
    if (nn <= 1e-12f) return;
    h = dot3(normal, offset[0]);

    /* The face, then the three capsules that round its edges. */
    if (h * h < q->rr * nn && within_triangle(normal, edge, offset, NULL, 0)) {
        if (q->dir) { q->best = 0; return; }
        q->rr = h * h / nn;
    }
    if (q->dir) {
        float rate = dot3(normal, q->dir);
        if (h * rate < 0) {
            float t = (copysignf(sqrtf(q->rr * nn), h) - h) / rate;
            if (t >= 0 && t < q->best && within_triangle(normal, edge, offset, q->dir, t)) q->best = t;
        }
    }
    for (i = 0; i < 3; i++) {
        float ee = dot3(edge[i], edge[i]), u, t, r[3], d2;
        if (ee <= 1e-12f) continue;
        u = dot3(edge[i], offset[i]) / ee;
        t = fminf(1, fmaxf(0, u));
        for (k = 0; k < 3; k++) r[k] = offset[i][k] - t * edge[i][k];
        d2 = dot3(r, r);
        if (!q->dir) {
            q->rr = fminf(q->rr, d2);
            continue;
        }
        if (d2 < q->rr) { q->best = 0; return; }
        /* The edge's start vertex (each vertex starts one edge), then the cylinder around the edge. */
        t = sweep_root(dot3(q->dir, q->dir), dot3(offset[i], q->dir), dot3(offset[i], offset[i]) - q->rr, q->best);
        if (t < q->best) q->best = t;
        {
            float du = dot3(edge[i], q->dir) / ee, rate[3];
            for (k = 0; k < 3; k++) {
                r[k] = offset[i][k] - u * edge[i][k];
                rate[k] = q->dir[k] - du * edge[i][k];
            }
            t = sweep_root(dot3(rate, rate), dot3(r, rate), dot3(r, r) - q->rr, q->best);
            if (t < q->best && u + t * du >= 0 && u + t * du <= 1) q->best = t;
        }
    }
}

static float ground_at(const CameraGeometry *g, float x, float z) {
    const Heightfield *h = g->heightfield;
    if (!h) return 0;
    return phys_mesh_height(h->dm, (int)h->h.nx, (int)h->h.nz, h->h.x0, h->h.z0, h->h.cell,
                            g->terrain_step < 1 ? 1 : g->terrain_step, x, z) + g->paint_lift;
}

float camera_geometry_query(void *u, const float p[3], const float dir[3], float best, float radius) {
    const CameraGeometry *g = u;
    Query q;
    float lo[3], hi[3];
    int k, with_terrain = 1;
    if (!g || best <= 0) return best;
    if (p[1] < ground_at(g, p[0], p[2])) {
        /* Below the drawn ground (a pivot under a water surface the DEM keeps flat): a sweep ignores the
         * terrain rather than pinning the eye underground; a point there has no clearance. */
        if (!dir) return 0;
        with_terrain = 0;
    }
    q.p = p;
    q.dir = dir;
    q.best = dir ? best : 0;
    q.rr = dir ? radius * radius : best * best;
    for (k = 0; k < 3; k++) {
        float d = dir ? dir[k] * best : 0, r = dir ? radius : best;
        lo[k] = p[k] + fminf(0, d) - r;
        hi[k] = p[k] + fmaxf(0, d) + r;
    }
    visit_surfaces(g, with_terrain, lo, hi, triangle, &q);
    return dir ? q.best : sqrtf(q.rr);
}
