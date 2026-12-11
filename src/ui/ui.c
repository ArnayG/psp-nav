#include "ui.h"
#include "../core/presence.h"
#include "../core/utf8.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../map2d/map.h"
#include "../world3d/daylight.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void px_rect(int x, int y, int w, int h, uint32_t c) {
    if (w > 0 && h > 0) d2_rect((float)x, (float)y, (float)w, (float)h, c);
}
/* rounded shape on whole pixels: r = 2 cuts 2+1 pixels per corner (a 3 px corner), 1 cuts one, 0 none */
static void px_round(int x, int y, int w, int h, int r, uint32_t c) {
    if (r >= 2 && h >= 5 && w >= 5) {
        px_rect(x + 2, y, w - 4, 1, c);
        px_rect(x + 1, y + 1, w - 2, 1, c);
        px_rect(x, y + 2, w, h - 4, c);
        px_rect(x + 1, y + h - 2, w - 2, 1, c);
        px_rect(x + 2, y + h - 1, w - 4, 1, c);
    } else if (r >= 1 && h >= 3 && w >= 3) {
        px_rect(x + 1, y, w - 2, 1, c);
        px_rect(x, y + 1, w, h - 2, c);
        px_rect(x + 1, y + h - 1, w - 2, 1, c);
    } else px_rect(x, y, w, h, c);
}

static float lum(uint32_t c) {
    return (0.299f * (c & 255) + 0.587f * ((c >> 8) & 255) + 0.114f * ((c >> 16) & 255)) / 255.0f;
}
static uint32_t mix(uint32_t a, uint32_t b, float t) {
    int i;
    unsigned out = 0xff000000u;
    for (i = 0; i < 24; i += 8) {
        float va = (float)((a >> i) & 255), vb = (float)((b >> i) & 255);
        out |= (unsigned)(va + (vb - va) * t + 0.5f) << i;
    }
    return out;
}
void menu_open(Menu *m) { m->open = 1; if (m->sel >= m->n) m->sel = 0; }

int menu_update(Menu *m, const Input *in) {
    int old_sel = m->sel;
    if (!m->open) return -1;
    if (in->pressed & BTN_UP) m->sel = (m->sel + m->n - 1) % m->n;
    if (in->pressed & BTN_DOWN) m->sel = (m->sel + 1) % m->n;
    if (m->sel != old_sel) snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
    if (in->pressed & BTN_CROSS) {
        snd_play(m->cancel_last && m->sel == m->n - 1 ? SFX_UI_BACK : SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
        return m->sel;
    }
    if (in->pressed & (BTN_CIRCLE | BTN_START)) {
        snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        m->open = 0;
        return -2;
    }
    return -1;
}

void menu_draw(const Menu *m) {
    int i, w = 200, h = 26 + m->n * 16, x = (SCR_W - w) / 2, y = (SCR_H - h) / 2, a;
    float k = ui_open_k(m, m->open);
    uint32_t acc = ui_accent();
    if (k <= 0.0f) return;
    a = (int)(255 * k);
    y += (int)((1.0f - k) * 8);
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (int)(90 * k)));
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, a);
    ui_panel_title(x, y, w, m->title ? m->title : "Menu", NULL, acc, a);
    for (i = 0; i < m->n; i++) {
        int iy = y + 22 + i * 16;
        if (i == m->sel) ui_row_sel(x + 4, iy, w - 8, 14, acc, a);
        d2_text(x + 12, iy + 3, m->items[i], ui_alpha(i == m->sel ? acc : COL_TEXT, a), 1);
    }
}

void ui_panel_title(float x, float y, float w, const char *title, const char *right, uint32_t accent, int a) {
    d2_text(x + 9, y + 6, title, ui_alpha(accent, a), 1);
    d2_text(x + 10, y + 6, title, ui_alpha(accent, a), 1);   /* 1 px doubled: a bold title */
    if (right) d2_text(x + w - 9 - d2_text_width(right, 1), y + 6, right, ui_alpha(COL_TEXT_DIM, a), 1);
    d2_rect(x + 6, y + 17, w - 12, 1, ui_alpha(ui_hud_col(HUD_RULE), a));
}

void ui_row_sel(float x, float y, float w, float h, uint32_t accent, int a) {
    int ix = (int)floorf(x + 0.5f), iy = (int)floorf(y + 0.5f), iw = (int)floorf(w + 0.5f), ih = (int)floorf(h + 0.5f);
    px_round(ix, iy, iw, ih, 1, ui_alpha(WITH_ALPHA(accent, 30), a));
    px_round(ix, iy, 3, ih, 1, ui_alpha(accent, a));
}

