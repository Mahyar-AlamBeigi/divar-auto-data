-- Analytical & Power BI queries for the divar_cars PostgreSQL database

-- 1. Core listings table (Power BI Fact / Detail table)
SELECT
    token,
    origin,
    brand,
    model,
    variant,
    production_year,
    price,
    price_status,
    mileage,
    color,
    engine,
    chassis,
    body,
    gearbox,
    location,
    image_count,
    first_seen_at,
    last_seen_at
FROM listings;

-- 2. Market summary view (Pre-aggregated by origin, brand, model, variant, year)
SELECT * FROM vw_market_summary
ORDER BY total_listings DESC;

-- 3. Daily price trend view
SELECT * FROM vw_price_trends
ORDER BY observed_date DESC, origin;

-- 4. Price change movers view
SELECT * FROM vw_price_changes
ORDER BY observed_at DESC;

-- 5. Data quality summary view
SELECT * FROM vw_data_quality_summary
ORDER BY origin, listing_count DESC;

-- 6. Pipeline health & reliability view
SELECT * FROM vw_pipeline_health
ORDER BY started_at DESC;
