from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_absolute_percentage_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler, TargetEncoder

from src.divar_auto_data.transformation.standardize import normalize_digits

NUMERIC_FEATURES = [
    "vehicle_age",
    "mileage",
    "log1p_mileage",
    "body_severity",
    "chassis_severity",
]

HIGH_CARDINALITY_FEATURES = [
    "brand",
    "model",
    "variant",
]

LOW_CARDINALITY_FEATURES = [
    "origin",
    "body",
    "chassis",
    "engine",
    "gearbox",
    "color",
]

CATEGORICAL_FEATURES = HIGH_CARDINALITY_FEATURES + LOW_CARDINALITY_FEATURES

BODY_STATUS_OPTIONS = [
    "سالم و بی‌خط و خش",
    "خط و خش جزیی",
    "صافکاری بی‌رنگ",
    "رنگ‌شدگی در ۱ ناحیه",
    "رنگ‌شدگی در ۲ ناحیه",
    "رنگ‌شدگی در ۳ ناحیه",
    "رنگ‌شدگی در ۴ ناحیه",
    "رنگ‌شدگی در ۵ ناحیه",
    "دوررنگ",
    "تمام‌رنگ",
    "تصادفی",
]

CHASSIS_STATUS_OPTIONS = [
    "سالم و پلمپ",
    "تعیین‌نشده",
    "ضربه‌خورده",
]


def to_gregorian_year(year: Any) -> float:
    """Convert Jalali (1300-1499) or Gregorian (1900-2100) year into Gregorian year."""
    if year is None or pd.isna(year):
        return np.nan
    y = int(year)
    if 1300 <= y <= 1499:
        return float(y + 621)
    if 1900 <= y <= 2100:
        return float(y)
    return np.nan


def compute_body_severity(value: Any) -> int:
    """Map Persian body/paint condition string to an ordinal damage score (0=mint, 9=severe)."""
    if value is None or pd.isna(value):
        return 1
    text = normalize_digits(value)
    if not text:
        return 1
    if "سالم" in text and "خط" in text:
        return 0
    if "خط و خش" in text or "صافکاری بی‌رنگ" in text or "صافکاری بی رنگ" in text:
        return 1
    if "تصادفی" in text:
        return 9
    if "تمام" in text and "رنگ" in text:
        return 8
    if "دوررنگ" in text or "دور رنگ" in text:
        return 7
    match = re.search(r"(\d+)\s*ناحیه", text)
    if match:
        areas = int(match.group(1))
        return min(6, 1 + areas)
    if "رنگ" in text:
        return 3
    return 1


def compute_chassis_severity(value: Any) -> int:
    """Map Persian chassis condition string to ordinal score (0=intact, 1=unknown, 2=damaged)."""
    if value is None or pd.isna(value):
        return 1
    text = normalize_digits(value)
    if not text or "تعیین" in text:
        return 1
    if "سالم" in text or "پلمپ" in text:
        return 0
    if any(word in text for word in ["ضربه", "رنگ", "جوش", "تصادف", "تعویض"]):
        return 2
    return 1


def engineer_car_features(
    df: pd.DataFrame,
    reference_year: int | None = None,
) -> pd.DataFrame:
    """Create regression features from raw/standardized listing attributes."""
    work = df.copy()
    ref_year = reference_year or datetime.now(timezone.utc).year

    if "production_year" in work.columns:
        greg_years = work["production_year"].apply(to_gregorian_year)
    else:
        greg_years = pd.Series(np.nan, index=work.index)

    work["gregorian_year"] = greg_years
    work["vehicle_age"] = (ref_year - work["gregorian_year"]).clip(lower=0)

    mileage_series = pd.to_numeric(work.get("mileage"), errors="coerce").clip(lower=0)
    work["mileage"] = mileage_series
    work["log1p_mileage"] = np.log1p(mileage_series)

    work["body_severity"] = work.get("body", pd.Series(None, index=work.index)).apply(
        compute_body_severity
    )
    work["chassis_severity"] = work.get("chassis", pd.Series(None, index=work.index)).apply(
        compute_chassis_severity
    )

    for col in CATEGORICAL_FEATURES:
        if col not in work.columns:
            work[col] = "نامشخص"
        else:
            work[col] = (
                work[col]
                .fillna("نامشخص")
                .astype(str)
                .str.strip()
                .replace("", "نامشخص")
            )

    return work


