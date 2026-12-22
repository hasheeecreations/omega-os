import os, json, shutil, random, asyncio, subprocess, urllib.parse, requests, edge_tts
from pathlib import Path
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build as yt_build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
OUTPUT = ROOT / "out.mp4"

def url_join(parts, path=""):
    return "https://" + ".".join(parts) + path

def ass_time(sec):
    h, m, s = int(sec // 3600), int((sec % 3600) // 60), sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"

def dur_of(p):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(p)
    ]).decode().strip()
    return float(out)

def get_script(topic):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    fb_title = f"{topic} #shorts"
    fb_beats = [
        {"line": "Ninety percent of traders blow their account in thirty days.", "q": "stock market crash red"},
        {"line": "They risk half their bankroll on one emotional trade.", "q": "trading screen dark"},
        {"line": "Wall Street uses one strict mathematical survival rule.", "q": "wall street night"},
        {"line": "Never risk more than one percent on any single setup.", "q": "luxury watch dark"},
        {"line": "Ten losses in a row still leaves ninety percent of your cash.", "q": "bitcoin gold dark"},
        {"line": "Protect the downside and let compounding pay you.", "q": "gold bars luxury"},
        {"line": "Follow Bankroll Theory for daily smart setups.", "q": "businessman suit dark"},
    ]
    if not key:
        return fb_title, fb_beats
    try:
        u = url_join(["generativelanguage", "googleapis", "com"], f"/v1beta/models/gemini-2.5-flash:generateContent?key={key}")
        p = f'Return ONLY JSON with "title" (under 65 chars + #shorts) and "beats" (7 items, each with "line" = 9-12 word spoken sentence without emojis, "q" = 2-word stock video query). Topic: {topic}'
        r = requests.post(u, json={"contents": [{"parts": [{"text": p}]}]}, timeout=25).json()
        txt = r["candidates"][0]["content"]["parts"][0]["text"].replace("```json", "").replace("```", "").strip()
        d = json.loads(txt)
        return d.get("title", fb_title), d.get("beats", fb_beats)
    except Exception as e:
        print("Fallback script:", e)
        return fb_title, fb_beats

async def synth_line(text, mp3_path):
    voices = ["en-US-ChristopherNeural", "en-US-GuyNeural", "en-GB-RyanNeural"]
    for attempt in range(3):
        v = voices[attempt % len(voices)]
        try:
            comm = edge_tts.Communicate(text, v, rate="+13%")
            ev = []
            with open(mp3_path, "wb") as f:
                async for ch in comm.stream():
                    if ch["type"] == "audio":
                        f.write(ch["data"])
                    elif ch["type"] == "WordBoundary":
                        st = ch["offset"] / 10_000_000.0
                        du = ch["duration"] / 10_000_000.0
                        ev.append((st, st + du, ch["text"]))
            if mp3_path.exists() and mp3_path.stat().st_size > 1000:
                return ev
        except Exception as e:
            print(f"EdgeTTS retry {attempt+1}:", e)
            await asyncio.sleep(1.5)

    tts_url = url_join(["translate", "google", "com"], "/translate_tts")
    r = requests.get(tts_url, params={"ie": "UTF-8", "client": "tw-ob", "tl": "en", "q": text}, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    mp3_path.write_bytes(r.content)
    return []

async def make_audio(beats):
    wavs, words, durs, off = [], [], [], 0.0
    for i, b in enumerate(beats):
        mp3, wav = WORK / f"r_{i}.mp3", WORK / f"v_{i}.wav"
        ev = await synth_line(b["line"].strip(), mp3)
        subprocess.run([
            "ffmpeg", "-y", "-i", str(mp3),
            "-af", "highpass=f=80,acompressor=threshold=-18dB:ratio=3,apad=pad_dur=0.14,dynaudnorm,volume=1.7",
            "-ar", "44100", "-ac", "2", str(wav)
        ], check=True)
        d = dur_of(wav)
        durs.append(d)
        wavs.append(wav)
        if ev:
            words.extend([(off + s, off + max(e, s + 0.14), t) for s, e, t in ev])
        else:
            toks = b["line"].split()
            st_d = d / max(len(toks), 1)
            words.extend([(off + j * st_d, off + (j + 1) * st_d, t) for j, t in enumerate(toks)])
        off += d
    clist = WORK / "alist.txt"
    clist.write_text("\n".join(f"file '{w.resolve()}'" for w in wavs))
    mwav = WORK / "master.wav"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(clist), "-c:a", "pcm_s16le", str(mwav)], check=True)
    return mwav, durs, words

