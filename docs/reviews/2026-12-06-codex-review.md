# PSP Nav technical review

Reviewed all 53 commits in `6f73284..157d51c`, including the two merges. Findings refer to the code at `157d51c`. The review focused on the C runtime, PSP backend, and the v1 binary readers and writers.

## High severity

1. **The camera can use freed collider rings** — `src/world3d/world.c:398`, `src/world3d/world.c:441`, `src/world3d/world.c:449`, `src/world3d/chunks.c:42`.
   A frame gathers pointers into chunk-owned collider allocations and runs physics. When a pending read completes in `wr_update`, the cache can evict one of those chunks to make room for the new mesh. In a tight cache, the gathered slot can be evicted when it is the farthest resident slot or a large load exhausts the other candidates. Third-person drawing then passes the old pointers to `phys_solid` when shortening the camera boom. Rebuild the ring list after the last cache mutation and before drawing, or pin the collider allocations through their final consumer.

2. **Chunk pack sizes can wrap the staging allocation on PSP** — `src/world3d/chunks.c:30`, `src/world3d/chunks.c:32`, `src/world3d/chunks.c:468`, `src/world3d/chunks.c:520`.
   A corrupt index entry with a size near `UINT32_MAX` wraps `stage_cap + 16` to a small allocation. The reader still passes the original size to synchronous or asynchronous IO. A short read can already have copied more bytes than the allocation holds before the byte-count check runs. This path bypasses the cap in `pak_read`. Validate each entry against the file length, an explicit chunk-size limit, and the IO return type before allocating or scheduling. Compute the padded allocation with checked `size_t` arithmetic.

3. **Chunk validation can accept a wrapped vertex count** — `src/data/pak.c:150`, `src/world3d/chunks.c:143`, `src/world3d/chunks.c:261`.
   On 32-bit PSP, a corrupt `vertex_count` can wrap the byte multiplication to a value that fits in the blob. Validation and submesh iteration advance by the wrapped byte count, but mesh construction iterates using the original count and reads beyond the staging buffer. Before advancing, compare the advertised count with `remaining_bytes / sizeof(Vertex)` and validate the triangle-list primitive and count. Apply the same remaining-length pattern to collider records and reject non-finite vertex positions before quantization and grid indexing.

4. **Tile validation allows arithmetic overflow and unaligned halfword reads** — `src/data/pak.c:76`, `src/data/pak.c:82`, `src/data/pak.c:98`.
   On PSP, a corrupt layer length can wrap the additive bounds check and leave feature parsing with an end pointer outside the tile. An odd layer payload can also place the next layer's features at an odd address, where `rd16` can fault. Separately, the feature-length check omits the padding byte after an odd name. Use remaining-byte checks before pointer or offset advances, require even layer lengths, and check the padded name plus the part count before reading either. Verify the feature and layer cursors finish on their declared boundaries.

5. **A corrupt heightfield can reach out-of-bounds sampling** — `src/data/pak.c:173`, `src/data/pak.c:192`, `src/data/pak.c:203`.
   Damaged dimensions can make the payload-size calculation wrap and allow a short file to load. The first spawn or terrain sample can then index beyond the allocation. A zero cell size also passes validation and produces a NaN at the grid origin, which the sampler casts to an integer. Check dimensions against the available sample count using division, validate finite origins and a finite positive cell size, and use `size_t` for row indexing. Reject non-finite query coordinates before conversion.

6. **Persistent draws can overrun the PSP display list** — `src/platform/psp/plat_psp.c:423`, `src/platform/psp/plat_psp.c:433`, `src/world3d/wrender.c:145`.
   A dense v1 chunk can interleave visible triangles with triangles rejected by the CPU near clipper, causing one persistent draw for each surviving triangle. The v1 record and resident-mesh budget allow more than 100,000 such runs. The linked SDK's non-indexed draw path emits 16 bytes per draw before matrix updates, so the commands alone can exceed the 1.5 MiB list. Only transient vertex copies check for remaining space. Enforce the command budget on every draw and state change, reserve space for finishing the list, and coalesce fragmented runs or end rendering early when the budget is exhausted.

