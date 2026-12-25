"""Comprehensive tests for pysqlboiler v0.2.0 PostgreSQL extensions and PG 16/17 features."""

from __future__ import annotations

import asyncio
import pathlib
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from typing import Any

import pytest

from pysqlboiler import boil, qm
from pysqlboiler.codegen import generate
from pysqlboiler.config import BoilerConfig
from pysqlboiler.drivers.types import Column, DBInfo, InstalledExtension, Table
from pysqlboiler.extensions import (
    ColumnTypeHint,
    ExtensionRegistry,
    ExtensionSpec,
    default_registry,
)
from pysqlboiler.queries.dialect import MYSQL_DIALECT, POSTGRES_DIALECT, SQLITE_DIALECT
from pysqlboiler.queries.ext_where import (
    GeoPoint,
    GeoWhereColumn,
    HStoreWhereColumn,
    LTreeWhereColumn,
    TextWhereColumn,
    VectorWhereColumn,
)
from pysqlboiler.queries.pg_where import (
    ArrayWhereColumn,
    FullTextWhereColumn,
    JsonbWhereColumn,
    PgRange,
    RangeWhereColumn,
)
from pysqlboiler.queries.query import Query

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pg_select(table: str, *mods: qm.QueryMod) -> tuple[str, tuple[Any, ...]]:
    q = Query(dialect=POSTGRES_DIALECT, from_table=table)
    q.apply(*mods)
    return q.build_select()


class _DummyCursor:
    rowcount: int = 0

    def close(self) -> None:
        return None


class _RecordingSyncConn:
    """Minimal sync Executor double for testing boil PG helpers."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, Any]] = []

    def execute(self, query: Any, params: Any = None, /) -> _DummyCursor:
        self.executed.append((str(query), params))
        return _DummyCursor()


class _RecordingAsyncConn:
    """Minimal async AsyncExecutor double for testing async PG helpers."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, Any]] = []

    async def execute(self, query: Any, params: Any = None, /) -> _DummyCursor:
        self.executed.append((str(query), params))
        return _DummyCursor()


# ---------------------------------------------------------------------------
# 1. ExtensionRegistry
# ---------------------------------------------------------------------------


