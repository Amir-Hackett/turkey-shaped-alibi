"""Who, me? A dog at the Christmas table, the turkey stripped to its ribs, the evidence all over him.

Paints the picture with its own scanline rasteriser (nested fills for shading, ring washes for soft
shadows and glow, sampled-colour fur strokes; 2x supersampled, box-downsampled) and writes
/output/entry.png with the standard library only. Deterministic: no clock, a fixed-seed generator.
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
XFORM = None           # optional point transform applied to everything filled (used to shape the bird)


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
    if XFORM is not None:
        x, y = XFORM((x, y))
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
TABLE_Y = 600          # back edge of the tablecloth
WARM = (255, 196, 120)


def room():
    """Dim wine-red dining room, a blurred tree with bokeh lights behind, warm light from the left."""
    rect(0, 0, W, TABLE_Y + 4, lambda y: ramp([(52, 26, 34), (66, 30, 36), (40, 20, 26)], y / TABLE_Y))
    # wainscot rail
    rect(0, 440, W, 452, (34, 16, 20))
    rect(0, 452, W, TABLE_Y + 4, (46, 22, 28))
    # out-of-focus tree, back right
    # Christmas tree, back right: drooping tiers of boughs, baubles, a string of lights, a star
    tx = 880
    tiers = [(60, 150, 90), (140, 270, 140), (240, 400, 190), (360, 540, 240), (480, 640, 280)]
    for i, (top, bot, half) in enumerate(tiers):
        pts = [(tx, top)]
        for k in range(9):
            u = k / 8
            x = tx + half - 2 * half * u
            pts.append((x, bot + 18 * math.sin(math.pi * u * 4) ** 2 - 10))
        tier = spline([(tx, top), (tx + half * 0.55, (top + bot) / 2), (tx + half, bot)] + pts[2:-1] +
                      [(tx - half, bot), (tx - half * 0.55, (top + bot) / 2)])
        shaded(tier, [(14, 36, 26), (26, 66, 44), (44, 100, 62)], hot=(-0.35, -0.4), fmin=0.3)
        fur(tier, Rng(700 + i), n_in=90, ln=16, w=3, flow=math.pi / 2 + 0.2, edge=False)
    bok = [(255, 190, 90), (255, 110, 80), (255, 230, 150), (120, 200, 255), (255, 150, 60)]
    # baubles
    for i, (bx, by, br) in enumerate(((850, 250, 15), (930, 350, 17), (800, 470, 18), (960, 500, 16),
                                       (880, 590, 18), (900, 180, 12))):
        col = [(170, 20, 30), (200, 150, 40), (40, 70, 160)][i % 3]
        shaded(ellipse_pts(bx, by, br, br), [tone(col, 0.45), col, lerp(col, (255, 255, 255), 0.6)],
               hot=(-0.4, -0.45), n=8)
    # a string of lights wound round it, softly glowing
    for i in range(30):
        u = i / 29
        y = 90 + u * 520
        half = 40 + u * 240
        x = tx + half * 0.9 * math.sin(u * 13.0)
        col = bok[i % len(bok)]
        glow(x, y, 26, col, 0.45, n=6)
        fill(ellipse_pts(x, y, 5, 6), None, screen_lut(col, 0.9))
    star = [(tx + 34 * math.cos(-math.pi / 2 + k * math.pi / 5) * (1 if k % 2 == 0 else 0.45),
             50 + 34 * math.sin(-math.pi / 2 + k * math.pi / 5) * (1 if k % 2 == 0 else 0.45)) for k in range(10)]
    glow(tx, 50, 80, (255, 220, 130), 0.5)
    painted(star, [(180, 130, 30), (240, 200, 80), (255, 244, 190)], ow=3, n=6)
    # slightly out of focus: a wash of the wall colour over it
    fill([(620, 0), (W, 0), (W, TABLE_Y), (620, TABLE_Y)], None, mix_lut((52, 28, 34), 0.18))
    r = Rng(7)
    # a garland of soft lights along the top
    wire = spline([(-20, 40), (200, 92), (420, 50), (640, 96), (860, 46), (1044, 84)], closed=False, steps=16)
    for i in range(3, len(wire) - 1, 9):
        x, y = wire[i]
        col = bok[(i // 9) % 4]
        glow(x, y + 10, 34, col, 0.4, n=6)
        fill(ellipse_pts(x, y + 10, 8, 8), None, screen_lut(col, 0.8))
    # warm light spilling in from the left (the door has just opened)
    glow(-60, 330, 640, WARM, 0.32, n=14, ry=520)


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


EDGE_Y = 982           # front edge of the table; below it, the dark drop of the cloth


def table_edge():
    """The cloth's front edge and the shadowed drop below it (drawn after the mess, so spills run over it)."""
    rect(0, EDGE_Y, W, H, lambda y: ramp([(120, 100, 88), (60, 40, 36)], (y - EDGE_Y) / (H - EDGE_Y)))
    rect(0, EDGE_Y - 3, W, EDGE_Y + 3, (250, 244, 232))


