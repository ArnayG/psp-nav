# Unit test coverage report

The desktop suite exercises arcade and profile-driven vehicle state for ten simulated minutes with seeded controls, variable frame times, and recurring 0.25 s spikes. It also checks reverse steering and acceleration, handbrake yaw in both directions, and driver-side exit clearance beside a wall.

The picker fixture loads 80 public zones and an empty private overlay. It checks stable category and source order, one destination for a university whose coordinates fall inside a listed zone, ID aliases, and bounded output. Great-circle cases check nearly antipodal routes in both directions, eastbound and westbound date-line crossings, and identical endpoints.

A sparse PNTX fixture verifies decoded pixels at two mip levels. The same test streams legacy and textured PNCK chunks from one pack and records draw submissions to verify that a missing material uses vertex color without binding a texture. Python tests exercise budget-pruned prop colliders across a chunk seam, a passage cut that connects a synthetic courtyard to its spawn, and exact reproduction of every sampled house field across interleaved seeds.

## Expected failure

`tools/tests/test_recent_pipeline.py::test_passage_connects_courtyard[pnck-v2]` is a strict expected failure. At `tools/walkability.py:60–62`, `load_colliders` skips 16 bytes per vertex for every submesh. Textured PNCK v2 vertices occupy 20 bytes. The reader consumes vertex bytes as a collider header, then indexes an empty ring at `tools/walkability.py:68` in this fixture. Reuse the primitive-aware submesh traversal in `tools/pnfmt.py:211–225` to find the collider offset, then remove the expected-failure marker when the v2 case passes.

## Verification

- `make -f Makefile.desktop test` passed. The existing runner reported 38,548 passing checks and the new runner reported 263 passing checks.
- The focused pipeline run across the new tests, walkability, style profiles, textures, binary formats, suburb props, and vehicle handling reported 124 passed, 3 skipped, and 1 expected failure. The skips require a built Stanford zone.
- The full `tools/tests` run reported 320 passed, 42 skipped, 1 expected failure, and 2 failures in existing tests. The sandbox denied the loopback socket bind in `tools/tests/test_gpsemu_mock.py:57`. The exporter test at `tools/tests/test_runtime_model.py:56` omitted `--model mercedes_190d`, so the CLI rebuilt the default outputs instead of writing the temporary fixture. Passing that option alongside `--out` selects the intended CLI path at `tools/build_models.py:140–147`.
