import os, asyncio, subprocess, requests, edge_tts, math, urllib.parse
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def build_url(host_parts, path=""):
    return "https://" + ".".join(host_parts) + path

def fmt_ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def get_duration(path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


# ==============================================================================
# MODULE 1: VOICE ENGINE (Studio Vocal Chain + Millisecond Word Timestamps)
# ==============================================================================
class VoiceEngine:
    @staticmethod
    async def generate_master_track(beats):
        wav_list = []
        word_timings = []
        scene_durations = []
        offset = 0.0

        for idx, beat in enumerate(beats):
            line = beat["line"].strip()
            raw_mp3 = f"work/raw_{idx}.mp3"
            seg_wav = f"work/voice_{idx}.wav"

            comm = edge_tts.Communicate(line, "en-US-AndrewNeural", rate="+13%")
            events = []
            with open(raw_mp3, "wb") as f:
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        st = chunk["offset"] / 10_000_000.0
                        du = chunk["duration"] / 10_000_000.0
                        events.append((st, st + du, chunk["text"]))

            # Studio vocal mastering: highpass + compressor + loudness boost
            subprocess.run([
                "ffmpeg", "-y", "-i", raw_mp3,
                "-af", "highpass=f=85,acompressor=threshold=-18dB:ratio=3:attack=5:release=50,apad=pad_dur=0.14,dynaudnorm=f=120:g=12,volume=1.65",
                "-ar", "44100", "-ac", "2", seg_wav
            ], check=True)

            dur = get_duration(seg_wav)
            scene_durations.append(dur)
            wav_list.append(seg_wav)

            if events:
                for ws, we, wtxt in events:
                    word_timings.append((offset + ws, offset + max(we, ws + 0.14), wtxt))
            else:
                words = line.split()
                step = dur / max(len(words), 1)
                for wi, wtxt in enumerate(words):
                    word_timings.append((offset + wi * step, offset + (wi + 1) * step, wtxt))

            offset += dur

        with open("work/audio_list.txt", "w") as f:
            for w in wav_list:
                f.write(f"file '{os.path.abspath(w)}'\n")

        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/audio_list.txt",
            "-c:a", "pcm_s16le", "work/master_voice.wav"
        ], check=True)

        return "work/master_voice.wav", scene_durations, word_timings


# ==============================================================================
# MODULE 2 & 3: A/B-ROLL (HD Stock) + C/D-ROLL (Keyless AI Visuals)
# ==============================================================================
class MultiRollEngine:
    @staticmethod
    def fetch_ab_roll(beats):
        stock_map = {}
        pix_key = os.environ.get("PIXABAY_API_KEY", "").strip()
        if not pix_key:
            return stock_map
        pix_api = build_url(["pixabay", "com"], "/api/videos/")
        for i, b in enumerate(beats):
            try:
                res = requests.get(
                    pix_api,
                    params={"key": pix_key, "q": b.get("query", "dark finance"), "per_page": 5},
                    timeout=12,
                ).json()
                hits = res.get("hits", [])
                if hits:
                    v_url = hits[i % len(hits)].get("videos", {}).get("medium", {}).get("url")
                    if v_url:
                        vp = f"work/broll_{i}.mp4"
                        with open(vp, "wb") as f:
                            f.write(requests.get(v_url, timeout=20).content)
                        stock_map[i] = vp
            except Exception as e:
                print(f"B-Roll {i} skip:", e)
        return stock_map

    @staticmethod
    def generate_cd_ai_roll(idx, line, query):
        # Free keyless AI image generation for C-Roll / D-Roll (Iman Gadzhi / Ali Abdaal style)
        img_path = f"work/croll_{idx}.jpg"
        try:
            prompt = urllib.parse.quote(
                f"dark luxury cinematic editorial illustration, {query}, {line}, dramatic cyan and gold rim lighting, minimalist 8k digital art, vertical 9:16"
            )
            ai_url = build_url(["image", "pollinations", "ai"], f"/prompt/{prompt}?width=1080&height=1920&nologo=true&seed={idx+42}")
            r = requests.get(ai_url, timeout=22)
            if r.status_code == 200 and len(r.content) > 5000:
                with open(img_path, "wb") as f:
                    f.write(r.content)
                return img_path
        except Exception as e:
            print(f"C-Roll AI {idx} fallback:", e)
        return None


