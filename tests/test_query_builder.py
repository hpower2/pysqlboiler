"""Unit tests for pysqlboiler.queries, pysqlboiler.boil, and pysqlboiler.config."""

from __future__ import annotations

from collections.abc import Iterator

import asyncio
import json
import pathlib
import sqlite3
from typing import Any

import pytest
from psycopg.types.json import Jsonb

from pysqlboiler import boil
from pysqlboiler.config import (
    DEFAULT_BLACKLIST,
    BoilerConfig,
    TypeReplace,
    VirtualRelationship,
    load_config,
)
from pysqlboiler.queries import (
    MYSQL_DIALECT,
    POSTGRES_DIALECT,
    SQLITE_DIALECT,
    Query,
    WhereColumn,
    convert_placeholders,
    get_dialect,
    qm,
)


# =============================================================================
# 1. Dialect placeholder conversion & identifier quoting
# =============================================================================


class TestDialect:
    def test_convert_placeholders_postgres_basic(self) -> None:
        assert convert_placeholders("a = ? AND b = ?", POSTGRES_DIALECT) == "a = %s AND b = %s"

    def test_convert_placeholders_sqlite_unchanged(self) -> None:
        clause = "a = ? AND b = 'x?y'"
        assert convert_placeholders(clause, SQLITE_DIALECT) == clause

    def test_convert_placeholders_preserves_quoted_strings_and_identifiers(self) -> None:
        clause = (
            "msg = 'quoted?str' AND alt = 'it''s?fine' AND esc = 'foo\\'?bar' "
            'AND "col?name" = ? AND "weird""?col" = ?'
        )
        expected = (
            "msg = 'quoted?str' AND alt = 'it''s?fine' AND esc = 'foo\\'?bar' "
            'AND "col?name" = %s AND "weird""?col" = %s'
        )
        assert convert_placeholders(clause, POSTGRES_DIALECT) == expected
        assert convert_placeholders(clause, MYSQL_DIALECT) == expected

    def test_quote_dotted_identifiers_and_edge_cases(self) -> None:
        assert POSTGRES_DIALECT.quote("users") == '"users"'
        assert POSTGRES_DIALECT.quote("users.email") == '"users"."email"'
        assert POSTGRES_DIALECT.quote("public.users.id") == '"public"."users"."id"'
        assert POSTGRES_DIALECT.quote("users.*") == '"users".*'
        assert POSTGRES_DIALECT.quote("*") == "*"
        assert POSTGRES_DIALECT.quote("") == ""
        assert POSTGRES_DIALECT.quote('"users"."id"') == '"users"."id"'
        assert POSTGRES_DIALECT.quote('weird"col') == '"weird""col"'

        assert MYSQL_DIALECT.quote("users.email") == "`users`.`email`"
        assert MYSQL_DIALECT.quote("`users`.`id`") == "`users`.`id`"
        assert SQLITE_DIALECT.quote("users.email") == '"users"."email"'

    def test_get_dialect_aliases_and_unknown(self) -> None:
        for alias in ("postgres", "postgresql", "PG", "psql"):
            assert get_dialect(alias) is POSTGRES_DIALECT
        for alias in ("sqlite", "SQLITE3"):
            assert get_dialect(alias) is SQLITE_DIALECT
        for alias in ("mysql", "MariaDB"):
            assert get_dialect(alias) is MYSQL_DIALECT
        with pytest.raises(ValueError, match="Unsupported SQL dialect"):
            get_dialect("oracle")


# =============================================================================
# 2. Query mods (qm.*) and Query SQL builders
# =============================================================================


