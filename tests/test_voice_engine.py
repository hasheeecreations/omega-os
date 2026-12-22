from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from omega_beast.voice_engine import (
    EDGE_MAX_RETRIES,
    _synthesize_one,
    split_text_chunks,
)


class TextChunkingTests(unittest.TestCase):
    def test_chunks_never_exceed_380_characters_and_split_at_sentences(self):
        text = "First sentence. Second sentence! " + ("A longer clause with detail, " * 40)
        chunks = split_text_chunks(text)
        self.assertTrue(chunks)
        self.assertTrue(all(len(chunk) <= 380 for chunk in chunks))
        self.assertIn("First sentence.", chunks[0])

    def test_oversized_single_sentence_splits_on_words(self):
        text = " ".join(f"word{index}" for index in range(150))
        chunks = split_text_chunks(text)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(chunk) <= 380 for chunk in chunks))
        self.assertEqual(" ".join(chunks), text)

    def test_oversized_single_token_is_hard_split(self):
        chunks = split_text_chunks("x" * 900)
        self.assertEqual([300, 300, 300], [len(chunk) for chunk in split_text_chunks("x" * 900, 300)])


class EdgeTTSResilienceTests(unittest.TestCase):
    def test_edge_retries_then_succeeds_and_returns_word_boundaries(self):
        state = {"calls": 0}

        class FlakyCommunicate:
            def __init__(self, **kwargs):
                pass

            async def stream(self):
                state["calls"] += 1
                if state["calls"] <= 2:
                    raise RuntimeError("ConnectionClosedBeforeAudio")
                yield {"type": "audio", "data": b"a" * 1500}
                yield {"type": "WordBoundary", "offset": 0, "duration": 1_000_000, "text": "Ready"}

        fake_edge = SimpleNamespace(Communicate=FlakyCommunicate)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict("sys.modules", {"edge_tts": fake_edge}), \
             patch("omega_beast.voice_engine.media_duration", return_value=1.0), \
             patch("omega_beast.voice_engine.asyncio.sleep", new=AsyncMock()):
            output = Path(tmp) / "chunk.mp3"
            boundaries = asyncio.run(_synthesize_one("Ready now.", "en-US-AndrewNeural", "+8%", output))
            output_exists = output.exists()
        self.assertEqual(state["calls"], 3)
        self.assertTrue(output_exists)
        self.assertEqual(boundaries[0]["text"], "Ready")

    def test_five_retries_then_gtts_fallback_recovers_connection_closed_error(self):
        state = {"calls": 0}

        class AlwaysClosed:
            def __init__(self, **kwargs):
                pass

            async def stream(self):
                state["calls"] += 1
                raise RuntimeError("ConnectionClosedBeforeAudio")
                yield {"type": "audio", "data": b""}

        def fake_gtts(text, voice, path):
            Path(path).write_bytes(b"gtts-audio" * 100)

        fake_edge = SimpleNamespace(Communicate=AlwaysClosed)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict("sys.modules", {"edge_tts": fake_edge}), \
             patch("omega_beast.voice_engine.media_duration", return_value=1.0), \
             patch("omega_beast.voice_engine._write_gtts_mp3", side_effect=fake_gtts) as gtts, \
             patch("omega_beast.voice_engine._write_pyttsx3_mp3") as local_tts, \
             patch("omega_beast.voice_engine.asyncio.sleep", new=AsyncMock()):
            output = Path(tmp) / "fallback.mp3"
            boundaries = asyncio.run(_synthesize_one("This chunk must not be lost.", "en-US-AndrewNeural", "+8%", output))
            output_exists = output.exists()
        self.assertEqual(state["calls"], EDGE_MAX_RETRIES + 1)
        gtts.assert_called_once()
        local_tts.assert_not_called()
        self.assertEqual(boundaries, [])
        self.assertTrue(output_exists)

    def test_pyttsx3_is_last_resort_when_gtts_fails(self):
        class AlwaysClosed:
            def __init__(self, **kwargs):
                pass

            async def stream(self):
                raise RuntimeError("ConnectionClosedBeforeAudio")
                yield {"type": "audio", "data": b""}

        def fake_local(text, voice, rate, path):
            Path(path).write_bytes(b"local-audio" * 100)

        fake_edge = SimpleNamespace(Communicate=AlwaysClosed)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.dict("sys.modules", {"edge_tts": fake_edge}), \
             patch("omega_beast.voice_engine.media_duration", return_value=1.0), \
             patch("omega_beast.voice_engine._write_gtts_mp3", side_effect=OSError("offline")), \
             patch("omega_beast.voice_engine._write_pyttsx3_mp3", side_effect=fake_local) as local_tts, \
             patch("omega_beast.voice_engine.asyncio.sleep", new=AsyncMock()):
            output = Path(tmp) / "local.mp3"
            boundaries = asyncio.run(_synthesize_one("Local backup narration.", "en-US-AndrewNeural", "+8%", output))
            output_exists = output.exists()
        local_tts.assert_called_once()
        self.assertEqual(boundaries, [])
        self.assertTrue(output_exists)


if __name__ == "__main__":
    unittest.main()
