from __future__ import annotations

import json
import logging
import math
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PIL import Image

from .audio_engine import AudioEngine
from .utils import media_duration, run_command
from .visual_engine import FreeMediaFetcher, create_fallback_image
from .voice_engine import WordTiming

LOG = logging.getLogger("omega_beast.media_forge")


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _escape_ass(value: str) -> str:
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def _write_long_ass(words: list[dict[str, Any]], title: str, path: Path, width: int, height: int,
                    duration: float, key_points: list[str] | None = None) -> None:
    font_size = 44 if width >= height else 58
    margin_v = max(54, int(height * 0.075))
    header = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: LowerThird,DejaVu Sans,{font_size},&H00FFFFFF,&H00D6E7FF,&H00101828,&H9A050A12,-1,0,0,0,100,100,0,0,1,3,2,2,80,80,{margin_v},1\n"
        f"Style: Chapter,DejaVu Sans,{int(font_size*1.22)},&H00FFFFFF,&H0000C8FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,5,2,7,70,70,90,1\n"
        f"Style: KeyPoint,DejaVu Sans,{int(font_size*0.86)},&H00FFFFFF,&H0000D7FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,4,2,8,90,90,150,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [
        f"Dialogue: 2,0:00:00.00,{_ass_time(min(6.5, duration))},Chapter,,0,0,0,,"
        + r"{\fad(250,300)\bord5\shad2}" + _escape_ass(title.upper())
    ]
    for index, point in enumerate((key_points or [])[:2]):
        start = min(max(1.4 + index * 3.8, 0.0), max(0.0, duration - 0.5))
        end = min(duration, start + 3.4)
        if end > start:
            lines.append(
                f"Dialogue: 3,{_ass_time(start)},{_ass_time(end)},KeyPoint,,0,0,0,,"
                + r"{\fad(180,250)\bord4\shad2}" + _escape_ass(str(point).upper())
            )
    # Cinematic lower thirds: compact phrase chunks, timed from true WordBoundary events.
    for index in range(0, len(words), 6):
        group = words[index:index + 6]
        if not group:
            continue
        start = float(group[0]["start"])
        end = max(start + 0.3, float(group[-1]["end"]) + 0.08)
        phrase = _escape_ass(" ".join(str(item["text"]) for item in group))
        lines.append(
            f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},LowerThird,,0,0,0,,"
            + r"{\fad(80,80)}" + phrase
        )
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def _render_chapter_worker(spec: dict[str, Any]) -> str:
    output = Path(spec["output"])
    work_dir = Path(spec["work_dir"])
    width, height, fps = int(spec["width"]), int(spec["height"]), int(spec["fps"])
    duration = float(spec["duration"])
    media_paths = [Path(value) for value in spec.get("media_paths", spec.get("images", []))]
    if not media_paths:
        raise RuntimeError("A micro-chapter must have at least one video or image asset")
    ass_path = Path(spec["ass_path"])
    frames = max(1, int(round(duration * fps)))
    scene_seconds = max(2.5, min(3.5, float(spec.get("scene_seconds", 3.0))))
    scene_count = max(1, int(math.ceil(duration / scene_seconds)))
    scene_durations = [min(scene_seconds, max(0.01, duration - index * scene_seconds))
                       for index in range(scene_count)]
    render_assets = [media_paths[index % len(media_paths)] for index in range(scene_count)]
    timeline_offset = float(spec.get("timeline_offset", 0.0))
    full_duration = max(0.1, float(spec.get("full_duration", duration)))
    progress_expr = f"min((t+{timeline_offset:.5f})/{full_duration:.5f},1)"
    grade = spec.get("color_grade", {})
    contrast = float(grade.get("contrast", 1.08))
    saturation = float(grade.get("saturation", 1.12))
    brightness = float(grade.get("brightness", -0.01))
    gamma = float(grade.get("gamma", 1.0))
    args: list[str] = ["ffmpeg", "-y"]
    for media_path, part_duration in zip(render_assets, scene_durations):
        suffix = media_path.suffix.lower()
        if suffix in {".mp4", ".webm", ".ogv", ".mov", ".m4v"}:
            args += ["-stream_loop", "-1", "-t", f"{part_duration:.5f}", "-i", str(media_path)]
        else:
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{part_duration:.5f}", "-i", str(media_path)]
    filters = []
    labels = []
    for index in range(len(render_assets)):
        label = f"v{index}"
        labels.append(f"[{label}]")
        filters.append(
            f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},"
            f"zoompan=z='1+0.09*mod(on,{fps * 3})/{fps * 3}':"
            f"x='iw/2-(iw/zoom/2)+sin(on/13)*5':"
            f"y='ih/2-(ih/zoom/2)+cos(on/17)*4':d=1:"
            f"s={width}x{height}:fps={fps},"
            f"eq=contrast={contrast:.3f}:saturation={saturation:.3f}:brightness={brightness:.3f}:gamma={gamma:.3f},"
            "format=yuv420p"
            f"[{label}]"
        )
    filters.append("".join(labels) + f"concat=n={len(render_assets)}:v=1:a=0[base]")
    font_dir = spec["font_dir"].replace("'", "")
    filters.append(
        f"[base]drawbox=x=0:y=0:w='iw*{progress_expr}':h=8:color=0x20D9E8@0.95:t=fill,"
        f"drawbox=x=0:y=ih-8:w='iw*{progress_expr}':h=8:color=0xFFD21F@0.90:t=fill,"
        f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.10:t=fill:enable='lt(mod(t+{timeline_offset:.5f},3),0.07)',"
        f"ass='{ass_path.name}':fontsdir='{font_dir}'[outv]"
    )
    filter_complex = ";".join(filters)
    args += [
        "-filter_complex_threads", "1", "-filter_threads", "1",
        "-filter_complex", filter_complex, "-map", "[outv]",
        "-an", "-t", f"{duration:.5f}", "-r", str(fps),
        "-c:v", "libx264", "-preset", spec.get("preset", "veryfast"),
        "-crf", str(spec.get("crf", 22)), "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-level:v", "4.2",
        "-g", str(fps * 2), "-keyint_min", str(fps * 2), "-sc_threshold", "0",
        "-threads", "1", "-movflags", "+faststart", str(output),
    ]
    run_command(args, cwd=work_dir, timeout=max(900, int(duration * 25)))
    if output.stat().st_size < 2_000:
        raise RuntimeError(f"Chapter render too small: {output}")
    return str(output)