class TestQueryMods:
    def test_select_distinct_where_and_or(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.distinct("users.id", "users.email"),
            qm.from_("users"),
            qm.where("active = ?", True),
            qm.and_("age >= ?", 18),
            qm.or_("role = ?", "admin"),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT DISTINCT users.id, users.email FROM "users" '
            "WHERE active = %s AND age >= %s OR role = %s"
        )
        assert params == (True, 18, "admin")

    def test_select_projection_and_distinct_without_cols(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.select("id", "name"),
            qm.distinct(),
            qm.from_("items"),
        )
        sql, params = q.build_select()
        assert sql == 'SELECT DISTINCT id, name FROM "items"'
        assert params == ()

    def test_nested_boolean_grouping_expr_and_or2(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("users"),
            qm.expr(
                qm.where("status = ?", "active"),
                qm.and_("score > ?", 50),
            ),
            qm.or2(
                qm.expr(
                    qm.where("role = ?", "admin"),
                    qm.and_("verified = ?", True),
                )
            ),
            qm.or2(qm.where("vip = ?", True)),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT * FROM "users" '
            "WHERE (status = %s AND score > %s) "
            "OR (role = %s AND verified = %s) "
            "OR vip = %s"
        )
        assert params == ("active", 50, "admin", True, True)

    def test_where_in_and_where_not_in(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("orders"),
            qm.where_in("status", ["paid", "shipped"]),
            qm.and_in("region IN (?)", ["us", "eu"]),
            qm.or_in("priority", [1, 2]),
            qm.where_not_in("user_id", [99, 100]),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT * FROM "orders" '
            "WHERE status IN (%s, %s) "
            "AND region IN (%s, %s) "
            "OR priority IN (%s, %s) "
            "AND user_id NOT IN (%s, %s)"
        )
        assert params == ("paid", "shipped", "us", "eu", 1, 2, 99, 100)

    def test_empty_where_in_and_where_not_in_safe_handling(self) -> None:
        q_in = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("orders"),
            qm.where_in("status", []),
        )
        sql_in, params_in = q_in.build_select()
        assert sql_in == 'SELECT * FROM "orders" WHERE 1 = 0'
        assert params_in == ()

        q_not_in = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("orders"),
            qm.where_not_in("status", []),
        )
        sql_not_in, params_not_in = q_not_in.build_select()
        assert sql_not_in == 'SELECT * FROM "orders" WHERE 1 = 1'
        assert params_not_in == ()

    def test_joins_group_by_having_order_limit_offset_for_update(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.select("users.id", "COUNT(orders.id) AS order_count"),
            qm.from_("users"),
            qm.inner_join("orders ON orders.user_id = users.id AND orders.kind = ?", "retail"),
            qm.left_outer_join("profiles ON profiles.user_id = users.id"),
            qm.where("users.active = ?", True),
            qm.group_by("users.id"),
            qm.having("COUNT(orders.id) >= ?", 3),
            qm.order_by("order_count DESC", "users.id ASC"),
            qm.limit(20),
            qm.offset(40),
            qm.for_("UPDATE"),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT users.id, COUNT(orders.id) AS order_count FROM "users" '
            "INNER JOIN orders ON orders.user_id = users.id AND orders.kind = %s "
            "LEFT OUTER JOIN profiles ON profiles.user_id = users.id "
            "WHERE users.active = %s "
            "GROUP BY users.id "
            "HAVING COUNT(orders.id) >= %s "
            "ORDER BY order_count DESC, users.id ASC "
            "LIMIT 20 OFFSET 40 FOR UPDATE"
        )
        assert params == ("retail", True, 3)

    def test_join_qualifies_star_and_sqlite_omits_for_update(self) -> None:
        q = Query(dialect=SQLITE_DIALECT).apply(
            qm.from_("users"),
            qm.left_outer_join("orders ON orders.user_id = users.id"),
            qm.for_("UPDATE"),
        )
        sql, params = q.build_select()
        assert sql == 'SELECT "users".* FROM "users" LEFT OUTER JOIN orders ON orders.user_id = users.id'
        assert params == ()

    def test_with_cte_param_order(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.with_("recent_orders", "SELECT * FROM orders WHERE total > ?", 100),
            qm.from_("recent_orders"),
            qm.where("status = ?", "paid"),
        )
        sql, params = q.build_select()
        assert sql == (
            'WITH "recent_orders" AS (SELECT * FROM orders WHERE total > %s) '
            'SELECT * FROM "recent_orders" WHERE status = %s'
        )
        assert params == (100, "paid")

    def test_raw_sql_escape_hatch(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("users"),
            qm.where("ignored = ?", 1),
            qm.sql("SELECT id, 'keep?this' FROM users WHERE email = ? AND active = ?", "a@b.com", True),
        )
        sql, params = q.build_select()
        assert sql == "SELECT id, 'keep?this' FROM users WHERE email = %s AND active = %s"
        assert params == ("a@b.com", True)

        count_sql, count_params = q.build_count()
        assert count_sql == (
            "SELECT COUNT(*) FROM (SELECT id, 'keep?this' FROM users WHERE email = %s AND active = %s) "
            "AS _count_subquery"
        )
        assert count_params == ("a@b.com", True)

        exists_sql, exists_params = q.build_exists()
        assert exists_sql == (
            "SELECT EXISTS(SELECT id, 'keep?this' FROM users WHERE email = %s AND active = %s)"
        )
        assert exists_params == ("a@b.com", True)

    def test_build_count_exists_update_delete(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT).apply(
            qm.from_("users"),
            qm.where("active = ?", True),
        )
        c_sql, c_params = q.build_count()
        assert c_sql == 'SELECT COUNT(*) FROM "users" WHERE active = %s'
        assert c_params == (True,)

        e_sql, e_params = q.build_exists()
        assert e_sql == 'SELECT EXISTS(SELECT 1 FROM "users" WHERE active = %s LIMIT 1)'
        assert e_params == (True,)

        u_sql, u_params = q.build_update({"name": "Alice"}, returning=("id", "name"))
        assert u_sql == 'UPDATE "users" SET "name" = %s WHERE active = %s RETURNING "id", "name"'
        assert u_params == ("Alice", True)

        d_sql, d_params = q.build_delete(returning=("id",))
        assert d_sql == 'DELETE FROM "users" WHERE active = %s RETURNING "id"'
        assert d_params == (True,)


