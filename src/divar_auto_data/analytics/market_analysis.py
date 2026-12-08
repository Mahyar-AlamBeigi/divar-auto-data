import json
from pathlib import Path

import pandas as pd
import psycopg

from src.divar_auto_data.storage.postgres_storage import get_connection


def load_listings_for_analytics(
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> pd.DataFrame:
    """Load standardized listings from PostgreSQL."""
    query = """
    SELECT
        token, origin, title, price, price_status, location, image_count,
        brand, model, variant, breadcrumb, mileage, production_year,
        color, engine, chassis, body, gearbox, first_seen_at, last_seen_at
    FROM listings;
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
            columns = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=columns)
    finally:
        if owns_conn:
            conn.close()


def load_price_history_for_analytics(
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> pd.DataFrame:
    """Load price history joined with vehicle attributes from PostgreSQL."""
    query = """
    SELECT
        h.id,
        h.token,
        l.origin,
        l.brand,
        l.model,
        l.variant,
        l.production_year,
        h.raw_price,
        h.price,
        h.price_status,
        h.observed_at
    FROM listing_price_history h
    JOIN listings l ON l.token = h.token
    ORDER BY h.token, h.observed_at, h.id;
    """
    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
            columns = [desc[0] for desc in cur.description]
        return pd.DataFrame(rows, columns=columns)
    finally:
        if owns_conn:
            conn.close()


def _filter_normal_prices(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df.copy()
    mask = df["price"].notna()
    if "price_status" in df.columns:
        mask &= df["price_status"] == "normal"
    filtered = df.loc[mask].copy()
    filtered["price"] = pd.to_numeric(filtered["price"], errors="coerce")
    return filtered.dropna(subset=["price"])


def compute_market_overview(df: pd.DataFrame) -> dict:
    """Compute top-level market KPIs and origin/quality breakdowns."""
    if df.empty:
        return {
            "total_listings": 0,
            "normal_price_listings": 0,
            "median_price": None,
            "avg_price": None,
            "min_price": None,
            "max_price": None,
            "origins": {},
            "price_status": {},
        }

    normal_df = _filter_normal_prices(df)
    return {
        "total_listings": int(len(df)),
        "normal_price_listings": int(len(normal_df)),
        "median_price": int(normal_df["price"].median()) if not normal_df.empty else None,
        "avg_price": int(round(normal_df["price"].mean())) if not normal_df.empty else None,
        "min_price": int(normal_df["price"].min()) if not normal_df.empty else None,
        "max_price": int(normal_df["price"].max()) if not normal_df.empty else None,
        "origins": {
            str(k): int(v) for k, v in df["origin"].fillna("unknown").value_counts().items()
        },
        "price_status": {
            str(k): int(v)
            for k, v in df["price_status"].fillna("unknown").value_counts().items()
        }
        if "price_status" in df.columns
        else {},
    }


def compute_brand_model_summary(df: pd.DataFrame, min_listings: int = 1) -> pd.DataFrame:
    """Aggregate normal-priced listings by origin, brand, and model."""
    normal_df = _filter_normal_prices(df)
    if normal_df.empty:
        return pd.DataFrame(
            columns=[
                "origin",
                "brand",
                "model",
                "listing_count",
                "median_price",
                "avg_price",
                "min_price",
                "max_price",
                "avg_mileage",
            ]
        )

    normal_df["mileage_num"] = pd.to_numeric(normal_df.get("mileage"), errors="coerce")
    grouped = (
        normal_df.groupby(["origin", "brand", "model"], dropna=False)
        .agg(
            listing_count=("token", "count"),
            median_price=("price", "median"),
            avg_price=("price", "mean"),
            min_price=("price", "min"),
            max_price=("price", "max"),
            avg_mileage=("mileage_num", "mean"),
        )
        .reset_index()
    )
    grouped = grouped[grouped["listing_count"] >= min_listings].copy()
    for col in ["median_price", "avg_price", "min_price", "max_price"]:
        grouped[col] = grouped[col].round().astype("Int64")
    grouped["avg_mileage"] = grouped["avg_mileage"].round().astype("Int64")
    return grouped.sort_values(["listing_count", "median_price"], ascending=[False, False]).reset_index(
        drop=True
    )


def compute_year_depreciation(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate median and average price by origin and production year."""
    normal_df = _filter_normal_prices(df)
    if normal_df.empty or "production_year" not in normal_df.columns:
        return pd.DataFrame(
            columns=["origin", "production_year", "listing_count", "median_price", "avg_price"]
        )

    normal_df["production_year"] = pd.to_numeric(normal_df["production_year"], errors="coerce")
    normal_df = normal_df.dropna(subset=["production_year"])
    if normal_df.empty:
        return pd.DataFrame(
            columns=["origin", "production_year", "listing_count", "median_price", "avg_price"]
        )

    grouped = (
        normal_df.groupby(["origin", "production_year"])
        .agg(
            listing_count=("token", "count"),
            median_price=("price", "median"),
            avg_price=("price", "mean"),
        )
        .reset_index()
    )
    grouped["production_year"] = grouped["production_year"].astype(int)
    grouped["median_price"] = grouped["median_price"].round().astype("Int64")
    grouped["avg_price"] = grouped["avg_price"].round().astype("Int64")
    return grouped.sort_values(["origin", "production_year"]).reset_index(drop=True)


def compute_mileage_price_buckets(df: pd.DataFrame) -> pd.DataFrame:
    """Group normal-priced listings into mileage brackets."""
    normal_df = _filter_normal_prices(df)
    if normal_df.empty or "mileage" not in normal_df.columns:
        return pd.DataFrame(
            columns=["origin", "mileage_bucket", "listing_count", "median_price", "avg_price"]
        )

    normal_df["mileage"] = pd.to_numeric(normal_df["mileage"], errors="coerce")
    normal_df = normal_df.dropna(subset=["mileage"])
    if normal_df.empty:
        return pd.DataFrame(
            columns=["origin", "mileage_bucket", "listing_count", "median_price", "avg_price"]
        )

    bins = [-1, 0, 30_000, 80_000, 150_000, 300_000, float("inf")]
    labels = ["0 km", "1-30k", "30k-80k", "80k-150k", "150k-300k", "300k+"]
    normal_df["mileage_bucket"] = pd.cut(normal_df["mileage"], bins=bins, labels=labels)

    grouped = (
        normal_df.groupby(["origin", "mileage_bucket"], observed=True)
        .agg(
            listing_count=("token", "count"),
            median_price=("price", "median"),
            avg_price=("price", "mean"),
        )
        .reset_index()
    )
    grouped["median_price"] = grouped["median_price"].round().astype("Int64")
    grouped["avg_price"] = grouped["avg_price"].round().astype("Int64")
    return grouped


def compute_price_trends(history_df: pd.DataFrame) -> pd.DataFrame:
    """Compute daily average and median prices per origin from listing_price_history."""
    normal_hist = _filter_normal_prices(history_df)
    if normal_hist.empty or "observed_at" not in normal_hist.columns:
        return pd.DataFrame(
            columns=["observed_date", "origin", "observations", "median_price", "avg_price"]
        )

    normal_hist["observed_date"] = pd.to_datetime(
        normal_hist["observed_at"], utc=True
    ).dt.date
    grouped = (
        normal_hist.groupby(["observed_date", "origin"], dropna=False)
        .agg(
            observations=("token", "count"),
            median_price=("price", "median"),
            avg_price=("price", "mean"),
        )
        .reset_index()
    )
    grouped["median_price"] = grouped["median_price"].round().astype("Int64")
    grouped["avg_price"] = grouped["avg_price"].round().astype("Int64")
    return grouped.sort_values(["observed_date", "origin"]).reset_index(drop=True)


def compute_price_changes(history_df: pd.DataFrame) -> pd.DataFrame:
    """Detect price changes across consecutive observations for each token."""
    if history_df.empty:
        return pd.DataFrame(
            columns=[
                "token",
                "origin",
                "brand",
                "model",
                "previous_price",
                "current_price",
                "price_diff",
                "price_diff_pct",
                "observed_at",
            ]
        )

    work = history_df.copy()
    work["price"] = pd.to_numeric(work["price"], errors="coerce")
    work["observed_at"] = pd.to_datetime(work["observed_at"], utc=True)
    sort_cols = ["token", "observed_at"] + (["id"] if "id" in work.columns else [])
    work = work.sort_values(sort_cols)
    work["previous_price"] = work.groupby("token")["price"].shift(1)

    changed = work[
        work["previous_price"].notna()
        & work["price"].notna()
        & (work["price"] != work["previous_price"])
    ].copy()

    if changed.empty:
        return pd.DataFrame(
            columns=[
                "token",
                "origin",
                "brand",
                "model",
                "previous_price",
                "current_price",
                "price_diff",
                "price_diff_pct",
                "observed_at",
            ]
        )

    changed["current_price"] = changed["price"].astype("Int64")
    changed["previous_price"] = changed["previous_price"].astype("Int64")
    changed["price_diff"] = (changed["current_price"] - changed["previous_price"]).astype("Int64")
    changed["price_diff_pct"] = (
        (changed["price_diff"] / changed["previous_price"].replace({0: pd.NA})) * 100
    ).round(2)

    cols = [
        "token",
        "origin",
        "brand",
        "model",
        "previous_price",
        "current_price",
        "price_diff",
        "price_diff_pct",
        "observed_at",
    ]
    return changed[cols].sort_values("observed_at", ascending=False).reset_index(drop=True)


def export_analytics_reports(
    output_dir: Path | str,
    conn: psycopg.Connection | None = None,
    dsn: str | None = None,
) -> dict:
    """Run market & trend analytics from PostgreSQL and export JSON + CSV reports."""
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    owns_conn = conn is None
    if owns_conn:
        conn = get_connection(dsn)

    try:
        listings_df = load_listings_for_analytics(conn=conn)
        history_df = load_price_history_for_analytics(conn=conn)
    finally:
        if owns_conn:
            conn.close()

    overview = compute_market_overview(listings_df)
    brand_model_df = compute_brand_model_summary(listings_df)
    depreciation_df = compute_year_depreciation(listings_df)
    mileage_df = compute_mileage_price_buckets(listings_df)
    trends_df = compute_price_trends(history_df)
    changes_df = compute_price_changes(history_df)

    (output_path / "market_overview.json").write_text(
        json.dumps(overview, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    brand_model_df.to_csv(output_path / "brand_model_summary.csv", index=False, encoding="utf-8-sig")
    depreciation_df.to_csv(output_path / "year_depreciation.csv", index=False, encoding="utf-8-sig")
    mileage_df.to_csv(output_path / "mileage_price_buckets.csv", index=False, encoding="utf-8-sig")
    trends_df.to_csv(output_path / "price_trends.csv", index=False, encoding="utf-8-sig")
    changes_df.to_csv(output_path / "price_changes.csv", index=False, encoding="utf-8-sig")

    return {
        "overview": overview,
        "brand_model_rows": len(brand_model_df),
        "depreciation_rows": len(depreciation_df),
        "mileage_bucket_rows": len(mileage_df),
        "price_trend_rows": len(trends_df),
        "price_change_rows": len(changes_df),
        "output_dir": str(output_path),
    }
