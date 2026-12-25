"""End-to-end integration tests for pysqlboiler SQLite codegen and runtime."""

from __future__ import annotations

import importlib
import pathlib
import shutil
import sqlite3
import subprocess
import sys
import time
import types
from collections.abc import Iterator
from typing import Any

import pytest

from pysqlboiler import boil, cli, qm
from pysqlboiler.boil import HookPoint

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    age INTEGER NOT NULL,
    created_at INTEGER,
    updated_at INTEGER,
    deleted_at INTEGER
);

CREATE TABLE orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    total_cents INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at INTEGER
);

CREATE TABLE order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    sku TEXT NOT NULL,
    qty INTEGER NOT NULL
);

CREATE TABLE tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE user_tags (
    user_id INTEGER NOT NULL REFERENCES users(id),
    tag_id INTEGER NOT NULL REFERENCES tags(id),
    PRIMARY KEY (user_id, tag_id)
);
"""


def _create_shop_db(db_path: pathlib.Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()


def _load_generated_pkg(gen_dir: pathlib.Path) -> types.ModuleType:
    parent_str = str(gen_dir.parent)
    pkg_name = gen_dir.name
    if parent_str not in sys.path:
        sys.path.insert(0, parent_str)
    for mod_name in list(sys.modules):
        if mod_name == pkg_name or mod_name.startswith(f"{pkg_name}."):
            sys.modules.pop(mod_name, None)
    importlib.invalidate_caches()
    return importlib.import_module(pkg_name)


def _unload_generated_pkg(gen_dir: pathlib.Path) -> None:
    parent_str = str(gen_dir.parent)
    pkg_name = gen_dir.name
    for mod_name in list(sys.modules):
        if mod_name == pkg_name or mod_name.startswith(f"{pkg_name}."):
            sys.modules.pop(mod_name, None)
    if parent_str in sys.path:
        sys.path.remove(parent_str)


@pytest.fixture()
def shop_env(tmp_path: pathlib.Path) -> Iterator[tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection]]:
    db_path = tmp_path / "shop.db"
    gen_dir = tmp_path / "shop_models"
    _create_shop_db(db_path)

    rc = cli.main(
        [
            "sqlite",
            "--dsn",
            str(db_path),
            "--out",
            str(gen_dir),
            "--timestamp-format",
            "epoch_ms",
        ]
    )
    assert rc == 0

    pkg = _load_generated_pkg(gen_dir)
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield db_path, gen_dir, pkg, conn
    finally:
        pkg.User.hooks.clear()
        conn.close()
        _unload_generated_pkg(gen_dir)


def test_cli_generate_and_check_drift(tmp_path: pathlib.Path) -> None:
    db_path = tmp_path / "shop.db"
    gen_dir = tmp_path / "shop_models_check"
    _create_shop_db(db_path)

    rc = cli.main(
        [
            "sqlite",
            "--dsn",
            str(db_path),
            "--out",
            str(gen_dir),
            "--timestamp-format",
            "epoch_ms",
        ]
    )
    assert rc == 0
    assert (gen_dir / "__init__.py").is_file()
    assert (gen_dir / "users.py").is_file()
    assert (gen_dir / "orders.py").is_file()
    assert (gen_dir / "order_items.py").is_file()
    assert (gen_dir / "tags.py").is_file()
    assert (gen_dir / "user_tags.py").is_file()

    # In sync -> exit code 0
    rc_ok = cli.main(
        [
            "sqlite",
            "--dsn",
            str(db_path),
            "--out",
            str(gen_dir),
            "--timestamp-format",
            "epoch_ms",
            "--check",
        ]
    )
    assert rc_ok == 0

    # Tamper with a generated file -> drift detected -> exit code 1
    users_file = gen_dir / "users.py"
    users_file.write_text(users_file.read_text(encoding="utf-8") + "\n# drifted\n", encoding="utf-8")

    rc_drift = cli.main(
        [
            "sqlite",
            "--dsn",
            str(db_path),
            "--out",
            str(gen_dir),
            "--timestamp-format",
            "epoch_ms",
            "--check",
        ]
    )
    assert rc_drift == 1


def test_generated_package_passes_basedpyright(shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection]) -> None:
    _db_path, gen_dir, _pkg, _conn = shop_env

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
    assert "0 errors" in proc.stdout


def test_crud_find_query_update_reload_and_upsert(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    UserWhere = pkg.UserWhere
    users = pkg.users

    before_ms = int(time.time() * 1000) - 5_000
    u = User(email="alice@example.com", name="Alice", age=28).insert(conn)
    after_ms = int(time.time() * 1000) + 5_000

    assert u.id is not None and u.id > 0
    assert u.created_at is not None and before_ms <= u.created_at <= after_ms
    assert u.updated_at is not None and before_ms <= u.updated_at <= after_ms

    # User.find & User.find_by_email
    by_id = User.find(conn, u.id)
    assert by_id is not None
    assert by_id.email == "alice@example.com"
    assert by_id.name == "Alice"

    by_email = User.find_by_email(conn, "alice@example.com")
    assert by_email is not None
    assert by_email.id == u.id

    # Top-level query function
    bob = User(email="bob@example.com", name="Bob", age=22).insert(conn)
    charlie = User(email="charlie@example.com", name="Charlie", age=35).insert(conn)
    assert bob.id is not None and charlie.id is not None

    adults = users(UserWhere.age.gte(25), qm.order_by("id ASC")).all(conn)
    assert [row.email for row in adults] == ["alice@example.com", "charlie@example.com"]

    # Whitelisted update + reload
    u.name = "Alice Updated"
    u.age = 99  # not whitelisted; should not persist
    affected = u.update(conn, boil.whitelist("name"))
    assert affected == 1
    u.reload(conn)
    assert u.name == "Alice Updated"
    assert u.age == 28

    # Upsert on unique conflict column email
    upserted = User(email="alice@example.com", name="Alice Upserted", age=29).upsert(
        conn,
        conflict_columns=("email",),
        update_columns=boil.whitelist("name", "age"),
    )
    assert upserted.id == u.id
    assert upserted.name == "Alice Upserted"
    assert upserted.age == 29

    reloaded = User.find_by_email(conn, "alice@example.com")
    assert reloaded is not None
    assert reloaded.name == "Alice Upserted"
    assert reloaded.age == 29


def test_bulk_update_all_and_delete_all(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    UserWhere = pkg.UserWhere
    users = pkg.users

    User(email="teen1@example.com", name="Teen 1", age=17).insert(conn)
    User(email="teen2@example.com", name="Teen 2", age=19).insert(conn)
    User(email="adult@example.com", name="Adult", age=30).insert(conn)

    updated = users(UserWhere.age.lt(20)).update_all(conn, {"age": 21})
    assert updated == 2

    all_rows = users(qm.order_by("id ASC")).all(conn)
    assert [r.age for r in all_rows] == [21, 21, 30]

    deleted = users(UserWhere.age.eq(21)).delete_all(conn)
    assert deleted == 2

    remaining = users().all(conn)
    assert [r.email for r in remaining] == ["adult@example.com"]
    assert users(qm.with_deleted()).count(conn) == 3

    hard_deleted = users(UserWhere.age.eq(21)).delete_all(conn, hard_delete=True)
    assert hard_deleted == 2
    assert users(qm.with_deleted()).count(conn) == 1


def test_soft_delete_and_hard_delete(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    users = pkg.users

    u = User(email="soft@example.com", name="Soft User", age=31).insert(conn)
    assert u.deleted_at is None

    affected = u.delete(conn)
    assert affected == 1
    assert u.deleted_at is not None and u.deleted_at > 0

    assert users().all(conn) == []
    with_del = users(qm.with_deleted()).all(conn)
    assert len(with_del) == 1
    assert with_del[0].id == u.id
    assert with_del[0].deleted_at == u.deleted_at

    hard_affected = u.delete(conn, hard_delete=True)
    assert hard_affected == 1
    assert users(qm.with_deleted()).all(conn) == []


def test_nested_transaction_savepoint_rollback(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    users = pkg.users

    with boil.transaction(conn):
        outer_user = User(email="outer@example.com", name="Outer", age=40).insert(conn)
        assert outer_user.id is not None

        with pytest.raises(RuntimeError, match="rollback inner"):
            with boil.transaction(conn):
                inner_user = User(email="inner@example.com", name="Inner", age=25).insert(conn)
                assert inner_user.id is not None
                assert User.find_by_email(conn, "inner@example.com") is not None
                raise RuntimeError("rollback inner")

        # Inner savepoint rolled back, outer transaction still intact
        assert User.find_by_email(conn, "inner@example.com") is None
        assert User.find_by_email(conn, "outer@example.com") is not None

    # After outer commit, outer row persists and inner row does not
    persisted = users(qm.order_by("id ASC")).all(conn)
    assert [row.email for row in persisted] == ["outer@example.com"]


def test_lifecycle_hooks_order_and_skip_hooks(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    users = pkg.users

    events: list[str] = []

    def on_before_insert(_conn: Any, obj: Any) -> None:
        events.append(f"before_insert:{obj.email}")

    def on_after_insert(_conn: Any, obj: Any) -> None:
        events.append(f"after_insert:{obj.id}")

    def on_before_update(_conn: Any, obj: Any) -> None:
        events.append(f"before_update:{obj.name}")

    def on_before_select(_conn: Any, _obj: Any) -> None:
        events.append("before_select")

    User.add_hook(HookPoint.BEFORE_INSERT, on_before_insert)
    User.add_hook(HookPoint.AFTER_INSERT, on_after_insert)
    User.add_hook(HookPoint.BEFORE_UPDATE, on_before_update)
    User.add_hook(HookPoint.BEFORE_SELECT, on_before_select)

    u = User(email="hooked@example.com", name="Hooked", age=27).insert(conn)
    u.name = "Hooked v2"
    u.update(conn, boil.whitelist("name"))
    rows = users().all(conn)
    assert len(rows) == 1

    assert events == [
        "before_insert:hooked@example.com",
        f"after_insert:{u.id}",
        "before_update:Hooked v2",
        "before_select",
    ]

    # Suppress hooks with boil.skip_hooks()
    events.clear()
    with boil.skip_hooks():
        u2 = User(email="quiet@example.com", name="Quiet", age=24).insert(conn)
        u2.name = "Quiet v2"
        u2.update(conn, boil.whitelist("name"))
        assert len(users().all(conn)) == 2

    assert events == []


def test_recursive_eager_loading_and_m2m(
    shop_env: tuple[pathlib.Path, pathlib.Path, types.ModuleType, sqlite3.Connection],
) -> None:
    _db_path, _gen_dir, pkg, conn = shop_env
    User = pkg.User
    Order = pkg.Order
    OrderItem = pkg.OrderItem
    Tag = pkg.Tag
    UserTag = pkg.UserTag
    users = pkg.users

    alice = User(email="alice@example.com", name="Alice", age=28).insert(conn)
    bob = User(email="bob@example.com", name="Bob", age=32).insert(conn)
    assert alice.id is not None and bob.id is not None

    o1 = Order(user_id=alice.id, total_cents=4999, status="paid").insert(conn)
    o2 = Order(user_id=alice.id, total_cents=1500, status="pending").insert(conn)
    assert o1.id is not None and o2.id is not None

    OrderItem(order_id=o1.id, sku="SKU-A", qty=2).insert(conn)
    OrderItem(order_id=o1.id, sku="SKU-B", qty=1).insert(conn)
    OrderItem(order_id=o2.id, sku="SKU-C", qty=5).insert(conn)

    vip = Tag(name="vip").insert(conn)
    early = Tag(name="early-adopter").insert(conn)
    assert vip.id is not None and early.id is not None

    UserTag(user_id=alice.id, tag_id=vip.id).insert(conn)
    UserTag(user_id=alice.id, tag_id=early.id).insert(conn)
    UserTag(user_id=bob.id, tag_id=vip.id).insert(conn)

    loaded_users = users(
        qm.load("orders.order_items"),
        qm.load("tags"),
        qm.order_by("id ASC"),
    ).all(conn)

    assert len(loaded_users) == 2
    loaded_alice, loaded_bob = loaded_users

    assert loaded_alice.email == "alice@example.com"
    assert len(loaded_alice.r.orders) == 2
    orders_by_id = {o.id: o for o in loaded_alice.r.orders}
    assert sorted((item.sku, item.qty) for item in orders_by_id[o1.id].r.order_items) == [
        ("SKU-A", 2),
        ("SKU-B", 1),
    ]
    assert [(item.sku, item.qty) for item in orders_by_id[o2.id].r.order_items] == [
        ("SKU-C", 5),
    ]
    assert sorted(t.name for t in loaded_alice.r.tags) == ["early-adopter", "vip"]

    assert loaded_bob.email == "bob@example.com"
    assert loaded_bob.r.orders == []
    assert [t.name for t in loaded_bob.r.tags] == ["vip"]
