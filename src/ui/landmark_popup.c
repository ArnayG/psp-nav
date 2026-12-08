/* Landmark proximity banner drawing. Rules and campus glue: lm_trigger.c.
 *
 * Styling follows docs/ART.md section 8 (rounded cream panel, 1 px rim, accent bar, 150 ms slide-in from
 * the top, fade out). It is drawn here with its own constants so it does not depend on the shared panel
 * helpers; switch lp_panel() to ui_panel() once those are on main. */
#include "landmark_popup.h"
#include "ui.h"
#include "../app.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

/* ---- look (easy to restyle) ---- */
#define BN_TOP 17.0f                      /* under the 14 px status bar */
#define BN_LEFT 6.0f
#define BN_RIGHT_CLEAR 84.0f              /* keep clear of the minimap disc / compass in the top right */
#define BN_PAD 6.0f
#define BN_ICON_R 8.0f
#define BN_BODY COL_PANEL                 /* ART.md #FAF7F1 by day; dimmed / dark with the night HUD */
#define BN_RIM ui_night_mix(RGB(214, 202, 188), RGB(86, 94, 118))
#define BN_SHADOW RGBA(0, 0, 0, 50)
#define BN_TITLE COL_TEXT
#define BN_NAME COL_TEXT_DIM
#define BN_BLURB ui_night_mix(RGB(84, 78, 72), RGB(196, 192, 184))
#define BN_SLIDE_S 0.15f
#define BN_FADE_S 0.25f

static int is_home(const Landmark *l) { return l->icon == ICON_HOME || !strcmp(l->category, "home"); }

/* ---- drawing ---- */
static uint32_t ca(uint32_t c, int a) {   /* c with its alpha scaled by a/255 */
    return (c & 0x00ffffffu) | ((uint32_t)(((c >> 24) * (uint32_t)a) / 255u) << 24);
}

static uint32_t darken(uint32_t c, int pct) {   /* readable on the cream body (ART.md: dark on light) */
    uint32_t r = (c & 0xff) * pct / 100, g = ((c >> 8) & 0xff) * pct / 100, b = ((c >> 16) & 0xff) * pct / 100;
    return (c & 0xff000000u) | (b << 16) | (g << 8) | r;
}

static uint32_t lighten(uint32_t c) {   /* the category colour on the night body: halfway to warm white */
    uint32_t r = ((c & 0xff) + 236) / 2, g = (((c >> 8) & 0xff) + 228) / 2, b = (((c >> 16) & 0xff) + 214) / 2;
    return (c & 0xff000000u) | (b << 16) | (g << 8) | r;
}

static void lp_panel(float x, float y, float w, float h, uint32_t accent, int a) {
    int r = 3;
    x = floorf(x); y = floorf(y); w = floorf(w); h = floorf(h);
    d2_rect(x + r, y + h, w - 2 * r, 2, ca(BN_SHADOW, a));                   /* soft drop shadow */
    d2_rect(x + r, y - 1, w - 2 * r, h + 2, ca(BN_RIM, a));                   /* 1 px rim */
    d2_rect(x - 1, y + r, w + 2, h - 2 * r, ca(BN_RIM, a));
    d2_rect(x + 1, y, w - 2, h, ca(BN_RIM, a));
    d2_rect(x + r, y, w - 2 * r, h, ca(BN_BODY, a));                         /* body with 3 px corners */
    d2_rect(x, y + r, w, h - 2 * r, ca(BN_BODY, a));
    d2_rect(x + 1, y + 1, w - 2, h - 2, ca(BN_BODY, a));
    d2_rect(x, y + r, 2, h - 2 * r, ca(accent, a));                           /* 2 px accent bar, left */
    d2_rect(x + 1, y + 1, 1, h - 2, ca(accent, a));
}

/* Split s into at most two lines of max_ch characters at spaces ("..." when it still does not fit). */
static void wrap2(const char *s, int max_ch, char *l1, char *l2, int n) {
    int len = (int)strlen(s), cut = len;
    l2[0] = 0;
    if (len <= max_ch) { snprintf(l1, (size_t)n, "%s", s); return; }
    for (cut = max_ch; cut > max_ch / 2 && s[cut] != ' '; cut--) {}
    if (s[cut] != ' ') cut = max_ch;
    snprintf(l1, (size_t)n, "%.*s", cut, s);
    s += cut + (s[cut] == ' ');
    if ((int)strlen(s) <= max_ch) snprintf(l2, (size_t)n, "%s", s);
    else snprintf(l2, (size_t)n, "%.*s..", max_ch - 2, s);
}

/* This frame's banner (or toast): everything the drawing needs, computed once by layout(). */
typedef struct {
    const Landmark *l;
    int a, tier, home, toast;
    float x, y, w, h;
    char shortn[24], name[64], b1[64], b2[64], line[96];
} Lay;

