OMEGA BEAST v6.0
Headless YouTube Shorts generator for GitHub Actions (Python 3.10 + FFmpeg).
Repository layout
- app.py — complete modular pipeline implementation (engine classes).
- requirements.txt — minimal Python dependencies.
- .github/workflows/omega_swarm.yml — manual and six-hour scheduled workflow.
Required GitHub Actions secrets
Add these under Settings → Secrets and variables → Actions:
- GEMINI_API_KEY
- YT_CLIENT_ID
- YT_CLIENT_SECRET
- YT_REFRESH_TOKEN
- PIXABAY_API_KEY
If Gemini or Pixabay is unavailable, the app falls back to a built-in script and locally generated visuals. If YouTube credentials are absent, rendering still completes but upload is skipped.
Run locally
Install FFmpeg and DejaVu fonts, then:
python -m pip install -r requirements.txt
export GEMINI_API_KEY="..."
export PIXABAY_API_KEY="..."
python app.py --topic "The hidden cost of procrastination"
Render without upload:
python app.py --topic "The hidden cost of procrastination" --no-upload
Engineering notes
- Narration is synthesized beat-by-beat, mastered to 44.1 kHz stereo PCM, then appended as raw PCM frames into one master_voice.wav.
- Edge TTS WordBoundary offsets are converted from 100-nanosecond ticks to seconds and shifted by each mastered WAV segment's actual start time.
- Visual segments are concatenated video-only. The one master narration stream is mapped once during final muxing.
- SFX and a very low-level synthetic tonal bed are rendered to one continuous PCM track and mixed without amix normalization, so the voice is not automatically ducked.
- External providers can fail, rate-limit, or change behavior. The engine retries network requests and has fallbacks, but no third-party automation can promise literal zero crashes or exact acoustic millisecond alignment after arbitrary codec/network behavior.
- edge-tts WordBoundary events are speech alignment markers; final perceived alignment can vary slightly with encoder delay, playback decoding, and subtitle frame quantization (30 fps is one frame per 33.3 ms).
- YouTube's API may process uploads asynchronously. A returned Shorts URL identifies the uploaded video; it does not guarantee immediate public playback or Shorts classification.
