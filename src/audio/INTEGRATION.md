# Audio output integration

## Build and lifecycle

In the root `Makefile`, use this source list and add `-lpspaudio` immediately before `-lm` on the existing `LIBS` line.

```make
SRC  := $(COMMON_SRC) $(wildcard src/platform/psp/*.c) src/audio/sfx.c src/audio/audio_out_psp.c
```

In `Makefile.desktop`, use this source list. The current `LDLIBS` already links SDL2 and `-lm`.

```make
SRC     := $(COMMON_SRC) $(wildcard src/platform/desktop/*.c) src/audio/sfx.c src/audio/audio_out_sdl.c
```

In `src/main.c`, add `#include "audio/audio_out.h"` to the includes. Start audio immediately after the successful `plat_init(&po)` check.

```c
    if (audio_out_start(SFX_RATE, hidden_or_headless ? AUDIO_OUT_OFFLINE : AUDIO_OUT_DEFAULT) < 0)
        plat_log("audio: unavailable");
```

Stop audio immediately before `plat_shutdown()`.

```c
    audio_out_stop();
```

Startup failure leaves the game running with silent sound wrappers. Route game-thread effects through `snd_play`, `snd_loop_param`, and `snd_stop`. Keep the handle returned by `snd_play` for each loop, call `snd_stop` on exit from its state, and clear the stored handle. Parameter changes and stops can be queued immediately after the play. Set overall gain with `audio_out_set_volume` (0–1, default 1). On desktop, set `PN_MUTE=1` before startup for silent automation with the callback and synth still running.

## Game events

Use centered pan and parameter 0 for one-shots unless specified below. Trigger each one-shot once per event.

| Event | Effect | Trigger and control |
| --- | --- | --- |
| TP into campus | `SFX_TP_WARP` | In `main.c`, inside the valid `MAP_TP` branch just before `world_enter`. |
| Gear switch | `SFX_UI_CLICK` | When the player changes gear in `world.c`. |
| Bike bell | `SFX_BIKE_BELL` | On a bell action if one is added. Use the initial switch into Bike as the bell cue with the current controls. |
| Bike coasting | `SFX_BIKE_FREEWHEEL` | Start when coasting in Bike gear. Update with absolute bike speed divided by sprint speed, clamped to 0–1. Stop when pedalling resumes, motion stops, or the player leaves Bike or campus mode. |
| Grapple fire | `SFX_GRAPPLE_FIRE` | On a successful line launch. Use the attach transition in the fixed-step update to detect it. |
| Grapple under tension | `SFX_ROPE_CREAK` | Start on attach, update with normalized rope tension, and stop on detach or when leaving Grapple or campus mode. |
| Landing | `SFX_LANDING` | On the airborne-to-grounded physics transition for terrain or roofs. Scale volume by the pre-impact downward speed. |
| Footsteps | `SFX_FOOTSTEP` | While grounded and moving on foot, accumulate horizontal distance and trigger one step per stride so cadence rises with speed. Reset the accumulator on teleport or resync. Pass `SFX_SURFACE_CONCRETE` for pavement and roofs or `SFX_SURFACE_GRASS` for grass. |
| Menu and landmark list | `SFX_UI_CLICK`, `SFX_UI_CONFIRM`, `SFX_UI_BACK` | Click on highlight changes, confirm on selection, back on cancellation. Use `menu_update` for the shared menu and the list input handler for landmarks. |
| Pin drop | `SFX_MAP_PIN` | In `drop_pin` after a pin is added. |
| Aircraft engine | `SFX_JET_ENGINE` | When aircraft mode is added, start one engine loop at engine start or flight entry. Update it with normalized throttle and stop on engine shutdown or flight exit. |
| Flight chime | `SFX_AIRPORT_CHIME` | On the aircraft arrival or airport-entry event when available. |

## Muted SDL test

Run the test from the repository root.

```sh
mkdir -p build
cc -std=c99 -Wall -Wextra $(sdl2-config --cflags) \
  src/audio/sfx.c src/audio/audio_out_sdl.c src/audio/audio_test_sdl.c \
  -o build/audio_test_sdl $(sdl2-config --libs) -lm
./build/audio_test_sdl
```

The test forces mute and SDL's dummy device, plays every effect through the queue, and checks that the callback rendered blocks, all requested effects started, and the queue dropped zero commands.
