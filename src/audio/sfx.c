#include "sfx.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

enum { SINE_SIZE = 256, ATTACK = 128, RELEASE = 512, TICK_LENGTH = 320 };

typedef struct {
    SfxHandle handle;
    SfxId id;
    int age, length, stop_left, tick_left;
    float inv_length;
    float vol, left, right;
    float param, target;
    float phase[3];
    float low, high;
    uint32_t noise;
} Voice;

/* Zero length denotes a continuous voice. */
static const int duration_ms[SFX_COUNT] = {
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

static Voice voices[SFX_MAX_VOICES];
static float sine[SINE_SIZE + 1];
static SfxHandle next_handle;
static int ready;

static float clamp(float value, float lo, float hi, float fallback)
{
    if (isnan(value)) return fallback;
    if (value < lo) return lo;
    if (value > hi) return hi;
    return value;
}

static float square(float x)
{
    return x * x;
}

static float advance(float *phase, float hz)
{
    float next = *phase + hz * (1.0f / SFX_RATE);
    if (next >= 1.0f) next -= 1.0f;
    *phase = next;
    return next;
}

static float tone(Voice *v, int osc, float hz)
{
    float position = advance(&v->phase[osc], hz) * SINE_SIZE;
    int i = (int)position;
    return sine[i] + (position - i) * (sine[i + 1] - sine[i]);
}

static float noise(Voice *v)
{
    uint32_t n = v->noise;
    n ^= n << 13;
    n ^= n >> 17;
    n ^= n << 5;
    v->noise = n;
    return ((int)(n >> 16) - 32768) * (1.0f / 32768.0f);
}

static float lowpass(float *state, float input, float amount)
{
    *state += amount * (input - *state);
    return *state;
}

static float freewheel(Voice *v)
{
    float speed = v->param;
    float previous = v->phase[2];
    if (speed < 0.002f) {
        v->phase[2] = 0.0f;
        v->tick_left = 0;
        return 0.0f;
    }
    if (advance(&v->phase[2], 4.0f + 40.0f * speed) < previous || previous == 0.0f)
        v->tick_left = TICK_LENGTH;
    if (!v->tick_left) return 0.0f;

    float tail = v->tick_left-- * (1.0f / TICK_LENGTH);
    float grit = noise(v);
    return 0.60f * speed * square(tail) *
           (0.62f * tone(v, 0, 2350.0f + 550.0f * speed) + 0.38f * grit);
}

static float rope(Voice *v)
{
    float tension = v->param;
    float flex = tone(v, 2, 1.8f + 4.0f * tension);
    float rub = tone(v, 0, 100.0f + 180.0f * tension + 32.0f * flex);
    float overtone = tone(v, 1, 310.0f + 420.0f * tension + 75.0f * flex);
    float grit = lowpass(&v->low, noise(v), 0.19f);
    return tension * square(0.52f + 0.48f * flex) *
           (0.30f * rub + 0.13f * overtone + 0.28f * grit);
}

static float jet(Voice *v)
{
    float throttle = v->param;
    float hiss = noise(v);
    float rumble = lowpass(&v->low, hiss, 0.020f + 0.045f * throttle);
    float air = lowpass(&v->high, hiss, 0.24f);
    float fan = tone(v, 0, 49.0f + 105.0f * throttle);
    float turbine = tone(v, 1, 215.0f + 680.0f * throttle);
    float flutter = tone(v, 2, 5.0f + 7.0f * throttle);
    return (0.40f + 0.60f * throttle) *
           (0.62f * rumble + 0.25f * (air - rumble) +
            (0.16f + 0.04f * flutter) * fan + (0.03f + 0.10f * throttle) * turbine);
}

/* Engines: param is the rev range. phase[0] is the crank (one cycle per firing pair), phase[1] a
 * harmonic, phase[2] a slow wobble; low/high are filter states. */
static float v8(Voice *v)
{
    float rpm = v->param;
    float fire = 43.0f + 400.0f * rpm;                   /* 650..6600 rpm, four firings per rev */
    float crank = advance(&v->phase[0], fire * 0.5f);    /* two firings per crank-phase cycle */
    float lump = crank < 0.5f ? 1.0f : 0.62f;            /* cross-plane burble: uneven pairs */
    float body = tone(v, 1, fire) * lump + 0.55f * tone(v, 2, fire * 0.5f) * (1.0f - 0.6f * rpm);
    float bark = square(1.0f - (crank < 0.5f ? crank : crank - 0.5f) * 2.0f);   /* each firing's bang */
    float rasp = lowpass(&v->low, noise(v), 0.10f + 0.45f * rpm) * bark;
    float growl = lowpass(&v->high, body + 0.9f * rasp, 0.16f + 0.5f * rpm);
    return (0.30f + 0.32f * rpm) * (0.95f * growl + 0.25f * rasp);
}

static float diesel(Voice *v)
{
    float rpm = v->param;
    float fire = 25.0f + 140.0f * rpm;                   /* 750..5000 rpm, four-cylinder */
    float crank = advance(&v->phase[0], fire);
    float knock = square(square(1.0f - crank));          /* sharp combustion clatter per firing */
    float clatter = (noise(v) - lowpass(&v->high, noise(v), 0.3f)) * knock;
    float drone = lowpass(&v->low, tone(v, 1, fire) + 0.5f * tone(v, 2, fire * 2.0f), 0.25f);
    return (0.40f + 0.35f * rpm) * (0.55f * drone + (0.55f - 0.25f * rpm) * clatter);
}

static float electric(Voice *v)
{
    float spd = v->param;
    float whine = tone(v, 0, 180.0f + 2600.0f * spd);
    float inverter = tone(v, 1, 520.0f + 5200.0f * spd);
    float road = lowpass(&v->low, noise(v), 0.03f + 0.10f * spd);
    return spd * (0.32f * whine + 0.06f * inverter) + (0.04f + 0.30f * spd) * road;
}

static float screech(Voice *v)
{
    float slide = v->param;
    if (slide < 0.002f) return 0.0f;
    /* band-limited squeal: a wavering ~1 kHz tone through a rough noise band */
    float wobble = tone(v, 2, 7.0f + 5.0f * slide);
    float squeal = tone(v, 0, 900.0f + 350.0f * slide + 60.0f * wobble);
    float hiss = noise(v);
    float band = lowpass(&v->low, hiss, 0.45f) - lowpass(&v->high, hiss, 0.08f);
    return slide * (0.30f * squeal * (0.7f + 0.3f * wobble) + 0.55f * band);
}

static float note(Voice *v, int osc, float elapsed, float duration, float hz)
{
    if (elapsed <= 0.0f || elapsed >= duration) return 0.0f;
    float attack = elapsed < 0.008f ? elapsed * 125.0f : 1.0f;
    return attack * square(1.0f - elapsed / duration) * tone(v, osc, hz);
}

static float one_shot(Voice *v)
{
    float t = v->age * v->inv_length;
    float tail = 1.0f - t;
    float elapsed = v->age * (1.0f / SFX_RATE);

    switch (v->id) {
    case SFX_BIKE_BELL: {
        float ring = tone(v, 0, 1480.0f);
        float partial = tone(v, 1, 2517.0f);
        float strike = tone(v, 2, 3920.0f);
        return tail * tail * (0.55f * ring + tail * (0.22f * partial +
                                                    0.16f * tail * tail * strike));
    }
    case SFX_FOOTSTEP: {
        float grit = noise(v);
        if (v->param >= 0.5f) {
            float rustle = lowpass(&v->low, grit, 0.17f);
            float scuff = tone(v, 0, 62.0f + 34.0f * tail);
            float heel_to_toe = tone(v, 1, 11.0f);
            return tail * (0.29f * tail * scuff +
                           (0.34f + 0.26f * heel_to_toe) * rustle);
        }
        float body = tone(v, 0, 85.0f + 100.0f * tail * tail);
        float heel = lowpass(&v->low, grit, 0.42f);
        return tail * tail * (0.48f * body + 0.36f * tail * heel);
    }
    case SFX_GRAPPLE_FIRE: {
        float grit = noise(v);
        float air = lowpass(&v->low, grit, 0.13f + 0.36f * tail);
        float zip = tone(v, 0, 340.0f + 1450.0f * tail * tail);
        float delay = elapsed - 0.105f;
        float snap = note(v, 1, delay, 0.10f, 2300.0f);
        float crack = 0.0f;
        if (delay > 0.0f && delay < 0.020f) {
            float attack = delay < 0.001f ? delay * 1000.0f : 1.0f;
            crack = attack * square(1.0f - delay * 50.0f) * (grit - air);
        }
        return 2.8f * t * tail * tail * (air + 0.25f * zip) + 0.60f * snap + 0.44f * crack;
    }
    case SFX_LANDING: {
        float thud = tone(v, 0, 42.0f + 120.0f * tail * tail * tail);
        float dirt = lowpass(&v->low, noise(v), 0.13f);
        return tail * tail * (0.69f * thud + 0.35f * tail * dirt);
    }
    case SFX_TP_WARP: {
        float grit = noise(v);
        float air = lowpass(&v->low, grit, 0.10f + 0.60f * t);
        float sweep = tone(v, 0, 160.0f + 1850.0f * t * t);
        float shimmer = tone(v, 1, 253.0f + 2910.0f * t * t);
        return 3.5f * t * tail * (0.58f * air + 0.25f * sweep + 0.15f * shimmer);
    }
    case SFX_UI_CLICK:
        return tail * tail * (0.55f * tone(v, 0, 1050.0f + 400.0f * tail) +
                             0.19f * tail * noise(v));
    case SFX_UI_CONFIRM: {
        float first = note(v, 0, elapsed, 0.11f, 660.0f);
        float second = note(v, 1, elapsed - 0.060f, 0.13f, 990.0f);
        return 0.57f * first + 0.60f * second;
    }
    case SFX_UI_BACK:
        return 0.61f * tail * tail * tone(v, 0, 340.0f + 480.0f * tail * tail);
    case SFX_MAP_PIN: {
        float drop = tone(v, 0, 122.0f + 1020.0f * tail * tail * tail);
        float glint = note(v, 1, elapsed - 0.045f, 0.20f, 1730.0f);
        return 0.61f * tail * tail * drop + 0.28f * glint;
    }
    case SFX_AIRPORT_CHIME: {
        float first = note(v, 0, elapsed, 0.59f, 784.0f);
        float second = note(v, 1, elapsed - 0.23f, 0.66f, 659.25f);
        float third = note(v, 2, elapsed - 0.47f, 0.78f, 523.25f);
        return 0.52f * first + 0.52f * second + 0.55f * third;
    }
    case SFX_BALL_BOUNCE: {   /* hollow rubber thump with a short body ring */
        float thump = tone(v, 0, 88.0f + 190.0f * tail * tail * tail);
        float body = tone(v, 1, 310.0f);
        float slap = lowpass(&v->low, noise(v), 0.35f);
        return tail * tail * (0.62f * thump + 0.16f * tail * tail * body + 0.30f * tail * tail * tail * slap);
    }
    case SFX_RIM_CLANK: {     /* inharmonic steel partials over a sharp strike */
        float a = tone(v, 0, 523.0f), b = tone(v, 1, 1307.0f), c = tone(v, 2, 2141.0f);
        float strike = elapsed < 0.012f ? (1.0f - elapsed * 83.0f) * noise(v) : 0.0f;
        return tail * tail * (0.30f * a + 0.24f * tail * b + 0.18f * tail * tail * c) + 0.42f * strike;
    }
    case SFX_SWISH: {         /* band-limited air through the net, swelling then fading */
        float grit = noise(v);
        float low = lowpass(&v->low, grit, 0.22f);
        float band = lowpass(&v->high, grit - low, 0.45f);
        return 5.6f * t * tail * tail * band;
    }
    case SFX_SPLASH: {        /* a soft plunge: low thump, then a fizzing wash of filtered noise */
        float grit = noise(v), size = 0.45f + 0.55f * v->param;
        float plunge = tone(v, 0, 70.0f + 160.0f * tail * tail * tail);
        float wash = lowpass(&v->low, grit, 0.10f + 0.30f * tail * size);
        float fizz = lowpass(&v->high, grit - wash, 0.5f);
        return size * (0.45f * tail * tail * tail * plunge + 1.4f * (t < 0.08f ? t * 12.5f : 1.0f) * tail * tail * wash +
                       0.25f * tail * tail * tail * fizz);
    }
    case SFX_SWIM_STROKE: {   /* water swept by an arm: a slow swell of low, soft noise */
        float grit = noise(v);
        float swell = t < 0.35f ? t / 0.35f : tail / 0.65f;
        float wash = lowpass(&v->low, grit, 0.05f + 0.06f * swell);
        float drip = lowpass(&v->high, grit - wash, 0.3f);
        return swell * swell * (1.6f * wash + 0.10f * drip);
    }
    default:
        return 0.0f;
    }
}

static float voice_sample(Voice *v)
{
    float signal;
    if (v->length) {
        signal = one_shot(v);
    } else {
        float delta = v->target - v->param;
        /* About 23 ms per time constant. Snap tiny differences to avoid denormals. */
        v->param += (delta > -0.00001f && delta < 0.00001f) ? delta : 0.001f * delta;
        switch (v->id) {
        case SFX_BIKE_FREEWHEEL: signal = freewheel(v); break;
        case SFX_ROPE_CREAK: signal = rope(v); break;
        case SFX_JET_ENGINE: signal = jet(v); break;
        case SFX_ENGINE_V8: signal = v8(v); break;
        case SFX_ENGINE_DIESEL: signal = diesel(v); break;
        case SFX_ENGINE_ELECTRIC: signal = electric(v); break;
        case SFX_TYRE_SCREECH: signal = screech(v); break;
        default: signal = 0.0f; break;
        }
    }

    float envelope = 1.0f;
    if (v->age < ATTACK) envelope = v->age * (1.0f / ATTACK);
    if (v->length || v->age < ATTACK) ++v->age;
    int left = v->length ? v->length - v->age : RELEASE;
    if (v->stop_left && --v->stop_left < left) left = v->stop_left;
    if (left < RELEASE) envelope *= left * (1.0f / RELEASE);
    if (left == 0) v->handle = SFX_INVALID_HANDLE;
    return signal * envelope;
}

static int16_t pcm(float sample)
{
    /* Soft knee at 75%, with an asymptote below full scale. */
    if (sample > 0.75f) {
        float excess = sample - 0.75f;
        sample = 0.75f + excess / (1.0f + 4.5f * excess);
    } else if (sample < -0.75f) {
        float excess = -0.75f - sample;
        sample = -0.75f - excess / (1.0f + 4.5f * excess);
    }
    return (int16_t)(sample * 32767.0f);
}

static Voice *find_voice(SfxHandle handle)
{
    if (handle != SFX_INVALID_HANDLE) {
        for (int i = 0; i < SFX_MAX_VOICES; ++i)
            if (voices[i].handle == handle) return &voices[i];
    }
    return NULL;
}

int sfx_init(int rate)
{
    if (rate != SFX_RATE) return -1;

    if (!ready) {
        for (int i = 0; i < SINE_SIZE; ++i)
            sine[i] = sinf(i * (6.283185307179586f / SINE_SIZE));
        sine[SINE_SIZE] = sine[0];
        ready = 1;
    }
    memset(voices, 0, sizeof voices);
    return 0;
}

SfxHandle sfx_play(SfxId id, float vol, float pan, float param)
{
    if (!ready || (unsigned)id >= SFX_COUNT) return SFX_INVALID_HANDLE;
    for (int i = 0; i < SFX_MAX_VOICES; ++i) {
        Voice *v = &voices[i];
        if (v->handle != SFX_INVALID_HANDLE) continue;

        do {
            ++next_handle;
        } while (next_handle == SFX_INVALID_HANDLE || find_voice(next_handle));

        *v = (Voice){0};
        v->handle = next_handle;
        v->id = id;
        v->length = duration_ms[id] * SFX_RATE / 1000;
        if (v->length) v->inv_length = 1.0f / v->length;
        v->param = v->target = clamp(param, 0.0f, 1.0f, 0.0f);
        v->vol = clamp(vol, 0.0f, 1.0f, 0.0f);
        pan = clamp(pan, -1.0f, 1.0f, 0.0f);
        v->left = v->vol * (pan > 0.0f ? 1.0f - pan : 1.0f);
        v->right = v->vol * (pan < 0.0f ? 1.0f + pan : 1.0f);
        v->noise = next_handle * UINT32_C(2654435761);
        return v->handle;
    }
    return SFX_INVALID_HANDLE;
}

void sfx_set_loop_param(SfxHandle handle, float param)
{
    Voice *v = find_voice(handle);
    if (v && !v->length) v->target = clamp(param, 0.0f, 1.0f, 0.0f);
}

void sfx_stop(SfxHandle handle)
{
    Voice *v = find_voice(handle);
    if (v && !v->stop_left) v->stop_left = RELEASE;
}

void sfx_render(int16_t *out, int frames, int channels)
{
    if (!out || frames <= 0 || (channels != 1 && channels != 2)) return;

    Voice *active[SFX_MAX_VOICES];
    int count = 0;
    for (int i = 0; i < SFX_MAX_VOICES; ++i)
        if (voices[i].handle != SFX_INVALID_HANDLE) active[count++] = &voices[i];

    for (int frame = 0; frame < frames; ++frame) {
        float left = 0.0f, right = 0.0f;
        for (int i = 0; i < count;) {
            Voice *v = active[i];
            float value = voice_sample(v);
            if (channels == 2) {
                left += value * v->left;
                right += value * v->right;
            } else {
                left += value * v->vol;
            }

            if (v->handle != SFX_INVALID_HANDLE) {
                ++i;
            } else {
                --count;
                /* Keep mixing order independent of the caller's block size. */
                for (int j = i; j < count; ++j) active[j] = active[j + 1];
            }
        }
        *out++ = pcm(left);
        if (channels == 2) *out++ = pcm(right);
        if (!count) {
            size_t remaining = (size_t)(frames - frame - 1) * (size_t)channels;
            if (remaining) memset(out, 0, remaining * sizeof *out);
            break;
        }
    }
}
