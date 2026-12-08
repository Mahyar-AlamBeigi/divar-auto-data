import pandas as pd

from src.divar_auto_data.analytics.price_model import (
    compute_body_severity,
    compute_chassis_severity,
    find_similar_listings,
    predict_listing_price,
    to_gregorian_year,
    train_price_model,
)


def _synthetic_car_dataset(rows: int = 36) -> pd.DataFrame:
    records = []
    for i in range(rows):
        year = 1397 + (i % 7)
        mileage = 10_000 + (i % 6) * 25_000
        body = "سالم و بی‌خط و خش" if i % 3 == 0 else "رنگ‌شدگی در ۲ ناحیه"
        chassis = "سالم و پلمپ" if i % 4 != 0 else "ضربه‌خورده"
        base_price = 1_100_000_000 + (year - 1397) * 140_000_000 - (mileage * 1_500)
        if body != "سالم و بی‌خط و خش":
            base_price -= 90_000_000
        if chassis == "ضربه‌خورده":
            base_price -= 140_000_000

        records.append(
            {
                "token": f"tok_{i}",
                "origin": "domestic",
                "title": f"پژو 206 مدل {year}",
                "brand": "پژو",
                "model": "206",
                "variant": "تیپ ۵",
                "production_year": year,
                "mileage": mileage,
                "body": body,
                "chassis": chassis,
                "engine": "سالم",
                "gearbox": "سالم و پلمپ",
                "color": "سفید",
                "price": base_price,
                "price_status": "normal",
                "location": "تهران",
            }
        )
    return pd.DataFrame(records)


def test_severity_and_year_helpers():
    assert compute_body_severity("سالم و بی‌خط و خش") == 0
    assert compute_body_severity("رنگ‌شدگی در ۲ ناحیه") == 3
    assert compute_body_severity("دوررنگ") == 7
    assert compute_chassis_severity("سالم و پلمپ") == 0
    assert compute_chassis_severity("ضربه‌خورده") == 2
    assert to_gregorian_year(1403) == 2024.0
    assert to_gregorian_year(2024) == 2024.0


def test_train_and_predict_price_model_returns_recommendation_and_similar():
    df = _synthetic_car_dataset(36)
    trained = train_price_model(df, reference_year=2026)

    assert trained.algorithm_name == "HistGradientBoostingRegressor"
    assert trained.metrics["training_samples"] == 36

    mint_pred = predict_listing_price(
        trained,
        brand="پژو",
        model="206",
        production_year=1402,
        mileage=20_000,
        body="سالم و بی‌خط و خش",
        chassis="سالم و پلمپ",
    )
    damaged_pred = predict_listing_price(
        trained,
        brand="پژو",
        model="206",
        production_year=1398,
        mileage=135_000,
        body="دوررنگ",
        chassis="ضربه‌خورده",
    )

    assert mint_pred["recommended_price"] > damaged_pred["recommended_price"]
    assert mint_pred["price_low"] <= mint_pred["recommended_price"] <= mint_pred["price_high"]
    assert len(mint_pred["similar_listings"]) > 0
    assert "divar_url" in mint_pred["similar_listings"].columns


def test_find_similar_listings_ranks_closest_first():
    df = _synthetic_car_dataset(15)
    similar = find_similar_listings(
        df,
        brand="پژو",
        model="206",
        production_year=1403,
        mileage=10_000,
        body="سالم و بی‌خط و خش",
        chassis="سالم و پلمپ",
        limit=5,
    )
    assert len(similar) == 5
    assert similar["similarity_distance"].is_monotonic_increasing