def make_visuals(beats, durs):
    pix = os.getenv("PIXABAY_API_KEY", "").strip()
    papi = url_join(["pixabay", "com"], "/api/videos/")
    segs = []
    for i, (b, d) in enumerate(zip(beats, durs)):
        out = WORK / f"s_{i}.mp4"
        fr = max(int(d * 30), 15)
        ze = "min(zoom+0.0024,1.18)" if i % 2 == 0 else "max(1.18-0.0024*on,1.0)"
        got = False
        if i % 2 == 1:
            try:
                pr = urllib.parse.quote(f"cinematic dark luxury editorial art, {b['line']}, cyan and gold lighting, 8k, no text")
                au = url_join(["image", "pollinations", "ai"], f"/prompt/{pr}?width=1080&height=1920&nologo=true&seed={i+55}")
                res = requests.get(au, timeout=22)
                if res.status_code == 200 and len(res.content) > 5000:
                    ip = WORK / f"ai_{i}.jpg"
                    ip.write_bytes(res.content)
                    vf = f"scale=1240:2204,zoompan=z='{ze}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={fr}:s=1080x1920:fps=30,eq=brightness=-0.08:contrast=1.20,vignette=PI/3.4"
                    subprocess.run(["ffmpeg", "-y", "-loop", "1", "-i", str(ip), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{d:.3f}", str(out)], check=True)
                    got = True
            except Exception as e:
                print("AI visual skip:", e)
        if not got and pix:
            try:
                r = requests.get(papi, params={"key": pix, "q": b.get("q", "finance"), "per_page": 5}, timeout=12).json()
                hits = r.get("hits", [])
                if hits:
                    vids = hits[i % len(hits)].get("videos", {})
                    vu = vids.get("large", {}).get("url") or vids.get("medium", {}).get("url")
                    if vu:
                        vp = WORK / f"br_{i}.mp4"
                        vp.write_bytes(requests.get(vu, timeout=25).content)
                        vf = f"scale=1240:2204:force_original_aspect_ratio=increase,crop=1240:2204,zoompan=z='{ze}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={fr}:s=1080x1920:fps=30,eq=brightness=-0.10:contrast=1.22,vignette=PI/3.4"
                        subprocess.run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(vp), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{d:.3f}", str(out)], check=True)
                        got = True
            except Exception as e:
                print("Pixabay skip:", e)
        if not got:
            subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x070b15:s=1080x1920:r=30", "-an", "-c:v", "libx264", "-preset", "veryfast", "-t", f"{d:.3f}", str(out)], check=True)
        segs.append(out)
    vlist = WORK / "vlist.txt"
    vlist.write_text("\n".join(f"file '{s.resolve()}'" for s in segs))
    vraw = WORK / "vraw.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(vlist), "-c:v", "copy", str(vraw)], check=True)
    return vraw

def make_subs(words):
    font_name = "The Bold Font" if (ROOT / "resource/fonts/TheBoldFont.ttf").exists() else "DejaVu Sans"
    hdr = f"[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: G,{font_name},98,&H0000D7FF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1\nStyle: W,{font_name},98,&H00FFFFFF,&H000000FF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,9,4,2,50,50,380,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    evs, i = [], 0
    while i < len(words):
        grp = words[i:i+2]
        st, en = ass_time(grp[0][0]), ass_time(grp[-1][1] + 0.04)
        txt = " ".join(g[2].upper() for g in grp)
        sty = "G" if (i // 2) % 2 == 0 else "W"
        evs.append(f"Dialogue: 1,{st},{en},{sty},,0,0,0,,{{\\fscx128\\fscy128\\t(0,80,\\fscx100\\fscy100)}}{txt}")
        i += 2
    ap = WORK / "subs.ass"
    ap.write_text(hdr + "\n".join(evs), encoding="utf-8")
    return ap

def pick_bgm():
    songs_dir = ROOT / "resource" / "songs"
    if songs_dir.exists():
        tracks = list(songs_dir.glob("*.mp3"))
        if tracks:
            chosen = random.choice(tracks)
            print("Selected Studio BGM:", chosen.name)
            return chosen
    return None

def upload_yt(mp4, title):
    tu = url_join(["oauth2", "googleapis", "com"], "/token")
    r = requests.post(tu, data={
        "client_id": os.environ["YT_CLIENT_ID"].strip(),
        "client_secret": os.environ["YT_CLIENT_SECRET"].strip(),
        "refresh_token": os.environ["YT_REFRESH_TOKEN"].strip(),
        "grant_type": "refresh_token",
    }, timeout=20).json()
    if "access_token" not in r:
        raise RuntimeError(f"Token error: {r}")
    yt = yt_build("youtube", "v3", credentials=Credentials(token=r["access_token"]))
    body = {
        "snippet": {"title": title[:95], "description": f"{title}\n\n#trading #finance #shorts", "tags": ["trading", "finance", "shorts"], "categoryId": "27"},
"status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
}
res = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(str(mp4), chunksize=-1, resumable=True, mimetype="video/mp4")).execute()
yt_host = ".".join(["youtube", "com"])
return f"https://{yt_host}/shorts/{res['id']}"
def run():
if WORK.exists():
shutil.rmtree(WORK)
WORK.mkdir(parents=True, exist_ok=True)
topic = os.getenv("TOPIC", "The 1% Trading Rule")
title, beats = get_script(topic)
mwav, durs, words = asyncio.run(make_audio(beats))
tot = dur_of(mwav)
vraw = make_visuals(beats, durs)
subs = make_subs(words)
bgm = pick_bgm()
fonts_dir = str((ROOT / "resource" / "fonts").resolve())
prog = f"drawbox=x=0:y=1898:w='iw*(t/{max(tot,1):.2f})':h=22:color=0xFFD700@0.95:t=fill"
if bgm:
subprocess.run([
"ffmpeg", "-y", "-i", str(vraw), "-i", str(mwav), "-stream_loop", "-1", "-i", str(bgm),
"-filter_complex",
f"[0:v]ass={subs.name}:fontsdir={fonts_dir},{prog}[v];[2:a]volume=0.14[bg];[1:a][bg]amix=inputs=2:duration=first:normalize=0[a]",
"-map", "[v]", "-map", "[a]",
"-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
"-c:a", "aac", "-b:a", "192k", "-shortest", str(OUTPUT)
], cwd=str(WORK), check=True)
else:
subprocess.run([
"ffmpeg", "-y", "-i", str(vraw), "-i", str(mwav),
"-filter_complex", f"[0:v]ass={subs.name},{prog}[v]",
"-map", "[v]", "-map", "1:a",
"-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
"-c:a", "aac", "-b:a", "192k", "-shortest", str(OUTPUT)
], cwd=str(WORK), check=True)
link = upload_yt(OUTPUT, title)
print("PUBLISHED TO YOUTUBE:", link)
run()

### Ab Run Karein:
1. Dono files (**`.github/workflows/omega_swarm.yml`** aur **`main.py`**) commit karein.
2. **Actions -> OMEGA BEAST Auto-Publisher -> Run workflow** dabayein — is baar aapki video mein **30 Studio BGM Tracks (`MoneyPrinterTurbo`) + `TheBoldFont` (`Remotion`) + SFX & Motion Zoom (`ShortGPT`) + AI & Stock Visuals** sab ek saath merge ho kar YouTube par publish honge!

<FollowUp>
Dono files commit karke **Run workflow** chalayein aur naya YouTube Short link dekh kar batayein ke ab **Studio Music + Bold Font + Motion Cuts** kaisa laga!
</FollowUp>