class MediaForge:
    """Parallel, bounded-memory micro-chapter renderer and stream-copy joiner."""

    def __init__(self, root: Path, work_dir: Path, width: int = 1920, height: int = 1080,
                 fps: int = 30, max_workers: int | None = None):
        self.root = root
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_dir = self.work_dir / "checkpoints"
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.width = width
        self.height = height
        self.fps = fps
        self.max_workers = max(1, min(4, max_workers or (os.cpu_count() or 2)))
        self.media = FreeMediaFetcher(work_dir / "media")
        self.font_dir = str(root / "assets" / "fonts") if (root / "assets" / "fonts").exists() else "/usr/share/fonts/truetype/dejavu"

    def _chapter_assets(self, query: str, index: int) -> tuple[list[Path], list[dict[str, Any]]]:
        queries = [query, f"{query} archival footage photography"]
        assets: list[Path] = []
        credits: list[dict[str, Any]] = []
        allowed = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".webm", ".ogv", ".mov", ".m4v"}
        for offset, search_query in enumerate(queries):
            path, attribution = self.media.fetch(search_query, index * 2 + offset)
            if path and path.suffix.lower() in allowed:
                try:
                    suffix = path.suffix.lower()
                    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
                        with Image.open(path) as image:
                            image.verify()
                    else:
                        if media_duration(path) < 0.2:
                            continue
                    assets.append(path)
                    if attribution:
                        credits.append(attribution)
                except Exception as exc:
                    LOG.warning("Skipping unreadable media asset (%s)", type(exc).__name__)
        while len(assets) < 2:
            fallback = self.work_dir / "fallbacks" / f"micro_{index:03d}_{len(assets)}.jpg"
            if not fallback.exists():
                create_fallback_image(fallback, query, self.width, self.height, index * 7 + len(assets))
            assets.append(fallback)
            credits.append({
                "provider": "OMEGA generated visual",
                "title": query,
                "creator": "OMEGA-OS",
                "license": "original generated visual",
                "source_url": "",
            })
        return assets[:2], credits

    def render_chunks(self, micro_chapters, words: list[WordTiming], segment_durations: list[float],
                      total_duration: float) -> tuple[Path, list[dict[str, Any]]]:
        if len(micro_chapters) != len(segment_durations):
            raise ValueError("Each micro-chapter must map to exactly one voice segment")
        jobs: list[dict[str, Any]] = []
        attributions: list[dict[str, Any]] = []
        offset = 0.0
        for index, chapter in enumerate(micro_chapters):
            duration = float(segment_durations[index])
            segment_words = []
            for word in words:
                if word.segment_index == index:
                    payload = asdict(word)
                    payload["start"] = max(0.0, word.start - offset)
                    payload["end"] = max(payload["start"] + 0.02, word.end - offset)
                    segment_words.append(payload)
            assets, credits = self._chapter_assets(chapter.visual_query, index)
            attributions.extend(credits)
            ass_path = self.work_dir / f"chapter_{index:03d}.ass"
            _write_long_ass(
                segment_words, chapter.title, ass_path, self.width, self.height, duration,
                key_points=getattr(chapter, "key_points", []),
            )
            output = self.work_dir / f"chapter_{index:03d}.mp4"
            jobs.append({
                "output": str(output),
                "work_dir": str(self.work_dir),
                "ass_path": str(ass_path),
                "media_paths": [str(path) for path in assets],
                "font_dir": self.font_dir,
                "duration": duration,
                "timeline_offset": offset,
                "full_duration": total_duration,
                "width": self.width,
                "height": self.height,
                "fps": self.fps,
                "preset": os.getenv("OMEGA_FFMPEG_PRESET", "veryfast"),
                "color_grade": json.loads(os.getenv("OMEGA_COLOR_GRADE", "{}") or "{}"),
                "scene_seconds": float(os.getenv("OMEGA_SCENE_SECONDS", "3.0")),
            })
            offset += duration
        if abs(offset - total_duration) > max(2.0, total_duration * 0.02):
            LOG.warning("Chapter voice durations sum to %.2fs; master voice is %.2fs", offset, total_duration)

        outputs: list[str] = [""] * len(jobs)
        pending: dict[int, dict[str, Any]] = {}
        for index, job in enumerate(jobs):
            chapter_output = Path(job["output"])
            checkpoint = self.checkpoint_dir / f"chapter_{index:03d}.json"
            if chapter_output.exists():
                try:
                    existing_duration = media_duration(chapter_output)
                    if abs(existing_duration - float(job["duration"])) <= max(0.5, float(job["duration"]) * 0.02):
                        outputs[index] = str(chapter_output)
                        if not checkpoint.exists():
                            checkpoint.write_text(json.dumps({
                                "chapter_index": index, "path": str(chapter_output),
                                "duration": existing_duration, "size_bytes": chapter_output.stat().st_size,
                            }, indent=2), encoding="utf-8")
                        continue
                except Exception:
                    pass
            pending[index] = job

        with ProcessPoolExecutor(max_workers=self.max_workers) as executor:
            future_map = {executor.submit(_render_chapter_worker, job): index for index, job in pending.items()}
            completed = len(jobs) - len(pending)
            for future in as_completed(future_map):
                index = future_map[future]
                try:
                    outputs[index] = future.result()
                except Exception as exc:
                    LOG.warning("Micro-chapter %d media render failed (%s); retrying with generated fallback visuals",
                                index + 1, type(exc).__name__)
                    fallback_assets = []
                    for fallback_index in range(2):
                        fallback = self.work_dir / "fallbacks" / f"retry_{index:03d}_{fallback_index}.jpg"
                        create_fallback_image(fallback, micro_chapters[index].visual_query,
                                              self.width, self.height, index * 13 + fallback_index + 900)
                        fallback_assets.append(str(fallback))
                    fallback_job = dict(jobs[index])
                    fallback_job["media_paths"] = fallback_assets
                    outputs[index] = _render_chapter_worker(fallback_job)
                completed += 1
                checkpoint = self.checkpoint_dir / f"chapter_{index:03d}.json"
                checkpoint.write_text(json.dumps({
                    "chapter_index": index,
                    "path": outputs[index],
                    "duration": media_duration(Path(outputs[index])),
                    "size_bytes": Path(outputs[index]).stat().st_size,
                }, indent=2), encoding="utf-8")
                LOG.info("Micro-chapter renders complete: %d/%d", completed, len(jobs))
        if any(not item for item in outputs):
            raise RuntimeError("One or more micro-chapter renders failed")
        concat_file = self.work_dir / "micro_chapters.txt"
        concat_file.write_text("\n".join(f"file '{Path(item).resolve().as_posix()}'" for item in outputs), encoding="utf-8")
        joined = self.work_dir / "documentary_video_only.mp4"
        # Identical H.264 parameters permit stream-copy joining without a full-frame re-encode.
        run_command([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
            "-map", "0:v:0", "-c:v", "copy", "-movflags", "+faststart", str(joined),
        ], cwd=self.work_dir)
        return joined, attributions

    def mux_master_audio(self, video: Path, voice: Path, duration: float, output: Path) -> Path:
        mood = os.getenv("OMEGA_MUSIC_MOOD", "ambient")
        try:
            music_profile = json.loads(os.getenv("OMEGA_MUSIC_PROFILE", "{}") or "{}")
        except json.JSONDecodeError:
            music_profile = {}
        music = AudioEngine.build(self.root, self.work_dir, duration, mood, music_profile)
        AudioEngine.mix(video, voice, music, duration, output)
        if output.stat().st_size < 500_000:
            raise RuntimeError("Final documentary file is unexpectedly small")
        return output

    def render_short_visual(self, title: str, visual_query: str, duration: float,
                            words: list[WordTiming], output: Path) -> tuple[Path, list[dict[str, Any]]]:
        class OneChapter:
            pass
        chapter = OneChapter()
        chapter.title = title
        chapter.text = ""
        chapter.visual_query = visual_query
        # Short-form kinetic captions use the existing ASS word-pop style.
        from .caption_engine import write_ass
        caption = self.work_dir / f"{output.stem}.ass"
        write_ass(words, caption, self.width, self.height)
        assets, credits = self._chapter_assets(visual_query, abs(hash(title)) % 100000)
        spec = {
            "output": str(output),
            "work_dir": str(self.work_dir),
            "ass_path": str(caption),
            "media_paths": [str(path) for path in assets],
            "font_dir": self.font_dir,
            "duration": duration,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "preset": os.getenv("OMEGA_FFMPEG_PRESET", "veryfast"),
            "color_grade": json.loads(os.getenv("OMEGA_COLOR_GRADE", "{}") or "{}"),
            "scene_seconds": float(os.getenv("OMEGA_SCENE_SECONDS", "3.0")),
        }
        try:
            _render_chapter_worker(spec)
        except Exception as exc:
            LOG.warning("Short media render failed (%s); retrying with original fallback visual", type(exc).__name__)
            fallback = self.work_dir / "fallbacks" / f"{output.stem}-retry.jpg"
            create_fallback_image(fallback, visual_query, self.width, self.height, abs(hash(title)) % 100000 + 11)
            spec["media_paths"] = [str(fallback), str(fallback)]
            _render_chapter_worker(spec)
            credits = [{"provider": "OMEGA generated visual", "title": visual_query, "license": "original generated abstract visual"}]
        return output, credits
