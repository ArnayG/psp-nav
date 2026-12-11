/* Yes/no question panel (confirm.h): centred, the shared cream panel with the accent bar on top. */
#include "confirm.h"
#include "ui.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include <stdio.h>
#include <string.h>

static struct { int open, tag; char title[64], body[64], yes[24], no[24]; } C;

void confirm_open(const char *title, const char *body, const char *yes, const char *no, int tag) {
    snprintf(C.title, sizeof(C.title), "%s", title ? title : "");
    snprintf(C.body, sizeof(C.body), "%s", body ? body : "");
    snprintf(C.yes, sizeof(C.yes), "%s", yes ? yes : "yes");
    snprintf(C.no, sizeof(C.no), "%s", no ? no : "no");
    C.tag = tag;
    C.open = 1;
    plat_log("confirm: %s / %s", C.title, C.body);
}

int confirm_active(void) { return C.open; }

int confirm_update(const Input *in) {
    if (!C.open) return -2;
    if (in->pressed & BTN_CROSS) {
        C.open = 0;
        snd_play(SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
        return C.tag;
    }
    if (in->pressed & (BTN_CIRCLE | BTN_START)) {
        C.open = 0;
        snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        return -2;
    }
    return -1;
}

void confirm_draw(void) {
    char keys[64];
    int w, h = 58, x, y, tw;
    uint32_t acc = ui_accent();
    float k = ui_open_k(&C, C.open);
    if (k <= 0.0f) return;
    snprintf(keys, sizeof(keys), GLYPH_CROSS " %s    " GLYPH_CIRCLE " %s", C.yes, C.no);
    w = d2_text_width(C.title, 1);
    if (d2_text_width(C.body, 1) > w) w = d2_text_width(C.body, 1);
    if (d2_text_width(keys, 1) > w) w = d2_text_width(keys, 1);
    w += 28;
    if (w > SCR_W - 16) w = SCR_W - 16;
    x = (SCR_W - w) / 2;
    y = SCR_H / 2 - h / 2 - (int)((1.0f - k) * 8);
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (int)(70 * k)));
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, (int)(255 * k));
    tw = d2_text_width(C.title, 1);
    d2_text(x + (w - tw) / 2, y + 9, C.title, ui_alpha(acc, (int)(255 * k)), 1);
    d2_text_center(x + w / 2.0f, y + 23, C.body, ui_alpha(COL_TEXT, (int)(255 * k)), 1);
    d2_rect(x + 8, y + h - 19, w - 16, 1, ui_alpha(COL_TEXT_DIM, (int)(90 * k)));
    d2_text_center(x + w / 2.0f, y + h - 13, keys, ui_alpha(COL_TEXT_DIM, (int)(255 * k)), 1);
}
