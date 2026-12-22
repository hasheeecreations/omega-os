from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageEnhance, ImageStat

from .utils import media_duration, run_command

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
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout)


def _ass_dialogues(path: Path) -> list[tuple[float, float, str]]:
    rows = []
    pattern = re.compile(r"^Dialogue:\s*\d+,([^,]+),([^,]+),[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,[^,]*,(.*)$")

    def parse(value: str) -> float:
        hour, minute, second = value.split(":")
        return int(hour) * 3600 + int(minute) * 60 + float(second)

    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        match = pattern.match(line.strip())
        if not match:
            continue
        try:
            rows.append((parse(match.group(1)), parse(match.group(2)), match.group(3)))
        except (ValueError, TypeError):
            continue
    return rows


def _loudness(path: Path) -> float | None:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af",
         "loudnorm=I=-14:TP=-1.0:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    match = re.search(r'\{\s*"input_i"\s*:\s*"(-?[\d.]+)"', proc.stderr)
    return float(match.group(1)) if match else None


def _silence_gaps(path: Path, minimum_seconds: float = 1.5) -> list[float]:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af",
         f"silencedetect=noise=-55dB:d={minimum_seconds:.2f}", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )
    return [float(value) for value in re.findall(r"silence_duration:\s*([\d.]+)", proc.stderr)]


def _repair_technical(path: Path, kind: str) -> bool:
    """One deterministic remaster attempt; preserves duration while fixing dimensions/codecs/level."""
    width, height = (1920, 1080) if kind == "long" else (1080, 1920)
    fixed = path.with_name(path.stem + ".apex-remastered.mp4")
    run_command([
        "ffmpeg", "-y", "-i", str(path),
        "-map", "0:v:0", "-map", "0:a:0?",
        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-af", "loudnorm=I=-14:TP=-1.0:LRA=11",
        "-movflags", "+faststart", str(fixed),
    ], timeout=max(900, int(media_duration(path) * 25)))
    if not fixed.exists() or fixed.stat().st_size < 20_000:
        fixed.unlink(missing_ok=True)
        return False
    fixed.replace(path)
    return True


def _technical(video_path: Path, kind: str, duration_bounds: tuple[float, float]) -> PassResult:
    repaired: list[str] = []

    def inspect() -> tuple[list[str], float | None]:
        issues: list[str] = []
        probe = _probe(video_path)
        streams = probe.get("streams", [])
        video = next((item for item in streams if item.get("codec_type") == "video"), {})
        audio = next((item for item in streams if item.get("codec_type") == "audio"), {})
        expected = (1920, 1080) if kind == "long" else (1080, 1920)
        actual = (int(video.get("width", 0)), int(video.get("height", 0)))
        if actual != expected:
            issues.append(f"Expected resolution {expected}, found {actual}")
        if video.get("codec_name") != "h264":
            issues.append(f"Expected H.264 video, found {video.get('codec_name')}")
        if audio.get("codec_name") != "aac":
            issues.append(f"Expected AAC audio, found {audio.get('codec_name')}")
        duration = float(probe.get("format", {}).get("duration", 0))
        if not duration_bounds[0] <= duration <= duration_bounds[1]:
            issues.append(f"Duration {duration:.2f}s outside {duration_bounds}")
        loudness = _loudness(video_path)
        if loudness is None:
            issues.append("Integrated loudness measurement unavailable")
        elif not -16.5 <= loudness <= -11.5:
            issues.append(f"Integrated loudness {loudness:.1f} LUFS outside target -16 to -12 LUFS")
        return issues, loudness

    try:
        details, loudness = inspect()
        if details:
            try:
                if _repair_technical(video_path, kind):
                    repaired.append("Re-encoded to target H.264/AAC canvas and normalized audio")
                    details, loudness = inspect()
            except Exception as exc:
                repaired.append(f"Automatic remaster unavailable ({type(exc).__name__})")
        if not details:
            return PassResult("technical", True, 100, [
                "ffprobe confirms target dimensions, H.264/AAC streams and duration",
                f"Integrated loudness: {loudness:.1f} LUFS",
            ], repaired)
    except Exception as exc:
        details = [f"ffprobe/loudness audit failed ({type(exc).__name__})"]
    return PassResult("technical", False, 0, details, repaired)


