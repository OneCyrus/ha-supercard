"""Build the Home Assistant brand assets for the coop_supercard integration.

Sources, all official:
  * play-icon-512.png  -- the 512 px store icon (Supercard app, ch.coop.supercard)
  * SUPERCARD.svg      -- wordmark shipped inside the app bundle (vector path)
  * coop_logo.svg      -- Coop logotype (Wikimedia, brand original)

Nothing here is redrawn by hand: the icon is cropped to its own squircle and the
wordmarks are lifted as coverage masks so they can be recoloured for light/dark
backgrounds without losing their antialiasing.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent / "brand-src"
OUT = Path(__file__).resolve().parent.parent / "custom_components" / "coop_supercard" / "brand"
OUT.mkdir(parents=True, exist_ok=True)

COOP_BLUE = (0, 104, 178)  # #0068B2, the value in the app's CSS and logo SVG
WHITE = (255, 255, 255)


def load_icon() -> Image.Image:
    return Image.open(HERE / "play-icon-512.png").convert("RGBA")


def squash_square(im: Image.Image, size: int) -> Image.Image:
    """Crop to the icon's own alpha bbox and resize, keeping its rounded shape."""
    arr = np.array(im)
    alpha = arr[:, :, 3]
    ys, xs = np.where(alpha > 8)
    box = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    return im.crop(box).resize((size, size), Image.LANCZOS)


def full_bleed_square(im: Image.Image, size: int) -> Image.Image:
    """Square icon at 1:1 content scale.

    The store icon is a squircle inset in a 512 canvas. Cropping to its bbox and
    rescaling would zoom the artwork, so the bbox is centred in a square canvas
    instead: same scale, same transparent corners.
    """
    arr = np.array(im)
    alpha = arr[:, :, 3]
    ys, xs = np.where(alpha > 8)
    crop = im.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(crop, ((size - crop.width) // 2, (size - crop.height) // 2))
    return canvas


def extract_wordmark() -> Image.Image:
    """White 'SUPERCARD' word from the icon, as a clean alpha cutout.

    The blue behind the text is a gradient, so unmixing against one flat colour
    leaves a visible box. Green is the brightest background channel (120-159)
    while the glyphs are 255, so a window on green isolates the text with no
    background bleed and keeps the antialiased edges.
    """
    icon = load_icon()
    region = np.array(icon.crop((30, 184, 482, 231)).convert("RGB")).astype(np.float32)
    green = region[:, :, 1]
    alpha = np.clip((green - 190.0) / 60.0, 0.0, 1.0)
    out = np.zeros((region.shape[0], region.shape[1], 4), dtype=np.uint8)
    out[:, :, :3] = 255
    out[:, :, 3] = (alpha * 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def extract_coop() -> Image.Image:
    """The orange/red coop logotype from the icon's white band."""
    icon = load_icon()
    region = np.array(icon.crop((136, 404, 378, 474)).convert("RGB")).astype(np.float32)
    # Saturation-style alpha: the logotype's darkest channel is near 0, white is 255.
    darkest = region.min(axis=2)
    alpha = np.clip((250.0 - darkest) / 60.0, 0.0, 1.0)
    out = np.zeros((region.shape[0], region.shape[1], 4), dtype=np.uint8)
    out[:, :, :3] = region.astype(np.uint8)
    out[:, :, 3] = (alpha * 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def _trim_alpha(layer: Image.Image, threshold: int = 8) -> Image.Image:
    """Trim fully transparent margins so the lockup has no invisible padding."""
    arr = np.array(layer)
    ys, xs = np.where(arr[:, :, 3] > threshold)
    return layer.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))


def wordmark_trimmed() -> Image.Image:
    return _trim_alpha(extract_wordmark())


def coop_trimmed() -> Image.Image:
    return _trim_alpha(extract_coop())


def tint(layer: Image.Image, colour: tuple[int, int, int]) -> Image.Image:
    out = layer.copy()
    arr = np.array(out)
    arr[:, :, 0] = colour[0]
    arr[:, :, 1] = colour[1]
    arr[:, :, 2] = colour[2]
    return Image.fromarray(arr, "RGBA")


def build_logo(wordmark: Image.Image, coop: Image.Image, colour, width: int) -> Image.Image:
    """Stacked lockup: SUPERCARD over coop, on transparency."""
    pad = 8
    gap = int(width * 0.055)
    wm_w = width - pad * 2
    wm_scale = wm_w / wordmark.width
    wm = wordmark.resize((wm_w, max(1, round(wordmark.height * wm_scale))), Image.LANCZOS)
    if colour is not None:
        wm = tint(wm, colour)

    coop_h = int((width * 0.30) * (coop.height / coop.width))
    cp_scale = coop_h / coop.height
    cp = coop.resize((max(1, round(coop.width * cp_scale)), coop_h), Image.LANCZOS)

    height = wm.height + gap + cp.height + pad * 2
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.alpha_composite(wm, ((width - wm.width) // 2, pad))
    canvas.alpha_composite(cp, ((width - cp.width) // 2, pad + wm.height + gap))
    return canvas


def main() -> None:
    icon = load_icon()

    # --- icon: square, HA supplies the tile -------------------------------
    full = full_bleed_square(icon, 512)
    full.save(OUT / "icon@2x.png")
    full.resize((256, 256), Image.LANCZOS).save(OUT / "icon.png")

    # --- logo: wordmark lockup --------------------------------------------
    wordmark = wordmark_trimmed()
    coop = coop_trimmed()

    light = build_logo(wordmark, coop, COOP_BLUE, 512)
    light.save(OUT / "logo@2x.png")
    light.resize((256, round(light.height * 256 / light.width)), Image.LANCZOS).save(
        OUT / "logo.png"
    )

    dark = build_logo(wordmark, coop, WHITE, 512)
    dark.save(OUT / "dark_logo@2x.png")
    dark.resize((256, round(dark.height * 256 / dark.width)), Image.LANCZOS).save(
        OUT / "dark_logo.png"
    )

    print("wrote:")
    for p in sorted(OUT.iterdir()):
        im = Image.open(p)
        print(f"  {p.name:20s} {im.size[0]}x{im.size[1]} {im.mode}")


if __name__ == "__main__":
    main()
