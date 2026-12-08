# Procedural sound effects

`sfx.c` mixes up to eight procedural voices into signed, native-endian 16-bit PCM at 44,100 Hz. The mixer keeps its state in fixed-size storage. It builds a sine table once and uses interpolated lookups, per-voice noise generators, and simple filters while rendering. A soft limiter keeps overlapping effects below full scale.

## API

Include `sfx.h` and compile `sfx.c` into the game. Link with `-lm`.

- `sfx_init(SFX_RATE)` initializes or resets the mixer and returns 0. Other rates return -1.
- `sfx_play(id, vol, pan, param)` starts an effect and returns its opaque handle. Volume ranges from 0 (silent) to 1 (full). Pan ranges from -1 (left) to +1 (right). At center both channels have full gain. The mixer clamps these values and the parameter to their documented ranges. NaN uses 0. A play request returns `SFX_INVALID_HANDLE` if the mixer is uninitialized, the ID is invalid, or all eight slots are in use.
- `sfx_set_loop_param(handle, param)` changes a loop's target. Changes are smoothed over successive samples. One-shots and expired handles ignore updates.
- `sfx_stop(handle)` fades the voice out within 512 frames, about 12 ms. One-shots release their slots automatically. Calls with expired or zero handles have no effect. Keep one handle per sound source that needs a continuous loop.
- `sfx_render(out, frames, channels)` overwrites `frames * channels` samples, including silence. Stereo output is interleaved left/right. Mono uses the full voice volume regardless of pan. The caller provides the buffer. Serialize all mixer calls with rendering.

## Effects

Pass 0 for parameters marked with a dash. Loop controls are normalized to 0–1.

| Effect ID | Duration | Parameter | Synthesis |
| --- | --- | --- | --- |
| `SFX_BIKE_BELL` | 680 ms | — | Three inharmonic sine partials. The upper partials decay faster, leaving the pitched ring after the strike. |
| `SFX_BIKE_FREEWHEEL` | Loop | Speed | A ratchet emits short bursts of bright tone and noise. Higher speeds raise the cadence up to 44 ticks per second and make each tick louder and brighter. At rest the loop is silent. |
| `SFX_FOOTSTEP` | 185 ms | `SFX_SURFACE_CONCRETE` or `SFX_SURFACE_GRASS` | Concrete uses a descending heel-impact tone with a short, bright scrape. Grass uses a softer low scuff and modulated, filtered noise for the rustle. |
| `SFX_GRAPPLE_FIRE` | 320 ms | — | Swept noise and a downward zip build the launch whoosh. A delayed high snap marks the line firing out. |
| `SFX_ROPE_CREAK` | Loop | Tension | Two rubbing tones bend in pitch while filtered grit adds texture. Higher tension raises the pitch, loudness, and rate of the flexing pulses. The loop is silent at zero tension. |
| `SFX_LANDING` | 310 ms | — | A fast pitch drop into a low tone gives the impact weight. A short filtered-noise transient adds ground texture. |
| `SFX_TP_WARP` | 850 ms | — | Rising tone sweeps and progressively brighter noise swell together and fade out on arrival. |
| `SFX_UI_CLICK` | 45 ms | — | A short descending tone with a small burst of noise. |
| `SFX_UI_CONFIRM` | 190 ms | — | Two overlapping notes at 660 Hz and 990 Hz form an ascending confirmation. |
| `SFX_UI_BACK` | 145 ms | — | A single downward glide with a quick decay. |
| `SFX_MAP_PIN` | 270 ms | — | A fast downward pitch sweep lands on a low tone, with a delayed high glint. |
| `SFX_JET_ENGINE` | Loop | Throttle | Filtered noise supplies rumble and airflow. A fluttering fan and a higher turbine tone rise in pitch and level with throttle. The engine keeps an audible idle at zero. |
| `SFX_AIRPORT_CHIME` | 1,250 ms | — | Three overlapping sine notes descend through G5, E5, and C5 with soft attacks and long tails. |
| `SFX_ENGINE_V8` | Loop | Engine speed | Cross-plane V8: firing tone and a half-rate sub with uneven pairs (the burble), plus a filtered exhaust rasp on each firing. Pitch runs from about 43 Hz (idle) to 440 Hz (redline); level and brightness rise with it. |
| `SFX_ENGINE_DIESEL` | Loop | Engine speed | Four-cylinder diesel: a low drone plus a sharp high-passed clatter on each firing, which thins out at high revs. |
| `SFX_ENGINE_ELECTRIC` | Loop | Motor speed | Electric drive: a rising motor whine and a faint inverter tone over filtered road noise. Nearly silent at rest. |
| `SFX_TYRE_SCREECH` | Loop | Slide amount | A wavering ~1 kHz squeal over band-passed noise, louder with the slide. Silent at zero. |
| `SFX_BALL_BOUNCE` | 230 ms | — | Basketball on a hard court: a falling hollow thump with a short body ring. |
| `SFX_RIM_CLANK` | 460 ms | — | Ball off a steel rim: inharmonic partials over a noise strike. |
| `SFX_SWISH` | 380 ms | — | Ball through the net: band-limited air that swells and fades. |
| `SFX_SPLASH` | 620 ms | Size | Into or out of water: a low falling plunge, then a fizzing wash of filtered noise. Played quietly (0.35-0.55). |
| `SFX_SWIM_STROKE` | 420 ms | — | One swim stroke or wading step: a slow swell of soft low noise. Played very quietly (0.18-0.25). |

