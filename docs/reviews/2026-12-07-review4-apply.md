# Review 4: apply report

These notes cover the findings in `docs/reviews/2026-12-07-review4.md`. Codex ran out of credits, so Claude agents did the work in five parallel worktrees (`r4/ambient`, `r4/hoops`, `r4/avatar`, `r4/misc`, `r4/tools`). The branches were merged in `r4/integ`, and the result landed on `main` as a single commit.

**Not in scope.** Findings #1, #14, #15, #18, #20 and #21 were already fixed elsewhere (commits 9e2b075 and 85efabe) and were left alone.

## Findings

| # | Fix | Files | Regression test |
|---|---|---|---|
| 2 | **Ambient loader validation.**<br>• `ambient.json` must have `"format": 1`.<br>• Each row must be an array of exactly the expected count of finite numbers, lying within the zone's chunk range plus one chunk.<br>• Yaw must be within ±720°, the fountain radius in (0, 50], and the flag and fountain kinds integral 0 or 1.<br>• The JSON lists are walked directly instead of by index.<br>• No chunk index is computed for coordinates of 1e6 or more, or NaN. | `src/world3d/ambient.c` | `tests/test_ambient.c` `test_loader`: 16 bad rows are rejected (short or long, strings, null, object members, out of zone, huge values, bad yaw, radius or kind). Format 2, a missing format and an array root all load nothing. |
| 3 | **Ambient seed.** `am_zone_seed()` clamps the origin, quantizes it to signed 32-bit integers, mixes those as unsigned values and never returns zero. Seeds for northern and eastern origins are unchanged. | `ambient.c/.h` | `test_seed`: seeds are deterministic and nonzero for Stanford, southern-hemisphere cities, the poles and NaN/inf, and repeated visits give the same people. `make -f Makefile.desktop ambient-ubsan` runs the suite under `-fsanitize=undefined,float-cast-overflow` and passes. With the old expression it traps at Stanford's longitude. |
| 4 | **Spawn rotation.** After the initial fill, every spawn attempt rotates to the next kind, whether or not it placed anyone. | `ambient.c` | `test_spawn_rotation`: no pavement and one bench, and a sitter eventually takes the seat. |
| 5 | **Collision checks for movers.** Each movement step, and the push away from the player, is checked as a segment against nearby walls in the chunks at both ends. A step is rejected if it crosses a wall, ends inside one, or comes within 0.3 m of one, and it must stay on pavement. A blocked step slides along one axis, or the mover turns away. | `ambient.c` | `test_thin_wall`: a cyclist heads toward a 10 cm wall. `test_narrow_path`: a walker on a 2 m path beside a building, with the player on either side. Both run at 20 and 60 FPS. |
| 6 | **Simulation time.** `am_update(..., dt)` takes the simulation step. It is called at the top of `world_update`, before any early return, and no longer from `world_draw`. Fill and respawn are scheduled in seconds. | `ambient.c/.h`, `world.c` | `test_sim_time`: equal spawn counts at 30 and 60 FPS (the old frame-based timers gave 77 vs 38). A fixed-step run with extra sleeps between updates gives the same scene. |
| 7 | **Per-actor animation.** Each actor has its own `AvatarAnim` state, advanced once per update. `avatar_build(anim, look, ...)` only reads that state. The HORSE CPU has its own anim and outfit, advanced by `hg_actor_update`. | `src/world3d/avatar.c/.h`, `hoopgame.c/.h`, `world.c` | `tests/test_avatar.c` `test_two_actors`: after a player make only the player cheers. Building a mesh doesn't advance any timer. |
| 8 | **Emote timing.** Player animation advances once per `world_update` in gameplay time, whether or not the avatar is drawn. The open START menu does not pause it, so the Appearance Shuffle wave still plays. Zone entry and teardown reset the transient pose and keep the outfit. | `avatar.c`, `world.c` | `test_emote_timing`: a wave is over after 3 s offscreen, and emote length is the same at 60, 30 and 20 FPS. `test_zone_reentry`. |
| 9 | **Appearance preview.** A new `avatar_preview` module suspends the first-person, hoops and car cameras while Appearance is open and forces the avatar visible. In a car the avatar stands about 1.9 m to the left. Closing restores yaw, distance and pitch, and zone teardown clears the preview. | `src/world3d/avatar_preview.c/.h`, `world.c` | `test_preview`: first person, hoops, driving and third person. |
| 10 | **Hoop floor check.** `hg_near(x, y, z)` rejects hoops whose court floor is more than 1 m above or below the player. | `hoopgame.c/.h`, `world.c` | `tests/test_hoopgame.c` `test_near_floor`: the prompt shows on the court, not on a platform 1.5 m or 4.5 m above it, nor 3 m below. |
| 11 | **Legal, solvable shot spots.** The shooter's spot is projected onto the intersection of the 1.3–9.5 m band and the front region, sliding along the front line. `hoops_shot_elev` steepens close shots so the ball drops into the rim at 40° or more. | `hoopgame.c`, `hoops.c/.h` | `test_spots`: a lateral sweep along the front boundary both ways, plus the corners. Every spot is legal, has a positive ideal launch speed and makes a centred perfect shot. `tests/test_hoops.c` `test_close`. |
| 12 | **60 s clock.** The round clock runs on active wall time, capped at 0.25 s per frame. The ball is integrated in substeps of 0.05 s or less, and a shot in flight at the buzzer still counts. | `hoopgame.c` | `test_timed`: the deadline is 60 s within one frame at 5, 15, 30 and 60 FPS, and a release just before the buzzer scores and sets a best. |
| 13 | **Hoops data and saves.**<br>• Hoop rows must be exactly four finite, bounded numbers.<br>• Counters must be integral, 0 to 1e9, and saturate at the top.<br>• `plat_write_file` is now atomic: desktop and tests write a temp file, fsync and rename (`file_atomic.c`); the PSP keeps main's `replace_file`, which arrived meanwhile with the hardware-readiness merge: write `.tmp`, move the old file to `.bak`, rename, and restore `.bak` when the main file is missing. | `hoopgame.c`, `src/platform/plat.h`, `psp/plat_psp.c`, `desktop/plat_sdl.c`, `desktop/file_atomic.c/.h`, `tests/plat_stub.c` | `test_load`: mixed-quality rows and boundary counters. `test_saturate_and_save`: a HORSE loss at the cap. An injected short write keeps the old record readable and leaves no temp file. |
| 16 | **Build fingerprint.**<br>• `build_fingerprint.json` records the effective campus row, resolved style, region settings, budget and `BUILDER_VERSION`.<br>• A pack is reused only when the fingerprint matches.<br>• Older packs without a fingerprint rebuild once, or can be adopted with `--adopt-unfingerprinted`. | `tools/build_universities_zones.py`, `docs/UNIVERSITIES.md` | `tools/tests/test_university_zones.py::test_build_fingerprint_rebuilds_after_inherited_style_change`. |
| 17 | **Style validation.** The merged style is validated at each level of the profile chain: mappings, known fields, material names, roof shapes, colours, tree kinds, numeric bounds and `wall_mix`. Errors name the profile and field. YAML errors, missing profiles and inheritance cycles are reported. | `tools/campus_config.py`, `tools/campus_buildings.py`, `docs/CAMPUS_STYLES.md` | `tools/tests/test_campus_style_schema.py`: 148 cases, including every shipped style profile and campus override. |
| 19 | **Steering cost.**<br>• A per-update chunk lookup memo (`cc_is_paved_via`).<br>• A fixed 8×8 wall grid index per chunk, built at most once per update.<br>• At most 3 steering replans and 40 probes per update, with a rotating update order.<br>• `am_stats()` counters.<br>• Allocation-free: fixed arrays, about 37 KB. | `ambient.c/.h`, `src/world3d/chunks.c/.h` | `test_probe_budget`: 10 movers on a four-chunk corner with 400 walls per chunk and every turn failing. The peak is 19 probes, 3 replans, 506 slot visits and 118 wall tests per update. Without the index it was 6800 wall tests; without the memo, 7104 slot visits. |
| 22 | **SDL audio driver.**<br>• `audio_out_start(flags)`: the caller passes `AUDIO_OUT_OFFLINE` for `--hidden` and `--headless`, and `PN_MUTE=1` still forces dummy.<br>• Dummy is set only around `SDL_InitSubSystem`, then the caller's `SDL_AUDIODRIVER` is restored or unset. | `src/audio/audio_out.h`, `audio_out_sdl.c`, `audio_out_psp.c`, `audio_test_sdl.c`, `src/main.c`, `src/audio/INTEGRATION.md` | `tests/test_audio_driver.c` (`build/test_audio_driver`): muted start, then a visible restart that gets the test-selected disk driver back. Offline starts with and without a preference. A non-muted audio-only start. |
| 23 | **Grade rounding.** A documented `floor_div256()` (floor division) replaces `>> 8` on negative products. Output is bit-identical to before over all 2^24 colours × 5 presets. | `src/world3d/grade.c` | `tests/test_grade.c`: goldens computed from the formula, including negative products with nonzero low bits, which differ under truncation. Off is the identity, and alpha is preserved. |
| 24 | **Dead freewheel handle.** The world's handle and its stop calls are removed. An off-by-default `PN_SND_LOG` play trace is added on desktop only. | `world.c`, `audio_out.h`, `audio_out_sdl.c` | `make -f Makefile.desktop audiotest`: mount, pedal, coast, brake, switch gear and land. The gear bell and landing cues play, and the freewheel never does. |
| 25 | **Scrollable options menu.**<br>• The options logic and layout live in the new `src/ui/optmenu.c`.<br>• The panel stops at the screen height and the rows scroll with the selection, with a scrollbar.<br>• Capacity is now 24 rows. Rows beyond that are counted in `overflow` and logged.<br>• The current 16-row campus menu lays out exactly as before. | `src/ui/ui.h`, `ui.c`, `optmenu.c`, `settings.c` | `tests/test_optmenu.c`: every campus row ID, including Quit, is selectable and on screen at 480×272. A 17-row fixture scrolls and reaches every action. A 24-row menu is tested, and overflow is reported. |

