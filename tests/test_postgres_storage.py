from datetime import datetime, timezone

import pandas as pd
import pytest

from src.divar_auto_data.storage.postgres_storage import (
    finish_pipeline_run,
    init_schema,
    load_raw_listings_df,
    save_processed_listings_postgres,
    save_raw_listings_postgres,
    start_pipeline_run,
)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = []
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if "SELECT DISTINCT ON (token)" in sql:
            self._rows = list(self.conn.latest_history_rows)
        elif "FROM raw_listings" in sql:
            self.description = [(col,) for col in self.conn.raw_columns]
            self._rows = list(self.conn.raw_rows)
        elif "RETURNING id" in sql:
            self._rows = [(42,)]
        else:
            self._rows = []

    def executemany(self, sql, seq_of_params):
        self.conn.executemany_calls.append((sql, list(seq_of_params)))

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class FakeConnection:
    def __init__(self, latest_history_rows=None, raw_columns=None, raw_rows=None):
        self.executed = []
        self.executemany_calls = []
        self.committed = False
        self.rolled_back = False
        self.closed = False
        self.latest_history_rows = latest_history_rows or []
        self.raw_columns = raw_columns or []
        self.raw_rows = raw_rows or []

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def test_init_schema_executes_ddl():
    conn = FakeConnection()
    init_schema(conn=conn)

    assert len(conn.executed) == 1
    ddl = conn.executed[0][0]
    assert "CREATE TABLE IF NOT EXISTS raw_listings" in ddl
    assert "CREATE TABLE IF NOT EXISTS listings" in ddl
    assert "CREATE TABLE IF NOT EXISTS listing_price_history" in ddl
    assert "CREATE TABLE IF NOT EXISTS pipeline_runs" in ddl


def test_save_raw_listings_postgres_deduplicates_and_parses_timestamps():
    conn = FakeConnection()
    posts = [
        {"token": "tok_1", "origin": "domestic", "price": "100", "image_count": 2},
        {
            "token": "tok_1",
            "origin": "domestic",
            "price": "200",
            "image_count": "3",
            "first_seen_at": "2026-11-10T10:00:00Z",
        },
    ]

    count = save_raw_listings_postgres(
        posts,
        conn=conn,
        observed_at="2026-11-11T12:00:00Z",
    )

    assert count == 1
    assert len(conn.executemany_calls) == 1
    sql, params = conn.executemany_calls[0]
    assert "INSERT INTO raw_listings" in sql
    assert len(params) == 1
    assert params[0]["price"] == "200"
    assert params[0]["image_count"] == 3
    assert params[0]["first_seen_at"] == datetime(2026, 11, 10, 10, 0, tzinfo=timezone.utc)
    assert params[0]["last_seen_at"] == datetime(2026, 11, 11, 12, 0, tzinfo=timezone.utc)


def test_save_raw_listings_postgres_rejects_missing_token():
    conn = FakeConnection()
    with pytest.raises(ValueError):
        save_raw_listings_postgres([{"origin": "domestic"}], conn=conn)


def test_save_processed_listings_records_only_changed_price_history():
    conn = FakeConnection(
        latest_history_rows=[
            ("tok_same", "۵۰۰,۰۰۰,۰۰۰ تومان", 500_000_000, "normal"),
            ("tok_changed", "۵۰۰,۰۰۰,۰۰۰ تومان", 500_000_000, "normal"),
        ]
    )

    df = pd.DataFrame(
        [
            {
                "token": "tok_same",
                "origin": "domestic",
                "price": 500_000_000,
                "price_status": "normal",
                "mileage": 10_000,
                "production_year": 1400,
                "first_seen_at": "2026-11-10T10:00:00Z",
                "last_seen_at": "2026-11-11T10:00:00Z",
            },
            {
                "token": "tok_changed",
                "origin": "domestic",
                "price": 480_000_000,
                "price_status": "normal",
                "mileage": 20_000,
                "production_year": 1401,
                "first_seen_at": "2026-11-10T10:00:00Z",
                "last_seen_at": "2026-11-11T10:00:00Z",
            },
            {
                "token": "tok_new",
                "origin": "foreign",
                "price": pd.NA,
                "price_status": "missing",
                "mileage": pd.NA,
                "production_year": 2024,
                "first_seen_at": "2026-11-11T10:00:00Z",
                "last_seen_at": "2026-11-11T10:00:00Z",
            },
        ]
    )

    raw_prices = {
        "tok_same": "۵۰۰,۰۰۰,۰۰۰ تومان",
        "tok_changed": "۴۸۰,۰۰۰,۰۰۰ تومان",
        "tok_new": "توافقی",
    }

    upserted, history_inserted = save_processed_listings_postgres(
        df,
        raw_prices=raw_prices,
        conn=conn,
    )

    assert upserted == 3
    assert history_inserted == 2
    assert len(conn.executemany_calls) == 2
    _, history_params = conn.executemany_calls[1]
    assert [row["token"] for row in history_params] == ["tok_changed", "tok_new"]
    assert history_params[1]["price"] is None


def test_load_raw_listings_df():
    conn = FakeConnection(
        raw_columns=["token", "origin", "price"],
        raw_rows=[("tok_1", "domestic", "100")],
    )

    df = load_raw_listings_df(conn=conn)
    assert list(df.columns) == ["token", "origin", "price"]
    assert len(df) == 1
    assert df.loc[0, "token"] == "tok_1"


def test_pipeline_run_logging():
    conn = FakeConnection()
    run_id = start_pipeline_run(conn=conn)
    assert run_id == 42

    finish_pipeline_run(
        run_id=run_id,
        status="success",
        raw_records_saved=10,
        processed_records_saved=10,
        price_changes_recorded=3,
        conn=conn,
    )
    assert len(conn.executed) == 2
    assert "UPDATE pipeline_runs" in conn.executed[1][0]
