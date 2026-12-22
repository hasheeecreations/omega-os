from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageFont

from .voice_engine import WordTiming
from .utils import run_command

LOG = logging.getLogger("omega_beast.visuals")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "OMEGA-BEAST/2.0 (open-media research)"})
ALLOWED_LICENSES = ("cc0", "public domain", "public-domain", "cc by", "cc-by", "cc by-sa", "cc-by-sa")
BLOCKED_LICENSES = ("nc", "noncommercial", "no derivatives", "nd")


@dataclass
class Scene:
    start: float
    end: float
    visual_query: str
    words: list[WordTiming]
    media_path: Path | None = None
    attribution: dict[str, Any] | None = None

    @property
    def duration(self) -> float:
        return max(0.15, self.end - self.start)


def plan_scenes(words: list[WordTiming], duration: float, max_seconds: float = 3.6) -> list[Scene]:
    if not words:
        return [Scene(0.0, duration, "cinematic abstract motion background", [])]
    result: list[Scene] = []
    current: list[WordTiming] = []
    start = 0.0
    for word in words:
        if not current:
            start = max(0.0, word.start)
        elapsed = max(0.0, word.end - start)
        query_changed = current and word.segment_index != current[-1].segment_index
        if current and (elapsed >= max_seconds or (query_changed and elapsed >= 2.4)):
            end = max(current[-1].end, start + 0.15)
            result.append(Scene(start, end, current[0].visual_query, current))
            current = []
            start = max(0.0, word.start)
        current.append(word)
    if current:
        end = max(current[-1].end, duration)
        result.append(Scene(start, end, current[0].visual_query, current))
    if result:
        result[0].start = 0.0
        result[-1].end = max(result[-1].end, duration)
        for idx in range(1, len(result)):
            result[idx].start = result[idx - 1].end
            if result[idx].end <= result[idx].start:
                result[idx].end = result[idx].start + 0.2
    return result


def _metadata_value(meta: dict[str, Any], key: str, default: str = "") -> str:
    value = meta.get(key, default)
    if isinstance(value, dict):
        return str(value.get("value", default))
    return str(value or default)


def _allowed_license(value: str) -> bool:
    normalized = value.lower().replace("https://", "").replace("http://", "").strip()
    if any(token in normalized for token in BLOCKED_LICENSES):
        return False
    if normalized in {"cc0", "pdm", "by", "by-sa", "public domain"}:
        return True
    if "creativecommons.org/publicdomain/" in normalized:
        return True
    if "creativecommons.org/licenses/by/" in normalized or "creativecommons.org/licenses/by-sa/" in normalized:
        return True
    return any(token in normalized for token in ALLOWED_LICENSES)


