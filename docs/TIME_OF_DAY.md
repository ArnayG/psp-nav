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

## Night look

Evening and night share one set of cheap tricks. None of them adds a real light. Preview them with START >
Time of day = Evening / Night.

- **Sky** (`sky.c`). The palette in `daylight.c` follows [ART.md 3.2](ART.md). Golden hour is an orange
  horizon `#FFB27A` under `#4E6FB8`, twilight is pink-violet `#C77B83` under `#2C3A78`, night is `#28305A`
  under `#0E1530` (never pure black), and the day horizon is the warm peach `#F2E2C8`. An additive horizon
  band adds dusk afterglow on the sun's side. At night the same band carries a sodium city glow, strongest
  toward the town that the zone config names (`night_glow: {azimuth, strength}`: Stanford to Palo Alto
  in the north-east; the home zones' values are in the private config). The sky has 96 stars with fixed
  jitter, magnitude, tint and a slow twinkle, fading into the horizon haze, plus a larger moon with a soft
  halo.
- **Windows** (PNCK kind 9). Lit panes use a deterministic warm mix: tungsten `#FFC774` mostly, soft warm
  white, some cool white, and a few TV blue. Dorms and homes light 55% / 40% of their panes and stay lit
  late. Academic buildings and offices light 30% and go dark first. The pipeline sorts each chunk's panes
  by rank, and the runtime draws only `window_share` of each cell: 100% from sunset to 22:00 local solar
  time, about 55% at 1 am, 35% at 4 am, then rising before dawn. The Night preset uses 23:00 and Evening
  uses 19:00. Windows come on at sun +4°, before the street lights, and glow a little dimmer against the
  dusk sky.
- **Light pools and halos** (`nightlights.c`, `lights.bin`). Each surviving street lamp, Main Quad arcade
  lantern (one per arch bay), hero-house coach and porch light, landmark floodlight foot, and lit pool has
  a point. The 20 nearest visible lights get an additive vertex-coloured disc on the terrain, 8 segments
  with a soft mid ring within 30 m and a plain fan beyond, faded by distance. The 32 nearest get a
  camera-facing halo. Pool heights come from the static heightfield, so they are sampled once per light
  (a 64-slot cache). Geometry that crosses the near or side planes is CPU-clipped, because the GE does
  not clip; lights fully inside the view skip clipping. It is drawn unfogged in one draw call and only
  while the street lights are on.
- **Landmarks**. Hoover Tower and Memorial Church keep their floodlit washes and now get warm light pools
  at the wash feet. The Main Quad arcades get a lantern glow in every bay.
- **Homes**. Hero houses get porch and coach light pools and halos. The Florida backyard pool gets an
  emissive turquoise water overlay (bright centre, darker rim) plus a turquoise light pool on the deck. All
  of it is built into `data/private/` only.
- **Cars**. Parked cars stay dark. The car you drive gets head and tail lamp halos and a short headlight
  cone on the road ahead (a 3 x 3 ground grid out to 15 m).
- **Fog and actors**. Night fog runs 58-150 m at the reference scale (about 58% of day), so the night is
  shorter but still navigable. The avatar is drawn with a cool fill lift (`nl_actor_light`, up to 55%
  toward `#C4CCE8`), so the player stays readable on a dark street. The minimap darkens and cools slightly.
  The HUD panels are unchanged.
- **Cost** (PPSSPP, software renderer, Stanford by Hoover Tower, walking, 2026-12-07). Day: frame
  17.2 ms, busy 6.9 ms. Night: frame 17.2 ms, busy 7.5 ms, so about +0.6 ms (the windows pass plus the
  light pools and halos), with 60 fps held. The shorter night fog also draws fewer cells (34 against 69).
