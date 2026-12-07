/* Sectioned options menu (review 4 #25): every row of the campus START menu is reachable and drawn on the
 * 480x272 screen, including the trailing Quit; a 17th row scrolls instead of dropping Quit; rows past
 * OPT_MAX are counted, not silently lost. The campus fixture mirrors world.c menu_labels() around
 * settings.c settings_add() (same kinds, ids and labels). */
#include "../src/ui/settings.h"
#include <stdio.h>
#include <string.h>

extern int g_tfail, g_tpass;
#define TCHECK(c, ...) do { if (c) g_tpass++; else { g_tfail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

enum { WM_TO_MAP, WM_RESYNC, WM_TRAVEL, WM_CREDITS, WM_QUIT };   /* world.c */
enum { SET_FIXTURE = 199 };

static void campus_menu(OptMenu *m, int extra) {
    opt_clear(m);
    m->title = "Stanford University";
    opt_action(m, WM_TO_MAP, "Back to map");
    opt_action(m, WM_RESYNC, "Re-sync to GPS");
    opt_action(m, WM_TRAVEL, "Travel...");
    opt_header(m, "DISPLAY");
    opt_value(m, SET_TOD, "Time of day", "Auto", "evening, 7:42 pm local");
    opt_value(m, SET_UNITS, "Units", "Imperial", NULL);
    opt_value(m, SET_MINIMAP, "Campus minimap", "Corner", NULL);
    opt_value(m, SET_LM_POPUPS, "Landmark popups", "On", NULL);
    opt_header(m, "GPS");
    opt_value(m, SET_GPS, "Source", "Simulated", NULL);
    opt_header(m, "GAME");
    opt_value(m, SET_CAMERA, "Camera", "Third person", NULL);
    opt_action(m, SET_APPEARANCE, "Appearance...");
    opt_value(m, SET_VOLUME, "Volume", "80%", NULL);
    if (extra) opt_value(m, SET_FIXTURE, "Fixture setting", "On", NULL);
    opt_action(m, WM_CREDITS, "About / Credits...");   /* where the separator rule was */
    opt_action(m, WM_QUIT, "Quit");
}

/* The selected row lies inside the viewport, the viewport inside the panel, the panel on screen. */
static int sel_visible(const OptMenu *m, const char *what) {
    OptLayout L;
    int i, y, ok;
    opt_layout(m, &L);
    y = L.rows_y;
    for (i = L.first; i < m->sel && i < L.end; i++) y += opt_row_h(&m->rows[i]);
    ok = m->sel >= L.first && m->sel < L.end && y >= L.rows_y && y + OPT_ROW_H <= L.rows_y + L.rows_h &&
         L.y >= 14 && L.y + L.h <= SCR_H && L.rows_y + L.rows_h <= L.y + L.h - 16 && L.x >= 0 && L.x + L.w <= SCR_W;
    TCHECK(ok, "%s: row %d (id %d) not on screen (view %d..%d, y %d, panel %d+%d)", what, m->sel, m->rows[m->sel].id,
           L.first, L.end, y, L.y, L.h);
    return ok;
}

/* Walk DOWN through the whole menu (and once more UP): every required id is reached and drawn. */
static void check_reach(OptMenu *m, const int *ids, int nids, const char *what) {
    Input in;
    int seen[32] = {0}, i, j, dir, steps = 0, quit_id = -1;
    memset(&in, 0, sizeof(in));
    m->sel = 0;
    opt_open(m);
    TCHECK(m->open && m->rows[m->sel].kind != OPT_HEADER, "%s: opens on a selectable row", what);
    for (steps = 0; steps < 2 * m->n; steps++) {
        for (j = 0; j < nids; j++) if (m->rows[m->sel].id == ids[j]) seen[j] = 1;
        sel_visible(m, what);
        in.pressed = BTN_DOWN;
        opt_update(m, &in, &dir);
    }
    for (j = 0; j < nids; j++) TCHECK(seen[j], "%s: id %d reachable with DOWN", what, ids[j]);
    /* UP from the first row wraps straight to the last action */
    m->sel = 0;
    opt_open(m);
    in.pressed = BTN_UP;
    opt_update(m, &in, &dir);
    TCHECK(m->sel == m->n - 1, "%s: UP from the top wraps to the last row", what);
    sel_visible(m, what);
    for (i = 0; i < m->n; i++) if (m->rows[i].id == WM_QUIT) quit_id = i;
    if (quit_id >= 0) {
        TCHECK(m->sel == quit_id, "%s: Quit is the last row", what);
        in.pressed = BTN_CROSS;
        TCHECK(opt_update(m, &in, &dir) == WM_QUIT, "%s: CROSS on Quit picks it", what);
    }
    for (steps = 0; steps < m->n; steps++) {   /* back up through every row */
        sel_visible(m, what);
        in.pressed = BTN_UP;
        opt_update(m, &in, &dir);
    }
}

