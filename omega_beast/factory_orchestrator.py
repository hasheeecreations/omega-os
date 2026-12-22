from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .video_editor import VideoEditor
from .omni_uploader import publish_parent_and_shorts
from .peak_scheduler import schedule_for_job, build_publish_schedule
from .quota_rotator import profile_for_job
from .script_architect import generate_documentary, save_documentary
from .seo_engine import build_metadata
from .thumbnail_engine import build_thumbnail_variants
from .trend_radar import build_daily_topic_plan
from .utils import media_duration, safe_filename, run_command
from .voice_engine import synthesize
from .visual_engine import FreeMediaFetcher, create_fallback_image
from .memory_bank import MemoryBank, default_memory_path

LOG = logging.getLogger("omega_beast.factory")


def _load_plan(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError(f"Invalid trend plan: {path}")
    return payload


def create_plan(output_path: Path, count: int = 10) -> Path:
    settings = Settings.from_env("long")
    settings.ensure_directories()
    subreddits = tuple(
        item.strip() for item in os.getenv(
            "OMEGA_SUBREDDITS", "technology,business,worldnews,science,personalfinance,Entrepreneur"
        ).split(",") if item.strip()
    )
    plan = build_daily_topic_plan(
        settings.root, count=count, region=os.getenv("OMEGA_REGION", "US"),
        subreddits=subreddits, niche=settings.niche,
    )
    planned_at = datetime.now(timezone.utc)
    publish_timezone = os.getenv("OMEGA_PUBLISH_TIMEZONE", "America/New_York")
    slots = build_publish_schedule(count=count, shorts_per_long=5, now=planned_at, zone_name=publish_timezone)
    for item in plan["items"]:
        index = int(item["job_index"])
        item["parent_publish_at"] = next(
            slot.publish_at for slot in slots if slot.kind == "long" and slot.parent_index == index
        )
        item["short_publish_times"] = [
            slot.publish_at for slot in slots if slot.kind == "short" and slot.parent_index == index
        ]
        item["publish_timezone"] = publish_timezone
    plan["planned_at"] = planned_at.isoformat()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info("Daily trend radar selected %d unique topics", len(plan["items"]))
    return output_path


def _research_for_topic(item: dict[str, Any]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    source_url = str(item.get("source_url") or "")
    if source_url:
        result.append({"title": f"Trend source: {item.get('source', 'public feed')}", "url": source_url})
    for headline in item.get("research_headlines", [])[:8]:
        if headline.get("title") and headline.get("url"):
            result.append({
                "title": str(headline["title"]),
                "url": str(headline["url"]),
                "snippet": str(headline.get("snippet") or "")[:800],
            })
    return result


def _short_metadata(topic: str, parent_title: str, moment, index: int, attributions: list[dict[str, Any]]) -> dict[str, Any]:
    title = moment.title
    if len(title) < 12:
        title = f"{topic}: Moment {index}"
    description = (
        f"A key moment from {parent_title}. "
        "This Short is an exact-script companion to the full documentary; the parent link is added at upload."
    )
    credits = []
    for item in attributions:
        source = item.get("source_url") or ""
        license_name = item.get("license") or "License details not supplied"
        credits.append(f"{item.get('title', 'Media')} — {item.get('creator', 'Unknown')} ({license_name}) {source}".strip())
    if credits:
        description += "\n\nMEDIA CREDITS\n" + "\n".join(dict.fromkeys(credits))
    metadata = {
        "title": title[:88],
        "description": description,
        "tags": [topic, "documentary", "explained", "Shorts", f"chapter {moment.source_chapter}"],
        "hashtags": moment.hashtags,
        "pinned_comment": "Watch the full documentary from the link in this Short's description.",
    }
    return metadata


def run_factory_job(job_index: int, plan_path: Path, output_root: Path, skip_upload: bool = False) -> Path:
    settings = Settings.from_env("long")
    settings.ensure_directories()
    plan = _load_plan(plan_path)
    matches = [item for item in plan["items"] if int(item.get("job_index", -1)) == job_index]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one topic for job {job_index}; found {len(matches)}")
    trend = matches[0]
    topic = str(trend["topic"]).strip()
    output_dir = output_root / f"job-{job_index:02d}"
    work_dir = settings.work_dir / f"job-{job_index:02d}"
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    LOG.info("Starting factory job %d/10 — %s", job_index, topic)

    research = _research_for_topic(trend)
    documentary = generate_documentary(
        topic=topic,
        niche=settings.niche,
        research_headlines=research,
        chapter_count=int(os.getenv("OMEGA_CHAPTER_COUNT", "10")),
        minimum_words=int(os.getenv("OMEGA_MIN_LONG_WORDS", "3400")),
        maximum_words=int(os.getenv("OMEGA_MAX_LONG_WORDS", "3700")),
    )
    script_path = work_dir / "documentary_script.json"
    save_documentary(documentary, script_path)
    if len(documentary.shorts) != 5:
        raise RuntimeError("Script architect must produce exactly five Short moments")

    audio = synthesize(
        documentary.narration_segments,
        work_dir / "voice_long",
        settings.voice,
        os.getenv("OMEGA_LONG_VOICE_RATE", "+8%"),
    )
    duration = audio.duration
    min_duration = float(os.getenv("OMEGA_LONG_MIN_SECONDS", "1080"))
    max_duration = float(os.getenv("OMEGA_LONG_MAX_SECONDS", "1320"))
    if not min_duration <= duration <= max_duration:
        raise RuntimeError(
            f"Long narration is {duration / 60:.2f} minutes; expected 18-22 minutes. "
            "Adjust chapter word target or voice rate; refusing to publish the wrong duration."
        )
    LOG.info("Long narration is %.2f minutes with %d exact word-boundary events", duration / 60, len(audio.words))

    voice_dir = work_dir / "voice_long"
    segment_durations = [
        media_duration(voice_dir / f"voice_{index:04d}.wav")
        for index in range(len(documentary.micro_chapters))
    ]
    forge = VideoEditor(
        root=settings.root,
        work_dir=work_dir / "render_long",
        width=1920,
        height=1080,
        fps=settings.fps,
        max_workers=int(os.getenv("OMEGA_RENDER_WORKERS", "4")),
    )
    long_output = output_dir / f"{safe_filename(documentary.title)}-long.mp4"
    long_output, long_attributions = forge.render_documentary(
        documentary.micro_chapters, audio, segment_durations, long_output
    )

    # Thumbnail uses a licensed source image when available, otherwise an original abstract fallback.
    thumbnail_source = None
    image_fetcher = FreeMediaFetcher(work_dir / "thumbnail_media")
    media_path, attribution = image_fetcher.fetch(documentary.chapters[0]["visual_query"], 991)
    if attribution:
        long_attributions.append(attribution)
    if media_path and media_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        thumbnail_source = media_path
    elif media_path and media_path.suffix.lower() in {".mp4", ".webm", ".ogv", ".mov", ".m4v"}:
        frame_path = work_dir / "thumbnail_video_frame.jpg"
        try:
            run_command([
                "ffmpeg", "-y", "-ss", "2", "-i", str(media_path),
                "-frames:v", "1",
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
                "-q:v", "2", str(frame_path),
            ], timeout=90)
            thumbnail_source = frame_path if frame_path.exists() and frame_path.stat().st_size > 1000 else None
        except Exception as exc:
            LOG.warning("Could not extract thumbnail frame from archival video: %s", exc)
            thumbnail_source = None
    else:
        thumbnail_source = None
    if thumbnail_source is None:
        thumbnail_source = work_dir / "thumbnail_fallback.jpg"
        create_fallback_image(thumbnail_source, topic, 1280, 720, job_index + 100)
    thumbnail_variants = build_thumbnail_variants(
        thumbnail_source,
        documentary.title,
        topic,
        output_dir / "thumbnail_variants",
        count=3,
    )
    # The Data API accepts one current custom thumbnail; rotate presentation styles across jobs.
    selected_thumbnail = thumbnail_variants[(job_index - 1) % len(thumbnail_variants)]
    thumbnail_path = output_dir / "thumbnail.jpg"
    thumbnail_path.write_bytes(selected_thumbnail.read_bytes())

    short_outputs: list[dict[str, Any]] = []
    short_attributions: list[dict[str, Any]] = []
    for short_index, moment in enumerate(documentary.shorts, start=1):
        short_work = work_dir / f"short-{short_index:02d}"
        short_work.mkdir(parents=True, exist_ok=True)
        short_forge = VideoEditor(
            root=settings.root,
            work_dir=short_work,
            width=1080,
            height=1920,
            fps=settings.fps,
            max_workers=1,
        )
        from .script_engine import Segment
        short_segment = Segment(moment.text, documentary.chapters[moment.source_chapter - 1]["visual_query"])
        short_audio = synthesize(
            [short_segment],
            short_work / "voice",
            settings.voice,
            os.getenv("OMEGA_SHORT_VOICE_RATE", "+10%"),
        )
        if not 35 <= short_audio.duration <= 55:
            raise RuntimeError(
                f"Short {short_index} is {short_audio.duration:.1f}s; expected 35-55s. "
                "Regenerate/trim the extracted moment rather than publishing a mismatched cut."
            )
        short_output = output_dir / f"short-{short_index:02d}.mp4"
        _, short_credits = short_forge.render_short(
            title=moment.title,
            visual_query=short_segment.visual_query,
            audio=short_audio,
            output=short_output,
        )
        short_attributions.extend(short_credits)
        short_outputs.append({
            "video_path": str(short_output),
            "metadata": _short_metadata(topic, documentary.title, moment, short_index, short_credits),
            "duration": short_audio.duration,
            "source_chapter": moment.source_chapter,
            "word_count": len(moment.text.split()),
        })
        LOG.info("Rendered Short %d/5: %.1fs", short_index, short_audio.duration)

    metadata = build_metadata(
        # create the shape used by the existing SEO helper
        _as_video_script(documentary),
        long_attributions,
        "long",
        str(trend.get("source", "public trends")),
    )
    metadata["title"] = documentary.title[:100]
    metadata["topic"] = topic
    research_lines = [
        f"- {item['title']} — {item['url']}"
        for item in research if item.get("title") and item.get("url")
    ]
    if research_lines:
        metadata["description"] = (
            metadata["description"] + "\n\nRESEARCH LEADS (verify claims independently)\n"
            + "\n".join(research_lines[:9])
        )[:4900]
    metadata["description"] += (
        "\n\nThis documentary has five companion Shorts. See the series playlist after upload."
    )
    result: dict[str, Any] = {
        "job_index": job_index,
        "topic": topic,
        "trend_source": trend.get("source"),
        "trend_score": trend.get("score"),
        "research_sources": research,
        "script_path": str(script_path),
        "word_count": documentary.word_count,
        "micro_chapter_count": len(documentary.micro_chapters),
        "long_duration_seconds": duration,
        "long_video_path": str(long_output),
        "thumbnail_path": str(thumbnail_path),
        "thumbnail_variants": [str(path) for path in thumbnail_variants],
        "shorts": short_outputs,
        "status": "rendered",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    result_path = output_dir / "factory_result.json"
    if not skip_upload and settings.upload:
        profile = profile_for_job(job_index)
        parent_time = str(trend.get("parent_publish_at") or "")
        short_times = [str(value) for value in trend.get("short_publish_times", [])]
        if not parent_time or len(short_times) != 5:
            # Backward-compatible plan support; normal daily plans carry one shared timetable.
            parent_time, short_times = schedule_for_job(
                job_index=job_index,
                count=10,
                shorts_per_long=5,
                zone_name=os.getenv("OMEGA_PUBLISH_TIMEZONE", "America/New_York"),
            )
        try:
            published = publish_parent_and_shorts(
                job_index=job_index,
                long_video=long_output,
                long_metadata=metadata,
                thumbnail=thumbnail_path,
                short_items=short_outputs,
                parent_publish_at=parent_time,
                short_publish_times=short_times,
                profile=profile,
                progress_path=result_path,
                topic=topic,
            )
            result.update(published)
            result["status"] = published.get("status", "partial")
        except Exception as exc:
            # Persist partial IDs so the daily memory finalizer does not upload duplicate parents.
            if result_path.exists():
                try:
                    partial = json.loads(result_path.read_text(encoding="utf-8"))
                    if partial.get("long_video_id") or partial.get("short_video_ids"):
                        result.update(partial)
                        result["status"] = "partial"
                        result["upload_error"] = str(exc)[:1500]
                        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                except (OSError, json.JSONDecodeError):
                    LOG.exception("Could not merge partial upload checkpoint")
            raise
    else:
        LOG.info("Job %d rendered only; upload skipped", job_index)

    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result_path


def _as_video_script(documentary):
    from .script_engine import VideoScript, Segment
    segments = [Segment(item.text, item.visual_query) for item in documentary.micro_chapters]
    return VideoScript(
        topic=documentary.topic,
        title=documentary.title,
        segments=segments,
        description=documentary.description,
        hashtags=["#Documentary", "#Explained"],
        tags=documentary.tags,
        pinned_comment="Which chapter changed your perspective? Share your takeaway.",
        llm_provider=documentary.provider,
    )


def finalize_results(results_dir: Path, history_file: Path) -> Path:
    results: list[dict[str, Any]] = []
    for path in sorted(results_dir.rglob("factory_result.json")):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict) and value.get("topic"):
                results.append(value)
        except (OSError, json.JSONDecodeError):
            LOG.warning("Skipping malformed result artifact: %s", path)
    records = []
    for item in results:
        if not item.get("long_video_id") and item.get("status") not in {"rendered"}:
            continue
        records.append({
            "topic": item["topic"],
            "long_video_id": item.get("long_video_id"),
            "long_video_url": item.get("long_video_url"),
            "short_video_ids": item.get("short_video_ids", []),
            "job_index": item.get("job_index"),
            "status": item.get("status", "rendered"),
            "sources": item.get("research_sources", []),
            "published_at": item.get("created_at"),
        })
    bank = MemoryBank(history_file)
    added = bank.record_many(records)
    summary = history_file.parent / "last_factory_run.json"
    summary.write_text(json.dumps({
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "jobs_returned": len(results),
        "topics_added_to_history": added,
        "results": results,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info("Finalizer merged %d result files; added %d history entries", len(results), added)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="OMEGA BEAST v3 autonomous long + Shorts factory")
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument("--output", type=Path, default=Path("factory-plan/plan.json"))
    plan_parser.add_argument("--count", type=int, default=10)
    job_parser = subparsers.add_parser("job")
    job_parser.add_argument("--job-index", type=int, required=True)
    job_parser.add_argument("--plan", type=Path, required=True)
    job_parser.add_argument("--output-root", type=Path, default=Path("output"))
    job_parser.add_argument("--no-upload", action="store_true")
    final_parser = subparsers.add_parser("finalize")
    final_parser.add_argument("--results-dir", type=Path, required=True)
    final_parser.add_argument("--history-file", type=Path, default=Path("history/published_topics.json"))
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        if args.command == "plan":
            create_plan(args.output, args.count)
        elif args.command == "job":
            run_factory_job(args.job_index, args.plan, args.output_root, args.no_upload)
        else:
            finalize_results(args.results_dir, args.history_file)
        return 0
    except KeyboardInterrupt:
        LOG.error("Factory job interrupted")
        return 130
    except Exception:
        LOG.exception("Factory job failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