class TestExtensionRegistry:
    def test_resolves_installed_extensions(self) -> None:
        installed = frozenset({"vector", "postgis", "ltree", "hstore", "citext", "pg_trgm"})

        vec = default_registry.resolve_column_hint("vector", "USER-DEFINED", installed)
        assert vec.where_class == "VectorWhereColumn"
        assert vec.where_import == "pysqlboiler.queries.ext_where"
        assert vec.py_type == "list[float]"
        assert vec.is_generic_where is False

        halfvec = default_registry.resolve_column_hint("halfvec", "USER-DEFINED", installed)
        assert halfvec.where_class == "VectorWhereColumn"

        sparsevec = default_registry.resolve_column_hint("sparsevec", "USER-DEFINED", installed)
        assert sparsevec.where_class == "VectorWhereColumn"
        assert sparsevec.py_type == "str"

        geom = default_registry.resolve_column_hint("geometry", "USER-DEFINED", installed)
        assert geom.where_class == "GeoWhereColumn"
        assert geom.py_type == "GeoPoint"
        assert geom.is_generic_where is False

        geog = default_registry.resolve_column_hint("geography", "USER-DEFINED", installed)
        assert geog.where_class == "GeoWhereColumn"
        assert geog.py_type == "GeoPoint"

        lt = default_registry.resolve_column_hint("ltree", "USER-DEFINED", installed)
        assert lt.where_class == "LTreeWhereColumn"
        assert lt.py_type == "str"
        assert lt.is_generic_where is False

        hs = default_registry.resolve_column_hint("hstore", "USER-DEFINED", installed)
        assert hs.where_class == "HStoreWhereColumn"
        assert hs.py_type == "dict[str, Optional[str]]"
        assert hs.is_generic_where is False

        ci = default_registry.resolve_column_hint("citext", "USER-DEFINED", installed)
        assert ci.where_class == "TextWhereColumn"
        assert ci.py_type == "str"
        assert ci.is_generic_where is False

        trgm_text = default_registry.resolve_column_hint("text", "text", installed)
        assert trgm_text.where_class == "TextWhereColumn"
        assert trgm_text.where_import == "pysqlboiler.queries.ext_where"
        assert trgm_text.is_generic_where is False

        trgm_varchar = default_registry.resolve_column_hint("varchar", "character varying", installed)
        assert trgm_varchar.where_class == "TextWhereColumn"

    def test_resolves_native_pg_types_without_extensions(self) -> None:
        empty: frozenset[str] = frozenset()

        jsonb = default_registry.resolve_column_hint("jsonb", "jsonb", empty)
        assert jsonb.where_class == "JsonbWhereColumn"
        assert jsonb.where_import == "pysqlboiler.queries.pg_where"
        assert jsonb.is_generic_where is False

        json_hint = default_registry.resolve_column_hint("json", "json", empty)
        assert json_hint.where_class == "JsonbWhereColumn"

        tsv = default_registry.resolve_column_hint("tsvector", "tsvector", empty)
        assert tsv.where_class == "FullTextWhereColumn"
        assert tsv.where_import == "pysqlboiler.queries.pg_where"
        assert tsv.is_generic_where is False

        arr_by_dtype = default_registry.resolve_column_hint("_text", "ARRAY", empty)
        assert arr_by_dtype.where_class == "ArrayWhereColumn"
        assert arr_by_dtype.where_import == "pysqlboiler.queries.pg_where"
        assert arr_by_dtype.is_generic_where is True

        arr_by_udt = default_registry.resolve_column_hint("_int4", "integer[]", empty)
        assert arr_by_udt.where_class == "ArrayWhereColumn"

        for rng_udt in ("int4range", "int8range", "numrange", "tsrange", "tstzrange", "daterange"):
            rng = default_registry.resolve_column_hint(rng_udt, rng_udt, empty)
            assert rng.where_class == "RangeWhereColumn"
            assert rng.where_import == "pysqlboiler.queries.pg_where"
            assert rng.is_generic_where is True

    def test_ignores_uninstalled_extensions(self) -> None:
        empty: frozenset[str] = frozenset()

        for udt, dtype in (
            ("vector", "USER-DEFINED"),
            ("geometry", "USER-DEFINED"),
            ("geography", "USER-DEFINED"),
            ("ltree", "USER-DEFINED"),
            ("hstore", "USER-DEFINED"),
            ("citext", "USER-DEFINED"),
            ("text", "text"),
            ("int8", "bigint"),
        ):
            hint = default_registry.resolve_column_hint(udt, dtype, empty)
            assert hint.where_class == "WhereColumn", f"Unexpected hint for uninstalled {udt}: {hint}"
            assert hint.where_import == "pysqlboiler.queries.where"
            assert hint.is_generic_where is True

    def test_custom_registry_registration(self) -> None:
        reg = ExtensionRegistry()
        spec = ExtensionSpec(
            ext_name="my_ext",
            display_name="MyExt",
            udt_hints={
                "my_type": ColumnTypeHint(
                    py_type="str",
                    where_class="MyWhereColumn",
                    where_import="my_pkg.where",
                    is_generic_where=False,
                )
            },
            applies_to_text=True,
        )
        reg.register(spec)
        assert reg.get("MY_EXT") == spec
        assert reg.all_specs() == [spec]

        # Ignored when not installed
        assert reg.resolve_column_hint("my_type", "USER-DEFINED", frozenset()).where_class == "WhereColumn"
        # Active when installed
        hint = reg.resolve_column_hint("my_type", "USER-DEFINED", frozenset({"my_ext"}))
        assert hint.where_class == "MyWhereColumn"
        text_hint = reg.resolve_column_hint("text", "text", frozenset({"my_ext"}))
        assert text_hint.where_class == "TextWhereColumn"


# ---------------------------------------------------------------------------
# 2. VectorWhereColumn (pgvector)
# ---------------------------------------------------------------------------


