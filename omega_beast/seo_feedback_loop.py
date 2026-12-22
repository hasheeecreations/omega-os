from __future__ import annotations

import json
import logging
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG = logging.getLogger("omega_beast.seo_feedback")


def _tokens(text: str) -> list[str]:
    stop = {"the", "and", "for", "with", "from", "this", "that", "your", "what", "how", "why", "video"}
    return [word for word in re.findall(r"[a-z0-9]{3,}", text.lower()) if word not in stop]


def collect_channel_videos(youtube, limit: int = 50) -> list[dict[str, Any]]:
    channel_response = youtube.channels().list(part="contentDetails", mine=True, maxResults=1).execute()
    channels = channel_response.get("items", [])
    if not channels:
        return []
    uploads_playlist = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    playlist_response = youtube.playlistItems().list(
        part="snippet,contentDetails", playlistId=uploads_playlist, maxResults=min(50, limit)
    ).execute()
    video_ids = [str(item.get("contentDetails", {}).get("videoId", "")) for item in playlist_response.get("items", [])]
    video_ids = [value for value in video_ids if value]
    if not video_ids:
        return []
    response = youtube.videos().list(part="snippet,statistics", id=",".join(video_ids), maxResults=50).execute()
    return response.get("items", [])


def analyze_videos(items: list[dict[str, Any]], niche_id: str = "general") -> dict[str, Any]:
    rows, keyword_counter, archetypes, hour_counter = [], Counter(), Counter(), Counter()
    for item in items:
        snippet = item.get("snippet", {})
        stats = item.get("statistics", {})
        title = str(snippet.get("title", ""))
        views = int(stats.get("viewCount", 0) or 0)
        likes = int(stats.get("likeCount", 0) or 0)
        comments = int(stats.get("commentCount", 0) or 0)
        published_at = str(snippet.get("publishedAt", ""))
        try:
            published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
            hour_counter[published.hour] += 1
        except ValueError:
            pass
        keyword_counter.update(_tokens(title))
        score = views + likes * 20 + comments * 8
        low = title.lower()
        if any(word in low for word in ("hidden", "truth", "secret", "nobody")):
            archetypes["curiosity_gap"] += score
        if any(word in low for word in ("why", "wrong", "mistake", "myth")):
            archetypes["contrarian"] += score
        rows.append({"video_id": item.get("id"), "title": title, "views": views,
                     "likes": likes, "comments": comments, "score": score, "published_at": published_at})
    return {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "niche_id": niche_id,
        "sample_size": len(rows),
        "winning_keywords": [{"keyword": key, "frequency": value} for key, value in keyword_counter.most_common(30)],
        "title_archetypes": dict(archetypes),
        "publish_hours_utc": [{"hour": key, "count": value} for key, value in hour_counter.most_common()],
        "top_videos": sorted(rows, key=lambda row: row["score"], reverse=True)[:10],
    }


def update_winning_patterns(output_path: Path, youtube=None, limit: int = 50,
                            niche_id: str = "general") -> dict[str, Any]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if youtube is None:
        from .youtube_uploader import get_youtube_service
        youtube = get_youtube_service()
    try:
        selected = analyze_videos(collect_channel_videos(youtube, limit), niche_id=niche_id)
    except Exception as exc:
        LOG.warning("SEO feedback refresh failed (%s); preserving existing niche memory", type(exc).__name__)
        existing = load_winning_patterns(output_path, niche_id=niche_id)
        if existing:
            return existing
        selected = {"updated_at": datetime.now(timezone.utc).isoformat(), "niche_id": niche_id,
                    "sample_size": 0, "winning_keywords": [], "title_archetypes": {},
                    "publish_hours_utc": [], "top_videos": []}
    try:
        memory = json.loads(output_path.read_text(encoding="utf-8")) if output_path.exists() else {}
    except (OSError, json.JSONDecodeError):
        memory = {}
    if not isinstance(memory, dict):
        memory = {}
    niche_patterns = memory.get("niche_patterns", {})
    if not isinstance(niche_patterns, dict):
        niche_patterns = {}
    niche_patterns[niche_id] = selected
    memory = {
        "version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "active_niche": niche_id,
        "niche_patterns": niche_patterns,
    }
    output_path.write_text(json.dumps(memory, ensure_ascii=False, indent=2), encoding="utf-8")
    return selected


def load_winning_patterns(path: Path, niche_id: str = "general") -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            return {}
        by_niche = value.get("niche_patterns", {})
        if isinstance(by_niche, dict):
            selected = by_niche.get(niche_id)
            return selected if isinstance(selected, dict) else {}
        return value
    except (OSError, json.JSONDecodeError):
        return {}
