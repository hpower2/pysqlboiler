"""Specialized ``WhereColumn`` builders and value types for PostgreSQL extensions.

Zero-dependency helpers supporting ``pgvector``, ``PostGIS``, ``pg_trgm``,
``ltree``, ``hstore``, and ``citext`` (which inherits standard text predicates).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pysqlboiler.queries.qm import QueryMod
from pysqlboiler.queries.query import Query, WhereClause
from pysqlboiler.queries.where import WhereColumn

__all__ = [
    "GeoPoint",
    "GeoWhereColumn",
    "HStoreWhereColumn",
    "LTreeWhereColumn",
    "TextWhereColumn",
    "VectorWhereColumn",
    "_vec_literal",
]


def _finite_float(value: float, label: str = "value") -> float:
    """Convert ``value`` to a finite ``float`` or raise :class:`ValueError`."""
    f = float(value)
    if not math.isfinite(f):
        raise ValueError(f"{label} must be a finite float, got {value!r}")
    return f


def _vec_literal(vec: Sequence[float]) -> str:
    """Format a float sequence as a pgvector text literal (e.g. ``[0.1,0.2]``)."""
    return "[" + ",".join(str(_finite_float(x, "vector element")) for x in vec) + "]"


def _escape_sql_literal(text: str) -> str:
    """Escape a Python string as a single-quoted SQL string literal."""
    return "'" + text.replace("'", "''") + "'"


def _hstore_literal(mapping: dict[str, str]) -> str:
    """Format a ``dict[str, str]`` as a PostgreSQL ``hstore`` text literal."""
    parts: list[str] = []
    for k, v in mapping.items():
        ek = str(k).replace("\\", "\\\\").replace('"', '\\"')
        ev = str(v).replace("\\", "\\\\").replace('"', '\\"')
        parts.append(f'"{ek}"=>"{ev}"')
    return ", ".join(parts)


@dataclass(frozen=True)
class GeoPoint:
    """Lightweight immutable geographic point with SRID (default WGS84 / 4326)."""

    lng: float
    lat: float
    srid: int = 4326

    def to_wkt(self) -> str:
        """Return Extended Well-Known Text (EWKT), e.g. ``SRID=4326;POINT(lng lat)``."""
        return f"SRID={self.srid};POINT({self.lng} {self.lat})"


class VectorWhereColumn(WhereColumn[list[float]]):
    """``WhereColumn`` subclass with ``pgvector`` distance & ordering helpers."""

    __slots__ = ()

    def cosine_within(self, vec: Sequence[float], max_distance: float) -> QueryMod:
        """``(col <=> ?::vector) <= ?`` (cosine distance)."""
        col = self.col
        lit = _vec_literal(vec)
        dist = _finite_float(max_distance, "max_distance")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} <=> ?::vector) <= ?",
                    args=(lit, dist),
                )
            )

        return _mod

    def cosine_similarity_gte(
        self, vec: Sequence[float], min_similarity: float
    ) -> QueryMod:
        """``(1.0 - (col <=> ?::vector)) >= ?`` (cosine similarity)."""
        col = self.col
        lit = _vec_literal(vec)
        sim = _finite_float(min_similarity, "min_similarity")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"(1.0 - ({q.dialect.quote(col)} <=> ?::vector)) >= ?",
                    args=(lit, sim),
                )
            )

        return _mod

    def l2_within(self, vec: Sequence[float], max_distance: float) -> QueryMod:
        """``(col <-> ?::vector) <= ?`` (Euclidean / L2 distance)."""
        col = self.col
        lit = _vec_literal(vec)
        dist = _finite_float(max_distance, "max_distance")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} <-> ?::vector) <= ?",
                    args=(lit, dist),
                )
            )

        return _mod

    def inner_product_lt(self, vec: Sequence[float], threshold: float) -> QueryMod:
        """``(col <#> ?::vector) < ?`` (negative inner product)."""
        col = self.col
        lit = _vec_literal(vec)
        thresh = _finite_float(threshold, "threshold")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} <#> ?::vector) < ?",
                    args=(lit, thresh),
                )
            )

        return _mod

    def l1_within(self, vec: Sequence[float], max_distance: float) -> QueryMod:
        """``(col <+> ?::vector) <= ?`` (Manhattan / L1 distance)."""
        col = self.col
        lit = _vec_literal(vec)
        dist = _finite_float(max_distance, "max_distance")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} <+> ?::vector) <= ?",
                    args=(lit, dist),
                )
            )

        return _mod

    def order_by_cosine(self, vec: Sequence[float]) -> QueryMod:
        """``ORDER BY col <=> '[...]'::vector ASC``."""
        col = self.col
        lit = _vec_literal(vec)

        def _mod(q: Query) -> None:
            q.order_by.append(f"{q.dialect.quote(col)} <=> '{lit}'::vector ASC")

        return _mod

    def order_by_l2(self, vec: Sequence[float]) -> QueryMod:
        """``ORDER BY col <-> '[...]'::vector ASC``."""
        col = self.col
        lit = _vec_literal(vec)

        def _mod(q: Query) -> None:
            q.order_by.append(f"{q.dialect.quote(col)} <-> '{lit}'::vector ASC")

        return _mod

    def order_by_inner_product(self, vec: Sequence[float]) -> QueryMod:
        """``ORDER BY col <#> '[...]'::vector ASC``."""
        col = self.col
        lit = _vec_literal(vec)

        def _mod(q: Query) -> None:
            q.order_by.append(f"{q.dialect.quote(col)} <#> '{lit}'::vector ASC")

        return _mod