/* ------------------------------------------------------------------ sectioned options menu */
/* Rows, navigation and layout live in optmenu.c; this is the drawing. */
void opt_draw(const OptMenu *m) {
    int i, w, h, x, y, iy, a, dy;
    float k = ui_open_k(m, m->open);
    uint32_t acc = ui_accent(), dim, rule;
    OptLayout L;
    if (k <= 0.0f || m->n == 0) return;
    opt_layout(m, &L);
    dy = (int)((1.0f - k) * 8);
    w = L.w; h = L.h; x = L.x; y = L.y + dy;
    a = (int)(255 * k);
    dim = ui_alpha(COL_TEXT_DIM, a);
    rule = ui_alpha(ui_hud_col(HUD_RULE), a);
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, (int)(110 * k)));
    ui_panel(x, y, w, h, acc, UI_BAR_TOP | UI_SHADOW, a);
    ui_panel_title(x, y, w, m->title ? m->title : "Menu", NULL, acc, a);
    iy = L.rows_y + dy;
    for (i = L.first; i < L.end; i++) {
        const OptRow *r = &m->rows[i];
        int sel = i == m->sel;
        uint32_t tc = ui_alpha(sel ? acc : COL_TEXT, a);
        if (r->kind == OPT_HEADER && !r->label[0]) {
            d2_rect(x + 10, iy + 3, w - 20, 1, rule);
            iy += OPT_RULE_H;
            continue;
        }
        if (r->kind == OPT_HEADER) {   /* section title with a rule: "DISPLAY ------" */
            int lw = d2_text_width(r->label, 1);
            d2_text(x + 10, iy + 4, r->label, ui_alpha(acc, a * 3 / 4), 1);
            d2_rect(x + 10 + lw + 6, iy + 8, w - 26 - lw - 6, 1, rule);
            iy += OPT_HEAD_H;
            continue;
        }
        if (sel) ui_row_sel(x + 4, iy, w - 8, OPT_ROW_H - 1, acc, a);
        d2_text(x + 18, iy + 3, r->label, tc, 1);
        if (r->kind == OPT_VALUE) {   /* right-aligned: [<] value (note) [>] */
            int nw = r->note[0] ? d2_text_width(r->note, 1) + 24 : 0, vw = d2_text_width(r->value, 1);
            int vx = x + w - 22 - nw - vw;
            d2_text(vx, iy + 3, r->value, tc, 1);
            if (r->note[0]) {
                d2_text(vx + vw + 8, iy + 3, "(", dim, 1);
                d2_text(vx + vw + 16, iy + 3, r->note, dim, 1);
                d2_text(vx + vw + 16 + nw - 24, iy + 3, ")", dim, 1);
            }
            if (sel) {
                d2_text(vx - 12, iy + 3, "<", tc, 1);
                d2_text(x + w - 16, iy + 3, ">", tc, 1);
            }
        }
        iy += OPT_ROW_H;
    }
    if (L.scroll) {   /* the viewport's scrollbar along the right edge (as ui_scrollbar, faded with the panel) */
        int total = 0, above = 0, th, ty;
        for (i = 0; i < m->n; i++) {
            total += opt_row_h(&m->rows[i]);
            if (i < L.first) above += opt_row_h(&m->rows[i]);
        }
        th = L.rows_h * L.rows_h / total;
        if (th < 10) th = 10;
        ty = L.rows_y + dy + (total > L.rows_h ? (L.rows_h - th) * above / (total - L.rows_h) : 0);
        if (ty + th > L.rows_y + dy + L.rows_h) ty = L.rows_y + dy + L.rows_h - th;
        d2_rect(x + w - 6, L.rows_y + dy, 3, L.rows_h, ui_alpha(ui_night_mix(RGB(232, 226, 220), RGB(56, 64, 84)), a));
        d2_rect(x + w - 6, ty, 3, th, ui_alpha(mix(acc, COL_PANEL, 0.35f), a));
    }
    iy = y + h - 15;
    d2_rect(x + 6, iy - 2, w - 12, 1, rule);
    d2_text(x + 10, iy + 3, GLYPH_CROSS " select   </> change   " GLYPH_CIRCLE " close", dim, 1);
}

/* GPS dot, then status text; cream strip with the accent along its bottom edge. */
void hud_status_bar(const char *label) {
    uint32_t dot = gps_ok() ? (g_app.fix.valid ? COL_OK : COL_WARN) : COL_BAD;
    ui_panel(-1, -1, SCR_W + 2, 15, ui_accent(), UI_FLAT | UI_BAR_BOTTOM, 240);
    d2_circle(8, 6.5f, 3.5f, RGB(255, 255, 255));
    d2_circle(8, 6.5f, 2.5f, dot);
    d2_text(15, 3, gps_status(), COL_TEXT, 1);
    if (label) d2_text(SCR_W - 6 - d2_text_width(label, 1), 3, label, COL_TEXT, 1);
}

void hud_status_bar_badge(const char *label, const char *badge, uint32_t col) {
    int bw = badge && badge[0] ? d2_text_width(badge, 1) + 10 : 0, bx = SCR_W - 3 - bw;
    hud_status_bar(NULL);
    if (bw) {
        ui_panel(bx, 1, bw, 11, col, UI_BAR_BOTTOM, 255);
        d2_rect(bx + 1, 1, bw - 2, 9, col);
        d2_text(bx + 5, 2, badge, COL_TEXT_LIGHT, 1);
    }
    if (label && label[0]) d2_text(bx - (bw ? 6 : 3) - d2_text_width(label, 1), 3, label, COL_TEXT, 1);
}

uint32_t ui_presence_col(int st) {
    return st == PRES_LIVE ? COL_OK : st == PRES_VISIT ? COL_VISIT : ui_accent();
}

