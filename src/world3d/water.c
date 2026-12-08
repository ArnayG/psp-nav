/* water.bin loading, validation and point queries (see water.h, docs/FORMATS.md "water.bin"). */
#include "water.h"
#include "../platform/plat.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>

#define HDR_SIZE 32
#define BODY_SIZE 16
#define DIR_SIZE 12
#define PIECE_HDR 12
#define MASK_BYTES (WT_MASK_CELLS * 2)
#define MAX_BODIES 4096

typedef struct { int16_t cx, cz; uint32_t off, size; int first; } Dir;   /* first: index into T.box */

static struct {
    uint8_t *blob;
    size_t size;
    int owned;                /* 1: free(), 2: plat_free_aligned() */
    float cs;
    int nbodies, nchunks;
    WaterBody *bodies;
    Dir *dir;
    float (*box)[4];          /* per piece, in file order: ring bounding box x0, z0, x1, z1 (m) */
    int *tfirst;              /* per piece: its first run in T.tblk */
    float (*tblk)[4];         /* bounding boxes of WT_TBLK-triangle runs (draw culling) */
    int npieces, nblk;
    int month;
} T;

static float (*g_ground)(float x, float z);
#define PAINT_CLEAR 0.03f   /* water drawn this far above the chunk's paint where that is higher */


static uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | p[1] << 8); }
static int16_t rds16(const uint8_t *p) { return (int16_t)rd16(p); }
static uint32_t rd32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

void wt_free(void) {
    if (T.owned == 1) free(T.blob);
    else if (T.owned == 2) plat_free_aligned(T.blob);
    free(T.bodies);
    free(T.dir);
    free(T.box);
    free(T.tfirst);
    free(T.tblk);
    memset(&T, 0, sizeof(T));
}

int wt_loaded(void) { return T.blob != NULL && T.nchunks > 0; }
int wt_body_count(void) { return T.nbodies; }
const WaterBody *wt_body(int i) { return i >= 0 && i < T.nbodies ? &T.bodies[i] : NULL; }
float wt_chunk_size(void) { return T.cs; }
void wt_set_month(int month) { T.month = month; }
void wt_set_ground(float (*ground)(float x, float z)) { g_ground = ground; }
float wt_lift_surface(float x, float z, float surface) {
    float g = g_ground ? g_ground(x, z) + PAINT_CLEAR : surface;
    return g > surface ? g : surface;
}

int wt_month_from_utc(int64_t utc) {   /* civil-from-days (proleptic Gregorian) */
    int64_t z = (utc >= 0 ? utc : utc - 86399) / 86400 + 719468, era = (z >= 0 ? z : z - 146096) / 146097;
    int64_t doe = z - era * 146097, yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    int64_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100), mp = (5 * doy + 2) / 153;
    return (int)(mp < 10 ? mp + 3 : mp - 9);
}

int wt_body_wet(int i) {
    const WaterBody *b = wt_body(i);
    if (!b) return 0;
    if ((b->flags & WF_SEASONAL) && T.month >= 1 && T.month <= 12) return T.month >= 12 || T.month <= 4;
    return 1;
}

static size_t pad4(size_t n) { return (n + 3) & ~(size_t)3; }

/* Parse the piece at p (inside [p, end)). Returns its byte length (multiple of 4), 0 when malformed.
 * full: also check the ring lengths and compute the ring bounding box (at load; the per-frame calls take
 * the box from T.box instead of rescanning every ring vertex). */
