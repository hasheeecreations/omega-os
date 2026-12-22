from __future__ import annotations

import unittest
from unittest.mock import patch

from omega_beast.script_architect import (
    CHAPTER_MAX_WORDS,
    CHAPTER_MIN_WORDS,
    _generate_chapter_with_length,
    _word_count,
)


def _payload(words: int):
    narration = " ".join(f"word{index}" for index in range(words))
    return {
        "narration": narration,
        "visual_query": "documentary visual",
        "key_points": [],
        "continuity_summary": "Continue the investigation.",
    }


class ChapterLengthTests(unittest.TestCase):
    def test_out_of_range_chapter_retries_using_secondary_provider(self):
        with patch(
            "omega_beast.script_architect._json_call",
            side_effect=[(_payload(438), "groq"), (_payload(350), "gemini")],
        ) as call:
            data, provider, narration = _generate_chapter_with_length("chapter prompt", 5)
        self.assertEqual(provider, "gemini")
        self.assertEqual(_word_count(narration), 350)
        self.assertGreaterEqual(_word_count(narration), CHAPTER_MIN_WORDS)
        self.assertLessEqual(_word_count(narration), CHAPTER_MAX_WORDS)
        self.assertEqual(call.call_count, 2)
        self.assertFalse(call.call_args_list[0].kwargs["prefer_secondary"])
        self.assertTrue(call.call_args_list[1].kwargs["prefer_secondary"])

    def test_persistently_out_of_range_chapter_fails_with_clear_error(self):
        with patch(
            "omega_beast.script_architect._json_call",
            side_effect=[(_payload(438), "groq"), (_payload(323), "gemini"), (_payload(410), "groq")],
        ), self.assertRaises(RuntimeError) as raised:
            _generate_chapter_with_length("chapter prompt", 8)
        self.assertIn("340-370", str(raised.exception))
        self.assertIn("8", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
