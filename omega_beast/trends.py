from __future__ import annotations

import html
import logging
import math
import re
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

import requests

LOG = logging.getLogger("omega_beast.trends")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "OMEGA-BEAST/2.0 (topic-research; contact: repository owner)"})


def _tokens(value: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{3,}", value.lower()) if t not in {"the", "and", "for", "with", "from", "your", "this", "that"}}


def _google_trends(region: str, category: int | str | None = None) -> list[dict[str, Any]]:
    url = "https://trends.google.com/trending/rss"
    # The free Trending Now RSS contract is geo-filtered; its observed category
    # parameters are silently ignored. Niche category IDs remain in profiles as
    # metadata while seed/autocomplete scoring provides the actual niche relevance.
    if category not in (None, "", 0, "0"):
        LOG.debug("Google Trends RSS is geo-only; niche category %s is applied via seed relevance", category)
    response = SESSION.get(url, params={"geo": region}, timeout=15)
    response.raise_for_status()
    root = ET.fromstring(response.content)
    items: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = item.findtext("title", default="").strip()
        if not title:
            continue
        traffic = item.findtext("approx_traffic", default="")
        items.append({"title": html.unescape(title), "source": "Google Trends", "traffic": traffic})
    return items


def _reddit_hot(subreddits: tuple[str, ...]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for subreddit in subreddits:
        try:
            url = f"https://www.reddit.com/r/{quote(subreddit, safe='')}/hot.json"
            response = SESSION.get(url, params={"limit": 20}, timeout=12)
            response.raise_for_status()
            payload = response.json()
            for entry in payload.get("data", {}).get("children", []):
                post = entry.get("data", {})
                title = str(post.get("title", "")).strip()
                if not title or post.get("stickied"):
                    continue
                items.append({
                    "title": title,
                    "source": f"Reddit r/{subreddit}",
                    "score": int(post.get("score", 0) or 0),
                    "comments": int(post.get("num_comments", 0) or 0),
                    "created_utc": float(post.get("created_utc", 0) or 0),
                    "url": "https://www.reddit.com" + str(post.get("permalink", "")),
                })
        except (requests.RequestException, ValueError, TypeError) as exc:
            LOG.debug("Reddit trend fetch skipped for r/%s: %s", subreddit, exc)
    return items


def discover_topic(region: str, niche: str, subreddits: tuple[str, ...], fallback: str) -> dict[str, Any]:
    """Fetch public trends without an API key and score them for niche relevance."""
    candidates: list[dict[str, Any]] = []
    try:
        candidates.extend(_google_trends(region))
    except (requests.RequestException, ET.ParseError) as exc:
        LOG.warning("Google Trends RSS unavailable; continuing with Reddit: %s", exc)
    candidates.extend(_reddit_hot(subreddits))
    if not candidates:
        return {"topic": fallback, "source": "configured fallback", "trend_score": 0.0}

    niche_tokens = _tokens(niche)
    now = time.time()
    ranked: list[tuple[float, dict[str, Any]]] = []
    for candidate in candidates:
        title = str(candidate.get("title", ""))
        overlap = len(_tokens(title) & niche_tokens)
        freshness = 1.0
        if candidate.get("created_utc"):
            age_hours = max(0.0, (now - float(candidate["created_utc"])) / 3600.0)
            freshness = math.exp(-age_hours / 30.0)
        engagement = math.log1p(max(0, int(candidate.get("score", 0))))
        engagement += 1.3 * math.log1p(max(0, int(candidate.get("comments", 0))))
        trend_score = (1.0 + overlap * 2.0) * freshness + engagement
        if candidate.get("source") == "Google Trends":
            trend_score += 2.0
        candidate["trend_score"] = round(trend_score, 3)
        ranked.append((trend_score, candidate))

    ranked.sort(key=lambda pair: pair[0], reverse=True)
    best = ranked[0][1]
    if niche_tokens and not (_tokens(str(best["title"])) & niche_tokens) and best["source"].startswith("Reddit"):
        relevant = [item for _, item in ranked if _tokens(str(item["title"])) & niche_tokens]
        if relevant:
            best = relevant[0]
    return {"topic": best["title"], "source": best["source"], "trend_score": best["trend_score"], "source_url": best.get("url")}
