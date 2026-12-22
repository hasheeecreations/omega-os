from __future__ import annotations

import html
import json
import logging
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import quote

import requests

from .memory_bank import MemoryBank, default_memory_path, normalize_topic
from .trends import _google_trends, _reddit_hot
from .seo_autocomplete_harvester import youtube_suggestions

LOG = logging.getLogger("omega_beast.radar")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "OMEGA-BEAST/3.0 (trend discovery; public feeds)"})


def _youtube_trending(region: str) -> list[dict[str, Any]]:
    """Best-effort public page scrape; YouTube may change or geo-restrict this HTML."""
    url = "https://www.youtube.com/feed/trending"
    response = SESSION.get(url, params={"gl": region}, timeout=18)
    response.raise_for_status()
    body = response.text
    found: dict[str, dict[str, Any]] = {}
    patterns = [
        r'"title":\{"runs":\[\{"text":"((?:\\.|[^"\\])*)"\}\]\}',
        r'"videoRenderer":\{"videoId":"([^"]+)".{0,2500}?"title":\{"runs":\[\{"text":"((?:\\.|[^"\\])*)"\}\]',
    ]
    for match in re.finditer(patterns[1], body, flags=re.DOTALL):
        video_id, encoded_title = match.group(1), match.group(2)
        try:
            title = json.loads('"' + encoded_title + '"')
        except json.JSONDecodeError:
            continue
        if title:
            found[video_id] = {
                "topic": html.unescape(title),
                "source": "YouTube Trending",
                "source_url": f"https://www.youtube.com/watch?v={video_id}",
                "score": 3.0,
            }
    if not found:
        for encoded_title in re.findall(patterns[0], body):
            try:
                title = json.loads('"' + encoded_title + '"')
            except json.JSONDecodeError:
                continue
            if title and len(title) > 12:
                found[normalize_topic(title)] = {
                    "topic": html.unescape(title),
                    "source": "YouTube Trending",
                    "source_url": url,
                    "score": 2.0,
                }
    return list(found.values())[:60]


def _news_signals(topic: str, limit: int = 5) -> list[dict[str, str]]:
    query = quote(topic)
    url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
    results = []
    try:
        response = SESSION.get(url, timeout=15)
        response.raise_for_status()
        root = ET.fromstring(response.content)
        for item in root.findall(".//item")[:limit]:
            title = item.findtext("title", "").strip()
            link = item.findtext("link", "").strip()
            raw_snippet = item.findtext("description", "").strip()
            snippet = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_snippet))).strip()
            published = item.findtext("pubDate", "").strip()
            if title and link:
                results.append({
                    "title": html.unescape(title),
                    "url": link,
                    "snippet": snippet[:800],
                    "published_at": published,
                })
    except (requests.RequestException, ET.ParseError) as exc:
        LOG.debug("News RSS unavailable for %s: %s", topic, exc)
    return results


def gather_candidates(region: str, subreddits: tuple[str, ...], google_category: int | str | None = None) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    try:
        for item in _google_trends(region, google_category):
            candidates.append({
                "topic": str(item.get("title", "")),
                "source": "Google Trends RSS",
                "source_url": item.get("link", ""),
                "traffic": item.get("traffic", ""),
                "score": 10.0,
            })
    except Exception as exc:
        LOG.warning("Google Trends unavailable: %s", exc)

    try:
        for item in _reddit_hot(subreddits):
            score = float(item.get("score", 0)) + 1.5 * float(item.get("comments", 0))
            age_hours = max(0.0, (time.time() - float(item.get("created_utc", time.time()))) / 3600)
            score = (score ** 0.5) * (2.71828 ** (-age_hours / 48.0))
            candidates.append({
                "topic": str(item.get("title", "")),
                "source": item.get("source", "Reddit"),
                "source_url": item.get("url", ""),
                "score": score,
                "engagement": int(item.get("score", 0)),
            })
    except Exception as exc:
        LOG.warning("Reddit feeds unavailable: %s", exc)

    try:
        candidates.extend(_youtube_trending(region))
    except (requests.RequestException, ValueError) as exc:
        LOG.warning("YouTube Trending scrape unavailable: %s", exc)

    # Profile-specific YouTube autosuggest gives the public trend feed a niche-seeded surface.
    for seed in tuple(os.getenv("OMEGA_YOUTUBE_SEEDS", "").split("|"))[:8]:
        seed = seed.strip()
        if not seed:
            continue
        try:
            for rank, suggestion in enumerate(youtube_suggestions(seed)[:8], start=1):
                candidates.append({
                    "topic": suggestion,
                    "source": "YouTube Search Autocomplete",
                    "source_url": "https://www.youtube.com/results?search_query=" + quote(suggestion),
                    "seed": seed,
                    "score": max(1.0, 8.0 - rank * 0.5),
                })
        except (requests.RequestException, ValueError, TypeError) as exc:
            LOG.debug("YouTube niche seed autocomplete unavailable (%s)", type(exc).__name__)

    return [item for item in candidates if len(str(item.get("topic", ""))) >= 8]