# =============================================================================
# 3. Soft-delete injection and qm.with_deleted() bypass
# =============================================================================


class TestSoftDelete:
    def test_soft_delete_injected_when_no_wheres(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT, from_table="users", soft_delete_col="deleted_at")
        sql, params = q.build_select()
        assert sql == 'SELECT * FROM "users" WHERE "deleted_at" IS NULL'
        assert params == ()

    def test_soft_delete_injected_with_and_where(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT, from_table="users", soft_delete_col="deleted_at").apply(
            qm.where("email = ?", "a@b.com")
        )
        sql, params = q.build_select()
        assert sql == 'SELECT * FROM "users" WHERE email = %s AND "deleted_at" IS NULL'
        assert params == ("a@b.com",)

    def test_soft_delete_parenthesizes_top_level_or(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT, from_table="users", soft_delete_col="deleted_at").apply(
            qm.where("role = ?", "admin"),
            qm.or_("role = ?", "owner"),
        )
        sql, params = q.build_select()
        assert sql == 'SELECT * FROM "users" WHERE (role = %s OR role = %s) AND "deleted_at" IS NULL'
        assert params == ("admin", "owner")

    def test_soft_delete_qualified_with_joins(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT, from_table="users", soft_delete_col="deleted_at").apply(
            qm.inner_join("orders ON orders.user_id = users.id"),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT "users".* FROM "users" '
            "INNER JOIN orders ON orders.user_id = users.id "
            'WHERE "users"."deleted_at" IS NULL'
        )
        assert params == ()

    def test_with_deleted_bypasses_soft_delete(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT, from_table="users", soft_delete_col="deleted_at").apply(
            qm.where("active = ?", False),
            qm.with_deleted(),
        )
        assert q.build_select() == ('SELECT * FROM "users" WHERE active = %s', (False,))
        assert q.build_count() == ('SELECT COUNT(*) FROM "users" WHERE active = %s', (False,))
        assert q.build_exists() == (
            'SELECT EXISTS(SELECT 1 FROM "users" WHERE active = %s LIMIT 1)',
            (False,),
        )


# =============================================================================
# 4. build_insert & build_upsert (ON CONFLICT, pgvector, JSONB)
# =============================================================================