BONE = [(150, 124, 92), (226, 208, 176), (255, 246, 226)]
SHADOW = (60, 30, 24)
PX, PY = 540, 892      # platter centre: shoved off to the right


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


ROAST = [(104, 48, 14), (196, 120, 44), (248, 198, 112)]     # golden roast skin


def berry(x, y, r):
    """One whole cranberry: a small glossy red sphere."""
    stroke(ellipse_pts(x, y, r, r), 3, (70, 0, 14), closed=True)
    shaded(ellipse_pts(x, y, r, r), [(100, 0, 18), (186, 16, 40), (240, 90, 104)], hot=(-0.4, -0.4), n=5)
    disc(x - r * 0.35, y - r * 0.35, max(1.5, r * 0.25), (255, 220, 226))


def bone_stroke(pts, w):
    stroke(pts, w + 8, INK)
    stroke(pts, w, BONE[1])
    stroke([(x - w * 0.18, y - w * 0.18) for x, y in pts], w * 0.4, BONE[2])


MEAT = [(150, 84, 54), (212, 150, 110), (240, 196, 160)]


def platter():
    """The platter shoved off centre, and the carcass, seen from the side, sliding half off it."""
    rim = ellipse_pts(PX, PY, 214, 80)
    soft(ellipse_pts(PX + 10, PY + 14, 214, 80), mix_lut, SHADOW, 0.45, grow=22)
    stroke(rim, 8, INK, closed=True)
    shaded(rim, [(140, 92, 26), (214, 164, 58), (255, 228, 140)], hot=(-0.1, -0.15), n=12, fmin=0.8)
    plate = ellipse_pts(PX, PY + 2, 190, 66)
    shaded(plate, [(196, 186, 170), (240, 234, 222), (255, 253, 248)], hot=(-0.35, -0.4), n=12, fmin=0.4)
    soft(ellipse_pts(PX + 40, PY + 10, 120, 36), mix_lut, (150, 92, 40), 0.4, grow=10)
    # the bird's shadow on the plate, the runner and the cloth
    soft(ellipse_pts(390, 884, 250, 26), mix_lut, SHADOW, 0.5, grow=20)
    # the bird is drawn in a flat profile frame and lifted into a plump, high-breasted body
    global XFORM
    bird = lambda p: (400 + (p[0] - 400) * 0.9, 888 - (888 - p[1]) * 1.35)
    # far side first: the remaining drumstick, attached at the hip and pointing up (not stretched,
    # so it matches the one under the hat)
    hip = bird((590, 772))
    ux, uy = -0.47, -0.88
    meat = ellipse_pts(hip[0] + ux * 58, hip[1] + uy * 58, 66, 46, math.atan2(uy, ux))
    stroke(meat, 10, INK, closed=True)
    shaded(meat, ROAST, hot=(-0.3, -0.5))
    fur(meat, Rng(79), n_in=50, ln=9, w=2.4, edge=False)
    b0, b1 = (hip[0] + ux * 104, hip[1] + uy * 104), (hip[0] + ux * 168, hip[1] + uy * 168)
    bone_stroke([b0, b1], 26)
    knobs = [ellipse_pts(b1[0] + ux * 6 + uy * k * 13, b1[1] + uy * 6 - ux * k * 13, 19, 19) for k in (-1, 1)]
    for kn in knobs:
        stroke(kn, 8, INK, closed=True)
    for kn in knobs:
        shaded(kn, BONE, hot=(-0.4, -0.4), n=6)
    XFORM = bird
    # far wing, a little nub over the breast
    wing = ellipse_pts(262, 728, 48, 26, -0.45)
    stroke(wing, 10, INK, closed=True)
    shaded(wing, ROAST, hot=(-0.3, -0.5))
    # the body in profile: breast high at the front (left), neck stump, tail end low at the right
    body = spline([(160, 866), (146, 812), (176, 768), (240, 722), (330, 694), (430, 698), (520, 722),
                   (596, 768), (632, 826), (620, 872), (400, 892), (220, 890)])
    stroke(body, 12, INK, closed=True)
    shaded(body, ROAST, hot=(-0.2, -0.6))
    fur(body, Rng(77), n_in=120, ln=10, w=2.4, edge=False)          # crisp, mottled skin
    # neck stump: a cut end, fat ring and bone
    fill(ellipse_pts(162, 818, 22, 38), (236, 212, 166))
    shaded(ellipse_pts(162, 818, 14, 28), [(110, 40, 24), (160, 70, 46), (200, 120, 90)], n=6)
    disc(162, 818, 7, BONE[1])
    # the near side torn off: ragged skin edge, dark cavity, rib arches standing up from the backbone
    r = Rng(88)
    opening = spline([(214, 864), (210, 800), (250, 752), (330, 724), (430, 726), (510, 748), (560, 790),
                      (566, 846), (540, 874), (380, 882)], steps=6)
    cxo, cyo = centroid(opening)
    opening = [(cxo + (x - cxo) * (1 - r.u(0, 0.06) * (i % 2)), cyo + (y - cyo) * (1 - r.u(0, 0.08) * (i % 2)))
               for i, (x, y) in enumerate(opening)]
    fill(scaled(opening, 1.05, cxo, cyo), (236, 212, 166))
    shaded(opening, [(30, 12, 8), (70, 30, 16), (120, 66, 38)], hot=(0.1, -0.5), fmin=0.3)
    bone_stroke([(230, 858), (548, 858)], 16)                      # backbone along the plate
    for xb in (262, 304, 348, 392, 436, 480, 522):
        ky = 734 + ((xb - 380) / 150) ** 2 * 52
        top, mid, bot = (xb + 10, ky + 8), (xb - 20, (ky + 858) / 2), (xb - 4, 856)
        if xb == 436:                                                # one snapped short
            bone_stroke(spline([bot, mid, ((mid[0] + top[0]) / 2 - 6, (mid[1] + top[1]) / 2)], closed=False,
                               steps=6), 13)
        else:
            bone_stroke(spline([bot, mid, top], closed=False, steps=8), 13)
    bone_stroke(spline([(236, 788), (290, 748), (380, 732), (470, 742), (540, 786)], closed=False, steps=8), 20)
    # the empty hip socket on the near side, facing us
    sock = lumpy(598, 822, 30, 26, 5, k=0.3)
    fill(scaled(sock, 1.15, 598, 822), (236, 212, 166))
    shaded(sock, [(70, 20, 14), (140, 60, 40), (190, 110, 80)], hot=(-0.2, 0.3), n=8)
    shaded(ellipse_pts(600, 824, 11, 10), BONE, hot=(-0.4, -0.4), n=5)
    XFORM = None
    # scraps of meat and skin left around it
    for sx, sy, rx, ry in ((360, 916, 20, 9), (470, 930, 16, 8), (650, 912, 18, 9), (196, 914, 16, 8),
                           (300, 846, 14, 8), (690, 880, 14, 7)):
        painted(lumpy(sx, sy, rx, ry, int(sx)), MEAT if sx % 3 else ROAST, ow=3, n=5)


