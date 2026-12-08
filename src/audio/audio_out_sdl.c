#define PN_AUDIO_OUT_IMPLEMENTATION
static void audio_trace_play(int id);
#define AUDIO_OUT_TRACE_PLAY(id) audio_trace_play((int)(id))
#include "audio_out.h"

#include <SDL.h>
#include <stdlib.h>
#include <stdio.h>

/* PN_SND_LOG=<file>: one "play <name>" line per play request, for headless audio-cue checks
 * (Makefile.desktop audiotest). Off unless the variable is set. */
static void audio_trace_play(int id)
{
    static const char *const names[SFX_COUNT] = {
        "bike_bell", "bike_freewheel", "footstep", "grapple_fire", "rope_creak", "landing", "tp_warp",
        "ui_click", "ui_confirm", "ui_back", "map_pin", "jet_engine", "airport_chime", "engine_v8",
        "engine_diesel", "engine_electric", "tyre_screech", "ball_bounce", "rim_clank", "swish",
        "splash", "swim_stroke"
    };
    static FILE *log;
    static int opened;
    if (!opened) {
        const char *path = getenv("PN_SND_LOG");
        opened = 1;
        if (path && *path) log = fopen(path, "w");
    }
    if (!log) return;
    fprintf(log, "play %s\n", id >= 0 && id < SFX_COUNT && names[id] ? names[id] : "?");
    fflush(log);
}

static SDL_AudioDeviceID audio_device;
static int audio_muted;

static void audio_callback(void *userdata, Uint8 *stream, int len)
{
    (void)userdata;
    const int frame_bytes = AUDIO_CHANNELS * (int)sizeof(int16_t);
    int frames = len / frame_bytes;
    if (frames > 0) audio_render((int16_t *)stream, frames, audio_muted);
    if (len % frame_bytes)
        memset(stream + frames * frame_bytes, 0, (size_t)(len % frame_bytes));
}

/* SDL reads SDL_AUDIODRIVER when the audio subsystem initialises. Override it for that call only and put
 * the caller's preference (or its absence) back afterwards, so a later start in the same process sees
 * exactly what the caller set. */
static int init_audio_subsystem(int dummy)
{
    char saved[64];
    const char *prev;
    int had_prev = 0, rc;
    if (!dummy) return SDL_InitSubSystem(SDL_INIT_AUDIO);
    prev = SDL_getenv("SDL_AUDIODRIVER");
    if (prev) {
        if (strlen(prev) >= sizeof saved) return -1;   /* cannot restore it faithfully: refuse */
        memcpy(saved, prev, strlen(prev) + 1);
        had_prev = 1;
    }
    if (setenv("SDL_AUDIODRIVER", "dummy", 1) != 0) return -1;
    rc = SDL_InitSubSystem(SDL_INIT_AUDIO);
    if (had_prev) setenv("SDL_AUDIODRIVER", saved, 1);
    else unsetenv("SDL_AUDIODRIVER");
    return rc;
}

int audio_out_start(int rate, int flags)
{
    if (rate != SFX_RATE) return -1;
    if (audio_device) return 0;
    if (audio_prepare(rate) < 0) return -1;

    /* Muted, hidden-window and headless runs (screenshots, autotests, agents) never open a real
     * CoreAudio device. Hundreds of those runs, some killed mid-flight, piled up client state in
     * coreaudiod and made it grow without bound. They mix into SDL's dummy driver instead. The
     * caller decides (AUDIO_OUT_OFFLINE, its launch policy); PN_MUTE=1 forces it as well. */
    const char *mute = SDL_getenv("PN_MUTE");
    audio_muted = mute && strcmp(mute, "1") == 0;
    int dummy = audio_muted || (flags & AUDIO_OUT_OFFLINE);
    if (SDL_getenv("PN_AUDIO_DEBUG")) SDL_Log("audio driver request: %s", dummy ? "dummy" : "default");

    if (init_audio_subsystem(dummy) < 0) return -1;

    SDL_AudioSpec want = {0};
    want.freq = rate;
    want.format = AUDIO_S16SYS;
    want.channels = AUDIO_CHANNELS;
    want.samples = AUDIO_FRAMES;
    want.callback = audio_callback;
    audio_device = SDL_OpenAudioDevice(NULL, 0, &want, NULL, 0);
    if (!audio_device) {
        SDL_QuitSubSystem(SDL_INIT_AUDIO);
        return -1;
    }

    __atomic_store_n(&audio_active, 1, __ATOMIC_RELEASE);
    SDL_PauseAudioDevice(audio_device, 0);
    return 0;
}

void audio_out_stop(void)
{
    if (!audio_device) return;
    __atomic_store_n(&audio_active, 0, __ATOMIC_RELEASE);
    SDL_CloseAudioDevice(audio_device);
    audio_device = 0;
    SDL_QuitSubSystem(SDL_INIT_AUDIO);
}
