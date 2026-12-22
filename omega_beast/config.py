from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    work_dir: Path = ROOT / "work"
    output_dir: Path = ROOT / "output"
    region: str = "US"
    niche: str = "personal finance, business, technology and self improvement"
    default_topic: str = "The hidden cost of ignoring compound growth"
    video_format: str = "short"
    voice: str = "en-US-AndrewNeural"
    voice_rate: str = "+10%"
    width: int = 1080
    height: int = 1920
    fps: int = 30
    max_video_seconds: int = 55
    max_scene_seconds: float = 3.6
    auto_trend: bool = True
    upload: bool = True
    privacy: str = "public"
    subreddit_list: tuple[str, ...] = ("personalfinance", "Entrepreneur", "technology")

    @classmethod
    def from_env(cls, video_format: str | None = None) -> "Settings":
        fmt = (video_format or os.getenv("OMEGA_FORMAT", "short")).strip().lower()
        if fmt not in {"short", "long"}:
            fmt = "short"
        region = os.getenv("OMEGA_REGION", "US").strip().upper() or "US"
        niche = os.getenv("OMEGA_NICHE", cls.niche).strip() or cls.niche
        subs = tuple(
            item.strip().lstrip("r/")
            for item in os.getenv("OMEGA_SUBREDDITS", "personalfinance,Entrepreneur,technology").split(",")
            if item.strip()
        )
        width, height = (1080, 1920) if fmt == "short" else (1920, 1080)
        if os.getenv("OMEGA_WIDTH") and os.getenv("OMEGA_HEIGHT"):
            width = _env_int("OMEGA_WIDTH", width, 480, 3840)
            height = _env_int("OMEGA_HEIGHT", height, 480, 2160)
        return cls(
            work_dir=Path(os.getenv("OMEGA_WORK_DIR", str(ROOT / "work"))).resolve(),
            output_dir=Path(os.getenv("OMEGA_OUTPUT_DIR", str(ROOT / "output"))).resolve(),
            region=region,
            niche=niche,
            default_topic=os.getenv("OMEGA_TOPIC", "The hidden cost of ignoring compound growth").strip(),
            video_format=fmt,
            voice=os.getenv("OMEGA_VOICE", "en-US-AndrewNeural").strip(),
            voice_rate=os.getenv("OMEGA_VOICE_RATE", "+10%").strip(),
            width=width,
            height=height,
            fps=_env_int("OMEGA_FPS", 30, 24, 60),
            max_video_seconds=_env_int("OMEGA_MAX_SECONDS", 55 if fmt == "short" else 600, 15, 1800),
            max_scene_seconds=max(2.5, min(5.0, float(os.getenv("OMEGA_SCENE_SECONDS", "3.6")))),
            auto_trend=_env_bool("OMEGA_AUTO_TREND", True),
            upload=_env_bool("OMEGA_UPLOAD", True),
            privacy=os.getenv("YT_PRIVACY", "public").strip().lower(),
            subreddit_list=subs,
        )

    def ensure_directories(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        (self.work_dir / "media").mkdir(parents=True, exist_ok=True)
