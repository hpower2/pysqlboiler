"""Specialized ``WhereColumn`` subclasses for native PostgreSQL 16/17 types.

Covers ``JSONB``, Full-Text Search (``tsvector``), PostgreSQL Arrays, and
PostgreSQL Range types.

Note on ``?`` placeholders:
    :func:`pysqlboiler.queries.dialect.convert_placeholders` converts unquoted
    ``?`` characters to ``%s`` for psycopg3. To avoid colliding with PostgreSQL's
    ``?`` / ``?|`` / ``?&`` JSONB operators, this module uses PostgreSQL's native
    ``jsonb_exists``, ``jsonb_exists_any``, ``jsonb_exists_all``,
    ``jsonb_path_exists``, and ``jsonb_path_match`` functions instead.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Generic, Optional, TypeVar

from pysqlboiler.queries.qm import QueryMod
from pysqlboiler.queries.query import Query, WhereClause
from pysqlboiler.queries.where import WhereColumn

T = TypeVar("T")

_RANGE_QUOTE_CHARS = frozenset(',"\\()[] \t\n\r')


def _sql_literal(value: str) -> str:
    """Return a safely escaped PostgreSQL single-quoted string literal."""
    if "\x00" in value:
        raise ValueError("SQL string literal cannot contain NUL bytes")
    return "'" + value.replace("'", "''") + "'"


def _serialize_json(obj: Any) -> str:
    """Serialize a Python value to a JSON string (passing strings through)."""
    if isinstance(obj, str):
        return obj
    return json.dumps(obj)


def _format_range_bound(value: Any) -> str:
    """Format a single PostgreSQL range bound value for literal syntax."""
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    text = str(value)
    if text == "" or any(ch in _RANGE_QUOTE_CHARS for ch in text):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return text


@dataclass(frozen=True)
class PgRange(Generic[T]):
    """Typed representation of a PostgreSQL range value (e.g. ``int4range``, ``tstzrange``)."""

    lower: Optional[T] = None
    upper: Optional[T] = None
    lower_inc: bool = True
    upper_inc: bool = False

    def to_pg_literal(self) -> str:
        """Render this range as a PostgreSQL range literal (e.g. ``"[1,10)"``)."""
        open_bracket = "(" if self.lower is None else ("[" if self.lower_inc else "(")
        close_bracket = ")" if self.upper is None else ("]" if self.upper_inc else ")")
        lower_str = _format_range_bound(self.lower)
        upper_str = _format_range_bound(self.upper)
        return f"{open_bracket}{lower_str},{upper_str}{close_bracket}"


class JsonbWhereColumn(WhereColumn[Any]):
    """Type-safe WHERE helpers for PostgreSQL ``JSONB`` columns."""

    __slots__ = ()

    def contains(self, obj: Any) -> QueryMod:
        """``col @> ?::jsonb`` (left JSONB value contains right JSONB value)."""
        col = self.col
        payload = _serialize_json(obj)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} @> ?::jsonb", args=(payload,))
            )

        return _mod

    def contained_by(self, obj: Any) -> QueryMod:
        """``col <@ ?::jsonb`` (left JSONB value is contained by right JSONB value)."""
        col = self.col
        payload = _serialize_json(obj)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} <@ ?::jsonb", args=(payload,))
            )

        return _mod

    def has_key(self, key: str) -> QueryMod:
        """``jsonb_exists(col, ?)`` (top-level key exists)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"jsonb_exists({q.dialect.quote(col)}, ?)", args=(key,))
            )

        return _mod

    def has_any_keys(self, keys: Sequence[str]) -> QueryMod:
        """``jsonb_exists_any(col, ?::text[])`` (any of the top-level keys exist)."""
        col = self.col
        key_list = list(keys)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"jsonb_exists_any({q.dialect.quote(col)}, ?::text[])",
                    args=(key_list,),
                )
            )

        return _mod

    def has_all_keys(self, keys: Sequence[str]) -> QueryMod:
        """``jsonb_exists_all(col, ?::text[])`` (all of the top-level keys exist)."""
        col = self.col
        key_list = list(keys)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"jsonb_exists_all({q.dialect.quote(col)}, ?::text[])",
                    args=(key_list,),
                )
            )

        return _mod

    def jsonpath_exists(self, path: str) -> QueryMod:
        """``jsonb_path_exists(col, ?::jsonpath)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"jsonb_path_exists({q.dialect.quote(col)}, ?::jsonpath)",
                    args=(path,),
                )
            )

        return _mod

    def jsonpath_match(self, path: str) -> QueryMod:
        """``jsonb_path_match(col, ?::jsonpath)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"jsonb_path_match({q.dialect.quote(col)}, ?::jsonpath)",
                    args=(path,),
                )
            )

        return _mod

    def text_eq(self, key: str, value: str) -> QueryMod:
        """``(col ->> ?) = ?`` (extract top-level field as text and compare)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} ->> ?) = ?",
                    args=(key, value),
                )
            )

        return _mod

    def text_ilike(self, key: str, pattern: str) -> QueryMod:
        """``(col ->> ?) ILIKE ?`` (case-insensitive pattern match on extracted text field)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} ->> ?) ILIKE ?",
                    args=(key, pattern),
                )
            )

        return _mod