void hud_you_chip(float right_x, float y, int has_arrow, float rel_deg, const char *text) {
    int tw = d2_text_width(text, 1), w = tw + 10 + (has_arrow ? 14 : 0), x = (int)(right_x - w);
    ui_panel(x, y, w, 13, COL_REAL, UI_BAR_LEFT | UI_SHADOW, 240);
    if (has_arrow) {
        d2_arrow(x + 10, y + 6.5f, 5.5f, rel_deg, RGB(255, 255, 255));
        d2_arrow(x + 10, y + 6.5f, 4.0f, rel_deg, COL_REAL);
    }
    d2_text(x + 6 + (has_arrow ? 13 : 0), y + 3, text, ui_night_mix(RGB(20, 80, 170), RGB(150, 190, 250)), 1);
}

void hud_compass(float cx, float cy, float r, float heading) {
    float a = -heading * 3.14159265f / 180.0f;
    float nx = sinf(a), ny = -cosf(a);
    uint32_t acc = ui_accent();
    d2_circle(cx, cy, r + 2, RGBA(255, 255, 255, 210));
    d2_circle(cx, cy, r, RGBA(40, 36, 34, 200));
    /* needle: accent half points to north, white half south */
    d2_tri(cx + nx * r * 0.85f, cy + ny * r * 0.85f, cx - ny * r * 0.25f, cy + nx * r * 0.25f,
           cx + ny * r * 0.25f, cy - nx * r * 0.25f, mix(acc, RGB(255, 255, 255), 0.2f));
    d2_tri(cx - nx * r * 0.85f, cy - ny * r * 0.85f, cx + ny * r * 0.25f, cy - nx * r * 0.25f,
           cx - ny * r * 0.25f, cy + nx * r * 0.25f, RGB(230, 230, 230));
    d2_text_center(cx + nx * (r + 7), cy + ny * (r + 7) - 4, "N", acc, 1);
}

void hud_target(float x, float y, float rel, const char *name, const char *dist) {
    int w = 26 + 8 * (int)(strlen(name) > strlen(dist) ? (strlen(name) > 16 ? 16 : strlen(name)) : strlen(dist));
    char nm[17];
    uint32_t acc = ui_accent();
    snprintf(nm, sizeof(nm), "%s", name);
    ui_panel(x - w, y, w, 30, acc, UI_BAR_LEFT | UI_SHADOW, 255);
    d2_arrow(x - w + 14, y + 15, 9, rel, acc);
    d2_text(x - w + 26, y + 5, nm, COL_TEXT, 1);
    d2_text(x - w + 26, y + 17, dist, acc, 1);
}

void hud_prompt(const char *text, uint32_t accent) { hud_prompt_y(text, accent, SCR_H - 46); }
void hud_prompt_y(const char *text, uint32_t accent, int y) {
    int w = d2_text_width(text, 1) + 20, x = (SCR_W - w) / 2;
    ui_panel(x, y, w, 20, accent, UI_BAR_BOTTOM | UI_SHADOW, 255);
    d2_text(x + 10, y + 5, text, COL_TEXT, 1);
}

/* Toast: drops in below the status bar (150 ms ease-out) and fades over its last 180 ms. */
void hud_overlays(void) {
    static char shown[128];
    static double start;
#ifndef __PSP__
    static int env_done;
    if (!env_done) {   /* desktop captures: PN_TOAST="text" shows a toast from the first frame */
        const char *t = getenv("PN_TOAST");
        env_done = 1;
        if (t && *t) { app_toast(t); g_app.toast_until = g_app.now + 30.0; }
    }
#endif
    if (g_app.toast[0] && g_app.now < g_app.toast_until) {
        /* one line, or two split at a space when it doesn't fit the screen */
        char l1[64], l2[96];
        const char *t = g_app.toast;
        int n = (int)strlen(t), cut = n, w, h, a, y;
        float s, e, fade;
        if (strcmp(shown, t) != 0) {   /* a new toast: slide in */
            start = g_app.now;
            snprintf(shown, sizeof(shown), "%s", t);
        }
        if (n > 57) {
            for (cut = 57; cut > 10 && t[cut] != ' '; cut--) {}
            if (t[cut] != ' ') cut = 57;
        }
        snprintf(l1, sizeof(l1), "%.*s", cut, t);
        snprintf(l2, sizeof(l2), "%s", cut < n ? t + cut + (t[cut] == ' ') : "");
        w = d2_text_width(l1, 1) > d2_text_width(l2, 1) ? d2_text_width(l1, 1) : d2_text_width(l2, 1);
        w += 22;
        h = l2[0] ? 28 : 17;
        s = (float)((g_app.now - start) / 0.15);
        if (s > 1) s = 1;
        if (s < 0) s = 0;
        e = 1.0f - (1.0f - s) * (1.0f - s) * (1.0f - s);
        fade = (float)((g_app.toast_until - g_app.now) / 0.18);
        if (fade > 1) fade = 1;
        a = (int)(255 * fade * (0.2f + 0.8f * e));
        y = 20 - (int)((1.0f - e) * 8);   /* a short drop, so it never covers the status text */
        ui_panel((SCR_W - w) / 2, y, w, h, ui_accent(), UI_BAR_LEFT | UI_SHADOW, a);
        d2_text_center(SCR_W / 2 + 1, y + 5, l1, ui_alpha(COL_TEXT, a), 1);
        if (l2[0]) d2_text_center(SCR_W / 2 + 1, y + 16, l2, ui_alpha(COL_TEXT, a), 1);
    } else shown[0] = 0;
    if (g_app.error[0]) {
        /* wrap long errors over two lines */
        char l1[60], l2[120];
        size_t n = strlen(g_app.error);
        snprintf(l1, sizeof(l1), "%.58s", g_app.error);
        snprintf(l2, sizeof(l2), "%.100s", n > 58 ? g_app.error + 58 : "");
        d2_rect(0, SCR_H - 60, SCR_W, l2[0] ? 26 : 16, RGBA(160, 30, 30, 220));
        d2_text(6, SCR_H - 56, l1, COL_TEXT_LIGHT, 1);
        if (l2[0]) d2_text(6, SCR_H - 45, l2, COL_TEXT_LIGHT, 1);
    }
}

