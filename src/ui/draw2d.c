#include "draw2d.h"
#include "../platform/plat.h"
#include "../third_party/font8x8/font8x8_basic.h"
#include <math.h>
#include <string.h>

#define MAXV 6144
static Vertex g_v[MAXV];
static int g_nv;
static TVertex g_t[MAXV];
static int g_nt;
static uint32_t g_font[128 * 64];

/* Custom 8x8 glyphs (LSB = leftmost pixel), indices 1..8. */
static const unsigned char g_custom[9][8] = {
    {0},
    {0x3C, 0x42, 0x99, 0x85, 0x85, 0x99, 0x42, 0x3C}, /* 1 (c) */
    {0x00, 0x18, 0x18, 0x24, 0x24, 0x42, 0x7E, 0x00}, /* 2 triangle */
    {0x00, 0x7E, 0x42, 0x42, 0x42, 0x42, 0x7E, 0x00}, /* 3 square */
    {0x00, 0x3C, 0x42, 0x42, 0x42, 0x42, 0x3C, 0x00}, /* 4 circle */
    {0x00, 0x42, 0x24, 0x18, 0x18, 0x24, 0x42, 0x00}, /* 5 cross */
    {0x1C, 0x22, 0x22, 0x1C, 0x00, 0x00, 0x00, 0x00}, /* 6 degree */
    {0x18, 0x3C, 0x7E, 0xFF, 0x18, 0x18, 0x18, 0x00}, /* 7 arrow up */
    {0x08, 0x08, 0x7F, 0x3E, 0x1C, 0x36, 0x22, 0x00}, /* 8 star */
};

/* Replacements for font8x8 glyphs that read badly at 480x272: its '!' has a bulb that reads as '?' once
 * scaled with a halo, and its apostrophe hangs off to the left. */
static const struct { char ch; unsigned char rows[8]; } g_fix[] = {
    {'!', {0x18, 0x18, 0x18, 0x18, 0x18, 0x00, 0x18, 0x00}},
    {'\'', {0x18, 0x18, 0x0C, 0x00, 0x00, 0x00, 0x00, 0x00}},
};

void d2_init(void) {
    int ch, row, col, k;
    memset(g_font, 0, sizeof(g_font));
    for (ch = 0; ch < 128; ch++) {
        const unsigned char *gl = (ch >= 1 && ch <= 8) ? g_custom[ch] : (const unsigned char *)font8x8_basic[ch];
        for (k = 0; k < (int)(sizeof(g_fix) / sizeof(g_fix[0])); k++) if (g_fix[k].ch == ch) gl = g_fix[k].rows;
        int ox = (ch % 16) * 8, oy = (ch / 16) * 8;
        for (row = 0; row < 8; row++)
            for (col = 0; col < 8; col++)
                if (gl[row] & (1 << col)) g_font[(oy + row) * 128 + ox + col] = 0xffffffffu;
    }
    plat_cache_flush(g_font, sizeof(g_font));
    r_font_texture(g_font);
}

static void flush_tris(void) {
    if (g_nv) r_draw_tris(g_v, g_nv, 0);
    g_nv = 0;
}
static void flush_text(void) {
    if (g_nt) r_draw_text_tris(g_t, g_nt);
    g_nt = 0;
}
void d2_flush(void) { flush_tris(); flush_text(); }
void d2_begin(void) { g_nv = g_nt = 0; r_begin_2d(); }

static Vertex *alloc_v(int n) {
    Vertex *p;
    flush_text();
    if (g_nv + n > MAXV) flush_tris();
    p = &g_v[g_nv];
    g_nv += n;
    return p;
}
static void setv(Vertex *v, float x, float y, uint32_t c) { v->abgr = c; v->x = x; v->y = y; v->z = 0; }