def _visual_copyright(video_path: Path, caption_paths: list[Path], credits: list[dict[str, Any]],
                      script_text: str, duration: float, kind: str) -> PassResult:
    details: list[str] = []
    repaired: list[str] = []
    if not caption_paths:
        details.append("No ASS caption files supplied")
    else:
        total_events = 0
        total_last_end = 0.0
        for path in caption_paths:
            if not path.exists():
                details.append(f"Missing ASS caption file: {path.name}")
                continue
            dialogues = _ass_dialogues(path)
            total_events += len(dialogues)
            if dialogues:
                total_last_end += max(row[1] for row in dialogues)
        if total_events < max(5, int(duration / 15)):
            details.append(f"ASS event density too low: {total_events} events for {duration:.1f}s")
        if kind == "long":
            if not 15 <= len(caption_paths) <= 30:
                details.append(f"Expected 15–20 micro-chapter ASS files (hard range 15–30); found {len(caption_paths)}")
            if total_last_end < duration * 0.94:
                details.append(f"ASS timing covers {total_last_end:.1f}s, less than 94% of {duration:.1f}s")
            average_chunk = duration / max(1, len(caption_paths))
            if not 45 <= average_chunk <= 100:
                details.append(f"Micro-chapter mean duration {average_chunk:.1f}s outside expected 45–100s")
        elif total_last_end < duration * 0.90:
            details.append("Short ASS captions do not span at least 90% of the audio duration")

    if not credits:
        details.append("No media licence/attribution records supplied")
    else:
        allowed = (
            "cc0", "public domain", "public-domain", "cc by", "cc-by",
            "cc by-sa", "cc-by-sa", "pixabay content license", "original generated",
        )
        for item in credits:
            licence = str(item.get("license") or "").lower()
            if not any(token in licence for token in allowed):
                details.append(f"Unverified media licence: {item.get('title', 'unnamed asset')}")

    lower = script_text.casefold()
    sensitive_phrases = (
        "graphic gore", "weapon instructions", "explicit injury detail",
        "sexual violence description", "detailed attack sequence",
    )
    for phrase in sensitive_phrases:
        if phrase in lower:
            details.append(f"Editorial safety phrase detected: {phrase}")

    if duration >= 60:
        gaps = _silence_gaps(video_path, minimum_seconds=1.5)
        if gaps:
            details.append(f"Detected {len(gaps)} near-silent gap(s) >=1.5 seconds")
    return PassResult("visual_copyright", not details, 100 if not details else 0, details, repaired)


def _fix_thumbnail(path: Path) -> None:
    with Image.open(path) as source:
        image = ImageEnhance.Contrast(source.convert("RGB")).enhance(1.22)
        image = ImageEnhance.Sharpness(image).enhance(1.15)
        image.save(path, format="JPEG", quality=86, optimize=True)


def _thumbnail(path: Path | None, required: bool) -> PassResult:
    if not path or not path.exists():
        return PassResult("thumbnail", not required, 100 if not required else 0,
                          [] if not required else ["Long-form custom thumbnail missing"])
    details: list[str] = []
    repaired: list[str] = []
    try:
        with Image.open(path) as image:
            if image.size != (1280, 720):
                details.append(f"Expected 1280x720, found {image.size}")
            variance = sum(ImageStat.Stat(image.convert("RGB")).stddev) / 3
        if variance < 22 or path.stat().st_size >= 2 * 1024 * 1024:
            _fix_thumbnail(path)
            repaired.append("Enhanced contrast/sharpness and JPEG-compressed thumbnail")
            with Image.open(path) as repaired_image:
                repaired_variance = sum(ImageStat.Stat(repaired_image.convert("RGB")).stddev) / 3
            if repaired_variance < 22:
                details.append(f"Thumbnail contrast remains below threshold ({repaired_variance:.1f})")
        if path.stat().st_size >= 2 * 1024 * 1024:
            details.append("Thumbnail remains >=2 MB after repair")
        with Image.open(path) as final_image:
            if final_image.size != (1280, 720):
                details.append(f"Final thumbnail dimensions are {final_image.size}, not 1280x720")
        if not details:
            return PassResult("thumbnail", True, 100, [
                "1280x720 canvas, <2 MB and contrast variance validated",
            ], repaired)
    except Exception as exc:
        details.append(f"Thumbnail audit failed ({type(exc).__name__})")
    return PassResult("thumbnail", False, 0, details, repaired)


