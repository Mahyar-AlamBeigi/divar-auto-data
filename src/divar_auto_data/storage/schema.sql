-- PostgreSQL schema for Divar Auto Data pipeline

CREATE TABLE IF NOT EXISTS raw_listings (
    token TEXT PRIMARY KEY,
    origin TEXT,
    title TEXT,
    price TEXT,
    location TEXT,
    image_count INTEGER,
    brand TEXT,
    model TEXT,
    variant TEXT,
    breadcrumb TEXT,
    mileage TEXT,
    production_year TEXT,
    color TEXT,
    engine TEXT,
    chassis TEXT,
    body TEXT,
    gearbox TEXT,
    source_file TEXT,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_raw_listings_origin_brand_model
    ON raw_listings (origin, brand, model);

CREATE INDEX IF NOT EXISTS idx_raw_listings_last_seen_at
    ON raw_listings (last_seen_at DESC);


CREATE TABLE IF NOT EXISTS listings (
    token TEXT PRIMARY KEY REFERENCES raw_listings(token) ON DELETE CASCADE,
    origin TEXT,
    title TEXT,
    price BIGINT,
    price_status TEXT NOT NULL,
    location TEXT,
    image_count INTEGER,
    brand TEXT,
    model TEXT,
    variant TEXT,
    breadcrumb TEXT,
    mileage BIGINT,
    production_year SMALLINT,
    color TEXT,
    engine TEXT,
    chassis TEXT,
    body TEXT,
    gearbox TEXT,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_listings_origin_brand_model
    ON listings (origin, brand, model);

CREATE INDEX IF NOT EXISTS idx_listings_price
    ON listings (price);

CREATE INDEX IF NOT EXISTS idx_listings_production_year
    ON listings (production_year);

CREATE INDEX IF NOT EXISTS idx_listings_price_status
    ON listings (price_status);

CREATE INDEX IF NOT EXISTS idx_listings_last_seen_at
    ON listings (last_seen_at DESC);


CREATE TABLE IF NOT EXISTS listing_price_history (
    id BIGSERIAL PRIMARY KEY,
    token TEXT NOT NULL REFERENCES raw_listings(token) ON DELETE CASCADE,
    raw_price TEXT,
    price BIGINT,
    price_status TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_listing_price_history_token_observed UNIQUE (token, observed_at)
);

CREATE INDEX IF NOT EXISTS idx_price_history_token_observed
    ON listing_price_history (token, observed_at DESC);


CREATE TABLE IF NOT EXISTS pipeline_runs (
    id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL,
    finished_at TIMESTAMPTZ,
    status TEXT NOT NULL,
    duration_ms BIGINT,
    posts_collected INTEGER NOT NULL DEFAULT 0,
    detail_failures INTEGER NOT NULL DEFAULT 0,
    raw_records_saved INTEGER NOT NULL DEFAULT 0,
    processed_records_saved INTEGER NOT NULL DEFAULT 0,
    price_changes_recorded INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    notes TEXT
);

ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS duration_ms BIGINT;
ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS posts_collected INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS detail_failures INTEGER NOT NULL DEFAULT 0;
ALTER TABLE pipeline_runs ADD COLUMN IF NOT EXISTS error_message TEXT;

CREATE INDEX IF NOT EXISTS idx_pipeline_runs_started_at
    ON pipeline_runs (started_at DESC);


-- =========================================================
-- ANALYTICS & MONITORING VIEWS (Phase 5 & Phase 6 / Power BI)
-- =========================================================

CREATE OR REPLACE VIEW vw_market_summary AS
SELECT
    origin,
    brand,
    model,
    variant,
    production_year,
    COUNT(*) AS total_listings,
    COUNT(*) FILTER (WHERE price_status = 'normal') AS normal_price_listings,
    ROUND(AVG(price) FILTER (WHERE price_status = 'normal'))::BIGINT AS avg_price,
    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY price)
        FILTER (WHERE price_status = 'normal')::BIGINT AS median_price,
    MIN(price) FILTER (WHERE price_status = 'normal') AS min_price,
    MAX(price) FILTER (WHERE price_status = 'normal') AS max_price,
    ROUND(AVG(mileage))::BIGINT AS avg_mileage,
    MAX(last_seen_at) AS latest_seen_at
FROM listings
GROUP BY origin, brand, model, variant, production_year;


CREATE OR REPLACE VIEW vw_price_trends AS
SELECT
    DATE(h.observed_at AT TIME ZONE 'UTC') AS observed_date,
    l.origin,
    l.brand,
    l.model,
    COUNT(*) AS observations,
    COUNT(*) FILTER (WHERE h.price_status = 'normal') AS normal_observations,
    ROUND(AVG(h.price) FILTER (WHERE h.price_status = 'normal'))::BIGINT AS avg_price,
    PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY h.price)
        FILTER (WHERE h.price_status = 'normal')::BIGINT AS median_price
FROM listing_price_history h
JOIN listings l ON l.token = h.token
GROUP BY DATE(h.observed_at AT TIME ZONE 'UTC'), l.origin, l.brand, l.model;


CREATE OR REPLACE VIEW vw_price_changes AS
WITH ordered_history AS (
    SELECT
        h.id,
        h.token,
        h.price AS current_price,
        h.price_status,
        h.observed_at,
        LAG(h.price) OVER (PARTITION BY h.token ORDER BY h.observed_at, h.id) AS previous_price,
        LAG(h.observed_at) OVER (PARTITION BY h.token ORDER BY h.observed_at, h.id) AS previous_observed_at
    FROM listing_price_history h
)
SELECT
    o.token,
    l.origin,
    l.brand,
    l.model,
    l.variant,
    l.production_year,
    o.previous_price,
    o.current_price,
    (o.current_price - o.previous_price) AS price_diff,
    CASE
        WHEN o.previous_price > 0 THEN
            ROUND(((o.current_price - o.previous_price)::NUMERIC / o.previous_price) * 100, 2)
        ELSE NULL
    END AS price_diff_pct,
    o.previous_observed_at,
    o.observed_at
FROM ordered_history o
JOIN listings l ON l.token = o.token
WHERE o.previous_price IS NOT NULL
  AND o.current_price IS NOT NULL
  AND o.current_price <> o.previous_price;


CREATE OR REPLACE VIEW vw_data_quality_summary AS
SELECT
    origin,
    price_status,
    COUNT(*) AS listing_count,
    COUNT(*) FILTER (WHERE mileage IS NULL) AS missing_mileage_count,
    COUNT(*) FILTER (WHERE production_year IS NULL) AS missing_year_count,
    ROUND(
        (COUNT(*)::NUMERIC / NULLIF(SUM(COUNT(*)) OVER (PARTITION BY origin), 0)) * 100,
        2
    ) AS pct_within_origin
FROM listings
GROUP BY origin, price_status;


CREATE OR REPLACE VIEW vw_pipeline_health AS
SELECT
    id,
    started_at,
    finished_at,
    status,
    ROUND(COALESCE(duration_ms, 0) / 1000.0, 2) AS duration_seconds,
    posts_collected,
    detail_failures,
    raw_records_saved,
    processed_records_saved,
    price_changes_recorded,
    error_message,
    notes
FROM pipeline_runs
ORDER BY started_at DESC;
