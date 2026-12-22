from __future__ import annotations

import logging
import os
import random
import re
import time
from typing import Any, Callable

import requests

from .utils import extract_json

LOG = logging.getLogger("omega_beast.llm")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TRANSIENT_HTTP_STATUSES = {408, 425, 429, 500, 502, 503, 504, 529}


class ProviderTransientError(RuntimeError):
    """A provider is temporarily unable to serve requests after retries."""


class ProviderRateLimit(ProviderTransientError):
    """Provider returned HTTP 429 after bounded exponential backoff."""


class ProviderUnavailable(ProviderTransientError):
    """Provider returned a transient 5xx/timeout/transport/structured-output failure."""


class ProviderRequestError(RuntimeError):
    """A non-transient provider response such as authentication or bad request."""


def _response_json(response: requests.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _response_error_code(response: requests.Response) -> str:
    error = _response_json(response).get("error", {})
    if isinstance(error, dict):
        return str(error.get("code", "")).strip().lower()
    return ""


def _response_details(response: requests.Response) -> str:
    """Return useful, bounded diagnostics without ever logging request credentials."""
    status = getattr(response, "status_code", "unknown")
    headers = getattr(response, "headers", {}) or {}
    request_id = next((
        str(headers.get(key, "")).strip()
        for key in ("x-request-id", "request-id", "x-goog-request-id", "groq-request-id")
        if headers.get(key)
    ), "")
    body = ""
    try:
        body = str(getattr(response, "text", "") or "")
    except Exception:
        body = ""
    if not body:
        payload = _response_json(response)
        body = str(payload) if payload else ""
    body = re.sub(r"\s+", " ", body).strip()
    details = f"HTTP {status}"
    if request_id:
        details += f"; request_id={request_id[:120]}"
    if body:
        details += f"; response={body[:700]}"
    return details


def _retry_delay(response: requests.Response, attempt: int) -> float:
    """Honor provider retry hints, including Groq's retry seconds embedded in the 429 body."""
    headers = getattr(response, "headers", {}) or {}

    for header_name in ("Retry-After", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests"):
        value = str(headers.get(header_name, "")).strip()
        if not value:
            continue
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(ms|s|m)?", value, flags=re.IGNORECASE)
        if match:
            amount = float(match.group(1))
            unit = (match.group(2) or "s").lower()
            seconds = amount / 1000.0 if unit == "ms" else amount * 60.0 if unit == "m" else amount
            return min(90.0, max(0.5, seconds))

    payload = _response_json(response)
    error = payload.get("error", {})
    message = str(error.get("message", "")) if isinstance(error, dict) else ""
    body_match = re.search(
        r"(?:try again in|retry after)\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|seconds?|secs?|s|minutes?|mins?|m)\b",
        message,
        flags=re.IGNORECASE,
    )
    if body_match:
        amount = float(body_match.group(1))
        unit = body_match.group(2).lower()
        seconds = amount / 1000.0 if unit == "ms" else amount * 60.0 if unit in {"m", "min", "mins", "minute", "minutes"} else amount
        return min(90.0, max(0.5, seconds))

    # Gemini sends google.rpc.RetryInfo.retryDelay in some 429/503 responses.
    details = error.get("details", []) if isinstance(error, dict) else []
    for item in details:
        if not isinstance(item, dict):
            continue
        delay_text = str(item.get("retryDelay", "")).strip()
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)s", delay_text)
        if match:
            return min(90.0, max(0.5, float(match.group(1))))

    return min(30.0, (2 ** attempt) + random.random())


def _post_with_backoff(
    send: Callable[[], requests.Response],
    provider: str,
    attempts: int = 4,
) -> requests.Response:
    """Retry transient HTTP failures and Groq's recoverable JSON-mode generation error."""
    if attempts < 1:
        raise ValueError("attempts must be at least one")

    for attempt in range(attempts):
        try:
            response = send()
        except requests.RequestException as exc:
            if attempt + 1 >= attempts:
                raise ProviderUnavailable(
                    f"{provider} transport failed after {attempts} attempts: "
                    f"{type(exc).__name__}: {str(exc)[:400]}"
                ) from exc
            delay = min(20.0, (2 ** attempt) + random.random())
            LOG.warning(
                "%s transport error (%s: %s); retry %d/%d in %.1fs",
                provider, type(exc).__name__, str(exc)[:250],
                attempt + 1, attempts - 1, delay,
            )
            time.sleep(delay)
            continue

        status = int(getattr(response, "status_code", 0) or 0)
        details = _response_details(response)
        error_code = _response_error_code(response)

        # This is not an invalid API request: Groq sometimes returns an empty/invalid
        # model generation for JSON mode. Re-sending the same idempotent generation
        # request can succeed; after retries it is treated as a transient outage.
        if status == 400 and error_code == "json_validate_failed":
            if attempt + 1 < attempts:
                delay = min(8.0, 1.0 * (2 ** attempt))
                LOG.warning(
                    "%s JSON-mode generation was rejected (%s); retry %d/%d in %.1fs",
                    provider, details, attempt + 1, attempts - 1, delay,
                )
                time.sleep(delay)
                continue
            raise ProviderUnavailable(
                f"{provider} repeatedly failed constrained JSON generation after "
                f"{attempts} attempts ({details})"
            )

        if status in TRANSIENT_HTTP_STATUSES:
            if attempt + 1 < attempts:
                delay = _retry_delay(response, attempt)
                LOG.warning(
                    "%s returned %s; retry %d/%d in %.1fs",
                    provider, details, attempt + 1, attempts - 1, delay,
                )
                time.sleep(delay)
                continue
            if status == 429:
                raise ProviderRateLimit(
                    f"{provider} remained rate-limited after {attempts} attempts ({details})"
                )
            raise ProviderUnavailable(
                f"{provider} remained unavailable after {attempts} attempts ({details})"
            )

        if status >= 400:
            raise ProviderRequestError(f"{provider} rejected the request ({details})")

        return response

    raise ProviderUnavailable(f"{provider} request exhausted {attempts} attempts")


def _groq(prompt: str) -> dict[str, Any]:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    # Llama 3.3 70B Versatile was shut down for Free/Developer tier in 2026.
    # GPT-OSS 120B is the documented replacement; keep the model override configurable.
    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b").strip()
    response = _post_with_backoff(lambda: requests.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.35,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": (
                    "You are a research-minded documentary writer. Return one syntactically valid JSON object only. "
                    "Use double quotes for every key and string, escape embedded quotes, and never add markdown. "
                    "Do not invent statistics, sources, quotations, dates or events."
                )},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=(10, 150),
    ), "Groq")
    try:
        return extract_json(response.json()["choices"][0]["message"]["content"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ProviderUnavailable(
            f"Groq returned HTTP 200 but no parseable JSON completion: {type(exc).__name__}: {exc}"
        ) from exc


def _gemini(prompt: str) -> dict[str, Any]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    # Gemini 2.0 Flash was retired; this remains configurable per project/model access.
    model = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash").strip()
    response = _post_with_backoff(lambda: requests.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.45,
                "responseMimeType": "application/json",
                "maxOutputTokens": 8192,
            },
        },
        timeout=(10, 120),
    ), "Gemini")
    payload = response.json()
    candidates = payload.get("candidates") or []
    if not candidates:
        raise ProviderUnavailable("Gemini returned HTTP 200 without a candidate")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(str(part.get("text", "")) for part in parts if isinstance(part, dict))
    if not text.strip():
        raise ProviderUnavailable("Gemini returned HTTP 200 with no text")
    try:
        return extract_json(text)
    except (TypeError, ValueError) as exc:
        raise ProviderUnavailable(f"Gemini returned text that was not valid JSON: {exc}") from exc


