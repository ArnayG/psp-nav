/* Ambient navigation graph loader and queries: see ambnav.h and docs/FORMATS.md "nav.bin". */
#include "ambnav.h"
#include "../platform/plat.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define HDR_BYTES 24
#define GRID_MAX_CELLS 65536

static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static uint32_t rd32(const uint8_t *p) { return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24); }

void nav_free(NavGraph *g) {
    if (g->mem) free(g->mem);
    if (g->file) plat_free_aligned(g->file);
    memset(g, 0, sizeof(*g));
}

static int cell_of(const NavGraph *g, int i) {
    int cx = (int)((nav_nx(g, i) - g->gx0) / g->gcell), cz = (int)((nav_nz(g, i) - g->gz0) / g->gcell);
    if (cx >= g->gw) cx = g->gw - 1;
    if (cz >= g->gh) cz = g->gh - 1;
    return cz * g->gw + cx;
}

static int fail(NavGraph *g, const char *why) {
    plat_log("ambient: nav.bin %s, ignored", why);
    g->file = NULL;   /* the caller still owns it on failure */
    nav_free(g);
    return 0;
}

int nav_load(NavGraph *g, void *file, size_t size) {
    const uint8_t *p = file;
    uint32_t nn, nc, nv, i, sum = 0;
    size_t need, mem;
    float x0 = 1e9f, z0 = 1e9f, x1 = -1e9f, z1 = -1e9f;
    uint8_t *m;
    memset(g, 0, sizeof(*g));
    g->file = file;
    if (!file || size < HDR_BYTES || memcmp(p, "PNNV", 4) || rd16(p + 4) != 1) return fail(g, "has a bad header");
    nn = rd32(p + 8); nc = rd32(p + 12); nv = rd32(p + 16);
    if (nn < 2 || nn > 65535 || nc < 1 || nc > 65535 || nv > 4000000) return fail(g, "has bad counts");
    need = HDR_BYTES + (size_t)nn * 8 + (size_t)nc * 8 + (size_t)nv * 2;
    if (need > size) return fail(g, "is truncated");
    if (((uintptr_t)file & 3) != 0) return fail(g, "is misaligned");
    g->left = (rd16(p + 6) & NAV_HF_LEFT) != 0;
    g->nn = (int)nn; g->nc = (int)nc; g->nv = (int)nv;
    g->node = (const NavNode *)(p + HDR_BYTES);
    g->chain = (const NavChain *)(p + HDR_BYTES + (size_t)nn * 8);
    g->vert = (const int8_t *)(p + HDR_BYTES + (size_t)nn * 8 + (size_t)nc * 8);
    for (i = 0; i < nc; i++) {
        const NavChain *c = &g->chain[i];
        if (c->a >= nn || c->b >= nn || (c->a == c->b && c->nv == 0) || nav_kind(c) > NAV_CROSS || c->nv + 2 > NAV_MAX_PTS)
            return fail(g, "has a bad chain");
        sum += c->nv;
    }
    if (sum != nv) return fail(g, "vertex count mismatch");
    for (i = 0; i < nn; i++) {
        float x = nav_nx(g, (int)i), z = nav_nz(g, (int)i);
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (z < z0) z0 = z;
        if (z > z1) z1 = z;
    }
    g->gcell = 32.0f;
    while (1) {
        g->gw = (int)((x1 - x0) / g->gcell) + 1; g->gh = (int)((z1 - z0) / g->gcell) + 1;
        if ((long)g->gw * g->gh <= GRID_MAX_CELLS) break;
        g->gcell *= 2;
    }
    g->gx0 = x0; g->gz0 = z0;
    mem = (size_t)(nn + 1) * 4 + (size_t)nc * 2 * 2 + (size_t)nc * 4 + (size_t)(g->gw * g->gh + 1) * 4 + (size_t)nn * 2 + nn + 16;
    g->mem = malloc(mem);
    if (!g->mem) return fail(g, "does not fit in memory");
    m = g->mem;
    g->adj_start = (uint32_t *)m; m += (size_t)(nn + 1) * 4;
    g->voff = (uint32_t *)m; m += (size_t)nc * 4;
    g->cell_start = (uint32_t *)m; m += (size_t)(g->gw * g->gh + 1) * 4;
    g->adj = (uint16_t *)m; m += (size_t)nc * 4;
    g->cell_node = (uint16_t *)m; m += (size_t)nn * 2;
    g->mode = m;
    /* CSR adjacency (counting sort), per-chain vertex offsets, node modes */
    memset(g->adj_start, 0, (size_t)(nn + 1) * 4);
    memset(g->mode, 0, nn);
    for (i = 0, sum = 0; i < nc; i++) {
        const NavChain *c = &g->chain[i];
        int md = nav_kind(c) == NAV_BIKE ? NAV_MODE_BIKE : NAV_MODE_WALK;
        g->voff[i] = sum; sum += c->nv;
        g->adj_start[c->a + 1]++; g->adj_start[c->b + 1]++;
        g->mode[c->a] |= (uint8_t)md; g->mode[c->b] |= (uint8_t)md;
    }
    /* prefix sums give each list's end; filling backwards leaves each entry at its list's start */
    for (i = 0; i < nn; i++) g->adj_start[i + 1] += g->adj_start[i];
    for (i = nc; i-- > 0;) {
        g->adj[--g->adj_start[g->chain[i].a + 1]] = (uint16_t)i;
        g->adj[--g->adj_start[g->chain[i].b + 1]] = (uint16_t)i;
    }
    for (i = 0; i < nn; i++) g->adj_start[i] = g->adj_start[i + 1];
    g->adj_start[nn] = 2 * nc;
    {   /* nodes by grid cell, the same way */
        int cells = g->gw * g->gh, c;
        memset(g->cell_start, 0, (size_t)(cells + 1) * 4);
        for (i = 0; i < nn; i++) g->cell_start[cell_of(g, (int)i) + 1]++;
        for (c = 0; c < cells; c++) g->cell_start[c + 1] += g->cell_start[c];
        for (i = nn; i-- > 0;) g->cell_node[--g->cell_start[cell_of(g, (int)i) + 1]] = (uint16_t)i;
        for (c = 0; c < cells; c++) g->cell_start[c] = g->cell_start[c + 1];
        g->cell_start[cells] = nn;
    }
    g->ok = 1;
    return 1;
}

