# Data formats

All binary files are **little-endian** (PSP is LE MIPS). The PSP's MIPS CPU **faults on unaligned access**, so every field is naturally aligned: u16/i16 on 2-byte boundaries, u32/float on 4-byte boundaries. Writers pad where noted. Readers load whole files/blobs into a 16-byte aligned buffer.

The C mirror of these structs is `src/data/formats.h`. The Python writers live in `tools/pnfmt.py`. Both must stay in sync, and any layout change bumps the format's version.

## Directory layout on the Memory Stick

```
ms0:/PSP/GAME/PSPNAV/
  EBOOT.PBP
  data/
    manifest.json
    config.ini
    landmarks.json
    landmarks/<zone_id>.json (tiered landmark sets, e.g. stanford.json)
    universities.json
    user/favorites.json      (written by the app; gitignored)
    world/world.bin
    models/<name>.pnmd
    regions/<region_id>/region.json
    regions/<region_id>/tiles.pak
    zones/<zone_id>/zone.json
    zones/<zone_id>/chunks.pak
    zones/<zone_id>/height.bin
```

The desktop build reads the same tree from `./data/`.

## Coordinates

**2D map:** Web Mercator XYZ tiles (the OSM/Google scheme). Tile (z,x,y) covers a square, and inside a tile the geometry uses integer units from 0 to `EXTENT` = 4096 (x right, y down). Coordinates may go slightly outside, between -512 and 4607, so polylines can cross tile edges cleanly.

**3D zone:** a local equirectangular projection around the zone's `origin` (lat0, lon0), in metres:
```
KX = 111320 * cos(lat0 * pi/180)
KZ = 110574
x  =  (lon - lon0) * KX     # +x = east
z  = -(lat - lat0) * KZ     # +z = south
y  = elevation in metres relative to the zone's ground reference (zone.json "y_ref_m" = elevation at the origin)
```
This is right-handed with Y up. Yaw 0 faces north (-z), and yaw increases clockwise as seen from above, the same as a compass heading. The chunk index of a point is `cx = floor(x / chunk_size)`, `cz = floor(z / chunk_size)`.

## Generic pack file (`*.pak`), magic `PNPK`

A pack holds many blobs in one file. It's used for tiles and chunks, since thousands of small files are slow on FAT32 and each one wastes a 32 KB cluster.
```
struct PakHeader { char magic[4]="PNPK"; u16 version=1; u16 kind; u32 count; u32 reserved; }   // 16 B
struct PakEntry  { u32 k0, k1, k2; u32 offset; u32 size; }                                       // 20 B
```
- `kind`: 1 = vector tiles, keyed (z, x, y). 2 = zone chunks, keyed (cx + 32768, cz + 32768, 0).
- Entries are **sorted by (k0, k1, k2)** so readers can binary-search them.
- `offset` is measured from the start of the file. Every blob starts on a 16-byte boundary, and writers pad between blobs.

## Vector tile blob (in `tiles.pak`), magic `PNVT`
```
struct VtHeader { char magic[4]="PNVT"; u16 version=1; u16 layer_count; u32 z, x, y; }   // 20 B
repeat layer_count:
  struct VtLayer { u8 kind; u8 geom; u16 feature_count; u32 byte_size; }                // 8 B; byte_size = bytes of features that follow
  repeat feature_count:
    u16 cls; u8 flags; u8 name_len; char name[name_len]; (pad 1 byte if name_len is odd)
    u16 part_count;
    repeat part_count:  u16 point_count; i16 xy[point_count*2]
```
(Everything after the 8-byte layer header is u8/u16/i16, so 2-byte alignment suffices. `byte_size` is always even.)
- `geom`: 1 = points (each part is one point), 2 = polylines, 3 = triangles. For triangles, each part is a triangle list and point_count is a multiple of 3. Polygons are triangulated in the pipeline, so the PSP never triangulates.
- `flags`: reserved in v1. Writers set it to 0.
- `name` is UTF-8, may be empty, and has at most 255 bytes. The renderer only draws ASCII and replaces other characters with `?`.
- Layers in a tile are written in draw order (bottom first): water areas, landuse, waterways, buildings, roads (low class first), places.

### Layer kinds and classes
| kind | name | geom | classes (`cls`) |
|---|---|---|---|
| 1 | water | 3 | 0 water |
| 2 | landuse | 3 | 1 park/garden, 2 grass/meadow, 3 forest/wood, 4 residential, 5 commercial/retail, 6 industrial, 7 university/school, 8 sports pitch/track, 9 cemetery, 10 parking, 11 farmland/orchard, 12 golf |
| 3 | waterway | 2 | 1 river, 2 stream/canal/drain |
| 4 | building | 3 | 0 building |
| 5 | road | 2 | 1 motorway, 2 trunk, 3 primary, 4 secondary, 5 tertiary, 6 residential/unclassified/living_street, 7 service, 8 footway/pedestrian/steps, 9 path/track, 10 cycleway, 11 rail, 12 motorway_link/trunk_link/ramps |
| 6 | place | 1 | 1 city, 2 town, 3 suburb/neighbourhood, 4 named building/POI-ish (university buildings, landmarks), 5 street name anchor (unused v1) |

