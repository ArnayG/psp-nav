# Pitched roof physics

The zone builder derives convex roof facets from the near mesh, merges coplanar
faces where the merged outline stays convex, and clips the results into each
overlapping chunk. It writes a minor-1 PNRF companion entry in the chunk pack.
The existing PNCK payloads still carry flat caps for older readers. Missing,
malformed, and unsupported companions fall back to those caps.

The chunk cache indexes the packed facets in its existing cell grid at load
time. Physics samples the highest reachable roof surface for the player and
bike, and grapple aim uses the sampled height at roof edges. Roofs above
approximately 40° give downhill sliding contact. Steady-state queries perform
no allocations. Wall and chase-camera collision still use ring extrusions up
to the eaves. Special landmark models with authored collider caps and no
generated roof-surface data retain their authored caps.

## Verification

| Check | Result |
| --- | --- |
| `make -f Makefile.desktop test` | 40,083 main checks, 273 recent-module checks, and 4 audio checks passed. |
| `make` | Produced `EBOOT.PBP`. The SDK emitted its import-fixup warning about stub order. A build from the starting commit emitted the same warning. |
| `tools/.venv/bin/python -m pytest tools/` | 459 passed, 42 skipped, and 1 failed. The only failure was `test_gpsemu_mock.py::test_loopback`, where the sandbox denied the local socket bind. The escalation request to rerun the suite was rejected. |

The synthetic C pack exercises gable and hip heights, continuity across a
chunk seam, stacked roof surfaces, airborne landing, biking over a ridge,
sliding off a steep face, and legacy and truncated-companion fallback. The
Python tests compare encoded planes with rotated gable and hip meshes to within
0.1 m and verify that a synthetic university build emits the companion
entries. All generated zones used small fixtures inside the worktree.

## Commit status

The worktree contains the completed edits. Git could not create its index lock
in the shared repository metadata, and the escalation request to stage and
commit was rejected. The branch still points to its starting commit.
