from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omega_beast.config import Settings
from omega_beast.script_engine import create_script
from omega_beast.visual_engine import _allowed_license, plan_scenes
from omega_beast.voice_engine import WordTiming
from omega_beast.caption_engine import write_ass


class ConfigTests(unittest.TestCase):
    def test_short_and_long_canvas(self):
        self.assertEqual((Settings.from_env("short").width, Settings.from_env("short").height), (1080, 1920))
        self.assertEqual((Settings.from_env("long").width, Settings.from_env("long").height), (1920, 1080))


class ScriptTests(unittest.TestCase):
    @patch("omega_beast.script_engine.generate_json", return_value=(None, "local-template"))
    def test_local_fallback_script_is_nonempty(self, _mock):
        script = create_script("A useful topic", "education", "short")
        self.assertGreaterEqual(len(script.segments), 3)
        self.assertTrue(script.title)
        self.assertGreater(len(script.spoken_text.split()), 40)
        self.assertEqual(script.llm_provider, "local-template")


class MediaLicenseTests(unittest.TestCase):
    def test_permissive_licenses_allowed(self):
        self.assertTrue(_allowed_license("CC0"))
        self.assertTrue(_allowed_license("CC BY 4.0"))
        self.assertTrue(_allowed_license("CC BY-SA 4.0"))
        self.assertTrue(_allowed_license("https://creativecommons.org/licenses/by/4.0/"))

    def test_restricted_licenses_rejected(self):
        self.assertFalse(_allowed_license("CC BY-NC 4.0"))
        self.assertFalse(_allowed_license("CC BY-ND 4.0"))


class TimelineTests(unittest.TestCase):
    def test_scenes_cover_voice_timeline(self):
        words = [
            WordTiming(0.0, 0.35, "FIRST", 0, "first visual"),
            WordTiming(0.35, 0.72, "SECOND", 0, "first visual"),
            WordTiming(3.8, 4.1, "THIRD", 1, "second visual"),
        ]
        scenes = plan_scenes(words, 4.5, max_seconds=3.0)
        self.assertTrue(scenes)
        self.assertEqual(scenes[0].start, 0.0)
        self.assertGreaterEqual(scenes[-1].end, 4.5)
        self.assertTrue(all(scene.duration > 0 for scene in scenes))

    def test_ass_caption_file_has_word_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "captions.ass"
            write_ass(
                [WordTiming(0.0, 0.42, "system", 0, "abstract")],
                path, 1080, 1920,
            )
            content = path.read_text(encoding="utf-8")
            self.assertIn("[Events]", content)
            self.assertIn("Dialogue:", content)
            self.assertIn("SYSTEM", content)


if __name__ == "__main__":
    unittest.main()
