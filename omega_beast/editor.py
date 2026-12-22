from __future__ import annotations

import logging
import random
from pathlib import Path

from .caption_engine import write_ass
from .utils import media_duration, run_command

LOG = logging.getLogger("omega_beast.editor")


class AudioMaster:
    @staticmethod
    def _local_music(root: Path) -> Path | None:
        directory = root / "assets" / "music"
        candidates = []
        if directory.exists():
            for suffix in ("*.mp3", "*.wav", "*.m4a", "*.ogg"):
                candidates.extend(directory.glob(suffix))
        return random.choice(candidates) if candidates else None

    @staticmethod
    def create_free_bed(output: Path, duration: float) -> Path:
        command = [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=55:sample_rate=48000:duration={duration:.3f}",
            "-f", "lavfi", "-i", f"sine=frequency=82.41:sample_rate=48000:duration={duration:.3f}",
            "-f", "lavfi", "-i", f"anoisesrc=color=pink:sample_rate=48000:duration={duration:.3f}",
            "-filter_complex",
            "[0:a]volume=0.10,lowpass=f=140[a0];[1:a]volume=0.045,lowpass=f=210[a1];"
            "[2:a]lowpass=f=300,volume=0.012[a2];[a0][a1][a2]amix=inputs=3:duration=longest:normalize=0,"
            f"afade=t=in:d=1.5,afade=t=out:st={max(0.0, duration-1.5):.3f}:d=1.5,volume=0.65[out]",
            "-map", "[out]", "-t", f"{duration:.3f}", "-ar", "48000", "-ac", "2", str(output),
        ]
        run_command(command)
        return output

    @classmethod
    def build(cls, root: Path, work_dir: Path, duration: float) -> Path:
        local = cls._local_music(root)
        if local:
            LOG.info("Using local royalty-free music: %s", local.name)
            return local
        LOG.info("No local music supplied; generating an original ambient music bed with FFmpeg.")
        return cls.create_free_bed(work_dir / "generated_music.wav", duration)


class FFmpegEditor:
    def __init__(self, width: int, height: int, fps: int):
        self.width, self.height, self.fps = width, height, fps

    def concatenate_scenes(self, clips: list[Path], output: Path, work_dir: Path) -> Path:
        if not clips:
            raise RuntimeError("No video scene clips were rendered")
        listing = work_dir / "scene_concat.txt"
        listing.write_text("\n".join(f"file '{clip.as_posix()}'" for clip in clips), encoding="utf-8")
        run_command([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-r", str(self.fps), "-pix_fmt", "yuv420p", str(output),
        ])
        return output

    def mux(self, video: Path, voice: Path, music: Path, captions: Path, output: Path,
            duration: float, scene_count: int, work_dir: Path) -> Path:
        flash_points = []
        if scene_count > 1:
            for index in range(1, scene_count):
                timestamp = duration * index / scene_count
                flash_points.append(f"between(t,{max(0.0, timestamp):.3f},{timestamp + 0.07:.3f})")
        flash_expr = "+".join(flash_points) if flash_points else "0"
        font_dir = self._font_dir(work_dir)
        video_filter = (
            f"drawbox=x=0:y=ih-14:w='iw*min(t/{max(duration, 0.1):.3f},1)':h=14:color=0xFFD21F@0.95:t=fill,"
            f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.14:t=fill:enable='{flash_expr}',"
            f"ass={captions.name}:fontsdir='{font_dir}'"
        )
        sfx_expr = f"0.025*sin(2*PI*(740-210*mod(t,0.22))*t)*exp(-18*mod(t,3.6))"
        filter_complex = (
            f"[0:v]{video_filter}[v];"
            "[2:a]volume=0.12[music];"
            "[music][1:a]sidechaincompress=threshold=0.025:ratio=9:attack=18:release=280[ducked];"
            "[1:a][ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[base];"
            f"aevalsrc='{sfx_expr}':s=48000:d={duration:.3f},volume=0.55[sfx];"
            "[base][sfx]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.2:LRA=10[a]"
        )
        command = [
            "ffmpeg", "-y", "-i", str(video), "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
            "-filter_complex", filter_complex,
            "-map", "[v]", "-map", "[a]", "-t", f"{duration:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output),
        ]
        run_command(command, cwd=work_dir, timeout=max(900, int(duration * 25)))
        if output.stat().st_size < 100_000:
            raise RuntimeError("Rendered video is unexpectedly small; refusing to publish")
        actual = media_duration(output)
        if actual < duration * 0.96:
            raise RuntimeError(f"Final render duration mismatch: expected {duration:.2f}s, got {actual:.2f}s")
        return output

    @staticmethod
    def _font_dir(work_dir: Path) -> str:
        candidates = [work_dir.parent / "assets" / "fonts", Path("/usr/share/fonts/truetype/dejavu")]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate.resolve()).replace("'", "")
        return "."

    def render(self, scenes: list[tuple[Path, dict | None]], words, voice: Path, duration: float,
               work_dir: Path, output: Path, root: Path) -> tuple[Path, list[dict]]:
        clips = [entry[0] for entry in scenes]
        attributions = [entry[1] for entry in scenes if entry[1]]
        video_only = work_dir / "video_only.mp4"
        self.concatenate_scenes(clips, video_only, work_dir)
        captions = write_ass(words, work_dir / "captions.ass", self.width, self.height)
        music = AudioMaster.build(root, work_dir, duration)
        self.mux(video_only, voice, music, captions, output, duration, len(clips), work_dir)
        return output, attributions
