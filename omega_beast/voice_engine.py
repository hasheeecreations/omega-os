from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .utils import media_duration, run_command

LOG = logging.getLogger("omega_beast.voice")
TICKS_PER_SECOND = 10_000_000

# Edge's WebSocket is much more reliable with sentence-sized requests.
EDGE_CHUNK_MAX_CHARS = 380
EDGE_MAX_RETRIES = 5  # retries after the initial attempt
EDGE_RETRY_BASE_DELAY = 0.5
EDGE_POLITE_DELAY = 0.4
GTTS_MAX_ATTEMPTS = 3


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


def split_text_chunks(text: str, max_chars: int = EDGE_CHUNK_MAX_CHARS) -> list[str]:
    """Split narration at punctuation/word boundaries; no request exceeds max_chars."""
    if not 1 <= max_chars <= 400:
        raise ValueError("max_chars must be between 1 and 400")
    normalized = re.sub(r"\s+", " ", str(text or "")).strip()
    if not normalized:
        return []

    sentences = re.split(r"(?<=[.!?;:])\s+", normalized)
    chunks: list[str] = []
    buffer = ""

    def flush() -> None:
        nonlocal buffer
        if buffer:
            chunks.append(buffer)
            buffer = ""

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= max_chars:
            candidate = f"{buffer} {sentence}".strip() if buffer else sentence
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                flush()
                buffer = sentence
            continue

        flush()
        # An unusually long sentence is split at whitespace. A single oversized
        # token (for example, a URL) is hard-split so the API limit is absolute.
        for word in sentence.split():
            if len(word) > max_chars:
                flush()
                for start in range(0, len(word), max_chars):
                    piece = word[start:start + max_chars]
                    if len(piece) == max_chars:
                        chunks.append(piece)
                    else:
                        buffer = piece
                continue
            candidate = f"{buffer} {word}".strip() if buffer else word
            if len(candidate) > max_chars:
                flush()
                buffer = word
            else:
                buffer = candidate
        flush()

    flush()
    return chunks


def _write_gtts_mp3(text: str, voice: str, output_path: Path) -> None:
    """Keyless Google Translate TTS fallback. Requires outbound internet access."""
    from gtts import gTTS

    language = str(voice or "en").split("-", 1)[0].lower()
    if not re.fullmatch(r"[a-z]{2,3}", language):
        language = "en"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)
    gTTS(text=text, lang=language, slow=False).save(str(output_path))
    if not output_path.exists() or output_path.stat().st_size < 128:
        raise RuntimeError("gTTS returned no usable audio data")


def _write_pyttsx3_mp3(text: str, voice: str, rate: str, output_path: Path) -> None:
    """Local eSpeak/pyttsx3 last resort if both network TTS providers are unavailable."""
    import pyttsx3

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="omega_pyttsx3_", dir=str(output_path.parent)) as tmp:
        wav_path = Path(tmp) / "fallback.wav"
        engine = pyttsx3.init()
        try:
            match = re.fullmatch(r"\s*([+-]?\d+)%\s*", str(rate or ""))
            if match:
                current_rate = int(engine.getProperty("rate") or 175)
                percentage = int(match.group(1))
                engine.setProperty("rate", max(90, min(300, int(current_rate * (100 + percentage) / 100))))
            engine.save_to_file(text, str(wav_path))
            engine.runAndWait()
        finally:
            try:
                engine.stop()
            except Exception:
                pass

        if not wav_path.exists() or wav_path.stat().st_size < 128:
            raise RuntimeError("pyttsx3/eSpeak returned no usable audio data")
        run_command([
            "ffmpeg", "-y", "-i", str(wav_path), "-vn",
            "-c:a", "libmp3lame", "-q:a", "4", str(output_path),
        ])
    if not output_path.exists() or output_path.stat().st_size < 128:
        raise RuntimeError("FFmpeg could not encode the pyttsx3 fallback audio")


async def _synthesize_fallback(text: str, voice: str, rate: str, output_path: Path) -> str:
    """Try online gTTS first, then local pyttsx3/eSpeak; never silently drop text."""
    last_gtts_error: Exception | None = None
    for attempt in range(GTTS_MAX_ATTEMPTS):
        try:
            await asyncio.to_thread(_write_gtts_mp3, text, voice, output_path)
            LOG.warning("Recovered failed Edge TTS chunk with gTTS")
            return "gTTS"
        except Exception as exc:
            last_gtts_error = exc
            output_path.unlink(missing_ok=True)
            if attempt + 1 < GTTS_MAX_ATTEMPTS:
                delay = min(0.5 * (2 ** attempt), 2.0)
                LOG.warning(
                    "gTTS fallback failed (%s); retry %d/%d in %.1fs",
                    type(exc).__name__, attempt + 1, GTTS_MAX_ATTEMPTS - 1, delay,
                )
                await asyncio.sleep(delay)
            else:
                LOG.exception("gTTS fallback exhausted its retry budget")

    try:
        await asyncio.to_thread(_write_pyttsx3_mp3, text, voice, rate, output_path)
        LOG.warning("Recovered failed Edge/gTTS chunk with local pyttsx3/eSpeak")
        return "pyttsx3"
    except Exception as local_error:
        LOG.exception("Local pyttsx3/eSpeak fallback also failed")
        raise RuntimeError(
            "All TTS engines failed for a narration chunk. "
            f"gTTS error: {last_gtts_error!r}; local TTS error: {local_error!r}"
        ) from local_error


