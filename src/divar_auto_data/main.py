import argparse
from pathlib import Path
import time

import pandas as pd

from config.settings import (
    MAX_PAGES,
    POLL_INTERVAL_SECONDS,
    STORAGE_BACKEND,
    TARGET_POSTS,
    VEHICLE_ORIGINS,
    WATCH_KNOWN_PAGE_STOP_THRESHOLD,
    build_search_payload,
)
from src.divar_auto_data.ingestion.details import get_all_details
from src.divar_auto_data.ingestion.search import get_all_posts
from src.divar_auto_data.observability.logging_config import (
    configure_logging,
    get_logger,
    set_log_run_id,
)
from src.divar_auto_data.storage.partitioned_csv_storage import (
    save_partitioned_posts,
)
from src.divar_auto_data.storage.postgres_storage import (
    finish_pipeline_run,
    get_connection,
    init_schema,
    load_known_listing_prices,
    load_raw_listings_df,
    save_processed_listings_postgres,
    save_raw_listings_postgres,
    start_pipeline_run,
    touch_listings_last_seen,
)
from src.divar_auto_data.storage.processed_storage import save_processed_data
from src.divar_auto_data.transformation.standardize import standardize_dataframe

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = PROJECT_ROOT / "data" / "raw" / "listings"

VALID_STORAGE_BACKENDS = {"postgres", "csv", "both"}
logger = get_logger(__name__)


def _resolve_backend(storage_backend: str | None) -> str:
    backend = (storage_backend or STORAGE_BACKEND).strip().lower()
    if backend not in VALID_STORAGE_BACKENDS:
        raise ValueError(
            f"Invalid STORAGE_BACKEND '{backend}'. Expected one of: {sorted(VALID_STORAGE_BACKENDS)}"
        )
    return backend


