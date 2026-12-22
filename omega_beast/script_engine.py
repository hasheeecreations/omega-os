from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from .llm import generate_json

LOG = logging.getLogger("omega_beast.script")


@dataclass
class Segment:
    text: str
    visual_query: str


@dataclass
class VideoScript:
    topic: str
    title: str
    segments: list[Segment]
    description: str
    hashtags: list[str]
    tags: list[str]
    pinned_comment: str
    llm_provider: str

    @property
    def spoken_text(self) -> str:
        return " ".join(segment.text.strip() for segment in self.segments)


def _fallback(topic: str, video_format: str) -> dict[str, Any]:
    if video_format == "short":
        segments = [
            {"text": f"Here is the part about {topic} that most people overlook.", "visual_query": "cinematic closeup surprising discovery"},
            {"text": "They focus on the exciting outcome, but skip the repeatable process.", "visual_query": "busy person scrolling phone at night"},
            {"text": "That makes every result depend on timing, mood, or luck.", "visual_query": "city traffic time lapse"},
            {"text": "Instead, define one clear action you can control every day.", "visual_query": "minimal desk planning notebook"},
            {"text": "Make it small enough to complete, even on difficult days.", "visual_query": "person checking simple habit tracker"},
            {"text": "Measure the action, review the evidence, and improve one variable.", "visual_query": "data dashboard closeup"},
            {"text": "When the process is visible, you stop guessing and start improving.", "visual_query": "person reviewing progress dashboard"},
            {"text": "Then repeat long enough for small gains to become meaningful.", "visual_query": "seedling growing time lapse"},
            {"text": "The advantage is not a secret. It is a system you keep.", "visual_query": "sunrise over modern city"},
        ]
    else:
        segments = [
            {"text": f"Today we are breaking down {topic}, not as a magic trick, but as a practical system. The goal is to separate what sounds impressive from what can actually be tested. By the end, you will have a simple framework, a way to measure progress, and a list of mistakes to avoid. Keep one question in mind throughout: what can you control consistently, even when the outcome is uncertain?", "visual_query": "cinematic documentary abstract topic"},
            {"text": "First, define the problem precisely. Vague goals create vague decisions because they do not tell you what to do next. Write down the result you want, the time horizon, and the constraints you cannot ignore. Separate facts from assumptions. If a claim cannot be checked, label it as a hypothesis instead of treating it as truth. This small discipline prevents a confident story from replacing evidence.", "visual_query": "notebook writing strategy planning"},
            {"text": "Next, identify the inputs that influence the result. Some inputs are under your control, such as preparation, consistency, quality, and the way you respond to feedback. Other inputs are outside your control, including timing, competition, platform changes, and random events. Build your process around the first group. Monitor the second group, but do not let it dictate every decision. This distinction is useful in business, learning, personal finance, and creative work.", "visual_query": "person reviewing analytics on computer"},
            {"text": "Now turn the idea into a repeatable routine. Choose one action that is small enough to complete reliably and meaningful enough to move the project forward. Define when it happens, what counts as finished, and what evidence you will record. Avoid tracking twenty metrics at once. Start with one leading indicator that reflects the behavior you want to improve. A simple system you actually use beats a sophisticated dashboard you abandon.", "visual_query": "minimal desk checklist productivity"},
            {"text": "The next step is feedback. Review results on a fixed schedule rather than reacting to every good or bad day. Ask what changed, what stayed constant, and which explanation is supported by evidence. Look for patterns across multiple attempts. One result rarely proves that a strategy works or fails. When the evidence is weak, run a smaller test. Change one variable at a time so you can understand what caused the difference.", "visual_query": "time lapse researcher studying charts"},
            {"text": "There are predictable traps. The first is confusing activity with progress: being busy does not guarantee that the important work is getting done. The second is chasing novelty whenever the routine becomes uncomfortable. The third is measuring only outcomes while ignoring the quality of the decisions that produced them. Put guardrails around these traps. Set a minimum standard, keep a short review log, and decide in advance when you will change course.", "visual_query": "overwhelmed desk smartphone notifications"},
            {"text": "A useful system also needs risk management. Protect the resources that allow you to keep going: time, attention, money, energy, and credibility. Do not build a plan that only works under perfect conditions. Add buffers, test assumptions cheaply, and avoid irreversible decisions when a smaller experiment can answer the question. Progress is not just about moving quickly. It is about staying in the game long enough to learn and improve.", "visual_query": "mountain climber carefully navigating ridge"},
            {"text": "Consider a simple example. Imagine someone trying to publish useful work every week. Their first plan is to wait for inspiration and finish everything in one exhausting session. A more reliable approach is to collect ideas during the week, outline a single useful point, and reserve a fixed block for production. The output may not improve immediately, but the person now has a process they can inspect. If quality drops, they can identify whether research, planning, or editing needs attention instead of blaming motivation.", "visual_query": "creator planning video production desk"},
            {"text": "This framework is flexible, but it is not permission to ignore context. A routine that works for one person may be unrealistic for someone with different responsibilities, resources, or constraints. Start with a version that fits your actual week. If the plan repeatedly fails, investigate whether the target is too large, the timing is wrong, or an external barrier needs to be solved. Adapt the process without changing the goal every time you encounter discomfort. That is how a routine becomes sustainable rather than another short-lived challenge.", "visual_query": "person balancing work and home schedule"},
            {"text": "Here is a practical weekly review. Write down the action you committed to, the number of times you completed it, and the result you observed. Note one thing that helped and one obstacle that returned. Keep what worked, remove unnecessary friction, and choose one adjustment for the next week. If you cannot explain why the adjustment should help, make it a test rather than a permanent rule. This keeps the process honest and adaptable.", "visual_query": "weekly planning journal calendar"},
            {"text": "The final lesson is simple: consistency is not blind repetition. It is disciplined repetition with feedback. Keep the parts that are supported by evidence, change the parts that are not, and stay realistic about what you cannot control. Choose one action from this video and apply it today. Then review it after a week. The real advantage comes from a process that gets a little better every time you use it.", "visual_query": "sunrise city skyline hopeful cinematic"},
        ]
    return {
        "title": f"{topic}: The System Most People Miss",
        "segments": segments,
        "description_angle": f"A practical, evidence-minded breakdown of {topic} with a repeatable framework and mistakes to avoid.",
        "hashtags": ["#shorts", "#learn", "#explained", "#growth"],
        "tags": [topic, "explained", "education", "strategy", "personal growth"],
        "pinned_comment": "Which part of this framework are you going to test first? Share your takeaway below.",
    }


