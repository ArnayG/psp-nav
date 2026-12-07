/* Hoops minigame at any basketball hoop listed in the zone (zone.json "hoops": [x, court_y, z, yaw]).
 *
 * Walk up to a hoop: "triangle shoot hoops". The camera goes behind the shooter facing the hoop and
 * the HUD becomes the minigame overlay. Stick aims, L + stick moves around the court, hold cross to
 * charge the power meter and release in the green; square changes mode (shoot-around, 60 s
 * challenge, HORSE vs CPU), circle leaves. Ball physics: hoops.c. Best scores are kept in
 * data/user/minigames.json (per user, never committed). */
#ifndef PN_HOOPGAME_H
#define PN_HOOPGAME_H
#include "../platform/plat.h"

#define HG_REACH 4.0f          /* prompt range from the court in front of the board, metres */
#define HG_FLOOR_TOL 1.0f      /* the player's floor must be within this of the court elevation */

/* Load the zone's hoop list (zone_json = path to the zone.json, paint_lift = zone paint_lift_m)
 * and the saved best scores. Returns the number of hoops. */
int hg_begin(const char *zone_json, float paint_lift);
void hg_end(void);
int hg_count(void);
/* Hoop whose court is within HG_REACH of (x,z) with the player's floor elevation y within
 * HG_FLOOR_TOL of the court (not from a roof or walkway above it), or -1. */
int hg_near(float x, float y, float z);
int hg_active(void);
/* Start at hoop i with the player standing at (x,z): the shooter steps onto the court. */
void hg_start(int i, float x, float z);
/* One frame while active. Writes where the shooter stands (feet) and faces (compass yaw).
 * Returns 1 when the player left the game (circle), else 0. */
int hg_update(const Input *in, float dt, float feet[3], float *yaw);
int hg_arms_up(void);                        /* shooter pose: holding the ball overhead */
int hg_camera(float dt, float eye[3], float at[3]);   /* 0 when not active */
void hg_actor_update(float dt);              /* advance the HORSE opponent's animation (once per update) */
void hg_draw(const float eye[3], const float planes[6][4]);   /* ball, shadow, aim line, 3-point arc, CPU */
void hg_hud(const float clip[16]);           /* overlay, power meter, pop text, end screen */
const char *hg_hints(void);                  /* bottom hint line while playing */
void hg_prompt(void);                        /* "triangle shoot hoops" near a hoop */

/* Read-only snapshot of the game state (HUD-independent; used by the unit tests). */
typedef struct {
    int active, mode;          /* mode: 0 shoot-around, 1 60 s challenge, 2 HORSE */
    int holding, in_flight, over;   /* phase: ball in the player's hands / in the air / round over */
    int makes, shots, streak, score;
    float time_left;
    float spot[2];             /* player's shooter spot, hoop-local x / z */
    int best_streak, best_timed, horse_wins, horse_losses;   /* saved records */
} HgState;
void hg_state(HgState *s);
#endif