Generalisation per data zoom: the pipeline drops small features and simplifies geometry (Douglas–Peucker at about 1 px of the target zoom).

## `region.json`
```json
{ "id": "paloalto", "name": "Palo Alto", "format": 1,
  "bbox": [minLon, minLat, maxLon, maxLat],
  "data_zooms": [12, 14, 16], "min_view_zoom": 11, "max_view_zoom": 19,
  "pak": "tiles.pak", "attribution": "© OpenStreetMap contributors" }
```
To show view zoom Z, the renderer uses the largest data zoom ≤ Z and scales its tiles up (overzoom).

## Zone chunk blob (in `chunks.pak`), magic `PNCK`
```
struct ChunkHeader { char magic[4]="PNCK"; u16 version=1; u16 submesh_count; i16 cx, cz; u16 collider_count; u16 pad;
                     float bmin[3]; float bmax[3]; }                                         // 40 B
repeat submesh_count:
  struct SubMesh { u8 kind; u8 prim; u16 lod; u32 vertex_count; }                          // 8 B
  Vertex v[vertex_count];        // struct Vertex { u32 abgr; float x, y, z; }  16 B
repeat collider_count:           // building footprints for free-roam collision
  u16 point_count; i16 top_dm; float xz[point_count*2];   // closed ring, zone coords
```
- `Vertex` matches `GU_COLOR_8888 | GU_VERTEX_32BITF` on PSP and `GL_C4UB_V3F` on desktop exactly. `abgr` as a u32 puts R in the low byte (memory order R,G,B,A).
- **Lighting is baked into vertex colors** in the pipeline using a fixed sun direction, ambient light and a slight height tint. The renderer scales the baked colors as daylight changes.
- `prim`: 3 = triangle list (GU_TRIANGLES). It's the only value in v1.
- `lod`: level-of-detail class. Old data has 0 here, so it stays valid.
  - 0 = always drawn.
  - 1 = **near only**: detail drawn only when the chunk is within the app's near distance (default 90 m). Examples: windows, props, parked bikes, bushes, small trees.
  - 2 = **far only**: a simplified stand-in drawn only beyond the near distance, e.g. buildings as plain boxes, or merged tree blobs.
  - Writers emit `lod 0` for terrain and ground paint, and either a `lod 1`/`lod 2` pair or `lod 0` for everything else.
- `kind`: 1 terrain, 2 building walls+roofs, 3 ground paint (paths/roads/lawns draped on terrain, slightly raised), 4 trees, 5 water, 6 landmark model, 7 misc props.
- Kind 8 is emissive geometry for PNCK v1 and v2. Use plain triangles and LOD 0, 1 or 2. The
  renderer submits these faces only while night lights are on. Their ABGR colour bypasses the
  daylight multiplier and still receives depth testing and fog. Keep the original daytime surfaces
  and offset the emissive faces slightly outward to avoid depth fighting. Existing chunks need no
  conversion. A reader that predates kind 8 may draw it as ordinary geometry.
- Kind 9 is lit window panes: plain triangles, LOD 1 only, drawn like kind 8 but from about sunset
  (sun below +4°) and slightly dimmer at dusk. The writer sorts them by how late each pane stays lit
  (`tools/zone_lights.py` ranks: dorms and homes late, academic buildings and offices early), so
  any prefix of a cell is a believable subset. The runtime draws `DaylightState.window_share` of each
  cell's windows (all of them in the evening, about a third in the small hours). Each pane is two
  consecutive triangles that the writer keeps together (count a multiple of 6), and the runtime bins and
  trims whole panes; packs from before this rule still load. In the vertex buffer
  each cell lays out its plain ranges, then the windows, then kind 8 `[lod 1][lod 0][lod 2]`.
- Positions are absolute zone coordinates in metres.
- `top_dm` is the building's roof height in decimetres, relative to `y_ref_m`, the same reference as `y`. The value 0 means unknown, and data written before this field existed has 0. The game uses it to land on roofs and to anchor the grapple.
- **Prop colliders.** Props get plain box rings in the same list, written by `tools/prop_colliders.py`, with `top_dm` set to the prop's top. Covered: parked cars (and hero cars such as the Mercedes), lanai cages, mailboxes, hydrants, bins, sign/light posts, hoops, AC units, hero fences and tree trunks (0.5 m squares). A collider is written only if its mesh survived the chunk triangle budget, so there are no invisible walls. The game treats them like buildings: you can't walk through them, you can stand on a car roof and jump a mailbox. The chase camera sweeps against these rings, including small props. Grapple anchors and grapple line-of-sight blockers ignore colliders smaller than 2.5 m.

