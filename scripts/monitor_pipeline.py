import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from config.settings import MONITOR_MAX_STALE_HOURS
from src.divar_auto_data.observability.monitoring import get_pipeline_health_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Divar Auto Data pipeline health.")
    parser.add_argument(
        "--max-stale-hours",
        type=int,
        default=MONITOR_MAX_STALE_HOURS,
        help="Maximum allowed hours since last successful run.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print health report as JSON.",
    )
    args = parser.parse_args()

    report = get_pipeline_health_report(max_stale_hours=args.max_stale_hours)

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print("=" * 50)
        print("PIPELINE HEALTH REPORT")
        print("=" * 50)
        print(f"Healthy: {report['healthy']}")
        print(f"Hours since last success: {report['hours_since_last_success']}")
        print(f"Inventory: {report['inventory']}")
        print(f"Price status breakdown: {report['price_status_breakdown']}")
        if report["latest_run"]:
            print(f"Latest run: #{report['latest_run']['id']} ({report['latest_run']['status']})")
        if report["issues"]:
            print("Issues:")
            for issue in report["issues"]:
                print(f"  - {issue}")

    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
