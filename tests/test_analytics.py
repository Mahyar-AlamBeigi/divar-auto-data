import pandas as pd

from src.divar_auto_data.analytics.market_analysis import (
    compute_brand_model_summary,
    compute_market_overview,
    compute_mileage_price_buckets,
    compute_price_changes,
    compute_price_trends,
    compute_year_depreciation,
)


def _sample_listings():
    return pd.DataFrame(
        [
            {
                "token": "t1",
                "origin": "domestic",
                "brand": "پژو",
                "model": "206",
                "price": 1_000_000_000,
                "price_status": "normal",
                "mileage": 20_000,
                "production_year": 1401,
            },
            {
                "token": "t2",
                "origin": "domestic",
                "brand": "پژو",
                "model": "206",
                "price": 1_200_000_000,
                "price_status": "normal",
                "mileage": 100_000,
                "production_year": 1401,
            },
            {
                "token": "t3",
                "origin": "foreign",
                "brand": "Toyota",
                "model": "Corolla",
                "price": 1000,
                "price_status": "needs_review",
                "mileage": 5_000,
                "production_year": 2024,
            },
        ]
    )


def test_compute_market_overview_filters_normal_prices():
    overview = compute_market_overview(_sample_listings())
    assert overview["total_listings"] == 3
    assert overview["normal_price_listings"] == 2
    assert overview["median_price"] == 1_100_000_000
    assert overview["avg_price"] == 1_100_000_000
    assert overview["origins"] == {"domestic": 2, "foreign": 1}
    assert overview["price_status"] == {"normal": 2, "needs_review": 1}


def test_compute_brand_model_summary_and_depreciation_and_mileage():
    df = _sample_listings()
    brand_df = compute_brand_model_summary(df)
    assert len(brand_df) == 1
    assert brand_df.loc[0, "listing_count"] == 2
    assert brand_df.loc[0, "avg_mileage"] == 60_000

    year_df = compute_year_depreciation(df)
    assert len(year_df) == 1
    assert year_df.loc[0, "production_year"] == 1401

    mileage_df = compute_mileage_price_buckets(df)
    assert set(mileage_df["mileage_bucket"].astype(str)) == {"1-30k", "80k-150k"}


def test_compute_price_trends_and_changes():
    history_df = pd.DataFrame(
        [
            {
                "id": 1,
                "token": "t1",
                "origin": "domestic",
                "brand": "پژو",
                "model": "206",
                "price": 1_000_000_000,
                "price_status": "normal",
                "observed_at": "2026-11-10T10:00:00Z",
            },
            {
                "id": 2,
                "token": "t1",
                "origin": "domestic",
                "brand": "پژو",
                "model": "206",
                "price": 950_000_000,
                "price_status": "normal",
                "observed_at": "2026-11-12T10:00:00Z",
            },
        ]
    )

    trends_df = compute_price_trends(history_df)
    assert len(trends_df) == 2

    changes_df = compute_price_changes(history_df)
    assert len(changes_df) == 1
    assert changes_df.loc[0, "price_diff"] == -50_000_000
    assert float(changes_df.loc[0, "price_diff_pct"]) == -5.0
