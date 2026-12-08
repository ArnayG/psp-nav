# Review 5 · applied (2026-12-07)

Applies [review 5](2026-12-07-review5.md). Codex started this task and was stopped partway. Its uncommitted
patch (`.orchestrator/patches/codex-apply-review-5.patch`, base 623de0b) was reviewed finding by finding and
rebased onto main, which had moved on in the meantime (build-speed, car boarding, swimming, tree sway).
Claude then corrected and finished it.

## Status by finding

| # | Finding | Status | Notes |
|---|---------|--------|-------|
| 1 | Chase camera below a hill after pulling in | Fixed | The sweep and the near-plane clearance include the drawn terrain mesh. Test: a ridge orbit with clear endpoints and a wall beyond, at 20 and 60 FPS. It checks the eye and the near-plane corners. |
| 2 | Pitched roofs flat at the eaves for the camera | Fixed | The queries use PNRF facets plus the gable walls between the eave and the roof, across chunk seams. A point inside the ring and under the roof counts as solid. Test: a gable orbit above the eave, below and above the ridge, across a chunk seam. |
| 3 | Optional roof index drops a whole chunk | Fixed (render-thread task) | The PNCK is admitted first. When the PNRF index does not fit or cannot be allocated, the chunk keeps its mesh and legacy collider tops, and this is logged once. Test: `test_stream_worker` budgets room for the PNCK only and checks rendering, solidity and the legacy top. |
| 4 | Campus kept on old terrain / no nav graph | Fixed | `BUILDER_VERSION` is now 2, and the fingerprint records the navigation outcome (`graph` / `empty` / `absent`). Test: a version-1 pack without nav regenerates once, then is reused. Truncated or missing nav forces a rebuild, and an `absent` outcome is reused. **The next normal campus run rebuilds every campus once.** |
| 5 | Replacing a pack keeps the old nav graph | Fixed (publisher); direct builder deferred | `publish_staged` was rewritten after a live pack (u_columbia) was found broken. It validates the stage first (complete pack, well-formed nav.bin), then swaps whole `data/regions/<rid>` and `data/zones/<rid>` directories with two renames. Live files are never removed up front. The old pack's files the build does not produce (ambient.json, water.bin from their own tools) are kept, but a stale nav.bin or fingerprint is not. An interrupted swap is recovered. Tests: an incomplete or corrupt stage, and a campus build that raises or returns an incomplete stage, leave the previous pack byte for byte. A stage without nav drops the old graph. The direct `build_zone.py` path, which writes into the live directory, is left to the agents editing build_zone.py. |
| 6 | Stale DEM survives a changed bbox/resolution/source | Fixed | The pair records its request and is checked against it, and a corrupt TIFF is refetched. Pairs written before request records are still accepted while they cover the request, so there is no mass refetch and offline builds keep working. A staged-tiles request ignores resolution. Tests: zone move, resolution change, truncated TIFF, a legacy pair kept, then invalidated. |
| 7 | Malformed Overpass element poisons the cache | Fixed | Only node/way/relation with integer IDs, in XML and JSON, before a response or split leaf is published. An empty list is legal. |
| 8 | A feature named "Runtime Error" rejects a good response | Fixed | The raw byte scan is gone. Only top-level `remark`/`error` fields are diagnostics. Tests cover both formats. |
| 9 | Subdivision waits on a throttled mirror | Fixed | Readiness first, the parent's mirror as a tiebreak. The per-mirror cooldown replaces the extra round backoff. Test: a 504 with `Retry-After: 60` and a ready alternate gives no sleep. |
| 10 | Furniture query caches partial results | Fixed | It uses the shared client (validation, bbox splitting, atomic publication) with a query-keyed cache name. A clean legacy `osm_zone_<id>_nodes.json` is adopted, and a partial one is fetched again. |
| 11 | PSP sublists reserve unused entries | Fixed (render-thread task) | Measured first, then one list per cell run (16 instead of 136 on a dense chunk). 90% of eligible submissions in 32 orbit views were single runs, which keep their list; merged spans draw directly. See PERF.md "Streaming off the render thread". |
| 12 | Roof companion adds a synchronous read | Fixed (render-thread task) | The PNRF read and validation run in the loader job and are published together with the chunk. Test: a PNRF read blocked for 120 frames keeps frames drawing, and the result is dropped after its chunk is evicted. |
| 13 | Rejected label overlaps while fading | Skipped (deferred) | world.c labels are being edited by other agents. |
| 14 | Dense label views drop the top candidate | Skipped (deferred) | world.c labels. |
| 15 | Explicit parked cars bypass the arrival keep-out | Fixed | On campuses, `at:` and previously planned cars touching the keep-out are skipped with a warning. |
| 16 | Palette validation and conversion disagree | Fixed | `tools/colours.parse_rgb` is shared by validation and `hexrgb`, with alpha rejected in both. |
| 17 | Light writer can publish a file the runtime rejects | Fixed | Coordinates are checked before rounding, and the build fails naming the light. More than 16,384 lights are capped deterministically, round-robin over 128 m areas. The runtime loads the capped file (coverage test). |
| 18 | Night-light budget drops fragments | Fixed | Each effect is committed whole or rolled back. A pool falls back to the simple mesh, otherwise it is omitted and counted (`nl_last_budget`). Test: a dense pan near the frustum edges, logging peak vertices and clipped triangles. |
| 19 | utf8_fit exceeds its cell limit | Fixed | The suffix fits both budgets. Test: capacities 0..4 × cells 0..3 with an expanding ligature and guard bytes. |
| 20 | Faded label state persists across visits | Skipped (deferred) | world.c labels. |
| 21 | Decal caps charged to source positions | Fixed | `cap_by_chunk` charges clipped pieces to their destination chunks and admits whole patches only, in stable order. Chalk rows stay whole. build_zone.py changes only at the three decal call sites. Tests: a four-chunk corner, order independence, and a seam patch dropped whole. |
| 22 | Sky reads failed projections | Fixed | The flags are checked before reading coordinates. A projection stub test checks the result. |
| 23 | PSP diagnostics miss call-path submissions/drops | Fixed | The call path takes the count and stride and uses the shared `psp_account_draw`. Material draws return the vertices submitted. Unit test of the shared accounting. |

