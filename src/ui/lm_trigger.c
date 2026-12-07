/* Landmark popup trigger rules (see landmark_popup.h) and the campus glue that feeds them from g_app.lm.
 * No drawing here (that is landmark_popup.c), so the unit tests link it without the renderer. */
#include "landmark_popup.h"
#include "../app.h"
#include <math.h>
#include <string.h>

#define HOME_RADIUS 40.0f      /* home landmarks without a radius */
#define ZONE_REACH 4000.0f     /* landmarks farther than this from the zone origin are not candidates */

void lp_init(LpState *s) {
    memset(s, 0, sizeof(*s));
    s->cur = s->queued = -1;
}

int lp_add(LpState *s, float x, float z, float r, int tier, int id) {
    LpCand *c;
    if (s->n >= LP_MAX || !(r > 0)) return -1;
    c = &s->c[s->n];
    c->x = x; c->z = z; c->r = r;
    c->tier = tier < 1 ? 1 : tier > 3 ? 3 : tier;
    c->id = id;
    c->last = -1;
    c->left = c->far = 0;
    return s->n++;
}

static int allowed(const LpCand *c, int mode) {
    return mode == LP_ALL || (mode == LP_MAJOR && c->tier == 1);
}

static int armed(const LpCand *c, double now) {
    return c->last < 0 || (c->left && (now - c->last >= LP_COOLDOWN_S || c->far));
}

/* 1 if candidate a (at normalised distance ka) beats b (kb) */
static int better(const LpCand *a, float ka, const LpCand *b, float kb) {
    return a->tier != b->tier ? a->tier < b->tier : ka < kb;
}

static float dist(const LpCand *c, float px, float pz) {
    float dx = c->x - px, dz = c->z - pz;
    return sqrtf(dx * dx + dz * dz);
}

/* Queue candidate `best` (normalised distance kb) unless the one already waiting is better. */
static void offer(LpState *s, int best, float kb, float px, float pz) {
    if (best < 0 || best == s->queued) return;
    if (s->queued >= 0) {
        LpCand *q = &s->c[s->queued];
        if (!better(&s->c[best], kb, q, dist(q, px, pz) / q->r)) return;
    }
    s->queued = best;
}

int lp_update(LpState *s, float px, float pz, double now, int mode, int suppressed, float dur) {
    int i, best = -1;
    float kbest = 0;
    if (mode == LP_OFF) { s->cur = s->queued = -1; return -1; }
    for (i = 0; i < s->n; i++) {
        LpCand *c = &s->c[i];
        float d = dist(c, px, pz);
        if (c->last >= 0) {   /* hysteresis: leaving means clearly outside, not jitter on the edge */
            if (d > c->r * 1.25f + 5.0f) c->left = 1;
            if (d > c->r + LP_FAR_M) c->far = 1;
        }
        if (suppressed || i == s->cur || d > c->r || !allowed(c, mode) || !armed(c, now)) continue;
        if (best < 0 || better(c, d / c->r, &s->c[best], kbest)) { best = i; kbest = d / c->r; }
    }
    if (s->cur >= 0 && now >= s->cur_until) { s->cur = -1; s->next_ok = now + LP_GAP_S; }
    if (s->cur >= 0 && !allowed(&s->c[s->cur], mode)) s->cur = -1;   /* mode changed to Major only */
    if (suppressed) return -1;
    if (s->queued >= 0) {   /* the waiting one stays valid only while you are (nearly) inside it */
        LpCand *q = &s->c[s->queued];
        if (dist(q, px, pz) > q->r * 1.25f || !allowed(q, mode) || !armed(q, now)) s->queued = -1;
    }
    if (s->cur < 0) {
        int pick = best;
        if (now < s->next_ok) {   /* in the gap: remember the best for when it ends */
            offer(s, best, kbest, px, pz);
            return -1;
        }
        if (s->queued >= 0) {
            LpCand *q = &s->c[s->queued];
            if (pick < 0 || !better(&s->c[pick], kbest, q, dist(q, px, pz) / q->r)) pick = s->queued;
            s->queued = -1;
        }
        if (pick < 0) return -1;
        {
            LpCand *c = &s->c[pick];
            float t = c->tier == 3 && dur > LP_DUR_FAST_S ? LP_DUR_FAST_S : dur;
            s->cur = pick;
            s->cur_start = now;
            s->cur_until = now + t;
            c->last = now;
            c->left = c->far = 0;
            if (s->queued == pick) s->queued = -1;
        }
        return pick;
    }
    offer(s, best, kbest, px, pz);   /* something is showing: keep at most one waiting */
    return -1;
}

