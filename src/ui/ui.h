/* Shared HUD pieces and a simple list menu. */
#ifndef PN_UI_H
#define PN_UI_H
#include "../platform/plat.h"
#include "draw2d.h"
#include "palette.h"

#define MENU_MAX 10
typedef struct {
    const char *title;
    char items[MENU_MAX][40];
    int n, sel, open;
} Menu;
void menu_open(Menu *m);
/* Returns selected item index on CROSS, -2 when closed with CIRCLE/START, -1 otherwise. */
int  menu_update(Menu *m, const Input *in);
void menu_draw(const Menu *m);

/* Top status bar: GPS state on the left, `label` on the right side (may be NULL). Height 14 px. */
void hud_status_bar(const char *label);
/* Compass rose: `heading_deg` = direction the view faces (0 = north). */
void hud_compass(float cx, float cy, float r, float heading_deg);
/* Go-to arrow badge: rel_deg = bearing to target relative to screen-up. */
void hud_target(float x, float y, float rel_deg, const char *name, const char *dist);
/* Toast + persistent error banner; call last. */
void hud_overlays(void);
/* Bottom-centre prompt box. */
void hud_prompt(const char *text, uint32_t accent);

/* ---- grouped, scrolling lists (landmark list, travel picker) ---- */
/* Marker icon (ICON_* from app.h): a disk in `col` with a white ring (ring2 != 0: that colour, used for
 * the second school colour) and a white symbol. s = radius in px. */
void ui_icon(float x, float y, int icon, uint32_t col, uint32_t ring2, float s);
/* Copy src into dst cut to at most max_px wide (8 px per char), ending in ".." when cut. */
void ui_fit(char *dst, int n, const char *src, int max_px);
/* Tab strip: labels[i] with counts[i] (< 0 hides the count). Tabs with count 0 are drawn dimmed. Height 16. */
void ui_tabs(float x, float y, float w, const char *const *labels, const int *counts, int n, int sel);
/* Vertical scrollbar for rows [first, first + vis) of total. */
void ui_scrollbar(float x, float y, float h, int first, int vis, int total);
/* Keep sel visible in a window of vis rows starting at *first. */
void ui_scroll_to(int sel, int vis, int total, int *first);
/* Navigation state of a tabbed list: UP/DOWN (auto-repeat when held, wraps), LEFT/RIGHT = page,
 * L/R = previous/next non-empty tab (the selection goes back to the top). */
typedef struct { int tab, sel, first; float rep_t; } ListNav;
/* counts[ntabs] = rows per tab; vis = visible rows. Returns 1 when the tab changed. */
int  ui_list_nav(ListNav *nv, const Input *in, const int *counts, int ntabs, int vis, float dt);
/* First non-empty tab at or after `from` (wrapping), or `from` when all are empty. */
int  ui_first_tab(const int *counts, int ntabs, int from);
#endif