# ==============================================================================
# MODULE 4: MOTION GRAPHICS ENGINE (Glassmorphic Cards + Charts + Zoom/Shake)
# ==============================================================================
class MotionGraphicsEngine:
    @staticmethod
    def build_glass_overlay(idx, total_scenes, stat_tag):
        W, H = 1080, 1920
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        try:
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
            font_tag = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
        except Exception:
            font_sm = ImageFont.load_default()
            font_tag = font_sm

        # Frosted dark glass center card
        draw.rounded_rectangle([55, 720, 1025, 1210], radius=34, fill=(6, 10, 20, 185), outline=(0, 215, 255, 210), width=4)
        # Top-left scene counter pill inside card
        draw.text((95, 750), f"OMEGA INTEL // 0{idx+1} OF 0{total_scenes}", fill=(0, 215, 255, 230), font=font_sm)
        # Top-right stat badge
        draw.text((730, 750), stat_tag.upper()[:16], fill=(255, 215, 0, 240), font=font_tag)

        # Mini animated-style trend bars at bottom of card
        for b in range(12):
            bx = 95 + b * 75
            bh = 25 + ((b * 19 + idx * 23) % 65)
            col = (0, 245, 212, 180) if (b + idx) % 2 == 0 else (255, 215, 0, 180)
            draw.rounded_rectangle([bx, 1175 - bh, bx + 42, 1175], radius=8, fill=col)

        ov_path = f"work/glass_{idx}.png"
        img.save(ov_path)
        return ov_path

    @staticmethod
    def render_scene_clip(idx, dur, broll_path, croll_img_path, glass_png):
        seg_out = f"work/vseg_{idx}.mp4"
        frames = max(int(dur * 30), 15)
        z_expr = "min(zoom+0.0024,1.18)" if idx % 2 == 0 else "max(1.18-0.0024*on,1.0)"

        # Alternate between Stock B-Roll (even scenes) and AI C/D-Roll (odd scenes)
        if idx % 2 == 1 and croll_img_path:
            vf = (
                f"[0:v]scale=1240:2204,zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
                f"eq=brightness=-0.12:contrast=1.22,vignette=PI/3.2[bg];"
                f"[bg][1:v]overlay=0:0[v]"
            )
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", croll_img_path, "-i", glass_png,
                "-filter_complex", vf, "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out
            ]
        elif broll_path:
            vf = (
                f"[0:v]scale=1240:2204:force_original_aspect_ratio=increase,crop=1240:2204,"
                f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
                f"eq=brightness=-0.16:contrast=1.25:saturation=1.15,vignette=PI/3.2[bg];"
                f"[bg][1:v]overlay=0:0[v]"
            )
            cmd = [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", broll_path, "-i", glass_png,
                "-filter_complex", vf, "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out
            ]
        else:
            vf = "[0:v]drawgrid=w=80:h=80:t=2:c=0x00D7FF@0.08,vignette=PI/3.2[bg];[bg][1:v]overlay=0:0[v]"
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x060913:s=1080x1920:r=30", "-i", glass_png,
                "-filter_complex", vf, "-map", "[v]", "-an",
                "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out
            ]
        subprocess.run(cmd, check=True)
        return seg_out


# ==============================================================================
# MODULE 5: KINETIC TEXT ENGINE (Alex Hormozi Pop-Bounce Subtitles)
# ==============================================================================
class KineticTextEngine:
    @staticmethod
    def build_ass_subtitles(word_timings, total_dur, hook_title):
        header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PopGold,DejaVu Sans,94,&H0000D7FF,&H000000FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,1,8,5,5,60,60,40,1