def _prompt(topic: str, niche: str, video_format: str) -> str:
    if video_format == "short":
        spec = "Create 8 to 12 punchy narration segments totalling 90 to 125 spoken words. The first sentence must be a compelling 3-second hook. Keep sentences natural and short. Use a payoff, curiosity gaps, concrete examples, fast pacing, and an ending that loops naturally back to the hook."
    else:
        spec = "Create 9 to 13 substantial narration segments totalling 850 to 1,100 spoken words for a 6-8 minute video. Use a cold open, promise, clear sections, examples, counterpoints, practical steps, and a memorable conclusion. Avoid padding and repetitive claims."
    return f"""You are a high-retention YouTube writer and careful researcher. Niche: {niche}. Topic: {topic}.
{spec}
Do not invent statistics, named studies, quotes, or breaking-news claims. Distinguish facts from opinions. Do not give personalized financial, legal, or medical advice. Avoid deceptive clickbait.
Return ONLY valid JSON with this schema:
{{
  "title": "click-worthy accurate title, max 85 characters",
  "segments": [{{"text":"spoken narration, no stage directions or emojis","visual_query":"2-6 descriptive stock-footage search words"}}],
  "description_angle": "one sentence describing the video",
  "hashtags": ["#tag1", "#tag2", "#tag3"],
  "tags": ["search tag 1", "search tag 2"],
  "pinned_comment": "one engaging question that invites substantive comments"
}}
Each segment should generally contain one to three sentences. Do not include markdown fences."""


def create_script(topic: str, niche: str, video_format: str = "short") -> VideoScript:
    raw, provider = generate_json(_prompt(topic, niche, video_format))
    if not raw:
        raw = _fallback(topic, video_format)
    entries = raw.get("segments") or raw.get("beats") or []
    segments: list[Segment] = []
    if isinstance(entries, list):
        for item in entries:
            if isinstance(item, str):
                text = item.strip()
                query = topic
            elif isinstance(item, dict):
                text = str(item.get("text") or item.get("line") or "").strip()
                query = str(item.get("visual_query") or item.get("q") or topic).strip()
            else:
                continue
            text = re.sub(r"\s+", " ", text)
            if text:
                segments.append(Segment(text=text, visual_query=query[:180] or topic))
    if len(segments) < 3:
        raw = _fallback(topic, video_format)
        provider = "local-template"
        segments = [Segment(str(x["text"]), str(x["visual_query"])) for x in raw["segments"]]
    title = re.sub(r"\s+", " ", str(raw.get("title") or f"{topic}: Explained" )).strip()[:95]
    hashtags = raw.get("hashtags", ["#shorts", "#learn", "#explained"])
    hashtags = [str(x).strip() for x in hashtags if str(x).strip()][:8] if isinstance(hashtags, list) else []
    hashtags = [x if x.startswith("#") else "#" + re.sub(r"[^a-zA-Z0-9]", "", x) for x in hashtags]
    tags = raw.get("tags", [topic, "explained", "education"])
    tags = [str(x).strip()[:60] for x in tags if str(x).strip()][:20] if isinstance(tags, list) else [topic]
    return VideoScript(
        topic=topic,
        title=title,
        segments=segments,
        description=str(raw.get("description_angle") or f"A clear, practical guide to {topic}.").strip(),
        hashtags=hashtags,
        tags=tags,
        pinned_comment=str(raw.get("pinned_comment") or "What is your biggest takeaway? Share it below.").strip(),
        llm_provider=provider,
    )
