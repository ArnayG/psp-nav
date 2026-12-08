/* Squash hook between the player's vehicles and ambient life (ambient.h am_squash_player): the driven
 * car's box from its model bounds and pose, or a bike moving faster than 3 m/s as a 0.7 m box, then a
 * soft squish when someone goes flat and a quieter boing when they pop back up (the rubber thump of
 * SFX_BALL_BOUNCE at low volume: no new sample). Kept out of ambient.c so its tests need no car code. */
#include "ambient.h"
#include "drive.h"
#include "../audio/audio_out.h"
#include <math.h>

#define BIKE_SQUASH_SPEED 3.0f
#define BIKE_SQUASH_R 0.7f

void am_squash_player(float px, float pz, float yaw_deg, float bike_speed) {
    const Vehicle *v = drive_car(drive_driving());
    int hits = 0;
    if (drive_driving() >= 0 && v && v->model) {
        const float *mn = v->model->h.bmin, *mx = v->model->h.bmax;
        float yr = v->pose.yaw_deg * 0.01745329252f, s = sinf(yr), c = cosf(yr);
        float cxm = (mn[0] + mx[0]) * 0.5f, czm = (mn[2] + mx[2]) * 0.5f;   /* model +x = left, +z = forward */
        float cx = v->pose.pos[0] - c * cxm + s * czm, cz = v->pose.pos[2] - s * cxm - c * czm;
        hits = am_squash_check(cx, cz, v->pose.yaw_deg, (mx[0] - mn[0]) * 0.5f, (mx[2] - mn[2]) * 0.5f, vehicle_speed(v));
    } else if (fabsf(bike_speed) > BIKE_SQUASH_SPEED)
        hits = am_squash_check(px, pz, yaw_deg, BIKE_SQUASH_R, BIKE_SQUASH_R, fabsf(bike_speed));
    if (hits) snd_play(SFX_BALL_BOUNCE, 0.35f, 0.0f, 0.0f);
    if (am_squash_pops()) snd_play(SFX_BALL_BOUNCE, 0.2f, 0.0f, 0.0f);
}
