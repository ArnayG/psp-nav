"""UC Davis landmark models (`type: model` in tools/campuses/ucdavis.yaml).

Our own low-poly geometry from public facts and photos (visual reference only).
  hall         the 1920s Mediterranean Revival halls on the Quad (George Hart Hall, 1928; Walker Hall): tan
               stucco under hipped red clay tile, a taller entrance pavilion with its own hipped roof and an
               arched doorway over a flight of steps.
  hart_hall    George Hart Hall (1928): hall's stucco wings and tile roof, its entrance pavilion as built: three
               storeys with chamfered front corners under a cornice and a low tile hip, a pedimented frontispiece
               carrying the name panel, a one-storey entrance porch with a coped parapet round its terrace, the
               glazed double door and transom, a broad flight of steps between two planters.
"""
import math

from models import prims
from models.campus_kit import Frame, body_roof, box_windows, col, steps
from zone_common import Mesh, hexrgb


def hall(poly, ground, body_top, params, stone, roof):
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#D9C39A")
    tile = col(params, "roof_colour", "#A35D45")
    trim = col(params, "trim_colour", "#EDE2CC")
    h = body_top - ground
    m = Mesh()
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 3.2)), tile, wall)
    pw = float(params.get("pavilion_w_m", 12.0))
    pd = float(params.get("pavilion_d_m", 8.0))
    ph = h + float(params.get("pavilion_up_m", 4.0))
    front = f.reach(0, -1)
    z = -front + pd / 2 - float(params.get("pavilion_out_m", 1.5))
    local = Mesh()
    prims.box(local, 0, z, pw, pd, 0.0, ph, wall)
    prims.box(local, 0, z, pw + 0.6, pd + 0.6, ph - 0.5, ph, trim)
    prims.frustum(local, 0, z, max(pw, pd) * 0.62, 0.0, ph, ph + 2.6, 4, tile, phase=math.pi / 4)
    box_windows(local, 0, z, pw, pd, h * 0.45, ph - 0.8, faces="n", bay=pw / 4, storey=3.6, w=1.3, h=1.9, margin=1.2)
    prims.panel_z(local, -1.6, 1.6, 0.6, 4.2, z - pd / 2 - 0.05, hexrgb("#4A3A2E"), arch=1.2)   # the doorway
    steps(local, 7.0, z - pd / 2, 3.0, 0.9, 4, trim)
    m.extend(f.place(local, ground))
    return m


def _prism(m, pts, y0, y1, colour, top=None):
    """A vertical prism on the local outline pts (counter-clockwise seen from above, i.e. in x, z), with a cap."""
    cx = sum(p[0] for p in pts) / len(pts)
    cz = sum(p[1] for p in pts) / len(pts)
    for (ax, az), (bx, bz) in zip(pts, pts[1:] + pts[:1]):
        m.quad((ax, y0, az), (bx, y0, bz), (bx, y1, bz), (ax, y1, az), colour,
               out=((ax + bx) / 2 - cx, 0.0, (az + bz) / 2 - cz))
    if top is not None:
        for (ax, az), (bx, bz) in zip(pts, pts[1:] + pts[:1]):
            m.tri((cx, y1, cz), (ax, y1, az), (bx, y1, bz), top, out=(0, 1, 0))


def _chamfered(x0, x1, zf, zb, c):
    return [(x0, zb), (x0, zf + c), (x0 + c, zf), (x1 - c, zf), (x1, zf + c), (x1, zb)]


