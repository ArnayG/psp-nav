/* Immediate-mode 2D drawing in screen pixels (480x272, y down), batched into r_draw_* calls.
 * Font: 8x8 bitmap (font8x8, public domain) plus a few custom glyphs, see GLYPH_*. Text is UTF-8: accented
 * Latin letters draw as their base letter and ligatures expand (core/utf8.c), so widths count glyph cells. */
#ifndef PN_DRAW2D_H
#define PN_DRAW2D_H
#include <stdint.h>

/* Custom glyphs reachable from strings via these control codes. */
#define GLYPH_COPY     "\x01"  /* (c) */
#define GLYPH_TRIANGLE "\x02"
#define GLYPH_SQUARE   "\x03"
#define GLYPH_CIRCLE   "\x04"
#define GLYPH_CROSS    "\x05"
#define GLYPH_DEG      "\x06"
#define GLYPH_ARROW_UP "\x07"
#define GLYPH_STAR     "\x08"  /* filled star: favourites */

void d2_init(void);               /* builds + uploads the font texture */
void d2_begin(void);              /* r_begin_2d() and resets batches */
void d2_flush(void);
void d2_tri(float x0, float y0, float x1, float y1, float x2, float y2, uint32_t c);
void d2_tri3(const float *xy, const uint32_t *c3);   /* per-vertex colours */
void d2_rect(float x, float y, float w, float h, uint32_t c);
void d2_rect_outline(float x, float y, float w, float h, float t, uint32_t c);
void d2_line(float x0, float y0, float x1, float y1, float width, uint32_t c);
void d2_circle(float cx, float cy, float r, uint32_t c);
void d2_ring(float cx, float cy, float r0, float r1, float frac, uint32_t c); /* frac 0..1 clockwise from top */
void d2_arrow(float cx, float cy, float size, float angle_deg, uint32_t c);   /* 0 = up, clockwise */
/* Text: ASCII; UTF-8 sequences are shown as '?' (except (c)). scale is an integer-ish multiplier. */
int  d2_text_width(const char *s, float scale);
void d2_text(float x, float y, const char *s, uint32_t c, float scale);
void d2_text_halo(float x, float y, const char *s, uint32_t c, uint32_t halo, float scale);
void d2_text_center(float cx, float y, const char *s, uint32_t c, float scale);
#endif
