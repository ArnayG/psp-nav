/* Hoops minigame: game flow, camera, drawing and HUD. Physics in hoops.c. See hoopgame.h. */
#include "hoopgame.h"
#include "hoops.h"
#include "avatar.h"
#include "../app.h"
#include "../audio/audio_out.h"
#include "../core/json.h"
#include "../core/mat.h"
#include "../ui/draw2d.h"
#include "../ui/palette.h"
#include "../ui/ui.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HG_MAX 64
#define DEG 0.017453293f
#define RELEASE_H 2.15f        /* release height above the court */
#define COURT_FRONT -2.2f      /* local z of the spot in front of the board (prompt / start) */
#define MIN_D 1.3f             /* shooter distance limits from the rim centre */
#define MAX_D 9.5f
#define CHARGE_S 0.85f         /* meter 0 -> 1 */
#define TIMED_S 60.0f
#define BALL_DT 0.05f          /* longest ball physics sub-step (ball_step splits it further) */
#define MAX_FRAME_DT 0.25f     /* longer frames (stalls) are charged as this much play time */
#define SAVE_FILE "user/minigames.json"
#define SAVE_DIR "user"

enum { M_FREE, M_TIMED, M_HORSE, M_COUNT };
enum { P_HOLD, P_CHARGE, P_FLIGHT, P_RETURN, P_CPU_WAIT, P_OVER };
enum { T_YOU_SET, T_CPU_SET, T_YOU_MATCH, T_CPU_MATCH };   /* HORSE turns */
static const char *const MODE_NAME[M_COUNT] = {"SHOOT-AROUND", "60s CHALLENGE", "HORSE vs CPU"};
static const char HORSE[] = "HORSE";

static struct {
    float h[HG_MAX][4];
    int n;
    float lift;
    int active, hoop;
    HoopGeom g;
    float ox, oy, oz, c, s;    /* hoop origin (court surface) and yaw cos/sin */
    float sx, sz, aim;         /* shooter (local), aim offset (degrees) */
    float cpu_x, cpu_z;        /* CPU / shot spot in HORSE */
    int phase, mode;
    float power, pdir;
    Ball ball;
    float rot[9];              /* ball orientation */
    float t_flight, t_floor, t_return, t_wait;
    int shooter_cpu;           /* who took the shot in flight */
    float shot_d;              /* release distance (points) */
    int made_counted, resolved;
    /* scores */
    int makes, shots, streak, score, best_session;
    float time_left;
    int timer_on;
    int letters[2], turn;
    /* saved */
    int best_streak, best_timed, horse_w, horse_l;
    /* feedback */
    char pop[24];
    float pop_t, pop_p[3];
    uint32_t pop_c;
    char note[72];
    float note_t;
    float eye[3], at[3];
    int cam_init;
    uint32_t rng;
} G;

/* ---- frames ---- */
static void to_world(float lx, float ly, float lz, float w[3]) {
    w[0] = G.ox + lx * G.c - lz * G.s;
    w[1] = G.oy + ly;
    w[2] = G.oz + lx * G.s + lz * G.c;
}
static void to_local(float wx, float wz, float *lx, float *lz) {
    float dx = wx - G.ox, dz = wz - G.oz;
    *lx = dx * G.c + dz * G.s;
    *lz = -dx * G.s + dz * G.c;
}
static float hoop_yaw(void) { return G.h[G.hoop][3]; }
static float frand(void) { G.rng = G.rng * 1664525u + 1013904223u; return (G.rng >> 8) * (1.0f / 16777216.0f); }
static float gauss(void) { return (frand() + frand() + frand() + frand() - 2.0f) * 1.7320508f; }

/* ---- saved best scores (data/user/minigames.json) ---- */
#define HG_COUNT_MAX 1000000000   /* saved counters: exact integers 0..1e9, anything else reads as 0 */
#define HG_COORD_MAX 1.0e6        /* hoop x / z, metres from the zone origin */
#define HG_ELEV_MAX 1.0e4         /* hoop court elevation, metres */

static int sat_inc(int v) { return v < HG_COUNT_MAX ? v + 1 : HG_COUNT_MAX; }

static int counter(const JNode *o, const char *key) {
    const JNode *n = json_get(o, key);
    double v;
    if (!n || n->type != J_NUM) return 0;
    v = n->num;
    if (!(v >= 0 && v <= HG_COUNT_MAX) || v != floor(v)) return 0;   /* also rejects NaN */
    return (int)v;
}

static void load_best(void) {
    size_t sz;
    char *text = plat_load_file(app_path(SAVE_FILE), &sz);
    JDoc d;
    JNode *o;
    G.best_streak = G.best_timed = G.horse_w = G.horse_l = 0;
    if (!text) return;
    if (json_parse(&d, text) == 0) {
        o = json_get(d.root, "hoops");
        if (o && o->type == J_OBJ) {
            G.best_streak = counter(o, "best_streak");
            G.best_timed = counter(o, "best_timed");
            G.horse_w = counter(o, "horse_wins");
            G.horse_l = counter(o, "horse_losses");
        }
        json_free(&d);
    }
    plat_free_aligned(text);
}

/* plat_write_file replaces the file atomically (sibling temp file + rename), so a failed or short
 * write leaves the previous record in place. */
static void save_best(void) {
    char b[256];
    int len = snprintf(b, sizeof(b),
                       "{ \"format\": 1, \"hoops\": { \"best_streak\": %d, \"best_timed\": %d, "
                       "\"horse_wins\": %d, \"horse_losses\": %d } }\n",
                       G.best_streak, G.best_timed, G.horse_w, G.horse_l);
    plat_mkdir(app_path(SAVE_DIR));
    if (len <= 0 || len >= (int)sizeof(b) || plat_write_file(app_path(SAVE_FILE), b, (size_t)len) != 0)
        plat_log("hoops: could not save %s", SAVE_FILE);
}