Use code with caution.
Style: PopWhite,DejaVu Sans,94,&H00FFFFFF,&H000000FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,1,8,5,5,60,60,40,1
Style: TopHook,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H00000000,&HDD0A0F1E,-1,0,0,0,100,100,2,0,3,22,0,8,40,40,145,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
badge = hook_title.replace("#shorts", "").strip().upper()[:32]
events = [f"Dialogue: 2,0:00:00.00,{fmt_ass_time(total_dur)},TopHook,,0,0,0,,{badge}"]
i = 0
while i < len(word_timings):
grp = word_timings[i:i+2]
st = fmt_ass_time(grp[0][0])
en = fmt_ass_time(grp[-1][1] + 0.04)
phrase = " ".join(g[2].upper() for g in grp)
style = "PopGold" if (i // 2) % 2 == 0 else "PopWhite"
anim = r"{\fscx128\fscy128\t(0,80,\fscx100\fscy100)}" + phrase
events.append(f"Dialogue: 1,{st},{en},{style},,0,0,0,,{anim}")
i += 2
ass_path = "work/kinetic.ass"
with open(ass_path, "w", encoding="utf-8") as f:
f.write(header + "\n".join(events))
return ass_path

==============================================================================


MODULE 6: SFX & AUDIO MASTERING ENGINE (Whoosh Cuts + Sub-Bass Bed)


==============================================================================

class SFXEngine:
@staticmethod
def mix_sfx_and_master(master_voice, scene_durations, total_dur):
# Create crisp transition whoosh SFX
whoosh = "work/whoosh.wav"
subprocess.run([
"ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.22:c=pink:r=44100:a=0.22",
"-af", "afade=t=in:ss=0:d=0.06,afade=t=out:st=0.10:d=0.12,lowpass=f=850",
"-ar", "44100", "-ac", "2", whoosh
], check=True)
# Place whoosh at every scene cut timestamp
inputs = ["-i", master_voice]
filter_parts = ["[0:a]volume=1.0[v0]"]
cur = 0.0
mix_labels = ["[v0]"]
for idx, d in enumerate(scene_durations[:-1]):
cur += d
ms = int(cur * 1000)
inputs.extend(["-i", whoosh])
in_idx = idx + 1
lbl = f"[w{in_idx}]"
filter_parts.append(f"[{in_idx}:a]adelay={ms}|{ms},volume=0.55{lbl}")
mix_labels.append(lbl)
filter_str = ";".join(filter_parts) + f";{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0[outa]"
final_audio = "work/master_audio_sfx.wav"
subprocess.run(["ffmpeg", "-y", *inputs, "-filter_complex", filter_str, "-map", "[outa]", final_audio], check=True)
return final_audio

==============================================================================


MODULE 7: YOUTUBE AUTO-PUBLISHER & MASTER ORCHESTRATOR


==============================================================================

def upload_to_youtube(file_path, title, description, tags):
token_url = build_url(["oauth2", "googleapis", "com"], "/token")
r = requests.post(token_url, data={
"client_id": os.environ["YT_CLIENT_ID"].strip(),
"client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
"refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
"grant_type": "refresh_token",
}, timeout=20).json()
if "access_token" not in r:
raise Exception(f"Token Exchange Failed: {r}")
creds = Credentials(token=r["access_token"])
youtube = build("youtube", "v3", credentials=creds)
body = {
"snippet": {
"title": title[:95],
"description": description,
"tags": tags,
"categoryId": "27",
},
"status": {
"privacyStatus": "public",
"selfDeclaredMadeForKids": False,
},
}
media = MediaFileUpload(file_path, chunksize=-1, resumable=True, mimetype="video/mp4")
res = youtube.videos().insert(part="snippet,status", body=body, media_body=media).execute()
yt_host = ".".join(["youtube", "com"])
return f"https://{yt_host}/shorts/{res['id']}"
async def render_and_publish(data):
os.makedirs("work", exist_ok=True)
beats = data.get("beats") or [
{"line": "Ninety percent of traders blow their account in thirty days.", "query": "stock market crash red", "stat": "90% FAIL RATE"},
{"line": "They risk half their bankroll on one emotional trade.", "query": "trading screen dark", "stat": "HIGH RISK"},
{"line": "Wall Street uses one strict mathematical survival rule.", "query": "wall street skyscraper", "stat": "PRO RULE"},
{"line": "Never risk more than one percent on any single setup.", "query": "luxury watch dark", "stat": "1% MAX CAP"},
{"line": "Ten losses in a row still leaves ninety percent of your cash.", "query": "bitcoin gold dark", "stat": "90% SAFE"},
{"line": "Protect the downside and let compounding pay you.", "query": "gold bars luxury", "stat": "COMPOUNDING"},
{"line": "Follow Bankroll Theory for daily smart setups.", "query": "businessman suit dark", "stat": "JOIN NOW"},
]
title = data.get("title", "Why 90% of Traders Fail in 30 Days #shorts")
# 1. Master Voiceover + Exact Word Timestamps
master_voice, scene_durations, word_timings = await VoiceEngine.generate_master_track(beats)
total_dur = get_duration(master_voice)
# 2. Fetch A/B-Roll Stock Videos & Generate C/D-Roll AI Visuals
broll_map = MultiRollEngine.fetch_ab_roll(beats)
video_clips = []
for idx, (beat, dur) in enumerate(zip(beats, scene_durations)):
croll_img = MultiRollEngine.generate_cd_ai_roll(idx, beat["line"], beat.get("query", "finance")) if idx % 2 == 1 else None
glass_png = MotionGraphicsEngine.build_glass_overlay(idx, len(beats), beat.get("stat", f"STEP 0{idx+1}"))
seg = MotionGraphicsEngine.render_scene_clip(idx, dur, broll_map.get(idx), croll_img, glass_png)
video_clips.append(seg)
with open("work/vid_list.txt", "w") as f:
for vc in video_clips:
f.write(f"file '{os.path.abspath(vc)}'\n")
subprocess.run([
"ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/vid_list.txt",
"-c:v", "copy", "work/raw_video.mp4"
], check=True)
# 3. Kinetic Subtitles + Transition Whoosh SFX + Final Render
ass_path = KineticTextEngine.build_ass_subtitles(word_timings, total_dur, title)
master_audio = SFXEngine.mix_sfx_and_master(master_voice, scene_durations, total_dur)
prog_bar = f"drawbox=x=0:y=1896:w='iw*(t/{max(total_dur,1):.2f})':h=24:color=0xFFD700@0.95:t=fill"
subprocess.run([
"ffmpeg", "-y",
"-i", "work/raw_video.mp4",
"-i", master_audio,
"-filter_complex", f"[0:v]ass={ass_path},{prog_bar}[v]",
"-map", "[v]", "-map", "1:a",
"-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
"-c:a", "aac", "-b:a", "192k", "-shortest", "out.mp4"
], check=True)
full_script = " ".join(b["line"] for b in beats)
return upload_to_youtube(
"out.mp4",
title,
f"{full_script}\n\n#trading #finance #bankrolltheory #investing #shorts",
["trading", "finance", "investing", "wealth", "shorts"],
)