## Heightfield `height.bin`, magic `PNHF`
```
struct HfHeader { char magic[4]="PNHF"; u16 version=1; u16 pad; float x0, z0, cell; u32 nx, nz; }   // 28 B
i16 h_dm[nx*nz];   // row-major, row = z index; height in decimetres relative to y_ref_m
```
Used for spawn snapping and walking. Points outside the grid get the nearest edge value. To stand on the drawn surface, the game samples it the way the terrain mesh is built: every `terrain_mesh_m / cell` node, interpolated over triangles split along (i,j)-(i+1,j+1). It then adds `paint_lift_m` (`phys_mesh_height`). A plain bilinear sample of the finer grid can be decimetres off the visible ground on slopes.

## `zone.json`
```json
{ "id": "stanford", "name": "Stanford Campus", "format": 1,
  "origin": [37.4274, -122.1702], "y_ref_m": 0.0,
  "terrain_mesh_m": 8.0,                 // drawn terrain grid (every Nth height.bin node, split (i,j)-(i+1,j+1)); absent = 2 x cell
  "paint_lift_m": 0.15,                  // roads/lawns/walks are draped this far above the mesh; absent = 0.15
  "polygon": [[lat, lon], ...],          // TP is offered when the GPS fix is inside this polygon
  "chunk_size": 128, "chunk_range": [cx0, cz0, cx1, cz1],
  "pak": "chunks.pak", "height": "height.bin",
  "sky_rgb": [150, 200, 240], "fog_rgb": [200, 220, 235], "fog_start": 120, "fog_end": 260,
  "default_spawn": [x, z, yaw_deg],
  "style": "stanford",                   // optional: stanford | midwest_suburb | florida_suburb (app uses it for sky, ambience, avatar defaults)
  "region": "paloalto",                  // optional: the 2D region this zone sits in (map shown after travel)
  "home": [lat, lon],                    // optional: travel arrival point (e.g. the user's house); defaults to default_spawn
  "airport": "SFO" }                     // optional: label used by the travel/flight screen
```

University zones carry `credits` (written by `tools/campus_sources.py` from the campus yaml):

```json
"credits": { "toast": "Data: OpenStreetMap, USGS 3DEP, Berkeley Simulator by rikh1l",
             "lines": ["Map data: OpenStreetMap contributors (ODbL)", "Elevation: USGS 3DEP (public domain)",
                       "Berkeley Simulator by rikh1l (https://berkeley-simulator.pages.dev): ..."] }
```

The app shows `toast` for 3.5 s on entering the zone and lists `lines` (up to 10, 159 bytes each) under
START > About / Credits.

The optional `vehicles` array places parked cars in the zone.

```json
"vehicles": [
  { "model": "mercedes_190d", "x": 12.5, "z": -8.0, "yaw_deg": 90, "variant": "default" }
]
```

- `x` and `z` locate the model origin in zone metres. The car starts on the ground at that
  location. `yaw_deg` is a compass heading, with 0 north and 90 east.
- Omitting `variant` or using `"default"` selects `data/models/<model>.pnmd`. A named variant
  selects `data/private/models/<model>_<variant>.pnmd`. Both IDs allow 1–31 lowercase ASCII
  letters, digits, underscores, or hyphens. The loader keeps up to 32 valid placements per zone.
- In the zone pipeline (`tools/zone_vehicles.py`), a `hero_props` entry with `drivable: true`
  produces a vehicle placement: `at: home_driveway` (the home's driveway slot) or `at: hero_local`
  with `pos: [x, z, yaw]` in the hero house's local frame (`snap: curb` parks it on the street at
  the nearest curb, clear of the driveway and mailbox). Give the entry a `variant` (and `plates`) to
  refer to a separately exported private model. A zone's own `vehicles:` list in regions.yaml adds
  public cars (`near: [lat, lon]` = nearest clear road or car-park spot, or `at: [x, z, yaw]`), and
  university zones without one get a car near the arrival point (`vehicles: []` turns that off;
  `tools/place_vehicles.py` adds it to campuses built before this default existed).
  See [PNMD](PNMD.md) for the model frame, format and exporter.
- Handling comes from `data/models/vehicles.json` (one profile per model id, exported from the
  documented `data/models/vehicles.yaml` by `tools/build_models.py`). A model without a profile
  drives with a built-in default. At runtime (`src/world3d/drive.c`) each car is also a collider
  ring (its oriented box, roof height on top) while parked.

