/* Shared HUD pieces and a simple list menu. */
#ifndef PN_UI_H
#define PN_UI_H
#include "../platform/plat.h"
#include "draw2d.h"
#include "palette.h"

/* ---- the shared look (docs/ART.md section 8) ----
 * Every panel (menus, pickers, toasts, prompts, status bar, mode badge, pills) is drawn by ui_panel():
 * a rounded rectangle (3 px corners, whole pixels), cream body, 1 px darker rim and a 2 px accent bar. */
enum {
    UI_BAR_TOP = 1, UI_BAR_LEFT = 2, UI_BAR_BOTTOM = 4,   /* where the 2 px accent bar goes */
    UI_SHADOW = 8,                                        /* 1 px soft drop shadow */
    UI_FLAT = 16                                          /* square corners (full-width strips) */
};
/* alpha 0..255 scales the whole panel (fades). */
void ui_panel(float x, float y, float w, float h, uint32_t accent, int flags, int alpha);
/* Accent colour of the place you are in: the campus zone in 3D (ui_set_zone), else the zone/region under
 * the map centre. California cardinal, Midwest navy, Florida teal, universities their primary school
 * colour (made readable on cream); falls back to the cardinal. */
uint32_t ui_accent(void);
uint32_t ui_accent_zone(int zi);   /* the same for a given zone index (-1: the cardinal) */
void     ui_set_zone(int zi);      /* campus mode: world_enter tells the UI which zone is active; -1 = none */
uint32_t ui_alpha(uint32_t c, int alpha);   /* c with its alpha scaled by alpha/255 */
/* Night HUD: in the 3D world the panels, text, minimap and popups ease toward a darker, low-glare look at
 * evening and night (sun elevation from the daylight engine, eased over ~2.5 s). ui_night() is the eased
 * look (0 day, 0.5 evening, 1 night), ui_night_mix() takes a day colour through its dimmed evening
 * version to its night colour, and ui_night_target() is the stage for a sun elevation (day above +6 deg,
 * night at or below -2, 1 deg hysteresis; PN_HUD_NIGHT overrides). docs/ART.md section 8. */
float    ui_night(void);
uint32_t ui_night_mix(uint32_t day, uint32_t night);
float    ui_night_target(float sun_elevation_deg);
/* Open/close easing for a panel identified by `key` (any stable pointer): returns 0..1, eased, rising over
 * 120 ms while `open` and falling over 80 ms after it closes. Advances once per frame (g_app.dt). */
float ui_open_k(const void *key, int open);
/* 12 px two-colour pixel icons (whole pixels): body in c1, detail in c2. */
enum { UI_PX_WALK, UI_PX_BIKE, UI_PX_GRAPPLE, UI_PX_CAR, UI_PX_SWIM, UI_PX_COUNT };
void ui_icon_px(float x, float y, int id, uint32_t c1, uint32_t c2);
/* Panel title row (18 px: the accent bar, a bold accent title, optional dim text on the right, a rule). */
void ui_panel_title(float x, float y, float w, const char *title, const char *right, uint32_t accent, int alpha);
/* Selected-row highlight: a soft accent tint with a 3 px accent tab on the left. */
void ui_row_sel(float x, float y, float w, float h, uint32_t accent, int alpha);

#define MENU_MAX 10
typedef struct {
    const char *title;
    char items[MENU_MAX][40];
    int n, sel, open;
    int cancel_last;             /* the last item cancels when selected */
} Menu;
void menu_open(Menu *m);
/* Returns selected item index on CROSS, -2 when closed with CIRCLE/START, -1 otherwise. */
int  menu_update(Menu *m, const Input *in);
void menu_draw(const Menu *m);

/* Sectioned options menu (the map's START menu): action rows, section headers ("DISPLAY", "GPS" ...)
 * and setting rows with a value on the right that LEFT/RIGHT (or CROSS) cycles. UP/DOWN skip headers.
 * A value row may carry a dim note after the value ("Auto" + "evening, 7:42 pm local").
 * Rows that do not fit the 480x272 screen scroll: the panel stops growing at OPT_PANEL_MAX_H and a
 * viewport follows the selection (with a scrollbar), so trailing actions such as Quit stay reachable.
 * Rows past OPT_MAX are dropped and counted in `overflow` (logged when the menu opens). */