class FreeMediaFetcher:
    """Keyless image/video discovery; only downloads media with an explicit permissive license."""

    def __init__(self, media_dir: Path):
        self.media_dir = media_dir
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.cache: dict[str, tuple[Path | None, dict[str, Any] | None]] = {}

    def _download(self, url: str, suffix: str, stem: str) -> Path | None:
        try:
            response = SESSION.get(url, timeout=(10, 40), stream=True)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").lower()
            if not (content_type.startswith("image/") or content_type.startswith("video/") or suffix in {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".webm", ".ogv"}):
                return None
            path = self.media_dir / f"{stem}{suffix}"
            total = 0
            with path.open("wb") as output:
                for chunk in response.iter_content(1024 * 256):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 120 * 1024 * 1024:
                        output.close()
                        path.unlink(missing_ok=True)
                        LOG.warning("Skipped oversized media file")
                        return None
                    output.write(chunk)
            if total < 2048:
                path.unlink(missing_ok=True)
                return None
            return path
        except requests.RequestException as exc:
            LOG.debug("Media download failed: %s", exc)
            return None

    def _openverse_image(self, query: str, stem: str) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            response = SESSION.get(
                "https://api.openverse.org/v1/images/",
                params={"q": query, "page_size": 8, "license": "cc0,pdm,by,by-sa"},
                timeout=15,
            )
            response.raise_for_status()
            results = response.json().get("results", [])
            results = sorted(
                results,
                key=lambda item: int(item.get("width") or 0) * int(item.get("height") or 0),
                reverse=True,
            )
            for item in results:
                license_name = str(item.get("license", ""))
                license_url = str(item.get("license_url", ""))
                if not (_allowed_license(license_name) or _allowed_license(license_url)):
                    continue
                url = item.get("url") or item.get("thumbnail")
                if not url:
                    continue
                suffix = Path(url.split("?")[0]).suffix.lower()
                if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
                    suffix = ".jpg"
                path = self._download(url, suffix, stem)
                if path:
                    info = {
                        "provider": "Openverse",
                        "title": item.get("title", "Untitled"),
                        "creator": item.get("creator", "Unknown"),
                        "license": license_name,
                        "license_url": license_url,
                        "source_url": item.get("foreign_landing_url", ""),
                    }
                    return path, info
        except (requests.RequestException, ValueError, TypeError) as exc:
            LOG.debug("Openverse lookup failed: %s", exc)
        return None, None

    def _commons_image(self, query: str, stem: str) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            response = SESSION.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
                    "gsrnamespace": 6, "gsrlimit": 8, "prop": "imageinfo", "iiprop": "url|extmetadata",
                    "iiurlwidth": 1600, "format": "json",
                },
                timeout=18,
            )
            response.raise_for_status()
            pages = response.json().get("query", {}).get("pages", {})
            for page in pages.values():
                info = (page.get("imageinfo") or [{}])[0]
                meta = info.get("extmetadata", {})
                license_name = _metadata_value(meta, "LicenseShortName")
                license_url = _metadata_value(meta, "LicenseUrl")
                if not (_allowed_license(license_name) or _allowed_license(license_url)):
                    continue
                url = info.get("thumburl") or info.get("url")
                if not url:
                    continue
                suffix = Path(url.split("?")[0]).suffix.lower()
                if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
                    suffix = ".jpg"
                path = self._download(url, suffix, stem)
                if path:
                    info_dict = {
                        "provider": "Wikimedia Commons",
                        "title": page.get("title", "Untitled"),
                        "creator": _metadata_value(meta, "Artist", "Unknown"),
                        "license": license_name,
                        "license_url": license_url,
                        "source_url": info.get("descriptionurl", ""),
                        "attribution_required": True,
                    }
                    return path, info_dict
        except (requests.RequestException, ValueError, TypeError) as exc:
            LOG.debug("Wikimedia Commons lookup failed: %s", exc)
        return None, None

    def _internet_archive_video(self, query: str, stem: str) -> tuple[Path | None, dict[str, Any] | None]:
        try:
            terms = " AND ".join(f'title:"{term}"' for term in re.findall(r"[a-zA-Z0-9]{3,}", query)[:3])
            search_q = f"mediatype:movies AND ({terms or 'mediatype:movies'})"
            response = SESSION.get(
                "https://archive.org/advancedsearch.php",
                params={"q": search_q, "fl[]": ["identifier", "title", "licenseurl"], "rows": 5, "output": "json"},
                timeout=18,
            )
            response.raise_for_status()
            docs = response.json().get("response", {}).get("docs", [])
            for doc in docs:
                identifier = str(doc.get("identifier", ""))
                license_url = str(doc.get("licenseurl", ""))
                if not identifier or not _allowed_license(license_url):
                    continue
                meta_response = SESSION.get(f"https://archive.org/metadata/{quote(identifier, safe='')}", timeout=18)
                meta_response.raise_for_status()
                meta = meta_response.json()
                candidate = next((f for f in meta.get("files", []) if str(f.get("name", "")).lower().endswith(".mp4") and int(f.get("size", 0) or 0) < 120 * 1024 * 1024), None)
                if not candidate:
                    candidate = next((f for f in meta.get("files", []) if str(f.get("name", "")).lower().endswith(".webm") and int(f.get("size", 0) or 0) < 120 * 1024 * 1024), None)
                if not candidate:
                    continue
                media_url = f"https://archive.org/download/{quote(identifier, safe='')}/{quote(str(candidate['name']), safe='')}"
                path = self._download(media_url, Path(str(candidate["name"])).suffix.lower(), stem)
                if path:
                    return path, {
                        "provider": "Internet Archive",
                        "title": doc.get("title", identifier),
                        "creator": meta.get("metadata", {}).get("creator", "Unknown"),
                        "license": license_url,
                        "license_url": license_url,
                        "source_url": f"https://archive.org/details/{identifier}",
                    }
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            LOG.debug("Internet Archive lookup failed: %s", exc)
        return None, None

    def _pixabay_image(self, query: str, stem: str) -> tuple[Path | None, dict[str, Any] | None]:
        key = __import__("os").getenv("PIXABAY_API_KEY", "").strip()
        if not key:
            return None, None
        try:
            response = SESSION.get(
                "https://pixabay.com/api/",
                params={"key": key, "q": query, "image_type": "photo", "safesearch": "true",
                        "per_page": 12, "min_width": 1200, "order": "popular"},
                timeout=18,
            )
            response.raise_for_status()
            hits = sorted(response.json().get("hits", []),
                          key=lambda item: int(item.get("imageWidth", 0)) * int(item.get("imageHeight", 0)),
                          reverse=True)
            for item in hits:
                url = item.get("largeImageURL") or item.get("webformatURL")
                if not url:
                    continue
                path = self._download(url, ".jpg", stem)
                if path:
                    return path, {
                        "provider": "Pixabay",
                        "title": item.get("tags", query),
                        "creator": item.get("user", "Pixabay contributor"),
                        "license": "Pixabay Content License",
                        "license_url": "https://pixabay.com/service/license-summary/",
                        "source_url": item.get("pageURL", ""),
                    }
        except (requests.RequestException, ValueError, TypeError) as exc:
            LOG.debug("Pixabay lookup failed (%s)", type(exc).__name__)
        return None, None

    def fetch(self, query: str, index: int) -> tuple[Path | None, dict[str, Any] | None]:
        cache_key = re.sub(r"\W+", " ", query.lower()).strip()
        if cache_key in self.cache:
            return self.cache[cache_key]
        stem = hashlib.sha1(f"{cache_key}-{index}".encode("utf-8")).hexdigest()[:14]
        path, info = self._pixabay_image(query, stem)
        if not path:
            path, info = self._internet_archive_video(query, stem)
        if not path:
            path, info = self._openverse_image(query, stem)
        if not path:
            path, info = self._commons_image(query, stem)
        self.cache[cache_key] = (path, info)
        return path, info


