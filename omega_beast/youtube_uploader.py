from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

LOG = logging.getLogger("omega_beast.youtube")
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]


def get_youtube_service(job_index: int = 1, profile=None):
    """Build refreshable OAuth credentials from the repository's existing three YouTube secrets."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if profile is None:
        from .quota_rotator import profile_for_job
        profile = profile_for_job(job_index)
    credentials = Credentials(
        token=None,
        refresh_token=profile.refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=profile.client_id,
        client_secret=profile.client_secret,
        scopes=SCOPES,
    )
    credentials.refresh(Request())
    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    channels = youtube.channels().list(part="id", mine=True, maxResults=5).execute()
    channel_ids = [str(item.get("id")) for item in channels.get("items", []) if item.get("id")]
    if not channel_ids:
        raise RuntimeError(f"OAuth identity {profile.name} did not resolve to a YouTube channel")
    if profile.channel_id and profile.channel_id not in channel_ids:
        raise RuntimeError(f"OAuth identity {profile.name} does not match its configured channel")
    LOG.info("OAuth refreshed; publishing identity resolved to channel %s", channel_ids[0])
    return youtube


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
        if len(result) >= 20:
            break
    return result


def upload_video(video_path: Path, metadata: dict[str, Any], privacy: str = "public",
                 job_index: int = 1) -> str:
    """Single-video uploader. Caller must supply a passing APEX audit manifest."""
    from googleapiclient.http import MediaFileUpload
    from .quota_rotator import raise_if_quota_exceeded

    audit = metadata.get("audit_report")
    if not isinstance(audit, dict) or audit.get("passed") is not True or int(audit.get("score", 0)) < 90:
        raise RuntimeError("Upload blocked: a passing APEX five-pass audit manifest (>=90/100) is required")
    youtube = get_youtube_service(job_index=job_index)
    body = {
        "snippet": {
            "title": str(metadata["title"])[:100],
            "description": str(metadata["description"])[:5000],
            "tags": _safe_tags(metadata.get("tags", [])),
            "categoryId": os.getenv("YT_CATEGORY_ID", "27"),
        },
        "status": {
            "privacyStatus": privacy if privacy in {"public", "unlisted", "private"} else "unlisted",
            "selfDeclaredMadeForKids": False,
        },
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024,
                                   resumable=True, mimetype="video/mp4"),
    )
    response = None
    while response is None:
        try:
            status, response = request.next_chunk()
        except Exception as exc:
            raise_if_quota_exceeded(exc)
            raise
        if status:
            LOG.info("YouTube upload progress: %.1f%%", status.progress() * 100)
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("YouTube upload returned no videoId")
    return f"https://www.youtube.com/watch?v={video_id}"
