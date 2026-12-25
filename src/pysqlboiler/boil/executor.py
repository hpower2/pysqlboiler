from __future__ import annotations

import inspect
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from typing import Any, Protocol, TypeVar, cast, runtime_checkable

_ConnT = TypeVar("_ConnT", bound="Executor")
_AsyncConnT = TypeVar("_AsyncConnT", bound="AsyncExecutor")
_tx_depth: ContextVar[int] = ContextVar("pysqlboiler_tx_depth", default=0)

Params = Sequence[Any] | Mapping[str, Any] | None

_debug: ContextVar[bool] = ContextVar("pysqlboiler_debug", default=False)


def set_debug(enabled: bool) -> None:
    """Enable or disable SQL debug logging to stderr for the current thread/context."""
    _ = _debug.set(enabled)


def get_debug() -> bool:
    """Return whether SQL debug logging is enabled in the current thread/context."""
    return _debug.get()


def _log_query(sql: str, params: Params) -> None:
    if _debug.get():
        print(f"[pysqlboiler] {sql} | {params}", file=sys.stderr)


def _row_to_dict(row: Any, description: Sequence[Any] | None) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    if isinstance(row, Mapping):
        return dict(row)
    if description is not None:
        col_names = [str(col[0]) for col in description]
        return dict(zip(col_names, row, strict=False))
    if hasattr(row, "keys"):
        return {str(k): row[k] for k in row.keys()}
    raise TypeError(f"Cannot convert database row of type {type(row).__name__} to dict without cursor.description")


def _close_sync_cursor(conn: Any, cur: Any) -> None:
    if cur is not conn and hasattr(cur, "close"):
        cur.close()


async def _close_async_cursor(conn: Any, cur: Any) -> None:
    if cur is not conn and hasattr(cur, "close"):
        res = cur.close()
        if inspect.isawaitable(res):
            await res


@runtime_checkable
class Executor(Protocol):
    """Synchronous DB executor protocol compatible with psycopg.Connection, psycopg.Cursor, and sqlite3.Connection."""

    def execute(self, query: Any, params: Any = ..., /) -> Any: ...


@runtime_checkable
class AsyncExecutor(Protocol):
    """Asynchronous DB executor protocol compatible with psycopg.AsyncConnection and psycopg.AsyncCursor."""

    def execute(self, query: Any, params: Any = ..., /) -> Awaitable[Any]: ...


def exec_fetchall(
    conn: Executor,
    sql: str,
    params: Params = None,
) -> list[dict[str, Any]]:
    """Execute a query synchronously and return all rows as dicts."""
    _log_query(sql, params)
    cur = conn.execute(sql) if params is None else conn.execute(sql, params)
    try:
        rows = cur.fetchall()
        description = getattr(cur, "description", None)
        return [_row_to_dict(row, description) for row in rows]
    finally:
        _close_sync_cursor(conn, cur)


def exec_fetchone(
    conn: Executor,
    sql: str,
    params: Params = None,
) -> dict[str, Any] | None:
    """Execute a query synchronously and return the first row as a dict, or None."""
    _log_query(sql, params)
    cur = conn.execute(sql) if params is None else conn.execute(sql, params)
    try:
        row = cur.fetchone()
        if row is None:
            return None
        description = getattr(cur, "description", None)
        return _row_to_dict(row, description)
    finally:
        _close_sync_cursor(conn, cur)


def exec_execute(
    conn: Executor,
    sql: str,
    params: Params = None,
) -> int:
    """Execute a statement synchronously and return the affected rowcount."""
    _log_query(sql, params)
    cur = conn.execute(sql) if params is None else conn.execute(sql, params)
    try:
        rowcount = getattr(cur, "rowcount", 0)
        return int(rowcount) if rowcount is not None else 0
    finally:
        _close_sync_cursor(conn, cur)


async def aexec_fetchall(
    conn: AsyncExecutor,
    sql: str,
    params: Params = None,
) -> list[dict[str, Any]]:
    """Execute a query asynchronously and return all rows as dicts."""
    _log_query(sql, params)
    cur = await (conn.execute(sql) if params is None else conn.execute(sql, params))
    try:
        rows = await cur.fetchall()
        description = getattr(cur, "description", None)
        return [_row_to_dict(row, description) for row in rows]
    finally:
        await _close_async_cursor(conn, cur)


