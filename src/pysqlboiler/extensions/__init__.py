"""Pluggable PostgreSQL Extension Registry for pysqlboiler."""

from __future__ import annotations

from .base import ColumnTypeHint, ExtensionRegistry, ExtensionSpec
from .builtin import default_registry

__all__ = [
    "ColumnTypeHint",
    "ExtensionRegistry",
    "ExtensionSpec",
    "default_registry",
]