class TestVectorWhereColumn:
    def test_distance_predicates(self) -> None:
        col = VectorWhereColumn("embedding")
        vec = [0.1, 0.2, 0.3]

        sql, params = _pg_select("docs", col.cosine_within(vec, 0.25))
        assert sql == 'SELECT * FROM "docs" WHERE ("embedding" <=> %s::vector) <= %s'
        assert params == ("[0.1,0.2,0.3]", 0.25)

        sql, params = _pg_select("docs", col.cosine_similarity_gte(vec, 0.8))
        assert sql == 'SELECT * FROM "docs" WHERE (1.0 - ("embedding" <=> %s::vector)) >= %s'
        assert params == ("[0.1,0.2,0.3]", 0.8)

        sql, params = _pg_select("docs", col.l2_within(vec, 1.5))
        assert sql == 'SELECT * FROM "docs" WHERE ("embedding" <-> %s::vector) <= %s'
        assert params == ("[0.1,0.2,0.3]", 1.5)

        sql, params = _pg_select("docs", col.inner_product_lt(vec, -0.5))
        assert sql == 'SELECT * FROM "docs" WHERE ("embedding" <#> %s::vector) < %s'
        assert params == ("[0.1,0.2,0.3]", -0.5)

        sql, params = _pg_select("docs", col.l1_within(vec, 2.0))
        assert sql == 'SELECT * FROM "docs" WHERE ("embedding" <+> %s::vector) <= %s'
        assert params == ("[0.1,0.2,0.3]", 2.0)

    def test_vector_ordering_and_validation(self) -> None:
        col = VectorWhereColumn("embedding")
        vec = [1.0, 2.0]

        sql, params = _pg_select("docs", col.order_by_cosine(vec), qm.limit(5))
        assert sql == "SELECT * FROM \"docs\" ORDER BY \"embedding\" <=> '[1.0,2.0]'::vector ASC LIMIT 5"
        assert params == ()

        sql, params = _pg_select("docs", col.order_by_l2(vec))
        assert sql == "SELECT * FROM \"docs\" ORDER BY \"embedding\" <-> '[1.0,2.0]'::vector ASC"
        assert params == ()

        sql, params = _pg_select("docs", col.order_by_inner_product(vec))
        assert sql == "SELECT * FROM \"docs\" ORDER BY \"embedding\" <#> '[1.0,2.0]'::vector ASC"
        assert params == ()

        with pytest.raises(ValueError, match="finite float"):
            col.cosine_within([float("nan"), 1.0], 0.5)
        with pytest.raises(ValueError, match="finite float"):
            col.l2_within([0.1, 0.2], float("inf"))


# ---------------------------------------------------------------------------
# 3. GeoWhereColumn + GeoPoint (PostGIS)
# ---------------------------------------------------------------------------


class TestGeoWhereColumn:
    def test_geopoint_wkt(self) -> None:
        pt = GeoPoint(lng=106.8272, lat=-6.1751)
        assert pt.srid == 4326
        assert pt.to_wkt() == "SRID=4326;POINT(106.8272 -6.1751)"

        pt_custom = GeoPoint(lng=10.5, lat=20.25, srid=3857)
        assert pt_custom.to_wkt() == "SRID=3857;POINT(10.5 20.25)"

    def test_spatial_predicates_and_ordering(self) -> None:
        col = GeoWhereColumn("location")

        sql, params = _pg_select("places", col.dwithin(106.82, -6.17, 5000.0))
        assert sql == (
            'SELECT * FROM "places" WHERE '
            'ST_DWithin("location"::geography, ST_SetSRID(ST_MakePoint(%s, %s), %s)::geography, %s)'
        )
        assert params == (106.82, -6.17, 4326, 5000.0)

        sql, params = _pg_select("places", col.within_bbox(106.0, -7.0, 107.0, -6.0, srid=4326))
        assert sql == 'SELECT * FROM "places" WHERE "location" && ST_MakeEnvelope(%s, %s, %s, %s, %s)'
        assert params == (106.0, -7.0, 107.0, -6.0, 4326)

        poly = "POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))"
        sql, params = _pg_select("places", col.intersects_wkt(poly))
        assert sql == 'SELECT * FROM "places" WHERE ST_Intersects("location", ST_GeomFromText(%s, %s))'
        assert params == (poly, 4326)

        sql, params = _pg_select("places", col.contains_wkt(poly, srid=3857))
        assert sql == 'SELECT * FROM "places" WHERE ST_Contains("location", ST_GeomFromText(%s, %s))'
        assert params == (poly, 3857)

        sql, params = _pg_select("places", col.order_by_distance(106.82, -6.17))
        assert sql == (
            'SELECT * FROM "places" ORDER BY '
            '"location" <-> ST_SetSRID(ST_MakePoint(106.82, -6.17), 4326) ASC'
        )
        assert params == ()


# ---------------------------------------------------------------------------
# 4. LTreeWhereColumn, HStoreWhereColumn, TextWhereColumn
# ---------------------------------------------------------------------------