async def aexec_fetchone(
    conn: AsyncExecutor,
    sql: str,
    params: Params = None,
) -> dict[str, Any] | None:
    """Execute a query asynchronously and return the first row as a dict, or None."""
    _log_query(sql, params)
    cur = await (conn.execute(sql) if params is None else conn.execute(sql, params))
    try:
        row = await cur.fetchone()
        if row is None:
            return None
        description = getattr(cur, "description", None)
        return _row_to_dict(row, description)
    finally:
        await _close_async_cursor(conn, cur)


async def aexec_execute(
    conn: AsyncExecutor,
    sql: str,
    params: Params = None,
) -> int:
    """Execute a statement asynchronously and return the affected rowcount."""
    _log_query(sql, params)
    cur = await (conn.execute(sql) if params is None else conn.execute(sql, params))
    try:
        rowcount = getattr(cur, "rowcount", 0)
        return int(rowcount) if rowcount is not None else 0
    finally:
        await _close_async_cursor(conn, cur)


@contextmanager
def transaction(conn: _ConnT, *, savepoint_name: str | None = None) -> Iterator[_ConnT]:
    """Built-in transaction context manager with automatic COMMIT/ROLLBACK and nested SAVEPOINTs.

    Works seamlessly with psycopg3 (`conn.transaction()`), sqlite3, and any DB-API 2.0 connection.
    """
    native_tx: Any = getattr(conn, "transaction", None)
    if callable(native_tx):
        with cast(Any, native_tx(savepoint_name=savepoint_name)):
            yield conn
        return

    depth = _tx_depth.get()
    in_tx = depth > 0 or bool(getattr(conn, "in_transaction", False))
    token = _tx_depth.set(depth + 1)
    sp = savepoint_name or f"pysb_sp_{uuid.uuid4().hex[:10]}"
    try:
        if in_tx:
            exec_execute(conn, f"SAVEPOINT {sp}")
        else:
            exec_execute(conn, "BEGIN")
        yield conn
        if in_tx:
            exec_execute(conn, f"RELEASE SAVEPOINT {sp}")
        else:
            commit = getattr(conn, "commit", None)
            if callable(commit):
                commit()
            else:
                exec_execute(conn, "COMMIT")
    except BaseException:
        if in_tx:
            exec_execute(conn, f"ROLLBACK TO SAVEPOINT {sp}")
            exec_execute(conn, f"RELEASE SAVEPOINT {sp}")
        else:
            rollback = getattr(conn, "rollback", None)
            if callable(rollback):
                rollback()
            else:
                exec_execute(conn, "ROLLBACK")
        raise
    finally:
        _tx_depth.reset(token)


@asynccontextmanager
async def atransaction(
    conn: _AsyncConnT,
    *,
    savepoint_name: str | None = None,
) -> AsyncIterator[_AsyncConnT]:
    """Built-in async transaction context manager with automatic COMMIT/ROLLBACK and nested SAVEPOINTs."""
    native_tx: Any = getattr(conn, "transaction", None)
    if callable(native_tx):
        async with cast(Any, native_tx(savepoint_name=savepoint_name)):
            yield conn
        return

    depth = _tx_depth.get()
    in_tx = depth > 0
    token = _tx_depth.set(depth + 1)
    sp = savepoint_name or f"pysb_sp_{uuid.uuid4().hex[:10]}"
    try:
        if in_tx:
            await aexec_execute(conn, f"SAVEPOINT {sp}")
        else:
            await aexec_execute(conn, "BEGIN")
        yield conn
        if in_tx:
            await aexec_execute(conn, f"RELEASE SAVEPOINT {sp}")
        else:
            commit = getattr(conn, "commit", None)
            if callable(commit):
                res = commit()
                if inspect.isawaitable(res):
                    await res
            else:
                await aexec_execute(conn, "COMMIT")
    except BaseException:
        if in_tx:
            await aexec_execute(conn, f"ROLLBACK TO SAVEPOINT {sp}")
            await aexec_execute(conn, f"RELEASE SAVEPOINT {sp}")
        else:
            rollback = getattr(conn, "rollback", None)
            if callable(rollback):
                res = rollback()
                if inspect.isawaitable(res):
                    await res
            else:
                await aexec_execute(conn, "ROLLBACK")
        raise
    finally:
        _tx_depth.reset(token)
