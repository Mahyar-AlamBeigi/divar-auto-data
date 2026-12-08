from pathlib import Path
import sys

import pandas as pd
import plotly.express as px
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.divar_auto_data.analytics.market_analysis import (
    compute_brand_model_summary,
    compute_market_overview,
    compute_mileage_price_buckets,
    compute_price_changes,
    compute_price_trends,
    compute_year_depreciation,
    load_listings_for_analytics,
    load_price_history_for_analytics,
)
from src.divar_auto_data.analytics.price_model import (
    BODY_STATUS_OPTIONS,
    CHASSIS_STATUS_OPTIONS,
    predict_listing_price,
    train_price_model,
)
from src.divar_auto_data.observability.monitoring import get_pipeline_health_report
from src.divar_auto_data.storage.postgres_storage import get_connection


@st.cache_data(ttl=120)
def fetch_dashboard_data():
    listings_df = load_listings_for_analytics()
    history_df = load_price_history_for_analytics()
    health_report = get_pipeline_health_report()

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, started_at, finished_at, status, duration_ms,
                       posts_collected, detail_failures,
                       raw_records_saved, processed_records_saved, price_changes_recorded
                FROM pipeline_runs
                ORDER BY started_at DESC
                LIMIT 25;
                """
            )
            run_rows = cur.fetchall()
            run_cols = [d[0] for d in cur.description]
    runs_df = pd.DataFrame(run_rows, columns=run_cols)
    return listings_df, history_df, health_report, runs_df


@st.cache_resource
def get_cached_price_model(cache_key: str, _listings_df: pd.DataFrame):
    _ = cache_key
    return train_price_model(_listings_df)


def format_toman(value: int | None) -> str:
    if value is None or pd.isna(value):
        return "-"
    return f"{int(value):,} تومان"


def _render_price_predictor_tab(listings_df: pd.DataFrame) -> None:
    st.subheader("پیشنهاد قیمت فروش خودرو (مدل رگرسیون + مقایسه آگهی‌های مشابه دیوار)")

    normal_df = listings_df[
        (listings_df["price_status"] == "normal") & listings_df["price"].notna()
    ].copy()
    if len(normal_df) < 5:
        st.warning("حداقل ۵ آگهی با قیمت معتبر برای آموزش مدل رگرسیون نیاز است.")
        return

    latest_ts = str(normal_df["last_seen_at"].max()) if "last_seen_at" in normal_df.columns else ""
    cache_key = f"{len(normal_df)}:{latest_ts}"
    trained_model = get_cached_price_model(cache_key, normal_df)

    brands = sorted(normal_df["brand"].dropna().unique().tolist())

    col_left, col_right = st.columns([1, 1])
    with col_left:
        selected_brand = st.selectbox("برند خودرو", brands)
        model_options = sorted(
            normal_df[normal_df["brand"] == selected_brand]["model"].dropna().unique().tolist()
        )
        selected_model = st.selectbox("مدل خودرو", model_options)

        subset_model = normal_df[
            (normal_df["brand"] == selected_brand) & (normal_df["model"] == selected_model)
        ]
        variant_options = ["پیش‌فرض (خودکار)"] + sorted(
            subset_model["variant"].dropna().unique().tolist()
        )
        selected_variant_label = st.selectbox("تیپ (اختیاری)", variant_options)
        selected_variant = (
            None if selected_variant_label == "پیش‌فرض (خودکار)" else selected_variant_label
        )

        years = pd.to_numeric(subset_model["production_year"], errors="coerce").dropna()
        default_year = int(years.median()) if not years.empty else 1400
        min_year = int(min(1360, years.min())) if not years.empty else 1360
        max_year = int(max(2026, years.max())) if not years.empty else 2026
        production_year = st.number_input(
            "سال تولید (مدل)",
            min_value=min_year,
            max_value=max_year,
            value=default_year,
            step=1,
        )

    with col_right:
        mileage = st.number_input(
            "کارکرد (کیلومتر)",
            min_value=0,
            max_value=1_500_000,
            value=50_000,
            step=5_000,
        )

        body_values = list(
            dict.fromkeys(
                BODY_STATUS_OPTIONS
                + sorted(normal_df["body"].dropna().unique().tolist())
            )
        )
        selected_body = st.selectbox("وضعیت رنگ / بدنه", body_values)

        chassis_values = list(
            dict.fromkeys(
                CHASSIS_STATUS_OPTIONS
                + sorted(normal_df["chassis"].dropna().unique().tolist())
            )
        )
        selected_chassis = st.selectbox("وضعیت شاسی", chassis_values)

        with st.expander("جزئیات تکمیلی (اختیاری)"):
            engines = ["خودکار"] + sorted(normal_df["engine"].dropna().unique().tolist())
            gearboxes = ["خودکار"] + sorted(normal_df["gearbox"].dropna().unique().tolist())
            colors = ["خودکار"] + sorted(normal_df["color"].dropna().unique().tolist())
            selected_engine = st.selectbox("وضعیت موتور", engines)
            selected_gearbox = st.selectbox("وضعیت گیربکس", gearboxes)
            selected_color = st.selectbox("رنگ خودرو", colors)

    if st.button("محاسبه قیمت پیشنهادی", type="primary"):
        prediction = predict_listing_price(
            trained_model,
            brand=selected_brand,
            model=selected_model,
            production_year=int(production_year),
            mileage=int(mileage),
            body=selected_body,
            chassis=selected_chassis,
            variant=selected_variant,
            engine=None if selected_engine == "خودکار" else selected_engine,
            gearbox=None if selected_gearbox == "خودکار" else selected_gearbox,
            color=None if selected_color == "خودکار" else selected_color,
        )

        st.divider()
        m1, m2, m3 = st.columns(3)
        m1.metric("قیمت پیشنهادی مدل رگرسیون", format_toman(prediction["recommended_price"]))
        m2.metric(
            "بازه منصفانه قیمت",
            f"{prediction['price_low']:,} تا {prediction['price_high']:,}",
        )
        m3.metric(
            "میانه قیمت آگهی‌های مشابه دیوار",
            format_toman(prediction["similar_stats"]["median_price"]),
        )

        metrics = prediction["model_metrics"]
        st.caption(
            f"الگوریتم: {metrics['algorithm']} | تعداد نمونه آموزشی: {metrics['training_samples']:,} | "
            f"R²: {metrics['r2']} | خطای درصدی (MAPE): {round(metrics['mape'] * 100, 1)}%"
        )

        similar_df = prediction["similar_listings"]
        if not similar_df.empty:
            st.subheader("مقایسه با آگهی‌های مشابه در دیوار")
            plot_df = similar_df.copy()
            plot_df["source"] = "آگهی مشابه دیوار"
            user_point = pd.DataFrame(
                [
                    {
                        "mileage": int(mileage),
                        "price": prediction["recommended_price"],
                        "title": f"خودروی شما ({selected_brand} {selected_model})",
                        "production_year": int(production_year),
                        "body": selected_body,
                        "chassis": selected_chassis,
                        "source": "قیمت پیشنهادی مدل",
                    }
                ]
            )
            chart_df = pd.concat([plot_df, user_point], ignore_index=True)
            fig = px.scatter(
                chart_df,
                x="mileage",
                y="price",
                color="source",
                hover_data=["title", "production_year", "body", "chassis"],
                title="موقعیت قیمت پیشنهادی نسبت به آگهی‌های مشابه (بر حسب کارکرد)",
            )
            st.plotly_chart(fig, use_container_width=True)

            display_cols = [
                col
                for col in [
                    "title",
                    "variant",
                    "production_year",
                    "mileage",
                    "body",
                    "chassis",
                    "price",
                    "location",
                    "divar_url",
                ]
                if col in similar_df.columns
            ]
            st.dataframe(
                similar_df[display_cols],
                column_config={
                    "divar_url": st.column_config.LinkColumn("لینک آگهی دیوار"),
                    "price": st.column_config.NumberColumn("قیمت (تومان)", format="%d"),
                    "mileage": st.column_config.NumberColumn("کارکرد", format="%d"),
                },
                use_container_width=True,
            )


def main():
    st.set_page_config(
        page_title="Divar Auto Data — Analytics & Price Predictor",
        layout="wide",
    )
    st.title("Divar Auto Data — Market Analytics, Live Monitoring & Price Predictor")

    try:
        listings_df, history_df, health_report, runs_df = fetch_dashboard_data()
    except Exception as exc:
        st.error(
            f"Could not connect to PostgreSQL: {exc}. "
            "Make sure PostgreSQL is running (`scripts/postgres_ctl.ps1 start`)."
        )
        return

    if listings_df.empty:
        st.warning("No listings found in PostgreSQL yet. Run the pipeline or backfill script first.")
        return

    with st.sidebar:
        st.header("Filters")
        if st.button("Refresh data from PostgreSQL"):
            st.cache_data.clear()
            st.rerun()

        origins = sorted(listings_df["origin"].dropna().unique().tolist())
        selected_origins = st.multiselect("Origin", origins, default=origins)

        filtered_df = listings_df[listings_df["origin"].isin(selected_origins)].copy()
        brands = sorted(filtered_df["brand"].dropna().unique().tolist())
        selected_brands = st.multiselect("Brand (optional)", brands)
        if selected_brands:
            filtered_df = filtered_df[filtered_df["brand"].isin(selected_brands)]

        normal_only = st.checkbox("Normal price status only", value=True)
        if normal_only:
            filtered_df = filtered_df[filtered_df["price_status"] == "normal"]

    overview = compute_market_overview(filtered_df)
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Listings", f"{overview['total_listings']:,}")
    col2.metric("Normal-Priced", f"{overview['normal_price_listings']:,}")
    col3.metric("Median Price", format_toman(overview["median_price"]))
    col4.metric("Average Price", format_toman(overview["avg_price"]))

    tab_predict, tab_market, tab_trends, tab_quality, tab_ops = st.tabs(
        [
            "پیشنهاد قیمت فروش",
            "Market Price Analysis",
            "Price Trends",
            "Data Quality",
            "Pipeline Monitoring",
        ]
    )

    with tab_predict:
        _render_price_predictor_tab(listings_df)

    with tab_market:
        brand_summary = compute_brand_model_summary(filtered_df)
        st.subheader("Top Brand / Model Median Prices")
        if not brand_summary.empty:
            top_models = brand_summary.head(20).copy()
            top_models["label"] = (
                top_models["brand"].fillna("") + " - " + top_models["model"].fillna("")
            )
            fig_models = px.bar(
                top_models,
                x="label",
                y="median_price",
                color="origin",
                hover_data=["listing_count", "avg_mileage"],
                title="Top 20 Models by Volume & Median Price",
            )
            st.plotly_chart(fig_models, use_container_width=True)
            st.dataframe(brand_summary, use_container_width=True)

        col_a, col_b = st.columns(2)
        with col_a:
            dep_df = compute_year_depreciation(filtered_df)
            if not dep_df.empty:
                fig_year = px.line(
                    dep_df,
                    x="production_year",
                    y="median_price",
                    color="origin",
                    markers=True,
                    title="Median Price by Production Year",
                )
                st.plotly_chart(fig_year, use_container_width=True)

        with col_b:
            mileage_df = compute_mileage_price_buckets(filtered_df)
            if not mileage_df.empty:
                fig_mileage = px.bar(
                    mileage_df,
                    x="mileage_bucket",
                    y="median_price",
                    color="origin",
                    barmode="group",
                    title="Median Price by Mileage Bracket",
                )
                st.plotly_chart(fig_mileage, use_container_width=True)

    with tab_trends:
        filtered_history = history_df[history_df["origin"].isin(selected_origins)].copy()
        if selected_brands:
            filtered_history = filtered_history[filtered_history["brand"].isin(selected_brands)]

        trends_df = compute_price_trends(filtered_history)
        if not trends_df.empty:
            fig_trend = px.line(
                trends_df,
                x="observed_date",
                y="median_price",
                color="origin",
                markers=True,
                title="Daily Median Price Trend",
            )
            st.plotly_chart(fig_trend, use_container_width=True)

        changes_df = compute_price_changes(filtered_history)
        st.subheader("Detected Price Changes")
        if changes_df.empty:
            st.info("No price changes detected yet. Price changes appear after subsequent scrapes.")
        else:
            st.dataframe(changes_df, use_container_width=True)

    with tab_quality:
        status_counts = (
            listings_df[listings_df["origin"].isin(selected_origins)]
            .groupby(["origin", "price_status"])
            .size()
            .reset_index(name="count")
        )
        fig_quality = px.bar(
            status_counts,
            x="origin",
            y="count",
            color="price_status",
            barmode="stack",
            title="Price Quality Breakdown by Origin",
        )
        st.plotly_chart(fig_quality, use_container_width=True)
        st.dataframe(status_counts, use_container_width=True)

    with tab_ops:
        status_label = "Healthy" if health_report["healthy"] else "Attention Needed"
        st.subheader(f"Health Status: {status_label}")
        if health_report["issues"]:
            for issue in health_report["issues"]:
                st.warning(issue)
        st.json(health_report["inventory"])
        if not runs_df.empty:
            st.subheader("Recent Pipeline Runs")
            st.dataframe(runs_df, use_container_width=True)


if __name__ == "__main__":
    main()
