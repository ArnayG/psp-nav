/* UTF-8 decoding + transliteration to the bitmap font's glyphs (src/core/utf8.c). */
#ifndef PN_UTF8_H
#define PN_UTF8_H

#define UTF8_BAD 0xFFFFFFFFu   /* invalid or truncated sequence */
#define UTF8_GLYPH_COPY 1      /* custom font slots (ui/draw2d.c) */
#define UTF8_GLYPH_DEGREE 6

/* Next code point of *ps (advanced past it); UTF8_BAD for broken bytes. *ps must not be at the NUL. */
unsigned utf8_next(const char **ps);
/* The glyphs to draw for code point cp, written to out (font slots: ASCII or a custom glyph); returns the
 * count, 0..3. Accented Latin -> base letter, ligatures -> two letters, combining marks and broken bytes ->
 * nothing, anything without a Latin base form -> '?'. */
int utf8_glyphs(unsigned cp, char out[4]);
/* Number of glyph cells s draws as. */
int utf8_display_len(const char *s);
/* Copy src into dst (size n) so it draws in at most max_cells glyph cells, cutting at whole characters
 * and ending a cut string with "..". */
void utf8_fit(char *dst, int n, const char *src, int max_cells);

#endif
