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
    rgb = bytes(col) if col is not None else b""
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


def write_png(path, rgb):
    raw = bytearray()
    stride = W * 3
    for y in range(H):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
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


def room():
    rect(0, 0, W, 612, WALL)
    # the door has just opened off to the right: light on the back wall and a long wedge on the floor
    fill([(1024, 110), (1024, 612), (700, 612), (800, 150)], (54, 102, 72))
    rect(0, 598, W, 616, (22, 40, 30))
    rect(0, 616, W, H, FLOOR)
    fill([(1024, 625), (1024, 1024), (120, 1024), (700, 625)], LIT)
    fill([(1024, 640), (1024, 1024), (700, 1024), (860, 640)], None, shade_lut(1.12))
    # the dog's long shadow thrown left, toward the table
    fill(spline([(560, 960), (820, 960), (840, 1000), (520, 1015), (200, 1010), (120, 985), (220, 960)]),
         (150, 92, 44))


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


def table():
    # legs and apron on the bare (left) end
    shape([(26, 600), (56, 600), (52, 905), (30, 905)], WOOD_D, 5)
    shape([(-10, 470), (430, 470), (470, 585), (-10, 585)], WOOD, 6)
    shape([(-10, 585), (470, 585), (470, 618), (-10, 618)], WOOD_D, 6)
    # the cloth, dragged half off towards the dog
    top = [(205, 470), (430, 470), (470, 585), (255, 585)]
    drape = spline([(255, 585), (330, 586), (470, 585), (520, 700), (600, 860), (640, 975), (520, 1000),
                    (380, 985), (310, 920), (300, 780)])
    shape(drape, RED, 6)
    shape(top, RED, 6)
    for f in ((350, 600, 380, 960), (430, 600, 500, 960), (520, 690, 590, 960)):
        stroke([(f[0], f[1]), (f[2], f[3])], 14, RED_D)
    stroke(spline([(310, 920), (380, 985), (520, 1000), (640, 975)], closed=False), 12, GOLD)
    stroke([(205, 470), (255, 585)], 10, GOLD)


def platter():
    """Big platter at the table's end nearest the dog: a film of gravy with a clean, empty patch
    in exactly the belly's turkey silhouette, where the bird sat."""
    global XFORM
    px, py = 330, 528
    oval(px, py, 162, 74, GOLD, ow=6)
    oval(px, py, 146, 64, WHITE, ow=0)
    oval(px, py + 2, 136, 57, GRAVY, ow=0)
    XFORM = lambda p: (p[0], py + 2 + (p[1] - py - 2) * 0.76)
    turkey_flat(px, py + 6, 0.34, WHITE)
    XFORM = None
    for x0, y0, x1, y1 in ((px - 122, py - 2, px - 108, py - 22), (px + 104, py + 30, px + 120, py + 14)):
        stroke([(x0, y0), (x1, y1)], 4, GRAVY_HI)
    holly(px + 132, py + 44, 0.7)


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


