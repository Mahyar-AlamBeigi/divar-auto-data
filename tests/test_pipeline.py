from unittest.mock import MagicMock, patch

import pytest

from src.divar_auto_data.main import (
    DATA_ROOT,
    _split_posts_for_detail_fetch,
    run_pipeline,
    watch_pipeline,
)


@patch("src.divar_auto_data.main.process_raw_data")
@patch("src.divar_auto_data.main.save_partitioned_posts")
@patch("src.divar_auto_data.main.get_all_details")
@patch("src.divar_auto_data.main.get_all_posts")
@patch("src.divar_auto_data.main.build_search_payload")
def test_pipeline_csv_backend(
    mock_build_payload,
    mock_get_posts,
    mock_get_details,
    mock_save,
    mock_process_csv,
):
    mock_build_payload.side_effect = lambda origin: {"origin": origin}

    mock_get_posts.side_effect = [
        [{"token": "A"}],
        [{"token": "B"}],
        [{"token": "C"}],
    ]

    mock_get_details.side_effect = [
        [{"token": "A", "origin": "domestic"}],
        [{"token": "B", "origin": "assembly"}],
        [{"token": "C", "origin": "foreign"}],
    ]

    run_pipeline(storage_backend="csv")

    assert mock_build_payload.call_count == 3
    assert mock_get_posts.call_count == 3
    assert mock_get_details.call_count == 3
    assert mock_save.call_count == 1
    assert mock_process_csv.call_count == 1

    assert mock_get_details.call_args_list[0].kwargs == {"origin": "domestic"}
    assert mock_get_details.call_args_list[1].kwargs == {"origin": "assembly"}
    assert mock_get_details.call_args_list[2].kwargs == {"origin": "foreign"}

    mock_save.assert_called_once_with(
        [
            {"token": "A", "origin": "domestic"},
            {"token": "B", "origin": "assembly"},
            {"token": "C", "origin": "foreign"},
        ],
        DATA_ROOT,
    )


@patch("src.divar_auto_data.main.process_raw_data")
@patch("src.divar_auto_data.main.save_partitioned_posts")
@patch("src.divar_auto_data.main.get_all_details")
@patch("src.divar_auto_data.main.get_all_posts")
def test_empty_posts(
    mock_get_posts,
    mock_get_details,
    mock_save,
    mock_process_csv,
):
    mock_get_posts.return_value = []

    run_pipeline(storage_backend="csv")

    assert mock_get_posts.call_count == 3
    mock_get_details.assert_not_called()
    mock_save.assert_not_called()
    mock_process_csv.assert_called_once()


@patch("src.divar_auto_data.main.process_raw_data")
@patch("src.divar_auto_data.main.save_partitioned_posts")
@patch("src.divar_auto_data.main.get_all_details")
@patch("src.divar_auto_data.main.get_all_posts")
def test_empty_details(
    mock_get_posts,
    mock_get_details,
    mock_save,
    mock_process_csv,
):
    mock_get_posts.side_effect = [
        [{"token": "A"}],
        [{"token": "B"}],
        [{"token": "C"}],
    ]

    mock_get_details.return_value = []

    run_pipeline(storage_backend="csv")

    assert mock_get_details.call_count == 3
    mock_save.assert_not_called()
    mock_process_csv.assert_called_once()


