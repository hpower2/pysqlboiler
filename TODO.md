# pysqlboiler — Grand Plan & Roadmap (`TODO.md`)

`pysqlboiler` v0.2 focuses on being **rock-solid for modern PostgreSQL (`>= 16`)** (plus built-in SQLite for zero-infra local testing). Everything below is our grand plan for expanding `pysqlboiler` into the definitive database-first Python ORM.

Want to help build any of these? Read [`CONTRIBUTING.md`](./CONTRIBUTING.md) first — **only AI-generated PRs are accepted!**

---

## Phase 1 — PostgreSQL >= 16 Mastery (Current Focus)
- [x] Live PostgreSQL `>= 16` introspection (`information_schema` + `pg_catalog`: tables, views, columns, `ENUM`s, PKs, uniques, FKs, comments, `JSONB`, arrays, `pgvector`)
- [x] Strict PostgreSQL `>= 16` version gate (`server_version_num >= 160000`)
- [x] Jinja2 template codegen (`--templates` custom overrides, `--check` CI drift gate, `--wipe`)
- [x] Full `qm` query mod system + type-safe `<Model>Where.*` operators
- [x] Built-in `boil.transaction(conn)` / `boil.atransaction(conn)` with nested `SAVEPOINT`s
- [x] Sync + Async `psycopg3` executors, 9 lifecycle hooks, `ON CONFLICT` upsert, soft deletes, auto-timestamps (`datetime` / `epoch_ms` / `epoch_s`)
- [x] Recursive batched eager loading (`qm.load("orders.items")`) + M2M join tables + **virtual relationships** for loose-table schemas
- [x] PostgreSQL 16/17 native `MERGE` statement helper (`merge` / `build_merge`)
- [x] PostgreSQL `pgvector` typed distance helpers on `WhereColumn` / `qm` (`cosine_within`, `cosine_similarity_gte`, `l2_within`, `inner_product_lt`, `l1_within`, `order_by_cosine`, `order_by_l2`, `order_by_inner_product`)
- [x] PostgreSQL `JSONB` path query operators (`contains`, `contained_by`, `has_key`, `has_any_keys`, `has_all_keys`, `jsonpath_exists`, `jsonpath_match`, `text_eq`, `text_ilike`)
- [ ] Composite primary key & composite unique `find_by_*` ergonomics
- [x] `psycopg_pool.ConnectionPool` / `AsyncConnectionPool` integration helpers (`boil.create_pool` / `boil.acreate_pool` via `pysqlboiler[pool]`)
- [x] **Shipped in v0.2.0:** First-class PostgreSQL `>= 16` extensions & native power features — **PostGIS** (`GeoWhereColumn`, `GeoPoint`), **`pg_trgm`** (`TextWhereColumn`), **`ltree`** (`LTreeWhereColumn`), **`hstore`** (`HStoreWhereColumn`), **TimescaleDB** (`qm.time_bucket`), **Full-Text Search** (`FullTextWhereColumn`), **Arrays** (`ArrayWhereColumn`), **Ranges** (`RangeWhereColumn`, `PgRange`), **`bulk_insert` / `COPY ... FROM STDIN`** (`copy_insert` / `boil.copy_insert_rows`), **`FOR UPDATE SKIP LOCKED`** (`qm.for_update_skip_locked()`), **`SET LOCAL`** (`boil.set_local`), and **`LISTEN` / `NOTIFY`** (`boil.listen` / `boil.notify`)
- [ ] Generated per-table `pytest` compatibility test suite (opt-in `--generate-tests`)

## Phase 2 — Multi-Database Drivers (Grand Plan)
- [ ] **MySQL `>= 8.4` Driver (`pysqlboiler mysql`)**
  - `information_schema` introspection (`mysql-connector-python` / `pymysql` / `aiomysql`)
  - Native `ON DUPLICATE KEY UPDATE` upsert codegen
  - MySQL `ENUM` → Python `StrEnum`, `JSON` adaptation, backtick identifier quoting
- [ ] **MariaDB `>= 11.4` Driver (`pysqlboiler mariadb`)**
  - Native `INSERT ... RETURNING` support + `ON DUPLICATE KEY UPDATE`
- [ ] **CockroachDB Driver (`pysqlboiler crdb`)**
  - PostgreSQL wire-compatible driver with CockroachDB-specific sequence/UUID/retry-transaction helpers
- [ ] **Microsoft SQL Server Driver (`pysqlboiler mssql`)**
  - `OUTPUT INSERTED.*` support, `TOP`/`OFFSET FETCH`, `MERGE` upsert

## Phase 3 — Hybrid SQL-First Power Features
- [ ] **Custom `.sql` Query Files (`sqlc`-style hybrid):** Write complex CTEs / analytics queries in `queries/*.sql`, validate against live Postgres `PREPARE`, and generate strictly-typed Python functions alongside your ORM models
- [ ] **Batch `insert_all` / `COPY` Bulk Loader:** Ultra-fast PostgreSQL `COPY` / multi-row `INSERT ... VALUES (...), (...) RETURNING *`
- [ ] **Read/Write Split Router:** Optional primary/replica executor routing for read-only `.all()` / `.one()` queries
- [ ] **OpenTelemetry / Sentry SQL Tracing Hook:** Built-in optional instrumentation hook for query latency & slow-query logging

## Phase 4 — Ecosystem & Distribution
- [ ] GitHub Actions CI matrix (PostgreSQL 16 + PostgreSQL 17 + Python 3.11/3.12/3.13 + `basedpyright` strict)
- [ ] Automated PyPI release workflow (`pip install pysqlboiler` / `uv add pysqlboiler`)
- [ ] Benchmark suite comparing `pysqlboiler` vs SQLAlchemy ORM vs Tortoise ORM vs raw `psycopg3`
