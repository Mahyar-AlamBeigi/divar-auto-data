import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.divar_auto_data.analytics.market_analysis import load_listings_for_analytics
from src.divar_auto_data.analytics.price_model import (
    predict_listing_price,
    train_price_model,
)


def main():
    parser = argparse.ArgumentParser(
        description="Predict recommended selling price for a car using Divar regression model."
    )
    parser.add_argument("--brand", required=True, help="Vehicle brand (e.g. پژو)")
    parser.add_argument("--model", required=True, help="Vehicle model (e.g. 206)")
    parser.add_argument("--year", type=int, required=True, help="Production year (e.g. 1401 or 2024)")
    parser.add_argument("--mileage", type=int, required=True, help="Mileage in km (e.g. 45000)")
    parser.add_argument("--body", default="سالم و بی‌خط و خش", help="Body / paint status")
    parser.add_argument("--chassis", default="سالم و پلمپ", help="Chassis status")
    parser.add_argument("--variant", default=None, help="Optional variant/trim")
    args = parser.parse_args()

    df = load_listings_for_analytics()
    trained = train_price_model(df)
    prediction = predict_listing_price(
        trained,
        brand=args.brand,
        model=args.model,
        production_year=args.year,
        mileage=args.mileage,
        body=args.body,
        chassis=args.chassis,
        variant=args.variant,
    )

    print("=" * 55)
    print("DIVAR CAR PRICE RECOMMENDATION")
    print("=" * 55)
    print(f"Model: {args.brand} {args.model} ({args.year}), {args.mileage:,} km")
    print(f"Body: {args.body} | Chassis: {args.chassis}")
    print(f"Recommended Price: {prediction['recommended_price']:,} Toman")
    print(f"Fair Range:        {prediction['price_low']:,} - {prediction['price_high']:,} Toman")
    print(f"Regression Metrics: {prediction['model_metrics']}")
    print(f"Similar Listings Stats: {prediction['similar_stats']}")
    if not prediction["similar_listings"].empty:
        print("\nTop Similar Divar Listings:")
        print(
            prediction["similar_listings"][
                ["title", "production_year", "mileage", "body", "chassis", "price"]
            ]
            .head(5)
            .to_string(index=False)
        )


if __name__ == "__main__":
    main()