BRASS = [(96, 60, 16), (196, 146, 56), (255, 228, 150)]
GLAZE = [(14, 34, 80), (40, 80, 160), (120, 160, 230)]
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
    for x, top in ((70, 430),):          # the other one has been knocked over (see mess)
        glow(x, top - 34, 220, WARM, 0.6)
    for x, top in ((70, 430),):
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
    # the green runner, dragged askew and rucked up, hanging crooked over the front edge
    def rx_at(y):
        t = (y - TABLE_Y) / (EDGE_Y - TABLE_Y)
        return 470 + (150 - 470) * t, 780 + (560 - 780) * t
    runner = [(470, TABLE_Y + 4), (780, TABLE_Y + 4), (560, EDGE_Y), (150, EDGE_Y)]
    soft(runner, mix_lut, SHADOW, 0.25, grow=8)
    fill(runner, lambda y: ramp([(26, 64, 40), (40, 96, 58)], (y - TABLE_Y) / (H - TABLE_Y)))
    soft([(470, TABLE_Y + 4), (780, TABLE_Y + 4), (740, 690), (420, 690)], mix_lut, (255, 220, 150), 0.12, grow=30)
    for y in (630, 652, 678, 706):          # rucks where it bunched up
        a, b = rx_at(y)
        ruck = [(a + (b - a) * u, y + 5 * math.sin(u * 9 + y)) for u in (k / 12 for k in range(13))]
        stroke([(x, yy + 5) for x, yy in ruck], 9, (14, 36, 24))
        stroke(ruck, 6, (70, 130, 84))
    for (x0, y0), (x1, y1) in (((470, TABLE_Y + 4), (150, EDGE_Y)), ((780, TABLE_Y + 4), (560, EDGE_Y))):
        stroke([(x0, y0), (x1, y1)], 12, (110, 76, 20))
        stroke([(x0, y0), (x1, y1)], 6, (236, 192, 90))
    table_edge()
    drop = [(150, EDGE_Y), (560, EDGE_Y), (548, H + 10), (138, H + 10)]
    fill(drop, lambda y: ramp([(30, 72, 46), (14, 34, 22)], (y - EDGE_Y) / (H - EDGE_Y)))
    # the second candle knocked over at the back left: lying on the cloth, wax spilt, a wisp of smoke
    soft([(60, 712), (240, 652), (246, 670), (66, 730)], mix_lut, SHADOW, 0.4, grow=10)
    fill(lumpy(70, 724, 30, 10, 3), (236, 120, 120))
    cand = [(66, 700), (232, 646), (242, 676), (76, 730)]
    painted(cand, [(120, 10, 24), (190, 30, 44), (240, 110, 110)], ow=4, hot=(-0.1, -0.5), fmin=0.6)
    holder = spline([(226, 626), (262, 616), (284, 664), (252, 690), (232, 682)])
    painted(holder, [(110, 70, 20), (200, 150, 60), (255, 226, 140)], ow=4, hot=(-0.3, -0.4))
    stroke([(70, 716), (56, 720)], 3, INK)
    smoke = spline([(54, 716), (40, 690), (58, 664), (40, 636), (54, 610)], closed=False, steps=8)
    stroke(smoke, 7, (200, 190, 186))
    # brass gravy boat tipped at the front left, gravy running over the edge and dripping
    s, ox, oy = 0.75, 24, 902
    tf = lambda pts: [(ox + (x - 60) * s, oy + (y - 648) * s) for x, y in pts]
    for dx_, ln in ((70, 26), (118, 40), (170, 22)):
        d = spline([(dx_ - 9, EDGE_Y - 4), (dx_ + 9, EDGE_Y - 4), (dx_ + 7, EDGE_Y + ln), (dx_, EDGE_Y + ln + 8),
                    (dx_ - 7, EDGE_Y + ln)])
        shaded(d, GRAVY3, hot=(-0.4, -0.3), n=6)
    pool(lumpy(124, 968, 108, 22, 5, k=0.15), GRAVY3)
    soft(ellipse_pts(120, 956, 96, 10), mix_lut, SHADOW, 0.4, grow=10)
    boat = tf([(60, 690), (100, 656), (190, 650), (250, 662), (306, 648), (290, 680), (250, 712), (150, 728),
               (84, 720)])
    painted(boat, BRASS, ow=5, hot=(-0.3, -0.6))
    mouth = spline(tf([(130, 690), (190, 672), (262, 674), (250, 700), (180, 712), (128, 706)]))
    shaded(mouth, GRAVY3, hot=(0.2, 0.5), n=8)
    painted(ellipse_pts(ox + 6, oy + 39, 11, 20, 0.1), BRASS, ow=4, hot=(-0.3, -0.4), n=6)
    # the one red: a glass bowl of cranberry sauce on its side at the front right, berries spilling out
    pool(lumpy(840, 930, 104, 40, 9, k=0.25), CRAN)
    for bx, by, br in ((790, 920, 9), (812, 944, 8), (842, 912, 10), (868, 948, 8), (760, 944, 7), (880, 924, 9),
                       (826, 962, 7)):
        berry(bx, by, br)
    soft(ellipse_pts(950, 962, 64, 14), mix_lut, SHADOW, 0.45, grow=12)
    bowl = spline([(904, 858), (950, 850), (990, 876), (1000, 916), (988, 954), (948, 972), (904, 966)])
    stroke(bowl, 7, (96, 70, 76), closed=True)
    fill(bowl, None, mix_lut((236, 240, 246), 0.45))
    fill(spline([(910, 920), (960, 930), (994, 924), (986, 954), (948, 970), (906, 962)]), None, mix_lut(CRAN[1], 0.85))
    for bx, by in ((930, 948), (956, 952), (974, 940)):
        berry(bx, by, 7)
    stroke(spline([(930, 864), (972, 878), (990, 904)], closed=False), 6, (255, 255, 255))
    mouth = ellipse_pts(904, 912, 22, 56, 0.08)
    stroke(mouth, 6, (96, 70, 76), closed=True)
    shaded(mouth, CRAN, hot=(0.3, 0.3), n=8)
    berry(900, 894, 9)
    berry(906, 928, 8)
    # one trail of big red prints from the spill across the cloth to the dog's red paw
    for x, y, a in ((900, 836, -2.2), (836, 764, -2.3), (770, 700, -2.4)):
        paw_print(x, y, a, a=0.9, s=2.0)
    # crumbs
    for _ in range(18):
        x, y = r.u(40, 990), r.u(640, 1010)
        if (x - PX) ** 2 / 330 ** 2 + (y - PY) ** 2 / 136 ** 2 < 1:
            continue
        disc(x, y, r.u(2, 4), (150, 96, 50))


