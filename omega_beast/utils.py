from __future__ import annotations

import json
import logging
import math
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

LOG = logging.getLogger("omega_beast")


def _stream_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_command(command: list[str], *, cwd: Path | None = None, timeout: int = 1800) -> None:
    """Run a subprocess and preserve complete stdout/stderr when it fails."""
    if not command:
        raise ValueError("Command cannot be empty")
    if timeout <= 0:
        raise ValueError("Command timeout must be positive")
    LOG.debug("Running: %s", " ".join(map(str, command)))
    try:
        result = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required executable not found: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        stdout = _stream_text(exc.stdout)
        stderr = _stream_text(exc.stderr)
        raise RuntimeError(
            f"Command timed out after {timeout}s: {command[0]}\\n"
            f"STDOUT:\\n{stdout}\\nSTDERR:\\n{stderr}"
        ) from exc
    if result.returncode != 0:
        raise RuntimeError(
            f"Command failed ({result.returncode}): {' '.join(map(str, command))}\\n"
            f"STDOUT:\\n{result.stdout or ''}\\nSTDERR:\\n{result.stderr or ''}"
        )


def media_duration(path: Path) -> float:
    """Read media duration with explicit missing-file, timeout and ffprobe diagnostics."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Media file does not exist: {path}")
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(path),
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("Required executable not found: ffprobe") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"ffprobe timed out after 30s for {path}\\n"
            f"STDOUT:\\n{_stream_text(exc.stdout)}\\nSTDERR:\\n{_stream_text(exc.stderr)}"
        ) from exc

    if result.returncode != 0:
        raise RuntimeError(
            f"ffprobe failed ({result.returncode}) for {path}\\n"
            f"STDOUT:\\n{result.stdout or ''}\\nSTDERR:\\n{result.stderr or ''}"
        )
    try:
        duration = float(result.stdout.strip())
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Could not read media duration: {path}\\n"
            f"ffprobe stdout: {result.stdout or ''}\\nffprobe stderr: {result.stderr or ''}"
        ) from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError(
            f"Media has invalid duration ({duration!r}): {path}\\n"
            f"ffprobe stderr: {result.stderr or ''}"
        )
    return duration


def sanitize_youtube_text(value: Any, limit: int = 5000) -> str:
    """Remove control/format characters that can make YouTube reject metadata."""
    if limit < 0:
        raise ValueError("Text limit cannot be negative")
    text = unicodedata.normalize("NFC", str(value or ""))
    text = text.replace("\\r\\n", "\\n").replace("\\r", "\\n")
    cleaned = []
    for character in text:
        category = unicodedata.category(character)
        if character in {"\\n", "\\t"} or not category.startswith("C"):
            cleaned.append(character)
    return "".join(cleaned).strip()[:limit]


def extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = chr(96) * 3
    cleaned = re.sub(r"^" + re.escape(fence) + r"(?:json)?\\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\\s*" + re.escape(fence) + r"$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM response did not contain a JSON object")
    value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("LLM JSON response must be an object")
    return value


def safe_filename(value: str, limit: int = 64) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return (value or "omega-video")[:limit]


def ass_escape(value: str) -> str:
    return value.replace("\\\\", "\\\\\\\\").replace("{", "\\\\{").replace("}", "\\\\}").replace("\\n", " ")
