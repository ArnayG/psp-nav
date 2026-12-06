# Data formats (v1)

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
- **Lighting is baked into vertex colors** in the pipeline: a fixed sun direction plus ambient, with a slight height tint. The PSP draws with lighting off.
- `prim`: 3 = triangle list (GU_TRIANGLES). It's the only value in v1.
- `lod`: level-of-detail class. Old data has 0 here, so it stays valid.
  - 0 = always drawn.
  - 1 = **near only**: detail drawn only when the chunk is within the app's near distance (default 90 m). Examples: windows, props, parked bikes, bushes, small trees.
  - 2 = **far only**: a simplified stand-in drawn only beyond the near distance, e.g. buildings as plain boxes, or merged tree blobs.
  - Writers emit `lod 0` for terrain and ground paint, and either a `lod 1`/`lod 2` pair or `lod 0` for everything else.
- `kind`: 1 terrain, 2 building walls+roofs, 3 ground paint (paths/roads/lawns draped on terrain, slightly raised), 4 trees, 5 water, 6 landmark model, 7 misc props.
- Positions are absolute zone coordinates in metres.
- `top_dm` is the building's roof height in decimetres, relative to `y_ref_m`, the same reference as `y`. The value 0 means unknown, and data written before this field existed has 0. The game uses it to land on roofs and to anchor the grapple.
- **Prop colliders.** Props get plain box rings in the same list, written by `tools/prop_colliders.py`, with `top_dm` set to the prop's top. Covered: parked cars (and hero cars such as the Mercedes), lanai cages, mailboxes, hydrants, bins, sign/light posts, hoops, AC units, hero fences and tree trunks (0.5 m squares). A collider is written only if its mesh survived the chunk triangle budget, so there are no invisible walls. The game treats them like buildings: you can't walk through them, you can stand on a car roof and jump a mailbox. It also ignores colliders smaller than 1.2 m for camera pull-in, and smaller than 2.5 m as grapple anchors and grapple line-of-sight blockers.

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
- `icon` is one of `star`, `pin`, `food`, `book`, `flag`, `home`, `heart`. Unknown values fall back to `pin`.
- Pins added on the PSP are appended to this file.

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
[game]
walk_speed = 1.6
sprint_speed = 5.5
camera = third       ; third | first
```

## World map `data/world/conus.bin`, magic `PNWM`

A small whole-country basemap of the continental US used by the plane-flight animation. It is baked by `tools/build_world.py` from **Natural Earth** 1:50m vector data (public domain, <https://www.naturalearthdata.com>), which the script downloads and caches in `tools/cache/naturalearth/`. The file is about 61 KB.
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
- Each university is a map marker (category `university`, school colour) and a flight destination.
- `region` and `zone` are optional ids of a small 2D region and a lite 3D campus zone (`u_<id>`). When
  they're missing, flying there ends on the map at the campus marker.
- Lite university zones use the normal zone format with `"category": "university"`, a smaller radius
  (about 600–900 m) and smaller budgets. See docs/UNIVERSITIES.md.
