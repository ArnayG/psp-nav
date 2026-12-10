# Data pipeline

The Python pipeline in `tools/` turns open data into the binary files described in `docs/FORMATS.md`.
Use the repo's virtualenv: `tools/.venv/bin/python` (Python 3.12, deps in `tools/requirements.txt`).
Downloads and intermediates go to `tools/cache/` (gitignored). Generated `tiles.pak` files are gitignored;
the small `region.json` and `data/manifest.json` files are committed.

## 2D tiles

### Commands
```sh
cd /path/to/psp-nav
tools/.venv/bin/python tools/fetch_osm.py paloalto        # OSM -> tools/cache/region_paloalto.osm (cached)
tools/.venv/bin/python tools/build_tiles.py paloalto      # -> data/regions/paloalto/{tiles.pak,region.json}
tools/.venv/bin/python tools/pack.py                      # -> data/manifest.json (re-run after zones are built)
tools/.venv/bin/python tools/preview_tiles.py paloalto    # -> tools/cache/previews/*.png
tools/.venv/bin/python -m pytest tools/tests              # format + tile tests
```
`build_tiles.py` fetches automatically if the OSM cache is missing, so step 1 is optional.
`fetch_osm.py --force` re-downloads. `--all` processes every region in `regions.yaml`.
A Palo Alto build takes about 10 s once the OSM is cached.

Custom preview: `preview_tiles.py paloalto --zoom 16 --bbox MINLON MINLAT MAXLON MAXLAT --px 512 --name foo`.

### Adding a region
Add an entry under `regions:` in `tools/regions.yaml`:
```yaml
  bayarea:
    name: Bay Area
    bbox: [-122.60, 37.20, -121.70, 38.00]   # minLon, minLat, maxLon, maxLat
    data_zooms: [12, 14, 16]
    min_view_zoom: 11
    max_view_zoom: 19
    source: pbf
    pbf_url: https://download.geofabrik.de/north-america/us/california/norcal-latest.osm.pbf
```
then run `build_tiles.py bayarea` and `pack.py`, and copy `data/` to the Memory Stick.

- `source: overpass` is for small areas (a city or two). It sends a single Overpass query and caches the
  `.osm` XML. Bigger boxes overload the public servers. Don't use Overpass for bulk downloads.
- `source: pbf` downloads the Geofabrik extract once to `tools/cache/` (NorCal is about 600 MB), then
  clips it to the bbox with pyosmium. The clip keeps whole ways that cross the bbox, and complete
  multipolygon relations, so areas still assemble. The clip makes four passes over the file, so expect
  minutes for NorCal. The tile build is about linear in feature count. A Bay Area-sized region should
  produce a pak in the low hundreds of MB at z16, so check the size report it prints. For very large
  areas, consider `data_zooms: [12, 14]` for the outskirts as a separate region.

### Shared OSM API (`tools/osm_common.py`)
The 3D zone pipeline can use this too. Full docs are in the module docstring.
```python
from osm_common import load_osm, fetch_bbox, fetch_region, load_config, lonlat_to_tile, tile_bounds
osm = load_osm((minLon, minLat, maxLon, maxLat))  # fetches via Overpass (cached), parses
osm = load_osm(path, bbox=bbox)                   # or parse an existing .osm / .osm.pbf
osm.nodes   # [Feature] tagged nodes: Feature(osm_type, osm_id, tags: dict, geom: shapely Point)
osm.lines   # [Feature] every tagged way as a LineString
osm.areas   # [Feature] (Multi)Polygons assembled from closed ways + multipolygon relations
osm.coastline_water(bbox)   # sea/bay polygon rebuilt from natural=coastline
```
Geometries are WGS84 lon/lat. `load_osm(..., bbox=)` drops features outside the bbox but doesn't clip them.

### Design choices
- **Tile layout.** Each data zoom (12, 14, 16) is a full tile grid over the bbox. Empty tiles are still
  written (20 bytes each), so the app can tell "covered, nothing here" from "outside coverage".
  Geometry is clipped to the region bbox, so the map edge is clean.
- **Generalisation.** Douglas–Peucker runs once per zoom on global coordinates, before tile clipping, so
  neighbouring tiles agree. The tolerance is about 1 screen pixel at the deepest view zoom that uses that
  data zoom (with overzoom): z12 and z14 use 8 units (1 px at z13/z15), and z16 uses 2 units (1 px at z19).
  A flat "1 px at 256 px/tile" would look jagged when z16 is overzoomed 8x. Min areas are in screen px²
  at the data zoom:

  | zoom | roads | other |
  |---|---|---|
  | z12 | motorway–tertiary, ramps, mainline rail | named rivers/streams; water ≥ 12 px²; landuse ≥ 40 px² (parks, wood, campus, residential...); no buildings; city/town labels |
  | z14 | adds residential/unclassified | all streams/rivers; buildings ≥ 8 px² (~450 m²); suburb labels |
  | z16 | everything (service, footways, paths, cycleways, sidings) | all buildings; named-building labels |
- **Paths inside buildings.** Minor paths (footway/pedestrian/steps, path/track, cycleway) have building
  interiors (footprints inset 0.5 m) cut out before tiling, so arcades and covered passages mapped as plain
  footways don't paint over building fills. Before this, about 1.9 km of arcade footways drew red strokes
  across the Main Quad at z16 and it read as an unfilled outline.
- **Clipping.** Lines are clipped to the tile plus 64 units. Polygons are clipped to the tile plus 4
  units, which hides rounding cracks. Polygons go through `make_valid` after clipping and are triangulated
  with earcut, holes included. Triangles that collapse when snapped to integers are dropped.
- **Compactness.**
  - Features of the same layer and class are merged into one feature per tile. All buildings in a tile
    are one feature, triangle parts are capped at 65535 points, and each class is one draw batch on the PSP.
  - Road and waterway segments sharing a (class, name) are line-merged.
  - Feature order within a layer is the draw order:
    - landuse: residential/commercial/industrial, farmland, campus, cemetery, golf, wood, grass, park,
      pitch, parking
    - roads: path, footway, cycleway, service, residential, ramps, tertiary to motorway, then rail
