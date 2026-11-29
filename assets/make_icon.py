"""Generate the app icon (1024x1024 PNG): pastel sky-to-pink style, maple leaf, EXP + EXP bar.

Usage: python assets/make_icon.py assets/icon_1024.png
"""
import math
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

S = 1024
out = sys.argv[1]
# --full-bleed: a plain square filling the canvas, for macOS 26+, which applies its
# own rounded mask (an icon with its own rounded corners and transparent margin gets
# shrunk onto a grey tile). Without it: the rounded, shadowed version (Windows .ico).
FULL_BLEED = "--full-bleed" in sys.argv
SUP = "/System/Library/Fonts/Supplemental/"
PINK = (238, 92, 132)
PINK_DARK = (214, 64, 108)


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def vgrad(w, h, stops):
    """stops: list of (t, rgb)."""
    g = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(g)
    for y in range(h):
        t = y / max(1, h - 1)
        for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
            if t0 <= t <= t1:
                c = lerp(c0, c1, (t - t0) / max(1e-6, t1 - t0))
                break
        d.line([(0, y), (w, y)], fill=c + (255,))
    return g


def hgrad(w, h, left, right):
    g = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(g)
    for x in range(w):
        d.line([(x, 0), (x, h)], fill=lerp(left, right, x / max(1, w - 1)) + (255,))
    return g


def rmask(w, h, r):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], r, fill=255)
    return m


def maple_leaf_mask(cx, cy, r):
    """Soft, rounded 5-lobed maple leaf (pointing up) as an L mask."""
    big = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(big)
    for ang, length, width in [(0, 1.0, 0.30), (54, 0.88, 0.27), (-54, 0.88, 0.27),
                               (112, 0.64, 0.22), (-112, 0.64, 0.22)]:
        a = math.radians(ang - 90)
        ux, uy = math.cos(a), math.sin(a)       # along lobe
        px, py = -uy, ux                         # across lobe
        pts = []
        n = 40
        for side in (1, -1):
            rng = range(n + 1) if side == 1 else range(n, -1, -1)
            for i in rng:
                s = i / n
                w = width * r * (math.sin(math.pi * min(1.0, s * 1.6)) ** 0.6 if s < 0.3125 else (1 - s) / 0.6875)
                along = s * length * r
                pts.append((cx + ux * along + px * w * side, cy + uy * along + py * w * side))
        d.polygon(pts, fill=255)
    d.ellipse([cx - r * 0.30, cy - r * 0.30, cx + r * 0.30, cy + r * 0.30], fill=255)
    # round off the joins
    big = big.filter(ImageFilter.GaussianBlur(5)).point(lambda v: 255 if v > 120 else 0)
    return big.filter(ImageFilter.GaussianBlur(1.2))


def blossom(draw, cx, cy, r, color):
    for k in range(5):
        a = math.radians(k * 72 - 90)
        px, py = cx + math.cos(a) * r * 0.55, cy + math.sin(a) * r * 0.55
        draw.ellipse([px - r * 0.5, py - r * 0.5, px + r * 0.5, py + r * 0.5], fill=color)
    draw.ellipse([cx - r * 0.25, cy - r * 0.25, cx + r * 0.25, cy + r * 0.25], fill=(255, 235, 240, 255))


img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# --- plate ---
P, R, off = (S, 0, 0) if FULL_BLEED else (824, 185, (S - 824) // 2)
if not FULL_BLEED:
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([off, off + 14, off + P, off + P + 14], R, fill=(120, 40, 70, 90))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))

plate = vgrad(P, P, [(0, (140, 214, 245)), (0.45, (250, 246, 250)), (1, (246, 160, 186))])
deco = Image.new("RGBA", (P, P), (0, 0, 0, 0))
dd = ImageDraw.Draw(deco)
for (x, y, r, a) in [(95, 120, 34, 200), (720, 110, 40, 190), (690, 330, 22, 170), (110, 420, 24, 160),
                     (80, 700, 30, 150), (735, 720, 26, 150), (330, 70, 16, 170)]:
    blossom(dd, x, y, r, (246, 150, 178, a))
for (x, y, r) in [(220, 60, 9), (600, 60, 7), (40, 300, 8), (780, 520, 8), (400, 770, 9)]:
    dd.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 220))
plate.alpha_composite(deco.filter(ImageFilter.GaussianBlur(1)))
plate.putalpha(rmask(P, P, R))
img.alpha_composite(plate, (off, off))