/* ------------------------------------------------------------------ grouped lists */
void ui_icon(float x, float y, int icon, uint32_t col, uint32_t ring2, float s) {
    const uint32_t W = RGB(255, 255, 255);
    int i;
    x = floorf(x) + 0.5f; y = floorf(y) + 0.5f; s = floorf(s * 2 + 0.5f) * 0.5f;   /* whole-pixel symbols */
    d2_circle(x, y, s + 1.5f, ring2 ? ring2 : W);
    d2_circle(x, y, s, col);
    switch (icon) {
    case ICON_STAR: {
        float pts[10][2];
        for (i = 0; i < 10; i++) {
            float a = i * 0.6283185f - 1.5707963f, rr = (i & 1) ? s * 0.32f : s * 0.75f;
            pts[i][0] = x + cosf(a) * rr; pts[i][1] = y + sinf(a) * rr;
        }
        for (i = 0; i < 10; i++) d2_tri(x, y, pts[i][0], pts[i][1], pts[(i + 1) % 10][0], pts[(i + 1) % 10][1], W);
        break;
    }
    case ICON_FLAG:
        d2_rect(x - s * 0.4f, y - s * 0.6f, 1.5f, s * 1.2f, W);
        d2_tri(x - s * 0.3f, y - s * 0.6f, x + s * 0.55f, y - s * 0.3f, x - s * 0.3f, y, W);
        break;
    case ICON_HOME:
        d2_tri(x, y - s * 0.65f, x + s * 0.6f, y - s * 0.05f, x - s * 0.6f, y - s * 0.05f, W);
        d2_rect(x - s * 0.4f, y - s * 0.05f, s * 0.8f, s * 0.6f, W);
        break;
    case ICON_HEART:
        d2_circle(x - s * 0.25f, y - s * 0.15f, s * 0.3f, W);
        d2_circle(x + s * 0.25f, y - s * 0.15f, s * 0.3f, W);
        d2_tri(x - s * 0.53f, y - s * 0.05f, x + s * 0.53f, y - s * 0.05f, x, y + s * 0.6f, W);
        break;
    case ICON_BOOK:
        d2_rect(x - s * 0.55f, y - s * 0.4f, s * 0.5f, s * 0.8f, W);
        d2_rect(x + s * 0.05f, y - s * 0.4f, s * 0.5f, s * 0.8f, W);
        break;
    case ICON_FOOD:
        d2_rect(x - s * 0.35f, y - s * 0.6f, 1.5f, s * 1.2f, W);
        d2_rect(x + s * 0.2f, y - s * 0.6f, 1.5f, s * 1.2f, W);
        d2_circle(x + s * 0.27f, y - s * 0.3f, s * 0.25f, W);
        break;
    case ICON_DORM:   /* bed: headboard, mattress and legs */
        d2_rect(x - s * 0.6f, y - s * 0.45f, s * 0.22f, s * 0.9f, W);
        d2_rect(x - s * 0.6f, y + s * 0.02f, s * 1.2f, s * 0.26f, W);
        d2_rect(x - s * 0.3f, y - s * 0.2f, s * 0.36f, s * 0.2f, W);
        d2_rect(x + s * 0.42f, y + s * 0.28f, s * 0.18f, s * 0.22f, W);
        break;
    case ICON_TREE:   /* round crown on a trunk */
        d2_circle(x, y - s * 0.2f, s * 0.45f, W);
        d2_rect(x - s * 0.1f, y + s * 0.1f, s * 0.2f, s * 0.5f, W);
        break;
    case ICON_ART:    /* palette: a disc with four paint dots */
        d2_circle(x, y, s * 0.6f, W);
        d2_circle(x + s * 0.22f, y + s * 0.2f, s * 0.14f, col);
        d2_circle(x - s * 0.25f, y - s * 0.18f, s * 0.11f, col);
        d2_circle(x + s * 0.1f, y - s * 0.3f, s * 0.11f, col);
        d2_circle(x - s * 0.3f, y + s * 0.15f, s * 0.11f, col);
        break;
    case ICON_UNI:   /* mortarboard: a flat diamond over a small cap band, with a tassel */
        d2_tri(x - s * 0.75f, y - s * 0.2f, x, y - s * 0.55f, x + s * 0.75f, y - s * 0.2f, W);
        d2_tri(x - s * 0.75f, y - s * 0.2f, x + s * 0.75f, y - s * 0.2f, x, y + s * 0.12f, W);
        d2_rect(x - s * 0.38f, y + s * 0.02f, s * 0.76f, s * 0.38f, W);
        d2_rect(x + s * 0.55f, y - s * 0.2f, 1.0f, s * 0.6f, W);
        break;
    default:
        d2_circle(x, y, s * 0.35f, W);
    }
}