## Integration fixes (r4/integ)

- `test_hoopgame` now links the real `avatar.c` and defines `g_app`. The old `avatar_*` stubs couldn't satisfy the new per-actor API.
- `test_ambient` links `file_atomic.c`, which `plat_stub.c` now needs.
- Merging current main (hardware-readiness): `plat_psp.c` takes main's version, and `audio_out_psp.c` takes main's version with the new `flags` parameter added.
- The other merge conflicts were all additive: `Makefile.desktop` test lists, `tests/test_main.c` registrations, the `audio_out_sdl.c` includes, and the `world_update` prologue, which now calls `update_actors(fdt)` and then `am_update(...)`.

## Verification

- **`make -f Makefile.desktop test`:** main suite 40799/0, recent modules 290/0, audio queue 4/0, hoopgame 39/0, test_ambient 52/0, audio driver 18/0.
- **`ambient-ubsan`:** passes.
- **`autotest` and `audiotest`:** pass.
- **PSP `make`:** builds `EBOOT.PBP`. The "could not fixup imports, stubs out of order" warning also appears on unchanged main.
- **`pytest tools/`:** 668 passed, 42 skipped. Before current `main` (de02311) was merged in, the same 3 tests failed on unchanged main as well: `test_add_neighborhood` ×2 and `test_build_resume_and_budgets`, all at `build_zone.py:1918`. The night-light restore in de02311 fixed them.
- **PPSSPP emu-test smoke:** see below.

