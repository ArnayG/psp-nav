# University maps and detailed campus zones

Run from the repo root with the existing pipeline environment.

```sh
tools/.venv/bin/python tools/build_universities_zones.py --only mit,yale --offline
tools/.venv/bin/python tools/build_universities_zones.py --all --force
tools/.venv/bin/python tools/build_textures.py campus --include-set suburb
```

The public catalogue has 51 campuses. Stanford links to the full Stanford zone and
Palo Alto map, which use their existing builders. The university builder generates
the other 50 campus zones and their 4 km × 4 km map regions at Palo Alto's tile
zooms. The default 3D radius is 1000 m. The spawn and `home` use the nearest
walkable outdoor path, with a public local street or open ground as fallbacks.

Each successful build publishes `data/regions/u_<id>/` and `data/zones/u_<id>/`.
It updates `data/manifest.json` and links each ready pair from
`data/universities.json`. `--data-dir` can redirect all packs and indexes for a
validation run. A build resumes by skipping complete campuses with a report.
Use `--force` after editing profiles or staging new inputs.

Downloads go to `build/university-cache` by default. `--cache-dir` selects a
writable cache. `--read-cache-dir` selects a secondary read-only cache and defaults
to `tools/cache`. `--offline` accepts matching legacy Overpass extracts with
less furniture coverage. It can also extend edge elevations from a matching
legacy 3DEP terrain cache. Unavailable OSM is reported per campus and the run
continues. No DEM coverage falls back to flat terrain.

## Campus configuration

Add an optional public file at `tools/campuses/<id>.yaml`. Its values override the
catalogue entry in `tools/universities.yaml`. Mapping fields merge recursively.
Lists replace the corresponding catalogue list.

```yaml
radius_m: 1000
centre: {lat: 42.3601, lon: -71.0942}
style_profile: campus_example
landmarks:
  - osm_type: way
    osm_id: 123456
    type: clock_tower
    parameters: {height_m: 30}
extra_detail_areas:
  - name: Main Quad
    centre: {lat: 42.3601, lon: -71.0942}
    radius_m: 100
budgets:
  pack_bytes: 30000000
  near_triangles: 5000
  far_triangles: 700
```

All keys are optional. `centre` overrides the catalogue origin. A landmark
`osm_type` is `way` or `relation`. Supported types are `clock_tower`,
`bell_tower`, `gothic_tower`, `dome`, `classical_portico`,
`collegiate_gothic_quad`, `chapel`, `stadium_bowl`, `modern_glass_box`
and `pagoda`. Parameters include `height_m`, `width_m`, `depth_m`,
`rotation_deg`, `columns`, `colonnade` and `tiers`. Geometry defaults
come from the mapped footprint and building height. Extra detail areas mark
areas for greater detail retention and can supply named reference viewpoints.
The absolute near and far limits are 6000 and 700 triangles per chunk.
The campus radius may be up to 2000 m. A larger radius can require a larger pack
budget. For an OSM building relation with parts that cover the entire outline, a
pin on the outline or relation decorates the largest part. A pin on a particular
part decorates that part.

A campus style file in `tools/style_profiles/<id>.yaml` can include a `campus`
mapping with `default_height_m`, `building_heights_m` (keyed by OSM
`building` value), `wall_material`, `roof_material`, `window_material`,
`wall_colour`, `roof_colour`, `roof_shape`, `roof_angle` and `palette`
(existing terrain and surface palette keys). Material values can be OSM
material names or texture names from the campus and suburb material manifests.
Colour values are CSS colour names or quoted RGB hex strings. Missing fields
inherit the builder defaults. `centre` may also be written as `[lat, lon]`.


## Heights, geometry and materials

The US campus builder reads a 3DEP first-return surface raster when one has
been staged. Supply `dem/u_<id>_dsm.tif` and `dem/u_<id>_dsm.json` in either cache.
Use a north-up, single-band WGS84 raster containing elevations in metres. The
JSON sidecar specifies the outer pixel bounds as
`{"bbox": [west, south, east, north], "source": "point_cloud", "nodata": -9999}`.
Use `point_cloud` for a first-return DSM rasterized from public 3DEP point clouds.
Other 3DEP surface rasters can omit `source`. Use the raster's actual nodata
sentinel, or omit the field for NaN cells. The builder pairs the DSM with the
USGS bare-earth terrain DEM. A staged `u_<id>_dtm.tif` and matching JSON override
the DTM for this subtraction. Use matching elevation units and vertical datums.
The standard 3DEP elevation export is bare earth. Point-cloud staging requires a
separately available first-return DSM or local preprocessing of the public point
clouds.

