    visuals = MultiRollVisualEngine(os.getenv("PIXABAY_API_KEY"))
    visuals.acquire(beats, ASSETS)

    motion = MotionGraphicsEngine()
    segments = motion.render_segments(beats, WORK)
    video_only = WORK / "video_only.mp4"
    concatenate_video_only(segments, video_only, WORK)

    captions = WORK / "captions.ass"
    HormoziKineticTextEngine().write(beats, captions)

    sfx_track = WORK / "sfx_bgm.wav"
    SoundDesignSFXEngine.build_track(beats, total_duration, sfx_track)

    final_mux(video_only, master_voice, sfx_track, captions, OUTPUT, total_duration)
    validate_output(OUTPUT)

    publisher = YouTubeAutoPublisher()
    if skip_upload:
        LOG.info("Upload skipped by command-line option.")
    elif publisher.enabled():
        try:
            url = publisher.upload(OUTPUT, topic)
            LOG.info("LIVE YOUTUBE SHORT: %s", url)
            (ROOT / "youtube_url.txt").write_text(url + "\n", encoding="utf-8")
        except Exception:
            LOG.exception("YouTube upload failed; rendered MP4 is preserved.")
            raise
    else:
        LOG.warning("YouTube credentials incomplete; video rendered locally, upload skipped.")
    return OUTPUT


def main() -> int:
    setup_logging()
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--topic", default=os.getenv("OMEGA_TOPIC", "Build better habits and protect your focus"))
    parser.add_argument("--no-upload", action="store_true", help="Render without uploading to YouTube")
    args = parser.parse_args()
    try:
        output = build(args.topic, skip_upload=args.no_upload)
        LOG.info("SUCCESS: %s", output)
        return 0
    except KeyboardInterrupt:
        LOG.error("Interrupted.")
        return 130
    except Exception:
        LOG.exception("OMEGA BEAST failed. Any completed render assets have been preserved.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
