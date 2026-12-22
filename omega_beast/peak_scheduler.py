from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class PublishSlot:
    kind: str
    parent_index: int
    short_index: int | None
    publish_at: str


def _next_peak_start(now: datetime, zone_name: str = "America/New_York") -> datetime:
    zone = ZoneInfo(zone_name)
    local_now = now.astimezone(zone)
    candidate = local_now.replace(hour=17, minute=0, second=0, microsecond=0)
    # Reserve an eight-hour production window (the matrix job timeout is six hours) before the first release slot.
    if candidate <= local_now + timedelta(hours=8):
        candidate += timedelta(days=1)
    return candidate


def build_publish_schedule(count: int = 10, shorts_per_long: int = 5,
                            now: datetime | None = None, zone_name: str = "America/New_York") -> list[PublishSlot]:
    """Schedule parent longs first, then their five child Shorts in an evening window.

    Uses IANA time zones, so US daylight-saving changes are handled automatically.
    YouTube publishAt values are emitted as UTC ISO-8601 timestamps.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    start = _next_peak_start(now, zone_name)
    zone = ZoneInfo(zone_name)
    # Ten long videos span the six-hour 17:00–23:00 audience window.
    parent_step = timedelta(minutes=32)
    short_offsets = [25, 33, 41, 49, 57]
    result: list[PublishSlot] = []
    for parent_index in range(count):
        parent_local = start + parent_step * parent_index
        result.append(PublishSlot(
            kind="long",
            parent_index=parent_index + 1,
            short_index=None,
            publish_at=parent_local.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        ))
        for short_index in range(shorts_per_long):
            offset_minutes = short_offsets[short_index] if short_index < len(short_offsets) else 25 + short_index * 8
            child_local = parent_local + timedelta(minutes=offset_minutes)
            result.append(PublishSlot(
                kind="short",
                parent_index=parent_index + 1,
                short_index=short_index + 1,
                publish_at=child_local.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            ))
    return result


def schedule_for_job(job_index: int, count: int = 10, shorts_per_long: int = 5,
                     now: datetime | None = None, zone_name: str = "America/New_York") -> tuple[str, list[str]]:
    if not 1 <= job_index <= count:
        raise ValueError(f"job_index must be between 1 and {count}")
    slots = build_publish_schedule(count, shorts_per_long, now, zone_name)
    parent = next(slot.publish_at for slot in slots if slot.parent_index == job_index and slot.kind == "long")
    shorts = [
        slot.publish_at for slot in slots
        if slot.parent_index == job_index and slot.kind == "short"
    ]
    return parent, shorts
