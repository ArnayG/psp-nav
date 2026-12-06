#include "mat.h"
#include <math.h>
#include <string.h>

#define M(m, r, c) (m)[(c) * 4 + (r)]

void mat_identity(float m[16]) {
    memset(m, 0, 16 * sizeof(float));
    m[0] = m[5] = m[10] = m[15] = 1.0f;
}

void mat_mul(float out[16], const float a[16], const float b[16]) {
    float t[16];
    int r, c, k;
    for (c = 0; c < 4; c++)
        for (r = 0; r < 4; r++) {
            float s = 0;
            for (k = 0; k < 4; k++) s += M(a, r, k) * M(b, k, c);
            M(t, r, c) = s;
        }
    memcpy(out, t, sizeof(t));
}

void mat_perspective(float m[16], float fovy_deg, float aspect, float zn, float zf) {
    float f = 1.0f / tanf(fovy_deg * 3.14159265f / 360.0f);
    memset(m, 0, 16 * sizeof(float));
    M(m, 0, 0) = f / aspect;
    M(m, 1, 1) = f;
    M(m, 2, 2) = (zf + zn) / (zn - zf);
    M(m, 2, 3) = 2.0f * zf * zn / (zn - zf);
    M(m, 3, 2) = -1.0f;
}

void mat_ortho(float m[16], float l, float r, float b, float t, float n, float f) {
    memset(m, 0, 16 * sizeof(float));
    M(m, 0, 0) = 2.0f / (r - l);
    M(m, 1, 1) = 2.0f / (t - b);
    M(m, 2, 2) = -2.0f / (f - n);
    M(m, 0, 3) = -(r + l) / (r - l);
    M(m, 1, 3) = -(t + b) / (t - b);
    M(m, 2, 3) = -(f + n) / (f - n);
    M(m, 3, 3) = 1.0f;
}

static void norm3(float v[3]) {
    float l = sqrtf(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
    if (l > 1e-9f) { v[0] /= l; v[1] /= l; v[2] /= l; }
}

void mat_look_at(float m[16], const float eye[3], const float at[3], const float up[3]) {
    float f[3] = {at[0] - eye[0], at[1] - eye[1], at[2] - eye[2]}, s[3], u[3];
    norm3(f);
    s[0] = f[1] * up[2] - f[2] * up[1];
    s[1] = f[2] * up[0] - f[0] * up[2];
    s[2] = f[0] * up[1] - f[1] * up[0];
    norm3(s);
    u[0] = s[1] * f[2] - s[2] * f[1];
    u[1] = s[2] * f[0] - s[0] * f[2];
    u[2] = s[0] * f[1] - s[1] * f[0];
    mat_identity(m);
    M(m, 0, 0) = s[0]; M(m, 0, 1) = s[1]; M(m, 0, 2) = s[2];
    M(m, 1, 0) = u[0]; M(m, 1, 1) = u[1]; M(m, 1, 2) = u[2];
    M(m, 2, 0) = -f[0]; M(m, 2, 1) = -f[1]; M(m, 2, 2) = -f[2];
    M(m, 0, 3) = -(s[0] * eye[0] + s[1] * eye[1] + s[2] * eye[2]);
    M(m, 1, 3) = -(u[0] * eye[0] + u[1] * eye[1] + u[2] * eye[2]);
    M(m, 2, 3) = (f[0] * eye[0] + f[1] * eye[1] + f[2] * eye[2]);
}

void mat_translate_scale(float m[16], float tx, float ty, float tz, float sx, float sy, float sz) {
    mat_identity(m);
    m[0] = sx; m[5] = sy; m[10] = sz;
    m[12] = tx; m[13] = ty; m[14] = tz;
}

void mat_frustum_planes(const float c[16], float p[6][4]) {
    int i, j;
    for (i = 0; i < 3; i++) {
        for (j = 0; j < 4; j++) {
            p[i * 2][j] = M(c, 3, j) + M(c, i, j);
            p[i * 2 + 1][j] = M(c, 3, j) - M(c, i, j);
        }
    }
    for (i = 0; i < 6; i++) {
        float l = sqrtf(p[i][0] * p[i][0] + p[i][1] * p[i][1] + p[i][2] * p[i][2]);
        if (l > 1e-9f) for (j = 0; j < 4; j++) p[i][j] /= l;
    }
}

int mat_aabb_visible(const float p[6][4], const float bmin[3], const float bmax[3]) {
    int i;
    for (i = 0; i < 6; i++) {
        float x = p[i][0] >= 0 ? bmax[0] : bmin[0];
        float y = p[i][1] >= 0 ? bmax[1] : bmin[1];
        float z = p[i][2] >= 0 ? bmax[2] : bmin[2];
        if (p[i][0] * x + p[i][1] * y + p[i][2] * z + p[i][3] < 0) return 0;
    }
    return 1;
}

int mat_project(const float c[16], float x, float y, float z, float *sx, float *sy, float *depth) {
    float cx = M(c, 0, 0) * x + M(c, 0, 1) * y + M(c, 0, 2) * z + M(c, 0, 3);
    float cy = M(c, 1, 0) * x + M(c, 1, 1) * y + M(c, 1, 2) * z + M(c, 1, 3);
    float cw = M(c, 3, 0) * x + M(c, 3, 1) * y + M(c, 3, 2) * z + M(c, 3, 3);
    if (cw < 0.05f) return 0;
    *sx = (cx / cw * 0.5f + 0.5f) * 480.0f;
    *sy = (0.5f - cy / cw * 0.5f) * 272.0f;
    if (depth) *depth = cw;
    return 1;
}

void mat_yaw_translate(float m[16], float yaw_deg, float tx, float ty, float tz) {
    float a = yaw_deg * 3.14159265f / 180.0f, c = cosf(a), s = sinf(a);
    mat_identity(m);
    m[0] = c;  m[2] = s;      /* column 0: image of +x */
    m[8] = -s; m[10] = c;     /* column 2: image of +z */
    m[12] = tx; m[13] = ty; m[14] = tz;
}