7. **A 33rd bad chunk can hang campus entry** — `src/world3d/chunks.c:425`, `src/world3d/chunks.c:464`, `src/world3d/chunks.c:516`.
   If 33 indexed chunks near the spawn are unreadable or fail validation, the first 32 can be remembered, but the next failure cannot be recorded. `cc_stream` selects that same chunk indefinitely because it stays eligible and the loop only counts successful loads. During asynchronous streaming, the same failure starves later jobs every frame. Track failures by pack entry and bound the number of attempts as well as successful loads. Distinguish permanent errors from transient IO or memory pressure and give transient errors a retry delay.

## Medium severity

8. **Map mesh allocation failures can crash or overwrite memory** — `src/map2d/tilecache.c:184`, `src/map2d/tilecache.c:200`, `src/map2d/tilecache.c:304`, `src/map2d/map.c:635`.
   If fill allocation fails on a tile with water or landuse, the positive `nfill_nobuild` survives. Below zoom 14.5 the draw path uses that count with a null vertex buffer. In the road builder, a failed `realloc` leaves `cap` increased while the old allocation is still in use. If a later line layer supplies another feature, the builder writes past the old array. Clear both fill counts on failure and only commit the new capacity after successful allocation. Make the road builder abandon the partial rebuild cleanly on allocation failure.

9. **Unbounded JSON nesting can exhaust the main thread stack** — `src/core/json.c:73`, `src/core/json.c:91`, `src/core/json.c:103`.
   A syntactically valid but deeply nested array anywhere in an edited manifest, region, zone, or landmarks file is parsed recursively before the app inspects its fields. Sufficient nesting crashes instead of returning a parse error. Enforce a nesting limit with a descriptive error or use an iterative parser with a bounded stack.

10. **Bad region zoom metadata reaches undefined shifts and excessive tile iteration** — `src/app.c:198`, `src/map2d/map.c:318`, `src/map2d/map.c:322`.
    If a region with a readable pack declares `data_zooms` as `[32]`, that value reaches the signed shift directly. Even a large representable data zoom paired with a low view zoom can make the loops scan an enormous rectangle, although the tile loader allows only a few actual loads per frame. Validate zooms and their relationship to the supported view range while loading the metadata. Clip or limit the tile search before iterating.

11. **The bundled simulator route is missing** — `data/config.ini:4`, `src/main.c:111`, `src/gps/gps_sim.c:40`.
    Commit `3090121` deleted `data/sim/walk.gpx`. In a clean checkout or fresh PSP install, the documented `--gps sim` example and the Sim menu choice now report a missing track with the stock config. Restore a bundled route at the configured path or update the config, install target, and examples together to use an available fixture.

12. **A stationary GPX track publishes a valid NaN fix** — `src/gps/gps_sim.c:45`, `src/gps/gps_sim.c:48`, `src/gps/gps_sim.c:66`.
    Two identical trackpoints satisfy the startup check and give a total distance of zero. Polling computes a remainder with a zero divisor and returns NaN coordinates with `valid=1`. The map can feed those coordinates into tile-index casts. A non-finite coordinate parsed by `atof` can poison the same path. Parse and validate finite, in-range coordinates, reject tracks with no traversable segment or explicitly emit a stationary fix, and check the final fix before publishing it.

13. **A lost USB signal leaves TP and pin drop active at the last fix** — `src/gps/gps.c:71`, `src/main.c:165`, `src/map2d/map.c:158`, `src/map2d/map.c:225`.
    After disconnecting the receiver or phone feed, the status dot eventually reports loss, but `g_app.fix.valid` stays set indefinitely. A user whose last fix was in campus can still TP or drop a supposedly current pin at that location. Track freshness separately from the last known position and require a fresh fix for live navigation actions. Present a stale marker explicitly if retaining it for reference.