The builder samples above-ground heights inside each outline or building part
and places trees at separated canopy peaks away from mapped trees, buildings
and paved surfaces. For insufficient surface coverage and campuses outside the
U.S., the height order is OSM `height`, OSM `building:levels` at 3.2 m per storey
plus explicit roof height if present, and the style default. The zone report
lists the source and minimum height for each building or part, along with
aggregate counts.

Building parts preserve their individual heights, including elevated parts.
OSM courtyard holes remain open. Roof tags drive gabled, hipped, domed, pyramidal,
skillion and flat meshes. Walls and roofs use OSM materials and colours with
style fallbacks. Campus chunks use PNCK v2 for textured near geometry. Build the
combined texture set above and select `texture_set = campus` under `[gfx]` to
display it. Far geometry uses baked colours.

The campus builder shares Stanford's passage and arcade planning, cuts the
corresponding colliders, and runs `tools/walkability.py` with the campus OSM paths.
The zone report records blocked paths, enclosed courtyards and spawn connectivity.
It also records detected landmarks and unresolved pins. Ground detail draws
mapped paths, plaza and lawn surfaces, field markings, water and fountains.
Mapped benches, lamps, bicycle parking, bins, trees and tree rows use the
existing prop and tree models.

## PSP budgets

- `tiles.pak` and `chunks.pak` use up to 30,000,000 bytes per generated campus by default.
- The near limit is 5000 triangles per chunk by default, with an absolute cap of 6000.
- The far limit is 700 triangles per chunk, including terrain, skirts and ground paint.

The builder reserves bytes for the far view, colliders and pack overhead, then
allocates near triangles by chunk demand. Extra detail areas get priority.
Budget fitting thins trees, furniture, facade detail and paint, and can omit
small buildings in dense chunks. Their colliders are removed with them.
`data/zones/u_<id>/report.json` contains per-campus measurements.
`data/university_pack_totals.json` records the combined bytes for the entire
catalogue, with `null` for missing packs. The linked Stanford zone is counted
when its existing Stanford and Palo Alto packs are present.

## Street View references and comparison

```sh
tools/.venv/bin/python tools/build_universities_zones.py --all --stage reference
tools/.venv/bin/python tools/build_universities_zones.py --all --stage compare
```

The reference stage writes `build/university-reference/reference_todo.md` with six
viewpoints per available campus. Google Maps and Street View links identify
landmarks, the main quad where mapped, and campus walkways if more viewpoints
are needed. A browser agent can save the requested screenshots in
`screenshots/<id>/spot_01.jpg` through `spot_06.jpg` relative to the reference
directory. JPEG and PNG files are accepted.

The compare stage uses the saved viewpoint manifest and `tools/preview_zone.py`
to render eye-level views with the recorded headings. Output appears in
`compare/<id>/` with the photo on the left and the zone on the right. Missing
photos are labelled in the comparison. `--reference-dir` overrides the default
directory.

```sh
tools/.venv/bin/python -m pytest tools/tests/test_campus_fidelity.py tools/tests/test_university_zones.py tools/tests/test_walkability.py
```

## Sources and licences

- OpenStreetMap supplies both map formats. Each campus uses one Overpass XML extract for both builders. The cache lives under `tools/cache/overpass/`, and identical requests reuse the saved response even with `--force`. Requests within a run start at least 15 seconds apart, including retries. The map already displays **© OpenStreetMap contributors**. Keep that attribution and follow the Open Database License (ODbL 1.0), including applicable share-alike requirements when distributing derived data. [OpenStreetMap copyright and licence](https://www.openstreetmap.org/copyright)
- U.S. terrain tries the USGS 3DEP bare-earth DEM first. Other campuses request the public 30 m Copernicus GLO-30 tiles over HTTPS. U.S. campuses use the same fallback if 3DEP is unavailable. The downloaded rasters are cached under `tools/cache/dem/`. Missing elevation coverage falls back to flat terrain. The zone metadata records which source was used. [USGS 3DEP public-domain data](https://www.usgs.gov/3d-elevation-program) · [Copernicus DEM on AWS](https://registry.opendata.aws/copernicus-dem/)
- Copernicus GLO-30 is a surface model that includes vegetation and buildings. If distributing generated terrain that uses it, include the modified-data source notice and liability notice specified in Article 6 of the licence. [Copernicus GLO-30 licence](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)