def _g4f(prompt: str) -> dict[str, Any]:
    """Lazy keyless fallback; invoked only after both hosted providers have transient failures."""
    try:
        from g4f.client import Client
    except ImportError as exc:
        raise RuntimeError("Both hosted LLMs were temporarily unavailable and optional g4f is not installed") from exc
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


def generate_json(prompt: str, *, prefer_secondary: bool = False) -> tuple[dict[str, Any] | None, str]:
    """Groq -> Gemini direct REST; optionally try Gemini first on content-quality retries."""
    configured = [
        ("groq", bool(os.environ.get("GROQ_API_KEY", "").strip()), _groq),
        ("gemini", bool(os.environ.get("GEMINI_API_KEY", "").strip()), _gemini),
    ]
    if prefer_secondary:
        configured.reverse()
    if not any(item[1] for item in configured):
        raise RuntimeError("Set GROQ_API_KEY and/or GEMINI_API_KEY; local LLM downloads are disabled.")

    transient_failures: set[str] = set()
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
        except ProviderTransientError as exc:
            transient_failures.add(name)
            errors.append(f"{name}:{type(exc).__name__}:{str(exc)[:700]}")
            LOG.warning("%s temporarily unavailable: %s", name, str(exc)[:700])
        except Exception as exc:
            errors.append(f"{name}:{type(exc).__name__}:{str(exc)[:500]}")
            LOG.warning(
                "%s failed (%s: %s); trying the next configured provider",
                name, type(exc).__name__, str(exc)[:350],
            )

    enabled_names = {name for name, enabled, _ in configured if enabled}
    # Mixed transient failures must also fail over: e.g. Groq 429 + Gemini 503,
    # or Groq JSON-mode generation failure + Gemini 503.
    # Authentication, invalid-model and malformed-request errors never trigger g4f.
    if enabled_names == {"groq", "gemini"} and transient_failures == {"groq", "gemini"}:
        try:
            result = _g4f(prompt)
            if isinstance(result, dict):
                LOG.warning("Both hosted APIs were temporarily unavailable; response generated through g4f")
                return result, "g4f-keyless"
            raise ValueError("g4f did not return a JSON object")
        except Exception as exc:
            errors.append(f"g4f:{type(exc).__name__}:{str(exc)[:500]}")
            LOG.exception("Keyless g4f fallback failed")

    detail = " | ".join(errors) if errors else "both configured APIs were unavailable"
    raise RuntimeError(
        "No hosted LLM returned usable JSON. "
        f"Provider diagnostics: {detail}. No local language model is downloaded or started."
    )
