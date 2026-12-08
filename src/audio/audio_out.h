#ifndef PN_AUDIO_OUT_H
#define PN_AUDIO_OUT_H

#include "sfx.h"

/* Call from the game thread. SFX_RATE is the only supported rate.
 * Start returns 0 on success or a negative value if audio is unavailable.
 * flags: AUDIO_OUT_OFFLINE asks the desktop backend to mix into SDL's dummy driver instead of a real
 * device (the caller's launch policy: hidden-window and headless runs). PN_MUTE=1 implies it. The
 * caller's SDL_AUDIODRIVER preference is only overridden while the backend starts, then restored.
 * The PSP backend ignores flags. */
enum { AUDIO_OUT_DEFAULT = 0, AUDIO_OUT_OFFLINE = 1 };
int audio_out_start(int rate, int flags);
void audio_out_stop(void);
void audio_out_set_volume(float volume); /* 0..1, initially 1 */

/* One producer (the game thread). A returned handle identifies a queued
 * play, which may still be dropped if all synth voices are busy. A zero
 * handle means the request was not queued. Expired handles are ignored.
 * A full queue drops new plays and parameter updates. Stops use the handle table. */
SfxHandle snd_play(SfxId id, float vol, float pan, float param);
void snd_loop_param(SfxHandle handle, float param);
void snd_stop(SfxHandle handle);

/* Diagnostic counters, reset at start. May be read during playback. */
typedef struct {
    uint32_t rendered_blocks;
    uint32_t started_effects;
    uint32_t dropped_commands;
} AudioOutStats;

AudioOutStats audio_out_stats(void);

#ifdef PN_AUDIO_OUT_IMPLEMENTATION
/* Shared by the two backend translation units. Link one backend per build.
 * GCC/Clang word loads and stores inline on desktop and Allegrex. No
 * read-modify-write atomics are needed, even for the diagnostic counters. */
#include <string.h>

enum { AUDIO_FRAMES = 1024, AUDIO_CHANNELS = 2, AUDIO_GAIN_ONE = 32768 };
enum { AUDIO_QUEUE_CAPACITY = 128, AUDIO_QUEUE_MASK = AUDIO_QUEUE_CAPACITY - 1 };

/* Every accepted play owns a slot until it is discarded or its voice stops. */
enum { AUDIO_HANDLES = 256, AUDIO_HANDLE_MASK = AUDIO_HANDLES - 1 };
typedef enum { AUDIO_PLAY, AUDIO_PARAM } AudioCommandType;
typedef struct {
    AudioCommandType type;
    SfxHandle handle;
    SfxId id;
    float vol, pan, param;
} AudioCommand;

typedef struct {
    SfxHandle queued, synth;
    int frames_left; /* zero is a free slot, -1 is a loop */
} AudioVoice;

/* Keep in sync with sfx.c's duration_ms and RELEASE. The synth has no
 * voice-liveness query, so mirror its lifetimes in rendered frames. */
static const int audio_duration_ms[SFX_COUNT] = {
    [SFX_BIKE_BELL] = 680,
    [SFX_FOOTSTEP] = 185,
    [SFX_GRAPPLE_FIRE] = 320,
    [SFX_LANDING] = 310,
    [SFX_TP_WARP] = 850,
    [SFX_UI_CLICK] = 45,
    [SFX_UI_CONFIRM] = 190,
    [SFX_UI_BACK] = 145,
    [SFX_MAP_PIN] = 270,
    [SFX_AIRPORT_CHIME] = 1250,
    [SFX_BALL_BOUNCE] = 230,
    [SFX_RIM_CLANK] = 460,
    [SFX_SWISH] = 380,
    [SFX_SPLASH] = 620,
    [SFX_SWIM_STROKE] = 420
};
enum { AUDIO_RELEASE_FRAMES = 512 };