class TestInsertAndUpsert:
    def test_build_insert_postgres_returning_vector_and_jsonb(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT)
        sql, params = q.build_insert(
            "documents",
            {
                "title": "Spec",
                "embedding": [0.1, 0.2, 0.3],
                "meta": {"tags": ["orm", "sql"]},
                "empty_meta": None,
            },
            returning=("id", "created_at"),
            vector_cols=frozenset({"embedding"}),
            jsonb_cols=frozenset({"meta", "empty_meta"}),
        )
        assert sql == (
            'INSERT INTO "documents" ("title", "embedding", "meta", "empty_meta") '
            'VALUES (%s, %s::vector, %s, %s) RETURNING "id", "created_at"'
        )
        assert params[0] == "Spec"
        assert params[1] == "[0.1,0.2,0.3]"
        assert isinstance(params[2], Jsonb)
        assert params[2].obj == {"tags": ["orm", "sql"]}
        assert params[3] is None

    def test_build_insert_jsonb_passthrough_and_sqlite_serialization(self) -> None:
        wrapped = Jsonb({"k": 1})
        q_pg = Query(dialect=POSTGRES_DIALECT)
        _, pg_params = q_pg.build_insert(
            "docs",
            {"meta": wrapped, "embedding": "[1,2]"},
            vector_cols=frozenset({"embedding"}),
            jsonb_cols=frozenset({"meta"}),
        )
        assert pg_params[0] is wrapped
        assert pg_params[1] == "[1,2]"

        q_sq = Query(dialect=SQLITE_DIALECT)
        sq_sql, sq_params = q_sq.build_insert(
            "docs",
            {"meta": {"a": 1}, "embedding": [1.0, 2.0]},
            vector_cols=frozenset({"embedding"}),
            jsonb_cols=frozenset({"meta"}),
        )
        assert sq_sql == 'INSERT INTO "docs" ("meta", "embedding") VALUES (?, ?)'
        assert json.loads(sq_params[0]) == {"a": 1}
        assert json.loads(sq_params[1]) == [1.0, 2.0]

    def test_build_insert_empty_values(self) -> None:
        assert Query(dialect=POSTGRES_DIALECT).build_insert("logs", {}) == (
            'INSERT INTO "logs" DEFAULT VALUES',
            (),
        )
        assert Query(dialect=MYSQL_DIALECT).build_insert("logs", {}) == (
            "INSERT INTO `logs` () VALUES ()",
            (),
        )

    def test_build_upsert_do_update_and_do_nothing(self) -> None:
        q = Query(dialect=POSTGRES_DIALECT)
        sql, params = q.build_upsert(
            "users",
            {"id": 1, "email": "a@b.com", "meta": {"v": 2}, "vec": [0.5, 0.5]},
            conflict_cols=("id",),
            update_cols=("email", "meta", "vec"),
            update_on_conflict=True,
            returning=("id",),
            vector_cols=frozenset({"vec"}),
            jsonb_cols=frozenset({"meta"}),
        )
        assert sql == (
            'INSERT INTO "users" ("id", "email", "meta", "vec") '
            "VALUES (%s, %s, %s, %s::vector) "
            'ON CONFLICT ("id") DO UPDATE SET '
            '"email" = EXCLUDED."email", "meta" = EXCLUDED."meta", "vec" = EXCLUDED."vec" '
            'RETURNING "id"'
        )
        assert params[0] == 1
        assert params[1] == "a@b.com"
        assert isinstance(params[2], Jsonb)
        assert params[3] == "[0.5,0.5]"

        sql_nothing, params_nothing = q.build_upsert(
            "users",
            {"id": 1, "email": "a@b.com"},
            conflict_cols=("id",),
            update_cols=(),
            update_on_conflict=False,
        )
        assert sql_nothing == (
            'INSERT INTO "users" ("id", "email") VALUES (%s, %s) '
            'ON CONFLICT ("id") DO NOTHING'
        )
        assert params_nothing == (1, "a@b.com")

        sql_any_nothing, _ = q.build_upsert(
            "users",
            {"id": 1},
            conflict_cols=(),
            update_cols=(),
            update_on_conflict=False,
        )
        assert sql_any_nothing == 'INSERT INTO "users" ("id") VALUES (%s) ON CONFLICT DO NOTHING'

    def test_build_upsert_mysql(self) -> None:
        q = Query(dialect=MYSQL_DIALECT)
        sql, params = q.build_upsert(
            "users",
            {"id": 1, "email": "a@b.com"},
            conflict_cols=("id",),
            update_cols=("email",),
            update_on_conflict=True,
        )
        assert sql == (
            "INSERT INTO `users` (`id`, `email`) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE `email` = VALUES(`email`)"
        )
        assert params == (1, "a@b.com")

        sql_ign, _ = q.build_upsert(
            "users",
            {"id": 1, "email": "a@b.com"},
            conflict_cols=("id",),
            update_cols=(),
            update_on_conflict=False,
        )
        assert sql_ign == "INSERT IGNORE INTO `users` (`id`, `email`) VALUES (%s, %s)"


# =============================================================================
# 5. WhereColumn operators
# =============================================================================


