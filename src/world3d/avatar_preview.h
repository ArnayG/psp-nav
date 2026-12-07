/* START > Appearance in 3D: a dedicated preview camera that swings round to face the avatar, closer.
 * While it is open the gameplay camera rules (first person, the hoops camera, the car camera) and the
 * avatar visibility rules are suspended; on close the saved orbit is restored and the gameplay camera
 * resumes. Pure state, no rendering (tests/test_avatar.c). */
#ifndef PN_AVATAR_PREVIEW_H
#define PN_AVATAR_PREVIEW_H

typedef struct {
    int   active;
    float yaw, dist, pitch;   /* the orbit saved on open */
} AvatarPreview;

enum { AVP_VIEW_CHASE, AVP_VIEW_FIRST, AVP_VIEW_HOOPS, AVP_VIEW_DRIVE, AVP_VIEW_PREVIEW };

#define AVP_DIST 3.6f          /* boom length while previewing, m */
#define AVP_YAW_OFF 160.0f     /* camera yaw relative to the avatar's facing: from the front, a little off-axis */
#define AVP_PITCH 8.0f
#define AVP_CAR_SIDE 1.9f      /* while driving the avatar is shown standing this far left of the car */

/* Call every update with whether the Appearance panel is open. Opening saves the orbit; while open the
 * orbit is pinned to the preview pose. Returns 1 on the update the preview closes (orbit restored). */
int  avp_update(AvatarPreview *p, int open, float avatar_yaw, float *cam_yaw, float *cam_dist, float *cam_pitch);
void avp_clear(AvatarPreview *p);   /* zone teardown: drop the preview without touching the camera */
/* Which camera drives this frame. */
int  avp_view(const AvatarPreview *p, int first, int hoops, int driving);
/* Whether the player's avatar is drawn this frame (hide_avatar: the chase boom collapsed into a wall). */
int  avp_avatar_visible(const AvatarPreview *p, int first, int hide_avatar, int hoops, int driving);
/* Where the previewed avatar stands: the player's feet, or beside the driven car. */
void avp_spot(int driving, const float feet[3], float yaw_deg, float out[3]);
#endif
