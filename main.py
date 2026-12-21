import os, sys, json, time, shutil, asyncio, logging, argparse, subprocess, urllib.parse
from pathlib import Path
from dataclasses import dataclass, field
import requests
import edge_tts
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build as yt_build
from googleapiclient.http import MediaFileUpload

APP_NAME = "OMEGA BEAST v6.0"
ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
ASSETS = WORK / "assets"
OUTPUT = ROOT / "out.mp4"
LOG = logging.getLogger(APP_NAME)

def setup_logging():
    logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s: %(message)s")

def build_url(host_parts, path=""):
    return "https://" + ".".join(host_parts) + path

def fmt_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def get_duration(path: Path) -> float:
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ]
    return float(subprocess.check_output(cmd).decode().strip())

@dataclass
class Beat:
    line: str
    broll_query: str = "dark finance chart"
    ai_image_prompt: str = "cinematic dark luxury trading terminal 8k"
    duration: float = 4.0
    start_time: float = 0.0
    words: list = field(default_factory=list)
    visual_path: Path = None
    is_image: bool = False

class ScriptArchitect:
    @staticmethod
    def generate(topic: str) -> tuple[str, list[Beat]]:
        gem_key = os.getenv("GEMINI_API_KEY", "").strip()
        fallback_title = f"{topic} #shorts"
        fallback_beats = [
            Beat("Ninety percent of traders blow their account in thirty days.", "stock market crash red", "dramatic red trading crash chart dark luxury"),
            Beat("They risk half their bankroll on one emotional trade.", "trading screen dark", "stressed trader silhouette dark neon monitors"),
            Beat("Wall Street uses one strict mathematical survival rule.", "wall street night", "wall street skyscrapers dark moody cinematic"),
            Beat("Never risk more than one percent on any single setup.", "luxury watch dark", "minimalist gold vault shield dark aesthetic"),
            Beat("Ten losses in a row still leaves ninety percent of your cash.", "bitcoin gold dark", "glowing cyan compounding graph dark background"),
            Beat("Protect the downside and let compounding pay you.", "gold bars luxury", "luxury gold bars dark dramatic rim lighting"),
            Beat("Follow Bankroll Theory for daily smart setups.", "businessman suit dark", "futuristic financial command center dark"),
        ]
        if not gem_key:
            return fallback_title, fallback_beats
        try:
            gem_url = build_url(["generativelanguage", "googleapis", "com"], f"/v1beta/models/gemini-2.5-flash:generateContent?key={gem_key}")
            prompt = (
                f'Return ONLY valid JSON with keys "title" (viral hook under 65 chars with #shorts) '
                f'and "beats" (array of 7 objects, each with "line" = punchy 8-12 word spoken sentence without emojis, '
                f'"broll_query" = 2-word stock video search keyword, "ai_image_prompt" = dark luxury editorial scene description). '
                f'Topic: {topic}'
            )
            res = requests.post(gem_url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=25).json()
            raw = res["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(raw.replace("```json", "").replace("```", "").strip())
            beats = [
                Beat(
                    line=b["line"],
                    broll_query=b.get("broll_query", "finance chart"),
                    ai_image_prompt=b.get("ai_image_prompt", b["line"]),
                )
                for b in data.get("beats", [])
            ]
            return (data.get("title") or fallback_title), (beats or fallback_beats)
        except Exception as e:
            LOG.warning("Using fallback viral script: %s", e)
            return fallback_title, fallback_beats

class VoiceStudioEngine:
    @staticmethod
    async def synthesize(beats: list[Beat], work_dir: Path) -> tuple[Path, float]:
        wav_files = []
        offset = 0.0
        for idx, beat in enumerate(beats):
            raw_mp3 = work_dir / f"raw_{idx}.mp3"
            seg_wav = work_dir / f"voice_{idx}.wav"
            comm = edge_tts.Communicate(beat.line.strip(), "en-US-AndrewNeural", rate="+13%")
            events = []
            with open(raw_mp3, "wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        st = chunk["offset"] / 10_000_000.0
                        du = chunk["duration"] / 10_000_000.0
                        events.append((st, st + du, chunk["text"]))

            subprocess.run([
                "ffmpeg", "-y", "-i", str(raw_mp3),
                "-af", "highpass=f=80,acompressor=threshold=-18dB:ratio=3:attack=5:release=50,apad=pad_dur=0.14,dynaudnorm=f=120:g=12,volume=1.65",
                "-ar", "44100", "-ac", "2", str(seg_wav)
            ], check=True)

            dur = get_duration(seg_wav)
            beat.duration = dur
            beat.start_time = offset
            wav_files.append(seg_wav)

            if events:
                beat.words = [(offset + ws, offset + max(we, ws + 0.14), wtxt) for ws, we, wtxt in events]
            else:
                tokens = beat.line.split()
                step = dur / max(len(tokens), 1)
                beat.words = [(offset + i * step, offset + (i + 1) * step, w) for i, w in enumerate(tokens)]
            offset += dur

        concat_txt = work_dir / "audio_concat.txt"
        concat_txt.write_text("\n".join(f"file '{w.resolve()}'" for w in wav_files), encoding="utf-8")
        master_voice = work_dir / "master_voice.wav"
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c:a", "pcm_s16le", str(master_voice)
        ], check=True)
        return master_voice, get_duration(master_voice)

