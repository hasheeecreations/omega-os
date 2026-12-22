from __future__ import annotations

import logging
import os
import random
import time
from typing import Any, Callable

import requests

from .utils import extract_json

LOG = logging.getLogger("omega_beast.llm")


def _request_with_backoff(method: Callable[[], requests.Response], provider: str,
                          attempts: int = 3) -> requests.Response:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = method()
            if response.status_code == 429 or 500 <= response.status_code < 600:
                retry_after = response.headers.get("Retry-After", "")
                delay = min(45.0, float(retry_after)) if retry_after.isdigit() else min(20.0, 2 ** attempt + random.random())
                if attempt + 1 < attempts:
                    LOG.warning("%s returned HTTP %s; retrying after %.1fs", provider, response.status_code, delay)
                    time.sleep(delay)
                    continue
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            last_error = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status == 429 or (status and status >= 500):
                if attempt + 1 < attempts:
                    time.sleep(min(20.0, 2 ** attempt + random.random()))
                    continue
            raise
    if last_error:
        raise last_error
    raise RuntimeError(f"{provider} request exhausted retries")


def _ollama(prompt: str) -> dict[str, Any]:
    base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
    response = _request_with_backoff(lambda: requests.post(
        base + "/api/generate",
        json={"model": model, "prompt": prompt, "stream": False, "format": "json",
              "options": {"temperature": 0.75, "num_predict": 1800}},
        timeout=(10, 600),
    ), "Ollama")
    return extract_json(response.json().get("response", ""))


def _groq(prompt: str) -> dict[str, Any]:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY is not configured")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
    response = _request_with_backoff(lambda: requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model, "temperature": 0.75,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You are a research-minded documentary writer. Return valid JSON only."},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=(10, 240),
    ), "Groq")
    return extract_json(response.json()["choices"][0]["message"]["content"])


def _gemini(prompt: str) -> dict[str, Any]:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not configured")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    response = _request_with_backoff(lambda: requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.75, "responseMimeType": "application/json"},
        },
        timeout=(10, 240),
    ), "Gemini")
    text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    return extract_json(text)


def _g4f(prompt: str) -> dict[str, Any]:
    """Optional keyless provider. g4f is best-effort and has no availability guarantee."""
    try:
        from g4f.client import Client
    except ImportError as exc:
        raise RuntimeError("Optional g4f package is not installed") from exc
    response = Client().chat.completions.create(
        model=os.getenv("G4F_MODEL", "gpt-4o-mini"),
        messages=[
            {"role": "system", "content": "Return only valid JSON. Do not invent sources or factual claims."},
            {"role": "user", "content": prompt},
        ],
    )
    return extract_json(str(response.choices[0].message.content))


def generate_json(prompt: str) -> tuple[dict[str, Any] | None, str]:
    """Circuit-break across free-tier services, local inference, then optional keyless g4f."""
    providers = [
        ("groq-free-tier", _groq),
        ("gemini-free-tier", _gemini),
        ("ollama-local", _ollama),
        ("g4f-keyless", _g4f),
    ]
    failed = []
    for name, provider in providers:
        try:
            result = provider(prompt)
            if not isinstance(result, dict):
                raise ValueError("Provider did not return a JSON object")
            LOG.info("Generated structured response through %s", name)
            return result, name
        except Exception as exc:
            failed.append(name)
            LOG.warning("LLM provider %s unavailable (%s)", name, type(exc).__name__)
    LOG.error("All configured free LLM providers failed: %s", ", ".join(failed))
    return None, "unavailable"