def create_fallback_image(path: Path, query: str, width: int, height: int, seed: int) -> Path:
    rng = random.Random(seed)
    base_w, base_h = 360, 640
    image = Image.new("RGB", (base_w, base_h))
    c1 = (5 + rng.randrange(10), 12 + rng.randrange(12), 28 + rng.randrange(20))
    c2 = (18 + rng.randrange(15), 48 + rng.randrange(30), 70 + rng.randrange(40))
    draw = ImageDraw.Draw(image, "RGBA")
    for y in range(base_h):
        t = y / max(1, base_h - 1)
        row = tuple(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
        draw.line((0, y, base_w, y), fill=row + (255,))
    center = (int(base_w * 0.72), int(base_h * 0.35))
    for radius in range(20, int(min(base_w, base_h) * 0.55), 25):
        draw.ellipse((center[0] - radius, center[1] - radius, center[0] + radius, center[1] + radius), outline=(90, 205, 230, 36), width=2)
    for _ in range(24):
        x, y = rng.randrange(base_w), rng.randrange(base_h)
        r = rng.randrange(2, 8)
        draw.ellipse((x-r, y-r, x+r, y+r), fill=(110, 210, 235, rng.randrange(12, 35)))
    font = ImageFont.load_default()
    words = re.findall(r"[A-Za-z0-9']+", query.upper())[:5]
    label = "  /  ".join(words)[:55]
    if label:
        draw.rounded_rectangle((20, int(base_h * .78), base_w - 20, int(base_h * .91)), radius=10, fill=(0, 0, 0, 105), outline=(115, 210, 230, 85), width=1)
        draw.text((28, int(base_h * .815)), label, fill=(240, 248, 255, 235), font=font)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=92)
    return path


def render_scene(scene: Scene, index: int, media_fetcher: FreeMediaFetcher, work_dir: Path, width: int, height: int, fps: int) -> tuple[Path, dict[str, Any] | None]:
    query = scene.visual_query or "cinematic documentary background"
    media_path, attribution = media_fetcher.fetch(query, index)
    if media_path is None:
        fallback_key = hashlib.sha1(query.lower().encode("utf-8")).hexdigest()[:12]
        fallback_path = work_dir / f"fallback_{fallback_key}.jpg"
        if not fallback_path.exists():
            create_fallback_image(fallback_path, query, width, height, index + 42)
        media_path = fallback_path
        attribution = {"provider": "OMEGA generated visual", "title": query, "license": "original generated abstract visual"}
    output = work_dir / f"scene_{index:04d}.mp4"
    scaled_w, scaled_h = int(width * 1.12), int(height * 1.12)
    vf = (
        f"scale={scaled_w}:{scaled_h}:force_original_aspect_ratio=increase,crop={scaled_w}:{scaled_h},"
        f"zoompan=z='min(zoom+0.00065,1.12)':"
        f"x='iw/2-(iw/zoom/2)+sin(on/7)*5':y='ih/2-(ih/zoom/2)+cos(on/9)*4':"
        f"d=1:s={width}x{height}:fps={fps},"
        "eq=contrast=1.08:saturation=1.13:brightness=-0.01,vignette=PI/4,format=yuv420p"
    )
    if media_path.suffix.lower() in {".mp4", ".webm", ".ogv", ".mov"}:
        command = ["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(media_path), "-t", f"{scene.duration:.3f}", "-vf", vf, "-an", "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", str(output)]
    else:
        command = ["ffmpeg", "-y", "-loop", "1", "-framerate", str(fps), "-i", str(media_path), "-t", f"{scene.duration:.3f}", "-vf", vf, "-an", "-r", str(fps), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", str(output)]
    run_command(command, timeout=max(180, int(scene.duration * 10)))
    return output, attribution


def write_attribution_manifest(items: list[dict[str, Any]], path: Path) -> None:
    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        if not item:
            continue
        key = str(item.get("source_url") or item.get("title") or item)
        unique[key] = item
    path.write_text(json.dumps(list(unique.values()), ensure_ascii=False, indent=2), encoding="utf-8")
