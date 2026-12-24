"""The Turkey-Shaped Alibi: a dog, a ruined Christmas dinner and a suspicious belly.

Draws the picture with its own scanline rasteriser (2x supersampled, box-downsampled)
and writes /output/entry.png with the standard library only. Deterministic.
"""
import math
import os
import struct
import zlib

W = H = 1024
SS = 2
SW, SH = W * SS, H * SS
buf = bytearray(SW * SH * 3)


# ---------------------------------------------------------------- rasteriser
XFORM = None  # optional point transform (used to tilt the dog's head)


def shade_lut(f):
    return bytes(min(255, int(v * f + 0.5)) for v in range(256))


def fill(pts, col, lut=None):
    """Fill a polygon (even-odd) given in 1024-space coordinates.
    With lut, the covered pixels are remapped through it instead (shade or glow)."""
    grad = callable(col)
    rgb = bytes(col) if (col is not None and not grad) else b""
    per_ch = isinstance(lut, tuple)
    if XFORM is not None:
        pts = [XFORM(p) for p in pts]
    edges = []
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        x0 *= SS; y0 *= SS; x1 *= SS; y1 *= SS
        if y0 == y1:
            continue
        if y0 > y1:
            x0, y0, x1, y1 = x1, y1, x0, y0
        r0 = math.ceil(y0 - 0.5)
        r1 = math.ceil(y1 - 0.5)
        if r1 <= r0:
            continue
        dx = (x1 - x0) / (y1 - y0)
        edges.append((r0, r1, x0 + (r0 + 0.5 - y0) * dx, dx))
    if not edges:
        return
    edges.sort()
    row = max(edges[0][0], 0)
    end = min(max(e[1] for e in edges), SH)
    ei = 0
    ne = len(edges)
    active = []
    while row < end:
        while ei < ne and edges[ei][0] <= row:
            active.append(edges[ei])
            ei += 1
        active = [e for e in active if e[1] > row]
        xs = sorted(e[2] + (row - e[0]) * e[3] for e in active)
        base = row * SW * 3
        if grad:
            rgb = bytes(col(row / SS))
        for k in range(0, len(xs) - 1, 2):
            a = math.ceil(xs[k] - 0.5)
            b = math.ceil(xs[k + 1] - 0.5)
            if a < 0:
                a = 0
            if b > SW:
                b = SW
            if b > a:
                if lut is None:
                    buf[base + a * 3:base + b * 3] = rgb * (b - a)
                elif per_ch:
                    for c in range(3):
                        s = slice(base + a * 3 + c, base + b * 3, 3)
                        buf[s] = buf[s].translate(lut[c])
                else:
                    buf[base + a * 3:base + b * 3] = buf[base + a * 3:base + b * 3].translate(lut)
        row += 1


def ellipse_pts(cx, cy, rx, ry, rot=0.0, n=None):
    if n is None:
        n = max(16, int((rx + ry) * 0.9))
    c, s = math.cos(rot), math.sin(rot)
    out = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cx + x * c - y * s, cy + x * s + y * c))
    return out