def dog():
    cx = 690
    # tail curled on the floor to the right
    stroke(spline([(840, 960), (900, 965), (950, 945), (975, 910), (965, 880)], closed=False), 30, INK)
    stroke(spline([(840, 960), (900, 965), (950, 945), (975, 910), (965, 880)], closed=False), 18, FUR)
    # chest, haunches and the turkey belly, all one body
    haunches = [ellipse_pts(cx - 150, 905, 80, 62), ellipse_pts(cx + 150, 905, 80, 62)]
    chest = spline([(cx - 72, 565), (cx - 50, 500), (cx + 50, 500), (cx + 72, 565), (cx + 86, 650),
                    (cx, 705), (cx - 86, 650)])
    turkey_belly(cx, 790, 0.9, chest, haunches)
    # hind feet, long, in front (the one away from the door a shade darker)
    for side in (-1, 1):
        fx = cx + side * 110
        oval(fx, 970, 62, 24, FUR if side > 0 else FUR_S, ow=6)
        for t in (-1, 0, 1):
            stroke([(fx + side * 30 + t * 14, 958), (fx + side * 34 + t * 14, 978)], 4, INK)
    # front legs: thin, paws resting together on top of the belly
    for side in (-1, 1):
        sh = (cx + side * 46, LEG_TOP)
        el = (cx + side * 72, (LEG_TOP + 700) / 2)
        pw = (cx + side * 26, 700)
        stroke([sh, el, pw], 34, INK)
        stroke([sh, el, pw], 22, FUR)
        oval(cx + side * 26, 706, 28, 19, FUR, ow=5)
        for t in (-1, 1):
            stroke([(cx + side * 26 + t * 9, 712), (cx + side * 26 + t * 9, 722)], 4, INK)
    # head, tilted: chin up and away from the evidence
    global XFORM
    hx, hy = 700, 290
    piv = (700, 400)
    tilt = 0.16
    ca, sa = math.cos(tilt) * HEAD_S, math.sin(tilt) * HEAD_S
    XFORM = lambda p: (NECK[0] + (p[0] - piv[0]) * ca - (p[1] - piv[1]) * sa,
                       NECK[1] + (p[0] - piv[0]) * sa + (p[1] - piv[1]) * ca)
    for side in (-1, 1):  # floppy ears
        ear = spline([(hx + side * 40, hy - 50), (hx + side * 100, hy - 40), (hx + side * 118, hy + 10),
                      (hx + side * 96, hy + 50), (hx + side * 70, hy - 5)])
        shape(ear, FUR_D, 6)
    skull = spline([(hx, hy - 78), (hx + 60, hy - 60), (hx + 70, hy), (hx + 50, hy + 55), (hx + 30, hy + 105),
                    (hx, hy + 118), (hx - 30, hy + 105), (hx - 50, hy + 55), (hx - 70, hy), (hx - 60, hy - 60)])
    shape(skull, FUR, 6)
    oval(hx, hy + 70, 40, 46, CREAM, ow=0)
    # nose, chin up
    fill(spline([(hx - 24, hy + 42), (hx + 24, hy + 42), (hx + 14, hy + 62), (hx, hy + 68), (hx - 14, hy + 62)]), NOSE)
    disc(hx + 7, hy + 48, 5, (120, 110, 110))
    # tiny closed smug mouth
    stroke([(hx, hy + 68), (hx, hy + 88)], 5, INK)
    stroke(spline([(hx - 16, hy + 90), (hx - 6, hy + 94), (hx, hy + 88), (hx + 10, hy + 92), (hx + 20, hy + 84)],
                  closed=False), 5, INK)
    # one drop of gravy on the chin
    fill(spline([(hx + 6, hy + 100), (hx + 13, hy + 112), (hx + 6, hy + 120), (hx - 1, hy + 112)]), GRAVY)
    # eyes rolled up and away
    for ex in (hx - 34, hx + 34):
        oval(ex, hy - 14, 26, 30, (255, 255, 255), ow=5)
        disc(ex + 9, hy - 31, 12, NOSE)
        disc(ex + 13, hy - 35, 4, (255, 255, 255))
        inner = 1 if ex < hx else -1   # inner end of each brow lifted: wide-eyed innocence
        stroke(spline([(ex - 20 * inner, hy - 48), (ex, hy - 55), (ex + 18 * inner, hy - 62)], closed=False), 6, INK)
    # paper crown, perfectly straight
    crown = [(hx - 42, hy - 70), (hx - 46, hy - 112), (hx - 26, hy - 90), (hx - 12, hy - 120), (hx, hy - 92),
             (hx + 14, hy - 120), (hx + 26, hy - 90), (hx + 46, hy - 112), (hx + 42, hy - 70)]
    # counter-rotate so the crown sits level while the head tilts
    cc, cs, ox, oy = math.cos(-tilt), math.sin(-tilt), hx, hy - 74
    crown = [(ox + (x - ox) * cc - (y - oy) * cs, oy + (x - ox) * cs + (y - oy) * cc) for x, y in crown]
    shape(crown, GOLD, 5)
    XFORM = None


def main():
    room()
    lights()
    wreath()
    table()
    gravy_spill()
    pudding()
    platter()
    cracker()
    dog()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample())


if __name__ == "__main__":
    main()
