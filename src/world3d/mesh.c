#include "mesh.h"
#include <math.h>
#include <string.h>

int mesh_vsize(int fmt) { return fmt == MESH_S16 ? (int)sizeof(MeshV16) : (int)sizeof(Vertex); }
int mesh_tvsize(int fmt) {
    if (fmt == MESH_T16) return sizeof(MeshTV16);
    if (fmt == MESH_TWIDE) return sizeof(MeshTVWide);
    return sizeof(TVertex);
}

void mesh_frame(const float bmin[3], const float bmax[3], float o[3], float s[3]) {
    int k;
    for (k = 0; k < 3; k++) {
        o[k] = (bmin[k] + bmax[k]) * 0.5f;
        /* half extent, a hair larger so the extremes stay inside +-32767 */
        s[k] = (bmax[k] - bmin[k]) * 0.5f * 1.0001f + 1e-3f;
    }
}

static int16_t q16(float p, float o, float s) {
    float t = (p - o) / s * 32768.0f;
    long q = lrintf(t);
    return (int16_t)(q < -32767 ? -32767 : q > 32767 ? 32767 : q);
}

static MeshV16 encode_pos(uint32_t c, float x, float y, float z, const float o[3], const float s[3]) {
    uint32_t r = c & 0xff, g = (c >> 8) & 0xff, b = (c >> 16) & 0xff;
    uint16_t rgb = (uint16_t)(((r * 31 + 127) / 255) | (((g * 63 + 127) / 255) << 5) | (((b * 31 + 127) / 255) << 11));
    MeshV16 p = {rgb, q16(x, o[0], s[0]), q16(y, o[1], s[1]), q16(z, o[2], s[2])};
    return p;
}

static uint32_t decode_color(uint16_t c) {
    uint32_t r = c & 31, g = (c >> 5) & 63, b = c >> 11;
    return 0xff000000u | (((b * 255 + 15) / 31) << 16) | (((g * 255 + 31) / 63) << 8) | ((r * 255 + 15) / 31);
}

void mesh_encode(int fmt, void *dst, const Vertex *src, uint32_t n, const float o[3], const float s[3]) {
    uint32_t i;
    if (fmt != MESH_S16) { memcpy(dst, src, (size_t)n * sizeof(Vertex)); return; }
    for (i = 0; i < n; i++)
        ((MeshV16 *)dst)[i] = encode_pos(src[i].abgr, src[i].x, src[i].y, src[i].z, o, s);
}

void mesh_decode(int fmt, Vertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]) {
    uint32_t i;
    const float k0 = s[0] / 32768.0f, k1 = s[1] / 32768.0f, k2 = s[2] / 32768.0f;
    if (fmt != MESH_S16) { memcpy(dst, src, (size_t)n * sizeof(Vertex)); return; }
    for (i = 0; i < n; i++) {
        const MeshV16 *v = (const MeshV16 *)src + i;
        dst[i].abgr = decode_color(v->c);
        dst[i].x = o[0] + v->x * k0;
        dst[i].y = o[1] + v->y * k1;
        dst[i].z = o[2] + v->z * k2;
    }
}

/* Subtract a common integer per triangle and axis. Repeat sampling and interpolation are unchanged. */
static void uv_origin(const TVertex *v, float *u, float *t) {
    *u = floorf(fminf(v[0].u, fminf(v[1].u, v[2].u)));
    *t = floorf(fminf(v[0].v, fminf(v[1].v, v[2].v)));
}

int mesh_uv_fits(const TVertex *v) {
    float u, t;
    const float limit = 65535.0f / MESH_UV_STEPS;
    uv_origin(v, &u, &t);
    return fmaxf(v[0].u, fmaxf(v[1].u, v[2].u)) - u <= limit &&
           fmaxf(v[0].v, fmaxf(v[1].v, v[2].v)) - t <= limit;
}

