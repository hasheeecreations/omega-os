# OMEGA BEAST v3 — Autonomous Documentary + Shorts Factory

OMEGA BEAST v3 is a free-first, GitHub Actions-driven video factory. Each daily run plans up to ten unique trend-led topics. Each successful production job creates one 18–22 minute documentary and five approximately 45-second companion Shorts, uploads the parent first, and schedules the six-video group in a timezone-aware evening window.

The workflow is designed for a **public GitHub repository using standard GitHub-hosted runners**. It uses local Ollama for keyless script generation, Edge neural TTS, keyless public-media discovery, Pillow and FFmpeg. Groq/Gemini free-tier credentials are optional fallbacks, never paid dependencies.

## What the daily factory does

1. Trend Radar reads Google Trends RSS, public Reddit JSON feeds and a best-effort public YouTube Trending page scrape.
2. history/published_topics.json rejects exact and near-duplicate topics. The plan fails closed if it cannot find ten sufficiently distinct topics; it does not invent trend signals or silently repeat old topics.
3. Ten GitHub Actions matrix workers run in parallel. Each worker uses local Ollama first, then optional free Groq/Gemini fallbacks.
4. script_architect.py produces ten deep-dive chapters of at least 300 words each, optimizes three opening-hook variants, validates a 3,400+ word script and extracts five non-overlapping moments from that exact narration.
5. edge-tts creates neural narration and requests native WordBoundary metadata. The timestamp manifest records whether native boundaries were available.
6. media_forge.py divides narration into micro-chapters, downloads permissively licensed public media where available, creates original fallback graphics otherwise, and renders micro-chapters in a bounded ProcessPoolExecutor.
7. Matching H.264 micro-chapter files are joined with FFmpeg's concat demuxer and -c:v copy; voice/music are muxed without re-encoding the joined video stream.
8. thumbnail_engine.py generates three visual 1280×720 Pillow thumbnail variants for each parent documentary and chooses one for the upload. The YouTube Data API cannot run a creator-side thumbnail split test, so the other variants are retained for manual comparison in Studio.
9. omni_uploader.py uploads the long video first, creates a series playlist, sets the parent thumbnail, then uploads five Shorts with the parent URL in the first line of the description and in each top-level comment.
10. A single finalizer merges successful job results and commits the topic-memory JSON once. Matrix workers never race to commit the same file.

## One-time GitHub setup

Open your repository:

**Settings → Secrets and variables → Actions → New repository secret**

### Required for YouTube publishing

Recommended single secret:

**YOUTUBE_TOKEN_POOL_JSON**

Set its value to a JSON array. A one-channel setup requires one profile:

    [
      {
        "name": "main-channel",
        "project_id": "your-google-cloud-project-id",
        "client_id": "your-oauth-client-id.apps.googleusercontent.com",
        "client_secret": "your-oauth-client-secret",
        "refresh_token": "your-youtube-refresh-token",
        "channel_id": "UCxxxxxxxxxxxxxxxxxxxxxx",
        "approved": true
      }
    ]

This secret contains credentials; never put its contents in a committed JSON file or log. The .gitignore excludes local tokens/, .env and token files.

For a one-profile setup, the existing secrets are also supported as a fallback:
- YT_CLIENT_ID
- YT_CLIENT_SECRET
- YT_REFRESH_TOKEN

The OAuth refresh token must authorize video uploads, playlists, thumbnails and comment creation. Re-authorize with the YouTube upload and youtube.force-ssl scopes when required by your OAuth client.

### Optional free-tier model keys

- GROQ_API_KEY
- GEMINI_API_KEY

These are fallbacks only. The Actions workflow starts local Ollama and pulls qwen2.5:3b, so a paid LLM key is not required. Public free-tier model endpoints have their own rate limits and availability.

### No paid stock keys required

Visuals use public Openverse, Wikimedia Commons and Internet Archive endpoints. The downloader filters for explicit CC0/public-domain/CC-BY/CC-BY-SA-style metadata and skips non-commercial/no-derivatives media. Attribution entries are placed in the generated metadata. When no suitable source is available, an original abstract fallback image is rendered.

## Run the factory

1. Merge the v3 pull request into the default branch.
2. Check that GitHub Actions is enabled for the repository.
3. Verify YOUTUBE_TOKEN_POOL_JSON or the three fallback YT_* secrets.
4. Open **Actions → OMEGA BEAST v3 — 10 Long + 50 Shorts Daily Factory**.
5. Use **Run workflow** for a manual run; choose an IANA timezone such as America/New_York, Europe/London or America/Toronto.
6. The scheduled workflow runs daily at 12:00 UTC.

The workflow uses a 10-entry matrix: job indexes 1 through 10. Each job writes a compact factory_result.json artifact. The finalizer downloads these artifacts and writes history/published_topics.json once.

## Peak-time scheduler

The default zone is America/New_York, which follows daylight-saving changes automatically. The target window is 17:00–23:00 local time:
- Long documentaries are spaced every 36 minutes (17:00, 17:36, 18:12, …, 22:24).
- Each parent's five Shorts follow at +6, +12, +18, +24 and +30 minutes. This creates 60 non-overlapping release slots six minutes apart from 17:00 through 22:54.
- YouTube receives UTC ISO-8601 publishAt timestamps. The upload status is set to private, because the YouTube API only accepts publishAt for private videos that have never been published.

publishAt is a scheduled publication time, not a guaranteed viewer-traffic result. Test your channel's own analytics and change the timezone/workflow input when your audience data suggests a different window.

