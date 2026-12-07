"""Render avatar poses dumped by tools/avatar/dump_avatar.c into a contact sheet (PIL, painter's sort).

    tools/.venv/bin/python tools/avatar/preview_avatar.py OUT.png  (builds build/dump_avatar first)
Each cell: (label, dump args, view yaw degrees: 0 = from the front, 180 = from behind).
"""
import math, os, subprocess, sys, tempfile
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DUMP = os.path.join(ROOT, "build", "dump_avatar")


def build():
    src = [os.path.join(ROOT, p) for p in ("tools/avatar/dump_avatar.c", "src/world3d/avatar.c", "tests/plat_stub.c")]
    subprocess.check_call(["cc", "-std=c99", "-O1", "-D_POSIX_C_SOURCE=200809L", "-o", DUMP] + src + ["-lm"])


def tris(args):
    with tempfile.NamedTemporaryFile(suffix=".tri", delete=False) as f:
        path = f.name
    subprocess.check_call([DUMP, path] + [str(a) for a in args])
    lines = open(path).read().split("\n")[1:]
    os.unlink(path)
    v = []
    for ln in lines:
        p = ln.split()
        if len(p) == 4:
            c = int(p[3])
            v.append((float(p[0]), float(p[1]), float(p[2]), (c & 255, (c >> 8) & 255, (c >> 16) & 255)))
    return [v[i:i + 3] for i in range(0, len(v) - 2, 3)]


def render(T, yaw, size, pitch=12, scale=None, cy=0.9):
    S = 3
    W, H = size[0] * S, size[1] * S
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):   # sky-to-ground backdrop in the art-bible palette
        t = y / H
        top, hor, gnd = (92, 155, 224), (242, 220, 192), (205, 180, 138)
        if t < 0.72:
            k = t / 0.72
            c = tuple(int(top[i] + (hor[i] - top[i]) * k) for i in range(3))
        else:
            c = gnd
        d.line([(0, y), (W, y)], fill=c)
    a, p = math.radians(yaw), math.radians(pitch)
    sc = (scale or H / 2.3)

    def proj(x, y, z):
        # camera orbits: yaw 0 looks at the face (model faces -z)
        rx = x * math.cos(a) + z * math.sin(a)
        rz = -x * math.sin(a) + z * math.cos(a)
        ry = (y - cy) * math.cos(p) + rz * math.sin(p)
        dz = -(y - cy) * math.sin(p) + rz * math.cos(p)
        return (W / 2 - rx * sc if False else W / 2 + rx * sc * -1, H * 0.55 - ry * sc, dz)
    out = []
    for t in T:
        P = [proj(*q[:3]) for q in t]
        depth = sum(q[2] for q in P) / 3
        out.append((depth, P, t[0][3]))
    out.sort(key=lambda e: e[0])   # far (most -z in view = larger dz toward camera?) handled below
    out.reverse()
    # camera at -z (dz negative = near): draw large dz first
    for depth, P, c in sorted(out, key=lambda e: -e[0]):
        d.polygon([(q[0], q[1]) for q in P], fill=c)
    # contact shadow
    return img.resize(size, Image.LANCZOS)


def sheet(out, cells, cols=4, size=(220, 260)):
    build()
    rows = (len(cells) + cols - 1) // cols
    img = Image.new("RGB", (cols * size[0], rows * (size[1] + 16)), (250, 247, 241))
    d = ImageDraw.Draw(img)
    for i, (label, args, yaw) in enumerate(cells):
        im = render(tris(args), yaw, size)
        x, y = (i % cols) * size[0], (i // cols) * (size[1] + 16)
        img.paste(im, (x, y))
        d.text((x + 6, y + size[1] + 2), label, fill=(40, 36, 34))
    img.save(out)
    print(out)


L = lambda *v: list(v)
DEFAULT = []
if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build/shots/art/avatar_sheet.png")
    looks = {
        "hoodie": L(1, 0, 1, 0, 0, 0, 1, 0, 0),
        "tee+cap": L(3, 1, 0, 1, 1, 2, 0, 2, 3),
        "jacket": L(4, 4, 0, 2, 2, 0, 2, 1, 1),
        "jersey+bun": L(0, 2, 4, 3, 4, 1, 1, 3, 2),
        "long hair": L(5, 4, 3, 1, 3, 0, 0, 0, 4),
    }
    def args(pose, ph, t, look, speed=0, sprint=0, ground=1, vy=0, emote=0, et=0, extra=()):
        return [pose, ph, t, speed, sprint, ground, vy, emote, et] + looks[look] + list(extra)
    cells = [
        ("front: hoodie", args("walk", 0, 0.5, "hoodie"), 20),
        ("back: hoodie + day pack", args("walk", 0, 0.5, "hoodie"), 160),
        ("tee, cap backward", args("walk", 0, 0.5, "tee+cap"), 30),
        ("jacket, curly", args("walk", 0, 0.5, "jacket"), -30),
        ("jersey, bun, cap", args("walk", 0, 0.5, "jersey+bun"), 25),
        ("long hair, shorts", args("walk", 0, 0.5, "long hair"), -20),
        ("walk", args("walk", 1.3, 0.5, "hoodie", speed=1.6), 70),
        ("sprint lean", args("walk", 1.3, 0.5, "hoodie", speed=5.5, sprint=1), 80),
        ("idle: look around", args("walk", 0, 5.4, "hoodie"), 15),
        ("idle: stretch", args("walk", 0, 4 + 8.1 + 1.6, "hoodie"), 15),
        ("idle: check phone", args("walk", 0, 4 + 16.2 + 1.8, "hoodie"), 25),
        ("cheer (avatar_emote)", args("walk", 0, 1.0, "tee+cap", emote=1, et=0.5), 20),
        ("bike", args("ride", 0.8, 0.5, "hoodie"), 75),
        ("bike sprint", args("ride", 0.8, 0.5, "hoodie", sprint=1), 75),
        ("grapple reach", args("hang", 0, 0.5, "jacket", ground=0, extra=["1.2,3.5,-2.0"]), 60),
        ("fall", args("fall", 0, 0.5, "hoodie", ground=0), 20),
    ]
    sheet(out, cells)
