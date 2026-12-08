"""Bake the PNWM basemap, MODIS land cover and Natural Earth city lights."""
import argparse
import json
import math
import struct
from pathlib import Path

import requests
import shapely
from shapely.geometry import box, shape

REPO = Path(__file__).resolve().parent.parent
CACHE = REPO / "tools" / "cache" / "naturalearth"
NE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/{}.geojson"
PLACES = "ne_50m_populated_places_simple"
MODIS_TIF = "MCD12C1-2012-igbp.tif"
MODIS_URL = ("https://sampleserver6.arcgisonline.com/arcgis/rest/services/"
             "ScientificData/MODIS_Landcover/ImageServer/exportImage")
SOURCES = {
    "110m": ("ne_110m_land", "ne_110m_coastline", "ne_110m_lakes"),
    "50m": ("ne_50m_admin_0_countries", "ne_50m_coastline", "ne_50m_lakes"),
}
LON0, LAT0, Q = 0.0, 0.0, 1 / 128
HALF_LON, HALF_LAT = 180, 90
CELL = 2
BOUNDS = (-HALF_LON, -HALF_LAT, HALF_LON, HALF_LAT)
K_LAND, K_COAST = 2, 4
G_LINE, G_TRI = 2, 3
MAX_BYTES = 300_000
MAX_CITIES = 1024
# FlightBiome values in flight_map.h, indexed by IGBP class (0 is water).
UNKNOWN, FOREST, GREEN, STEPPE, ARID, FARM, ICE = range(7)
IGBP = [UNKNOWN, FOREST, FOREST, FOREST, FOREST, FOREST, STEPPE, ARID,
        GREEN, GREEN, STEPPE, GREEN, FARM, GREEN, FARM, ICE, ARID]


def download(path, url, force=False, params=None):
    if path.is_file() and path.stat().st_size and not force:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    print(f"downloading {path.name} ...", flush=True)
    response = requests.get(url, params=params, timeout=90)
    response.raise_for_status()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(response.content)
    tmp.replace(path)


def fetch(cache, names, force=False):
    for name in names:
        download(cache / f"{name}.geojson", NE_URL.format(name), force)


def fetch_modis(cache, force=False):
    download(cache / MODIS_TIF, MODIS_URL, force, {
        "bbox": "-180,-90,180,90", "size": "3600,1800", "bboxSR": "4326", "imageSR": "4326",
        "time": "1325376000000",  # 2012-01-01 UTC
        "format": "tiff", "pixelType": "U8", "interpolation": "RSP_NearestNeighbor", "f": "image",
    })


def bake_biomes(path):
    import numpy as np
    import tifffile

    raster = tifffile.imread(path)
    if (raster.shape != (1800, 3600) or raster.dtype != np.uint8 or
            not np.isin(raster, [*range(17), 255]).all() or not np.any(raster == 15)):
        raise ValueError("expected the global 3600×1800 MODIS IGBP raster in WGS84")
    classes = np.zeros(256, dtype=np.uint8)
    classes[:len(IGBP)] = IGBP
    # Group 10×10 source samples per one-degree cell. Ocean and nodata don't
    # vote, since the PNWM mesh already determines the shoreline.
    cells = classes[raster].reshape(180, 10, 360, 10)
    votes = np.stack([(cells == biome).sum(axis=(1, 3)) for biome in range(1, 7)])
    # Forest reads darkest from the air: it wins from 4/5 of the leading class, so mountain
    # ranges with forested slopes over steppe valleys (the Colorado Rockies, ~47 %) stay green.
    votes[FOREST - 1] = votes[FOREST - 1] * 5 // 4
    grid = np.where(votes.max(axis=0), votes.argmax(axis=0) + 1, UNKNOWN)
    return b"PNB1" + grid.astype(np.uint8).tobytes()


def bake_places(path):
    with path.open(encoding="utf-8") as stream:
        features = json.load(stream)["features"]
    cities = {}
    for ft in features:
        geom = ft.get("geometry")
        if not geom or geom["type"] != "Point":
            continue
        lon, lat = geom["coordinates"][:2]
        if not -180 <= lon <= 180 or not -90 <= lat <= 90:
            continue
        props = ft.get("properties") or {}
        pop = props.get("POP_MAX", props.get("pop_max")) or 0
        point = quantize((lon, lat))
        cities[point] = max(pop, cities.get(point, 0))
    by_population = sorted(cities.items(), key=lambda item: (-item[1], item[0]))
    out = bytearray(b"PNC1")
    for (x, y), pop in by_population[:MAX_CITIES]:
        size = 3 if pop >= 2_000_000 else 2 if pop >= 350_000 else 1
        out += struct.pack("<hhH", x, y, size)
    return bytes(out)


def load(cache, name):
    with (cache / f"{name}.geojson").open(encoding="utf-8") as stream:
        return [shape(ft["geometry"]) for ft in json.load(stream)["features"] if ft.get("geometry")]


def pieces(geom, kind):
    if geom.is_empty:
        return
    if geom.geom_type == kind:
        yield geom
    elif hasattr(geom, "geoms"):
        for part in geom.geoms:
            yield from pieces(part, kind)


def quantize(point):
    lon, lat = point
    return round((lon - LON0) / Q), round((lat - LAT0) / Q)