#define OPT_MAX 32   /* the map menu with 5 recent teleports is ~27 rows */
enum { OPT_ACTION, OPT_HEADER, OPT_VALUE };
typedef struct { int kind, id; char label[28], value[24], note[32]; } OptRow;
typedef struct {
    const char *title;
    OptRow rows[OPT_MAX];
    int n, sel, open;
    int first;      /* first row in the viewport (kept by opt_open / opt_update) */
    int overflow;   /* rows dropped since opt_clear because the menu was full */
} OptMenu;
void opt_clear(OptMenu *m);   /* empties the rows, keeps sel/open/first */
void opt_header(OptMenu *m, const char *label);   /* "" = a plain separator rule */
void opt_action(OptMenu *m, int id, const char *label);
void opt_value(OptMenu *m, int id, const char *label, const char *value, const char *note);
void opt_open(OptMenu *m);
/* Returns the id of an action picked with CROSS, or of a value row changed with CROSS/RIGHT (*dir = +1)
 * or LEFT (*dir = -1); -2 when closed with CIRCLE/START, -1 otherwise. */
int  opt_update(OptMenu *m, const Input *in, int *dir);
void opt_draw(const OptMenu *m);
/* Layout of the fully open menu (src/ui/optmenu.c, no drawing): panel rectangle, the viewport rows
 * [*first, *end) and the y of each visible row (row_y[i - *first], may be NULL). */
typedef struct { int x, y, w, h, first, end, rows_y, rows_h, scroll; } OptLayout;
#define OPT_PANEL_MAX_H (SCR_H - 14 - 4)   /* under the 14 px status bar, 2 px margins */
#define OPT_ROW_H 14
#define OPT_HEAD_H 13
#define OPT_RULE_H 7   /* a header without a label: a plain rule */
int  opt_row_h(const OptRow *r);
void opt_layout(const OptMenu *m, OptLayout *L);

/* Top status bar: GPS state on the left, `label` on the right side (may be NULL). Height 14 px. */
void hud_status_bar(const char *label);
/* The status bar with a presence pill at its right end (badge = "LIVE" / "FREE ROAM" / "VISITING" /
 * "VIEWING", filled in col, light text) and `label` just left of it. */
void hud_status_bar_badge(const char *label, const char *badge, uint32_t col);
uint32_t ui_presence_col(int pres_state);   /* PRES_* (core/presence.h): green / accent / violet */
/* "You" chip: where you really are, seen from the view. Right-aligned at right_x; a blue arrow at rel_deg
 * (screen-up = 0, clockwise) when has_arrow, then text ("You 850 ft", "You: Stanford Campus"). */
void hud_you_chip(float right_x, float y, int has_arrow, float rel_deg, const char *text);
/* Compass rose: `heading_deg` = direction the view faces (0 = north). */
void hud_compass(float cx, float cy, float r, float heading_deg);
/* Go-to arrow badge: rel_deg = bearing to target relative to screen-up. */
void hud_target(float x, float y, float rel_deg, const char *name, const char *dist);
/* Toast + persistent error banner; call last. */
void hud_overlays(void);
/* Bottom-centre prompt box. */
void hud_prompt(const char *text, uint32_t accent);
void hud_prompt_y(const char *text, uint32_t accent, int y);   /* the same box with its top at y */

/* ---- grouped, scrolling lists (landmark list, travel picker) ---- */
/* Marker icon (ICON_* from app.h): a disk in `col` with a white ring (ring2 != 0: that colour, used for
 * the second school colour) and a white symbol. s = radius in px. */
void ui_icon(float x, float y, int icon, uint32_t col, uint32_t ring2, float s);
/* Copy src into dst cut to at most max_px wide (8 px per char), ending in ".." when cut. */
void ui_fit(char *dst, int n, const char *src, int max_px);
/* Tab strip: labels[i] with counts[i] (< 0 hides the count). Tabs with count 0 are drawn dimmed. Height 16.
 * A label may carry a short form after '|' ("Universities|Unis"), used when the strip is too narrow; a
 * leading GLYPH_STAR is drawn gold. */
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
