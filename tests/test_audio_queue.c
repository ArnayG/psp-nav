#define PN_AUDIO_OUT_IMPLEMENTATION
#include "../src/audio/audio_out.h"
#include <stdio.h>

static int check(int ok, const char *message)
{
    if (!ok) fprintf(stderr, "FAIL audio queue: %s\n", message);
    return !ok;
}

int main(void)
{
    int16_t samples[AUDIO_FRAMES * AUDIO_CHANNELS];
    int i, failed = 0;
    SfxHandle old, queued, next;
    if (audio_prepare(SFX_RATE) < 0) return 1;
    __atomic_store_n(&audio_active, 1, __ATOMIC_RELEASE);

    old = snd_play(SFX_JET_ENGINE, 1, 0, 0.65f);
    audio_render(samples, AUDIO_FRAMES, 0);
    failed += check(old && audio_out_stats().started_effects == 1, "flight loop starts");
    queued = snd_play(SFX_TYRE_SCREECH, 1, 0, 1);
    for (i = 1; i < AUDIO_QUEUE_CAPACITY; i++) snd_loop_param(old, 0.5f);
    failed += check(queued && !snd_play(SFX_UI_CLICK, 1, 0, 0), "stalled consumer fills the command queue");
    snd_stop(old);       /* leave the flight while the audio callback is stalled */
    snd_stop(queued);    /* gameplay can cancel a loop before its first callback too */
    audio_render(samples, AUDIO_FRAMES, 0);
    audio_render(samples, AUDIO_FRAMES, 0);
    for (i = 0; i < AUDIO_FRAMES * AUDIO_CHANNELS && !samples[i]; i++) {}
    failed += check(i == AUDIO_FRAMES * AUDIO_CHANNELS &&
                    audio_out_stats().started_effects == 1, "playing and queued loops are stopped after the mode change");

    next = snd_play(SFX_ENGINE_DIESEL, 1, 0, 0.65f);
    snd_stop(old);
    audio_render(samples, AUDIO_FRAMES, 0);
    failed += check(next && audio_out_stats().started_effects == 2, "stale stop leaves the next engine alone");
    snd_stop(next);
    audio_render(samples, AUDIO_FRAMES, 0);
    if (!failed) puts("Audio queue: 4 passed, 0 failed");
    return failed != 0;
}
