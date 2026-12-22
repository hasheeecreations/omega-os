from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from omega_beast.pipeline import build_video


NICHE_PROFILES = {
    "tech_ai", "finance_wealth", "dark_psychology",
    "history_mysteries", "space_science", "true_crime",
}


def _select_niche(value: str | None) -> None:
    if not value or value == "auto_rotate":
        os.environ["OMEGA_NICHE_MODE"] = "auto_rotate"
        return
    if value in NICHE_PROFILES:
        os.environ["OMEGA_NICHE_MODE"] = value
        return
    os.environ["OMEGA_NICHE_MODE"] = "custom"
    os.environ["OMEGA_CUSTOM_NICHE"] = value


def main() -> int:
    parser = argparse.ArgumentParser(description="OMEGA-OS APEX V4 — Universal Multi-Niche Content Engine")
    parser.add_argument("--topic", default=None, help="Optional topic override for the legacy single-video pipeline")
    parser.add_argument("--niche", default="auto_rotate",
                        help="Built-in profile ID or any custom niche string")
    parser.add_argument("--mode", choices=("single_bundle", "plan", "short", "long"),
                        default="single_bundle",
                        help="single_bundle creates one Long + five linked Shorts; plan creates a daily plan")
    parser.add_argument("--no-upload", action="store_true", help="Render and audit without YouTube publishing")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        _select_niche(args.niche)
        if args.mode in {"single_bundle", "plan"}:
            from omega_beast.factory_orchestrator import create_plan, run_factory_job
            plan_path = Path("work") / "apex_cli" / "plan.json"
            count = 1 if args.mode == "single_bundle" else 10
            create_plan(plan_path, count=count)
            if args.mode == "plan":
                logging.getLogger("omega_beast.apex").info("SUCCESS: plan created at %s", plan_path)
                return 0
            output = run_factory_job(
                job_index=1,
                plan_path=plan_path,
                output_root=Path("output") / "apex_cli",
                skip_upload=args.no_upload,
            )
            logging.getLogger("omega_beast.apex").info("SUCCESS: %s", output)
            return 0

        video_format = "long" if args.mode == "long" else "short"
        output = build_video(topic=args.topic, video_format=video_format, skip_upload=args.no_upload)
        logging.getLogger("omega_beast").info("SUCCESS: %s", output)
        return 0
    except KeyboardInterrupt:
        logging.getLogger("omega_beast").error("Interrupted by user")
        return 130
    except Exception:
        logging.getLogger("omega_beast").exception("OMEGA-OS APEX pipeline failed; inspect work/checkpoints")
        return 1


if __name__ == "__main__":
    sys.exit(main())
