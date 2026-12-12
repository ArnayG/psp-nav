"""Stanford Open Campus Map building importer (tools/stanford_ocm.py): GLB reading, the frame, decimation, the
hybrid eave split, colour grading, credits, and the build lock / atomic publish (tools/zone_publish.py). Tests
that need the downloaded dataset skip without it."""
import json
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
import shapely

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stanford_ocm as O  # noqa: E402
from zone_common import Proj  # noqa: E402

STANFORD = Proj(37.4274, -122.1702)


def _glb(path, tris, base_colour=(0.5, 0.25, 0.125, 1.0), name="test_wall", translation=(0.0, 0.0, 0.0)):
    """Write a minimal glTF binary: one indexed primitive, one material, one translated node."""
    pos = np.asarray(tris, np.float32).reshape(-1, 3)
    idx = np.arange(len(pos), dtype=np.uint32)
    binary = pos.tobytes() + idx.tobytes()
    js = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
          "nodes": [{"mesh": 0, "translation": list(translation)}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]}],
          "materials": [{"name": name, "pbrMetallicRoughness": {"baseColorFactor": list(base_colour)}}],
          "buffers": [{"byteLength": len(binary)}],
          "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": pos.nbytes},
                          {"buffer": 0, "byteOffset": pos.nbytes, "byteLength": idx.nbytes}],
          "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
                         "min": pos.min(0).tolist(), "max": pos.max(0).tolist()},
                        {"bufferView": 1, "componentType": 5125, "count": len(idx), "type": "SCALAR"}]}
    j = json.dumps(js).encode()
    j += b" " * (-len(j) % 4)
    binary += b"\0" * (-len(binary) % 4)
    body = struct.pack("<II", len(j), 0x4E4F534A) + j + struct.pack("<II", len(binary), 0x004E4942) + binary
    Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)


def _grid_box(w=20.0, d=12.0, h=9.0, step=1.0):
    """A closed box (walls + flat roof + floor) finely triangulated: a decimation test subject."""
    tris = []

    def quad_grid(o, u, v, nu, nv):
        for i in range(nu):
            for j in range(nv):
                a = o + u * i / nu + v * j / nv
                b, c, e = a + u / nu, a + u / nu + v / nv, a + v / nv
                tris.extend([(a, b, c), (a, c, e)])
    O_ = np.zeros(3)
    X, Y, Z = np.array([w, 0, 0.0]), np.array([0, h, 0.0]), np.array([0, 0, d])
    n = lambda L: max(1, int(L / step))
    quad_grid(O_, X, Y, n(w), n(h))
    quad_grid(O_ + Z, Y, X, n(h), n(w))
    quad_grid(O_, Y, Z, n(h), n(d))
    quad_grid(O_ + X, Z, Y, n(d), n(h))
    quad_grid(O_ + Y, Z, X, n(d), n(w))
    quad_grid(O_, X, Z, n(w), n(d))
    return np.asarray(tris, np.float64)


def test_read_glb_positions_colour_and_node_transform(tmp_path):
    tri = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    _glb(tmp_path / "t.glb", tri, base_colour=(0.214, 0.214, 0.214, 1), translation=(10, 2, -3))
    g = O.GlbMesh.load(tmp_path / "t.glb")
    assert len(g) == 1
    assert np.allclose(g.tris[0], np.asarray(tri) + [10, 2, -3])
    assert g.materials[0] == "test_wall"
    assert np.allclose(g.colour[0], 0.5, atol=0.01)        # linear 0.214 -> sRGB 0.5


def test_frame_matches_the_exact_projection_and_origin():
    f = O.Frame(STANFORD)
    assert f.residual < 0.01
    x, z = f.xz(0.0, 0.0)
    ex, ez = STANFORD.fwd(O.ORIGIN_LAT, O.ORIGIN_LON)
    assert abs(float(x) - float(ex)) < 0.05 and abs(float(z) - float(ez)) < 0.05
    lon, lat = O.ocm_to_lonlat(1500.0, -1200.0)
    gx, gz = STANFORD.fwd(lat, lon)
    x, z = f.xz(1500.0, -1200.0)
    assert abs(float(x) - float(gx)) < 0.01 and abs(float(z) - float(gz)) < 0.01