class MultiRollVisualEngine:
    def __init__(self, pixabay_key: str):
        self.pixabay_key = (pixabay_key or "").strip()

    def acquire(self, beats: list[Beat], assets_dir: Path):
        assets_dir.mkdir(parents=True, exist_ok=True)
        pix_api = build_url(["pixabay", "com"], "/api/videos/")
        for idx, beat in enumerate(beats):
            if idx % 2 == 1:
                img_path = assets_dir / f"ai_{idx}.jpg"
                try:
                    prompt = urllib.parse.quote(f"cinematic dark luxury editorial art, {beat.ai_image_prompt}, cyan and gold rim lighting, 8k, no text")
                    ai_url = build_url(["image", "pollinations", "ai"], f"/prompt/{prompt}?width=1080&height=1920&nologo=true&seed={idx+99}")
                    r = requests.get(ai_url, timeout=22)
                    if r.status_code == 200 and len(r.content) > 5000:
                        img_path.write_bytes(r.content)
                        beat.visual_path = img_path
                        beat.is_image = True
                        continue
                except Exception as e:
                    LOG.warning("AI visual %d fallback: %s", idx, e)

            if self.pixabay_key:
                try:
                    res = requests.get(pix_api, params={"key": self.pixabay_key, "q": beat.broll_query, "per_page": 5}, timeout=12).json()
                    hits = res.get("hits", [])
                    if hits:
                        vids = hits[idx % len(hits)].get("videos", {})
                        v_url = vids.get("large", {}).get("url") or vids.get("medium", {}).get("url")
                        if v_url:
                            vid_path = assets_dir / f"broll_{idx}.mp4"
                            vid_path.write_bytes(requests.get(v_url, timeout=25).content)
                            beat.visual_path = vid_path
                            beat.is_image = False
                except Exception as e:
                    LOG.warning("B-Roll %d fallback: %s", idx, e)

class MotionGraphicsEngine:
    def render_segments(self, beats: list[Beat], work_dir: Path) -> list[Path]:
        segments = []
        for idx, beat in enumerate(beats):
            seg_out = work_dir / f"vseg_{idx}.mp4"
            frames = max(int(beat.duration * 30), 15)
            z_expr = "min(zoom+0.0024,1.18)" if idx % 2 == 0 else "max(1.18-0.0024*on,1.0)"
            if beat.visual_path and beat.visual_path.exists():
                if beat.is_image:
                    vf = f"scale=1240:2204,zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,eq=brightness=-0.08:contrast=1.20,vignette=PI/3.4"
                    cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(beat.visual_path), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{beat.duration:.3f}", str(seg_out)]
                else:
                    vf = f"scale=1240:2204:force_original_aspect_ratio=increase,crop=1240:2204,zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,eq=brightness=-0.10:contrast=1.22:saturation=1.15,vignette=PI/3.4"
                    cmd = ["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(beat.visual_path), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{beat.duration:.3f}", str(seg_out)]
            else:
                cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x070b15:s=1080x1920:r=30", "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{beat.duration:.3f}", str(seg_out)]
            subprocess.run(cmd, check=True)
            segments.append(seg_out)
        return segments

