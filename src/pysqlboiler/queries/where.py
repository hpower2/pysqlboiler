"""Type-safe column predicate builders (``WhereColumn[T]``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Generic, TypeVar

from pysqlboiler.queries.qm import QueryMod
from pysqlboiler.queries.query import Query, WhereClause

T = TypeVar("T")


class WhereColumn(Generic[T]):
    """Type-safe WHERE helper bound to a single SQL column (e.g. ``"users.age"``)."""

    __slots__ = ("col",)

    def __init__(self, col: str) -> None:
        self.col = col

    def _binary(self, op: str, val: T) -> QueryMod:
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} {op} ?", args=(val,))
            )

        return _mod

    def eq(self, val: T) -> QueryMod:
        """``col = val``."""
        return self._binary("=", val)

    def neq(self, val: T) -> QueryMod:
        """``col != val``."""
        return self._binary("!=", val)

    def gt(self, val: T) -> QueryMod:
        """``col > val``."""
        return self._binary(">", val)

    def gte(self, val: T) -> QueryMod:
        """``col >= val``."""
        return self._binary(">=", val)

    def lt(self, val: T) -> QueryMod:
        """``col < val``."""
        return self._binary("<", val)

    def lte(self, val: T) -> QueryMod:
        """``col <= val``."""
        return self._binary("<=", val)

    def in_(self, vals: Sequence[T]) -> QueryMod:
        """``col IN (...)`` (emits ``1 = 0`` for an empty sequence)."""
        col = self.col
        items = tuple(vals)

        def _mod(q: Query) -> None:
            if not items:
                q.wheres.append(WhereClause(clause="1 = 0"))
                return
            placeholders = ", ".join("?" for _ in items)
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} IN ({placeholders})",
                    args=items,
                )
            )

        return _mod

    def nin(self, vals: Sequence[T]) -> QueryMod:
        """``col NOT IN (...)`` (emits ``1 = 1`` for an empty sequence)."""
        col = self.col
        items = tuple(vals)

        def _mod(q: Query) -> None:
            if not items:
                q.wheres.append(WhereClause(clause="1 = 1"))
                return
            placeholders = ", ".join("?" for _ in items)
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} NOT IN ({placeholders})",
                    args=items,
                )
            )

        return _mod

    def like(self, pattern: str) -> QueryMod:
        """``col LIKE pattern``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(clause=f"{q.dialect.quote(col)} LIKE ?", args=(pattern,))
            )

        return _mod

    def ilike(self, pattern: str) -> QueryMod:
        """Case-insensitive LIKE (``ILIKE`` on PostgreSQL, ``LOWER(...) LIKE LOWER(...)`` otherwise)."""
        col = self.col

        def _mod(q: Query) -> None:
            qcol = q.dialect.quote(col)
            if q.dialect.supports_ilike:
                clause = f"{qcol} ILIKE ?"
            else:
                clause = f"LOWER({qcol}) LIKE LOWER(?)"
            q.wheres.append(WhereClause(clause=clause, args=(pattern,)))

        return _mod

    def is_null(self) -> QueryMod:
        """``col IS NULL``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(WhereClause(clause=f"{q.dialect.quote(col)} IS NULL"))

        return _mod

    def is_not_null(self) -> QueryMod:
        """``col IS NOT NULL``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(WhereClause(clause=f"{q.dialect.quote(col)} IS NOT NULL"))

        return _mod