PAW_L, PAW_R = (330, 652), (694, 652)


def paw(x, y, seed, red):
    """A forepaw resting politely on the cloth; toes shaped by the outline, no drawn lines."""
    soft(ellipse_pts(x + 6, y + 30, 80, 18), mix_lut, SHADOW, 0.45, grow=14)
    lean = -1 if x < HX else 1
    leg = spline([(x - 50 + lean * 20, TABLE_Y - 74), (x + 50 + lean * 20, TABLE_Y - 74), (x + 48, y - 20),
                  (x - 48, y - 20)])
    painted(leg, FUR3, ow=6, hot=(-0.45, -0.3), fmin=0.3)
    fur(leg, Rng(seed), n_in=160, ln=16, flow=math.pi / 2)
    p = spline([(x - 70, y + 4), (x - 56, y - 30), (x, y - 40), (x + 56, y - 30), (x + 70, y + 4),
                (x + 60, y + 30), (x + 36, y + 36), (x + 18, y + 28), (x, y + 36), (x - 18, y + 28), (x - 36, y + 36),
                (x - 60, y + 30)], steps=8)
    painted(p, FUR3, ow=6, hot=(-0.3, -0.5))
    fur(p, Rng(seed + 1), n_in=140, ln=12, flow=math.pi / 2)
    if red:   # the paw that walked through the sauce
        soft(spline([(x - 62, y + 6), (x + 62, y + 6), (x + 58, y + 32), (x, y + 36), (x - 58, y + 32)]),
             mix_lut, CRAN[1], 0.85, grow=5)
        berry(x + 30, y + 18, 8)
        fill(ellipse_pts(x - 20, y + 14, 10, 3), (255, 190, 200))


