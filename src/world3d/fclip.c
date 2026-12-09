#include "fclip.h"

#define FCLIP_MAXV 9   /* a convex 4-gon gains at most one vertex per plane: 4 + 5 */

typedef struct { float x, y, z, c[4]; } CV;

static float plane_d(const float planes[6][4], int k, float near_margin, const CV *v) {
    const float *pl = planes[k == 0 ? 4 : k - 1];
    return pl[0] * v->x + pl[1] * v->y + pl[2] * v->z + pl[3] - (k == 0 ? near_margin : 0);
}

int fclip_poly(const float planes[6][4], float near_margin, const Vertex *in, int n, Vertex *out, int cap) {
    CV pa[FCLIP_MAXV], pb[FCLIP_MAXV], *a = pa, *b = pb;
    int j, k, np = n, w = 0;
    if (n < 3 || n > 4) return 0;
    for (j = 0; j < n; j++) {
        int q;
        a[j].x = in[j].x; a[j].y = in[j].y; a[j].z = in[j].z;
        for (q = 0; q < 4; q++) a[j].c[q] = (float)((in[j].abgr >> (8 * q)) & 0xff);
    }
    for (k = 0; k < 5 && np >= 3; k++) {
        float d[FCLIP_MAXV];
        int no = 0, inside = 0;
        for (j = 0; j < np; j++) inside += (d[j] = plane_d(planes, k, near_margin, &a[j])) >= 0;
        if (inside == np) continue;
        if (!inside) return 0;
        for (j = 0; j < np && no < FCLIP_MAXV; j++) {
            int q = (j + 1) % np, c;
            if (d[j] >= 0) b[no++] = a[j];
            if (no < FCLIP_MAXV && ((d[j] < 0 && d[q] > 0) || (d[j] > 0 && d[q] < 0))) {
                float t = d[j] / (d[j] - d[q]);
                CV *o = &b[no++];
                o->x = a[j].x + (a[q].x - a[j].x) * t;
                o->y = a[j].y + (a[q].y - a[j].y) * t;
                o->z = a[j].z + (a[q].z - a[j].z) * t;
                for (c = 0; c < 4; c++) o->c[c] = a[j].c[c] + (a[q].c[c] - a[j].c[c]) * t;
            }
        }
        np = no;
        { CV *t = a; a = b; b = t; }
    }
    if (np < 3 || 3 * (np - 2) > cap) return 0;
    for (j = 1; j + 1 < np; j++) {
        const CV *tri[3] = {&a[0], &a[j], &a[j + 1]};
        for (k = 0; k < 3; k++) {
            Vertex *o = &out[w++];
            uint32_t abgr = 0;
            int c;
            for (c = 0; c < 4; c++) {
                int v = (int)(tri[k]->c[c] + 0.5f);
                abgr |= (uint32_t)(v < 0 ? 0 : v > 255 ? 255 : v) << (8 * c);
            }
            o->abgr = abgr;
            o->x = tri[k]->x; o->y = tri[k]->y; o->z = tri[k]->z;
        }
    }
    return w;
}
