from __future__ import annotations

import re
from pathlib import Path

from .utils import ass_escape
from .voice_engine import WordTiming

POWER_WORDS = {
    "stop", "never", "secret", "mistake", "truth", "system", "proof", "risk", "money",
    "profit", "loss", "growth", "compound", "focus", "simple", "hidden", "critical",
    "first", "only", "every", "always", "avoid", "build", "protect", "control",
}


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    return f"{hours}:{minutes:02d}:{secs:05.2f}"


def write_ass(words: list[WordTiming], output: Path, width: int, height: int) -> Path:
    vertical = height > width
    font_size = 104 if vertical else 74
    margin_v = int(height * (0.24 if vertical else 0.16))
    style = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,DejaVu Sans,{font_size},&H00FFFFFF,&H0000D7FF,&H00000000,&H96000000,-1,0,0,0,100,100,1,0,1,8,4,5,70,70,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    for item in words:
        token = ass_escape(item.text.upper())
        if not token:
            continue
        normalized = re.sub(r"[^a-z0-9]", "", token.lower())
        color = "&H0000FF70&" if normalized in POWER_WORDS or any(ch.isdigit() for ch in normalized) else "&H0000D7FF&"
        start = _ass_time(item.start)
        end = _ass_time(max(item.end, item.start + 0.08))
        anim = r"{\an5\fscx132\fscy132\t(0,105,\fscx100\fscy100)\bord8\shad4\c" + color + "}"
        events.append(f"Dialogue: 1,{start},{end},Default,,0,0,0,,{anim}{token}")
    output.write_text(style + "\n".join(events) + "\n", encoding="utf-8")
    return output
