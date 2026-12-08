# Zone build performance

## Offline benchmark

I profiled Eastern Illinois University (EIU, 120 chunks) on `main` at `adf73a9` before applying the optimizations. The builds used the cached OSM and elevation inputs in `tools/cache` with `--offline --force`. Both the writable cache and the pack output were in temporary workspace directories. The batch benchmark added Babson and Merrimack. Measurements used Python 3.12 on arm64 macOS with Shapely 2.2.0.

| Workload | Main | Optimized, `--jobs 1` | Optimized, `--jobs 4` | Speedup at `--jobs 4` |
| --- | ---: | ---: | ---: | ---: |
| EIU | 3.00 s | 2.73 s | 2.71 s | 1.11× |
| EIU, Babson, Merrimack | 12.55 s | 11.60 s | 5.66 s | 2.22× |

Each time is the median of three unprofiled runs, including interpreter startup and pack publication. Chunk workers gave a small gain on EIU because startup and data transfer consumed much of the time saved. The three-campus run used one worker per campus.

Example profiling command from the repository root, with `tmp` set to an existing temporary directory in the workspace.

```sh
python -m cProfile -o "$tmp/eiu.prof" tools/build_universities_zones.py \
  --only eiu --offline --force --read-cache-dir tools/cache \
  --cache-dir "$tmp/cache" --data-dir "$tmp/output"
```

Use `--jobs 1` with the optimized version to profile all build work in the same process.

## Profile

cProfile measured 4.745 s on main and 4.107 s after the changes in serial mode. It counted 18.1 million and 11.4 million calls, respectively. Cumulative entries overlap.

| Cost on EIU | Main | Optimized serial |
| --- | ---: | ---: |
| Building geometry, including window overlays | 1.162 s cumulative | 0.313 s |
| Window pane generation within building geometry | 0.899 s cumulative, 15,958 calls | 0.065 s, 139 calls |
| Terrain draping | 0.711 s cumulative | 0.716 s |
| Vectorized GEOS polygon intersection | 0.315 s self, 2,018 calls | 0.332 s, 1,959 calls |
| Earcut wrapper | 0.168 s cumulative, 14,175 calls | 0.180 s, 13,907 calls |
| Region tile build | 0.356 s cumulative | 0.398 s |
| YAML safe loading | 0.290 s cumulative, 63 calls | 0.315 s, 61 calls |

Window overlays now hash each candidate pane once and batch geometry, winding, and colors in NumPy. Draping batches cell geometry and bypasses earcut for fully covered mesh cells while keeping the original triangle order. Near and far layers can reuse their chunk clips, and coarse and fine terrain views share the sampled heightfield. On EIU, window generation accounted for most of the serial improvement. Boundary clipping and triangulation remained significant costs.

Both entry points default to `min(4, cpu_count)` jobs and accept `--jobs 1` for serial builds. Campus workers build independent staging directories. The parent publishes them in selection order and updates the indexes after publication. When one campus needs building, chunk workers drape ground geometry in input order while the parent builds scenery. The two pools do not nest. The worker limit budgets 2 GiB per active build process from available memory after reserving 4 GiB, and falls back to serial when memory availability is unknown or too low for parallelism. This is a scheduling estimate based on memory available when the pool starts.

## Verification

All benchmark runs matched main byte-for-byte across both packs, terrain, lights, navigation, fingerprints, indexes, and the rest of the generated files after excluding the pre-existing `seconds` field in each build report. The fixture test independently checks SHA-256 equality for serial builds, parallel chunks, and parallel campuses, and compares the published indexes. Terrain extent handling, campus sources and fingerprints, and the `nav.bin` hook were exercised from the integrated main revision.

The focused university, download, terrain, and navigation suites passed all 50 tests. The full `pytest tools/` run had 703 passes, 42 skips, and one failure. The run on unmodified main had 702 passes, the same 42 skips, and the same failure. The sandbox denied `test_gpsemu_mock.py::test_loopback` permission to bind to localhost. The request to rerun it with loopback permissions failed.

No live builds or package installs were run. All Git integration and verification took place inside the requested workspace. The sandbox denied Git writes to the original linked-worktree metadata and the approval request failed, so the commits were prepared on an isolated copy of `codex/build-speed` fast-forwarded to main.