static size_t parse_piece(const uint8_t *p, const uint8_t *end, WaterPiece *o, int full) {
    size_t n, off = PIECE_HDR;
    int i, sum = 0;
    if ((size_t)(end - p) < PIECE_HDR) return 0;
    memset(o, 0, sizeof(*o));
    o->blob = p;
    o->body = rd16(p);
    o->has_mask = rd16(p + 2) & 1;
    o->nrings = rd16(p + 4);
    o->nring_verts = rd16(p + 6);
    o->nverts = rd16(p + 8);
    o->ntris = rd16(p + 10);
    n = PIECE_HDR + (o->has_mask ? MASK_BYTES : 0) + pad4((size_t)o->nrings * 2) + (size_t)o->nring_verts * 4 +
        (size_t)o->nverts * 4 + pad4((size_t)o->ntris * 6);
    if ((size_t)(end - p) < n) return 0;
    if (o->has_mask) { o->mask = (const uint16_t *)(p + off); off += MASK_BYTES; }
    o->ring_len = (const uint16_t *)(p + off);
    off += pad4((size_t)o->nrings * 2);
    o->ring_xz = (const int16_t *)(p + off);
    off += (size_t)o->nring_verts * 4;
    o->vert_xz = (const int16_t *)(p + off);
    off += (size_t)o->nverts * 4;
    o->tris = (const uint16_t *)(p + off);
    if (!full) return n;
    for (i = 0; i < o->nrings; i++) {
        int l = o->ring_len[i];
        if (l < 3) return 0;
        sum += l;
    }
    if (sum != o->nring_verts) return 0;
    o->x0 = o->z0 = 1e9f;
    o->x1 = o->z1 = -1e9f;
    for (i = 0; i < o->nring_verts; i++) {
        float x = o->ring_xz[2 * i] * 0.125f, z = o->ring_xz[2 * i + 1] * 0.125f;
        if (x < o->x0) o->x0 = x;
        if (x > o->x1) o->x1 = x;
        if (z < o->z0) o->z0 = z;
        if (z > o->z1) o->z1 = z;
    }
    return n;
}

