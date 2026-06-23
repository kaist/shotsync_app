"""Generate placeholder ShotSync app icons for all platforms.

Produces packaging/icons/icon.png (1024), icon.ico (Windows) and icon.icns (macOS).
Replace with the final artwork later; this is just a stand-in.

Run: uv run python packaging/make_icons.py
"""
import math
import os

from PIL import Image, ImageDraw

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
SIZE = 1024
BG_TOP = (33, 118, 174)      # #2176ae
BG_BOTTOM = (18, 70, 110)    # darker blue
BLADE = (255, 255, 255)
CENTER = (33, 118, 174)


def rounded_gradient(size, radius):
    """Vertical gradient filled into a rounded square (with alpha)."""
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.new("RGBA", (size, size))
    for y in range(size):
        t = y / (size - 1)
        r = int(BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * t)
        g = int(BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * t)
        b = int(BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * t)
        for x in range(size):
            grad.putpixel((x, y), (r, g, b, 255))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    base.paste(grad, (0, 0), mask)
    return base


def draw_aperture(img):
    """Draw a simple 6-blade camera aperture in the center."""
    d = ImageDraw.Draw(img)
    cx = cy = SIZE / 2
    r = SIZE * 0.30
    blades = 6
    # outer hexagon ring
    pts = [
        (cx + r * math.cos(math.radians(60 * i - 90)),
         cy + r * math.sin(math.radians(60 * i - 90)))
        for i in range(blades)
    ]
    d.polygon(pts, fill=BLADE)
    # inner hexagon hole
    inner = r * 0.42
    hole = [
        (cx + inner * math.cos(math.radians(60 * i - 90 + 30)),
         cy + inner * math.sin(math.radians(60 * i - 90 + 30)))
        for i in range(blades)
    ]
    d.polygon(hole, fill=CENTER)
    # blade separators (thin lines from center toward each vertex)
    for i in range(blades):
        ang = math.radians(60 * i - 90)
        d.line([(cx, cy), (cx + r * math.cos(ang), cy + r * math.sin(ang))],
               fill=CENTER, width=max(2, SIZE // 90))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    img = rounded_gradient(SIZE, radius=int(SIZE * 0.22))
    draw_aperture(img)

    png_path = os.path.join(OUT_DIR, "icon.png")
    img.save(png_path)

    ico_path = os.path.join(OUT_DIR, "icon.ico")
    img.save(ico_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    icns_path = os.path.join(OUT_DIR, "icon.icns")
    # Pillow's ICNS writer needs a square RGBA image; 1024 works.
    img.save(icns_path)

    print("Wrote:", png_path, ico_path, icns_path)


if __name__ == "__main__":
    main()
