from __future__ import annotations

import argparse
import logging
import sys

from omega_beast.pipeline import build_video


def main() -> int:
    parser = argparse.ArgumentParser(description="OMEGA BEAST — free-first YouTube video automation")
    parser.add_argument("--topic", default=None, help="Optional topic; omit to select a trend automatically")
    parser.add_argument("--format", choices=("short", "long"), default=None, help="Video format (default: OMEGA_FORMAT or short)")
    parser.add_argument("--no-upload", action="store_true", help="Render locally without uploading")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        output = build_video(topic=args.topic, video_format=args.format, skip_upload=args.no_upload)
        logging.getLogger("omega_beast").info("SUCCESS: %s", output)
        return 0
    except KeyboardInterrupt:
        logging.getLogger("omega_beast").error("Interrupted by user")
        return 130
    except Exception:
        logging.getLogger("omega_beast").exception("OMEGA BEAST pipeline failed; inspect logs and work/ artifacts")
        return 1


if __name__ == "__main__":
    sys.exit(main())
