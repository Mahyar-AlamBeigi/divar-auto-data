from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_LOG_PATH = PROJECT_ROOT / "logs" / "pipeline.jsonl"

_run_id_ctx: ContextVar[int | None] = ContextVar("pipeline_run_id", default=None)

_STANDARD_LOG_RECORD_FIELDS = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "message",
    "asctime",
    "taskName",
}


def set_log_run_id(run_id: int | None):
    """Bind the active pipeline run_id to the current logging context."""
    return _run_id_ctx.set(run_id)


def get_log_run_id() -> int | None:
    """Return the bound pipeline run_id if present."""
    return _run_id_ctx.get()


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        run_id = _run_id_ctx.get()
        if run_id is not None:
            payload["run_id"] = run_id

        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_FIELDS and not key.startswith("_"):
                payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(
    level: int | str = logging.INFO,
    log_file: Path | str | None = DEFAULT_LOG_PATH,
    force: bool = False,
) -> logging.Logger:
    """Configure structured JSON file logging and console logging for divar_auto_data."""
    root_logger = logging.getLogger("divar_auto_data")

    if root_logger.handlers and not force:
        return root_logger

    if force:
        for handler in list(root_logger.handlers):
            handler.close()
            root_logger.removeHandler(handler)

    root_logger.setLevel(level)
    root_logger.propagate = False

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root_logger.addHandler(console_handler)

    if log_file is not None:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(level)
        file_handler.setFormatter(JsonFormatter())
        root_logger.addHandler(file_handler)

    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under divar_auto_data."""
    if not logging.getLogger("divar_auto_data").handlers:
        configure_logging()
    return logging.getLogger(name)
