from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .utils import run_command

LOG = logging.getLogger("omega_beast.audio")
MOOD_TONES = {
    "ambient": (55.0, 82.41, 0.012),
    "cyberpunk": (72.0, 110.0, 0.008),
    "corporate": (110.0, 164.81, 0.004),
    "dark": (48.0, 73.42, 0.018),
    "cinematic_dark": (52.0, 65.41, 0.015),
    "cosmic": (65.41, 98.0, 0.010),
}


class AudioEngine:
    """Produce original music beds and SFX, then duck them under speech."""

    @staticmethod
    def create_music_bed(output: Path, duration: float, mood: str = "ambient",
                         profile: dict[str, Any] | None = None) -> Path:
        profile = profile or {}
        base, harmonic, noise = MOOD_TONES.get(mood, MOOD_TONES["ambient"])
        base = float(profile.get("base_hz", base))
        harmonic = float(profile.get("harmonic_hz", harmonic))
        noise = float(profile.get("noise_level", noise))
        output.parent.mkdir(parents=True, exist_ok=True)
        filt = (
            "[0:a]volume=0.105,lowpass=f=170[a0];[1:a]volume=0.045,lowpass=f=260[a1];"
            f"[2:a]lowpass=f=420,volume={noise:.5f}[a2];"
            "[a0][a1][a2]amix=inputs=3:duration=longest:normalize=0,"
            "aecho=0.8:0.7:60|120:0.18,alimiter=limit=0.7,"
            f"afade=t=in:d=1.8,afade=t=out:st={max(0.0, duration-2):.3f}:d=2[out]"
        )
        run_command([
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"sine=frequency={base}:sample_rate=48000:duration={duration:.3f}",
            "-f", "lavfi", "-i", f"sine=frequency={harmonic}:sample_rate=48000:duration={duration:.3f}",
            "-f", "lavfi", "-i", f"anoisesrc=color=pink:sample_rate=48000:duration={duration:.3f}",
            "-filter_complex", filt, "-map", "[out]", "-t", f"{duration:.3f}",
            "-ar", "48000", "-ac", "2", str(output),
        ])
        return output

    @classmethod
    def build(cls, root: Path, work_dir: Path, duration: float,
              mood: str = "ambient", profile: dict[str, Any] | None = None) -> Path:
        music_dir = root / "assets" / "music"
        if music_dir.exists():
            for candidate in sorted(music_dir.glob("*")):
                if candidate.suffix.lower() not in {".wav", ".mp3", ".m4a", ".ogg"}:
                    continue
                licence = candidate.with_suffix(candidate.suffix + ".license.txt")
                if licence.exists() and "CC0" in licence.read_text(encoding="utf-8", errors="ignore").upper():
                    return candidate
        LOG.info("Generating original %s music bed; no local CC0 manifest was found", mood)
        return cls.create_music_bed(work_dir / f"music_{mood}.wav", duration, mood, profile)

    @staticmethod
    def mix(video: Path, voice: Path, music: Path, duration: float, output: Path) -> Path:
        sfx = "0.025*sin(2*PI*(740-210*mod(t,0.22))*t)*exp(-18*mod(t,3.0))"
        filt = (
            "[1:a]highpass=f=70,acompressor=threshold=-18dB:ratio=2.5:attack=8:release=120[voice];"
            "[2:a]volume=0.12[music];[music][voice]sidechaincompress=threshold=0.025:ratio=9:attack=18:release=300[ducked];"
            "[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[base];"
            f"aevalsrc='{sfx}':s=48000:d={duration:.3f},volume=0.4[sfx];"
            "[base][sfx]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.2:LRA=10[a]"
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        run_command([
            "ffmpeg", "-y", "-i", str(video), "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
            "-filter_complex", filt, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "192k", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(output),
        ], timeout=max(900, int(duration * 10)))
        return output
