"""Suburban props in local metres, with +y up and front facing -z.

Builders take an absolute ground position, compass yaw in degrees, and an
optional seeded RNG (random.Random or numpy.random.Generator). Use far=True for
the far-only mesh. Start both LODs with the same RNG state to match colours.
Each builder returns a flat PNCK triangle list of (abgr, x, y, z) vertices.
"""
import math

from models import props
from models.prims import box, frustum, gable
from zone_common import Mesh, hexrgb

METAL = hexrgb("A7AFB1")
WHITE = hexrgb("F0EDE1")
DARK = hexrgb("30353A")
GLASS = hexrgb("374D5B")
RUBBER = hexrgb("23262A")
WOOD = hexrgb("A77950")
RED = hexrgb("C82930")
GREEN = hexrgb("24744F")
BLUE = hexrgb("274C85")
CONCRETE = hexrgb("B8B3A7")

CAR_COLOURS = ("B9BFC3", "F0EEE6", "383A40", "315571", "912F35", "6E7661")
# Half-width, half-length, belt height, roof height, cabin and roof z spans.
CAR_PROFILES = {
    "sedan": (0.89, 2.25, 0.85, 1.43, (-1.24, 1.39), (-0.57, 0.72)),
    "suv": (0.98, 2.38, 1.13, 1.84, (-1.22, 2.31), (-0.86, 2.24)),     # tall, boxy, squared tailgate
    "pickup": (1.00, 2.55, 1.06, 1.79, (-1.48, 0.62), (-0.87, 0.53)),
}


def _finish(mesh, x, y, z, yaw_deg):
    points, colours = mesh.transformed(yaw_deg=yaw_deg, tx=x, ty=y, tz=z).bake()
    return [(colour, *point)
            for colour, point in zip(colours.ravel().tolist(), points.reshape(-1, 3).tolist())]


def _tint(colour, rng, spread=0.08):
    return colour if rng is None else colour * rng.uniform(1 - spread, 1 + spread)


def _panel(m, x0, x1, y0, y1, z, colour):
    m.quad((x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z),
           colour, out=(0, 0, -1), two_sided=True)


def _ribbon(m, a, b, offset, colour):
    """A thin strip from a to b, with offset giving its half-width vector."""
    def edge(p, side):
        return tuple(v + side * d for v, d in zip(p, offset))

    m.quad(edge(a, -1), edge(b, -1), edge(b, 1), edge(a, 1), colour, two_sided=True)


def _post(m, x, z, radius, height, colour=METAL, *, far=False):
    if far:
        m.tri((x - radius, 0, z), (x + radius, 0, z), (x, height, z),
              colour, two_sided=True)
    else:
        frustum(m, x, z, radius, radius * 0.85, 0, height, 3, colour, cap=False)


def _rect(x0, x1, z0, z1, y):
    return [(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)]


def _flat(m, x0, x1, z0, z1, y, colour):
    m.quad(*_rect(x0, x1, z0, z1, y), colour, out=(0, 1, 0))


def _join(m, lower, upper, colour, normals):
    for i, normal in enumerate(normals):
        j = (i + 1) % len(lower)
        m.quad(lower[i], lower[j], upper[j], upper[i], colour, out=normal)


OUTWARD = ((0, 0, -1), (1, 0, 0), (0, 0, 1), (-1, 0, 0))
INWARD = ((0, 0, 1), (-1, 0, 0), (0, 0, -1), (1, 0, 0))


