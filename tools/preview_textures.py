"""Preview the material tiles (tools/textures/<set>/): a contact sheet and street mock-ups at PSP scale.

    python tools/preview_textures.py [--out build/texture_preview] [--mip]

Writes:
  contact_<set>.png     every tile at 1x and tiled 3x3 (2x zoom), labelled
  mock_suburb.png       480x272 street view: three houses (brick + siding + shingles, buff brick,
                        stucco + ledgestone + clay tile) tinted with style-profile colours, windows,
                        shutters, garage doors, driveway, walk, mulch beds, lawn, street
  mock_campus.png       480x272 sandstone arcade wall with a clay tile roof and a paver plaza
  *_x2.png              2x nearest-neighbour upscales for viewing
The mock-ups are ray cast per pixel with nearest-texel sampling (like the PSP without mipmaps);
--mip adds *_mip.png renders that pick a box-filtered mip level per pixel. Vertex colours follow
materials.yaml: tinted materials get baked_light * colour / mean_rgb.
"""
import argparse
import math
import os

import numpy as np
import yaml
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
TEX = os.path.join(HERE, "textures")
W, H = 480, 272


def load_set(name):
    with open(os.path.join(TEX, name, "materials.yaml")) as f:
        doc = yaml.safe_load(f)
    mats = {}
    for m in doc["materials"]:
        im = np.asarray(Image.open(os.path.join(TEX, name, m["file"])).convert("RGB"), dtype=np.float64) / 255.0
        mips = [im]
        while mips[-1].shape[0] > 1 and mips[-1].shape[1] > 1:
            a = mips[-1]
            mips.append((a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]) / 4)
        mats[m["name"]] = dict(m, img=im, mips=mips)
    return mats