class FullTextWhereColumn(WhereColumn[str]):
    """Type-safe WHERE and ranking helpers for PostgreSQL ``tsvector`` columns."""

    __slots__ = ()

    def fts_match(self, query_text: str, *, config: str = "english") -> QueryMod:
        """``col @@ websearch_to_tsquery(?, ?)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @@ websearch_to_tsquery(?, ?)",
                    args=(config, query_text),
                )
            )

        return _mod

    def fts_plain(self, query_text: str, *, config: str = "english") -> QueryMod:
        """``col @@ plainto_tsquery(?, ?)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @@ plainto_tsquery(?, ?)",
                    args=(config, query_text),
                )
            )

        return _mod

    def fts_phrase(self, query_text: str, *, config: str = "english") -> QueryMod:
        """``col @@ phraseto_tsquery(?, ?)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @@ phraseto_tsquery(?, ?)",
                    args=(config, query_text),
                )
            )

        return _mod

    def order_by_fts_rank(self, query_text: str, *, config: str = "english") -> QueryMod:
        """Append ``ts_rank_cd(col, websearch_to_tsquery('...', '...')) DESC`` to ``ORDER BY``."""
        col = self.col
        cfg_lit = _sql_literal(config)
        query_lit = _sql_literal(query_text)

        def _mod(q: Query) -> None:
            q.order_by.append(
                f"ts_rank_cd({q.dialect.quote(col)}, websearch_to_tsquery({cfg_lit}, {query_lit})) DESC"
            )

        return _mod


class ArrayWhereColumn(WhereColumn[list[T]]):
    """Type-safe WHERE helpers for PostgreSQL array columns (e.g. ``text[]``, ``int4[]``)."""

    __slots__ = ()

    def contains(self, vals: Sequence[T]) -> QueryMod:
        """``col @> ?`` (array contains all elements of ``vals``)."""
        col = self.col
        arr = list(vals)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} @> ?", args=(arr,))
            )

        return _mod

    def contained_by(self, vals: Sequence[T]) -> QueryMod:
        """``col <@ ?`` (array is contained by ``vals``)."""
        col = self.col
        arr = list(vals)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} <@ ?", args=(arr,))
            )

        return _mod

    def overlaps(self, vals: Sequence[T]) -> QueryMod:
        """``col && ?`` (array shares at least one element with ``vals``)."""
        col = self.col
        arr = list(vals)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} && ?", args=(arr,))
            )

        return _mod

    def any_eq(self, val: T) -> QueryMod:
        """``? = ANY(col)`` (scalar value equals any element of the array)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"? = ANY({q.dialect.quote(col)})", args=(val,))
            )

        return _mod


class RangeWhereColumn(WhereColumn[Any], Generic[T]):
    """Type-safe WHERE helpers for PostgreSQL range columns (e.g. ``int4range``, ``tstzrange``)."""

    __slots__ = ()

    @staticmethod
    def _coerce_range(rng: PgRange[T] | str) -> str:
        return rng.to_pg_literal() if isinstance(rng, PgRange) else rng

    def contains_elem(self, val: T) -> QueryMod:
        """``col @> ?`` (range contains element ``val``)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} @> ?", args=(val,))
            )

        return _mod

    def contains_range(self, rng: PgRange[T] | str) -> QueryMod:
        """``col @> ?`` (range contains sub-range ``rng``)."""
        col = self.col
        lit = self._coerce_range(rng)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} @> ?", args=(lit,))
            )

        return _mod

    def overlaps(self, rng: PgRange[T] | str) -> QueryMod:
        """``col && ?`` (range overlaps with ``rng``)."""
        col = self.col
        lit = self._coerce_range(rng)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} && ?", args=(lit,))
            )

        return _mod

    def adjacent(self, rng: PgRange[T] | str) -> QueryMod:
        """``col -|- ?`` (range is adjacent to ``rng``)."""
        col = self.col
        lit = self._coerce_range(rng)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} -|- ?", args=(lit,))
            )

        return _mod