## YouTube quota: current model and safe limits

Google's current YouTube Data API documentation separates videos.insert into a dedicated default bucket of **100 inserts/day**, at one unit per insert. Other endpoints share a **10,000-unit/day** bucket. Under the present workflow, a complete 10-long/50-Short run uses:

| Operation | Calls/day | Units/call | Approx. units |
|---|---:|---:|---:|
| videos.insert | 60 | Separate bucket | 60 of 100 |
| playlists.insert | 10 | 50 | 500 |
| playlistItems.insert | 60 | 50 | 3,000 |
| commentThreads.insert | 60 | 50 | 3,000 |
| thumbnails.set | 10 | 50 | 500 |
| videos.list processing checks (up to 30 per parent) | up to 300 | 1 | up to 300 |
| channels.list identity check (one per job) | 10 | 1 | 10 |
| **Other-endpoint subtotal** | | | **up to 7,310 of 10,000** |

This leaves an approximate 2,690-unit buffer for retries and ancillary calls at the maximum thumbnail-processing poll count. It is a budget estimate, not a guarantee: inspect the Google Cloud Console quota page and the current official quota calculator before increasing volume. Daily quota resets at midnight Pacific Time.

quota_rotator.py does not switch credentials after quotaExceeded to bypass a quota limit. It stops/defer-fails that upload. If a token pool contains multiple profiles, each must explicitly be approved and target a different, identified channel; jobs are assigned deterministically across those channels. A one-channel daily run is designed to fit the currently documented default quotas without quota evasion.

## Parent-to-Short funnel: what is and is not supported

Each Short receives:
- The exact parent documentary URL as the first line of its description.
- A top-level comment containing the parent URL and series playlist.
- A series playlist entry after the parent video.
- Related topic tags.

The YouTube Data API resource does not expose a writable relatedVideo property that forces a Short to recommend a particular long-form video. The playlist and direct links are legitimate navigation paths, not an algorithmic guarantee.

The YouTube Data API can create a top-level comment but cannot pin it. The workflow posts the comment; manually pin it in YouTube Studio if you need it pinned.

## Rendering and performance boundaries

- Each documentary is validated against a 3,400-word default minimum and an 18–22 minute actual TTS duration. If the LLM under-delivers, the job fails rather than publishing padded filler.
- The renderer uses bounded parallel chapter jobs (default four workers) on a standard ubuntu-latest runner. H.264 chapter clips use matching encoding parameters and are joined with -c:v copy.
- The process avoids holding an entire long-form composite in Python memory. It still performs substantial CPU, image-download, Edge TTS and FFmpeg work.
- A guaranteed 20-minute 1080p render in under three minutes is not realistic to promise on a four-CPU hosted runner. Benchmark your own topics and adjust OMEGA_RENDER_WORKERS, OMEGA_FFMPEG_PRESET and the workflow timeout.
- Standard GitHub-hosted runners are currently free for public repositories, but network availability, concurrency limits, runner policies and external service rate limits still apply.

## Environment variables

Common optional settings:
- OMEGA_REGION — Google Trends region, default US.
- OMEGA_NICHE — channel subject area.
- OMEGA_SUBREDDITS — comma-separated public Reddit feeds.
- OMEGA_PUBLISH_TIMEZONE — IANA timezone.
- OMEGA_VOICE — Edge neural voice, default en-US-AndrewNeural.
- OMEGA_LONG_VOICE_RATE — default +8%.
- OMEGA_SHORT_VOICE_RATE — default +10%.
- OMEGA_RENDER_WORKERS — default 4, clamped by the editor to four workers.
- OMEGA_FFMPEG_PRESET — default veryfast.
- OMEGA_MIN_LONG_WORDS — default 3400.

## Local commands

Install Python 3.11+, FFmpeg, fonts and requirements:

    python -m pip install -r requirements.txt

Create a ten-topic trend plan:

    python factory_orchestrator.py plan --output factory-plan/plan.json --count 10

Run one plan entry (requires local Ollama or optional free-tier model credentials):

    python factory_orchestrator.py job --job-index 1 --plan factory-plan/plan.json --output-root output

Merge completed result JSON files into topic memory:

    python factory_orchestrator.py finalize --results-dir factory-results --history-file history/published_topics.json

Run unit tests:

    python -m unittest discover -s tests -v

## Operational and editorial safeguards

- Trending feeds can contain misleading, sensitive or low-quality topics. Review your niche, excluded topics and source selection before enabling unattended publication.
- A trend headline is a topic signal, not proof. The script prompt prohibits fabricated statistics and quotes; verify high-impact claims before publication.
- Public-media license metadata can be incomplete or stale. Review attribution and source license before monetizing.
- Edge TTS and public data sources require outbound network access and can rate-limit or change.
- No software can guarantee virality, retention, CTR or recommendation traffic. This system automates production mechanics; audience response must be measured from YouTube Analytics.
- The system intentionally fails closed on fewer than ten unique trends, insufficient script word count, wrong narration duration, missing Shorts, or API quota errors.


## Official platform references

- YouTube Data API quota calculator and method costs: https://developers.google.com/youtube/v3/determine_quota_cost
- YouTube video resource, including scheduled publish status: https://developers.google.com/youtube/v3/docs/videos
- YouTube playlist items resource: https://developers.google.com/youtube/v3/docs/playlistItems
- GitHub-hosted runner specifications: https://docs.github.com/en/actions/reference/runners/github-hosted-runners
