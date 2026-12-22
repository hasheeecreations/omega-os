from __future__ import annotations

import logging
import os
from pathlib import Path

import requests

LOG = logging.getLogger("omega_beast.youtube")


def upload_video(video_path: Path, metadata: dict, privacy: str = "public") -> str:
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    required = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise RuntimeError("YouTube upload credentials missing: " + ", ".join(missing))
    token_response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["YT_CLIENT_ID"].strip(),
            "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
            "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
            "grant_type": "refresh_token",
        },
        timeout=25,
    )
    token_response.raise_for_status()
    token_data = token_response.json()
    access_token = token_data.get("access_token")
    if not access_token:
        raise RuntimeError(f"Google OAuth did not return an access token: {token_data.get('error_description', token_data.get('error', 'unknown error'))}")

    credentials = Credentials(token=access_token, token_uri="https://oauth2.googleapis.com/token")
    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    body = {
        "snippet": {
            "title": metadata["title"][:100],
            "description": metadata["description"][:5000],
            "tags": metadata["tags"][:25],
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
        media_body=MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4"),
    )
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            LOG.info("YouTube upload progress: %.1f%%", status.progress() * 100)
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("YouTube API accepted the upload but returned no video ID")

    try:
        youtube.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {"snippet": {"textOriginal": metadata["pinned_comment"]}},
                }
            },
        ).execute()
        LOG.info("Top-level comment posted; pinning is not exposed by the YouTube Data API")
    except Exception as exc:
        LOG.warning("Video uploaded; pinned comment could not be posted: %s", exc)
    return f"https://www.youtube.com/watch?v={video_id}"
