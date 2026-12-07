/* Basketball physics for the hoops minigame (pure maths, no platform code: unit-tested).
 *
 * Everything is in one hoop's local frame, matching the basketball_hoop prop
 * (tools/models/suburb_props.py): x = right as you face the board, y = up from the court surface,
 * the board faces -z (the shooter stands at negative z). The pole is at the origin.
 *
 * The ball is integrated with sub-steps of at most HOOPS_SUBSTEP metres so it can never tunnel
 * through the rim tube, and collides with:
 *   rim       a torus (exact closest point on the rim circle, tube radius tube_r)
 *   backboard a thin box (front face board_z, facing -z)
 *   pole      a vertical cylinder at the origin
 *   court     the plane y = 0 (bounces, then rolls)
 *   net       a soft funnel below the rim that drags the ball and keeps it inside
 * A basket counts when the ball centre crosses the rim plane downward inside the rim; it is a swish
 * when neither the rim nor the board was touched since the release. */
#ifndef PN_HOOPS_H
#define PN_HOOPS_H

#define BALL_R 0.12f           /* size 7 ball */
#define HOOPS_G 9.81f
#define HOOPS_SUBSTEP 0.02f    /* max ball travel per sub-step, metres */

typedef struct {
    float rim[3];              /* rim centre */
    float rim_r, tube_r;       /* rim radius (to the tube centre), tube radius */
    float board_z, board_t;    /* backboard front face z, thickness (extends to +z) */
    float board_x;             /* half width */
    float board_y0, board_y1;  /* bottom / top edge */
    float pole_r, pole_h;
    float net_h, net_r1;       /* net depth below the rim, radius at the bottom */
} HoopGeom;

/* Geometry of the prop. base_drop = how far the prop's base sits below the court surface (the
 * zone's paint lift: props stand on the terrain, the court is drawn slightly above it). */
void hoops_geom(HoopGeom *g, float base_drop);

enum {                         /* Ball.touched / ball_step() events */
    HB_RIM = 1, HB_BOARD = 2, HB_POLE = 4, HB_FLOOR = 8, HB_NET = 16,
    HB_SCORE = 32, HB_SWISH = 64
};

typedef struct {
    float p[3], v[3];
    int touched;               /* HB_RIM | HB_BOARD | ... since the release */
    int scored, swish;
    int bounces;               /* court bounces since the release */
    int in_net;
    float hit;                 /* strongest impact speed in the last ball_step (for sound volume) */
    float min_rim_gap;         /* smallest ball-surface to rim-tube-surface gap seen (tests) */
} Ball;

void ball_launch(Ball *b, const float p[3], const float v[3]);
/* Advance dt seconds. Returns the HB_* events that happened during the step. */
int ball_step(Ball *b, const HoopGeom *g, float dt);
int ball_resting(const Ball *b);   /* on the court and nearly still */

/* Shot helpers. Aim yaw is a compass angle in the local frame (0 = toward -z, clockwise from
 * above, i.e. direction (sin a, -cos a)). */
float hoops_arc_deg(float dist);   /* launch elevation used for a shot from dist metres */
/* Launch elevation the game uses from release point p: hoops_arc_deg, raised for close shots so the
 * ball still drops into the rim at >= HOOPS_MIN_DESCENT degrees (a flat close shot can't go in). */
#define HOOPS_MIN_DESCENT 40.0f
#define HOOPS_MAX_ELEV 75.0f
float hoops_shot_elev(const HoopGeom *g, const float p[3]);
/* Launch speed so a ball released at p with elevation elev_deg passes through the rim centre,
 * and the compass yaw toward it. Returns 0 when the rim can't be reached at that angle. */
float hoops_ideal_speed(const HoopGeom *g, const float p[3], float elev_deg, float *yaw_deg);
void hoops_velocity(float speed, float elev_deg, float yaw_deg, float v[3]);
float hoops_dist(const HoopGeom *g, float x, float z);   /* horizontal distance to the rim centre */

/* Shooting meter: power 0..1 -> fraction of the ideal speed. HOOPS_SWEET is the perfect power;
 * inside +-HOOPS_SWEET_W the error is tiny (forgiving), outside it grows quickly. */
#define HOOPS_SWEET 0.72f
#define HOOPS_SWEET_W 0.07f
#define HOOPS_SWEET_SCALE 1.006f   /* a perfect release is a touch long: the front rim is the hard edge */
float hoops_power_scale(float power);

#define HOOPS_THREE_M 6.0f     /* timed challenge: 3 points from this far (horizontal, to the rim centre) */
int hoops_points(float dist);
#endif
