import os, asyncio, requests, edge_tts
from flask import Flask, request, jsonify
from PIL import Image, ImageDraw
from moviepy.editor import VideoFileClip, AudioFileClip, ImageClip, concatenate_videoclips
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

app = Flask(__name__)

def build_url(host_parts, path=""):
    return "https://" + ".".join(host_parts) + path

def upload_to_youtube(file_path, title, description, tags):
    token_url = build_url(["oauth2", "googleapis", "com"], "/token")
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"].strip(),
        token_uri=token_url,
        client_id=os.environ["YT_CLIENT_ID"].strip(),
        client_secret=os.environ["YT_CLIENT_SECRET"].strip(),
    )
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
    script = data.get("script", "Smart money never chases green candles. Follow Bankroll Theory for daily setups.")
    query = data.get("visual_query", "stock market chart dark")
    title = data.get("title", "The 1% Trading Rule #shorts")

    # 1. Generate Neural Voiceover
    await edge_tts.Communicate(script, "en-US-ChristopherNeural", rate="+10%").save("voice.mp3")
    audio = AudioFileClip("voice.mp3")

    # 2. Fetch Vertical HD B-Roll from Pexels
    pexels_api = build_url(["api", "pexels", "com"], "/videos/search")
    headers = {"Authorization": os.environ["PEXELS_API_KEY"].strip()}
    clips = []
    try:
        p_res = requests.get(
            pexels_api,
            params={"query": query, "orientation": "portrait", "per_page": 3},
            headers=headers,
            timeout=15,
        ).json()
        for idx, vid in enumerate(p_res.get("videos", [])[:2]):
            files = sorted(vid.get("video_files", []), key=lambda x: x.get("width", 0))
            if not files:
                continue
            v_url = files[0]["link"]
            with open(f"bg_{idx}.mp4", "wb") as f:
                f.write(requests.get(v_url, timeout=25).content)
            c = VideoFileClip(f"bg_{idx}.mp4").without_audio().resize((1080, 1920))
            clips.append(c.subclip(0, min(c.duration, audio.duration / 2 + 1)))
    except Exception as e:
        print("Pexels fallback triggered:", e)

    # Fallback dark tactical frame if stock video unavailable
    if not clips:
        img = Image.new("RGB", (1080, 1920), (10, 14, 24))
        draw = ImageDraw.Draw(img)
        draw.rectangle([70, 720, 1010, 1200], outline=(0, 245, 212), width=6)
        img.save("fallback.png")
        clips.append(ImageClip("fallback.png").set_duration(audio.duration))

    final = concatenate_videoclips(clips, method="compose").subclip(0, audio.duration).set_audio(audio)
    final.write_videofile("out.mp4", fps=30, codec="libx264", audio_codec="aac", preset="ultrafast")

    # 3. Direct Upload to YouTube
    yt_url = upload_to_youtube(
        "out.mp4",
        title,
        f"{script}\n\n#finance #trading #wealth #shorts",
        ["trading", "finance", "investing", "shorts"],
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
    return "OMEGA VIDEO FACTORY ONLINE"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
