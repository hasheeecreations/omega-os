from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any

LOG = logging.getLogger("omega_beast.quota")


class QuotaDeferred(RuntimeError):
    """Quota was exhausted; defer work instead of attempting to evade the limit."""


@dataclass(frozen=True)
class CredentialProfile:
    name: str
    project_id: str
    client_id: str
    client_secret: str
    refresh_token: str
    channel_id: str | None = None
    approved: bool = False


def load_profiles() -> list[CredentialProfile]:
    raw = os.getenv("YOUTUBE_TOKEN_POOL_JSON", "").strip()
    if raw:
        try:
            entries = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("YOUTUBE_TOKEN_POOL_JSON must be a valid JSON array") from exc
        if not isinstance(entries, list) or not entries:
            raise RuntimeError("YOUTUBE_TOKEN_POOL_JSON must contain at least one credential profile")
        profiles = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise RuntimeError(f"Token pool item {index} is not an object")
            required = ("project_id", "client_id", "client_secret", "refresh_token")
            missing = [key for key in required if not str(entry.get(key, "")).strip()]
            if missing:
                raise RuntimeError(f"Token pool item {index} missing: {', '.join(missing)}")
            profiles.append(CredentialProfile(
                name=str(entry.get("name") or f"profile-{index + 1}"),
                project_id=str(entry["project_id"]),
                client_id=str(entry["client_id"]),
                client_secret=str(entry["client_secret"]),
                refresh_token=str(entry["refresh_token"]),
                channel_id=str(entry.get("channel_id") or "") or None,
                approved=bool(entry.get("approved", False)),
            ))
        if not all(profile.approved for profile in profiles):
            raise RuntimeError("Every token-pool profile must explicitly set approved=true and be authorized for its target channel.")
        if len(profiles) > 1:
            channel_ids = [profile.channel_id for profile in profiles]
            project_ids = [profile.project_id for profile in profiles]
            if any(not value for value in channel_ids) or len(set(channel_ids)) != len(channel_ids):
                raise RuntimeError("Multiple profiles must target distinct, explicitly identified channels; same-channel quota rotation is not supported.")
            if len(set(project_ids)) != len(project_ids):
                raise RuntimeError("Multiple profiles must use distinct declared Google Cloud projects; use one profile per project/channel target.")
        return profiles

    required = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
    if all(os.getenv(key, "").strip() for key in required):
        return [CredentialProfile(
            name="default",
            project_id=os.getenv("YT_GOOGLE_CLOUD_PROJECT", "default"),
            client_id=os.environ["YT_CLIENT_ID"].strip(),
            client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
            refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
            channel_id=os.getenv("YT_CHANNEL_ID") or None,
            approved=True,
        )]
    raise RuntimeError("Set YOUTUBE_TOKEN_POOL_JSON or YT_CLIENT_ID/YT_CLIENT_SECRET/YT_REFRESH_TOKEN")


def profile_for_job(job_index: int, profiles: list[CredentialProfile] | None = None) -> CredentialProfile:
    """Deterministic assignment across explicitly approved targets, never quota-evasion failover."""
    profiles = profiles or load_profiles()
    if not profiles:
        raise RuntimeError("No approved YouTube credential profiles")
    selected = profiles[(job_index - 1) % len(profiles)]
    LOG.info("Publishing job %d with approved profile %s / project %s", job_index, selected.name, selected.project_id)
    return selected


def raise_if_quota_exceeded(error: Exception) -> None:
    if isinstance(error, QuotaDeferred):
        raise error
    text = str(error).lower()
    if "quotaexceeded" in text or "quota exceeded" in text or "daily limit" in text:
        raise QuotaDeferred(
            "YouTube API quota is exhausted. Work is left unpublished for a later run; "
            "credentials will not be rotated to evade a project or channel quota."
        ) from error