## `ambient.json` (optional, per zone)
Ambient-life points written by `tools/zone_ambient.py <zone>` from the cached Overpass files (no fetch).
```json
{ "format": 1,
  "benches":   [[x, z, yaw_deg], ...],    // amenity=bench, yaw as tools/zone_props.py bakes the bench (faces the nearest footway)
  "picnic":    [[x, z, yaw_deg], ...],    // leisure=picnic_table
  "fountains": [[x, z, r, kind], ...],    // kind 0 = generic basin (zone_props, r 2.2), 1 = mapped fountain area (r = equal-area radius)
  "flags":     [[x, z, kind], ...] }      // man_made=flagpole; kind 1 = United States flag, 0 = plain (zone accent)
```
Zone metres. The game seats people on the benches and picnic tables, runs water on the fountains and waves
flags on the poles. Without the file a zone still gets walkers on its paved ground paint, birds and squirrels.

## `lights.bin` (optional, per zone), magic `PNLT`
These are night light points for the fake light pools and lamp glows (`src/world3d/nightlights.c`), written by
`build_zone.py` through `zone_lights.write_lights()`. Little-endian:
```
"PNLT" u16 version = 1, u16 0, u32 count, f32 glow_azimuth, f32 glow_strength          // 20 bytes
count x { f32 x, y, z  (lamp head, zone metres), f32 ground (floor or water height),
          u8 kind, u8 radius_dm (0 = the kind's default), u16 0 }                     // 20 bytes each
```
Records are sorted by x, because the runtime binary-searches the x range around the eye. Kinds: 0 street lamp, 1 arcade
lantern, 2 coach light, 3 porch light, 4 floodlight (at the foot of a floodlit wash), 5 lit pool. The glow
azimuth (degrees clockwise from north; negative = all round) and strength (0..1) set the city glow on the
night horizon. They come from the zone config `night_glow: {azimuth, strength}` (Stanford: Palo Alto to the north-east).
If the file is missing, the zone has no pools or halos, but its baked lamp lenses, windows and floodlights still glow.
Home zones write theirs to `data/private/` like the rest of their data.

## `manifest.json`
```json
{ "format": 1, "regions": ["paloalto"], "zones": ["stanford"] }
```

## `landmarks.json` (user-edited)
```json
{ "landmarks": [
  { "name": "Hoover Tower", "lat": 37.42752, "lon": -122.16677, "category": "landmark",
    "icon": "star", "color": "#ffcc00", "note": "Observation deck", "show3d": true } ] }
```
- `category`, `icon`, `color`, `note` and `show3d` are optional. The default for `show3d` is true.
- `icon` is one of `star`, `pin`, `food`, `book`, `flag`, `home`, `heart`, `dorm`, `tree`, `art`. Unknown values fall back to `pin`.
- Pins added on the PSP are appended to this file.
- Any entry may also carry the tier fields below (`short`, `tier`, `radius`, `blurb`); the app keeps them in memory
  but does not write them back when it saves your pins.

## `landmarks/<zone_id>.json` (tiered landmark sets, generated)

One file per zone, loaded for every zone in the manifest (`data/private/landmarks/<zone_id>.json` for a private
zone). Written by `tools/build_landmarks.py ZONE` from the curated list `tools/landmarks/<zone_id>.json`, which
names each place by an OSM ref; the builder puts it at the feature centroid from the cached OSM extract.
```json
{ "format": 1, "zone": "stanford", "attribution": "Positions: OpenStreetMap contributors (ODbL)",
  "landmarks": [
  {"name": "Florence Moore Hall", "short": "FloMo", "lat": 37.422039, "lon": -122.171775, "category": "dorm",
   "icon": "dorm", "color": "#8c5a9e", "tier": 2, "radius": 78,
   "blurb": "Freshman-heavy dorm cluster with its own dining hall (Lakeside is next door)", "osm": "r3126352"} ] }
```
- `category`: `landmark` | `dorm` | `dining` | `athletics` | `academic` | `outdoors` | `art` (plus `home` in a
  private file). The landmark list groups the Landmarks tab by it; older free-form values map in (`park` ->
  outdoors, `study` -> academic, `sports` -> athletics, `food` -> dining), anything else is "Other".
- `tier`: 1 = major (always on the 2D map, big popup, 3D label to 700 m, beam), 2 = popup (map pin from zoom 15.6,
  3D label to 160 m), 3 = minor (map pin from zoom 17, a one-line toast, no 3D label unless `show3d` is true).
