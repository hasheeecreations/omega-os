from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .quota_rotator import CredentialProfile, profile_for_job, raise_if_quota_exceeded
from .youtube_uploader import get_youtube_service

LOG = logging.getLogger("omega_beast.omni_uploader")


def _service(profile: CredentialProfile):
    return get_youtube_service(profile=profile)


def _execute(request):
    try:
        return request.execute()
    except Exception as exc:
        raise_if_quota_exceeded(exc)
        raise


def _safe_tags(values: list[Any], max_chars: int = 500) -> list[str]:
    result: list[str] = []
    used = 0
    for value in values:
        tag = str(value).strip()[:60]
        if not tag:
            continue
        cost = len(tag) + (1 if result else 0)
        if used + cost > max_chars:
            continue
        result.append(tag)
        used += cost
        if len(result) >= 25:
            break
    return result


def _require_audit(metadata: dict[str, Any], label: str) -> None:
    report = metadata.get("audit_report")
    if not isinstance(report, dict) or report.get("passed") is not True or int(report.get("score", 0)) < 90:
        raise RuntimeError(f"APEX upload gate blocked {label}: valid >=90/100 audit report is missing")
    if metadata.get("kind") == "short" and not metadata.get("parent_link_pending"):
        parent_url = str(metadata.get("parent_video_url") or "")
        expected = f"FULL 20-MINUTE DOCUMENTARY: {parent_url}"
        if not parent_url or not str(metadata.get("description", "")).startswith(expected):
            raise RuntimeError(f"APEX upload gate blocked {label}: parent URL must be the first description line")


def _upload_file(youtube, video_path: Path, metadata: dict[str, Any], publish_at: str) -> str:
    _require_audit(metadata, str(metadata.get('title', video_path.name)))
    from googleapiclient.http import MediaFileUpload
    description = str(metadata["description"])
    hashtags = [str(tag) for tag in metadata.get("hashtags", []) if str(tag).startswith("#")]
    missing_hashtags = [tag for tag in hashtags if tag.casefold() not in description.casefold()]
    if missing_hashtags:
        description = (description + "\n\n" + " ".join(missing_hashtags))[:5000]
    body = {
        "snippet": {
            "title": str(metadata["title"])[:100],
            "description": description[:5000],
            "tags": _safe_tags(metadata.get("tags", [])),
            "categoryId": os.getenv("YT_CATEGORY_ID", "27"),
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
        },
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(
            str(video_path), chunksize=8 * 1024 * 1024,
            resumable=True, mimetype="video/mp4",
        ),
    )
    response = None
    while response is None:
        try:
            status, response = request.next_chunk()
        except Exception as exc:
            raise_if_quota_exceeded(exc)
            raise
        if status:
            LOG.info("Upload progress for %s: %.1f%%", metadata["title"], status.progress() * 100)
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("YouTube did not return a videoId for " + str(metadata["title"]))
    return str(video_id)


def _create_playlist(youtube, title: str, description: str) -> tuple[str, str]:
    request = youtube.playlists().insert(
        part="snippet,status",
        body={
            "snippet": {"title": title[:150], "description": description[:5000]},
            "status": {"privacyStatus": "public"},
        },
    )
    response = _execute(request)
    playlist_id = response.get("id")
    if not playlist_id:
        raise RuntimeError("YouTube did not return a playlist ID")
    return str(playlist_id), f"https://www.youtube.com/playlist?list={playlist_id}"


