from __future__ import annotations

import inspect
from collections import defaultdict
from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from typing import Any

HookFn = Callable[[Any, Any], Any]

_skip_hooks: ContextVar[bool] = ContextVar("pysqlboiler_skip_hooks", default=False)


class HookPoint(StrEnum):
    """The 9 SQLBoiler lifecycle hook points."""

    BEFORE_INSERT = "before_insert"
    AFTER_INSERT = "after_insert"
    BEFORE_UPDATE = "before_update"
    AFTER_UPDATE = "after_update"
    BEFORE_DELETE = "before_delete"
    AFTER_DELETE = "after_delete"
    BEFORE_UPSERT = "before_upsert"
    AFTER_UPSERT = "after_upsert"
    BEFORE_SELECT = "before_select"


def hooks_skipped() -> bool:
    """Return True if lifecycle hooks are currently suppressed in this context."""
    return _skip_hooks.get()


@contextmanager
def skip_hooks() -> Generator[None, None, None]:
    """Context manager that temporarily disables all lifecycle hook execution."""
    token = _skip_hooks.set(True)
    try:
        yield
    finally:
        _skip_hooks.reset(token)


class HookRegistry:
    """Per-model registry for synchronous and asynchronous lifecycle hooks."""

    def __init__(self) -> None:
        self._hooks: dict[type[Any], dict[HookPoint, list[HookFn]]] = defaultdict(
            lambda: defaultdict(list)
        )

    def add(self, model_cls: type[Any], point: HookPoint, fn: HookFn) -> None:
        """Register a hook function for a model class at a specific hook point."""
        self._hooks[model_cls][point].append(fn)

    def clear(self, model_cls: type[Any] | None = None) -> None:
        """Clear registered hooks for a specific model class, or all hooks if None."""
        if model_cls is None:
            self._hooks.clear()
        else:
            _ = self._hooks.pop(model_cls, None)

    def run(self, model_cls: type[Any], point: HookPoint, conn: Any, obj: Any) -> None:
        """Execute all registered hooks for (model_cls, point) synchronously."""
        if hooks_skipped():
            return
        model_hooks = self._hooks.get(model_cls)
        if not model_hooks:
            return
        for fn in list(model_hooks.get(point, ())):
            fn(conn, obj)

    async def arun(self, model_cls: type[Any], point: HookPoint, conn: Any, obj: Any) -> None:
        """Execute all registered hooks for (model_cls, point), awaiting async hooks."""
        if hooks_skipped():
            return
        model_hooks = self._hooks.get(model_cls)
        if not model_hooks:
            return
        for fn in list(model_hooks.get(point, ())):
            res = fn(conn, obj)
            if inspect.isawaitable(res):
                await res


default_hooks = HookRegistry()
