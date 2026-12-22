from __future__ import annotations

import logging
import os
from typing import Any

import requests

from .utils import extract_json

LOG = logging.getLogger("omega_beast.llm")


def _ollama(prompt: str) -> dict[str, Any]:
    base = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
    response = requests.post(
        base + "/api/generate",
        json={"model": model, "prompt": prompt, "stream": False, "format": "json", "options": {"temperature": 0.8, "num_predict": 1200}},
        timeout=(10, 600),
    )
    response.raise_for_status()
    return extract_json(response.json().get("response", ""))


def _groq(prompt: str) -> dict[str, Any]:
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GROQ_API_KEY not configured")
    model = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b")
    response = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": model,
            "temperature": 0.8,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": "You are a research-minded YouTube scriptwriter. Output valid JSON only."},
                {"role": "user", "content": prompt},
            ],
        },
        timeout=(10, 240),
    )
    response.raise_for_status()
    return extract_json(response.json()["choices"][0]["message"]["content"])


def _gemini(prompt: str) -> dict[str, Any]:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GEMINI_API_KEY not configured")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"},
        },
        timeout=(10, 120),
    )
    response.raise_for_status()
    text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    return extract_json(text)


def generate_json(prompt: str) -> tuple[dict[str, Any] | None, str]:
    """Try local Ollama, then optional free-tier Groq/Gemini; no paid provider is used."""
    providers = [
        ("ollama", _ollama),
        ("groq-free-tier", _groq),
        ("gemini-free-tier", _gemini),
    ]
    for name, provider in providers:
        try:
            result = provider(prompt)
            LOG.info("Script generated through %s", name)
            return result, name
        except Exception as exc:
            LOG.warning("LLM provider %s unavailable (%s)", name, type(exc).__name__)
    LOG.warning("No LLM provider available; using deterministic local script templates.")
    return None, "local-template"
