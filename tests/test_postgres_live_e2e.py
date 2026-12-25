"""Live PostgreSQL 16/17 + pgvector E2E integration test suite.

Auto-skips locally when PYSQLBOILER_TEST_PG_DSN is not set; runs automatically in
GitHub Actions CI against both pgvector/pgvector:pg16 and pgvector/pgvector:pg17.
"""

from __future__ import annotations

import importlib
import os
import pathlib
import subprocess
import sys
from typing import Any, cast

import psycopg
import pytest
from psycopg.rows import dict_row

from pysqlboiler import boil, qm
from pysqlboiler.cli import main as cli_main

PG_DSN = os.getenv("PYSQLBOILER_TEST_PG_DSN", "").strip()

pytestmark = pytest.mark.skipif(
    not PG_DSN,
    reason="PYSQLBOILER_TEST_PG_DSN not set (runs in CI against live PG 16 & PG 17)",
)


def _setup_live_pg_schema(conn: psycopg.Connection[Any]) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    conn.execute("CREATE EXTENSION IF NOT EXISTS ltree;")
    conn.execute("CREATE EXTENSION IF NOT EXISTS hstore;")
    conn.execute("CREATE EXTENSION IF NOT EXISTS citext;")

    conn.execute("DROP TABLE IF EXISTS order_items, orders, users CASCADE;")
    conn.execute("DROP TYPE IF EXISTS user_role CASCADE;")
    conn.execute("CREATE TYPE user_role AS ENUM ('admin', 'member', 'guest');")

    conn.execute(
        """
        CREATE TABLE users (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            email CITEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            role user_role NOT NULL,
            embedding vector(3) NULL,
            meta JSONB NOT NULL,
            tags TEXT[] NOT NULL,
            org_path ltree NULL,
            attrs hstore NULL,
            search_vec tsvector NULL,
            active_range int4range NULL,
            created_at BIGINT NULL,
            updated_at BIGINT NULL,
            deleted_at BIGINT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE orders (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            total_cents INTEGER NOT NULL,
            created_at BIGINT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE order_items (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL
        );
        """
    )
    conn.commit()


def test_live_postgres_16_17_full_e2e(tmp_path: pathlib.Path) -> None:
    with psycopg.connect(PG_DSN, row_factory=cast(Any, dict_row)) as conn:
        _setup_live_pg_schema(conn)

    gen_dir = tmp_path / "pg_live_gen"
    rc = cli_main(
        [
            "psql",
            "--dsn",
            PG_DSN,
            "--out",
            str(gen_dir),
            "--timestamp-format",
            "epoch_ms",
            "--wipe",
        ]
    )
    assert rc == 0

    # Verify --check passes cleanly
    assert (
        cli_main(
            [
                "psql",
                "--dsn",
                PG_DSN,
                "--out",
                str(gen_dir),
                "--timestamp-format",
                "epoch_ms",
                "--check",
            ]
        )
        == 0
    )

    # Verify basedpyright passes with 0 errors on generated PG models
    proc = subprocess.run(
        [sys.executable, "-m", "basedpyright", str(gen_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"basedpyright failed:\n{proc.stdout}\n{proc.stderr}"

    sys.path.insert(0, str(tmp_path))
    try:
        mod = importlib.import_module("pg_live_gen")
        User = mod.User
        UserWhere = mod.UserWhere
        UserRole = mod.UserRole
        users = mod.users
        Order = mod.Order
        OrderItem = mod.OrderItem

        with psycopg.connect(PG_DSN, row_factory=cast(Any, dict_row)) as conn:
            # 1. Insert + auto-timestamps + enum + vector + jsonb + array + ltree
            u1 = User(
                email="alice@example.com",
                name="Alice Wonder",
                role=UserRole.ADMIN,
                embedding=[1.0, 0.0, 0.0],
                meta={"tier": "holo", "score": 99},
                tags=["cat", "vip"],
                org_path="root.eng.ai",
            ).insert(conn)
            assert u1.id is not None and u1.created_at is not None

            # 2. Bulk insert
            inserted = User.bulk_insert(
                conn,
                [
                    User(
                        email="bob@example.com",
                        name="Bob Builder",
                        role=UserRole.MEMBER,
                        embedding=[0.9, 0.1, 0.0],
                        meta={"tier": "gold", "score": 50},
                        tags=["dog"],
                        org_path="root.eng.infra",
                    ),
                    User(
                        email="carol@example.com",
                        name="Carol Singer",
                        role=UserRole.GUEST,
                        embedding=[0.0, 0.0, 1.0],
                        meta={"tier": "bronze", "score": 10},
                        tags=["bird"],
                        org_path="root.sales",
                    ),
                ],
            )
            assert len(inserted) == 2

            # 3. pgvector cosine similarity + ordering
            near = users(
                UserWhere.embedding.cosine_similarity_gte([1.0, 0.0, 0.0], 0.8),
                UserWhere.embedding.order_by_cosine([1.0, 0.0, 0.0]),
            ).all(conn)
            assert [u.email for u in near] == ["alice@example.com", "bob@example.com"]

            # 4. JSONB + Array + ltree + pg_trgm queries
            holos = users(UserWhere.meta.text_eq("tier", "holo")).all(conn)
            assert len(holos) == 1 and holos[0].email == "alice@example.com"

            engs = users(UserWhere.org_path.descendant_of("root.eng")).all(conn)
            assert len(engs) == 2

            cat_users = users(UserWhere.tags.any_eq("cat")).all(conn)
            assert len(cat_users) == 1

            fuzzy = users(UserWhere.name.trgm_similarity_gte("Alic Wondr", 0.3)).all(conn)
            assert len(fuzzy) == 1 and fuzzy[0].email == "alice@example.com"

            # 5. Native PG 16/17 MERGE + SKIP LOCKED + set_local + notify
            with boil.transaction(conn):
                boil.set_local(conn, "hnsw.ef_search", 64)
                boil.notify(conn, "pysb_test", "hello")
                locked = users(UserWhere.email.eq("alice@example.com"), qm.for_update_skip_locked()).one(conn)
                assert locked is not None
                User.merge(
                    conn,
                    User(
                        email="alice@example.com",
                        name="Alice Merged",
                        role=UserRole.ADMIN,
                        meta={"tier": "holo", "score": 100},
                        tags=["cat", "vip"],
                    ),
                    match_columns=("email",),
                    update_columns=boil.whitelist("name"),
                )
            u1.reload(conn)
            assert u1.name == "Alice Merged"

            # 6. Recursive eager loading (users -> orders -> order_items)
            o = Order(user_id=u1.id, total_cents=4200).insert(conn)
            OrderItem(order_id=o.id, sku="CAT-01", qty=2).insert(conn)
            conn.commit()

            loaded = users(
                UserWhere.id.eq(u1.id),
                qm.load("orders.order_items"),
            ).all(conn)
            assert len(loaded) == 1
            assert len(loaded[0].r.orders) == 1
            assert loaded[0].r.orders[0].r.order_items[0].sku == "CAT-01"

            # 7. Soft delete + with_deleted
            u1.delete(conn)
            conn.commit()
            assert users(UserWhere.id.eq(u1.id)).one(conn) is None
            assert users(UserWhere.id.eq(u1.id), qm.with_deleted()).one(conn) is not None
    finally:
        sys.path.remove(str(tmp_path))
