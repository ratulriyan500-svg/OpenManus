#!/usr/bin/env python3
"""
Generate the installable app icons for the OpenManus chat page.

Source: the official OpenManus logo (assets/logo.jpg, already in this repo).
The two-hands mark is placed on a Ghost White background with a very soft
Neon Pear glow behind it. Run once:  python make_icons.py
Output: icons/icon-512.png, icon-192.png, apple-touch-icon.png, maskable-512.png
"""
import os

from PIL import Image, ImageDraw, ImageFilter

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "assets", "logo.jpg")
OUT = os.path.join(BASE, "icons")


def load_mark():
    src = Image.open(SRC).convert("L")
    w, h = src.size
    top = src.crop((0, 0, w, int(h * 0.68)))  # hands only, above the wordmark
    bbox = top.point(lambda p: 255 - p).getbbox()
    mark_l = top.crop(bbox)
    alpha = mark_l.point(lambda p: 255 - p)  # dark lines -> opaque
    return alpha, mark_l.size


def build(alpha, msize, size, mark_frac, path):
    mw, mh = msize
    canvas = Image.new("RGBA", (size, size), (254, 255, 250, 255))
    # very soft, tight pear aura behind the mark
    glow = Image.new("L", (size, size), 0)
    gd = ImageDraw.Draw(glow)
    r = int(size * 0.30)
    cx, cy = size // 2, int(size * 0.47)
    gd.ellipse([cx - r, cy - r, cx + r, cy + r], fill=34)
    glow = glow.filter(ImageFilter.GaussianBlur(size * 0.07))
    pear = Image.merge(
        "RGBA",
        (
            Image.new("L", (size, size), 210),
            Image.new("L", (size, size), 255),
            Image.new("L", (size, size), 58),
            glow,
        ),
    )
    canvas.alpha_composite(pear)
    tw = int(size * mark_frac)
    th = int(mh * tw / mw)
    a = alpha.resize((tw, th), Image.LANCZOS)
    halo = Image.merge(
        "RGBA",
        (
            Image.new("L", (tw, th), 150),
            Image.new("L", (tw, th), 195),
            Image.new("L", (tw, th), 20),
            a.point(lambda p: int(p * 0.35)),
        ),
    ).filter(ImageFilter.GaussianBlur(max(2, size * 0.010)))
    x = (size - tw) // 2
    y = int(size * 0.47 - th / 2)
    canvas.alpha_composite(halo, (x, y))
    mark = Image.merge(
        "RGBA",
        (
            Image.new("L", (tw, th), 8),
            Image.new("L", (tw, th), 22),
            Image.new("L", (tw, th), 34),
            a,
        ),
    )
    canvas.alpha_composite(mark, (x, y))
    canvas.convert("RGB").save(path, "PNG")
    print("saved", path)


def main():
    os.makedirs(OUT, exist_ok=True)
    alpha, msize = load_mark()
    master = os.path.join(OUT, "_master.png")
    build(alpha, msize, 1024, 0.66, master)
    img = Image.open(master)
    for s, name in [(512, "icon-512.png"), (192, "icon-192.png"), (180, "apple-touch-icon.png")]:
        img.resize((s, s), Image.LANCZOS).save(os.path.join(OUT, name), "PNG")
        print("saved", name)
    mask = os.path.join(OUT, "_maskable.png")
    build(alpha, msize, 1024, 0.54, mask)
    Image.open(mask).resize((512, 512), Image.LANCZOS).save(os.path.join(OUT, "maskable-512.png"), "PNG")
    print("saved maskable-512.png")
    os.remove(master)
    os.remove(mask)


if __name__ == "__main__":
    main()
