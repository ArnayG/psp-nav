#include "sfx.h"

#include <errno.h>
#include <fenv.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

enum { BLOCK = 1024, MAX_PEAK = 31860, TAIL = SFX_RATE / 10 };

typedef struct {
    const char *name;
    SfxId id;
    int duration_ms;
    float param;
} Example;

typedef struct {
    int peak, active, bursts, last_hit, frames;
    double squares;
} Stats;

static const Example examples[] = {
    {"bike_bell", SFX_BIKE_BELL, 680, 0},
    {"bike_freewheel", SFX_BIKE_FREEWHEEL, 0, 0.26f},
    {"footstep_concrete", SFX_FOOTSTEP, 185, SFX_SURFACE_CONCRETE},
    {"footstep_grass", SFX_FOOTSTEP, 185, SFX_SURFACE_GRASS},
    {"grapple_fire", SFX_GRAPPLE_FIRE, 320, 0},
    {"rope_creak", SFX_ROPE_CREAK, 0, 0.26f},
    {"landing", SFX_LANDING, 310, 0},
    {"tp_warp", SFX_TP_WARP, 850, 0},
    {"ui_click", SFX_UI_CLICK, 45, 0},
    {"ui_confirm", SFX_UI_CONFIRM, 190, 0},
    {"ui_back", SFX_UI_BACK, 145, 0},
    {"map_pin", SFX_MAP_PIN, 270, 0},
    {"jet_engine", SFX_JET_ENGINE, 0, 0.26f},
    {"airport_chime", SFX_AIRPORT_CHIME, 1250, 0},
    {"engine_v8", SFX_ENGINE_V8, 0, 0.26f},
    {"engine_diesel", SFX_ENGINE_DIESEL, 0, 0.26f},
    {"engine_electric", SFX_ENGINE_ELECTRIC, 0, 0.26f},
    {"tyre_screech", SFX_TYRE_SCREECH, 0, 0.26f},
    {"ball_bounce", SFX_BALL_BOUNCE, 230, 0},
    {"rim_clank", SFX_RIM_CLANK, 460, 0},
    {"swish", SFX_SWISH, 380, 0}
};

static void check(int condition, const char *name, const char *message)
{
    if (!condition) {
        fprintf(stderr, "%s: %s\n", name, message);
        exit(EXIT_FAILURE);
    }
}

static void render(int16_t *out, int frames, int channels, const char *name)
{
    const int bad = FE_INVALID | FE_DIVBYZERO | FE_OVERFLOW;
    check(feclearexcept(bad) == 0, name, "could not clear FP exceptions");
    sfx_render(out, frames, channels);
    check(!fetestexcept(bad), name, "invalid, divide-by-zero or overflow in synthesis");
    for (int i = 0; i < frames * channels; ++i)
        check(abs(out[i]) <= MAX_PEAK, name, "mix exceeded the PCM peak limit");
}

static void write_le(FILE *file, uint32_t value, int count)
{
    for (int i = 0; i < count; ++i) {
        fputc(value & 0xffu, file);
        value >>= 8;
    }
}

static FILE *open_wav(const char *name, int frames, int channels)
{
    char path[128];
    snprintf(path, sizeof path, "build/sfx/%s.wav", name);
    FILE *file = fopen(path, "wb");
    check(file != NULL, name, strerror(errno));

    const int stride = 2 * channels;
    const uint32_t bytes = (uint32_t)(frames * stride);
    fwrite("RIFF", 1, 4, file);
    write_le(file, 36 + bytes, 4);
    fwrite("WAVEfmt ", 1, 8, file);
    write_le(file, 16, 4);
    write_le(file, 1, 2);
    write_le(file, (uint32_t)channels, 2);
    write_le(file, SFX_RATE, 4);
    write_le(file, (uint32_t)(SFX_RATE * stride), 4);
    write_le(file, (uint32_t)stride, 2);
    write_le(file, 16, 2);
    fwrite("data", 1, 4, file);
    write_le(file, bytes, 4);
    return file;
}

