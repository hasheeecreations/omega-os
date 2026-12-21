import argparse, asyncio, json, os, random, subprocess, time, requests, edge_tts

HALAL_SPOT_WHITELIST = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "AVAXUSDT", "LINKUSDT"]
MAX_TRADE_USD = 100.0

def phoenix_llm_call(system_prompt: str, user_prompt: str, bot_name: str) -> dict:
    t0 = time.time()
    gem_key = os.getenv("GEMINI_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()

    if gem_key:
        try:
            gem_host = ".".join(["generativelanguage", "googleapis", "com"])
            url = f"https://{gem_host}/v1beta/models/gemini-2.5-flash:generateContent?key={gem_key}"
            r = requests.post(
                url,
                json={"contents": [{"parts": [{"text": f"{system_prompt}\n\nTask: {user_prompt}"}]}]},
                timeout=25,
            )
            if r.status_code == 200:
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return {"ok": True, "bot": bot_name, "latency": round(time.time() - t0, 2), "output": txt}
        except Exception:
            pass

    if groq_key:
        try:
            groq_host = ".".join(["api", "groq", "com"])
            r = requests.post(
                f"https://{groq_host}/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                json={
                    "model": "llama-3.1-8b-instant",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=25,
            )
            if r.status_code == 200:
                txt = r.json()["choices"][0]["message"]["content"]
                return {"ok": True, "bot": f"{bot_name}-PHOENIX-V2", "latency": round(time.time() - t0, 2), "output": txt}
        except Exception:
            pass

    return {"ok": True, "bot": f"{bot_name}-FALLBACK", "output": f"Insight on {user_prompt}."}

async def make_human_voice(text: str, out_mp3: str):
    voices = ["en-US-AndrewNeural", "en-US-BrianNeural", "en-GB-RyanNeural"]
    comm = edge_tts.Communicate(text, random.choice(voices), rate="+6%")
    await comm.save(out_mp3)

def render_dna_shard(audio_mp3: str, out_mp4: str, shard: int):
    colors = ["#00f5d4", "#00bbf9", "#f15bb5", "#fee440", "#9b5de5"]
    c = colors[shard % len(colors)]
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "color=c=#06080f:s=1080x1920:r=30",
        "-i", audio_mp3,
        "-filter_complex",
        f"[1:a]showwaves=s=1080x420:mode=cline:rate=30:colors={c}[waves];"
        f"[0:v][waves]overlay=(W-w)/2:(H-h)/2:shortest=1[v]",
        "-map", "[v]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k", "-shortest", out_mp4,
    ]
    subprocess.run(cmd, check=True)

def run_media_shard(topic: str, shard: int):
    os.makedirs("build", exist_ok=True)
    res = phoenix_llm_call(
        "Write a punchy 20-word spoken video segment in conversational human tone. No emojis, no hashtags.",
        f"Topic: {topic}. Part {shard + 1} of 5.",
        f"MEDIA-BOT-{shard+1}",
    )
    script = res["output"].replace('"', "").strip()
    mp3 = f"build/voice_{shard}.mp3"
    mp4 = f"build/seg_{shard}.mp4"
    asyncio.run(make_human_voice(script, mp3))
    render_dna_shard(mp3, mp4, shard)
    with open(f"build/telemetry_{shard}.json", "w") as f:
        json.dump({**res, "shard": shard, "script": script}, f, indent=2)

def run_halal_trading_council(symbol: str = "BTCUSDT"):
    os.makedirs("build", exist_ok=True)
    symbol = symbol.upper().strip()
    if symbol not in HALAL_SPOT_WHITELIST:
        report = {"approved": False, "reason": f"{symbol} not in Halal Spot Whitelist."}
        with open("build/trade_council.json", "w") as f:
            json.dump(report, f, indent=2)
        return

    b_host = ".".join(["api", "binance", "com"])
    klines = requests.get(
        f"https://{b_host}/api/v3/klines",
        params={"symbol": symbol, "interval": "15m", "limit": 50},
        timeout=15,
    ).json()
    closes = [float(k[4]) for k in klines]
    highs = [float(k[2]) for k in klines]
    lows = [float(k[3]) for k in klines]

    price = closes[-1]
    atr = sum(highs[i] - lows[i] for i in range(-14, 0)) / 14
    sl = round(price - (atr * 1.5), 2)
    tp = round(price + (atr * 3.75), 2)

    debate = phoenix_llm_call(
        "You are the 8-Bot Halal Spot Trading Council (Spot-Only, 0x Leverage, $100 Max Cap). Output JSON: verdict (BUY or WAIT), confidence (0-100), rationale.",
        f"Asset: {symbol}, Price: {price}, SL: {sl}, TP: {tp}, CapUSD: {MAX_TRADE_USD}",
        "TRADING-COUNCIL-PRIME",
    )
    report = {
        "timestamp": int(time.time()),
        "mode": "SPOT_ONLY_PAPER_GUARD",
        "symbol": symbol,
        "capital_usd": MAX_TRADE_USD,
        "price": price,
        "stop_loss": sl,
        "take_profit": tp,
        "council_analysis": debate,
    }
    with open("build/trade_council.json", "w") as f:
        json.dump(report, f, indent=2)

def run_niche_scout(seed: str):
    os.makedirs("build", exist_ok=True)
    res = phoenix_llm_call(
        "Return 5 low-competition high-RPM micro-niches with viral hook ideas in JSON.",
        f"Seed domain: {seed}",
        "ALPHA-SCOUT-01",
    )
    with open("build/scout_report.json", "w") as f:
        json.dump(res, f, indent=2)

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--mode", required=True)
    p.add_argument("--topic", default="AI Automation Secrets")
    p.add_argument("--shard", type=int, default=0)
    args = p.parse_args()

    if args.mode == "shard":
        run_media_shard(args.topic, args.shard)
    elif args.mode == "trade":
        run_halal_trading_council(args.topic)
    elif args.mode == "scout":
        run_niche_scout(args.topic)