@dataclass
class TrainedPriceModel:
    pipeline: Pipeline
    algorithm_name: str
    reference_year: int
    metrics: dict
    training_df: pd.DataFrame


def _build_sklearn_pipeline(sample_count: int) -> tuple[Pipeline, str]:
    numeric_transformer = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="median")),
            ("scaler", StandardScaler()),
        ]
    )
    low_card_transformer = Pipeline(
        steps=[
            ("imputer", SimpleImputer(strategy="constant", fill_value="نامشخص")),
            ("encoder", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
        ]
    )

    if sample_count >= 25:
        high_card_transformer = Pipeline(
            steps=[
                ("imputer", SimpleImputer(strategy="constant", fill_value="نامشخص")),
                (
                    "target_enc",
                    TargetEncoder(target_type="continuous", smooth="auto", cv=5, random_state=42),
                ),
            ]
        )
        preprocessor = ColumnTransformer(
            transformers=[
                ("num", numeric_transformer, NUMERIC_FEATURES),
                ("high_cat", high_card_transformer, HIGH_CARDINALITY_FEATURES),
                ("low_cat", low_card_transformer, LOW_CARDINALITY_FEATURES),
            ]
        )
        regressor = HistGradientBoostingRegressor(
            max_iter=300,
            learning_rate=0.05,
            max_depth=6,
            min_samples_leaf=min(8, max(3, sample_count // 40)),
            l2_regularization=1.0,
            random_state=42,
        )
        algo_name = "HistGradientBoostingRegressor"
    else:
        preprocessor = ColumnTransformer(
            transformers=[
                ("num", numeric_transformer, NUMERIC_FEATURES),
                ("cat", low_card_transformer, CATEGORICAL_FEATURES),
            ]
        )
        regressor = Ridge(alpha=1.0)
        algo_name = "Ridge"

    model = Pipeline(steps=[("preprocessor", preprocessor), ("regressor", regressor)])
    return model, algo_name


def train_price_model(
    df: pd.DataFrame,
    reference_year: int | None = None,
) -> TrainedPriceModel:
    """
    Train a log-price regression model on normal-priced Divar vehicle listings.
    """
    if df.empty:
        raise ValueError("Cannot train price model on an empty DataFrame.")

    clean_df = df.copy()
    if "price_status" in clean_df.columns:
        clean_df = clean_df[clean_df["price_status"] == "normal"].copy()

    clean_df["price"] = pd.to_numeric(clean_df["price"], errors="coerce")
    clean_df = clean_df[clean_df["price"].notna() & (clean_df["price"] > 0)].copy()

    if "brand" in clean_df.columns:
        clean_df = clean_df[clean_df["brand"].notna()].copy()
    if "model" in clean_df.columns:
        clean_df = clean_df[clean_df["model"].notna()].copy()

    if len(clean_df) < 5:
        raise ValueError(
            f"At least 5 valid normal-priced listings are required to train (got {len(clean_df)})."
        )

    ref_year = reference_year or datetime.now(timezone.utc).year
    features_df = engineer_car_features(clean_df, reference_year=ref_year)
    X = features_df[NUMERIC_FEATURES + CATEGORICAL_FEATURES]
    y_log = np.log1p(clean_df["price"].astype(float))
    y_actual = clean_df["price"].astype(float)

    if len(clean_df) >= 25:
        X_train, X_val, y_train_log, y_val_log, _, y_val_actual = train_test_split(
            X, y_log, y_actual, test_size=0.2, random_state=42
        )
        eval_pipeline, algo_name = _build_sklearn_pipeline(len(X_train))
        eval_pipeline.fit(X_train, y_train_log)
        val_pred = np.expm1(eval_pipeline.predict(X_val)).clip(min=0)
        r2 = float(r2_score(y_val_actual, val_pred))
        mae = float(mean_absolute_error(y_val_actual, val_pred))
        mape = float(mean_absolute_percentage_error(y_val_actual, val_pred))
        eval_split = "holdout_20pct"
    else:
        eval_pipeline, algo_name = _build_sklearn_pipeline(len(X))
        eval_pipeline.fit(X, y_log)
        val_pred = np.expm1(eval_pipeline.predict(X)).clip(min=0)
        r2 = float(r2_score(y_actual, val_pred))
        mae = float(mean_absolute_error(y_actual, val_pred))
        mape = float(mean_absolute_percentage_error(y_actual, val_pred))
        eval_split = "in_sample"

    final_pipeline, algo_name = _build_sklearn_pipeline(len(X))
    final_pipeline.fit(X, y_log)

    metrics = {
        "algorithm": algo_name,
        "training_samples": int(len(clean_df)),
        "evaluation": eval_split,
        "r2": round(r2, 4),
        "mae": int(round(mae)),
        "mape": round(mape, 4),
    }

    stored_df = clean_df.copy()
    stored_df["gregorian_year"] = features_df["gregorian_year"]
    stored_df["body_severity"] = features_df["body_severity"]
    stored_df["chassis_severity"] = features_df["chassis_severity"]

    return TrainedPriceModel(
        pipeline=final_pipeline,
        algorithm_name=algo_name,
        reference_year=ref_year,
        metrics=metrics,
        training_df=stored_df,
    )


def find_similar_listings(
    training_df: pd.DataFrame,
    brand: str,
    model: str,
    production_year: int,
    mileage: int,
    body: str = "سالم و بی‌خط و خش",
    chassis: str = "سالم و پلمپ",
    variant: str | None = None,
    limit: int = 10,
) -> pd.DataFrame:
    """Retrieve and rank the most similar real Divar listings for the user's vehicle."""
    if training_df.empty:
        return pd.DataFrame()

    subset = training_df[
        (training_df["brand"] == brand) & (training_df["model"] == model)
    ].copy()

    if subset.empty:
        subset = training_df[training_df["brand"] == brand].copy()

    if subset.empty:
        return pd.DataFrame()

    user_greg_year = to_gregorian_year(production_year)
    user_body_sev = compute_body_severity(body)
    user_chassis_sev = compute_chassis_severity(chassis)

    if "gregorian_year" not in subset.columns:
        subset["gregorian_year"] = subset["production_year"].apply(to_gregorian_year)
    if "body_severity" not in subset.columns:
        subset["body_severity"] = subset.get("body", pd.Series(None, index=subset.index)).apply(
            compute_body_severity
        )
    if "chassis_severity" not in subset.columns:
        subset["chassis_severity"] = subset.get("chassis", pd.Series(None, index=subset.index)).apply(
            compute_chassis_severity
        )

    year_diff = (
        (subset["gregorian_year"] - user_greg_year).abs().fillna(5.0)
        if not np.isnan(user_greg_year)
        else pd.Series(0.0, index=subset.index)
    )
    mileage_num = pd.to_numeric(subset["mileage"], errors="coerce").fillna(mileage)
    mileage_diff = (mileage_num - float(mileage)).abs() / 50_000.0
    body_diff = (subset["body_severity"] - user_body_sev).abs()
    chassis_diff = (subset["chassis_severity"] - user_chassis_sev).abs()

    variant_penalty = 0.0
    if variant and "variant" in subset.columns:
        variant_penalty = (subset["variant"].fillna("") != variant).astype(float) * 0.5

    subset["similarity_distance"] = (
        (year_diff * 1.5)
        + mileage_diff
        + (body_diff * 0.8)
        + (chassis_diff * 1.2)
        + variant_penalty
    )

    if "token" in subset.columns:
        subset["divar_url"] = "https://divar.ir/v/" + subset["token"].astype(str)

    cols = [
        col
        for col in [
            "token",
            "title",
            "brand",
            "model",
            "variant",
            "production_year",
            "mileage",
            "body",
            "chassis",
            "color",
            "price",
            "location",
            "divar_url",
            "similarity_distance",
        ]
        if col in subset.columns
    ]
    return subset.sort_values(["similarity_distance", "price"]).head(limit)[cols].reset_index(
        drop=True
    )


def _infer_defaults_from_training(
    training_df: pd.DataFrame,
    brand: str,
    model: str,
) -> dict[str, str]:
    subset = training_df[
        (training_df["brand"] == brand) & (training_df["model"] == model)
    ]
    if subset.empty:
        subset = training_df[training_df["brand"] == brand]
    if subset.empty:
        subset = training_df

    defaults = {}
    for col in ["origin", "variant", "engine", "gearbox", "color"]:
        if col in subset.columns and not subset[col].dropna().empty:
            defaults[col] = str(subset[col].dropna().mode().iloc[0])
        else:
            defaults[col] = "نامشخص"
    return defaults


def predict_listing_price(
    trained_model: TrainedPriceModel,
    brand: str,
    model: str,
    production_year: int,
    mileage: int,
    body: str = "سالم و بی‌خط و خش",
    chassis: str = "سالم و پلمپ",
    variant: str | None = None,
    origin: str | None = None,
    engine: str | None = None,
    gearbox: str | None = None,
    color: str | None = None,
    similar_limit: int = 10,
) -> dict:
    """
    Predict a recommended selling price using the fitted regression model and
    attach comparable Divar listings.
    """
    inferred = _infer_defaults_from_training(trained_model.training_df, brand=brand, model=model)

    input_row = {
        "origin": origin or inferred["origin"],
        "brand": brand,
        "model": model,
        "variant": variant or inferred["variant"],
        "production_year": int(production_year),
        "mileage": int(mileage),
        "body": body,
        "chassis": chassis,
        "engine": engine or inferred["engine"],
        "gearbox": gearbox or inferred["gearbox"],
        "color": color or inferred["color"],
    }

    features = engineer_car_features(
        pd.DataFrame([input_row]),
        reference_year=trained_model.reference_year,
    )
    X_pred = features[NUMERIC_FEATURES + CATEGORICAL_FEATURES]
    predicted_log = float(trained_model.pipeline.predict(X_pred)[0])
    recommended_price = max(0, int(round(np.expm1(predicted_log) / 1_000_000) * 1_000_000))

    band_ratio = min(0.20, max(0.06, trained_model.metrics.get("mape", 0.12)))
    price_low = max(0, int(round((recommended_price * (1.0 - band_ratio)) / 1_000_000) * 1_000_000))
    price_high = max(
        recommended_price,
        int(round((recommended_price * (1.0 + band_ratio)) / 1_000_000) * 1_000_000),
    )

    similar_df = find_similar_listings(
        trained_model.training_df,
        brand=brand,
        model=model,
        production_year=production_year,
        mileage=mileage,
        body=body,
        chassis=chassis,
        variant=variant,
        limit=similar_limit,
    )

    similar_stats = {
        "count": int(len(similar_df)),
        "median_price": (
            int(similar_df["price"].median()) if not similar_df.empty else None
        ),
        "avg_price": (
            int(round(similar_df["price"].mean())) if not similar_df.empty else None
        ),
        "min_price": int(similar_df["price"].min()) if not similar_df.empty else None,
        "max_price": int(similar_df["price"].max()) if not similar_df.empty else None,
    }

    return {
        "recommended_price": recommended_price,
        "price_low": price_low,
        "price_high": price_high,
        "input": input_row,
        "similar_stats": similar_stats,
        "similar_listings": similar_df,
        "model_metrics": trained_model.metrics,
    }
