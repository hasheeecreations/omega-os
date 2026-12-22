from __future__ import annotations

from pathlib import Path

from .media_forge import MediaForge
from .voice_engine import AudioResult


class VideoEditor(MediaForge):
    """Public v3 video-editor facade over the ProcessPool micro-chapter renderer."""

    def render_documentary(self, micro_chapters, audio: AudioResult, segment_durations: list[float],
                           output: Path) -> tuple[Path, list[dict]]:
        video_only, attributions = self.render_chunks(
            micro_chapters=micro_chapters,
            words=audio.words,
            segment_durations=segment_durations,
            total_duration=audio.duration,
        )
        final = self.mux_master_audio(
            video=video_only,
            voice=audio.audio_path,
            duration=audio.duration,
            output=output,
        )
        return final, attributions

    def render_short(self, title: str, visual_query: str, audio: AudioResult,
                     output: Path) -> tuple[Path, list[dict]]:
        silent_video = self.work_dir / f"{output.stem}-silent.mp4"
        _, credits = self.render_short_visual(
            title=title,
            visual_query=visual_query,
            duration=audio.duration,
            words=audio.words,
            output=silent_video,
        )
        final = self.mux_master_audio(
            video=silent_video,
            voice=audio.audio_path,
            duration=audio.duration,
            output=output,
        )
        return final, credits
