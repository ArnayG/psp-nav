#include "vprofile.h"
#include "../core/json.h"
#include "../platform/plat.h"
#include <string.h>

static const VehicleProfile DEFAULT = {
    "default", 1250, 0.53f, 0.53f, 0, 0, 0, 750, 5000,
    4, {750, 2000, 3500, 5000}, {90, 117, 121, 96},
    4, {3.91f, 2.32f, 1.42f, 1.0f}, 3.46f, 0.6f, 0.88f, 160 / 3.6f,
    0.63f, 0.013f, 0.31f, 0.85f, 0.85f, 7.5f, 0.45f, 35, 6, 5.5f, 3.0f,
    0.05f, 0.7f, 0.5f, 0.75f, VSOUND_DIESEL, 0.45f, 0.7f, 4, 0, 0, 0
};

const VehicleProfile *vprofile_default(void) { return &DEFAULT; }

static float num(const JNode *o, const char *k, float def) { return (float)json_num(json_get(o, k), def); }

static void parse_one(VehicleProfile *p, const char *id, const JNode *o) {
    const JNode *a, *it;
    const char *s;
    int i;
    *p = DEFAULT;
    strncpy(p->id, id, sizeof(p->id) - 1);
    p->id[sizeof(p->id) - 1] = 0;
    p->mass = num(o, "mass_kg", p->mass);
    if (p->mass < 300) p->mass = 300;
    p->weight_front = num(o, "weight_front", p->weight_front);
    p->com_h = num(o, "com_height_m", p->com_h);
    s = json_str(json_get(o, "drive"), "rwd");
    p->awd = !strcmp(s, "awd");
    p->front_share = p->awd ? num(o, "awd_front_share", 0.4f) : !strcmp(s, "fwd") ? 1.0f : 0.0f;
    p->electric = json_bool(json_get(o, "electric"), 0);
    p->idle_rpm = num(o, "idle_rpm", p->idle_rpm);
    p->redline_rpm = num(o, "redline_rpm", p->redline_rpm);
    if (p->redline_rpm < p->idle_rpm + 500) p->redline_rpm = p->idle_rpm + 500;
    if ((a = json_get(o, "torque_curve")) && a->type == J_ARR && a->n >= 2) {
        for (i = 0, it = a->child; it && i < VP_MAX_CURVE; it = it->next) {
            if (it->type != J_ARR || it->n < 2) continue;
            p->curve_rpm[i] = (float)json_num(json_at(it, 0), 0);
            p->curve_nm[i] = (float)json_num(json_at(it, 1), 0);
            i++;
        }
        if (i >= 2) p->ncurve = i;
    }
    if ((a = json_get(o, "gears")) && a->type == J_ARR && a->n >= 1) {
        for (i = 0, it = a->child; it && i < VP_MAX_GEARS; it = it->next)
            if (it->num > 0.1) p->gears[i++] = (float)it->num;
        if (i >= 1) p->ngears = i;
    }
    p->final_drive = num(o, "final_drive", p->final_drive);
    p->shift_s = num(o, "shift_s", p->shift_s);
    p->eff = num(o, "driveline_eff", p->eff);
    p->top_speed = num(o, "top_speed_kmh", p->top_speed * 3.6f) / 3.6f;
    p->cd_area = num(o, "cd", 0.33f) * num(o, "area_m2", 1.9f);
    p->crr = num(o, "crr", p->crr);
    p->tyre_r = num(o, "tyre_radius_m", p->tyre_r);
    if (p->tyre_r < 0.15f) p->tyre_r = 0.15f;
    p->grip_f = num(o, "grip_front", p->grip_f);
    p->grip_r = num(o, "grip_rear", p->grip_r);
    p->brake_decel = num(o, "brake_decel", p->brake_decel);
    p->handbrake_grip = num(o, "handbrake_grip", p->handbrake_grip);
    p->lock_deg = num(o, "lock_deg", p->lock_deg);
    p->high_lock_deg = num(o, "high_speed_lock_deg", p->high_lock_deg);
    p->roll_per_g = num(o, "roll_deg_per_g", p->roll_per_g);
    p->pitch_per_g = num(o, "pitch_deg_per_g", p->pitch_per_g);
    p->power_oversteer = num(o, "power_oversteer", p->power_oversteer);
    p->drift_grip = num(o, "drift_grip", p->drift_grip);
    p->countersteer = num(o, "countersteer_assist", p->countersteer);
    p->yaw_damping = num(o, "yaw_damping", p->yaw_damping);
    s = json_str(json_get(o, "sound"), "diesel4");
    p->sound = !strcmp(s, "electric") ? VSOUND_ELECTRIC : !strcmp(s, "v8") ? VSOUND_V8 : VSOUND_DIESEL;
    p->idle_vol = num(o, "idle_volume", p->idle_vol);
    p->max_vol = num(o, "max_volume", p->max_vol);
    p->fov_kick = num(o, "fov_kick", p->fov_kick);
    p->shake = num(o, "shake", p->shake);
    p->streak_kmh = num(o, "streak_kmh", p->streak_kmh);
    p->launch_kick = num(o, "launch_kick", p->launch_kick);
}

int vprofile_parse(VehicleProfiles *s, char *text) {
    JDoc d;
    const JNode *v, *it;
    memset(s, 0, sizeof(*s));
    if (!text || json_parse(&d, text) != 0) return -1;
    v = json_get(d.root, "vehicles");
    for (it = v && v->type == J_OBJ ? v->child : NULL; it && s->n < VP_MAX; it = it->next)
        if (it->type == J_OBJ && it->key) parse_one(&s->p[s->n++], it->key, it);
    json_free(&d);
    return s->n;
}

int vprofile_load(VehicleProfiles *s, const char *path) {
    char *text = plat_load_file(path, NULL);
    int n;
    if (!text) { memset(s, 0, sizeof(*s)); return -1; }
    n = vprofile_parse(s, text);
    plat_free_aligned(text);
    return n;
}

const VehicleProfile *vprofile_find(const VehicleProfiles *s, const char *model) {
    int i;
    for (i = 0; s && model && i < s->n; i++)
        if (!strcmp(s->p[i].id, model)) return &s->p[i];
    return &DEFAULT;
}

float vprofile_torque(const VehicleProfile *p, float rpm) {
    int i;
    if (rpm <= p->curve_rpm[0]) return p->curve_nm[0];
    for (i = 1; i < p->ncurve; i++)
        if (rpm <= p->curve_rpm[i]) {
            float t = (rpm - p->curve_rpm[i - 1]) / (p->curve_rpm[i] - p->curve_rpm[i - 1] + 1e-6f);
            return p->curve_nm[i - 1] + t * (p->curve_nm[i] - p->curve_nm[i - 1]);
        }
    return p->curve_nm[p->ncurve - 1];
}
