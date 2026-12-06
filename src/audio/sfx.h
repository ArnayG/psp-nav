#ifndef PN_SFX_H
#define PN_SFX_H

#include <stdint.h>

enum { SFX_RATE = 44100, SFX_MAX_VOICES = 8 };

typedef enum {
    SFX_BIKE_BELL,
    SFX_BIKE_FREEWHEEL,
    SFX_FOOTSTEP,
    SFX_GRAPPLE_FIRE,
    SFX_ROPE_CREAK,
    SFX_LANDING,
    SFX_TP_WARP,
    SFX_UI_CLICK,
    SFX_UI_CONFIRM,
    SFX_UI_BACK,
    SFX_MAP_PIN,
    SFX_JET_ENGINE,
    SFX_AIRPORT_CHIME,
    SFX_COUNT
} SfxId;

typedef enum {
    SFX_SURFACE_CONCRETE = 0,
    SFX_SURFACE_GRASS = 1
} SfxSurface;

typedef uint32_t SfxHandle;
#define SFX_INVALID_HANDLE ((SfxHandle)0)

/* Serialize all calls, including rendering. Only SFX_RATE is supported.
 * Returns 0 and resets the mixer, or -1 for an unsupported rate. */
int sfx_init(int rate);

/* Volume is 0..1, pan is -1..1 (left..right). See README for effect params.
 * Returns SFX_INVALID_HANDLE if uninitialized, invalid, or all voices are busy. */
SfxHandle sfx_play(SfxId id, float vol, float pan, float param);

/* Update a loop's 0..1 parameter, or stop a voice with a short fade.
 * Expired handles are ignored. Updates to one-shots are ignored. */
void sfx_set_loop_param(SfxHandle handle, float param);
void sfx_stop(SfxHandle handle);

/* Overwrite frames of native-endian PCM. Channels must be 1 or 2 (interleaved
 * L/R); mono ignores pan. Invalid buffer/size/format requests do nothing. */
void sfx_render(int16_t *out, int frames, int channels);

#endif