class TestLTreeHStoreTextWhereColumns:
    def test_ltree_predicates(self) -> None:
        col = LTreeWhereColumn("path")

        sql, params = _pg_select("categories", col.ancestor_of("Top.Science.Astronomy"))
        assert sql == 'SELECT * FROM "categories" WHERE "path" @> %s::ltree'
        assert params == ("Top.Science.Astronomy",)

        sql, params = _pg_select("categories", col.descendant_of("Top.Science"))
        assert sql == 'SELECT * FROM "categories" WHERE "path" <@ %s::ltree'
        assert params == ("Top.Science",)

        sql, params = _pg_select("categories", col.lquery("*.Astronomy.*"))
        assert sql == 'SELECT * FROM "categories" WHERE "path" ~ %s::lquery'
        assert params == ("*.Astronomy.*",)

        sql, params = _pg_select("categories", col.ltxtquery("Science & !Astrology"))
        assert sql == 'SELECT * FROM "categories" WHERE "path" @ %s::ltxtquery'
        assert params == ("Science & !Astrology",)

    def test_hstore_predicates_no_question_mark_collision(self) -> None:
        col = HStoreWhereColumn("attrs")

        sql, params = _pg_select(
            "items",
            col.has_key("color"),
            col.has_all_keys(["color", "size"]),
            col.has_any_keys(["sale", "featured"]),
            col.contains({"color": "blue", "note": 'a"b'}),
            col.key_eq("size", "XL"),
        )
        assert "?" not in sql
        assert sql.count("%s") == len(params)
        assert 'exist("attrs", %s)' in sql
        assert 'exists_all("attrs", %s::text[])' in sql
        assert 'exists_any("attrs", %s::text[])' in sql
        assert '"attrs" @> %s::hstore' in sql
        assert '("attrs" -> %s) = %s' in sql
        assert params == (
            "color",
            ["color", "size"],
            ["sale", "featured"],
            '"color"=>"blue", "note"=>"a\\"b"',
            "size",
            "XL",
        )

    def test_text_pg_trgm_predicates(self) -> None:
        col = TextWhereColumn("title")

        sql, params = _pg_select("articles", col.trgm_similar("postgresql"))
        assert sql == 'SELECT * FROM "articles" WHERE "title" % %s'
        assert params == ("postgresql",)

        sql, params = _pg_select("articles", col.word_similar("postgre"))
        assert sql == 'SELECT * FROM "articles" WHERE %s <% "title"'
        assert params == ("postgre",)

        sql, params = _pg_select("articles", col.strict_word_similar("postgres"))
        assert sql == 'SELECT * FROM "articles" WHERE %s <<% "title"'
        assert params == ("postgres",)

        sql, params = _pg_select("articles", col.trgm_similarity_gte("postgres", 0.35))
        assert sql == 'SELECT * FROM "articles" WHERE similarity("title", %s) >= %s'
        assert params == ("postgres", 0.35)

        sql, params = _pg_select("articles", col.order_by_trgm("O'Reilly"))
        assert sql == 'SELECT * FROM "articles" ORDER BY "title" <-> \'O\'\'Reilly\' ASC'
        assert params == ()


# ---------------------------------------------------------------------------
# 5. Native PG 16/17 WhereColumn subclasses
# ---------------------------------------------------------------------------