def paws():
    paw(*PAW_L, 501, False)
    paw(*PAW_R, 511, True)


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
    # nose
    nose = spline([(HX - 52, HY + 48), (HX + 52, HY + 48), (HX + 62, HY + 74), (HX + 30, HY + 102),
                   (HX, HY + 108), (HX - 30, HY + 102), (HX - 62, HY + 74)])
    shaded(nose, [(8, 6, 6), (36, 28, 28), (96, 86, 90)], hot=(-0.25, -0.6), n=10)
    fill(ellipse_pts(HX - 22, HY + 60, 14, 7, -0.2), (200, 196, 200))
    # eyes: big and serene, both gazing up and away at the ceiling (what turkey?)
    for ex in (HX - 80, HX + 80):
        ey = HY - 34
        painted(ellipse_pts(ex, ey, 60, 58), [(196, 190, 192), (246, 244, 242), (255, 255, 255)], ow=6,
                hot=(-0.2, -0.4))
        ix, iy = ex - 20, ey - 22
        shaded(ellipse_pts(ix, iy, 30, 32), [(30, 14, 6), (110, 60, 22), (168, 108, 48)], hot=(0.0, 0.5))
        fill(ellipse_pts(ix, iy, 18, 20), (6, 3, 2))
        disc(ix - 10, iy - 12, 9, (255, 255, 255))
        disc(ix + 10, iy + 12, 3.5, (255, 255, 255))
        # relaxed, gently arched brows
        stroke(spline([(ex - 44, ey - 78), (ex, ey - 92), (ex + 44, ey - 80)], closed=False), 13, FURD3[0])
    # mouth: small, closed, composed; a contented little smile
    stroke([(HX, HY + 106), (HX, HY + 124)], 6, INK)
    stroke(spline([(HX - 50, HY + 118), (HX - 26, HY + 134), (HX, HY + 124), (HX + 26, HY + 134), (HX + 50, HY + 118)],
                  closed=False), 6, INK)
    for side in (-1, 1):
        stroke([(HX + side * 50, HY + 118), (HX + side * 58, HY + 110)], 5, INK)
    # cranberry sauce he has not noticed: on the nose and one jowl, berries and all
    sauce_blob(HX + 22, HY + 56, 22, 11)
    sauce_blob(HX + 96, HY + 150, 30, 20)
    for bx, by, br in ((HX + 18, HY + 54, 8), (HX + 104, HY + 146, 9), (HX + 82, HY + 160, 7), (HX - 40, HY + 176, 8)):
        berry(bx, by, br)
    # the evidence, badly hidden: a drumstick stuffed up under the Santa hat
    b0, b1 = (HX - 160, HY - 222), (HX - 262, HY - 290)
    bone_stroke([b0, b1], 26)
    for k in (-1, 1):
        kx, ky = b1[0] - 8 + k * 14, b1[1] - 4 + k * 10
        stroke(ellipse_pts(kx, ky, 19, 19), 8, INK, closed=True)
    for k in (-1, 1):
        kx, ky = b1[0] - 8 + k * 14, b1[1] - 4 + k * 10
        shaded(ellipse_pts(kx, ky, 19, 19), BONE, hot=(-0.4, -0.4), n=6)
    meat = spline([(HX - 90, HY - 170), (HX - 160, HY - 180), (HX - 214, HY - 214), (HX - 196, HY - 252),
                   (HX - 130, HY - 240)])
    painted(meat, ROAST, ow=5, hot=(-0.3, -0.5))
    oval(HX - 178, HY - 214, 13, 8, (110, 50, 20), rot=0.6, ow=0)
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
    glow(110, 440, 620, WARM, 0.16, ry=520)    # candlelight warming the dog's near side
    vignette()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample())


if __name__ == "__main__":
    main()
