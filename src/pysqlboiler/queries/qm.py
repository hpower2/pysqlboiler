"""SQLBoiler-style composable query modifiers (``qm``)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Protocol

from pysqlboiler.queries.query import CTEClause, JoinClause, LoadClause, Query, WhereClause

_IN_PLACEHOLDER_RE = re.compile(r"\(\s*\?\s*\)|\?")
_TIME_BUCKET_INTERVAL_RE = re.compile(r"^[a-zA-Z0-9\s:.,+-]+$")
_ALIAS_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")


class QueryMod(Protocol):
    """Callable modifier that mutates a :class:`Query` AST in place."""

    def __call__(self, q: Query) -> None: ...


def select(*cols: str) -> QueryMod:
    """Specify columns for the SELECT projection."""

    def _mod(q: Query) -> None:
        q.select_cols.extend(cols)

    return _mod


def distinct(*cols: str) -> QueryMod:
    """Enable ``SELECT DISTINCT`` and optionally specify columns."""

    def _mod(q: Query) -> None:
        q.distinct = True
        if cols:
            q.select_cols.extend(cols)

    return _mod


def from_(table: str) -> QueryMod:
    """Set the FROM table."""

    def _mod(q: Query) -> None:
        q.from_table = table

    return _mod


def where(clause: str, *args: Any) -> QueryMod:
    """Append an AND-joined WHERE predicate."""

    def _mod(q: Query) -> None:
        q.wheres.append(WhereClause(clause=clause, args=args, or_separator=False))

    return _mod


def and_(clause: str, *args: Any) -> QueryMod:
    """Alias for :func:`where` (AND-joined WHERE predicate)."""
    return where(clause, *args)


def or_(clause: str, *args: Any) -> QueryMod:
    """Append an OR-joined WHERE predicate."""

    def _mod(q: Query) -> None:
        q.wheres.append(WhereClause(clause=clause, args=args, or_separator=True))

    return _mod


def expr(*mods: QueryMod) -> QueryMod:
    """Group one or more WHERE mods into a parenthesized sub-expression."""

    def _mod(q: Query) -> None:
        sub = Query(dialect=q.dialect)
        for m in mods:
            m(sub)
        if sub.wheres:
            q.wheres.append(WhereClause(sub_clauses=sub.wheres, or_separator=False))

    return _mod


def or2(mod: QueryMod) -> QueryMod:
    """Combine another WHERE mod (typically :func:`expr`) with ``OR``."""

    def _mod(q: Query) -> None:
        sub = Query(dialect=q.dialect)
        mod(sub)
        if not sub.wheres:
            return
        if len(sub.wheres) == 1:
            wc = sub.wheres[0]
            wc.or_separator = True
            q.wheres.append(wc)
        else:
            q.wheres.append(WhereClause(sub_clauses=sub.wheres, or_separator=True))

    return _mod


def _make_in_mod(
    col_or_clause: str,
    values: Sequence[Any],
    *,
    negated: bool,
    or_separator: bool,
) -> QueryMod:
    vals = tuple(values)

    def _mod(q: Query) -> None:
        if not vals:
            fallback = "1 = 1" if negated else "1 = 0"
            q.wheres.append(WhereClause(clause=fallback, args=(), or_separator=or_separator))
            return

        placeholders = ", ".join("?" for _ in vals)
        if "?" in col_or_clause:
            clause = _IN_PLACEHOLDER_RE.sub(f"({placeholders})", col_or_clause, count=1)
        else:
            op = "NOT IN" if negated else "IN"
            clause = f"{col_or_clause} {op} ({placeholders})"
        q.wheres.append(WhereClause(clause=clause, args=vals, or_separator=or_separator))

    return _mod


def where_in(col_or_clause: str, values: Sequence[Any]) -> QueryMod:
    """Append an ``AND col IN (...)`` predicate (safe on empty sequences)."""
    return _make_in_mod(col_or_clause, values, negated=False, or_separator=False)


def and_in(col_or_clause: str, values: Sequence[Any]) -> QueryMod:
    """Alias for :func:`where_in`."""
    return where_in(col_or_clause, values)


def or_in(col_or_clause: str, values: Sequence[Any]) -> QueryMod:
    """Append an ``OR col IN (...)`` predicate (safe on empty sequences)."""
    return _make_in_mod(col_or_clause, values, negated=False, or_separator=True)


def where_not_in(col_or_clause: str, values: Sequence[Any]) -> QueryMod:
    """Append an ``AND col NOT IN (...)`` predicate (safe on empty sequences)."""
    return _make_in_mod(col_or_clause, values, negated=True, or_separator=False)


def inner_join(clause: str, *args: Any) -> QueryMod:
    """Append an ``INNER JOIN`` clause."""

    def _mod(q: Query) -> None:
        q.joins.append(JoinClause(kind="INNER JOIN", clause=clause, args=args))

    return _mod


def left_outer_join(clause: str, *args: Any) -> QueryMod:
    """Append a ``LEFT OUTER JOIN`` clause."""

    def _mod(q: Query) -> None:
        q.joins.append(JoinClause(kind="LEFT OUTER JOIN", clause=clause, args=args))

    return _mod


def right_outer_join(clause: str, *args: Any) -> QueryMod:
    """Append a ``RIGHT OUTER JOIN`` clause."""

    def _mod(q: Query) -> None:
        q.joins.append(JoinClause(kind="RIGHT OUTER JOIN", clause=clause, args=args))

    return _mod


def full_outer_join(clause: str, *args: Any) -> QueryMod:
    """Append a ``FULL OUTER JOIN`` clause."""

    def _mod(q: Query) -> None:
        q.joins.append(JoinClause(kind="FULL OUTER JOIN", clause=clause, args=args))

    return _mod


def group_by(*clauses: str) -> QueryMod:
    """Append one or more ``GROUP BY`` expressions."""

    def _mod(q: Query) -> None:
        q.group_by.extend(clauses)

    return _mod


def having(clause: str, *args: Any) -> QueryMod:
    """Append a ``HAVING`` predicate."""

    def _mod(q: Query) -> None:
        q.havings.append(WhereClause(clause=clause, args=args, or_separator=False))

    return _mod


def order_by(*clauses: str) -> QueryMod:
    """Append one or more ``ORDER BY`` expressions."""

    def _mod(q: Query) -> None:
        q.order_by.extend(clauses)

    return _mod


def limit(n: int) -> QueryMod:
    """Set the ``LIMIT`` clause."""

    def _mod(q: Query) -> None:
        q.limit = n

    return _mod


def offset(n: int) -> QueryMod:
    """Set the ``OFFSET`` clause."""

    def _mod(q: Query) -> None:
        q.offset = n

    return _mod


def for_(clause: str) -> QueryMod:
    """Set a row-locking ``FOR ...`` clause (e.g. ``"UPDATE"``)."""

    def _mod(q: Query) -> None:
        q.for_clause = clause

    return _mod


def for_update_skip_locked() -> QueryMod:
    """Lock selected rows with ``FOR UPDATE SKIP LOCKED`` (PostgreSQL job-queue pattern)."""

    def _mod(q: Query) -> None:
        q.for_clause = "UPDATE SKIP LOCKED"

    return _mod


def for_no_key_update() -> QueryMod:
    """Lock selected rows with ``FOR NO KEY UPDATE``."""

    def _mod(q: Query) -> None:
        q.for_clause = "NO KEY UPDATE"

    return _mod


def time_bucket(interval: str, col: str, alias: str = "bucket") -> QueryMod:
    """Append a TimescaleDB ``time_bucket('<interval>', <col>) AS <alias>`` projection."""
    if not interval.strip() or not _TIME_BUCKET_INTERVAL_RE.match(interval) or "--" in interval:
        raise ValueError(f"Invalid time_bucket interval: {interval!r}")
    if not _ALIAS_RE.match(alias):
        raise ValueError(f"Invalid time_bucket alias: {alias!r}")

    def _mod(q: Query) -> None:
        q.select_cols.append(f"time_bucket('{interval}', {col}) AS {alias}")

    return _mod


def with_(name: str, sql_text: str, *args: Any) -> QueryMod:
    """Append a Common Table Expression (``WITH name AS (sql)``)."""

    def _mod(q: Query) -> None:
        q.ctes.append(CTEClause(name=name, sql=sql_text, args=args))

    return _mod


def load(rel_path: str, *mods: QueryMod) -> QueryMod:
    """Register an eager-load relation path (supports dot-paths like ``"orders.items"``)."""

    def _mod(q: Query) -> None:
        q.loads.append(LoadClause(rel_path=rel_path, mods=tuple(mods)))

    return _mod


def with_deleted() -> QueryMod:
    """Include soft-deleted rows in query results."""

    def _mod(q: Query) -> None:
        q.with_deleted = True

    return _mod


def sql(raw_sql: str, *args: Any) -> QueryMod:
    """Override the query with a raw SQL statement and bind parameters."""

    def _mod(q: Query) -> None:
        q.raw_sql = raw_sql
        q.raw_params = args

    return _mod