- `radius`: popup trigger radius in metres (15 m for a statue, about 100 m for the Oval, 150 m for the Quad). The
  builder raises the curated value to cover most of a building's or area's footprint (0.8 x its farthest vertex
  + 10 m, capped at 150 / 110 / 70 m by tier) unless the entry says `"radius_fixed": true`.
- `short`: the name students use (MemChu, FloMo, CoHo, Lake Lag), shown in bold on the popup and as the map / 3D label.
- `blurb`: one line of context for the popup (under 96 characters).
- `icon` / `color` default to the category's (star/gold, dorm/purple, food/orange, flag/cardinal, book/blue,
  tree/green, art/magenta). `osm` is the source ref, for reference only.
- An entry whose `name` matches one of your own pins (`landmarks.json` or `private/landmarks.json`) within 250 m
  (`LM_MERGE_M`) is merged into it: your entry keeps its position, icon and colour and gains the tier, radius,
  short name and blurb. Entries from different zone sets never merge: each keeps its own row, tagged with its
  zone, and pops / gets a 3D label only on that campus (two campuses can both have a "Main Quad").
- `lat` / `lon` must be numbers in range (|lat| <= 90, |lon| <= 180), in every landmarks file; a row with a
  null, string, boolean, missing or out-of-range coordinate is skipped (logged) and the rest of the file loads.
- Load order: `landmarks.json`, `private/landmarks.json`, the zone sets, then the universities (`MAX_LANDMARKS` 384
  in total).

## `config.ini`
```
[gps]
backend = usb        ; usb (GPSemu / GPS-290) | sim
sim_gpx = auto       ; auto = data/sim/<zone>.gpx for the zone/region in view, or a .gpx path
sim_start = 0        ; seconds into the sim route at start
smoothing = 0.35
[ui]
units = imperial     ; imperial | metric
start_zoom = 15
minimap = on         ; on (heading-up) | northup | off (compass) - campus-mode minimap
landmark_popups = all ; all | major (tier 1 and homes) | off - campus-mode landmark popups
[game]
walk_speed = 1.6
sprint_speed = 5.5
camera = third       ; third | first
[gfx]
time_of_day = auto   ; auto (real daylight at the zone) | day | evening | night
ambient = on         ; on | off - people, birds, squirrels, flags, fountain water (src/world3d/ambient.c)
[audio]
volume = 100         ; 0..100 percent
```
The START menu rewrites `[gfx] time_of_day`, `[ui] units`, `[ui] landmark_popups`, `[gps] backend`, `[game] camera` and
`[audio] volume` in place (docs/APP.md "START menu").

## Favourites `data/user/favorites.json` (per user, gitignored)

```
{ "format": 1, "favorites": { "stanford": false, "mit": true, "lm:Green Library": true } }
```
Keys are destination ids (university or zone id) or `lm:<landmark name>`. Only the user's own choices are
stored; the defaults (Stanford and homes) are computed by the app. Non-boolean entries are ignored.
See docs/APP.md "Favorites".

## Flight basemap `data/world/world.bin`, magic `PNWM`

The plane-flight renderer uses `world.bin`. It also accepts the legacy CONUS file `conus.bin` as a
fallback. The original v1 layout and layer definitions follow.
```
struct WmHeader { char magic[4]="PNWM"; u16 version=1; u16 layer_count; float lon0, lat0, q; u32 reserved=0; }   // 24 B
repeat layer_count:
  struct WmLayer { u8 kind; u8 geom; u16 part_count; u32 byte_size; }   // 8 B; byte_size = bytes of the parts that follow (always even)
  repeat part_count:
    u16 point_count; i16 xy[point_count*2]                             // lon = lon0 + x*q, lat = lat0 + y*q
```
- Coverage: lon -127.5..-65.0, lat 23.0..50.5. `lon0`, `lat0` = the centre of that box (-96.25, 36.75), `q` = 0.002°, so every coordinate fits in an i16. x is east (lon), y is **north** (lat up), the opposite of the PNVT tile y.
- As with PNVT, everything after the 8-byte layer header is u16/i16, so 2-byte alignment suffices, and the next layer header starts right after `byte_size` bytes. The file ends exactly after the last layer.
- `geom`: 2 = polylines (each part is one open or closed polyline with at least 2 points), 3 = triangles (each part is a triangle list, `point_count` a multiple of 3). Triangles are wound **counter-clockwise** in (x, y) with y up, and degenerate triangles are dropped.
- Fill polygons are cut on a **2°×2° grid aligned to even degrees** before triangulation, so no triangle spans more than one cell, and each triangle part holds the triangles of exactly one cell (a cell with more than 65535 points would be split into several parts). Cell edges at even degrees quantize exactly (e.g. lon -96 is x = 125), so neighbouring cells share edges without cracks. The renderer can cull a part by the bbox of its points.
- Geometry is simplified with Douglas–Peucker (0.03°) before quantization.
- Layers are written in draw order (bottom first): 2, 1, 3, 6, 5, 4.

