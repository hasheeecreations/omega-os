from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from omega_beast.memory_bank import MemoryBank, similarity
from omega_beast.peak_scheduler import build_publish_schedule, schedule_for_job
from omega_beast.quota_rotator import load_profiles, profile_for_job, QuotaDeferred, raise_if_quota_exceeded
from omega_beast.omni_uploader import _safe_tags
from omega_beast.script_architect import split_micro_chapters, extract_short_moments
from omega_beast.thumbnail_engine import build_thumbnail, build_thumbnail_variants
from omega_beast.visual_engine import create_fallback_image
from omega_beast.media_forge import _render_chapter_worker, _write_long_ass
from omega_beast.utils import run_command, media_duration, sanitize_youtube_text


def _make_chapters(count=10):
    chapters = []
    for index in range(count):
        sentences = []
        for sentence_index in range(15):
            sentences.append(
                f"The hidden consequence in chapter {index + 1} matters because this overlooked decision "
                f"changes the evidence, the risk, and the outcome for everyone involved in this story."
            )
        narration = " ".join(sentences)
        chapters.append({
            "title": f"Investigation chapter {index + 1}",
            "narration": narration,
            "visual_query": "archival investigation documentary",
            "word_count": len(narration.split()),
        })
    return chapters


class TopicMemoryTests(unittest.TestCase):
    def test_similarity_detects_exact_and_near_duplicates(self):
        self.assertEqual(similarity("The hidden cost of debt", "The hidden cost of debt"), 1.0)
        self.assertGreater(similarity("The hidden cost of debt", "Hidden cost of debt"), 0.67)

    def test_history_rejects_old_and_semantic_duplicate_topics(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "published_topics.json"
            bank = MemoryBank(path)
            added = bank.record_many([{"topic": "The hidden cost of debt", "status": "published"}])
            self.assertEqual(added, 1)
            selected = bank.select_unique([
                {"topic": "The hidden cost of debt", "score": 100},
                {"topic": "Hidden cost of debt", "score": 90},
                {"topic": "How solar panels work", "score": 80},
            ], limit=10)
            self.assertEqual([item["topic"] for item in selected], ["How solar panels work"])
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["topics"]), 1)


class ScheduleTests(unittest.TestCase):
    def test_daily_factory_has_10_parent_and_50_child_slots(self):
        now = datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)
        slots = build_publish_schedule(now=now)
        self.assertEqual(len(slots), 60)
        self.assertEqual(sum(1 for slot in slots if slot.kind == "long"), 10)
        self.assertEqual(sum(1 for slot in slots if slot.kind == "short"), 50)
        self.assertEqual(slots[0].kind, "long")
        self.assertEqual(slots[1].kind, "short")
        self.assertEqual(slots[1].parent_index, 1)

    def test_schedule_uses_future_utc_publish_times(self):
        now = datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)
        parent, children = schedule_for_job(10, now=now)
        self.assertEqual(len(children), 5)
        self.assertTrue(parent.endswith("Z"))
        self.assertEqual(len(set(children)), 5)
        parent_dt = datetime.fromisoformat(parent.replace("Z", "+00:00"))
        child_deltas = [
            (datetime.fromisoformat(x.replace("Z", "+00:00")) - parent_dt).total_seconds() // 60
            for x in children
        ]
        self.assertEqual(child_deltas, [6, 12, 18, 24, 30])

    def test_naive_time_is_treated_as_utc(self):
        now = datetime(2026, 12, 22, 13, 0)
        slots = build_publish_schedule(now=now)
        self.assertEqual(len(slots), 60)


class DocumentaryTests(unittest.TestCase):
    def test_micro_chapter_split_produces_parallel_sized_units(self):
        chapters = _make_chapters()
        micro = split_micro_chapters(chapters, target_words=165)
        self.assertGreaterEqual(len(micro), 15)
        self.assertLessEqual(len(micro), 30)
        self.assertTrue(all(item.text and item.visual_query for item in micro))

    def test_five_shorts_are_extracted_from_long_script(self):
        moments = extract_short_moments(_make_chapters(), count=5)
        self.assertEqual(len(moments), 5)
        self.assertTrue(all(95 <= len(moment.text.split()) <= 140 for moment in moments))
        self.assertTrue(all("complete documentary is linked below" in moment.text for moment in moments))
        self.assertEqual(len({moment.title for moment in moments}), 5)


