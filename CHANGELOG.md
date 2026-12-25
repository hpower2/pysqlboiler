# Changelog

All notable changes to `pysqlboiler` are documented in this file.

## [0.2.0] - 2026-12-25

### Added
- **Strict PostgreSQL `>= 16` version gate** (`SHOW server_version_num >= 160000`).
- **Auto-Detected PostgreSQL Extension Registry** (`pysqlboiler.extensions`) querying `pg_extension` + optional `extensions = [...]` / `--extensions` override.
- **Core 8 PostgreSQL extensions** with zero-dependency specialized `WhereColumn` subclasses:
  - `pgvector` (`VectorWhereColumn`: cosine, L2, inner product, L1 distances & ordering)
  - `PostGIS` (`GeoWhereColumn` + `GeoPoint`: `dwithin`, `within_bbox`, `intersects_wkt`, `contains_wkt`, `order_by_distance`)
  - `pg_trgm` & `citext` (`TextWhereColumn`: trigram similarity & ordering)
  - `ltree` (`LTreeWhereColumn`), `hstore` (`HStoreWhereColumn`), `TimescaleDB` (hypertable detection + `qm.time_bucket`), `uuid-ossp`/`pgcrypto`.
- **Native PostgreSQL 16/17 `WhereColumn` subclasses:** `JsonbWhereColumn`, `FullTextWhereColumn`, `ArrayWhereColumn[T]`, `RangeWhereColumn[T]` + `PgRange`.
- **PostgreSQL 16/17 power operations:** `BaseModel.bulk_insert`/`abulk_insert`, `BaseModel.copy_insert` (`COPY FROM STDIN`), `BaseModel.merge`/`amerge` (`MERGE INTO`), `qm.for_update_skip_locked()`, `qm.for_no_key_update()`, `boil.set_local`, `boil.listen`/`notify`, and optional `boil.create_pool`/`acreate_pool` (`pysqlboiler[pool]`).
- **Packaging & Distribution:** PEP 561 `py.typed` marker, GitHub Actions CI matrix (Python 3.11–3.13 + PostgreSQL 16 & 17 `pgvector`), PyPI OIDC Trusted Publishing workflow, `TODO.md` grand plan, and AI-only `CONTRIBUTING.md`.

## [0.1.0] - 2026-12-25

### Added
- Initial database-first Python ORM & code generator ported from Go's `aarondl/sqlboiler`.
- Live PostgreSQL (`psycopg3`) & SQLite schema introspection, Jinja2 codegen templates (`--templates`, `--check`, `--wipe`), full `qm` query mods, type-safe `WhereColumn[T]`, sync + async executors, built-in `boil.transaction()` / `boil.atransaction()` with nested `SAVEPOINT`s, 9 lifecycle hooks, `ON CONFLICT` upsert, soft deletes, auto-timestamps (`datetime`, `epoch_ms`, `epoch_s`), and recursive batched eager loading (`qm.load("orders.items")`) + virtual relationships.