14. **Some jump and grapple presses disappear between physics ticks** — `src/world3d/world.c:400`, `src/world3d/world.c:404`.
    At render rates above 60 Hz, a frame can receive a Cross or R press and run zero physics steps. On the following frame the button is held, but its pressed edge is gone and the action never fires. Queue action edges until the next physics tick, consume each edge once, and clear the queue on mode or gear transitions as appropriate.

15. **Invalid physics tunables can make substep counts non-finite** — `src/core/config.c:77`, `src/core/config.c:90`, `src/world3d/phys.c:248`, `src/world3d/phys.c:285`.
    A user-edited value such as `zip_speed = inf` passes the positive-value test. Zipping can create non-finite displacement and an undefined float-to-int conversion for the movement step count. Extreme finite speed values can exceed the integer range too. Parse and enforce a finite supported range per tunable, retain defaults for invalid values, and guard both normal movement and rope-correction substep counts before conversion.

16. **The C map projects latitudes outside the XYZ range** — `src/core/geo.c:8`, `src/map2d/map.c:193`, `tools/build_tiles.py:105`.
    The tile builder clamps latitude to the Web Mercator limit. The C transform instead evaluates `tan(lat) + sec(lat)` directly. At the south pole this can cancel to zero, generating an infinite tile coordinate that can poison follow state and reach tile-index conversion, especially while a menu is open and the normal pan bounds are skipped. Clamp finite latitudes to the same limit as the writer, use `asinh(tan(lat))` for the forward transform, and keep non-finite GPS inputs out of map state.

## Low severity

17. **Great-circle distance can become NaN for valid antipodes** — `src/core/geo.c:44`.
    For `(0.08°, 0°)` to `(-0.08°, 180°)`, rounding can put the haversine intermediate above one. The desktop check returned NaN instead of about 20,015 km. This can display a `nan` distance or invalidate GPX replay when the track contains such a segment. Clamp the intermediate to `[0, 1]` before taking square roots.

18. **The shared tile writer can emit invalid UTF-8** — `tools/pnfmt.py:64`, `tools/pnfmt.py:90`.
    A name of 254 ASCII bytes followed by `é` is sliced between the two UTF-8 bytes. `decode_tile` raises `UnicodeDecodeError` on the writer's output. The main tile builder already shortens its names on a character boundary, but other callers of the shared writer remain affected. Apply character-boundary truncation inside `encode_tile` and test a multibyte character at the limit.

19. **Desktop pack opening leaks a file handle on allocation failure** — `src/platform/desktop/plat_sdl.c:427`.
    If `fopen` succeeds and allocating `PlatFile` fails, `plat_fopen` dereferences null and skips closing the file. Close the stream and return null on allocation failure, as the PSP version does.

## Verification

- `make -f Makefile.desktop test` passed all 2,516 assertions. It exercised generated synthetic tiles, chunks, and height data. The production Stanford/Palo Alto binary data was absent from this worktree.
- `make -f Makefile.desktop all` built the desktop app. The standalone SFX harness passed.
- `tools/.venv/bin/python -m pytest -p no:cacheprovider tools/tests` passed 78 tests. The 25 skips depend on generated zone or region data absent from the worktree.
- The PSP build produced `EBOOT.PBP`. `psp-fixup-imports` warned that the import stubs were out of order and continued. Startup impact is unverified. Inspect the linked import table and link order before treating the packaged EBOOT as runtime-verified. Neither PSP hardware nor PPSSPP was used.
- Focused desktop checks reproduced the stationary GPX NaN, non-finite south-pole projection, antipodal distance NaN, and UTF-8 writer failure. The display-list finding was checked against the linked SDK draw routine. The remaining failure paths were verified by code inspection.
- The ordinary render path splits draw counts on primitive boundaries below or at 65,535 vertices. The PSP main thread has the VFPU attribute. The inspected tile, chunk, avatar, font, and transient vertex paths write back the D-cache before the GE reads them. The documented Stanford zone projection agrees between the pipeline and runtime over the zone's local coordinate range.
