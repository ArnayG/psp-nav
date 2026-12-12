# University maps and detailed campus zones

Run from the repo root with the existing pipeline environment.

```sh
tools/.venv/bin/python tools/build_universities_zones.py --only mit,yale --offline
tools/.venv/bin/python tools/build_universities_zones.py --all --force
tools/.venv/bin/python tools/build_textures.py campus --include-set suburb
```

The public catalogue has 68 campuses. Stanford links to the full Stanford zone and
Palo Alto map, which use their existing builders. The university builder generates
the other 50 campus zones and their 4 km × 4 km map regions at Palo Alto's tile
zooms. The default 3D radius is 1000 m. The spawn and `home` use the nearest
walkable outdoor path, with a public local street or open ground as fallbacks.

Each successful build publishes `data/regions/u_<id>/` and `data/zones/u_<id>/`.
It updates `data/manifest.json` and links each ready pair from
`data/universities.json`. `--data-dir` can redirect all packs and indexes for a
validation run. A build resumes by skipping complete campuses whose
`build_fingerprint.json` (written next to `zone.json`) matches the current inputs:
the effective campus row (catalogue entry merged with `tools/campuses/<id>.yaml`),
the resolved style profile with its parents, the shared region settings, the pack
budget and `BUILDER_VERSION` in `tools/build_universities_zones.py` (bump it when
the builder's output changes). Editing a campus override or any profile it
inherits rebuilds that campus once on the next normal run. Packs from before
fingerprints are rebuilt once; `--adopt-unfingerprinted` stamps them as current
instead, for packs known to match the checked-in configuration. Use `--force`
after staging new inputs (downloads are not fingerprinted).

Downloads go to `build/university-cache` by default. `--cache-dir` selects a
writable cache. `--read-cache-dir` selects a secondary read-only cache and defaults
to `tools/cache`. `--offline` accepts matching legacy Overpass extracts with
less furniture coverage. It can also extend edge elevations from a matching
legacy 3DEP terrain cache. Unavailable OSM is reported per campus and the run
continues. No DEM coverage falls back to flat terrain.

**OSM source order (no live Overpass):** a cached Overpass response for the campus
query, else the campus's Geofabrik US extract clipped locally (`tools/geofabrik.py`:
state extracts in `tools/cache/geofabrik/`, reused for 30 days; a bbox on a state
line merges both states; clips cached per campus in `tools/cache/geofabrik/clips/`
with exactly the campus query's selectors). Live Overpass is off unless
`PN_LIVE_OVERPASS=1` is set, and every live request logs `!!!`. overpass-api.de
banned this machine on 2026-12-11 for our build volume; don't route around it
with another public instance. `--offline` uses an extract already on disk.

## Listing a campus

A campus stays hidden from players until the user declares it perfected. Each row of
`tools/universities.yaml` has `listed: true` or `listed: false` (a row without the key counts as false).
Only Stanford is listed today. Stanford's full zone and the private homes aren't lite university zones,
so the gate never hides them.

```sh
scripts/list-campus.sh mit on      # list MIT (flips the yaml line, regenerates data/universities.json)
scripts/list-campus.sh mit off     # hide it again
scripts/list-campus.sh             # print the listed campuses
git commit -m "List MIT" -- tools/universities.yaml data/universities.json
```

The helper only edits that one yaml line and runs `tools/build_universities.py`. By hand it's the same:
set `listed: true`, then run `tools/.venv/bin/python tools/build_universities.py`. `listed` is left out of
the build fingerprint, so listing a campus never rebuilds its packs. `tools/tests/test_universities.py`
(`test_shipped_listing`) checks that the yaml and the generated file agree.

When the app loads `data/universities.json` (`src/app.c` `hide_unlisted`), it drops a row with
`"listed": false` as if the row weren't there. The lite zone goes, found by the row's `zone` and by the
`u_<id>` name, and so does the map region, unless a kept zone such as a private home uses it. The zone's
landmark set and the school marker go too. A hidden campus gets no map pin, label or zone outline, no
travel picker row or flight, no minimap pin, no "Hold △ to TP into ..." prompt and no GPS zone
detection. Anything that names a hidden campus finds nothing and falls back the usual way: `--zone` and
`--travel` show an "unknown" toast, and campus mode starts in zone 0 (Stanford).

**Test override (agents only, off by default).** Set either of these to load the unlisted campuses:

- `config.ini` `[debug] show_unlisted_campuses = 1`;
- the environment variable `PN_SHOW_UNLISTED=1`, on desktop or through a PPSSPP `autotest.txt` line
  `env PN_SHOW_UNLISTED=1`. `PN_SHOW_UNLISTED=0` forces the gate on over the config key.

These harnesses set the override already:

- `tools/campus_sbs.py --game`: the env var, plus the key in its capture config;
- `scripts/ppsspp-autotest.sh`: the default, so pass `PN_SHOW_UNLISTED=0` to see the player's view;
- `scripts/run-emulator.sh`: only with `PN_SHOW_UNLISTED=1`, and only in the emulated config.

When you run `build/pspnav-desktop --latlon ...` or `--zone u_<id>` by hand, prefix the command with
`PN_SHOW_UNLISTED=1`. The user's launch, `scripts/play-stable.sh`, unsets the variable, so it never sets
the override.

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
near_cap_areas:
  - {centre: [42.3601, -71.0942], radius_m: 100, cap: 2800}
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
`near_cap_areas` disks lower the near cap only in the chunks they touch: a hot
spot that a full-zone sweep (`tools/bench_campus.py <id> --sweep`) finds over
24 ms is fixed there instead of lowering `near_triangles` everywhere.
The campus radius may be up to 2000 m. A larger radius can require a larger pack
budget. For an OSM building relation with parts that cover the entire outline, a
pin on the outline or relation decorates the largest part. A pin on a particular
part decorates that part. A `type: model` landmark draws its whole building, so
the builder drops that building's other parts and gives the model the full
outline. A procedural landmark can opt in to the same with `drop_parts: true`
when the parts hide its decoration.

A campus style file in `tools/style_profiles/<id>.yaml` can include a `campus`
mapping with `default_height_m`, `building_heights_m` (keyed by OSM
`building` value), `wall_material`, `roof_material`, `window_material`,
`wall_colour`, `roof_colour`, `roof_shape`, `roof_angle` and `palette`
(existing terrain and surface palette keys). Material values can be OSM
material names or texture names from the campus and suburb material manifests.
Colour values are CSS colour names or quoted RGB hex strings. Missing fields
inherit the builder defaults. `centre` may also be written as `[lat, lon]`.


### Building sources, overrides, structures and credits

`tools/campus_sources.py` runs before the building loop and patches OSM buildings with better data, best
source first. Matched buildings get OSM-style tags (`height`, `min_height`, `roof:shape`, `roof:height`,
`roof:colour`, `building:colour`, `building:material`) and a `_src` tag; the report's `building_sources`
counts each source.

```yaml
sources:                                  # best first
  - cambridge_gis                         # City of Cambridge GIS buildings: surveyed top + eave (feet)
  - {name: berkeley_sim, colours: all}    # tools/sim_import.py: berkeley_sim, princeton_sim, imperial_sim
building_overrides:                       # hand-checked facts, applied before every source
  - {osm: w/24024509, height: 21.6, roof_shape: hipped, roof_height: 4.1, wall_colour: "#8A4A36"}
  - {osm: w/29602186, wall_colour: "#9C5A44", wall_material: brick}   # no height: finish only
structures:                               # things OSM has no building for (tools/campus_structures.py)
  - {name: "Sather Gate", type: gate, at: {lat: 37.87023, lon: -122.25951}, yaw_deg: 0, parameters: {width_m: 12}}
credits:                                  # zone.json `credits`: the arrival toast and START > About / Credits
  - {name: "Berkeley Simulator", author: rikh1l, url: "https://berkeley-simulator.pages.dev", data: "heights, roofs"}
lidar_roofs: true                         # default; false skips the 3DEP roof fit
```

- Matching: by OSM id where the source keeps one (Berkeley, Princeton), else by footprint: best IoU >= 0.5,
  else the source footprint containing 85% of the OSM one (a house of a terrace drawn as one block), else the
  area-weighted footprints that tile it. The city survey uses area coverage (>= 50%), skips buildings OSM
  already gives a `height`, and is ignored where it disagrees with OSM `building:levels`. Its eave/top pair
  becomes a flat roof (rise < 1.2 m), a pitched roof (rise up to ~50 degrees of the half width, at most
  10 m), or a flat roof at eave + 0.4 x rise (capped at 6 m) for towers and penthouses over part of a roof.
- A Berkeley building whose LiDAR tiers have no OSM parts is split into those tiers, clipped to the OSM
  footprint. Pinned landmarks take a source's roof and colours but are never split, and their `height_m`
  still wins.
- `colours`: `none`, `roof` (default) or `all` (walls too, with a matching `building:material` so the
  texture fits the colour). OSM's own colour and material tags always win.
- LiDAR: `tools/fetch_lidar.py --only <ids>` reads the public 3DEP point clouds (Entwine copies on AWS),
  fetching only the octree nodes over the campus, and writes `tools/cache/dem/u_<id>_dsm.tif` / `_dtm.tif`.
  Every building no source claimed then gets a height and a fitted roof (flat, gabled along the long axis,
  or hipped; kept only when it explains the surface much better than flat at a 9-55 degree pitch).
  Where OSM has a `height`, only the fitted pitched roof is used.
- Structure types: `gate` (piers and a bronze arch), `amphitheatre` (stepped seating; `yaw_deg: uphill`
  turns it up the slope behind the stage), `hill_letter` (draped on the terrain), `fountain`, `memorial`.
- Downloads are cached in `tools/cache/sims/<sim>/` and `tools/cache/lidar/` (gitignored).

### Archetypes, NAIP roofs and Overture gap-fill (docs/research/WORLDCRAFT.md strategies 2-4)

Three per-campus flags, all off by default. `tools/worldcraft.py` runs them at the end of `campus_sources.apply()`:

```yaml
overture_fill: true     # tools/overture.py: Overture Maps buildings (S3 GeoParquet via duckdb, cached in tools/cache/overture/)
naip_roofs: true        # tools/naip.py: USGS NAIP 0.6 m imagery (public domain, cached in tools/cache/naip/), US only
building_class: true    # tools/building_class.py: per-building archetype -> style knobs
```

- Overture: a footprint that OSM buildings cover by less than 30% becomes a `building=yes` feature (`_overture`).
  Where LiDAR exists it still measures the footprint. An OSM building with no `height`/`building:levels` takes
  a matching (IoU >= 0.5) Overture height. OSM-only rows, and anything sourced from Google Open Buildings, are
  dropped.
- NAIP: each footprint, eroded 1 m, slides within a height-bounded window to its most uniform offset (relief
  displacement). Trees (NDVI > 0.2) and shadow pixels are rejected, the per-channel median is taken, then
  per-campus white balance, then lightness and saturation are compressed into the style-profile roof range, then
  a 20% pull towards the roof material's own colour. Tiles use square degree pixels, the same ArcGIS rule as
  3DEP below. The flat-versus-pitched cue is recorded but not used: it showed no separation against LiDAR roof fits.
- Archetypes:
  - The rule scorer reads OSM tags, footprint shape, the LiDAR roof shape and the NAIP roof colour family, and
    records its reasons in `_arch_why`.
  - Each archetype picks a wall material from the campus's own `wall_mix`, plus the roof form and material, the
    NAIP roof colour, a facade class (`_facade`) and trim.
  - With no evidence, a building is a `campus_hall`, which keeps the campus mix.
  - Houses wear house siding and brick.
  - Pinned landmarks, `building_overrides` and OSM material, colour and roof tags always win.
- Fetch the caches ahead of a build: `tools/.venv/bin/python tools/worldcraft.py fetch <id> ...`. Requests are
  refused for any non-public zone, and for any fetch box within about 10 km of a private region.
- Credits: Overture Maps Foundation and USGS NAIP are added to the zone credits automatically.

## Terrain and ground fit

The 3DEP `exportImage` service serves pixels that are square in degrees and centres the requested box, so a
metre-square request comes back covering about 1/cos(lat) more latitude than asked. `fetch_dem.export_bbox`
gives the served extent (GeoTIFF tags when present, otherwise the inference), and both the campus loader and
the region `Dem` read rasters at that extent. Before the fix, terrain was squeezed north-south by about 0.75.
Measured against 3DEP LiDAR bare earth, the std of the error dropped from 13.7 to 2.1 m at Cornell, 7.5 to
0.9 m at Berkeley and 2.5 to 0.3 m at Stanford. The datum offset was already about 0 m, because every source is
orthometric and heights are taken relative to `y_ref`. Building bases sit on the lowest point of the rendered
terrain mesh under the footprint, with a 0.4 m footing below it. On a slope the eaves stay at least 3/4 of the
height above the highest ground under the footprint. A hilly campus whose 16 m mesh strays more than 1.5 m (p99)
from the heightfield uses an 8 m mesh. `report.json` `ground_fit` counts the buildings whose eaves sit below the
uphill ground, and the build fails if any base is more than 0.5 m off the terrain.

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

- Campus simulator data (user decision 2026-12-07: imported and published with credit): Berkeley Simulator
  (rikh1l; OSM, USGS 3DEP, USDA NAIP), Princeton Simulator (Lester Yu; OSM ODbL, 2015 NJ LiDAR) and Imperial
  Simulator (Kailun Li; OSM, Environment Agency LiDAR). City of Cambridge GIS buildings are PDDL. 3DEP point
  clouds are public domain. Each campus yaml lists its `credits:`.

- OpenStreetMap supplies both map formats. Each campus uses one Overpass XML extract for both builders. The cache lives under `tools/cache/overpass/`, and identical requests reuse the saved response even with `--force`. Requests within a run start at least 15 seconds apart, including retries. The map already displays **© OpenStreetMap contributors**. Keep that attribution and follow the Open Database License (ODbL 1.0), including applicable share-alike requirements when distributing derived data. [OpenStreetMap copyright and licence](https://www.openstreetmap.org/copyright)
- U.S. terrain tries the USGS 3DEP bare-earth DEM first. Other campuses request the public 30 m Copernicus GLO-30 tiles over HTTPS. U.S. campuses use the same fallback if 3DEP is unavailable. The downloaded rasters are cached under `tools/cache/dem/`. Missing elevation coverage falls back to flat terrain. The zone metadata records which source was used. [USGS 3DEP public-domain data](https://www.usgs.gov/3d-elevation-program) · [Copernicus DEM on AWS](https://registry.opendata.aws/copernicus-dem/)
- Copernicus GLO-30 is a surface model that includes vegetation and buildings. If distributing generated terrain that uses it, include the modified-data source notice and liability notice specified in Article 6 of the licence. [Copernicus GLO-30 licence](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)
