/* Outfit picker, see appearance.h. */
#include "appearance.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../world3d/avatar.h"
#include <stdio.h>

enum { ROW_SHUFFLE = AVL_FIELDS, ROW_DONE, ROWS };
static int g_open, g_sel;
static unsigned g_seed = 7;

void appearance_open(void) { g_open = 1; g_sel = 0; (void)avatar_look(); }
int appearance_active(void) { return g_open; }

static void close_save(void) {
    g_open = 0;
    if (avatar_look_save(app_path("user/appearance.ini"), app_path("user")) != 0) app_toast("Could not save data/user/appearance.ini");
}

int appearance_update(const Input *in) {
    AvatarLook l;
    int old = g_sel;
    if (!g_open) return 0;
    l = *avatar_look();
    if (in->pressed & BTN_UP) g_sel = (g_sel + ROWS - 1) % ROWS;
    if (in->pressed & BTN_DOWN) g_sel = (g_sel + 1) % ROWS;
    if (g_sel != old) snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
    if (g_sel < AVL_FIELDS && (in->pressed & (BTN_LEFT | BTN_RIGHT | BTN_CROSS))) {
        int n = avatar_look_field_count(g_sel), d = (in->pressed & BTN_LEFT) ? -1 : 1;
        l.v[g_sel] = (unsigned char)((l.v[g_sel] + d + n) % n);
        avatar_look_set(&l);
        snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
    } else if (g_sel == ROW_SHUFFLE && (in->pressed & BTN_CROSS)) {
        g_seed = g_seed * 2654435761u + (unsigned)(g_app.now * 1000.0);
        avatar_look_randomize(&l, g_seed);
        avatar_look_set(&l);
        avatar_emote(AV_EMOTE_WAVE);
        snd_play(SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
    } else if ((g_sel == ROW_DONE && (in->pressed & BTN_CROSS)) || (in->pressed & (BTN_CIRCLE | BTN_START))) {
        snd_play(g_sel == ROW_DONE ? SFX_UI_CONFIRM : SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        close_save();
    }
    return 1;
}

#define ROW_H 14
void appearance_draw(void) {
    const AvatarLook *l = avatar_look();
    float k = ui_open_k(&g_open, g_open);
    int x = 10, w = 206, h = 18 + 4 + ROWS * ROW_H + 8 + 14, y, i, a;
    uint32_t acc = ui_accent();
    if (k <= 0.0f) return;
    a = (int)(255 * k);
    y = 14 + (SCR_H - 14 - h) / 2;
    x -= (int)((1.0f - k) * 12);   /* slides in from the left edge */
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, a);
    ui_panel_title(x, y, w, "APPEARANCE", NULL, acc, a);
    for (i = 0; i < ROWS; i++) {
        int ry = y + 22 + i * ROW_H + (i >= ROW_SHUFFLE ? 6 : 0);
        uint32_t tc = ui_alpha(COL_TEXT, a);
        if (i == g_sel) ui_row_sel(x + 4, ry - 3, w - 8, ROW_H, acc, a);
        if (i < AVL_FIELDS) {
            char val[24];
            const char *name = avatar_look_option_name(i, l->v[i]);
            d2_text(x + 12, ry, avatar_look_field_name(i), tc, 1);
            if (i == g_sel) snprintf(val, sizeof(val), "<%s>", name);
            else snprintf(val, sizeof(val), "%s", name);
            d2_text(x + w - 10 - d2_text_width(val, 1), ry, val, i == g_sel ? ui_alpha(acc, a) : ui_alpha(COL_TEXT_DIM, a), 1);
        } else {
            d2_text(x + 12, ry, i == ROW_SHUFFLE ? "Shuffle" : "Done", tc, 1);
        }
    }
    d2_text(x + 10, y + h - 13, GLYPH_CROSS "/<> change  " GLYPH_CIRCLE " done", ui_alpha(COL_TEXT_DIM, a), 1);
}
