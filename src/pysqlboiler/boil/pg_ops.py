"""PostgreSQL 16/17 power operations: SET LOCAL, LISTEN/NOTIFY, COPY, and connection pooling."""

from __future__ import annotations

import importlib
import re
from collections.abc import Sequence
from typing import Any

from pysqlboiler.boil.executor import AsyncExecutor, Executor, aexec_execute, exec_execute

_PG_PARAM_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_.]*$")
_PG_CHANNEL_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


def _validate_param(param: str) -> None:
    if not _PG_PARAM_RE.match(param):
        raise ValueError(f"Invalid PostgreSQL parameter name: {param!r}")


def _validate_channel(channel: str) -> None:
    if not _PG_CHANNEL_RE.match(channel):
        raise ValueError(f"Invalid PostgreSQL LISTEN channel name: {channel!r}")


def set_local(conn: Executor, param: str, value: Any) -> None:
    """Set a transaction-local PostgreSQL configuration parameter via ``set_config(..., true)``."""
    _validate_param(param)
    exec_execute(conn, "SELECT set_config(%s, %s, true)", (param, str(value)))


async def aset_local(conn: AsyncExecutor, param: str, value: Any) -> None:
    """Async version of :func:`set_local`."""
    _validate_param(param)
    await aexec_execute(conn, "SELECT set_config(%s, %s, true)", (param, str(value)))


def notify(conn: Executor, channel: str, payload: str = "") -> None:
    """Send a PostgreSQL ``NOTIFY`` event via ``pg_notify(channel, payload)``."""
    exec_execute(conn, "SELECT pg_notify(%s, %s)", (channel, payload))


async def anotify(conn: AsyncExecutor, channel: str, payload: str = "") -> None:
    """Async version of :func:`notify`."""
    await aexec_execute(conn, "SELECT pg_notify(%s, %s)", (channel, payload))


def listen(conn: Executor, *channels: str) -> None:
    """Subscribe a PostgreSQL connection to one or more ``LISTEN`` channels."""
    for ch in channels:
        _validate_channel(ch)
    for ch in channels:
        exec_execute(conn, f"LISTEN {ch}")


async def alisten(conn: AsyncExecutor, *channels: str) -> None:
    """Async version of :func:`listen`."""
    for ch in channels:
        _validate_channel(ch)
    for ch in channels:
        await aexec_execute(conn, f"LISTEN {ch}")


def copy_insert_rows(
    conn: Any,
    table: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> int:
    """Bulk-load rows using psycopg3's streaming ``COPY ... FROM STDIN`` protocol."""
    if not rows:
        return 0
    cols = ", ".join(columns)
    with conn.cursor() as cur:
        with cur.copy(f"COPY {table} ({cols}) FROM STDIN") as copy:
            for r in rows:
                copy.write_row(r)
    return len(rows)


def create_pool(
    dsn: str,
    *,
    min_size: int = 2,
    max_size: int = 10,
    **kwargs: Any,
) -> Any:
    """Create a psycopg3 :class:`ConnectionPool` configured with ``dict_row``."""
    try:
        pool_mod = importlib.import_module("psycopg_pool")
    except ImportError as exc:
        raise ImportError("Install pysqlboiler[pool] to use connection pooling") from exc
    from psycopg.rows import dict_row

    pool_kwargs = dict(kwargs)
    conn_kwargs = dict(pool_kwargs.pop("kwargs", None) or {})
    conn_kwargs.setdefault("row_factory", dict_row)
    return pool_mod.ConnectionPool(
        conninfo=dsn,
        min_size=min_size,
        max_size=max_size,
        kwargs=conn_kwargs,
        **pool_kwargs,
    )


def acreate_pool(
    dsn: str,
    *,
    min_size: int = 2,
    max_size: int = 10,
    **kwargs: Any,
) -> Any:
    """Create a psycopg3 :class:`AsyncConnectionPool` configured with ``dict_row``."""
    try:
        pool_mod = importlib.import_module("psycopg_pool")
    except ImportError as exc:
        raise ImportError("Install pysqlboiler[pool] to use connection pooling") from exc
    from psycopg.rows import dict_row

    pool_kwargs = dict(kwargs)
    conn_kwargs = dict(pool_kwargs.pop("kwargs", None) or {})
    conn_kwargs.setdefault("row_factory", dict_row)
    return pool_mod.AsyncConnectionPool(
        conninfo=dsn,
        min_size=min_size,
        max_size=max_size,
        kwargs=conn_kwargs,
        **pool_kwargs,
    )
