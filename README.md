# pysqlboiler

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![PostgreSQL 16+](https://img.shields.io/badge/PostgreSQL-%3E%3D16-336791?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![AI-Only PRs](https://img.shields.io/badge/PRs-AI--generated%20only-blueviolet.svg)](CONTRIBUTING.md)
[![Typed](https://img.shields.io/badge/typing-typed%20%7C%20basedpyright-00A8E8)](pyrightconfig.json)

**Database-First Python ORM inspired by Go's [`aarondl/sqlboiler`](https://github.com/aarondl/sqlboiler).**

> **Database Support:** **PostgreSQL `>= 16` only** (enforced at introspection time via `server_version_num >= 160000`), plus built-in SQLite for zero-infra local testing. See [`TODO.md`](./TODO.md) for the MySQL / MariaDB / CockroachDB / MSSQL grand plan and [`CONTRIBUTING.md`](./CONTRIBUTING.md) (**TL;DR: no human writes this — only AI-generated PRs are accepted**).

`pysqlboiler` introspects your live PostgreSQL (`>= 16`) or SQLite database schema and generates clean, strictly-typed Python `@dataclass` models, type-safe `WhereColumn[T]` query builders, relationship loaders, and sync/async `psycopg3` CRUD helpers — tailored directly to your actual tables.

---

## Why Database-First?

Most Python ORMs force you to mirror your SQL schema by hand in Python classes and rely on runtime reflection, metaclass magic, and stringly-typed queries. `pysqlboiler` flips that model:

- **Your SQL migrations are the single source of truth** — Zero schema drift between Postgres/SQLite and your application code (enforceable in CI with `--check`).
- **Zero runtime reflection** — Models are plain `@dataclass` subclasses of `BaseModel` with explicit column lists, primary keys, and generated `Where` helpers.
- **100% static type safety** — Built for `basedpyright` and `mypy`. Mistype a column name or pass an `int` where a `str` column is expected, and your type checker catches it before tests even run.
- **Sync & Async out of the box** — First-class `psycopg3` (`Connection` and `AsyncConnection`) plus `sqlite3` support with zero heavyweight runtime dependencies.
- **Works with loose-table schemas** — No SQL `FOREIGN KEY` constraints? Declare virtual relationships in `pysqlboiler.toml` and get full typed eager loading anyway.

---

## Quickstart

### 1. Install

```bash
pip install pysqlboiler
# or with uv
uv add pysqlboiler
```

### 2. Generate models from your database

```bash
# PostgreSQL (uses --dsn, pysqlboiler.toml, or DATABASE_URL)
pysqlboiler psql \
  --dsn "postgresql://postgres:secret@localhost:5432/mydb?sslmode=disable" \
  --out app/db_gen

# SQLite
pysqlboiler sqlite \
  --dsn "sqlite:///var/app.db" \
  --out app/db_gen
```

Or drop a [`pysqlboiler.toml`](pysqlboiler.toml.example) in your project root and simply run:

```bash
pysqlboiler psql
```

---

## Usage Examples

### Querying with Generated Functions & Type-Safe `Where` Helpers

Every table generates a plural query entrypoint (`users(...)`), a `Model` dataclass (`User`), column constants (`UserColumns`), and `WhereColumn[T]` helpers (`UserWhere`):

```python
import psycopg
from pysqlboiler import qm
from app.db_gen import User, UserWhere, users

with psycopg.connect("postgresql://postgres:secret@localhost:5432/mydb") as conn:
    # Type-safe predicates + composable SQLBoiler query mods
    active_adults = users(
        UserWhere.age.gt(20),
        UserWhere.email.ilike("%@example.com"),
        qm.order_by("created_at DESC"),
        qm.limit(10),
        qm.offset(0),
    ).all(conn)

    # Single row, count, and existence checks
    newest = users(qm.order_by("created_at DESC")).one(conn)
    total = users(UserWhere.age.gte(18)).count(conn)
    has_admin = users(UserWhere.role.eq("admin")).exists(conn)
```

Available `WhereColumn[T]` methods: `eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in_`, `nin`, `like`, `ilike`, `is_null`, `is_not_null`.

Composable `qm` modifiers: `select`, `distinct`, `from_`, `where`, `and_`, `or_`, `expr`, `or2`, `where_in`, `and_in`, `or_in`, `where_not_in`, `inner_join`, `left_outer_join`, `right_outer_join`, `full_outer_join`, `group_by`, `having`, `order_by`, `limit`, `offset`, `for_`, `with_`, `load`, `with_deleted`, `sql`.

---

### Finding by Primary Key or Unique Index

```python
# Primary key lookup (supports composite PKs as positional args)
user = User.find(conn, 1)

# Generated unique-index finders
user = User.find_by_email(conn, "a@b.com")
```

---

### Instance CRUD, Column Modes & `reload()`

Control exactly which columns are sent to `INSERT` / `UPDATE` with `boil.infer()`, `boil.whitelist(...)`, `boil.blacklist(...)`, `boil.greylist(...)`, or `boil.none()`:

```python
from pysqlboiler import M, boil
from app.db_gen import User, UserColumns, UserWhere, users

# Insert (boil.infer() is the default: skips identity columns and unset defaults,
# and hydrates RETURNING columns back onto the instance)
u = User(email="a@b.com", name="Ada", age=28)
u.insert(conn, boil.infer())
print(u.id, u.created_at)

# Partial update using boil.whitelist(...)
u.name = "Ada Lovelace"
rows_affected = u.update(conn, boil.whitelist(UserColumns.NAME))

# Re-fetch fresh state from the database by PK
u.reload(conn)

# Bulk update / bulk delete via ModelQuery
users(UserWhere.age.lt(18)).update_all(conn, M({"tier": "junior"}))
users(UserWhere.email.like("%@spam.test")).delete_all(conn)

# Instance delete
u.delete(conn)
```

---

### Built-in Transactions & Nested `SAVEPOINT`s

`boil.transaction(conn)` and `boil.atransaction(conn)` automatically `COMMIT` on exit, `ROLLBACK` on exception, and transparently create/release `SAVEPOINT`s when nested (delegating to native `psycopg3` `conn.transaction()` when available and falling back to explicit SQL `BEGIN`/`SAVEPOINT` for `sqlite3` or custom DB-API connections):

```python
from pysqlboiler import boil
from app.db_gen import Order, User

with boil.transaction(conn):
    u = User(email="buyer@example.com", name="Grace").insert(conn)

    # Nested block uses a SAVEPOINT — rolling back only this inner block
    # preserves the outer transaction.
    try:
        with boil.transaction(conn):
            Order(user_id=u.id, total_cents=5000).insert(conn)
            raise RuntimeError("payment gateway timeout")
    except RuntimeError:
        pass  # inner SAVEPOINT rolled back; user `u` still commits
```

Async transactions work identically:

```python
async with boil.atransaction(aconn):
    u = await User(email="async@example.com", name="Linus").ainsert(aconn)
    async with boil.atransaction(aconn):
        await Order(user_id=u.id, total_cents=9900).ainsert(aconn)
```

---

### Async `psycopg3`

Every query finisher and CRUD method has an async `a*` twin (`aall`, `aone`, `acount`, `aexists`, `aupdate_all`, `adelete_all`, `abind`, `afind`, `ainsert`, `aupdate`, `aupsert`, `adelete`, `areload`):

```python
import psycopg
from pysqlboiler import qm
from app.db_gen import User, UserWhere, users

async def fetch_and_create() -> None:
    async with await psycopg.AsyncConnection.connect(DSN) as aconn:
        u = User(email="async@b.com", name="Alan", age=32)
        await u.ainsert(aconn)

        recent = await users(
            UserWhere.age.gt(20),
            qm.order_by("created_at DESC"),
            qm.limit(10),
        ).aall(aconn)

        found = await User.afind(aconn, u.id)
```

---

### Recursive Eager Loading & Virtual Relationships

Avoid N+1 queries with dot-path eager loading via `qm.load(...)`. Nested paths batch-fetch each level in a single `IN (...)` query and attach results onto each model's `.r` relation container:

```python
from pysqlboiler import qm
from app.db_gen import UserWhere, users

# Loads users -> orders -> items in 3 batched queries (supports optional child QueryMods)
loaded = users(
    UserWhere.age.gt(20),
    qm.load("orders.items"),
).all(conn)

for user in loaded:
    for order in user.r.orders:
        print(user.email, order.id, len(order.r.items))
```

#### Virtual Relationships (Loose-Table Schemas Without SQL Foreign Keys)

If your database intentionally avoids SQL `FOREIGN KEY` constraints, define virtual relationships in `pysqlboiler.toml` and `pysqlboiler` generates the exact same typed `.r` containers and `qm.load(...)` support:

```toml
[[relationships]]
table = "orders"
column = "user_id"
foreign_table = "users"
foreign_column = "id"
unique = false
name = "user"

[[relationships]]
table = "order_items"
column = "order_id"
foreign_table = "orders"
foreign_column = "id"
unique = false
name = "order"
```

---

### Upsert (`ON CONFLICT`), Soft Deletes, Auto Timestamps & Lifecycle Hooks

#### Upsert (`ON CONFLICT`)

```python
from pysqlboiler import boil
from app.db_gen import User, UserColumns

u = User(email="a@b.com", name="Ada Updated", age=29)
u.upsert(
    conn,
    update_on_conflict=True,
    conflict_columns=[UserColumns.EMAIL],
    update_columns=boil.whitelist(UserColumns.NAME, UserColumns.AGE),
)
```

#### Soft Deletes

When `add_soft_deletes = true` (default) and a table has a `deleted_at` column (configurable via `soft_delete_col`), queries automatically filter `deleted_at IS NULL` and `.delete(conn)` sets `deleted_at` instead of issuing `DELETE FROM`:

```python
# Soft-deletes the row (sets deleted_at)
u.delete(conn)

# Permanently removes the row
u.delete(conn, hard_delete=True)

# Include soft-deleted rows in a query
all_users = users(qm.with_deleted()).all(conn)
```

#### Auto Timestamps (`datetime`, `epoch_ms`, or `epoch_s`)

Configure `timestamp_format` in `pysqlboiler.toml` (`"datetime"`, `"epoch_ms"`, or `"epoch_s"`). `created_at` and `updated_at` are populated automatically on insert/update, and can be temporarily bypassed with `boil.skip_timestamps()`:

```python
from pysqlboiler import boil

with boil.skip_timestamps():
    u.update(conn)
```

#### Lifecycle Hooks (All 9 SQLBoiler Hook Points)

Register sync or `async` hooks on any model class for all 9 lifecycle points:

| Hook Point | Fires When |
| --- | --- |
| `HookPoint.BEFORE_INSERT` | Before `insert()` / `ainsert()` |
| `HookPoint.AFTER_INSERT` | After `insert()` / `ainsert()` |
| `HookPoint.BEFORE_UPDATE` | Before `update()` / `aupdate()` |
| `HookPoint.AFTER_UPDATE` | After `update()` / `aupdate()` |
| `HookPoint.BEFORE_DELETE` | Before `delete()` / `adelete()` |
| `HookPoint.AFTER_DELETE` | After `delete()` / `adelete()` |
| `HookPoint.BEFORE_UPSERT` | Before `upsert()` / `aupsert()` |
| `HookPoint.AFTER_UPSERT` | After `upsert()` / `aupsert()` |
| `HookPoint.BEFORE_SELECT` | Before `all()` / `one()` / `bind()` (and async twins) |

```python
from pysqlboiler import boil
from app.db_gen import User

def normalize_email(conn: boil.Executor, user: User) -> None:
    user.email = user.email.strip().lower()

User.add_hook(boil.HookPoint.BEFORE_INSERT, normalize_email)
User.add_hook(boil.HookPoint.BEFORE_UPDATE, normalize_email)

# Bypass hooks temporarily (e.g. during data backfills or migrations)
with boil.skip_hooks():
    u.insert(conn)
```

---

### CI Drift Check & Custom Jinja2 Templates

#### CI Drift Check (`--check`)

Run `pysqlboiler` in CI to verify that committed generated models match the migrated database schema — exits non-zero if any generated file is stale or missing:

```bash
pysqlboiler psql --dsn "$DATABASE_URL" --out app/db_gen --check
```

#### Custom Jinja2 Templates (`--templates`)

Override any built-in codegen template by filename (or set `templates_dir` in `pysqlboiler.toml`):

```bash
pysqlboiler psql \
  --dsn "$DATABASE_URL" \
  --out app/db_gen \
  --templates scripts/boiler_templates
```

---

## Configuration Reference

See [`pysqlboiler.toml.example`](pysqlboiler.toml.example) for a complete annotated configuration covering PostgreSQL & SQLite connection settings, table `whitelist`/`blacklist`, virtual `[[relationships]]`, custom `[[types]]` replacements, and `[aliases]` for tables, columns, and relationships.

---

## SQL Debug Logging

Enable per-context SQL logging to `stderr` at any time:

```python
from pysqlboiler import boil

boil.set_debug(True)
```

---

## License

MIT — see [LICENSE](LICENSE).