void test_optmenu_all(void) {
    static OptMenu m;   /* zeroed */
    static const int ids[] = {WM_TO_MAP, WM_RESYNC, WM_TRAVEL, SET_TOD, SET_UNITS, SET_MINIMAP, SET_LM_POPUPS, SET_GPS,
                              SET_CAMERA, SET_APPEARANCE, SET_VOLUME, WM_CREDITS, WM_QUIT};
    static const int ids17[] = {WM_TO_MAP, WM_RESYNC, WM_TRAVEL, SET_TOD, SET_UNITS, SET_MINIMAP, SET_LM_POPUPS, SET_GPS,
                                SET_CAMERA, SET_APPEARANCE, SET_VOLUME, SET_FIXTURE, WM_CREDITS, WM_QUIT};
    OptLayout L;
    int i;

    /* the current campus menu: 16 rows; About / Credits took the 7 px separator rule's place, so the panel
     * reaches OPT_PANEL_MAX_H and the last row scrolls into view (Quit stays reachable and on screen) */
    campus_menu(&m, 0);
    TCHECK(m.n == 16 && m.overflow == 0, "campus menu rows %d overflow %d", m.n, m.overflow);
    opt_layout(&m, &L);
    TCHECK(L.h <= OPT_PANEL_MAX_H && L.y >= 14 && L.y + L.h <= SCR_H, "campus menu panel on screen (y %d h %d)", L.y, L.h);
    check_reach(&m, ids, (int)(sizeof(ids) / sizeof(ids[0])), "campus");

    /* a shared setting adds a 17th row: it scrolls, Quit stays reachable and on screen */
    campus_menu(&m, 1);
    TCHECK(m.n == 17 && m.overflow == 0, "17-row menu rows %d overflow %d", m.n, m.overflow);
    m.sel = 0;
    opt_open(&m);
    opt_layout(&m, &L);
    TCHECK(L.scroll && L.y + L.h <= SCR_H, "17-row menu scrolls inside the screen (h %d)", L.h);
    check_reach(&m, ids17, (int)(sizeof(ids17) / sizeof(ids17[0])), "campus+1");
    /* rebuilding the rows every frame (the Auto clock) keeps the scrolled selection in view */
    m.sel = m.n - 1;
    m.first = 0;
    campus_menu(&m, 1);
    sel_visible(&m, "rebuilt");

    /* a full menu of actions: every one reachable */
    opt_clear(&m);
    for (i = 0; i < OPT_MAX; i++) opt_action(&m, 300 + i, "Action");
    {
        int all[OPT_MAX];
        for (i = 0; i < OPT_MAX; i++) all[i] = 300 + i;
        TCHECK(m.overflow == 0, "OPT_MAX rows fit");
        check_reach(&m, all, OPT_MAX, "full");
    }
    /* past capacity: dropped rows are counted, not silent; opt_clear resets the count */
    opt_action(&m, 900, "Extra");
    opt_action(&m, 901, "Extra");
    TCHECK(m.n == OPT_MAX && m.overflow == 2, "overflow reported (%d rows, %d dropped)", m.n, m.overflow);
    opt_clear(&m);
    TCHECK(m.n == 0 && m.overflow == 0, "opt_clear resets overflow");
}
