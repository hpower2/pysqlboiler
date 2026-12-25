"""Query AST and SQL compiler for PostgreSQL, SQLite, and MySQL."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Optional

from pysqlboiler.queries.dialect import Dialect, POSTGRES_DIALECT, convert_placeholders

_PsycopgJsonb: Any = None
try:
    from psycopg.types.json import Jsonb as _PsycopgJsonb
except ImportError:  # pragma: no cover - optional at runtime for sqlite-only use
    _PsycopgJsonb = None

_SIMPLE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


@dataclass
class WhereClause:
    """A single WHERE predicate or parenthesized sub-expression tree."""

    clause: str = ""
    args: tuple[Any, ...] = ()
    or_separator: bool = False
    sub_clauses: list[WhereClause] = field(default_factory=list)


@dataclass
class JoinClause:
    """A JOIN clause attached to a query."""

    kind: str
    clause: str
    args: tuple[Any, ...] = ()


@dataclass
class CTEClause:
    """A Common Table Expression (WITH ...) clause."""

    name: str
    sql: str
    args: tuple[Any, ...] = ()


@dataclass
class LoadClause:
    """An eager-loading directive (e.g. ``orders.items``) with optional sub-mods."""

    rel_path: str
    mods: tuple[Callable[[Query], None], ...] = ()


@dataclass
class Query:
    """Mutable SQL query AST compiled into parameterized SQL for any dialect."""

    dialect: Dialect = POSTGRES_DIALECT
    from_table: str = ""
    select_cols: list[str] = field(default_factory=list)
    distinct: bool = False
    wheres: list[WhereClause] = field(default_factory=list)
    joins: list[JoinClause] = field(default_factory=list)
    group_by: list[str] = field(default_factory=list)
    havings: list[WhereClause] = field(default_factory=list)
    order_by: list[str] = field(default_factory=list)
    limit: Optional[int] = None
    offset: Optional[int] = None
    for_clause: Optional[str] = None
    ctes: list[CTEClause] = field(default_factory=list)
    loads: list[LoadClause] = field(default_factory=list)
    with_deleted: bool = False
    raw_sql: Optional[str] = None
    raw_params: tuple[Any, ...] = ()
    soft_delete_col: Optional[str] = None

    def apply(self, *mods: Callable[[Query], None]) -> Query:
        """Apply one or more QueryMods to this query and return self."""
        for mod in mods:
            mod(self)
        return self

    # ------------------------------------------------------------------
    # Internal compilation helpers
    # ------------------------------------------------------------------

    def _format_table(self, table: str) -> str:
        if _SIMPLE_IDENT_RE.match(table):
            return self.dialect.quote(table)
        return table

    def _wrap_value(
        self,
        col: str,
        val: Any,
        vector_cols: frozenset[str],
        jsonb_cols: frozenset[str],
    ) -> tuple[str, Any]:
        """Adapt a parameter value and placeholder for JSONB/vector columns."""
        ph = self.dialect.placeholder

        if col in jsonb_cols:
            if val is None:
                return ph, None
            if self.dialect.name == "postgres" and _PsycopgJsonb is not None:
                if isinstance(val, _PsycopgJsonb):
                    return ph, val
                return ph, _PsycopgJsonb(val)
            if isinstance(val, str):
                return ph, val
            return ph, json.dumps(val)

        if col in vector_cols:
            if val is None:
                return ph, None
            if self.dialect.name == "postgres":
                if isinstance(val, str):
                    vec_str = val
                else:
                    vec_str = "[" + ",".join(str(float(x)) for x in val) + "]"
                return f"{ph}::vector", vec_str
            if isinstance(val, str):
                return ph, val
            return ph, json.dumps(list(val))

        return ph, val

    def _render_ctes(self, params: list[Any]) -> str:
        if not self.ctes:
            return ""
        parts: list[str] = []
        for cte in self.ctes:
            cte_sql = convert_placeholders(cte.sql, self.dialect)
            parts.append(f"{self.dialect.quote(cte.name)} AS ({cte_sql})")
            params.extend(cte.args)
        return "WITH " + ", ".join(parts) + " "

    def _render_joins(self, params: list[Any]) -> str:
        if not self.joins:
            return ""
        parts: list[str] = []
        for j in self.joins:
            j_sql = convert_placeholders(j.clause, self.dialect)
            parts.append(f"{j.kind} {j_sql}")
            params.extend(j.args)
        return " " + " ".join(parts)

    def _render_where_list(
        self,
        clauses: Sequence[WhereClause],
        params: list[Any],
    ) -> tuple[str, bool]:
        """Render a list of WhereClauses, returning ``(sql, has_top_level_or)``."""
        rendered: list[tuple[str, bool]] = []
        for wc in clauses:
            if wc.sub_clauses:
                sub_sql, _ = self._render_where_list(wc.sub_clauses, params)
                if sub_sql:
                    rendered.append((f"({sub_sql})", wc.or_separator))
            elif wc.clause:
                part_sql = convert_placeholders(wc.clause, self.dialect)
                params.extend(wc.args)
                rendered.append((part_sql, wc.or_separator))

        if not rendered:
            return "", False

        has_or = False
        buf: list[str] = []
        for idx, (sql_part, is_or) in enumerate(rendered):
            if idx == 0:
                buf.append(sql_part)
            else:
                if is_or:
                    has_or = True
                    buf.append(f"OR {sql_part}")
                else:
                    buf.append(f"AND {sql_part}")
        return " ".join(buf), has_or

    def _render_wheres(self, params: list[Any], include_soft_delete: bool = True) -> str:
        where_sql, has_or = self._render_where_list(self.wheres, params)

        if include_soft_delete and self.soft_delete_col and not self.with_deleted:
            sd_col = self.soft_delete_col
            if "." not in sd_col and self.from_table and self.joins and _SIMPLE_IDENT_RE.match(self.from_table):
                sd_expr = f"{self.dialect.quote(self.from_table)}.{self.dialect.quote(sd_col)} IS NULL"
            else:
                sd_expr = f"{self.dialect.quote(sd_col)} IS NULL"

            if where_sql:
                if has_or:
                    where_sql = f"({where_sql}) AND {sd_expr}"
                else:
                    where_sql = f"{where_sql} AND {sd_expr}"
            else:
                where_sql = sd_expr

        if not where_sql:
            return ""
        return f" WHERE {where_sql}"

    def _render_group_having(self, params: list[Any]) -> str:
        sql = ""
        if self.group_by:
            sql += " GROUP BY " + ", ".join(self.group_by)
        if self.havings:
            having_sql, _ = self._render_where_list(self.havings, params)
            if having_sql:
                sql += f" HAVING {having_sql}"
        return sql

    # ------------------------------------------------------------------
    # Public SQL builders
    # ------------------------------------------------------------------

    def build_select(self) -> tuple[str, tuple[Any, ...]]:
        """Compile a SELECT query into ``(sql, params)``."""
        if self.raw_sql is not None:
            return convert_placeholders(self.raw_sql, self.dialect), self.raw_params

        params: list[Any] = []
        sql = self._render_ctes(params)

        distinct_kw = "DISTINCT " if self.distinct else ""
        if self.select_cols:
            cols_sql = ", ".join(self.select_cols)
        elif self.from_table and self.joins and _SIMPLE_IDENT_RE.match(self.from_table):
            cols_sql = f"{self.dialect.quote(self.from_table)}.*"
        else:
            cols_sql = "*"

        sql += f"SELECT {distinct_kw}{cols_sql}"
        if self.from_table:
            sql += f" FROM {self._format_table(self.from_table)}"

        sql += self._render_joins(params)
        sql += self._render_wheres(params, include_soft_delete=True)
        sql += self._render_group_having(params)

        if self.order_by:
            sql += " ORDER BY " + ", ".join(self.order_by)
        if self.limit is not None:
            sql += f" LIMIT {int(self.limit)}"
        if self.offset is not None:
            sql += f" OFFSET {int(self.offset)}"
        if self.for_clause and self.dialect.supports_for_update:
            sql += f" FOR {self.for_clause}"

        return sql, tuple(params)

    def build_count(self) -> tuple[str, tuple[Any, ...]]:
        """Compile a ``SELECT COUNT(*)`` query into ``(sql, params)``."""
        if self.raw_sql is not None:
            raw = convert_placeholders(self.raw_sql, self.dialect)
            return f"SELECT COUNT(*) FROM ({raw}) AS _count_subquery", self.raw_params

        params: list[Any] = []
        cte_sql = self._render_ctes(params)

        if self.group_by or self.distinct:
            distinct_kw = "DISTINCT " if self.distinct else ""
            cols_sql = ", ".join(self.select_cols) if self.select_cols else "*"
            inner = f"SELECT {distinct_kw}{cols_sql}"
            if self.from_table:
                inner += f" FROM {self._format_table(self.from_table)}"
            inner += self._render_joins(params)
            inner += self._render_wheres(params, include_soft_delete=True)
            inner += self._render_group_having(params)
            return f"{cte_sql}SELECT COUNT(*) FROM ({inner}) AS _count_subquery", tuple(params)

        sql = f"{cte_sql}SELECT COUNT(*)"
        if self.from_table:
            sql += f" FROM {self._format_table(self.from_table)}"
        sql += self._render_joins(params)
        sql += self._render_wheres(params, include_soft_delete=True)
        return sql, tuple(params)

    def build_exists(self) -> tuple[str, tuple[Any, ...]]:
        """Compile a ``SELECT EXISTS(...)`` query into ``(sql, params)``."""
        if self.raw_sql is not None:
            raw = convert_placeholders(self.raw_sql, self.dialect)
            return f"SELECT EXISTS({raw})", self.raw_params

        params: list[Any] = []
        cte_sql = self._render_ctes(params)

        inner = "SELECT 1"
        if self.from_table:
            inner += f" FROM {self._format_table(self.from_table)}"
        inner += self._render_joins(params)
        inner += self._render_wheres(params, include_soft_delete=True)
        inner += self._render_group_having(params)
        inner += " LIMIT 1"

        return f"{cte_sql}SELECT EXISTS({inner})", tuple(params)

    def build_update(
        self,
        values: dict[str, Any],
        returning: Sequence[str] = (),
        vector_cols: frozenset[str] = frozenset(),
        jsonb_cols: frozenset[str] = frozenset(),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile an UPDATE query into ``(sql, params)``."""
        if not self.from_table:
            raise ValueError("build_update requires from_table to be set")
        if not values:
            raise ValueError("build_update requires at least one column value")

        params: list[Any] = []
        sql = self._render_ctes(params)

        set_parts: list[str] = []
        for col, val in values.items():
            ph_sql, adapted = self._wrap_value(col, val, vector_cols, jsonb_cols)
            set_parts.append(f"{self.dialect.quote(col)} = {ph_sql}")
            params.append(adapted)

        sql += f"UPDATE {self._format_table(self.from_table)} SET {', '.join(set_parts)}"
        sql += self._render_wheres(params, include_soft_delete=True)

        if returning and self.dialect.supports_returning:
            ret_cols = ", ".join(self.dialect.quote(c) for c in returning)
            sql += f" RETURNING {ret_cols}"

        return sql, tuple(params)

    def build_delete(
        self,
        returning: Sequence[str] = (),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile a DELETE query into ``(sql, params)``."""
        if not self.from_table:
            raise ValueError("build_delete requires from_table to be set")

        params: list[Any] = []
        sql = self._render_ctes(params)
        sql += f"DELETE FROM {self._format_table(self.from_table)}"
        sql += self._render_wheres(params, include_soft_delete=True)

        if returning and self.dialect.supports_returning:
            ret_cols = ", ".join(self.dialect.quote(c) for c in returning)
            sql += f" RETURNING {ret_cols}"

        return sql, tuple(params)

    def build_insert(
        self,
        table: str,
        values: dict[str, Any],
        returning: Sequence[str] = (),
        vector_cols: frozenset[str] = frozenset(),
        jsonb_cols: frozenset[str] = frozenset(),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile an INSERT query into ``(sql, params)``."""
        tbl = self._format_table(table)
        params: list[Any] = []

        if not values:
            if self.dialect.name == "mysql":
                sql = f"INSERT INTO {tbl} () VALUES ()"
            else:
                sql = f"INSERT INTO {tbl} DEFAULT VALUES"
        else:
            cols_sql: list[str] = []
            vals_sql: list[str] = []
            for col, val in values.items():
                ph_sql, adapted = self._wrap_value(col, val, vector_cols, jsonb_cols)
                cols_sql.append(self.dialect.quote(col))
                vals_sql.append(ph_sql)
                params.append(adapted)
            sql = f"INSERT INTO {tbl} ({', '.join(cols_sql)}) VALUES ({', '.join(vals_sql)})"

        if returning and self.dialect.supports_returning:
            ret_cols = ", ".join(self.dialect.quote(c) for c in returning)
            sql += f" RETURNING {ret_cols}"

        return sql, tuple(params)

    def build_upsert(
        self,
        table: str,
        values: dict[str, Any],
        conflict_cols: Sequence[str],
        update_cols: Sequence[str],
        update_on_conflict: bool = True,
        returning: Sequence[str] = (),
        vector_cols: frozenset[str] = frozenset(),
        jsonb_cols: frozenset[str] = frozenset(),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile an UPSERT query (ON CONFLICT / ON DUPLICATE KEY UPDATE)."""
        tbl = self._format_table(table)
        params: list[Any] = []

        cols_sql: list[str] = []
        vals_sql: list[str] = []
        for col, val in values.items():
            ph_sql, adapted = self._wrap_value(col, val, vector_cols, jsonb_cols)
            cols_sql.append(self.dialect.quote(col))
            vals_sql.append(ph_sql)
            params.append(adapted)

        if self.dialect.supports_on_conflict:
            sql = f"INSERT INTO {tbl} ({', '.join(cols_sql)}) VALUES ({', '.join(vals_sql)})"
            conflict_target = ", ".join(self.dialect.quote(c) for c in conflict_cols)
            if update_on_conflict and update_cols:
                updates = ", ".join(
                    f"{self.dialect.quote(c)} = EXCLUDED.{self.dialect.quote(c)}"
                    for c in update_cols
                )
                sql += f" ON CONFLICT ({conflict_target}) DO UPDATE SET {updates}"
            elif conflict_target:
                sql += f" ON CONFLICT ({conflict_target}) DO NOTHING"
            else:
                sql += " ON CONFLICT DO NOTHING"

            if returning and self.dialect.supports_returning:
                ret_cols = ", ".join(self.dialect.quote(c) for c in returning)
                sql += f" RETURNING {ret_cols}"
            return sql, tuple(params)

        # MySQL dialect
        if update_on_conflict and update_cols:
            updates = ", ".join(
                f"{self.dialect.quote(c)} = VALUES({self.dialect.quote(c)})"
                for c in update_cols
            )
            sql = (
                f"INSERT INTO {tbl} ({', '.join(cols_sql)}) VALUES ({', '.join(vals_sql)})"
                f" ON DUPLICATE KEY UPDATE {updates}"
            )
        else:
            sql = f"INSERT IGNORE INTO {tbl} ({', '.join(cols_sql)}) VALUES ({', '.join(vals_sql)})"
        return sql, tuple(params)

    def build_bulk_insert(
        self,
        table: str,
        columns: Sequence[str],
        rows: Sequence[Sequence[Any]],
        *,
        returning: Sequence[str] = (),
        on_conflict_do_nothing: bool = False,
        vector_cols: frozenset[str] = frozenset(),
        jsonb_cols: frozenset[str] = frozenset(),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile a multi-row INSERT query into ``(sql, params)``."""
        if not columns:
            raise ValueError("build_bulk_insert requires at least one column")
        if not rows:
            raise ValueError("build_bulk_insert requires at least one row")

        tbl = self._format_table(table)
        cols_sql = ", ".join(self.dialect.quote(c) for c in columns)
        params: list[Any] = []
        row_groups: list[str] = []

        for row in rows:
            if len(row) != len(columns):
                raise ValueError(
                    f"Row length {len(row)} does not match column count {len(columns)}"
                )
            row_phs: list[str] = []
            for col, val in zip(columns, row, strict=True):
                ph_sql, adapted = self._wrap_value(col, val, vector_cols, jsonb_cols)
                row_phs.append(ph_sql)
                params.append(adapted)
            row_groups.append(f"({', '.join(row_phs)})")

        values_sql = ", ".join(row_groups)
        if on_conflict_do_nothing and not self.dialect.supports_on_conflict:
            sql = f"INSERT IGNORE INTO {tbl} ({cols_sql}) VALUES {values_sql}"
        else:
            sql = f"INSERT INTO {tbl} ({cols_sql}) VALUES {values_sql}"
            if on_conflict_do_nothing:
                sql += " ON CONFLICT DO NOTHING"

        if returning and self.dialect.supports_returning:
            ret_cols = ", ".join(self.dialect.quote(c) for c in returning)
            sql += f" RETURNING {ret_cols}"

        return sql, tuple(params)

    def build_merge(
        self,
        table: str,
        values: dict[str, Any],
        match_cols: Sequence[str],
        update_cols: Sequence[str],
        *,
        insert_cols: Optional[Sequence[str]] = None,
        vector_cols: frozenset[str] = frozenset(),
        jsonb_cols: frozenset[str] = frozenset(),
    ) -> tuple[str, tuple[Any, ...]]:
        """Compile a PostgreSQL 16/17 native ``MERGE INTO`` statement."""
        if not values:
            raise ValueError("build_merge requires at least one column value")
        if not match_cols:
            raise ValueError("build_merge requires at least one match column")

        tbl = self._format_table(table)
        src_cols = list(values.keys())
        params_list: list[Any] = []

        # Bind match columns in ON directly against target columns so Postgres infers exact column types
        # (including ENUM, citext, vector, ltree, hstore, JSONB) without VALUES() text-inference mismatches.
        on_parts: list[str] = []
        for c in match_cols:
            ph, adapted = self._wrap_value(c, values[c], vector_cols, jsonb_cols)
            on_parts.append(f"t.{self.dialect.quote(c)} = {ph}")
            params_list.append(adapted)
        sql = f"MERGE INTO {tbl} AS t USING (SELECT 1) AS s ON {' AND '.join(on_parts)}"

        if update_cols:
            set_parts: list[str] = []
            for c in update_cols:
                ph, adapted = self._wrap_value(c, values[c], vector_cols, jsonb_cols)
                set_parts.append(f"{self.dialect.quote(c)} = {ph}")
                params_list.append(adapted)
            sql += f" WHEN MATCHED THEN UPDATE SET {', '.join(set_parts)}"

        ins_cols = list(insert_cols) if insert_cols is not None else src_cols
        if ins_cols:
            ins_target = ", ".join(self.dialect.quote(c) for c in ins_cols)
            ins_phs: list[str] = []
            for c in ins_cols:
                ph, adapted = self._wrap_value(c, values[c], vector_cols, jsonb_cols)
                ins_phs.append(ph)
                params_list.append(adapted)
            sql += f" WHEN NOT MATCHED THEN INSERT ({ins_target}) VALUES ({', '.join(ins_phs)})"

        return sql, tuple(params_list)
