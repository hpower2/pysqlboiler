# pysqlboiler

[![CI](https://github.com/hpower2/pysqlboiler/actions/workflows/ci.yml/badge.svg)](https://github.com/hpower2/pysqlboiler/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/pysqlboiler.svg)](https://pypi.org/project/pysqlboiler/)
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
# with optional psycopg_pool connection pooling
pip install "pysqlboiler[pool]"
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

Composable `qm` modifiers: `select`, `distinct`, `from_`, `where`, `and_`, `or_`, `expr`, `or2`, `where_in`, `and_in`, `or_in`, `where_not_in`, `inner_join`, `left_outer_join`, `right_outer_join`, `full_outer_join`, `group_by`, `having`, `order_by`, `limit`, `offset`, `for_`, `for_update_skip_locked`, `for_no_key_update`, `time_bucket`, `with_`, `load`, `with_deleted`, `sql`.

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

## PostgreSQL >= 16 Extensions & Native Power Features

`pysqlboiler` ships zero-dependency, strictly-typed query helpers for modern PostgreSQL `>= 16` types, extensions, bulk ingestion, job-queue locking, RLS, pub/sub, and connection pooling.

### `pgvector` — Vector Similarity Search (`VectorWhereColumn`)

```python
from pysqlboiler import qm
from app.db_gen import DocumentWhere, documents

query_vec = [0.12, -0.45, 0.88]

nearest = documents(
    DocumentWhere.embedding.cosine_within(query_vec, 0.25),
    DocumentWhere.embedding.order_by_cosine(query_vec),
    qm.limit(10),
).all(conn)

# Also available: cosine_similarity_gte, l2_within, inner_product_lt,
# l1_within, order_by_l2, order_by_inner_product
```

### `PostGIS` — Spatial & Geospatial Queries (`GeoWhereColumn`, `GeoPoint`)

```python
from pysqlboiler import qm
from pysqlboiler.queries.ext_where import GeoPoint
from app.db_gen import PlaceWhere, places

nearby = places(
    PlaceWhere.location.dwithin(lng=106.8272, lat=-6.1751, meters=2500),
    PlaceWhere.location.order_by_distance(lng=106.8272, lat=-6.1751),
    qm.limit(20),
).all(conn)

in_box = places(
    PlaceWhere.location.within_bbox(106.75, -6.25, 106.90, -6.10),
).all(conn)

point = GeoPoint(lng=106.8272, lat=-6.1751)  # point.to_wkt() -> "SRID=4326;POINT(...)"
# Also available: intersects_wkt, contains_wkt
```

### `pg_trgm` — Fuzzy Trigram Text Search (`TextWhereColumn`)

```python
from pysqlboiler import qm
from app.db_gen import ProductWhere, products

matches = products(
    ProductWhere.name.trgm_similarity_gte("espresso", 0.3),
    ProductWhere.name.order_by_trgm("espresso"),
    qm.limit(15),
).all(conn)

# Also available: trgm_similar, word_similar, strict_word_similar
```

### `ltree` — Hierarchical Paths (`LTreeWhereColumn`)

```python
from app.db_gen import CategoryWhere, categories

subtrees = categories(
    CategoryWhere.path.descendant_of("electronics.audio"),
).all(conn)

# Also available: ancestor_of, lquery("*.headphones.*"), ltxtquery("Audio & !Legacy")
```

### `hstore` — Key/Value Pairs (`HStoreWhereColumn`)

```python
from app.db_gen import ItemWhere, items

tagged = items(
    ItemWhere.attrs.has_key("color"),
    ItemWhere.attrs.contains({"color": "green", "size": "M"}),
    ItemWhere.attrs.key_eq("edition", "limited"),
).all(conn)

# Also available: has_all_keys, has_any_keys
```

### `TimescaleDB` — Time-Bucket Aggregations (`qm.time_bucket`)

```python
from dataclasses import dataclass
from datetime import datetime
from pysqlboiler import qm
from app.db_gen import SensorReadingWhere, sensor_readings

@dataclass
class BucketAvg:
    bucket: datetime
    avg_temp: float

rollups = sensor_readings(
    qm.time_bucket("15 minutes", "recorded_at", alias="bucket"),
    qm.select("AVG(temperature) AS avg_temp"),
    SensorReadingWhere.sensor_id.eq("s-01"),
    qm.group_by("bucket"),
    qm.order_by("bucket DESC"),
).bind(conn, BucketAvg)
```

### `JSONB` — Containment, Key Existence & SQL/JSON Path (`JsonbWhereColumn`)

```python
from app.db_gen import EventWhere, events

rows = events(
    EventWhere.payload.contains({"plan": "pro"}),
    EventWhere.payload.has_key("user_id"),
    EventWhere.payload.jsonpath_exists("$.items[*] ? (@.price > 50)"),
    EventWhere.payload.text_eq("source", "mobile"),
).all(conn)

# Also available: contained_by, has_any_keys, has_all_keys, jsonpath_match, text_ilike
```

### Full-Text Search — `tsvector` Queries & Ranking (`FullTextWhereColumn`)

```python
from pysqlboiler import qm
from app.db_gen import ArticleWhere, articles

hits = articles(
    ArticleWhere.search_vec.fts_match("postgres OR sqlboiler -legacy", config="english"),
    ArticleWhere.search_vec.order_by_fts_rank("postgres sqlboiler", config="english"),
    qm.limit(20),
).all(conn)

# Also available: fts_plain, fts_phrase
```

### Native PostgreSQL Arrays (`ArrayWhereColumn`)

```python
from app.db_gen import PostWhere, posts

tagged = posts(
    PostWhere.tags.contains(["python", "postgres"]),
    PostWhere.tags.overlaps(["orm", "codegen"]),
    PostWhere.tags.any_eq("postgres"),
).all(conn)

# Also available: contained_by
```

### Native PostgreSQL Ranges (`RangeWhereColumn`, `PgRange`)

```python
from datetime import datetime, timezone
from pysqlboiler.queries.pg_where import PgRange
from app.db_gen import BookingWhere, bookings

window = PgRange(
    lower=datetime(2026, 6, 1, 9, 0, tzinfo=timezone.utc),
    upper=datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc),
)

overlapping = bookings(
    BookingWhere.during.overlaps(window),
).all(conn)

# Also available: contains_elem, contains_range, adjacent
```

### Bulk Inserts (`bulk_insert`), Streaming `COPY` (`copy_insert`) & Native `MERGE` (`merge`)

```python
from pysqlboiler import boil
from app.db_gen import User, UserColumns

# Multi-row INSERT ... VALUES (...), (...) RETURNING *
batch = [
    User(email="a@example.com", name="Ada"),
    User(email="b@example.com", name="Grace"),
]
User.bulk_insert(conn, batch)

# Ultra-fast PostgreSQL COPY ... FROM STDIN protocol
User.copy_insert(conn, batch)
# Or directly with raw tuples via boil.copy_insert_rows:
boil.copy_insert_rows(
    conn,
    "users",
    ["email", "name"],
    [("c@example.com", "Linus"), ("d@example.com", "Margaret")],
)

# PostgreSQL 16/17 native MERGE INTO ... WHEN MATCHED / WHEN NOT MATCHED
u = User(email="a@example.com", name="Ada Lovelace")
u.merge(
    conn,
    match_columns=[UserColumns.EMAIL],
    update_columns=boil.whitelist(UserColumns.NAME),
)
```

### Job-Queue Row Locking (`qm.for_update_skip_locked()`)

```python
from pysqlboiler import boil, qm
from app.db_gen import JobWhere, jobs

with boil.transaction(conn):
    job = jobs(
        JobWhere.status.eq("pending"),
        qm.order_by("created_at ASC"),
        qm.limit(1),
        qm.for_update_skip_locked(),
    ).one(conn)
    if job is not None:
        job.status = "running"
        job.update(conn, boil.whitelist("status"))
```

### Row-Level Security / Transaction-Local Config (`boil.set_local`)

```python
from pysqlboiler import boil
from app.db_gen import Invoice, invoices

with boil.transaction(conn):
    boil.set_local(conn, "app.current_tenant_id", "tenant_42")
    tenant_invoices: list[Invoice] = invoices().all(conn)

# Async twin: await boil.aset_local(aconn, "app.current_tenant_id", "tenant_42")
```

### Pub/Sub Events (`boil.listen` & `boil.notify`)

```python
from pysqlboiler import boil

# Subscribe on a listener connection (async twin: await boil.alisten(...))
boil.listen(listener_conn, "order_events")

# Emit a notification from any transaction (async twin: await boil.anotify(...))
boil.notify(conn, "order_events", '{"order_id": 123, "status": "paid"}')
```

### Connection Pooling (`boil.create_pool` & `boil.acreate_pool`)

Install the optional pool extra (`pip install "pysqlboiler[pool]"`), then create a `dict_row`-configured `psycopg_pool` pool in one call:

```python
from pysqlboiler import boil
from app.db_gen import users

with boil.create_pool(DSN, min_size=2, max_size=10) as pool:
    with pool.connection() as conn:
        all_users = users().all(conn)

# Async pool:
async with boil.acreate_pool(DSN, min_size=2, max_size=10) as apool:
    async with apool.connection() as aconn:
        all_users = await users().aall(aconn)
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