@patch("src.divar_auto_data.main.finish_pipeline_run")
@patch("src.divar_auto_data.main.process_raw_data_postgres", return_value=(3, 2))
@patch("src.divar_auto_data.main.save_raw_listings_postgres", return_value=3)
@patch("src.divar_auto_data.main.start_pipeline_run", return_value=7)
@patch("src.divar_auto_data.main.init_schema")
@patch("src.divar_auto_data.main.get_connection")
@patch("src.divar_auto_data.main.get_all_details")
@patch("src.divar_auto_data.main.get_all_posts")
def test_pipeline_postgres_backend(
    mock_get_posts,
    mock_get_details,
    mock_get_conn,
    mock_init_schema,
    mock_start_run,
    mock_save_pg,
    mock_process_pg,
    mock_finish_run,
):
    fake_conn = MagicMock()
    mock_get_conn.return_value = fake_conn

    mock_get_posts.side_effect = [
        [{"token": "A"}],
        [{"token": "B"}],
        [{"token": "C"}],
    ]
    mock_get_details.side_effect = [
        [{"token": "A", "origin": "domestic"}],
        [{"token": "B", "origin": "assembly"}],
        [{"token": "C", "origin": "foreign"}],
    ]

    run_pipeline(storage_backend="postgres")

    mock_init_schema.assert_called_once_with(conn=fake_conn)
    mock_start_run.assert_called_once_with(conn=fake_conn)
    mock_save_pg.assert_called_once()
    mock_process_pg.assert_called_once_with(conn=fake_conn)
    mock_finish_run.assert_called_once()
    finish_kwargs = mock_finish_run.call_args.kwargs
    assert finish_kwargs["run_id"] == 7
    assert finish_kwargs["status"] == "success"
    assert finish_kwargs["posts_collected"] == 3
    assert finish_kwargs["detail_failures"] == 0
    assert finish_kwargs["raw_records_saved"] == 3
    assert finish_kwargs["processed_records_saved"] == 3
    assert finish_kwargs["price_changes_recorded"] == 2
    assert isinstance(finish_kwargs["duration_ms"], int)
    assert finish_kwargs["conn"] is fake_conn
    fake_conn.close.assert_called_once()


def test_split_posts_for_detail_fetch():
    posts = [
        {"token": "NEW_1", "price_search": "100"},
        {"token": "UNCHANGED", "price_search": "200"},
        {"token": "CHANGED", "price_search": "250"},
    ]
    known = {"UNCHANGED": "200", "CHANGED": "200"}

    to_fetch, unchanged = _split_posts_for_detail_fetch(posts, known_prices=known)

    assert [p["token"] for p in to_fetch] == ["NEW_1", "CHANGED"]
    assert unchanged == ["UNCHANGED"]


@patch("src.divar_auto_data.main.time.sleep")
@patch("src.divar_auto_data.main.run_pipeline")
def test_watch_pipeline_runs_full_crawl_then_polls(mock_run_pipeline, mock_sleep):
    mock_run_pipeline.return_value = {"raw_records_saved": 1}

    watch_pipeline(poll_interval=5, max_cycles=2)

    assert mock_run_pipeline.call_count == 3
    assert mock_run_pipeline.call_args_list[0].kwargs["stop_after_known_pages"] is None
    assert mock_run_pipeline.call_args_list[1].kwargs["stop_after_known_pages"] is not None
    assert mock_run_pipeline.call_args_list[2].kwargs["stop_after_known_pages"] is not None
    assert mock_sleep.call_count == 2


@patch("src.divar_auto_data.main.finish_pipeline_run")
@patch("src.divar_auto_data.main.start_pipeline_run", return_value=9)
@patch("src.divar_auto_data.main.init_schema")
@patch("src.divar_auto_data.main.get_connection")
@patch("src.divar_auto_data.main.get_all_posts", side_effect=RuntimeError("API down"))
def test_pipeline_postgres_logs_failure(
    mock_get_posts,
    mock_get_conn,
    mock_init_schema,
    mock_start_run,
    mock_finish_run,
):
    fake_conn = MagicMock()
    mock_get_conn.return_value = fake_conn

    with pytest.raises(RuntimeError, match="API down"):
        run_pipeline(storage_backend="postgres")

    fake_conn.rollback.assert_called_once()
    mock_finish_run.assert_called_once()
    assert mock_finish_run.call_args.kwargs["status"] == "failed"
    assert "API down" in mock_finish_run.call_args.kwargs["notes"]
    fake_conn.close.assert_called_once()
