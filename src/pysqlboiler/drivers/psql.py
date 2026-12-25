"""Live PostgreSQL schema introspection driver (psycopg3)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Optional, cast

from .base import apply_table_aliases, resolve_relationships
from .types import (
    Column,
    DBInfo,
    EnumDef,
    ForeignKey,
    InstalledExtension,
    Table,
    to_pascal,
)

_PG_UDT_TYPE_MAP: dict[str, str] = {
    "int2": "int",
    "int4": "int",
    "int8": "int",
    "smallint": "int",
    "integer": "int",
    "bigint": "int",
    "oid": "int",
    "bool": "bool",
    "boolean": "bool",
    "float4": "float",
    "float8": "float",
    "real": "float",
    "double precision": "float",
    "numeric": "float",
    "decimal": "float",
    "money": "float",
    "text": "str",
    "varchar": "str",
    "bpchar": "str",
    "char": "str",
    "character varying": "str",
    "character": "str",
    "citext": "str",
    "uuid": "str",
    "inet": "str",
    "cidr": "str",
    "macaddr": "str",
    "macaddr8": "str",
    "xml": "str",
    "name": "str",
    "bytea": "bytes",
    "timestamptz": "datetime",
    "timestamp": "datetime",
    "timestamp with time zone": "datetime",
    "timestamp without time zone": "datetime",
    "date": "date",
    "time": "time",
    "timetz": "time",
    "time without time zone": "time",
    "time with time zone": "time",
    "interval": "timedelta",
    "jsonb": "Any",
    "json": "Any",
    "vector": "list[float]",
}


def map_pg_type(
    data_type: str,
    udt_name: str,
    enums: dict[str, EnumDef],
) -> tuple[str, Optional[str]]:
    """Map PostgreSQL data_type / udt_name to (py_type, enum_name)."""
    if udt_name in enums:
        return enums[udt_name].class_name, udt_name

    if data_type.upper() == "ARRAY" or udt_name.startswith("_"):
        return "list[Any]", None

    udt_lower = udt_name.lower()
    if udt_lower in _PG_UDT_TYPE_MAP:
        return _PG_UDT_TYPE_MAP[udt_lower], None

    dt_lower = data_type.lower()
    if dt_lower in _PG_UDT_TYPE_MAP:
        return _PG_UDT_TYPE_MAP[dt_lower], None

    return "Any", None


MIN_POSTGRES_VERSION_NUM = 160000  # PostgreSQL 16.0


def check_postgres_version(cur: Any) -> int:
    """Verify the connected PostgreSQL server is >= 16.0 (server_version_num >= 160000)."""
    cur.execute("SHOW server_version_num")
    row = cur.fetchone()
    raw_num = row["server_version_num"] if isinstance(row, dict) else (row[0] if row else None)
    if raw_num is None:
        raise RuntimeError("pysqlboiler could not determine PostgreSQL server_version_num.")
    version_num = int(raw_num)
    if version_num < MIN_POSTGRES_VERSION_NUM:
        major = version_num // 10000
        minor = version_num % 10000
        raise RuntimeError(
            f"pysqlboiler requires PostgreSQL >= 16 (detected {major}.{minor}, server_version_num={version_num}). "
            "Older PostgreSQL versions are intentionally unsupported."
        )
    return version_num


class PostgreSQLDriver:
    """Introspects a live PostgreSQL database via psycopg3."""

    name: str = "psql"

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
        extra_extensions: tuple[str, ...] = (),
    ) -> DBInfo:
        import psycopg
        from psycopg.rows import dict_row

        whitelist_set = set(whitelist)
        blacklist_set = set(blacklist)

        with psycopg.connect(dsn, row_factory=cast(Any, dict_row)) as conn:
            with conn.cursor() as cur:
                check_postgres_version(cur)
                installed_exts = self._load_extensions(cur)
                installed_set: frozenset[str] = frozenset(
                    {ext.name for ext in installed_exts} | set(extra_extensions)
                )

                enums_list = self._load_enums(cur, schema)
                enum_by_name = {e.name: e for e in enums_list}

                raw_tables = self._load_tables(cur, schema)
                selected_tables = [
                    row
                    for row in raw_tables
                    if (not whitelist_set or row["table_name"] in whitelist_set)
                    and row["table_name"] not in blacklist_set
                ]
                selected_names = {row["table_name"] for row in selected_tables}

                pks_by_table = self._load_primary_keys(cur, schema)
                uniques_by_table = self._load_unique_columns(cur, schema)
                cols_by_table = self._load_columns(
                    cur,
                    schema,
                    pks_by_table,
                    uniques_by_table,
                    enum_by_name,
                    installed_set,
                )
                sql_fkeys = self._load_foreign_keys(cur, schema)
                hypertables = (
                    self._load_hypertables(cur, schema)
                    if "timescaledb" in installed_set
                    else set()
                )

        tables: list[Table] = []
        for row in selected_tables:
            tname = str(row["table_name"])
            is_view = str(row["table_type"]).upper() == "VIEW"
            cols = tuple(cols_by_table.get(tname, ()))
            pks = tuple(pks_by_table.get(tname, ()))

            unique_set = set(uniques_by_table.get(tname, ()))
            if len(pks) == 1:
                unique_set.add(pks[0])
            uniques = tuple(c.name for c in cols if c.name in unique_set)

            col_names = {c.name for c in cols}
            detected_soft_delete = (
                soft_delete_col
                if soft_delete_col and soft_delete_col in col_names
                else None
            )

            class_name, module_name = apply_table_aliases(tname, aliases)
            tables.append(
                Table(
                    schema=schema,
                    name=tname,
                    class_name=class_name,
                    module_name=module_name,
                    is_view=is_view,
                    is_join_table=False,
                    columns=cols,
                    primary_keys=pks,
                    unique_columns=uniques,
                    fkeys=(),
                    relationships=(),
                    soft_delete_col=detected_soft_delete,
                    comment=row.get("comment"),
                    is_hypertable=(tname in hypertables),
                )
            )

        all_fkeys = [
            fk
            for fk in (*sql_fkeys, *virtual_fkeys)
            if fk.table in selected_names and fk.foreign_table in selected_names
        ]
        resolved_tables = resolve_relationships(tables, all_fkeys)

        return DBInfo(
            dialect=self.name,
            schema=schema,
            tables=tuple(resolved_tables),
            enums=tuple(enums_list),
            extensions=tuple(installed_exts),
        )

    @staticmethod
    def _load_extensions(cur: Any) -> list[InstalledExtension]:
        cur.execute(
            """
            SELECT extname, extversion
            FROM pg_extension
            ORDER BY extname
            """
        )
        return [
            InstalledExtension(
                name=str(row["extname"]),
                version=str(row["extversion"]),
            )
            for row in cur.fetchall()
        ]

    @staticmethod
    def _load_hypertables(cur: Any, schema: str) -> set[str]:
        try:
            cur.execute(
                """
                SELECT hypertable_name
                FROM timescaledb_information.hypertables
                WHERE hypertable_schema = %s
                """,
                (schema,),
            )
            return {str(row["hypertable_name"]) for row in cur.fetchall()}
        except Exception:
            return set()

    @staticmethod
    def _load_enums(cur: Any, schema: str) -> list[EnumDef]:
        cur.execute(
            """
            SELECT t.typname AS enum_name, e.enumlabel AS enum_value
            FROM pg_type t
            JOIN pg_enum e ON t.oid = e.enumtypid
            JOIN pg_namespace n ON n.oid = t.typnamespace
            WHERE n.nspname = %s
            ORDER BY t.typname, e.enumsortorder
            """,
            (schema,),
        )
        grouped: dict[str, list[str]] = defaultdict(list)
        for row in cur.fetchall():
            grouped[str(row["enum_name"])].append(str(row["enum_value"]))
        return [
            EnumDef(
                name=ename,
                class_name=to_pascal(ename),
                values=tuple(vals),
            )
            for ename, vals in grouped.items()
        ]

    @staticmethod
    def _load_tables(cur: Any, schema: str) -> list[dict[str, Any]]:
        cur.execute(
            """
            SELECT
                t.table_name,
                t.table_type,
                obj_description(c.oid, 'pg_class') AS comment
            FROM information_schema.tables t
            LEFT JOIN pg_namespace n ON n.nspname = t.table_schema
            LEFT JOIN pg_class c
              ON c.relname = t.table_name
             AND c.relnamespace = n.oid
            WHERE t.table_schema = %s
              AND t.table_type IN ('BASE TABLE', 'VIEW')
            ORDER BY t.table_name
            """,
            (schema,),
        )
        return list(cur.fetchall())

    @staticmethod
    def _load_primary_keys(cur: Any, schema: str) -> dict[str, list[str]]:
        cur.execute(
            """
            SELECT
                kcu.table_name,
                kcu.column_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
             AND tc.table_name = kcu.table_name
            WHERE tc.constraint_type = 'PRIMARY KEY'
              AND tc.table_schema = %s
            ORDER BY kcu.table_name, kcu.ordinal_position
            """,
            (schema,),
        )
        pks: dict[str, list[str]] = defaultdict(list)
        for row in cur.fetchall():
            pks[str(row["table_name"])].append(str(row["column_name"]))
        return pks

    @staticmethod
    def _load_unique_columns(cur: Any, schema: str) -> dict[str, set[str]]:
        cur.execute(
            """
            SELECT
                t.relname AS table_name,
                a.attname AS column_name
            FROM pg_index ix
            JOIN pg_class t ON t.oid = ix.indrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            JOIN pg_attribute a
              ON a.attrelid = t.oid
             AND a.attnum = ix.indkey[0]
            WHERE n.nspname = %s
              AND ix.indisunique = true
              AND ix.indpred IS NULL
              AND array_length(ix.indkey::int2[], 1) = 1
              AND ix.indkey[0] > 0
            ORDER BY t.relname, a.attname
            """,
            (schema,),
        )
        uniques: dict[str, set[str]] = defaultdict(set)
        for row in cur.fetchall():
            uniques[str(row["table_name"])].add(str(row["column_name"]))
        return uniques

    @staticmethod
    def _load_columns(
        cur: Any,
        schema: str,
        pks_by_table: dict[str, list[str]],
        uniques_by_table: dict[str, set[str]],
        enum_by_name: dict[str, EnumDef],
        installed_extensions: frozenset[str] = frozenset(),
    ) -> dict[str, list[Column]]:
        from ..extensions import default_registry

        cur.execute(
            """
            SELECT
                c.table_name,
                c.column_name,
                c.data_type,
                c.udt_name,
                c.is_nullable,
                c.is_identity,
                c.column_default,
                col_description(cls.oid, a.attnum) AS comment
            FROM information_schema.columns c
            LEFT JOIN pg_namespace n ON n.nspname = c.table_schema
            LEFT JOIN pg_class cls
              ON cls.relname = c.table_name
             AND cls.relnamespace = n.oid
            LEFT JOIN pg_attribute a
              ON a.attrelid = cls.oid
             AND a.attname = c.column_name
            WHERE c.table_schema = %s
            ORDER BY c.table_name, c.ordinal_position
            """,
            (schema,),
        )
        cols_by_table: dict[str, list[Column]] = defaultdict(list)
        for row in cur.fetchall():
            tname = str(row["table_name"])
            cname = str(row["column_name"])
            data_type = str(row["data_type"])
            udt_name = str(row["udt_name"])
            nullable = str(row["is_nullable"]).upper() == "YES"
            default_expr = (
                str(row["column_default"])
                if row["column_default"] is not None
                else None
            )
            is_identity = str(row["is_identity"]).upper() == "YES" or (
                default_expr is not None and default_expr.startswith("nextval(")
            )
            has_default = default_expr is not None or is_identity
            table_pks = pks_by_table.get(tname, [])
            is_pk = cname in table_pks
            is_unique = cname in uniques_by_table.get(tname, set()) or (
                len(table_pks) == 1 and is_pk
            )

            py_type, enum_name = map_pg_type(data_type, udt_name, enum_by_name)
            hint = default_registry.resolve_column_hint(
                udt_name, data_type, installed_extensions
            )
            where_class = "WhereColumn"
            where_import = "pysqlboiler.queries.where"
            where_is_generic = True
            if hint is not None:
                if hint.py_type:
                    py_type = hint.py_type
                where_class = hint.where_class
                where_import = hint.where_import
                where_is_generic = hint.is_generic_where

            cols_by_table[tname].append(
                Column(
                    name=cname,
                    db_type=data_type,
                    udt_name=udt_name,
                    py_type=py_type,
                    nullable=nullable,
                    is_identity=is_identity,
                    has_default=has_default,
                    default_expr=default_expr,
                    is_primary_key=is_pk,
                    is_unique=is_unique,
                    is_jsonb=udt_name.lower() == "jsonb",
                    is_vector=udt_name.lower() == "vector",
                    enum_name=enum_name,
                    comment=row.get("comment"),
                    where_class=where_class,
                    where_import=where_import,
                    where_is_generic=where_is_generic,
                )
            )
        return cols_by_table

    @staticmethod
    def _load_foreign_keys(cur: Any, schema: str) -> list[ForeignKey]:
        cur.execute(
            """
            SELECT
                con.conname AS name,
                src.relname AS table_name,
                src_att.attname AS column_name,
                dst.relname AS foreign_table,
                dst_att.attname AS foreign_column
            FROM pg_constraint con
            JOIN pg_class src ON src.oid = con.conrelid
            JOIN pg_namespace src_ns ON src_ns.oid = src.relnamespace
            JOIN pg_class dst ON dst.oid = con.confrelid
            JOIN pg_namespace dst_ns ON dst_ns.oid = dst.relnamespace
            JOIN pg_attribute src_att
              ON src_att.attrelid = con.conrelid
             AND src_att.attnum = con.conkey[1]
            JOIN pg_attribute dst_att
              ON dst_att.attrelid = con.confrelid
             AND dst_att.attnum = con.confkey[1]
            WHERE con.contype = 'f'
              AND src_ns.nspname = %s
              AND dst_ns.nspname = %s
              AND array_length(con.conkey, 1) = 1
              AND array_length(con.confkey, 1) = 1
            ORDER BY src.relname, con.conname
            """,
            (schema, schema),
        )
        return [
            ForeignKey(
                name=str(row["name"]),
                table=str(row["table_name"]),
                column=str(row["column_name"]),
                foreign_table=str(row["foreign_table"]),
                foreign_column=str(row["foreign_column"]),
            )
            for row in cur.fetchall()
        ]