def _playlist_add(youtube, playlist_id: str, video_id: str) -> None:
    _execute(youtube.playlistItems().insert(
        part="snippet",
        body={"snippet": {"playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}},
    ))


def _post_parent_comment(youtube, video_id: str, text: str) -> None:
    _execute(youtube.commentThreads().insert(
        part="snippet",
        body={
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": text[:9000]}},
            }
        },
    ))


def _set_thumbnail(youtube, video_id: str, thumbnail_path: Path) -> None:
    from googleapiclient.http import MediaFileUpload

    # Wait for YouTube processing, required for reliable custom-thumbnail attachment.
    ready = False
    for attempt in range(30):
        try:
            details = _execute(youtube.videos().list(
                part="status,processingDetails",
                id=video_id,
            ))
        except Exception as exc:
            raise_if_quota_exceeded(exc)
            LOG.warning("Could not read processing state for %s: %s", video_id, exc)
            break
        items = details.get("items", [])
        if not items:
            break
        status = items[0].get("status", {}).get("uploadStatus", "")
        processing = items[0].get("processingDetails", {}).get("processingStatus", "")
        if status == "processed" or processing == "succeeded":
            ready = True
            break
        if status in {"failed", "rejected", "deleted"} or processing in {"failed", "terminated"}:
            LOG.warning("YouTube processing failed for %s; skipping custom thumbnail", video_id)
            return
        LOG.info("Waiting for YouTube to process parent video %s (check %d/30)", video_id, attempt + 1)
        time.sleep(20)
    if not ready:
        LOG.warning("Parent video %s is not processed yet; thumbnail will need a later retry", video_id)
        return
    try:
        _execute(youtube.thumbnails().set(
            videoId=video_id,
            media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
        ))
    except Exception as exc:
        raise_if_quota_exceeded(exc)
        LOG.warning("Thumbnail upload failed for %s: %s", video_id, exc)


def _save_progress(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def publish_parent_and_shorts(job_index: int, long_video: Path, long_metadata: dict[str, Any],
                              thumbnail: Path, short_items: list[dict[str, Any]],
                              parent_publish_at: str, short_publish_times: list[str],
                              profile: CredentialProfile | None = None,
                              progress_path: Path | None = None,
                              topic: str | None = None) -> dict[str, Any]:
    """Upload parent first; all child Shorts receive its URL, first comment and series playlist."""
    if len(short_items) != 5 or len(short_publish_times) != 5:
        raise ValueError("Each parent documentary must have exactly five linked Shorts")
    _require_audit(long_metadata, "parent documentary")
    for index, item in enumerate(short_items, start=1):
        _require_audit(item.get("metadata", {}), f"Short {index}")
    profile = profile or profile_for_job(job_index)
    youtube = _service(profile)

    playlist_id, playlist_url = _create_playlist(
        youtube,
        f"OMEGA DOCUMENTARY SERIES: {long_metadata['title'][:100]}",
        "Watch the full documentary first, followed by its five companion Shorts. "
        "Videos are arranged in the intended parent-to-Short sequence.",
    )
    progress: dict[str, Any] = {
        "job_index": job_index,
        "topic": topic or long_metadata.get("topic") or long_metadata["title"],
        "project_id": profile.project_id,
        "channel_id": profile.channel_id,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "long_video_id": None,
        "long_video_url": None,
        "short_video_ids": [],
        "parent_publish_at": parent_publish_at,
        "short_publish_times": short_publish_times,
        "status": "playlist_created",
    }
    _save_progress(progress_path, progress)
    parent_description = str(long_metadata["description"])
    long_metadata = dict(long_metadata)
    long_metadata["description"] = (parent_description + f"\n\nSERIES PLAYLIST\n{playlist_url}")[:4900]
    parent_id = _upload_file(youtube, long_video, long_metadata, parent_publish_at)
    parent_url = f"https://www.youtube.com/watch?v={parent_id}"
    progress.update({"long_video_id": parent_id, "long_video_url": parent_url, "status": "parent_uploaded"})
    _save_progress(progress_path, progress)
    _playlist_add(youtube, playlist_id, parent_id)
    progress["status"] = "parent_added_to_playlist"
    _save_progress(progress_path, progress)
    _set_thumbnail(youtube, parent_id, thumbnail)
    progress["thumbnail_attached"] = True
    _save_progress(progress_path, progress)
    try:
        _post_parent_comment(
            youtube, parent_id,
            f"Start with the five companion Shorts in this series: {playlist_url}\n"
            "Which chapter should we investigate next?",
        )
    except Exception as exc:
        raise_if_quota_exceeded(exc)
        LOG.warning("Parent uploaded; its comment could not be created: %s", exc)

    short_ids: list[str] = []
    for index, (item, publish_at) in enumerate(zip(short_items, short_publish_times), start=1):
        short_meta = dict(item["metadata"])
        short_meta["description"] = (
            f"FULL 20-MINUTE DOCUMENTARY: {parent_url}\n"
            f"SERIES PLAYLIST: {playlist_url}\n\n"
            + str(short_meta.get("description", ""))
        )[:4900]
        if "#shorts" not in str(short_meta["title"]).casefold():
            short_meta["title"] = (str(short_meta["title"])[:52].rstrip() + " #Shorts")[:60]
        short_meta["kind"] = "short"
        short_meta["parent_video_url"] = parent_url
        short_meta["parent_link_pending"] = False
        short_meta["tags"] = list(dict.fromkeys(
            list(short_meta.get("tags", [])) + ["Shorts", "documentary", "full documentary"]
        ))[:25]
        short_id = _upload_file(youtube, Path(item["video_path"]), short_meta, publish_at)
        short_ids.append(short_id)
        progress["short_video_ids"] = list(short_ids)
        progress["status"] = f"short_{index}_uploaded"
        _save_progress(progress_path, progress)
        _playlist_add(youtube, playlist_id, short_id)
        try:
            _post_parent_comment(
                youtube, short_id,
                f"WATCH THE FULL DOCUMENTARY HERE: {parent_url}\n"
                f"All six videos in this series: {playlist_url}",
            )
        except Exception as exc:
            raise_if_quota_exceeded(exc)
            LOG.warning("Short %d uploaded; first comment failed: %s", index, exc)
        LOG.info("Parent %s — child Short %d uploaded: %s", parent_id, index, short_id)

    booster_result = {}
    try:
        from .post_publish_booster import boost_series
        booster_result = boost_series(youtube, parent_id, long_metadata, short_ids)
    except Exception as exc:
        raise_if_quota_exceeded(exc)
        LOG.warning("Post-publish booster failed (%s)", type(exc).__name__)

    final_result = {
        "job_index": job_index,
        "project_id": profile.project_id,
        "channel_id": profile.channel_id,
        "long_video_id": parent_id,
        "long_video_url": parent_url,
        "short_video_ids": short_ids,
        "playlist_id": playlist_id,
        "playlist_url": playlist_url,
        "parent_publish_at": parent_publish_at,
        "short_publish_times": short_publish_times,
        "status": "published_and_scheduled" if len(short_ids) == 5 else "partial",
        "note": "Top-level comments were posted where allowed; API does not pin them.",
        "post_publish_booster": booster_result,
    }
    _save_progress(progress_path, final_result)
    return final_result
