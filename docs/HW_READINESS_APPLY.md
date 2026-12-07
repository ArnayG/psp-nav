# PSP hardware readiness implementation report

The desktop build and C verification passed. PSP compilation, a production-data install, and on-device verification remain open. The first-boot procedure is in [docs/FIRST_BOOT.md](docs/FIRST_BOOT.md).

## Implementation

- **Memory.** Reserve 4 MiB outside the Newlib heap for firmware and late services. Log pre-heap total and largest free block, then sample partition and heap usage through boot, streaming, USB startup and resume. Select a reduced profile when the pre-heap contiguous block is below 30 MiB. The reduced profile halves the tile caches, caps the chunk cache at 5 MiB and tightens the read limits for models, heightfields and chunk staging. Bound pak index counts and open descriptors before loading. Charge retired colliders, replacement meshes, label capacities, pending tile decode and road scratch to their cache budgets. Release map tiles and indices before campus or Travel entry.
- **Memory Stick and loading.** A bounded, below-render-priority worker opens paks and performs offset reads, tile validation and fill/label decode, chunk validation, Travel map decode and diagnostic writes. Main collects completed buffers before publishing them to rendering or physics. Campus shows an animated loading screen and primes up to four nearby chunks. Persistent pack reads reopen after resume and have bounded retry and cooldown paths. Structurally invalid chunk data can be skipped. Memory Stick stages use exclusive, padded 64-byte cache lines and pre-read cache maintenance.
- **Lifecycle and audio.** Set explicit stack sizes and priorities for main, audio, I/O and callbacks. HOME requests cooperative shutdown with a bounded fallback, and cleanup drains I/O and joins the audio thread before releasing its channel. Suspend stalls new work and quiesces audio when time permits. Resume invalidates stale descriptors, restores GU and texture state, resets timing and input edges, and restarts audio and the USB receiver. Saves use a same-directory temporary file with previous-file recovery.
- **USB GPS.** Check startup and teardown operations individually, including the invalid-argument path. Verify already-started drivers and unwind only acquired resources. Preserve the failed operation for the HUD. Require advancing receiver timestamps before refreshing position, including after reopening a receiver, and age out stalled data. GPSemu can require an app relaunch after its server or Wi-Fi connection is lost.
- **Diagnostics and packaging.** Hold SELECT+START during launch, use `--hw-diagnostics` when a loader supports arguments, or use the chord during play. The page shows partition and heap memory, eDRAM layout, thread priorities and stack headroom, USB state, and recent errors. Logs are batched to the EBOOT directory and filter location and route messages. GE telemetry records list usage including termination, dropped draws, frame bands, and vertices and bytes by stride. The build check validates PARAM.SFO and produces SDK build-rule fingerprint, compiler, link-map, section, symbol and import artifacts. Installation checks the public manifest and verifies each copied file by SHA-256.

## Verification

| Check | Result |
| --- | --- |
| Desktop SDL/OpenGL build | Passed |
| Main and recent-modules C harnesses | 39,399 and 263 checks passed |
| Corrupt-data harness | 215,576 variants and 33,298,986 assertions passed with UBSan and guard pages. The environment's ASan startup probe was unavailable. |
| Desktop headless smoke | Map to campus and Travel arrival passed on generated fixtures |
| Textured render bench | Passed. Modeled fill-inclusive times were 37.86/38.45 ms and 38.97/39.56 ms with sampling off/on. |
| Synthetic-zone physics stress | Completed 600 trials. Two bike TELEPORT events and one grapple POP matched the existing baseline. |
| Shared PSP branches | Host compiler syntax check passed for startup and the pak, texture, tile, chunk and Travel loaders with `__PSP__` defined |
| USB host firmware stubs | Passed all six startup failure injections, reverse teardown, borrowed-resource checks, stalled timestamps and receiver-clock reset after reopening |
| Packaging with synthetic PBP and data | Validated the SFO, staged and verified 19 files, and rejected a changed DISC_ID and missing generated packs |
| PSP build and full Python suite | Blocked by the worktree-only instruction. The configured PSP SDK and Python test environment are symlinks outside the worktree. |

## Remaining work

- Confirm the linked PSP SDK's heap reserve and GU behavior with `make check-psp`. Build the generated production packs before staging the complete install. The heap peak is sampled and the cache caps track payload rather than the allocator's metadata.
- Use the PSP-3000 to validate firmware callback order, sleep during I/O, clean HOME relaunch, cache coherency, audio recovery, GPSemu and GPS-290 behavior, and the effective memory, GE and Memory Stick budgets. GPS-290 activation timing requires a receiver.
- Campus vertex conversion and zoom-dependent road mesh rebuilding still run on main. The loading screen pumps while waiting for background jobs, and entering campus or Travel still waits for the initial assets. Use device timings to choose read coalescing, a smaller display list, coarser far terrain, or further changes to mesh conversion.

The edits are uncommitted. The task gave conflicting commit directions, and the current branch's Git metadata is outside the allowed worktree.
