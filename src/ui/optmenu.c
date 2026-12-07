/* Sectioned options menu (ui.h): rows, navigation and the scrolling viewport. Drawing is opt_draw in
 * ui.c. No allocation; everything lives in the caller's OptMenu. */
#include "ui.h"
#include "../audio/audio_out.h"
#include <stdio.h>
#include <string.h>

#define OPT_CHROME_H (18 + 4 + 16)   /* title row + padding + footer hint */
#define OPT_VIEW_MAX_H (OPT_PANEL_MAX_H - OPT_CHROME_H)

void opt_clear(OptMenu *m) { m->n = 0; m->overflow = 0; }
static OptRow *opt_add(OptMenu *m, int kind, int id, const char *label) {
    OptRow *r;
    if (m->n >= OPT_MAX) { m->overflow++; return NULL; }
    r = &m->rows[m->n++];
    memset(r, 0, sizeof(*r));
    r->kind = kind;
    r->id = id;
    snprintf(r->label, sizeof(r->label), "%s", label);
    return r;
}
void opt_header(OptMenu *m, const char *label) { opt_add(m, OPT_HEADER, -1, label); }
void opt_action(OptMenu *m, int id, const char *label) { opt_add(m, OPT_ACTION, id, label); }
void opt_value(OptMenu *m, int id, const char *label, const char *value, const char *note) {
    OptRow *r = opt_add(m, OPT_VALUE, id, label);
    if (!r) return;
    snprintf(r->value, sizeof(r->value), "%s", value ? value : "");
    snprintf(r->note, sizeof(r->note), "%s", note ? note : "");
}

int opt_row_h(const OptRow *r) {
    return r->kind != OPT_HEADER ? OPT_ROW_H : r->label[0] ? OPT_HEAD_H : OPT_RULE_H;
}

/* One past the last row that fits entirely when the viewport starts at row `first`. */
static int view_end(const OptMenu *m, int first) {
    int i = first, used = 0;
    while (i < m->n && used + opt_row_h(&m->rows[i]) <= OPT_VIEW_MAX_H) used += opt_row_h(&m->rows[i++]);
    return i;
}

/* The viewport start that shows the selection, derived from the stored start (so it only moves when the
 * selection leaves the view): no blank space below the last row, and a section header just above the
 * selection is pulled in with it. */
static int view_first(const OptMenu *m) {
    int f = m->first, sel = m->sel, i, total = 0;
    for (i = 0; i < m->n; i++) total += opt_row_h(&m->rows[i]);
    if (total <= OPT_VIEW_MAX_H) return 0;
    if (sel < 0) sel = 0;
    if (sel >= m->n) sel = m->n - 1;
    if (f < 0) f = 0;
    if (f > sel) f = sel;
    while (view_end(m, f) <= sel) f++;
    while (f > 0 && m->rows[f - 1].kind == OPT_HEADER && view_end(m, f - 1) > sel) f--;
    while (f > 0 && view_end(m, f - 1) == m->n) f--;
    return f;
}

void opt_layout(const OptMenu *m, OptLayout *L) {
    int i, content = 0;
    for (i = 0; i < m->n; i++) content += opt_row_h(&m->rows[i]);
    L->first = view_first(m);
    L->end = view_end(m, L->first);
    L->scroll = content > OPT_VIEW_MAX_H;
    L->rows_h = L->scroll ? OPT_VIEW_MAX_H : content;
    L->w = 392;
    L->h = OPT_CHROME_H + L->rows_h;
    L->x = (SCR_W - L->w) / 2;
    L->y = 14 + (SCR_H - 14 - L->h) / 2;
    L->rows_y = L->y + 18 + 3;
}

static int opt_step(const OptMenu *m, int from, int dir) {
    int i, s = from;
    for (i = 0; i < m->n; i++) {
        s = (s + dir + m->n) % m->n;
        if (m->rows[s].kind != OPT_HEADER) return s;
    }
    return from;
}
void opt_open(OptMenu *m) {
    m->open = 1;
    if (m->sel < 0 || m->sel >= m->n || m->rows[m->sel].kind == OPT_HEADER) m->sel = opt_step(m, -1 + m->n, 1);
    m->first = 0;
    m->first = view_first(m);
    if (m->overflow) plat_log("menu '%s': %d rows past OPT_MAX (%d) dropped", m->title ? m->title : "?", m->overflow, OPT_MAX);
}
int opt_update(OptMenu *m, const Input *in, int *dir) {
    int old = m->sel;
    const OptRow *r;
    *dir = 0;
    if (!m->open || m->n == 0) return -1;
    if (in->pressed & BTN_UP) m->sel = opt_step(m, m->sel, -1);
    if (in->pressed & BTN_DOWN) m->sel = opt_step(m, m->sel, 1);
    if (m->sel != old) snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
    m->first = view_first(m);
    r = &m->rows[m->sel];
    if (r->kind == OPT_VALUE && (in->pressed & (BTN_LEFT | BTN_RIGHT | BTN_CROSS))) {
        *dir = (in->pressed & BTN_LEFT) ? -1 : 1;
        snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f);
        return r->id;
    }
    if (r->kind == OPT_ACTION && (in->pressed & BTN_CROSS)) {
        snd_play(SFX_UI_CONFIRM, 1.0f, 0.0f, 0.0f);
        return r->id;
    }
    if (in->pressed & (BTN_CIRCLE | BTN_START)) {
        snd_play(SFX_UI_BACK, 1.0f, 0.0f, 0.0f);
        m->open = 0;
        return -2;
    }
    return -1;
}
