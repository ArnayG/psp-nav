# Corrupt data handling

Players copy data files to a Memory Stick by hand, so any file can be truncated or damaged. A bad file must make the game report an error and never crash. The PSP's MIPS CPU also faults on an unaligned 16- or 32-bit load, so an odd offset in a file is as dangerous as an out-of-range one.

This document covers the readers in `src/data/pak.c` (packs, vector tiles, chunks, heightfields), `src/core/json.c` and `src/core/config.c`, and the test that checks them.

## The rules the readers follow

- **Compare against the remaining byte count.** A bounds check is written as `len > remaining`, never as `cursor + len > end`. On the 32-bit PSP the sum can wrap, and forming a pointer past the end is undefined behaviour.
- **Compare counts, don't multiply them.** `vertex_count > remaining / sizeof(Vertex)` cannot wrap. `vertex_count * 16` can.
- **Read multi-byte fields with `memcpy`.** A pointer is handed to a caller that dereferences it directly only after its alignment has been checked. That covers tile `int16_t xy[]` (2-byte) and chunk `Vertex` records (4-byte).
- **Check floats before they reach an integer cast or grid index.** They must be finite and in a sane range. The check works on the bit pattern, so it still holds under `-ffast-math`.
- **One bad entry costs one blob.** An oversized, wrapping or past-EOF pack entry does not fail the whole pack: `pak_read` returns NULL and the chunk streamer marks the entry bad. An index that is not sorted is corrupt as a whole, because binary search depends on the order.

## Review findings (docs/reviews/2026-12-06-codex-review.md)

| # | Finding | Status | Fix |
|---|---|---|---|
| 3 (pak side) | `chunk_validate` accepts a vertex count whose byte size wraps | Confirmed by code inspection. On 64-bit desktop the product does not wrap, so the test cannot show the crash there. | Counts are compared with `remaining / 16` (vertices) and `remaining / 8` (collider points). `prim` must be 3 and the count a multiple of 3. Bounds, vertices and collider points must be finite and within ±2^20 m. Trailing bytes are rejected. |
| 4 | Tile layer length can wrap, odd layer sizes misalign the next layer, and the name pad byte is not checked | Confirmed. The old reader accepted odd `byte_size` layers and tiles at odd addresses, and the test caught it handing out odd `int16_t *` pointers (UBSan: misaligned load). | Remaining-byte checks throughout. `byte_size` must be even, the blob 2-byte aligned, and the padded name plus `part_count` present before either is read. `vt_validate` walks exactly `layer_count` layers. Each layer's features must end exactly at `byte_size`, and the last layer exactly at the blob end. |
| 5 | A damaged heightfield can reach out-of-bounds sampling, and cell 0 gives NaN | Confirmed. The old loader accepted cell 0, a negative cell, a NaN cell and an infinite origin, and NaN queries reached the float→int cast. | Each dimension must be 1..65535 and is checked by division against the samples actually present. Origin and cell must be finite, with cell > 0. `hf_sample` clamps NaN/inf to an edge before casting and indexes with `size_t`. |
| 9 | Unbounded JSON nesting exhausts the stack | Confirmed. The old parser died with a stack overflow on 200,000 `[`. | Nesting is limited to 64 levels, with the error `nesting too deep`. |