void mesh_encode_tex(int fmt, void *dst, const TVertex *v, const float o[3], const float s[3]) {
    float u, t;
    int i;
    uv_origin(v, &u, &t);
    for (i = 0; i < 3; i++) {
        TVertex a = v[i];
        a.u -= u;
        a.v -= t;
        if (fmt == MESH_TF32) ((TVertex *)dst)[i] = a;
        else {
            MeshV16 p = encode_pos(a.abgr, a.x, a.y, a.z, o, s);
            if (fmt == MESH_T16) {
                MeshTV16 q = {(uint16_t)lrintf(a.u * MESH_UV_STEPS), (uint16_t)lrintf(a.v * MESH_UV_STEPS), p};
                ((MeshTV16 *)dst)[i] = q;
            } else {
                MeshTVWide q = {a.u, a.v, p};
                ((MeshTVWide *)dst)[i] = q;
            }
        }
    }
}

void mesh_decode_tex(int fmt, TVertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]) {
    uint32_t i;
    const float k0 = s[0] / 32768.0f, k1 = s[1] / 32768.0f, k2 = s[2] / 32768.0f;
    if (fmt == MESH_TF32) { memcpy(dst, src, (size_t)n * sizeof(TVertex)); return; }
    for (i = 0; i < n; i++) {
        const MeshV16 *p;
        if (fmt == MESH_T16) {
            const MeshTV16 *v = (const MeshTV16 *)src + i;
            dst[i].u = v->u / MESH_UV_STEPS;
            dst[i].v = v->v / MESH_UV_STEPS;
            p = &v->p;
        } else {
            const MeshTVWide *v = (const MeshTVWide *)src + i;
            dst[i].u = v->u;
            dst[i].v = v->v;
            p = &v->p;
        }
        dst[i].abgr = decode_color(p->c);
        dst[i].x = o[0] + k0 * p->x;
        dst[i].y = o[1] + k1 * p->y;
        dst[i].z = o[2] + k2 * p->z;
    }
}

void mesh_matrix(float m[16], const float o[3], const float s[3]) {
    memset(m, 0, 16 * sizeof(float));
    m[0] = s[0]; m[5] = s[1]; m[10] = s[2];
    m[12] = o[0]; m[13] = o[1]; m[14] = o[2]; m[15] = 1.0f;
}

void mesh_blend(int fmt, void *dst, const void *pairs, uint32_t n, float s) {
    uint32_t i;
    float t = 0.5f + 0.5f * s;   /* weight of the second vertex of each pair, as the PSP GE morph uses */
    if (fmt == MESH_S16) {
        const MeshV16 *p = pairs;
        MeshV16 *o = dst;
        int32_t q = (int32_t)lrintf(t * 65536.0f);   /* 16.16 fixed point, rounded: no float per vertex */
        for (i = 0; i < n; i++, p += 2) {
            o[i].c = p[0].c;
            o[i].x = (int16_t)(p[0].x + (((p[1].x - p[0].x) * q + 32768) >> 16));
            o[i].y = (int16_t)(p[0].y + (((p[1].y - p[0].y) * q + 32768) >> 16));
            o[i].z = (int16_t)(p[0].z + (((p[1].z - p[0].z) * q + 32768) >> 16));
        }
    } else {
        const Vertex *p = pairs;
        Vertex *o = dst;
        for (i = 0; i < n; i++, p += 2) {
            o[i].abgr = p[0].abgr;
            o[i].x = p[0].x + (p[1].x - p[0].x) * t;
            o[i].y = p[0].y + (p[1].y - p[0].y) * t;
            o[i].z = p[0].z + (p[1].z - p[0].z) * t;
        }
    }
}

void mesh_decode_pairs(int fmt, Vertex *dst, const void *pairs, uint32_t n, const float o[3], const float s[3], float sw) {
    uint32_t i;
    float t = 0.5f + 0.5f * sw;
    if (fmt != MESH_S16) { mesh_blend(fmt, dst, pairs, n, sw); return; }
    {
        const float k0 = s[0] / 32768.0f, k1 = s[1] / 32768.0f, k2 = s[2] / 32768.0f;
        const MeshV16 *p = pairs;
        for (i = 0; i < n; i++, p += 2) {
            dst[i].abgr = decode_color(p[0].c);
            dst[i].x = o[0] + (p[0].x + (p[1].x - p[0].x) * t) * k0;
            dst[i].y = o[1] + (p[0].y + (p[1].y - p[0].y) * t) * k1;
            dst[i].z = o[2] + (p[0].z + (p[1].z - p[0].z) * t) * k2;
        }
    }
}
