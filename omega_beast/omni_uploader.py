from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

import requests

from .quota_rotator import CredentialProfile, profile_for_job, raise_if_quota_exceeded, QuotaDeferred

LOG = logging.getLogger("omega_beast.omni_uploader")


def _service(profile: CredentialProfile):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": profile.client_id,
            "client_secret": profile.client_secret,
            "refresh_token": profile.refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    response.raise_for_status()
    token_data = response.json()
    access_token = token_data.get("access_token")
    if not access_token:
        raise RuntimeError("Google OAuth token refresh failed: " + str(token_data.get("error", "unknown error")))
    credentials = Credentials(token=access_token, token_uri="https://oauth2.googleapis.com/token")
    return build("youtube", "v3", credentials=credentials, cache_discovery=False)


def _execute(request):
    try:
        return request.execute()
    except Exception as exc:
        raise_if_quota_exceeded(exc)
        raise


def _upload_file(youtube, video_path: Path, metadata: dict[str, Any], publish_at: str) -> str:
    from googleapiclient.http import MediaFileUpload
    body = {
        "snippet": {
            "title": str(metadata["title"])[:100],
            "description": str(metadata["description"])[:5000],
            "tags": [str(item)[:60] for item in metadata.get("tags", [])[:25]],
            "categoryId": os.getenv("YT_CATEGORY_ID", "27"),
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": bool(metadata.get("contains_synthetic_media", False)),
            "paidProductPlacementDetails": {"hasPaidProductPlacement": False},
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
    response = youtube.playlists().insert(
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
    # Custom thumbnail support can become available only after YouTube processing finishes.
    for attempt in range(8):
        try:
            _execute(youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumbnail_path), mimetype="image/jpeg"),
            ))
            return
        except Exception as exc:
            raise_if_quota_exceeded(exc)
            if attempt == 7:
                LOG.warning("Thumbnail upload failed after retries for %s: %s", video_id, exc)
                return
            time.sleep(min(20 * (attempt + 1), 90))


def publish_parent_and_shorts(job_index: int, long_video: Path, long_metadata: dict[str, Any],
                              thumbnail: Path, short_items: list[dict[str, Any]],
                              parent_publish_at: str, short_publish_times: list[str],
                              profile: CredentialProfile | None = None) -> dict[str, Any]:
    """Upload parent first; all child Shorts receive its URL, first comment and series playlist."""
    if len(short_items) != 5 or len(short_publish_times) != 5:
        raise ValueError("Each parent documentary must have exactly five linked Shorts")
    profile = profile or profile_for_job(job_index)
    youtube = _service(profile)

    playlist_id, playlist_url = _create_playlist(
        youtube,
        f"OMEGA DOCUMENTARY SERIES: {long_metadata['title'][:100]}",
        "Watch the full documentary first, followed by its five companion Shorts. "
        "Videos are arranged in the intended parent-to-Short sequence.",
    )
    parent_description = str(long_metadata["description"])
    long_metadata = dict(long_metadata)
    long_metadata["description"] = (parent_description + f"\n\nSERIES PLAYLIST\n{playlist_url}")[:4900]
    parent_id = _upload_file(youtube, long_video, long_metadata, parent_publish_at)
    parent_url = f"https://www.youtube.com/watch?v={parent_id}"
    _playlist_add(youtube, playlist_id, parent_id)
    _set_thumbnail(youtube, parent_id, thumbnail)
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
        short_meta["title"] = (str(short_meta["title"])[:88] + " #Shorts")[:100]
        short_meta["tags"] = list(dict.fromkeys(
            list(short_meta.get("tags", [])) + ["Shorts", "documentary", "full documentary"]
        ))[:25]
        short_id = _upload_file(youtube, Path(item["video_path"]), short_meta, publish_at)
        short_ids.append(short_id)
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

    return {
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
    }
