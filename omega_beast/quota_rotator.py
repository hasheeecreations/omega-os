from __future__ import annotations

import logging
import os
from dataclasses import dataclass

LOG = logging.getLogger("omega_beast.oauth")


class QuotaDeferred(RuntimeError):
    """The daily API quota was exhausted. Never retry with another identity to bypass it."""


@dataclass(frozen=True)
class CredentialProfile:
    name: str
    project_id: str
    client_id: str
    client_secret: str
    refresh_token: str
    channel_id: str | None = None


def load_profiles() -> list[CredentialProfile]:
    required = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        raise RuntimeError("Missing existing YouTube OAuth secrets: " + ", ".join(missing))
    tokens = [value.strip() for value in os.environ["YT_REFRESH_TOKEN"].split(",") if value.strip()]
    # Tokens share the same Google Cloud project/client quota. Rotation is deterministic
    # identity selection for authorized channels only, never a quota-exceeded fallback.
    unique = list(dict.fromkeys(tokens))
    if not unique:
        raise RuntimeError("YT_REFRESH_TOKEN contains no refresh token")
    client_id = os.environ["YT_CLIENT_ID"].strip()
    client_secret = os.environ["YT_CLIENT_SECRET"].strip()
    project_id = os.getenv("YT_GOOGLE_CLOUD_PROJECT", "shared-youtube-project")
    return [
        CredentialProfile(
            name=f"oauth-channel-{index + 1}",
            project_id=project_id,
            client_id=client_id,
            client_secret=client_secret,
            refresh_token=token,
        )
        for index, token in enumerate(unique)
    ]


def profile_for_job(job_index: int, profiles: list[CredentialProfile] | None = None) -> CredentialProfile:
    profiles = profiles or load_profiles()
    if job_index < 1:
        raise ValueError("job_index must be >= 1")
    selected = profiles[(job_index - 1) % len(profiles)]
    LOG.info("Selected OAuth identity %s for job %d; shared project quota remains unchanged",
             selected.name, job_index)
    return selected


def raise_if_quota_exceeded(error: Exception) -> None:
    if isinstance(error, QuotaDeferred):
        raise error
    text = str(error).lower()
    if "quotaexceeded" in text or "quota exceeded" in text or "daily limit" in text:
        raise QuotaDeferred(
            "YouTube API quota exhausted. This job is deferred; credentials are not rotated to evade limits."
        ) from error
