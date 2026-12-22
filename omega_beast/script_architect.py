from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .llm import generate_json

LOG = logging.getLogger("omega_beast.script_architect")
WORD_RE = re.compile(r"\b[\w'-]+\b")
TENSION_WORDS = {
    "collapse", "crisis", "hidden", "mistake", "warning", "secret", "risk", "failure",
    "danger", "surprise", "reveal", "unexpected", "turning", "critical", "breakthrough",
    "contradiction", "evidence", "cost", "consequence", "because", "however", "but",
    "first", "never", "only", "suddenly", "until", "instead", "why",
}


@dataclass
class MicroChapter:
    chapter_number: int
    title: str
    text: str
    visual_query: str
    key_points: list[str] = field(default_factory=list)


@dataclass
class ShortMoment:
    title: str
    text: str
    hashtags: list[str]
    source_chapter: int
    tension_score: float


@dataclass
class DocumentaryScript:
    topic: str
    title: str
    hook: str
    chapters: list[dict[str, Any]]
    micro_chapters: list[MicroChapter]
    shorts: list[ShortMoment]
    description: str
    tags: list[str]
    sources: list[dict[str, str]]
    word_count: int
    provider: str

    @property
    def narration_segments(self):
        from .script_engine import Segment
        return [Segment(item.text, item.visual_query) for item in self.micro_chapters]


def _word_count(text: str) -> int:
    return len(WORD_RE.findall(text))


def _safe_title(topic: str, raw: dict[str, Any]) -> str:
    value = re.sub(r"\s+", " ", str(raw.get("title") or f"{topic}: The Complete Story")).strip()
    return value[:96]


def _json_call(prompt: str, stage: str, *, prefer_secondary: bool = False) -> tuple[dict[str, Any], str]:
    data, provider = generate_json(prompt, prefer_secondary=prefer_secondary)
    if not isinstance(data, dict):
        raise RuntimeError(
            f"No usable LLM response for {stage}. Configure GROQ_API_KEY and/or GEMINI_API_KEY; g4f is a last-resort keyless fallback. "
            "The documentary pipeline refuses to publish generic filler as researched long-form content."
        )
    return data, provider


CHAPTER_MIN_WORDS = 340
CHAPTER_MAX_WORDS = 370
CHAPTER_GENERATION_ATTEMPTS = 3


def _generate_chapter_with_length(prompt: str, chapter_index: int) -> tuple[dict[str, Any], str, str]:
    """Generate a chapter within the strict narration budget, alternating provider priority."""
    last_word_count = 0
    for attempt in range(CHAPTER_GENERATION_ATTEMPTS):
        attempt_prompt = prompt
        if attempt:
            attempt_prompt += (
                f"\nYour previous response contained {last_word_count} words and did not meet the required length. "
                f"Rewrite it with strictly {CHAPTER_MIN_WORDS}-{CHAPTER_MAX_WORDS} spoken words. "
                "Count the narration words carefully. Do not return an outline, notes, or explanations."
            )
        data, provider = _json_call(
            attempt_prompt,
            f"chapter {chapter_index} length attempt {attempt + 1}",
            prefer_secondary=(attempt % 2 == 1),
        )
        narration = re.sub(r"\s+", " ", str(data.get("narration", ""))).strip()
        last_word_count = _word_count(narration)
        if CHAPTER_MIN_WORDS <= last_word_count <= CHAPTER_MAX_WORDS:
            return data, provider, narration
        LOG.warning(
            "Chapter %d response had %d words (required %d-%d); retrying with %s provider priority",
            chapter_index, last_word_count, CHAPTER_MIN_WORDS, CHAPTER_MAX_WORDS,
            "secondary" if attempt % 2 == 1 else "primary",
        )
    raise RuntimeError(
        f"Chapter {chapter_index} remained outside the strict {CHAPTER_MIN_WORDS}-"
        f"{CHAPTER_MAX_WORDS}-word target after {CHAPTER_GENERATION_ATTEMPTS} attempts "
        f"(last response: {last_word_count} words). Refusing to publish a mismatched script."
    )


