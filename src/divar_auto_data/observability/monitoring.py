from datetime import datetime, timezone

import psycopg

from config.settings import MONITOR_MAX_STALE_HOURS
from src.divar_auto_data.storage.postgres_storage import get_connection


def _to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def get_pipeline_health_report(
    max_stale_hours: int = MONITOR_MAX_STALE_HOURS,
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Inspect PostgreSQL tables and return a structured pipeline health and quality report."""
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    current_time = _to_utc(now) or datetime.now(timezone.utc)
    issues: list[str] = []

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    id, started_at, finished_at, status, duration_ms,
                    posts_collected, detail_failures,
                    raw_records_saved, processed_records_saved,
                    price_changes_recorded, error_message
                FROM pipeline_runs
                ORDER BY started_at DESC, id DESC
                LIMIT 1;
                """
            )
            latest_row = cur.fetchone()

            cur.execute(
                """
                SELECT
                    id, finished_at
                FROM pipeline_runs
                WHERE status = 'success'
                ORDER BY finished_at DESC NULLS LAST, id DESC
                LIMIT 1;
                """
            )
            last_success_row = cur.fetchone()

            cur.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM raw_listings),
                    (SELECT COUNT(*) FROM listings),
                    (SELECT COUNT(*) FROM listing_price_history),
                    (SELECT MAX(last_seen_at) FROM listings)
                """
            )
            inventory_row = cur.fetchone()

            cur.execute(
                """
                SELECT price_status, COUNT(*)
                FROM listings
                GROUP BY price_status
                ORDER BY COUNT(*) DESC;
                """
            )
            quality_rows = cur.fetchall()
    finally:
        if owns_conn:
            conn.close()

    latest_run = None
    if latest_row:
        latest_run = {
            "id": latest_row[0],
            "started_at": _to_utc(latest_row[1]),
            "finished_at": _to_utc(latest_row[2]),
            "status": latest_row[3],
            "duration_ms": latest_row[4],
            "posts_collected": latest_row[5],
            "detail_failures": latest_row[6],
            "raw_records_saved": latest_row[7],
            "processed_records_saved": latest_row[8],
            "price_changes_recorded": latest_row[9],
            "error_message": latest_row[10],
        }
        if latest_run["status"] == "failed":
            issues.append(f"Latest pipeline run #{latest_run['id']} failed.")
        elif latest_run["status"] == "running":
            issues.append(f"Pipeline run #{latest_run['id']} is still marked as running.")
    else:
        issues.append("No pipeline runs recorded yet.")

    last_success_at = _to_utc(last_success_row[1]) if last_success_row else None
    hours_since_success = None
    if last_success_at is not None:
        hours_since_success = round(
            (current_time - last_success_at).total_seconds() / 3600.0,
            2,
        )
        if hours_since_success > max_stale_hours:
            issues.append(
                f"Last successful run was {hours_since_success}h ago (threshold: {max_stale_hours}h)."
            )
    else:
        issues.append("No successful pipeline run recorded yet.")

    raw_count, listings_count, history_count, latest_listing_seen = inventory_row
    if listings_count == 0:
        issues.append("Listings table is empty.")

    return {
        "healthy": len(issues) == 0,
        "checked_at": current_time.isoformat(),
        "issues": issues,
        "latest_run": latest_run,
        "hours_since_last_success": hours_since_success,
        "inventory": {
            "raw_listings": int(raw_count),
            "listings": int(listings_count),
            "price_history_entries": int(history_count),
            "latest_listing_seen_at": (
                _to_utc(latest_listing_seen).isoformat() if latest_listing_seen else None
            ),
        },
        "price_status_breakdown": {status: int(count) for status, count in quality_rows},
    }