## Platform integration

**PSP.** Add `src/audio/sfx.c` and link `-lpspaudio`. Initialize the mixer before starting a dedicated audio thread. Reserve a hardware channel with `sceAudioChReserve(PSP_AUDIO_NEXT_CHANNEL, 1024, PSP_AUDIO_FORMAT_STEREO)`. Check for a negative error return before starting playback. Use two 64-byte-aligned `int16_t[1024 * 2]` buffers and alternate them so the next render can proceed while the previous block plays. In the thread, hold a binary semaphore while checking the shutdown flag and calling `sfx_render(buffer, 1024, 2)`. Release it before writing back the current buffer with `sceKernelDcacheWritebackRange(buffer, 1024 * 2 * sizeof(int16_t))` and submitting it with `sceAudioOutputBlocking(channel, PSP_AUDIO_VOLUME_MAX, buffer)`. Stop the thread on a negative output return. The game thread takes the same semaphore around its mixer calls. At shutdown, set the shutdown flag under the semaphore, release it, and wait for the thread to exit before calling `sceAudioChRelease(channel)` and destroying its buffers and semaphore.

**Desktop (SDL2).** Initialize SDL audio and the mixer. Request the default playback device with `SDL_OpenAudioDevice(NULL, 0, &want, &got, 0)`, using `want.freq = SFX_RATE`, `want.format = AUDIO_S16SYS`, `want.channels = 2`, `want.samples = 1024`, and the callback. Once the open succeeds, call `SDL_PauseAudioDevice(device, 0)` to start playback. The callback gets a byte count `len`. Call `sfx_render((int16_t *)stream, len / (2 * sizeof(int16_t)), 2)` using that count, since SDL may adjust the buffer size. Serialize game-side mixer calls with `SDL_LockAudioDevice(device)` and `SDL_UnlockAudioDevice(device)`. The callback runs under SDL's device lock. Close with `SDL_CloseAudioDevice(device)` before shutting down SDL audio. [SDL2 audio device reference](https://wiki.libsdl.org/SDL2/SDL_OpenAudioDevice)

For both builds, add only `sfx.c` to the game source list. The test has its own desktop `main()`.

## Desktop test

Run from the repository root.

```sh
mkdir -p build
cc -std=c99 -O2 -Wall -Wextra -o build/sfx_test src/audio/sfx.c src/audio/sfx_test.c -lm
./build/sfx_test
```

The test creates `build/sfx/` and writes 21 WAV files, including both footsteps and low-to-high parameter changes for each loop. It checks duration and silence after release, pan and voice capacity, PCM peak limits, floating-point exceptions, and bounds during 30 seconds of simultaneous loops.
