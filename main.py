import os, sys, json, time, shutil, asyncio, logging, argparse, subprocess, urllib.parse
from pathlib import Path
from dataclasses import dataclass, field
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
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
    stat_callout: str = "PRO RULE"
    sfx_type: str = "whoosh"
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
            Beat("Ninety percent of traders blow their account in thirty days.", "stock market crash red", "dramatic red trading crash chart dark luxury", "90% FAIL"),
            Beat("They risk half their bankroll on one emotional trade.", "trading screen dark", "stressed trader silhouette dark neon monitors", "HIGH RISK"),
            Beat("Wall Street uses one strict mathematical survival rule.", "wall street night", "wall street skyscrapers dark moody cinematic", "ELITE RULE"),
            Beat("Never risk more than one percent on any single setup.", "luxury watch dark", "minimalist gold vault shield dark aesthetic", "1% MAX CAP"),
            Beat("Ten losses in a row still leaves ninety percent of your cash.", "bitcoin gold dark", "glowing cyan compounding graph dark background", "90% SAFE"),
            Beat("Protect the downside and let compounding pay you.", "gold bars luxury", "luxury gold bars dark dramatic rim lighting", "COMPOUND"),
            Beat("Follow Bankroll Theory for daily smart setups.", "businessman suit dark", "futuristic financial command center dark", "FOLLOW NOW"),
        ]
        if not gem_key:
            return fallback_title, fallback_beats
        try:
            gem_url = build_url(["generativelanguage", "googleapis", "com"], f"/v1beta/models/gemini-2.5-flash:generateContent?key={gem_key}")
            prompt = (
                f'Return ONLY valid JSON with keys "title" (viral hook under 65 chars with #shorts) '
                f'and "beats" (array of 7 objects, each with "line" = punchy 8-12 word spoken sentence without emojis, '
                f'"broll_query" = 2-word stock video search keyword, "ai_image_prompt" = dark luxury editorial scene description, '
                f'and "stat_callout" = 2-word uppercase badge like "90% FAIL"). Topic: {topic}'
            )
            res = requests.post(gem_url, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=25).json()
            raw = res["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(raw.replace("```json", "").replace("```", "").strip())
            beats = [
                Beat(
                    line=b["line"],
                    broll_query=b.get("broll_query", "finance chart"),
                    ai_image_prompt=b.get("ai_image_prompt", b["line"]),
                    stat_callout=b.get("stat_callout", f"STEP {i+1}"),
                )
                for i, b in enumerate(data.get("beats", []))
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
Use code with caution.
else:
cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x070b15:s=1080x1920:r=30", "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{beat.duration:.3f}", str(seg_out)]
subprocess.run(cmd, check=True)
segments.append(seg_out)
return segments
def concatenate_video_only(segments: list[Path], out_mp4: Path, work_dir: Path):
txt = work_dir / "vid_concat.txt"
txt.write_text("\n".join(f"file '{s.resolve()}'" for s in segments), encoding="utf-8")
subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(txt), "-c:v", "copy", str(out_mp4)], check=True)
class HormoziKineticTextEngine:
def write(self, beats: list[Beat], ass_path: Path):
header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PopGold,DejaVu Sans,96,&H0000D7FF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1
Style: PopWhite,DejaVu Sans,96,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
all_words = [w for b in beats for w in b.words]
events = []
i = 0
while i < len(all_words):
grp = all_words[i:i+2]
st = fmt_ass_time(grp[0][0])
en = fmt_ass_time(grp[-1][1] + 0.04)
phrase = " ".join(g[2].upper() for g in grp)
style = "PopGold" if (i // 2) % 2 == 0 else "PopWhite"
anim = r"{\fscx126\fscy126\t(0,80,\fscx100\fscy100)}" + phrase
events.append(f"Dialogue: 1,{st},{en},{style},,0,0,0,,{anim}")
i += 2
ass_path.write_text(header + "\n".join(events), encoding="utf-8")
class SoundDesignSFXEngine:
@staticmethod
def build_track(beats: list[Beat], total_duration: float, out_wav: Path):
whoosh = WORK / "whoosh.wav"
subprocess.run([
"ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.20:c=pink:r=44100:a=0.20",
"-af", "afade=t=in:ss=0:d=0.05,afade=t=out:st=0.09:d=0.11,lowpass=f=800",
"-ar", "44100", "-ac", "2", str(whoosh)
], check=True)
inputs = ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={total_duration:.3f}"]
parts = ["[0:a]volume=0.0[base]"]
labels = ["[base]"]
for idx, b in enumerate(beats[1:], start=1):
ms = int(b.start_time * 1000)
inputs.extend(["-i", str(whoosh)])
lbl = f"[w{idx}]"
parts.append(f"[{idx}:a]adelay={ms}|{ms},volume=0.45{lbl}")
labels.append(lbl)
f_str = ";".join(parts) + f";{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[outa]"
subprocess.run(["ffmpeg", "-y", *inputs, "-filter_complex", f_str, "-map", "[outa]", str(out_wav)], check=True)
def final_mux(video_only: Path, master_voice: Path, sfx_track: Path, captions: Path, output: Path, total_duration: float):
prog = f"drawbox=x=0:y=1898:w='iw*(t/{max(total_duration,1):.2f})':h=22:color=0xFFD700@0.95:t=fill"
subprocess.run([
"ffmpeg", "-y",
"-i", str(video_only),
"-i", str(master_voice),
"-i", str(sfx_track),
"-filter_complex",
f"[0:v]ass={captions.name},{prog}[v];[1:a][2:a]amix=inputs=2:duration=first:normalize=0[a]",
"-map", "[v]", "-map", "[a]",
"-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
"-c:a", "aac", "-b:a", "192k", "-shortest", str(output)
], cwd=str(WORK), check=True)
def validate_output(output: Path):
if not output.exists() or output.stat().st_size < 100_000:
raise RuntimeError("Rendered output MP4 is missing or too small.")
class YouTubeAutoPublisher:
def init(self):
self.cid = os.getenv("YT_CLIENT_ID", "").strip()
self.csec = os.getenv("YT_CLIENT_SECRET", "").strip()
self.rtok = os.getenv("YT_REFRESH_TOKEN", "").strip()
def enabled(self) -> bool:
return bool(self.cid and self.csec and self.rtok)
def upload(self, file_path: Path, title: str) -> str:
token_url = build_url(["oauth2", "googleapis", "com"], "/token")
r = requests.post(token_url, data={
"client_id": self.cid,
"client_secret": self.csec,
"refresh_token": self.rtok,
"grant_type": "refresh_token",
}, timeout=20).json()
if "access_token" not in r:
raise RuntimeError(f"Token Exchange Failed: {r}")
creds = Credentials(token=r["access_token"])
youtube = yt_build("youtube", "v3", credentials=creds)
body = {
"snippet": {
"title": title[:95],
"description": f"{title}\n\n#trading #finance #bankrolltheory #investing #shorts",
"tags": ["trading", "finance", "investing", "wealth", "shorts"],
"categoryId": "27",
},
"status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
}
media = MediaFileUpload(str(file_path), chunksize=-1, resumable=True, mimetype="video/mp4")
res = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
yt_host = ".".join(["youtube", "com"])
return f"https://{yt_host}/shorts/{res['id']}"
def build(topic: str, skip_upload: bool = False) -> Path:
if WORK.exists():
shutil.rmtree(WORK)
WORK.mkdir(parents=True, exist_ok=True)
title, beats = ScriptArchitect.generate(topic)
master_voice, total_duration = asyncio.run(VoiceStudioEngine.synthesize(beats, WORK))
visuals = MultiRollVisualEngine(os.getenv("PIXABAY_API_KEY"))
visuals.acquire(beats, ASSETS)
motion = MotionGraphicsEngine()
segments = motion.render_segments(beats, WORK)
video_only = WORK / "video_only.mp4"
concatenate_video_only(segments, video_only, WORK)
captions = WORK / "captions.ass"
HormoziKineticTextEngine().write(beats, captions)
sfx_track = WORK / "sfx_bgm.wav"
SoundDesignSFXEngine.build_track(beats, total_duration, sfx_track)
final_mux(video_only, master_voice, sfx_track, captions, OUTPUT, total_duration)
validate_output(OUTPUT)
publisher = YouTubeAutoPublisher()
if skip_upload:
LOG.info("Upload skipped by command-line option.")
elif publisher.enabled():
try:
url = publisher.upload(OUTPUT, title)
LOG.info("LIVE YOUTUBE SHORT: %s", url)
(ROOT / "youtube_url.txt").write_text(url + "\n", encoding="utf-8")
except Exception:
LOG.exception("YouTube upload failed; rendered MP4 is preserved.")
raise
else:
LOG.warning("YouTube credentials incomplete; video rendered locally, upload skipped.")
return OUTPUT
def main() -> int:
setup_logging()
parser = argparse.ArgumentParser(description=APP_NAME)
parser.add_argument("--topic", default=os.getenv("TOPIC", "The 1% Trading Rule"))
parser.add_argument("--no-upload", action="store_true", help="Render without uploading to YouTube")
args = parser.parse_args()
try:
output = build(args.topic, skip_upload=args.no_upload)
LOG.info("SUCCESS: %s", output)
return 0
except KeyboardInterrupt:
LOG.error("Interrupted.")
return 130
except Exception:
LOG.exception("OMEGA BEAST failed. Any completed render assets have been preserved.")
return 1
if name == "main":
raise SystemExit(main())