class TestNativePgWhereColumns:
    def test_jsonb_predicates_no_question_mark_collision(self) -> None:
        col = JsonbWhereColumn("metadata")
        jpath = "$.items[*] ? (@.price > 10)"

        sql, params = _pg_select(
            "events",
            col.contains({"tier": "pro"}),
            col.contained_by('{"tier": "pro", "active": true}'),
            col.has_key("tier"),
            col.has_any_keys(["tier", "plan"]),
            col.has_all_keys(["tier", "region"]),
            col.jsonpath_exists(jpath),
            col.jsonpath_match("$.active == true"),
            col.text_eq("region", "ap-southeast-1"),
            col.text_ilike("region", "ap-%"),
        )
        assert "?" not in sql
        assert sql.count("%s") == len(params)
        assert '"metadata" @> %s::jsonb' in sql
        assert '"metadata" <@ %s::jsonb' in sql
        assert 'jsonb_exists("metadata", %s)' in sql
        assert 'jsonb_exists_any("metadata", %s::text[])' in sql
        assert 'jsonb_exists_all("metadata", %s::text[])' in sql
        assert 'jsonb_path_exists("metadata", %s::jsonpath)' in sql
        assert 'jsonb_path_match("metadata", %s::jsonpath)' in sql
        assert '("metadata" ->> %s) = %s' in sql
        assert '("metadata" ->> %s) ILIKE %s' in sql
        assert params == (
            '{"tier": "pro"}',
            '{"tier": "pro", "active": true}',
            "tier",
            ["tier", "plan"],
            ["tier", "region"],
            jpath,
            "$.active == true",
            "region",
            "ap-southeast-1",
            "region",
            "ap-%",
        )

    def test_full_text_search_predicates_and_rank(self) -> None:
        col = FullTextWhereColumn("search_tsv")

        sql, params = _pg_select("docs", col.fts_match("python sql"))
        assert sql == 'SELECT * FROM "docs" WHERE "search_tsv" @@ websearch_to_tsquery(%s, %s)'
        assert params == ("english", "python sql")

        sql, params = _pg_select("docs", col.fts_plain("fast orm", config="simple"))
        assert sql == 'SELECT * FROM "docs" WHERE "search_tsv" @@ plainto_tsquery(%s, %s)'
        assert params == ("simple", "fast orm")

        sql, params = _pg_select("docs", col.fts_phrase("type safe", config="english"))
        assert sql == 'SELECT * FROM "docs" WHERE "search_tsv" @@ phraseto_tsquery(%s, %s)'
        assert params == ("english", "type safe")

        sql, params = _pg_select("docs", col.order_by_fts_rank("o'reilly sql", config="english"))
        assert sql == (
            'SELECT * FROM "docs" ORDER BY '
            "ts_rank_cd(\"search_tsv\", websearch_to_tsquery('english', 'o''reilly sql')) DESC"
        )
        assert params == ()

    def test_array_predicates(self) -> None:
        col: ArrayWhereColumn[str] = ArrayWhereColumn("tags")

        sql, params = _pg_select("posts", col.contains(["python", "pg"]))
        assert sql == 'SELECT * FROM "posts" WHERE "tags" @> %s'
        assert params == (["python", "pg"],)

        sql, params = _pg_select("posts", col.contained_by(["python", "pg", "rust"]))
        assert sql == 'SELECT * FROM "posts" WHERE "tags" <@ %s'
        assert params == (["python", "pg", "rust"],)

        sql, params = _pg_select("posts", col.overlaps(["pg", "sqlite"]))
        assert sql == 'SELECT * FROM "posts" WHERE "tags" && %s'
        assert params == (["pg", "sqlite"],)

        sql, params = _pg_select("posts", col.any_eq("python"))
        assert sql == 'SELECT * FROM "posts" WHERE %s = ANY("tags")'
        assert params == ("python",)

    def test_pgrange_literal_and_range_predicates(self) -> None:
        assert PgRange(1, 10).to_pg_literal() == "[1,10)"
        assert PgRange(1, 10, lower_inc=False, upper_inc=True).to_pg_literal() == "(1,10]"
        assert PgRange(lower=None, upper=10).to_pg_literal() == "(,10)"
        assert PgRange(lower=1, upper=None).to_pg_literal() == "[1,)"
        assert PgRange().to_pg_literal() == "(,)"
        assert PgRange(date(2026, 1, 1), date(2026, 2, 1)).to_pg_literal() == "[2026-01-01,2026-02-01)"
        dt_start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        dt_end = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
        assert (
            PgRange(dt_start, dt_end).to_pg_literal()
            == "[2026-01-01T00:00:00+00:00,2026-01-02T00:00:00+00:00)"
        )

        col: RangeWhereColumn[int] = RangeWhereColumn("valid_range")

        sql, params = _pg_select("bookings", col.contains_elem(5))
        assert sql == 'SELECT * FROM "bookings" WHERE "valid_range" @> %s'
        assert params == (5,)

        sql, params = _pg_select("bookings", col.contains_range(PgRange(2, 8)))
        assert sql == 'SELECT * FROM "bookings" WHERE "valid_range" @> %s'
        assert params == ("[2,8)",)

        sql, params = _pg_select("bookings", col.overlaps(PgRange(5, 15, upper_inc=True)))
        assert sql == 'SELECT * FROM "bookings" WHERE "valid_range" && %s'
        assert params == ("[5,15]",)

        sql, params = _pg_select("bookings", col.adjacent("[10,20)"))
        assert sql == 'SELECT * FROM "bookings" WHERE "valid_range" -|- %s'
        assert params == ("[10,20)",)


