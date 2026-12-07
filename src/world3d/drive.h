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
#endif