int lp_current(const LpState *s, double now) {
    return s->cur >= 0 && now < s->cur_until ? s->cur : -1;
}

int lp_mode_from_name(const char *s) {
    if (s && !strcmp(s, "off")) return LP_OFF;
    if (s && (!strcmp(s, "major") || !strcmp(s, "major_only"))) return LP_MAJOR;
    return LP_ALL;
}
const char *lp_mode_value(int m) { return m == LP_OFF ? "off" : m == LP_MAJOR ? "major" : "all"; }
const char *lp_mode_label(int m) { return m == LP_OFF ? "Off" : m == LP_MAJOR ? "Major only" : "All"; }

/* ---- campus glue ---- */
static struct {
    LpState st;
    int zi;
    int nlm;                              /* g_app.nlm the candidates were built from */
    float lx[MAX_LANDMARKS], lz[MAX_LANDMARKS];   /* every landmark in the zone's metres (for 3D labels) */
    float speed;
} P = {.zi = -1};

static int is_home(const Landmark *l) { return l->icon == ICON_HOME || !strcmp(l->category, "home"); }

const LpState *landmark_popup_state(void) { return &P.st; }

static struct { int ok; float r[4]; } OB;   /* this frame's banner rectangle */

int lp_visible(const LpState *s, double now, int hidden) { return hidden ? -1 : lp_current(s, now); }

void landmark_popup_obstruct(const float *r) {
    OB.ok = r != NULL;
    if (r) memcpy(OB.r, r, sizeof(OB.r));
}

int landmark_popup_covers(float x0, float y0, float x1, float y1) {
    return OB.ok && x0 < OB.r[2] && x1 > OB.r[0] && y0 < OB.r[3] && y1 > OB.r[1];
}

int landmark_popup_rect(float r[4]) {
    if (!OB.ok) return 0;
    memcpy(r, OB.r, sizeof(OB.r));
    return 1;
}

void landmark_popup_zone(int zi) {
    int i;
    lp_init(&P.st);
    OB.ok = 0;                            /* the old campus's banner is gone */
    P.zi = zi;
    P.nlm = g_app.nlm;
    if (zi < 0 || zi >= g_app.nzones) { P.zi = -1; return; }
    for (i = 0; i < g_app.nlm; i++) {
        const Landmark *l = &g_app.lm[i];
        float x, z, r = l->radius;
        int tier = l->tier;
        geo_zone_fwd(&g_app.zones[zi].geo, l->lat, l->lon, &x, &z);
        P.lx[i] = x; P.lz[i] = z;
        if (l->zid && l->zid != zi + 1) continue;   /* another campus's curated set */
        if (fabsf(x) > ZONE_REACH || fabsf(z) > ZONE_REACH) continue;
        if (is_home(l)) { if (r <= 0) r = HOME_RADIUS; tier = 1; }
        else if (tier <= 0 || r <= 0) continue;
        lp_add(&P.st, x, z, r, tier, i);
    }
}

void landmark_popup_update(float px, float pz, float speed, int suppressed) {
    float dur;
    if (P.zi < 0) return;
    if (P.nlm != g_app.nlm) {             /* a pin was dropped / the list was reloaded: rebuild */
        int zi = P.zi;
        landmark_popup_zone(zi);
    }
    P.speed = speed;
    dur = speed > LP_FAST_MS ? LP_DUR_FAST_S : LP_DUR_S;
    {
        int k = lp_update(&P.st, px, pz, g_app.now, g_app.cfg.lm_popups, suppressed, dur);
        if (k >= 0) plat_log("landmark popup: %s", g_app.lm[P.st.c[k].id].name);
    }
}

int landmark_label_visible(int i, float d) {
    const Landmark *l;
    if (i < 0 || i >= g_app.nlm) return 0;
    l = &g_app.lm[i];
    if (!l->show3d) return 0;
    if (l->zid && l->zid != P.zi + 1) return 0;   /* another campus's curated set */
    if (is_home(l)) return d <= 1500;
    switch (l->tier) {
    case 1: return d <= 700;
    case 2: return d <= 160;
    case 3: return d <= 50;
    default: return d <= 1500;            /* untiered (your own pins): as before */
    }
}

