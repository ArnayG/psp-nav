/* Load-time colour grade (review 4 #23): golden outputs for every preset, computed offline (Python, from
 * the formula in grade.h, C99 truncating division for the LUT) with floor rounding of the signed 8.8
 * saturation product -- the values the old arithmetic `>> 8` gave. Dark and saturated inputs have
 * channels below luminance whose (channel - L) * sat product is negative with nonzero low 8 bits, e.g.
 * 0xff102030 (R 0x30, G 0x20, B 0x10, L 0x23: G gives -3 * 288 = -864 = -3.375 * 256, floor -4); for
 * 0x80123456, 0xff102030, 0xff060a28, 0xff204060, 0xff00a0ff, 0x7f3366cc, 0xffc8a060 and 0xfff0d0b0
 * truncation toward zero would change the graded colour in every non-off preset, so these pin the
 * rounding. Off is the identity; every preset keeps alpha. */
#include "../src/world3d/grade.h"
#include <stdio.h>

extern int g_tfail, g_tpass;
#define TCHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static const uint32_t GRADE_IN[16] = {0xff000000u, 0xffffffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x80123456u, 0xff102030u, 0xff060a28u, 0xff204060u, 0xff00a0ffu, 0x7f3366ccu, 0xff808080u, 0xffc8a060u, 0x00ff00ffu, 0xff1e1e1eu, 0xfff0d0b0u};
static const uint32_t GRADE_GOLD[GRADE_COUNT][16] = {
    {0xff000000u, 0xffffffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x80123456u, 0xff102030u, 0xff060a28u, 0xff204060u, 0xff00a0ffu, 0x7f3366ccu, 0xff808080u, 0xffc8a060u, 0x00ff00ffu, 0xff1e1e1eu, 0xfff0d0b0u},
    {0xff0e0000u, 0xfff5ffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x80172b4au, 0xff181823u, 0xff10031du, 0xff253754u, 0xff00a2ffu, 0x7f3560cbu, 0xff8c7d77u, 0xffd9a154u, 0x00ff00ffu, 0xff291710u, 0xfff4d7b6u},
    {0xff110000u, 0xfff1ffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x80172748u, 0xff191521u, 0xff12001cu, 0xff253352u, 0xff00a3ffu, 0x7f355ccdu, 0xff8f7b75u, 0xffdea050u, 0x00ff00ffu, 0xff2b140du, 0xfff5dab8u},
    {0xff0e0000u, 0xfff6ffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x80172c4au, 0xff181923u, 0xff10041du, 0xff253854u, 0xff00a2ffu, 0x7f3561cbu, 0xff8c7e77u, 0xffd9a154u, 0x00ff00ffu, 0xff291810u, 0xfff5d7b5u},
    {0xff0f0300u, 0xfff5ffffu, 0xff0000ffu, 0xff00ff00u, 0xffff0000u, 0x8016314au, 0xff181f23u, 0xff10091du, 0xff243d54u, 0xff00a5ffu, 0x7f3363ceu, 0xff8d8276u, 0xffdda651u, 0x00ff00ffu, 0xff2a1e0fu, 0xfff6dab5u},
};

void test_grade_all(void) {
    int p, i, bad;
    uint32_t c;
    for (p = 0; p < GRADE_COUNT; p++) {
        grade_set(p);
        TCHECK(grade_get() == p, "grade_set(%d)", p);
        for (i = 0; i < (int)(sizeof(GRADE_IN) / sizeof(GRADE_IN[0])); i++) {
            uint32_t got = grade_abgr(GRADE_IN[i]);
            TCHECK(got == GRADE_GOLD[p][i], "preset %d colour %08x -> %08x, want %08x", p, (unsigned)GRADE_IN[i],
                   (unsigned)got, (unsigned)GRADE_GOLD[p][i]);
        }
        /* alpha preserved (and identity for off) over a sweep of colours with varied alpha */
        bad = 0;
        for (c = 0; c < (1u << 24); c += 4099u) {
            uint32_t x = c | ((c * 2654435761u) & 0xff000000u), y = grade_abgr(x);
            if ((y & 0xff000000u) != (x & 0xff000000u) || (p == GRADE_OFF && y != x)) bad++;
        }
        TCHECK(bad == 0, "preset %d: %d colours lost alpha%s", p, bad, p == GRADE_OFF ? " or changed" : "");
    }
    grade_set(GRADE_OFF);
}
