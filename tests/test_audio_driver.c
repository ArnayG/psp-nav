/* SDL audio backend launch policy (review 4 #22): the dummy-driver override for muted / offline starts is
 * scoped to backend startup and the caller's SDL_AUDIODRIVER preference survives it. Never opens a real
 * device: every start runs on SDL's dummy driver or on the disk driver (which writes PCM to a file under
 * the build directory and is only used when explicitly requested). */
#include "../src/audio/audio_out.h"

#include <SDL.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_fail, g_pass;
#define CHECK(c, ...) do { if (c) g_pass++; else { g_fail++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static const char *driver(void) { const char *d = SDL_GetCurrentAudioDriver(); return d ? d : "(none)"; }
static const char *env(void) { const char *e = getenv("SDL_AUDIODRIVER"); return e ? e : "(unset)"; }

/* Wait (briefly) for the callback to render a block. */
static int rendered(void) {
    int i;
    for (i = 0; i < 100; i++) {
        if (audio_out_stats().rendered_blocks > 0) return 1;
        SDL_Delay(10);
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *disk_file = argc > 1 ? argv[1] : "build/test_audio_driver.raw";
    setenv("SDL_DISKAUDIOFILE", disk_file, 1);
    setenv("SDL_DISKAUDIODELAY", "1", 1);

    /* 1. A muted start mixes into dummy even though the caller prefers the disk driver ... */
    setenv("SDL_AUDIODRIVER", "disk", 1);
    setenv("PN_MUTE", "1", 1);
    CHECK(audio_out_start(SFX_RATE, AUDIO_OUT_DEFAULT) == 0, "muted start: %s", SDL_GetError());
    CHECK(!strcmp(driver(), "dummy"), "muted start uses dummy (got %s)", driver());
    CHECK(!strcmp(env(), "disk"), "muted start restores SDL_AUDIODRIVER=disk (got %s)", env());
    CHECK(rendered(), "muted start still renders blocks");
    audio_out_stop();

    /* ... and a later visible, unmuted start in the same process gets the caller's driver back. */
    unsetenv("PN_MUTE");
    CHECK(audio_out_start(SFX_RATE, AUDIO_OUT_DEFAULT) == 0, "visible start: %s", SDL_GetError());
    CHECK(!strcmp(driver(), "disk"), "visible restart uses the preferred disk driver (got %s)", driver());
    audio_out_stop();

    /* 2. Offline (hidden / headless) launch policy: dummy, preference kept. */
    CHECK(audio_out_start(SFX_RATE, AUDIO_OUT_OFFLINE) == 0, "offline start: %s", SDL_GetError());
    CHECK(!strcmp(driver(), "dummy"), "offline start uses dummy (got %s)", driver());
    CHECK(!strcmp(env(), "disk"), "offline start restores SDL_AUDIODRIVER (got %s)", env());
    audio_out_stop();

    /* 3. No preference at all: the override is removed again, not left as "dummy". */
    unsetenv("SDL_AUDIODRIVER");
    CHECK(audio_out_start(SFX_RATE, AUDIO_OUT_OFFLINE) == 0, "offline start, no preference: %s", SDL_GetError());
    CHECK(!strcmp(driver(), "dummy"), "offline start uses dummy (got %s)", driver());
    CHECK(getenv("SDL_AUDIODRIVER") == NULL, "SDL_AUDIODRIVER unset again (got %s)", env());
    audio_out_stop();

    /* 4. A non-muted audio-only start (no window, no GL context) is not silently forced onto dummy. */
    setenv("SDL_AUDIODRIVER", "disk", 1);
    CHECK(SDL_GL_GetCurrentWindow() == NULL, "no GL window in this process");
    CHECK(audio_out_start(SFX_RATE, AUDIO_OUT_DEFAULT) == 0, "audio-only start: %s", SDL_GetError());
    CHECK(!strcmp(driver(), "disk"), "audio-only start uses the requested driver (got %s)", driver());
    CHECK(snd_play(SFX_UI_CLICK, 1.0f, 0.0f, 0.0f) != SFX_INVALID_HANDLE, "audio-only start accepts plays");
    CHECK(rendered(), "audio-only start renders blocks");
    audio_out_stop();
    CHECK(!strcmp(env(), "disk"), "audio-only start leaves SDL_AUDIODRIVER alone (got %s)", env());

    remove(disk_file);
    printf("audio driver policy: %d passed, %d failed\n", g_pass, g_fail);
    return g_fail != 0;
}
