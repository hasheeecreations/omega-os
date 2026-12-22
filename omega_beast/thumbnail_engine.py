from __future__ import annotations

import logging
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

LOG = logging.getLogger("omega_beast.thumbnail")


def _font_path() -> str:
    candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/freefont/FreeSansBold.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return ""


def _three_word_hook(title: str, topic: str) -> str:
    text = re.sub(r"\[[^\]]+\]", " ", title)
    text = re.sub(r"[^A-Za-z0-9' ]+", " ", text)
    words = [word.upper() for word in text.split() if len(word) > 2]
    stop = {"THE", "AND", "FOR", "WITH", "FROM", "THIS", "THAT", "WHAT", "HOW", "WHY", "ABOUT"}
    picked = [word for word in words if word not in stop][:3]
    if len(picked) < 3:
        extra = [word.upper() for word in topic.split() if len(word) > 2 and word.upper() not in picked]
        picked.extend(extra[:3 - len(picked)])
    return " ".join((picked + ["EXPLAINED", "NOW", ""])[:3])


def _fit_text(text: str, font_path: str, max_width: int, start_size: int = 118) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for size in range(start_size, 42, -3):
        font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
        if font.getlength(text) <= max_width:
            return font
    return ImageFont.truetype(font_path, 42) if font_path else ImageFont.load_default()


def build_thumbnail(subject_image: Path | None, title: str, topic: str, output: Path,
                    variant: int = 0, thumbnail_text: str | None = None) -> Path:
    width, height = 1280, 720
    if subject_image and subject_image.exists():
        try:
            source = Image.open(subject_image).convert("RGB")
        except OSError:
            source = Image.new("RGB", (width, height), (6, 14, 28))
    else:
        source = Image.new("RGB", (width, height), (6, 14, 28))
        draw = ImageDraw.Draw(source)
        for y in range(height):
            t = y / height
            color = (int(4 + 12 * t), int(10 + 26 * t), int(22 + 40 * t))
            draw.line((0, y, width, y), fill=color)
    # Preserve a sharp foreground layer and a blurred, darker canvas behind it.
    background = ImageOps.fit(source, (width, height), method=Image.Resampling.LANCZOS)
    background = background.filter(ImageFilter.GaussianBlur(radius=18))
    background = ImageEnhance.Contrast(background).enhance(1.35)
    background = ImageEnhance.Color(background).enhance(1.45)
    foreground = ImageOps.fit(source, (int(width * 0.63), int(height * 1.06)),
                              method=Image.Resampling.LANCZOS, centering=(0.78, 0.5))
    foreground = ImageEnhance.Contrast(foreground).enhance(1.16)
    foreground = ImageEnhance.Color(foreground).enhance(1.32)
    mask = Image.new("L", foreground.size, 0)
    md = ImageDraw.Draw(mask)
    md.ellipse((-180, -130, foreground.width + 160, foreground.height + 130), fill=255)
    background.paste(foreground, (int(width * 0.37), -20), mask)

    # Radial vignette darkens the left copy area while preserving the subject.
    vignette = Image.new("L", (width, height), 0)
    pix = vignette.load()
    center_x, center_y = width * 0.46, height * 0.47
    max_distance = (center_x ** 2 + center_y ** 2) ** 0.5
    for y in range(height):
        for x in range(width):
            distance = ((x - center_x) ** 2 + (y - center_y) ** 2) ** 0.5
            strength = min(190, int(185 * (distance / max_distance) ** 1.4))
            pix[x, y] = strength
    shade = Image.new("RGB", (width, height), (0, 0, 0))
    background = Image.composite(shade, background, vignette)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle((0, 0, int(width * 0.52), height), fill=(3, 8, 20, 72))
    accent = [(255, 205, 48), (45, 220, 235), (255, 102, 86)][variant % 3]
    draw.rounded_rectangle((54, 72, 252, 118), radius=12, fill=accent + (245,))
    badge_font = ImageFont.truetype(_font_path(), 22) if _font_path() else ImageFont.load_default()
    draw.text((73, 83), "THE DEEP DIVE", font=badge_font, fill=(5, 10, 20, 255))
    words = (thumbnail_text or _three_word_hook(title, topic)).split()[:3]
    phrase = "\n".join(" ".join(words[index:index + 1]) for index in range(len(words)))
    font_path = _font_path()
    font = _fit_text(" ".join(words), font_path, 600, 110)
    # Render each word on its own line to keep three-word copy readable at mobile size.
    word_font = ImageFont.truetype(font_path, min(142, int(getattr(font, 'size', 110)) + 16)) if font_path else ImageFont.load_default()
    y = 185
    for index, word in enumerate(words):
        bbox = draw.textbbox((0, 0), word, font=word_font, stroke_width=0)
        line_w = bbox[2] - bbox[0]
        x = 58
        word_color = accent if index == 1 else (255, 255, 255)
        draw.text((x + 7, y + 9), word, font=word_font, fill=(0, 0, 0, 240),
                  stroke_width=10, stroke_fill=(0, 0, 0, 245))
        draw.text((x, y), word, font=word_font, fill=word_color + (255,),
                  stroke_width=4, stroke_fill=(2, 6, 14, 255))
        y += max(120, bbox[3] - bbox[1] + 28)
    draw.rectangle((58, 652, 420, 660), fill=accent + (255,))
    background = Image.alpha_composite(background.convert("RGBA"), overlay)
    background = ImageEnhance.Sharpness(background.convert("RGB")).enhance(1.25)
    output.parent.mkdir(parents=True, exist_ok=True)
    background.save(output, format="JPEG", quality=93, optimize=True, progressive=True)
    return output


def build_thumbnail_variants(subject_image: Path | None, title: str, topic: str,
                             output_dir: Path, count: int = 3,
                             thumbnail_text: str | None = None) -> list[Path]:
    """Create three visual CTR variants; the YouTube API can attach only one at a time."""
    output_dir.mkdir(parents=True, exist_ok=True)
    count = max(1, min(3, int(count)))
    paths = []
    for variant in range(count):
        path = output_dir / f"thumbnail-variant-{variant + 1}.jpg"
        build_thumbnail(subject_image, title, topic, path, variant=variant, thumbnail_text=thumbnail_text)
        paths.append(path)
    return paths
