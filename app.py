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

def get_audio_duration(mp3_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", mp3_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())

async def render_and_publish(data):
    os.makedirs("work", exist_ok=True)
    beats = data.get("beats") or [
        {"line": "90% of traders blow their account in 30 days.", "query": "stock market crash chart"},
        {"line": "They risk half their bankroll on one lucky trade.", "query": "trading screen candlestick"},
        {"line": "Wall Street uses one strict survival rule.", "query": "wall street finance building"},
        {"line": "Never risk more than 1% on any single setup.", "query": "money wealth luxury dark"},
        {"line": "Ten losses in a row still leaves 90% of your cash.", "query": "crypto bitcoin chart"},
        {"line": "Protect the downside and let compounding pay you.", "query": "gold bars luxury wealth"},
        {"line": "Follow Bankroll Theory for daily smart setups.", "query": "businessman trading laptop"},
    ]
    title = data.get("title", "Why 90% of Traders Fail in 30 Days #shorts")

    # 1. Multi-query HD Stock Video Fetcher (MoneyPrinterTurbo skill)
    stock_files = []
    pix_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if pix_key:
        pix_api = build_url(["pixabay", "com"], "/api/videos/")
        for i, b in enumerate(beats):
            try:
                p_res = requests.get(
                    pix_api,
                    params={"key": pix_key, "q": b.get("query", "finance"), "per_page": 4},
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

    # 2. Hormozi Pop-Bounce ASS Subtitles (ShortGPT skill)
    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: PopYellow,DejaVu Sans,88,&H0000E5FF,&H000000FF,&H00000000,&HA0000000,-1,0,0,0,100,100,1,0,1,7,4,5,55,55,100,1
Style: PopCyan,DejaVu Sans,88,&H00D4F500,&H000000FF,&H00000000,&HA0000000,-1,0,0,0,100,100,1,0,1,7,4,5,55,55,100,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_events = []
    cur_time = 0.0
    scene_files = []
    colors = ["0x060b19", "0x11081c", "0x061614", "0x160a10"]

    for idx, beat in enumerate(beats):
        line = beat["line"].strip()
        raw_mp3 = f"work/raw_{idx}.mp3"
        whoosh_wav = f"work/whoosh_{idx}.wav"
        beat_wav = f"work/beat_{idx}.wav"

        await edge_tts.Communicate(line, "en-US-ChristopherNeural", rate="+15%").save(raw_mp3)
        dur = get_audio_duration(raw_mp3) + 0.12

        # Generate crisp transition whoosh SFX + voice normalization
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.18:c=pink:r=44100:a=0.18",
            "-af", "afade=t=in:ss=0:d=0.05,afade=t=out:st=0.08:d=0.10,lowpass=f=900", whoosh_wav
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-i", raw_mp3, "-i", whoosh_wav,
            "-filter_complex", "[0:a]dynaudnorm[v];[v][1:a]amix=inputs=2:duration=first[a]",
            "-map", "[a]", "-t", f"{dur:.2f}", beat_wav
        ], check=True)

        # Pop-bounce animation tag (\t scale 118% -> 100%) per 2-3 word chunk
        words = line.upper().split()
        chunks = [" ".join(words[i:i+3]) for i in range(0, len(words), 3)]
        chunk_dur = dur / max(len(chunks), 1)
        for c_i, ch in enumerate(chunks):
            st = fmt_ass_time(cur_time + c_i * chunk_dur)
            en = fmt_ass_time(cur_time + (c_i + 1) * chunk_dur)
            style = "PopCyan" if (idx + c_i) % 2 == 0 else "PopYellow"
            anim = r"{\fscx118\fscy118\t(0,110,\fscx100\fscy100)}" + ch
            ass_events.append(f"Dialogue: 0,{st},{en},{style},,0,0,0,,{anim}")

        # Smooth Ken Burns Zoom + Dark Cinema Contrast + Vignette
        seg_mp4 = f"work/seg_{idx}.mp4"
        frames = int(dur * 30)
        if stock_files:
            src = stock_files[idx % len(stock_files)]
            vf = (
                f"scale=1240:2204:force_original_aspect_ratio=increase,"
                f"crop=1240:2204,"
                f"zoompan=z='min(zoom+0.0018,1.15)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
                f"eq=brightness=-0.10:contrast=1.18:saturation=1.15,vignette=PI/4"
            )
            cmd = [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", src, "-i", beat_wav,
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                "-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.2f}", seg_mp4
            ]
        else:
            bg_c = colors[idx % len(colors)]
            vf = "drawgrid=w=90:h=90:t=2:c=cyan@0.08,vignette=PI/4"
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={bg_c}:s=1080x1920:r=30", "-i", beat_wav,
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast",
                "-c:a", "aac", "-b:a", "160k", "-t", f"{dur:.2f}", seg_mp4
            ]
        subprocess.run(cmd, check=True)
        scene_files.append(seg_mp4)
        cur_time += dur

    with open("work/subs.ass", "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(ass_events))

    with open("work/concat.txt", "w") as f:
        for sf in scene_files:
            f.write(f"file '{os.path.abspath(sf)}'\n")

    # 3. Master Final Render + Sub-Bass Pulse Beat
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/concat.txt",
        "-f", "lavfi", "-i", "sine=frequency=58:beep_factor=2:duration=70",
        "-filter_complex",
        "[0:v]ass=work/subs.ass[v];[1:a]volume=0.055[bgm];[0:a][bgm]amix=inputs=2:duration=first[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "-b:a", "192k", "out.mp4"
    ], check=True)

    full_script = " ".join(b["line"] for b in beats)
    yt_url = upload_to_youtube(
        "out.mp4",
        title,
        f"{full_script}\n\n#trading #finance #bankrolltheory #investing #shorts",
        ["trading", "finance", "investing", "wealth", "shorts"],
    )
    return yt_url
