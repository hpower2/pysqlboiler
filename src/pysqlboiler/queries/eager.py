"""Recursive batched eager loader supporting dot-separated relation paths."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from pysqlboiler.queries.query import LoadClause, Query


def _group_loads(
    loads: Sequence[LoadClause],
) -> list[tuple[str, list[Callable[[Query], None]], list[LoadClause]]]:
    """Group LoadClauses by top-level relation name, preserving order.

    Returns a list of ``(rel_name, direct_mods, nested_loads)`` tuples.
    """
    grouped: dict[str, tuple[list[Callable[[Query], None]], list[LoadClause]]] = {}

    for lc in loads:
        if not lc.rel_path:
            continue
        parts = lc.rel_path.split(".", 1)
        head = parts[0]
        if head not in grouped:
            grouped[head] = ([], [])
        direct_mods, nested_loads = grouped[head]
        if len(parts) == 1:
            direct_mods.extend(lc.mods)
        else:
            nested_loads.append(LoadClause(rel_path=parts[1], mods=lc.mods))

    return [(rel, mods, nested) for rel, (mods, nested) in grouped.items()]


def _collect_children(objs: Sequence[Any], rel_name: str) -> list[Any]:
    """Extract hydrated child model instances for ``rel_name`` from parent objects."""
    children: list[Any] = []
    seen: set[int] = set()

    for obj in objs:
        r_container = getattr(obj, "R", None)
        if r_container is not None and hasattr(r_container, rel_name):
            val = getattr(r_container, rel_name)
        else:
            val = getattr(obj, rel_name, None)

        if val is None:
            continue
        if isinstance(val, (list, tuple)):
            for item in val:
                if item is not None and id(item) not in seen:
                    seen.add(id(item))
                    children.append(item)
        else:
            if id(val) not in seen:
                seen.add(id(val))
                children.append(val)

    return children


def execute_eager_loads(
    conn: Any,
    model_cls: type[Any],
    objs: list[Any],
    loads: Sequence[LoadClause],
) -> None:
    """Synchronously execute batched eager loads, recursing into nested dot-paths."""
    if not objs or not loads:
        return

    loader_ns = getattr(model_cls, "L", None)
    if loader_ns is None:
        raise AttributeError(
            f"Model {model_cls.__name__} does not define an eager loader namespace '.L'"
        )

    for rel_name, direct_mods, nested_loads in _group_loads(loads):
        loader_fn = getattr(loader_ns, f"load_{rel_name}", None)
        if loader_fn is None:
            raise AttributeError(
                f"Model {model_cls.__name__}.L has no loader method 'load_{rel_name}'"
            )
        loader_fn(conn, objs, *direct_mods)

        if nested_loads:
            children = _collect_children(objs, rel_name)
            if children:
                execute_eager_loads(conn, type(children[0]), children, nested_loads)


async def aexecute_eager_loads(
    conn: Any,
    model_cls: type[Any],
    objs: list[Any],
    loads: Sequence[LoadClause],
) -> None:
    """Asynchronously execute batched eager loads, recursing into nested dot-paths."""
    if not objs or not loads:
        return

    loader_ns = getattr(model_cls, "L", None)
    if loader_ns is None:
        raise AttributeError(
            f"Model {model_cls.__name__} does not define an eager loader namespace '.L'"
        )

    for rel_name, direct_mods, nested_loads in _group_loads(loads):
        loader_fn = getattr(loader_ns, f"aload_{rel_name}", None)
        if loader_fn is None:
            raise AttributeError(
                f"Model {model_cls.__name__}.L has no async loader method 'aload_{rel_name}'"
            )
        await loader_fn(conn, objs, *direct_mods)

        if nested_loads:
            children = _collect_children(objs, rel_name)
            if children:
                await aexecute_eager_loads(conn, type(children[0]), children, nested_loads)
