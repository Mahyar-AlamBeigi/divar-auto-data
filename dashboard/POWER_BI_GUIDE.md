# Power BI & Interactive Dashboard Guide

## Option 1 — Run the Built-in Interactive Dashboard (Streamlit)

Ensure PostgreSQL is running:

```powershell
powershell -ExecutionPolicy Bypass -File scripts/postgres_ctl.ps1 start
```

Launch the dashboard:

```powershell
python -m streamlit run dashboard/app.py
```

---

## Option 2 — Connect Power BI Desktop to PostgreSQL

1. Start PostgreSQL (`scripts/postgres_ctl.ps1 start`).
2. Open **Power BI Desktop**.
3. Go to **Home → Get Data → Database → PostgreSQL database**.
4. Enter connection details:
   - **Server:** `localhost:5432`
   - **Database:** `divar_cars`
   - **Data Connectivity mode:** `Import` (or `DirectQuery`)
   - **Credentials:** Database username `postgres`, password `postgres` (or your `.env` credentials).
5. Select these tables and views from the Navigator:
   - `listings`
   - `listing_price_history`
   - `vw_market_summary`
   - `vw_price_trends`
   - `vw_price_changes`
   - `vw_data_quality_summary`
   - `vw_pipeline_health`
6. In **Model view**, verify the `1:*` relationship on `token` between `listings[token]` and `listing_price_history[token]`.

### Recommended DAX Measures

```dax
Normal Listings =
CALCULATE(COUNTROWS(listings), listings[price_status] = "normal")

Median Price (Toman) =
CALCULATE(MEDIAN(listings[price]), listings[price_status] = "normal")

Average Price (Toman) =
CALCULATE(AVERAGE(listings[price]), listings[price_status] = "normal")

Price Change Rate % =
DIVIDE(
    COUNTROWS(vw_price_changes),
    DISTINCTCOUNT(listings[token]),
    0
)
```

### Suggested Report Pages

1. **Market Overview:** KPI cards (`Normal Listings`, `Median Price`, `Average Price`), origin donut chart, top 10 brands bar chart.
2. **Depreciation & Mileage:** Line chart (`production_year` vs `Median Price`), scatter/bar chart (`mileage` vs `price`), slicers for `origin`, `brand`, `model`, `gearbox`.
3. **Price Trends:** Date axis from `vw_price_trends`, table of recent price drops/increases from `vw_price_changes`.
4. **Data Quality & Ops:** Stacked bar from `vw_data_quality_summary`, pipeline execution history table from `vw_pipeline_health`.