/* Lay out the visible popup; 0 when nothing shows this frame (hidden, none current, faded out). */
static int layout(int hidden, Lay *o) {
    const LpState *st = landmark_popup_state();
    const LpCand *c;
    const Landmark *l;
    int k = lp_visible(st, g_app.now, hidden);
    float t, avail = SCR_W - BN_LEFT - BN_RIGHT_CLEAR, slide;
    const char *blurb;
    if (k < 0) return 0;
    c = &st->c[k];
    if (c->id < 0 || c->id >= g_app.nlm) return 0;
    memset(o, 0, sizeof(*o));
    o->l = l = &g_app.lm[c->id];
    o->tier = c->tier;
    o->home = is_home(l);
    t = (float)(g_app.now - st->cur_start);
    slide = t < BN_SLIDE_S ? 1.0f - t / BN_SLIDE_S : 0.0f;
    slide = slide * slide;                /* ease-out */
    o->a = (int)(255.0f * fminf(1.0f, (float)(st->cur_until - g_app.now) / BN_FADE_S));
    if (o->a <= 0) return 0;
    if (o->home) snprintf(o->shortn, sizeof(o->shortn), "Home");
    else snprintf(o->shortn, sizeof(o->shortn), "%s", l->shortname[0] ? l->shortname : l->name);
    blurb = l->blurb[0] ? l->blurb : o->home ? (l->note[0] ? l->note : "Welcome home") : l->note;

    if (o->tier == 3 && !o->home) {       /* small one-line toast: icon, short name, the blurb if it fits */
        int max_ch;
        o->toast = 1;
        o->w = (float)d2_text_width(o->shortn, 1) + 2 * BN_PAD + 19;
        max_ch = (int)((avail - o->w - 8) / 8);
        if (blurb[0] && max_ch > 8) {
            ui_fit(o->line, sizeof(o->line), blurb, max_ch * 8);
            o->w += 8 + d2_text_width(o->line, 1);
        }
        o->h = 16;
    } else {                              /* banner: [icon] SHORT (bold)  Full name / blurb over two lines */
        float inner = avail - 2 * BN_PAD - 2 * BN_ICON_R - 8;
        int max_ch = (int)(inner / 8), sw = d2_text_width(o->shortn, 1) + 1;
        if (l->name[0] && (o->home || strcmp(o->shortn, l->name) != 0)) ui_fit(o->name, sizeof(o->name), l->name, (int)inner - sw - 10);
        if (blurb[0]) wrap2(blurb, max_ch, o->b1, o->b2, sizeof(o->b1));
        o->w = (float)sw + (o->name[0] ? 10 + d2_text_width(o->name, 1) : 0);
        if (d2_text_width(o->b1, 1) > o->w) o->w = (float)d2_text_width(o->b1, 1);
        if (d2_text_width(o->b2, 1) > o->w) o->w = (float)d2_text_width(o->b2, 1);
        o->w += 2 * BN_PAD + 2 * BN_ICON_R + 8;
        if (o->w < 150) o->w = 150;
        o->h = 8 + 10 + (o->b1[0] ? 11 : 0) + (o->b2[0] ? 10 : 0) + 4;
    }
    o->x = BN_LEFT + floorf((avail - o->w) * 0.5f);
    o->y = BN_TOP - slide * (o->h + BN_TOP);
    return 1;
}

void landmark_popup_frame(int hidden) {
    Lay L;
    if (layout(hidden, &L)) {
        float r[4] = {L.x - 2, L.y - 2, L.x + L.w + 2, L.y + L.h + 3};
        landmark_popup_obstruct(r);
    } else landmark_popup_obstruct(NULL);
}

void landmark_popup_draw(int hidden) {
    Lay L;
    const Landmark *l;
    float x, y, w, h;
    int a;
    if (!layout(hidden, &L)) return;
    l = L.l; x = L.x; y = L.y; w = L.w; h = L.h; a = L.a;
    lp_panel(x, y, w, h, l->color, a);
    if (L.toast) {
        ui_icon(x + BN_PAD + 6, y + h * 0.5f, l->icon, l->color, 0, 5);
        d2_text(x + BN_PAD + 15, y + 4, L.shortn, ca(BN_TITLE, a), 1);
        d2_text(x + BN_PAD + 16, y + 4, L.shortn, ca(BN_TITLE, a), 1);   /* bold */
        if (L.line[0]) d2_text(x + BN_PAD + 24 + d2_text_width(L.shortn, 1), y + 4, L.line, ca(BN_NAME, a), 1);
        return;
    }
    {
        float tx = x + BN_PAD + 2 * BN_ICON_R + 8;
        int sw = d2_text_width(L.shortn, 1) + 1;
        /* bold: the short name drawn twice, 1 px apart; major ones in their (darkened) category colour */
        uint32_t tc = ca(L.tier == 1 || L.home ? ui_night_mix(darken(l->color, 72), lighten(l->color)) : BN_TITLE, a);
        ui_icon(x + BN_PAD + BN_ICON_R + 1, y + 6 + BN_ICON_R, l->icon, l->color, 0, BN_ICON_R);
        d2_text(tx, y + 7, L.shortn, tc, 1);
        d2_text(tx + 1, y + 7, L.shortn, tc, 1);
        if (L.name[0]) d2_text(tx + sw + 10, y + 7, L.name, ca(BN_NAME, a), 1);
        if (L.b1[0]) d2_text(tx, y + 19, L.b1, ca(BN_BLURB, a), 1);
        if (L.b2[0]) d2_text(tx, y + 29, L.b2, ca(BN_BLURB, a), 1);
    }
}
