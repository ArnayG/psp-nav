# Real-time 3D daylight

The 3D scene samples UTC on entry, on a zone change and every four seconds while active. The PSP
uses the RTC tick and desktop uses `time()`. The zone's origin supplies latitude and longitude, so
travel, device time zones and simulated GPS routes do not shift solar time at the destination.

Auto mode uses solar elevation to select day above 10°, evening from −4° to 10°, twilight from −12°
to −4°, and night below −12°. The renderer interpolates the sky, fog and lighting across these
phases. At −2° the emissive pass switches on. Fixed presets give high daylight, a low western sun,
and a blue moonlit night. The moon position in auto is approximate.

## Options menu integration

The config key is `[gfx] time_of_day`, with values `auto`, `day`, `evening` and `night`.
Missing and invalid values default to auto. Read the current selection using `daylight_mode_get()`.
On selection, update the runtime mode and persist it with the existing config writer.

```c
#include "world3d/daylight.h"

/* mode is DAYLIGHT_AUTO, DAYLIGHT_DAY, DAYLIGHT_EVENING or DAYLIGHT_NIGHT. */
g_app.cfg.time_of_day = mode;
daylight_mode_set(mode);
int save_result = config_save_value(g_app.config_path, "gfx", "time_of_day",
                                    daylight_mode_name(mode));
```

`daylight_mode_set(mode)` applies a fixed preset immediately and recomputes auto from the most
recent UTC/location sample. The world renderer owns calls to
`daylight_update(int64_t utc_time, double lat, double lon)`. UTC is in Unix seconds and longitude
is east-positive. `daylight_state()` returns a pointer to the current snapshot. Read it afresh after
an update, or copy the struct to retain the previous values. The state exposes solar elevation and
clockwise-from-north azimuth in degrees, the phase name, ABGR sky and fog colors, reference fog
distances in metres, ambient and diffuse multipliers, and `lights_on`.

## Rendering and assets

- The PSP GE uses baked vertex RGB as ambient material and multiplies it by the global ambient
  color. Legacy GL uses the corresponding color-material state. Textured geometry then multiplies
  by the sampled material. The lighting pass has no enabled individual lights, normal input,
  per-frame vertex rewrites, or additional texture bindings. The 3D scene restores normal draw
  state before the HUD. [PSP GE ambient lighting behavior](https://www.ppsspp.org/docs/psp-hardware/gpu/lighting/)
- Existing zone palettes supply the daytime colors. The renderer scales each zone's authored fog
  range by phase and applies the same scale to the culling and streaming ranges. The sky draws a
  screen-space gradient, projected sun and moon discs, and stars that follow the local sky.
- PNCK kind 8 stores untextured emissive faces using existing v1/v2 records. The pipeline places
  overlays on street-lamp lenses, deterministic window panes, and the Hoover Tower and Memorial
  Church floodlit surfaces. The window selection targets 40% of panes and lower LODs and chunk
  budgets limit what is drawn. Existing chunk packs support the atmosphere immediately. Re-export
  a zone to add its emissive overlays.
- The PNMD writer accepts `emissive={LOD: vertices}` for headlight and tail-light geometry in the
  body frame. The renderer honors the flag in either LOD. Existing vehicle assets can be used as
  they are and receive lamp overlays when their model author provides the flagged triangles.
  See [PNMD](docs/PNMD.md) and [PNCK](docs/FORMATS.md#zone-chunk-blob-in-chunkspak-magic-pnck).

## Verification

- `make -f Makefile.desktop test` passes 38,619 checks. Sunrise and sunset tests cover both June 21
  and December 6, 2026, in Stanford, London and Beijing within the requested ±10 minutes. The C
  suite also checks azimuth, monotonic transitions, presets, config persistence, emissive chunk LOD
  cache transitions and a flagged vehicle model. [Stanford June](https://www.timeanddate.com/sun/@5398563?month=6) and
  [December](https://www.timeanddate.com/sun/@5398563?month=12),
  [London June](https://www.timeanddate.com/sun/uk/london?month=6) and
  [December](https://www.timeanddate.com/sun/uk/london?month=12),
  [Beijing June](https://www.timeanddate.com/sun/china/beijing?month=6) and
  [December](https://www.timeanddate.com/sun/china/beijing?month=12).
- Desktop headless autotest passes, including campus entry and travel. The texture benchmark
  verifies daylight gating, the emissive tint bypass, texture batching and clipping.
- Targeted pytest run passes 80 tests with one skip and two deselections. The two deselected
  cases, `test_build_resume_and_budgets` and `test_exporter_cli_generic_and_named_variant`, also failed
  in an unmodified checkout at `226a29b`. The university test hits an unpacking error during
  default vehicle placement. The exporter test passes `--out` without the required
  `--model`. Separate offline university and full-campus pipeline fixtures with vehicle
  auto-placement disabled produced 16 and 103 emissive triangles respectively.
- `make PSPDEV=../../psp-nav/toolchain/pspdev` produces `EBOOT.PBP`. Desktop OpenGL visual
  verification was blocked because a GL context could not be created with the available
  offscreen driver.

## PSP performance

The PSP-format benchmark counts submitted vertices using the real chunk cache, clipper and sky
drawing code. At the 1.5 million vertices/s assumption in [PERF.md](docs/PERF.md), the two textured
stress fixtures each add 192 vertices and two draws on the night pass, or 0.128 ms of vertex work.
An offline sweep through the full synthetic campus fixture, with both landmark lights, peaked
at 399 vertices including the whole sky pass. That models **0.266 ms per frame** of GE vertex work.
The campus sweep sampled 49 positions, 36 headings and eight camera pitches.

These are vertex-count estimates. PSP-3000 timing for display-list CPU work, ambient lighting,
pixel fill and real asset density remains unverified.

Git could not create the linked worktree's index lock under the repository metadata directory.
The request to run the local commit with elevated permissions was rejected, so the changes are
in the worktree.
