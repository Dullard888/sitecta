from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from .config import settings
from .naming import safe_stem


def _font(size: int):
    try:
        return ImageFont.truetype("arial.ttf", size)
    except Exception:
        return ImageFont.load_default()


def make_before_after(domain: str, before_path: str | Path, after_path: str | Path) -> Path:
    before = Image.open(before_path).convert("RGB")
    after = Image.open(after_path).convert("RGB")
    target_h = min(max(before.height, after.height), 1200)
    def fit(im: Image.Image) -> Image.Image:
        ratio = target_h / im.height
        return im.resize((max(1, int(im.width * ratio)), target_h))
    before, after = fit(before), fit(after)
    header = 70
    canvas = Image.new("RGB", (before.width + after.width, target_h + header), "white")
    canvas.paste(before, (0, header)); canvas.paste(after, (before.width, header))
    d = ImageDraw.Draw(canvas)
    d.text((20, 18), "СЕЙЧАС", fill="black", font=_font(28))
    d.text((before.width + 20, 18), "ВОЗМОЖНЫЙ РЕДИЗАЙН", fill="black", font=_font(28))
    out = settings.concepts_dir / f"{safe_stem(domain)}_before_after.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, quality=90)
    return out
