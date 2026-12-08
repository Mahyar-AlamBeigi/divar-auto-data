import re
import pandas as pd

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ARABIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
ENGLISH_DIGITS = "0123456789"

DIGIT_TRANSLATION = str.maketrans(
    PERSIAN_DIGITS + ARABIC_DIGITS,
    ENGLISH_DIGITS + ENGLISH_DIGITS
)


def normalize_digits(value):
    if pd.isna(value) or value is None:
        return ""
    return str(value).translate(DIGIT_TRANSLATION).strip()


def parse_integer(value):
    if pd.isna(value) or not value:
        return pd.NA

    val_str = normalize_digits(value)

    if any(keyword in val_str for keyword in ["قسط", "پیش", "چک", "ودیعه"]):
        return pd.NA

    digits = re.sub(r"[^\d]", "", val_str)
    if not digits:
        return pd.NA

    return int(digits)


def parse_production_year(value):
    if pd.isna(value) or not value:
        return pd.NA, pd.NA

    val_str = normalize_digits(value)
    years = [int(y) for y in re.findall(r"\d{4}", val_str)]

    if len(years) == 2:
        y1, y2 = years[0], years[1]
        if (1300 <= y1 <= 1499) and (1900 <= y2 <= 2100):
            return y1, y2
        elif (1900 <= y1 <= 2100) and (1300 <= y2 <= 1499):
            return y2, y1
        return y1, y2

    if len(years) == 1:
        year = years[0]
        if 1300 <= year <= 1499:
            return year, pd.NA
        if 1900 <= year <= 2100:
            return pd.NA, year

    return pd.NA, pd.NA


def select_production_year(value, origin):
    """
    قانون ثابت:
    - برای داخلی و مونتاژی فقط سال شمسی پذیرفته می‌شود.
    - برای وارداتی فقط سال میلادی پذیرفته می‌شود.
    """
    solar_year, gregorian_year = parse_production_year(value)

    if origin in {"domestic", "assembly"}:
        return solar_year

    if origin == "foreign":
        return gregorian_year

    return pd.NA


def classify_price(price):
    if pd.isna(price):
        return "missing"

    s_price = str(price)
    if len(set(s_price)) == 1 or s_price in "123456789012":
        return "fake_outlier"

    if price < 100_000_000:
        return "needs_review"

    return "normal"


def standardize_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()

    df["price"] = df["price"].apply(parse_integer).astype("Int64")
    df["mileage"] = df["mileage"].apply(parse_integer).astype("Int64")

    df["production_year"] = [
        select_production_year(year, origin)
        for year, origin in zip(df["production_year"], df.get("origin", ["domestic"] * len(df)))
    ]
    df["production_year"] = pd.Series(df["production_year"], dtype="Int64")
    df["price_status"] = df["price"].apply(classify_price)

    return df