def cell_pieces(geom):
    """Intersect only relevant even-degree cells, always inside the declared box."""
    if geom.is_empty:
        return
    x0, y0, x1, y1 = geom.bounds
    xmin, ymin, xmax, ymax = BOUNDS
    for x in range(max(xmin, CELL * math.floor(x0 / CELL)), min(xmax, math.floor(x1) + 1), CELL):
        for y in range(max(ymin, CELL * math.floor(y0 / CELL)), min(ymax, math.floor(y1) + 1), CELL):
            yield (x, y), geom.intersection(box(x, y, x + CELL, y + CELL))


def fill_parts(land):
    """Emit CCW triangle lists grouped by their 2-degree cell."""
    cells = {}
    for poly in pieces(land, "Polygon"):
        for cell, piece in cell_pieces(poly):
            for sub in pieces(piece, "Polygon"):
                triangles = shapely.constrained_delaunay_triangles(sub)
                for triangle in triangles.geoms:
                    a, b, c = map(quantize, list(triangle.exterior.coords)[:3])
                    area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
                    if area:
                        cells.setdefault(cell, []).extend((a, b, c) if area > 0 else (a, c, b))
    return [pts[i:i + 65535] for _, pts in sorted(cells.items()) for i in range(0, len(pts), 65535)]


def line_parts(coast, tolerance):
    for geom in coast:
        for line in pieces(geom.simplify(tolerance, preserve_topology=False), "LineString"):
            for _, piece in cell_pieces(line):
                for sub in pieces(piece, "LineString"):
                    pts = []
                    for coord in sub.coords:
                        point = quantize(coord)
                        if not pts or pts[-1] != point:
                            pts.append(point)
                    for i in range(0, len(pts) - 1, 65534):
                        yield pts[i:i + 65535]


def encode(layers):
    # PNWM v2 keeps the v1 field sizes and stores box half-spans in the reserved word.
    box_word = HALF_LON | (HALF_LAT << 16)
    out = bytearray(struct.pack("<4sHHfffI", b"PNWM", 2, len(layers), LON0, LAT0, Q, box_word))
    for kind, geom, parts in layers:
        payload = bytearray()
        for pts in parts:
            payload += struct.pack("<H", len(pts))
            for x, y in pts:
                payload += struct.pack("<hh", x, y)
        out += struct.pack("<BBHI", kind, geom, len(parts), len(payload))
        out += payload
    return bytes(out)


def bake(cache, names):
    # Dissolve country borders for the 50m source. Clip before simplifying so the
    # antimeridian and the polar extent stay exact.
    land = shapely.union_all([shapely.make_valid(g) for g in load(cache, names[0])])
    land = land.intersection(box(*BOUNDS))
    coast = load(cache, names[1])
    lakes = shapely.union_all([shapely.make_valid(g) for g in load(cache, names[2])])
    for tolerance in (0.06, 0.12, 0.20, 0.35, 0.45, 0.55, 0.65, 0.75):
        dry_land = land.simplify(tolerance).difference(lakes.simplify(tolerance))
        layers = [
            (K_LAND, G_TRI, fill_parts(dry_land)),
            (K_COAST, G_LINE, list(line_parts(coast, tolerance))),
        ]
        data = encode(layers)
        if len(data) <= MAX_BYTES:
            return data
    raise ValueError(f"world map exceeds the {MAX_BYTES}-byte budget ({len(data)} bytes)")


def preview(data, path):
    from PIL import Image, ImageDraw

    _, _, layers, lon0, lat0, q, _ = struct.unpack_from("<4sHHfffI", data)
    width, height = 1440, 720
    image = Image.new("RGB", (width, height), (48, 98, 160))
    draw = ImageDraw.Draw(image)
    off = 24
    for _ in range(layers):
        _, geom, count, size = struct.unpack_from("<BBHI", data, off)
        off += 8
        end = off + size
        for _ in range(count):
            (n,) = struct.unpack_from("<H", data, off)
            off += 2
            xy = struct.iter_unpack("<hh", data[off:off + 4 * n])
            points = [((lon0 + x * q + HALF_LON) * 4, (HALF_LAT - lat0 - y * q) * 4) for x, y in xy]
            off += 4 * n
            if geom == G_TRI:
                for i in range(0, n, 3):
                    draw.polygon(points[i:i + 3], fill=(176, 180, 166))
            else:
                draw.line(points, fill=(236, 244, 252))
        if off != end:
            raise ValueError("invalid layer length")
    image.save(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--out", type=Path, default=REPO / "data/world/world.bin")
    parser.add_argument("--source", choices=SOURCES, default="110m")
    parser.add_argument("--preview", type=Path, help="also write a PNG preview (needs Pillow)")
    parser.add_argument("--force", action="store_true", help="refresh the cached inputs")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--basemap-only", action="store_true", help="build only the PNWM geometry")
    mode.add_argument("--flight-data-only", action="store_true", help="build only the biome and city sidecars")
    args = parser.parse_args(argv)
    outputs = {}
    if not args.basemap_only:
        fetch_modis(args.cache, args.force)
        fetch(args.cache, (PLACES,), args.force)
        outputs[args.out.with_name("biomes.bin")] = bake_biomes(args.cache / MODIS_TIF)
        outputs[args.out.with_name("places.bin")] = bake_places(args.cache / f"{PLACES}.geojson")
    if not args.flight_data_only:
        names = SOURCES[args.source]
        fetch(args.cache, names, args.force)
        outputs[args.out] = bake(args.cache, names)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    for path, data in outputs.items():
        path.write_bytes(data)
        print(f"wrote {path} ({len(data):,} bytes)")
    if args.preview and not args.flight_data_only:
        preview(outputs[args.out], args.preview)


if __name__ == "__main__":
    main()