static int validate_and_index(void) {
    const uint8_t *b = T.blob;
    uint32_t i;
    int pass;
    float cs;
    if (T.size < HDR_SIZE || memcmp(b, "PNWT", 4) || rd16(b + 4) != 1) return -1;
    memcpy(&cs, b + 8, 4);
    if (!(cs >= 8.0f && cs <= 4096.0f)) return -1;
    T.cs = cs;
    T.nbodies = (int)rd32(b + 12);
    T.nchunks = (int)rd32(b + 16);
    if (T.nbodies < 0 || T.nbodies > MAX_BODIES || T.nchunks < 0 || T.nchunks > 65536) return -1;
    if ((size_t)HDR_SIZE + (size_t)T.nbodies * BODY_SIZE + (size_t)T.nchunks * DIR_SIZE > T.size) return -1;
    T.bodies = calloc((size_t)(T.nbodies ? T.nbodies : 1), sizeof(WaterBody));
    T.dir = calloc((size_t)(T.nchunks ? T.nchunks : 1), sizeof(Dir));
    if (!T.bodies || !T.dir) return -1;
    for (i = 0; i < (uint32_t)T.nbodies; i++) {
        const uint8_t *q = b + HDR_SIZE + i * BODY_SIZE;
        WaterBody *w = &T.bodies[i];
        int lx = rds16(q + 10), lz = rds16(q + 12);
        w->surface = rds16(q) * 0.01f;
        w->kind = q[2];
        w->flags = q[3];
        w->depth = q[4] * 0.1f;
        w->edge = q[5] * 0.1f;
        w->shelf = q[6] * 0.1f;
        w->draw_dy = q[7] * 0.01f;
        if (w->kind >= WK_KINDS || w->edge > w->depth + 1e-3f) return -1;
        if (w->shelf > WT_SHORE_MARGIN) w->shelf = WT_SHORE_MARGIN;
        if (w->flags & WF_FLOW) {
            float fx = (int8_t)q[8], fz = (int8_t)q[9], l = sqrtf(fx * fx + fz * fz);
            if (l > 1) { w->flow[0] = fx / l; w->flow[1] = fz / l; }
        }
        w->has_ladder = !(lx == -32768 && lz == -32768);
        w->ladder[0] = lx * 0.125f;
        w->ladder[1] = lz * 0.125f;
    }
    for (i = 0; i < (uint32_t)T.nchunks; i++) {
        const uint8_t *q = b + HDR_SIZE + (size_t)T.nbodies * BODY_SIZE + i * DIR_SIZE;
        Dir *d = &T.dir[i];
        const uint8_t *p, *end;
        int np, k;
        d->cx = rds16(q);
        d->cz = rds16(q + 2);
        d->off = rd32(q + 4);
        d->size = rd32(q + 8);
        if ((d->off & 3) || d->off < HDR_SIZE || d->size < 4 || d->off > T.size || d->size > T.size - d->off) return -1;
        if (i && (T.dir[i - 1].cx > d->cx || (T.dir[i - 1].cx == d->cx && T.dir[i - 1].cz >= d->cz))) return -1;
        p = b + d->off;
        end = p + d->size;
        np = rd16(p);
        p += 4;
        d->first = T.npieces;
        for (k = 0; k < np; k++) {
            WaterPiece w;
            size_t n = parse_piece(p, end, &w, 1);
            int t;
            if (!n || w.body >= T.nbodies) return -1;
            for (t = 0; t < w.ntris * 3; t++)
                if (w.tris[t] >= w.nverts) return -1;
            p += n;
        }
        if (T.npieces > (1 << 24) - np) return -1;
        T.npieces += np;
    }
    T.box = malloc((size_t)(T.npieces ? T.npieces : 1) * sizeof(*T.box));   /* once per zone load */
    T.tfirst = malloc((size_t)(T.npieces ? T.npieces : 1) * sizeof(*T.tfirst));
    if (!T.box || !T.tfirst) return -1;
    for (pass = 0; pass < 2; pass++) {   /* 0: count the triangle runs, 1: fill the boxes */
        T.nblk = 0;
        for (i = 0; i < (uint32_t)T.nchunks; i++) {
            const Dir *d = &T.dir[i];
            const uint8_t *p = b + d->off, *end = p + d->size;
            int np = rd16(p), k;
            p += 4;
            for (k = 0; k < np; k++) {
                WaterPiece w;
                int nb, t;
                p += parse_piece(p, end, &w, 1);
                T.box[d->first + k][0] = w.x0; T.box[d->first + k][1] = w.z0;
                T.box[d->first + k][2] = w.x1; T.box[d->first + k][3] = w.z1;
                T.tfirst[d->first + k] = T.nblk;
                nb = (w.ntris + WT_TBLK - 1) / WT_TBLK;
                if (pass)
                    for (t = 0; t < nb; t++) {
                        float *bx = T.tblk[T.nblk + t];
                        int q, e = (t + 1) * WT_TBLK * 3 < w.ntris * 3 ? (t + 1) * WT_TBLK * 3 : w.ntris * 3;
                        bx[0] = bx[1] = 1e9f; bx[2] = bx[3] = -1e9f;
                        for (q = t * WT_TBLK * 3; q < e; q++) {
                            float x = w.vert_xz[2 * w.tris[q]] * 0.125f, z = w.vert_xz[2 * w.tris[q] + 1] * 0.125f;
                            if (x < bx[0]) bx[0] = x;
                            if (z < bx[1]) bx[1] = z;
                            if (x > bx[2]) bx[2] = x;
                            if (z > bx[3]) bx[3] = z;
                        }
                    }
                T.nblk += nb;
            }
        }
        if (!pass && !(T.tblk = malloc((size_t)(T.nblk ? T.nblk : 1) * sizeof(*T.tblk)))) return -1;
    }
    return 0;
}

int wt_load_mem(void *blob, size_t size, int owned) {
    int month = T.month;
    wt_free();
    T.month = month;
    if (!blob) return -1;
    T.blob = blob;
    T.size = size;
    T.owned = owned;
    if (((uintptr_t)blob & 3) || validate_and_index() < 0) {
        plat_log("water: invalid water.bin (%u bytes), no swimmable water", (unsigned)size);
        wt_free();
        T.month = month;
        return -2;
    }
    return 0;
}

int wt_load(const char *path) {
    size_t size = 0;
    void *blob;
    int r;
    if (getenv("PN_NO_WATER")) { wt_free(); return -1; }   /* A/B cost runs (autotest "env PN_NO_WATER=1") */
    blob = plat_load_file(path, &size);
    if (!blob) { wt_free(); return -1; }
    r = wt_load_mem(blob, size, 2);
    if (r == 0) plat_log("water: %s: %d bodies, %d wet chunks, %u bytes", path, T.nbodies, T.nchunks, (unsigned)size);
    return r;
}

