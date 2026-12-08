from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

from src.divar_auto_data.storage.path_builder import (
    build_storage_path
)


def _read_csv(path):
    """Read a CSV while preserving token as a string."""
    return pd.read_csv(path, dtype={"token": str})


def _write_csv_atomic(df, path):
    """Write to a temporary file before replacing the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    df.to_csv(temp_path, index=False, encoding="utf-8-sig")
    temp_path.replace(path)


def _utc_now_iso():
    """Return current UTC time in ISO 8601 format."""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _is_missing_timestamp(value):
    """Check whether a timestamp is missing."""
    return value is None or pd.isna(value) or not str(value).strip()


def save_partitioned_posts(posts, data_root, observed_at=None):
    """
    Save vehicle listings into partitioned CSV files.

    Features:
    - Partition records by origin, brand, model and variant.
    - Upsert records using token.
    - Maintain a global token index.
    - Preserve first_seen_at across updates and moves.
    - Update last_seen_at whenever a listing is observed.
    """
    if not posts:
        print("No posts to save.")
        return

    data_root = Path(data_root)
    data_root.mkdir(parents=True, exist_ok=True)
    observed_at = observed_at or _utc_now_iso()
    index_path = data_root / "token_index.csv"

    # Validate and keep the latest incoming record per token
    incoming = {}
    for post in posts:
        token = post.get("token")
        if token is None or not str(token).strip():
            raise ValueError("Every post must have a valid token.")
        record = dict(post)
        record["token"] = str(token)
        incoming[record["token"]] = record

    # Load global token index
    if index_path.exists():
        index_df = _read_csv(index_path)
        if not {"token", "file_path"}.issubset(index_df.columns):
            raise ValueError("Invalid token index structure.")
        token_index = dict(zip(index_df["token"], index_df["file_path"]))
    else:
        token_index = {}

    # Determine destination paths
    destinations = {}
    records_by_path = {}
    for token, record in incoming.items():
        destination = build_storage_path(record, data_root)
        relative_path = destination.relative_to(data_root).as_posix()
        destinations[token] = relative_path
        records_by_path.setdefault(relative_path, []).append(record)

    # Find records that need to move and preserve historical timestamps
    tokens_to_remove = {}
    preserved_first_seen = {}

    for token, new_path in destinations.items():
        old_path = token_index.get(token)
        if old_path and old_path != new_path:
            tokens_to_remove.setdefault(old_path, set()).add(token)

    for old_relative_path, tokens in tokens_to_remove.items():
        old_file = data_root / old_relative_path
        if not old_file.exists():
            continue

        old_df = _read_csv(old_file)

        # استخراج first_seen_at قبل از حذف برای جلوگیری از پاک شدن تاریخچه هنگام جابه‌جایی
        if "first_seen_at" in old_df.columns:
            for _, row in old_df[old_df["token"].astype(str).isin(tokens)].iterrows():
                val = row["first_seen_at"]
                if not _is_missing_timestamp(val):
                    preserved_first_seen[str(row["token"])] = str(val)

        old_df = old_df[~old_df["token"].astype(str).isin(tokens)]
        _write_csv_atomic(old_df, old_file)

    # Upsert records into their destination CSV files
    for relative_path, records in records_by_path.items():
        destination = data_root / relative_path

        existing_first_seen = {}
        old_df = pd.DataFrame()

        if destination.exists():
            old_df = _read_csv(destination)
            if "first_seen_at" in old_df.columns:
                for _, row in old_df.iterrows():
                    val = row["first_seen_at"]
                    if not _is_missing_timestamp(val):
                        existing_first_seen[str(row["token"])] = str(val)

        # تنظیم مقادیر زمانی رکوردها
        for r in records:
            token_str = str(r["token"])
            prior_first_seen = (
                preserved_first_seen.get(token_str)
                or existing_first_seen.get(token_str)
                or r.get("first_seen_at")
            )

            if _is_missing_timestamp(prior_first_seen):
                r["first_seen_at"] = observed_at
            else:
                r["first_seen_at"] = str(prior_first_seen)

            r["last_seen_at"] = observed_at

        new_df = pd.DataFrame(records)

        if not old_df.empty:
            combined_df = pd.concat([old_df, new_df], ignore_index=True)
        else:
            combined_df = new_df

        combined_df = combined_df.drop_duplicates(subset=["token"], keep="last")
        _write_csv_atomic(combined_df, destination)

    # Update global token index
    for token, relative_path in destinations.items():
        token_index[token] = relative_path

    index_df = pd.DataFrame(
        [{"token": token, "file_path": relative_path} for token, relative_path in token_index.items()]
    )
    _write_csv_atomic(index_df, index_path)