void ui_fit(char *dst, int n, const char *src, int max_px) {
    utf8_fit(dst, n, src, max_px / 8);   /* glyph cells, not bytes: accented names are not cut early */
}

/* label "Long|Short": the long form, or the short one (no '|': the same text) */
static void tab_label(char *out, int n, const char *label, int shrt, int count) {
    const char *bar = strchr(label, '|');
    int len = bar ? (int)(bar - label) : (int)strlen(label);
    if (shrt && bar) snprintf(out, (size_t)n, "%s", bar + 1);
    else snprintf(out, (size_t)n, "%.*s", len, label);
    if (count >= 0) { size_t l = strlen(out); snprintf(out + l, (size_t)n - l, " %d", count); }
}

void ui_tabs(float x, float y, float w, const char *const *labels, const int *counts, int n, int sel) {
    char lab[8][40];
    int i, tot = 0, level;
    float tx = x;
    uint32_t acc = ui_accent();
    if (n > 8) n = 8;
    /* the widest form that fits: long labels with counts, long labels, the selected one long and the
     * others short, all short */
    for (level = 0; level < 4; level++) {
        for (i = 0, tot = 0; i < n; i++) {
            int shrt = level == 3 || (level == 2 && i != sel);
            tab_label(lab[i], sizeof(lab[i]), labels[i], shrt, level == 0 && counts ? counts[i] : -1);
            tot += d2_text_width(lab[i], 1) + 12;
        }
        if (tot <= w) break;
    }
    d2_rect(x, y, w, 16, ui_night_mix(RGB(236, 230, 224), RGB(46, 53, 72)));
    d2_rect(x, y + 15, w, 1, ui_night_mix(RGB(214, 204, 194), RGB(70, 78, 100)));
    for (i = 0; i < n; i++) {   /* widths in proportion to the label, the slack shared evenly */
        int lw = d2_text_width(lab[i], 1);
        float tw = lw + 12 + (w - tot) / n, lx;
        uint32_t tc = i == sel ? acc : (counts && counts[i] == 0 ? ui_night_mix(RGB(186, 178, 170), RGB(96, 102, 120)) : COL_TEXT_DIM);
        if (i == sel) {
            d2_rect((int)tx + 1, y + 1, (int)tw - 2, 15, COL_PANEL);
            d2_rect((int)tx + 2, y, (int)tw - 4, 1, COL_PANEL);
            d2_rect((int)tx + 3, y + 14, (int)tw - 6, 2, acc);
        }
        lx = floorf(tx + (tw - lw) * 0.5f);
        if (lab[i][0] == GLYPH_STAR[0]) {   /* the favourites star stays gold */
            d2_text(lx, y + 4, GLYPH_STAR, counts && counts[i] == 0 && i != sel ? RGB(220, 200, 150) : COL_FAV, 1);
            d2_text(lx + 8, y + 4, lab[i] + 1, tc, 1);
        } else d2_text(lx, y + 4, lab[i], tc, 1);
        tx += tw;
    }
}

void ui_scrollbar(float x, float y, float h, int first, int vis, int total) {
    float th, ty;
    if (total <= vis || total <= 0) return;
    th = h * vis / total;
    if (th < 10) th = 10;
    ty = y + (h - th) * first / (float)(total - vis);
    d2_rect(x, y, 3, h, ui_night_mix(RGB(232, 226, 220), RGB(56, 64, 84)));
    d2_rect(x, ty, 3, th, mix(ui_accent(), COL_PANEL, 0.35f));
}

void ui_scroll_to(int sel, int vis, int total, int *first) {
    if (sel < *first) *first = sel;
    if (sel >= *first + vis) *first = sel - vis + 1;
    if (*first > total - vis) *first = total - vis;
    if (*first < 0) *first = 0;
}

int ui_first_tab(const int *counts, int ntabs, int from) {
    int i;
    for (i = 0; i < ntabs; i++) {
        int t = ((from + i) % ntabs + ntabs) % ntabs;
        if (counts[t] > 0) return t;
    }
    return from;
}

static int list_nav(ListNav *nv, const Input *in, const int *counts, int ntabs, int vis, float dt) {
    int n, step = 0, changed = 0, i;
    if (in->pressed & (BTN_L | BTN_R)) {
        int dir = (in->pressed & BTN_R) ? 1 : -1;
        for (i = 1; i <= ntabs; i++) {
            int t = ((nv->tab + dir * i) % ntabs + ntabs) % ntabs;
            if (counts[t] > 0 || t == nv->tab) { changed = t != nv->tab; nv->tab = t; break; }
        }
        if (changed) { nv->sel = 0; nv->first = 0; }
    }
    n = counts[nv->tab];
    if (n <= 0) { nv->sel = nv->first = 0; return changed; }
    if (in->pressed & BTN_UP) { step = -1; nv->rep_t = -0.35f; }
    else if (in->pressed & BTN_DOWN) { step = 1; nv->rep_t = -0.35f; }
    else if (in->held & (BTN_UP | BTN_DOWN)) {   /* auto-repeat: 0.35 s delay, then 14 rows/s */
        nv->rep_t += dt;
        while (nv->rep_t >= 0.07f) { nv->rep_t -= 0.07f; step += (in->held & BTN_UP) ? -1 : 1; }
        if (step) {   /* repeat stops at the ends instead of wrapping */
            nv->sel += step;
            if (nv->sel < 0) nv->sel = 0;
            if (nv->sel > n - 1) nv->sel = n - 1;
            step = 0;
        }
    }
    if (step) nv->sel = (nv->sel + step + n) % n;
    if (in->pressed & BTN_LEFT) nv->sel = nv->sel - vis < 0 ? 0 : nv->sel - vis;
    if (in->pressed & BTN_RIGHT) nv->sel = nv->sel + vis > n - 1 ? n - 1 : nv->sel + vis;
    if (nv->sel >= n) nv->sel = n - 1;
    ui_scroll_to(nv->sel, vis, n, &nv->first);
    return changed;
}

