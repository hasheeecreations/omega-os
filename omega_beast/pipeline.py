from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .editor import FFmpegEditor
from .script_engine import create_script
from .seo_engine import build_metadata
from .trends import discover_topic
from .utils import safe_filename
from .visual_engine import FreeMediaFetcher, plan_scenes, render_scene, write_attribution_manifest
from .voice_engine import synthesize
from .youtube_uploader import upload_video

LOG = logging.getLogger("omega_beast.pipeline")


def build_video(topic: str | None = None, video_format: str | None = None, skip_upload: bool = False) -> Path:
    settings = Settings.from_env(video_format)
    settings.ensure_directories()

    trend_info = {"topic": settings.default_topic, "source": "configured default", "trend_score": 0}
    env_topic = os.getenv("OMEGA_TOPIC", "").strip()
    if topic and topic.strip():
        selected_topic = topic.strip()
        trend_info = {"topic": selected_topic, "source": "manual input", "trend_score": None}
    elif env_topic:
        selected_topic = env_topic
        trend_info = {"topic": env_topic, "source": "OMEGA_TOPIC environment variable", "trend_score": None}
    elif settings.auto_trend:
        trend_info = discover_topic(settings.region, settings.niche, settings.subreddit_list, settings.default_topic)
        selected_topic = str(trend_info.get("topic") or settings.default_topic)
    else:
        selected_topic = settings.default_topic

    LOG.info("Selected topic: %s | source: %s", selected_topic, trend_info.get("source"))
    if settings.work_dir.exists():
        shutil.rmtree(settings.work_dir)
    settings.ensure_directories()
    work_dir = settings.work_dir

    script = create_script(selected_topic, settings.niche, settings.video_format)
    script_payload = {
        "topic": script.topic,
        "title": script.title,
        "provider": script.llm_provider,
        "format": settings.video_format,
        "segments": [{"text": segment.text, "visual_query": segment.visual_query} for segment in script.segments],
    }
    (work_dir / "script.json").write_text(json.dumps(script_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (work_dir / "trend.json").write_text(json.dumps(trend_info, ensure_ascii=False, indent=2), encoding="utf-8")

    audio = synthesize(script.segments, work_dir, settings.voice, settings.voice_rate)
    LOG.info("Voiceover complete: %.2f seconds; word timestamps exact=%s", audio.duration, audio.exact_word_boundaries)

    scenes = plan_scenes(audio.words, audio.duration, settings.max_scene_seconds)
    LOG.info("Planned %d visual scenes", len(scenes))
    fetcher = FreeMediaFetcher(work_dir / "media")
    rendered_scenes = []
    attributions = []
    for index, scene in enumerate(scenes):
        clip, attribution = render_scene(
            scene=scene,
            index=index,
            media_fetcher=fetcher,
            work_dir=work_dir,
            width=settings.width,
            height=settings.height,
            fps=settings.fps,
        )
        rendered_scenes.append((clip, attribution))
        if attribution:
            attributions.append(attribution)
        if (index + 1) % 10 == 0 or index + 1 == len(scenes):
            LOG.info("Visual scenes rendered: %d/%d", index + 1, len(scenes))

    write_attribution_manifest(attributions, work_dir / "media_attributions.json")
    editor = FFmpegEditor(settings.width, settings.height, settings.fps)
    output_name = f"{safe_filename(script.title)}-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.mp4"
    output = settings.output_dir / output_name
    editor.render(
        scenes=rendered_scenes,
        words=audio.words,
        voice=audio.audio_path,
        duration=audio.duration,
        work_dir=work_dir,
        output=output,
        root=settings.root,
    )

    metadata = build_metadata(script, attributions, settings.video_format, str(trend_info.get("source", "")))
    (work_dir / "youtube_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info("Rendered video: %s (%.1f MB)", output, output.stat().st_size / (1024 * 1024))

    credentials_ready = all(os.getenv(key, "").strip() for key in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
    if skip_upload:
        LOG.info("Upload skipped (--no-upload).")
    elif settings.upload and credentials_ready:
        url = upload_video(output, metadata, settings.privacy)
        (settings.root / "youtube_url.txt").write_text(url + "\n", encoding="utf-8")
        LOG.info("Published successfully: %s", url)
    else:
        LOG.warning("Video rendered locally; upload skipped because OMEGA_UPLOAD is false or YouTube OAuth secrets are incomplete.")

    return output
