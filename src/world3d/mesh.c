#include "mesh.h"
#include <math.h>
#include <string.h>

int mesh_vsize(int fmt) { return fmt == MESH_S16 ? (int)sizeof(MeshV16) : (int)sizeof(Vertex); }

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

void mesh_encode(int fmt, void *dst, const Vertex *src, uint32_t n, const float o[3], const float s[3]) {
    uint32_t i;
    if (fmt != MESH_S16) { memcpy(dst, src, (size_t)n * sizeof(Vertex)); return; }
    for (i = 0; i < n; i++) {
        MeshV16 *d = (MeshV16 *)dst + i;
        uint32_t c = src[i].abgr;
        uint32_t r = c & 0xff, g = (c >> 8) & 0xff, b = (c >> 16) & 0xff;
        d->c = (uint16_t)(((r * 31 + 127) / 255) | (((g * 63 + 127) / 255) << 5) | (((b * 31 + 127) / 255) << 11));
        d->x = q16(src[i].x, o[0], s[0]);
        d->y = q16(src[i].y, o[1], s[1]);
        d->z = q16(src[i].z, o[2], s[2]);
    }
}

void mesh_decode(int fmt, Vertex *dst, const void *src, uint32_t n, const float o[3], const float s[3]) {
    uint32_t i;
    const float k0 = s[0] / 32768.0f, k1 = s[1] / 32768.0f, k2 = s[2] / 32768.0f;
    if (fmt != MESH_S16) { memcpy(dst, src, (size_t)n * sizeof(Vertex)); return; }
    for (i = 0; i < n; i++) {
        const MeshV16 *v = (const MeshV16 *)src + i;
        uint32_t r = v->c & 31, g = (v->c >> 5) & 63, b = v->c >> 11;
        dst[i].abgr = 0xff000000u | (((b * 255 + 15) / 31) << 16) | (((g * 255 + 31) / 63) << 8) | ((r * 255 + 15) / 31);
        dst[i].x = o[0] + v->x * k0;
        dst[i].y = o[1] + v->y * k1;
        dst[i].z = o[2] + v->z * k2;
    }
}

void mesh_matrix(float m[16], const float o[3], const float s[3]) {
    memset(m, 0, 16 * sizeof(float));
    m[0] = s[0]; m[5] = s[1]; m[10] = s[2];
    m[12] = o[0]; m[13] = o[1]; m[14] = o[2]; m[15] = 1.0f;
}
