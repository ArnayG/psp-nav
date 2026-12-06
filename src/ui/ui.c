#include "ui.h"
#include "../app.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

void menu_open(Menu *m) { m->open = 1; if (m->sel >= m->n) m->sel = 0; }

int menu_update(Menu *m, const Input *in) {
    if (!m->open) return -1;
    if (in->pressed & BTN_UP) m->sel = (m->sel + m->n - 1) % m->n;
    if (in->pressed & BTN_DOWN) m->sel = (m->sel + 1) % m->n;
    if (in->pressed & BTN_CROSS) return m->sel;
    if (in->pressed & (BTN_CIRCLE | BTN_START)) { m->open = 0; return -2; }
    return -1;
}

void menu_draw(const Menu *m) {
    int i, w = 200, h = 26 + m->n * 16, x = (SCR_W - w) / 2, y = (SCR_H - h) / 2;
    if (!m->open) return;
    d2_rect(0, 0, SCR_W, SCR_H, RGBA(0, 0, 0, 90));
    d2_rect(x, y, w, h, COL_PANEL);
    d2_rect(x, y, w, 18, COL_CARDINAL);
    d2_text(x + 8, y + 5, m->title ? m->title : "Menu", COL_TEXT_LIGHT, 1);
    for (i = 0; i < m->n; i++) {
        int iy = y + 22 + i * 16;
        if (i == m->sel) {
            d2_rect(x + 4, iy, w - 8, 14, RGBA(140, 21, 21, 40));
            d2_rect(x + 4, iy, 3, 14, COL_CARDINAL);
        }
        d2_text(x + 12, iy + 3, m->items[i], i == m->sel ? COL_CARDINAL : COL_TEXT, 1);
    }
}

void hud_status_bar(const char *label) {
    uint32_t dot = gps_ok() ? (g_app.fix.valid ? COL_OK : COL_WARN) : COL_BAD;
    d2_rect(0, 0, SCR_W, 14, COL_PANEL_DARK);
    d2_circle(8, 7, 3.5f, dot);
    d2_text(15, 3, gps_status(), COL_TEXT_LIGHT, 1);
    if (label) d2_text(SCR_W - 6 - d2_text_width(label, 1), 3, label, COL_TEXT_LIGHT, 1);
}

void hud_compass(float cx, float cy, float r, float heading) {
    float a = -heading * 3.14159265f / 180.0f;
    float nx = sinf(a), ny = -cosf(a);
    d2_circle(cx, cy, r + 2, RGBA(255, 255, 255, 210));
    d2_circle(cx, cy, r, RGBA(40, 36, 34, 200));
    /* needle: red half points to north, white half south */
    d2_tri(cx + nx * r * 0.85f, cy + ny * r * 0.85f, cx - ny * r * 0.25f, cy + nx * r * 0.25f,
           cx + ny * r * 0.25f, cy - nx * r * 0.25f, COL_CARDINAL_LT);
    d2_tri(cx - nx * r * 0.85f, cy - ny * r * 0.85f, cx + ny * r * 0.25f, cy - nx * r * 0.25f,
           cx - ny * r * 0.25f, cy + nx * r * 0.25f, RGB(230, 230, 230));
    d2_text_center(cx + nx * (r + 7), cy + ny * (r + 7) - 4, "N", COL_CARDINAL, 1);
}

void hud_target(float x, float y, float rel, const char *name, const char *dist) {
    int w = 26 + 8 * (int)(strlen(name) > strlen(dist) ? (strlen(name) > 16 ? 16 : strlen(name)) : strlen(dist));
    char nm[17];
    snprintf(nm, sizeof(nm), "%s", name);
    d2_rect(x - w, y, w, 30, COL_PANEL);
    d2_rect(x - w, y, 3, 30, COL_CARDINAL);
    d2_arrow(x - w + 14, y + 15, 9, rel, COL_CARDINAL);
    d2_text(x - w + 26, y + 5, nm, COL_TEXT, 1);
    d2_text(x - w + 26, y + 17, dist, COL_CARDINAL, 1);
}