class QuotaProfileTests(unittest.TestCase):
    def test_single_profile_fallback(self):
        env = {
            "YT_CLIENT_ID": "client",
            "YT_CLIENT_SECRET": "secret",
            "YT_REFRESH_TOKEN": "refresh",
        }
        with patch.dict(os.environ, env, clear=False):
            os.environ.pop("YOUTUBE_TOKEN_POOL_JSON", None)
            profiles = load_profiles()
            self.assertEqual(len(profiles), 1)
            self.assertEqual(profile_for_job(10, profiles).name, "default")

    def test_multi_profile_requires_approved_distinct_channels(self):
        pool = [
            {"project_id": "p1", "client_id": "a", "client_secret": "b", "refresh_token": "c", "approved": True, "channel_id": "UC_A"},
            {"project_id": "p2", "client_id": "d", "client_secret": "e", "refresh_token": "f", "approved": True, "channel_id": "UC_B"},
        ]
        with patch.dict(os.environ, {"YOUTUBE_TOKEN_POOL_JSON": json.dumps(pool)}, clear=False):
            profiles = load_profiles()
        self.assertEqual(profile_for_job(2, profiles).channel_id, "UC_B")
        pool[1]["channel_id"] = "UC_A"
        with patch.dict(os.environ, {"YOUTUBE_TOKEN_POOL_JSON": json.dumps(pool)}, clear=False):
            with self.assertRaises(RuntimeError):
                load_profiles()


class QuotaSafetyTests(unittest.TestCase):
    def test_quota_exceeded_is_deferred_not_rotated(self):
        with self.assertRaises(QuotaDeferred):
            raise_if_quota_exceeded(RuntimeError("HttpError 403: quotaExceeded"))

    def test_already_wrapped_quota_deferral_is_not_swallowed(self):
        deferred = QuotaDeferred("YouTube API quota is exhausted")
        with self.assertRaises(QuotaDeferred):
            raise_if_quota_exceeded(deferred)

    def test_upload_tags_stay_within_api_character_budget(self):
        tags = _safe_tags([f"long-tag-{index}-" + ("x" * 55) for index in range(25)])
        self.assertLessEqual(sum(map(len, tags)) + max(0, len(tags) - 1), 500)
        self.assertLessEqual(len(tags), 25)

    def test_string_false_is_not_accepted_as_approval(self):
        pool = [{
            "project_id": "p1", "client_id": "a", "client_secret": "b",
            "refresh_token": "c", "approved": "false"
        }]
        with patch.dict(os.environ, {"YOUTUBE_TOKEN_POOL_JSON": json.dumps(pool)}, clear=False):
            with self.assertRaises(RuntimeError):
                load_profiles()

    def test_youtube_text_strips_null_and_control_characters_and_respects_limit(self):
        value = "Hello\x00World\x07\nNew line"
        cleaned = sanitize_youtube_text(value, 16)
        self.assertNotIn("\x00", cleaned)
        self.assertNotIn("\x07", cleaned)
        self.assertIn("\n", cleaned)
        self.assertLessEqual(len(cleaned), 16)