static const Dir *find_chunk(int cx, int cz) {
    int lo = 0, hi = T.nchunks - 1;
    while (lo <= hi) {
        int mid = (lo + hi) >> 1;
        const Dir *d = &T.dir[mid];
        if (d->cx == cx && d->cz == cz) return d;
        if (d->cx < cx || (d->cx == cx && d->cz < cz)) lo = mid + 1;
        else hi = mid - 1;
    }
    return NULL;
}

int wt_chunk_pieces(int cx, int cz, WaterPiece *out, int max) {
    const Dir *d;
    const uint8_t *p, *end;
    int np, k, n = 0;
    if (!T.blob || !(d = find_chunk(cx, cz))) return 0;
    p = T.blob + d->off;
    end = p + d->size;
    np = rd16(p);
    p += 4;
    for (k = 0; k < np && n < max; k++) {
        size_t len = parse_piece(p, end, &out[n], 0);
        const float *bx = T.box[d->first + k];
        if (!len) break;
        out[n].x0 = bx[0]; out[n].z0 = bx[1]; out[n].x1 = bx[2]; out[n].z1 = bx[3];
        out[n].tblk = (const float (*)[4])T.tblk + T.tfirst[d->first + k];
        p += len;
        n++;
    }
    return n;
}

/* Even-odd containment over all rings of a piece, and the distance to the nearest ring edge. */
static int piece_contains(const WaterPiece *w, float x, float z, float *shore) {
    int r, k, base = 0, in = 0;
    float best = WT_SHORE_MARGIN * WT_SHORE_MARGIN;
    float qx = x * 8.0f, qz = z * 8.0f;   /* work in q8 units */
    for (r = 0; r < w->nrings; r++) {
        int n = w->ring_len[r];
        const int16_t *p = w->ring_xz + 2 * base;
        for (k = 0; k < n; k++) {
            int j = k + 1 == n ? 0 : k + 1;
            float ax = p[2 * k], az = p[2 * k + 1], bx = p[2 * j], bz = p[2 * j + 1];
            float ex = bx - ax, ez = bz - az, l2 = ex * ex + ez * ez, t, dx, dz, d2;
            if ((az > qz) != (bz > qz) && qx < ex * (qz - az) / (bz - az) + ax) in = !in;
            t = l2 > 1e-6f ? ((qx - ax) * ex + (qz - az) * ez) / l2 : 0;
            t = t < 0 ? 0 : t > 1 ? 1 : t;
            dx = ax + ex * t - qx; dz = az + ez * t - qz;
            d2 = (dx * dx + dz * dz) * (1.0f / 64.0f);
            if (d2 < best) best = d2;
        }
        base += n;
    }
    if (shore) *shore = sqrtf(best);
    return in;
}

int wt_query(float x, float z, PWater *w) {
    WaterPiece pc[8];
    int n, i, cx, cz;
    if (!T.blob || !(T.cs > 0) || !(x == x) || !(z == z) || fabsf(x) > 1e6f || fabsf(z) > 1e6f) return 0;
    cx = (int)floorf(x / T.cs);
    cz = (int)floorf(z / T.cs);
    n = wt_chunk_pieces(cx, cz, pc, 8);
    for (i = 0; i < n; i++) {
        const WaterPiece *p = &pc[i];
        const WaterBody *b = &T.bodies[p->body];
        float shore, depth;
        if (x < p->x0 || x > p->x1 || z < p->z0 || z > p->z1 || !wt_body_wet(p->body)) continue;
        if (!piece_contains(p, x, z, &shore)) continue;
        depth = b->shelf > 1e-3f ? b->edge + (b->depth - b->edge) * fminf(1.0f, shore / b->shelf) : b->depth;
        if (w) {
            float s = wt_lift_surface(x, z, b->surface);   /* the bottom stays at surface - depth */
            w->surface = s;
            w->depth = depth + (s - b->surface);
            w->kind = b->kind;
            w->flags = b->flags;
            w->body = p->body;
            w->ladder_d = b->has_ladder ? sqrtf((x - b->ladder[0]) * (x - b->ladder[0]) + (z - b->ladder[1]) * (z - b->ladder[1])) : 1e9f;
        }
        return 1;
    }
    return 0;
}

int wt_query_cb(void *u, float x, float z, PWater *w) { (void)u; return wt_query(x, z, w); }
