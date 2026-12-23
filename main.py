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
def fill(pts, col):
    """Fill a polygon (even-odd) given in 1024-space coordinates."""
    rgb = bytes(col)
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
                buf[base + a * 3:base + b * 3] = rgb * (b - a)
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
LIT = (216, 150, 76)
FUR = (222, 164, 98)
FUR_D = (178, 118, 62)
CREAM = (246, 228, 194)
RED = (184, 30, 40)
GOLD = (232, 182, 54)


def room():
    rect(0, 0, W, 612, WALL)
    rect(0, 612, W, H, FLOOR)
    fill([(1024, 640), (1024, 1024), (150, 1024), (720, 640)], LIT)


def table():
    rect(20, 600, 46, 900, (90, 52, 28))
    shape([(-10, 520), (470, 520), (480, 600), (-10, 600)], (122, 74, 42))
    shape([(220, 520), (470, 520), (500, 960), (380, 990), (300, 600), (200, 600)], RED)


def platter():
    oval(360, 560, 120, 34, GOLD)
    oval(360, 560, 104, 27, (250, 248, 240), ow=0)


def dog():
    oval(690, 760, 190, 150, CREAM)
    oval(690, 480, 75, 70, FUR)
    oval(690, 300, 70, 80, FUR)


def main():
    room()
    table()
    platter()
    dog()
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR") or "/output"
    os.makedirs(out_dir, exist_ok=True)
    write_png(os.path.join(out_dir, "entry.png"), downsample())


if __name__ == "__main__":
    main()
