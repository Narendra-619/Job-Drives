"""CLI entrypoint for the personal job & recruitment drive monitoring agent."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import GEMINI_MODEL, TELEGRAM_DRY_RUN
from src.graph import build_graph
from src.storage import DRIVES_FILE, JOBS_FILE, load_json
from src.telegram_notifier import build_daily_summary_alert, dispatch_alerts

DEFAULT_DRIVE_COMPANIES = ["TCS", "Infosys", "Wipro", "Cognizant", "Accenture"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the job & recruitment drive monitor.")
    parser.add_argument(
        "--mode",
        choices=["all", "drives", "jobs", "digest", "test-telegram"],
        default="drives",
        help="Which stage/flow to execute.",
    )
    parser.add_argument(
        "--companies",
        type=str,
        default=",".join(DEFAULT_DRIVE_COMPANIES),
        help="Comma-separated company names to monitor for drives/news.",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    if args.mode == "test-telegram":
        drives = load_json(DRIVES_FILE, [])
        jobs = load_json(JOBS_FILE, [])
        summary = build_daily_summary_alert(jobs, drives, [])
        sent = dispatch_alerts([summary], dry_run=TELEGRAM_DRY_RUN)
        print(f"Telegram test complete. Sent={sent} (dry_run={TELEGRAM_DRY_RUN})")
        return

    companies = [c.strip() for c in args.companies.split(",") if c.strip()]
    print(f"Running agent: mode={args.mode}, model={GEMINI_MODEL}, companies={companies}")

    app = build_graph()
    result = app.invoke(
        {
            "mode": args.mode,
            "target_companies": companies,
            "errors": [],
        }
    )

    print("\n=== RUN SUMMARY ===")
    print(f"Raw news collected   : {len(result.get('raw_news', []))}")
    print(f"Filtered news        : {len(result.get('filtered_news', []))}")
    print(f"Gemini calls used    : {result.get('llm_calls_used', 0)}")
    print(f"New drives saved     : {len(result.get('new_drives', []))}")
    print(f"Changed drives       : {len(result.get('changed_drives', []))}")
    print(f"New jobs saved       : {len(result.get('new_jobs', []))}")
    print(f"Alerts generated     : {len(result.get('pending_alerts', []))}")
    errors = result.get("errors", [])
    if errors:
        print(f"Logged errors ({len(errors)}):")
        for err in errors[:10]:
            print(f"  - {err}")


if __name__ == "__main__":
    main()
