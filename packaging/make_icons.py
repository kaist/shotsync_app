"""Generate ShotSync app icons for all platforms from the source logo.

Uses packaging/icons/logo_source.png (the project logo with transparent background)
and places it on a dark rounded-square background to produce:
  - icon.png  (1024x1024, for Linux / general use)
  - icon.ico  (Windows, multi-size)
  - icon.icns (macOS)

Run: uv run python packaging/make_icons.py
"""
import os

from PIL import Image, ImageDraw

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
SIZE = 1024
BG_COLOR = (30, 30, 30, 255)
CORNER_RADIUS = int(SIZE * 0.22)


def create_rounded_bg(size, radius, color):
    """Create a rounded square background with alpha."""
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    bg = Image.new("RGBA", (size, size), color)
    base.paste(bg, (0, 0), mask)
    return base


def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    source_path = os.path.join(OUT_DIR, "logo_source.png")
    if not os.path.exists(source_path):
        raise FileNotFoundError(
            f"Place the project logo at {source_path} before running this script."
        )

    logo = Image.open(source_path).convert("RGBA")

    # Create dark rounded background
    img = create_rounded_bg(SIZE, CORNER_RADIUS, BG_COLOR)

    # Resize logo to fit with 8% padding
    padding = int(SIZE * 0.08)
    logo_size = SIZE - padding * 2
    logo_resized = logo.resize((logo_size, logo_size), Image.Resampling.LANCZOS)

    # Composite logo onto background
    img.paste(logo_resized, (padding, padding), logo_resized)

    png_path = os.path.join(OUT_DIR, "icon.png")
    img.save(png_path)

    ico_path = os.path.join(OUT_DIR, "icon.ico")
    img.save(ico_path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    icns_path = os.path.join(OUT_DIR, "icon.icns")
    img.save(icns_path)

    print("Wrote:", png_path, ico_path, icns_path)


if __name__ == "__main__":
    main()
