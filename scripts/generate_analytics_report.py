from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from src.divar_auto_data.analytics.market_analysis import export_analytics_reports


def main():
    output_dir = PROJECT_ROOT / "data" / "analytics"
    summary = export_analytics_reports(output_dir)

    overview = summary["overview"]
    print("=" * 50)
    print("DIVAR AUTO MARKET ANALYTICS SUMMARY")
    print("=" * 50)
    print(f"Total listings: {overview['total_listings']}")
    print(f"Normal-priced listings: {overview['normal_price_listings']}")
    print(f"Median price (Toman): {overview['median_price']}")
    print(f"Average price (Toman): {overview['avg_price']}")
    print(f"Origins: {overview['origins']}")
    print(f"Price status: {overview['price_status']}")
    print(f"Reports exported to: {summary['output_dir']}")


if __name__ == "__main__":
    main()
