/* Drivable cars placed in a zone (zone.json "vehicles"): parked-car colliders, get in / get out,
 * driving input, engine sound, chase-camera data, drawing and the driving HUD.
 *
 * Cars only exist where the zone data puts them (no spawning). A zone visit is one session: a car
 * stays wherever it was left until the zone is left; entering the zone again (or restarting) puts
 * every car back at its placement, so there are never duplicates. */
#ifndef PN_DRIVE_H
#define PN_DRIVE_H
#include "vehicle.h"
#include "../platform/plat.h"

enum { DRIVE_MAX = 16, DRIVE_MODELS = 8 };
#define DRIVE_REACH 3.0f        /* "get in" prompt range, metres from the car's side */
#define DRIVE_EXIT_SPEED 3.0f   /* m/s: slower than this to get out */

/* Load the models and handling for the placements and park every car at its spot. path(rel) maps a
 * data-dir relative path (model_relpath, "models/vehicles.json") to a file path. Returns cars placed. */
int drive_begin(const VehiclePlacement *p, int n, const char *(*path)(const char *rel), const PEnv *env);
void drive_end(void);                  /* close models, stop sounds; cars are forgotten */
int drive_count(void);
const Vehicle *drive_car(int i);       /* NULL when out of range */
int drive_driving(void);               /* index of the car being driven, -1 when on foot */

/* Append the colliders of the parked cars (all but the driven one) whose box is within r of (x,z). */
int drive_add_rings(const PRing **rings, int n, int max, float x, float z, float r);
/* The car whose side is within DRIVE_REACH of feet (x,y,z), nearest first, or -1. */
int drive_nearest(float x, float y, float z);
/* Get in (returns 0, or -1 if the index is bad / already driving). */
int drive_get_in(int i);
/* Get out beside the driver's door: 0 and the feet position, -1 if too fast (or not driving), -2 if
 * there is no room. */
int drive_get_out(const PEnv *env, float feet[3]);
/* One frame of driving (no-op on foot). env must hold the rings around the car (drive_add_rings
 * leaves the driven car out). Pass quiet = 1 while a menu/overlay is open (stops the engine sound). */
void drive_update(const Input *in, float dt, const PEnv *env, int quiet);

/* ---- boarding: getting in / out as a short animated sequence ----
 * In: the avatar walks to the driver's door (around the car if needed), the door swings open, the
 * avatar sits in, the door closes, then the car is driven (drive_get_in). 0.8 s at the door plus at most 0.45 s of walking.
 * Out: the car is parked at once (drive_get_out), the door opens, the avatar rises out and stands
 * by the door; controls return then, while the door swings shut behind. Either one ends at once when
 * drive_board_update is passed skip = 1 (triangle again). The door is a fake swing: a body-coloured
 * slab hinged at the front edge of the driver door over a dark opening (PNMD has no door part). */
enum { BOARD_NONE, BOARD_IN, BOARD_OUT };
#define BOARD_WALK_SPEED 3.6f   /* m/s to the door; the walk is capped at BOARD_WALK_MAX s */
#define BOARD_WALK_MAX 0.45f
typedef struct {
    float feet[3];   /* avatar model origin (world) */
    float yaw;       /* avatar heading, degrees */
    float sit;       /* AV_SIT phase: 0 standing .. 1 seated */
    float walk;      /* > 0: walking at this speed (m/s), AV_WALK pose */
} BoardPose;
/* Start getting into car i from feet (x,y,z). 0, or -1 (bad index, driving or busy). */
int drive_board_in(int i, const float feet[3]);
/* Start getting out: as drive_get_out (0, -1 too fast / not driving, -2 no room); on 0 the car is
 * parked and `feet` holds where the avatar will stand. */
int drive_board_out(const PEnv *env, float feet[3]);
/* Advance the sequence. Returns the kind still holding the controls (BOARD_IN / BOARD_OUT), or
 * BOARD_NONE. When an "in" finishes the car is driven (drive_driving() >= 0). */
int drive_board_update(float dt, int skip);
int drive_board_kind(void);              /* sequence holding the controls, or BOARD_NONE */
int drive_board_pose(BoardPose *p);      /* 1 and the avatar placement while a sequence runs (out: final pose once
                                          * the controls are back) */
float drive_door_open(int i);            /* 0 closed .. 1 fully open (drawing) */
uint32_t drive_door_paint(int i);        /* body colour for the door slab (abgr) */
/* Driver-door hinge in model space: hinge point (x at the body side, z), door length, side (+1 = +x),
 * nose direction (+1 = +z). */
void drive_door_geom(const Vehicle *v, float *hinge_x, float *hinge_z, float *len, float *side, float *nose);
void drive_input(const Input *in, float dt, VehicleInput *out);   /* buttons -> controls (smoothed steer) */
void drive_stop_sound(void);

/* Chase camera data for the driven car. */
typedef struct {
    float at[3];          /* look-at point */
    float yaw;            /* car heading, degrees */
    float speed;          /* m/s */
    float dist;           /* boom length incl. the speed pull-back */
    float fov;            /* degrees incl. the speed widening and launch kick */
    float shake[3];       /* eye offset, metres */
} DriveCam;
int drive_camera(float dt, DriveCam *c);   /* 0 when not driving */

/* Skid marks: n quads of 4 xyz points (oldest first, a ring buffer). */
int drive_skids(const float (**quads)[12], int *first);
enum { DRIVE_SKIDS = 160 };

/* Draw every car (LOD by distance, frustum culled, skipped when the eye is inside its box). */
void drive_draw(const float eye[3], const float planes[6][4], float far_m);
/* 2D: speed streaks, the DRIVE badge with speed and gear, the get-in prompt. */
void drive_hud(int metric, int prompt_car);
/* Driven into deep water: stop the car where it is and park it (the driver swims out). 0, or -1 when on foot. */
int drive_water_stop(void);
#endif
