from __future__ import annotations

import logging
from typing import Any

LOG = logging.getLogger("omega_beast.post_publish_booster")


def add_child_links_to_parent(youtube, parent_video_id: str, parent_metadata: dict[str, Any],
                              short_video_ids: list[str]) -> dict[str, Any]:
    short_urls = [f"https://www.youtube.com/shorts/{video_id}" for video_id in short_video_ids]
    lines = ["COMPANION SHORTS — WATCH THE FULL SET"]
    lines.extend(f"{index}. {url}" for index, url in enumerate(short_urls, start=1))
    description = (str(parent_metadata.get("description", "")) + "\n\n" + "\n".join(lines))[:5000]
    updated = False
    try:
        current = youtube.videos().list(part="snippet", id=parent_video_id).execute()
        if not current.get("items"):
            raise RuntimeError("Parent video was not returned by videos.list")
        snippet = dict(current["items"][0]["snippet"])
        snippet["description"] = description
        youtube.videos().update(part="snippet", body={"id": parent_video_id, "snippet": snippet}).execute()
        updated = True
        LOG.info("Parent description updated with %d companion Short links", len(short_urls))
    except Exception as exc:
        LOG.warning("Parent description update failed (%s)", type(exc).__name__)
    try:
        comment = (
            "Which of these five moments deserves a full follow-up? Watch the companion Shorts, "
            "then return to the complete investigation:\n" + "\n".join(short_urls)
        )
        youtube.commentThreads().insert(
            part="snippet",
            body={"snippet": {"videoId": parent_video_id,
                              "topLevelComment": {"snippet": {"textOriginal": comment[:9000]}}}},
        ).execute()
    except Exception as exc:
        LOG.warning("Parent companion comment failed (%s)", type(exc).__name__)
    return {"short_urls": short_urls, "parent_description_updated": updated}


def boost_series(youtube, parent_video_id: str, parent_metadata: dict[str, Any],
                 short_video_ids: list[str]) -> dict[str, Any]:
    return add_child_links_to_parent(youtube, parent_video_id, parent_metadata, short_video_ids)