class FFmpegSmokeTests(unittest.TestCase):
    def test_micro_chapter_ffmpeg_filtergraph_renders(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = create_fallback_image(root / "frame.jpg", "documentary visual", 320, 180, 10)
            captions = root / "chapter.ass"
            _write_long_ass(
                [{"start": 0.0, "end": 0.4, "text": "TEST", "segment_index": 0, "visual_query": "documentary"}],
                "Test chapter", captions, 320, 180, 0.8,
            )
            output = root / "chapter.mp4"
            result = _render_chapter_worker({
                "output": str(output),
                "work_dir": str(root),
                "ass_path": str(captions),
                "images": [str(image)],
                "font_dir": "/usr/share/fonts/truetype/dejavu",
                "duration": 0.8,
                "width": 320,
                "height": 180,
                "fps": 24,
                "preset": "ultrafast",
            })
            self.assertEqual(Path(result), output)
            self.assertGreater(output.stat().st_size, 2_000)
            self.assertGreaterEqual(media_duration(output), 0.75)

    def test_run_command_error_includes_complete_stdout_and_stderr(self):
        import subprocess
        from types import SimpleNamespace
        with patch("omega_beast.utils.subprocess.run", return_value=SimpleNamespace(
            returncode=1, stdout="complete stdout", stderr="complete ffmpeg diagnostic"
        )), self.assertRaises(RuntimeError) as raised:
            run_command(["ffmpeg", "-bad"])
        self.assertIn("complete stdout", str(raised.exception))
        self.assertIn("complete ffmpeg diagnostic", str(raised.exception))

    def test_run_command_timeout_includes_ffmpeg_stderr(self):
        import subprocess
        timeout = subprocess.TimeoutExpired(["ffmpeg"], 3, output="partial stdout", stderr="filtergraph failed")
        with patch("omega_beast.utils.subprocess.run", side_effect=timeout), \
             self.assertRaises(RuntimeError) as raised:
            run_command(["ffmpeg", "-i", "input.mp4"], timeout=3)
        self.assertIn("filtergraph failed", str(raised.exception))
        self.assertIn("partial stdout", str(raised.exception))

    def test_media_duration_reports_full_ffprobe_stderr(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "bad.mp4"
            media.write_bytes(b"not media")
            with patch("omega_beast.utils.subprocess.run", return_value=SimpleNamespace(
                returncode=1, stdout="", stderr="ffprobe: invalid data at byte 14"
            )), self.assertRaises(RuntimeError) as raised:
                media_duration(media)
        self.assertIn("invalid data at byte 14", str(raised.exception))



class VideoBrollSmokeTests(unittest.TestCase):
    def test_video_broll_and_key_point_overlay_render(self):
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "broll.mp4"
            run_command([
                "ffmpeg", "-y", "-f", "lavfi", "-i",
                "testsrc2=size=320x180:rate=24:duration=1.5",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source),
            ])
            captions = root / "chapter.ass"
            _write_long_ass(
                [{"start": 0.0, "end": 1.0, "text": "EVIDENCE", "segment_index": 0, "visual_query": "archival video"}],
                "Archival chapter", captions, 320, 180, 1.5, key_points=["THE KEY EVIDENCE"],
            )
            self.assertIn("THE KEY EVIDENCE", captions.read_text(encoding="utf-8"))
            output = root / "broll-render.mp4"
            rendered = _render_chapter_worker({
                "output": str(output),
                "work_dir": str(root),
                "ass_path": str(captions),
                "media_paths": [str(source)],
                "font_dir": "/usr/share/fonts/truetype/dejavu",
                "duration": 1.5,
                "timeline_offset": 6.0,
                "full_duration": 1200.0,
                "width": 320,
                "height": 180,
                "fps": 24,
                "preset": "ultrafast",
            })
            self.assertEqual(Path(rendered), output)
            self.assertGreater(output.stat().st_size, 2_000)
            self.assertGreaterEqual(media_duration(output), 1.4)


class ThumbnailTests(unittest.TestCase):
    def test_three_ctr_visual_variants_are_generated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = create_fallback_image(root / "source.jpg", "documentary investigation", 1280, 720, 7)
            variants = build_thumbnail_variants(
                source, "The Hidden Cost of Debt", "debt", root / "variants", count=3
            )
            self.assertEqual(len(variants), 3)
            self.assertTrue(all(path.exists() for path in variants))
            self.assertEqual(len({path.read_bytes() for path in variants}), 3)

    def test_thumbnail_is_mobile_readable_1280_by_720(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = create_fallback_image(root / "source.jpg", "documentary investigation", 1280, 720, 7)
            output = build_thumbnail(source, "The Hidden Cost of Debt", "debt", root / "thumbnail.jpg")
            from PIL import Image
            with Image.open(output) as image:
                self.assertEqual(image.size, (1280, 720))
                self.assertEqual(image.format, "JPEG")


if __name__ == "__main__":
    unittest.main()
