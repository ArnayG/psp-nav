# Performance: 3D campus and 2D map on the PSP-3000

Targets: a steady 30 fps in campus mode (60 where cheap) and 60 fps on the map. The hardware budget: GE about 1–2 M vertices/s in practice, 333 MHz MIPS, ~50 MB of usable RAM, 2 MB VRAM.

## How it is measured

- **Profiler** (`src/core/prof.h`). It records per-frame section times:
  - update
  - draw (CPU list building)
  - GPU wait (`sceGuSync` on PSP, `glFinish` on desktop when measuring)
  - vblank
  - cull, clip, stream, tiles

  It also keeps counters: visible chunks, near chunks, cells, draw calls, triangles, clipped triangles, display-list bytes (`sceGuCheckList`), chunk and tile cache KB, loads, and the current near/far distances.
- **Overlay**: L+R+SELECT toggles it in either mode (the SELECT press is swallowed), or set `[debug] perf = 1`.
- **Logging**:
  - PSP autotest: `perf N` logs a line of window averages and maxima every N frames to `log.txt`. These lines are exempt from the 300-line log cap.
  - Desktop: `PN_PERF=N` does the same on stderr.
  - `scripts/ppsspp-autotest.sh` passes `perf` through. `PN_LATLON=lat,lon` sets the spawn for `--gps fixed`, and `PN_CONFIG_EXTRA` appends to the emulated config.
- **Bench** (`make -f Makefile.desktop bench`, or `build/bench_render <zone dir> [near] [far]`). It links the real `wrender.c` and `chunks.c` and counts draws instead of drawing. For each worst-case view it sweeps 16 yaws and reports:
  - triangles for the old and new render paths
  - GE time at **1.5 M vertices/s** (non-indexed lists, 3 vertices per triangle)
  - resident chunk memory

  It also simulates streaming at 30 fps with a modelled Memory Stick (2 MB/s plus 6 ms per read) at bike and grapple speed.
- **PPSSPP caveat:** its CPU clock is emulated and the GE is not timed at all (`gpu 0.0` in the logs). Use the PPSSPP numbers for **relative CPU cost** and counts only, and the bench for GE time. Logs and frames are in `docs/perf/`.

## Before vs after

### GE estimate at the worst yaw, Stanford with the pipeline's LOD data (2026-12-06), near 90 m, far 240 m

| view | old renderer: tris / GE ms / chunks | new: tris / GE ms / cells | chunk RAM old → new |
|---|---|---|---|
| Main Quad (inner, eye level) | 56,407 / 112.8 / 11 | 18,804 / **37.6** / 73 | 4.15 → 1.37 MB |
| Quad front / Oval | 52,769 / 105.5 / 10 | 17,282 / **34.6** / 74 | 4.33 → 1.60 MB |
| Hoover top (grapple), looking down 20° | 55,990 / 112.0 / 11 | 19,356 / **38.7** / 80 | 4.11 → 1.37 MB |
| Hoover top, level | 48,936 / 97.9 / 10 | 15,491 / **31.0** / 67 | 4.11 → 1.37 MB |
| Palm Drive, bike at 13 m/s (FOV 74°) | 30,832 / 61.7 / 10 | 9,001 / **18.0** / 78 | 2.84 → 0.94 MB |
| Engineering Quad | 48,950 / 97.9 / 10 | 14,215 / **28.4** / 78 | 3.60 → 1.39 MB |
| Green Library | 50,433 / 100.9 / 10 | 13,388 / **26.8** / 74 | 3.42 → 1.58 MB |

Notes on this table:
- The "old" path is the previous `draw_chunks`: every submesh of every chunk within fog_end + 20 m that passed the frustum test, with no LOD.
- At **near 60 m** the new path gives Quad 26.5, Hoover 17.7, Palm Drive 14.6, Eng Quad 28.4 and Quad front 34.6 ms.
- The adaptive controller (below) moves between 90 m and 40 m as the measured frame time requires.
- With the old non-LOD data, cell culling alone halved the triangles (Quad 54k → 25k).

### PPSSPP, real EBOOT, Main Quad walk (`docs/perf/log_*.txt`)

| | before (old path, old data) | after (new path, LOD data) |
|---|---|---|
| draw CPU (emulated) | 12.8 ms | 4.7 ms (clip 3.2) |
| busy (frame minus vblank) | 13.4 ms | 5.3 ms |
| triangles submitted | (not counted by the old path; bench: ~54k) | 11.5k |
| chunks resident / RAM | 16 / 3.6 MB | 19 / 1.7 MB |
| display list | 66 KB | 63 KB peak |

