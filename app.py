import os, asyncio, subprocess, requests, edge_tts, urllib.parse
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

async def build_voice_and_timings(beats):
    wav_list = []
    word_timings = []
    scene_durations = []
    offset = 0.0

    for idx, beat in enumerate(beats):
        line = beat["line"].strip()
        raw_mp3 = f"work/raw_{idx}.mp3"
        seg_wav = f"work/voice_{idx}.wav"

        comm = edge_tts.Communicate(line, "en-US-AndrewNeural", rate="+12%")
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
            "ffmpeg", "-y", "-i", raw_mp3,
            "-af", "highpass=f=80,acompressor=threshold=-18dB:ratio=3:attack=5:release=50,apad=pad_dur=0.12,dynaudnorm=f=120:g=12,volume=1.7",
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

def fetch_broll(beats):
    stock_map = {}
    pix_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not pix_key:
        return stock_map
    pix_api = build_url(["pixabay", "com"], "/api/videos/")
    for i, b in enumerate(beats):
        try:
            res = requests.get(
                pix_api,
                params={"key": pix_key, "q": b.get("query", "finance chart"), "per_page": 6},
                timeout=12,
            ).json()
            hits = res.get("hits", [])
            if hits:
                vids = hits[i % len(hits)].get("videos", {})
                v_url = vids.get("large", {}).get("url") or vids.get("medium", {}).get("url")
                if v_url:
                    vp = f"work/broll_{i}.mp4"
                    with open(vp, "wb") as f:
                        f.write(requests.get(v_url, timeout=25).content)
                    stock_map[i] = vp
        except Exception as e:
            print(f"B-Roll {i} skip:", e)
    return stock_map

def fetch_ai_visual(idx, line, query):
    img_path = f"work/ai_{idx}.jpg"
    try:
        prompt = urllib.parse.quote(
            f"cinematic editorial photography, {query}, {line}, moody dark luxury lighting, shallow depth of field, 8k, no text"
        )
        ai_url = build_url(["image", "pollinations", "ai"], f"/prompt/{prompt}?width=1080&height=1920&nologo=true&seed={idx+77}")
        r = requests.get(ai_url, timeout=25)
        if r.status_code == 200 and len(r.content) > 5000:
            with open(img_path, "wb") as f:
                f.write(r.content)
            return img_path
    except Exception as e:
        print(f"AI visual {idx} skip:", e)
    return None

def build_hormozi_ass(word_timings, total_dur):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ActiveWord,DejaVu Sans,96,&H0000D7FF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1
Style: CleanWhite,DejaVu Sans,96,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    i = 0
    while i < len(word_timings):
        grp = word_timings[i:i+2]
        st = fmt_ass_time(grp[0][0])
        en = fmt_ass_time(grp[-1][1] + 0.04)
        phrase = " ".join(g[2].upper() for g in grp)
        style = "ActiveWord" if (i // 2) % 2 == 0 else "CleanWhite"
        anim = r"{\fscx125\fscy125\t(0,80,\fscx100\fscy100)}" + phrase
        events.append(f"Dialogue: 1,{st},{en},{style},,0,0,0,,{anim}")
        i += 2

    ass_path = "work/subs.ass"
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events))
    return ass_path

def mix_whoosh_sfx(master_voice, scene_durations):
    whoosh = "work/whoosh.wav"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.20:c=pink:r=44100:a=0.20",
        "-af", "afade=t=in:ss=0:d=0.05,afade=t=out:st=0.09:d=0.11,lowpass=f=800",
        "-ar", "44100", "-ac", "2", whoosh
    ], check=True)

    inputs = ["-i", master_voice]
    parts = ["[0:a]volume=1.0[v0]"]
    labels = ["[v0]"]
    cur = 0.0
    for idx, d in enumerate(scene_durations[:-1]):
        cur += d
        ms = int(cur * 1000)
        inputs.extend(["-i", whoosh])
        in_idx = idx + 1
        lbl = f"[w{in_idx}]"
        parts.append(f"[{in_idx}:a]adelay={ms}|{ms},volume=0.45{lbl}")
        labels.append(lbl)

    f_str = ";".join(parts) + f";{''.join(labels)}amix=inputs={len(labels)}:duration=first:normalize=0[outa]"
    out_wav = "work/final_audio.wav"
    subprocess.run(["ffmpeg", "-y", *inputs, "-filter_complex", f_str, "-map", "[outa]", out_wav], check=True)
    return out_wav

async def render_and_publish(data):
    os.makedirs("work", exist_ok=True)
    beats = data.get("beats") or [
        {"line": "Ninety percent of traders blow their account in thirty days.", "query": "stock market crash red"},
        {"line": "They risk half their bankroll on one emotional trade.", "query": "trading screen dark"},
        {"line": "Wall Street uses one strict mathematical survival rule.", "query": "wall street skyscraper"},
        {"line": "Never risk more than one percent on any single setup.", "query": "luxury watch dark"},
        {"line": "Ten losses in a row still leaves ninety percent of your cash.", "query": "bitcoin gold dark"},
        {"line": "Protect the downside and let compounding pay you.", "query": "gold bars luxury"},
        {"line": "Follow Bankroll Theory for daily smart setups.", "query": "businessman suit dark"},
    ]
    title = data.get("title", "Why 90% of Traders Fail in 30 Days #shorts")

    master_voice, scene_durations, word_timings = await build_voice_and_timings(beats)
    total_dur = get_duration(master_voice)
    broll_map = fetch_broll(beats)

    video_clips = []
    for idx, (beat, dur) in enumerate(zip(beats, scene_durations)):
        seg_out = f"work/vseg_{idx}.mp4"
        frames = max(int(dur * 30), 15)
        z_expr = "min(zoom+0.0025,1.18)" if idx % 2 == 0 else "max(1.18-0.0025*on,1.0)"
        ai_img = fetch_ai_visual(idx, beat["line"], beat.get("query", "finance")) if idx % 2 == 1 else None

        if ai_img:
            vf = (
                f"scale=1240:2204,zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
                f"eq=brightness=-0.08:contrast=1.18,vignette=PI/3.5"
            )
            cmd = ["ffmpeg", "-y", "-loop", "1", "-i", ai_img, "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out]
        elif idx in broll_map:
            vf = (
                f"scale=1240:2204:force_original_aspect_ratio=increase,crop=1240:2204,"
                f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
Use code with caution.
f"eq=brightness=-0.10:contrast=1.20:saturation=1.15,vignette=PI/3.5"
)
cmd = ["ffmpeg", "-y", "-stream_loop", "-1", "-i", broll_map[idx], "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out]
else:
cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x080c16:s=1080x1920:r=30", "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", seg_out]
subprocess.run(cmd, check=True)
video_clips.append(seg_out)
with open("work/vid_list.txt", "w") as f:
for vc in video_clips:
f.write(f"file '{os.path.abspath(vc)}'\n")
subprocess.run([
"ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/vid_list.txt",
"-c:v", "copy", "work/raw_video.mp4"
], check=True)
ass_path = build_hormozi_ass(word_timings, total_dur)
final_audio = mix_whoosh_sfx(master_voice, scene_durations)
subprocess.run([
"ffmpeg", "-y",
"-i", "work/raw_video.mp4",
"-i", final_audio,
"-filter_complex", f"[0:v]ass={ass_path}[v]",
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
