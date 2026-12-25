"""Driver protocol and database-agnostic relationship resolver."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any, Optional, Protocol

from .types import (
    DBInfo,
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

_JOIN_TABLE_ALLOWED_EXTRA_COLS: frozenset[str] = frozenset(
    {"created_at", "updated_at", "deleted_at"}
)


class Driver(Protocol):
    """Protocol implemented by all database introspection drivers."""

    name: str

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
    ) -> DBInfo: ...


def apply_table_aliases(
    table_name: str,
    aliases: Optional[dict[str, Any]],
) -> tuple[str, str]:
    """Resolve (class_name, module_name) for a table, honoring optional aliases."""
    default_class = to_pascal(singularize(table_name))
    default_module = sanitize_ident(to_snake(table_name))
    if not aliases:
        return default_class, default_module

    table_aliases: Any = aliases.get("tables", aliases)
    if not isinstance(table_aliases, dict):
        return default_class, default_module

    entry = table_aliases.get(table_name)
    if not isinstance(entry, dict):
        return default_class, default_module

    class_name = entry.get("class_name") or entry.get("up_singular") or default_class
    module_name = entry.get("module_name") or default_module
    return str(class_name), sanitize_ident(str(module_name))


@dataclass(frozen=True)
class _CandidateRel:
    base_name: str
    disambiguator: str
    kind: RelationshipKind
    local_table: str
    local_column: str
    foreign_table: str
    foreign_class: str
    foreign_column: str
    join_table: Optional[str] = None
    join_local_column: Optional[str] = None
    join_foreign_column: Optional[str] = None


def _is_pure_join_table(table: Table, table_fkeys: list[ForeignKey]) -> bool:
    """Detect whether a table is a pure many-to-many join table.

    A table qualifies if:
    - It is not a view.
    - It has exactly 2 foreign keys on 2 distinct columns.
    - Either:
      1. Its composite primary key equals those 2 FK columns and any remaining
         columns are standard timestamp columns (or none), OR
      2. It has a PK and all columns outside {FK cols + PK cols} are standard
         timestamp columns (or none).
    """
    if table.is_view:
        return False
    if len(table_fkeys) != 2:
        return False
    fk_cols = {fk.column for fk in table_fkeys}
    if len(fk_cols) != 2:
        return False

    pk_cols = set(table.primary_keys)
    all_cols = {c.name for c in table.columns}

    if pk_cols == fk_cols:
        return (all_cols - fk_cols) <= _JOIN_TABLE_ALLOWED_EXTRA_COLS
    if pk_cols and (all_cols - fk_cols - pk_cols) <= _JOIN_TABLE_ALLOWED_EXTRA_COLS:
        return True
    return False


def _finalize_relationships(
    candidates: list[_CandidateRel],
) -> tuple[Relationship, ...]:
    """Deduplicate relationship names deterministically for a single table."""
    base_counts = Counter(c.base_name for c in candidates)
    used_names: set[str] = set()
    resolved: list[Relationship] = []

    for cand in candidates:
        if base_counts[cand.base_name] > 1:
            raw_name = f"{cand.base_name}_{cand.disambiguator}"
        else:
            raw_name = cand.base_name

        name = sanitize_ident(to_snake(raw_name))
        if name in used_names:
            alt = sanitize_ident(to_snake(f"{cand.base_name}_{cand.disambiguator}"))
            if alt not in used_names:
                name = alt
            else:
                suffix = 2
                while f"{name}_{suffix}" in used_names:
                    suffix += 1
                name = f"{name}_{suffix}"

        used_names.add(name)
        resolved.append(
            Relationship(
                name=name,
                const_name=name.upper(),
                kind=cand.kind,
                local_table=cand.local_table,
                local_column=cand.local_column,
                foreign_table=cand.foreign_table,
                foreign_class=cand.foreign_class,
                foreign_column=cand.foreign_column,
                join_table=cand.join_table,
                join_local_column=cand.join_local_column,
                join_foreign_column=cand.join_foreign_column,
            )
        )

    return tuple(resolved)


def resolve_relationships(
    tables: list[Table],
    fkeys: list[ForeignKey],
) -> list[Table]:
    """Resolve SQL + virtual FKs into join-table flags and ORM relationships."""
    table_by_name: dict[str, Table] = {t.name: t for t in tables}

    # Deduplicate and normalize FKs against known tables.
    seen_fk_keys: set[tuple[str, str, str, str]] = set()
    fkeys_by_table: dict[str, list[ForeignKey]] = defaultdict(list)

    for fk in fkeys:
        if fk.table not in table_by_name or fk.foreign_table not in table_by_name:
            continue
        dedup_key = (fk.table, fk.column, fk.foreign_table, fk.foreign_column)
        if dedup_key in seen_fk_keys:
            continue
        seen_fk_keys.add(dedup_key)

        local_tbl = table_by_name[fk.table]
        foreign_tbl = table_by_name[fk.foreign_table]

        local_unique = (
            fk.unique
            or fk.column in local_tbl.unique_columns
            or local_tbl.primary_keys == (fk.column,)
        )
        foreign_unique = (
            fk.foreign_unique
            or fk.foreign_column in foreign_tbl.unique_columns
            or foreign_tbl.primary_keys == (fk.foreign_column,)
        )
        normalized_fk = replace(
            fk,
            unique=local_unique,
            foreign_unique=foreign_unique,
        )
        fkeys_by_table[fk.table].append(normalized_fk)

    # Identify pure many-to-many join tables.
    join_table_names: set[str] = set()
    for t in tables:
        if _is_pure_join_table(t, fkeys_by_table.get(t.name, [])):
            join_table_names.add(t.name)

    candidates_by_table: dict[str, list[_CandidateRel]] = defaultdict(list)

    for t in tables:
        t_fkeys = fkeys_by_table.get(t.name, [])
        if t.name in join_table_names:
            fk_a, fk_b = t_fkeys[0], t_fkeys[1]
            table_a = table_by_name[fk_a.foreign_table]
            table_b = table_by_name[fk_b.foreign_table]

            # Keep to_one relationships on the join table itself if queried directly.
            for fk in (fk_a, fk_b):
                target = table_by_name[fk.foreign_table]
                candidates_by_table[t.name].append(
                    _CandidateRel(
                        base_name=singularize(target.name),
                        disambiguator=fk.column,
                        kind="to_one",
                        local_table=t.name,
                        local_column=fk.column,
                        foreign_table=target.name,
                        foreign_class=target.class_name,
                        foreign_column=fk.foreign_column,
                    )
                )

            # Side A -> Side B via join table
            candidates_by_table[table_a.name].append(
                _CandidateRel(
                    base_name=pluralize(singularize(table_b.name)),
                    disambiguator=f"{t.name}_{fk_b.column}",
                    kind="many_to_many",
                    local_table=table_a.name,
                    local_column=fk_a.foreign_column,
                    foreign_table=table_b.name,
                    foreign_class=table_b.class_name,
                    foreign_column=fk_b.foreign_column,
                    join_table=t.name,
                    join_local_column=fk_a.column,
                    join_foreign_column=fk_b.column,
                )
            )
            # Side B -> Side A via join table
            candidates_by_table[table_b.name].append(
                _CandidateRel(
                    base_name=pluralize(singularize(table_a.name)),
                    disambiguator=f"{t.name}_{fk_a.column}",
                    kind="many_to_many",
                    local_table=table_b.name,
                    local_column=fk_b.foreign_column,
                    foreign_table=table_a.name,
                    foreign_class=table_a.class_name,
                    foreign_column=fk_a.foreign_column,
                    join_table=t.name,
                    join_local_column=fk_b.column,
                    join_foreign_column=fk_a.column,
                )
            )
            continue

        for fk in t_fkeys:
            parent = table_by_name[fk.foreign_table]

            # Forward: child -> parent (to_one)
            candidates_by_table[t.name].append(
                _CandidateRel(
                    base_name=singularize(parent.name),
                    disambiguator=fk.column,
                    kind="to_one",
                    local_table=t.name,
                    local_column=fk.column,
                    foreign_table=parent.name,
                    foreign_class=parent.class_name,
                    foreign_column=fk.foreign_column,
                )
            )

            # Reverse: parent -> child (one_to_one if FK column is unique, else to_many)
            if fk.unique:
                rev_kind: RelationshipKind = "one_to_one"
                rev_base = singularize(t.name)
            else:
                rev_kind = "to_many"
                rev_base = pluralize(singularize(t.name))

            candidates_by_table[parent.name].append(
                _CandidateRel(
                    base_name=rev_base,
                    disambiguator=fk.column,
                    kind=rev_kind,
                    local_table=parent.name,
                    local_column=fk.foreign_column,
                    foreign_table=t.name,
                    foreign_class=t.class_name,
                    foreign_column=fk.column,
                )
            )

    result: list[Table] = []
    for t in tables:
        rels = _finalize_relationships(candidates_by_table.get(t.name, []))
        result.append(
            replace(
                t,
                is_join_table=t.name in join_table_names,
                fkeys=tuple(fkeys_by_table.get(t.name, ())),
                relationships=rels,
            )
        )
    return result
