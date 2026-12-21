import os, asyncio, subprocess, requests, edge_tts
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def build_url(host_parts, path=""):
    return "https://" + ".".join(host_parts) + path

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

async def render_and_publish(data):
    os.makedirs("work", exist_ok=True)
    beats = data.get("beats") or [
        {"line": "90% of traders blow their account in 30 days.", "query": "stock market crash red chart"},
        {"line": "They risk half their bankroll on one lucky trade.", "query": "trading screen candlestick"},
        {"line": "Wall Street uses one strict survival rule.", "query": "wall street finance building"},
        {"line": "Never risk more than 1% on any single setup.", "query": "money wealth luxury dark"},
        {"line": "Ten losses in a row still leaves 90% of your cash.", "query": "crypto bitcoin chart"},
        {"line": "Protect the downside and let compounding pay you.", "query": "gold bars luxury wealth"},
        {"line": "Follow Bankroll Theory for daily smart setups.", "query": "businessman trading laptop"},
    ]
    title = data.get("title", "Why 90% of Traders Fail in 30 Days #shorts")
    hook_badge = title.replace("#shorts", "").strip().upper()[:34]

    # 1. Fetch 7 distinct HD B-roll clips from Pixabay
    stock_files = []
    pix_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if pix_key:
        pix_api = build_url(["pixabay", "com"], "/api/videos/")
        for i, b in enumerate(beats):
            try:
                p_res = requests.get(
                    pix_api,
                    params={"key": pix_key, "q": b.get("query", "finance"), "per_page": 5},
                    timeout=12,
                ).json()
                hits = p_res.get("hits", [])
                if hits:
                    v_url = hits[i % len(hits)].get("videos", {}).get("medium", {}).get("url")
                    if v_url:
                        vp = f"work/stock_{i}.mp4"
                        with open(vp, "wb") as f:
                            f.write(requests.get(v_url, timeout=20).content)
                        stock_files.append(vp)
            except Exception as e:
                print(f"Stock {i} skip:", e)

    # 2. Build Continuous Master Voiceover Track (ZERO audio drops guaranteed)
    wav_list = []
    durations = []
    for idx, beat in enumerate(beats):
        line = beat["line"].strip()
        raw_mp3 = f"work/raw_{idx}.mp3"
        seg_wav = f"work/seg_{idx}.wav"
        await edge_tts.Communicate(line, "en-US-ChristopherNeural", rate="+13%").save(raw_mp3)
        subprocess.run([
            "ffmpeg", "-y", "-i", raw_mp3,
            "-af", "apad=pad_dur=0.14,dynaudnorm=f=150:g=15,volume=1.5",
            "-ar", "44100", "-ac", "2", seg_wav
        ], check=True)
        d = get_duration(seg_wav)
        durations.append(d)
        wav_list.append(seg_wav)

    with open("work/audio_concat.txt", "w") as f:
        for w in wav_list:
            f.write(f"file '{os.path.abspath(w)}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/audio_concat.txt",
        "-c:a", "pcm_s16le", "work/master_voice.wav"
    ], check=True)
    total_dur = get_duration("work/master_voice.wav")

    # 3. Build Hormozi + Iman Gadzhi ASS Motion Graphics (Top Badge + Word Pop Subtitles)
    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PopYellow,DejaVu Sans,92,&H0000E5FF,&H000000FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,1,8,4,5,50,50,80,1
Style: PopWhite,DejaVu Sans,92,&H00FFFFFF,&H000000FF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,1,8,4,5,50,50,80,1
Style: TopBadge,DejaVu Sans,44,&H00D4F500,&H000000FF,&H00000000,&HCC080C18,-1,0,0,0,100,100,2,0,3,18,0,8,40,40,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_events = [
        f"Dialogue: 2,0:00:00.00,{fmt_ass_time(total_dur)},TopBadge,,0,0,0,,{hook_badge}"
    ]

    cur_time = 0.0
    video_clips = []
    colors = ["0x060b19", "0x11081c", "0x061614", "0x160a10"]

    for idx, (beat, dur) in enumerate(zip(beats, durations)):
        line = beat["line"].strip()
        words = line.upper().split()
        # 2 words at a time for ultra-fast Alex Hormozi kinetic pacing
        chunks = [" ".join(words[i:i+2]) for i in range(0, len(words), 2)]
        chunk_dur = dur / max(len(chunks), 1)
        for c_i, ch in enumerate(chunks):
            st = fmt_ass_time(cur_time + c_i * chunk_dur)
            en = fmt_ass_time(cur_time + (c_i + 1) * chunk_dur)
            style = "PopYellow" if (idx + c_i) % 2 == 0 else "PopWhite"
            anim = r"{\fscx124\fscy124\t(0,95,\fscx100\fscy100)}" + ch
            ass_events.append(f"Dialogue: 1,{st},{en},{style},,0,0,0,,{anim}")

        # Alternating Zoom-In / Zoom-Out + Moody Iman Gadzhi Color Grade
        v_seg = f"work/vseg_{idx}.mp4"
        frames = max(int(dur * 30), 15)
        if stock_files:
            src = stock_files[idx % len(stock_files)]
            z_expr = "min(zoom+0.0022,1.18)" if idx % 2 == 0 else "max(1.18-0.0022*on,1.0)"
            vf = (
                f"scale=1280:2276:force_original_aspect_ratio=increase,"
                f"crop=1280:2276,"
                f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
                f"eq=brightness=-0.12:contrast=1.22:saturation=1.18,vignette=PI/3.5"
            )
            cmd = [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", src,
                "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", v_seg
            ]
        else:
            bg_c = colors[idx % len(colors)]
            vf = "drawgrid=w=80:h=80:t=2:c=cyan@0.09,vignette=PI/3.5"
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={bg_c}:s=1080x1920:r=30",
                "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{dur:.3f}", v_seg
            ]
        subprocess.run(cmd, check=True)
        video_clips.append(v_seg)
        cur_time += dur

    with open("work/subs.ass", "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(ass_events))

    with open("work/vid_concat.txt", "w") as f:
        for vc in video_clips:
            f.write(f"file '{os.path.abspath(vc)}'\n")

    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/vid_concat.txt",
        "-c:v", "copy", "work/raw_video.mp4"
    ], check=True)

    # 4. Final Master: Burn Subtitles + Animated Bottom Progress Bar + Warm Ambient Chord BGM
    prog_bar = f"drawbox=x=0:y=1895:w='iw*(t/{max(total_dur,1):.2f})':h=25:color=0x00F5D4@0.95:t=fill"
    bgm_synth = f"aevalsrc=0.025*(sin(2*PI*110*t)+0.6*sin(2*PI*164.81*t)+0.4*sin(2*PI*220*t)):s=44100:d={total_dur:.2f}"

    subprocess.run([
        "ffmpeg", "-y",
        "-i", "work/raw_video.mp4",
        "-i", "work/master_voice.wav",
        "-f", "lavfi", "-i", bgm_synth,
        "-filter_complex",
        f"[0:v]ass=work/subs.ass,{prog_bar}[v];[1:a][2:a]amix=inputs=2:duration=first:normalize=0[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k", "-shortest", "out.mp4"
    ], check=True)

    full_script = " ".join(b["line"] for b in beats)
    yt_url = upload_to_youtube(
        "out.mp4",
        title,
        f"{full_script}\n\n#trading #finance #bankrolltheory #investing #shorts",
        ["trading", "finance", "investing", "wealth", "shorts"],
    )
    return yt_url