int nav_chain_pts(const NavGraph *g, int ci, int from, float *xz) {
    const NavChain *c = &g->chain[ci];
    const int8_t *v = g->vert + 2 * (size_t)g->voff[ci];
    int n = c->nv + 2, i;
    float x = nav_nx(g, c->a), z = nav_nz(g, c->a);
    if (from != c->a && from != c->b) return 0;
    xz[0] = x; xz[1] = z;
    for (i = 0; i < c->nv; i++) {
        x += v[2 * i] * 0.25f; z += v[2 * i + 1] * 0.25f;
        xz[2 * (i + 1)] = x; xz[2 * (i + 1) + 1] = z;
    }
    xz[2 * (n - 1)] = nav_nx(g, c->b); xz[2 * (n - 1) + 1] = nav_nz(g, c->b);
    if (from == c->b && from != c->a)
        for (i = 0; i < n / 2; i++) {
            float tx = xz[2 * i], tz = xz[2 * i + 1];
            xz[2 * i] = xz[2 * (n - 1 - i)]; xz[2 * i + 1] = xz[2 * (n - 1 - i) + 1];
            xz[2 * (n - 1 - i)] = tx; xz[2 * (n - 1 - i) + 1] = tz;
        }
    return n;
}

int nav_nearest(const NavGraph *g, float x, float z, int mode, float r) {
    int cx0, cx1, cz0, cz1, cx, cz, best = -1;
    float bd = r * r;
    if (!g->ok || !(r > 0) || !isfinite(x) || !isfinite(z)) return -1;
    cx0 = (int)floorf((x - r - g->gx0) / g->gcell); cx1 = (int)floorf((x + r - g->gx0) / g->gcell);
    cz0 = (int)floorf((z - r - g->gz0) / g->gcell); cz1 = (int)floorf((z + r - g->gz0) / g->gcell);
    if (cx0 < 0) cx0 = 0;
    if (cz0 < 0) cz0 = 0;
    if (cx1 >= g->gw) cx1 = g->gw - 1;
    if (cz1 >= g->gh) cz1 = g->gh - 1;
    for (cz = cz0; cz <= cz1; cz++)
        for (cx = cx0; cx <= cx1; cx++) {
            int c = cz * g->gw + cx;
            uint32_t k;
            for (k = g->cell_start[c]; k < g->cell_start[c + 1]; k++) {
                int i = g->cell_node[k];
                float dx = nav_nx(g, i) - x, dz = nav_nz(g, i) - z, d = dx * dx + dz * dz;
                if (d < bd && (g->mode[i] & mode)) { bd = d; best = i; }
            }
        }
    return best;
}
