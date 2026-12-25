from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum


class ColumnMode(StrEnum):
    """Strategy for selecting columns during INSERT, UPDATE, and UPSERT operations."""

    INFER = "infer"
    WHITELIST = "whitelist"
    BLACKLIST = "blacklist"
    GREYLIST = "greylist"
    NONE = "none"


@dataclass(frozen=True)
class Columns:
    """Immutable column-selection specification matching SQLBoiler's Columns."""

    mode: ColumnMode
    cols: tuple[str, ...] = ()


def infer() -> Columns:
    """Infer columns automatically (skip identity cols and None-valued default cols on insert)."""
    return Columns(mode=ColumnMode.INFER)


def whitelist(*cols: str) -> Columns:
    """Include only the explicitly specified columns."""
    return Columns(mode=ColumnMode.WHITELIST, cols=tuple(cols))


def blacklist(*cols: str) -> Columns:
    """Include all eligible columns except the specified ones."""
    return Columns(mode=ColumnMode.BLACKLIST, cols=tuple(cols))


def greylist(*cols: str) -> Columns:
    """Infer columns automatically, plus force-include the specified columns."""
    return Columns(mode=ColumnMode.GREYLIST, cols=tuple(cols))


def none() -> Columns:
    """Select no columns."""
    return Columns(mode=ColumnMode.NONE)


def resolve_insert_columns(
    all_cols: Sequence[str],
    identity_cols: Collection[str],
    default_cols: Collection[str],
    row_values: Mapping[str, object],
    columns: Columns,
) -> list[str]:
    """Resolve the concrete list of columns to include in an INSERT statement."""
    if columns.mode is ColumnMode.NONE:
        return []

    if columns.mode is ColumnMode.WHITELIST:
        return list(columns.cols)

    identity_set = set(identity_cols)
    default_set = set(default_cols)

    if columns.mode is ColumnMode.BLACKLIST:
        excluded = set(columns.cols)
        return [c for c in all_cols if c not in identity_set and c not in excluded]

    inferred = [
        c
        for c in all_cols
        if c not in identity_set and not (c in default_set and row_values.get(c) is None)
    ]

    if columns.mode is ColumnMode.INFER:
        return inferred

    # ColumnMode.GREYLIST: union of inferred columns and explicitly forced columns
    forced = set(columns.cols)
    inferred_set = set(inferred)
    combined = inferred_set | forced
    result = [c for c in all_cols if c in combined]
    seen = set(result)
    for c in columns.cols:
        if c not in seen:
            result.append(c)
            seen.add(c)
    return result


def resolve_update_columns(
    all_cols: Sequence[str],
    pk_cols: Collection[str],
    identity_cols: Collection[str],
    columns: Columns,
) -> list[str]:
    """Resolve the concrete list of columns to include in an UPDATE statement."""
    if columns.mode is ColumnMode.NONE:
        return []

    if columns.mode is ColumnMode.WHITELIST:
        return list(columns.cols)

    pk_set = set(pk_cols)
    identity_set = set(identity_cols)

    if columns.mode is ColumnMode.BLACKLIST:
        excluded = set(columns.cols)
        return [
            c
            for c in all_cols
            if c not in pk_set and c not in identity_set and c not in excluded
        ]

    inferred = [c for c in all_cols if c not in pk_set and c not in identity_set]

    if columns.mode is ColumnMode.INFER:
        return inferred

    # ColumnMode.GREYLIST: union of inferred columns and explicitly forced columns
    forced = set(columns.cols)
    inferred_set = set(inferred)
    combined = inferred_set | forced
    result = [c for c in all_cols if c in combined]
    seen = set(result)
    for c in columns.cols:
        if c not in seen:
            result.append(c)
            seen.add(c)
    return result