int ui_list_nav(ListNav *nv, const Input *in, const int *counts, int ntabs, int vis, float dt) {
    int tab = nv->tab, sel = nv->sel, changed = list_nav(nv, in, counts, ntabs, vis, dt);
    if (nv->tab != tab || nv->sel != sel) snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
    return changed;
}

/* ------------------------------------------------------------------ night HUD (docs/ART.md section 8) */
/* Three stops of the themed HUD colours (HUD_* in palette.h). Evening: the cream dimmed ~11% (less glare
 * against a dusk sky), text unchanged. Night: a deep blue-grey body (never black), a cool rim, warm
 * off-white text and a dark halo for labels over the 3D view. */
static const uint32_t g_hud_day[HUD_NCOL] = {
    COL_PANEL_DAY, COL_TEXT_DAY, COL_TEXT_DIM_DAY, COL_LABEL_HALO_DAY, RGB(178, 166, 154), RGB(226, 214, 204)
};
static const uint32_t g_hud_eve[HUD_NCOL] = {
    RGB(224, 216, 204), COL_TEXT_DAY, RGB(108, 102, 98), RGBA(240, 234, 224, 200), RGB(156, 144, 134), RGB(198, 186, 176)
};
static const uint32_t g_hud_ngt[HUD_NCOL] = {
    RGB(36, 42, 58), RGB(232, 224, 210), RGB(152, 156, 172), RGBA(14, 18, 30, 190), RGB(86, 94, 118), RGB(62, 70, 92)
};
static uint32_t g_hud[HUD_NCOL] = {
    COL_PANEL_DAY, COL_TEXT_DAY, COL_TEXT_DIM_DAY, COL_LABEL_HALO_DAY, RGB(178, 166, 154), RGB(226, 214, 204)
};
static float g_hud_n;          /* smoothed look 0 day .. 0.5 evening .. 1 night */
static float g_hud_flip;       /* 0..1 dark-on-light -> light-on-dark, steep inside the evening->night ease */
static float g_hud_tgt = -1;   /* the stage being eased to (hysteresis) */
static int g_hud_frame = -1, g_hud_mode = -1, g_hud_frame_ov;   /* ov: PN_HUD_NIGHT set (1) / not (-1) */

static uint32_t mix4(uint32_t a, uint32_t b, float t) {   /* mix() with alpha */
    int i;
    unsigned out = 0;
    for (i = 0; i < 32; i += 8) {
        float va = (float)((a >> i) & 255), vb = (float)((b >> i) & 255);
        out |= (unsigned)(va + (vb - va) * t + 0.5f) << i;
    }
    return out;
}
static uint32_t scale_rgb(uint32_t c, float k) {
    return mix4(c, c & 0xff000000u, 1.0f - k);
}

/* Discrete stages, so the HUD never sits half-way between dark-on-light and light-on-dark (that is the
 * one blend with no contrast); only the ~2.5 s ease between stages passes through it. 1 deg hysteresis. */
float ui_night_target(float e) {
    float cur = g_hud_tgt;
    if (e <= -2.0f - (cur == 1.0f ? -1.0f : 0.0f)) return 1.0f;   /* twilight on: night (stays until -1 deg) */
    if (e <= 6.0f + (cur >= 0.5f ? 1.0f : 0.0f)) return 0.5f;     /* golden hour: evening (stays until +7 deg) */
    return 0.0f;
}

static void hud_tick(void) {
    int f = plat_frame_index(), i;
    float target, dt, k, u;
    const char *ov;
    if (f == g_hud_frame) return;
    g_hud_frame = f;
    target = g_app.mode == MODE_CAMPUS ? ui_night_target(daylight_state()->sun_elevation) : 0.0f;
    if (g_hud_frame_ov == 0) g_hud_frame_ov = (ov = getenv("PN_HUD_NIGHT")) != NULL && ov[0] ? 1 : -1;
    if (g_hud_frame_ov > 0) target = (float)atof(getenv("PN_HUD_NIGHT"));   /* captures / checks */
    g_hud_tgt = target;
    dt = (float)g_app.dt;
    if (dt > 0.1f) dt = 0.1f;
    if (dt < 0) dt = 0;
    k = 1.0f - expf(-dt / 0.8f);   /* gentle: ~2.5 s to settle */
    if (g_app.mode != g_hud_mode && g_app.mode == MODE_CAMPUS) k = 1;   /* arriving: start in the right look */
    g_hud_mode = g_app.mode;
    g_hud_n += (target - g_hud_n) * k;
    if (fabsf(target - g_hud_n) < 0.002f) g_hud_n = target;
    u = g_hud_n * 2.0f - 1.0f;                                    /* evening -> night part */
    g_hud_flip = u <= 0.35f ? 0.0f : u >= 0.65f ? 1.0f : (u - 0.35f) / 0.3f;
    for (i = 0; i < HUD_NCOL; i++) {
        int text = i == HUD_TEXT || i == HUD_TEXT_DIM || i == HUD_LABEL_HALO;
        if (u <= 0) g_hud[i] = mix4(g_hud_day[i], g_hud_eve[i], g_hud_n * 2.0f);
        else g_hud[i] = mix4(g_hud_eve[i], g_hud_ngt[i], text ? g_hud_flip : u);
    }
}