These runs used the integration EBOOT in the `emu-test` sandbox, with the software renderer. PPSSPPSDL has no `--mute-audio` flag; the sandbox's `ppsspp-overrides.ini` mutes it instead (`[Sound] Enable = False`, all volumes 0) and the script sets `PN_MUTE=1`.

- **Stanford, GPS fixed at the origin.**
  - Ambient loaded 186 benches, 218 picnic, 29 fountains and 4 flags, and walkers and cyclists were visible around White Plaza.
  - With △ for first person, START, Appearance..., Skin change and close, the log shows `appearance: preview open (first person)` and then `preview closed, camera restored`. The avatar was visible in the preview and the Skin change showed.
  - Two more downs from Appearance... reached **Quit**, and the 16-row menu laid out as before.
  - Closing the menu returned to the first-person view.
- **Private home zone, GPS fixed beside a driveway hoop.**
  - The "△ shoot hoops" prompt showed.
  - Shoot-around worked: a shot charged and released, rimmed out and was counted.
  - □ switched to the 60 s challenge and then HORSE.
  - A player make ("BUCKET") was followed by the CPU matching it, in its own outfit (yellow top).
  - Appearance during hoops logged `preview open (hoops)` with the avatar in view, and closing returned to the hoops camera.
  - The screenshots stay in the scratchpad (private home zone) and are not committed.

## Deferred, and things to know

- **#19:** real-PSP ambient CPU time is unmeasured. The test caps probe, lookup and wall-test counts instead.
- **#5:** the dog follows its owner on the leash and is not collision-checked.
- **#6:** during the initial fill (about 0.67 s after zone entry), a slow frame runs up to 3 fill passes to match 60 FPS.
- **#6:** ambient now also runs in `--headless`.
- **#2:** `ambient.json` without `"format": 1` now loads nothing. The shipped Stanford file has it, and all 437 of its points load.
- **#13:** the PSP side uses main's `.tmp`/`.bak` `replace_file` from the hardware-readiness merge, not the hoops branch's own version. It is compile-tested only.
- **#16:**
  - Packs from the campus rebuild now in progress have no fingerprint, so the next normal run rebuilds each once. If they match the checked-in config, use `--adopt-unfingerprinted`.
  - Downloads and `airports.yaml` are not part of the fingerprint; `--force` still covers them.
  - Builder code changes need a manual `BUILDER_VERSION` bump.
- **#25:** `tests/test_optmenu.c` mirrors the campus row list rather than calling `settings_add()`, because linking `settings.c` would pull in most of the app. Update it when rows change.
- **#25:** the real campus menu still has 16 rows, so it doesn't scroll in-game. Scrolling is covered by the 17- and 24-row fixtures.