# ---------------------------------------------------------------------------
# 6. qm locking, time_bucket, build_bulk_insert, build_merge
# ---------------------------------------------------------------------------


class TestPgQueryModsAndBuilders:
    def test_for_update_skip_locked_and_for_no_key_update(self) -> None:
        sql, params = _pg_select(
            "jobs",
            qm.where("status = ?", "queued"),
            qm.limit(10),
            qm.for_update_skip_locked(),
        )
        assert sql == 'SELECT * FROM "jobs" WHERE status = %s LIMIT 10 FOR UPDATE SKIP LOCKED'
        assert params == ("queued",)

        sql, params = _pg_select("accounts", qm.for_no_key_update())
        assert sql == 'SELECT * FROM "accounts" FOR NO KEY UPDATE'
        assert params == ()

        # SQLite ignores FOR clauses because supports_for_update=False
        q_sqlite = Query(dialect=SQLITE_DIALECT, from_table="jobs")
        q_sqlite.apply(qm.for_update_skip_locked())
        sqlite_sql, _ = q_sqlite.build_select()
        assert "FOR UPDATE" not in sqlite_sql

    def test_time_bucket_valid_and_invalid(self) -> None:
        sql, params = _pg_select(
            "metrics",
            qm.time_bucket("5 minutes", "recorded_at", alias="bucket"),
            qm.select("AVG(value) AS avg_val"),
            qm.group_by("bucket"),
            qm.order_by("bucket DESC"),
        )
        assert sql == (
            "SELECT time_bucket('5 minutes', recorded_at) AS bucket, AVG(value) AS avg_val "
            'FROM "metrics" GROUP BY bucket ORDER BY bucket DESC'
        )
        assert params == ()

        with pytest.raises(ValueError, match="Invalid time_bucket interval"):
            qm.time_bucket("5 minutes'; DROP TABLE metrics--", "recorded_at")
        with pytest.raises(ValueError, match="Invalid time_bucket interval"):
            qm.time_bucket("   ", "recorded_at")
        with pytest.raises(ValueError, match="Invalid time_bucket alias"):
            qm.time_bucket("1 hour", "recorded_at", alias="bad alias")

    def test_build_bulk_insert(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT)
        sql, params = q.build_bulk_insert(
            "docs",
            ["title", "embedding", "meta"],
            [
                ["a", [0.1, 0.2], {"k": 1}],
                ["b", [0.3, 0.4], {"k": 2}],
            ],
            returning=["id"],
            on_conflict_do_nothing=True,
            vector_cols=frozenset({"embedding"}),
            jsonb_cols=frozenset({"meta"}),
        )
        assert sql == (
            'INSERT INTO "docs" ("title", "embedding", "meta") '
            "VALUES (%s, %s::vector, %s), (%s, %s::vector, %s) "
            'ON CONFLICT DO NOTHING RETURNING "id"'
        )
        assert len(params) == 6
        assert params[0] == "a"
        assert params[1] == "[0.1,0.2]"
        assert params[3] == "b"
        assert params[4] == "[0.3,0.4]"

        # MySQL uses INSERT IGNORE for on_conflict_do_nothing
        q_mysql = Query(dialect=MYSQL_DIALECT)
        mysql_sql, mysql_params = q_mysql.build_bulk_insert(
            "items",
            ["sku", "qty"],
            [["A", 1], ["B", 2]],
            on_conflict_do_nothing=True,
        )
        assert mysql_sql == "INSERT IGNORE INTO `items` (`sku`, `qty`) VALUES (%s, %s), (%s, %s)"
        assert mysql_params == ("A", 1, "B", 2)

        with pytest.raises(ValueError, match="at least one column"):
            q.build_bulk_insert("items", [], [["a"]])
        with pytest.raises(ValueError, match="at least one row"):
            q.build_bulk_insert("items", ["sku"], [])
        with pytest.raises(ValueError, match="does not match column count"):
            q.build_bulk_insert("items", ["sku", "qty"], [["A"]])

    def test_build_merge(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT)
        sql, params = q.build_merge(
            "inventory",
            {"sku": "SKU-1", "warehouse": "W1", "qty": 42},
            match_cols=["sku", "warehouse"],
            update_cols=["qty"],
        )
        assert sql == (
            'MERGE INTO "inventory" AS t '
            'USING (VALUES (%s, %s, %s)) AS s("sku", "warehouse", "qty") '
            'ON t."sku" = s."sku" AND t."warehouse" = s."warehouse" '
            'WHEN MATCHED THEN UPDATE SET "qty" = s."qty" '
            'WHEN NOT MATCHED THEN INSERT ("sku", "warehouse", "qty") '
            'VALUES (s."sku", s."warehouse", s."qty")'
        )
        assert params == ("SKU-1", "W1", 42)

        sql_custom, _ = q.build_merge(
            "inventory",
            {"sku": "SKU-2", "qty": 10},
            match_cols=["sku"],
            update_cols=[],
            insert_cols=["sku"],
        )
        assert "WHEN MATCHED" not in sql_custom
        assert 'WHEN NOT MATCHED THEN INSERT ("sku") VALUES (s."sku")' in sql_custom

        with pytest.raises(ValueError, match="at least one column value"):
            q.build_merge("inventory", {}, match_cols=["sku"], update_cols=["qty"])
        with pytest.raises(ValueError, match="at least one match column"):
            q.build_merge("inventory", {"sku": "A"}, match_cols=[], update_cols=["qty"])