unsigned ui_hud_col(int which) {
    hud_tick();
    return (unsigned)g_hud[(unsigned)which < HUD_NCOL ? which : 0];
}
float ui_night(void) { hud_tick(); return g_hud_n; }
uint32_t ui_night_mix(uint32_t day, uint32_t night) {
    hud_tick();
    if (g_hud_n <= 0) return day;
    if (g_hud_n <= 0.5f) return mix4(day, scale_rgb(day, 0.89f), g_hud_n * 2.0f);
    return mix4(scale_rgb(day, 0.89f), night, g_hud_flip);
}

/* An accent that reads on the night body: lifted toward luminance ~0.5 and a little desaturated. */
static uint32_t night_accent(uint32_t c) {
    uint32_t light = RGB(236, 226, 212);
    float l = lum(c), g;
    if (l < 0.5f) c = mix(c, light, (0.5f - l) / (lum(light) - l));
    g = lum(c) * 255.0f;
    return mix(c, RGB((int)g, (int)g, (int)g), 0.22f);
}

/* ------------------------------------------------------------------ the shared look */
#define COL_PANEL_RIM  g_hud[HUD_RIM]
#define COL_PANEL_SHADOW RGBA(20, 16, 14, 70)

uint32_t ui_alpha(uint32_t c, int alpha) {
    unsigned a = (c >> 24) * (unsigned)(alpha < 0 ? 0 : alpha > 255 ? 255 : alpha) / 255u;
    return WITH_ALPHA(c, a);
}

void ui_panel(float fx, float fy, float fw, float fh, uint32_t accent, int flags, int alpha) {
    int x = (int)floorf(fx + 0.5f), y = (int)floorf(fy + 0.5f), w = (int)floorf(fw + 0.5f), h = (int)floorf(fh + 0.5f);
    int r = (flags & UI_FLAT) ? 0 : 2, ri = r ? 1 : 0;
    uint32_t ac = ui_alpha(accent, alpha);
    if (alpha <= 0 || w < 4 || h < 4) return;
    if (flags & UI_SHADOW) px_round(x + 1, y + 1, w, h, r, ui_alpha(COL_PANEL_SHADOW, alpha));
    px_round(x, y, w, h, r, ui_alpha(COL_PANEL_RIM, alpha));
    px_round(x + 1, y + 1, w - 2, h - 2, ri, ui_alpha(COL_PANEL, alpha));
    if (flags & UI_BAR_TOP) {
        if (r) { px_rect(x + 2, y, w - 4, 1, ac); px_rect(x + 1, y + 1, w - 2, 1, ac); }
        else px_rect(x, y, w, 2, ac);
    }
    if (flags & UI_BAR_BOTTOM) {
        if (r) { px_rect(x + 1, y + h - 2, w - 2, 1, ac); px_rect(x + 2, y + h - 1, w - 4, 1, ac); }
        else px_rect(x, y + h - 2, w, 2, ac);
    }
    if (flags & UI_BAR_LEFT) {
        if (r) { px_rect(x, y + 2, 1, h - 4, ac); px_rect(x + 1, y + 1, 1, h - 2, ac); }
        else px_rect(x, y, 2, h, ac);
    }
}

/* ---- accent per place ---- */
#define ACC_CALIFORNIA RGB(0xA3, 0x26, 0x2A)
#define ACC_MIDWEST    RGB(0x2E, 0x4A, 0x6E)
#define ACC_FLORIDA    RGB(0x2F, 0x8F, 0x8A)
static int g_ui_zone = -1;
void ui_set_zone(int zi) { g_ui_zone = zi; }

/* A school colour that reads as an accent on cream (and as text on it): light primaries (gold, sky blue,
 * orange) give way to a mid-dark second colour (navy), else they keep their hue and are darkened. */
static uint32_t readable(uint32_t c1, uint32_t c2) {
    uint32_t c = c1 | 0xff000000u;
    float l = lum(c);
    if (l > 0.45f) {
        if (c2 && lum(c2) < 0.45f && lum(c2) > 0.15f) c = c2 | 0xff000000u;
        else c = mix(RGB(0, 0, 0), c, 0.32f / l);   /* same hue, luminance ~0.32 */
    }
    if (lum(c) < 0.07f) c = mix(c, RGB(70, 66, 74), 0.6f);   /* pure black: a soft charcoal */
    return c;
}