- **Classes.** These follow the tables in FORMATS.md. Wetland/scrub/heath map to grass(2). Salt ponds,
  reservoirs, basins and swimming pools map to water. The bay comes from `natural=coastline` (water is on
  the right of the way direction). Underground and multi-storey parking is skipped (the building covers it).
- **Labels.** These are place-layer points. City/town/village (cls 1/2) and suburb/neighbourhood (cls 3)
  come from place nodes. Named buildings (cls 4, z16 only) sit at the polygon's representative point.
  Each label goes only in the tile that contains it, so labels never duplicate. Names are UTF-8, cut to
  255 bytes on a character boundary.
- **Palo Alto output** (current OSM, Dec 2026):
  - z12: 4 tiles, 69 KiB
  - z14: 36 tiles, 752 KiB
  - z16: 420 tiles, 6.0 MiB (max 37 KiB/tile)
  - total pak: 7.1 MB. Buildings are about 70% of z16.

### OSM attribution and licence
Map data © OpenStreetMap contributors, available under the Open Database License (ODbL 1.0):
<https://www.openstreetmap.org/copyright>. The app must show "© OpenStreetMap contributors" (it's in
`region.json` `attribution`). The generated `tiles.pak` is a Produced Work / Derivative Database. If you
distribute the data files publicly, ODbL share-alike applies: offer the derived database (or the means
to rebuild it, i.e. this pipeline) under ODbL. Overpass usage follows the public instances' fair-use
policies: one query per region, cached, a generic `psp-nav-pipeline/0.1` User-Agent, and exponential
backoff with fallback instances when a server is busy.

## 3D zones

A zone is a walkable low-poly 3D area (Stanford first) baked into `data/zones/<zone>/`:
`zone.json` (committed), `chunks.pak` and `height.bin` (generated, gitignored). See `docs/FORMATS.md`
for the binary layouts and the zone coordinate convention.

### Commands
```sh
tools/.venv/bin/python tools/fetch_dem.py --zone stanford      # USGS 3DEP DEM -> tools/cache/dem_stanford.tif (once)
tools/.venv/bin/python tools/build_zone.py --zone stanford     # OSM (Overpass, cached) + DEM -> data/zones/stanford/
tools/.venv/bin/python tools/preview_zone.py --zone stanford   # renders + OBJ -> tools/cache/previews/
tools/.venv/bin/python -m pytest tools/tests/test_zone.py      # unit tests + checks on the real output
tools/.venv/bin/python -m pytest tools/tests/test_homes.py     # LOD caps on every zone, home zones, 2D coverage
```
`build_zone.py` fetches OSM itself on first run (`tools/zone_osm.py`: one Overpass query for the zone
bbox, cached as `tools/cache/osm_zone_<zone>.json`, plus a second small query for tagged street-furniture
nodes, cached as `osm_zone_<zone>_nodes.json`; delete them to refresh). A full Stanford build takes
about 60 s once the caches exist. It prints a triangle histogram and writes a fuller report to
`tools/cache/zone_<zone>_report.json` (landmark placement, height sources, counts).

Previews: `<zone>_top.png` / `_top_core.png` (top-down from vertex colours, with landmark markers),
`_oblique_*.png` (painter's-algorithm perspective renders: aerial, Quad, Hoover, stadium, Eng Quad,
foothills), `_eye_*.png` (1.7 m eye-level z-buffer renders with the app's fog and far plane: Inner Quad,
Quad front, White Plaza, Palm Drive, Engineering Quad, Green Library, stadium, Cantor/Rodin),
`_height.png`, and `_core.obj` (vertex-coloured OBJ of the core campus; open it in Preview or Quick
Look). `--out DIR` writes elsewhere (e.g. before/after sets) and `--only-views` skips the slow parts.

### Experimental LiDAR zones

Set these keys on a zone in the regular zone configuration or in the personal overlay.

```yaml
zones:
  <zone_id>:
    name: "<display name>"
    origin: [<latitude>, <longitude>]
    bbox: [<west>, <south>, <east>, <north>]
    polygon: [[<latitude>, <longitude>], ...]
    chunk_size: 128
    style: <style_name>
    category: <university_or_home>
    travel_only: true
    listed: false
    buildings_source: lidarmethod
    trees_source: lidar_crowns
    pak_cap_mb: <size_in_MB>
```

- Fetch the bare-earth DEM with `tools/fetch_dem.py --zone <zone_id> --res 1`. Use the configured bbox
  plus an edge margin for the DSM and DTM from `tools/fetch_lidar.py`. The crown reader takes the
  raster pair from `tools/cache/dem/<zone_id>_{dsm,dtm}.tif` and its JSON sidecars.
- Generate the building cache under `tools/cache/lidarmethod/<zone_id>/`, then run
  `tools/build_zone.py --zone <zone_id>`. Each unusable or absent building entry uses the regular
  footprint extrusion. The near pieces keep the source UVs across chunk boundaries, at four metres
  per repeat, with material IDs 59 wall, 60 roof, 61 trim and 62 plinth. Assign those slots in the
  zone's texture set when tiles are ready. The stock set shows the existing baked vertex colours in
  those slots. The far meshes are plain and use coarsened geometry.
- Tree crowns come from a smoothed DSM minus DTM and respect the zone's `tree_free` rings. Without
  a DSM, the normal tree sources apply. Cache a NAIP mosaic and sidecar with `tools/naip.py` under
  `tools/cache/naip/<zone_id>.*` for spectral cues and surface tinting.
- `pak_cap_mb` is a chunk pack ceiling in decimal MB. Larger zones can set it as high as 300.
  `tri_cap` and `far_cap` control the chunk geometry budgets. Bench a finished pack with
  `tools/bench_campus.py <zone_id>`, using `--data <zones_root>` for scratch builds.
- `travel_only` enables explicit picker and flight arrivals and excludes the zone from automatic
  location entry. Public-data zones with `listed: false` use their zone ID in the personal
  `private/preview_campuses.txt` list and `[campuses] preview`. Public PSP packages omit those entries. Personal overlay homes
  are loaded through the private manifest and use the name and category from their zone configuration.

