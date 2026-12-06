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

### What gets built
| layer (submesh kind) | source | notes |
|---|---|---|
| heightfield `height.bin` | 3DEP DEM, 4 m cells | covers the whole chunk grid (a superset of the bbox); decimetres relative to `y_ref_m` (DEM height at `origin`) |
| terrain (1) | heightfield every 8 m | 16x16 cells per 128 m chunk; edge vertices shared exactly with neighbours (no cracks); colour from OSM landcover, dry golden grass with elevation, smooth baked lighting |
| ground paint (3) | OSM highways (buffered by class width), plazas, parking, pitches, tracks, the Oval lawn and red "S" bed, dry golden Lake Lagunita, curbs | unioned per class, higher class wins overlaps (cut out, never overlapped), clipped to the chunk and split along the terrain triangles so every piece lies on its terrain plane, raised 0.15 m; per-vertex value-noise tint (mottled lawns, worn asphalt, paving) |
| ground decals (3) | double-yellow centre lines on two-way major campus roads (Campus Drive, Palm Drive, Serra, Galvez, ...), white lane dashes on one-way multi-lane roads, zebra stripes on `footway=crossing` ways (clipped to the road), parking stall lines in surface lots (17 m stall/aisle/stall modules on the lot's long axis) | draped 6 cm above the paint instead of cut into it (cutting thin lines would shatter lots/roads into slivers); dropped first when a chunk is over budget |
| water (5) | OSM water, fountains, outdoor pools | same draping as paint |
| buildings (2) | OSM footprints (multipolygons and holes) | `simplify(0.5)` (0.9 for houses); facade detail tessellated into the wall plane (see below); hip roof with a 0.55 m eave overhang and fascia for campus buildings and houses, flat (with a rooftop plant box on big campus roofs) otherwise; whole building in its centroid's chunk |
| colliders | building and landmark footprints | hole-free rings (holes are cut open so courtyards stay walkable); solid = union of rings; duplicated into every chunk the ring overlaps; each carries `top_dm` (below) |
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
For Stanford about 3.7% of buildings have a tagged height or levels; the rest use defaults. Deriving
heights from 3DEP LiDAR (first-return DSM minus DTM) is future work: there is no simple public DSM
endpoint like the DEM `exportImage` one, and it would mean processing point-cloud tiles.

Landmarks (original procedural models, `tools/models/`; nothing is taken from other projects):
- `hoover.py`: Hoover Tower, 87 m: shaft with window strips, cornices, belfry with dark arched openings,
  corner pinnacles, drum, red-orange dome and finial. Placed at the OSM tower footprint centre, aligned
  to its rotated bounding box, with the footprint itself extruded as a 12 m tiled base. Replaces OSM way
  232805688. Collider: shaft ring at the cornice ledge plus the base wings.
- `memchu.py`: Memorial Church: gabled facade with side turrets, three dark portals and a mosaic of
  coloured triangles, nave, transept, octagonal crossing drum, apse. Fitted to the OSM church outline
  (long axis = nave, facade towards the Inner Quad). Buildings overlapping it are removed or cut.
- `quad.py`: Main Quad arcades: piers, arch spandrels and red tile lean-to roofs along every side of the
  Inner Quad courtyard and the two smaller courts (holes of the OSM Main Quad building > 2000 m²), and
  outward along the Quad front on Memorial Court. The Main Quad building itself is a landmark (split
  across chunks by triangle, never downgraded by the budget): 10.5 m eave, hip roof, two tall storeys of
  windows on the court walls and the front, ribbons on the back and sides, plain light wells (~5.3k tris).
- `zone_landmarks.py` with `facade.py`, `stadium.py`, `cantor.py`, `fountain.py` (each placed from its
  OSM footprint/position and replacing that footprint's plain extrusion):
  Green Library (Bing Wing with arched windows and a west arcade, East Wing), the Engineering Quad
  buildings (Gates, Huang, Packard, Spilker, Allen, Hewlett, Shriram: window grids, ground-floor arcades
  facing the quad), Tresidder Union (flat-roofed, window bands, terrace canopy towards White Plaza),
  Stanford Stadium (stepped red/grey bowl, rim walkway, press box, light towers, yard lines), Cantor Arts
  Center (arched bays, portico), the Rodin Sculpture Garden (Gates of Hell slab, the Burghers, bronze
  figures on plinths), The Claw in White Plaza and Tanner Fountain (their water paint is suppressed;
  the models have their own water). Every one is under 3k triangles. Other mapped fountains get a
  generic basin.
- `oval.py`: the Oval lawn and red "S" bed (OSM, with procedural fallbacks) and Palm Drive palm fill.
- `trees.py`, `prims.py`: instanced tree templates and box/frustum/dome/gable helpers.
Each builder returns a `zone_common.Mesh` in local metres (front = local -z); `build_zone.py` places it
by real lat/lon and orientation with `Mesh.transformed(yaw, ...)` and bakes lighting afterwards.

### Budgets
- At most 3000 triangles per chunk on average, hard cap 6000. Over the cap, `build_zone.py`
  (`enforce_budget`) thins that chunk in this order: half the procedural props, procedural trees, ground
  decals, facade windows to ribbons (largest buildings first), the remaining procedural props, ribbons to
  plain walls, mapped trees, OSM furniture. The build fails if it still doesn't fit. Terrain, area paint
  and landmarks are never thinned.
- Landmarks at most 6000 triangles each (Hoover ~300 + base, MemChu ~200, Main Quad ~5.3k, arcades
  ~4.4k, new models 130-2900 each).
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
| footways / granite paths / plazas | `#D9CFBC` / `#CBB990` / `#D9C9A6` |
| water / pools / dry Lake Lagunita | `#4C86B8` / `#4FA6D0` / `#C8AC5C` (golden grass) |
| windows / sandstone trim / white trim | `#434A53` or `#4A4440` / `#ECE0C6` / `#EEEAE2` |
| tile roof variants / copper / flat roofs | `#B5523B` `#A9493A` `#BE5F42` `#9F4532` `#B25A3E` / `#5E9A84` / `#9C9890`... |
| oaks / curbs / centre line / crosswalks & stalls | `#3F5A2C` / `#C9C4B8` / `#E2B93B` / `#ECEAE2` |
| sky / fog (`zone.json`) | `[140,196,242]` / `[206,224,240]`, fog 120-220 m |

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
   Quad courtyard / origin and prints a note (the Stanford config's `[0, 30]` lands in the south range
   of the Main Quad, so the build uses the courtyard centre `[-5.5, -9.5]`).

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
  young maples in the tree lawn. Profile budgets: 140 near (2-storey) / 96 (1-storey) on mapped lots,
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
| stanford | 812 | 2705 / 5994 | 196 / 678 | 136 / 453 | 119 MB |
| home zone A (private) | 2704 | 944 / 3973 | 118 / 489 | 101 / 306 | 152 MB |
| home zone B (private) | 2704 | 958 / 3905 | 175 / 473 | 93 / 636 | 160 MB |

Keep each `chunks.pak` at or below about 160 MB (home zone B is at that limit).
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

