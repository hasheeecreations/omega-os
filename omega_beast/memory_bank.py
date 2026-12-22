from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

LOG = logging.getLogger("omega_beast.memory")
_LOCK = threading.RLock()


def normalize_topic(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", value.lower())).strip()


def _tokens(value: str) -> set[str]:
    return {word for word in normalize_topic(value).split() if len(word) > 2}


def similarity(left: str, right: str) -> float:
    a, b = normalize_topic(left), normalize_topic(right)
    if not a or not b:
        return 0.0
    seq = SequenceMatcher(None, a, b).ratio()
    ta, tb = _tokens(a), _tokens(b)
    jac = len(ta & tb) / max(1, len(ta | tb))
    bigrams_a = {a[i:i + 2] for i in range(max(0, len(a) - 1))}
    bigrams_b = {b[i:i + 2] for i in range(max(0, len(b) - 1))}
    char = len(bigrams_a & bigrams_b) / max(1, len(bigrams_a | bigrams_b))
    return max(seq, 0.65 * jac + 0.35 * char)


class MemoryBank:
    """Single-writer JSON ledger; parallel matrix workers return results to one finalizer."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": 1, "updated_at": None, "topics": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("topics"), list):
                raise ValueError("invalid ledger schema")
            data.setdefault("version", 1)
            return data
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            backup = self.path.with_suffix(".corrupt.json")
            try:
                self.path.replace(backup)
            except OSError:
                pass
            LOG.warning("Topic memory was unreadable and was backed up to %s: %s", backup, exc)
            return {"version": 1, "updated_at": None, "topics": []}

    @property
    def known_topics(self) -> list[str]:
        return [str(item.get("topic", "")) for item in self.data["topics"] if item.get("topic")]

    def is_duplicate(self, topic: str, threshold: float = 0.67) -> bool:
        return any(similarity(topic, previous) >= threshold for previous in self.known_topics)

    def select_unique(self, candidates: list[dict[str, Any]], limit: int = 10) -> list[dict[str, Any]]:
        selected: list[dict[str, Any]] = []
        seen: list[str] = list(self.known_topics)
        for candidate in sorted(candidates, key=lambda item: float(item.get("score", 0)), reverse=True):
            title = str(candidate.get("topic", "")).strip()
            if len(title) < 8:
                continue
            if any(similarity(title, prior) >= 0.67 for prior in seen):
                continue
            selected.append(candidate)
            seen.append(title)
            if len(selected) >= limit:
                break
        return selected

    def record_many(self, records: list[dict[str, Any]]) -> int:
        added = 0
        with _LOCK:
            # Reload before writing so a previous finalize run is not overwritten.
            self.data = self._load()
            for record in records:
                topic = str(record.get("topic", "")).strip()
                if not topic or self.is_duplicate(topic, threshold=0.82):
                    continue
                if record.get("status") not in {"published", "published_and_scheduled", "partial", "rendered", "rendered_and_audited"}:
                    continue
                entry = {
                    "topic": topic,
                    "normalized": normalize_topic(topic),
                    "published_at": str(record.get("published_at") or datetime.now(timezone.utc).isoformat()),
                    "long_video_id": record.get("long_video_id"),
                    "long_video_url": record.get("long_video_url"),
                    "short_video_ids": list(record.get("short_video_ids") or []),
                    "job_index": record.get("job_index"),
                    "status": str(record.get("status") or "published"),
                    "sources": list(record.get("sources") or []),
                }
                self.data["topics"].append(entry)
                added += 1
            self.data["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._atomic_write()
        return added

    def _atomic_write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)


def default_memory_path(root: Path) -> Path:
    return root / "history" / "published_topics.json"