def test_decimate_hits_the_target_and_keeps_the_shape_and_colour():
    tris = _grid_box()
    col = np.tile([0.7, 0.6, 0.5], (len(tris), 1)).astype(np.float32)
    g = O.GlbMesh(tris.astype(np.float32), col, np.zeros(len(tris), np.int32), ["wall"])
    out, c, m, _ = O.decimate(g, 60)
    assert 12 <= len(out) <= 63
    lo, hi = out.reshape(-1, 3).min(0), out.reshape(-1, 3).max(0)
    assert np.allclose(lo, [0, 0, 0], atol=0.3) and np.allclose(hi, [20, 9, 12], atol=0.3)
    assert np.allclose(c, [0.7, 0.6, 0.5], atol=0.02)
    assert O.decimate(g, 10 ** 6)[0].shape == tris.shape       # under the target: untouched


def test_drop_hidden_removes_the_floor_only():
    tris = _grid_box(step=4.0)
    n, _ = O.tri_normals(tris)
    out, _, _ = O.drop_hidden(tris, np.zeros((len(tris), 3)), np.zeros(len(tris), np.int32), 0.0)
    m, _ = O.tri_normals(out)
    assert (n[:, 1] < -0.7).any() and not (m[:, 1] < -0.7).any()
    assert len(out) == len(tris) - int((n[:, 1] < -0.7).sum())


def test_eave_split_finds_the_roof_and_walls_on_the_outline():
    tris = _grid_box(w=20, d=12, h=9, step=1.0)
    col = np.tile([0.8, 0.7, 0.6], (len(tris), 1)).astype(np.float32)
    fp = shapely.box(0, 0, 20, 12)
    eave, share, wall = O._eave_and_walls(tris, col, np.zeros(len(tris), np.int32), fp, 0.0)
    assert abs(eave - 9.0) < 0.01
    assert share > 0.95
    assert np.allclose(wall, [0.8, 0.7, 0.6], atol=0.01)
    # walls set back 4 m from the outline (a colonnade): not a hybrid candidate
    _, share2, _ = O._eave_and_walls(tris, col, np.zeros(len(tris), np.int32), shapely.box(-4, -4, 24, 16), 0.0)
    assert share2 < O.HYBRID_WALL_SHARE


