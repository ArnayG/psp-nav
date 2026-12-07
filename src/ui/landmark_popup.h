/* Landmark proximity popups (docs/APP.md "Landmark popups").
 *
 * In campus mode, walking, biking or driving into a landmark's trigger radius slides a banner in at the top
 * of the screen: the category icon, the short name ("MemChu") in bold, the full name and a one-line blurb.
 * Any landmark with a tier and radius (data/landmarks/<zone>.json) takes part, and home landmarks (category
 * "home") always do, with a "Home" banner.
 *
 * Rules (lp_update, pure and unit-tested in tests/test_lm_popup.c):
 *  - one banner at a time; when several landmarks are in range the best wins: lowest tier first, then the
 *    smallest distance / radius; at most one more waits in the queue, and it is dropped if you have left
 *    its radius by the time the current banner ends;
 *  - a landmark that has popped is re-armed only after you leave its radius and either LP_COOLDOWN_S has
 *    passed or you have been LP_FAR_M beyond its radius;
 *  - nothing new triggers while suppressed (grapple flight, menus, the hoops minigame);
 *  - mode: LP_ALL (tiers 1-3; tier 3 is a short one-line toast), LP_MAJOR (tier 1 and homes), LP_OFF.
 */
#ifndef PN_LANDMARK_POPUP_H
#define PN_LANDMARK_POPUP_H

#define LP_MAX 192             /* candidates per zone (the landmarks inside the zone, plus a margin) */
#define LP_COOLDOWN_S 300.0    /* 5 minutes */
#define LP_FAR_M 300.0f        /* ... or this far beyond the radius re-arms sooner */
#define LP_GAP_S 0.8           /* pause between two banners */
#define LP_DUR_S 4.0f          /* banner time on foot */
#define LP_DUR_FAST_S 2.5f     /* banner time while driving fast (and tier 3 toasts) */
#define LP_FAST_MS 12.0f       /* "fast": above ~27 mph */

enum { LP_ALL, LP_MAJOR, LP_OFF, LP_MODES };   /* config.ini [ui] landmark_popups = all | major | off */

typedef struct {
    float x, z, r;             /* zone metres, trigger radius */
    int tier;                  /* 1..3 (homes count as 1) */
    int id;                    /* caller's index (g_app.lm) */
    double last;               /* when it last showed, < 0 never */
    unsigned char left, far;   /* since then: left the radius / went LP_FAR_M beyond it */
} LpCand;

typedef struct {
    LpCand c[LP_MAX];
    int n;
    int cur, queued;           /* candidate indices, -1 none */
    double cur_start, cur_until, next_ok;
} LpState;

/* ---- pure trigger logic (src/ui/lm_trigger.c) ---- */
void lp_init(LpState *s);
int  lp_add(LpState *s, float x, float z, float r, int tier, int id);   /* returns the index or -1 when full */
/* Advance to time `now` with the player at (px, pz). dur = how long a tier 1-2 banner starting now shows
 * (tier 3: at most LP_DUR_FAST_S). Returns the candidate index that started showing on this call, or -1. */
int  lp_update(LpState *s, float px, float pz, double now, int mode, int suppressed, float dur);
int  lp_current(const LpState *s, double now);   /* candidate index on screen, -1 none */
int  lp_mode_from_name(const char *s);           /* "all" | "major" | "off" (default all) */
const char *lp_mode_value(int mode);             /* config.ini value */
const char *lp_mode_label(int mode);             /* menu label: "All" / "Major only" / "Off" */

/* ---- 3D label decluttering (pure, lm_trigger.c) ----
 * Each frame world.c projects the visible labels and lays them out greedily: major first (rank: tier 0-1
 * and homes 0, tier 2 = 1, tier 3 = 2), then nearer first. A label whose box overlaps one already placed or
 * an avoid rectangle (minimap, banner) is tried stacked above its pin (just above the box in the way), then
 * below it; if that overlaps too it is
 * hidden (world.c fades it out). Hysteresis: a label shown last frame keeps its placement and counts as
 * LBL_KEEP x nearer, so two labels at similar distances do not swap every frame. */
#define LBL_MAX   48
#define LBL_KEEP  0.6f    /* incumbent distance factor */
#define LBL_UP    -15.0f  /* box top / bottom relative to the pin (name above, distance below) */
#define LBL_DOWN  16.0f
#define LBL_STACK -32.0f  /* stacked placement: the text block moves at least this far up ... */
#define LBL_STACK_MAX -48.0f /* ... just above whatever blocks it, but no further (one level of stacking) */
typedef struct {
    int id;            /* landmark index (caller's) */
    float sx, sy, hw;  /* pin on screen and half the box width */
    int rank;          /* 0 = major ... 2 = minor */
    float d;           /* distance, metres */
    int was;           /* placement last frame: 0 hidden, 1 at the pin, 2 stacked above, 3 below */
    int show;          /* out: the same */
    float off;         /* out: vertical offset of the text block (0 at the pin) */
} LblCand;
/* Lay out c[0..n) (reordered); avoid = n_avoid rectangles {x0, y0, x1, y1} nothing may overlap; min_y =
 * the highest a box may reach. */
void lbl_declutter(LblCand *c, int n, const float (*avoid)[4], int n_avoid, float min_y);

/* ---- campus glue (lm_trigger.c) and drawing (landmark_popup.c) ---- */
/* Zone entered (or the landmark list changed): collect the zone's popup candidates. zi < 0 clears. */
void landmark_popup_zone(int zi);
/* Once per campus frame: player position (zone metres), speed (m/s) and whether popups are held back. */
void landmark_popup_update(float px, float pz, float speed, int suppressed);
/* Lay out this frame's banner and record what it covers, BEFORE the 3D labels are placed (so they never
 * dodge a banner that is hidden, switched off or gone); hidden = START menu / minigame. */
void landmark_popup_frame(int hidden);
/* Draw the banner (call in the 2D pass before hud_overlays); hidden = keep the timer, draw nothing. */
void landmark_popup_draw(int hidden);
/* This frame's banner obstruction (lm_trigger.c): set by landmark_popup_frame (NULL = none), cleared on
 * zone change. covers: 1 if it overlaps the rectangle; rect: copies it, 0 when there is none. */
void landmark_popup_obstruct(const float *r);
int  landmark_popup_covers(float x0, float y0, float x1, float y1);
int  landmark_popup_rect(float r[4]);
/* The candidate to show this frame, or -1 (hidden, none current): the rule frame and draw share. */
int  lp_visible(const LpState *s, double now, int hidden);
/* 3D label filter: should landmark i get a floating label / beam at distance d (metres)? */
int  landmark_label_visible(int i, float d);
/* Landmark i in the current zone's metres, computed once at landmark_popup_zone (saves a double-precision
 * geo_zone_fwd per landmark per frame on the PSP). Returns 0 when no zone is set. */
int  landmark_zone_xz(int i, float *x, float *z);
const LpState *landmark_popup_state(void);       /* for the banner drawing */
#endif