class TestWhereColumn:
    def test_comparison_operators(self) -> None:
        age = WhereColumn[int]("users.age")
        q = Query(dialect=POSTGRES_DIALECT, from_table="users").apply(
            age.eq(20),
            age.neq(21),
            age.gt(18),
            age.gte(19),
            age.lt(65),
            age.lte(64),
        )
        sql, params = q.build_select()
        assert sql == (
            'SELECT * FROM "users" WHERE '
            '"users"."age" = %s AND '
            '"users"."age" != %s AND '
            '"users"."age" > %s AND '
            '"users"."age" >= %s AND '
            '"users"."age" < %s AND '
            '"users"."age" <= %s'
        )
        assert params == (20, 21, 18, 19, 65, 64)

    def test_in_nin_and_empty_sequences(self) -> None:
        status = WhereColumn[str]("orders.status")

        q1 = Query(dialect=POSTGRES_DIALECT, from_table="orders").apply(
            status.in_(["new", "paid"]),
            status.nin(["cancelled"]),
        )
        assert q1.build_select() == (
            'SELECT * FROM "orders" WHERE "orders"."status" IN (%s, %s) '
            'AND "orders"."status" NOT IN (%s)',
            ("new", "paid", "cancelled"),
        )

        q_empty = Query(dialect=POSTGRES_DIALECT, from_table="orders").apply(
            status.in_([]),
            status.nin([]),
        )
        assert q_empty.build_select() == ('SELECT * FROM "orders" WHERE 1 = 0 AND 1 = 1', ())

    def test_like_ilike_and_null_checks(self) -> None:
        email = WhereColumn[str]("users.email")
        deleted_at = WhereColumn[str]("users.deleted_at")
        verified_at = WhereColumn[str]("users.verified_at")

        q_pg = Query(dialect=POSTGRES_DIALECT, from_table="users").apply(
            email.like("%@example.com"),
            email.ilike("alice%"),
            deleted_at.is_null(),
            verified_at.is_not_null(),
        )
        assert q_pg.build_select() == (
            'SELECT * FROM "users" WHERE '
            '"users"."email" LIKE %s AND '
            '"users"."email" ILIKE %s AND '
            '"users"."deleted_at" IS NULL AND '
            '"users"."verified_at" IS NOT NULL',
            ("%@example.com", "alice%"),
        )

        q_sq = Query(dialect=SQLITE_DIALECT, from_table="users").apply(
            email.ilike("alice%"),
        )
        assert q_sq.build_select() == (
            'SELECT * FROM "users" WHERE LOWER("users"."email") LIKE LOWER(?)',
            ("alice%",),
        )


# =============================================================================
# 6. boil.Columns resolution for insert & update
# =============================================================================


class TestBoilColumns:
    ALL_COLS = ("id", "email", "name", "role", "created_at")
    PK_COLS = ("id",)
    IDENTITY_COLS = ("id",)
    DEFAULT_COLS = ("role", "created_at")

    def test_resolve_insert_columns_all_modes(self) -> None:
        row_values = {
            "id": None,
            "email": "a@b.com",
            "name": "Alice",
            "role": "member",
            "created_at": None,
        }

        # infer: skips identity ("id") and None-valued default ("created_at"), keeps non-None default ("role")
        assert boil.resolve_insert_columns(
            self.ALL_COLS, self.IDENTITY_COLS, self.DEFAULT_COLS, row_values, boil.infer()
        ) == ["email", "name", "role"]

        # whitelist: exact columns specified, even identity or None-valued default
        assert boil.resolve_insert_columns(
            self.ALL_COLS,
            self.IDENTITY_COLS,
            self.DEFAULT_COLS,
            row_values,
            boil.whitelist("id", "email", "created_at"),
        ) == ["id", "email", "created_at"]

        # blacklist: all non-identity cols minus excluded
        assert boil.resolve_insert_columns(
            self.ALL_COLS,
            self.IDENTITY_COLS,
            self.DEFAULT_COLS,
            row_values,
            boil.blacklist("name", "created_at"),
        ) == ["email", "role"]

        # greylist: inferred union forced cols (preserves table order, appends extras)
        assert boil.resolve_insert_columns(
            self.ALL_COLS,
            self.IDENTITY_COLS,
            self.DEFAULT_COLS,
            row_values,
            boil.greylist("created_at", "extra_col"),
        ) == ["email", "name", "role", "created_at", "extra_col"]

        # none: empty list
        assert boil.resolve_insert_columns(
            self.ALL_COLS, self.IDENTITY_COLS, self.DEFAULT_COLS, row_values, boil.none()
        ) == []

    def test_resolve_update_columns_all_modes(self) -> None:
        # infer: skips PK and identity cols
        assert boil.resolve_update_columns(
            self.ALL_COLS, self.PK_COLS, self.IDENTITY_COLS, boil.infer()
        ) == ["email", "name", "role", "created_at"]

        # whitelist: exact cols
        assert boil.resolve_update_columns(
            self.ALL_COLS, self.PK_COLS, self.IDENTITY_COLS, boil.whitelist("name", "role")
        ) == ["name", "role"]

        # blacklist: skips PK, identity, and blacklisted cols
        assert boil.resolve_update_columns(
            self.ALL_COLS, self.PK_COLS, self.IDENTITY_COLS, boil.blacklist("created_at")
        ) == ["email", "name", "role"]

        # greylist: inferred union forced cols (e.g. force-including PK or extra col)
        assert boil.resolve_update_columns(
            self.ALL_COLS, self.PK_COLS, self.IDENTITY_COLS, boil.greylist("id", "extra_col")
        ) == ["id", "email", "name", "role", "created_at", "extra_col"]

        # none: empty list
        assert boil.resolve_update_columns(
            self.ALL_COLS, self.PK_COLS, self.IDENTITY_COLS, boil.none()
        ) == []