static AudioCommand audio_commands[AUDIO_QUEUE_CAPACITY];
static AudioVoice audio_voices[SFX_MAX_VOICES];
static struct {
    SfxHandle live, stopped;
} audio_handles[AUDIO_HANDLES];
static uint32_t audio_read, audio_write, audio_active;
static uint32_t audio_gain = AUDIO_GAIN_ONE;
static AudioOutStats audio_stats;
static SfxHandle audio_next_handle; /* game thread only, persists across restarts */

static int audio_prepare(int rate)
{
    if (sfx_init(rate) < 0) return -1;
    audio_read = audio_write = 0;
    memset(audio_voices, 0, sizeof audio_voices);
    memset(audio_handles, 0, sizeof audio_handles);
    __atomic_store_n(&audio_stats.rendered_blocks, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&audio_stats.started_effects, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&audio_stats.dropped_commands, 0, __ATOMIC_RELAXED);
    return 0;
}

static int audio_enqueue(AudioCommand command)
{
    if (!__atomic_load_n(&audio_active, __ATOMIC_ACQUIRE)) return 0;
    uint32_t write = __atomic_load_n(&audio_write, __ATOMIC_RELAXED);
    uint32_t read = __atomic_load_n(&audio_read, __ATOMIC_ACQUIRE);
    if (write - read == AUDIO_QUEUE_CAPACITY) {
        uint32_t drops = __atomic_load_n(&audio_stats.dropped_commands, __ATOMIC_RELAXED);
        __atomic_store_n(&audio_stats.dropped_commands, drops + 1, __ATOMIC_RELAXED);
        return 0;
    }
    audio_commands[write & AUDIO_QUEUE_MASK] = command;
    __atomic_store_n(&audio_write, write + 1, __ATOMIC_RELEASE);
    return 1;
}

static void audio_release(SfxHandle handle)
{
    __atomic_store_n(&audio_handles[handle & AUDIO_HANDLE_MASK].live, 0, __ATOMIC_RELEASE);
}

static int audio_stopped(SfxHandle handle)
{
    return handle && __atomic_load_n(&audio_handles[handle & AUDIO_HANDLE_MASK].stopped, __ATOMIC_ACQUIRE) == handle;
}

SfxHandle snd_play(SfxId id, float vol, float pan, float param)
{
    SfxHandle handle = audio_next_handle;
    unsigned slot;
    if ((unsigned)id >= SFX_COUNT) return SFX_INVALID_HANDLE;
#ifdef AUDIO_OUT_TRACE_PLAY
    AUDIO_OUT_TRACE_PLAY(id);   /* desktop diagnostics only (audio_out_sdl.c) */
#endif
    /* At most a queue's worth of pending plays and SFX_MAX_VOICES are live. */
    do {
        if (++handle == SFX_INVALID_HANDLE) ++handle;
        slot = handle & AUDIO_HANDLE_MASK;
    } while (__atomic_load_n(&audio_handles[slot].live, __ATOMIC_ACQUIRE));
    __atomic_store_n(&audio_handles[slot].stopped, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&audio_handles[slot].live, handle, __ATOMIC_RELEASE);
    AudioCommand command = { AUDIO_PLAY, handle, id, vol, pan, param };
    if (!audio_enqueue(command)) { audio_release(handle); return SFX_INVALID_HANDLE; }
    audio_next_handle = handle;
    return handle;
}

void snd_loop_param(SfxHandle handle, float param)
{
    if (handle != SFX_INVALID_HANDLE)
        audio_enqueue((AudioCommand){ .type = AUDIO_PARAM, .handle = handle, .param = param });
}

void snd_stop(SfxHandle handle)
{
    unsigned slot = handle & AUDIO_HANDLE_MASK;
    if (handle != SFX_INVALID_HANDLE &&
        __atomic_load_n(&audio_handles[slot].live, __ATOMIC_ACQUIRE) == handle)
        __atomic_store_n(&audio_handles[slot].stopped, handle, __ATOMIC_RELEASE);
}

void audio_out_set_volume(float volume)
{
    if (!(volume > 0.0f)) volume = 0.0f;
    if (volume > 1.0f) volume = 1.0f;
    uint32_t gain = (uint32_t)(volume * AUDIO_GAIN_ONE);
    __atomic_store_n(&audio_gain, gain, __ATOMIC_RELAXED);
}

