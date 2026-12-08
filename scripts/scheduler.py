import argparse
from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.divar_auto_data.main import run_pipeline
from src.divar_auto_data.observability.logging_config import configure_logging, get_logger
from src.divar_auto_data.observability.monitoring import get_pipeline_health_report

logger = get_logger(__name__)


def run_once(storage_backend: str | None = None) -> bool:
    """Execute one pipeline cycle and evaluate health status."""
    try:
        run_pipeline(storage_backend=storage_backend)
        if (storage_backend or "postgres") in {"postgres", "both"}:
            report = get_pipeline_health_report()
            logger.info(
                "Scheduled health check finished",
                extra={"event": "scheduler_health_check", "healthy": report["healthy"]},
            )
            return report["healthy"]
        return True
    except Exception as exc:
        logger.exception(
            "Scheduled pipeline execution failed",
            extra={"event": "scheduler_run_failed", "error": str(exc)},
        )
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Divar Auto Data pipeline on a schedule.")
    parser.add_argument(
        "--interval-minutes",
        type=int,
        default=360,
        help="Wait time between runs in minutes (default: 360 = 6 hours).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single cycle and exit.",
    )
    parser.add_argument(
        "--storage-backend",
        choices=["postgres", "csv", "both"],
        default=None,
        help="Override STORAGE_BACKEND.",
    )
    args = parser.parse_args()

    configure_logging()

    if args.once:
        return 0 if run_once(storage_backend=args.storage_backend) else 1

    interval_seconds = max(60, args.interval_minutes * 60)
    logger.info(
        "Starting continuous pipeline scheduler",
        extra={"event": "scheduler_start", "interval_minutes": args.interval_minutes},
    )

    try:
        while True:
            run_once(storage_backend=args.storage_backend)
            logger.info(
                "Sleeping until next scheduled run",
                extra={"event": "scheduler_sleep", "seconds": interval_seconds},
            )
            time.sleep(interval_seconds)
    except KeyboardInterrupt:
        logger.info("Scheduler stopped by user", extra={"event": "scheduler_stopped"})
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
