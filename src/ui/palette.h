/* The one place colours are defined. ABGR u32 (R in the low byte), as used by Vertex.abgr. */
#ifndef PN_PALETTE_H
#define PN_PALETTE_H
#define RGBA(r, g, b, a) ((unsigned)(((unsigned)(a) << 24) | ((unsigned)(b) << 16) | ((unsigned)(g) << 8) | (unsigned)(r)))
#define RGB(r, g, b) RGBA(r, g, b, 255)
#define WITH_ALPHA(c, a) (((c) & 0x00ffffffu) | ((unsigned)(a) << 24))

/* map background & areas */
#define COL_MAP_BG        RGB(242, 239, 233)
#define COL_WATER         RGB(156, 196, 228)
#define COL_WATER_LINE    RGB(126, 170, 214)
#define COL_PARK          RGB(190, 222, 170)
#define COL_GRASS         RGB(205, 232, 185)
#define COL_FOREST        RGB(168, 205, 150)
#define COL_RESIDENTIAL   RGB(234, 230, 224)
#define COL_COMMERCIAL    RGB(240, 224, 222)
#define COL_INDUSTRIAL    RGB(228, 222, 230)
#define COL_UNIVERSITY    RGB(245, 233, 214)
#define COL_SPORTS        RGB(170, 214, 175)
#define COL_CEMETERY      RGB(196, 214, 186)
#define COL_PARKING       RGB(226, 224, 222)
#define COL_FARMLAND      RGB(236, 238, 204)
#define COL_GOLF          RGB(184, 226, 168)
#define COL_BUILDING      RGB(214, 204, 194)
#define COL_BUILDING_EDGE RGB(190, 178, 166)

/* roads: fill / casing */
#define COL_MOTORWAY      RGB(232, 146, 120)
#define COL_MOTORWAY_CASE RGB(186, 98, 80)
#define COL_TRUNK         RGB(246, 182, 132)
#define COL_PRIMARY       RGB(252, 214, 150)
#define COL_PRIMARY_CASE  RGB(196, 150, 96)
#define COL_SECONDARY     RGB(250, 236, 170)
#define COL_MINOR         RGB(255, 255, 255)
#define COL_MINOR_CASE    RGB(200, 192, 184)
#define COL_SERVICE       RGB(250, 250, 248)
#define COL_FOOTWAY       RGB(232, 150, 136)
#define COL_PATH          RGB(170, 140, 110)
#define COL_CYCLEWAY      RGB(110, 140, 220)
#define COL_RAIL          RGB(130, 130, 136)
/* Lighter road fills keep narrow paths readable on the campus disc. */
#define MM_COL_FOOTWAY    RGB(255, 253, 248)
#define MM_COL_PATH       RGB(236, 226, 206)

/* labels */
#define COL_LABEL         RGB(60, 56, 52)
#define COL_LABEL_HALO_DAY RGBA(255, 255, 255, 200)
#define COL_LABEL_WATER   RGB(60, 100, 150)

/* UI: Stanford-ish cardinal red accents */
#define COL_CARDINAL      RGB(140, 21, 21)
#define COL_CARDINAL_LT   RGB(184, 50, 50)
#define COL_PANEL_DAY     RGB(250, 248, 245)          /* opaque: map labels must not show through lists/menus */
#define COL_PANEL_DARK    RGBA(30, 28, 28, 200)
#define COL_TEXT_DAY      RGB(40, 36, 34)
#define COL_TEXT_LIGHT    RGB(250, 248, 245)
#define COL_TEXT_DIM_DAY  RGB(130, 124, 118)

/* Night HUD (docs/ART.md section 8): in the 3D world at evening and night these HUD colours ease toward a
 * darker, low-glare set (ui.c, from the daylight engine). They are read through ui_hud_col() so every use
 * picks up this frame's blend; the *_DAY values above are the daytime (and 2D map) look. */
enum { HUD_PANEL, HUD_TEXT, HUD_TEXT_DIM, HUD_LABEL_HALO, HUD_RIM, HUD_RULE, HUD_NCOL };
unsigned ui_hud_col(int which);
#define COL_PANEL      ui_hud_col(HUD_PANEL)
#define COL_TEXT       ui_hud_col(HUD_TEXT)
#define COL_TEXT_DIM   ui_hud_col(HUD_TEXT_DIM)
#define COL_LABEL_HALO ui_hud_col(HUD_LABEL_HALO)
#define COL_GPS_DOT       RGB(30, 120, 230)
#define COL_GPS_HALO      RGBA(30, 120, 230, 50)
#define COL_GPS_CONE      RGBA(30, 120, 230, 90)
#define COL_TARGET        RGB(140, 21, 21)
#define COL_OK            RGB(60, 160, 80)
/* real location vs viewing (core/presence.h): your real position is always the GPS blue; VISITING a place
 * you are not at is violet, so it never reads as LIVE (green) or a warning (amber) */
#define COL_REAL          COL_GPS_DOT
#define COL_VISIT         RGB(104, 78, 168)
#define COL_WARN          RGB(220, 150, 30)
#define COL_BAD           RGB(200, 50, 40)
#define COL_FAV           RGB(222, 158, 20)           /* favourite star (gold) */

/* 3D */
#define COL_AVATAR        RGB(140, 21, 21)
#define COL_AVATAR_SKIN   RGB(232, 196, 160)
#define COL_AVATAR_DARK   RGB(60, 40, 40)
#define COL_BEAM          RGBA(255, 204, 0, 150)
#endif
