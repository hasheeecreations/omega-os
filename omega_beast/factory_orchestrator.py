from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import Settings
from .memory_bank import MemoryBank
from .niche_director import apply_profile_environment, configure_active_niche
from .omni_uploader import publish_parent_and_shorts
from .peak_scheduler import build_publish_schedule, schedule_for_job
from .quota_rotator import profile_for_job
from .script_architect import generate_documentary, save_documentary
from .seo_autocomplete_harvester import harvest_keywords
from .seo_feedback_loop import load_winning_patterns, update_winning_patterns
from .thumbnail_engine import build_thumbnail_variants
from .trend_radar import build_daily_topic_plan
from .utils import media_duration, run_command, safe_filename
from .video_editor import VideoEditor
from .viral_ctr_packager import CTRPack, package_video
from .voice_engine import synthesize
from .visual_engine import FreeMediaFetcher, create_fallback_image
from .pre_upload_gatekeeper import audit_or_raise

LOG = logging.getLogger("omega_beast.apex")


def _load_plan(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError(f"Invalid topic plan: {path}")
    return payload


def _credit_lines(credits: list[dict[str, Any]]) -> str:
    rows = []
    for item in credits:
        title = str(item.get("title") or "Media asset")
        creator = str(item.get("creator") or "Unknown creator")
        licence = str(item.get("license") or "Licence metadata unavailable")
        source = str(item.get("source_url") or "")
        rows.append(f"- {title} — {creator} ({licence}) {source}".strip())
    return "\n".join(dict.fromkeys(rows))


def _pack_metadata(pack: CTRPack, kind: str, topic: str, winning_patterns: dict[str, Any],
                   credits: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    description = pack.description
    credit_text = _credit_lines(credits or [])
    if credit_text:
        description += "\n\nMEDIA CREDITS\n" + credit_text
    # The packager's description already includes the chapter map and three hashtags.
    description = description[:4900]
    return {
        "kind": kind,
        "topic": topic,
        "title": pack.title,
        "description": description,
        "tags": pack.tags,
        "hashtags": pack.hashtags,
        "primary_keyword": pack.primary_keyword,
        "title_candidates": pack.title_candidates,
        "title_score": float(pack.title_score),
        "thumbnail_text": pack.thumbnail_text,
        "seo_feedback_applied": bool(winning_patterns.get("sample_size", 0)),
        "parent_link_pending": kind == "short",
        "parent_video_url": None,
    }


def _research_for_topic(item: dict[str, Any]) -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    source_url = str(item.get("source_url") or "")
    if source_url:
        result.append({
            "title": f"Trend source: {item.get('source', 'public feed')}",
            "url": source_url,
            "snippet": str(item.get("snippet") or "")[:800],
        })
    for headline in item.get("research_headlines", [])[:8]:
        if headline.get("title") and headline.get("url"):
            result.append({
                "title": str(headline["title"]),
                "url": str(headline["url"]),
                "snippet": str(headline.get("snippet") or "")[:800],
            })
    unique: dict[str, dict[str, str]] = {}
    for item in result:
        unique[item["url"]] = item
    return list(unique.values())[:10]


def _winning_patterns(root: Path, niche_id: str) -> dict[str, Any]:
    path = root / "seo_memory" / "winning_patterns.json"
    return load_winning_patterns(path, niche_id=niche_id)


def _collect_keywords(topic: str, profile: dict[str, Any], winning: dict[str, Any],
                      output_path: Path) -> list[str]:
    seeds = [topic] + list(profile.get("trend_seeds", [])) + list(profile.get("youtube_seeds", []))
    seeds += [str(item.get("keyword", "")) for item in winning.get("winning_keywords", [])[:10]]
    try:
        harvested = harvest_keywords(seeds, output_path=output_path, max_seeds=12)
        phrases = [str(item.get("keyword", "")) for item in harvested]
    except Exception as exc:
        LOG.warning("Autocomplete harvest unavailable (%s); using niche seeds", type(exc).__name__)
        phrases = []
    result = []
    seen = set()
    for phrase in [topic, *phrases, *profile.get("trend_seeds", []), *profile.get("youtube_seeds", [])]:
        value = " ".join(str(phrase).split()).strip()
        if value and value.casefold() not in seen:
            result.append(value)
            seen.add(value.casefold())
    return result[:35]


def _repair_ctr_metadata(metadata: dict[str, Any], reasons: list[str], attempt: int,
                         topic: str, keywords: list[str], niche: str,
                         chapter_titles: list[str], research: list[dict[str, str]],
                         duration: int, winning: dict[str, Any], kind: str,
                         credits: list[dict[str, Any]]) -> dict[str, Any]:
    repair_keywords = list(keywords)
    if attempt > 1:
        repair_keywords = [topic, f"{topic} explained", *repair_keywords]
    pack = package_video(
        topic=topic,
        keywords=repair_keywords,
        niche=niche,
        chapter_titles=chapter_titles,
        sources=research,
        duration_seconds=duration,
        winning_patterns=winning,
    )
    rebuilt = _pack_metadata(pack, kind, topic, winning, credits)
    rebuilt["seo_repair_attempt"] = attempt
    rebuilt["seo_repair_reasons"] = list(reasons)
    return rebuilt


def create_plan(output_path: Path, count: int = 10) -> Path:
    profile = configure_active_niche()
    settings = Settings.from_env("long")
    settings.ensure_directories()
    root = settings.root
    niche_id = str(profile.get("id", "custom"))
    seo_memory_path = root / "seo_memory" / "winning_patterns.json"
    seo_memory_path.parent.mkdir(parents=True, exist_ok=True)

    winning = load_winning_patterns(seo_memory_path, niche_id=niche_id)
    if not seo_memory_path.exists():
        seo_memory_path.write_text(json.dumps({
            "version": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "active_niche": niche_id,
            "niche_patterns": {},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    if all(os.getenv(key, "").strip() for key in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        try:
            fresh = update_winning_patterns(seo_memory_path, niche_id=niche_id)
            if fresh:
                winning = fresh
        except Exception as exc:
            LOG.warning("Channel SEO feedback unavailable (%s); using previous niche memory", type(exc).__name__)

    subreddits = tuple(str(value).lstrip("r/") for value in profile.get("subreddits", []))
    trend_seeds = tuple(str(value) for value in profile.get("trend_seeds", []))
    youtube_seeds = tuple(str(value) for value in profile.get("youtube_seeds", []))
    plan = build_daily_topic_plan(
        root,
        count=count,
        region=str(profile.get("region") or os.getenv("OMEGA_REGION", "US")),
        subreddits=subreddits,
        niche=str(profile.get("niche") or settings.niche),
        trend_seeds=trend_seeds,
        youtube_seeds=youtube_seeds,
        google_category=profile.get("google_trends_category"),
    )
    planned_at = datetime.now(timezone.utc)
    publish_timezone = os.getenv("OMEGA_PUBLISH_TIMEZONE", "America/New_York")
    slots = build_publish_schedule(count=count, shorts_per_long=5, now=planned_at, zone_name=publish_timezone)
    plan["niche_profile"] = profile
    plan["winning_patterns"] = winning
    plan["planned_at"] = planned_at.isoformat()
    for item in plan["items"]:
        index = int(item["job_index"])
        item["niche_profile_id"] = niche_id
        item["parent_publish_at"] = next(
            slot.publish_at for slot in slots if slot.kind == "long" and slot.parent_index == index
        )
        item["short_publish_times"] = [
            slot.publish_at for slot in slots if slot.kind == "short" and slot.parent_index == index
        ]
        item["publish_timezone"] = publish_timezone
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    LOG.info("APEX Niche Director selected %s; daily plan contains %d unique topics",
             profile.get("label"), len(plan["items"]))
    return output_path


def _render_and_audit_long(settings: Settings, documentary, audio, research, keywords,
                           winning, trend, work_dir: Path, output_dir: Path):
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
    long_path = output_dir / f"{safe_filename(documentary.title)}-long.mp4"
    long_path, credits = forge.render_documentary(
        documentary.micro_chapters, audio, segment_durations, long_path
    )

    # Find one suitable still or archival clip for the thumbnail.
    thumbnail_fetcher = FreeMediaFetcher(work_dir / "thumbnail_media")
    media_path, attribution = thumbnail_fetcher.fetch(documentary.chapters[0]["visual_query"], 991)
    if attribution:
        credits.append(attribution)
    thumbnail_source = None
    if media_path and media_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
        thumbnail_source = media_path
    elif media_path and media_path.suffix.lower() in {".mp4", ".webm", ".ogv", ".mov", ".m4v"}:
        frame_path = work_dir / "thumbnail_video_frame.jpg"
        try:
            run_command([
                "ffmpeg", "-y", "-ss", "2", "-i", str(media_path), "-frames:v", "1",
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
                "-q:v", "2", str(frame_path),
            ], timeout=90)
            if frame_path.exists() and frame_path.stat().st_size > 1000:
                thumbnail_source = frame_path
        except Exception as exc:
            LOG.warning("Archival thumbnail frame extraction failed (%s)", type(exc).__name__)
    if thumbnail_source is None:
        thumbnail_source = work_dir / "thumbnail_fallback.jpg"
        create_fallback_image(thumbnail_source, documentary.topic, 1280, 720, 719)

    chapter_titles = [str(chapter["title"]) for chapter in documentary.chapters]
    pack = package_video(
        topic=documentary.topic,
        keywords=keywords,
        niche=settings.niche,
        chapter_titles=chapter_titles,
        sources=research,
        duration_seconds=int(audio.duration),
        winning_patterns=winning,
    )
    metadata = _pack_metadata(pack, "long", documentary.topic, winning, credits)
    variants = build_thumbnail_variants(
        thumbnail_source,
        pack.title,
        documentary.topic,
        output_dir / "thumbnail_variants",
        count=3,
        thumbnail_text=pack.thumbnail_text,
    )
    # The API supports one current custom thumbnail; preserve all three variants for review.
    selected = variants[(int(trend.get("job_index", 1)) - 1) % len(variants)]
    thumbnail_path = output_dir / "thumbnail.jpg"
    thumbnail_path.write_bytes(selected.read_bytes())

    caption_paths = sorted((work_dir / "render_long").glob("chapter_*.ass"))
    def rebuild(old, reasons, attempt):
        return _repair_ctr_metadata(
            old, reasons, attempt, documentary.topic, keywords, settings.niche,
            chapter_titles, research, int(audio.duration), winning, "long", credits,
        )
    report = audit_or_raise(
        video_path=long_path,
        metadata=metadata,
        kind="long",
        thumbnail_path=thumbnail_path,
        caption_paths=caption_paths,
        credits=credits,
        script_text=" ".join(str(chapter["narration"]) for chapter in documentary.chapters),
        winning_patterns=winning,
        thumbnail_text=pack.thumbnail_text,
        metadata_rebuilder=rebuild,
        max_retries=3,
    )
    metadata["audit_report"] = report.as_dict()
    metadata["thumbnail_variants"] = [str(item) for item in variants]
    metadata["topic"] = documentary.topic
    metadata["trend_source"] = trend.get("source", "")
    return long_path, thumbnail_path, metadata, credits, pack


def _render_and_audit_shorts(settings: Settings, documentary, parent_keywords,
                             winning, research, work_dir: Path, output_dir: Path,
                             long_credits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    short_outputs: list[dict[str, Any]] = []
    for short_index, moment in enumerate(documentary.shorts, start=1):
        short_work = work_dir / f"short-{short_index:02d}"
        short_work.mkdir(parents=True, exist_ok=True)
        short_editor = VideoEditor(
            root=settings.root, work_dir=short_work, width=1080, height=1920,
            fps=settings.fps, max_workers=1,
        )
        from .script_engine import Segment
        visual_query = documentary.chapters[moment.source_chapter - 1]["visual_query"]
        audio = synthesize(
            [Segment(moment.text, visual_query)],
            short_work / "voice",
            settings.voice,
            os.getenv("OMEGA_SHORT_VOICE_RATE", "+12%"),
        )
        if not 35 <= audio.duration <= 55:
            raise RuntimeError(
                f"Short {short_index} duration is {audio.duration:.1f}s; expected 35–55s. "
                "Refusing to publish a cut outside the configured format."
            )
        video_path = output_dir / f"short-{short_index:02d}.mp4"
        _, credits = short_editor.render_short(
            title=moment.title, visual_query=visual_query, audio=audio, output=video_path
        )
        keywords = [documentary.topic, *parent_keywords, moment.title]
        pack = package_video(
            topic=documentary.topic,
            keywords=keywords,
            niche=settings.niche,
            chapter_titles=[moment.title],
            sources=research,
            duration_seconds=int(audio.duration),
            winning_patterns=winning,
        )
        metadata = _pack_metadata(pack, "short", documentary.topic, winning, credits)
        metadata["title"] = (pack.title[:52].rstrip() + " #Shorts")[:60]
        metadata["hashtags"] = list(dict.fromkeys(["#Shorts", *pack.hashtags]))[:5]
        if "#Shorts" not in metadata["description"]:
            metadata["description"] += " #Shorts"
        metadata["kind"] = "short"
        metadata["parent_link_pending"] = True
        metadata["title_candidates"] = pack.title_candidates
        metadata["thumbnail_text"] = ""
        caption_path = short_work / f"{video_path.stem}-silent.ass"
        def rebuild(old, reasons, attempt):
            return _repair_ctr_metadata(
                old, reasons, attempt, documentary.topic, keywords, settings.niche,
                [moment.title], research, int(audio.duration), winning, "short", credits,
            )
        report = audit_or_raise(
            video_path=video_path,
            metadata=metadata,
            kind="short",
            caption_paths=[caption_path],
            credits=credits,
            script_text=moment.text,
            winning_patterns=winning,
            thumbnail_text="",
            metadata_rebuilder=rebuild,
            max_retries=3,
            duration_bounds=(35, 55),
        )
        metadata["audit_report"] = report.as_dict()
        metadata["parent_link_pending"] = True
        short_outputs.append({
            "video_path": str(video_path),
            "metadata": metadata,
            "duration": audio.duration,
            "source_chapter": moment.source_chapter,
            "word_count": len(moment.text.split()),
            "audit_score": report.score,
        })
        LOG.info("Short %d/5 passed all five APEX checks (%d/100)", short_index, report.score)
    return short_outputs


def run_factory_job(job_index: int, plan_path: Path, output_root: Path, skip_upload: bool = False) -> Path:
    plan = _load_plan(plan_path)
    matches = [item for item in plan["items"] if int(item.get("job_index", -1)) == job_index]
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one topic for job {job_index}; found {len(matches)}")
    trend = matches[0]
    profile = plan.get("niche_profile") or configure_active_niche()
    apply_profile_environment(profile)
    settings = Settings.from_env("long")
    settings.ensure_directories()

    topic = str(trend["topic"]).strip()
    niche_id = str(profile.get("id", "custom"))
    winning = plan.get("winning_patterns") or _winning_patterns(settings.root, niche_id)
    output_dir = output_root / f"job-{job_index:02d}"
    work_dir = settings.work_dir / f"job-{job_index:02d}"
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    LOG.info("APEX job %d/10 — niche=%s — topic=%s", job_index, niche_id, topic)

    research = _research_for_topic(trend)
    keywords = _collect_keywords(topic, profile, winning, work_dir / "seo" / "autocomplete.json")
    documentary = generate_documentary(
        topic=topic,
        niche=settings.niche,
        research_headlines=research,
        chapter_count=int(os.getenv("OMEGA_CHAPTER_COUNT", "10")),
        minimum_words=int(os.getenv("OMEGA_MIN_LONG_WORDS", "3400")),
        winning_patterns=winning,
    )
    script_path = work_dir / "documentary_script.json"
    save_documentary(documentary, script_path)
    if len(documentary.shorts) != 5:
        raise RuntimeError("Script Architect must produce exactly five companion Shorts")

    voice_rate = os.getenv("OMEGA_LONG_VOICE_RATE", settings.voice_rate)
    audio = synthesize(
        documentary.narration_segments,
        work_dir / "voice_long",
        settings.voice,
        voice_rate,
    )
    minimum_seconds = float(os.getenv("OMEGA_LONG_MIN_SECONDS", "1080"))
    maximum_seconds = float(os.getenv("OMEGA_LONG_MAX_SECONDS", "1320"))
    if not minimum_seconds <= audio.duration <= maximum_seconds:
        raise RuntimeError(
            f"Long narration is {audio.duration / 60:.2f} minutes; expected 18–22 minutes. "
            "Refusing to publish a mismatched documentary."
        )

    long_path, thumbnail_path, long_metadata, long_credits, long_pack = _render_and_audit_long(
        settings, documentary, audio, research, keywords, winning, trend, work_dir, output_dir
    )
    short_outputs = _render_and_audit_shorts(
        settings, documentary, keywords, winning, research, work_dir, output_dir, long_credits
    )
    result: dict[str, Any] = {
        "job_index": job_index,
        "topic": topic,
        "niche_id": niche_id,
        "niche_label": profile.get("label"),
        "trend_source": trend.get("source"),
        "trend_score": trend.get("score"),
        "research_sources": research,
        "script_path": str(script_path),
        "word_count": documentary.word_count,
        "micro_chapter_count": len(documentary.micro_chapters),
        "long_duration_seconds": audio.duration,
        "long_video_path": str(long_path),
        "thumbnail_path": str(thumbnail_path),
        "thumbnail_variants": long_metadata.get("thumbnail_variants", []),
        "long_audit_score": long_metadata["audit_report"]["score"],
        "short_audit_scores": [item["metadata"]["audit_report"]["score"] for item in short_outputs],
        "shorts": short_outputs,
        "status": "rendered_and_audited",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    result_path = output_dir / "factory_result.json"
    if not skip_upload and settings.upload:
        profile_credentials = profile_for_job(job_index)
        parent_time = str(trend.get("parent_publish_at") or "")
        short_times = [str(value) for value in trend.get("short_publish_times", [])]
        if not parent_time or len(short_times) != 5:
            parent_time, short_times = schedule_for_job(
                job_index, count=10, shorts_per_long=5,
                zone_name=os.getenv("OMEGA_PUBLISH_TIMEZONE", "America/New_York"),
            )
        try:
            published = publish_parent_and_shorts(
                job_index=job_index,
                long_video=long_path,
                long_metadata=long_metadata,
                thumbnail=thumbnail_path,
                short_items=short_outputs,
                parent_publish_at=parent_time,
                short_publish_times=short_times,
                profile=profile_credentials,
                progress_path=result_path,
                topic=topic,
            )
            result.update(published)
            result["status"] = published.get("status", "partial")
        except Exception as exc:
            if result_path.exists():
                try:
                    partial = json.loads(result_path.read_text(encoding="utf-8"))
                    if partial.get("long_video_id") or partial.get("short_video_ids"):
                        result.update(partial)
                        result["status"] = "partial"
                        result["upload_error"] = str(exc)[:1200]
                except (OSError, json.JSONDecodeError):
                    LOG.exception("Could not merge partial upload checkpoint")
            raise
    else:
        LOG.info("Job %d completed rendering and all APEX audits; upload skipped", job_index)

    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result_path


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
        if not item.get("long_video_id") and item.get("status") not in {
            "rendered_and_audited", "rendered", "published_and_scheduled", "partial"
        }:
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
    LOG.info("APEX finalizer merged %d result files; added %d topic-memory records", len(results), added)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="OMEGA-OS APEX v4 Universal Multi-Niche Content Engine")
    subparsers = parser.add_subparsers(dest="command", required=True)
    plan_parser = subparsers.add_parser("plan")
    plan_parser.add_argument("--output", type=Path, default=Path("factory-plan/plan.json"))
    plan_parser.add_argument("--count", type=int, default=10)
    plan_parser.add_argument("--niche", default=None)
    plan_parser.add_argument("--niche-mode", choices=(
        "auto_rotate", "tech_ai", "finance_wealth", "dark_psychology",
        "history_mysteries", "space_science", "true_crime", "custom",
    ), default=None)
    job_parser = subparsers.add_parser("job")
    job_parser.add_argument("--job-index", type=int, required=True)
    job_parser.add_argument("--plan", type=Path, required=True)
    job_parser.add_argument("--output-root", type=Path, default=Path("output"))
    job_parser.add_argument("--no-upload", action="store_true")
    final_parser = subparsers.add_parser("finalize")
    final_parser.add_argument("--results-dir", type=Path, required=True)
    final_parser.add_argument("--history-file", type=Path, default=Path("history/published_topics.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    try:
        if args.command == "plan":
            if args.niche_mode:
                os.environ["OMEGA_NICHE_MODE"] = args.niche_mode
            if args.niche:
                if args.niche in {"tech_ai", "finance_wealth", "dark_psychology",
                                  "history_mysteries", "space_science", "true_crime"}:
                    os.environ["OMEGA_NICHE_MODE"] = args.niche
                else:
                    os.environ["OMEGA_NICHE_MODE"] = "custom"
                    os.environ["OMEGA_CUSTOM_NICHE"] = args.niche
            create_plan(args.output, args.count)
        elif args.command == "job":
            run_factory_job(args.job_index, args.plan, args.output_root, args.no_upload)
        else:
            finalize_results(args.results_dir, args.history_file)
        return 0
    except KeyboardInterrupt:
        LOG.error("APEX factory interrupted")
        return 130
    except Exception:
        LOG.exception("APEX factory failed; inspect the per-job audit report and work/checkpoints")
        return 1


if __name__ == "__main__":
    sys.exit(main())
