/* Procedural low-poly player avatar (docs/ART.md section 4), rebuilt each frame in model space facing
 * north (-z), feet at y = 0. Stylised proportions (big head and hands), a vertex-colour face, outfit parts
 * from AvatarLook, and secondary motion: walk bounce and arm swing, sprint lean, idle fidgets, jump/land
 * squash, grapple reach and emotes. Bike and car meshes stay separate. */
#ifndef PN_AVATAR_H
#define PN_AVATAR_H
#include "../platform/plat.h"

/* ---- appearance ---- */
enum { AVL_SKIN, AVL_HAIR, AVL_HAIR_COL, AVL_TOP, AVL_TOP_COL, AVL_CAP, AVL_BAG, AVL_LEGS, AVL_SHOES, AVL_FIELDS };
typedef struct { unsigned char v[AVL_FIELDS]; } AvatarLook;   /* index into each field's option list */

int         avatar_look_field_count(int field);          /* options in that field */
const char *avatar_look_field_name(int field);           /* "Skin", "Hair" ... */
const char *avatar_look_option_name(int field, int opt); /* "Hoodie", "Teal" ... */
const AvatarLook *avatar_look(void);                     /* current look (loaded from data/user on first use) */
void        avatar_look_set(const AvatarLook *l);
void        avatar_look_randomize(AvatarLook *l, unsigned seed);
/* data/user/appearance.ini (gitignored). 0 = ok. */
int         avatar_look_load(const char *path);
int         avatar_look_save(const char *path, const char *dir);

/* ---- animation inputs (call once a frame before avatar_pose_mesh; zero-initialised = standing still) ---- */
typedef struct {
    float speed;          /* ground speed m/s */
    float walk_speed, sprint_speed;   /* tunables, for the walk/sprint blend (0 = defaults) */
    int   sprint;         /* R held while moving */
    int   on_ground;
    float vy;             /* vertical velocity, m/s */
    int   reach;          /* grapple: reach toward `anchor` (model space, metres from the feet) */
    float anchor[3];
} AvatarState;
void avatar_state(const AvatarState *s);

/* Short gestures played over the current pose (hook for minigames and vehicles). */
enum { AV_EMOTE_NONE, AV_EMOTE_CHEER, AV_EMOTE_WAVE, AV_EMOTE_SHRUG, AV_EMOTE_STEP_OUT, AV_EMOTE_COUNT };
void avatar_emote(int emote);
int  avatar_emote_active(void);

/* Returns the vertex array (persistent, cache-flushed) and count. phase animates the legs/arms (0 = rest). */
const Vertex *avatar_mesh(float phase, int *n);

enum { AV_WALK, AV_RIDE, AV_HANG, AV_FALL };
/* Posed avatar: AV_WALK = avatar_mesh (walk/run/idle by AvatarState); AV_RIDE = seated on the bike
 * (phase = pedal crank angle, the bike's seat/pedals/handlebar from bike_mesh line up); AV_HANG = arms up
 * holding the grapple line (hands at about y = 1.95; with AvatarState.reach the lead hand points at the
 * anchor); AV_FALL = airborne, arms out. Call at most once per frame. */
const Vertex *avatar_pose_mesh(int pose, float phase, int *n);
/* Low-poly bike in model space (facing -z, wheels on y = 0). Built once, persistent. */
const Vertex *bike_mesh(int *n);
#endif
