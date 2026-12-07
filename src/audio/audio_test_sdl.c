#include "audio_out.h"

#include <SDL.h>
#include <stdio.h>

int main(void)
{
    /* Force backend mute and use a device that cannot emit sound. */
    if (SDL_setenv("PN_MUTE", "1", 1) < 0 || SDL_setenv("SDL_AUDIODRIVER", "dummy", 1) < 0) {
        fputs("Could not configure muted SDL audio\n", stderr);
        return 1;
    }
    if (audio_out_start(SFX_RATE, AUDIO_OUT_OFFLINE) < 0) {
        fprintf(stderr, "Could not start SDL audio: %s\n", SDL_GetError());
        return 1;
    }

    unsigned requests = 0;
    int queued = 1;
    audio_out_set_volume(0.75f);
    for (int id = 0; id < SFX_COUNT; ++id) {
        int loop = id == SFX_BIKE_FREEWHEEL || id == SFX_ROPE_CREAK || id == SFX_JET_ENGINE;
        SfxHandle handle = snd_play((SfxId)id, 0.5f, 0.0f, loop ? 0.25f : 0.0f);
        ++requests;
        if (handle == SFX_INVALID_HANDLE) queued = 0;
        if (loop) {
            SDL_Delay(80);
            snd_loop_param(handle, 0.8f);
            SDL_Delay(80);
            snd_stop(handle);
        } else {
            SDL_Delay(160);
        }
    }
    ++requests;
    if (snd_play(SFX_FOOTSTEP, 0.5f, 0.0f, SFX_SURFACE_GRASS) == SFX_INVALID_HANDLE)
        queued = 0;
    SDL_Delay(1250);
    audio_out_stop();

    AudioOutStats stats = audio_out_stats();
    printf("Muted SDL audio: %lu blocks, %lu/%u effects started, %lu dropped commands\n",
           (unsigned long)stats.rendered_blocks, (unsigned long)stats.started_effects, requests,
           (unsigned long)stats.dropped_commands);
    return !queued || stats.rendered_blocks == 0 || stats.started_effects != requests ||
           stats.dropped_commands != 0;
}