# ---------------------------------------------------------------------------
# 7. boil.set_local, notify, listen (+ async & identifier validation)
# ---------------------------------------------------------------------------


class TestPgOps:
    def test_set_local_valid_and_invalid(self) -> None:
        conn = _RecordingSyncConn()
        boil.set_local(conn, "app.tenant_id", 42)
        boil.set_local(conn, "statement_timeout", "5s")
        assert conn.executed == [
            ("SELECT set_config(%s, %s, true)", ("app.tenant_id", "42")),
            ("SELECT set_config(%s, %s, true)", ("statement_timeout", "5s")),
        ]

        for bad_param in ("", "1bad", "app; DROP TABLE users", "app-id", "app id"):
            with pytest.raises(ValueError, match="Invalid PostgreSQL parameter name"):
                boil.set_local(conn, bad_param, "x")

    def test_notify_and_listen_valid_and_invalid(self) -> None:
        conn = _RecordingSyncConn()
        boil.notify(conn, "orders_changed", '{"id": 1}')
        boil.notify(conn, "ping")
        boil.listen(conn, "orders_changed", "events_2")

        assert conn.executed == [
            ("SELECT pg_notify(%s, %s)", ("orders_changed", '{"id": 1}')),
            ("SELECT pg_notify(%s, %s)", ("ping", "")),
            ("LISTEN orders_changed", None),
            ("LISTEN events_2", None),
        ]

        # Atomic validation: invalid second channel prevents executing the first
        conn_atomic = _RecordingSyncConn()
        for bad_channel in ("", "1chan", "bad; DROP TABLE users", "app.channel", "bad-chan"):
            with pytest.raises(ValueError, match="Invalid PostgreSQL LISTEN channel name"):
                boil.listen(conn_atomic, "good_channel", bad_channel)
        assert conn_atomic.executed == []

    def test_async_set_local_notify_listen(self) -> None:
        async def _run() -> None:
            conn = _RecordingAsyncConn()
            await boil.aset_local(conn, "app.user_id", "u_123")
            await boil.anotify(conn, "alerts", "hello")
            await boil.alisten(conn, "alerts", "metrics_1")
            assert conn.executed == [
                ("SELECT set_config(%s, %s, true)", ("app.user_id", "u_123")),
                ("SELECT pg_notify(%s, %s)", ("alerts", "hello")),
                ("LISTEN alerts", None),
                ("LISTEN metrics_1", None),
            ]
            with pytest.raises(ValueError, match="Invalid PostgreSQL parameter name"):
                await boil.aset_local(conn, "bad;param", "1")
            with pytest.raises(ValueError, match="Invalid PostgreSQL LISTEN channel name"):
                await boil.alisten(conn, "bad;channel")

        asyncio.run(_run())


# ---------------------------------------------------------------------------
# 8. End-to-end Codegen + basedpyright on table with ALL 10 column types
# ---------------------------------------------------------------------------


