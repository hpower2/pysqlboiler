"""pysqlboiler — SQL-first Python ORM code generator inspired by Go's SQLBoiler."""

from __future__ import annotations

from . import boil
from .model_base import BaseModel, M, ModelQuery
from .queries import qm

__version__ = "0.2.0"

__all__ = [
    "M",
    "BaseModel",
    "ModelQuery",
    "boil",
    "qm",
    "__version__",
]