# --- maple leaf (veins) + level-up badge ---
lcx, lcy, lr = 512, 345, 230
lmask = maple_leaf_mask(lcx, lcy, lr)
ls = Image.new("RGBA", (S, S), (200, 70, 110, 0))
ls.putalpha(lmask.point(lambda v: v * 120 // 255))
img.alpha_composite(ls.filter(ImageFilter.GaussianBlur(12)), (0, 12))
rim = Image.new("RGBA", (S, S), (255, 228, 236, 255))
img.paste(rim, (0, 0), lmask.filter(ImageFilter.MaxFilter(13)))
leaf_fill = vgrad(S, S, [(0, (255, 196, 212)), (0.22, (250, 150, 178)), (0.5, (234, 98, 138)), (1, (234, 98, 138))])
img.paste(leaf_fill, (0, 0), lmask)
d = ImageDraw.Draw(img)
for ang, length in [(0, 0.78), (54, 0.68), (-54, 0.68), (112, 0.48), (-112, 0.48)]:
    a = math.radians(ang - 90)
    d.line([(lcx, lcy + lr * 0.12), (lcx + math.cos(a) * lr * length, lcy + math.sin(a) * lr * length)],
           fill=(255, 220, 232, 200), width=9)
d.line([(lcx, lcy + lr * 0.1), (lcx, lcy + lr * 0.62)], fill=(214, 74, 116, 255), width=18)
# level-up badge
bxc, byc = 668, 205
d.ellipse([bxc - 66, byc - 66, bxc + 66, byc + 66], fill=(255, 255, 255, 255))
d.ellipse([bxc - 56, byc - 56, bxc + 56, byc + 56], fill=(255, 196, 60, 255))
d.polygon([(bxc, byc - 36), (bxc + 34, byc + 2), (bxc + 13, byc + 2), (bxc + 13, byc + 36),
           (bxc - 13, byc + 36), (bxc - 13, byc + 2), (bxc - 34, byc + 2)], fill=(255, 255, 255, 255))

# --- "EXP" wordmark: white fill, thick pink outline ---
font = ImageFont.truetype(SUP + "Arial Rounded Bold.ttf", 250)
text = "EXP"
bb = d.textbbox((0, 0), text, font=font)
tw = bb[2] - bb[0]
tx, ty = (S - tw) // 2 - bb[0], 560 - bb[1]
# Outline by dilating the glyph mask (PIL's stroke leaves holes where contours overlap)
tmask = Image.new("L", (S, S), 0)
ImageDraw.Draw(tmask).text((tx, ty), text, font=font, fill=255)
omask = tmask.filter(ImageFilter.GaussianBlur(16)).point(lambda v: 255 if v > 20 else 0)
ImageDraw.floodfill(omask, (0, 0), 128)            # mark the outside...
omask = omask.point(lambda v: 0 if v == 128 else 255).filter(ImageFilter.GaussianBlur(1.5))  # ...fill any enclosed gaps
sh = Image.new("RGBA", (S, S), (190, 60, 100, 0))
sh.putalpha(omask.point(lambda v: v * 90 // 255))
img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(8)), (0, 8))
img.paste(Image.new("RGBA", (S, S), PINK + (255,)), (0, 0), omask)
img.paste(Image.new("RGBA", (S, S), (255, 255, 255, 255)), (0, 0), tmask)
d = ImageDraw.Draw(img)

# --- EXP bar ---
bx, by, bw, bh = 200, 838, 624, 56
d.rounded_rectangle([bx - 8, by - 8, bx + bw + 8, by + bh + 8], (bh + 16) // 2, fill=PINK_DARK + (255,))
d.rounded_rectangle([bx, by, bx + bw, by + bh], bh // 2, fill=(255, 232, 240, 255))
fw = int(bw * 0.7)
fill = hgrad(fw, bh, (255, 200, 60), (255, 236, 120))
fill.putalpha(rmask(fw, bh, bh // 2))
img.alpha_composite(fill, (bx, by))
shine = Image.new("RGBA", (fw, bh), (0, 0, 0, 0))
ImageDraw.Draw(shine).rounded_rectangle([12, 7, fw - 12, bh // 2 - 3], bh // 4, fill=(255, 255, 255, 120))
img.alpha_composite(shine, (bx, by))
# sparkle at the fill edge
sx, sy = bx + fw - 4, by + bh // 2
sp = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(sp).ellipse([sx - 34, sy - 34, sx + 34, sy + 34], fill=(255, 255, 220, 170))
img.alpha_composite(sp.filter(ImageFilter.GaussianBlur(12)))
for (dx, dy) in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
    l = 44
    d.polygon([(sx + dx * l, sy + dy * l), (sx + dy * 8, sy - dx * 8), (sx - dy * 8, sy + dx * 8)], fill=(255, 255, 240, 255))

img.save(out)
print("saved", out)
