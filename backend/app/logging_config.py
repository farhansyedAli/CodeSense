"""Application logging configuration."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


_LOG_FORMAT = (
    "%(asctime)s %(levelname)s [%(name)s] "
    "[run_id=%(run_id)s repo_id=%(repo_id)s query_id=%(query_id)s "
    "mode=%(retrieval_mode)s stage=%(stage)s] %(message)s"
)
_CONTEXT_FIELDS = ("run_id", "repo_id", "query_id", "retrieval_mode", "stage")


class _LogContextDefaults(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        for field in _CONTEXT_FIELDS:
            if not hasattr(record, field):
                setattr(record, field, "-")
        return True


def configure_logging(log_dir: Path | None = None) -> Path:
    """Create the log directory and install idempotent console/file handlers."""
    target_dir = log_dir or Path(__file__).resolve().parents[1] / "logs"
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / "codesense.log"

    level_name = os.environ.get("CODESENSE_LOG_LEVEL", "INFO").upper()
    level = logging.getLevelName(level_name)
    if not isinstance(level, int):
        raise ValueError(f"Invalid CODESENSE_LOG_LEVEL: {level_name!r}")

    root = logging.getLogger()
    root.setLevel(level)
    context_filter = _LogContextDefaults()

    if not any(
        isinstance(handler, RotatingFileHandler)
        and Path(handler.baseFilename).resolve() == log_path.resolve()
        for handler in root.handlers
    ):
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        file_handler.addFilter(context_filter)
        root.addHandler(file_handler)

    if not any(getattr(handler, "_codesense_console", False) for handler in root.handlers):
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler._codesense_console = True
        console_handler.setFormatter(logging.Formatter(_LOG_FORMAT))
        console_handler.addFilter(context_filter)
        root.addHandler(console_handler)

    return log_path