- Palm Drive on the bike at full speed: busy 2.5–4.9 ms, 7–8.5k triangles, 9–10 chunks visible with 4 near, 0.9–1.0 MB.
- Long view from the Oval: 11–12.5k triangles.
- Map: panning is busy ~5.8 ms with zero tile rebuilds (tiles 0.00 ms). Zoom-bucket changes average at most 1.2 ms of tile work per log window, and every non-screenshot frame stays within 33 ms. The 60–70 ms frames in these logs are the BMP screenshot frames.

### Streaming (bench, 30 fps, modelled Memory Stick)

| run | frames | holes | frames with lod 1 late | loads |
|---|---|---|---|---|
| Palm Drive to the Oval, bike 13 m/s | 1800 | 0 | 0 | 52 |
| Palm Drive, grapple 30 m/s | 900 | 0 | 2 | 63 |
| campus east–west, grapple 30 m/s | 2700 | 0 | 52 | 189 |

- A **hole** is a chunk in the unfogged view that is not loaded. There were never any.
- **Late lod 1** means a near chunk still drawn with its far stand-in while its detail streams in. It happens only at grapple speed.
- In PPSSPP, finishing one chunk read (parse plus the 8-byte conversion) costs ~16 ms of emulated CPU in that frame. That fits the 33 ms frame at current render cost.

## What changed and what helped

