"""Built-in PostgreSQL extension specifications for pysqlboiler."""

from __future__ import annotations

from .base import ColumnTypeHint, ExtensionRegistry, ExtensionSpec

_EXT_WHERE_MODULE = "pysqlboiler.queries.ext_where"

BUILTIN_EXTENSIONS: tuple[ExtensionSpec, ...] = (
    ExtensionSpec(
        ext_name="vector",
        display_name="pgvector",
        udt_hints={
            "vector": ColumnTypeHint(
                py_type="list[float]",
                where_class="VectorWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
            "halfvec": ColumnTypeHint(
                py_type="list[float]",
                where_class="VectorWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
            "sparsevec": ColumnTypeHint(
                py_type="str",
                where_class="VectorWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
        },
    ),
    ExtensionSpec(
        ext_name="postgis",
        display_name="PostGIS",
        udt_hints={
            "geometry": ColumnTypeHint(
                py_type="GeoPoint",
                where_class="GeoWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
            "geography": ColumnTypeHint(
                py_type="GeoPoint",
                where_class="GeoWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
        },
    ),
    ExtensionSpec(
        ext_name="pg_trgm",
        display_name="pg_trgm",
        udt_hints={},
        applies_to_text=True,
    ),
    ExtensionSpec(
        ext_name="ltree",
        display_name="ltree",
        udt_hints={
            "ltree": ColumnTypeHint(
                py_type="str",
                where_class="LTreeWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
        },
    ),
    ExtensionSpec(
        ext_name="hstore",
        display_name="hstore",
        udt_hints={
            "hstore": ColumnTypeHint(
                py_type="dict[str, Optional[str]]",
                where_class="HStoreWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
        },
    ),
    ExtensionSpec(
        ext_name="citext",
        display_name="citext",
        udt_hints={
            "citext": ColumnTypeHint(
                py_type="str",
                where_class="TextWhereColumn",
                where_import=_EXT_WHERE_MODULE,
                is_generic_where=False,
            ),
        },
    ),
    ExtensionSpec(
        ext_name="timescaledb",
        display_name="TimescaleDB",
        udt_hints={},
    ),
    ExtensionSpec(
        ext_name="uuid-ossp",
        display_name="uuid-ossp",
        udt_hints={},
    ),
    ExtensionSpec(
        ext_name="pgcrypto",
        display_name="pgcrypto",
        udt_hints={},
    ),
)


def _build_default_registry() -> ExtensionRegistry:
    registry = ExtensionRegistry()
    for spec in BUILTIN_EXTENSIONS:
        registry.register(spec)
    return registry


default_registry: ExtensionRegistry = _build_default_registry()
