/* Free-roam player physics: walk, bike and grapple, at a fixed timestep.
 *
 * Pure C with no platform calls, so the desktop unit tests run it directly. The world is described by
 * a PEnv: a terrain callback, a roof facet query, and the building collider rings near the player.
 * A ring is a wall below `top`. Flat rings also supply a floor at `top`;
 * rings with unknown height (has_top = 0) are walls of unlimited height.
 *
 * Coordinates: zone metres, +x east, +z south, y up; yaw 0 = north (-z), clockwise (compass). */
#ifndef PN_PHYS_H
#define PN_PHYS_H

#define PHYS_DT (1.0f / 60.0f)
#define PHYS_RADIUS 0.6f      /* player collision radius (> camera near plane) */
#define PHYS_STEP 0.35f       /* step-up height: kerbs, and walking onto a roof that is level with you */
#define PHYS_FOOT 0.4f        /* a roof still holds you while your centre is within this of its edge, so
                               * stepping off an edge never leaves the body deep inside the wall below */
#define BIKE_FRONT 0.55f      /* wheel contact points ahead of / behind the bike origin (avatar.c layout) */
#define BIKE_REAR 0.52f
#define BIKE_WHEEL_R 0.36f    /* collision circle round each wheel (tyre radius 0.34 + a little) */
#define PHYS_BIKE_DEADZONE 0.1f  /* neutral pedal/brake input */

enum { RING_TOP_UNKNOWN, RING_TOP_FLAT, RING_TOP_FACETS };

typedef struct {
    const float *xz;          /* closed ring, interleaved x,z */
    int n;
    int has_top;              /* RING_TOP_*, nonzero when wall height is known */
    float top;                /* wall height (same reference as y) when has_top */
    float x0, z0, x1, z1;     /* bounding box */
} PRing;

typedef struct { float y, dx, dz; } PRoofHit;   /* height and horizontal gradient */

typedef struct {
    float (*ground)(void *u, float x, float z);
    void *u;
    const PRing *const *rings;   /* rings near the player (gathered by the caller) */
    int nrings;
    /* Update hit with the highest facet between hit->y and max_y. Returns 1 if updated. */
    int (*roof)(void *u, float x, float z, float max_y, PRoofHit *hit);
} PEnv;

enum { GEAR_WALK, GEAR_BIKE, GEAR_GRAPPLE, GEAR_COUNT };

typedef struct {
    float walk_speed, sprint_speed;
    float bike_speed, bike_sprint, bike_accel, bike_brake;
    float gravity, jump_speed;
    float grapple_range, reel_speed, swing_force, zip_speed, air_control;
} Tunables;

typedef struct {
    float ax, ay;             /* stick, -1..1, +y = down (toward the player) */
    float cam_yaw;            /* stick directions are relative to this */
    int jump;                 /* CROSS pressed this step */
    int fire, fire_held;      /* R pressed this step / R held */
    int sprint;               /* R held (walk/bike) */
    int reel;                 /* L held (grapple) */
    int have_target;          /* grapple anchor available */
    float target[3];
} PInput;

typedef struct {
    float pos[3], vel[3];     /* feet position, velocity m/s */
    float yaw;                /* facing, degrees */
    int gear;
    int on_ground;            /* standing on terrain or a roof */
    int on_roof;              /* in contact with a roof (including while sliding) */
    float floor_y;            /* floor height under the player at the last step */
    float landing_speed;      /* downward speed at an airborne-to-grounded impact this step */
    /* bike */
    float bike_v;             /* signed speed along yaw */
    float lean;               /* degrees, + = leaning right */
    float pitch;              /* degrees, + = nose up: the line through both wheel contacts */
    float ride_y;             /* height of the bike origin so both tyres touch their floor */
    /* grapple */
    int attached, zipping;
    float anchor[3], rope_len, rope_target, reel_rate, zip_time;   /* auto-reel to rope_target at reel_rate */
    float rope_tension;       /* 0..1, from the rope constraint impulse during the last step */
    int wall_hit;             /* touched a wall during the last step */
} Player;

void phys_defaults(Tunables *t);
void phys_reset(Player *p, float x, float y, float z, float yaw);
void phys_set_gear(Player *p, int gear);
void phys_step(Player *p, const PInput *in, const Tunables *t, const PEnv *e, float dt);

/* Helpers (also used by the camera and the unit tests). */
int   phys_in_ring(const PRing *r, float x, float z);
/* Highest floor at (x,z) reachable from height y (terrain, or a roof whose top <= y + PHYS_STEP). */
float phys_floor(const PEnv *e, float x, float z, float y, int *on_roof);
/* 1 if the point is inside a building volume (inside a ring and below its roof). */
int   phys_solid(const PEnv *e, float x, float y, float z);
/* Like phys_solid but ignores rings whose bounding box is smaller than min_size m. */
int   phys_solid_big(const PEnv *e, float x, float y, float z, float min_size);
/* Sweep along a unit direction against the solid ring extrusions. Returns contact distance, or
 * length if clear. Initial overlap returns zero. The caller supplies the broadphase candidates. */
float phys_sphere_cast(const PEnv *e, const float origin[3], const float dir[3], float length, float radius);
/* Distance to the closest solid ring extrusion, capped at limit. */
float phys_clearance(const PEnv *e, const float point[3], float limit);
/* Push a circle at (x,z) (feet height y) out of walls. Returns 1 if moved; (nx,nz) = push direction. */
int   phys_collide(const PEnv *e, float *x, float *z, float y, float radius, float *nx, float *nz);
/* Distance from (x,z) to the ring's outline (0 on an edge). */
float phys_ring_dist(const PRing *r, float x, float z);
/* Height of the rendered terrain mesh at (x,z): the heightfield (dm, row-major nx*nz, cell m, origin
 * x0,z0) sampled every `step` nodes and triangulated along the (i,j)-(i+1,j+1) diagonal, exactly as the
 * pipeline meshes it (zone_terrain.chunk_mesh). Bilinear sampling of the finer grid differs from the
 * drawn surface by decimetres on slopes. Edge clamped; 0 without data. */
float phys_mesh_height(const short *dm, int nx, int nz, float x0, float z0, float cell, int step, float x, float z);
#endif
