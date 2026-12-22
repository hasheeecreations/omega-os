from __future__ import annotations

import argparse
import json
import logging
import os
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

LOG = logging.getLogger("omega_beast.niche_director")
ROOT = Path(__file__).resolve().parents[1]
VALID_MODES = {
    "auto_rotate", "tech_ai", "finance_wealth", "dark_psychology",
    "history_mysteries", "space_science", "true_crime", "custom",
}


def load_niche_config(path: Path | None = None) -> dict[str, Any]:
    source = path or ROOT / "niches.yaml"
    try:
        payload = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    except FileNotFoundError as exc:
        raise RuntimeError(f"Niche configuration not found: {source}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("profiles"), dict):
        raise ValueError("niches.yaml must contain a profiles mapping")
    return payload


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def resolve_niche(mode: str = "auto_rotate", custom_niche: str = "",
                  now: datetime | None = None, config_path: Path | None = None) -> dict[str, Any]:
    mode = (mode or "auto_rotate").strip().lower()
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported niche_mode '{mode}'. Choose one of: {', '.join(sorted(VALID_MODES))}")
    config = load_niche_config(config_path)
    defaults = config.get("defaults", {})
    profiles = config["profiles"]
    if mode == "auto_rotate":
        rotation = [key for key in config.get("rotation_order", []) if key in profiles]
        if not rotation:
            rotation = [key for key in profiles if key != "custom"]
        moment = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
        profile_id = rotation[moment.toordinal() % len(rotation)]
    elif mode == "custom":
        custom_niche = custom_niche.strip()
        if not custom_niche:
            raise ValueError("niche_mode=custom requires a non-empty custom_niche input")
        profile_id = "custom"
    else:
        profile_id = mode

    if profile_id not in profiles:
        raise ValueError(f"Niche profile '{profile_id}' is missing from niches.yaml")
    profile = _deep_merge(defaults, profiles[profile_id])
    profile["id"] = profile_id
    if mode == "custom":
        profile["label"] = custom_niche[:100]
        profile["description"] = custom_niche[:500]
        profile["niche"] = custom_niche[:500]
        profile["trend_seeds"] = list(dict.fromkeys([custom_niche] + list(profile.get("trend_seeds", []))))[:12]
        profile["youtube_seeds"] = list(dict.fromkeys([custom_niche] + list(profile.get("youtube_seeds", []))))[:12]
    else:
        profile["niche"] = str(profile.get("description") or profile.get("label") or profile_id)
    profile["mode"] = mode
    return profile


def apply_profile_environment(profile: dict[str, Any]) -> None:
    os.environ["OMEGA_NICHE"] = str(profile.get("niche") or profile.get("description") or profile.get("label"))
    os.environ["OMEGA_SUBREDDITS"] = ",".join(str(x).lstrip("r/") for x in profile.get("subreddits", []))
    os.environ["OMEGA_VOICE"] = str(profile.get("voice", "en-US-AndrewNeural"))
    os.environ["OMEGA_LONG_VOICE_RATE"] = str(profile.get("long_rate", "+10%"))
    os.environ["OMEGA_SHORT_VOICE_RATE"] = str(profile.get("short_rate", "+12%"))
    os.environ["OMEGA_SCENE_SECONDS"] = str(profile.get("max_scene_seconds", 3.0))
    os.environ["OMEGA_MUSIC_MOOD"] = str(profile.get("music", {}).get("mood", "ambient"))
    os.environ["OMEGA_MUSIC_PROFILE"] = json.dumps(profile.get("music", {}), separators=(",", ":"))
    os.environ["OMEGA_COLOR_GRADE"] = json.dumps(profile.get("color_grade", {}), separators=(",", ":"))
    os.environ["OMEGA_NICHE_PROFILE_ID"] = str(profile.get("id", "custom"))
    os.environ["OMEGA_TREND_SEEDS"] = "|".join(str(x) for x in profile.get("trend_seeds", []))
    os.environ["OMEGA_YOUTUBE_SEEDS"] = "|".join(str(x) for x in profile.get("youtube_seeds", []))
    os.environ["OMEGA_NICHE_RULES"] = json.dumps(profile.get("content_rules", []), ensure_ascii=False)


def configure_active_niche(mode: str | None = None, custom_niche: str | None = None,
                           config_path: Path | None = None) -> dict[str, Any]:
    selected_mode = mode or os.getenv("OMEGA_NICHE_MODE", "auto_rotate")
    selected_custom = custom_niche if custom_niche is not None else os.getenv("OMEGA_CUSTOM_NICHE", "")
    profile = resolve_niche(selected_mode, selected_custom, config_path=config_path)
    apply_profile_environment(profile)
    LOG.info("Niche Director selected profile: %s (%s)", profile.get("label"), profile.get("id"))
    return profile


def main() -> int:
    parser = argparse.ArgumentParser(description="Resolve an OMEGA-OS APEX niche profile")
    parser.add_argument("--mode", default=os.getenv("OMEGA_NICHE_MODE", "auto_rotate"))
    parser.add_argument("--custom-niche", default=os.getenv("OMEGA_CUSTOM_NICHE", ""))
    args = parser.parse_args()
    print(json.dumps(configure_active_niche(args.mode, args.custom_niche), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