def _hook_candidates(topic: str, outline: list[str], source_headlines: list[str]) -> tuple[str, list[str], str]:
    context = "\n".join(source_headlines[:5]) or "No verified headlines were available."
    prompt = f"""Create exactly THREE different two-sentence cold-open hooks for a serious YouTube documentary.
Topic: {topic}
Chapter plan: {json.dumps(outline)}
Available public-source headlines (may be incomplete; do not invent facts): {context}
Each hook must be speakable in 8-12 seconds, specific to the topic, high-curiosity without deceptive claims,
and open a question that the video genuinely answers. Return JSON:
{{"hooks":["hook one","hook two","hook three"],"best_reason":"brief reason"}}
No numbers or facts unless directly present in the supplied headlines."""
    data, provider = _json_call(prompt, "hook optimization")
    hooks = [re.sub(r"\s+", " ", str(item)).strip() for item in data.get("hooks", []) if str(item).strip()]
    if len(hooks) < 3:
        raise RuntimeError("Hook optimizer did not return three usable variants")
    hooks = hooks[:3]

    def score(text: str) -> float:
        words = WORD_RE.findall(text)
        lower = text.lower()
        curiosity = sum(2.0 for token in ("why", "how", "what", "until", "but", "hidden", "because", "turns out") if token in lower)
        specificity = min(2.0, len(set(w.lower() for w in words)) / 20.0)
        concision = 2.0 if 18 <= len(words) <= 34 else max(0.0, 2.0 - abs(len(words) - 26) / 12)
        sentence_count = text.count(".") + text.count("?") + text.count("!")
        structure = 1.5 if sentence_count == 2 else max(0.0, 1.5 - abs(sentence_count - 2) * 0.5)
        unsupported = 2.0 if re.search(r"\b\d+(?:\.\d+)?%|\b\d{4,}\b", text) else 0.0
        return curiosity + specificity + concision + structure - unsupported

    chosen = max(hooks, key=score)
    return chosen, hooks, provider


def _chapter_prompt(topic: str, niche: str, title: str, chapter_index: int,
                    chapter_count: int, previous_summary: str, research_context: str) -> str:
    phase = "cold open + pattern-interrupt intro" if chapter_index == 1 else (
        "high-retention climax and evidence-led conclusion" if chapter_index == chapter_count else "deep-dive investigation"
    )
    return f"""You are writing chapter {chapter_index} of {chapter_count} for a 18-22 minute YouTube documentary.
Topic: {topic}
Niche: {niche}
Chapter title: {title}
Chapter role: {phase}
Previous-chapter continuity summary: {previous_summary or "Opening chapter."}
Source notes from public feeds (headlines are leads, not verified evidence):
{research_context or "No external headline notes available."}

Write 340-370 words of original spoken narration in natural, vivid English.
For chapter 1, start with a two-sentence cold open that creates a precise curiosity gap; then use a pattern interrupt and clearly state what the viewer will understand.
For every chapter, include a concrete example or explanatory analogy, distinguish established facts from uncertainty, and end with an unresolved question or forward reference.
At roughly 3, 6, 9, 12, 15 and 18 minutes, place a natural open loop that is paid off later; do not use repetitive fake cliffhangers.
For the final chapter, deliver the climax and resolve the main promise.
Do not invent statistics, quotations, named studies, dates, or attributed claims. If a detail is not supported by the source notes or general well-established knowledge, label it as an example or uncertainty.
Avoid padding, repeated thesis statements, generic motivational filler, or unsupported accusations.
Return valid JSON only:
{{"narration":"340-370 spoken words","visual_query":"one concrete visual-search query","key_points":["point one","point two"],"continuity_summary":"two sentences for the next chapter"}}
Do not include markdown fences."""


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]


