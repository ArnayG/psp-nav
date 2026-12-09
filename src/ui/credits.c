#include "credits.h"
#include "ui.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include <stdio.h>
#include <string.h>

static struct { int open, pending; } C;

void credits_arrive(void) { C.open = 0; C.pending = credits_toast()[0] != 0; }

void credits_tick(void) {
    if (!C.pending || (g_app.toast[0] && g_app.now < g_app.toast_until)) return;
    app_toast(credits_toast());
    g_app.toast_until = g_app.now + 3.5;
    C.pending = 0;
}

void credits_open(void) { C.open = 1; }
int credits_is_open(void) { return C.open; }

int credits_update(const Input *in) {
    if (!C.open) return 0;
    if (in->pressed & (BTN_CIRCLE | BTN_CROSS | BTN_START)) {
        snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        C.open = 0;
    }
    return 1;
}

/* Shown when the zone has no "credits" (the 2D map, zones built before the credits key): the sources every
 * build uses. The OSM line is the ODbL attribution. */
static const char *const BASE[] = {
    "Map data: \xc2\xa9 OpenStreetMap contributors, ODbL 1.0 (openstreetmap.org/copyright)",
    "Elevation: USGS 3DEP (public domain)",
    "World map: Natural Earth (public domain)",
};
#define NBASE ((int)(sizeof(BASE) / sizeof(BASE[0])))
static int nlines(void) { return credits_count() ? credits_count() : NBASE; }
static const char *line(int i) { return credits_count() ? credits_line(i) : BASE[i]; }

/* Word-wrap s to max_px; returns the byte count of the first line and sets *next to the rest. */
static int wrap(const char *s, int max_px, const char **next) {
    int n = (int)strlen(s), cut = n, last_space = -1, i;
    char buf[CREDITS_LEN];
    for (i = 1; i <= n; i++) {
        snprintf(buf, sizeof(buf), "%.*s", i, s);
        if (s[i - 1] == ' ') last_space = i - 1;
        if (d2_text_width(buf, 1) > max_px) { cut = last_space > 0 ? last_space : i - 1; break; }
    }
    *next = s + cut + (s[cut] == ' ');
    return cut;
}

void credits_draw(void) {
    int w = 400, x, y, h, i, a, rows = 0;
    float k = ui_open_k(&C, C.open);
    uint32_t acc = ui_accent();
    if (k <= 0.0f) return;
    a = (int)(255 * k);
    for (i = 0; i < nlines(); i++) {   /* count wrapped rows first */
        const char *s = line(i), *nx;
        while (*s) { wrap(s, w - 36, &nx); s = nx; rows++; }
    }
    h = 18 + 8 + rows * 11 + (nlines() - 1) * 3 + 22;
    x = (SCR_W - w) / 2;
    y = 14 + (SCR_H - 14 - h) / 2 + (int)((1.0f - k) * 8);
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (int)(110 * k)));
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, a);
    ui_panel_title(x, y, w, "About / Credits", "PSP Nav", acc, a);
    y += 18 + 6;
    for (i = 0; i < nlines(); i++) {
        const char *s = line(i), *nx;
        int first = 1;
        while (*s) {
            char buf[CREDITS_LEN];
            int cut = wrap(s, w - 36, &nx);
            snprintf(buf, sizeof(buf), "%.*s", cut, s);
            if (first) d2_text(x + 10, y, "-", ui_alpha(acc, a), 1);
            d2_text(x + 18, y, buf, ui_alpha(COL_TEXT, a), 1);
            y += 11;
            s = nx;
            first = 0;
        }
        y += 3;
    }
    d2_text_center(SCR_W / 2, y + 5, GLYPH_CIRCLE " Back", ui_alpha(COL_TEXT_DIM, a), 1);
}