def _concat_mp3_chunks(chunk_paths: list[Path], output_path: Path) -> None:
    """Concatenate MP3 pieces with FFmpeg while normalizing sample rate/layout."""
    if not chunk_paths:
        raise RuntimeError("Cannot concatenate an empty audio chunk list")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.unlink(missing_ok=True)
    if len(chunk_paths) == 1:
        shutil.copyfile(chunk_paths[0], output_path)
        return

    command = ["ffmpeg", "-y"]
    for path in chunk_paths:
        command.extend(["-i", str(path)])
    filters: list[str] = []
    labels: list[str] = []
    for index in range(len(chunk_paths)):
        label = f"a{index}"
        filters.append(
            f"[{index}:a:0]aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo[{label}]"
        )
        labels.append(f"[{label}]")
    filters.append(
        f"{''.join(labels)}concat=n={len(chunk_paths)}:v=0:a=1[out]"
    )
    command.extend([
        "-filter_complex", ";".join(filters),
        "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "4",
        str(output_path),
    ])
    run_command(command)


async def _synthesize_one(text: str, voice: str, rate: str, mp3_path: Path) -> list[dict[str, Any]]:
    """Synthesize <=380-character requests, retry Edge five times, then fall back."""
    chunks = split_text_chunks(text)
    if not chunks:
        raise ValueError("Cannot synthesize an empty narration segment")
    mp3_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        import edge_tts
    except ImportError:
        edge_tts = None
        LOG.warning("edge-tts is unavailable; using fallback TTS for this segment")

    collected_boundaries: list[dict[str, Any]] = []
    exact_metadata_for_all_chunks = edge_tts is not None
    chunk_offset = 0.0

    with tempfile.TemporaryDirectory(
        prefix=f"{mp3_path.stem}_chunks_",
        dir=str(mp3_path.parent),
    ) as temp_dir:
        temp_root = Path(temp_dir)
        chunk_paths: list[Path] = []

        for chunk_index, chunk_text in enumerate(chunks):
            chunk_path = temp_root / f"chunk_{chunk_index:04d}.mp3"
            chunk_boundaries: list[dict[str, Any]] = []
            edge_succeeded = False
            last_edge_error: Exception | None = None

            if edge_tts is not None:
                for attempt in range(EDGE_MAX_RETRIES + 1):
                    chunk_boundaries = []
                    chunk_path.unlink(missing_ok=True)
                    try:
                        communicator = edge_tts.Communicate(
                            text=chunk_text,
                            voice=voice,
                            rate=rate,
                            boundary="WordBoundary",
                        )
                        with chunk_path.open("wb") as output:
                            async for message in communicator.stream():
                                if not isinstance(message, dict):
                                    continue
                                kind = message.get("type")
                                if kind == "audio":
                                    output.write(message.get("data", b""))
                                elif kind == "WordBoundary":
                                    chunk_boundaries.append(message)

                        if not chunk_path.exists() or chunk_path.stat().st_size < 128:
                            raise RuntimeError("Edge TTS returned no usable audio data")
                        edge_succeeded = True
                        break
                    except Exception as exc:
                        last_edge_error = exc
                        chunk_path.unlink(missing_ok=True)
                        if attempt < EDGE_MAX_RETRIES:
                            retry_number = attempt + 1
                            delay = min(EDGE_RETRY_BASE_DELAY * (2 ** attempt), 8.0)
                            LOG.warning(
                                "Edge TTS transient error (%s: %s); retry %d/%d in %.1fs",
                                type(exc).__name__, str(exc)[:180],
                                retry_number, EDGE_MAX_RETRIES, delay,
                            )
                            await asyncio.sleep(delay)
                        else:
                            LOG.warning(
                                "Edge TTS exhausted %d retries for chunk %d/%d",
                                EDGE_MAX_RETRIES, chunk_index + 1, len(chunks),
                                exc_info=True,
                            )

            if not edge_succeeded:
                provider = await _synthesize_fallback(
                    chunk_text, voice, rate, chunk_path
                )
                exact_metadata_for_all_chunks = False
                LOG.info(
                    "Narration chunk %d/%d synthesized with %s after Edge TTS failure%s",
                    chunk_index + 1, len(chunks), provider,
                    f" ({type(last_edge_error).__name__})" if last_edge_error else "",
                )
            elif not chunk_boundaries:
                # One missing boundary stream means estimate the whole scene uniformly.
                exact_metadata_for_all_chunks = False

            chunk_duration = media_duration(chunk_path)
            if edge_succeeded and chunk_boundaries:
                tick_offset = int(round(chunk_offset * TICKS_PER_SECOND))
                for event in chunk_boundaries:
                    try:
                        adjusted = dict(event)
                        adjusted["offset"] = int(event["offset"]) + tick_offset
                        adjusted["duration"] = int(event["duration"])
                        adjusted["text"] = str(event.get("text", ""))
                    except (KeyError, TypeError, ValueError):
                        exact_metadata_for_all_chunks = False
                        continue
                    collected_boundaries.append(adjusted)

            chunk_paths.append(chunk_path)
            chunk_offset += chunk_duration
            if chunk_index + 1 < len(chunks):
                # Keep a small gap between WebSocket requests to avoid throttling.
                await asyncio.sleep(EDGE_POLITE_DELAY)

        _concat_mp3_chunks(chunk_paths, mp3_path)

    if exact_metadata_for_all_chunks and collected_boundaries:
        return collected_boundaries
    return []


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
    """Synthesize scene audio and preserve exact Edge boundaries where available."""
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
    concat_file.write_text(
        "\n".join(f"file '{path.as_posix()}'" for path in wav_paths),
        encoding="utf-8",
    )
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
    (work_dir / "word_timestamps.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if not have_metadata:
        LOG.warning(
            "Some TTS chunks used estimated word timestamps; exact Edge WordBoundary metadata was unavailable."
        )
    else:
        LOG.info("Captured %d Edge TTS word boundaries", len(all_words))
    return AudioResult(master, total, all_words, have_metadata)
