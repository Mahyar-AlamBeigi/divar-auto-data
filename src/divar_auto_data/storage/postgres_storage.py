from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pandas as pd
import psycopg

from config.settings import get_database_url

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

RAW_UPSERT_SQL = """
INSERT INTO raw_listings (
    token, origin, title, price, location, image_count,
    brand, model, variant, breadcrumb,
    mileage, production_year, color, engine, chassis, body, gearbox,
    source_file, first_seen_at, last_seen_at, updated_at
)
VALUES (
    %(token)s, %(origin)s, %(title)s, %(price)s, %(location)s, %(image_count)s,
    %(brand)s, %(model)s, %(variant)s, %(breadcrumb)s,
    %(mileage)s, %(production_year)s, %(color)s, %(engine)s, %(chassis)s, %(body)s, %(gearbox)s,
    %(source_file)s, %(first_seen_at)s, %(last_seen_at)s, NOW()
)
ON CONFLICT (token) DO UPDATE SET
    origin = EXCLUDED.origin,
    title = EXCLUDED.title,
    price = EXCLUDED.price,
    location = EXCLUDED.location,
    image_count = EXCLUDED.image_count,
    brand = EXCLUDED.brand,
    model = EXCLUDED.model,
    variant = EXCLUDED.variant,
    breadcrumb = EXCLUDED.breadcrumb,
    mileage = EXCLUDED.mileage,
    production_year = EXCLUDED.production_year,
    color = EXCLUDED.color,
    engine = EXCLUDED.engine,
    chassis = EXCLUDED.chassis,
    body = EXCLUDED.body,
    gearbox = EXCLUDED.gearbox,
    source_file = COALESCE(EXCLUDED.source_file, raw_listings.source_file),
    first_seen_at = LEAST(raw_listings.first_seen_at, EXCLUDED.first_seen_at),
    last_seen_at = GREATEST(raw_listings.last_seen_at, EXCLUDED.last_seen_at),
    updated_at = NOW();
"""

LISTINGS_UPSERT_SQL = """
INSERT INTO listings (
    token, origin, title, price, price_status, location, image_count,
    brand, model, variant, breadcrumb,
    mileage, production_year, color, engine, chassis, body, gearbox,
    first_seen_at, last_seen_at, updated_at
)
VALUES (
    %(token)s, %(origin)s, %(title)s, %(price)s, %(price_status)s, %(location)s, %(image_count)s,
    %(brand)s, %(model)s, %(variant)s, %(breadcrumb)s,
    %(mileage)s, %(production_year)s, %(color)s, %(engine)s, %(chassis)s, %(body)s, %(gearbox)s,
    %(first_seen_at)s, %(last_seen_at)s, NOW()
)
ON CONFLICT (token) DO UPDATE SET
    origin = EXCLUDED.origin,
    title = EXCLUDED.title,
    price = EXCLUDED.price,
    price_status = EXCLUDED.price_status,
    location = EXCLUDED.location,
    image_count = EXCLUDED.image_count,
    brand = EXCLUDED.brand,
    model = EXCLUDED.model,
    variant = EXCLUDED.variant,
    breadcrumb = EXCLUDED.breadcrumb,
    mileage = EXCLUDED.mileage,
    production_year = EXCLUDED.production_year,
    color = EXCLUDED.color,
    engine = EXCLUDED.engine,
    chassis = EXCLUDED.chassis,
    body = EXCLUDED.body,
    gearbox = EXCLUDED.gearbox,
    first_seen_at = LEAST(listings.first_seen_at, EXCLUDED.first_seen_at),
    last_seen_at = GREATEST(listings.last_seen_at, EXCLUDED.last_seen_at),
    updated_at = NOW();
"""

PRICE_HISTORY_LATEST_SQL = """
SELECT DISTINCT ON (token)
    token, raw_price, price, price_status
FROM listing_price_history
WHERE token = ANY(%s)
ORDER BY token, observed_at DESC, id DESC;
"""

PRICE_HISTORY_INSERT_SQL = """
INSERT INTO listing_price_history (token, raw_price, price, price_status, observed_at)
VALUES (%(token)s, %(raw_price)s, %(price)s, %(price_status)s, %(observed_at)s)
ON CONFLICT (token, observed_at) DO NOTHING;
"""


def get_connection(dsn: str | None = None) -> psycopg.Connection:
    """Open a PostgreSQL connection using the given DSN or configured settings."""
    return psycopg.connect(dsn or get_database_url())


