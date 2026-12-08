
import pandas as pd

from src.divar_auto_data.storage.partitioned_csv_storage import (
    save_partitioned_posts
)


def test_insert_new_records(tmp_path):

    posts = [
        {
            "token": "A",
            "origin": "domestic",
            "brand": "پژو",
            "model": "206",
            "variant": "تیپ 5",
            "price": 100
        },
        {
            "token": "B",
            "origin": "foreign",
            "brand": "Toyota",
            "model": "Corolla",
            "variant": "Hybrid",
            "price": 200
        }
    ]

    save_partitioned_posts(posts, tmp_path)

    domestic_file = (
        tmp_path / "domestic" / "پژو"
        / "206" / "تیپ 5" / "data.csv"
    )

    foreign_file = (
        tmp_path / "foreign" / "Toyota"
        / "Corolla" / "data.csv"
    )

    assert domestic_file.exists()
    assert foreign_file.exists()

    index = pd.read_csv(tmp_path / "token_index.csv")

    assert len(index) == 2


def test_upsert_existing_record(tmp_path):

    first_record = {
        "token": "A",
        "origin": "domestic",
        "brand": "پژو",
        "model": "206",
        "variant": "تیپ 5",
        "price": 100
    }

    updated_record = {
        **first_record,
        "price": 150
    }

    save_partitioned_posts([first_record], tmp_path)
    save_partitioned_posts([updated_record], tmp_path)

    file_path = (
        tmp_path / "domestic" / "پژو"
        / "206" / "تیپ 5" / "data.csv"
    )

    df = pd.read_csv(file_path)

    assert len(df) == 1
    assert df.iloc[0]["price"] == 150


def test_move_record_after_reclassification(tmp_path):

    original_record = {
        "token": "A",
        "origin": "domestic",
        "brand": "پژو",
        "model": "206",
        "variant": "تیپ 5",
        "price": 100
    }

    updated_record = {
        "token": "A",
        "origin": "assembly",
        "brand": "پژو",
        "model": "206",
        "variant": "تیپ 5",
        "price": 150
    }

    save_partitioned_posts([original_record], tmp_path)
    save_partitioned_posts([updated_record], tmp_path)

    old_file = (
        tmp_path / "domestic" / "پژو"
        / "206" / "تیپ 5" / "data.csv"
    )

    new_file = (
        tmp_path / "assembly" / "پژو"
        / "206" / "تیپ 5" / "data.csv"
    )

    old_df = pd.read_csv(old_file)
    new_df = pd.read_csv(new_file)

    assert len(old_df) == 0
    assert len(new_df) == 1
    assert new_df.iloc[0]["price"] == 150

    index = pd.read_csv(tmp_path / "token_index.csv")

    assert len(index) == 1
    assert index.iloc[0]["file_path"] == (
        "assembly/پژو/206/تیپ 5/data.csv"
    )

def test_save_partitioned_posts_creates_timestamps(tmp_path):
    """ثبت هر دو زمان برای آگهی جدید"""
    posts = [
        {
            "token": "tok_1",
            "origin": "domestic",
            "brand": "پژو",
            "model": "206",
            "price": "500000000"
        }
    ]
    time_1 = "2026-11-10T10:00:00Z"
    save_partitioned_posts(posts, tmp_path, observed_at=time_1)

    csv_file = tmp_path / "domestic" / "پژو" / "206" / "data.csv"
    df = pd.read_csv(csv_file, dtype=str)

    assert df.loc[0, "first_seen_at"] == time_1
    assert df.loc[0, "last_seen_at"] == time_1


def test_save_partitioned_posts_preserves_first_seen_on_update(tmp_path):
    """ثابت ماندن first_seen_at و به‌روزرسانی last_seen_at در مشاهده مجدد"""
    posts_1 = [
        {"token": "tok_1", "origin": "domestic", "brand": "پژو", "model": "206", "price": "500000000"}
    ]
    time_1 = "2026-11-10T10:00:00Z"
    save_partitioned_posts(posts_1, tmp_path, observed_at=time_1)

    # مشاهده مجدد با تغییر قیمت در زمان بعدی
    time_2 = "2026-11-11T12:00:00Z"
    posts_2 = [
        {"token": "tok_1", "origin": "domestic", "brand": "پژو", "model": "206", "price": "490000000"}
    ]
    save_partitioned_posts(posts_2, tmp_path, observed_at=time_2)

    csv_file = tmp_path / "domestic" / "پژو" / "206" / "data.csv"
    df = pd.read_csv(csv_file, dtype=str)

    assert len(df) == 1
    assert df.loc[0, "price"] == "490000000"
    assert df.loc[0, "first_seen_at"] == time_1
    assert df.loc[0, "last_seen_at"] == time_2


def test_save_partitioned_posts_preserves_first_seen_across_partition_move(tmp_path):
    """حفظ first_seen_at هنگامی که دسته‌بندی یا تیپ تغییر کرده و فایل جابه‌جا می‌شود"""
    time_1 = "2026-11-10T10:00:00Z"
    posts_1 = [
        {"token": "tok_move", "origin": "domestic", "brand": "پژو", "model": "206", "variant": "تیپ ۲"}
    ]
    save_partitioned_posts(posts_1, tmp_path, observed_at=time_1)

    time_2 = "2026-11-12T09:00:00Z"
    posts_2 = [
        {"token": "tok_move", "origin": "domestic", "brand": "پژو", "model": "206", "variant": "تیپ ۵"}
    ]
    save_partitioned_posts(posts_2, tmp_path, observed_at=time_2)

    old_file = tmp_path / "domestic" / "پژو" / "206" / "تیپ ۲" / "data.csv"
    new_file = tmp_path / "domestic" / "پژو" / "206" / "تیپ ۵" / "data.csv"

    df_old = pd.read_csv(old_file, dtype=str)
    assert len(df_old) == 0

    df_new = pd.read_csv(new_file, dtype=str)
    assert len(df_new) == 1
    assert df_new.loc[0, "token"] == "tok_move"
    assert df_new.loc[0, "first_seen_at"] == time_1
    assert df_new.loc[0, "last_seen_at"] == time_2