from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from omega_beast.utils import media_duration, run_command, sanitize_youtube_text


class CommandDiagnosticsTests(unittest.TestCase):
    def test_run_command_includes_complete_stdout_and_stderr(self):
        with patch("omega_beast.utils.subprocess.run", return_value=SimpleNamespace(
            returncode=1, stdout="complete stdout", stderr="complete ffmpeg diagnostic"
        )), self.assertRaises(RuntimeError) as raised:
            run_command(["ffmpeg", "-bad"])
        self.assertIn("complete stdout", str(raised.exception))
        self.assertIn("complete ffmpeg diagnostic", str(raised.exception))

    def test_run_command_timeout_includes_subprocess_output(self):
        timeout = subprocess.TimeoutExpired(["ffmpeg"], 3, output="partial stdout", stderr="filtergraph failed")
        with patch("omega_beast.utils.subprocess.run", side_effect=timeout), \
             self.assertRaises(RuntimeError) as raised:
            run_command(["ffmpeg", "-i", "input.mp4"], timeout=3)
        self.assertIn("filtergraph failed", str(raised.exception))
        self.assertIn("partial stdout", str(raised.exception))

    def test_media_duration_includes_full_ffprobe_stderr(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.mp4"
            path.write_bytes(b"not media")
            with patch("omega_beast.utils.subprocess.run", return_value=SimpleNamespace(
                returncode=1, stdout="", stderr="ffprobe: invalid data at byte 14"
            )), self.assertRaises(RuntimeError) as raised:
                media_duration(path)
        self.assertIn("invalid data at byte 14", str(raised.exception))

    def test_media_duration_missing_file_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.mp4"
            with self.assertRaises(FileNotFoundError):
                media_duration(path)

    def test_youtube_text_removes_control_characters_and_honors_limit(self):
        value = "Hello\x00World\x07\nNew line"
        cleaned = sanitize_youtube_text(value, 16)
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("\x07", cleaned)
        self.assertIn("\n", cleaned)
        self.assertLessEqual(len(cleaned), 16)


if __name__ == "__main__":
    unittest.main()
