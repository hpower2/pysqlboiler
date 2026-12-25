"""Database introspection drivers and schema IR for pysqlboiler."""

from __future__ import annotations

from .base import Driver, resolve_relationships
from .psql import PostgreSQLDriver
from .sqlite import SQLiteDriver
from .types import (
    Column,
    DBInfo,
    EnumDef,
    ForeignKey,
    Relationship,
    RelationshipKind,
    Table,
    pluralize,
    sanitize_ident,
    singularize,
    to_pascal,
    to_snake,
)


def get_driver(name: str) -> Driver:
    """Return a database driver instance by dialect name."""
    normalized = name.strip().lower()
    if normalized in {"psql", "postgres", "postgresql"}:
        return PostgreSQLDriver()
    if normalized in {"sqlite", "sqlite3"}:
        return SQLiteDriver()
    raise ValueError(
        f"Unsupported driver: {name!r}. Supported drivers: 'psql', 'sqlite'."
    )


__all__ = [
    "Column",
    "DBInfo",
    "Driver",
    "EnumDef",
    "ForeignKey",
    "PostgreSQLDriver",
    "Relationship",
    "RelationshipKind",
    "SQLiteDriver",
    "Table",
    "get_driver",
    "pluralize",
    "resolve_relationships",
    "sanitize_ident",
    "singularize",
    "to_pascal",
    "to_snake",
]
