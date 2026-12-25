"""Live SQLite schema introspection driver (stdlib sqlite3)."""

from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from typing import Any, Optional

from .base import apply_table_aliases, resolve_relationships
from .types import Column, DBInfo, ForeignKey, Table

_PARENS_RE = re.compile(r"\(.*\)")


def _strip_sqlite_dsn(dsn: str) -> str:
    """Normalize a sqlite DSN or file path for sqlite3.connect."""
    if dsn.startswith("sqlite:///"):
        return dsn[len("sqlite:///") :]
    if dsn.startswith("sqlite://"):
        return dsn[len("sqlite://") :]
    return dsn


def _quote_ident(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def map_sqlite_type(raw_type: str) -> tuple[str, bool]:
    """Map a SQLite declared column type to (py_type, is_jsonb)."""
    cleaned = _PARENS_RE.sub("", raw_type or "").strip().upper()
    if not cleaned:
        return "Any", False
    if "BOOL" in cleaned:
        return "bool", False
    if "JSON" in cleaned:
        return "Any", "JSONB" in cleaned
    if "INT" in cleaned:
        return "int", False
    if any(tok in cleaned for tok in ("REAL", "FLOA", "DOUB", "NUM", "DEC")):
        return "float", False
    if "BLOB" in cleaned:
        return "bytes", False
    if "DATETIME" in cleaned or "TIMESTAMP" in cleaned:
        return "datetime", False
    if cleaned == "DATE":
        return "date", False
    if any(tok in cleaned for tok in ("TEXT", "CHAR", "CLOB", "UUID")):
        return "str", False
    return "Any", False


class SQLiteDriver:
    """Introspects a live SQLite database via stdlib sqlite3."""

    name: str = "sqlite"

    def assemble(
        self,
        dsn: str,
        *,
        schema: str = "public",
        whitelist: tuple[str, ...] = (),
        blacklist: tuple[str, ...] = (),
        virtual_fkeys: tuple[ForeignKey, ...] = (),
        soft_delete_col: str = "deleted_at",
        aliases: Optional[dict[str, Any]] = None,
    ) -> DBInfo:
        db_path = _strip_sqlite_dsn(dsn)
        whitelist_set = set(whitelist)
        blacklist_set = set(blacklist)

        conn = sqlite3.connect(db_path)
        try:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT name, type
                FROM sqlite_master
                WHERE type IN ('table', 'view')
                  AND name NOT LIKE 'sqlite_%'
                ORDER BY name
                """
            )
            raw_tables = [
                (str(name), str(kind).lower() == "view")
                for name, kind in cur.fetchall()
                if (not whitelist_set or str(name) in whitelist_set)
                and str(name) not in blacklist_set
            ]
            selected_names = {name for name, _ in raw_tables}

            pks_by_table: dict[str, tuple[str, ...]] = {}
            uniques_by_table: dict[str, set[str]] = {}
            raw_cols_by_table: dict[str, list[tuple[Any, ...]]] = {}

            for tname, is_view in raw_tables:
                cur.execute(f"PRAGMA table_info({_quote_ident(tname)})")
                col_rows = list(cur.fetchall())
                raw_cols_by_table[tname] = col_rows

                pk_rows = sorted(
                    (r for r in col_rows if int(r[5]) > 0),
                    key=lambda r: int(r[5]),
                )
                pks = tuple(str(r[1]) for r in pk_rows)
                pks_by_table[tname] = pks

                unique_cols: set[str] = set()
                if len(pks) == 1:
                    unique_cols.add(pks[0])

                if not is_view:
                    cur.execute(f"PRAGMA index_list({_quote_ident(tname)})")
                    for idx in cur.fetchall():
                        idx_name = str(idx[1])
                        is_unique_idx = bool(idx[2])
                        is_partial = bool(idx[4]) if len(idx) > 4 else False
                        if not is_unique_idx or is_partial:
                            continue
                        cur.execute(f"PRAGMA index_info({_quote_ident(idx_name)})")
                        idx_cols = list(cur.fetchall())
                        if len(idx_cols) == 1 and idx_cols[0][2] is not None:
                            unique_cols.add(str(idx_cols[0][2]))

                uniques_by_table[tname] = unique_cols

            tables: list[Table] = []
            sql_fkeys: list[ForeignKey] = []

            for tname, is_view in raw_tables:
                pks = pks_by_table[tname]
                unique_cols = uniques_by_table[tname]
                cols: list[Column] = []

                for row in raw_cols_by_table[tname]:
                    cname = str(row[1])
                    raw_type = str(row[2] or "")
                    notnull = bool(row[3])
                    dflt_value = str(row[4]) if row[4] is not None else None
                    is_pk = cname in pks
                    is_identity = (
                        len(pks) == 1
                        and is_pk
                        and raw_type.strip().upper() == "INTEGER"
                    )
                    nullable = False if is_pk else (not notnull)
                    has_default = dflt_value is not None or is_identity
                    py_type, is_jsonb = map_sqlite_type(raw_type)

                    cols.append(
                        Column(
                            name=cname,
                            db_type=raw_type or "ANY",
                            udt_name=raw_type.lower() or "any",
                            py_type=py_type,
                            nullable=nullable,
                            is_identity=is_identity,
                            has_default=has_default,
                            default_expr=dflt_value,
                            is_primary_key=is_pk,
                            is_unique=cname in unique_cols,
                            is_jsonb=is_jsonb,
                            is_vector=False,
                            enum_name=None,
                            comment=None,
                        )
                    )

                if not is_view:
                    cur.execute(f"PRAGMA foreign_key_list({_quote_ident(tname)})")
                    fk_groups: dict[int, list[tuple[Any, ...]]] = defaultdict(list)
                    for fk_row in cur.fetchall():
                        fk_groups[int(fk_row[0])].append(fk_row)

                    for fk_id in sorted(fk_groups):
                        group = fk_groups[fk_id]
                        if len(group) != 1:
                            continue
                        fk_row = group[0]
                        foreign_table = str(fk_row[2])
                        from_col = str(fk_row[3])
                        to_col_raw = fk_row[4]
                        if to_col_raw is not None:
                            to_col = str(to_col_raw)
                        else:
                            parent_pks = pks_by_table.get(foreign_table, ())
                            to_col = parent_pks[0] if parent_pks else "id"

                        sql_fkeys.append(
                            ForeignKey(
                                name=f"fk_{tname}_{from_col}_{foreign_table}_{to_col}",
                                table=tname,
                                column=from_col,
                                foreign_table=foreign_table,
                                foreign_column=to_col,
                            )
                        )

                col_names = {c.name for c in cols}
                detected_soft_delete = (
                    soft_delete_col
                    if soft_delete_col and soft_delete_col in col_names
                    else None
                )
                uniques_tuple = tuple(c.name for c in cols if c.name in unique_cols)
                class_name, module_name = apply_table_aliases(tname, aliases)

                tables.append(
                    Table(
                        schema=schema or "main",
                        name=tname,
                        class_name=class_name,
                        module_name=module_name,
                        is_view=is_view,
                        is_join_table=False,
                        columns=tuple(cols),
                        primary_keys=pks,
                        unique_columns=uniques_tuple,
                        fkeys=(),
                        relationships=(),
                        soft_delete_col=detected_soft_delete,
                        comment=None,
                    )
                )
        finally:
            conn.close()

        all_fkeys = [
            fk
            for fk in (*sql_fkeys, *virtual_fkeys)
            if fk.table in selected_names and fk.foreign_table in selected_names
        ]
        resolved_tables = resolve_relationships(tables, all_fkeys)

        return DBInfo(
            dialect=self.name,
            schema=schema or "main",
            tables=tuple(resolved_tables),
            enums=(),
        )
