# Runtime vehicle model format (PNMD v1)

PNMD is a little-endian, 16-byte-aligned vehicle asset. The runtime model is in metres, with +Y
up, +Z forward and +X toward the driver's left. The Mercedes origin is on the ground under the
centre of the body footprint. Its wheel anchors are in body coordinates. Wheel meshes have the same
axis directions, with their origins at the corresponding hubs. The driver seat locates the seated
avatar, and the exit point is the preferred position for the player's feet beside the driver's door.

The 128-byte header contains, in order:

| Offset | Field | Encoding |
| ---: | --- | --- |
| 0 | Magic | Four bytes, `PNMD` |
| 4 | Version, submesh count | Two u16 values, version 1 and 10–12 submeshes |
| 8 | Collision box minimum and maximum corners | Six f32 values, XYZ for each corner |
| 32 | Front-left, front-right, rear-left, rear-right wheel anchors | Sixteen f32 values, XYZ and radius for each wheel |
| 96 | Driver seat | Three f32 values, XYZ |
| 108 | Preferred exit | Three f32 values, XYZ |
| 120 | Reserved | Eight zero bytes |

Each submesh starts with a u8 part ID, u8 primitive, u16 LOD, u32 vertex count, u32 material
flags and four reserved zero bytes. Ordinary records have flags 0.
Part 0 is the body. Parts 1–4 are in wheel-anchor order. Primitive 3 denotes a triangle list. The asset
contains both LOD 1 (near) and LOD 2 (far) for each part, and each list is nonempty. Vertices follow the
submesh header directly and use the PNCK layout of a u32 ABGR colour and three f32 coordinates.
The file ends after the last vertex. The reader caps files at 1 MiB and coordinates at ±100 m.
Radii are 0.05–2 m, collision box dimensions are at least 0.05 m, and front-to-rear and left-to-right
wheel spacing is at least 0.1 m.

Optional body submeshes may set material flags to 1 for emissive headlight and tail-light overlays.
There is at most one per LOD, and all ten ordinary records are required. Use
`pnfmt.encode_model(..., emissive={1: near_vertices, 2: far_vertices})` to supply emissive triangles
in the body frame. Include whichever LODs have lamp geometry. These draw only when night lights
are on and retain their vertex colour before fog. Existing ten-record models still load unchanged.
Older readers require ten records and reject a model with the optional overlays.

Generate the generic asset from the repository root:

```sh
tools/.venv/bin/python tools/build_models.py
```

With no arguments it writes every drivable model (`data/models/mercedes_190d.pnmd`,
`tesla_model_3.pnmd`, `tesla_model_x.pnmd`, `corvette_c6.pnmd`), the runtime handling profiles
`data/models/vehicles.json` (from `vehicles.yaml`), and, for every drivable hero prop in the private
configuration with a `variant` and `plates`, `data/private/models/<model>_<variant>.pnmd` (git-ignored).
Use `--model corvette_c6` to export one model. With `--out PATH` alone, the exporter builds the Mercedes.
Custom `--plates FRONT,REAR` requires an explicit output path outside `data/models/`. Plate geometry is present in the
near body mesh.

[Vehicle placements in zone.json](FORMATS.md#zonejson) describe which models to load and where to park
them.
