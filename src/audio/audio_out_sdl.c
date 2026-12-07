#define PN_AUDIO_OUT_IMPLEMENTATION
#include "audio_out.h"

#include <SDL.h>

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

int audio_out_start(int rate)
{
    if (rate != SFX_RATE) return -1;
    if (audio_device) return 0;
    if (audio_prepare(rate) < 0) return -1;

    /* Muted, hidden-window and headless runs (screenshots, autotests, agents) never open a real
     * CoreAudio device. Hundreds of those runs, some killed mid-flight, piled up client state in
     * coreaudiod and made it grow without bound. They mix into SDL's dummy driver instead. */
    const char *mute = SDL_getenv("PN_MUTE");
    audio_muted = mute && strcmp(mute, "1") == 0;
    SDL_Window *win = SDL_GL_GetCurrentWindow();
    int offscreen = !win || (SDL_GetWindowFlags(win) & SDL_WINDOW_HIDDEN);
    if (audio_muted || offscreen) SDL_setenv("SDL_AUDIODRIVER", "dummy", 1);
    if (SDL_getenv("PN_AUDIO_DEBUG")) SDL_Log("audio driver request: %s", (audio_muted || offscreen) ? "dummy" : "default");

    if (SDL_InitSubSystem(SDL_INIT_AUDIO) < 0) return -1;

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