| kind | name | geom | content |
|---|---|---|---|
| 1 | US land | 3 | union of the lower-48 states and DC (no Alaska, Hawaii or territories) |
| 2 | neighbour land | 3 | Canada, Mexico, Bahamas, Cuba, clipped to the box; grown about 0.08° into the US (not into the sea) so no slivers show under the US fill |
| 3 | lakes | 3 | the Great Lakes plus lakes larger than 0.15 square degrees (Great Salt Lake, Lake Okeechobee, Lake of the Woods, ...) |
| 4 | coastline | 2 | Natural Earth coastline plus the Great Lakes shorelines |
| 5 | state borders | 2 | US internal state borders (segments across the Great Lakes removed) |
| 6 | international borders | 2 | US–Canada (including the line through the Great Lakes) and US–Mexico |

### Global PNWM v2

Version 2 uses the same field sizes, offsets and layer/part encoding as v1. The final header word
stores the box's longitude half-span in its low 16 bits and latitude half-span in its high 16 bits,
both unsigned whole degrees. Subtract and add those spans to `lon0` and `lat0` to recover the box.
The global bake declares centre (0°, 0°), half-spans (180°, 90°), and `q = 1/128°`. The renderer
uses the declared bounds and repeats full-longitude boxes across the date line.

The global file uses layer kind 2 for land triangles worldwide and kind 4 for coastline lines.
Triangles and lines are cut into even-aligned 2° cells, and triangles are CCW after quantization.
`tools/build_world.py` caches public-domain Natural Earth 1:110m land and coastlines under
`tools/cache/naturalearth/`. The `--source 50m` option uses dissolved 1:50m country polygons and
coastlines. The baker simplifies geometry as needed to keep the file at or below 300,000 bytes.

## Categories, the private overlay and universities (added 2026-12-06)

