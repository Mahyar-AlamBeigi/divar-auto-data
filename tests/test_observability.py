from datetime import datetime, timedelta, timezone
import json
import logging
from unittest.mock import MagicMock, patch

import requests

from src.divar_auto_data.ingestion.details import get_post_details_with_retry
from src.divar_auto_data.ingestion.search import get_page_with_retry
from src.divar_auto_data.observability.logging_config import (
    JsonFormatter,
    configure_logging,
    set_log_run_id,
)
from src.divar_auto_data.observability.monitoring import get_pipeline_health_report


def test_json_formatter_includes_run_id_and_extra_fields():
    formatter = JsonFormatter()
    token = set_log_run_id(15)
    try:
        record = logging.LogRecord(
            name="divar_auto_data.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Test event",
            args=(),
            exc_info=None,
        )
        record.origin = "domestic"
        parsed = json.loads(formatter.format(record))
        assert parsed["run_id"] == 15
        assert parsed["origin"] == "domestic"
        assert parsed["message"] == "Test event"
    finally:
        set_log_run_id(None)
        _ = token


def test_configure_logging_writes_jsonl(tmp_path):
    log_file = tmp_path / "pipeline.jsonl"
    logger = configure_logging(log_file=log_file, force=True)
    logger.info("Hello structured log", extra={"event": "test_event"})
    for handler in list(logger.handlers):
        handler.flush()
        handler.close()
        logger.removeHandler(handler)

    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert payload["event"] == "test_event"
    assert payload["message"] == "Hello structured log"


@patch("src.divar_auto_data.ingestion.search.time.sleep")
def test_get_page_with_retry_recovers_after_429(mock_sleep):
    session = MagicMock()
    resp_429 = MagicMock(status_code=429, text="rate limit")
    resp_200 = MagicMock(status_code=200)
    resp_200.json.return_value = {"list_widgets": []}
    session.post.side_effect = [resp_429, resp_200]

    result = get_page_with_retry(session=session, payload={"page": 1}, retries=3, backoff_seconds=0.1)

    assert result == {"list_widgets": []}
    assert session.post.call_count == 2
    assert mock_sleep.call_count == 1


@patch("src.divar_auto_data.ingestion.details.time.sleep")
def test_get_post_details_with_retry_handles_exception_then_404(mock_sleep):
    session = MagicMock()
    resp_404 = MagicMock(status_code=404)
    session.get.side_effect = [requests.Timeout("timeout"), resp_404]

    result = get_post_details_with_retry(
        session=session,
        token="tok_404",
        retries=3,
        backoff_seconds=0.1,
    )

    assert result is None
    assert session.get.call_count == 2
    assert mock_sleep.call_count == 1


class _FakeMonitorCursor:
    def __init__(self, responses):
        self._responses = list(responses)
        self._current = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def execute(self, sql, params=None):
        self._current = self._responses.pop(0)

    def fetchone(self):
        return self._current

    def fetchall(self):
        return self._current


class _FakeMonitorConn:
    def __init__(self, responses):
        self._responses = responses

    def cursor(self):
        return _FakeMonitorCursor(self._responses)


def test_pipeline_health_report_healthy():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    recent = now - timedelta(hours=2)
    conn = _FakeMonitorConn(
        [
            (10, recent, recent, "success", 1200, 50, 1, 49, 49, 5, None),
            (10, recent),
            (544, 544, 549, recent),
            [("normal", 508), ("needs_review", 36)],
        ]
    )

    report = get_pipeline_health_report(max_stale_hours=24, conn=conn, now=now)

    assert report["healthy"] is True
    assert report["issues"] == []
    assert report["hours_since_last_success"] == 2.0
    assert report["inventory"]["listings"] == 544


def test_pipeline_health_report_flags_failed_and_stale():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    old = now - timedelta(hours=30)
    conn = _FakeMonitorConn(
        [
            (11, now, now, "failed", 500, 0, 0, 0, 0, 0, "API down"),
            (10, old),
            (100, 100, 100, old),
            [("normal", 100)],
        ]
    )

    report = get_pipeline_health_report(max_stale_hours=24, conn=conn, now=now)

    assert report["healthy"] is False
    assert len(report["issues"]) == 2
