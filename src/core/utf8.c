/* UTF-8 decoding and display transliteration for the 8x8 bitmap font (ASCII + a few custom glyphs).
 * Accented Latin letters draw as their base letter (e->e, u->u, n->n, o->o) and ligatures expand
 * (ss, ae, oe, ij, th), so campus names such as Montreal, Zurich and Sao Paulo never show '?'. Pure C, no
 * globals: used by ui/draw2d.c and tests/test_utf8.c. */
#include "utf8.h"
#include <string.h>

unsigned utf8_next(const char **ps) {
    const unsigned char *s = (const unsigned char *)*ps;
    unsigned c = s[0], cp;
    int n, i;
    if (c < 0x80) { *ps += 1; return c; }
    if ((c & 0xE0) == 0xC0) { n = 1; cp = c & 0x1F; }
    else if ((c & 0xF0) == 0xE0) { n = 2; cp = c & 0x0F; }
    else if ((c & 0xF8) == 0xF0) { n = 3; cp = c & 0x07; }
    else { *ps += 1; return UTF8_BAD; }          /* stray continuation byte or invalid lead */
    for (i = 1; i <= n; i++) {
        if ((s[i] & 0xC0) != 0x80) { *ps += i; return UTF8_BAD; }   /* truncated (also stops at the NUL) */
        cp = (cp << 6) | (s[i] & 0x3F);
    }
    *ps += n + 1;
    return cp;
}

/* U+00C0..U+00FF */
static const char *const LAT1[64] = {"A", "A", "A", "A", "A", "A", "AE", "C", "E", "E", "E", "E", "I", "I", "I", "I", "D", "N", "O", "O", "O", "O", "O", "x", "O", "U", "U", "U", "U", "Y", "Th", "ss", "a", "a", "a", "a", "a", "a", "ae", "c", "e", "e", "e", "e", "i", "i", "i", "i", "d", "n", "o", "o", "o", "o", "o", "/", "o", "u", "u", "u", "u", "y", "th", "y"};
/* U+0100..U+017F, one base letter each; '*' = a two-letter ligature (below) */
static const char EXT_A[129] = "AaAaAaCcCcCcCcDdDdEeEeEeEeEeGgGgGgGgHhHhIiIiIiIiIi**JjKkkLlLlLlLlLlNnNnNnnNnOoOoOo**RrRrRrSsSsSsSsTtTtTtUuUuUuUuUuUuWwYyYZzZzZzs";

int utf8_glyphs(unsigned cp, char out[4]) {
    const char *s = NULL;
    int n = 0;
    if (cp < 0x80) { out[0] = (char)cp; return 1; }
    if (cp >= 0xC0 && cp <= 0xFF) s = LAT1[cp - 0xC0];
    else if (cp >= 0x100 && cp <= 0x17F) {
        if (EXT_A[cp - 0x100] != '*') { out[0] = EXT_A[cp - 0x100]; return 1; }
        s = cp == 0x132 ? "IJ" : cp == 0x133 ? "ij" : cp == 0x152 ? "OE" : "oe";
    } else if (cp >= 0x300 && cp <= 0x36F) return 0;   /* combining accents (decomposed text): drop */
    else switch (cp) {
        case 0xA9: out[0] = UTF8_GLYPH_COPY; return 1;
        case 0xB0: out[0] = UTF8_GLYPH_DEGREE; return 1;
        case 0xA0: case 0x2002: case 0x2003: case 0x2009: case 0x202F: s = " "; break;
        case 0xA1: s = "!"; break;
        case 0xAB: case 0xBB: case 0x201C: case 0x201D: case 0x201E: s = "\""; break;
        case 0xAD: case 0x2010: case 0x2011: case 0x2012: case 0x2013: case 0x2014: case 0x2212: s = "-"; break;
        case 0xB4: case 0x2018: case 0x2019: case 0x201A: case 0x2032: s = "'"; break;
        case 0xB7: case 0x2022: case 0x2027: s = "."; break;
        case 0xBF: s = "?"; break;
        case 0x2026: s = "..."; break;
        case 0x0218: s = "S"; break; case 0x0219: s = "s"; break;   /* Romanian comma-below */
        case 0x021A: s = "T"; break; case 0x021B: s = "t"; break;
        case 0x200B: case 0x200C: case 0x200D: case 0xFEFF: return 0;   /* zero-width */
        case UTF8_BAD: return 0;                    /* broken bytes (e.g. a cut-off name): draw nothing */
        default: break;
    }
    if (!s) { out[0] = '?'; return 1; }           /* no Latin base form (CJK, Cyrillic, symbols) */
    while (s[n] && n < 4) { out[n] = s[n]; n++; }
    return n;
}

int utf8_display_len(const char *s) {
    int n = 0;
    char g[4];
    while (*s) n += utf8_glyphs(utf8_next(&s), g);
    return n;
}

void utf8_fit(char *dst, int n, const char *src, int max_cells) {
    const char *p = src, *cut = src;   /* cut: end of the prefix that leaves room for ".." */
    int cells = 0, len;
    char g[4];
    if (n <= 0) return;
    if (max_cells < 1) { dst[0] = 0; return; }
    while (*p) {
        const char *q = p;
        int w = utf8_glyphs(utf8_next(&q), g);
        if (cells + w > max_cells || q - src > n - 1) break;
        cells += w;
        p = q;
        if (cells <= (max_cells - 2 < 1 ? 1 : max_cells - 2) && q - src <= n - 3) cut = q;
    }
    if (!*p) {                          /* it all fits */
        len = (int)(p - src);
        memcpy(dst, src, (size_t)len); dst[len] = 0;
        return;
    }
    len = (int)(cut - src);
    if (len < 1 && *src) {              /* at least one whole character */
        const char *q = src;
        utf8_next(&q);
        len = (int)(q - src) <= n - 3 ? (int)(q - src) : 0;
    }
    memcpy(dst, src, (size_t)len);
    while (len > 1 && dst[len - 1] == ' ') len--;
    dst[len] = '.'; dst[len + 1] = '.'; dst[len + 2] = 0;
}