/* Zone-metre position of landmark i, cached at zone entry (0 when unknown). */
int landmark_zone_xz(int i, float *x, float *z) {
    if (P.zi < 0 || i < 0 || i >= P.nlm || i >= MAX_LANDMARKS) return 0;
    *x = P.lx[i]; *z = P.lz[i];
    return 1;
}


/* ---- 3D label decluttering ---- */
static float lbl_key(const LblCand *c) {
    return (float)c->rank * 1e6f + c->d * (c->was ? LBL_KEEP : 1.0f);
}

/* index+1 of the first rectangle the box overlaps, 0 for none */
static int lbl_hits(float x0, float y0, float x1, float y1, const float (*r)[4], int n) {
    int k;
    for (k = 0; k < n; k++)
        if (x0 < r[k][2] && x1 > r[k][0] && y0 < r[k][3] && y1 > r[k][1]) return k + 1;
    return 0;
}

static int lbl_fits(const LblCand *l, float off, float g, const float (*avoid)[4], int na,
                    const float (*placed)[4], int np, float min_y) {
    float x0 = l->sx - l->hw + g, x1 = l->sx + l->hw - g;
    float y0 = l->sy + LBL_UP + off + g, y1 = l->sy + LBL_DOWN + off - g;
    return y0 >= min_y && !lbl_hits(x0, y0, x1, y1, avoid, na) && !lbl_hits(x0, y0, x1, y1, placed, np);
}

void lbl_declutter(LblCand *c, int n, const float (*avoid)[4], int n_avoid, float min_y) {
    float placed[LBL_MAX][4];
    int i, j, np = 0;
    if (n > LBL_MAX) n = LBL_MAX;
    for (i = 1; i < n; i++) {             /* insertion sort by key (n is small) */
        LblCand t = c[i];
        float kt = lbl_key(&t);
        for (j = i; j > 0 && lbl_key(&c[j - 1]) > kt; j--) c[j] = c[j - 1];
        c[j] = t;
    }
    for (i = 0; i < n; i++) {
        LblCand *l = &c[i];
        const float (*pl)[4] = (const float (*)[4])placed;
        int t, order[3] = {1, 2, 3};
        if (l->was == 2) { order[0] = 2; order[1] = 1; }         /* keep a stacked label where it was */
        else if (l->was == 3) { order[0] = 3; order[2] = 1; }
        l->show = 0; l->off = 0;
        for (t = 0; t < 3 && !l->show; t++) {
            /* an incumbent tests a box 2 px smaller: a pixel of drift does not knock it out */
            float g = l->was == order[t] ? 2.0f : 0.0f, off = 0;
            int k;
            if (order[t] == 2) {          /* above: just over the highest box in the pin's column */
                off = LBL_STACK;
                for (k = 0; k < np; k++)
                    if (l->sx - l->hw < placed[k][2] && l->sx + l->hw > placed[k][0] && placed[k][1] < l->sy + LBL_DOWN
                        && placed[k][3] > l->sy + LBL_UP + LBL_STACK_MAX) {
                        float o = placed[k][1] - 1 - LBL_DOWN - l->sy;
                        if (o < off) off = o;
                    }
                if (off < LBL_STACK_MAX) continue;
            } else if (order[t] == 3) {   /* below (labels near the horizon have no room above) */
                off = -LBL_STACK;
                for (k = 0; k < np; k++)
                    if (l->sx - l->hw < placed[k][2] && l->sx + l->hw > placed[k][0] && placed[k][3] > l->sy + LBL_UP
                        && placed[k][1] < l->sy + LBL_DOWN - LBL_STACK_MAX) {
                        float o = placed[k][3] + 1 - LBL_UP - l->sy;
                        if (o > off) off = o;
                    }
                if (off > -LBL_STACK_MAX) continue;
            }
            if (!lbl_fits(l, off, g, avoid, n_avoid, pl, np, min_y)) continue;
            l->show = order[t]; l->off = off;
            placed[np][0] = l->sx - l->hw; placed[np][1] = l->sy + LBL_UP + off;
            placed[np][2] = l->sx + l->hw; placed[np][3] = l->sy + LBL_DOWN + off;
            np++;
        }
    }
}
