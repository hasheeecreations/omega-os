from __future__ import annotations

from .script_engine import VideoScript
from .utils import sanitize_youtube_text


def build_metadata(script: VideoScript, attribution: list[dict], video_format: str, trend_source: str = "") -> dict:
    hashtags = script.hashtags[:8]
    if video_format == "short" and "#shorts" not in [x.lower() for x in hashtags]:
        hashtags.insert(0, "#Shorts")
    title = sanitize_youtube_text(script.title, 95)
    if video_format == "short" and "#shorts" not in title.lower() and len(title) < 87:
        title = f"{title} #Shorts"
    description = (
        f"{script.description.strip()}\n\n"
        f"In this video: {script.topic}\n"
        "Subscribe for practical, research-minded explainers.\n\n"
        + " ".join(hashtags)
    )
    credits = []
    for item in attribution:
        source = item.get("source_url") or ""
        name = item.get("title") or "Untitled"
        creator = item.get("creator") or "Unknown creator"
        license_name = item.get("license") or "License details not supplied"
        license_url = item.get("license_url") or ""
        line = f"Media: {name} — {creator} ({license_name})"
        if source:
            line += f" | {source}"
        if license_url:
            line += f" | {license_url}"
        credits.append(line)
    if credits:
        description += "\n\nMEDIA CREDITS\n" + "\n".join(dict.fromkeys(credits))
    if trend_source:
        description += f"\n\nTopic signal: {trend_source}"
    description = sanitize_youtube_text(description, 4900)
    tags = list(dict.fromkeys([script.topic, *script.tags, *[x.lstrip("#") for x in hashtags]]))[:25]
    return {
        "title": title,
        "description": description,
        "tags": tags,
        "pinned_comment": sanitize_youtube_text(script.pinned_comment, 900),
        "hashtags": hashtags,
    }
