/* Load-time colour grade, see grade.h. */
#include "grade.h"
#include <stdlib.h>
#include <string.h>

typedef struct {
    int sat;            /* saturation, 8.8 fixed (256 = unchanged) */
    int sh[3], hi[3];   /* shadow / highlight tint at full weight, in 0..255 units */
    int contrast;       /* S-curve strength, 1/256 units */
} GradeDef;

static const GradeDef DEFS[GRADE_COUNT] = {
    {256, {0, 0, 0}, {0, 0, 0}, 0},             /* off */
    {288, {-11, -4, 14}, {14, 8, -10}, 40},     /* campus: neutral-warm */
    {300, {-13, -6, 17}, {18, 10, -14}, 46},    /* California: golden sandstone, violet arcades */
    {288, {-11, -3, 14}, {12, 8, -9}, 40},      /* Midwest: crisp, slightly cooler shadows */
    {300, {-12, 3, 15}, {15, 11, -10}, 40},     /* Florida: teal shadows, bright warm stucco */
};

static int g_preset = GRADE_OFF;
static int16_t g_lut[256][3];   /* per-luminance offset: tint + contrast */

static int clamp255(int v) { return v < 0 ? 0 : v > 255 ? 255 : v; }

/* Signed 8.8 fixed-point product scaled back to integer units, rounded toward negative infinity:
 * floor(v / 256). Written with C99's truncating division instead of `v >> 8`, whose result for a negative
 * v is implementation-defined; on two's-complement targets with an arithmetic shift (GCC/Clang on
 * desktop and Allegrex) it gives the same values the shift did, so graded colours are unchanged. */
static int floor_div256(int v) { return v >= 0 ? v / 256 : -((-v + 255) / 256); }

void grade_set(int preset) {
    const GradeDef *d;
    int l, k;
    if (preset < 0 || preset >= GRADE_COUNT) preset = GRADE_OFF;
    g_preset = preset;
    d = &DEFS[preset];
    for (l = 0; l < 256; l++) {
        /* Shadow weight: full up to L = 120, 0 from L = 205; highlight: 0 up to L = 150, full at white.
         * Textured surfaces carry only the light level in their vertex colour (ambient 0.6 = L 153 ..
         * fully lit ~ 255), so the bands sit high enough to split their lit and shaded faces. */
        int ws = l <= 120 ? 256 : l < 205 ? (205 - l) * 256 / 85 : 0;
        int wh = l > 150 ? (l - 150) * 256 / 105 : 0;
        int dl = l - 128, ad = dl < 0 ? -dl : dl;
        int s_curve = d->contrast * dl * (128 - ad) / (128 * 256);   /* 0 at the ends and the middle */
        for (k = 0; k < 3; k++) g_lut[l][k] = (int16_t)((d->sh[k] * ws + d->hi[k] * wh) / 256 + s_curve);
    }
}

int grade_get(void) { return g_preset; }

static int has(const char *s, const char *w) { return s && strstr(s, w) != NULL; }

int grade_select(const char *zone_id, const char *style, const char *category) {
    static const char *const names[GRADE_COUNT] = {"off", "campus", "california", "midwest", "florida"};
    const char *env = getenv("PN_GRADE");
    int p = GRADE_CAMPUS, i;
    if (has(style, "florida")) p = GRADE_FLORIDA;
    else if (has(style, "midwest")) p = GRADE_MIDWEST;
    else if (zone_id && (!strcmp(zone_id, "stanford") || !strcmp(zone_id, "u_stanford") || has(zone_id, "ucla") ||
                         has(zone_id, "ucsb") || has(zone_id, "ucsd") || has(zone_id, "berkeley")))
        p = GRADE_CALIFORNIA;
    (void)category;
    if (env)
        for (i = 0; i < GRADE_COUNT; i++)
            if (!strcmp(env, names[i])) p = i;
    grade_set(p);
    return p;
}

uint32_t grade_abgr(uint32_t c) {
    int r = c & 0xff, g = (c >> 8) & 0xff, b = (c >> 16) & 0xff, l, s;
    const int16_t *o;
    if (g_preset == GRADE_OFF) return c;
    l = (r * 77 + g * 150 + b * 29) >> 8;
    s = DEFS[g_preset].sat;
    o = g_lut[l];
    /* (channel - L) is negative for every channel below the luminance: floor_div256, not >> 8. */
    r = clamp255(l + floor_div256((r - l) * s) + o[0]);
    g = clamp255(l + floor_div256((g - l) * s) + o[1]);
    b = clamp255(l + floor_div256((b - l) * s) + o[2]);
    return (c & 0xff000000u) | ((uint32_t)b << 16) | ((uint32_t)g << 8) | (uint32_t)r;
}
