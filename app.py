import os, asyncio, requests, edge_tts, math
import numpy as np
from flask import Flask, request, jsonify
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from moviepy.editor import (
    VideoFileClip, AudioFileClip, ImageClip, CompositeVideoClip,
    concatenate_videoclips, CompositeAudioClip
)
from moviepy.audio.AudioClip import AudioArrayClip
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

app = Flask(__name__)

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

def make_subtitle_frame(text, highlight=False):
    W, H = 1080, 1920
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 78)
    except Exception:
        font = ImageFont.load_default()

    words = text.upper().split()
    lines, cur = [], []
    for w in words:
        cur.append(w)
        if len(" ".join(cur)) > 16:
            lines.append(" ".join(cur))
            cur = []
    if cur:
        lines.append(" ".join(cur))

    block = "\n".join(lines[:3])
    bbox = draw.multiline_textbbox((0, 0), block, font=font, spacing=16, align="center")
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x, y = (W - tw) // 2, (H - th) // 2 + 80

    # Dark pill backdrop for crisp readability
    pad = 36
    draw.rounded_rectangle(
        [x - pad, y - pad, x + tw + pad, y + th + pad],
        radius=28,
        fill=(5, 8, 15, 195),
        outline=(0, 245, 212, 220) if highlight else (255, 215, 0, 220),
        width=5,
    )
    color = (0, 245, 212, 255) if highlight else (255, 230, 0, 255)
    draw.multiline_text(
        (x, y), block, font=font, fill=color, spacing=16, align="center",
        stroke_width=4, stroke_fill=(0, 0, 0, 255)
    )
    return np.array(img)

def make_dynamic_bg(idx, dur):
    # Generates sleek animated cyber-chart / luxury dark motion frame if stock clip unavailable
    W, H = 1080, 1920
    palettes = [
        ((8, 14, 28), (0, 245, 212)),
        ((18, 10, 28), (255, 195, 0)),
        ((8, 22, 20), (0, 190, 255)),
        ((22, 12, 16), (255, 75, 110)),
    ]
    bg_col, accent = palettes[idx % len(palettes)]
    img = Image.new("RGB", (W, H), bg_col)
    draw = ImageDraw.Draw(img)

    # Subtle grid
    for gx in range(0, W, 90):
        draw.line([(gx, 0), (gx, H)], fill=(25, 35, 55), width=2)
    for gy in range(0, H, 90):
        draw.line([(0, gy), (W, gy)], fill=(25, 35, 55), width=2)

    # Simulated glowing candlestick / trend wave
    pts = []
    for step in range(14):
        px = 80 + step * 72
        py = int(1350 - (step * 45) + math.sin(step + idx) * 140)
        pts.append((px, py))
        draw.rectangle([px - 14, py - 45, px + 14, py + 45], fill=accent)
    draw.line(pts, fill=(255, 255, 255), width=6)

    path = f"dyn_bg_{idx}.png"
    img.save(path)
    # Smooth zoom-in motion (Ken Burns effect)
    return ImageClip(path).set_duration(dur).resize(lambda t: 1.0 + 0.08 * (t / max(dur, 0.1)))

def make_dark_bgm(duration):
    sr = 44100
    def make_frame(t):
        # Deep 65Hz sub-bass pulse + subtle rhythm
        pulse = 0.5 + 0.5 * np.sin(2 * np.pi * 2.0 * t)
        wave = 0.045 * pulse * np.sin(2 * np.pi * 65.0 * t)
        return np.column_stack([wave, wave])
    return AudioArrayClip(make_frame, fps=sr).set_duration(duration)

async def render_and_publish(data):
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

    # Fetch up to 7 real vertical stock videos from Pixabay
    stock_paths = []
    pix_key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if pix_key:
        pix_api = build_url(["pixabay", "com"], "/api/videos/")
        for i, b in enumerate(beats):
            try:
                p_res = requests.get(
                    pix_api,
                    params={"key": pix_key, "q": b.get("query", "finance chart"), "per_page": 3},
                    timeout=12,
                ).json()
                hits = p_res.get("hits", [])
                if hits:
                    v_url = hits[i % len(hits)].get("videos", {}).get("medium", {}).get("url")
                    if v_url:
                        vp = f"stock_{i}.mp4"
                        with open(vp, "wb") as f:
                            f.write(requests.get(v_url, timeout=20).content)
                        stock_paths.append(vp)
            except Exception as e:
                print(f"Stock {i} skip:", e)

    scene_clips = []
    for idx, beat in enumerate(beats):
        line = beat["line"].strip()
        mp3 = f"beat_{idx}.mp3"
        await edge_tts.Communicate(line, "en-US-ChristopherNeural", rate="+14%").save(mp3)
        aud = AudioFileClip(mp3)
        dur = aud.duration + 0.12

        # Pick real stock video if available, else dynamic chart motion
        if stock_paths:
            sp = stock_paths[idx % len(stock_paths)]
            vc = VideoFileClip(sp).without_audio()
            # Crop/resize to 1080x1920 vertical
            vc = vc.resize(height=1920)
            if vc.w < 1080:
                vc = vc.resize(width=1080)
            vc = vc.crop(x_center=vc.w / 2, y_center=vc.h / 2, width=1080, height=1920)
            if vc.duration < dur:
                vc = vc.fx(lambda c: c.loop(duration=dur))
            bg = vc.subclip(0, dur)
        else:
            bg = make_dynamic_bg(idx, dur)

        sub_arr = make_subtitle_frame(line, highlight=(idx % 2 == 0))
        sub_clip = ImageClip(sub_arr).set_duration(dur)

        comp = CompositeVideoClip([bg, sub_clip], size=(1080, 1920)).set_duration(dur).set_audio(aud)
        scene_clips.append(comp)

    final_video = concatenate_videoclips(scene_clips, method="compose")
    bgm = make_dark_bgm(final_video.duration)
    final_audio = CompositeAudioClip([final_video.audio, bgm])
    final_video = final_video.set_audio(final_audio)

    final_video.write_videofile("out.mp4", fps=30, codec="libx264", audio_codec="aac", preset="veryfast")

    full_script = " ".join(b["line"] for b in beats)
    yt_url = upload_to_youtube(
        "out.mp4",
        title,
        f"{full_script}\n\n#trading #finance #bankrolltheory #investing #shorts",
        ["trading", "finance", "investing", "wealth", "shorts"],
    )
    return yt_url

@app.route("/produce", methods=["POST"])
def produce():
    try:
        data = request.json or {}
        yt_url = asyncio.run(render_and_publish(data))
        return jsonify({"ok": True, "youtube_url": yt_url})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/", methods=["GET"])
def home():
    return "OMEGA VIDEO FACTORY PRO ONLINE"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