def _make_resolved_column(
    name: str,
    db_type: str,
    udt_name: str,
    py_type: str,
    installed: frozenset[str],
    *,
    nullable: bool = False,
    is_identity: bool = False,
    is_primary_key: bool = False,
    is_jsonb: bool = False,
    is_vector: bool = False,
) -> Column:
    hint = default_registry.resolve_column_hint(udt_name, db_type, installed)
    return Column(
        name=name,
        db_type=db_type,
        udt_name=udt_name,
        py_type=hint.py_type or py_type,
        nullable=nullable,
        is_identity=is_identity,
        has_default=is_identity,
        is_primary_key=is_primary_key,
        is_jsonb=is_jsonb,
        is_vector=is_vector,
        where_class=hint.where_class,
        where_import=hint.where_import,
        where_is_generic=hint.is_generic_where,
    )


def test_codegen_all_pg_extensions_and_basedpyright(tmp_path: pathlib.Path) -> None:
    installed_names = frozenset({"vector", "postgis", "ltree", "hstore", "pg_trgm"})
    extensions = (
        InstalledExtension(name="vector", version="0.7.4"),
        InstalledExtension(name="postgis", version="3.4.2"),
        InstalledExtension(name="ltree", version="1.2"),
        InstalledExtension(name="hstore", version="1.8"),
        InstalledExtension(name="pg_trgm", version="1.6"),
    )

    columns = (
        _make_resolved_column(
            "id", "bigint", "int8", "int", installed_names, is_identity=True, is_primary_key=True
        ),
        _make_resolved_column(
            "embedding", "USER-DEFINED", "vector", "list[float]", installed_names, is_vector=True
        ),
        _make_resolved_column(
            "location", "USER-DEFINED", "geography", "GeoPoint", installed_names
        ),
        _make_resolved_column(
            "category_path", "USER-DEFINED", "ltree", "str", installed_names
        ),
        _make_resolved_column(
            "attrs", "USER-DEFINED", "hstore", "dict[str, Optional[str]]", installed_names
        ),
        _make_resolved_column(
            "title", "text", "text", "str", installed_names
        ),
        _make_resolved_column(
            "metadata", "jsonb", "jsonb", "dict[str, Any]", installed_names, is_jsonb=True
        ),
        _make_resolved_column(
            "search_tsv", "tsvector", "tsvector", "str", installed_names
        ),
        _make_resolved_column(
            "tags", "ARRAY", "_text", "list[str]", installed_names
        ),
        _make_resolved_column(
            "valid_range", "int4range", "int4range", "PgRange[int]", installed_names
        ),
    )

    table = Table(
        schema="public",
        name="pg_kitchen_sinks",
        class_name="PgKitchenSink",
        module_name="pg_kitchen_sinks",
        columns=columns,
        primary_keys=("id",),
    )
    db_info = DBInfo(
        dialect="psql",
        schema="public",
        tables=(table,),
        enums=(),
        extensions=extensions,
    )

    gen_dir = tmp_path / "pg_ext_models"
    cfg = BoilerConfig(
        driver="psql",
        dsn="postgresql://localhost/test",
        output=gen_dir,
        schema="public",
        extensions=tuple(sorted(installed_names)),
    )

    ok, written = generate(db_info, cfg)
    assert ok is True
    model_file = gen_dir / "pg_kitchen_sinks.py"
    assert model_file in written
    src = model_file.read_text(encoding="utf-8")

    # Verify all 10 specialized WhereColumn classes are emitted
    for expected_cls in (
        "WhereColumn",
        "VectorWhereColumn",
        "GeoWhereColumn",
        "LTreeWhereColumn",
        "HStoreWhereColumn",
        "TextWhereColumn",
        "JsonbWhereColumn",
        "FullTextWhereColumn",
        "ArrayWhereColumn",
        "RangeWhereColumn",
    ):
        assert expected_cls in src, f"Expected {expected_cls} to be emitted in {model_file}"

    # Verify basedpyright reports 0 errors, 0 warnings on the generated package
    basedpyright_bin = shutil.which("basedpyright")
    if basedpyright_bin is None:
        candidate = pathlib.Path(sys.executable).resolve().parent / "basedpyright"
        if candidate.is_file():
            basedpyright_bin = str(candidate)
    assert basedpyright_bin is not None, "basedpyright executable not found in environment"

    proc = subprocess.run(
        [basedpyright_bin, str(gen_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, (
        f"basedpyright failed with exit code {proc.returncode}:\n"
        f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    assert "0 errors, 0 warnings" in proc.stdout, f"Unexpected basedpyright output:\n{proc.stdout}"