static void write_pcm(FILE *file, const int16_t *samples, int count, const char *name)
{
    unsigned char bytes[2 * 2 * BLOCK];
    for (int i = 0; i < count; ++i) {
        uint16_t value = (uint16_t)samples[i];
        bytes[2 * i] = (unsigned char)value;
        bytes[2 * i + 1] = (unsigned char)(value >> 8);
    }
    check(fwrite(bytes, 2, (size_t)count, file) == (size_t)count, name, "WAV write failed");
}

static Stats render_part(FILE *file, int frames, int channels, const char *name)
{
    Stats stats = {0};
    stats.last_hit = -257;
    int16_t buffer[2 * BLOCK];
    while (frames > 0) {
        int count = frames < BLOCK ? frames : BLOCK;
        render(buffer, count, channels, name);
        if (file) write_pcm(file, buffer, count * channels, name);
        for (int i = 0; i < count; ++i) {
            int peak = 0;
            for (int c = 0; c < channels; ++c) {
                int sample = buffer[i * channels + c];
                if (abs(sample) > peak) peak = abs(sample);
                stats.squares += (double)sample * sample;
            }
            if (peak > stats.peak) stats.peak = peak;
            if (peak > 32) ++stats.active;
            if (peak > 1200) {
                if (stats.frames - stats.last_hit > 256) ++stats.bursts;
                stats.last_hit = stats.frames;
            }
            ++stats.frames;
        }
        frames -= count;
    }
    return stats;
}

static void check_example(const Example *example)
{
    const char *name = example->name;
    const int looping = example->duration_ms == 0;
    const int channels = looping ? 2 : 1;
    const int duration = looping ? 4 * SFX_RATE : example->duration_ms * SFX_RATE / 1000;

    check(sfx_init(SFX_RATE) == 0, name, "44100 Hz init failed");
    SfxHandle voice = sfx_play(example->id, 1.0f, 0.0f, example->param);
    check(voice != SFX_INVALID_HANDLE, name, "voice could not be started");
    FILE *file = open_wav(name, duration + TAIL, channels);

    Stats effect;
    if (looping) {
        Stats low = render_part(file, duration / 2, channels, name);
        sfx_set_loop_param(voice, 0.93f);
        effect = render_part(file, duration / 2, channels, name);
        check(low.peak > 300 && effect.squares > 2.0 * low.squares,
              name, "loop parameter did not raise the level");
        if (example->id == SFX_BIKE_FREEWHEEL)
            check(effect.bursts > low.bursts + 25, name, "speed did not raise the tick cadence");
        sfx_stop(voice);
        Stats fade = render_part(file, BLOCK / 2, channels, name);
        check(fade.peak > 0 || example->id == SFX_BIKE_FREEWHEEL,
              name, "voice stopped without fading");
    } else {
        effect = render_part(file, duration, channels, name);
        check(effect.active > duration / 10, name, "one-shot ended early");
    }
    check(effect.peak > 1000, name, "effect is too quiet");

    const int padding = looping ? TAIL - BLOCK / 2 : TAIL;
    check(render_part(file, padding, channels, name).peak == 0,
          name, "voice outlasted its scheduled end");
    check(fclose(file) == 0, name, "WAV close failed");
    const int milliseconds = (duration * 1000 + SFX_RATE / 2) / SFX_RATE;
    printf("%-18s %4d ms  peak %5d\n", name, milliseconds, effect.peak);

    if (example->id == SFX_BIKE_FREEWHEEL) {
        SfxHandle rest = sfx_play(SFX_BIKE_FREEWHEEL, 1, 0, 0);
        check(rest != SFX_INVALID_HANDLE, name, "could not start at rest");
        check(render_part(NULL, SFX_RATE / 2, 1, name).peak == 0,
              name, "freewheel produced ticks at rest");
    }
}