/* One zone.json hoop row: [x, court_y, z, yaw], all finite numbers in range. */
static int hoop_row(const JNode *it, float out[4]) {
    const JNode *e;
    double v[4];
    int k = 0;
    if (!it || it->type != J_ARR || it->n != 4) return 0;
    for (e = it->child; e && k < 4; e = e->next, k++) {
        if (e->type != J_NUM || !isfinite(e->num)) return 0;
        v[k] = e->num;
    }
    if (k != 4 || !(fabs(v[0]) <= HG_COORD_MAX && fabs(v[2]) <= HG_COORD_MAX && fabs(v[1]) <= HG_ELEV_MAX)) return 0;
    if (!(fabs(v[3]) <= 3600.0)) return 0;
    v[3] = fmod(v[3], 360.0);
    for (k = 0; k < 4; k++) out[k] = (float)v[k];
    return 1;
}

/* ---- zone hoops ---- */
int hg_begin(const char *zone_json, float paint_lift) {
    size_t sz;
    char *text;
    JDoc d;
    JNode *a, *it;
    int bad = 0;
    hg_end();
    G.n = 0;
    G.lift = paint_lift;
    G.rng = 12345u;
    text = plat_load_file(zone_json, &sz);
    if (!text) return 0;
    if (json_parse(&d, text) == 0) {
        a = json_get(d.root, "hoops");
        for (it = a && a->type == J_ARR ? a->child : NULL; it && G.n < HG_MAX; it = it->next) {
            if (hoop_row(it, G.h[G.n])) G.n++;
            else bad++;
        }
        json_free(&d);
    }
    plat_free_aligned(text);
    load_best();
    if (bad) plat_log("hoops: skipped %d invalid hoop rows", bad);
    if (G.n) plat_log("hoops: %d hoops in this zone", G.n);
    return G.n;
}

void hg_end(void) { G.active = 0; G.n = 0; }
int hg_count(void) { return G.n; }
int hg_active(void) { return G.active; }

