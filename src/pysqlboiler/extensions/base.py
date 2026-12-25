"""Pluggable PostgreSQL extension registry and column type-hint resolution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

_PG_RANGE_UDTS: frozenset[str] = frozenset(
    {
        "int4range",
        "int8range",
        "numrange",
        "tsrange",
        "tstzrange",
        "daterange",
    }
)

_PG_TEXT_UDTS: frozenset[str] = frozenset(
    {
        "text",
        "varchar",
        "bpchar",
        "citext",
    }
)


@dataclass(frozen=True)
class ColumnTypeHint:
    """Codegen hint describing a column's Python type and WhereColumn helper."""

    py_type: Optional[str] = None
    where_class: str = "WhereColumn"
    where_import: str = "pysqlboiler.queries.where"
    is_generic_where: bool = True


@dataclass(frozen=True)
class ExtensionSpec:
    """Specification for a PostgreSQL extension supported by pysqlboiler."""

    ext_name: str
    display_name: str
    udt_hints: dict[str, ColumnTypeHint] = field(default_factory=dict)
    applies_to_text: bool = False


class ExtensionRegistry:
    """Registry mapping installed PostgreSQL extensions and native types to codegen hints."""

    def __init__(self) -> None:
        self._specs: dict[str, ExtensionSpec] = {}

    def register(self, spec: ExtensionSpec) -> None:
        """Register or replace an extension specification by its PostgreSQL extname."""
        self._specs[spec.ext_name.lower()] = spec

    def get(self, ext_name: str) -> Optional[ExtensionSpec]:
        """Look up a registered extension specification by name."""
        return self._specs.get(ext_name.lower())

    def all_specs(self) -> list[ExtensionSpec]:
        """Return all registered extension specifications in registration order."""
        return list(self._specs.values())

    def resolve_column_hint(
        self,
        udt_name: str,
        data_type: str,
        installed_extensions: frozenset[str],
    ) -> ColumnTypeHint:
        """Resolve the codegen ColumnTypeHint for a PostgreSQL column.

        Resolution priority:
        1. Installed extensions' ``udt_hints`` (e.g. pgvector, PostGIS, ltree, hstore, citext).
        2. Native PostgreSQL 16/17 types (jsonb/json, tsvector, arrays, ranges).
        3. Text-search extension upgrade (``pg_trgm`` or any installed ``applies_to_text`` spec).
        4. Default generic ``WhereColumn``.
        """
        udt = udt_name.lower().strip()
        dtype = data_type.lower().strip()
        installed = frozenset(ext.lower() for ext in installed_extensions)

        # 1. Installed extensions' custom UDTs
        for ext_key, spec in self._specs.items():
            if ext_key in installed:
                hint = spec.udt_hints.get(udt)
                if hint is not None:
                    return hint

        # 2. Native PostgreSQL 16/17 types
        if udt in ("jsonb", "json"):
            return ColumnTypeHint(
                where_class="JsonbWhereColumn",
                where_import="pysqlboiler.queries.pg_where",
                is_generic_where=False,
            )

        if udt == "tsvector":
            return ColumnTypeHint(
                where_class="FullTextWhereColumn",
                where_import="pysqlboiler.queries.pg_where",
                is_generic_where=False,
            )

        if dtype == "array" or udt.startswith("_"):
            return ColumnTypeHint(
                where_class="ArrayWhereColumn",
                where_import="pysqlboiler.queries.pg_where",
                is_generic_where=True,
            )

        if udt in _PG_RANGE_UDTS:
            return ColumnTypeHint(
                where_class="RangeWhereColumn",
                where_import="pysqlboiler.queries.pg_where",
                is_generic_where=True,
            )

        # 3. Text extension upgrade (pg_trgm or custom applies_to_text extension)
        has_text_ext = "pg_trgm" in installed or any(
            spec.applies_to_text
            for ext_key, spec in self._specs.items()
            if ext_key in installed
        )
        if has_text_ext and udt in _PG_TEXT_UDTS:
            return ColumnTypeHint(
                where_class="TextWhereColumn",
                where_import="pysqlboiler.queries.ext_where",
                is_generic_where=False,
            )

        # 4. Fallback
        return ColumnTypeHint()