def build_daily_topic_plan(root, count: int = 10, region: str = "US",
                           subreddits: tuple[str, ...] = ("technology", "business", "worldnews", "science"),
                           niche: str = "", trend_seeds: tuple[str, ...] = (),
                           youtube_seeds: tuple[str, ...] = (),
                           google_category: int | str | None = None) -> dict[str, Any]:
    bank = MemoryBank(default_memory_path(root))
    raw = gather_candidates(region, subreddits, google_category)
    # Add fresh news headlines for the niche's configured search seeds as additional trend candidates.
    for seed in list(dict.fromkeys([*trend_seeds, *youtube_seeds]))[:10]:
        for headline in _news_signals(str(seed), limit=3):
            raw.append({
                "topic": headline["title"],
                "source": "Google News RSS niche seed",
                "source_url": headline["url"],
                "snippet": headline.get("snippet", ""),
                "published_at": headline.get("published_at", ""),
                "score": 5.0,
                "seed": str(seed),
            })
    stop_words = {"the", "and", "for", "with", "from", "how", "why", "what", "this", "that", "into"}
    niche_tokens = {token for token in re.findall(r"[a-z0-9]{3,}", niche.lower()) if token not in stop_words}
    niche_aliases = {
        "finance": {"financial", "money", "investing", "investment", "stocks", "stock", "markets", "market", "banking", "economy", "crypto", "trading"},
        "personalfinance": {"financial", "money", "investing", "investment", "stocks", "stock", "banking", "economy", "budget", "debt"},
        "business": {"startup", "founder", "company", "companies", "entrepreneur", "corporate", "businesses", "revenue"},
        "technology": {"tech", "ai", "software", "cybersecurity", "robotics", "chips", "computing", "internet", "semiconductor"},
        "improvement": {"habits", "habit", "productivity", "discipline", "focus", "learning", "career", "mindset", "growth"},
        "self": {"habits", "habit", "productivity", "discipline", "focus", "learning", "career", "mindset", "growth"},
    }
    for token in list(niche_tokens):
        niche_tokens.update(niche_aliases.get(token, set()))
    for candidate in raw:
        topic_tokens = {token for token in re.findall(r"[a-z0-9]{3,}", str(candidate.get("topic", "")).lower()) if token not in stop_words}
        overlap = len(niche_tokens & topic_tokens)
        base = float(candidate.get("score", 0) or 0)
        candidate["niche_overlap"] = overlap
        candidate["score"] = round(base * (1.0 if not niche_tokens or overlap else 0.72) + overlap * 4.0, 3)
    unique = bank.select_unique(raw, limit=count)
    if len(unique) < count:
        raise RuntimeError(
            f"Only {len(unique)} fresh, non-duplicate trend topics found; {count} required. "
            "The factory will not invent breaking trends or silently repeat old topics."
        )
    for index, item in enumerate(unique, start=1):
        item["job_index"] = index
        existing = item.get("research_headlines", [])
        item["research_headlines"] = (existing + _news_signals(str(item["topic"]), limit=5))[:8]
    return {"version": 1, "created_at": time.time(), "items": unique}