void hud_prompt(const char *text, uint32_t accent) {
    int w = d2_text_width(text, 1) + 20, x = (SCR_W - w) / 2, y = SCR_H - 46;
    d2_rect(x, y, w, 20, COL_PANEL);
    d2_rect(x, y + 18, w, 2, accent);
    d2_text(x + 10, y + 6, text, COL_TEXT, 1);
}

void hud_overlays(void) {
    if (g_app.toast[0] && g_app.now < g_app.toast_until) {
        /* one line, or two split at a space when it doesn't fit the screen */
        char l1[64], l2[96];
        const char *t = g_app.toast;
        int n = (int)strlen(t), cut = n, w;
        if (n > 57) {
            for (cut = 57; cut > 10 && t[cut] != ' '; cut--) {}
            if (t[cut] != ' ') cut = 57;
        }
        snprintf(l1, sizeof(l1), "%.*s", cut, t);
        snprintf(l2, sizeof(l2), "%s", cut < n ? t + cut + (t[cut] == ' ') : "");
        w = d2_text_width(l1, 1) > d2_text_width(l2, 1) ? d2_text_width(l1, 1) : d2_text_width(l2, 1);
        w += 16;
        d2_rect((SCR_W - w) / 2, 22, w, l2[0] ? 27 : 16, RGBA(30, 28, 28, 235));
        d2_text_center(SCR_W / 2, 26, l1, COL_TEXT_LIGHT, 1);
        if (l2[0]) d2_text_center(SCR_W / 2, 37, l2, COL_TEXT_LIGHT, 1);
    }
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
    int maxch = max_px / 8, len = 0;
    if (n <= 0) return;
    if (maxch < 1) { dst[0] = 0; return; }
    while (src[len] && len < n - 1) len++;
    if (len <= maxch) { memcpy(dst, src, (size_t)len); dst[len] = 0; return; }
    len = maxch - 2 < 1 ? 1 : maxch - 2;
    if (len > n - 3) len = n - 3;
    memcpy(dst, src, (size_t)len);
    while (len > 1 && dst[len - 1] == ' ') len--;
    dst[len] = '.'; dst[len + 1] = '.'; dst[len + 2] = 0;
}

void ui_tabs(float x, float y, float w, const char *const *labels, const int *counts, int n, int sel) {
    char lab[8][40];
    int i, tot = 0;
    float tx = x;
    if (n > 8) n = 8;
    for (i = 0; i < n; i++) {   /* labels with counts if they all fit, else bare labels */
        if (counts && counts[i] >= 0) snprintf(lab[i], sizeof(lab[i]), "%s %d", labels[i], counts[i]);
        else snprintf(lab[i], sizeof(lab[i]), "%s", labels[i]);
        tot += d2_text_width(lab[i], 1) + 12;
    }
    if (tot > w) {
        for (i = 0, tot = 0; i < n; i++) { snprintf(lab[i], sizeof(lab[i]), "%s", labels[i]); tot += d2_text_width(lab[i], 1) + 12; }
    }
    d2_rect(x, y, w, 16, RGB(236, 230, 224));
    d2_rect(x, y + 15, w, 1, RGB(214, 204, 194));
    for (i = 0; i < n; i++) {   /* widths in proportion to the label, the slack shared evenly */
        int lw = d2_text_width(lab[i], 1);
        float tw = lw + 12 + (w - tot) / n;
        uint32_t tc = i == sel ? COL_CARDINAL : (counts && counts[i] == 0 ? RGB(186, 178, 170) : COL_TEXT_DIM);
        if (i == sel) {
            d2_rect(tx + 1, y, tw - 2, 16, COL_PANEL);
            d2_rect(tx + 1, y + 13, tw - 2, 3, COL_CARDINAL);
        }
        d2_text(tx + (tw - lw) * 0.5f, y + 4, lab[i], tc, 1);
        tx += tw;
    }
}

void ui_scrollbar(float x, float y, float h, int first, int vis, int total) {
    float th, ty;
    if (total <= vis || total <= 0) return;
    th = h * vis / total;
    if (th < 10) th = 10;
    ty = y + (h - th) * first / (float)(total - vis);
    d2_rect(x, y, 3, h, RGB(232, 226, 220));
    d2_rect(x, ty, 3, th, RGB(176, 120, 116));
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

int ui_list_nav(ListNav *nv, const Input *in, const int *counts, int ntabs, int vis, float dt) {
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
