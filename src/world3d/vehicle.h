/* Core for zone-placed vehicles. Heading uses zone compass degrees. */
#ifndef PN_VEHICLE_H
#define PN_VEHICLE_H
#include "phys.h"
#include "../data/model.h"
#include "vprofile.h"

#define VEHICLE_DT PHYS_DT

typedef struct {
    float pos[3];                    /* body origin, metre coordinates */
    float yaw_deg, pitch_deg, roll_deg; /* nose-up pitch, left-up roll */
} VehiclePose;

typedef struct {
    float throttle, brake, steer;    /* throttle/brake 0..1, steer -1..1 (right positive) */
    int handbrake;
} VehicleInput;

typedef struct {
    float centre[3], normal[3];       /* hub and local ground normal in world space */
    float sample[3];                  /* yaw-only terrain sample, for collision and suspension */
    float spin_deg, steer_deg;
} VehicleWheel;

typedef struct {
    const RuntimeModel *model;        /* caller owns; must outlive the vehicle */
    VehiclePose pose;
    VehicleWheel wheels[MODEL_WHEELS];
    float vx, vz, accumulator;
    int wall_hit;                    /* any impact during the most recent call */
    /* Handling profile (vehicle_set_profile). NULL keeps the built-in 190D-like arcade model. */
    const VehicleProfile *profile;
    float yaw_rate;                  /* rad/s, + = clockwise (right) */
    float rpm, shift_timer, throttle_out; /* engine state for sound and HUD */
    int gear;                        /* 0-based forward gear, -1 = reverse */
    float drift;                     /* 0..1 rear slide amount (smoothed) */
    float spin;                      /* 0..1 driven-wheel spin (launch / burnout) */
    float accel_long, accel_lat;     /* smoothed body accelerations, m/s^2 (+ = forward / right) */
    float impact;                    /* speed (m/s) lost against walls during the most recent call */
    float hb;                        /* handbrake lock 0..1: on at once, released over ~0.3 s */
    int hb_held;                     /* handbrake input on the previous tick */
    float hb_kick;                   /* s left in which the pull still gives its yaw kick (once steered) */
} Vehicle;

/* y hints at the starting floor so placement can also snap to a roof. */
void vehicle_init(Vehicle *v, const RuntimeModel *model, const VehiclePose *pose, const PEnv *env);
/* Fixed 60 Hz steps with up to eight ticks per call. Brake reverses once stopped.
 * Supply nearby building and prop rings for the full sweep and exit search. */
void vehicle_step(Vehicle *v, float dt, const VehicleInput *input, const PEnv *env);
/* Switch to profile-driven handling (engine curve, gears, grip, drift). Safe while moving. */
void vehicle_set_profile(Vehicle *v, const VehicleProfile *p);
const VehiclePose *vehicle_pose(const Vehicle *v);
float vehicle_speed(const Vehicle *v);   /* unsigned ground speed in m/s */
void vehicle_body_matrix(const Vehicle *v, float m[16]);
void vehicle_wheel_matrix(const Vehicle *v, int wheel, float m[16]);
void vehicle_seat_point(const Vehicle *v, float point[3]);
/* Returns 1 and writes player feet position if there's room beside the driver door. */
int vehicle_exit_point(const Vehicle *v, const PEnv *env, float point[3]);
/* Call with LOD_NEAR or LOD_FAR, in a 3D pass. Restores the identity model matrix. */
void vehicle_draw(const Vehicle *v, int lod);
#endif