# =============================================================================
# 7. boil.HookRegistry (sync, async, skip_hooks)
# =============================================================================


class _DummyUser:
    def __init__(self, name: str) -> None:
        self.name = name


class _DummyOrder:
    pass


class TestHookRegistry:
    def test_sync_hooks_run_in_order_and_isolated_by_model(self) -> None:
        reg = boil.HookRegistry()
        events: list[str] = []

        def h1(conn: Any, obj: _DummyUser) -> None:
            events.append(f"h1:{conn}:{obj.name}")

        def h2(conn: Any, obj: _DummyUser) -> None:
            events.append(f"h2:{conn}:{obj.name}")

        def other_model(conn: Any, obj: Any) -> None:
            events.append("order")

        reg.add(_DummyUser, boil.HookPoint.BEFORE_INSERT, h1)
        reg.add(_DummyUser, boil.HookPoint.BEFORE_INSERT, h2)
        reg.add(_DummyOrder, boil.HookPoint.BEFORE_INSERT, other_model)

        reg.run(_DummyUser, boil.HookPoint.BEFORE_INSERT, "conn1", _DummyUser("Alice"))
        assert events == ["h1:conn1:Alice", "h2:conn1:Alice"]

        reg.clear(_DummyUser)
        events.clear()
        reg.run(_DummyUser, boil.HookPoint.BEFORE_INSERT, "conn1", _DummyUser("Alice"))
        assert events == []
        reg.run(_DummyOrder, boil.HookPoint.BEFORE_INSERT, "conn1", _DummyOrder())
        assert events == ["order"]

    def test_async_hooks_support_mixed_sync_and_async(self) -> None:
        reg = boil.HookRegistry()
        events: list[str] = []

        def sync_hook(conn: Any, obj: _DummyUser) -> None:
            events.append(f"sync:{obj.name}")

        async def async_hook(conn: Any, obj: _DummyUser) -> None:
            await asyncio.sleep(0)
            events.append(f"async:{conn}:{obj.name}")

        reg.add(_DummyUser, boil.HookPoint.AFTER_UPDATE, sync_hook)
        reg.add(_DummyUser, boil.HookPoint.AFTER_UPDATE, async_hook)

        asyncio.run(reg.arun(_DummyUser, boil.HookPoint.AFTER_UPDATE, "aconn", _DummyUser("Bob")))
        assert events == ["sync:Bob", "async:aconn:Bob"]

    def test_skip_hooks_suppresses_sync_and_async_and_resets(self) -> None:
        reg = boil.HookRegistry()
        called: list[str] = []

        reg.add(_DummyUser, boil.HookPoint.BEFORE_DELETE, lambda c, o: called.append("sync"))

        async def async_del(c: Any, o: Any) -> None:
            called.append("async")

        reg.add(_DummyUser, boil.HookPoint.AFTER_DELETE, async_del)

        assert not boil.hooks_skipped()
        with boil.skip_hooks():
            assert boil.hooks_skipped()
            reg.run(_DummyUser, boil.HookPoint.BEFORE_DELETE, None, _DummyUser("X"))
            asyncio.run(reg.arun(_DummyUser, boil.HookPoint.AFTER_DELETE, None, _DummyUser("X")))
        assert not boil.hooks_skipped()
        assert called == []

        reg.run(_DummyUser, boil.HookPoint.BEFORE_DELETE, None, _DummyUser("X"))
        assert called == ["sync"]


# =============================================================================
# 8. boil.transaction(conn) on in-memory SQLite DB
# =============================================================================


