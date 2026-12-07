# PSP textured near-LOD performance

## Before and after

The Stanford Main Quad and Quad front / Oval sweep could not run in this worktree. The checked-in Stanford directory has zone metadata, but lacks `height.bin` and `chunks.pak`. The measurements below use the existing synthetic PNCK v2 walls in the desktop count-only harness. Each wall is one chunk at `(0, -1)` with two visible cells and four materials. Both revisions used the same camera, with the two cells in merge order. The baseline renderer was built and measured before the changes.

| Synthetic wall | Sampling | Draws per chunk, before → after | Binds per frame, before → after | Estimated GE ms, before → after | Desktop renderer CPU ms, before → after |
|---|---|---:|---:|---:|---:|
| 18,804 triangles | On | 8 → 4 | 4 → 4 | 38.45 → 38.45 | 0.000160 → 0.000158 |
| 19,356 triangles | On | 8 → 4 | 4 → 4 | 39.56 → 39.56 | 0.000161 → 0.000160 |
| 18,804 triangles | Off | 8 → 8 | 0 → 0 | 37.86 → 37.86 | 0.000129 → 0.000139 |
| 19,356 triangles | Off | 8 → 8 | 0 → 0 | 38.97 → 38.97 | 0.000132 → 0.000139 |

The desktop CPU figures are medians of 15 alternating runs of 20,000 frames per condition. They include renderer and profiler work against counter-only drawing stubs. The sampled ranges overlap between revisions. The GE estimate uses the repository's model of 1.5 million vertices/s, one screen of fill and 0.007 ms per bind. Those model inputs stayed the same, so the estimate shows no change. It does not model GE command processing or instruction fetches from a sublist.

With sampling on in these fixtures, the PSP path would replace eight inline textured draws with four normal GU calls. The installed SDK emits four command words per inline draw, two per call in the frame list, and five per called list including return. Excluding matrices and material state, the textured geometry therefore contributes 128 → 32 bytes to the frame list and 32 → 28 command words for the GE to execute. Four fewer submissions also mean four fewer GU stall-address updates in this case. Views with no eligible merges can execute more command words because a call and return wrap each draw. Actual CPU and GE milliseconds on a PSP-3000 remain unmeasured.

## Batching and list lifetime

The baseline already bound each visible material once per frame. The new material buckets carry just the cells that use each available material, preserving front-to-back chunk and cell order within that material. Within a chunk, adjacent vertex spans merge if all their cells are visible, their order already agrees with the vertex buffer, and none needs clipping. A two-chunk integration test submits three sampled triangles in two draws with one bind.

PSP chunk loads build immutable GU sublists for the eligible textured spans and keep them with the chunk vertex buffer in main RAM. The two-cell, four-material fixtures require 384 bytes of sublist storage per chunk. The chunk budget includes this storage. A near upgrade rebuilds the lists. Downgrade and unload release them after the previous frame's GU sync. Clipped or oversized draws use the inline path, which also covers a chunk that loads without room for its sublists. The HUD and profiler log expose textured draw, bind and cached-call counts. The desktop bench now reports per-chunk submissions and frame-wide binds for the Main Quad and Oval sweep when the Stanford data is available.

## Compact vertex evaluation

The PSP renderer already uses a 12-byte runtime format with `GU_TEXTURE_16BIT | GU_VERTEX_16BIT` and a chunk-relative model scale. It keeps a 16-byte float-UV fallback for wide triangles. The fixtures round-tripped their disk UVs exactly and showed up to 0.397 mm of position error per coordinate against the float path. Compact UVs at the existing 1/1024-repeat scale represent the PNCK 1/256-repeat grid exactly when they fit, but they cover only about 64 repeats after rebasing. Reducing the UV scale to 1/256 would cover about 256 repeats, while signed 16-bit disk UVs can span almost that entire interval before rebasing. A different UV encoding alone would still leave quantization error for PNCK's float XYZ. The existing compact and wide formats were retained. The PNCK and PNTX binary layouts are unchanged.

## Verification

- `make -f Makefile.desktop test` passed with 39,407 main checks and 272 recent-module checks. Coverage includes material order, adjacent-range merging, non-mergeable spans, cross-chunk binds, and submitted triangle order.
- `make -f Makefile.desktop` built the SDL2/OpenGL executable.
- `make` built the PSP EBOOT with the existing toolchain.
- `make -f Makefile.desktop bench-textures` passed the draw, texture fallback, clipping, emissive overlay and far-LOD checks. The per-chunk sweep output was also exercised with a synthetic pack.
- `make -f Makefile.desktop bench` stopped at the missing Stanford heightfield. All completed measurements and tests ran without an emulator.
