from pathlib import Path
import sys
import time

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.divar_auto_data.main import DATA_ROOT, load_raw_csv_dataframe, process_raw_data_postgres
from src.divar_auto_data.storage.postgres_storage import (
    finish_pipeline_run,
    get_connection,
    init_schema,
    save_raw_listings_postgres,
    start_pipeline_run,
)


def backfill_csv_to_postgres(data_root: Path = DATA_ROOT) -> tuple[int, int, int]:
    """Load existing raw partitioned CSVs into PostgreSQL raw_listings, listings, and history."""
    raw_df = load_raw_csv_dataframe(data_root)
    if raw_df.empty:
        print("No existing raw CSV records found to backfill.")
        return 0, 0, 0

    records = raw_df.to_dict(orient="records")
    start_ts = time.monotonic()

    with get_connection() as conn:
        init_schema(conn=conn)
        run_id = start_pipeline_run(conn=conn)
        try:
            raw_count = save_raw_listings_postgres(records, conn=conn)
            processed_count, history_count = process_raw_data_postgres(conn=conn)
            finish_pipeline_run(
                run_id=run_id,
                status="success",
                duration_ms=int((time.monotonic() - start_ts) * 1000),
                posts_collected=len(records),
                raw_records_saved=raw_count,
                processed_records_saved=processed_count,
                price_changes_recorded=history_count,
                notes="CSV backfill",
                conn=conn,
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            finish_pipeline_run(
                run_id=run_id,
                status="failed",
                duration_ms=int((time.monotonic() - start_ts) * 1000),
                error_message=str(exc)[:1000],
                notes="CSV backfill failed",
                conn=conn,
            )
            conn.commit()
            raise

    print(
        f"Backfill complete: raw={raw_count}, processed={processed_count}, price_history={history_count}"
    )
    return raw_count, processed_count, history_count


if __name__ == "__main__":
    backfill_csv_to_postgres()
