#include "lod.h"
#include <math.h>

float lod_hysteresis(float near_m) {
    float h = near_m * 0.12f;
    return h < 8.0f ? 8.0f : h;
}

int lod_choose(int cur_near, float dist, float near_m) {
    if (cur_near) return dist <= near_m + lod_hysteresis(near_m);
    return dist < near_m;
}

static float axis_gap(float p, float lo, float hi) { return p < lo ? lo - p : p > hi ? p - hi : 0.0f; }

float lod_box_dist(const float p[3], const float bmin[3], const float bmax[3]) {
    float dx = axis_gap(p[0], bmin[0], bmax[0]), dy = axis_gap(p[1], bmin[1], bmax[1]), dz = axis_gap(p[2], bmin[2], bmax[2]);
    return sqrtf(dx * dx + dy * dy + dz * dz);
}

float lod_box_dist_xz(const float p[3], const float bmin[3], const float bmax[3]) {
    float dx = axis_gap(p[0], bmin[0], bmax[0]), dz = axis_gap(p[2], bmin[2], bmax[2]);
    return sqrtf(dx * dx + dz * dz);
}

float lod_glow_far(float far_m, float day_far_m, int lights_on) {
    float g = day_far_m * LOD_GLOW_REACH;
    return lights_on && g > far_m ? g : far_m;
}

int lod_cell_pass(float d, float far_m, float glow_far, int emissive) {
    if (d <= far_m) return 1;
    return emissive && d <= glow_far ? 2 : 0;
}

void lod_glow_fog(float fog_end, float glow_far, float *start, float *end) {
    float e = glow_far + LOD_GLOW_FADE_M;
    *start = fog_end > glow_far * 0.5f ? fog_end : glow_far * 0.5f;
    *end = e > fog_end + 1.0f ? e : fog_end + 1.0f;
}

void adapt_init(Adapt *a, float near_cfg, float far_cfg, float budget_ms) {
    a->near_cfg = near_cfg;
    a->far_cfg = far_cfg;
    a->near_min = near_cfg < 40.0f ? near_cfg : 40.0f;
    a->far_min = far_cfg < 160.0f ? far_cfg : 160.0f;
    a->near_m = near_cfg;
    a->far_m = far_cfg;
    a->budget_ms = budget_ms;
    a->textures_visible = a->textures = 0;
    a->over = a->under = a->cooldown = 0;
    a->shrinks = a->grows = 0;
}

int adapt_step(Adapt *a, float busy_ms) {
    if (a->cooldown > 0) { a->cooldown--; return 0; }
    if (busy_ms > a->budget_ms * 0.95f) { a->over++; a->under = 0; }
    else if (busy_ms < a->budget_ms * 0.6f) { a->under++; a->over = 0; }
    else { a->over = 0; a->under = 0; }
    if (a->over >= ADAPT_OVER_FRAMES) {
        a->over = 0;
        a->cooldown = ADAPT_COOLDOWN;      /* let the change show in the timings before judging again */
        if (a->textures && a->textures_visible) a->textures = 0;
        else if (a->near_m > a->near_min + 0.01f) {
            a->near_m *= 0.8f;
            if (a->near_m < a->near_min) a->near_m = a->near_min;
        } else if (a->far_m > a->far_min + 0.01f) {
            a->far_m *= 0.88f;
            if (a->far_m < a->far_min) a->far_m = a->far_min;
        } else return 0;                   /* at the floors: nothing left to give */
        a->shrinks++;
        return -1;
    }
    if (a->under >= ADAPT_UNDER_FRAMES) {
        a->under = 0;
        if (a->far_m < a->far_cfg - 0.01f) {          /* recover the view distance first, then detail */
            a->far_m += 15.0f;
            if (a->far_m > a->far_cfg) a->far_m = a->far_cfg;
        } else if (a->near_m < a->near_cfg - 0.01f) {
            a->near_m += 8.0f;
            if (a->near_m > a->near_cfg) a->near_m = a->near_cfg;
        } else if (a->textures_visible && !a->textures) a->textures = 1;
        else return 0;
        a->grows++;
        return 1;
    }
    return 0;
}