def _normalize_price_str(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text if text else None


def _split_posts_for_detail_fetch(
    posts: list[dict],
    known_prices: dict[str, str | None] | None,
    refresh_existing: bool = False,
) -> tuple[list[dict], list[str]]:
    """Split search posts into those needing detail fetch vs unchanged known tokens."""
    if refresh_existing or known_prices is None:
        return posts, []

    to_fetch: list[dict] = []
    unchanged_tokens: list[str] = []

    for post in posts:
        token = post["token"]
        if token not in known_prices:
            to_fetch.append(post)
            continue

        incoming_price = _normalize_price_str(post.get("price_search"))
        existing_price = _normalize_price_str(known_prices.get(token))
        if incoming_price is not None and incoming_price != existing_price:
            to_fetch.append(post)
        else:
            unchanged_tokens.append(token)

    return to_fetch, unchanged_tokens


def load_raw_csv_dataframe(data_root: Path = DATA_ROOT) -> pd.DataFrame:
    """Load and deduplicate all raw partitioned CSV listings."""
    raw_files = [
        f for f in data_root.rglob("*.csv")
        if f.name != "token_index.csv" and f.stat().st_size > 0
    ]

    if not raw_files:
        return pd.DataFrame()

    dataframes = []
    for file in raw_files:
        df = pd.read_csv(file, dtype={"token": str})
        df["source_file"] = file.relative_to(data_root).as_posix()
        dataframes.append(df)

    raw_df = pd.concat(dataframes, ignore_index=True)
    return raw_df.drop_duplicates(subset=["token"], keep="last")


def process_raw_data():
    """Read raw CSV files, standardize them, and save processed CSV."""
    logger.info("Processing raw CSV data", extra={"event": "process_csv_start"})

    raw_df = load_raw_csv_dataframe(DATA_ROOT)
    if raw_df.empty:
        logger.warning("No raw CSV data files found", extra={"event": "process_csv_empty"})
        return 0

    processed_df = standardize_dataframe(raw_df)

    output_path = PROJECT_ROOT / "data" / "processed" / "listings.csv"
    save_processed_data(processed_df, output_path)
    logger.info(
        "Processed raw CSV data",
        extra={
            "event": "process_csv_done",
            "raw_records": len(raw_df),
            "processed_records": len(processed_df),
        },
    )
    return len(processed_df)


def process_raw_data_postgres(conn=None, tokens=None) -> tuple[int, int]:
    """Load raw listings from PostgreSQL, standardize them, and upsert into listings & price history."""
    logger.info("Processing raw PostgreSQL data", extra={"event": "process_postgres_start"})

    owns_conn = conn is None
    if owns_conn:
        conn = get_connection()

    try:
        raw_df = (
            load_raw_listings_df(tokens=tokens, conn=conn)
            if tokens is not None
            else load_raw_listings_df(conn=conn)
        )
        if raw_df.empty:
            logger.warning(
                "No raw records found in PostgreSQL",
                extra={"event": "process_postgres_empty"},
            )
            return 0, 0

        raw_prices = {
            str(row["token"]).strip(): (
                None if pd.isna(row["price"]) else str(row["price"])
            )
            for row in raw_df[["token", "price"]].to_dict(orient="records")
        }

        processed_df = standardize_dataframe(raw_df)
        saved_count, history_count = save_processed_listings_postgres(
            processed_df,
            raw_prices=raw_prices,
            conn=conn,
        )
        if owns_conn:
            conn.commit()

        logger.info(
            "Processed raw PostgreSQL data",
            extra={
                "event": "process_postgres_done",
                "raw_records": len(raw_df),
                "processed_records": saved_count,
                "price_history_recorded": history_count,
            },
        )
        return saved_count, history_count
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def run_pipeline(
    storage_backend: str | None = None,
    max_pages: int | None = MAX_PAGES,
    target_posts: int | None = TARGET_POSTS,
    stop_after_known_pages: int | None = None,
    refresh_existing: bool = False,
    commit_per_origin: bool = False,
    notes: str | None = None,
) -> dict:
    configure_logging()
    backend = _resolve_backend(storage_backend)
    use_postgres = backend in {"postgres", "both"}
    use_csv = backend in {"csv", "both"}

    start_ts = time.monotonic()
    conn = None
    run_id = None
    ctx_token = None
    known_prices: dict[str, str | None] | None = None

    if use_postgres:
        conn = get_connection()
        init_schema(conn=conn)
        conn.commit()
        run_id = start_pipeline_run(conn=conn)
        conn.commit()
        ctx_token = set_log_run_id(run_id)
        if not refresh_existing:
            known_prices = load_known_listing_prices(conn=conn)

    logger.info(
        "Starting Divar Auto Data pipeline",
        extra={
            "event": "pipeline_start",
            "storage_backend": backend,
            "run_id": run_id,
            "known_tokens": len(known_prices) if known_prices is not None else 0,
            "stop_after_known_pages": stop_after_known_pages,
        },
    )

    posts_collected = 0
    detail_failures = 0
    raw_saved = 0
    processed_saved = 0
    price_changes = 0
    unchanged_touched = 0

    try:
        all_detailed_posts = []
        known_token_set = set(known_prices.keys()) if known_prices is not None else None

        for origin, origin_name in VEHICLE_ORIGINS.items():
            logger.info(
                "Processing vehicle origin",
                extra={
                    "event": "origin_start",
                    "origin": origin,
                    "origin_name": origin_name,
                },
            )

            payload = build_search_payload(origin)

            search_kwargs = {
                "first_payload": payload,
                "max_pages": max_pages,
                "target_posts": target_posts,
            }
            if stop_after_known_pages is not None and known_token_set is not None:
                search_kwargs["known_tokens"] = known_token_set
                search_kwargs["stop_after_known_pages"] = stop_after_known_pages

            posts = get_all_posts(**search_kwargs)
            posts_collected += len(posts)

            if not posts:
                logger.warning(
                    "No posts collected for origin",
                    extra={"event": "origin_empty", "origin": origin},
                )
                continue

            posts_to_fetch, unchanged_tokens = _split_posts_for_detail_fetch(
                posts,
                known_prices=known_prices,
                refresh_existing=refresh_existing,
            )

            if use_postgres and unchanged_tokens:
                unchanged_touched += touch_listings_last_seen(unchanged_tokens, conn=conn)
                if commit_per_origin:
                    conn.commit()

            detailed_posts = (
                get_all_details(posts_to_fetch, origin=origin)
                if posts_to_fetch
                else []
            )

            detail_failures += max(0, len(posts_to_fetch) - len(detailed_posts))

            if commit_per_origin and use_postgres and detailed_posts:
                origin_raw = save_raw_listings_postgres(detailed_posts, conn=conn)
                raw_saved += origin_raw
                origin_tokens = [row["token"] for row in detailed_posts]
                origin_proc, origin_hist = process_raw_data_postgres(
                    conn=conn, tokens=origin_tokens
                )
                processed_saved += origin_proc
                price_changes += origin_hist
                conn.commit()
                if known_prices is not None:
                    for row in detailed_posts:
                        known_prices[row["token"]] = _normalize_price_str(row.get("price"))
                        if known_token_set is not None:
                            known_token_set.add(row["token"])

            all_detailed_posts.extend(detailed_posts)

            logger.info(
                "Completed vehicle origin",
                extra={
                    "event": "origin_done",
                    "origin": origin,
                    "posts_collected": len(posts),
                    "posts_to_fetch": len(posts_to_fetch),
                    "unchanged_skipped": len(unchanged_tokens),
                    "detailed_posts": len(detailed_posts),
                },
            )

        if use_csv:
            if all_detailed_posts:
                save_partitioned_posts(all_detailed_posts, DATA_ROOT)
            else:
                logger.info(
                    "No new detailed posts; reprocessing existing raw CSV data",
                    extra={"event": "csv_reprocess_only"},
                )
            process_raw_data()

        if use_postgres:
            if not commit_per_origin:
                if all_detailed_posts:
                    raw_saved = save_raw_listings_postgres(all_detailed_posts, conn=conn)
                    conn.commit()
                else:
                    logger.info(
                        "No new detailed posts; reprocessing existing PostgreSQL raw data",
                        extra={"event": "postgres_reprocess_only"},
                    )

                if stop_after_known_pages is None:
                    processed_saved, price_changes = process_raw_data_postgres(conn=conn)
                elif all_detailed_posts:
                    touched_tokens = [row["token"] for row in all_detailed_posts]
                    processed_saved, price_changes = process_raw_data_postgres(
                        conn=conn, tokens=touched_tokens
                    )
                conn.commit()

            duration_ms = int((time.monotonic() - start_ts) * 1000)
            finish_pipeline_run(
                run_id=run_id,
                status="success",
                duration_ms=duration_ms,
                posts_collected=posts_collected,
                detail_failures=detail_failures,
                raw_records_saved=raw_saved,
                processed_records_saved=processed_saved,
                price_changes_recorded=price_changes,
                notes=notes,
                conn=conn,
            )
            conn.commit()

        summary = {
            "posts_collected": posts_collected,
            "detail_failures": detail_failures,
            "raw_records_saved": raw_saved,
            "processed_records_saved": processed_saved,
            "price_changes_recorded": price_changes,
            "unchanged_touched": unchanged_touched,
        }
        logger.info(
            "Pipeline completed successfully",
            extra={
                "event": "pipeline_success",
                "duration_ms": int((time.monotonic() - start_ts) * 1000),
                **summary,
            },
        )
        return summary
    except Exception as exc:
        logger.exception(
            "Pipeline failed",
            extra={"event": "pipeline_failed", "error": str(exc)},
        )
        if use_postgres and conn is not None and run_id is not None:
            conn.rollback()
            duration_ms = int((time.monotonic() - start_ts) * 1000)
            finish_pipeline_run(
                run_id=run_id,
                status="failed",
                duration_ms=duration_ms,
                posts_collected=posts_collected,
                detail_failures=detail_failures,
                raw_records_saved=raw_saved,
                processed_records_saved=processed_saved,
                price_changes_recorded=price_changes,
                error_message=str(exc)[:1000],
                notes=str(exc)[:1000],
                conn=conn,
            )
            conn.commit()
        raise
    finally:
        if ctx_token is not None:
            set_log_run_id(None)
        if conn is not None:
            conn.close()


def watch_pipeline(
    storage_backend: str | None = None,
    poll_interval: int = POLL_INTERVAL_SECONDS,
    max_pages: int | None = MAX_PAGES,
    target_posts: int | None = TARGET_POSTS,
    refresh_existing: bool = False,
    max_cycles: int | None = None,
) -> None:
    """
    1. Perform a full crawl across all Divar pages for all origins.
    2. Stay alive and continuously poll for newly posted or price-updated listings.
    """
    configure_logging()
    logger.info(
        "Starting initial full crawl before entering watch loop",
        extra={"event": "watch_initial_crawl_start", "poll_interval_seconds": poll_interval},
    )

    run_pipeline(
        storage_backend=storage_backend,
        max_pages=max_pages,
        target_posts=target_posts,
        stop_after_known_pages=None,
        refresh_existing=refresh_existing,
        commit_per_origin=True,
        notes="Initial full crawl",
    )

    logger.info(
        "Initial full crawl complete; waiting for new Divar listings",
        extra={"event": "watch_loop_entered", "poll_interval_seconds": poll_interval},
    )

    cycle = 0
    try:
        while max_cycles is None or cycle < max_cycles:
            time.sleep(poll_interval)
            cycle += 1
            try:
                summary = run_pipeline(
                    storage_backend=storage_backend,
                    max_pages=max_pages,
                    target_posts=target_posts,
                    stop_after_known_pages=WATCH_KNOWN_PAGE_STOP_THRESHOLD,
                    refresh_existing=False,
                    commit_per_origin=True,
                    notes=f"Watch poll #{cycle}",
                )
                logger.info(
                    "Watch poll cycle complete",
                    extra={"event": "watch_poll_done", "cycle": cycle, **summary},
                )
            except Exception as exc:
                logger.exception(
                    "Watch poll cycle failed; continuing after sleep",
                    extra={"event": "watch_poll_error", "cycle": cycle, "error": str(exc)},
                )
    except KeyboardInterrupt:
        logger.info("Watch pipeline stopped by user", extra={"event": "watch_stopped"})


def main():
    parser = argparse.ArgumentParser(
        description="Divar Auto Data pipeline: full crawl + live watch for new listings."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single full crawl and exit without waiting for new listings.",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=POLL_INTERVAL_SECONDS,
        help=f"Seconds between incremental checks in watch mode (default: {POLL_INTERVAL_SECONDS}).",
    )
    parser.add_argument(
        "--max-pages",
        type=int,
        default=MAX_PAGES,
        help="Optional max search pages per origin (default: unlimited).",
    )
    parser.add_argument(
        "--target-posts",
        type=int,
        default=TARGET_POSTS,
        help="Optional max posts per origin (default: unlimited).",
    )
    parser.add_argument(
        "--refresh-existing",
        action="store_true",
        help="Re-fetch detail pages even for unchanged listings already in PostgreSQL.",
    )
    parser.add_argument(
        "--storage-backend",
        choices=["postgres", "csv", "both"],
        default=None,
        help="Override STORAGE_BACKEND.",
    )
    args = parser.parse_args()

    if args.once:
        run_pipeline(
            storage_backend=args.storage_backend,
            max_pages=args.max_pages,
            target_posts=args.target_posts,
            refresh_existing=args.refresh_existing,
            commit_per_origin=True,
            notes="Single full crawl",
        )
    else:
        watch_pipeline(
            storage_backend=args.storage_backend,
            poll_interval=args.poll_interval,
            max_pages=args.max_pages,
            target_posts=args.target_posts,
            refresh_existing=args.refresh_existing,
        )


if __name__ == "__main__":
    main()