def init_schema(conn: psycopg.Connection | None = None, dsn: str | None = None) -> None:
    """Create tables and indexes defined in schema.sql if they do not exist."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_optional_str(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text if text else None


def _to_optional_int(value) -> int | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return int(value)


def _parse_timestamp(value, default: datetime) -> datetime:
    if value is None or pd.isna(value):
        return default
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return default
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _deduplicate_posts(posts: Iterable[dict]) -> list[dict]:
    incoming: dict[str, dict] = {}
    for post in posts:
        token = post.get("token")
        if token is None or not str(token).strip():
            raise ValueError("Every post must have a valid token.")
        record = dict(post)
        record["token"] = str(token).strip()
        incoming[record["token"]] = record
    return list(incoming.values())


def save_raw_listings_postgres(
    posts: Iterable[dict],
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
    observed_at: datetime | str | None = None,
) -> int:
    """Upsert raw vehicle listings into PostgreSQL while preserving first_seen_at."""
    records = _deduplicate_posts(posts)
    if not records:
        return 0

    default_ts = _parse_timestamp(observed_at, _utc_now())

    params = []
    for record in records:
        first_seen = _parse_timestamp(record.get("first_seen_at"), default_ts)
        last_seen = _parse_timestamp(record.get("last_seen_at"), default_ts)
        params.append(
            {
                "token": record["token"],
                "origin": _to_optional_str(record.get("origin")),
                "title": _to_optional_str(record.get("title")),
                "price": _to_optional_str(record.get("price")),
                "location": _to_optional_str(record.get("location")),
                "image_count": _to_optional_int(record.get("image_count")),
                "brand": _to_optional_str(record.get("brand")),
                "model": _to_optional_str(record.get("model")),
                "variant": _to_optional_str(record.get("variant")),
                "breadcrumb": _to_optional_str(record.get("breadcrumb")),
                "mileage": _to_optional_str(record.get("mileage")),
                "production_year": _to_optional_str(record.get("production_year")),
                "color": _to_optional_str(record.get("color")),
                "engine": _to_optional_str(record.get("engine")),
                "chassis": _to_optional_str(record.get("chassis")),
                "body": _to_optional_str(record.get("body")),
                "gearbox": _to_optional_str(record.get("gearbox")),
                "source_file": _to_optional_str(record.get("source_file")),
                "first_seen_at": first_seen,
                "last_seen_at": last_seen,
            }
        )

    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            cur.executemany(RAW_UPSERT_SQL, params)
        if owns_conn:
            conn.commit()
        return len(params)
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def load_known_listing_prices(
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> dict[str, str | None]:
    """Return mapping of token -> raw price string for existing raw_listings."""
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            cur.execute("SELECT token, price FROM raw_listings;")
            return {row[0]: row[1] for row in cur.fetchall()}
    finally:
        if owns_conn:
            conn.close()


def touch_listings_last_seen(
    tokens: Iterable[str],
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
    observed_at: datetime | str | None = None,
) -> int:
    """Update last_seen_at on raw_listings and listings for unchanged tokens observed again."""
    token_list = sorted({str(t).strip() for t in tokens if t is not None and str(t).strip()})
    if not token_list:
        return 0

    ts = _parse_timestamp(observed_at, _utc_now())
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE raw_listings
                SET last_seen_at = GREATEST(last_seen_at, %s),
                    updated_at = NOW()
                WHERE token = ANY(%s);
                """,
                (ts, token_list),
            )
            cur.execute(
                """
                UPDATE listings
                SET last_seen_at = GREATEST(last_seen_at, %s),
                    updated_at = NOW()
                WHERE token = ANY(%s);
                """,
                (ts, token_list),
            )
        if owns_conn:
            conn.commit()
        return len(token_list)
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def load_raw_listings_df(
    tokens: Iterable[str] | None = None,
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> pd.DataFrame:
    """Load raw listings from PostgreSQL into a DataFrame (all rows or selected tokens)."""
    base_query = """
    SELECT
        token, origin, title, price, location, image_count,
        brand, model, variant, breadcrumb,
        mileage, production_year, color, engine, chassis, body, gearbox,
        source_file, first_seen_at, last_seen_at
    FROM raw_listings
    """
    token_list = (
        sorted({str(t).strip() for t in tokens if t is not None and str(t).strip()})
        if tokens is not None
        else None
    )

    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            if token_list is not None:
                if not token_list:
                    return pd.DataFrame()
                cur.execute(
                    base_query + " WHERE token = ANY(%s) ORDER BY last_seen_at DESC, token;",
                    (token_list,),
                )
            else:
                cur.execute(base_query + " ORDER BY last_seen_at DESC, token;")
            rows = cur.fetchall()
            columns = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=columns)
    finally:
        if owns_conn:
            conn.close()