AudioOutStats audio_out_stats(void)
{
    return (AudioOutStats){
        __atomic_load_n(&audio_stats.rendered_blocks, __ATOMIC_RELAXED),
        __atomic_load_n(&audio_stats.started_effects, __ATOMIC_RELAXED),
        __atomic_load_n(&audio_stats.dropped_commands, __ATOMIC_RELAXED)
    };
}

static unsigned audio_dispatch(const AudioCommand *command)
{
    if (command->type == AUDIO_PLAY) {
        if (!audio_stopped(command->handle)) {
            for (int i = 0; i < SFX_MAX_VOICES; ++i) {
                AudioVoice *voice = &audio_voices[i];
                if (voice->frames_left) continue;
                SfxHandle synth = sfx_play(command->id, command->vol, command->pan, command->param);
                if (synth == SFX_INVALID_HANDLE) break;
                int ms = audio_duration_ms[command->id];
                *voice = (AudioVoice){ command->handle, synth, ms ? ms * SFX_RATE / 1000 : -1 };
                return 1;
            }
        }
        audio_release(command->handle);
    } else {
        for (int i = 0; i < SFX_MAX_VOICES; ++i) {
            AudioVoice *voice = &audio_voices[i];
            if (!voice->frames_left || voice->queued != command->handle) continue;
            sfx_set_loop_param(voice->synth, command->param);
            break;
        }
    }
    return 0;
}

static void audio_render(int16_t *out, int frames, int muted)
{
    uint32_t read = __atomic_load_n(&audio_read, __ATOMIC_RELAXED);
    /* Take a snapshot so ongoing enqueues cannot prolong a render block. */
    uint32_t write = __atomic_load_n(&audio_write, __ATOMIC_ACQUIRE);
    uint32_t started = 0;
    while (read != write) {
        started += audio_dispatch(&audio_commands[read & AUDIO_QUEUE_MASK]);
        ++read;
    }
    __atomic_store_n(&audio_read, read, __ATOMIC_RELEASE);

    for (int i = 0; i < SFX_MAX_VOICES; ++i) {
        AudioVoice *voice = &audio_voices[i];
        if (!voice->frames_left || !audio_stopped(voice->queued)) continue;
        sfx_stop(voice->synth);
        if (voice->frames_left < 0 || voice->frames_left > AUDIO_RELEASE_FRAMES)
            voice->frames_left = AUDIO_RELEASE_FRAMES;
        /* This voice now has only its release tail left. */
        audio_release(voice->queued);
        voice->queued = SFX_INVALID_HANDLE;
    }
    sfx_render(out, frames, AUDIO_CHANNELS);
    for (int i = 0; i < SFX_MAX_VOICES; ++i) {
        int left = audio_voices[i].frames_left;
        if (left > 0) {
            audio_voices[i].frames_left = left > frames ? left - frames : 0;
            if (left <= frames && audio_voices[i].queued) audio_release(audio_voices[i].queued);
        }
    }

    int32_t gain = (int32_t)__atomic_load_n(&audio_gain, __ATOMIC_RELAXED);
    size_t samples = (size_t)frames * AUDIO_CHANNELS;
    if (muted || gain == 0) {
        memset(out, 0, samples * sizeof *out);
    } else if (gain != AUDIO_GAIN_ONE) {
        for (size_t i = 0; i < samples; ++i)
            out[i] = (int16_t)((int32_t)out[i] * gain / AUDIO_GAIN_ONE);
    }

    if (started) {
        uint32_t total = __atomic_load_n(&audio_stats.started_effects, __ATOMIC_RELAXED);
        __atomic_store_n(&audio_stats.started_effects, total + started, __ATOMIC_RELAXED);
    }
    uint32_t blocks = __atomic_load_n(&audio_stats.rendered_blocks, __ATOMIC_RELAXED);
    __atomic_store_n(&audio_stats.rendered_blocks, blocks + 1, __ATOMIC_RELAXED);
}
#endif

#endif