def stop_sign(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Red octagon with a white rim, 2.10 m tall."""
    m = Mesh()
    red = _tint(RED, rng)
    _post(m, 0, 0, 0.047, 1.91, far=far)
    centre, face_z = 1.75, -0.055
    if far:
        # A clipped silhouette costs two fewer triangles than the octagon.
        face = [(-0.35, 0), (-0.19, -0.35), (0.19, -0.35),
                (0.35, 0), (0.19, 0.35), (-0.19, 0.35)]
        vertices = [(px, centre + py, face_z) for px, py in face]
    else:
        outer, vertices = [], []
        for i in range(8):
            a = math.pi / 8 + i * math.tau / 8
            for ring, radius in ((outer, 0.38), (vertices, 0.33)):
                ring.append((radius * math.cos(a), centre + radius * math.sin(a), face_z))
        _join(m, outer, vertices, WHITE, [(0, 0, -1)] * 8)
    for i in range(1, len(vertices) - 1):
        m.tri(vertices[0], vertices[i], vertices[i + 1], red, out=(0, 0, -1))
    return _finish(m, x, y, z, yaw_deg)


MAILBOX_STYLES = ("classic", "post_black")


def mailbox(x, y, z, yaw_deg=0.0, rng=None, *, far=False, style="classic"):
    """Roadside mailbox with a curved lid and a raised red carrier flag. style "post_black": the
    black cast-aluminium post-and-box set of HOA subdivisions (black post, black box)."""
    m = Mesh()
    black = style == "post_black"
    paint = _tint(hexrgb("1F2124"), rng) if black else _tint(hexrgb("515D64"), rng)
    _post(m, 0, 0.06, 0.10 if black else 0.085, 1.06, hexrgb("1A1B1D") if black else WOOD, far=far)
    if far:
        _panel(m, -0.16, 0.16, 1.04, 1.32, -0.29, paint)
        m.quad((0.16, 1.04, -0.29), (0.16, 1.04, 0.28),
               (0.16, 1.32, 0.28), (0.16, 1.32, -0.29), paint,
               out=(1, 0, 0), two_sided=True)
        _flat(m, -0.16, 0.16, -0.29, 0.28, 1.32, paint)
    else:
        profile = [(-0.16, 1.04), (0.16, 1.04), (0.16, 1.22), (0.11, 1.31),
                   (0.0, 1.35), (-0.11, 1.31), (-0.16, 1.22)]
        front = [(px, py, -0.29) for px, py in profile]
        back = [(px, py, 0.28) for px, py in profile]
        for i in range(len(profile)):
            j = (i + 1) % len(profile)
            ax, ay = profile[i]
            bx, by = profile[j]
            m.quad(front[i], back[i], back[j], front[j], paint, out=(by - ay, ax - bx, 0))
        for i in range(1, len(profile) - 1):
            m.tri(front[0], front[i], front[i + 1], paint * 1.13, out=(0, 0, -1))
            m.tri(back[0], back[i], back[i + 1], paint, out=(0, 0, 1))
        _panel(m, -0.05, 0.05, 1.26, 1.29, -0.293, METAL)
        _ribbon(m, (0.166, 1.14, 0.02), (0.166, 1.44, 0.02), (0, 0, 0.019), RED)
        _ribbon(m, (0.166, 1.41, 0.01), (0.166, 1.41, 0.12), (0, 0.036, 0), RED)
    return _finish(m, x, y, z, yaw_deg)


def fire_hydrant(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Dry-barrel hydrant at real proportions: ~0.80 m tall, 0.23 m barrel on a wider foot flange,
    domed bonnet with an operating nut, two hose nozzles on the sides and the big pumper nozzle facing
    the street (local -z)."""
    m = Mesh()
    paint = _tint(hexrgb("CB392F"), rng)
    if far:
        frustum(m, 0, 0, 0.13, 0.115, 0, 0.60, 3, paint, cap=False)
        frustum(m, 0, 0, 0.14, 0, 0.60, 0.80, 3, paint * 1.15)
    else:
        frustum(m, 0, 0, 0.17, 0.15, 0, 0.07, 4, paint * 0.78, phase=math.pi / 4, cap=False)
        frustum(m, 0, 0, 0.118, 0.112, 0.07, 0.60, 4, paint, cap=False)
        frustum(m, 0, 0, 0.14, 0.0, 0.60, 0.80, 5, paint * 1.12)
        box(m, 0, -0.13, 0.12, 0.12, 0.38, 0.50, paint * 0.95)
        for side in (-1, 1):
            m.quad((side * 0.10, 0.42, -0.045), (side * 0.20, 0.42, -0.045),
                   (side * 0.20, 0.42, 0.045), (side * 0.10, 0.42, 0.045),
                   paint * 0.9, out=(0, 1, 0), two_sided=True)
            m.quad((side * 0.20, 0.38, -0.045), (side * 0.20, 0.38, 0.045),
                   (side * 0.20, 0.46, 0.045), (side * 0.20, 0.46, -0.045),
                   paint * 0.8, out=(side, 0, 0), two_sided=True)
    return _finish(m, x, y, z, yaw_deg)


def street_name_sign(x, y, z, yaw_deg=0.0, rng=None, *, far=False, on_stop_post=False):
    """Crossed green street blades with pale markings. on_stop_post=True draws only the post top
    above a stop sign standing at the same spot (US corners mount the blades on the stop sign)."""
    m = Mesh()
    paint = _tint(GREEN, rng)
    if on_stop_post:
        frustum(m, 0, 0, 0.047, 0.040, 2.12, 2.34, 3, METAL, cap=False)
    else:
        _post(m, 0, 0, 0.047, 2.34, far=far)
    _panel(m, -0.56, 0.56, 2.19, 2.37, -0.03, paint)
    if not far:
        _ribbon(m, (0.024, 2.46, -0.47), (0.024, 2.46, 0.47),
                (0, 0.09, 0), paint)
        for left, right in ((-0.46, -0.13), (-0.07, 0.31), (0.37, 0.46)):
            _panel(m, left, right, 2.26, 2.30, -0.032, WHITE)
        _ribbon(m, (0.026, 2.46, -0.37), (0.026, 2.46, 0.26),
                (0, 0.021, 0), WHITE)
    return _finish(m, x, y, z, yaw_deg)


def basketball_hoop(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    m = Mesh()
    driveway = _tint(CONCRETE, rng)
    _flat(m, -1.6, 1.6, -3.10, 0.52, 0.019, driveway)
    _post(m, 0, 0, 0.09, 3.49, DARK, far=far)
    _panel(m, -0.76, 0.76, 3.01, 3.90, -0.58, WHITE)
    if not far:
        _ribbon(m, (0, 3.43, 0), (0, 3.43, -0.58), (0, 0.060, 0), DARK)
        for left, right, low, high in ((-0.30, 0.30, 3.55, 3.58),
                                       (-0.30, 0.30, 3.12, 3.15),
                                       (-0.30, -0.27, 3.15, 3.55),
                                       (0.27, 0.30, 3.15, 3.55)):
            _panel(m, left, right, low, high, -0.583, DARK)
        rim = _rect(-0.24, 0.24, -1.08, -0.60, 3.05)
        inside = _rect(-0.21, 0.21, -1.05, -0.63, 3.05)
        orange = hexrgb("E05E30")
        _join(m, rim, inside, orange, [(0, 1, 0)] * 4)
        net_end = _rect(-0.12, 0.12, -0.96, -0.72, 2.73)
        for a, b in zip(inside, net_end):
            _ribbon(m, a, b, (0.016, 0, 0.009), WHITE)
    return _finish(m, x, y, z, yaw_deg)


def curbside_bins(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Charcoal trash cart and blue recycling cart, facing the curb."""
    m = Mesh()
    for offset, colour in ((-0.36, hexrgb("454B44")), (0.36, hexrgb("3377AD"))):
        paint = _tint(colour, rng)
        if far:
            _panel(m, offset - 0.29, offset + 0.29, 0.06, 1.05, -0.31, paint)
            _flat(m, offset - 0.29, offset + 0.29, -0.31, 0.31, 1.05, paint * 0.76)
            px = offset + 0.29
            m.tri((px, 0.06, -0.31), (px, 1.05, -0.31), (px, 1.05, 0.31),
                  paint, out=(1, 0, 0), two_sided=True)
        else:
            foot = _rect(offset - 0.21, offset + 0.21, -0.22, 0.22, 0.08)
            neck = _rect(offset - 0.27, offset + 0.27, -0.28, 0.28, 0.97)
            _join(m, foot, neck, paint, OUTWARD)
            _flat(m, offset - 0.295, offset + 0.295, -0.31, 0.31, 1.05, paint * 0.76)
            _panel(m, offset - 0.295, offset + 0.295, 0.97, 1.05, -0.31, paint * 0.76)
            m.quad(*neck, paint, out=(0, 1, 0))
            _panel(m, offset - 0.17, offset + 0.17, 1.05, 1.09, 0.22, DARK)
            for side in (-1, 1):
                px = offset + side * 0.23
                _ribbon(m, (px, 0.10, 0.17), (px, 0.10, 0.33), (0, 0.10, 0), RUBBER)
    return _finish(m, x, y, z, yaw_deg)


def _wheels(m, half_width, axle, radius, sides):
    for side in (-1, 1):
        for z in (-axle, axle):
            points = [(side * half_width, radius + radius * math.cos(i * math.tau / sides),
                       z + radius * math.sin(i * math.tau / sides)) for i in range(sides)]
            for i in range(1, sides - 1):
                m.tri(points[0], points[i], points[i + 1], RUBBER, out=(side, 0, 0))


def parked_car(x, y, z, yaw_deg=0.0, rng=None, *, variant="sedan", far=False):
    """Parked sedan, SUV or pickup, with seed-selected factory paint."""
    m = Mesh()
    paint = hexrgb(CAR_COLOURS[0] if rng is None else rng.choice(CAR_COLOURS))
    w, length, belt, height, (cab0, cab1), (roof0, roof1) = CAR_PROFILES[variant]
    roof = _rect(-w * (0.88 if variant == "suv" else 0.76), w * (0.88 if variant == "suv" else 0.76), roof0, roof1, height)
    if far:
        base = _rect(-w, w, -length, length, belt - 0.21)
        top = _rect(-w, w, roof0, roof1, height)
        m.quad(base[0], base[1], top[1], top[0], GLASS, out=(0, 0, -1))
        m.quad(base[2], base[3], top[3], top[2], GLASS, out=(0, 0, 1))
        m.quad(*top, paint, out=(0, 1, 0))
        for side in (-1, 1):
            # A five-corner side keeps a tall cabin and a low full-length sill.
            px = side * w
            front = (px, belt - 0.21, -length)
            rear = (px, belt - 0.21, length)
            low = (px, 0.22, 0)
            m.tri(front, rear, low, paint, out=(side, 0, 0))
            m.quad(front, rear, (px, height, roof1), (px, height, roof0),
                   paint * 0.80, out=(side, 0, 0))
    else:
        sill = _rect(-w * 0.91, w * 0.91, -length + 0.10, length - 0.10, 0.26)
        shoulder = _rect(-w, w, -length, length, belt - 0.19)
        deck = _rect(-w * 0.96, w * 0.96, -length + 0.036, length - 0.036, belt)
        if variant == "suv":
            # slab sides: near-vertical body from the sill to the belt, a short hood
            sill = _rect(-w * 0.97, w * 0.97, -length + 0.06, length - 0.03, 0.30)
            shoulder = _rect(-w, w, -length, length, belt - 0.12)
            deck = _rect(-w * 0.99, w * 0.99, -length + 0.10, length - 0.01, belt)
        _join(m, sill, shoulder, paint * 0.92, OUTWARD)
        _join(m, shoulder, deck, paint, OUTWARD)
        m.quad(*deck, paint, out=(0, 1, 0))
        cab_w = 0.97 if variant == "suv" else 0.91
        _join(m, _rect(-w * cab_w, w * cab_w, cab0, cab1, belt), roof, GLASS, OUTWARD)
        m.quad(*roof, paint, out=(0, 1, 0))
        if variant == "pickup":
            _flat(m, -w * 0.83, w * 0.83, cab1 + 0.06, length - 0.15,
                  belt + 0.003, DARK)
        radius = 0.30 if variant == "sedan" else 0.37
        _wheels(m, w + 0.018, length * 0.62, radius, 6)
        for side in (-1, 1):
            left, right = sorted((side * w * 0.54, side * w * 0.92))
            for end, light in ((-1, WHITE), (1, RED)):
                face = end * (length + 0.002)
                m.quad((left, belt - 0.16, face), (right, belt - 0.16, face),
                       (right, belt - 0.11, face), (left, belt - 0.11, face),
                       light, out=(0, 0, end))
    return _finish(m, x, y, z, yaw_deg)


def golf_cart(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    m = Mesh()
    paint = _tint(hexrgb("E1DCC3"), rng)
    if far:
        _panel(m, -0.57, 0.57, 0.26, 0.76, -1.13, paint)
        _flat(m, -0.59, 0.59, -0.98, 0.88, 1.83, paint)
        for side in (-1, 1):
            m.tri((side * 0.57, 0.26, -1.13), (side * 0.57, 0.26, 1.13),
                  (side * 0.57, 0.76, -1.13), paint, two_sided=True)
            m.tri((side * 0.51, 0.56, -0.79), (side * 0.51, 1.83, -0.67),
                  (side * 0.42, 0.56, -0.79), DARK, two_sided=True)
    else:
        box(m, 0, 0, 1.12, 2.26, 0.26, 0.64, paint)
        _wheels(m, 0.58, 0.72, 0.235, 4)
        _flat(m, -0.59, 0.59, -0.98, 0.88, 1.83, paint)
        for px in (-0.49, 0.49):
            for pz in (-0.79, 0.72):
                _ribbon(m, (px, 0.64, pz), (px, 1.83, pz * 0.86),
                        (0.025, 0, 0.016), DARK)
        seat = hexrgb("917458")
        _flat(m, -0.49, 0.49, -0.11, 0.58, 0.80, seat)
        _panel(m, -0.49, 0.49, 0.64, 1.16, 0.58, seat)
        _ribbon(m, (0.28, 0.65, -0.66), (0.28, 1.10, -0.40), (0.032, 0, 0), DARK)
        _flat(m, 0.15, 0.41, -0.48, -0.32, 1.10, DARK)
        _panel(m, -0.44, 0.44, 0.46, 0.54, -1.133, WHITE)
    return _finish(m, x, y, z, yaw_deg)


def playground_set(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Roofed play tower with a slide in front and a ladder on the left."""
    m = Mesh()
    roof = _tint(hexrgb("B83132"), rng)
    slide = hexrgb("EDB532")
    posts = hexrgb("367D75")
    frustum(m, 0, 0.53, 1.06, 0, 2.63, 3.43, 4, roof)
    ramp_top = [(-0.36, 1.36, -0.10), (0.36, 1.36, -0.10),
                (0.36, 0.25, -1.72), (-0.36, 0.25, -1.72)]
    m.quad(*ramp_top, slide, out=(0, 1, 0))
    if far:
        for px, pz in ((-0.59, -0.04), (0.59, 1.10)):
            _post(m, px, pz, 0.09, 2.68, posts, far=True)
    else:
        _flat(m, -0.62, 0.62, -0.10, 1.16, 1.36, WOOD)
        for px in (-0.59, 0.59):
            for pz in (-0.04, 1.10):
                _ribbon(m, (px, 0, pz), (px, 2.68, pz), (0.065, 0, 0.049), posts)
        _panel(m, -0.59, 0.59, 1.39, 2.02, 1.10, posts)
        _ribbon(m, (0.59, 1.70, -0.04), (0.59, 1.70, 1.10),
                (0, 0.30, 0), posts)
        _flat(m, -0.36, 0.36, -2.09, -1.72, 0.25, slide)
        for px in (-0.36, 0.36):
            _ribbon(m, (px, 1.43, -0.10), (px, 0.32, -1.72),
                    (0, 0.075, 0), slide * 0.82)
        for pz in (0.24, 0.92):
            _ribbon(m, (-1.13, 0, pz), (-0.57, 1.39, pz), (0, 0, 0.045), posts)
        for level in (0.30, 0.60, 0.90, 1.20):
            px = -1.13 + 0.56 * level / 1.39
            _ribbon(m, (px, level, 0.24), (px, level, 0.92), (0.035, -0.018, 0), METAL)
    return _finish(m, x, y, z, yaw_deg)


def park_bench(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    m = Mesh()
    varnish = _tint(WOOD, rng)
    if far:
        _flat(m, -0.90, 0.90, -0.23, 0.23, 0.45, varnish)
        _panel(m, -0.90, 0.90, 0.45, 0.92, 0.28, varnish)
        m.tri((0.68, 0.45, 0.10), (0.81, 0.45, 0.10), (0.75, 0, 0.10),
              DARK, two_sided=True)
    else:
        for low, high in ((-0.23, -0.09), (-0.075, 0.075), (0.09, 0.23)):
            _flat(m, -0.90, 0.90, low, high, 0.45, varnish)
        for low, high in ((0.54, 0.65), (0.675, 0.785), (0.81, 0.92)):
            z0, z1 = 0.20 + (low - 0.45) * 0.23, 0.20 + (high - 0.45) * 0.23
            m.quad((-0.90, low, z0), (0.90, low, z0), (0.90, high, z1),
                   (-0.90, high, z1), varnish, out=(0, 0, -1), two_sided=True)
        for px in (-0.75, 0.75):
            _ribbon(m, (px, 0, -0.18), (px, 0.45, -0.15),
                    (0.03, 0, 0.028), DARK)
            _ribbon(m, (px, 0, 0.20), (px, 0.92, 0.316),
                    (0.03, 0, 0.028), DARK)
        _panel(m, -0.85, 0.85, 0.39, 0.45, -0.23, varnish * 0.75)
    return _finish(m, x, y, z, yaw_deg)


def picnic_shelter(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    m = Mesh()
    roof = _tint(hexrgb("52736A"), rng)
    gable(m, -2.30, 2.30, -1.90, 1.90, 2.46, 3.20, WOOD, roof, gable_ends=False)
    for px in (-2.04, 2.04):
        for pz in (-1.64, 1.64):
            _post(m, px, pz, 0.125, 2.51, WOOD, far=far)
    if not far:
        m.extend(props.picnic_table())
    return _finish(m, x, y, z, yaw_deg)


def swimming_pool(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Recessed water and light coping. Place y at the surrounding grade."""
    m = Mesh()
    water = _tint(hexrgb("279DC1"), rng)
    coping = hexrgb("DED4BC")
    if far:
        _flat(m, -2.42, 2.42, -4.03, 4.03, 0.021, coping)
    else:
        outer = _rect(-2.42, 2.42, -4.03, 4.03, 0.18)
        base = _rect(-2.42, 2.42, -4.03, 4.03, 0)
        rim = _rect(-2.15, 2.15, -3.76, 3.76, 0.18)
        waterline = _rect(-2.15, 2.15, -3.76, 3.76, 0.027)
        _join(m, outer, rim, coping, [(0, 1, 0)] * 4)
        _join(m, base, outer, coping, OUTWARD)
        _join(m, waterline, rim, hexrgb("5E9FB4"), INWARD)
    _flat(m, -2.15, 2.15, -3.76, 3.76, 0.027, water)
    return _finish(m, x, y, z, yaw_deg)


def screened_lanai(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """Open aluminium screen cage sized to enclose swimming_pool."""
    m = Mesh()
    frame = _tint(hexrgb("E0E3DD"), rng)
    grid = frame * 0.73
    corners = _rect(-2.87, 2.87, -4.50, 4.50, 2.78)
    for i, top in enumerate(corners):
        px, height, pz = top
        next_top = corners[(i + 1) % 4]
        bottom = (px, 0, pz)
        if far:
            m.tri((px - 0.095, 0, pz - 0.065), (px + 0.095, 0, pz + 0.065),
                  top, grid, two_sided=True)
            m.tri((px, height - 0.22, pz), top, next_top, grid, two_sided=True)
        else:
            _ribbon(m, bottom, top, (0.049, 0, 0.041), frame)
            _ribbon(m, top, next_top, (0, 0.075, 0), frame)
            nx, _, nz = next_top
            _ribbon(m, (px, 0.94, pz), (nx, 0.94, nz), (0, 0.022, 0), grid)
            mx, mz = (px + nx) / 2, (pz + nz) / 2
            _ribbon(m, (mx, 0, mz), (mx, height, mz), (0.029, 0, 0.025), grid)
            _ribbon(m, (mx, height, mz), (0, height, 0),
                    (0.035 if mx == 0 else 0, 0, 0.035 if mz == 0 else 0), grid)
    return _finish(m, x, y, z, yaw_deg)


def backyard_fence(x, y, z, yaw_deg=0.0, rng=None, *, variant="wood", far=False):
    """A 2.4 m segment running along local x, in wood or white vinyl."""
    m = Mesh()
    colour, height, boards = {
        "wood": (WOOD, 1.80, 12),
        "vinyl": (WHITE, 1.78, 6),
    }[variant]
    paint = _tint(colour, rng)
    if far:
        _panel(m, -1.20, 1.20, 0.07, height, -0.047, paint)
        _flat(m, -1.20, 1.20, -0.047, 0.065, height, paint)
    else:
        for i in range(boards):
            left, right = -1.20 + 2.40 * i / boards, -1.20 + 2.40 * (i + 1) / boards
            board = _tint(paint, rng, 0.13 if variant == "wood" else 0.035)
            top = height - (0.025 * (i % 3) if variant == "wood" else 0.09)
            _panel(m, left + 0.005, right - 0.005, 0.07, top, -0.047, board)
        for low in (0.27, 1.55):
            _panel(m, -1.20, 1.20, low, low + 0.10, 0.037, paint * 0.82)
            if variant == "vinyl":
                _panel(m, -1.20, 1.20, low, low + 0.10, -0.050, paint * 0.94)
        for px in (-1.13, 1.13):
            _ribbon(m, (px, 0, 0.051), (px, height + 0.05, 0.051),
                    (0.065, 0, 0.045), paint * 0.88)
            _flat(m, px - 0.071, px + 0.071, -0.054, 0.12, height + 0.05, paint)
    return _finish(m, x, y, z, yaw_deg)


def sprinkler_lawn(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """A vivid, mown rectangle raised slightly above level terrain."""
    m = Mesh()
    grass = _tint(hexrgb("60A541"), rng)
    if far:
        _flat(m, -3.15, 3.15, -2.35, 2.35, 0.021, grass)
    else:
        for i in range(6):
            left, right = -3.15 + i * 1.05, -3.15 + (i + 1) * 1.05
            stripe = grass * (1.10 if i % 2 else 0.91)
            _flat(m, left, right, -2.35, 2.35, 0.021, [stripe, stripe, stripe * 0.91, stripe * 0.91])
    return _finish(m, x, y, z, yaw_deg)


def us_flag(x, y, z, yaw_deg=0.0, rng=None, *, far=False):
    """A flag with thirteen stripes and a simplified star field."""
    m = Mesh()
    red = _tint(RED, rng)
    _post(m, 0, 0, 0.058, 5.8, far=far)

    def cloth(u, v):
        return (0.05 + 1.94 * u, 5.24 - 1.08 * v - 0.22 * u * v,
                -0.033 + 0.18 * u)

    def patch(u0, u1, v0, v1, colour):
        m.quad(cloth(u0, v0), cloth(u1, v0), cloth(u1, v1), cloth(u0, v1),
               colour, out=(0, 0, -1), two_sided=True)

    canton = 7 / 13
    if far:
        patch(0.40, 1, 0, canton, red)
        patch(0, 1, canton, 1, WHITE)
    else:
        for i in range(13):
            patch(0.40 if i < 7 else 0, 1, i / 13, (i + 1) / 13,
                  red if i % 2 == 0 else WHITE)
    patch(0, 0.40, 0, canton, BLUE)
    if not far:
        for u, v in ((0.11, 0.13), (0.29, 0.13), (0.20, 0.27), (0.11, 0.40), (0.29, 0.40)):
            points = []
            for du, dv in ((0, -0.036), (-0.018, 0.026), (0.018, 0.026)):
                px, py, pz = cloth(u + du, v + dv)
                points.append((px, py, pz - 0.005))
            m.tri(*points, WHITE, out=(0, 0, -1), two_sided=True)
    return _finish(m, x, y, z, yaw_deg)