class GeoWhereColumn(WhereColumn[Any]):
    """``WhereColumn`` subclass with ``PostGIS`` spatial predicates & ordering."""

    __slots__ = ()

    def dwithin(
        self, lng: float, lat: float, meters: float, *, srid: int = 4326
    ) -> QueryMod:
        """``ST_DWithin(col::geography, ST_SetSRID(ST_MakePoint(?, ?), ?)::geography, ?)``."""
        col = self.col
        lng_f = _finite_float(lng, "lng")
        lat_f = _finite_float(lat, "lat")
        meters_f = _finite_float(meters, "meters")
        srid_i = int(srid)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=(
                        f"ST_DWithin({q.dialect.quote(col)}::geography, "
                        "ST_SetSRID(ST_MakePoint(?, ?), ?)::geography, ?)"
                    ),
                    args=(lng_f, lat_f, srid_i, meters_f),
                )
            )

        return _mod

    def within_bbox(
        self,
        min_lng: float,
        min_lat: float,
        max_lng: float,
        max_lat: float,
        *,
        srid: int = 4326,
    ) -> QueryMod:
        """``col && ST_MakeEnvelope(?, ?, ?, ?, ?)``."""
        col = self.col
        args = (
            _finite_float(min_lng, "min_lng"),
            _finite_float(min_lat, "min_lat"),
            _finite_float(max_lng, "max_lng"),
            _finite_float(max_lat, "max_lat"),
            int(srid),
        )

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} && ST_MakeEnvelope(?, ?, ?, ?, ?)",
                    args=args,
                )
            )

        return _mod

    def intersects_wkt(self, wkt: str, *, srid: int = 4326) -> QueryMod:
        """``ST_Intersects(col, ST_GeomFromText(?, ?))``."""
        col = self.col
        srid_i = int(srid)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"ST_Intersects({q.dialect.quote(col)}, ST_GeomFromText(?, ?))",
                    args=(wkt, srid_i),
                )
            )

        return _mod

    def contains_wkt(self, wkt: str, *, srid: int = 4326) -> QueryMod:
        """``ST_Contains(col, ST_GeomFromText(?, ?))``."""
        col = self.col
        srid_i = int(srid)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"ST_Contains({q.dialect.quote(col)}, ST_GeomFromText(?, ?))",
                    args=(wkt, srid_i),
                )
            )

        return _mod

    def order_by_distance(
        self, lng: float, lat: float, *, srid: int = 4326
    ) -> QueryMod:
        """``ORDER BY col <-> ST_SetSRID(ST_MakePoint(lng, lat), srid) ASC``."""
        col = self.col
        lng_f = _finite_float(lng, "lng")
        lat_f = _finite_float(lat, "lat")
        srid_i = int(srid)

        def _mod(q: Query) -> None:
            q.order_by.append(
                f"{q.dialect.quote(col)} <-> ST_SetSRID(ST_MakePoint({lng_f}, {lat_f}), {srid_i}) ASC"
            )

        return _mod


