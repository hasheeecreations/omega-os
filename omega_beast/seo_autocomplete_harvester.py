from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import requests

LOG = logging.getLogger("omega_beast.seo_autocomplete")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Mozilla/5.0 (compatible; OMEGA-OS-APEX/4.0; +https://github.com/hasheeecreations/omega-os)"})


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f]+", " ", value)).strip()


def youtube_suggestions(query: str, timeout: int = 12) -> list[str]:
    response = SESSION.get(
        "https://suggestqueries.google.com/complete/search",
        params={"client": "youtube", "ds": "yt", "q": query},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    suggestions = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
    return list(dict.fromkeys(_clean(str(item[0] if isinstance(item, list) else item))
                              for item in suggestions if item))


def harvest_keywords(seeds: list[str], output_path: Path | None = None,
                     max_seeds: int = 12, delay_seconds: float = 0.15) -> list[dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for seed in list(dict.fromkeys(_clean(x) for x in seeds if _clean(x)))[:max_seeds]:
        try:
            suggestions = youtube_suggestions(seed)
            for rank, suggestion in enumerate(suggestions, start=1):
                key = suggestion.casefold()
                entry = results.setdefault(key, {"keyword": suggestion, "sources": [], "score": 0.0})
                entry["sources"].append("youtube_autocomplete")
                entry["score"] += max(1.0, 12.0 - rank)
        except (requests.RequestException, ValueError, TypeError, IndexError) as exc:
            LOG.warning("Autocomplete query failed (%s)", type(exc).__name__)
        time.sleep(max(0.0, delay_seconds))
    ordered = sorted(results.values(), key=lambda item: (item["score"], len(item["keyword"])), reverse=True)
    for item in ordered:
        item["sources"] = sorted(set(item["sources"]))
    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(ordered, ensure_ascii=False, indent=2), encoding="utf-8")
    return ordered