class TestTransactionSQLite:
    @pytest.fixture()
    def sqlite_conn(self) -> Iterator[sqlite3.Connection]:
        # isolation_level=None puts sqlite3 in autocommit mode so explicit BEGIN/SAVEPOINT work cleanly.
        conn = sqlite3.connect(":memory:", isolation_level=None)
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)")
        yield conn
        conn.close()

    def test_transaction_commit(self, sqlite_conn: sqlite3.Connection) -> None:
        with boil.transaction(sqlite_conn) as tx:
            boil.exec_execute(tx, "INSERT INTO items (name) VALUES (?)", ("alpha",))
            boil.exec_execute(tx, "INSERT INTO items (name) VALUES (?)", ("beta",))

        rows = boil.exec_fetchall(sqlite_conn, "SELECT name FROM items ORDER BY id")
        assert rows == [{"name": "alpha"}, {"name": "beta"}]

    def test_transaction_rollback_on_exception(self, sqlite_conn: sqlite3.Connection) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            with boil.transaction(sqlite_conn) as tx:
                boil.exec_execute(tx, "INSERT INTO items (name) VALUES (?)", ("rolled_back",))
                raise RuntimeError("boom")

        row = boil.exec_fetchone(sqlite_conn, "SELECT COUNT(*) AS cnt FROM items")
        assert row == {"cnt": 0}

    def test_nested_savepoint_rollback_leaves_outer_tx_intact(
        self, sqlite_conn: sqlite3.Connection
    ) -> None:
        with boil.transaction(sqlite_conn) as outer:
            boil.exec_execute(outer, "INSERT INTO items (name) VALUES (?)", ("outer_before",))

            with pytest.raises(ValueError, match="inner_fail"):
                with boil.transaction(outer, savepoint_name="sp_inner") as inner:
                    boil.exec_execute(inner, "INSERT INTO items (name) VALUES (?)", ("inner_bad",))
                    raise ValueError("inner_fail")

            # A successful nested savepoint should also commit cleanly with outer tx
            with boil.transaction(outer) as inner_ok:
                boil.exec_execute(inner_ok, "INSERT INTO items (name) VALUES (?)", ("inner_good",))

            boil.exec_execute(outer, "INSERT INTO items (name) VALUES (?)", ("outer_after",))

        rows = boil.exec_fetchall(sqlite_conn, "SELECT name FROM items ORDER BY id")
        assert rows == [
            {"name": "outer_before"},
            {"name": "inner_good"},
            {"name": "outer_after"},
        ]


# =============================================================================
# 9. config.load_config (TOML, DATABASE_URL fallback, CLI override precedence)
# =============================================================================