### What gets built
| layer (submesh kind) | source | notes |
|---|---|---|
| heightfield `height.bin` | 3DEP DEM, 4 m cells | covers the whole chunk grid (a superset of the bbox); decimetres relative to `y_ref_m` (DEM height at `origin`) |
| terrain (1) | heightfield every 8 m | 16x16 cells per 128 m chunk; edge vertices shared exactly with neighbours (no cracks); colour from OSM landcover, dry golden grass with elevation, smooth baked lighting |
| ground paint (3) | OSM highways (buffered by class width), plazas, parking, pitches, tracks, the Oval lawn and red "S" bed, dry golden Lake Lagunita, curbs | unioned per class, higher class wins overlaps (cut out, never overlapped), clipped to the chunk and split along the terrain triangles so every piece lies on its terrain plane, raised 0.15 m; per-vertex value-noise tint (mottled lawns, worn asphalt, paving) |
| ground decals (3) | double-yellow centre lines on two-way major campus roads (Campus Drive, Palm Drive, Serra, Galvez, ...), white lane dashes on one-way multi-lane roads, zebra stripes on `footway=crossing` ways (clipped to the road), parking stall lines in surface lots (17 m stall/aisle/stall modules on the lot's long axis) | draped 6 cm above the paint instead of cut into it (cutting thin lines would shatter lots/roads into slivers); dropped first when a chunk is over budget |
| water (5) | OSM water, fountains, outdoor pools | same draping as paint |
| buildings (2) | OSM footprints (multipolygons and holes) | `simplify(0.5)` (0.9 for houses); facade detail tessellated into the wall plane (see below); hip roof with a 0.55 m eave overhang and fascia for campus buildings and houses, flat (with a rooftop plant box on big campus roofs) otherwise; whole building in its centroid's chunk |
| colliders | building and landmark footprints | hole-free rings (holes are cut open so courtyards stay walkable); solid = union of rings; duplicated into every chunk the ring overlaps; each carries `top_dm` (below); passages and arcades cut out ("Walkability" below), arcade piers as 1.1 m posts; `building=roof` / `carport` are open canopies (slab on posts, no collider) |
| trees (4) | OSM `natural=tree`, `tree_row` (every 8 m), woods (jittered 15 m grid), oak savanna clumps on the foothills, sparse campus groves | broadleaf 14 tris, conifer 16, palm 16 (`leaf_type=palm` / *Phoenix*), oak 16 (dark, broad; *Quercus*, foothill woods, savanna); gaps on Palm Drive filled with palms; trees inside buildings dropped; procedural trees avoid paths, roads, buildings (2.5 m), the Oval and the Inner Quad |
| props (7) | OSM nodes: `highway=street_lamp`, `amenity=bench`, `leisure=picnic_table`, `amenity=bicycle_parking` (nodes and areas), `amenity=waste_basket`/`recycling`, `amenity=fountain`, `amenity=drinking_water`, `man_made=flagpole`, `tourism=artwork`; procedural lamps (26 m, alternating sides), benches facing the path (+ bins), box hedges along campus footways; foundation bushes around buildings | `tools/models/props.py` (lamp 12 tris, bench 10, picnic table 12, rack 4, bike 10, bin 10, bush 8, hedge 10); racks get rows of parked bikes in 8 frame colours at ~75% occupancy; procedural density follows `zone_detail.walk_density` (1.0 at the hotspots: Main Quad, Memorial Court, White Plaza, the Oval and Palm Drive, Eng Quad, Meyer/Green, Tresidder, the stadium, Cantor/Rodin, Hoover; 0.45 elsewhere on campus; 0.12 off campus); indoor nodes (inside a footprint) skipped |
| landmarks (6) | `tools/models/` | per-triangle chunk assignment by centroid |

Facades (`zone_buildings.detailed_building`, styles in `zone_detail.py`): every wall edge is split into
horizontal bands (darker plinth to 0.75 m, a window row per floor, a contrasting cornice band under the
eave) and the window rows into window/pier columns, all in the wall's own plane, so nothing z-fights on
the PSP's 16-bit depth buffer (ZNEAR 0.5). Detail levels: 2 = individual windows (campus and the walk
hotspots), 1 = continuous window ribbons (ordinary off-campus buildings; houses get one ground-floor
ribbon on walls of 4 m or more), 0 = plinth and cornice only (garages, sheds, tiny footprints). Edges
under 2.2 m (fussy footprint jogs) are always plinth + plain wall. Walls, roofs and trim get a small
per-building colour jitter. Roofs: five red-tile variants and a few copper-green ones (about 3.5%) on
campus, flat grey on tall/deep modern campus buildings or `roof:shape=flat`, terracotta or grey asphalt
on houses. Small untagged `building=yes` footprints off campus (< 350 m²) are treated as houses.