int hg_near(float x, float y, float z) {
    int i, best = -1;
    float bd = HG_REACH * HG_REACH;
    for (i = 0; i < G.n; i++) {
        if (fabsf(y - G.h[i][1]) > HG_FLOOR_TOL) continue;   /* on a roof / walkway above, or below the court */
        float c = cosf(G.h[i][3] * DEG), s = sinf(G.h[i][3] * DEG);
        float cx = G.h[i][0] - COURT_FRONT * s, cz = G.h[i][2] + COURT_FRONT * c;   /* local (0, COURT_FRONT) */
        float d = (x - cx) * (x - cx) + (z - cz) * (z - cz);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

static void set_hoop(int i) {
    G.hoop = i;
    G.ox = G.h[i][0]; G.oy = G.h[i][1]; G.oz = G.h[i][2];
    G.c = cosf(G.h[i][3] * DEG); G.s = sinf(G.h[i][3] * DEG);
    hoops_geom(&G.g, G.lift);
}

/* Keep a shooter spot in the legal region: MIN_D..MAX_D from the rim centre AND at least FRONT_GAP in
 * front of it (local z <= rim z - FRONT_GAP). Projects onto that intersection: the radial projection
 * when it lands in front, else the nearest point on the front line inside the radial band. Every
 * legal spot keeps the release point >= MIN_D - 0.25 m out, which the ballistic solver can reach. */
#define FRONT_GAP 0.6f
static void clamp_spot(float *x, float *z) {
    float dx = *x - G.g.rim[0], dz = *z - G.g.rim[2], d = sqrtf(dx * dx + dz * dz);
    if (!(d >= 1e-3f)) { dx = 0; dz = -1; d = 1; }        /* on the rim centre (or NaN): straight out */
    if (d < MIN_D) { dx = dx / d * MIN_D; dz = dz / d * MIN_D; }
    else if (d > MAX_D) { dx = dx / d * MAX_D; dz = dz / d * MAX_D; }
    if (dz > -FRONT_GAP) {                                 /* behind the front line: slide along it */
        float lo = sqrtf(MIN_D * MIN_D - FRONT_GAP * FRONT_GAP), hi = sqrtf(MAX_D * MAX_D - FRONT_GAP * FRONT_GAP);
        float ax = fabsf(*x - G.g.rim[0]);                 /* keep the side the player was on */
        float sx = *x - G.g.rim[0] < 0 ? -1.0f : 1.0f;
        dx = sx * (ax < lo ? lo : ax > hi ? hi : ax);
        dz = -FRONT_GAP;
    }
    *x = G.g.rim[0] + dx;
    *z = G.g.rim[2] + dz;
}

static void popup(const char *s, uint32_t c) {
    snprintf(G.pop, sizeof(G.pop), "%s", s);
    G.pop_t = 1.3f;
    G.pop_c = c;
    to_world(G.g.rim[0], G.g.rim[1] + 0.5f, G.g.rim[2], G.pop_p);
}
static void notify(const char *s) { snprintf(G.note, sizeof(G.note), "%s", s); G.note_t = 2.2f; }

static void hold_ball(void) {
    G.phase = G.mode == M_HORSE && (G.turn == T_CPU_SET || G.turn == T_CPU_MATCH) ? P_CPU_WAIT : P_HOLD;
    G.t_wait = 0;
    G.power = 0;
}

static void new_mode(int m) {
    G.mode = m;
    G.makes = G.shots = G.streak = G.score = 0;
    G.best_session = 0;
    G.time_left = TIMED_S;
    G.timer_on = 0;
    G.letters[0] = G.letters[1] = 0;
    G.turn = T_YOU_SET;
    G.aim = 0;
    hold_ball();
    if (m == M_FREE) notify("Shoot-around: hold " GLYPH_CROSS ", release in the green");
    if (m == M_TIMED) notify("60 s: 2 pts inside 6 m, 3 beyond");
    if (m == M_HORSE) notify("HORSE: the CPU must match your makes");
}

void hg_start(int i, float x, float z) {
    float lx, lz;
    if (i < 0 || i >= G.n) return;
    set_hoop(i);
    to_local(x, z, &lx, &lz);
    if (!(hoops_dist(&G.g, lx, lz) <= 6.5f) || lz > G.g.rim[2] - FRONT_GAP) { lx = 0; lz = COURT_FRONT - 1.6f; }
    clamp_spot(&lx, &lz);
    G.sx = lx; G.sz = lz;
    G.active = 1;
    G.cam_init = 0;
    G.pop_t = 0;
    memset(G.rot, 0, sizeof(G.rot));
    G.rot[0] = G.rot[4] = G.rot[8] = 1;
    new_mode(M_FREE);
    plat_log("hoops: start at hoop %d", i);
}

/* ---- shooting ---- */
static void release_point(float x, float z, float p[3]) {
    float dx = G.g.rim[0] - x, dz = G.g.rim[2] - z, d = sqrtf(dx * dx + dz * dz);
    p[0] = x + dx / d * 0.25f;
    p[1] = RELEASE_H;
    p[2] = z + dz / d * 0.25f;
}

static void shoot(float x, float z, float scale, float aim, int cpu) {
    float p[3], v[3], yaw, el, sp;
    release_point(x, z, p);
    el = hoops_shot_elev(&G.g, p);
    sp = hoops_ideal_speed(&G.g, p, el, &yaw);
    if (!(sp > 0)) { el = HOOPS_MAX_ELEV; sp = hoops_ideal_speed(&G.g, p, el, &yaw); }   /* clamp_spot keeps this unreachable */
    sp *= scale;
    hoops_velocity(sp, el, yaw + aim, v);
    ball_launch(&G.ball, p, v);
    G.phase = P_FLIGHT;
    G.t_flight = G.t_floor = 0;
    G.shooter_cpu = cpu;
    G.shot_d = hoops_dist(&G.g, x, z);
    G.made_counted = G.resolved = 0;
    if (!cpu) G.shots = sat_inc(G.shots);
    if (G.mode == M_TIMED) G.timer_on = 1;
}

static void cpu_spot(void) {
    float a = (frand() * 2 - 1) * 70.0f * DEG, d = 2.0f + frand() * 5.5f;
    G.cpu_x = G.g.rim[0] + sinf(a) * d;
    G.cpu_z = G.g.rim[2] - cosf(a) * d;
    clamp_spot(&G.cpu_x, &G.cpu_z);
}

static void horse_result(int made) {
    char m[48];
    switch (G.turn) {
    case T_YOU_SET:
        if (made) { G.turn = T_CPU_MATCH; G.cpu_x = G.sx; G.cpu_z = G.sz; notify("CPU has to match your shot"); }
        else { G.turn = T_CPU_SET; cpu_spot(); notify("CPU's turn to set a shot"); }
        break;
    case T_CPU_SET:
        if (made) { G.turn = T_YOU_MATCH; G.sx = G.cpu_x; G.sz = G.cpu_z; G.aim = 0; notify("CPU made it - match it from there"); }
        else { G.turn = T_YOU_SET; notify("CPU missed - your shot"); }
        break;
    case T_YOU_MATCH:
        if (!made) {
            G.letters[0]++;
            snprintf(m, sizeof(m), "You get an %c", HORSE[G.letters[0] - 1]);
            notify(m);
        }
        G.turn = T_CPU_SET;
        cpu_spot();
        break;
    case T_CPU_MATCH:
        if (!made) {
            G.letters[1]++;
            snprintf(m, sizeof(m), "CPU gets an %c", HORSE[G.letters[1] - 1]);
            notify(m);
        } else notify("CPU matched it");
        G.turn = T_YOU_SET;
        break;
    }
    if (G.letters[0] >= 5 || G.letters[1] >= 5) {
        if (G.letters[1] >= 5) { G.horse_w = sat_inc(G.horse_w); popup("YOU WIN", COL_OK); }
        else { G.horse_l = sat_inc(G.horse_l); popup("CPU WINS", COL_WARN); }
        save_best();
        G.phase = P_OVER;
        G.t_wait = 0;
    }
}

/* The shot is decided (made at the rim, or a miss once the ball is down). */
static void resolve(int made) {
    char buf[24];
    if (G.resolved) return;
    G.resolved = 1;
    if (G.shooter_cpu) {
        popup(made ? "CPU SCORES" : "CPU MISSES", made ? COL_WARN : COL_TEXT_LIGHT);
    } else if (made) {
        int pts = hoops_points(G.shot_d);
        G.makes = sat_inc(G.makes);
        G.streak = sat_inc(G.streak);
        avatar_emote(AV_EMOTE_CHEER);   /* fist pump on every make */
        if (G.streak > G.best_session) G.best_session = G.streak;
        if (G.mode == M_TIMED) {
            G.score = G.score <= HG_COUNT_MAX - pts ? G.score + pts : HG_COUNT_MAX;
            snprintf(buf, sizeof(buf), G.ball.swish ? "SWISH +%d" : "+%d", pts);
            popup(buf, pts == 3 ? COL_WARN : COL_OK);
        } else if (G.ball.swish) popup("SWISH!", COL_OK);
        else popup(G.streak >= 3 ? "ON FIRE" : "BUCKET", COL_OK);
        if (G.mode == M_FREE && G.streak > G.best_streak) { G.best_streak = G.streak; save_best(); }
    } else {
        G.streak = 0;
        if (!(G.ball.touched & (HB_RIM | HB_BOARD))) avatar_emote(AV_EMOTE_SHRUG);   /* air ball */
        popup(G.ball.touched & HB_RIM ? "RIMMED OUT" : G.ball.touched & HB_BOARD ? "BRICK" : "AIR BALL", COL_TEXT_LIGHT);
    }
    if (G.mode == M_HORSE) horse_result(made);
}

static void step_ball(float dt) {
    int ev = ball_step(&G.ball, &G.g, dt);
    float vol = fminf(1.0f, G.ball.hit / 6.0f);
    if (ev & HB_RIM && G.ball.hit > 0.4f) snd_play(SFX_RIM_CLANK, 0.35f + 0.65f * vol, 0, 0);
    if (ev & (HB_BOARD | HB_POLE) && G.ball.hit > 0.4f) snd_play(SFX_BALL_BOUNCE, 0.4f + 0.6f * vol, 0, 0);
    if (ev & HB_FLOOR) snd_play(SFX_BALL_BOUNCE, 0.25f + 0.75f * vol, 0, 0);
    if (ev & HB_SCORE) snd_play(SFX_SWISH, G.ball.swish ? 1.0f : 0.7f, 0, 0);
    if (ev & HB_SCORE) resolve(1);
    {   /* roll the ball: rotate about the axis perpendicular to its horizontal motion */
        float vx = G.ball.v[0], vz = G.ball.v[2], sp = sqrtf(vx * vx + vz * vz), ang = sp * dt / BALL_R;
        if (sp > 0.05f) {
            float ax = -vz / sp, az = vx / sp, c = cosf(ang), s = sinf(ang), r[9], o[9];
            int i, j, k;
            /* Rodrigues about (ax, 0, az) */
            r[0] = c + ax * ax * (1 - c); r[1] = -az * s;  r[2] = ax * az * (1 - c);
            r[3] = az * s;                r[4] = c;        r[5] = -ax * s;
            r[6] = az * ax * (1 - c);     r[7] = ax * s;   r[8] = c + az * az * (1 - c);
            for (i = 0; i < 3; i++)
                for (j = 0; j < 3; j++) {
                    o[i * 3 + j] = 0;
                    for (k = 0; k < 3; k++) o[i * 3 + j] += r[i * 3 + k] * G.rot[k * 3 + j];
                }
            memcpy(G.rot, o, sizeof(o));
        }
    }
}

static void timed_over(void);
/* Ball in the air (one physics sub-step of h seconds). */
static void flight_step(float h) {
    step_ball(h);
    G.t_flight += h;
    if (G.ball.bounces > 0 || G.t_flight > 4.0f) {
        if (!G.resolved) resolve(0);
        G.t_floor += h;
    }
    if (G.phase == P_FLIGHT && G.resolved && (G.t_floor > (G.mode == M_TIMED ? 0.4f : 0.9f) || ball_resting(&G.ball) || G.t_flight > 6.0f)) {
        G.phase = P_RETURN;
        G.t_return = 0;
    }
    if (G.mode == M_TIMED && G.time_left <= 0 && G.resolved && G.phase != P_OVER) timed_over();
}

/* The ball rolls back to the next shooter (one sub-step). */
static void return_step(float h) {
    float tx, tz, dx, dz, d, want;
    int cpu_next = G.mode == M_HORSE && (G.turn == T_CPU_SET || G.turn == T_CPU_MATCH);
    tx = cpu_next ? G.cpu_x : G.sx;
    tz = cpu_next ? G.cpu_z : G.sz;
    dx = tx - G.ball.p[0]; dz = tz - G.ball.p[2];
    d = sqrtf(dx * dx + dz * dz);
    want = fminf(G.mode == M_TIMED ? 8.0f : 4.5f, 1.0f + d * 1.6f);
    if (G.ball.p[1] < BALL_R + 0.3f && d > 0.01f) {    /* steer it along the court */
        float k = 1.0f - expf(-4.0f * h);
        G.ball.v[0] += (dx / d * want - G.ball.v[0]) * k;
        G.ball.v[2] += (dz / d * want - G.ball.v[2]) * k;
    }
    step_ball(h);
    G.t_return += h;
    if (d < 0.6f || G.t_return > 4.0f) hold_ball();
}

/* The 60 s round is over (and no shot is still in the air). */
static void timed_over(void) {
    G.phase = P_OVER;
    G.t_wait = 0;
    G.timer_on = 0;
    snd_play(SFX_AIRPORT_CHIME, 0.8f, 0, 0);
    if (G.score > G.best_timed) { G.best_timed = G.score; save_best(); popup("NEW BEST", COL_WARN); }
    else popup("TIME", COL_TEXT_LIGHT);
}

static void shooter_pos(float *x, float *z) {
    int cpu = G.mode == M_HORSE && (G.phase == P_CPU_WAIT || (G.phase != P_HOLD && G.phase != P_CHARGE && G.shooter_cpu));
    *x = cpu ? G.cpu_x : G.sx;
    *z = cpu ? G.cpu_z : G.sz;
}

int hg_update(const Input *in, float dt, float feet[3], float *yaw) {
    float yaw_l;
    if (!G.active) return 0;
    /* dt is the active wall time this frame (bounded against long stalls). The round clock, meter
     * and movement use all of it; the ball integrates it in sub-steps of at most BALL_DT. */
    if (!(dt > 0)) dt = 0;
    if (dt > MAX_FRAME_DT) dt = MAX_FRAME_DT;
    if (G.pop_t > 0) G.pop_t -= dt;
    if (G.note_t > 0) G.note_t -= dt;
    if (in->pressed & BTN_CIRCLE) {
        G.active = 0;
        snd_play(SFX_UI_BACK, 1.0f, 0, 0);
        to_world(G.sx, 0, G.sz, feet);
        *yaw = hoop_yaw() + atan2f(G.g.rim[0] - G.sx, -(G.g.rim[2] - G.sz)) / DEG;
        return 1;
    }
    if (in->pressed & BTN_SQUARE) {    /* any time: the ball comes straight back to you */
        snd_play(SFX_UI_CLICK, 1.0f, 0, 0);
        new_mode((G.mode + 1) % M_COUNT);
    }
    if (G.mode == M_TIMED && G.timer_on && G.phase != P_OVER) {
        G.time_left -= dt;
        if (G.time_left <= 0) {
            G.time_left = 0;
            if (G.phase != P_FLIGHT || G.resolved) timed_over();   /* a shot in the air still counts */
        }
    }
    switch (G.phase) {
    case P_HOLD:
        if (in->held & BTN_L) {      /* L + stick: move around the court (camera-relative) */
            float dx = G.g.rim[0] - G.sx, dz = G.g.rim[2] - G.sz, d = sqrtf(dx * dx + dz * dz);
            float fx = dx / d, fz = dz / d, mx = -in->ay, my = in->ax;    /* forward, right */
            if (G.mode == M_HORSE && G.turn == T_YOU_MATCH) {
                if (fabsf(in->ax) + fabsf(in->ay) > 0.5f && G.note_t <= 0) notify("Match the CPU's spot");
            } else if (fabsf(in->ax) > 0.15f || fabsf(in->ay) > 0.15f) {
                G.sx += (fx * mx - fz * my) * 3.0f * dt;
                G.sz += (fz * mx + fx * my) * 3.0f * dt;
                clamp_spot(&G.sx, &G.sz);
                G.aim *= expf(-4.0f * dt);
            }
        } else if (fabsf(in->ax) > 0.15f) {
            G.aim += in->ax * 14.0f * dt;
            if (G.aim > 10) G.aim = 10;
            if (G.aim < -10) G.aim = -10;
        }
        if (in->pressed & BTN_CROSS) { G.phase = P_CHARGE; G.power = 0; G.pdir = 1; }
        break;
    case P_CHARGE:
        G.power += G.pdir * dt / CHARGE_S;
        if (G.power >= 1) { G.power = 2 - G.power; G.pdir = -1; }
        if (G.power <= 0) { G.power = -G.power; G.pdir = 1; }
        if (!(in->held & BTN_CROSS)) shoot(G.sx, G.sz, hoops_power_scale(G.power), G.aim, 0);
        break;
    case P_CPU_WAIT:
        G.t_wait += dt;
        if (G.t_wait > 1.3f) shoot(G.cpu_x, G.cpu_z, HOOPS_SWEET_SCALE + gauss() * 0.011f, gauss() * 0.7f, 1);
        break;
    case P_FLIGHT:
    case P_RETURN: {
        float left = dt;
        while (left > 0 && (G.phase == P_FLIGHT || G.phase == P_RETURN)) {
            float h = left > BALL_DT ? BALL_DT : left;
            left -= h;
            if (G.phase == P_FLIGHT) flight_step(h);
            else return_step(h);
        }
        break;
    }
    case P_OVER:
        G.t_wait += dt;
        if (in->pressed & BTN_CROSS && G.t_wait > 1.0f) { snd_play(SFX_UI_CONFIRM, 1.0f, 0, 0); new_mode(G.mode); }
        break;
    }
    {
        float x, z;
        shooter_pos(&x, &z);
        if (G.mode == M_HORSE && (G.turn == T_CPU_SET || G.turn == T_CPU_MATCH || G.shooter_cpu)) {
            float dx = G.g.rim[0] - G.sx, dz = G.g.rim[2] - G.sz, d = sqrtf(dx * dx + dz * dz);
            x = G.sx; z = G.sz;      /* the player watches from their own spot, a step aside */
            if (fabsf(G.cpu_x - G.sx) + fabsf(G.cpu_z - G.sz) < 1.0f && d > 0.1f) { x -= dz / d * 1.3f; z += dx / d * 1.3f; }
        }
        to_world(x, 0, z, feet);
        yaw_l = atan2f(G.g.rim[0] - x, -(G.g.rim[2] - z)) / DEG;
        *yaw = hoop_yaw() + yaw_l + (G.phase == P_HOLD || G.phase == P_CHARGE ? G.aim : 0);
    }
    return 0;
}

void hg_state(HgState *s) {
    s->active = G.active;
    s->mode = G.mode;
    s->holding = G.phase == P_HOLD || G.phase == P_CHARGE;
    s->in_flight = G.phase == P_FLIGHT;
    s->over = G.phase == P_OVER;
    s->makes = G.makes; s->shots = G.shots; s->streak = G.streak; s->score = G.score;
    s->time_left = G.time_left;
    s->spot[0] = G.sx; s->spot[1] = G.sz;
    s->best_streak = G.best_streak; s->best_timed = G.best_timed;
    s->horse_wins = G.horse_w; s->horse_losses = G.horse_l;
}

int hg_arms_up(void) {
    return G.active && (G.phase == P_HOLD || G.phase == P_CHARGE || (G.phase == P_FLIGHT && G.t_flight < 0.3f && !G.shooter_cpu)) &&
           !(G.mode == M_HORSE && (G.turn == T_CPU_SET || G.turn == T_CPU_MATCH));
}

int hg_camera(float dt, float eye[3], float at[3]) {
    float x, z, dx, dz, d, fx, fz, e[3], a[3], k;
    int i;
    if (!G.active) return 0;
    shooter_pos(&x, &z);
    dx = G.g.rim[0] - x; dz = G.g.rim[2] - z;
    d = sqrtf(dx * dx + dz * dz);
    fx = dx / d; fz = dz / d;
    /* behind and a little right of the shooter, looking past them at the hoop */
    to_world(x - fx * 3.3f - fz * 0.7f, 2.55f, z - fz * 3.3f + fx * 0.7f, e);
    to_world(x + fx * d * 0.6f, G.g.rim[1] - 0.55f, z + fz * d * 0.6f, a);
    if (G.phase == P_FLIGHT || G.phase == P_RETURN) {     /* drift toward the ball a little */
        float b[3];
        to_world(G.ball.p[0], G.ball.p[1], G.ball.p[2], b);
        a[0] += (b[0] - a[0]) * 0.25f; a[1] += (b[1] - a[1]) * 0.2f; a[2] += (b[2] - a[2]) * 0.25f;
    }
    k = G.cam_init && dt > 0 ? 1.0f - expf(-5.0f * dt) : 1.0f;
    G.cam_init = 1;
    for (i = 0; i < 3; i++) {
        G.eye[i] += (e[i] - G.eye[i]) * k;
        G.at[i] += (a[i] - G.at[i]) * k;
    }
    memcpy(eye, G.eye, sizeof(G.eye));
    memcpy(at, G.at, sizeof(G.at));
    return 1;
}

/* ---- the HORSE opponent's actor: its own animation state and outfit, never the player's (avatar.h) ---- */
static AvatarAnim g_cpu_anim;
static AvatarLook g_cpu_look;
static int g_cpu_ready;

void hg_actor_update(float dt) {
    AvatarState st;
    if (!g_cpu_ready) {
        const AvatarLook *you = avatar_look();
        g_cpu_ready = 1;
        avatar_look_randomize(&g_cpu_look, 0x5eedu);
        if (g_cpu_look.v[AVL_TOP_COL] == you->v[AVL_TOP_COL])   /* tell the two apart at a glance */
            g_cpu_look.v[AVL_TOP_COL] = (unsigned char)((g_cpu_look.v[AVL_TOP_COL] + 1) % avatar_look_field_count(AVL_TOP_COL));
        avatar_anim_reset(&g_cpu_anim);
    }
    if (!G.active || G.mode != M_HORSE) { avatar_anim_reset(&g_cpu_anim); return; }
    memset(&st, 0, sizeof(st));
    st.on_ground = 1;
    avatar_anim_input(&g_cpu_anim, &st);
    avatar_anim_update(&g_cpu_anim, dt);
}

/* ---- 3D drawing ---- */
static int nearok(const float planes[6][4], const float p[3], float m) {
    return planes[4][0] * p[0] + planes[4][1] * p[1] + planes[4][2] * p[2] + planes[4][3] > m;
}

#define BS 8                   /* ball slices */
#define BK 6                   /* ball stacks */
static void draw_ball(const float planes[6][4], const float lp[3], int held) {
    static Vertex v[BS * BK * 6 + 8 * 3];
    float c[3], pts[BK + 1][BS][3];
    int i, j, nv = 0;
    to_world(lp[0], lp[1], lp[2], c);
    if (!nearok(planes, c, 0.4f)) return;
    for (i = 0; i <= BK; i++) {
        float t = (float)i / BK * 3.14159265f, y = cosf(t), r = sinf(t);
        for (j = 0; j < BS; j++) {
            float a = (float)j / BS * 6.2831853f, q[3] = {r * cosf(a), y, r * sinf(a)}, w[3];
            int k;
            for (k = 0; k < 3; k++) w[k] = G.rot[k * 3] * q[0] + G.rot[k * 3 + 1] * q[1] + G.rot[k * 3 + 2] * q[2];
            for (k = 0; k < 3; k++) pts[i][j][k] = c[k] + w[k] * BALL_R;
        }
    }
    for (i = 0; i < BK; i++)
        for (j = 0; j < BS; j++) {
            int j2 = (j + 1) % BS, seam = (j % 4 == 0) || i == BK / 2;
            float shade = 0.75f + 0.25f * (1.0f - (float)i / BK);
            uint32_t col = seam ? RGBA(40, 22, 14, 255) : RGBA((int)(226 * shade), (int)(108 * shade), (int)(36 * shade), 255);
            const float *q[6] = {pts[i][j], pts[i + 1][j], pts[i + 1][j2], pts[i][j], pts[i + 1][j2], pts[i][j2]};
            int k;
            for (k = 0; k < 6; k++) { v[nv].abgr = col; v[nv].x = q[k][0]; v[nv].y = q[k][1]; v[nv].z = q[k][2]; nv++; }
        }
    if (!held) {   /* blob shadow on the court */
        float s = 0.13f + 0.03f * fminf(lp[1], 3.0f);
        uint32_t sc = RGBA(20, 20, 20, (int)fmaxf(40.0f, 140.0f - lp[1] * 25.0f));
        float m[3];
        to_world(lp[0], 0.02f, lp[2], m);
        for (j = 0; j < 8; j++) {
            float a0 = j * 0.785398f, a1 = (j + 1) * 0.785398f;
            v[nv].abgr = sc; v[nv].x = m[0]; v[nv].y = m[1]; v[nv].z = m[2]; nv++;
            v[nv].abgr = sc; v[nv].x = m[0] + cosf(a0) * s; v[nv].y = m[1]; v[nv].z = m[2] + sinf(a0) * s; nv++;
            v[nv].abgr = sc; v[nv].x = m[0] + cosf(a1) * s; v[nv].y = m[1]; v[nv].z = m[2] + sinf(a1) * s; nv++;
        }
        r_blend(1);
        r_draw_tris(v + BS * BK * 6, 24, 0);
        r_blend(0);
    }
    r_draw_tris(v, BS * BK * 6, 0);
}

/* A flat strip on the court from local a to b, half width w. */
static int strip(Vertex *v, float ax, float az, float bx, float bz, float w, float y, uint32_t col, const float planes[6][4]) {
    float dx = bx - ax, dz = bz - az, l = sqrtf(dx * dx + dz * dz), nx, nz, p[4][3];
    static const int idx[6] = {0, 1, 2, 0, 2, 3};
    int k;
    if (l < 1e-4f) return 0;
    nx = -dz / l * w; nz = dx / l * w;
    to_world(ax + nx, y, az + nz, p[0]);
    to_world(bx + nx, y, bz + nz, p[1]);
    to_world(bx - nx, y, bz - nz, p[2]);
    to_world(ax - nx, y, az - nz, p[3]);
    for (k = 0; k < 4; k++) if (!nearok(planes, p[k], 0.5f)) return 0;
    for (k = 0; k < 6; k++) { v[k].abgr = col; v[k].x = p[idx[k]][0]; v[k].y = p[idx[k]][1]; v[k].z = p[idx[k]][2]; }
    return 6;
}

void hg_draw(const float eye[3], const float planes[6][4]) {
    static Vertex v[6 * 40];
    int nv = 0, i;
    (void)eye;
    if (!G.active) return;
    if (G.mode == M_TIMED) {     /* dashed 3-point arc */
        for (i = -9; i < 9; i++) {
            float a0 = i * 9.0f * DEG, a1 = (i * 9.0f + 5.5f) * DEG;
            nv += strip(v + nv, G.g.rim[0] + sinf(a0) * HOOPS_THREE_M, G.g.rim[2] - cosf(a0) * HOOPS_THREE_M,
                        G.g.rim[0] + sinf(a1) * HOOPS_THREE_M, G.g.rim[2] - cosf(a1) * HOOPS_THREE_M, 0.04f, 0.03f,
                        RGBA(245, 245, 240, 255), planes);
        }
    }
    if (G.mode == M_HORSE && (G.turn == T_YOU_MATCH || G.turn == T_CPU_MATCH || G.turn == T_CPU_SET)) {   /* spot marker */
        float x = G.turn == T_YOU_MATCH ? G.sx : G.cpu_x, z = G.turn == T_YOU_MATCH ? G.sz : G.cpu_z;
        nv += strip(v + nv, x - 0.35f, z, x + 0.35f, z, 0.05f, 0.03f, RGBA(240, 190, 40, 255), planes);
        nv += strip(v + nv, x, z - 0.35f, x, z + 0.35f, 0.05f, 0.03f, RGBA(240, 190, 40, 255), planes);
    }
    if (G.phase == P_HOLD || G.phase == P_CHARGE) {    /* aim line on the court */
        float x = G.sx, z = G.sz, yaw, p[3], a;
        release_point(x, z, p);
        hoops_ideal_speed(&G.g, p, 50, &yaw);
        a = (yaw + G.aim) * DEG;
        nv += strip(v + nv, x + sinf(a) * 0.5f, z - cosf(a) * 0.5f, x + sinf(a) * 2.2f, z - cosf(a) * 2.2f, 0.035f, 0.035f,
                    fabsf(G.aim) < 0.6f ? RGBA(90, 210, 110, 255) : RGBA(250, 250, 250, 255), planes);
    }
    if (nv) r_draw_tris(v, nv, 0);
    if (G.mode == M_HORSE && (G.turn == T_CPU_SET || G.turn == T_CPU_MATCH || (G.phase == P_FLIGHT && G.shooter_cpu))) {
        float m[16], w[3];         /* the CPU opponent */
        int n;
        const Vertex *av;
        to_world(G.cpu_x, 0, G.cpu_z, w);
        mat_yaw_translate(m, hoop_yaw() + atan2f(G.g.rim[0] - G.cpu_x, -(G.g.rim[2] - G.cpu_z)) / DEG, w[0], w[1], w[2]);
        if (nearok(planes, w, 0.8f)) {
            r_set_model(m);
            av = avatar_build(&g_cpu_anim, &g_cpu_look, G.phase == P_CPU_WAIT ? AV_HANG : AV_WALK, 0, &n);
            r_draw_tris(av, n, R_PERSIST);
            r_set_model(NULL);
        }
    }
    {   /* the ball: in hands, or loose */
        float lp[3];
        if (G.phase == P_HOLD || G.phase == P_CHARGE || G.phase == P_CPU_WAIT) {
            float x, z, p[3];
            shooter_pos(&x, &z);
            release_point(x, z, p);
            lp[0] = p[0]; lp[2] = p[2];
            lp[1] = G.phase == P_CHARGE ? RELEASE_H - 0.12f * (1.0f - G.power) : RELEASE_H - 0.05f;
            draw_ball(planes, lp, 1);
        } else if (G.phase != P_OVER || G.ball.p[1] > 0) {
            memcpy(lp, G.ball.p, sizeof(lp));
            draw_ball(planes, lp, 0);
        }
    }
}

/* ---- HUD ---- */
static void meter(void) {
    float x = SCR_W - 28, y = 96, h = 110, w = 12, sy0, sy1, py;   /* below the minimap */
    d2_rect(x - 3, y - 3, w + 6, h + 6, COL_PANEL_DARK);
    d2_rect(x, y, w, h, RGBA(255, 255, 255, 40));
    sy0 = y + h * (1.0f - (HOOPS_SWEET + HOOPS_SWEET_W));
    sy1 = y + h * (1.0f - (HOOPS_SWEET - HOOPS_SWEET_W));
    d2_rect(x, sy0, w, sy1 - sy0, RGBA(70, 190, 90, 230));
    d2_rect(x, y + h * (1.0f - HOOPS_SWEET) - 1, w, 2, RGBA(240, 255, 240, 255));
    if (G.phase == P_CHARGE) {
        uint32_t c = fabsf(G.power - HOOPS_SWEET) <= HOOPS_SWEET_W ? COL_OK : COL_WARN;
        d2_rect(x, y + h * (1.0f - G.power), w, h * G.power, WITH_ALPHA(c, 120));
        py = y + h * (1.0f - G.power);
        d2_rect(x - 5, py - 1.5f, w + 10, 3, COL_TEXT_LIGHT);
    }
    d2_text_center(x + w * 0.5f, y + h + 6, "PWR", COL_TEXT_LIGHT, 1);
}

static void horse_word(char *out, int letters) {
    int i;
    for (i = 0; i < 5; i++) { out[i * 2] = i < letters ? HORSE[i] : '_'; out[i * 2 + 1] = ' '; }
    out[9] = 0;
}

void hg_hud(const float clip[16]) {
    char a[64], b[64];
    float y = 20;
    if (!G.active) return;
    float ph = G.mode == M_HORSE && G.phase != P_OVER ? 42 : 30;
    d2_rect(0, y, 300, ph, COL_PANEL_DARK);
    d2_rect(0, y, 3, ph, COL_CARDINAL_LT);
    d2_text(8, y + 4, MODE_NAME[G.mode], COL_WARN, 1);
    if (G.mode == M_FREE) {
        snprintf(a, sizeof(a), "Makes %d/%d   Streak %d   Best %d", G.makes, G.shots, G.streak, G.best_streak);
    } else if (G.mode == M_TIMED) {
        int t = (int)ceilf(G.time_left);
        snprintf(a, sizeof(a), "Score %d   Time 0:%02d   Best %d", G.score, t, G.best_timed);
    } else {
        char w0[12], w1[12];
        horse_word(w0, G.letters[0]);
        horse_word(w1, G.letters[1]);
        snprintf(a, sizeof(a), "YOU %s  CPU %s", w0, w1);
    }
    d2_text(8, y + 16, a, COL_TEXT_LIGHT, 1);
    if (G.phase != P_OVER) {
        float d = hoops_dist(&G.g, G.sx, G.sz);
        if (G.mode == M_TIMED) snprintf(b, sizeof(b), "%.1f m  %d PT", d, hoops_points(d));
        else snprintf(b, sizeof(b), "%.1f m", d);
        d2_text(300 - d2_text_width(b, 1) - 6, y + 4, b, COL_TEXT_LIGHT, 1);
    }
    if (G.mode == M_HORSE && G.phase != P_OVER) {
        const char *t = G.turn == T_YOU_SET ? "Your shot: set it" : G.turn == T_YOU_MATCH ? "Match the CPU"
                      : G.turn == T_CPU_SET ? "CPU sets a shot" : "CPU must match";
        d2_text(8, y + 28, t, COL_WARN, 1);
    }
    if (G.phase == P_HOLD || G.phase == P_CHARGE) meter();
    if (G.note_t > 0 && G.phase != P_OVER) {
        int alpha = G.note_t > 0.4f ? 230 : (int)(G.note_t / 0.4f * 230);
        float w = d2_text_width(G.note, 1) + 16;
        d2_rect(SCR_W * 0.5f - w * 0.5f, SCR_H - 40, w, 14, RGBA(30, 28, 28, alpha * 200 / 230));
        d2_text_center(SCR_W * 0.5f, SCR_H - 37, G.note, WITH_ALPHA(COL_TEXT_LIGHT, alpha), 1);
    }
    if (G.pop_t > 0) {   /* rising pop text over the hoop */
        float sx, sy, rise = (1.3f - G.pop_t) * 26.0f, sc = G.pop_t > 1.15f ? 2.0f + (G.pop_t - 1.15f) * 6.0f : 2.0f;
        int alpha = G.pop_t > 0.35f ? 255 : (int)(G.pop_t / 0.35f * 255);
        if (!mat_project(clip, G.pop_p[0], G.pop_p[1], G.pop_p[2], &sx, &sy, NULL)) { sx = SCR_W * 0.5f; sy = 90; }
        if (sy < 60) sy = 60;
        d2_text_halo(sx - d2_text_width(G.pop, sc) * 0.5f, sy - rise, G.pop, WITH_ALPHA(G.pop_c, alpha), RGBA(0, 0, 0, alpha * 3 / 4), sc);
    }
    if (G.phase == P_OVER) {
        float w = 240, h = 92, x = (SCR_W - w) * 0.5f, py = 80;
        d2_rect(x, py, w, h, RGBA(30, 28, 28, 230));
        d2_rect(x, py, w, 3, COL_CARDINAL_LT);
        if (G.mode == M_TIMED) {
            d2_text_center(SCR_W * 0.5f, py + 10, "TIME'S UP", COL_WARN, 2);
            snprintf(a, sizeof(a), "Score %d   (%d of %d)", G.score, G.makes, G.shots);
            d2_text_center(SCR_W * 0.5f, py + 36, a, COL_TEXT_LIGHT, 1);
            snprintf(a, sizeof(a), G.score >= G.best_timed && G.score > 0 ? "New best: %d" : "Best %d", G.best_timed);
            d2_text_center(SCR_W * 0.5f, py + 50, a, G.score >= G.best_timed && G.score > 0 ? COL_OK : COL_TEXT_LIGHT, 1);
        } else {
            d2_text_center(SCR_W * 0.5f, py + 10, G.letters[1] >= 5 ? "YOU WIN" : "CPU WINS", COL_WARN, 2);
            snprintf(a, sizeof(a), "HORSE record %d - %d", G.horse_w, G.horse_l);
            d2_text_center(SCR_W * 0.5f, py + 40, a, COL_TEXT_LIGHT, 1);
        }
        d2_text_center(SCR_W * 0.5f, py + 72, GLYPH_CROSS " again   " GLYPH_SQUARE " mode   " GLYPH_CIRCLE " exit", COL_TEXT_LIGHT, 1);
    }
}

const char *hg_hints(void) {
    if (G.phase == P_OVER) return GLYPH_CROSS " play again  " GLYPH_SQUARE " mode  " GLYPH_CIRCLE " leave";
    return "stick aim  L+stick move  hold " GLYPH_CROSS " shoot  " GLYPH_SQUARE " mode  " GLYPH_CIRCLE " leave";
}

void hg_prompt(void) { hud_prompt(GLYPH_TRIANGLE " shoot hoops", COL_CARDINAL); }