def hexc(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


# ------------------------------------------------------------------ contact sheet
def contact(mats, path):
    cell_w, cell_h = 64 + 8 + 64 * 3 * 2 // 2, 64 * 3 + 22
    cols = 3
    rows = math.ceil(len(mats) / cols)
    sheet = Image.new("RGB", (cols * (cell_w + 12) + 12, rows * (cell_h + 12) + 12), (40, 42, 46))
    dr = ImageDraw.Draw(sheet)
    for i, (name, m) in enumerate(mats.items()):
        x0 = 12 + (i % cols) * (cell_w + 12)
        y0 = 12 + (i // cols) * (cell_h + 12)
        im = Image.open(os.path.join(TEX, m["_set"], m["file"])).convert("RGB")
        sheet.paste(im, (x0, y0 + 16))
        # tiled 3x3 at the size that fits 192 px
        t = Image.new("RGB", (im.width * 3, im.height * 3))
        for a in range(3):
            for b in range(3):
                t.paste(im, (a * im.width, b * im.height))
        t = t.resize((192, 192 * im.height // im.width), Image.NEAREST)
        sheet.paste(t, (x0 + 72, y0 + 16))
        dr.text((x0, y0), f"{m['id']:>2} {name}  {m['size'][0]}x{m['size'][1]}  {m['tile_m']} m"
                + ("  tint" if m["tint"] else ""), fill=(230, 230, 230))
    sheet.save(path)


# ------------------------------------------------------------------ ray-cast mock-ups
class Scene:
    """Axis-aligned scene: ground regions (y = 0), vertical rects facing -z, sloped roof planes."""

    def __init__(self, mats, mip=False):
        self.mats, self.mip = mats, mip
        self.ground = []      # (x0, x1, z0, z1, material, tint)   later entries win
        self.walls = []       # (x0, x1, y0, y1, z, material, tint, mode, quad)  mode: wall | quad | garage
        self.roofs = []       # (x0, x1, z_eave, y_eave, run, pitch_deg, material, tint)

    def vcol(self, name, tint, light):
        m = self.mats[name]
        if m["tint"] and tint is not None:
            c = np.asarray(tint) / np.asarray(m["mean_rgb"])
        else:
            c = np.ones(3)
        return np.clip(c * light, 0, 1)

    def render(self, cam=(0.0, 1.7, 0.0), yaw_deg=0.0, pitch_deg=-4.0, fov_y=60.0):
        jj, ii = np.meshgrid(np.arange(W) + 0.5, np.arange(H) + 0.5)
        f = 1.0 / math.tan(math.radians(fov_y) / 2)
        sx = (jj / W * 2 - 1) * W / H
        sy = 1 - ii / H * 2
        d = np.stack([sx, sy, np.full_like(sx, f)], -1)
        cp, sp_ = math.cos(math.radians(pitch_deg)), math.sin(math.radians(pitch_deg))
        d = np.stack([d[..., 0], d[..., 1] * cp + d[..., 2] * sp_, -d[..., 1] * sp_ + d[..., 2] * cp], -1)
        cy_, sy_ = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
        d = np.stack([d[..., 0] * cy_ + d[..., 2] * sy_, d[..., 1], -d[..., 0] * sy_ + d[..., 2] * cy_], -1)
        d /= np.linalg.norm(d, axis=-1, keepdims=True)
        ox, oy, oz = cam
        dx, dy, dz = d[..., 0], d[..., 1], d[..., 2]
        best = np.full((H, W), np.inf)
        U = np.zeros((H, W)); V = np.zeros((H, W)); MID = np.full((H, W), -1, int)
        layers = []          # (material, vertex colour)

        def put(t, mask, u, v, name, col):
            nonlocal best
            m = mask & (t > 0.05) & (t < best)
            layers.append((name, col))
            k = len(layers) - 1
            best = np.where(m, t, best)
            U[m] = u[m]; V[m] = v[m]; MID[m] = k

        with np.errstate(divide="ignore", invalid="ignore"):
            tg = np.where(dy < 0, -oy / dy, np.inf)
            gx, gz = ox + tg * dx, oz + tg * dz
            for (x0, x1, z0, z1, name, tint) in self.ground:
                tm = self.mats[name]["tile_m"]
                mask = (gx >= x0) & (gx < x1) & (gz >= z0) & (gz < z1)
                # ground hits share one t: later entries overwrite earlier at equal t
                m = mask & (tg > 0.05) & (tg <= best)
                layers.append((name, self.vcol(name, tint, 1.0)))
                k = len(layers) - 1
                best = np.where(m, tg, best)
                U[m] = (gx / tm)[m]; V[m] = (-gz / tm)[m]; MID[m] = k
            for (x0, x1, y0, y1, z, name, tint, mode, light) in self.walls:
                t = (z - oz) / dz
                hx, hy = ox + t * dx, oy + t * dy
                mask = (hx >= x0) & (hx < x1) & (hy >= y0) & (hy < y1)
                tm = self.mats[name]["tile_m"]
                if mode == "wall":
                    u, v = hx / tm, (10.0 - hy) / tm
                elif mode == "quad":
                    u, v = (hx - x0) / (x1 - x0), (y1 - hy) / (y1 - y0)
                else:  # garage: u repeats per tile_m across, v spans the door
                    n = max(1, round((x1 - x0) / tm))
                    u, v = (hx - x0) / (x1 - x0) * n, (y1 - hy) / (y1 - y0)
                put(t - 1e-5 * len(layers), mask, u, v, name, self.vcol(name, tint, light))
            for (x0, x1, ze, ye, run, pitch, name, tint) in self.roofs:
                tp = math.tan(math.radians(pitch))
                t = (ye - oy + (oz - ze) * tp) / (dy - dz * tp)
                hx, hz = ox + t * dx, oz + t * dz
                mask = (hx >= x0) & (hx < x1) & (hz >= ze) & (hz < ze + run)
                tm = self.mats[name]["tile_m"]
                slope = (hz - ze) / math.cos(math.radians(pitch))
                put(t, mask, hx / tm, -slope / tm, name, self.vcol(name, tint, 1.0))
        # sky
        out = np.zeros((H, W, 3))
        sky = np.clip((ii / H), 0, 1)[..., None]
        out[:] = np.array([0.55, 0.77, 0.95]) * (1 - sky * 0.4) + np.array([0.82, 0.88, 0.94]) * sky * 0.4
        dU = np.abs(np.gradient(U, axis=1)) + np.abs(np.gradient(U, axis=0))
        dV = np.abs(np.gradient(V, axis=1)) + np.abs(np.gradient(V, axis=0))
        for k, (name, col) in enumerate(layers):
            m = MID == k
            if not m.any():
                continue
            mt = self.mats[name]
            if self.mip:
                fp = np.maximum(dU[m], dV[m]) * mt["img"].shape[1] / 2
                lod = np.clip(np.floor(np.log2(np.maximum(fp, 1e-6))), 0, len(mt["mips"]) - 1).astype(int)
            else:
                lod = np.zeros(m.sum(), int)
            res = np.zeros((m.sum(), 3))
            for L in np.unique(lod):
                img = mt["mips"][L]
                hh, ww = img.shape[:2]
                s = lod == L
                tu = np.floor(U[m][s] * ww).astype(int) % ww
                tv = np.floor(V[m][s] * hh).astype(int) % hh
                res[s] = img[tv, tu]
            # distance fog like the app (zone.json fog 120-220 m)
            fogt = np.clip((best[m] - 120.0) / 100.0, 0, 1)[:, None]
            out[m] = (res * col) * (1 - fogt) + np.array([0.81, 0.88, 0.94]) * fogt
        return Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB")


def suburb_scene(mats, mip):
    S = Scene(mats, mip)
    prof = yaml.safe_load(open(os.path.join(HERE, "style_profiles", "midwest_2000s_traditional.yaml")))
    br = [hexc(c) for c, _ in prof["materials"]["brick"]]
    sd = [hexc(c) for c, _ in prof["materials"]["siding"]]
    rf = [hexc(c) for c, _ in prof["materials"]["roof"]]
    sh = [hexc(c) for c, _ in prof["materials"]["shutters"] if c != "none"]
    G = [(-200, 200, -200, 400, "grass", None)]
    G += [(-200, 200, -8, 0.0, "asphalt", None)]                   # street (camera near its far edge)
    G += [(-200, 200, 2.0, 3.5, "concrete", None)]                 # sidewalk
    S.walls_light = 0.88
    houses = [
        # (x0, width, lower, lower tint, upper, upper tint, roof, roof tint, shutter tint, garage)
        (-26.0, 14.0, "brick_red", br[0], "siding_lap", sd[0], "shingle_arch", rf[0], sh[0], "garage_raised_panel"),
        (-6.0, 14.0, "brick_buff", br[5], "brick_buff", br[5], "shingle_arch", rf[1], sh[1], "garage_carriage"),
        (14.0, 14.0, "ledgestone", hexc("#B8B0A0"), "stucco", hexc("#E6D8BE"), "clay_tile_roof", hexc("#B5523B"),
         sh[2], "garage_raised_panel"),
    ]
    zf = 16.0
    trim = hexc(prof["materials"]["trim"])
    for (x0, w, lo, lot, up, upt, roof, rft, sht, gar) in houses:
        x1 = x0 + w
        lower_h = 1.0 if lo == "ledgestone" else 3.0
        eave = 6.0
        S.walls.append((x0, x1, 0.0, lower_h, zf, lo, lot, "wall", 0.86))
        S.walls.append((x0, x1, lower_h, eave, zf, up, upt, "wall", 0.86))
        # garage (right side) and its driveway
        gx0, gx1 = x1 - 6.2, x1 - 1.0
        S.walls.append((gx0, gx1, 0.0, 2.2, zf, gar, hexc("#ECEAE3") if gar == "garage_raised_panel" else hexc("#8A6A50"),
                        "garage", 0.86))
        G.append((gx0 - 0.4, gx1 + 0.4, 0.0, zf, "concrete", None))
        # mulch bed along the front, pavers walk to the door
        G.append((x0 + 0.5, gx0 - 0.6, zf - 1.4, zf, "mulch", None))
        door_x = x0 + 4.2
        G.append((door_x - 0.6, door_x + 0.6, 3.5, zf - 1.4, "pavers", None))
        S.walls.append((door_x - 0.5, door_x + 0.5, 0.0, 2.1, zf, "shutter", hexc("#2F3A44"), "quad", 0.86))
        # windows: lower left, upper row of three, with shutters
        wins = [(x0 + 1.8, 0.9, 1.4), (x0 + 1.6, 3.6, 1.5), (x0 + 5.6, 3.6, 1.5), (x0 + 9.6, 3.6, 1.5)]
        for wx, wy, wh in wins:
            S.walls.append((wx - 0.1, wx + 1.1, wy + wh, wy + wh + 0.18, zf, "stucco", trim, "wall", 0.92))  # header
            S.walls.append((wx, wx + 1.0, wy, wy + wh, zf, "window_colonial", None, "quad", 0.9))
            for sx in (wx - 0.45, wx + 1.05):
                S.walls.append((sx, sx + 0.4, wy, wy + wh, zf, "shutter", sht, "quad", 0.86))
        S.roofs.append((x0 - 0.3, x1 + 0.3, zf - 0.3, eave, 5.5, 38.0, roof, rft))
    S.ground = G
    return S


def campus_scene(mats, mip):
    S = Scene(mats, mip)
    S.ground = [(-200, 200, -200, 400, "grass", None), (-200, 200, -6, 2, "asphalt", None),
                (-200, 200, 2, 14, "pavers", None), (-200, 200, 2, 3, "concrete", None)]
    sand = hexc("#D9C3A0")
    zf = 14.0
    S.walls.append((-40, 40, 0.0, 9.0, zf, "sandstone_ashlar", sand, "wall", 0.86))
    for k in range(-6, 7):
        x = k * 5.0
        S.walls.append((x - 0.8, x + 0.8, 4.6, 7.2, zf, "window_casement", None, "quad", 0.9))
        S.walls.append((x - 1.1, x + 1.1, 0.0, 3.4, zf, "window_casement", None, "quad", 0.9))
    S.roofs.append((-40.5, 40.5, zf - 0.5, 9.0, 7.0, 26.0, "clay_tile_roof", hexc("#B5523B")))
    return S


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "build", "texture_preview"))
    ap.add_argument("--mip", action="store_true", help="also render mipmapped versions")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    sets = {}
    for s in sorted(os.listdir(TEX)):
        if os.path.exists(os.path.join(TEX, s, "materials.yaml")):
            sets[s] = load_set(s)
            for m in sets[s].values():
                m["_set"] = s
            contact(sets[s], os.path.join(a.out, f"contact_{s}.png"))
    sub = dict(sets.get("suburb", {}))
    camp = dict(sets.get("campus", {}))
    renders = []
    for mip in ([False, True] if a.mip else [False]):
        tag = "_mip" if mip else ""
        if sub:
            renders.append((f"mock_suburb{tag}", suburb_scene(sub, mip).render(cam=(-2.0, 1.7, -2.0), yaw_deg=8.0)))
            renders.append((f"mock_suburb_far{tag}", suburb_scene(sub, mip).render(cam=(-10.0, 1.7, -14.0), yaw_deg=18.0,
                                                                                   pitch_deg=-2.0)))
        if camp:
            renders.append((f"mock_campus{tag}", campus_scene(camp, mip).render(cam=(0.0, 1.7, -4.0), yaw_deg=20.0)))
    for name, im in renders:
        im.save(os.path.join(a.out, f"{name}.png"))
        im.resize((W * 2, H * 2), Image.NEAREST).save(os.path.join(a.out, f"{name}_x2.png"))
    print(f"wrote {len(sets)} contact sheets and {len(renders)} mock-ups to {a.out}")


if __name__ == "__main__":
    main()