def save_processed_listings_postgres(
    df: pd.DataFrame,
    raw_prices: dict[str, str | None] | None = None,
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
    observed_at: datetime | str | None = None,
) -> tuple[int, int]:
    """
    Upsert standardized listings into PostgreSQL and append changed prices to listing_price_history.

    Returns (listings_upserted, price_history_inserted).
    """
    if df.empty:
        return 0, 0

    work_df = df.copy()
    work_df["token"] = work_df["token"].astype(str).str.strip()
    work_df = work_df.drop_duplicates(subset=["token"], keep="last")

    default_ts = _parse_timestamp(observed_at, _utc_now())
    raw_prices = raw_prices or {}

    listing_params = []
    history_candidates = []

    for row in work_df.to_dict(orient="records"):
        token = row["token"]
        first_seen = _parse_timestamp(row.get("first_seen_at"), default_ts)
        last_seen = _parse_timestamp(row.get("last_seen_at"), default_ts)
        price_val = _to_optional_int(row.get("price"))
        price_status = _to_optional_str(row.get("price_status")) or "missing"

        listing_params.append(
            {
                "token": token,
                "origin": _to_optional_str(row.get("origin")),
                "title": _to_optional_str(row.get("title")),
                "price": price_val,
                "price_status": price_status,
                "location": _to_optional_str(row.get("location")),
                "image_count": _to_optional_int(row.get("image_count")),
                "brand": _to_optional_str(row.get("brand")),
                "model": _to_optional_str(row.get("model")),
                "variant": _to_optional_str(row.get("variant")),
                "breadcrumb": _to_optional_str(row.get("breadcrumb")),
                "mileage": _to_optional_int(row.get("mileage")),
                "production_year": _to_optional_int(row.get("production_year")),
                "color": _to_optional_str(row.get("color")),
                "engine": _to_optional_str(row.get("engine")),
                "chassis": _to_optional_str(row.get("chassis")),
                "body": _to_optional_str(row.get("body")),
                "gearbox": _to_optional_str(row.get("gearbox")),
                "first_seen_at": first_seen,
                "last_seen_at": last_seen,
            }
        )

        raw_price_val = raw_prices.get(token)
        if raw_price_val is None and "raw_price" in row:
            raw_price_val = _to_optional_str(row.get("raw_price"))
        else:
            raw_price_val = _to_optional_str(raw_price_val)

        history_candidates.append(
            {
                "token": token,
                "raw_price": raw_price_val,
                "price": price_val,
                "price_status": price_status,
                "observed_at": last_seen,
            }
        )

    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        with conn.cursor() as cur:
            cur.executemany(LISTINGS_UPSERT_SQL, listing_params)

            tokens = [item["token"] for item in history_candidates]
            cur.execute(PRICE_HISTORY_LATEST_SQL, (tokens,))
            latest_by_token = {
                row[0]: (row[1], row[2], row[3])
                for row in cur.fetchall()
            }

            history_to_insert = []
            for item in history_candidates:
                previous = latest_by_token.get(item["token"])
                current = (item["raw_price"], item["price"], item["price_status"])
                if previous != current:
                    history_to_insert.append(item)

            if history_to_insert:
                cur.executemany(PRICE_HISTORY_INSERT_SQL, history_to_insert)

        if owns_conn:
            conn.commit()
        return len(listing_params), len(history_to_insert)
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def start_pipeline_run(
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> int:
    """Insert a new pipeline run record and return its id."""
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pipeline_runs (started_at, status)
                VALUES (NOW(), 'running')
                RETURNING id;
                """
            )
            run_id = cur.fetchone()[0]
        if owns_conn:
            conn.commit()
        return int(run_id)
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()


def finish_pipeline_run(
    run_id: int,
    status: str,
    raw_records_saved: int = 0,
    processed_records_saved: int = 0,
    price_changes_recorded: int = 0,
    duration_ms: int | None = None,
    posts_collected: int = 0,
    detail_failures: int = 0,
    error_message: str | None = None,
    notes: str | None = None,
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> None:
    """Update a pipeline run record upon completion or failure."""
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pipeline_runs
                SET
                    finished_at = NOW(),
                    status = %s,
                    duration_ms = %s,
                    posts_collected = %s,
                    detail_failures = %s,
                    raw_records_saved = %s,
                    processed_records_saved = %s,
                    price_changes_recorded = %s,
                    error_message = %s,
                    notes = %s
                WHERE id = %s;
                """,
                (
                    status,
                    duration_ms,
                    posts_collected,
                    detail_failures,
                    raw_records_saved,
                    processed_records_saved,
                    price_changes_recorded,
                    error_message,
                    notes,
                    run_id,
                ),
            )
        if owns_conn:
            conn.commit()
    except Exception:
        if owns_conn:
            conn.rollback()
        raise
    finally:
        if owns_conn:
            conn.close()