uint32_t ui_accent_zone(int zi) {
    const ZoneInfo *z;
    int i;
    if (zi < 0 || zi >= g_app.nzones) return ACC_CALIFORNIA;
    for (i = 0; i < g_app.nuni; i++)
        if (g_app.uni[i].zone == zi && g_app.uni[i].color) return readable(g_app.uni[i].color, g_app.uni[i].color2);
    z = &g_app.zones[zi];
    if (strstr(z->style, "midwest")) return ACC_MIDWEST;
    if (strstr(z->style, "florida")) return ACC_FLORIDA;
    return ACC_CALIFORNIA;
}

uint32_t ui_accent(void) {
    static int frame = -1;
    static uint32_t cached = ACC_CALIFORNIA;
    int f = plat_frame_index();
    hud_tick();
    if (f == frame) return g_hud_flip > 0 ? mix(cached, night_accent(cached), g_hud_flip) : cached;
    frame = f;
    if (g_app.mode == MODE_CAMPUS) cached = ui_accent_zone(g_ui_zone);
    else if (g_app.mode == MODE_MAP) {   /* the zone under the map centre, else the region's first zone */
        double lat, lon;
        int zi;
        map_view_center(&lat, &lon);
        zi = app_zone_at(lat, lon);
        if (zi < 0) zi = app_zone_in_region(app_region_at(lat, lon));
        cached = ui_accent_zone(zi);
    }
    /* travel: keeps the accent of where you left */
    return g_hud_flip > 0 ? mix(cached, night_accent(cached), g_hud_flip) : cached;
}

/* ---- open/close easing ---- */
#define ANIM_SLOTS 8
static struct { const void *key; float t; int frame; } g_anim[ANIM_SLOTS];
float ui_open_k(const void *key, int open) {
    int i, f = plat_frame_index(), slot = -1;
    float t, dt = (float)g_app.dt;
    for (i = 0; i < ANIM_SLOTS; i++) if (g_anim[i].key == key) { slot = i; break; }
    if (slot < 0) {
        if (!open) return 0.0f;
        for (i = 0; i < ANIM_SLOTS; i++) if (!g_anim[i].key || (g_anim[i].t <= 0 && slot < 0)) { slot = i; break; }
        if (slot < 0) slot = 0;
        g_anim[slot].key = key; g_anim[slot].t = 0; g_anim[slot].frame = f - 1;
    }
    if (g_anim[slot].frame != f) {   /* once per frame however often it is asked */
        g_anim[slot].frame = f;
        if (dt > 0.05f) dt = 0.05f;
        g_anim[slot].t += open ? dt / 0.12f : -dt / 0.08f;
        if (g_anim[slot].t > 1) g_anim[slot].t = 1;
        if (g_anim[slot].t < 0) g_anim[slot].t = 0;
    }
    t = g_anim[slot].t;
    if (open) return 1.0f - (1.0f - t) * (1.0f - t) * (1.0f - t);   /* ease-out cubic */
    return t * t;                                                  /* close: ease-in */
}

/* ---- pixel icons: '#' = c1, '+' = c2 ---- */
static const char *const PX_ICONS[UI_PX_COUNT][12] = {
    {   /* walk */
        ".....##.....",
        ".....##.....",
        "............",
        "....+++.....",
        "...+++++....",
        "..+.+++.+...",
        "....+++.....",
        "....###.....",
        "...##.##....",
        "...#...##...",
        "..##....#...",
        "............"},
    {   /* bike */
        "............",
        "........##..",
        "...###...#..",
        "....#....#..",
        "....######..",
        "...#.#..#...",
        ".###.#.###..",
        "#..##.##..#.",
        "#..+#.#.+.#.",
        "#.....#...#.",
        ".###...###..",
        "............"},
    {   /* grapple: a three-prong hook on a rope */
        "......+.+.+.",
        ".......+++..",
        "........+...",
        ".......#....",
        "......#.....",
        ".....#......",
        "....#.......",
        "...#........",
        "..#.........",
        ".##.........",
        ".##.........",
        "............"},
    {   /* car */
        "............",
        "............",
        "...######...",
        "..#++#++#...",
        ".#++##++##..",
        "###########.",
        "###########.",
        "#.##...##.#.",
        "..##...##...",
        "............",
        "............",
        "............"},
    {   /* swim: a head and a reaching arm over two waves */
        "............",
        "...##.......",
        "..####..##..",
        "..####.#....",
        "...##+##....",
        ".+++++++....",
        "............",
        "+..++..++..+",
        ".++..++..++.",
        "............",
        "+..++..++..+",
        ".++..++..++."},
};
void ui_icon_px(float fx, float fy, int id, uint32_t c1, uint32_t c2) {
    int x = (int)floorf(fx + 0.5f), y = (int)floorf(fy + 0.5f), r, c;
    if (id < 0 || id >= UI_PX_COUNT) return;
    for (r = 0; r < 12; r++) {
        const char *row = PX_ICONS[id][r];
        for (c = 0; c < 12;) {   /* runs of the same colour as one rect */
            char ch = row[c];
            int s = c;
            while (c < 12 && row[c] == ch) c++;
            if (ch == '#') px_rect(x + s, y + r, c - s, 1, c1);
            else if (ch == '+') px_rect(x + s, y + r, c - s, 1, c2);
        }
    }
}
