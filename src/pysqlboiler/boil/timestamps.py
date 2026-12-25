from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Literal, assert_never

TimestampFormat = Literal["datetime", "epoch_ms", "epoch_s"]

_skip_timestamps: ContextVar[bool] = ContextVar("pysqlboiler_skip_timestamps", default=False)


def now_for_format(fmt: TimestampFormat) -> datetime | int:
    """Return the current UTC timestamp in the requested format."""
    if fmt == "datetime":
        return datetime.now(timezone.utc)
    if fmt == "epoch_ms":
        return int(time.time() * 1000)
    if fmt == "epoch_s":
        return int(time.time())
    assert_never(fmt)


def timestamps_skipped() -> bool:
    """Return True if automatic timestamp population is suppressed in this context."""
    return _skip_timestamps.get()


@contextmanager
def skip_timestamps() -> Generator[None, None, None]:
    """Context manager that temporarily disables automatic created_at/updated_at timestamps."""
    token = _skip_timestamps.set(True)
    try:
        yield
    finally:
        _skip_timestamps.reset(token)
