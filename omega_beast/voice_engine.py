from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from .utils import media_duration, run_command

LOG = logging.getLogger("omega_beast.voice")
TICKS_PER_SECOND = 10_000_000


@dataclass
class WordTiming:
    start: float
    end: float
    text: str
    segment_index: int
    visual_query: str


@dataclass
class AudioResult:
    audio_path: Path
    duration: float
    words: list[WordTiming]
    exact_word_boundaries: bool


async def _synthesize_one(text: str, voice: str, rate: str, mp3_path: Path) -> list[dict]:
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts is required. Install requirements.txt first.") from exc

    last_error: Exception | None = None
    for attempt in range(3):
        boundaries: list[dict] = []
        mp3_path.unlink(missing_ok=True)
        try:
            communicator = edge_tts.Communicate(text=text, voice=voice, rate=rate, boundary="WordBoundary")
            with mp3_path.open("wb") as output:
                async for message in communicator.stream():
                    kind = message.get("type")
                    if kind == "audio":
                        output.write(message.get("data", b""))
                    elif kind == "WordBoundary":
                        boundaries.append(message)
            if not mp3_path.exists() or mp3_path.stat().st_size < 1000:
                raise RuntimeError("Edge TTS returned no audio data")
            return boundaries
        except Exception as exc:
            last_error = exc
            mp3_path.unlink(missing_ok=True)
            if attempt == 2:
                break
            LOG.warning("Edge TTS transient error (%s); retry %d/2", type(exc).__name__, attempt + 1)
            await asyncio.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"Edge TTS failed after three attempts for segment: {text[:70]}") from last_error


def _approximate_boundaries(text: str, duration: float) -> list[tuple[float, float, str]]:
    words = re.findall(r"\S+", text)
    weights = [max(1.0, sum(ch.isalnum() for ch in word) ** 0.75) for word in words]
    total = sum(weights) or 1.0
    cursor = 0.0
    result = []
    for word, weight in zip(words, weights):
        span = duration * weight / total
        result.append((cursor, cursor + span, word))
        cursor += span
    return result


def synthesize(segments, work_dir: Path, voice: str, rate: str) -> AudioResult:
    """Synthesize each scene with Edge neural TTS and collect actual WordBoundary metadata."""
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_paths: list[Path] = []
    all_words: list[WordTiming] = []
    offset = 0.0
    have_metadata = True

    async def render_segments() -> None:
        nonlocal offset, have_metadata
        for index, segment in enumerate(segments):
            mp3_path = work_dir / f"voice_{index:04d}.mp3"
            wav_path = work_dir / f"voice_{index:04d}.wav"
            boundary_events = await _synthesize_one(segment.text, voice, rate, mp3_path)
            run_command([
                "ffmpeg", "-y", "-i", str(mp3_path),
                "-af", "highpass=f=75,acompressor=threshold=-18dB:ratio=2.5:attack=8:release=100",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(wav_path),
            ])
            duration = media_duration(wav_path)
            wav_paths.append(wav_path)
            if boundary_events:
                for event in boundary_events:
                    try:
                        word = str(event.get("text", "")).strip()
                        start = float(event["offset"]) / TICKS_PER_SECOND
                        span = float(event["duration"]) / TICKS_PER_SECOND
                    except (KeyError, TypeError, ValueError):
                        continue
                    if word and span > 0:
                        all_words.append(WordTiming(
                            start=offset + max(0.0, start),
                            end=offset + max(0.0, start) + span,
                            text=word,
                            segment_index=index,
                            visual_query=segment.visual_query,
                        ))
            else:
                have_metadata = False
                for start, end, word in _approximate_boundaries(segment.text, duration):
                    all_words.append(WordTiming(
                        start=offset + start,
                        end=offset + end,
                        text=word,
                        segment_index=index,
                        visual_query=segment.visual_query,
                    ))
            offset += duration

    try:
        asyncio.run(render_segments())
    except RuntimeError as exc:
        if "asyncio.run() cannot be called" not in str(exc):
            raise
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(render_segments())
        finally:
            loop.close()

    if not wav_paths:
        raise RuntimeError("No voice segments were generated")
    concat_file = work_dir / "voice_concat.txt"
    concat_file.write_text("\n".join(f"file '{path.as_posix()}'" for path in wav_paths), encoding="utf-8")
    master = work_dir / "master_voice.wav"
    run_command([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file),
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(master),
    ])
    total = media_duration(master)
    all_words.sort(key=lambda item: item.start)
    if not all_words:
        raise RuntimeError("Voice generation produced no usable word timestamps")
    manifest = {
        "voice": voice,
        "rate": rate,
        "duration": total,
        "timestamps": "edge-tts WordBoundary" if have_metadata else "estimated fallback; WordBoundary unavailable",
        "words": [asdict(item) for item in all_words],
    }
    (work_dir / "word_timestamps.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    if not have_metadata:
        LOG.warning("Some Edge TTS WordBoundary events were missing; affected segment timestamps are estimated.")
    else:
        LOG.info("Captured %d Edge TTS word boundaries", len(all_words))
    return AudioResult(master, total, all_words, have_metadata)