def split_micro_chapters(chapters: list[dict[str, Any]], target_words: int = 165) -> list[MicroChapter]:
    result: list[MicroChapter] = []
    for chapter_number, chapter in enumerate(chapters, start=1):
        sentences = _sentences(str(chapter["narration"]))
        buffer: list[str] = []
        count = 0
        part = 0
        for sentence in sentences:
            words = _word_count(sentence)
            if buffer and count >= target_words - 25:
                result.append(MicroChapter(
                    chapter_number=chapter_number,
                    title=str(chapter["title"]) if part == 0 else f"{chapter['title']} — continued",
                    text=" ".join(buffer),
                    visual_query=str(chapter.get("visual_query") or chapter["title"]),
                    key_points=[str(value) for value in chapter.get("key_points", [])][:2],
                ))
                part += 1
                buffer, count = [], 0
            buffer.append(sentence)
            count += words
        if buffer:
            result.append(MicroChapter(
                chapter_number=chapter_number,
                title=str(chapter["title"]) if part == 0 else f"{chapter['title']} — continued",
                text=" ".join(buffer),
                visual_query=str(chapter.get("visual_query") or chapter["title"]),
                key_points=[str(value) for value in chapter.get("key_points", [])][:2],
            ))
    return result


def extract_short_moments(chapters: list[dict[str, Any]], count: int = 5) -> list[ShortMoment]:
    candidates: list[tuple[float, int, int, str]] = []
    all_ranges: list[tuple[int, int, int, str]] = []
    global_offset = 0
    for chapter_number, chapter in enumerate(chapters, start=1):
        text = str(chapter["narration"])
        words = WORD_RE.findall(text)
        sentences = _sentences(text)
        sentence_spans = []
        cursor = 0
        for sentence in sentences:
            n = _word_count(sentence)
            sentence_spans.append((cursor, min(len(words), cursor + n), sentence))
            cursor += n
        for start in range(0, max(1, len(words) - 80), 22):
            end = min(len(words), start + 120)
            if end - start < 90:
                continue
            chosen = [sentence for left, right, sentence in sentence_spans if right > start and left < end]
            snippet = " ".join(chosen)
            while chosen and _word_count(snippet) > 120:
                chosen.pop()
                snippet = " ".join(chosen)
            if _word_count(snippet) < 95:
                continue
            lower = snippet.lower()
            tension = sum(1.0 for token in TENSION_WORDS if re.search(r"\b" + re.escape(token) + r"\b", lower))
            tension += min(3.0, snippet.count("?") * 0.8 + snippet.count("!") * 0.4)
            hook_bonus = 1.0 if any(term in lower for term in ("the reason", "what happened", "the problem", "the turning point")) else 0.0
            candidates.append((tension + hook_bonus, chapter_number, global_offset + start, snippet))
        global_offset += len(words)

    candidates.sort(key=lambda item: item[0], reverse=True)
    selected: list[ShortMoment] = []
    selected_ranges: list[tuple[int, int]] = []
    for score, chapter_number, offset, snippet in candidates:
        start, end = offset, offset + _word_count(snippet)
        if any(not (end <= left - 50 or start >= right + 50) for left, right in selected_ranges):
            continue
        cleaned = snippet.strip()
        title_words = WORD_RE.findall(cleaned)[:5]
        short_title = " ".join(word.capitalize() for word in title_words).strip()
        if not short_title:
            short_title = f"Chapter {chapter_number} Key Moment"
        selected.append(ShortMoment(
            title=(f"{short_title} — {len(selected) + 1}")[:75],
            text=cleaned + " The complete documentary is linked below.",
            hashtags=["#Shorts", "#Explained", "#Documentary"],
            source_chapter=chapter_number,
            tension_score=round(score, 2),
        ))
        selected_ranges.append((start, end))
        if len(selected) >= count:
            break
    if len(selected) < count:
        raise RuntimeError(f"Could extract only {len(selected)} non-overlapping short moments; {count} required")
    return selected