`src/core/config.c`: the `[game]` tunables were range-checked in commit 1dccc50 (review #15). This work adds the same finite-and-in-range check to `[gps]` (`sim_start`, `smoothing`, `fixed_lat`/`fixed_lon`), `[ui] start_zoom` and `[gfx] near_dist`/`far_dist`. An invalid value keeps its default. `adaptive` and `perf` now go through `atof` instead of `atoi`, because `atoi` has undefined behaviour on an overflowing number. Overlong lines (100 KB keys, values, section names and comments), embedded NULs, CR line endings and malformed sections were all tested. Nothing in config.c broke on any of them: it parses in place with no fixed-size line buffers, and `config_save_value` truncates into its 256-byte scratch copy.

### Other hardening done at the same time

- **JSON:**
  - A number must start with `-` or a digit, which keeps out strtod's `inf`/`nan`/`infinity`.
  - A number must be finite, so `1e999` gives the error `number out of range`.
  - Trailing characters after the root value are an error.
  - A failed parse frees its partial tree. `json_free` is still safe to call afterwards.
- **Pack:**
  - `pak_open` rejects an unsorted or duplicate-key index.
  - `pak_read` rejects entries that overlap the header or index, wrap past 2^32, or exceed 16 MiB.
  - `pak_find` uses an overflow-free midpoint.

## New issues found by the corrupt-data test

1. **A huge but finite chunk coordinate caused undefined behaviour in the streamer.** UBSan reported `1.08e32 is outside the range of representable values of type 'int'` at `src/world3d/chunks.c:293`, the grid-cell `(int)floorf(...)` in `build_vbuf`. The same pattern appears at lines 141 and 335. A NaN/inf check alone does not catch this. **Fixed** in `chunk_validate`: every bound, vertex and collider coordinate must satisfy |v| ≤ 2^20 m. Real zones span a few km, and the Stanford data still validates. Regression: `regress_chunks` ("huge vertex x/z", "huge collider point", "2^20 m still accepted"). *Note for the chunks.c owner:* clamping before those casts would make `chunks.c` safe on its own as well.
2. **An empty pack entry past EOF read as present.** For a size-0 entry with an offset past EOF, `pak_read` "read" 0 of 0 bytes and returned a buffer. This was harmless only because the validators then reject a 0-byte blob. **Fixed**: `pak_read` returns NULL for size 0. Regression: `regress_pak` ("empty entry past EOF").
3. **Per-entry pack damage.** The first version of the hardened `pak_open` rejected the whole pack when one entry was bad. That conflicted with the chunk streamer's per-entry bad-chunk tracking (and with `tests/test_lod.c`). Per-entry problems are now left to `pak_read` and the streamer.

Running the same campaign against the readers from before this work (`CORRUPT_NO_REGRESS=1`, old `pak.c`/`json.c`) produced:

- about 494,000 failed checks;
- misaligned `int16_t`/`Vertex`/`SubMesh` loads after validation had passed;
- tiles at odd addresses accepted;
- out-of-range float→int conversions in `chunks.c`;
- the JSON stack overflow, from the regressions.

The current readers pass all checks.

## The test

`tests/test_corrupt_data.c`, run with `make -f tests/corrupt.mk`.

**Input data:**

- `tools/make_testdata.py` generates valid data into `build/corrupt_testdata`, using the `tools/pnfmt.py` writers.
- The test also builds tiny files by hand (an 88-byte tile, a 264-byte chunk, 4×3 and 1×1 heightfields, mini packs), so trying every truncation length is cheap.

**Damage applied** (fixed xorshift seed, so every failure reproduces):

- every truncation length of each small sample, and sampled lengths of the large ones;
- bit flips, random byte runs, zero/0xFF runs;
- inserted and deleted bytes, which shift everything after them and so misalign it;
- block splices;
- writes into the structural fields, which are mapped by walking each valid sample. The values written are:
  - interesting values (0, odd, 0x7FFF/0x8000/0xFFFF, 0x10000003, which wraps ×16, 0xFFFFFFF0);
  - small deltas;
  - file length ±1, length − 16, and offset | 1, for offsets past EOF and odd or misaligned offsets;
  - NaN, ±inf, 1e38 and denormals in float fields.

**Readers exercised:**

- `pak_open`, `pak_find` and `pak_read` on every entry;
- `vt_validate`, plus layer/feature iteration on every variant. Accepted tiles get a full walk of every point through the `int16_t *` pointers, as `map2d/tilecache.c` does it.
- `chunk_validate`, plus a walk of accepted chunks with direct struct and float loads, as `parse_subs`/`parse_cols` do it;
- the real streamer, `cc_open`/`cc_stream`/`cc_update`/`cc_close` from `world3d/chunks.c`;
- `hf_load`, plus `hf_sample` at corners, random points, NaN, ±inf and ±FLT_MAX;
- `json_parse` with a full tree walk;
- `config_load`, with every field range-checked afterwards;
- `config_save_value`, with a reload of its output.

**Invariants checked:** every rejection carries an error and owns no memory or file handle, every accepted value is in range, and no file handles leak.

**Volume:** about 182,500 variants, made up of:

| Format | Variants |
|---|---|
| Tile | 38.8k |
| Chunk | 44.6k |
| Tile pak | 17.2k |
| Chunk pak | 16.4k |
| Heightfield | 26.1k |
| JSON | 26.1k |
| INI | 13.3k |

Together they produce about 32.5 million checks, in about 4 s.

**Regression cases:** `regress_tiles`, `regress_chunks`, `regress_hf`, `regress_json`, `regress_ini` and `regress_pak` pin each issue above with a hand-built file.

**Sanitizers:** the build uses `-fsanitize=address,undefined -fno-sanitize-recover=all`. On this machine, the Apple clang 17 ASan runtime hangs before `main()` on macOS 26: even an empty program is stuck in `dyld_shared_cache_iterate_text_swift` during shadow setup. So `corrupt.mk` first probes ASan with a 10 s alarm. If the probe fails, the test is built with UBSan only, and memory errors are caught a different way:

- Every buffer handed to a reader ends on a `PROT_NONE` guard page. The gap is at most `align − 1` bytes for exact-size blob copies, and under 16 bytes for `plat_load_file` buffers.
- The run uses `libgmalloc`, which puts a guard page after each `malloc`.
- On a machine where ASan works, the makefile uses it automatically.