void d2_tri(float x0, float y0, float x1, float y1, float x2, float y2, uint32_t c) {
    Vertex *v = alloc_v(3);
    setv(v, x0, y0, c); setv(v + 1, x1, y1, c); setv(v + 2, x2, y2, c);
}
void d2_tri3(const float *xy, const uint32_t *c) {
    Vertex *v = alloc_v(3);
    setv(v, xy[0], xy[1], c[0]); setv(v + 1, xy[2], xy[3], c[1]); setv(v + 2, xy[4], xy[5], c[2]);
}
void d2_rect(float x, float y, float w, float h, uint32_t c) {
    d2_tri(x, y, x + w, y, x + w, y + h, c);
    d2_tri(x, y, x + w, y + h, x, y + h, c);
}
void d2_rect_outline(float x, float y, float w, float h, float t, uint32_t c) {
    d2_rect(x, y, w, t, c);
    d2_rect(x, y + h - t, w, t, c);
    d2_rect(x, y + t, t, h - 2 * t, c);
    d2_rect(x + w - t, y + t, t, h - 2 * t, c);
}
void d2_line(float x0, float y0, float x1, float y1, float w, uint32_t c) {
    float dx = x1 - x0, dy = y1 - y0, l = sqrtf(dx * dx + dy * dy), nx, ny;
    if (l < 1e-4f) return;
    nx = -dy / l * w * 0.5f; ny = dx / l * w * 0.5f;
    d2_tri(x0 + nx, y0 + ny, x1 + nx, y1 + ny, x1 - nx, y1 - ny, c);
    d2_tri(x0 + nx, y0 + ny, x1 - nx, y1 - ny, x0 - nx, y0 - ny, c);
}
void d2_circle(float cx, float cy, float r, uint32_t c) {
    int i, seg = r < 4 ? 8 : r < 12 ? 14 : r < 40 ? 24 : 40;
    float a0 = 0;
    for (i = 1; i <= seg; i++) {
        float a1 = (float)i / seg * 6.2831853f;
        d2_tri(cx, cy, cx + cosf(a0) * r, cy + sinf(a0) * r, cx + cosf(a1) * r, cy + sinf(a1) * r, c);
        a0 = a1;
    }
}
void d2_ring(float cx, float cy, float r0, float r1, float frac, uint32_t c) {
    int i, seg = 32, n = (int)(seg * frac + 0.999f);
    for (i = 0; i < n; i++) {
        float f0 = (float)i / seg, f1 = (float)(i + 1) / seg, a0, a1;
        if (f1 > frac) f1 = frac;
        a0 = f0 * 6.2831853f - 1.5707963f;
        a1 = f1 * 6.2831853f - 1.5707963f;
        d2_tri(cx + cosf(a0) * r0, cy + sinf(a0) * r0, cx + cosf(a0) * r1, cy + sinf(a0) * r1,
               cx + cosf(a1) * r1, cy + sinf(a1) * r1, c);
        d2_tri(cx + cosf(a0) * r0, cy + sinf(a0) * r0, cx + cosf(a1) * r1, cy + sinf(a1) * r1,
               cx + cosf(a1) * r0, cy + sinf(a1) * r0, c);
    }
}
void d2_arrow(float cx, float cy, float s, float ang, uint32_t c) {
    float a = ang * 3.14159265f / 180.0f, sa = sinf(a), ca = cosf(a);
    /* arrow shape in local coords (y up negative) */
    static const float P[4][2] = {{0, -1}, {0.7f, 0.8f}, {0, 0.35f}, {-0.7f, 0.8f}};
    float q[4][2];
    int i;
    for (i = 0; i < 4; i++) {
        q[i][0] = cx + (P[i][0] * ca - P[i][1] * sa) * s;
        q[i][1] = cy + (P[i][0] * sa + P[i][1] * ca) * s;
    }
    d2_tri(q[0][0], q[0][1], q[1][0], q[1][1], q[2][0], q[2][1], c);
    d2_tri(q[0][0], q[0][1], q[2][0], q[2][1], q[3][0], q[3][1], c);
}

/* Decode next display glyph from UTF-8. */
static int next_glyph(const char **ps) {
    const unsigned char *s = (const unsigned char *)*ps;
    int ch = *s;
    if (ch < 0x80) { *ps += 1; return ch; }
    if (ch == 0xC2 && s[1] == 0xA9) { *ps += 2; return 1; }      /* (c) */
    if (ch == 0xC2 && s[1] == 0xB0) { *ps += 2; return 6; }      /* degree */
    if ((ch & 0xE0) == 0xC0 && s[1]) { *ps += 2; return '?'; }
    if ((ch & 0xF0) == 0xE0 && s[1] && s[2]) {
        if (s[1] == 0x80 && (s[2] == 0x93 || s[2] == 0x94)) { *ps += 3; return '-'; } /* en/em dash */
        *ps += 3; return '?';
    }
    if ((ch & 0xF8) == 0xF0 && s[1] && s[2] && s[3]) { *ps += 4; return '?'; }
    *ps += 1;
    return '?';
}

int d2_text_width(const char *s, float scale) {
    int n = 0;
    while (*s) { next_glyph(&s); n++; }
    return (int)(n * 8 * scale);
}

void d2_text(float x, float y, const char *s, uint32_t c, float scale) {
    float sz = 8 * scale;
    flush_tris();
    while (*s) {
        int ch = next_glyph(&s);
        if (ch != ' ') {
            float u0 = (ch % 16) * 8 / 128.0f, v0 = (ch / 16) * 8 / 64.0f, u1 = u0 + 8 / 128.0f, v1 = v0 + 8 / 64.0f;
            TVertex *t;
            if (g_nt + 6 > MAXV) flush_text();
            t = &g_t[g_nt];
            g_nt += 6;
#define TV(i, U, V, X, Y) t[i].u = U; t[i].v = V; t[i].abgr = c; t[i].x = X; t[i].y = Y; t[i].z = 0
            TV(0, u0, v0, x, y); TV(1, u1, v0, x + sz, y); TV(2, u1, v1, x + sz, y + sz);
            TV(3, u0, v0, x, y); TV(4, u1, v1, x + sz, y + sz); TV(5, u0, v1, x, y + sz);
#undef TV
        }
        x += sz;
    }
}

void d2_text_halo(float x, float y, const char *s, uint32_t c, uint32_t halo, float scale) {
    d2_text(x - 1, y, s, halo, scale);
    d2_text(x + 1, y, s, halo, scale);
    d2_text(x, y - 1, s, halo, scale);
    d2_text(x, y + 1, s, halo, scale);
    d2_text(x, y, s, c, scale);
}

void d2_text_center(float cx, float y, const char *s, uint32_t c, float scale) {
    d2_text(cx - d2_text_width(s, scale) * 0.5f, y, s, c, scale);
}