def generate_documentary(topic: str, niche: str, research_headlines: list[dict[str, str]] | None = None,
                         chapter_count: int = 10, minimum_words: int = 3400,
                         maximum_words: int = 3700) -> DocumentaryScript:
    if not 10 <= chapter_count <= 12:
        raise ValueError("A documentary must contain 10-12 chapters")
    if minimum_words < chapter_count * CHAPTER_MIN_WORDS or maximum_words > chapter_count * CHAPTER_MAX_WORDS or maximum_words < minimum_words:
        raise ValueError("Documentary word limits must fit the per-chapter 340-370 word budget")
    research_headlines = research_headlines or []
    headline_lines = [
        f"{item.get('title', '')}: {item.get('snippet', '')}".strip()
        for item in research_headlines if item.get("title")
    ]
    research_context = "\n".join(f"- {line[:1000]}" for line in headline_lines[:8])
    outline_prompt = f"""Create a logical {chapter_count}-chapter documentary outline for the topic: {topic}
Niche: {niche}
Use a cold open and pattern-interrupt in chapter one, 10-12 deep-dive chapter topics, and a climax/conclusion at the end.
The outline must be evidence-minded, non-repetitive, and suitable for an 18-22 minute narration.
Return JSON only: {{"title":"accurate compelling title under 90 chars","chapters":["exactly {chapter_count} distinct chapter titles"],"description":"two-sentence summary","tags":["up to 15 topic tags"]}}
Do not invent breaking-news facts or use fake statistics."""
    outline, provider = _json_call(outline_prompt, "documentary outline")
    chapter_titles = [str(item).strip() for item in outline.get("chapters", []) if str(item).strip()]
    if len(chapter_titles) < 10:
        raise RuntimeError("Documentary outline must contain at least 10 distinct chapters")
    chapter_titles = chapter_titles[:chapter_count]
    chosen_hook, hook_variants, hook_provider = _hook_candidates(topic, chapter_titles, headline_lines)

    chapters: list[dict[str, Any]] = []
    previous_summary = ""
    providers = [provider, hook_provider]
    for index, chapter_title in enumerate(chapter_titles, start=1):
        prompt = _chapter_prompt(topic, niche, chapter_title, index, len(chapter_titles), previous_summary, research_context)
        data, chapter_provider, narration = _generate_chapter_with_length(prompt, index)
        if index == 1:
            body_sentences = _sentences(narration)
            hook_sentences = _sentences(chosen_hook)
            if len(hook_sentences) >= 2 and len(body_sentences) >= 2:
                # Keep the selected cold open only when it preserves the strict chapter word budget.
                candidate_narration = " ".join(hook_sentences[:2] + body_sentences[2:])
                candidate_words = _word_count(candidate_narration)
                if CHAPTER_MIN_WORDS <= candidate_words <= CHAPTER_MAX_WORDS:
                    narration = candidate_narration
                else:
                    LOG.warning(
                        "Selected cold open would move chapter 1 outside %d-%d words; keeping the validated model opening",
                        CHAPTER_MIN_WORDS, CHAPTER_MAX_WORDS,
                    )
        chapter = {
            "title": chapter_title,
            "narration": narration,
            "visual_query": str(data.get("visual_query") or chapter_title),
            "key_points": [str(x) for x in data.get("key_points", [])][:5],
            "word_count": _word_count(narration),
        }
        chapters.append(chapter)
        previous_summary = str(data.get("continuity_summary") or narration[-500:])[:700]
        providers.append(chapter_provider)
        LOG.info("Generated chapter %d/%d (%d words)", index, len(chapter_titles), chapter["word_count"])

    total_words = sum(chapter["word_count"] for chapter in chapters)
    if not minimum_words <= total_words <= maximum_words:
        raise RuntimeError(
            f"Documentary contains {total_words} words; required range is "
            f"{minimum_words}-{maximum_words}. Refusing to render an off-spec 18-22 minute script."
        )
    micro_chapters = split_micro_chapters(chapters)
    if not 15 <= len(micro_chapters) <= 30:
        LOG.warning("Documentary produced %d render chunks; target range is 15-20, continuing with 15-30.",
                    len(micro_chapters))
    shorts = extract_short_moments(chapters, 5)
    title = _safe_title(topic, outline)
    description = str(outline.get("description") or f"A documentary investigation into {topic}.").strip()
    tags = [str(item)[:60] for item in outline.get("tags", []) if str(item).strip()][:20]
    return DocumentaryScript(
        topic=topic,
        title=title,
        hook=chosen_hook,
        chapters=chapters,
        micro_chapters=micro_chapters,
        shorts=shorts,
        description=description,
        tags=tags or [topic, "documentary", "explained"],
        sources=research_headlines,
        word_count=total_words,
        provider=",".join(dict.fromkeys(providers)),
    )


def save_documentary(script: DocumentaryScript, path) -> None:
    payload = asdict(script)
    payload["word_count"] = script.word_count
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
