/* Per-model handling profiles for the drivable cars (data/models/vehicles.json, exported from
 * data/models/vehicles.yaml by tools/build_models.py). Units: SI (kg, m, s, N*m, rpm), angles in degrees. */
#ifndef PN_VPROFILE_H
#define PN_VPROFILE_H

enum { VP_MAX_CURVE = 12, VP_MAX_GEARS = 8, VP_MAX = 8 };
enum { VSOUND_DIESEL, VSOUND_ELECTRIC, VSOUND_V8 };

typedef struct {
    char id[32];
    float mass, weight_front, com_h;
    int awd, electric;
    float front_share;                 /* AWD: share of drive torque at the front axle */
    float idle_rpm, redline_rpm;
    int ncurve;
    float curve_rpm[VP_MAX_CURVE], curve_nm[VP_MAX_CURVE];
    int ngears;
    float gears[VP_MAX_GEARS], final_drive, shift_s, eff;
    float top_speed;                   /* m/s */
    float cd_area, crr, tyre_r, grip_f, grip_r;
    float brake_decel, handbrake_grip;
    float lock_deg, high_lock_deg;
    float roll_per_g, pitch_per_g;
    float power_oversteer, drift_grip, countersteer, yaw_damping;
    int sound;
    float idle_vol, max_vol;
    float fov_kick, shake, streak_kmh, launch_kick;   /* chase camera / speed effects */
} VehicleProfile;

typedef struct {
    VehicleProfile p[VP_MAX];
    int n;
} VehicleProfiles;

/* Parse a vehicles.json text (modified in place). Returns the number of profiles, -1 on a parse error. */
int vprofile_parse(VehicleProfiles *s, char *text);
/* Load from a file path; missing/bad file leaves s empty and returns -1. */
int vprofile_load(VehicleProfiles *s, const char *path);
/* Profile for a model id, or a built-in default (a gentle old saloon) when it is not listed. */
const VehicleProfile *vprofile_find(const VehicleProfiles *s, const char *model);
const VehicleProfile *vprofile_default(void);
/* Engine torque (N*m) at rpm, linear between the curve points, clamped at the ends. */
float vprofile_torque(const VehicleProfile *p, float rpm);
#endif
