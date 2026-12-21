name: OMEGA YouTube Auto-Publisher
on:
  schedule:
    - cron: "0 */6 * * *"
  workflow_dispatch:
    inputs:
      topic:
        description: "Video Topic"
        default: "The 1% Trading Rule"

jobs:
  produce_and_upload:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - run: sudo apt-get update && sudo apt-get install -y ffmpeg
      - uses: actions/setup-python@v5
        with:
          python-version: "3.10"
      - run: pip install -r requirements.txt
      - env:
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
          YT_CLIENT_ID: ${{ secrets.YT_CLIENT_ID }}
          YT_CLIENT_SECRET: ${{ secrets.YT_CLIENT_SECRET }}
          YT_REFRESH_TOKEN: ${{ secrets.YT_REFRESH_TOKEN }}
          PIXABAY_API_KEY: ${{ secrets.PIXABAY_API_KEY }}
          TOPIC: ${{ github.event.inputs.topic || 'The 1% Trading Rule' }}
        run: |
          python - << 'EOF'
          import os, json, asyncio, requests
          from app import render_and_publish

          gem_key = os.environ["GEMINI_API_KEY"].strip()
          topic = os.environ["TOPIC"]
          gem_host = ".".join(["generativelanguage", "googleapis", "com"])
          gem_url = f"https://{gem_host}/v1beta/models/gemini-2.5-flash:generateContent?key={gem_key}"
          prompt = f'Return strict JSON with keys "title" (under 70 chars with #shorts), "script" (45-word punchy spoken finance/trading script, no emojis), and "visual_query" (2-word stock video search query). Topic: {topic}'
          res = requests.post(gem_url, json={"contents": [{"parts": [{"text": prompt}]}]}).json()
          raw = res["candidates"][0]["content"]["parts"][0]["text"]
          clean = raw.replace("```json", "").replace("```", "").strip()
          data = json.loads(clean)
          yt_url = asyncio.run(render_and_publish(data))
          print("PUBLISHED TO YOUTUBE:", yt_url)
          EOF
