# Campus fidelity pipeline

The university builder now uses a 1000 m default radius, optional public campus
overrides, and a 30,000,000-byte combined tile and chunk pack budget. The
configuration and style schemas are in `docs/UNIVERSITIES.md`. Stanford keeps
its full zone and Palo Alto map.

The common builder now preserves courtyard rings and OSM building parts, uses
mapped heights and roof shapes, and emits textured PNCK v2 near geometry with
baked-colour far geometry. The campus builders share Stanford's passage, arcade,
prop, and collider logic. Explicit OSM passages split across ways are joined for
opening generation. Reports include per-building height sources, unresolved
landmark pins, walkability results, and pack measurements. The nine landmark
families use original geometry fitted to OSM outlines.

The shared cache contains bare-earth terrain rasters, with no paired 3DEP
first-return surface rasters found. The new DSM–DTM building and canopy path was
verified with offline raster fixtures. Campus builds use the OSM and style
fallbacks when the paired USGS data is unavailable. The reference stage writes
public Maps and Street View links. The compare stage produces textured eye-level
previews and side-by-side pairs. Photo panels show a pending state until an
agent supplies screenshots.

## Rebuild the catalogue

Run from the repository root. Stage available 3DEP DSM and DTM rasters under
`build/university-cache/dem/` according to the names and geographic bounds
contract in `docs/UNIVERSITIES.md`.

```sh
tools/.venv/bin/python tools/textures/make_world_set.py && tools/.venv/bin/python tools/build_textures.py world
tools/.venv/bin/python tools/build_tiles.py paloalto
tools/.venv/bin/python tools/build_zone.py --zone stanford
tools/.venv/bin/python tools/walkability.py --zone stanford
tools/.venv/bin/python tools/build_universities_zones.py --all --force --cache-dir build/university-cache --read-cache-dir tools/cache
tools/.venv/bin/python tools/build_universities_zones.py --all --stage reference --cache-dir build/university-cache --read-cache-dir tools/cache
```

The runtime keeps `texture_set = world` (the suburb + campus union with global ids). After adding campus materials, run `tools/textures/make_world_set.py` and `tools/build_textures.py world`; `campus_buildings.materials()` tints against the world set's neutral means.
Once screenshots are in the paths listed in
`build/university-reference/reference_todo.md`, run:

```sh
tools/.venv/bin/python tools/build_universities_zones.py --all --stage compare
```

Use `--offline` with a complete cache. The online build fetches extended OSM
extracts for furniture and building relations and writes new downloads to the
writable cache. `data/university_pack_totals.json` records all 51 catalogue
entries, including missing packs. The nominal allocation for the 50 generated
zones is 1,500,000,000 bytes plus Stanford's existing full-zone and map pack
sizes. Actual totals depend on coverage, per-campus overrides and geometry.

## Verification

```sh
MPLCONFIGDIR=build/mpl tools/.venv/bin/python -m pytest tools/tests/test_campus_fidelity.py tools/tests/test_university_zones.py tools/tests/test_walkability.py tools/tests/test_pnfmt.py --basetemp=build/pytest-target -q
```

The focused suite passed 35 tests with 3 skips. The full suite reported 327
passes, 42 skips and 2 failures. The full Python suite also reproduced two failures on a clean
archive of the starting branch. The sandbox rejects the GPS mock's loopback
socket bind, and the existing runtime model exporter CLI test expects a private
variant file that the baseline exporter did not produce. The combined campus
texture set packed 22 material IDs into 42,096 bytes.

### Cached builds

The full cached sweep built 29 generated campus zones plus the canonical
Stanford and Palo Alto pair. The 30 packs totalled **837,653,398 bytes**.
The 29 generated campus pairs accounted for **710,008,282 bytes** and Stanford
and Palo Alto accounted for **127,645,116 bytes**. The remaining 21 catalogue
entries lacked complete OSM extracts. The rollup at
`build/campus-final/data/university_pack_totals.json` lists all 51 IDs.

I decoded the 29 generated chunk packs and verified a maximum of **4999 near**
and **700 far** triangles per chunk, including far ground. Every generated pair
was below the 30 MB budget, and every emitted material ID was present in the
combined texture pack. Every checked spawn reached the edge. The sweep flagged
45 mapped-path crossings and 37 path pockets before the final passage fix.
The full Stanford check found zero blocked paths and zero path pockets.

Final command-line smoke builds after the facade refinement included MIT, Yale
and Toronto. A separate final UT Dallas build opened all 13 blocked mapped
paths by connecting the corridors at their OSM junctions.

| Campus | Pack bytes | Near max | Far max | Blocked paths |
| --- | ---: | ---: | ---: | ---: |
| MIT | 26,523,952 | 2581 | 697 | 0 |
| Yale | 26,836,160 | 1894 | 700 | 0 |
| Toronto | 27,267,870 | 1600 | 699 | 0 |
| UT Dallas | 26,247,776 | 4984 | 612 | 0 |

The reference stage generated 180 viewpoints across the 30 campuses with
complete cached OSM. The real MIT compare run rendered all six viewpoints. The offline fixture also
verified composition with a supplied screenshot. No Street View screenshots
were captured during this work. The separate campus style and landmark YAML
deliverables were outside this task's ownership.

No changes were committed or pushed. The request contained conflicting commit
instructions, so I followed the explicit instruction to leave the worktree
uncommitted.

An empty scratch file was briefly created outside the worktree and removed.
