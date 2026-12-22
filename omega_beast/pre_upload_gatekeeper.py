from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageEnhance, ImageStat

from .utils import media_duration

LOG = logging.getLogger("omega_beast.pre_upload_gatekeeper")


@dataclass
class PassResult:
    name: str
    passed: bool
    score: int
    details: list[str] = field(default_factory=list)
    repaired: list[str] = field(default_factory=list)


@dataclass
class AuditReport:
    video_path: str
    kind: str
    score: int
    passed: bool
    passes: list[PassResult]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _probe(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def _ass_dialogues(path: Path) -> list[tuple[float, float, str]]:
    dialogues = []
    pattern = re.compile(r"^Dialogue:\s*\d+,([^,]+),([^,]+),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$")
    def parse(value: str) -> float:
        hour, minute, second = value.split(":")
        return int(hour) * 3600 + int(minute) * 60 + float(second)
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        match = pattern.match(line.strip())
        if match:
            try:
                dialogues.append((parse(match.group(1)), parse(match.group(2)), match.group(3)))
            except ValueError:
                continue
    return dialogues


def _loudness(path: Path) -> float | None:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af",
         "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    match = re.search(r'\{\s*"input_i"\s*:\s*"(-?[\d.]+)"', proc.stderr)
    return float(match.group(1)) if match else None


def _fix_thumbnail(path: Path) -> None:
    with Image.open(path) as source:
        image = ImageEnhance.Contrast(source.convert("RGB")).enhance(1.18)
        image = ImageEnhance.Sharpness(image).enhance(1.12)
        image.save(path, format="JPEG", quality=88, optimize=True)


def _technical(video_path: Path, kind: str, duration_bounds: tuple[float, float]) -> PassResult:
    details = []
    try:
        probe = _probe(video_path)
        streams = probe.get("streams", [])
        video = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
        expected = (1920, 1080) if kind == "long" else (1080, 1920)
        if (int(video.get("width", 0)), int(video.get("height", 0))) != expected:
            details.append(f"Expected resolution {expected}, found {(video.get('width'), video.get('height'))}")
        if video.get("codec_name") != "h264":
            details.append(f"Expected H.264, found {video.get('codec_name')}")
        if audio.get("codec_name") != "aac":
            details.append(f"Expected AAC, found {audio.get('codec_name')}")
        duration = float(probe.get("format", {}).get("duration", 0))
        if not duration_bounds[0] <= duration <= duration_bounds[1]:
            details.append(f"Duration {duration:.2f}s outside {duration_bounds}")
        loudness = _loudness(video_path)
        if loudness is not None and not -16.5 <= loudness <= -11.5:
            details.append(f"Integrated loudness {loudness:.1f} LUFS outside -16 to -12 LUFS")
        if not details:
            return PassResult("technical", True, 100,
                              ["ffprobe confirms resolution, H.264/AAC, duration",
                               f"Integrated loudness: {loudness if loudness is not None else 'not measured'}"])
    except Exception as exc:
        details.append(f"Technical audit failed ({type(exc).__name__})")
    return PassResult("technical", False, 0, details)


def _visual_copyright(caption_paths: list[Path], credits: list[dict[str, Any]],
                      script_text: str, duration: float) -> PassResult:
    details = []
    if not caption_paths:
        details.append("No ASS caption files supplied")
    else:
        total_events = 0
        for path in caption_paths:
            if not path.exists():
                details.append(f"Missing ASS file: {path.name}")
                continue
            total_events += len(_ass_dialogues(path))
        if total_events < max(5, int(duration / 15)):
            details.append("ASS caption event density is too low for the full narration")
    if not credits:
        details.append("No media licence manifest supplied")
    else:
        allowed = ("cc0", "public domain", "public-domain", "cc by", "cc-by", "cc by-sa",
                   "cc-by-sa", "pixabay content license", "original generated")
        for item in credits:
            value = str(item.get("license") or "").lower()
            if not any(token in value for token in allowed):
                details.append(f"Unverified media licence: {item.get('title', 'unnamed asset')}")
    risky = ("graphic gore", "weapon instructions", "explicit injury detail", "sexual violence description")
    for phrase in risky:
        if phrase in script_text.lower():
            details.append(f"Sensitive-content safeguard triggered: {phrase}")
    return PassResult("visual_copyright", not details, 100 if not details else 0, details)


def _thumbnail(path: Path | None, required: bool) -> PassResult:
    if not path or not path.exists():
        return PassResult("thumbnail", not required, 100 if not required else 0,
                          [] if not required else ["Long-form custom thumbnail missing"])
    details, repaired = [], []
    try:
        with Image.open(path) as source:
            if source.size != (1280, 720):
                details.append(f"Expected 1280x720, found {source.size}")
            stat = ImageStat.Stat(source.convert("RGB"))
            variance = sum(stat.stddev) / 3
            if variance < 22:
                details.append(f"Low contrast variance: {variance:.1f}")
        if path.stat().st_size >= 2 * 1024 * 1024:
            _fix_thumbnail(path)
            repaired.append("Recompressed thumbnail")
        if path.stat().st_size >= 2 * 1024 * 1024:
            details.append("Thumbnail remains over 2 MB")
        if not details:
            return PassResult("thumbnail", True, 100, ["1280x720; under 2 MB; contrast checked"], repaired)
    except Exception as exc:
        details.append(f"Thumbnail audit failed ({type(exc).__name__})")
    return PassResult("thumbnail", False, 0, details, repaired)


def _seo(metadata: dict[str, Any], kind: str, thumbnail_text: str = "") -> PassResult:
    details = []
    title = str(metadata.get("title", "")).strip()
    description = str(metadata.get("description", "")).strip()
    tags = [str(x).strip() for x in metadata.get("tags", []) if str(x).strip()]
    minimum = 800 if kind == "long" else 300
    if not 35 <= len(title) <= 60:
        details.append(f"Title length must be 35–60 chars; found {len(title)}")
    keyword = str(metadata.get("primary_keyword") or "")
    if keyword and keyword.casefold() not in title[:40].casefold():
        details.append("Primary keyword is not front-loaded within 40 characters")
    if len(description) < minimum:
        details.append(f"Description must be at least {minimum} characters")
    stamps = re.findall(r"(?m)^(\d{2}:\d{2})\s+", description)
    if not stamps or stamps[0] != "00:00":
        details.append("Description is missing a 00:00 chapter")
    else:
        values = [int(x[:2]) * 60 + int(x[3:]) for x in stamps]
        if values != sorted(values):
            details.append("Chapter timestamps are not chronological")
    hashtags = set(re.findall(r"(?<!\w)#\w+", description))
    if not 3 <= len(hashtags) <= 5:
        details.append(f"Expected 3–5 hashtags; found {len(hashtags)}")
    tag_chars = sum(len(x) for x in tags) + max(0, len(tags) - 1)
    if not 12 <= len(tags) <= 20:
        details.append(f"Expected 12–20 tags; found {len(tags)}")
    if tag_chars > 500:
        details.append(f"Tags exceed 500 characters ({tag_chars})")
    if thumbnail_text and thumbnail_text.casefold() in title.casefold():
        details.append("Title duplicates thumbnail wording")
    return PassResult("seo", not details, 100 if not details else 0,
                      ["SEO metadata validated"] if not details else details)


def _retention(script_text: str, metadata: dict[str, Any], winning_patterns: dict[str, Any] | None) -> PassResult:
    details = []
    first = re.split(r"(?<=[.!?])\s+", script_text.strip())[:2]
    if sum(len(re.findall(r"\w+", item)) for item in first) < 12:
        details.append("Opening hook is too short")
    lower = script_text.lower()
    open_loops = sum(1 for cue in ("before we reveal", "but here's the twist", "what happened next",
                                   "the key question", "we will return to", "the answer comes later") if cue in lower)
    if open_loops < 2:
        details.append("Not enough explicit retention open loops")
    if not metadata.get("title_candidates"):
        details.append("CTR candidate scorecard missing")
    if winning_patterns and winning_patterns.get("sample_size", 0) and not metadata.get("seo_feedback_applied"):
        details.append("Channel feedback patterns were not applied")
    return PassResult("retention", not details, 100 if not details else 0,
                      ["Retention checks passed"] if not details else details)


def audit_video(video_path: Path, metadata: dict[str, Any], kind: str,
                thumbnail_path: Path | None = None, caption_paths: list[Path] | None = None,
                credits: list[dict[str, Any]] | None = None, script_text: str = "",
                winning_patterns: dict[str, Any] | None = None,
                thumbnail_text: str = "", duration_bounds: tuple[float, float] | None = None) -> AuditReport:
    bounds = duration_bounds or ((1080, 1320) if kind == "long" else (35, 55))
    duration = media_duration(video_path)
    passes = [
        _technical(video_path, kind, bounds),
        _visual_copyright(caption_paths or [], credits or [], script_text, duration),
        _thumbnail(thumbnail_path, required=(kind == "long")),
        _seo(metadata, kind, thumbnail_text),
        _retention(script_text, metadata, winning_patterns),
    ]
    score = round(sum(item.score for item in passes) / len(passes))
    passed = all(item.passed for item in passes) and score >= 90
    LOG.info("5-PASS PRE-UPLOAD AUDIT %s — %d/100", video_path.name, score)
    for number, item in enumerate(passes, start=1):
        LOG.info("[%s] PASS %d: %s (score %d) %s",
                 "PASS" if item.passed else "FAIL", number, item.name, item.score,
                 "; ".join(item.details))
        for fix in item.repaired:
            LOG.info("[AUTO-FIX] %s", fix)
    LOG.info("[FINAL %s] %d/100", "PASS" if passed else "ABORT", score)
    return AuditReport(str(video_path), kind, score, passed, passes)


def audit_or_raise(*args, **kwargs) -> AuditReport:
    report = audit_video(*args, **kwargs)
    if not report.passed:
        raise RuntimeError(f"Pre-upload gate rejected {report.video_path}: {report.score}/100")
    return report
