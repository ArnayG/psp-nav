/* Appearance preview camera state, see avatar_preview.h. */
#include "avatar_preview.h"
#include <math.h>

static float wrap360(float a) { a = fmodf(a, 360.0f); return a < 0 ? a + 360.0f : a; }

int avp_update(AvatarPreview *p, int open, float avatar_yaw, float *cam_yaw, float *cam_dist, float *cam_pitch) {
    if (open) {
        if (!p->active) {
            p->active = 1;
            p->yaw = *cam_yaw;
            p->dist = *cam_dist;
            p->pitch = *cam_pitch;
        }
        *cam_yaw = wrap360(avatar_yaw + AVP_YAW_OFF);
        *cam_dist = AVP_DIST;
        *cam_pitch = AVP_PITCH;
        return 0;
    }
    if (!p->active) return 0;
    *cam_yaw = p->yaw;
    *cam_dist = p->dist;
    *cam_pitch = p->pitch;
    p->active = 0;
    return 1;
}

void avp_clear(AvatarPreview *p) { p->active = 0; }

int avp_view(const AvatarPreview *p, int first, int hoops, int driving) {
    if (p->active) return AVP_VIEW_PREVIEW;
    if (hoops) return AVP_VIEW_HOOPS;
    if (driving) return AVP_VIEW_DRIVE;
    return first ? AVP_VIEW_FIRST : AVP_VIEW_CHASE;
}

int avp_avatar_visible(const AvatarPreview *p, int first, int hide_avatar, int hoops, int driving) {
    if (p->active) return 1;
    if (driving) return 0;     /* seated in the car */
    if (hoops) return 1;       /* the hoops camera always frames the shooter */
    return !first && !hide_avatar;
}

void avp_spot(int driving, const float feet[3], float yaw_deg, float out[3]) {
    float a = yaw_deg * 0.017453293f;
    out[0] = feet[0];
    out[1] = feet[1];
    out[2] = feet[2];
    if (driving) {   /* model right is (cos, sin) for a yaw facing (sin, -cos): step to the left */
        out[0] -= cosf(a) * AVP_CAR_SIDE;
        out[2] -= sinf(a) * AVP_CAR_SIDE;
    }
}