### Private overlay (never committed)
Personal places (the user's homes and anything tied to them) live in a **private overlay**. The app and
pipeline work without it, so a public clone builds and runs on the public data alone.
- `private/` at the repo root (gitignored): `private/regions.yaml` (same schema as `tools/regions.yaml`,
  merged on top of it by the pipeline when present), private model parameters, notes.
- `data/private/` on the Memory Stick and desktop (gitignored), with the same layout as `data/`:
  `data/private/manifest.json`, `data/private/landmarks.json`, `data/private/regions/<id>/...`,
  `data/private/zones/<id>/...`, `data/private/sim/<zone>.gpx`.
- The app loads `data/manifest.json`, then merges `data/private/manifest.json` if it exists. Regions and
  zones listed in the private manifest resolve under `data/private/`. It loads `data/landmarks.json`, then
  appends `data/private/landmarks.json`. Pins dropped on the PSP still go to `data/landmarks.json`.
- Public files (tracked docs, code, tests, tools/regions.yaml, data/) must contain no home coordinates,
  addresses, home city/zone names or licence-plate text. Tests that need a home use synthetic coordinates,
  or skip when `private/` is absent.

### Categories
- `zone.json` optional `"category"`: `campus` (default) | `university` | `home`, plus optional `"where"`
  (e.g. `"Indiana"`) and `"airport_ll": [lat, lon]` (the airport position when the code isn't in the
  app's built-in airport table).
- `landmarks.json` `category` adds the reserved values `university` and `home`. The landmark list and the
  travel picker group entries by category: Homes, Universities, then everything else.

### `data/universities.json` (public, generated from `tools/universities.yaml`)
```json
{ "format": 1, "universities": [
  { "id": "mit", "name": "MIT", "where": "Massachusetts", "abbr": "MIT", "lat": 42.3601, "lon": -71.0942,
    "colors": ["#A31F34", "#8A8B8C"], "airport": "BOS", "airport_ll": [42.3656, -71.0096],
    "region": "u_mit", "zone": "u_mit" } ] }
```
- Run `tools/build_universities.py` to refresh the file. It assigns the closest airport by great-circle distance from the curated `tools/airports.yaml` table.
- Each university is a map marker (category `university`, school colour) and a flight destination.
- `region` and `zone` are optional ids of a small 2D region and a lite 3D campus zone (`u_<id>`). When
  they're missing, flying there ends on the map at the campus marker.
- Lite university zones use the normal zone format with `"category": "university"`, a smaller radius
  (about 600–900 m) and smaller budgets. See docs/UNIVERSITIES.md.

## Textured zone chunks (PNCK v2)

A chunk containing a textured submesh uses header version 2. The chunk header, plain
triangle submeshes and collider records use the PNCK v1 layout above. Untextured
writers still emit v1. A single PNPK v1 pack may contain both chunk versions.

PNCK v2 adds primitive 4 for a textured triangle list. Its submesh header has the
same eight bytes as above. For primitive 4, the u16 field holds a material ID
(1–64) and the LOD is implicitly 1. Each following vertex is 20 bytes.

```
struct TexturedVertex { i16 u, v; u32 abgr; float x, y, z; }   // u, v in 1/256 tile repeats
```

UVs are stored as int16 in 1/256 tile repeats (the loader divides by 256), so a textured vertex costs
only 4 bytes more than a plain one. Writers shift each triangle's UVs by whole repeats so the smallest
is in [0, 1); one triangle can therefore span at most 127 repeats. Integer UVs are repeat
boundaries. The top row of the tile is v=0. Allow UVs to extend past the unit square
across a triangle so they interpolate continuously. The engine modulates the tile
RGB by the vertex's baked light × tint, then applies fog. Materials are opaque.
Provide plain lod 2 geometry for the far view. Without sampling, the near
triangles modulate their baked vertex colours by the mean RGB of the material's
base tile. An optional `data/textures/<set>.mean` companion supplies those means
if the pack is unavailable. IDs without a known mean use their baked vertex colours.
PNCK v2 allows up to 256 submeshes. The streamer accepts chunk blobs up to 4 MiB.

## Material set `data/textures/<set>.ptx` (PNTX v1)

```
struct TextureSet { char magic[4]="PNTX"; u16 version=1, count; u32 file_bytes, reserved=0; }     // 16 B
repeat count:
  struct Material { u16 id, width, height; u8 bits, mip_count; u32 reserved[2]={0,0}; }          // 16 B
  u32 abgr_palette[1 << bits];
  byte mip_pixels[mip_count][...];    // concatenated levels, each sized by the rules below
```

- A set contains 1–64 materials, with strictly ascending, unique IDs in 1–64. IDs
  may be sparse. Textured chunks refer to the active set by ID.
- Base tiles are 32×32, 64×64 or 128×64. `bits` is 4 or 8. One ABGR8888 palette
  serves all levels of a material. At 4 bpp the even x texel occupies the low nibble.
- `mip_count` includes the base level. Halve each dimension per level, clamping it
  to one. The chain can stop at any level up to 1×1 (at most eight levels).
- At each level, round the packed row size up to 16 bytes and height up to eight rows.
  Store blocks of 16 bytes × 8 rows, with blocks ordered left-to-right then top-to-bottom
  and each block stored in row order. Writers zero-fill the padding. Each level starts
  on a 16-byte boundary. There is no additional padding between records.
- The file ends at `file_bytes`, with a 1 MiB maximum. The PSP samples the indexed
  data with a GU 8888 CLUT. The desktop expands each level to RGBA8 at upload.
- `[gfx] texture_set = default` selects the filename stem. Stems have 1–31 letters,
  digits, hyphens or underscores. `[gfx] textures = off` disables sampling and texture
  uploads. Sampling defaults to on and can be shed by adaptive quality.

## Chunk collider minor 1 (PNRF roof facets)

A PNCK chunk with roof collision data writes collider minor `1` into the
previously reserved `pad` field of its header. The PNCK version, key
`(cx + 32768, cz + 32768, 0)`, and payload layout are unchanged. The
companion entry lives in the same chunk pack with key
`(cx + 32768, cz + 32768, 1)`. Old readers select key 0 and retain the
legacy flat caps. New readers use those caps for minor 0 and for a
missing, invalid, or unsupported companion.

All fields are little endian. The companion payload is

```
struct RoofHeader { char magic[4]="PNRF"; u16 minor=1, ring_count; u32 facet_count; }  // 12 B
repeat ring_count:
  u16 ring_index; i16 eave_dm;                                                       // 4 B
repeat facet_count:
  u16 point_count; i16 y_dm; i32 dx_q16, dz_q16;                                     // 12 B
  point_count x { i16 x_cm, z_cm; }
```

- The ring index is zero-based in the PNCK collider list. Each override uses
  the eave height for the wall and removes the ring's flat floor. Eave height
  is in decimetres relative to the zone's vertical reference. Zero is valid.
  Rings without an override keep their existing semantics.
- Each facet has 3–32 points, forming a convex polygon in counterclockwise
  `(x,z)` order without a closing duplicate. Coordinates are centimetres from
  the chunk origin. Polygons are clipped per chunk with up to 1 cm of overlap
  at edges. A chunk may carry facets whose building mesh lives in another
  chunk, or ring overrides whose facets lie outside the chunk.
- `y_dm` is the height in decimetres at the first polygon point. The signed
  Q16.16 slopes represent metres of vertical rise per horizontal metre.
  At zone coordinates `(x,z)`, height in metres is
  `y_dm / 10 + (dx_q16 * (x - x_first) + dz_q16 * (z - z_first)) / 65536`,
  where `x_first` and `z_first` are the first point converted to zone metres.
- At load time the runtime indexes the facets by their horizontal bounds in
  the chunk's existing cell grid. Ground queries use the highest reachable
  surface. Pitch above 40° produces downhill sliding contact.

## `nav.bin` (optional, per zone), magic `PNNV` (added 2026-12-07)

This is the ambient-life path network, written by `tools/zone_nav.py <zone>` from the cached OSM extract the
zone was built from (its `.osm-source` record), the zone's `chunks.pak` colliders and its `height.bin`. The
tool fetches nothing. The runtime reader is `src/world3d/ambnav.c`, and `src/world3d/ambient.c` makes
walkers, joggers and dog walkers follow walk and crossing chains, and cyclists follow bike chains. Without
the file, or with an invalid one, the movers wander the paved ground paint as before. Home zones write
theirs to `data/private/zones/<id>/`. This is a new file: older readers ignore it, and no existing layout
changed. Little-endian throughout:

```
struct NavHeader { char magic[4]="PNNV"; u16 version=1; u16 flags; u32 node_count, chain_count, vert_count, 0; }  // 24 B
node_count  x { i16 x_q8, z_q8;      // zone metres x 8 (1/8 m; +-4096 m)
                i16 y_dm;            // terrain (drawn mesh) + paint lift, decimetres from y_ref_m
                u8 flags, 0; }       // 8 B. 1 bench/picnic table within 6 m, 2 POI (fountain, artwork,
                                     //      drinking water, flagpole, clock) within 10 m, 4 bike junction (3+ bike chains)
chain_count x { u16 a, b;            // end nodes
                u8 nv;               // interior vertices (<= 48)
                u8 kind_flags;       // kind << 6 | flags. kind 0 walk, 1 bike, 2 crossing.
                                     //   flags 1 mapped path, 2 sidewalk, 4 derived sidewalk, 8 lawn edge,
                                     //   16 oneway (bike: a -> b only), 32 steps
                u8 width_q4;         // full width in 0.25 m (bike: the carriageway)
                u8 0; }              // 8 B
vert_count  x { i8 dx, dz; }         // each chain's interior vertices in order, as steps from the previous
                                     //   point (starting at node a) in 0.25 m. The step to node b is implicit.
                                     //   No step exceeds 31 m on either axis.
                                     // zero padding to a multiple of 4 bytes
```

- **Header flag 1 is left-hand traffic.** It is set from the zone's country (`tools/universities.yaml`
  `country`; GB, IN and the other left-traffic countries). Cyclists ride the bike chain's centre line
  offset by `clamp(width / 4, 0.6, 2.5)` m: to the right of the travel direction, or to the left with
  flag 1.
- **Walk chains.**
  - Mapped `highway=footway/path/pedestrian/steps` (not tunnels, indoor ways or areas), sidewalks, and
    shared cycleways.
  - Derived sidewalks for primary to residential roads where none is mapped. These are the boundary of
    the roads buffered by half-width + 1.5 m, so they turn the corners. A 20 m piece is dropped where a
    mapped walkway runs along it, or where the road has `sidewalk=no`.
- **Crossing chains.** Mapped `footway=crossing`, `highway=crossing` nodes, the two narrowest arms of
  every road junction, and the part of a walkway drawn across a road centre line. A crossing that does
  not reach a walkway on both sides is dropped. These chains are the only links across roads.
- **Bike chains.**
  - Roads from primary to service, but not driveways or parking aisles.
  - Cycleways, and paths with `bicycle=yes/designated`.
- **Obstacles.** Every chain is cut where it comes within 0.35 m of a collider of 12 m² or more
  (buildings with their passages cut, landmarks, sheds), or for bike chains, within the lane offset plus
  0.35 m. Smaller props (trunks, posts, parked cars) are dodged at runtime.
- **Cleanup.**
  - Nodes closer than 0.75 m merge.
  - Dangling crossings and stubs under 0.6 m go.
  - For each mode (walk + crossing, bike), components under max(120 m, 2 % of the largest) are dropped.
- **Clipping.** The graph is clipped to the built chunks, within 60 m of the zone polygon.
- **Reader checks.** The magic, version and counts must be consistent and fit the file. Node and chain
  counts must be ≤ 65535, chain ends must be in range, the kinds known, `nv + 2 ≤ 52`, and the vertex
  total must match.
- **Size.** 18–170 KB for the public zones (Stanford 170 KB). The suburban home zones are larger. At
  load the runtime adds a CSR adjacency and a 32 m node grid, about 60 % of the file size again.