class TestConfigLoading:
    def test_load_config_from_toml_full_options(self, tmp_path: pathlib.Path) -> None:
        cfg_file = tmp_path / "pysqlboiler.toml"
        cfg_file.write_text(
            """
output = "generated/models"
schema = "app"
no_hooks = true
no_auto_timestamps = true
add_soft_deletes = false
soft_delete_col = "removed_at"
timestamp_format = "epoch_ms"
wipe = true

[psql]
dbname = "hunters"
host = "db.internal"
port = 5433
user = "admin"
pass = "s3cr@t"
sslmode = "require"
whitelist = ["users", "orders"]
blacklist = ["_yoyo_log"]

[aliases.tables.users]
struct_name = "Account"

[[types]]
match_db_type = "vector"
py_type = "list[float]"
imports = ["from typing import Any"]

[[relationships]]
table = "orders"
column = "user_id"
foreign_table = "users"
foreign_column = "id"
unique = false
name = "buyer"
""".strip(),
            encoding="utf-8",
        )

        cfg = load_config(cfg_file, env={})
        assert cfg.driver == "psql"
        assert cfg.dsn == "postgresql://admin:s3cr%40t@db.internal:5433/hunters?sslmode=require"
        assert cfg.output == pathlib.Path("generated/models")
        assert cfg.schema == "app"
        assert cfg.whitelist == ("users", "orders")
        assert cfg.blacklist == ("_yoyo_log",)
        assert cfg.no_hooks is True
        assert cfg.no_auto_timestamps is True
        assert cfg.add_soft_deletes is False
        assert cfg.soft_delete_col == "removed_at"
        assert cfg.timestamp_format == "epoch_ms"
        assert cfg.wipe is True
        assert cfg.table_alias("users") == {"struct_name": "Account"}
        assert cfg.should_include_table("users") is True
        assert cfg.should_include_table("other") is False
        assert cfg.type_replacements == (
            TypeReplace(
                match_db_type="vector",
                py_type="list[float]",
                imports=("from typing import Any",),
            ),
        )
        assert cfg.virtual_relationships == (
            VirtualRelationship(
                table="orders",
                column="user_id",
                foreign_table="users",
                foreign_column="id",
                unique=False,
                name="buyer",
            ),
        )

    def test_database_url_env_fallback(self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)  # Ensure no ambient pysqlboiler.toml is loaded
        cfg = load_config(env={"DATABASE_URL": "postgresql://u:p@localhost:5432/mydb"})
        assert cfg.dsn == "postgresql://u:p@localhost:5432/mydb"
        assert cfg.driver == "psql"
        assert cfg.blacklist == DEFAULT_BLACKLIST
        assert cfg.should_include_table("users") is True
        assert cfg.should_include_table("_yoyo_log") is False

        cfg_alt = load_config(env={"PYSQLBOILER_DSN": "sqlite:///app.db"}, driver="sqlite")
        assert cfg_alt.dsn == "sqlite:///app.db"
        assert cfg_alt.driver == "sqlite"

    def test_cli_override_precedence(self, tmp_path: pathlib.Path) -> None:
        cfg_file = tmp_path / "pysqlboiler.toml"
        cfg_file.write_text(
            """
dsn = "postgresql://top@localhost/topdb"
output = "from_toml"
schema = "toml_schema"
timestamp_format = "epoch_s"

[psql]
dsn = "postgresql://section@localhost/secdb"
schema = "section_schema"
""".strip(),
            encoding="utf-8",
        )

        # Without CLI overrides: [psql] section beats top-level TOML and env
        cfg_toml = load_config(
            cfg_file,
            env={"DATABASE_URL": "postgresql://env@localhost/envdb"},
        )
        assert cfg_toml.dsn == "postgresql://section@localhost/secdb"
        assert cfg_toml.schema == "section_schema"
        assert cfg_toml.output == pathlib.Path("from_toml")
        assert cfg_toml.timestamp_format == "epoch_s"

        # With CLI overrides: explicit kwargs beat [psql] section, top-level TOML, and env
        cfg_cli = load_config(
            cfg_file,
            driver="sqlite",
            dsn="sqlite:///override.db",
            output=tmp_path / "cli_out",
            schema="cli_schema",
            whitelist=["only_me"],
            blacklist=["skip_me"],
            no_hooks=True,
            timestamp_format="datetime",
            env={"DATABASE_URL": "postgresql://env@localhost/envdb"},
        )
        assert cfg_cli.driver == "sqlite"
        assert cfg_cli.dsn == "sqlite:///override.db"
        assert cfg_cli.output == tmp_path / "cli_out"
        assert cfg_cli.schema == "cli_schema"
        assert cfg_cli.whitelist == ("only_me",)
        assert cfg_cli.blacklist == ("skip_me",)
        assert cfg_cli.no_hooks is True
        assert cfg_cli.timestamp_format == "datetime"

    def test_load_config_errors(self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.chdir(tmp_path)

        with pytest.raises(ValueError, match="Database DSN is required"):
            load_config(env={})

        with pytest.raises(FileNotFoundError):
            load_config(tmp_path / "missing.toml", env={"DATABASE_URL": "sqlite:///x.db"})

        with pytest.raises(ValueError, match="Invalid timestamp_format"):
            load_config(
                dsn="sqlite:///x.db",
                timestamp_format="invalid_fmt",  # type: ignore[arg-type]
                env={},
            )

    def test_sqlite_driver_auto_detection(self, tmp_path: pathlib.Path) -> None:
        cfg_file = tmp_path / "pysqlboiler.toml"
        cfg_file.write_text('[sqlite]\nfile = "local.db"\n', encoding="utf-8")
        cfg = load_config(cfg_file, env={})
        assert isinstance(cfg, BoilerConfig)
        assert cfg.driver == "sqlite"
        assert cfg.dsn == "local.db"


# =============================================================================
# 10. PostgreSQL >= 16 version gate
# =============================================================================


class TestPostgresVersionGate:
    def test_rejects_postgres_below_16(self) -> None:
        from pysqlboiler.drivers.psql import check_postgres_version

        class _FakeCur:
            def __init__(self, vnum: str) -> None:
                self._vnum = vnum

            def execute(self, sql: str) -> None:
                assert "server_version_num" in sql

            def fetchone(self) -> dict[str, str]:
                return {"server_version_num": self._vnum}

        with pytest.raises(RuntimeError, match="PostgreSQL >= 16"):
            check_postgres_version(_FakeCur("150008"))

        assert check_postgres_version(_FakeCur("160000")) == 160000
        assert check_postgres_version(_FakeCur("170002")) == 170002
