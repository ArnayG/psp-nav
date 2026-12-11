"""Boston University landmark models (`type: model` in tools/campuses/bu.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  cds   the Center for Computing & Data Sciences (KPMB, 2022): 19 storeys, about 93 m, a stack of glass blocks
        of three to four floors each, every block shifted off the one below (the "Jenga" tower), wrapped in
        close-set pale vertical fins, one block clad in terracotta, over a brick and glass podium.
"""
from models import prims
from models.campus_kit import Frame, col
from zone_common import Mesh

# (bottom, top) as fractions of the tower height, (dx, dz) shift as fractions of the block size, clad
BLOCKS = (((0.10, 0.30), (0.00, 0.00), "glass"), ((0.30, 0.48), (0.10, -0.06), "glass"),
          ((0.48, 0.64), (-0.08, 0.08), "terracotta"), ((0.64, 0.82), (0.08, 0.04), "glass"),
          ((0.82, 1.00), (-0.04, -0.08), "glass"))


def _fins(m, cx, cz, bw, bd, y0, y1, colour, bay):
    for lx, lz in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        span = bw if lz else bd
        n = max(2, int(span // bay))
        for i in range(1, n):
            t = -span / 2 + span * i / n
            if lz:
                x, z = cx + t, cz + lz * (bd / 2 + 0.06)
                m.quad((x - 0.2, y0, z), (x + 0.2, y0, z), (x + 0.2, y1, z), (x - 0.2, y1, z), colour, out=(0, 0, lz))
            else:
                x, z = cx + lx * (bw / 2 + 0.06), cz + t
                m.quad((x, y0, z - 0.2), (x, y0, z + 0.2), (x, y1, z + 0.2), (x, y1, z - 0.2), colour, out=(lx, 0, 0))


def cds(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    glass = col(params, "glass_colour", "#7F98A6")
    fin = col(params, "trim_colour", "#E4E7E6")
    terra = col(params, "terracotta_colour", "#9C5A44")
    brick = col(params, "wall_colour", "#8E4E3E")
    top = float(params.get("tower_m", 93.0))
    W = min(f.reach(1, 0), f.reach(-1, 0)) * 2 * float(params.get("block_scale", 0.78))
    D = min(f.reach(0, 1), f.reach(0, -1)) * 2 * float(params.get("block_scale", 0.78))
    m = Mesh()
    prims.box(m, 0, 0, W * 1.15, D * 1.15, 0.0, BLOCKS[0][0][0] * top, brick)          # the podium
    for (b, t), (dx, dz), clad in BLOCKS:
        y0, y1 = b * top, t * top
        cx, cz = dx * W, dz * D
        prims.box(m, cx, cz, W, D, y0, y1, terra if clad == "terracotta" else glass, top_col=fin * 0.9)
        prims.box(m, cx, cz, W + 0.3, D + 0.3, y0, y0 + 0.6, fin * 0.92)                # the block's floor edge
        _fins(m, cx, cz, W, D, y0 + 0.6, y1, terra * 1.1 if clad == "terracotta" else fin,
              float(params.get("fin_bay_m", 2.6)))
    return f.place(m, ground)


MODELS = {"cds": cds}