Collider `top_dm` (the roof height for landing and grapple anchors, decimetres relative to `y_ref_m`):
- flat roofs: the roof slab (the eave);
- hip roofs: the plan-area-weighted mean height of the roof surface inside the footprint (a "walkable
  average", within about 1.2 m of the real surface anywhere on these low roofs);
- landmarks: Hoover Tower's 17 m shaft ring is at the shaft cornice ledge (59 m above the tower base),
  its base wings are a separate ring at their roof average; Memorial Church is midway between nave eave
  and ridge (17.5 m); the new landmark models report their own (same convention; stadium = rim walkway,
  fountains = rim, Rodin figures = plinth/slab top);
- a real roof that rounds to 0 dm is stored as +-1 dm so 0 keeps meaning "unknown".
Tests check that at least 95% of colliders have a nonzero `top_dm` and that `top_dm` is within 0.5 m of
the mesh's up-facing roof triangles inside the ring (currently 100% set, 99.5% within 0.5 m).

Building heights: OSM `height`, else `building:levels` x 3.5 m + `roof:levels` x 2 m + 1 m, else a
per-type default (`zone_style.DEFAULT_H`: house 7.5 m, university 13 m, hospital 22 m, `yes` 9 m...).
For the default Stanford extrusion about 3.7% of buildings have a tagged height or levels. The
experimental LiDAR method can supply separate measured wall and roof meshes from 3DEP point clouds.

Landmarks (original procedural models, `tools/models/`; nothing is taken from other projects):
- `hoover.py`: Hoover Tower, 87 m: shaft with window channels and a cornice ledge at 64.5 m, an open
  belfry (dark core behind corner piers and slim piers, three arched bays a side) from 64.5 to 75 m, so the
  carillon / observation level sits high under the crown as on the real tower, corner pinnacles, drum,
  red-orange dome and finial. Placed at the OSM tower footprint centre, aligned
  to its rotated bounding box, with the footprint itself extruded as a 12 m tiled base. Replaces OSM way
  232805688. Collider: shaft ring at the cornice ledge plus the base wings.
- `memchu.py`: Memorial Church: gabled facade with side turrets, a mosaic of coloured triangles over the
  whole wall between the porch and the gable, a 5 m deep porch of three round arches with the portals
  recessed at its back, nave, transept, octagonal crossing drum, apse. Fitted to the OSM church outline
  (long axis = nave, facade towards the Inner Quad). Buildings overlapping it are removed or cut. OSM's
  outline includes the porch and the Inner Quad arcade walk runs through it, so the collider is the
  outline minus a 4.7 m strip across the front, plus the porch piers.
- `quad.py`: Main Quad arcades (`arcade_runs`): piers on the footprint edge, arch spandrels, a red tile
  lean-to roof back to the set-back wall and a dark underside, wherever `plan_openings` finds an arcade
  (OSM maps the Quad's arcades inside its building outline; the Inner Quad gets a virtual arcade walk
  3.5 m inside its ring because OSM maps only part of it). Pier colliders are 1.1 m posts (dropped within
  1.6 m of a wall, where they would only snag a bike). The Main Quad building is a landmark (split across
  chunks by triangle, never downgraded by the budget): 10.5 m eave, hip roof, windows on the court walls
  and the front, ribbons on the back and sides, plain light wells; its ranges are the OSM outline minus
  the arcade strips, with the 30 mapped crossings cut as passages (the north, west and east arches of the
  Inner Quad among them; the Memorial Church side has none). About 8.4k building + 6.9k arcade
  triangles. `planter_rim`: low sandstone rims (0.45 m, a collider you can hop onto) around the Inner
  Quad's eight OSM planting circles; trees still grow in them.
- `cantor.py`: also the Rodin garden figures at their OSM `tourism=artwork` positions (the Gates of Hell
  node orients the slab), and `build_burghers` for The Burghers of Calais at their OSM node in Memorial
  Court (the generic artwork prop there is skipped).
- `clocktower.py`: the Clock Tower by White Plaza at the OSM `amenity=clock` + `support=tower` node
  (`zone_osm` fetches `amenity=clock` nodes with the street furniture): four open piers, bell stage,
  clock faces, pyramid cap, 19 m.
- `zone_landmarks.py` with `facade.py`, `stadium.py`, `cantor.py`, `fountain.py` (each placed from its
  OSM footprint/position and replacing that footprint's plain extrusion):
  Green Library (Bing Wing with arched windows and a west arcade, East Wing), the Engineering Quad
  buildings (Gates, Huang, Packard, Spilker, Allen, Hewlett, Shriram: window grids, ground-floor arcades
  facing the quad), Tresidder Union (flat-roofed, window bands, terrace canopy towards White Plaza),
  Stanford Stadium (stepped red/grey bowl, rim walkway, press box, light towers, yard lines), Cantor Arts
  Center (arched bays, portico), the Rodin Sculpture Garden (Gates of Hell slab and bronze figures on
  plinths, all at their OSM artwork positions), the Burghers of Calais in Memorial Court, the Clock Tower, The Claw in White Plaza and Tanner Fountain (their water paint is suppressed;
  the models have their own water). Every one is under 3k triangles. Other mapped fountains get a
  generic basin.
- `oval.py`: the Oval lawn and red "S" bed (OSM, with procedural fallbacks) and Palm Drive palm fill.
- `trees.py`, `prims.py`: instanced tree templates and box/frustum/dome/gable helpers.
Each builder returns a `zone_common.Mesh` in local metres (front = local -z); `build_zone.py` places it
by real lat/lon and orientation with `Mesh.transformed(yaw, ...)` and bakes lighting afterwards.

### Walkability (passages, arcades, `tools/walkability.py`)
OSM maps covered passages and arcades as paths through building outlines, so a plain extrusion walls them
off (the Main Quad used to enclose the spawn). `zone_buildings.plan_openings(poly, PathIndex)` runs on
every OSM building, the Main Quad and (passages <= 12 m only, collider-only) the other landmark colliders:
- walkable paths (`walk_path`): footway, cycleway, path, pedestrian, steps, bridleway, living_street,
  track, plus service roads tagged `tunnel=building_passage` / `covered=yes`; not `indoor`, `area=yes`,
  other layers or upper levels (unless `tunnel=building_passage`);
- arcade: a path running at least 14 m inside the outline, 0.8-6.5 m from its edge for 70% of its
  length. The strip between path and edge (depth = distance + 1.2 m, 3.5-5.5 m) leaves the solid; wings
  thinner than the strip + 2.5 m become open loggias; nothing happens if the strips would remove 65% of
  the building. The arcade model (`quad.arcade_runs`, scaled down for low buildings) stands on the edge;
- passage: a path crossing what is left from one side to the other (both ends of the crossing on the
  outline, not a path ending inside, which is an entrance), up to 60 m (90 m if tagged). A 4.5 m cut
  (the path buffered, extended 1.5 m past both faces) goes through the collider; the mesh keeps the
  walls above a soffit at 4.2 m (windows kept), adds arch haunches and plain passage walls, and keeps
  the roof whole. Buildings too low to bridge get the cut open to the sky.
Stanford: 51 passages and 34 arcade runs on ordinary buildings, 30 passages and 62 arcade runs on the
Main Quad, 1 landmark corner cut (Cantor).

`tools/walkability.py --zone stanford [--png out.png] [--json out.json]` checks the built zone: it
rasterises every blocking collider (top more than a step above the ground; terrain never blocks, the
physics has no slope limit) at 1 m, flood-fills from `default_spawn`, and reports unreachable pockets
of 50 m² or more (split into pockets an OSM path runs into, which are bugs, and enclosed courtyards no
path reaches) and every OSM path that crosses a collider of 4 m² or more without a passage. It takes
about 2 s. `tools/tests/test_walkability.py` asserts the spawn reaches the zone edge, no path pockets
and no blocked paths. Current Stanford report: 0 blocked paths, 0 path pockets, 31 enclosed pockets
(no mapped path in): the stadium field (8,755 m², no OSM path through its tunnels), and courtyards and
light wells of 50-1,700 m² (largest near (479, 37), the Engineering/medical blocks around (-450, -800),
(-400, -1600) and (-400, -600)).

### Budgets
- At most 3000 triangles per chunk on average, hard cap 6000. Over the cap, `build_zone.py`
  (`enforce_budget`) thins that chunk in this order: half the procedural props, procedural trees, ground
  decals, facade windows to ribbons (largest buildings first), the remaining procedural props, ribbons to
  plain walls, mapped trees, OSM furniture. The build fails if it still doesn't fit. Terrain, area paint
  and landmarks are never thinned.
- Landmarks at most 6000 triangles each, except the Main Quad, which is split across chunks by
  triangle (Hoover ~400 + base, MemChu ~250, Main Quad ~8.4k + arcades ~6.9k, new models 130-2900 each).
- Current Stanford build: 812 chunks, about 2.2 M triangles (average about 2700, max 5994, about 148
  chunks over 4000), `chunks.pak` about 121 MB with the lod2 layer (105 MB before LOD), `height.bin` 1.7 MB. Per chunk on average: terrain 512,
  buildings ~990, ground ~530, trees ~350, props ~285, landmarks ~33.

### Look and lighting
Lighting is baked into vertex colours: sun from the south-west (azimuth 225 deg, elevation 50 deg),
`shade = 0.60 ambient + 0.45 * max(n.sun, 0) + 0.05 * up`. Faces are wound counter-clockwise seen from
outside. Palette (`tools/zone_style.py`):

| use | colour |
|---|---|
| campus walls (sandstone / stucco) | `#D9C3A0` / `#E4D6BC` |
| clay tile roofs | `#B5523B` |
| other walls / roofs | neutral greys and creams / greys |
| lawn / park / woods | `#6E9E45` / `#76A24C` / `#557A3A` |
| default ground / dry hills | `#A3A46C` / `#C4A75E` (value-noise mottled) |
| roads / minor roads / parking | `#5B5D61` / `#6B6D70` / `#727477` |
| footways / granite paths / plazas / bike paths | `#D9CFBC` / `#CBB990` / `#D9C9A6` / `#76787B` (3 m asphalt, white 1.5 m dashes every 7.5 m within 800 m of the origin) |
| water / pools / dry Lake Lagunita | `#4C86B8` / `#4FA6D0` / `#C8AC5C` (golden grass) |
| windows / sandstone trim / white trim | `#434A53` or `#4A4440` / `#ECE0C6` / `#EEEAE2` |
| tile roof variants / copper / flat roofs | `#B5523B` `#A9493A` `#BE5F42` `#9F4532` `#B25A3E` / `#5E9A84` / `#9C9890`... |
| oaks / curbs / centre line / crosswalks & stalls | `#3F5A2C` / `#C9C4B8` / `#E2B93B` / `#ECEAE2` |
| sky / fog (`zone.json`) | `[140,196,242]` / `[206,224,240]`, fog 120-220 m (Stanford: `[122,172,228]` / `[200,213,226]`, a deeper blue over grey summer haze) |

### Baked lighting (`tools/zone_bake.py`, opt-in per zone)
`baked_lighting: true` (or a mapping of `zone_bake.DEFAULTS` knobs) in a regions.yaml zone or a campus yaml
adds ambient occlusion and sun shadows to the vertex colours. It runs last, on the finished chunk submeshes
just before encoding, so it lights every source the same way: extruded OSM buildings, hand landmark models,
Open Campus Map meshes, trees, props and draped ground. The GE draws it for free.
- Occluder heightmaps at 0.5 m: `H` (buildings, landmarks, props), `R` (their non-vertical faces), `T` (tree
  canopies). Sun shadow maps `S`/`ST` sweep them along the bake sun.
- Per vertex: a shadow test offset along the normal (1.5 m for walls, past eaves and cornices, which a
  heightmap sees as solid columns), and an 8-direction horizon scan of `H` for sky visibility (wall bases,
  courtyards, narrow lanes). Then a cover test for arcades and porches, an eave band, canopy shade and wall
  contact darkening. The colour is scaled by new/old light under `shade()`'s model, and shadowed light leans
  slightly blue. Water, lit windows and emissive overlays are untouched. Ground vertices hidden inside
  footprints don't smear their darkness outward.
- Walls take no cast sun shadow (`wall_sun: 0`), only AO, eave cover and contact. Long facades are a few
  coarse quads or zigzag strips, and a per-vertex shadow edge across them lerps into sawtooth patches.
- `dedupe_walls`: coincident back-to-back wall faces (party walls, building parts on their outline, dataset
  shells) z-fight with culling off. Where opposite faces cover a face, the copy facing into the building mass
  is dropped (or, failing that, the one turned from the sun). Stanford: 1,655 faces, -0.3 to -0.5 ms GE.
- `ground_cut`: near ground (paint first, then terrain not under paint) is split along the building shadow
  outlines, then the tree shadow outlines. Biggest triangles go first, within `min(ground_cut_max, the chunk's
  spare near budget after night overlays)`, so the cut never costs a lit window or pushes a chunk past its cap.
  Outline vertices sample the sun just inside their own piece, which makes the edge a step rather than an
  8 m lerp.
- Stanford: `{ground_cut_max: 150}`. That is about +110k triangles over 812 chunks, and +0.7 ms GE at the worst
  bench view. The bake takes about 45 s of the build. Tests: `tools/tests/test_zone_bake.py`.

### Adding another zone (another campus)
1. Add an entry under `zones:` in `tools/regions.yaml`: `name`, `origin` (lat, lon; the 3D origin and
   height reference), `polygon` (where TP is offered), `bbox` (the area built; keep it a few km across:
   Overpass and chunk counts grow with area), `chunk_size: 128`, `terrain_cell_m: 4`, `default_spawn`.
2. Run `fetch_dem.py --zone <id>` and `build_zone.py --zone <id>`, then `preview_zone.py --zone <id>`
   and look at the renders. 3DEP covers the US; elsewhere `fetch_dem.py` needs another DEM source.
3. The Stanford landmarks are looked up by OSM id or name, so they simply don't appear in other zones.
   For new landmarks write a builder in `tools/models/` and place it in `build_zone.py` the same way.
   Campus styling uses `amenity=university|college` areas; adjust `zone_style.py` for another look.
4. Add the zone id to `data/manifest.json` (2D pipeline's `pack.py`).
5. The spawn is checked against the colliders. If it is inside a building the build falls back to the
   Quad courtyard / origin and prints a note. Stanford spawns at the Inner Quad centre `[-5.5, -9.5]`
   facing Memorial Church (yaw 196).

### Zone styles (`zone_style.STYLES`)
`style:` in a zone's `regions.yaml` entry picks the palette, sky/fog, tree mix, wall/roof sets and the
house builder: `stanford` (default; the campus layer, landmarks, Oval, Palm Drive, oak savanna),
`midwest_suburb` (brick and siding houses with shingle roofs, maples/spruce, roundabout islands,
cornfield edges) and `florida_suburb` (stucco houses with tile or shingle roofs, pools and screened
lanais, live oaks with moss, slash pines, sabal palms, retention ponds with fountains, swamp woods).
The suburb layer is `tools/zone_suburb.py` (`plan()`); it adds, deterministically (seeded by OSM ids
and positions):
- houses: every OSM house footprint (rectangle fit facing the nearest street, otherwise the polygon),
  plus procedural lots from address points, along both sides of residential streets where nothing is
  mapped (corner and frontage checks) and radially around turning circles. Houses are baked models from
  `tools/models/house.py`. Rectangular lots use `house()`. Mapped non-rectangular footprints use
  `footprint_house()`, which builds walls on the real footprint and a cross-gable or hip roof from up to
  3 rectangles fitted to it (wings meet the main roof in valleys). `poly_layout()` picks the front door
  and a garage door on a front-facing 5–10 m edge. Every house has windows with white header trim and
  1 or 2 storeys. On midwest houses, a brick lower storey has siding above or siding gables. Some get
  porches. Florida houses get stucco and barrel-tile stripes. Near budgets come from `house.budget()`:
  at most 90 near triangles (Florida 80, procedural lots 56–64, the home 150), and 12 far;
- midwest houses come from a **style profile** (docs/NEIGHBORHOODS.md; default
  `tools/style_profiles/midwest_2000s_traditional.yaml`, neighbourhood areas via `style_profiles:`):
  house type mix, brick/siding/roof/shutter palettes, full brick fronts (brick street gables with a
  louvre vent) or brick under siding, taller storeys (2-storey eave 6.7 m), steep main roofs and 1–3
  street gables (42–49°; garage-forward wings turn their gable to the street), a 2-storey entry window
  behind a gabled portico, shutters on the street windows, front- or side-load garages (a side-load
  garage puts its door on the side wall and the driveway beside the house), black post mailboxes and
  young maples in the tree lawn, and on established lots (`lot.mature_trees_per_lot`, default 1–2 on 85%
  of lots) mature yard trees: multi-lobed `shade_maple`/`shade_oak` (45 tris, 11–16 m, per-variant colour
  tints), `tall_spruce` (18) and `arborvitae` columns (15), in front and back yards; beyond
  `detail_radius_m` the shade trees use the 19-triangle `shade_lean`. Profile budgets: 140 near (2-storey) / 96 (1-storey) on mapped lots,
  70 / 64 on procedural lots, capped at 56 on procedural lots more than 2.4 km from the zone origin;
- per lot: driveway, mailbox, car (about 40%), bins, basketball hoop, street and front-yard trees,
  foundation bushes, back-yard trees; Florida lots add pools, decks and screened lanais;
- streets: lane and centre lines on collector roads, sidewalks (not where OSM maps a footway within
  4 m), curbs along major roads, streetlights (when OSM maps fewer than 50 lamps) and hydrants, stop
  signs where residential streets meet bigger roads (green street-name blades on the corner or stop
  post), parked cars in lots;
- areas: roundabout islands (apron, mulch, trees), golf fairways/greens/bunkers, pond fountains,
  church steeples, water towers, schools and strip centres styled from OSM tags; ponds get a dark
  1.8 m edge ring (`water_edge`) and a greener bank tint on the terrain within 7 m.
- trees: suburb zones map OSM/wood kinds to regional species (`midwest_oak`/spruce/maple in the
  midwest; `live_oak` with moss, tall `slash_pine` and sabal palms in Florida). These have rounded
  multi-ring crowns.
Props come from `tools/models/suburb_props.py` and `suburb_extra.py`, trees from `trees.py`.

### Level of detail
Every chunk's submeshes carry the FORMATS.md `lod` flag: 0 = always drawn, 1 = near (within the app's
near distance), 2 = far. The pipeline writes:
- lod1: the full terrain (8 or 16 m grid), all ground paint and decals, water, buildings with facades,
  trees, props, and landmarks over 400 triangles (smaller landmarks are lod0);
- lod2: a coarse terrain on a 32 m grid draped with the major paint only (roads, water, big lawns),
  dropped 0.25 m with 2 m skirts on the chunk edges so far seams never crack; simplified building
  extrusions (no facades, 1.5/3/6 m simplification, then boxes), landmark stand-ins (their collider
  footprints extruded to `top_dm`), tree blobs merged on an adaptive grid (36/48/64/128 m cells; each a
  grounded, rounded 13-triangle mass, darker underneath, at most 8 m past its trunks), and the far
  versions of hero
  props. `zone_far.fit_far` keeps the stand-ins of a chunk at most 700 triangles (houses 12 each; the
  home is never dropped).
The near content of Stanford is unchanged by LOD: `tools/compare_near.py` compares lod 0+1 triangles per
chunk and kind with a reference pak (812/812 chunks identical).

### Budgets (all zones)
| zone | near (lod 0+1) cap | average target | far stand-ins cap |
|---|---|---|---|
| stanford | 6000 (kept for identity) | 3000 | 700 |
| suburban home zones (private) | 5000 (`tri_cap`) | 3000 | 700 |
Current builds (near = lod 0+1 per chunk, far = lod2 stand-ins, far ground = lod2 terrain + paint):

| zone | chunks | near avg / max | far avg / max | far ground avg / max | `chunks.pak` |
|---|---|---|---|---|---|
| stanford | 812 | 2726 / 5982 | 196 / 678 | 136 / 453 | 120.5 MB |
| home zone A (private) | 2704 | 944 / 3973 | 118 / 489 | 101 / 306 | 152 MB |
| home zone B (private) | 2704 | 958 / 3905 | 175 / 473 | 93 / 636 | 160 MB |

Keep each `chunks.pak` at or below about 160 MB (home zone B is at that limit).
Home zone A sets `detail_radius_m: 2000` for its mature yard trees (157.8 MB with them; 10.4 MB
over the limit without the lean far trees and thinner far lots).
On the suburbs, house near budgets (`house.budget`) and the coarsest tree-blob cells are the levers. The biggest levers
are `terrain_mesh_m` (16 m on flat suburbs), wood spacing, far variants for repeated props, and fewer
per-lot extras.

### Hero props
`hero_props: [{model: mercedes_190d, at: home_driveway, plates: {rear: TEXT, front: TEXT}}]` places
`tools/models/<model>.py` (`build_near(x, y, z, yaw, **params)` as lod1, `build_far(...)` as lod2) on the
home driveway, nose towards the garage, rear at least 0.3 m short of the sidewalk on short driveways.
Extra keys of the entry (here the licence-plate text) are passed to `build_near`; personal values like
plate text belong in `private/regions.yaml`, and the model's defaults stay generic. The procedural car on
that driveway is skipped. A missing module only prints a warning.

### Hero house
`hero_house: hero/<zone>.yaml` (a path under `private/`, or an inline mapping) replaces the zone's home
with a detailed model from `tools/models/hero_house.py`, built from a spec of rectangular blocks (main
block, wings, bumps), each with its storeys, wall material (siding, brick, stucco or banded ledgestone,
optional brick lower storey) and roof (hip, side gable, street-facing gable). The spec places openings
per wall: windows (meeting rails, header trim, shutters, multi-unit windows), a front door (glass lite,
transom or arched top, sidelights) and panelled or carriage-style garage doors. It can add cross gables
with vents, a porch (columns, optionally tapered; railings with balusters), a stoop, a chimney, awnings,
coach lights, gutters with soffits, rake boards and downspouts. Openings are cut into the wall plane
like `house.py`. 3D trim sits at least 4 cm proud of the walls.
`tools/zone_hero.py` hooks it into the suburb planner. It sets the house's origin and yaw (`place`). It
paints the driveway (`apron` plus a path that runs until it meets a road; `paint: pavers` for grey
pavers) and adds a numbered mailbox at the curb, the hero-car slot (`car`), an optional hoop and front
walk, and the yard from `hero_house.yard_layout`: mulch beds with brick edging along the front, shrubs
(every third one flowering), trees, an AC unit, bins, a patio, a fence, and a pool with a screened cage.
Budgets: the house model has at most 800 near triangles by default (`near_max` in the spec overrides
it). When over budget, details are dropped in a fixed order, shutters last. The far stand-in is a box
and roof per block (at most 60). Colliders are one per block, each at its own mean roof height.
Iterate on a spec without a zone build:
`tools/.venv/bin/python tools/preview_hero.py private/hero/<zone>.yaml --out tools/cache/previews/<zone>/hero/model`.
Specs describe a real house, so they stay in `private/`. Only the generator is public.

### Adding a home or any private place
Homes go in the **private overlay** (docs/FORMATS.md): `private/regions.yaml` (gitignored, same schema
as `tools/regions.yaml`). `osm_common.load_config()` merges it on top of the public file, and every tool
writes private regions/zones to `data/private/` (`build_tiles.py`, `build_zone.py`, `make_sim_route.py`;
`pack.py` writes `data/private/manifest.json`). Put the home landmark in `data/private/landmarks.json`
(`"category": "home", "icon": "home"`). Never put a home in a tracked file; `scripts/privacy-check.sh`
(also the git pre-commit hook) greps tracked and staged content for the patterns in
`private/forbidden.txt`.

The address must never reach an online service (no Nominatim, no geocoder, no Overpass query centred
on it). Everything below downloads whole states, counties or 1x1 degree tiles and works locally:
1. Add a 2D region in `private/regions.yaml` with `source: pbf` and the Geofabrik **state** extract URL
   (e.g. `.../us/<state>-latest.osm.pbf`), about 10 miles wide around the place; run
   `build_tiles.py <id>`. This also writes the region clip `tools/cache/region_<id>.osm.pbf`.
2. Find the point offline:
   ```sh
   tools/.venv/bin/python tools/find_address.py tools/cache/<state>-latest.osm.pbf \
       --number N --street "Street Name" --city City \
       --tiger <5-digit zip or county FIPS> --snap tools/cache/region_<id>.osm.pbf
   ```
   It tries OSM house numbers, then interpolation, then (with `--tiger`) the US Census TIGER ADDRFEAT
   ranges for the whole county, and snaps to the nearest same-side building footprint (`--snap`). Type
   the address on the command line only; don't put it in a file, a commit or a log.
3. Add a zone in `private/regions.yaml`: `category: home`, `where:` (state), `style:` (`midwest_suburb` /
   `florida_suburb` or a new entry in `zone_style.STYLES`), `region: <id>`, `airport:` and `airport_ll:
   [lat, lon]` (when the code isn't in the app's built-in table), `home: [lat, lon]` (the house), `origin` (same point), a `bbox` about
   6.5 km square around it and a `polygon` with its four corners, `terrain_cell_m: 8`,
   `terrain_mesh_m: 16`, `osm_source: region` (clip the region pbf instead of asking Overpass),
   `dem_source: tiles` (whole USGS 3DEP 1/3" 1x1 degree tiles, cropped locally; needs `imagecodecs`),
   `tri_cap: 5000`, optional `hero_props` and `expect:` (counts tools/tests/test_homes.py checks, e.g.
   `{roundabouts: 5}` or `{ponds: 5, pond_area_m2: 200000, lanais: 50}`). Coordinates stay local.
4. `fetch_dem.py --zone <id>`, `build_zone.py --zone <id>`, `preview_zone.py --zone <id>` (writes the
   home street, aerial, roundabout, pond and lanai views to `tools/cache/previews/<id>/`), then
   `pack.py`, and `pytest tools/tests/test_homes.py` (it finds private home zones from the merged config).
`zone.json` gets `home` (the front-yard point, where the app draws the Home beam), `default_spawn` (in
the street facing the house), `region`, `airport`, `style`, `category`, `where` and `airport_ll`. If OSM has no footprint for the house, a
procedural one is placed at the usual setback from the nearest residential street. The home house gets
a subtle tint.

### Data sources and attribution
- Map data © OpenStreetMap contributors, ODbL 1.0 (<https://www.openstreetmap.org/copyright>). The
  zone meshes are a Produced Work from OSM; `zone.json` carries an `attribution` string. The ODbL notes
  under 2D tiles apply here too.
- Elevation: USGS 3D Elevation Program (3DEP) Bare Earth DEM via the `3DEPElevation` ImageServer
  `exportImage` endpoint (1 m LiDAR-derived over Stanford, resampled to about 2 m). Public domain (US
  Government work); credit "USGS 3DEP" is appreciated.
- Landmark models are original procedural code in this repo. The project is inspired by
  stanfordsimulator.com, but none of its code, data or models are used (that repo has no licence).


## Repeating world materials

Put the PNG for each tile at `tools/textures/<set>/<name>.png` and describe the
set in `tools/textures/<set>/materials.yaml`.

```yaml
materials:
  - {id: 1, name: brick, size: 32, palette_size: 16, mip_levels: 4}
  - {id: 2, name: cladding, size: [128, 64], palette_size: 256}
```

An integer size means a square tile. IDs must be unique and stable for every
chunk that uses the set. Palette size is 16 or 256. Optional `mip_levels` includes
the original level and defaults to 1. The writer quantizes the source PNG once
and uses the same palette for the box-filtered smaller levels.

```sh
tools/.venv/bin/python tools/build_textures.py <set>
tools/.venv/bin/python tools/build_textures.py default --procedural
```

Both commands output `data/textures/<set>.ptx` unless you pass `--out`.
The shipped procedural set has brick (1), siding (2), shingles (3) and windows (4).
Select a set in `data/config.ini` with `[gfx] texture_set = <set>`.

### Authoring a textured chunk

`pnfmt.encode_chunk(cx, cz, submeshes, colliders=())` accepts three forms.

| Submesh tuple | Vertex tuple |
|---|---|
| `(kind, vertices)` | `(abgr, x, y, z)` |
| `(kind, vertices, lod)` | `(abgr, x, y, z)` |
| `(kind, vertices, 1, material_id)` | `(u, v, abgr, x, y, z)` |

For a wall, use `u = metres_along_wall / tile_m` and
`v = metres_down_wall / tile_m`. Keep the UVs continuous within each triangle
and let the sampler repeat them. Use baked light × tint for the near vertex
colour and include the approximate tile colour in the far stand-in's vertex
colour. Use triangle lists wound CCW when viewed from outside. The renderer
draws near geometry with colour alone if sampling is disabled.

```python
from pnfmt import encode_chunk
from models.textured_example import submeshes

blob = encode_chunk(0, 0, submeshes(width=4, height=3, tile_m=0.5, material=1))
```

The example in `tools/models/textured_example.py` emits a near textured wall and
its plain lod 2 counterpart. `decode_chunk(..., with_lod=True)` returns both those
tuple forms with their LODs. Textured tuples always include their material ID and
implicit LOD. Existing untextured tuples keep their prior shape.
`encode_chunk_np(cx, cz, submeshes, colliders, textured=[(kind, P, C, UV, material_id)])` writes the
same bytes from NumPy arrays (v2 when `textured` is non-empty).

### Texture materials in the zone builders
- **Material set.** `tools/textures/world/` is the union of the suburb and campus art sets
  (`tools/textures/make_world_set.py`, then `build_textures.py world` -> `data/textures/world.ptx`;
  `[gfx] texture_set = world`). Material ids are global. Repeating tiles are rewritten as neutral
  detail tiles (mean grey 0.8) and all tint: the colour lives in the vertex (light × colour / 0.8), so
  when adaptive quality sheds sampling a surface keeps its hue and is only ~25% brighter.
- **Meshes.** `zone_common.Mesh` carries a material id per triangle (`with m.material("brick_red"):`)
  and a group id per quad. `Mesh.bake_tex()` returns `(P, abgr, UV, M)`: planar world-aligned UVs
  (u along the face's horizontal tangent, v down the face; flat faces x/z) in tile repeats, per-quad
  materials (windows, shutters, garage doors) spanning their quad. `build_zone.split_tex()` splits a
  mesh into plain and textured parts.
- **Houses.** `models/texmap.assign()` tags a finished model by its colours: `house.house()` /
  `footprint_house()` tag brick (red or buff) / ledgestone, siding or stucco, shingles or clay tile,
  colonial windows, shutters, raised-panel garage doors and the stoop (`house.TEXTURES`). A garage
  door colour on the wall colour's shade ray is nudged ~2 % off it (`house._apart`), or the whole
  wall would match as garage panels. The hero house adds ledgestone courses and keeps its modelled
  garage door.
- **Ground.** On suburb zones `PAINT_MAT` textures roads/parking (asphalt), driveways, sidewalks and
  footways (concrete), pavers, mulch and lawn/golf paint; the bare terrain gets the grass tile. Paint
  tuples carry the material in their lod field (`lod + 256 * id`).
- **Campus.** `build_zone.campus_tex()` gives the Main Quad buildings, arcades, Memorial Church and
  Hoover Tower sandstone ashlar walls, clay tile roofs and casement windows (landmark textured parts are
  near-only, so those chunks always use the far stand-in). Other campus buildings and the campus paint
  stay plain (Stanford pak budget).
- **Zone keys.** `textures: false` builds the plain v1 look. `texture_radius_m` (with `home`) textures
  only within that distance of home; `far_tree_cell_m` sets the smallest far tree-blob cell. Both are
  pak-size levers: a textured vertex is 20 B instead of 16 B. The home zones use 2000 m and 48-64 m
  to stay under ~160 MB; Stanford's campus textures add ~0.2 MB (120.7 MB).
- **Preview.** `tools/preview_textured.py house` renders profile houses at PSP resolution with the
  tiles (nearest texel, per-triangle mip level), textured and plain; its `render()` /
  `load_zone_tris()` decode v1/v2 zone chunks for eye-level checks.