def hart_hall(poly, ground, body_top, params, stone, roof):
    """George Hart Hall (ref 03): hall's body and roof, and the entrance pavilion on the front: chamfered front
    corners, a cornice and a low hipped tile cap; a pedimented frontispiece with the name panel over a one-storey
    porch whose terrace has a coped parapet; the double door under a transom; steps between two planters."""
    f = Frame(poly, params)
    wall = col(params, "wall_colour", "#D9C39A")
    tile = col(params, "roof_colour", "#A35D45")
    trim = col(params, "trim_colour", "#EDE2CC")
    glass = hexrgb("#3A3A3C")
    h = body_top - ground
    m = Mesh()
    body_roof(m, poly, body_top, float(params.get("roof_rise_m", 3.2)), tile, wall)
    pw = float(params.get("pavilion_w_m", 12.0))
    pd = float(params.get("pavilion_d_m", 8.0))
    ph = h + float(params.get("pavilion_up_m", 4.0))
    zf = -f.reach(0, -1) - float(params.get("pavilion_out_m", 1.1))    # the pavilion's front plane
    zb = zf + pd
    ch = pw * 0.16                                                       # the chamfered corners
    L = Mesh()
    _prism(L, _chamfered(-pw / 2, pw / 2, zf, zb, ch), 0.0, ph, wall)
    _prism(L, _chamfered(-pw / 2 - 0.3, pw / 2 + 0.3, zf - 0.3, zb, ch), ph - 0.6, ph, trim)       # the cornice
    _prism(L, _chamfered(-pw / 2 - 0.15, pw / 2 + 0.15, zf - 0.15, zb, ch), h * 0.66, h * 0.66 + 0.3, trim)
    prims.frustum(L, 0, (zf + zb) / 2, max(pw, pd) * 0.6, max(pw, pd) * 0.1, ph, ph + 2.0, 4, tile,
                  phase=math.pi / 4)                                     # the low tile hip
    box_windows(L, 0, (zf + zb) / 2, pw - 2 * ch, pd, h * 0.66 + 0.6, ph - 0.8, faces="n", bay=(pw - 2 * ch) / 3,
                storey=3.4, w=1.4, h=2.0, margin=0.6, rows=1, colour=glass)              # the top storey's three
    py = float(params.get("porch_h_m", 4.2))                             # the porch
    pwid, pdep = pw * 0.8, float(params.get("porch_d_m", 3.4))
    pz = zf - pdep / 2
    prims.box(L, 0, pz, pwid, pdep, 0.0, py, wall)
    for sx in (-1, 1):                                                   # the terrace parapet
        prims.box(L, sx * (pwid / 2 - 0.15), pz, 0.3, pdep, py, py + 0.9, wall)
    prims.box(L, 0, zf - pdep + 0.15, pwid, 0.3, py, py + 0.9, wall)
    prims.box(L, 0, zf - pdep + 0.15, pwid + 0.3, 0.5, py + 0.9, py + 1.1, trim)
    prims.box(L, 0, pz, pwid + 0.3, pdep + 0.3, py - 0.4, py, trim)
    fw = pw * 0.52                                                       # the frontispiece and pediment
    fy1 = h * 0.66
    prims.box(L, 0, zf - 0.15, fw, 0.3, py, fy1, wall * 1.03)
    prims.box(L, 0, zf - 0.17, fw + 0.4, 0.4, fy1 - 0.3, fy1, trim)
    L.tri((-fw / 2 - 0.2, fy1, zf - 0.32), (fw / 2 + 0.2, fy1, zf - 0.32), (0, fy1 + 1.6, zf - 0.32), wall * 1.03,
          out=(0, 0, -1))
    for a, b in (((-fw / 2 - 0.4, fy1), (0, fy1 + 1.8)), ((0, fy1 + 1.8), (fw / 2 + 0.4, fy1))):
        L.quad((a[0], a[1], zf - 0.36), (b[0], b[1], zf - 0.36), (b[0], b[1] - 0.3, zf - 0.36),
               (a[0], a[1] - 0.3, zf - 0.36), trim, out=(0, 0, -1))
    prims.panel_z(L, -fw * 0.36, fw * 0.36, fy1 - 1.4, fy1 - 0.6, zf - 0.33, trim * 1.03)             # name panel
    dz = zf - pdep - 0.03
    prims.panel_z(L, -1.5, 1.5, 0.9, 3.5, dz, trim, facing=-1)                                        # door frame
    prims.panel_z(L, -1.2, 1.2, 0.9, 2.9, dz - 0.02, glass, facing=-1)                                # the doors
    prims.panel_z(L, -1.2, 1.2, 3.0, 3.35, dz - 0.02, glass * 1.2, facing=-1)                         # transom
    for sx in (-1, 1):                                                   # porch side windows
        prims.panel_z(L, sx * pwid * 0.3 - 0.6, sx * pwid * 0.3 + 0.6, 1.6, 3.4, dz, glass, facing=-1)
    sw = pw * 0.55
    steps(L, sw, zf - pdep, 3.0, 0.9, 4, trim * 0.95)
    for sx in (-1, 1):                                                   # the planters and their shrubs
        px = sx * (sw / 2 + 0.9)
        prims.box(L, px, zf - pdep - 1.0, 1.7, 1.7, 0.0, 1.3, trim * 0.97)
        prims.frustum(L, px, zf - pdep - 1.0, 1.2, 0.5, 1.3, 3.0, 6, hexrgb("#3F6B34"))
    m.extend(f.place(L, ground))
    return m


MODELS = {"hall": hall, "hart_hall": hart_hall}