def _seo(metadata: dict[str, Any], kind: str, thumbnail_text: str = "") -> PassResult:
    details: list[str] = []
    title = str(metadata.get("title", "")).strip()
    description = str(metadata.get("description", "")).strip()
    tags = [str(value).strip() for value in metadata.get("tags", []) if str(value).strip()]
    minimum_description = 800 if kind == "long" else 300
    if not 35 <= len(title) <= 60:
        details.append(f"Title must be 35–60 characters; found {len(title)}")
    keyword = str(metadata.get("primary_keyword") or "").casefold()
    if keyword and keyword not in title[:40].casefold():
        details.append("Primary keyword not front-loaded in first 40 title characters")
    title_score = float(metadata.get("title_score", 0) or 0)
    if title_score < 85:
        details.append(f"Title CTR score below 85/100 ({title_score:.1f})")
    if len(description) < minimum_description:
        details.append(f"Description must be at least {minimum_description} characters; found {len(description)}")
    stamps = re.findall(r"(?m)^(\d{2}:\d{2})\s+", description)
    if not stamps or stamps[0] != "00:00":
        details.append("Description must include a chronological 00:00 chapter marker")
    else:
        values = [int(stamp[:2]) * 60 + int(stamp[3:]) for stamp in stamps]
        if values != sorted(values):
            details.append("Description chapter timestamps are not chronological")
    hashtags = set(re.findall(r"(?<!\w)#\w+", description))
    if not 3 <= len(hashtags) <= 5:
        details.append(f"Expected 3–5 unique hashtags; found {len(hashtags)}")
    tag_chars = sum(len(value) for value in tags) + max(0, len(tags) - 1)
    if not 12 <= len(tags) <= 20:
        details.append(f"Expected 12–20 tags; found {len(tags)}")
    if tag_chars > 500:
        details.append(f"Tags exceed 500 characters ({tag_chars})")
    if thumbnail_text and thumbnail_text.casefold() in title.casefold():
        details.append("Title duplicates thumbnail wording")
    if details:
        return PassResult("seo", False, 0, details)
    return PassResult("seo", True, 100, ["Title, description, chapters, hashtags and tags validated"])


def _retention(script_text: str, metadata: dict[str, Any], winning_patterns: dict[str, Any] | None,
               kind: str) -> PassResult:
    details: list[str] = []
    first_sentences = re.split(r"(?<=[.!?])\s+", script_text.strip())[:2]
    first_word_count = sum(len(re.findall(r"\w+", sentence)) for sentence in first_sentences)
    if first_word_count < 12:
        details.append("Opening hook is too short for a three-second curiosity beat")
    lower = script_text.casefold()
    if kind == "long":
        cues = (
            "before we reveal", "but here's the twist", "what happened next",
            "the key question", "we will return to", "the answer comes later",
        )
        open_loops = sum(1 for cue in cues if cue in lower)
        question_beats = script_text.count("?")
        if open_loops < 2 and question_beats < 5:
            details.append(
                f"Fewer than two explicit open-loop cues and fewer than five chapter questions "
                f"(open loops={open_loops}, questions={question_beats})"
            )
    elif not any(cue in lower for cue in (
        "full documentary", "full 20-minute", "complete documentary", "full investigation",
    )):
        details.append("Short script lacks a clear parent-documentary cliffhanger")
    if not metadata.get("title_candidates"):
        details.append("Ten-title CTR candidate scorecard missing")
    if winning_patterns and winning_patterns.get("sample_size", 0) and not metadata.get("seo_feedback_applied"):
        details.append("Channel winning-pattern memory was not applied")
    return PassResult("retention", not details, 100 if not details else 0,
                      ["Hook and retention checks passed"] if not details else details)


def audit_video(video_path: Path, metadata: dict[str, Any], kind: str,
                thumbnail_path: Path | None = None, caption_paths: list[Path] | None = None,
                credits: list[dict[str, Any]] | None = None, script_text: str = "",
                winning_patterns: dict[str, Any] | None = None,
                thumbnail_text: str = "", duration_bounds: tuple[float, float] | None = None) -> AuditReport:
    bounds = duration_bounds or ((1080, 1320) if kind == "long" else (35, 55))
    duration = media_duration(video_path)
    passes = [
        _technical(video_path, kind, bounds),
        _visual_copyright(video_path, caption_paths or [], credits or [], script_text, duration, kind),
        _thumbnail(thumbnail_path, required=(kind == "long")),
        _seo(metadata, kind, thumbnail_text),
        _retention(script_text, metadata, winning_patterns, kind),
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


def audit_or_raise(*args, metadata_rebuilder: Callable[[dict[str, Any], list[str], int], dict[str, Any]] | None = None,
                   max_retries: int = 3, **kwargs) -> AuditReport:
    """Run all five passes; only SEO-only failures are sent back to the CTR packager."""
    report = audit_video(*args, **kwargs)
    metadata = kwargs.get("metadata")
    attempt = 0
    while not report.passed and metadata_rebuilder is not None and attempt < max_retries:
        failed = [item for item in report.passes if not item.passed]
        if not failed or any(item.name != "seo" for item in failed):
            break
        attempt += 1
        reasons = [detail for item in failed for detail in item.details]
        metadata = metadata_rebuilder(metadata, reasons, attempt)
        kwargs["metadata"] = metadata
        LOG.info("[AUTO-REPAIR] SEO packager retry %d/%d: %s", attempt, max_retries, "; ".join(reasons))
        report = audit_video(*args, **kwargs)
    if not report.passed:
        raise RuntimeError(f"Pre-upload gate rejected {report.video_path}: {report.score}/100")
    return report
