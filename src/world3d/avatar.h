/* Procedural low-poly avatar (docs/ART.md section 4), rebuilt each frame in model space facing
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

/* ---- animation inputs (zero-initialised = standing still) ---- */
typedef struct {
    float speed;          /* ground speed m/s */
    float walk_speed, sprint_speed;   /* tunables, for the walk/sprint blend (0 = defaults) */
    int   sprint;         /* R held while moving */
    int   on_ground;
    float vy;             /* vertical velocity, m/s */
    int   reach;          /* grapple: reach toward `anchor` (model space, metres from the feet) */
    float anchor[3];
} AvatarState;

/* Short gestures played over the current pose (hook for minigames and vehicles). */
enum { AV_EMOTE_NONE, AV_EMOTE_CHEER, AV_EMOTE_WAVE, AV_EMOTE_SHRUG, AV_EMOTE_STEP_OUT, AV_EMOTE_COUNT };

/* One actor's animation state (the player, the HORSE opponent, ...). Each actor owns one, feeds it
 * inputs and advances it once per gameplay update with the simulation dt; building a mesh only reads
 * it, so a hidden or offscreen actor keeps its timing and actors never share emotes or idle fidgets. */
typedef struct {
    AvatarState st;
    float t;                               /* animation clock (breathing, blinks), s */
    float idle_t, air_t, land_t, emote_t, blink_t;
    int   emote, was_ground;
} AvatarAnim;
void  avatar_anim_reset(AvatarAnim *a);                  /* transient pose cleared: standing, no emote */
void  avatar_anim_input(AvatarAnim *a, const AvatarState *s);
void  avatar_anim_update(AvatarAnim *a, float dt);       /* dt clamped to [0, 5] s */
void  avatar_anim_emote(AvatarAnim *a, int emote);
float avatar_emote_length(int emote);                    /* seconds, 0 for none/invalid */

/* The player's actor. The world advances it from world_update, including while the START menu is open
 * (so the Appearance preview can wave), and resets its transient state on zone entry and teardown; the
 * outfit (avatar_look) is separate and kept. The wrappers below act on this actor. */
AvatarAnim *avatar_player(void);
void avatar_state(const AvatarState *s);
void avatar_emote(int emote);
int  avatar_emote_active(void);

/* Returns the vertex array (persistent, cache-flushed) and count. phase animates the legs/arms (0 = rest). */
const Vertex *avatar_mesh(float phase, int *n);

enum { AV_WALK, AV_RIDE, AV_HANG, AV_FALL, AV_SIT };
#define AV_SIT_HIP 0.45f   /* AV_SIT at phase 1: hip height above the model origin (a car's seat point) */
#define AV_SIT_TOP 1.38f   /* AV_SIT at phase 1: top of the head above the model origin */
/* Posed avatar: AV_WALK = avatar_mesh (walk/run/idle by AvatarState); AV_RIDE = seated on the bike
 * (phase = pedal crank angle, the bike's seat/pedals/handlebar from bike_mesh line up); AV_HANG = arms up
 * holding the grapple line (hands at about y = 1.95; with AvatarState.reach the lead hand points at the
 * anchor); AV_FALL = airborne, arms out; AV_SIT = getting into a car seat (phase 0 standing .. 1 seated, hips at
 * AV_SIT_HIP, hands on the wheel). avatar_pose_mesh poses the player; avatar_build poses any actor
 * with its own look (NULL = the player's). Two mesh buffers alternate, so build at most two actors per
 * frame (each result stays valid until the second build after it). */
/* Water poses (model origin = the waterline point, not the feet): AV_SWIM = breaststroke, or a front crawl
 * with AvatarState.sprint (phase = stroke phase, radians); AV_TREAD = treading water upright, head above
 * the surface (phase = sculling phase). */
enum { AV_SWIM = 16, AV_TREAD = 17 };
const Vertex *avatar_pose_mesh(int pose, float phase, int *n);
const Vertex *avatar_build(const AvatarAnim *a, const AvatarLook *look, int pose, float phase, int *n);
/* Low-poly bike in model space (facing -z, wheels on y = 0). Built once, persistent. */
const Vertex *bike_mesh(int *n);
#endif