| change | result | kept |
|---|---|---|
| **32 m cells**: triangles bucketed by centroid into 4×4 cells per chunk at load, each with its own bbox; frustum and distance culling per cell | about 2× fewer triangles than chunk-level culling. Cull CPU 0.2 ms | yes |
| **LOD**: per-chunk near/far choice by 3D distance to the bbox, with hysteresis (near below `near_dist`, far again above `near_dist + max(8 m, 12%)`); inside a cell the layout is `[lod1][lod0][lod2]`, so either view is **one draw per cell** | another 25–40% on top of cells; the Hoover top view drops the most (far views) | yes |
| **lod 1 residency**: dropped at load for chunks beyond near + 50 m, stripped when moving away, re-read ("upgrade") when coming back | chunk RAM 4.1 → 1.4 MB at the Quad | yes |
| **16-bit vertices on PSP**: `GU_COLOR_5650 \| GU_VERTEX_16BIT`, 8 B instead of 16 B, decoded by a per-chunk model matrix T(o)·S(s); desktop keeps floats (`PN_MESH16=1` checks the encoding on desktop) | halves chunk memory (desktop 4.3 MB vs PSP 2.2 MB, same scene) and GE vertex fetch. Precision ~2 mm, colour within 5/255. No visible change in PPSSPP frames | yes |
| **CPU clip only where needed**: a cell is clipped only if it reaches within 1 m of the near plane, or is closer than `E/4 + 1 m` (E = the cell's largest triangle extent) and crosses a side plane | clip CPU 6.0 → 1–3 ms emulated (2,985 → ~1,000–1,800 triangles tested). Everything else is drawn untouched from the cache, with no copies | yes |
| **front-to-back**: chunks sorted by distance, cells sorted inside each chunk | free on the CPU. The early-Z benefit only shows on real hardware (fill rate) | yes |
| **async streaming**: `sceIoReadAsync` into one staging buffer sized to the largest entry; one read in flight; one chunk finished per frame; nearest-first, upgrades after missing chunks | no read stalls the frame (a 130 KB chunk is about 60 ms of Memory Stick time) | yes |
| **no per-frame malloc** in the render path: static draw-item, cull and clip arrays; blobs reuse the staging buffer | | yes |
| **map**: road quads cached per half-zoom bucket, at most 3 rebuilds per frame (other tiles keep the previous bucket's quads for a frame or two); profiled | zero rebuilds while panning; no zoom hitch | yes |
| **per-chunk GU call lists** | not done: each visible cell is already one `sceGuDrawArray` from cached memory. Chunk geometry costs about 80–115 draws, 24–64 KB of list per frame, and a call list cannot skip culled cells | no (measured unnecessary) |

The display list stays at 1.5 MB. The measured peak is 63 KB in campus and 134 KB on the map. Every draw now checks the real list usage (`sceGuCheckList`) and is dropped rather than overrunning the list. It could shrink to 512 KB if RAM is ever short.

## Adaptive quality (`src/world3d/lod.c`, `wrender.c`)

- **Input:** the measured **busy time** of each frame, i.e. frame wall time minus vblank wait. That includes the CPU and the `sceGuSync` GPU wait, so on real hardware it reacts to the GE, not to an estimate.
- **Budget:** 33.3 ms (30 fps).
- **Shrink:**
  - Trigger: busy > 95% of the budget for **6 consecutive frames**.
  - First disable material sampling if textured detail is visible, then `near_m ×= 0.8` down to its floor of **40 m**, then `far_m ×= 0.88` down to its floor of **160 m**.
  - A 20-frame cooldown follows each step, so the effect shows up before the next judgement.
- **Grow:**
  - Trigger: busy < 60% of the budget for **90 consecutive frames** (3 s at 30 fps).
  - First `far_m += 15`, then `near_m += 8`, up to the configured values. Then restore sampling
    if textures are configured on and textured detail is visible.
  - Frames between 60% and 95% of the budget change nothing. That band plus the long window is the recovery hysteresis.
- **Ignored frames:** the first 30 frames after entering a zone (the bulk load), and isolated spikes such as one stream load. Unit tests cover this.
- **Fog** scales with `far_m` (`fog_end = far_m − 20`, `fog_start` proportional), so the load edge always sits in full fog. Chunks load to `far_m + 16 m`.
- **Config** (`config.ini`):

  ```
  [gfx]
  near_dist = 90     ; m, lod 1 detail inside this
  far_dist = 0       ; m, 0 = zone fog_end + 20 (240 for Stanford)
  adaptive = 1
  textures = on      ; sample repeating tiles on near detail
  [debug]
  perf = 1           ; profiler overlay on at start
  ```

**View distance:** the bench shows the cost of a farther view at near 60 m.
- 300 m costs +2.5–5 ms of GE time per view compared with 240 m.
- 360 m costs +7–12 ms (Quad front reaches 45.6 ms).

The default therefore stays at the zone's fog end + 20 m. Real hardware with headroom can set `far_dist = 300`, and the adaptive controller pulls it back if needed.

## Tests

`make -f Makefile.desktop test` (in `tests/test_lod.c`) covers:
- LOD choice and hysteresis: boundary jitter flips once
- the adaptive controller: shrink order, spike rejection, floors, dead band, slow recovery
- the S16/565 codec, round trip and matrix
- the chunk cache on a synthetic pack with lod 0/1/2:
  - near and far view counts and memory
  - cell bboxes and lod order
  - collider copies
  - strip and upgrade through the async path
  - unload and byte accounting
- robustness:
  - 40 corrupt chunks (no hang)
  - a 4 GB index entry (rejected)
  - collider rings staying valid for the rest of the frame after their chunk is evicted

## Verification frames (PPSSPP, software renderer, real EBOOT, LOD data)

`docs/perf/` holds:
- `quad_before.png` / `quad_after.png`: the same spot, before and after
- `quad_walk.png`
- `palm_bike_start.png`, `palm_bike_10ms.png`, `palm_bike_13ms.png`: Palm Drive at full speed
- `oval_long_view.png`, `oval_long_view_east.png`: the long view up Palm Drive and across the Oval

There are no missing chunks and no holes between LODs. Far stand-ins fill the distance and the fog hides the load edge.

## Risks only real hardware can settle

- **GE throughput.** Every GE number here assumes 1.5 M vertices/s. At 1 M the worst views (near 90 m) take ~56 ms, and the adaptive controller has to fall to near 40–60 m. At 2 M everything fits at 90 m.
- **The far ring is dominated by lod 0.** Terrain and ground paint are lod 0, about 1,000 triangles per chunk, drawn at every distance. In the far views that is most of the triangles. A coarse lod 2 terrain/paint (with the detailed version as lod 1) would cut the far cost about in half. That is a pipeline change.
- **LOD swaps happen at 90–101 m, before fog starts (120 m).** Hysteresis stops flicker, but a building visibly changes from detailed to box at that distance. A screenshot diff while moving cannot separate this from motion.
- **16-bit positions** (`GU_VERTEX_16BIT` normalised by the model matrix) match PPSSPP's decoder. Precision on hardware, and whether the vertex-fetch saving matters there, are unverified.
- **`sceIoReadAsync` on a real Memory Stick:** actual throughput, and any interaction with the GPS module's USB traffic.
- **Guard-band side clip.** The `E/4 + 1 m` rule comes from the ±2048 px limit. The original missing-lawn case was only seen in PPSSPP.
- **Chunk-finish CPU spike.** Parse plus conversion costs ~16 ms of emulated CPU in one frame. If real-hardware frames are near budget, this spreads over two frames.

## Textured world bench

Run `make -f Makefile.desktop bench-textures` to generate two synthetic chunky wall
meshes at the highest triangle counts in the table above. The bench runs the real
chunk cache, LOD, material batching and clipper against counter-only draw calls.
The wall spans two culling cells, with four materials visible in each. The two cells
produce eight draw submissions and four binds. The test also checks UV interpolation
at the near plane, missing-material fallback and the far stand-ins.

| Triangles | Sampling | Sampled triangles | Draws | Binds | Chunk bytes | Vertex GE estimate | GE with fill |
|---:|---|---:|---:|---:|---:|---:|---:|
| 18,804 | Off | 0 | 8 | 0 | 677,232 | 37.61 ms | 37.86 ms |
| 18,804 | On | 18,804 | 8 | 4 | 677,232 | 37.61 ms | 38.45 ms |
| 19,356 | Off | 0 | 8 | 0 | 697,104 | 38.71 ms | 38.97 ms |
| 19,356 | On | 19,356 | 8 | 4 | 697,104 | 38.71 ms | 39.56 ms |

The vertex term uses this repo's 1.5M vertices/s assumption. The second estimate adds
one screen of fill (480 × 272) at 514 MP/s off or 160 MP/s on, plus 7 µs per material
bind. The textured fill assumption rounds down the published 270 MP/s indexed result
to allow for fog. These terms model the cost of switching sampling on for the same
draws. Actual fill depends on coverage, overdraw, texture locality and placement.
Both stress views exceed 33.3 ms under the model. The additional modeled texture
cost in these views is about 0.59 ms. [PSPBench measured fill and bind costs](https://github.com/SandstoneDev/PSPBench#what-developers-can-take-from-this)

The PSP cache uses 12-byte vertices for near materials, with UVs in steps of 1/1024
repeat and positions in the existing chunk-relative 16-bit format. A shared integer
UV origin is removed per triangle to retain precision when coordinates are large
or negative. The maximum rounding error is 0.0625 texel at 128 px. Across both
synthetic walls, the measured error was at most 0.0613 texel and 0.397 mm per
coordinate. If a triangle
spans more than the compact range permits, that chunk's textured buffer uses
16-byte vertices with float UVs and retains 16-bit positions. PSP transformed
16-bit UVs are unsigned and normalized by 32768 before applying the texture scale.
[GE vertex transform pipeline](https://www.ppsspp.org/docs/psp-hardware/gpu/ge-vertex-pipeline/)

The two 32-bit framebuffers and 16-bit depth buffer reserve 1,360 KiB of the PSP's
2 MiB eDRAM, and the minimap's 128x128 8888 render target the next 64 KiB (1,424 KiB in all).
The four default materials take 10,752 bytes of texels with their mips
and padding (the `world` set: 35,584 bytes). Materials that fit use the remaining 624 KiB. Other texels and all
CLUTs use aligned RAM with cache writeback. Profiling logs include `tex_tris` and
`tex_binds` per-frame averages.

## Ambient life (`src/world3d/ambient.c`, 2026-12-06)

Budget (docs/ART.md section 6): < 1.5 ms CPU and <= 600 extra triangles a frame on the PSP path. The
module builds every figure in world space into two static vertex buffers each frame (opaque + blended:
shadows, water) and draws them with two persistent calls. A hard triangle budget (600) decides LOD: up to
8 people in view get a 12-triangle impostor first, the nearest within 25 m are upgraded to full figures
(~150 triangles; a dog walker with the dog ~230, a cyclist ~190) while ~110 triangles stay reserved, then
fountain water, flags, birds and squirrels fill what is left. Objects that would reach the near plane are
skipped (the GE does not clip there). The profiler has `PROF_AMB` (update + mesh building) and
`PC_AMB_TRIS` (`amb` / `amb_tris` in the log line and on the overlay); `amb_tris` is not part of `tris`.

PPSSPP, real EBOOT, time of day forced to day, `[gfx] ambient` off vs on, 30-frame windows after the
TP (emulated CPU, so relative):

| spot | ambient | busy ms | amb ms | amb triangles |
|---|---|---|---|---|
| Main Quad (37.427485, -122.170262) | off | 7.7 | 0 | 0 |
| Main Quad | on | 8.2 | 0.50 | 137-295 |
| Oval / flagpole (37.426726, -122.168503) | off | 13.5 | 0 | 0 |
| Oval / flagpole | on | 14.3 | 0.80-0.82 | 538-552 |
| Oval / flagpole, final build (other main changes since) | on | 10.6 | 0.82-0.86 | 558-586 |

The worst window seen was 0.86 ms and 586 triangles (flag + fountain + 3 full figures + impostors +
birds). Desktop: 0.01 ms. Switch: `[gfx] ambient = off` (or `PN_AMBIENT=0` on the desktop).
Captures: `build/shots/art/phase3/` (not committed).

## Minimap (campus HUD, `src/ui/minimap.c`)

The minimap draws the region vector tiles north-up into a 128x128 VRAM texture (64 KiB, right after
the depth buffer) and shows it as a 32-segment textured fan with rotated UVs. The texture is redrawn
only when the player is more than 0.2x the visible radius from its centre or the zoom moved by about
10%, so turning costs nothing and walking redraws about every 30 m. Its own tile cache is 2 MB with
one tile read per frame. Per-frame work avoids doubles and trig: landmark positions in zone metres are
cached per zone (`geo_zone_fwd` is double precision, software on the Allegrex), and the disc, rings and
markers use a precomputed unit circle.

PPSSPP, real EBOOT, emulated CPU (`mmap` in the perf log, 30-frame windows):

| run | steady average | window with a redraw | redraw frame |
|---|---|---|---|
| Stanford Main Quad, live then bike | 0.40 ms | 0.69-0.76 ms | 5.5 ms |
| Stanford, Model X up to 62 mph (crossing tiles) | 0.27-0.38 ms | 0.43-0.65 ms (one 1.78 ms window with a tile read) | 4-8 ms |
| the two private home zones, Berkeley | 0.25-0.29 ms | 0.28-0.48 ms | 2.7-5.2 ms |

The first version, with `geo_zone_fwd` and `sinf`/`cosf` every frame, cost 1.16 ms. The GE work of a
redraw is one screen's worth of map tiles or less (1-9 tiles), comparable to one map-mode frame.

## Tree wind sway (`src/world3d/sway.c`, 2026-12-07)

These are PPSSPP runs of the real EBOOT (same snapshot for both). The software GE runs in a private
sandbox, with a fixed GPS fix on Palm Drive at Stanford, first person, looking up into the palms. Frames
360-480 are at 16.7 ms in both runs.

| | draw CPU (ms) | clip (ms) | draws | tris |
|---|---|---|---|---|
| `PN_NO_SWAY=1` | 5.5 | 2.38-2.50 | 73 | 5492-5664 |
| sway on | 5.7-5.8 | 2.56-2.67 | 79 | 5498-5681 |

The cost is about +0.2-0.3 ms of CPU per frame. Most of it (+0.15 ms) is the clipper decoding morph pairs
instead of plain vertices in the cells that straddle the camera. The rest is 6 extra morph draws (cells
within 55 m with trees). The GE fetches 16 B instead of 8 B for each near tree vertex, which is about 5k
vertices per frame here. Memory is +16 B per near tree vertex in the chunk cache. `PN_SWAY_PROF=N` logs the
sway's own submit and CPU-blend time. An earlier version that CPU-blended the clipped cells into scratch
measured 0.7 ms. The PSP now blends those on the GE too, with the clipper sending their unclipped runs as
morph draws. Real hardware timing is still to be confirmed (PPSSPP CPU timing is approximate).


## Streaming off the render thread (`chunks.c`, `tilecache.c`, 2026-12-07)

Chunk loads, LOD upgrades and LOD strips now run as jobs on the loader thread: `pn_io` on the PSP
(priority 0x24, below the 0x20 render thread, so it only gets CPU while the render thread waits), and a
pthread on desktop (`src/platform/desktop/loader.c`). Builds without `PN_DESKTOP_LOADER`, which include the
unit tests, run each job inline. A job reads the PNCK entry, validates it, copies the colliders, finds
anchors and pavement, converts and grades the vertices (with the sway pairs and PSP material call lists)
into a private `prepared` chunk, then reads and indexes the PNRF companion (review 5 #12). The render thread
collects at most one finished job per frame with an acquire load of the job state. It then admits the
chunk against the budget (evicting the farthest chunks if needed), writes back the dcache for the whole
vertex buffer (`sceKernelDcacheWritebackRange`) and swaps the chunk into a slot. That publish step takes
22-55 µs. A downgrade job reads a live slot, which stays pinned (`pend_strip`) and cannot be evicted until
it is collected. An upgrade result whose chunk was evicted in the meantime is dropped. There is one chunk job
in flight, and the I/O queue holds 8 jobs.

The PSP material call lists are now raw GE words (VTYPE, BASE, VADDR, PRIM, RET), because the sceGu list
context belongs to the render thread. There is one list per cell run instead of one per contiguous span
(review 5 #11). On the dense 16-cell bench chunk (`make -f Makefile.desktop bench-textures`), 136 reserved
lists drop to 16. Over 32 orbit views, 224 eligible submissions were single runs, which still use a list. 25
were merged spans, which are now drawn directly. At Berkeley in PPSSPP, call submissions went from 20.4 to
17.2 per frame, with the same textured draw count. Under memory pressure a PNRF index that does not fit is
dropped. The chunk keeps its PNCK mesh and legacy collider tops, and the app logs this once (#3).

2D road meshes are built on the same worker in time-bounded slices of 4 ms: a count pass, then an emit pass
into a back buffer. The front mesh stays drawable until the finished back buffer is swapped in at
`tc_begin_frame`. The minimap's footway and path colours are written during the build instead of being
recoloured afterwards.

PPSSPP measurements use the real EBOOT, the software GE and emulated time. The runs bike north on Palm
Drive at Stanford (37.4345, -122.1660) and south down Oxford St at Berkeley (37.8745, -122.2663), sprinting
at 27-29 mph. Figures are for frames 460-1950. "Before" is main at 4287110 and "after" adds this work.

| | frames ≥ 33 ms | frames ≥ 50 ms | max frame (ms) | max CPU busy (ms) | mean `stream` (ms) |
|---|---|---|---|---|---|
| Stanford, before | 11 | 8 | 66.7 | 53.3 | 0.29 |
| Stanford, after | 0 | 0 | 16.7 | 14.4 | 0.00 |
| Berkeley, before | 8 | 0 | 33.4 | 28.4 | 0.17 |
| Berkeley, after | 0 | 0 | 16.7 | 11.4 | 0.00 |

Campus entry also improved: the window with the first streamed frames had a 83 ms peak before and 17 ms
after. Worker time per chunk is 17-57 ms of wall time, including the time the worker is preempted.

Tests: `tests/test_stream_worker.c` runs as part of `make -f Makefile.desktop test`. It streams 16 chunks
three times while drawing and swapping road meshes every frame, with the real loader thread. It checks every
published chunk byte for byte against a synchronous load (vertex buffer including sway pairs and padding,
cells, colliders, roof grid, anchors, pavement), and checks road meshes against synchronous builds. It
blocks a PNRF read for 120 frames to confirm that frames keep drawing and that a stale result is dropped
after its chunk is evicted. It also denies room for the roof index (#3). `make -f Makefile.desktop
stream-tsan` builds it under ThreadSanitizer. That works on Linux, but on macOS 26 with Apple clang 17 both
TSan and ASan fail at startup, even for a two-thread hello world, so no sanitizer run was possible here.


## Swimmable water overlay (`src/world3d/water_draw.c`, 2026-12-08)

These are PPSSPP runs of the real EBOOT in a private sandbox: fixed GPS fix, swimming, standing still, 30-frame
windows, CPU at 222 MHz. They used a scratch build that times `wt_draw` alone; `env PN_NO_WATER=1` skips
water.bin for whole-frame A/B runs.

| `wt_draw` CPU (ms) | MIT, Charles River (open water) | Stanford, Avery/Baker pools |
|---|---|---|
| first version: 110 m, every triangle shaded and clipped on its own, 2 m pool grid | 2.94 | 1.18 |
| shared vertices, coarser pool grid, 64 m | 0.84 | 0.87 |
| + culling in triangle runs, piece boxes at load | 0.84 | 0.79 |
| **40 m (pools 36 m), pools at most ~48 grid cells** | **0.45** (0.51 at the widest view) | **0.31** |

Whole frame at the MIT spot with the first version: draw 6.3 ms with water vs 3.4 ms with `PN_NO_WATER=1`.
At 64 m the parts measured as follows: bank lift 0.14 ms, ripple 0.07 ms, submit 0.03 ms. The rest is
per-triangle work, so the cost tracks the drawn area, and the range is the main lever. The chunk paint
carries the water beyond the overlay. Desktop bench (scratch, no GPU): at most 873 vertices per frame
across all 51 zones (0.58 ms GE at 1.5 Mv/s), mostly 300-500. No allocation per frame: one static
4800-vertex buffer; the piece and run boxes are allocated once at zone load. Real hardware timing is still
to be confirmed.
