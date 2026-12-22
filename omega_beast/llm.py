from __future__ import annotations

import logging
import os
import random
import time
from typing import Any, Callable

import requests

from .utils import extract_json

LOG = logging.getLogger("omega_beast.llm")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class ProviderRateLimit(RuntimeError):
    """Provider returned HTTP 429 after bounded exponential backoff."""


def _post_with_backoff(send: Callable[[], requests.Response], provider: str,
                       attempts: int = 3) -> requests.Response:
    last_response = None
    for attempt in range(attempts):
        try:
            response = send()
        except requests.RequestException:
            if attempt + 1 >= attempts:
                raise
            delay = min(20.0, (2 ** attempt) + random.random())
            LOG.warning("%s transport error; retrying in %.1fs", provider, delay)
            time.sleep(delay)
            continue

        if response.status_code == 429:
            last_response = response
            if attempt + 1 < attempts:
                retry_after = response.headers.get("Retry-After", "").strip()
                delay = float(retry_after) if retry_after.isdigit() else (2 ** attempt) + random.random()
                delay = min(30.0, max(1.0, delay))
                LOG.warning("%s rate-limited (429); retry %d/%d in %.1fs",
                            provider, attempt + 1, attempts - 1, delay)
                time.sleep(delay)
                continue
            raise ProviderRateLimit(f"{provider} remained rate-limited after {attempts} attempts")

        if response.status_code in {500, 502, 503, 504} and attempt + 1 < attempts:
            delay = min(20.0, (2 ** attempt) + random.random())
            LOG.warning("%s returned HTTP %d; retrying in %.1fs", provider, response.status_code, delay)
            time.sleep(delay)
            continue

        response.raise_for_status()
        return response

    if last_response is not None:
        raise ProviderRateLimit(f"{provider} remained rate-limited (HTTP 429)")
    raise RuntimeError(f"{provider} request exhausted retries")


def _groq(prompt: str) -> dict[str, Any]:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    # llama-3.3-70b-versatile was shut down for Free/Developer tiers on 2026-08-16.
    # GPT-OSS 120B is Groq's documented replacement; model override remains configurable.
    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b").strip()
    response = _post_with_backoff(lambda: requests.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.75,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": (
                    "You are a research-minded documentary writer. Return one valid JSON object only. "
                    "Do not invent statistics, sources, quotations, dates or events."
                )},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=(10, 240),
    ), "Groq")
    return extract_json(response.json()["choices"][0]["message"]["content"])


def _gemini(prompt: str) -> dict[str, Any]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    # gemini-2.0-flash shut down in 2026; gemini-3.8-flash is the current Flash API model.
    model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash").strip()
    response = _post_with_backoff(lambda: requests.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.75,
                "responseMimeType": "application/json",
                "maxOutputTokens": 8192,
            },
        },
        timeout=(10, 240),
    ), "Gemini")
    payload = response.json()
    candidates = payload.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini response did not contain a candidate")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    if not text.strip():
        raise RuntimeError("Gemini response contained no text")
    return extract_json(text)


def _g4f(prompt: str) -> dict[str, Any]:
    """Lazy, best-effort keyless fallback; invoked only when both hosted APIs exhaust 429s."""
    try:
        from g4f.client import Client
    except ImportError as exc:
        raise RuntimeError("Both hosted LLMs were rate-limited and optional g4f is not installed") from exc
    response = Client().chat.completions.create(
        model=os.environ.get("G4F_MODEL", "gpt-4o-mini"),
        messages=[
            {"role": "system", "content": (
                "Return a single valid JSON object only. Do not invent facts, statistics, citations or sources."
            )},
            {"role": "user", "content": prompt},
        ],
    )
    content = response.choices[0].message.content
    return extract_json(str(content))


def generate_json(prompt: str) -> tuple[dict[str, Any] | None, str]:
    """Groq -> Gemini direct REST; keyless g4f is used only if BOTH keys hit 429."""
    configured = [
        ("groq", bool(os.environ.get("GROQ_API_KEY", "").strip()), _groq),
        ("gemini", bool(os.environ.get("GEMINI_API_KEY", "").strip()), _gemini),
    ]
    if not any(item[1] for item in configured):
        raise RuntimeError("Set GROQ_API_KEY and/or GEMINI_API_KEY; local LLM downloads are disabled.")

    rate_limited: set[str] = set()
    errors: list[str] = []
    for name, enabled, provider in configured:
        if not enabled:
            continue
        try:
            result = provider(prompt)
            if not isinstance(result, dict):
                raise ValueError(f"{name} did not return a JSON object")
            LOG.info("Structured script response generated through %s", name)
            return result, name
        except ProviderRateLimit:
            rate_limited.add(name)
            LOG.warning("%s exhausted 429 retries", name)
        except Exception as exc:
            errors.append(f"{name}:{type(exc).__name__}")
            LOG.warning("%s unavailable (%s); trying the next configured provider", name, type(exc).__name__)

    enabled_names = {name for name, enabled, _ in configured if enabled}
    if enabled_names == {"groq", "gemini"} and rate_limited == {"groq", "gemini"}:
        try:
            result = _g4f(prompt)
            if isinstance(result, dict):
                LOG.warning("Both hosted APIs were rate-limited; response generated through best-effort g4f")
                return result, "g4f-keyless"
            raise ValueError("g4f did not return a JSON object")
        except Exception as exc:
            errors.append(f"g4f:{type(exc).__name__}")
            LOG.error("Keyless fallback failed (%s)", type(exc).__name__)

    detail = ", ".join(errors) if errors else "both configured APIs were rate-limited"
    raise RuntimeError(f"No hosted LLM returned usable JSON ({detail}). No local model is downloaded or started.")