class LTreeWhereColumn(WhereColumn[str]):
    """``WhereColumn`` subclass with PostgreSQL ``ltree`` hierarchical predicates."""

    __slots__ = ()

    def ancestor_of(self, path: str) -> QueryMod:
        """``col @> ?::ltree`` (column is an ancestor of or equal to ``path``)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @> ?::ltree",
                    args=(path,),
                )
            )

        return _mod

    def descendant_of(self, path: str) -> QueryMod:
        """``col <@ ?::ltree`` (column is a descendant of or equal to ``path``)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} <@ ?::ltree",
                    args=(path,),
                )
            )

        return _mod

    def lquery(self, pattern: str) -> QueryMod:
        """``col ~ ?::lquery`` (matches an ``lquery`` regular expression)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} ~ ?::lquery",
                    args=(pattern,),
                )
            )

        return _mod

    def ltxtquery(self, expr: str) -> QueryMod:
        """``col @ ?::ltxtquery`` (matches an ``ltxtquery`` full-text expression)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @ ?::ltxtquery",
                    args=(expr,),
                )
            )

        return _mod


class HStoreWhereColumn(WhereColumn[dict[str, Any]]):
    """``WhereColumn`` subclass with PostgreSQL ``hstore`` key/value predicates.

    Uses ``exist`` / ``exists_all`` / ``exists_any`` functions instead of ``?`` /
    ``?&`` / ``?|`` operators so ``?`` bind-placeholder conversion is unambiguous.
    """

    __slots__ = ()

    def has_key(self, key: str) -> QueryMod:
        """``exist(col, ?)``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"exist({q.dialect.quote(col)}, ?)",
                    args=(key,),
                )
            )

        return _mod

    def has_all_keys(self, keys: Sequence[str]) -> QueryMod:
        """``exists_all(col, ?::text[])``."""
        col = self.col
        key_list = list(keys)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"exists_all({q.dialect.quote(col)}, ?::text[])",
                    args=(key_list,),
                )
            )

        return _mod

    def has_any_keys(self, keys: Sequence[str]) -> QueryMod:
        """``exists_any(col, ?::text[])``."""
        col = self.col
        key_list = list(keys)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"exists_any({q.dialect.quote(col)}, ?::text[])",
                    args=(key_list,),
                )
            )

        return _mod

    def contains(self, mapping: dict[str, str]) -> QueryMod:
        """``col @> ?::hstore``."""
        col = self.col
        lit = _hstore_literal(mapping)

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} @> ?::hstore",
                    args=(lit,),
                )
            )

        return _mod

    def key_eq(self, key: str, value: str) -> QueryMod:
        """``(col -> ?) = ?``."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"({q.dialect.quote(col)} -> ?) = ?",
                    args=(key, value),
                )
            )

        return _mod


class TextWhereColumn(WhereColumn[str]):
    """``WhereColumn`` subclass with ``pg_trgm`` trigram similarity helpers."""

    __slots__ = ()

    def trgm_similar(self, text: str) -> QueryMod:
        """``col % ?`` (trigram similarity above threshold)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"{q.dialect.quote(col)} % ?",
                    args=(text,),
                )
            )

        return _mod

    def word_similar(self, text: str) -> QueryMod:
        """``? <% col`` (word similarity above threshold)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"? <% {q.dialect.quote(col)}",
                    args=(text,),
                )
            )

        return _mod

    def strict_word_similar(self, text: str) -> QueryMod:
        """``? <<% col`` (strict word similarity above threshold)."""
        col = self.col

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"? <<% {q.dialect.quote(col)}",
                    args=(text,),
                )
            )

        return _mod

    def trgm_similarity_gte(self, text: str, min_sim: float) -> QueryMod:
        """``similarity(col, ?) >= ?``."""
        col = self.col
        sim = _finite_float(min_sim, "min_sim")

        def _mod(q: Query) -> None:
            q.wheres.append(
                WhereClause(
                    clause=f"similarity({q.dialect.quote(col)}, ?) >= ?",
                    args=(text, sim),
                )
            )

        return _mod

    def order_by_trgm(self, text: str) -> QueryMod:
        """``ORDER BY col <-> '<escaped>' ASC``."""
        col = self.col
        lit = _escape_sql_literal(text)

        def _mod(q: Query) -> None:
            q.order_by.append(f"{q.dialect.quote(col)} <-> {lit} ASC")

        return _mod