static void check_mixer(void)
{
    const char *name = "mixer";
    int16_t mono[BLOCK], stereo[2 * BLOCK];
    check(sfx_play(SFX_UI_BACK, 1, 0, 0) == SFX_INVALID_HANDLE, name, "play before init");
    check(render_part(NULL, BLOCK, 1, name).peak == 0, name, "uninitialized mixer was audible");
    check(sfx_init(48000) == -1, name, "accepted wrong sample rate");
    check(sfx_init(SFX_RATE) == 0, name, "init failed");
    check(sfx_play(SFX_COUNT, 1, 0, 0) == SFX_INVALID_HANDLE, name, "accepted invalid id");

    SfxHandle old = sfx_play(SFX_UI_BACK, 1, -1, 0);
    render(stereo, BLOCK, 2, name);
    check(sfx_init(SFX_RATE) == 0, name, "reset failed");
    SfxHandle current = sfx_play(SFX_UI_BACK, 1, 1, 0);
    check(old != SFX_INVALID_HANDLE && current != SFX_INVALID_HANDLE && old != current,
          name, "reset reused a handle");
    sfx_stop(old);
    render(mono, BLOCK, 1, name);
    int peak = 0;
    for (int i = 0; i < BLOCK; ++i) {
        check(stereo[2 * i] == mono[i] && stereo[2 * i + 1] == 0,
              name, "mono or hard-left pan incorrect");
        if (abs(mono[i]) > peak) peak = abs(mono[i]);
    }
    check(peak > 1000, name, "mono voice is too quiet");
    check(sfx_init(SFX_RATE) == 0, name, "reset failed");
    check(sfx_play(SFX_UI_BACK, 1, INFINITY, 0) != SFX_INVALID_HANDLE,
          name, "hard-right voice failed");
    render(stereo, BLOCK, 2, name);
    for (int i = 0; i < BLOCK; ++i)
        check(stereo[2 * i] == 0 && stereo[2 * i + 1] == mono[i],
              name, "hard-right pan incorrect");

    check(sfx_init(SFX_RATE) == 0, name, "reset failed");
    for (int i = 0; i < SFX_MAX_VOICES; ++i)
        check(sfx_play(SFX_BIKE_BELL, INFINITY, NAN, NAN) != SFX_INVALID_HANDLE,
              name, "could not fill all voice slots");
    check(sfx_play(SFX_BIKE_BELL, 1, 0, 0) == SFX_INVALID_HANDLE, name, "accepted ninth voice");
    check(render_part(NULL, SFX_RATE, 2, name).peak > 26000,
          name, "full mix did not exercise the limiter");
    check(sfx_play(SFX_UI_BACK, 1, 0, 0) != SFX_INVALID_HANDLE,
          name, "expired one-shots did not free their slots");
}

static void check_long_loops(void)
{
    const char *name = "loop stress";
    const SfxId ids[] = {SFX_JET_ENGINE, SFX_ROPE_CREAK, SFX_BIKE_FREEWHEEL};
    SfxHandle voices[SFX_MAX_VOICES];

    check(sfx_init(SFX_RATE) == 0, name, "reset failed");
    for (int i = 0; i < SFX_MAX_VOICES; ++i) {
        voices[i] = sfx_play(ids[i % 3], 1, 0, 0);
        check(voices[i] != SFX_INVALID_HANDLE, name, "could not start all loops");
    }

    for (int second = 0; second < 30; ++second) {
        float target = second % 3 == 0 ? 1.0f : second % 3 == 1 ? NAN : -INFINITY;
        for (int i = 0; i < SFX_MAX_VOICES; ++i) sfx_set_loop_param(voices[i], target);
        Stats stats = render_part(NULL, SFX_RATE, 2, name);
        check(stats.peak > 1000 && stats.active > SFX_RATE / 2,
              name, "loops did not sustain bounded, audible output");
    }

    for (int i = 0; i < SFX_MAX_VOICES; ++i) sfx_stop(voices[i]);
    render_part(NULL, BLOCK / 2, 1, name);
    check(render_part(NULL, BLOCK, 1, name).peak == 0, name, "stopped loops remained audible");
    for (int i = 0; i < SFX_MAX_VOICES; ++i)
        check(sfx_play(ids[i % 3], 1, 0, 1) != SFX_INVALID_HANDLE,
              name, "stopped loops did not free their slots");
}

int main(void)
{
    check(mkdir("build", 0777) == 0 || errno == EEXIST, "build", "mkdir failed");
    check(mkdir("build/sfx", 0777) == 0 || errno == EEXIST, "build/sfx", "mkdir failed");

    check_mixer();
    for (size_t i = 0; i < sizeof examples / sizeof examples[0]; ++i)
        check_example(&examples[i]);
    check_long_loops();
    puts("SFX checks passed. WAV files are in build/sfx/.");
    return EXIT_SUCCESS;
}
