from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable


EMOTION_TERMS = {
    "hidden": 3, "truth": 3, "mistake": 3, "warning": 3, "crisis": 3, "secret": 2,
    "risk": 2, "cost": 2, "collapse": 3, "breakthrough": 2, "why": 1, "actually": 1,
    "revealed": 2, "never": 2, "wrong": 2, "danger": 2, "surprising": 2,
}


@dataclass
class CTRPack:
    title: str
    title_candidates: list[dict[str, Any]]
    description: str
    tags: list[str]
    hashtags: list[str]
    primary_keyword: str
    thumbnail_text: str
    title_score: float


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _unique_phrases(values: Iterable[str]) -> list[str]:
    result, seen = [], set()
    for item in values:
        cleaned = _normalize(str(item))
        key = cleaned.casefold()
        if cleaned and key not in seen:
            result.append(cleaned)
            seen.add(key)
    return result


def _primary_keyword(value: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", _normalize(value))
    # A compact 1–4 word head term can be front-loaded without truncating the topic itself.
    return " ".join(words[:4])[:34].strip()


def candidate_titles(topic: str, keywords: list[str] | None = None,
                     winning_patterns: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    keywords = _unique_phrases([topic, *(keywords or [])])
    primary = _primary_keyword(keywords[0] if keywords else topic)
    short = primary[:34].rstrip(" :-")
    raw_titles = [
        ("Curiosity Gap", f"{short}: The Hidden Story"),
        ("Curiosity Gap", f"What Nobody Explains About {short}"),
        ("Contrarian Truth", f"The Truth About {short}"),
        ("Contrarian Truth", f"Why {short} Works Differently"),
        ("Urgency", f"The {short} Warning You Should Know"),
        ("Urgency", f"What Changed in {short}"),
        ("High-Stakes Number", f"5 Mistakes People Make With {short}"),
        ("High-Stakes Number", f"7 Facts That Change {short}"),
        ("Mechanism", f"How {short} Really Works"),
        ("Consequence", f"The Real Cost of {short}"),
    ]
    archetypes = (winning_patterns or {}).get("title_archetypes", {})
    candidates, seen = [], set()
    for archetype, raw in raw_titles:
        title = _normalize(raw).strip(" :-")
        if len(title) > 60:
            title = title[:57].rsplit(" ", 1)[0].rstrip(" :-")
        if len(title) < 35:
            title = (title + " Explained: What Matters Most")[:60]
        if title.casefold() in seen:
            continue
        seen.add(title.casefold())
        candidates.append({
            "archetype": archetype,
            "title": title,
            "score": score_title(title, primary, keywords, str(archetypes.get(archetype, ""))),
        })
    return sorted(candidates, key=lambda item: item["score"], reverse=True)[:10]


def score_title(title: str, primary_keyword: str, keywords: list[str] | None = None,
                winning_formula: str = "", thumbnail_text: str = "") -> float:
    text, lower = _normalize(title), _normalize(title).casefold()
    primary = _normalize(primary_keyword).casefold()
    score = 55.0
    if primary and primary in lower[:40]:
        score += 18
    elif primary and any(token in lower[:40] for token in primary.split()[:2]):
        score += 9
    score += 10 if 35 <= len(text) <= 60 else -min(15, abs(len(text) - 48) * 0.6)
    score += sum(points for word, points in EMOTION_TERMS.items() if re.search(r"\b" + word + r"\b", lower))
    if winning_formula and any(token in lower for token in winning_formula.casefold().split()[:3]):
        score += 3
    if thumbnail_text and thumbnail_text.casefold() in lower:
        score -= 8
    if text.endswith("?"):
        score += 2
    if re.search(r"\b\d+\b", text):
        score += 2
    return max(0.0, min(100.0, score))


def build_tags(primary_keyword: str, keywords: list[str], niche: str,
               target_chars: int = 465, min_tags: int = 12, max_tags: int = 20) -> list[str]:
    pool = _unique_phrases([
        primary_keyword, *keywords, niche,
        f"{primary_keyword} explained", f"{primary_keyword} documentary",
        f"{primary_keyword} facts", f"how {primary_keyword} works",
        f"{primary_keyword} analysis", f"{primary_keyword} 2026",
        "documentary", "deep dive", "explained", "educational video",
        "long form documentary", "research explained",
    ])
    tags, used = [], 0
    for tag in pool:
        tag = tag[:60]
        cost = len(tag) + (1 if tags else 0)
        if used + cost > min(500, max(1, target_chars)):
            continue
        tags.append(tag)
        used += cost
        if len(tags) >= max_tags:
            break
    for fallback in ["explained", "documentary", "deep dive", "educational", "analysis"]:
        if len(tags) >= min_tags:
            break
        cost = len(fallback) + 1
        if fallback not in tags and used + cost <= 500:
            tags.append(fallback)
            used += cost
    return tags


def build_description(topic: str, chapter_titles: list[str], sources: list[dict[str, str]],
                      hashtags: list[str], duration_seconds: int, parent_url: str = "",
                      short_urls: list[str] | None = None, niche: str = "") -> str:
    step = max(1, duration_seconds // max(1, len(chapter_titles)))
    chapter_lines = []
    for index, chapter in enumerate(chapter_titles):
        seconds = min(duration_seconds - 1, index * step)
        chapter_lines.append(f"{seconds // 60:02d}:{seconds % 60:02d} {chapter}")
    source_lines = "\n".join(f"- {item.get('title', 'Source')}: {item.get('url', '')}" for item in sources[:12])
    links = []
    if parent_url:
        links.append(f"FULL DOCUMENTARY: {parent_url}")
    links.extend(f"COMPANION SHORT {index}: {url}" for index, url in enumerate(short_urls or [], start=1))
    body = (
        f"{topic}: a source-led documentary deep dive in {niche or 'this subject area'}.\n\n"
        "This investigation explains the background, the strongest available evidence, the competing explanations, "
        "the wider consequences and the questions that remain unresolved. It distinguishes confirmed information "
        "from interpretation and does not present speculation as fact. The chapter markers below make it easy to "
        "revisit the key sections, compare the evidence and follow the full narrative in chronological order.\n\n"
        "CHAPTERS\n" + ("\n".join(chapter_lines) or "00:00 Introduction") +
        "\n\nRESEARCH SOURCES\n" + (source_lines or "- Research leads are identified in the script and supporting notes.") +
        "\n\n" + ("\n".join(links) + "\n\n" if links else "") +
        "Subscribe for carefully sourced documentaries and explainers. Share the chapter that changed your understanding."
    )
    if len(body) < (800 if duration_seconds >= 180 else 300):
        body += "\n\nEDITORIAL NOTE\nThis video is designed as an accessible, evidence-led explainer. It provides context, defines important terms, and identifies where further verification or research is needed. Use the chapter markers to return to the main arguments and share this documentary with viewers interested in the subject."
    return (body + "\n\n" + " ".join(hashtags[:5]))[:5000]


def package_video(topic: str, keywords: list[str], niche: str,
                  chapter_titles: list[str], sources: list[dict[str, str]],
                  duration_seconds: int, winning_patterns: dict[str, Any] | None = None,
                  parent_url: str = "", short_urls: list[str] | None = None) -> CTRPack:
    phrases = _unique_phrases([*keywords, topic])
    primary = _primary_keyword(phrases[0] if phrases else topic)
    candidates = candidate_titles(primary, keywords, winning_patterns)
    selected = candidates[0]
    thumbnail_text = "LOOK BEYOND THIS"
    hashtags = ["#Documentary", "#Explained", "#DeepDive"]
    description = build_description(topic, chapter_titles, sources, hashtags, duration_seconds,
                                    parent_url, short_urls, niche)
    tags = build_tags(primary, keywords, niche)
    return CTRPack(selected["title"], candidates, description, tags, hashtags,
                   primary, thumbnail_text, float(selected["score"]))