def _roof_grid(f, w=20.0, d=10.0, n=20):
    """A roof surface y = f(x, z) over [0,w]x[0,d] as an upward-facing triangle grid."""
    xs, zs = np.linspace(0, w, n + 1), np.linspace(0, d, n // 2 + 1)
    T = []
    for i in range(len(xs) - 1):
        for j in range(len(zs) - 1):
            q = [(xs[i], zs[j]), (xs[i + 1], zs[j]), (xs[i + 1], zs[j + 1]), (xs[i], zs[j + 1])]
            p3 = [(x, f(x, z), z) for x, z in q]
            T += [[p3[0], p3[2], p3[1]], [p3[0], p3[3], p3[2]]]
    return np.array(T, np.float64)


@pytest.mark.parametrize("kind, f", [
    ("plane", lambda x, z: 10 + 0.3 * x),                                        # mono-pitch (EVGR's upper roofs)
    ("gable", lambda x, z: 10 + 0.5 * (5 - abs(z - 5))),
    ("hip", lambda x, z: 10 + 0.5 * min(5 - abs(z - 5), 10 - abs(x - 10))),
    ("plane", lambda x, z: 12.0)])
def test_fitted_roof_recovers_the_dataset_roof_planes(kind, f):
    fp = shapely.box(0, 0, 20, 10)
    T = _roof_grid(f)
    top = O.GlbMesh(T, np.full((len(T), 3), 0.7), np.zeros(len(T), np.int32), [])
    regions = O.roof_regions(top, fp, [(fp, 8.0)])
    assert len(regions) == 1 and regions[0]["model"] == kind and regions[0]["rms"] < 0.1
    assert O.shard_metrics(T, regions)["pass"]          # a clean dataset roof keeps its own faces
    rt, rc = O.fitted_roof(regions, (0.8, 0.8, 0.8))
    n, a = O.tri_normals(rt)
    roof = n[:, 1] > 0.3
    assert len(rt) <= 24 and not (n[:, 1] < -0.3).any()  # a few clean quads, roofs facing up
    assert abs((a[roof] * n[roof, 1]).sum() - 200) < 1.0          # the roof covers the footprint once
    # the fitted surface is the dataset's: heights at the roof's own vertices
    P = rt[roof].reshape(-1, 3)
    assert np.allclose(P[:, 1], [f(x, z) for x, _, z in P], atol=0.15)


def test_fallback_roof_keeps_its_clay_tiles_apart_from_a_pale_court():
    """Huang and Y2E2 (r20 view 97): tiled hips round pale flat courts. The fallback roof keeps the clay tiles in
    their own colour and the court in its own, on one fitted surface, not one lid in their pale mean."""
    fp = shapely.box(0, 0, 60, 40)
    court = shapely.box(18, 12, 42, 28)
    T = _roof_grid(lambda x, z: 12.0 if court.contains(shapely.Point(x, z)) else 14.0, w=60.0, d=40.0, n=60)
    cen = T.mean(axis=1)
    in_court = shapely.contains_xy(court, cen[:, 0], cen[:, 2])
    red, pale = np.array([0.67, 0.47, 0.42]), np.array([0.85, 0.85, 0.82])
    col = np.where(in_court[:, None], pale, red)
    mat = np.where(in_court, 0, 1).astype(np.int32)
    top = O.GlbMesh(T, col, mat, ["membrane", "red_clay_tile"])
    whole = O.roof_regions(top, fp, [(fp, 8.0)])
    assert len(whole) == 1 and "tiles" not in whole[0] and whole[0]["colour"][0] < 0.8     # the pale mean of both
    split = O.roof_regions(top, fp, [(fp, 8.0)], split_clay=True)
    assert len(split) == 1 and split[0]["model"] == whole[0]["model"]                    # one fitted surface
    r = split[0]
    assert np.allclose(r["tile_colour"], red, atol=0.02) and np.allclose(r["colour"], pale, atol=0.02)
    assert r["tiles"].intersection(court).area < 0.1 * court.area                       # the ring is the tiles
    assert abs(fp.difference(r["tiles"]).area - court.area) < 0.15 * court.area
    rt, rc = O.fitted_roof(split, (0.8, 0.8, 0.8))
    n, a = O.tri_normals(rt)
    roof = n[:, 1] > 0.3
    assert abs((a[roof] * n[roof, 1]).sum() - fp.area) < 2.0                           # covered once
    is_red = np.isclose(rc[roof], red, atol=0.02).all(axis=1)
    assert abs(a[roof][~is_red].sum() - court.area) < 0.15 * court.area
    rt0, _ = O.fitted_roof(whole, (0.8, 0.8, 0.8))
    assert len(rt) <= len(rt0) + 24                                                     # a few more triangles
    # red that is not a clay tile material (a brick-red membrane) is not split
    top_named = O.GlbMesh(T, col, mat, ["membrane", "red_membrane"])
    assert "tiles" not in O.roof_regions(top_named, fp, [(fp, 8.0)], split_clay=True)[0]
    # a house's small deck beside its tiles stays one colour (CLAY_SPLIT_M2)
    small = O.GlbMesh(T * [0.4, 1, 0.4], col, mat, ["membrane", "red_clay_tile"])
    fs = shapely.box(0, 0, 24, 16)
    assert "tiles" not in O.roof_regions(small, fs, [(fs, 8.0)], split_clay=True)[0]


def test_roof_lift_flags_a_roof_floating_over_the_wall_top():
    fp = shapely.box(0, 0, 20, 10)
    T = _roof_grid(lambda x, z: 10 + 0.5 * (5 - abs(z - 5)))      # gable, low edges at 10 m
    top = O.GlbMesh(T, np.full((len(T), 3), 0.7), np.zeros(len(T), np.int32), [])
    on_walls = O.roof_regions(top, fp, [(fp, 9.5)])                # our walls reach the eave: the roof sits on them
    assert O.roof_lift(on_walls) < O.ROOF_TOWER_M
    floating = O.roof_regions(top, fp, [(fp, 2.5)])                # a low terrace read as the eave
    assert O.roof_lift(floating) == pytest.approx(7.5, abs=0.3)


def test_shard_gate_fails_a_shredded_roof_and_passes_a_clean_one():
    fp = shapely.box(0, 0, 20, 10)
    clean = _roof_grid(lambda x, z: 10 + 0.3 * x)
    regions = O.roof_regions(O.GlbMesh(clean, np.full((len(clean), 3), 0.7), np.zeros(len(clean), np.int32), []),
                             fp, [(fp, 8.0)])
    noisy = clean.copy()
    noisy[..., 1] += np.random.default_rng(1).normal(0, 0.8, noisy.shape[:2])     # decimation shards
    m = O.shard_metrics(noisy, regions)
    assert not m["pass"] and m["dev"] > O.SHARD_DEV_DEG
    hang = np.concatenate([clean, clean[:200] * [1, 0, 1] + [0, 9, 0]])            # steep panels under the roof
    hang[len(clean):, 1, 1] -= 6.0
    assert not O.shard_metrics(hang, regions)["pass"]
    assert O.shard_metrics(clean, regions)["pass"]


def test_masses_find_a_tower_over_its_podium():
    """A 30 m tower on part of a 6 m podium: two masses, the tower's plan within 1 m of the truth."""
    def box(x0, z0, x1, z1, y):
        return [[(x0, y, z0), (x1, y, z1), (x1, y, z0)], [(x0, y, z0), (x0, y, z1), (x1, y, z1)]]
    T = []
    for i in range(40):
        for j in range(20):
            if 25 <= i < 35 and 5 <= j < 15:
                T += box(i, j, i + 1, j + 1, 30.0)
            else:
                T += box(i, j, i + 1, j + 1, 6.0)
    T = np.array(T, np.float64)
    fp = shapely.box(0, 0, 40, 20)
    ms = O._masses(T, fp, 0.0, 6.0)
    assert len(ms) == 2 and abs(ms[1][1] - 30.0) < 0.1
    assert ms[1][0].symmetric_difference(shapely.box(25, 5, 35, 15)).area < 12.0


def test_shell_style_bands_storeys_in_a_darker_wall_tone():
    from zone_buildings import FacadeStyle, detailed_building
    st = FacadeStyle(wall=(0.80, 0.72, 0.60), window=(0.10, 0.12, 0.30), trim=(0.9, 0.9, 0.9), ribbon_rows=1)
    rec = {"st": st, "base_y": 0.0, "top_y": 30.0}
    O.storey_ribbons(rec)
    s2 = rec["st"]
    assert s2 is not st and st.ribbon_rows == 1                 # the house style itself is untouched
    assert np.allclose(s2.window, np.array((0.80, 0.72, 0.60)) * O.WINDOW_SHADE)
    assert s2.ribbon_rows >= 8 and s2.ribbon_margin == 0.0
    m, _, _ = detailed_building(shapely.box(0, 0, 30, 20), 0.0, 30.0, s2, (0.7, 0.3, 0.2), "flat", level=1)
    P, C, _ = m.arrays()
    win = np.all(np.abs(C - s2.window).max(axis=-1) < 0.01, axis=-1)
    assert win.any()
    hs = P[win][:, :, 1].max(axis=1) - P[win][:, :, 1].min(axis=1)
    band = float(np.median(hs[hs > 0.1]))
    assert 0.38 * s2.floor_h <= band <= 0.52 * s2.floor_h     # a band is 40-50 % of a storey, a solid spandrel between
    rows = np.unique(np.round(P[win][:, :, 1].min(axis=1), 1)).size
    assert rows >= 6                                           # every storey of the 30 m shell


def test_wall_tex_tags_walls_with_the_dataset_tile_and_keeps_windows_plain():
    from zone_buildings import FacadeStyle, detailed_building
    from zone_common import material_id
    st = FacadeStyle(wall=(0.80, 0.72, 0.60), window=(0.1, 0.1, 0.3), trim=(0.9, 0.9, 0.9))
    rec = {"st": st, "base_y": 0.0, "top_y": 15.0, "ocm": {"wall_tile": "stucco"}}
    O.storey_ribbons(rec)
    m, _, _ = detailed_building(shapely.box(0, 0, 20, 12), 0.0, 15.0, rec["st"], (0.7, 0.3, 0.2), "flat", level=1)
    assert O.wall_tex(m, rec) > 0
    _, C, _ = m.arrays()
    M, _ = m.mats()
    win = np.all(np.abs(C - rec["st"].window).max(axis=-1) < 0.01, axis=-1)
    assert (M[~win] == material_id("stucco")).any() and not (M[win] > 0).any()
    assert O.wall_tex(m, {"st": rec["st"], "ocm": {"wall_tile": None}}) == 0


def test_window_bays_tile_every_storey_at_level_0_and_1():
    from zone_buildings import FacadeStyle, detailed_building
    from zone_common import material_id
    st = FacadeStyle(wall=(0.80, 0.72, 0.60), window=(0.1, 0.1, 0.3), trim=(0.9, 0.9, 0.9), ribbon_rows=1)
    rec = {"st": st, "base_y": 0.0, "top_y": 30.0, "ocm": {"wall_tile": None, "bay_tile": "bay_brutalist"}}
    O.storey_ribbons(rec)
    assert rec["st"].bay is not None and rec["st"].bay_level0
    for level in (0, 1):
        m, _, _ = detailed_building(shapely.box(0, 0, 31, 12.4), 0.0, 30.0, rec["st"], (0.7, 0.3, 0.2), "flat", level=level)
        assert len(m) < 80                                     # a quad a wall, not a ribbon a storey
        assert O.wall_tex(m, rec) > 0
        P, C, UV, M = m.bake_tex()
        t = M > 0
        rec["T"] = (P[t], C[t], UV[t], M[t])
        assert O.bay_uv(rec) > 0
        bay = rec["T"][3] == material_id("bay_brutalist")
        span = np.ptp(rec["T"][2][bay], axis=1)
        assert span[:, 1].max() >= 7                           # ~8 storeys of windows up the 30 m wall
        assert span[:, 0].max() == pytest.approx(round(31 / rec["st"].spacing))    # a bay per window spacing
    assert O.storey_ribbons({"st": st, "base_y": 0.0, "top_y": 30.0}) is None and not hasattr(st, "bay_level0")


def test_rescale_moves_the_selected_mean_to_the_target():
    C = np.array([[0.5, 0.5, 0.5], [0.6, 0.4, 0.3], [0.1, 0.9, 0.1]])
    sel = np.array([True, True, False])
    out = O._rescale(C, np.ones(3), sel, "#B4684F")
    mean = O.linear_to_srgb(O.srgb_to_linear(out[sel]).mean(0))
    assert np.allclose(mean, np.array([0xB4, 0x68, 0x4F]) / 255.0, atol=0.02)
    assert np.allclose(out[2], C[2])


def test_credits_carry_the_required_odbl_line(tmp_path):
    cr = O.credits()
    assert cr["lines"][0] == ("Contains data from the Stanford Open Campus Map and © OpenStreetMap "
                              "contributors, ODbL 1.0.")
    assert all(len(line.encode()) < 256 for line in cr["lines"]) and len(cr["lines"]) <= 10   # src/ui/credits.h
    O.write_notice(tmp_path)
    text = (tmp_path / "NOTICE-ODbL.txt").read_text()
    assert O.CREDIT in text and O.ODBL_URL in text


def test_regions_yaml_gates_the_importer_to_stanford():
    import yaml
    zones = yaml.safe_load((Path(O.TOOLS) / "regions.yaml").read_text())["zones"]
    with_ocm = [k for k, z in zones.items() if z.get("ocm_buildings")]
    assert with_ocm == ["stanford"]
    cfg = zones["stanford"]["ocm_buildings"]
    assert set(cfg.get("keep_ours", [])) >= {"w232805688", "w836474103"}     # S1's Hoover and MemChu heroes
    fb = cfg.get("force_fallback", [])
    assert len(fb) <= 12 and all(str(v)[0] in "wr" for v in fb)     # one-off gate overrides, not a second gate


def test_zone_publish_swaps_the_stage_in_whole(tmp_path):
    import zone_publish
    dest = tmp_path / "zones" / "z"
    dest.mkdir(parents=True)
    (dest / "chunks.pak").write_bytes(b"old")
    (dest / "ambient.json").write_text("{}")          # written by its own tool: carried over
    stage = tmp_path / "zones" / ".z.stage"
    stage.mkdir()
    for name in zone_publish.REQUIRED:
        (stage / name).write_text("{}" if name.endswith(".json") else "new")
    zone_publish.validate(stage)
    zone_publish.publish(stage, dest)
    assert (dest / "chunks.pak").read_text() == "new" and (dest / "ambient.json").is_file()
    assert not (tmp_path / "zones" / ".z.old").exists()
    (stage / "height.bin").write_text("")
    with pytest.raises(ValueError):
        zone_publish.validate(stage)


def test_zone_publish_lock_is_exclusive(tmp_path, monkeypatch):
    import zone_publish
    monkeypatch.setattr(zone_publish, "LOCKS", tmp_path)
    held = zone_publish.acquire("z", timeout=1)
    with pytest.raises(TimeoutError):
        import subprocess
        code = ("import sys; sys.path.insert(0, %r); import zone_publish as zp; from pathlib import Path; "
                "zp.LOCKS = Path(%r); zp.acquire('z', timeout=0.5)") % (str(O.TOOLS), str(tmp_path))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        if "TimeoutError" in r.stderr:
            raise TimeoutError
    held.close()


@pytest.mark.skipif(not (O.CACHE / "metadata" / "buildings.json").is_file(), reason="dataset not downloaded")
def test_dataset_matches_stanford_osm_ids():
    meta = O.buildings_meta()
    keys = [O._row_key(r) for r in meta]
    assert len(meta) == 1484 and sum(k is not None for k in keys) == 1482     # 2 Stanford-map-only s-ids
    assert ("way", 232805688) in keys and ("rel", 35820) in keys


def test_transfer_keeps_a_seating_materials_colour():
    """Stanford Stadium (r18): decimated, a seat row's triangle took the area mean of the cardinal seats and the pale
    risers and aisles between them, so the bowl read grey. A `solid` material (SOLID_MAT_RE: seating) keeps its own
    colour where it is the dominant material; other triangles still blend."""
    rows, col, mat = [], [], []
    for i in range(10):                        # seat strips (0.6 m) and riser strips (0.4 m) on one slope
        z0 = i * 1.0
        for (a, b), c, m in (((z0, z0 + 0.6), (0.56, 0.28, 0.32), 1), ((z0 + 0.6, z0 + 1.0), (0.9, 0.89, 0.87), 0)):
            rows += [[[0, a, a], [10, a, a], [10, b, b]], [[0, a, a], [10, b, b], [0, b, b]]]
            col += [c, c]
            mat += [m, m]
    src, col, mat = np.array(rows, float), np.array(col), np.array(mat)
    dst = np.array([[[0, 0, 0], [10, 0, 0], [10, 10, 10]], [[0, 0, 0], [10, 10, 10], [0, 10, 10]]], float)
    _, blend, m = O.transfer(src, col, mat, dst)
    _, keep, m2 = O.transfer(src, col, mat, dst, solid=[1])
    assert (m == 1).all() and (m2 == 1).all()
    assert np.allclose(keep, [0.56, 0.28, 0.32], atol=0.01)
    assert (blend[:, 0] - blend[:, 1] < 0.2).all()      # the blend is pale pink, not cardinal
    # seat rows a third of the slope (treads between them): the seats still win, the plain blend lets them go
    w = np.where(mat == 1, 0.35, 0.65)
    thin = np.array([[[0, 0, 0], [10, 0, 0], [10, s, s]] for s in w])      # stand-ins with the strips' areas
    thin_src = thin + np.arange(len(w))[:, None, None] * np.array([0, 0.5, 0.5])
    _, c3, m3 = O.transfer(thin_src, col, mat, dst, solid=[1])
    _, _, m4 = O.transfer(thin_src, col, mat, dst)
    assert (m3 == 1).all() and (m4 == 0).all() and np.allclose(c3, [0.56, 0.28, 0.32], atol=0.01)
    assert O.SOLID_MAT_RE.search("stadium_cardinal_seat") and O.SOLID_MAT_RE.search("sb_seat_lit")
    assert not O.SOLID_MAT_RE.search("mp_standing_seam") and not O.SOLID_MAT_RE.search("seating_plan")


@pytest.mark.skipif(not (O.CACHE / "metadata" / "buildings.json").is_file(), reason="dataset not downloaded")
def test_glazing_is_not_the_wall_under_a_clay_roof():
    """The Arrillaga Alumni Center (r19): its windows (alumni_sol_glass, 2,637 m2 below the eave) outvote its stone
    (2,388 m2), so the shell wore glazing bands in the glass's teal. opaque_wall leaves glazing out: the stone and its
    cream colour, which Importer._wall_meta uses for clay-roofed shells."""
    row = next((r for r in O.buildings_meta() if r["id"].startswith("w30754713")), None)
    if row is None:
        pytest.skip("Alumni Center not in the dataset")
    names = O.GlbMesh.load(O.CACHE / row["file"]).materials
    mi, wc = O.opaque_wall(row, Proj(37.4274, -122.1702), 128.0, (3, -3), 4.4)
    assert names[mi] == "alumni_stone" and not O.GLASS_RE.search(names[mi])
    assert wc.min() > 0.7 and wc[0] > wc[2]          # cream, not the glass's teal
    assert O.GLASS_RE.search("alumni_sol_glass") and O.GLASS_RE.search("x_glazing")