## Where Claude's version differs from Codex's patch

- **phys.c stays minimal.** Codex put about 120 lines of triangle sweep code in phys.c. That code now lives in
  `camera_geometry.c`, and phys.c gets one `PEnv.camera` hook plus the small "inside a pitched building"
  test, used only by camera queries.
- **No collapse when the pivot is under the ground.** Codex returned 0 (camera in the head) whenever the
  pivot was under the terrain mesh. Now the sweep ignores the terrain in that case, because the swimming
  pivot can sit over water that the DEM keeps flat.
- **world.c `ground()` is unchanged.** Codex refactored it. The camera geometry now computes the mesh step
  locally, keeping the world.c diff small while other agents edit the file.
- **PSP call path.** The command-list room check stays before any material state is emitted, as before.
  Codex had moved it after the state was emitted.
- **Night-light clipping.** The output bound stays as a memory-safety guard, together with the
  strict-sign crossing test.
- **DEM and furniture caches.** Codex's request-keyed caches would have made every existing cache
  stale, which means network fetches and failed offline builds. Legacy pairs and files are now adopted
  when they validate.
- **Decals.** The cap is a filter over whole patches (`cap_by_chunk`) that build_zone applies at its
  existing decal call sites. This replaces Codex's piece emitter, which rewired the painter (build_zone
  was refactored into `ChunkPainter` since Codex's base). Chalk rows are kept whole.

## Verification

- `pytest tools/`: 776 passed, 50 skipped (offline).
- `make -f Makefile.desktop test`: main suite 42,690 checks, recent modules 757, audio queue 4, hoops 39,
  SDL audio policy 18, ambient, and both texture readbacks all pass. The desktop build is warning-free.
- `make` (PSP): builds clean. `make -f Makefile.desktop autotest`: completes.
- Camera cost, measured with a scratch benchmark on real packs (desktop, one sweep plus one clearance per
  frame): Stanford 0.50 µs, MIT 0.22 µs, Cornell 0.26 µs, against 0.06–0.10 µs for the rings alone.