def spline(ctrl, closed=True, steps=10):
    """Catmull-Rom curve through the control points."""
    pts = []
    n = len(ctrl)
    rng = n if closed else n - 1
    for i in range(rng):
        p0 = ctrl[(i - 1) % n] if closed else ctrl[max(i - 1, 0)]
        p1 = ctrl[i]
        p2 = ctrl[(i + 1) % n] if closed else ctrl[min(i + 1, n - 1)]
        p3 = ctrl[(i + 2) % n] if closed else ctrl[min(i + 2, n - 1)]
        for j in range(steps):
            t = j / steps
            t2, t3 = t * t, t * t * t
            x = 0.5 * (2 * p1[0] + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                       + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * (2 * p1[1] + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                       + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            pts.append((x, y))
    if not closed:
        pts.append(ctrl[-1])
    return pts


def disc(cx, cy, r, col):
    fill(ellipse_pts(cx, cy, r, r, n=max(12, int(r * 1.2))), col)


def stroke(pts, w, col, closed=False):
    """Thick polyline with round joints."""
    r = w / 2
    n = len(pts)
    segs = n if closed else n - 1
    for i in range(segs):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy)
        if L < 1e-9:
            continue
        nx, ny = -dy / L * r, dx / L * r
        fill([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], col)
    for i in range(n):
        disc(pts[i][0], pts[i][1], r, col)


INK = (42, 23, 14)


def shape(pts, col, ow=5, ink=INK):
    """Outlined filled shape: ink rim of width ow outside, then the fill."""
    if ow:
        stroke(pts, ow * 2, ink, closed=True)
    fill(pts, col)


def oval(cx, cy, rx, ry, col, rot=0.0, ow=5):
    shape(ellipse_pts(cx, cy, rx, ry, rot), col, ow)


def rect(x0, y0, x1, y1, col):
    fill([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], col)


# ---------------------------------------------------------------- painting helpers
class Rng:
    """Small deterministic LCG, so two runs draw the same strokes."""
    def __init__(self, seed):
        self.s = seed & 0xFFFFFFFF

    def r(self):
        self.s = (self.s * 1664525 + 1013904223) & 0xFFFFFFFF
        return self.s / 4294967296.0

    def u(self, a, b):
        return a + (b - a) * self.r()


def lerp(a, b, t):
    return tuple(int(x + (y - x) * t + 0.5) for x, y in zip(a, b))


def ramp(cols, t):
    """Piecewise colour ramp over a list of colours, t in 0..1."""
    t = min(max(t, 0.0), 1.0) * (len(cols) - 1)
    i = min(int(t), len(cols) - 2)
    return lerp(cols[i], cols[i + 1], t - i)


_LUTS = {}


def screen_lut(col, a):
    """Per-channel LUT: screen-blend toward col by a (light, glow)."""
    key = ("s", col, round(a, 4))
    if key not in _LUTS:
        _LUTS[key] = tuple(bytes(min(255, int(255 - (255 - v) * (1 - a * c / 255) + 0.5)) for v in range(256))
                           for c in col)
    return _LUTS[key]


def mix_lut(col, a):
    """Per-channel LUT: blend toward col by a (tinted shadow, translucent wash)."""
    key = ("m", col, round(a, 4))
    if key not in _LUTS:
        _LUTS[key] = tuple(bytes(int(v + (c - v) * a + 0.5) for v in range(256)) for c in col)
    return _LUTS[key]


def centroid(pts):
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def scaled(pts, f, cx, cy, ox=0.0, oy=0.0):
    return [(cx + ox + (x - cx) * f, cy + oy + (y - cy) * f) for x, y in pts]


def shaded(pts, cols, hot=(-0.3, -0.35), n=16, fmin=0.22, c=None):
    """Painted volume: nested fills from the rim (cols[0], shadow) to a hot spot offset toward
    the light (cols[-1]). hot is in units of the shape's half size."""
    cx, cy = c or centroid(pts)
    rx = max(abs(x - cx) for x, _ in pts)
    ry = max(abs(y - cy) for _, y in pts)
    n = max(n, int(max(rx, ry) * (1 - fmin) / 3))        # enough rings that no band shows
    lim = 0.85 * (1 - fmin)                               # keep the hot spot inside the shape
    hot = (max(-lim, min(lim, hot[0])), max(-lim, min(lim, hot[1])))
    for k in range(n + 1):
        t = k / n
        f = 1 - t * (1 - fmin)
        fill(scaled(pts, f, cx, cy, hot[0] * rx * t, hot[1] * ry * t), ramp(cols, t ** 0.8))


def ring(outer, inner):
    """One even-odd polygon covering outer minus inner (the bridge edges cancel)."""
    return outer + [outer[0], inner[0]] + inner[1:] + [inner[0]]


def soft(pts, lut_fn, col, strength, grow=18, n=8, c=None):
    """Wash a shape at full strength, fading to nothing over `grow` px outside it.
    Each pixel is touched once, so faint washes do not round away."""
    cx, cy = c or centroid(pts)
    r = max(math.hypot(x - cx, y - cy) for x, y in pts) or 1
    n = max(n, int(grow / 2))
    fill(pts, None, lut_fn(col, strength))
    prev = pts
    for k in range(1, n + 1):
        cur = scaled(pts, 1 + grow * k / n / r, cx, cy)
        fill(ring(cur, prev), None, lut_fn(col, strength * (1 - (k - 0.5) / n)))
        prev = cur


def glow(cx, cy, r, col, strength, n=12, ry=None):
    """Radial light, strongest at the centre, smooth falloff; each pixel touched once."""
    ry = ry or r
    n = max(n, int(max(r, ry) / 6))
    npts = max(24, int((r + ry) * 0.6))
    prev = None
    for k in range(n):
        f = 1 - k / n
        cur = ellipse_pts(cx, cy, r * f, ry * f, n=npts)
        if prev is not None:
            u = 1 - (k - 0.5) / n
            fill(ring(prev, cur), None, screen_lut(col, strength * (1 - u) ** 2))
        prev = cur
    fill(prev, None, screen_lut(col, strength * (1 - 0.5 / n) ** 2))


def sample(x, y):
    xi = min(max(int(x * SS), 0), SW - 1)
    yi = min(max(int(y * SS), 0), SH - 1)
    i = (yi * SW + xi) * 3
    return buf[i], buf[i + 1], buf[i + 2]


def tone(c, f):
    return tuple(min(255, int(v * f)) for v in c)


def fur(pts, rng, n_in=300, ln=16, flow=math.pi / 2, edge=True, w=3.2, fmax=0.95, c=None):
    """Short strokes in the colour already painted under them, lighter and darker by turns:
    fur along the forms, and tufts breaking the outline."""
    cx, cy = c or centroid(pts)
    n = len(pts)
    for _ in range(n_in):
        p = pts[int(rng.r() * n)]
        f = rng.u(0.15, fmax)
        x, y = cx + (p[0] - cx) * f, cy + (p[1] - cy) * f
        ox, oy = p[0] - cx, p[1] - cy
        d = math.hypot(ox, oy) or 1
        a = math.atan2(0.45 * oy / d + 0.55 * math.sin(flow), 0.45 * ox / d + 0.55 * math.cos(flow))
        a += rng.u(-0.35, 0.35)
        hair(x, y, a, ln * rng.u(0.7, 1.3), w, tone(sample(x, y), rng.u(0.84, 1.14)))
    if edge:
        for i in range(0, n, 1):
            x0, y0 = pts[i]
            ox, oy = x0 - cx, y0 - cy
            d = math.hypot(ox, oy) or 1
            ux, uy = ox / d, oy / d
            bx, by = x0 - ux * ln * 0.9, y0 - uy * ln * 0.9
            a = math.atan2(0.75 * uy + 0.25 * math.sin(flow), 0.75 * ux + 0.25 * math.cos(flow)) + rng.u(-0.3, 0.3)
            hair(bx, by, a, ln * rng.u(1.1, 1.7), w * 1.3, tone(sample(bx, by), rng.u(0.9, 1.05)))


def hair(x, y, ang, ln, w, col):
    """One tapered fur stroke."""
    ux, uy = math.cos(ang), math.sin(ang)
    px, py = -uy * w / 2, ux * w / 2
    fill([(x + px, y + py), (x + ux * ln, y + uy * ln), (x - px, y - py)], col)


# ---------------------------------------------------------------- output
def downsample():
    """2x2 box filter via packed big-integer lane arithmetic."""
    out = bytearray(W * H * 3)
    rowb = SW * 3
    nb = W  # lanes per channel per output row
    rnd = int.from_bytes(b"\x00\x02" * nb, "big")
    wide = bytearray(nb * 2)
    for y in range(H):
        r0 = buf[(2 * y) * rowb:(2 * y + 1) * rowb]
        r1 = buf[(2 * y + 1) * rowb:(2 * y + 2) * rowb]
        orow = bytearray(W * 3)
        for c in range(3):
            tot = rnd
            for src in (r0[c::6], r0[c + 3::6], r1[c::6], r1[c + 3::6]):
                wide[1::2] = src
                tot += int.from_bytes(wide, "big")
            tot >>= 2
            orow[c::3] = tot.to_bytes(nb * 2, "big")[1::2]
        out[y * W * 3:(y + 1) * W * 3] = orow
    return out


def _diff(cur, prev):
    """Bytewise (cur - prev) mod 256, via 16-bit lanes in one big integer."""
    n = len(cur)
    wa = bytearray(2 * n)
    wb = bytearray(2 * n)
    wa[1::2] = cur
    wb[1::2] = prev
    d = int.from_bytes(wa, "big") + int.from_bytes(b"\x01\x00" * n, "big") - int.from_bytes(wb, "big")
    return d.to_bytes(2 * n, "big")[1::2]


def write_png(path, rgb):
    stride = W * 3
    rows = [bytes(rgb[y * stride:(y + 1) * stride]) for y in range(H)]
    zero = bytes(stride)
    best = None
    for ftype in (0, 1, 2):        # none, Sub and Up; keep whichever compresses smallest
        raw = bytearray()
        for y in range(H):
            cur = rows[y]
            raw.append(ftype)
            if ftype == 0:
                raw += cur
                continue
            prev = (b"\x00\x00\x00" + cur[:-3]) if ftype == 1 else (rows[y - 1] if y else zero)
            raw += _diff(cur, prev)
        z = zlib.compress(bytes(raw), 9)
        if best is None or len(z) < len(best):
            best = z

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", best)
    png += chunk(b"IEND", b"")
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(png)
    os.replace(tmp, path)


# ---------------------------------------------------------------- scene
WALL = (29, 58, 44)
FLOOR = (59, 36, 22)
LIT = (238, 194, 124)
FUR = (204, 128, 62)
FUR_L = (232, 170, 104)   # stretched belly fur
FUR_D = (156, 92, 42)
FUR_S = (182, 110, 50)
CREAM = (246, 228, 194)
RED = (184, 30, 40)
GOLD = (232, 182, 54)


TABLE_Y = 600          # back edge of the tablecloth
WARM = (255, 196, 120)


def room():
    """Dim wine-red dining room, a blurred tree with bokeh lights behind, warm light from the left."""
    rect(0, 0, W, TABLE_Y + 4, lambda y: ramp([(52, 26, 34), (66, 30, 36), (40, 20, 26)], y / TABLE_Y))
    # wainscot rail
    rect(0, 440, W, 452, (34, 16, 20))
    rect(0, 452, W, TABLE_Y + 4, (46, 22, 28))
    # out-of-focus tree, back right
    tree = spline([(860, 20), (930, 160), (905, 170), (990, 310), (960, 318), (1060, 470), (1060, 600),
                   (690, 600), (700, 470), (760, 330), (735, 320), (800, 180), (780, 170)])
    fill(tree, (26, 52, 40))
    shaded(tree, [(22, 44, 34), (34, 72, 52), (46, 92, 62)], hot=(-0.3, 0.1), n=10, fmin=0.4)
    soft(tree, mix_lut, (52, 28, 34), 0.35, grow=30, n=6)
    r = Rng(7)
    bok = [(255, 190, 90), (255, 110, 80), (255, 230, 150), (120, 200, 255), (255, 150, 60)]
    for i in range(26):
        t = r.r()
        y = 60 + t * 520
        half = 30 + t * 210
        x = 880 + r.u(-half, half) * 0.95
        col = bok[i % len(bok)]
        rr = r.u(10, 20)
        glow(x, y, rr * 2.6, col, 0.35, n=6)
        fill(ellipse_pts(x, y, rr, rr), None, screen_lut(col, 0.55))
    # a garland of soft lights along the top
    wire = spline([(-20, 40), (200, 92), (420, 50), (640, 96), (860, 46), (1044, 84)], closed=False, steps=16)
    for i in range(3, len(wire) - 1, 9):
        x, y = wire[i]
        col = bok[(i // 9) % 4]
        glow(x, y + 10, 34, col, 0.4, n=6)
        fill(ellipse_pts(x, y + 10, 8, 8), None, screen_lut(col, 0.8))
    # warm light spilling in from the left (the door has just opened)
    glow(-60, 330, 640, WARM, 0.32, n=14, ry=520)


WOOD = (164, 104, 58)
WOOD_D = (112, 66, 34)
GRAVY_HI = (168, 104, 52)
RED_D = (130, 18, 28)
GREEN = (46, 140, 64)
GREEN_D = (24, 92, 42)
BERRY = (214, 30, 36)
WHITE = (250, 247, 238)


def lights():
    wire = spline([(-20, 30), (180, 78), (380, 40), (600, 82), (820, 36), (1044, 72)], closed=False, steps=16)
    stroke(wire, 5, (20, 30, 22))
    cols = [(255, 70, 60), (255, 214, 70), (90, 220, 110), (90, 170, 255)]
    for i in range(1, len(wire) - 1, 7):
        x, y = wire[i]
        col = cols[(i // 7) % 4]
        disc(x, y + 20, 22, tuple(int(c * 0.35 + w * 0.65) for c, w in zip(col, WALL)))
        oval(x, y + 18, 9, 14, col, ow=3)


def wreath():
    x, y = 170, 250
    stroke(ellipse_pts(x, y, 78, 78), 52, INK, closed=True)
    stroke(ellipse_pts(x, y, 78, 78), 40, GREEN_D, closed=True)
    for i in range(14):
        t = 2 * math.pi * i / 14
        oval(x + 78 * math.cos(t), y + 78 * math.sin(t), 20, 12, GREEN, rot=t + 1.2, ow=0)
    for i in range(5):
        t = 2 * math.pi * i / 5 + 0.4
        disc(x + 80 * math.cos(t), y + 80 * math.sin(t), 9, BERRY)
    shape([(x, y + 78), (x - 46, y + 56), (x - 46, y + 100)], BERRY, 4)
    shape([(x, y + 78), (x + 46, y + 56), (x + 46, y + 100)], BERRY, 4)
    disc(x, y + 78, 12, RED_D)


def holly(x, y, s=1.0):
    for d in (-1, 1):
        leaf = spline([(x, y), (x + d * 18 * s, y - 14 * s), (x + d * 36 * s, y - 10 * s), (x + d * 52 * s, y - 20 * s),
                       (x + d * 46 * s, y + 2 * s), (x + d * 30 * s, y + 8 * s), (x + d * 14 * s, y + 6 * s)])
        shape(leaf, GREEN, 4)
    for bx, by in ((-8, -6), (8, -6), (0, 6)):
        disc(x + bx * s, y + by * s, 9 * s, INK)
        disc(x + bx * s, y + by * s, 7 * s, BERRY)


LINEN = [(196, 180, 162), (232, 220, 202), (250, 244, 232)]


def table():
    """White linen cloth from the back edge to the bottom of the frame, lit from the left."""
    rect(0, TABLE_Y, W, H, lambda y: ramp(LINEN[1:], (y - TABLE_Y) / (H - TABLE_Y)))
    # back edge: a thin shadowed fold where the cloth turns down behind
    rect(0, TABLE_Y, W, TABLE_Y + 6, (170, 150, 132))
    # light from the left, falling off to the right and to the corners
    glow(80, 780, 620, WARM, 0.28, n=12, ry=360)
    fill([(1024, TABLE_Y), (1024, H), (640, H), (900, TABLE_Y)], None, mix_lut((120, 96, 92), 0.10))
    fill([(1024, TABLE_Y), (1024, H), (820, H), (980, TABLE_Y)], None, mix_lut((120, 96, 92), 0.10))


BONE = [(150, 124, 92), (226, 208, 176), (255, 246, 226)]
SHADOW = (60, 30, 24)
PX, PY = 512, 850      # platter centre


CRAN = [(96, 4, 20), (176, 14, 40), (226, 60, 80)]


def sauce_blob(x, y, rx, ry, rot=0.0):
    """A glossy dollop of cranberry sauce: lumpy, shaded, with a wet highlight."""
    pts = lumpy(x, y, rx, ry, int(x * 7 + y), k=0.12)
    if rot:
        c, s = math.cos(rot), math.sin(rot)
        pts = [(x + (px - x) * c - (py - y) * s, y + (px - x) * s + (py - y) * c) for px, py in pts]
    soft(pts, mix_lut, CRAN[1], 0.82, grow=max(4, rx * 0.3))
    soft(scaled(pts, 0.55, x, y, rx * 0.15, ry * 0.2), mix_lut, CRAN[0], 0.35, grow=3)
    fill(ellipse_pts(x - rx * 0.35, y - ry * 0.4, max(2, rx * 0.22), max(1.5, ry * 0.14), -0.3), (255, 200, 208))


def bone_stroke(pts, w):
    stroke(pts, w + 8, INK)
    stroke(pts, w, BONE[1])
    stroke([(x - w * 0.18, y - w * 0.18) for x, y in pts], w * 0.4, BONE[2])


def platter():
    """The stripped bird: a bare rib cage on a gold-rimmed platter, centre front."""
    rim = ellipse_pts(PX, PY, 318, 124)
    soft(ellipse_pts(PX + 14, PY + 18, 318, 124), mix_lut, SHADOW, 0.45, grow=26, n=8)
    stroke(rim, 8, INK, closed=True)
    shaded(rim, [(140, 92, 26), (214, 164, 58), (255, 228, 140)], hot=(-0.35, -0.6), n=12, fmin=0.8)
    plate = ellipse_pts(PX, PY + 2, 284, 106)
    shaded(plate, [(196, 186, 170), (240, 234, 222), (255, 253, 248)], hot=(-0.35, -0.4), n=12, fmin=0.4)
    # grease and gravy smears where the bird was
    for cx, cy, rx, ry, a in ((PX - 60, PY + 20, 150, 50, 0.45), (PX + 90, PY + 10, 110, 40, 0.35),
                              (PX - 170, PY - 10, 60, 22, 0.4)):
        soft(ellipse_pts(cx, cy, rx, ry), mix_lut, (150, 92, 40), a, grow=10, n=5)
    # what is left of the turkey: two bare drumstick bones, a browned base, a dark empty hollow
    cx, cy = PX, PY - 34
    for side in (-1, 1):
        a = math.radians(52)
        ux, uy = side * math.sin(a), -math.cos(a)
        b0 = (cx + side * 150, cy + 20)
        b1 = (b0[0] + ux * 120, b0[1] + uy * 120)
        bone_stroke([b0, b1], 22)
        px_, py_ = -uy, ux
        for k in (-1, 1):
            kx, ky = b1[0] + ux * 6 + px_ * k * 13, b1[1] + uy * 6 + py_ * k * 13
            stroke(ellipse_pts(kx, ky, 17, 17), 8, INK, closed=True)
        for k in (-1, 1):
            kx, ky = b1[0] + ux * 6 + px_ * k * 13, b1[1] + uy * 6 + py_ * k * 13
            shaded(ellipse_pts(kx, ky, 17, 17), BONE, hot=(-0.4, -0.4), n=6)
    base = ellipse_pts(cx, cy + 34, 196, 70)
    stroke(base, 8, INK, closed=True)
    shaded(base, [(70, 32, 16), (138, 74, 34), (182, 112, 56)], hot=(-0.3, -0.5))
    hollow = spline([(cx - 160, cy + 36), (cx - 130, cy - 60), (cx, cy - 104), (cx + 130, cy - 60),
                     (cx + 160, cy + 36), (cx, cy + 64)])
    shaded(hollow, [(30, 12, 8), (58, 24, 14), (84, 40, 22)], hot=(0, 0.5), n=10)
    # ribs: a cage of arches from the keel down to the base, splaying outwards
    for i in range(-4, 5):
        u = i / 4.5
        top = (cx + u * 70, cy - 100 + u * u * 40)
        mid = (cx + u * 150, cy - 40 + u * u * 26)
        bot = (cx + u * 172, cy + 44)
        bone_stroke(spline([top, mid, bot], closed=False, steps=8), 15)
    # breastbone keel arching over the top, and the wishbone in front
    bone_stroke(spline([(cx - 90, cy - 86), (cx, cy - 110), (cx + 90, cy - 86)], closed=False, steps=8), 20)
    bone_stroke([(cx - 30, cy - 46), (cx, cy + 6), (cx + 30, cy - 46)], 10)
    # a couple of scraps of meat still clinging on
    for sx, sy, rr in ((cx - 120, cy + 40, 16), (cx + 128, cy + 30, 13), (cx + 40, cy - 92, 10)):
        oval(sx, sy, rr, rr * 0.7, (150, 82, 40), ow=3)


def pudding():
    x, y = 66, 425
    shape(spline([(x - 58, y + 40), (x - 50, y - 15), (x, y - 40), (x + 50, y - 15), (x + 58, y + 40)]),
          (84, 40, 22), 6)
    shape(spline([(x - 44, y - 16), (x, y - 38), (x + 44, y - 16), (x + 30, y), (x + 18, y - 8), (x + 2, y + 6),
                  (x - 14, y - 8), (x - 32, y + 2)]), WHITE, 4)
    oval(x, y + 44, 66, 12, GOLD, ow=5)
    holly(x, y - 40, 0.9)


def gravy_spill():
    # tipped gravy boat on the bare wood, gravy across the top and over the edge
    pool = spline([(105, 545), (150, 532), (180, 548), (190, 585), (85, 590), (73, 565)])
    stroke(pool, 8, INK, closed=True)
    # short fat drips down the apron
    for x0, ln in ((100, 44), (140, 70), (178, 38)):
        d = spline([(x0 - 15, 584), (x0 + 15, 584), (x0 + 12, 584 + ln), (x0, 596 + ln), (x0 - 12, 584 + ln)])
        stroke(d, 8, INK, closed=True)
        fill(d, GRAVY)
        stroke([(x0 - 5, 594), (x0 - 5, 578 + ln)], 4, GRAVY_HI)
    fill(pool, GRAVY)
    stroke(spline([(110, 552), (140, 545), (165, 556)], closed=False), 5, GRAVY_HI)
    # the gravy boat, knocked on its side, mouth towards us, spout pointing right
    bx = -48
    boat = spline([(40 + bx + 20, 520), (90 + bx, 500), (150 + bx, 506), (190 + bx, 520), (215 + bx, 512),
                   (205 + bx, 538), (175 + bx, 562), (110 + bx, 572), (55 + bx + 20, 560)])
    shape(boat, WHITE, 6)
    oval(150 + bx, 538, 30, 22, GRAVY, rot=-0.2, ow=4)          # its open mouth, still full
    stroke([(70 + bx + 10, 540), (140 + bx, 556)], 4, GOLD)


def cracker():
    # two halves on the lit floor, pulled apart, the torn ends facing each other
    for x0, y0, d in ((215, 975, -1), (395, 990, 1)):
        y1 = y0 + 36
        shape([(x0 - 50, y0), (x0 + 50, y0), (x0 + 50, y1), (x0 - 50, y1)], BERRY, 5)
        stroke([(x0 - 16, y0 + 3), (x0 - 16, y1 - 3)], 9, GOLD)
        stroke([(x0 + 16, y0 + 3), (x0 + 16, y1 - 3)], 9, GOLD)
        oe = x0 + d * 50       # pinched outer end
        shape([(oe, y0 + 6), (oe + d * 30, y0 - 8), (oe + d * 30, y1 + 8), (oe, y1 - 6)], BERRY, 5)
        te = x0 - d * 50       # torn zigzag end
        zig = [(te - d * (12 if k % 2 else 2), y0 + k * 6) for k in range(7)]
        stroke(zig, 5, INK)
        fill([(te + d * 4, y0)] + zig + [(te + d * 4, y1)], BERRY)


def turkey_parts(cx, cy, s=1.0):
    """Polygons whose union is a roast-turkey silhouette: plump body, two drumsticks up and out."""
    parts = []
    # plump body, a little wider at the bottom
    body = spline([(cx, cy - 105 * s), (cx + 120 * s, cy - 92 * s), (cx + 200 * s, cy + 5 * s),
                   (cx + 160 * s, cy + 105 * s), (cx, cy + 128 * s), (cx - 160 * s, cy + 105 * s),
                   (cx - 200 * s, cy + 5 * s), (cx - 120 * s, cy - 92 * s)])
    parts.append(body)
    knobs = []
    for side in (-1, 1):
        a = math.radians(48)
        ux, uy = side * math.sin(a), -math.cos(a)      # along the drumstick, up and out
        px, py = -uy, ux                                # across it
        bx, by = cx + side * 108 * s, cy - 25 * s       # where it joins the body
        meat = ellipse_pts(bx + ux * 50 * s, by + uy * 50 * s, 88 * s, 60 * s, math.atan2(uy, ux))
        parts.append(meat)
        # narrow shank
        sx0, sy0 = bx + ux * 118 * s, by + uy * 118 * s
        sx1, sy1 = bx + ux * 172 * s, by + uy * 172 * s
        w0, w1 = 28 * s, 16 * s
        parts.append([(sx0 + px * w0, sy0 + py * w0), (sx1 + px * w1, sy1 + py * w1),
                      (sx1 - px * w1, sy1 - py * w1), (sx0 - px * w0, sy0 - py * w0)])
        # knuckle: two round bumps at the end
        kx, ky = bx + ux * 188 * s, by + uy * 188 * s
        for k in (-1, 1):
            knobs.append(ellipse_pts(kx + px * k * 14 * s, ky + py * k * 14 * s, 19 * s, 19 * s))
    return parts, knobs


def turkey_flat(cx, cy, s, col):
    parts, knobs = turkey_parts(cx, cy, s)
    for p in parts + knobs:
        fill(p, col)


LEG_TOP = 560
HEAD_S = 1.32          # big head: reads as a dog, and the face survives shrinking
NECK = (700, 522)      # where the chin sits on the chest
NOSE = (34, 22, 18)
GRAVY = (88, 44, 16)


def turkey_belly(cx, cy, s, chest, haunches):
    """One body: chest, haunches and a belly in the dog's own fur, swollen into a roast-turkey shape.
    A single ink outline runs round the union; no line where chest meets belly."""
    parts, knobs = turkey_parts(cx, cy, s)
    for p in parts + knobs + haunches + [chest]:
        stroke(p, 14, INK, closed=True)
    fill(haunches[0], FUR_S)            # far haunch, away from the door
    fill(haunches[1], FUR)
    fill(chest, FUR)
    for p in parts + knobs:
        fill(p, FUR)
    # stretched fur: lighter in the middle, echoing the bird's body
    fill([(cx + (x - cx) * 0.74, cy - 12 * s + (y - cy) * 0.74) for x, y in parts[0]], FUR_L)
    for k in knobs:
        fill([(x, y) for x, y in k], FUR_L)
    # roundness: a shaded lower crescent on the body
    fill(spline([(cx - 185 * s, cy + 30 * s), (cx, cy + 92 * s), (cx + 185 * s, cy + 30 * s),
                 (cx + 155 * s, cy + 102 * s), (cx, cy + 127 * s), (cx - 155 * s, cy + 102 * s)]), FUR_S)
    # creases: the inner arc of each drumstick lobe
    for side in (-1, 1):
        a = math.radians(48)
        ux, uy = side * math.sin(a), -math.cos(a)
        bx, by = cx + side * 108 * s, cy - 25 * s
        mx, my = bx + ux * 50 * s, by + uy * 50 * s
        rot = math.atan2(uy, ux)
        c, sn = math.cos(rot), math.sin(rot)
        arc = []
        for d in range(115, 250, 9) if side > 0 else range(110, 246, 9):
            t = math.radians(d)
            x, y = 88 * s * math.cos(t), 60 * s * math.sin(t)
            arc.append((mx + x * c - y * sn, my + x * sn + y * c))
        stroke(arc, 7, INK)


WINE = [(70, 0, 14), (130, 8, 30), (196, 40, 66)]
CERAMIC = [(176, 170, 162), (236, 232, 224), (255, 254, 250)]
GRAVY3 = [(60, 28, 10), (112, 60, 24), (168, 108, 56)]


def lumpy(x, y, rx, ry, seed, k=0.22, n=36):
    r = Rng(seed)
    ph = [r.u(0, 6.28) for _ in range(3)]
    return [(x + rx * (1 + k * (0.5 * math.sin(3 * t + ph[0]) + 0.3 * math.sin(5 * t + ph[1])
                                 + 0.2 * math.sin(7 * t + ph[2]))) * math.cos(t),
             y + ry * (1 + k * (0.5 * math.sin(3 * t + ph[0]) + 0.3 * math.sin(5 * t + ph[1])
                                 + 0.2 * math.sin(7 * t + ph[2]))) * math.sin(t))
            for t in (2 * math.pi * i / n for i in range(n))]


def pool(pts, cols):
    soft(pts, mix_lut, cols[0], 0.3, grow=6)
    shaded(pts, cols, hot=(-0.35, -0.5), fmin=0.3)
    cx, cy = centroid(pts)
    rx = max(abs(x - cx) for x, _ in pts)
    fill(ellipse_pts(cx - rx * 0.3, cy - 6, rx * 0.25, 4, -0.05), lerp(cols[2], (255, 255, 255), 0.5))


def paw_print(x, y, ang, a=0.8, s=1.0):
    ux, uy = math.cos(ang), math.sin(ang)
    lut = mix_lut(CRAN[1], a)
    # heel pad: wider across the direction of travel, three-lobed at the back
    px, py = -uy, ux
    pad = spline([(x + ux * 9 * s + px * 15 * s, y + uy * 9 * s + py * 15 * s),
                  (x + ux * 11 * s, y + uy * 11 * s),
                  (x + ux * 9 * s - px * 15 * s, y + uy * 9 * s - py * 15 * s),
                  (x - ux * 8 * s - px * 14 * s, y - uy * 8 * s - py * 14 * s),
                  (x - ux * 12 * s, y - uy * 12 * s),
                  (x - ux * 8 * s + px * 14 * s, y - uy * 8 * s + py * 14 * s)], steps=6)
    fill(pad, None, lut)
    for off, fwd in ((-1.55, 0.95), (-0.55, 1.35), (0.55, 1.35), (1.55, 0.95)):
        tx = x + ux * 20 * s * fwd + px * 11 * s * off
        ty = y + uy * 20 * s * fwd + py * 11 * s * off
        fill(ellipse_pts(tx, ty, 6.5 * s, 5 * s, ang), None, lut)


def candles():
    """Two tall candles at the back left: the warm key light and a glow on the wall."""
    for x, top in ((70, 430), (156, 470)):
        glow(x, top - 34, 190, WARM, 0.55)
    for x, top in ((70, 430), (156, 470)):
        soft([(x - 30, TABLE_Y + 6), (x + 30, TABLE_Y + 6), (x + 30, TABLE_Y + 16), (x - 30, TABLE_Y + 16)],
             mix_lut, SHADOW, 0.4, grow=8)
        body = [(x - 17, top), (x + 17, top), (x + 17, TABLE_Y - 18), (x - 17, TABLE_Y - 18)]
        painted(body, [(120, 10, 24), (190, 30, 44), (240, 110, 110)], ow=4, hot=(-0.6, 0), fmin=0.4)
        fill(spline([(x - 14, top + 2), (x - 6, top + 10), (x - 8, top + 34), (x - 13, top + 40)]), (150, 14, 30))
        holder = spline([(x - 34, TABLE_Y + 8), (x - 24, TABLE_Y - 24), (x + 24, TABLE_Y - 24), (x + 34, TABLE_Y + 8)])
        painted(holder, [(110, 70, 20), (200, 150, 60), (255, 226, 140)], ow=4, hot=(-0.5, -0.3))
        stroke([(x, top), (x, top - 10)], 3, INK)
        flame = spline([(x, top - 64), (x + 11, top - 26), (x + 6, top - 8), (x - 6, top - 8), (x - 11, top - 26)])
        glow(x, top - 28, 46, (255, 220, 150), 0.8)
        fill(flame, (255, 196, 80))
        fill(scaled(flame, 0.55, x, top - 18, 0, 4), (255, 248, 214))


def vignette():
    """Darken toward the corners so the lit dog and dinner carry the picture."""
    prev = None
    n = 40
    for k in range(n + 1):
        t = k / n
        cur = ellipse_pts(512, 540, 470 + t * 420, 450 + t * 420, n=160)
        if prev is not None:
            fill(ring(cur, prev), None, mix_lut((24, 10, 14), 0.62 * t ** 1.3))
        prev = cur
    fill(ring([(-10, -10), (W + 10, -10), (W + 10, H + 10), (-10, H + 10)], prev), None, mix_lut((24, 10, 14), 0.62))


def mess():
    """The wreckage around the platter: spills, the knocked-over things and red paw prints."""
    r = Rng(31)
    # wine glass knocked over on the right, its wine across the cloth
    pool(lumpy(860, 770, 150, 62, 3), WINE)
    gx, gy = 850, 690
    glass_bowl = spline([(gx - 70, gy - 36), (gx - 10, gy - 48), (gx + 30, gy - 30), (gx + 30, gy + 30),
                         (gx - 10, gy + 48), (gx - 70, gy + 36)])
    stroke(glass_bowl, 6, (90, 70, 70), closed=True)
    fill(glass_bowl, None, mix_lut((255, 250, 245), 0.35))
    fill(ellipse_pts(gx + 30, gy, 14, 30), None, mix_lut(WINE[1], 0.6))
    stroke([(gx - 70, gy), (gx - 150, gy - 6)], 10, (210, 205, 200))
    stroke([(gx - 154, gy - 40), (gx - 148, gy + 34)], 10, (210, 205, 200))
    stroke([(gx - 50, gy - 26), (gx - 6, gy - 34)], 5, (255, 255, 255))
    # gravy boat on its side on the left, gravy everywhere
    pool(lumpy(190, 750, 150, 54, 5), GRAVY3)
    # the boat lies on its side: foot to the left, open mouth facing us, spout to the right, handle on top
    stroke(spline([(120, 664), (140, 626), (184, 622), (196, 650)], closed=False), 22, INK)
    stroke(spline([(120, 664), (140, 626), (184, 622), (196, 650)], closed=False), 12, CERAMIC[1])
    boat = spline([(60, 690), (100, 656), (190, 650), (250, 662), (306, 648), (290, 680), (250, 712), (150, 728),
                   (84, 720)])
    painted(boat, CERAMIC, ow=5, hot=(-0.3, -0.5))
    mouth = spline([(130, 690), (190, 672), (262, 674), (250, 700), (180, 712), (128, 706)])
    shaded(mouth, GRAVY3, hot=(0.2, 0.5), n=8)
    foot = ellipse_pts(54, 700, 14, 26, 0.1)
    painted(foot, CERAMIC, ow=4, hot=(-0.3, -0.4), n=6)
    stroke(spline([(90, 714), (160, 722), (240, 708)], closed=False), 4, (214, 170, 60))
    # gravy still running out of the spout
    run = spline([(296, 662), (320, 690), (330, 730), (300, 760), (262, 750), (276, 712)])
    shaded(run, GRAVY3, hot=(-0.3, -0.4), n=8)
    # cranberry sauce bowl tipped at the front left, sauce slopped out
    pool(lumpy(220, 950, 120, 44, 9), CRAN)
    for sx, sy, rx, ry in ((170, 930, 26, 16), (250, 960, 30, 14), (300, 935, 18, 10)):
        sauce_blob(sx, sy, rx, ry)
    bowl = spline([(40, 900), (120, 880), (150, 940), (130, 1000), (50, 1012), (20, 960)])
    painted(bowl, CERAMIC, ow=5, hot=(-0.3, -0.5))
    fill(ellipse_pts(132, 942, 20, 54, 0.1), CRAN[0])
    # red paw prints: out of the cranberry, round the platter and back to the dog
    trail = [(930, 990, -2.0), (880, 920, -2.4), (960, 870, -2.0), (930, 830, -2.6),
             (60, 830, -1.2), (120, 780, -0.9), (60, 700, -1.3),
             (470, 668, -0.2), (560, 646, 0.1), (640, 670, -0.2), (740, 644, 0.2)]
    for i, (x, y, a) in enumerate(trail):
        paw_print(x, y, a, a=0.82 - 0.04 * (i % 4), s=1.45)
    # peas, sprouts and crumbs flung about
    for _ in range(26):
        x, y = r.u(40, 990), r.u(640, 1010)
        if (x - PX) ** 2 / 330 ** 2 + (y - PY) ** 2 / 136 ** 2 < 1:
            continue
        rr = r.u(5, 7.5)
        soft(ellipse_pts(x + 2, y + 4, rr, rr * 0.6), mix_lut, SHADOW, 0.35, grow=4)
        stroke(ellipse_pts(x, y, rr, rr), 3, (30, 60, 20), closed=True)
        shaded(ellipse_pts(x, y, rr, rr), [(40, 96, 30), (92, 170, 60), (180, 230, 130)], hot=(-0.4, -0.4), n=5)
    for _ in range(40):
        x, y = r.u(30, 1000), r.u(630, 1015)
        disc(x, y, r.u(2, 4.5), (150, 96, 50))


def paws():
    """One paw flat on the cloth, sticky with sauce."""
    x, y = 320, 650
    soft(ellipse_pts(x + 6, y + 30, 80, 18), mix_lut, SHADOW, 0.45, grow=14)
    leg = spline([(x - 60, TABLE_Y - 70), (x + 30, TABLE_Y - 74), (x + 48, y - 20), (x - 44, y - 20)])
    painted(leg, FUR3, ow=6, hot=(-0.45, -0.3), fmin=0.3)
    fur(leg, Rng(501), n_in=160, ln=16, flow=math.pi / 2 + 0.1)
    p = spline([(x - 70, y + 4), (x - 56, y - 30), (x, y - 40), (x + 56, y - 30), (x + 70, y + 4),
                (x + 58, y + 30), (x + 34, y + 38), (x + 12, y + 32), (x - 12, y + 38), (x - 34, y + 32),
                (x - 58, y + 34)], steps=8)
    painted(p, FUR3, ow=6, hot=(-0.3, -0.5))
    fur(p, Rng(502), n_in=120, ln=12, flow=math.pi / 2, edge=False)
    # toes, and the sauce on them
    soft(spline([(x - 60, y + 12), (x + 60, y + 12), (x + 58, y + 30), (x, y + 32), (x - 58, y + 30)]),
         mix_lut, CRAN[1], 0.85, grow=5)
    for tx in (x - 22, x + 22):
        stroke([(tx, y + 4), (tx, y + 32)], 5, INK)


def raised_paw():
    """'Not me': the other paw up, palm out, its pads red with sauce."""
    sx, sy = 700, 600
    wx, wy = 800, 520
    dx, dy = wx - sx, wy - sy
    L = math.hypot(dx, dy)
    nx, ny = -dy / L * 34, dx / L * 34
    arm = spline([(sx + nx, sy + ny), (wx + nx * 0.9, wy + ny * 0.9), (wx - nx * 0.9, wy - ny * 0.9),
                  (sx - nx, sy - ny)], steps=4)
    painted(arm, FUR3, ow=6, hot=(-0.3, -0.5), fmin=0.3)
    fur(arm, Rng(601), n_in=160, ln=16, flow=math.atan2(-dy, -dx))
    palm = spline([(wx - 56, wy - 30), (wx - 48, wy - 92), (wx, wy - 118), (wx + 50, wy - 94), (wx + 60, wy - 30),
                   (wx + 30, wy + 12), (wx - 30, wy + 12)])
    painted(palm, FUR3, ow=6, hot=(-0.3, -0.5))
    fur(palm, Rng(602), n_in=120, ln=12, flow=-math.pi / 2)
    pad = spline([(wx - 30, wy - 30), (wx, wy - 50), (wx + 30, wy - 30), (wx + 22, wy - 6), (wx, wy), (wx - 22, wy - 6)])
    shaded(pad, CRAN, hot=(-0.3, -0.4), n=8)
    for tx, ty in ((wx - 38, wy - 70), (wx - 14, wy - 92), (wx + 14, wy - 92), (wx + 38, wy - 70)):
        shaded(ellipse_pts(tx, ty, 12, 15), CRAN, hot=(-0.3, -0.4), n=6)
    fill(ellipse_pts(wx - 10, wy - 38, 8, 4, -0.3), (255, 214, 220))


FUR3 = [(112, 60, 26), (196, 128, 62), (240, 186, 116)]
FURD3 = [(70, 36, 16), (142, 84, 38), (190, 124, 64)]
WHITE3 = [(168, 148, 128), (232, 222, 206), (255, 251, 242)]
HX, HY = 512, 320      # head centre


def painted(pts, cols, ow=6, **kw):
    stroke(pts, ow * 2, INK, closed=True)
    shaded(pts, cols, **kw)


def dog_body():
    """Shoulders and chest rising from behind the table."""
    chest = spline([(330, 470), (694, 470), (770, 540), (810, 640), (214, 640), (254, 540)])
    painted(chest, FUR3, hot=(-0.35, -0.6))
    blaze = spline([(450, 480), (574, 480), (612, 580), (600, 650), (424, 650), (412, 580)])
    soft(blaze, mix_lut, WHITE3[1], 0.9, grow=16)
    fur(chest, Rng(101), n_in=500, ln=18, flow=math.pi / 2)
    # the big head shades the chest under the jaw
    soft(ellipse_pts(512, 528, 180, 34), mix_lut, SHADOW, 0.45, grow=40)


def dog_head():
    for side in (-1, 1):  # big floppy ears
        ear = spline([(HX + side * 140, HY - 140), (HX + side * 212, HY - 120), (HX + side * 266, HY - 20),
                      (HX + side * 280, HY + 100), (HX + side * 256, HY + 180), (HX + side * 206, HY + 190),
                      (HX + side * 172, HY + 120), (HX + side * 152, HY)])
        painted(ear, FURD3, hot=(-0.2 * side - 0.1, -0.5))
        fur(ear, Rng(200 + side), n_in=260, ln=20, flow=math.pi / 2 + side * 0.25)
    skull = spline([(HX, HY - 200), (HX + 108, HY - 185), (HX + 188, HY - 110), (HX + 208, HY), (HX + 178, HY + 100),
                    (HX + 128, HY + 170), (HX, HY + 200), (HX - 128, HY + 170), (HX - 178, HY + 100),
                    (HX - 208, HY), (HX - 188, HY - 110), (HX - 108, HY - 185)])
    painted(skull, FUR3, hot=(-0.3, -0.45))
    fur(skull, Rng(300), n_in=700, ln=14, flow=math.pi / 2)
    # white blaze down the forehead into a broad white muzzle
    blaze = spline([(HX, HY - 120), (HX + 16, HY - 96), (HX + 40, HY - 10), (HX - 40, HY - 10), (HX - 16, HY - 96)])
    soft(blaze, mix_lut, WHITE3[1], 0.85, grow=10)
    muzzle = spline([(HX, HY + 20), (HX + 80, HY + 34), (HX + 132, HY + 92), (HX + 122, HY + 152),
                     (HX + 70, HY + 188), (HX, HY + 196), (HX - 70, HY + 188), (HX - 122, HY + 152),
                     (HX - 132, HY + 92), (HX - 80, HY + 34)])
    shaded(muzzle, WHITE3, hot=(-0.3, -0.45))
    fur(muzzle, Rng(400), n_in=260, ln=10, flow=math.pi / 2, edge=False, w=2.6)
    # whisker dots
    for k in range(3):
        for side in (-1, 1):
            disc(HX + side * (70 + k * 16), HY + 92 + k * 9 - k * k * 3, 3.2, (150, 120, 100))
    # nose
    nose = spline([(HX - 52, HY + 48), (HX + 52, HY + 48), (HX + 62, HY + 74), (HX + 30, HY + 102),
                   (HX, HY + 108), (HX - 30, HY + 102), (HX - 62, HY + 74)])
    shaded(nose, [(8, 6, 6), (36, 28, 28), (96, 86, 90)], hot=(-0.25, -0.6), n=10)
    fill(ellipse_pts(HX - 22, HY + 60, 14, 7, -0.2), (200, 196, 200))
    # eyes: huge, wide open, cut hard sideways (nothing to see here)
    for ex in (HX - 80, HX + 80):
        ey = HY - 34
        painted(ellipse_pts(ex, ey, 60, 58), [(196, 190, 192), (246, 244, 242), (255, 255, 255)], ow=6,
                hot=(-0.2, -0.4))
        ix = ex + 30
        shaded(ellipse_pts(ix, ey + 2, 30, 36), [(30, 14, 6), (110, 60, 22), (168, 108, 48)], hot=(0.0, 0.5))
        fill(ellipse_pts(ix + 2, ey + 2, 18, 22), (6, 3, 2))
        disc(ix - 10, ey - 14, 10, (255, 255, 255))
        disc(ix + 10, ey + 16, 4, (255, 255, 255))
        # brows: dark fur tufts, inner ends lifted high
        inner = 1 if ex < HX else -1
        stroke(spline([(ex - inner * 58, ey - 54), (ex - inner * 10, ey - 78), (ex + inner * 34, ey - 104)],
                      closed=False), 16, FURD3[0])
    # sweat drop at the temple
    drop = spline([(HX + 204, HY - 76), (HX + 222, HY - 36), (HX + 216, HY - 18), (HX + 198, HY - 16),
                   (HX + 190, HY - 34)])
    painted(drop, [(120, 170, 210), (190, 225, 245), (250, 252, 255)], ow=3, hot=(-0.3, 0.2), n=8)
    # mouth: a clenched, far too wide grin, teeth and all
    stroke([(HX, HY + 106), (HX, HY + 126)], 6, INK)
    upper = [(HX - 118, HY + 112), (HX - 60, HY + 130), (HX, HY + 126), (HX + 60, HY + 130), (HX + 118, HY + 112)]
    lower = [(HX + 118, HY + 112), (HX + 80, HY + 166), (HX, HY + 182), (HX - 80, HY + 166), (HX - 118, HY + 112)]
    grin = spline(upper[:-1] + lower[:-1], closed=True, steps=8)
    stroke(grin, 14, INK, closed=True)
    shaded(grin, [(170, 160, 150), (236, 230, 218), (255, 252, 244)], hot=(-0.2, -0.5))
    stroke(spline([(HX - 112, HY + 120), (HX - 60, HY + 148), (HX, HY + 152), (HX + 60, HY + 148),
                   (HX + 112, HY + 120)], closed=False), 5, INK)
    for k in range(-4, 5):
        tx = HX + k * 24
        stroke([(tx, HY + 130 - abs(k) * 2), (tx, HY + 146)], 4, (130, 112, 100))
        stroke([(tx, HY + 156), (tx, HY + 174 - k * k * 2)], 4, (130, 112, 100))
    # cranberry sauce: glossy blobs on the nose, the muzzle and the chin
    for sx, sy, rx, ry in ((HX + 92, HY + 168, 30, 20), (HX - 30, HY + 196, 40, 15), (HX + 34, HY + 64, 16, 10),
                           (HX + 120, HY + 110, 16, 12)):
        sauce_blob(sx, sy, rx, ry)
    # the evidence: a turkey drumstick clamped in the corner of the grin
    b0, b1 = (HX - 96, HY + 142), (HX - 250, HY + 204)
    meat = spline([(HX - 84, HY + 124), (HX - 150, HY + 136), (HX - 176, HY + 170), (HX - 150, HY + 196),
                   (HX - 96, HY + 172)])
    bone_stroke([b0, b1], 26)
    painted(meat, [(88, 40, 16), (160, 88, 40), (214, 146, 80)], ow=5, hot=(-0.3, -0.5))
    for k in (-1, 1):
        kx, ky = b1[0] - 10 + k * 6, b1[1] + k * 16
        stroke(ellipse_pts(kx, ky, 19, 19), 8, INK, closed=True)
    for k in (-1, 1):
        kx, ky = b1[0] - 10 + k * 6, b1[1] + k * 16
        shaded(ellipse_pts(kx, ky, 19, 19), BONE, hot=(-0.4, -0.4), n=6)
    # a few bite marks in the meat
    for sx, sy in ((HX - 150, HY + 150), (HX - 126, HY + 182)):
        oval(sx, sy, 10, 6, (70, 30, 14), rot=0.4, ow=0)
    # Santa hat, slipped sideways
    b1, b2 = (HX - 130, HY - 186), (HX + 190, HY - 112)
    cone = spline([b1, (HX - 40, HY - 268), (HX + 80, HY - 296), (HX + 196, HY - 282), (HX + 262, HY - 236),
                   (HX + 236, HY - 214), (HX + 176, HY - 222), b2], closed=True, steps=8)
    painted(cone, [(100, 6, 18), (192, 22, 38), (238, 86, 92)], hot=(-0.35, -0.5))
    band = spline([b1, ((b1[0] + b2[0]) / 2, (b1[1] + b2[1]) / 2 - 34), b2], closed=False, steps=10)
    stroke(band, 62, INK)
    stroke(band, 50, WHITE3[1])
    stroke([(x - 4, y - 10) for x, y in band], 22, WHITE3[2])
    pom = lumpy(HX + 262, HY - 230, 36, 34, 12, k=0.15)
    painted(pom, WHITE3, ow=5, hot=(-0.3, -0.4))


def main():
    room()
    dog_body()
    table()
    candles()
    mess()
    platter()
    paws()
    dog_head()
    raised_paw()
    vignette()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample())


if __name__ == "__main__":
    main()
