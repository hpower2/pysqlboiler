"""Configuration loading and dataclasses for pysqlboiler.

Supports SQLBoiler-style TOML configuration (``pysqlboiler.toml``), CLI overrides,
``DATABASE_URL`` environment fallback, table whitelist/blacklist filtering,
table/column/relationship aliases, custom type replacements, and virtual
relationships for loose-table schemas without SQL foreign keys.
"""

from __future__ import annotations

import dataclasses
import os
import pathlib
import tomllib
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Optional, Union
from urllib.parse import quote

TimestampFormat = Literal["datetime", "epoch_ms", "epoch_s"]

VALID_TIMESTAMP_FORMATS: tuple[str, ...] = ("datetime", "epoch_ms", "epoch_s")

DEFAULT_BLACKLIST: tuple[str, ...] = (
    "_yoyo_log",
    "_yoyo_migration",
    "_yoyo_version",
    "yoyo_lock",
    "alembic_version",
    "schema_migrations",
    "sqlite_sequence",
)


@dataclasses.dataclass(frozen=True)
class VirtualRelationship:
    """Declares a logical foreign-key relationship for schemas without SQL FKs."""

    table: str
    column: str
    foreign_table: str
    foreign_column: str
    unique: bool = False
    name: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class TypeReplace:
    """Maps a matched database type/table/column to a custom Python type."""

    match_db_type: Optional[str] = None
    match_table: Optional[str] = None
    match_column: Optional[str] = None
    py_type: str = "Any"
    imports: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class BoilerConfig:
    """Resolved configuration for a pysqlboiler code-generation run."""

    driver: str = "psql"
    dsn: str = ""
    output: pathlib.Path = pathlib.Path("models")
    schema: str = "public"
    whitelist: tuple[str, ...] = ()
    blacklist: tuple[str, ...] = DEFAULT_BLACKLIST
    no_hooks: bool = False
    no_auto_timestamps: bool = False
    add_soft_deletes: bool = True
    soft_delete_col: str = "deleted_at"
    timestamp_format: TimestampFormat = "datetime"
    templates_dir: Optional[pathlib.Path] = None
    wipe: bool = False
    aliases: dict[str, Any] = dataclasses.field(default_factory=dict)
    type_replacements: tuple[TypeReplace, ...] = ()
    virtual_relationships: tuple[VirtualRelationship, ...] = ()
    extensions: tuple[str, ...] = ()

    def should_include_table(self, table_name: str) -> bool:
        """Return True if *table_name* passes whitelist and blacklist filters."""
        if self.whitelist and table_name not in self.whitelist:
            return False
        if table_name in self.blacklist:
            return False
        return True

    def table_alias(self, table_name: str) -> dict[str, Any]:
        """Return alias metadata configured for *table_name*, if any."""
        tables = self.aliases.get("tables")
        if isinstance(tables, dict):
            entry = tables.get(table_name)
            if isinstance(entry, dict):
                return entry
        return {}


def _get_opt(data: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    """Lookup the first present key in *data* (supports snake_case and kebab-case)."""
    for key in keys:
        if key in data:
            return data[key]
        kebab = key.replace("_", "-")
        if kebab in data:
            return data[kebab]
    return default


def _build_psql_dsn(section: Mapping[str, Any]) -> str:
    """Build a PostgreSQL DSN from SQLBoiler-style ``[psql]`` connection fields."""
    explicit_dsn = section.get("dsn")
    if isinstance(explicit_dsn, str) and explicit_dsn.strip():
        return explicit_dsn.strip()

    dbname = section.get("dbname")
    if not dbname:
        return ""

    host = str(section.get("host", "localhost"))
    port = section.get("port", 5432)
    user = section.get("user")
    password = section.get("pass", section.get("password"))
    sslmode = section.get("sslmode")

    auth = ""
    if user:
        auth = quote(str(user), safe="")
        if password is not None and str(password) != "":
            auth = f"{auth}:{quote(str(password), safe='')}"
        auth = f"{auth}@"

    dsn = f"postgresql://{auth}{host}:{port}/{quote(str(dbname), safe='')}"
    if sslmode:
        dsn = f"{dsn}?sslmode={quote(str(sslmode), safe='')}"
    return dsn


def _build_sqlite_dsn(section: Mapping[str, Any]) -> str:
    """Extract a SQLite DSN/path from a ``[sqlite]`` config section."""
    for key in ("dsn", "file", "path", "dbname"):
        val = section.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _parse_str_tuple(raw: Any, field_name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,)
    if isinstance(raw, Sequence):
        return tuple(str(item) for item in raw)
    raise ValueError(f"Expected a list of strings for '{field_name}', got {type(raw).__name__}")


def _parse_virtual_relationships(raw_list: Any) -> tuple[VirtualRelationship, ...]:
    if not raw_list:
        return ()
    if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
        raise ValueError("'relationships' must be an array of tables in TOML")

    result: list[VirtualRelationship] = []
    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, Mapping):
            raise ValueError(f"relationships[{idx}] must be a table/dict")
        missing = [
            req
            for req in ("table", "column", "foreign_table", "foreign_column")
            if not entry.get(req)
        ]
        if missing:
            raise ValueError(
                f"relationships[{idx}] is missing required field(s): {', '.join(missing)}"
            )
        name_val = entry.get("name")
        result.append(
            VirtualRelationship(
                table=str(entry["table"]),
                column=str(entry["column"]),
                foreign_table=str(entry["foreign_table"]),
                foreign_column=str(entry["foreign_column"]),
                unique=bool(entry.get("unique", False)),
                name=str(name_val) if name_val is not None else None,
            )
        )
    return tuple(result)


def _parse_type_replacements(raw_list: Any) -> tuple[TypeReplace, ...]:
    if not raw_list:
        return ()
    if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
        raise ValueError("'types' must be an array of tables in TOML")

    result: list[TypeReplace] = []
    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, Mapping):
            raise ValueError(f"types[{idx}] must be a table/dict")

        raw_match = entry.get("match")
        match_tbl: Mapping[str, Any] = raw_match if isinstance(raw_match, Mapping) else {}
        raw_replace = entry.get("replace")
        replace_tbl: Mapping[str, Any] = raw_replace if isinstance(raw_replace, Mapping) else {}

        match_db_type = _get_opt(entry, "match_db_type")
        if match_db_type is None:
            match_db_type = _get_opt(match_tbl, "db_type", "type")

        match_table = _get_opt(entry, "match_table")
        if match_table is None:
            match_table = _get_opt(match_tbl, "table")

        match_column = _get_opt(entry, "match_column")
        if match_column is None:
            match_column = _get_opt(match_tbl, "column")

        py_type = _get_opt(entry, "py_type")
        if py_type is None:
            py_type = _get_opt(replace_tbl, "py_type", "type", default="Any")

        raw_imports = _get_opt(entry, "imports")
        if raw_imports is None:
            raw_imports = _get_opt(replace_tbl, "imports", default=())

        result.append(
            TypeReplace(
                match_db_type=str(match_db_type) if match_db_type is not None else None,
                match_table=str(match_table) if match_table is not None else None,
                match_column=str(match_column) if match_column is not None else None,
                py_type=str(py_type),
                imports=_parse_str_tuple(raw_imports, f"types[{idx}].imports"),
            )
        )
    return tuple(result)


def _resolve_driver(data: Mapping[str, Any], cli_driver: Optional[str]) -> str:
    if cli_driver:
        return cli_driver.strip().lower()
    raw_driver = _get_opt(data, "driver")
    if isinstance(raw_driver, str) and raw_driver.strip():
        return raw_driver.strip().lower()
    if "sqlite" in data and "psql" not in data:
        return "sqlite"
    return "psql"


def load_config(
    config_path: Optional[Union[str, pathlib.Path]] = None,
    *,
    driver: Optional[str] = None,
    dsn: Optional[str] = None,
    output: Optional[Union[str, pathlib.Path]] = None,
    schema: Optional[str] = None,
    whitelist: Optional[Sequence[str]] = None,
    blacklist: Optional[Sequence[str]] = None,
    no_hooks: Optional[bool] = None,
    no_auto_timestamps: Optional[bool] = None,
    add_soft_deletes: Optional[bool] = None,
    soft_delete_col: Optional[str] = None,
    timestamp_format: Optional[TimestampFormat] = None,
    templates_dir: Optional[Union[str, pathlib.Path]] = None,
    wipe: Optional[bool] = None,
    extensions: Optional[Sequence[str]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> BoilerConfig:
    """Load, merge, and validate a :class:`BoilerConfig`.

    Precedence (highest to lowest):
      1. Explicit keyword arguments (CLI overrides)
      2. Driver-specific TOML section (``[psql]`` / ``[sqlite]``)
      3. Top-level TOML keys
      4. Environment variables (``DATABASE_URL`` / ``PYSQLBOILER_DSN`` for DSN)
      5. Built-in defaults
    """
    env_map: Mapping[str, str] = os.environ if env is None else env
    data: dict[str, Any] = {}

    if config_path is not None:
        cfg_file = pathlib.Path(config_path)
        if not cfg_file.is_file():
            raise FileNotFoundError(f"Config file not found: {cfg_file}")
        with cfg_file.open("rb") as fh:
            data = tomllib.load(fh)
    else:
        default_cfg = pathlib.Path("pysqlboiler.toml")
        if default_cfg.is_file():
            with default_cfg.open("rb") as fh:
                data = tomllib.load(fh)

    resolved_driver = _resolve_driver(data, driver)
    driver_section_raw = data.get(resolved_driver)
    driver_section: Mapping[str, Any] = (
        driver_section_raw if isinstance(driver_section_raw, Mapping) else {}
    )

    # Resolve DSN: CLI -> driver section -> top-level TOML -> env fallback
    resolved_dsn = (dsn or "").strip()
    if not resolved_dsn and driver_section:
        if resolved_driver in ("psql", "postgres", "postgresql"):
            resolved_dsn = _build_psql_dsn(driver_section)
        elif resolved_driver in ("sqlite", "sqlite3"):
            resolved_dsn = _build_sqlite_dsn(driver_section)
        else:
            raw_sec_dsn = driver_section.get("dsn")
            if isinstance(raw_sec_dsn, str):
                resolved_dsn = raw_sec_dsn.strip()
    if not resolved_dsn:
        top_dsn = _get_opt(data, "dsn")
        if isinstance(top_dsn, str):
            resolved_dsn = top_dsn.strip()
    if not resolved_dsn:
        resolved_dsn = (
            env_map.get("DATABASE_URL") or env_map.get("PYSQLBOILER_DSN") or ""
        ).strip()

    if not resolved_dsn:
        raise ValueError(
            "Database DSN is required. Provide --dsn, set 'dsn' (or driver connection "
            "fields) in pysqlboiler.toml, or export DATABASE_URL."
        )

    # Output path
    raw_output = output if output is not None else _get_opt(data, "output", default="models")
    resolved_output = pathlib.Path(raw_output)

    # Schema
    resolved_schema = (
        schema
        if schema is not None
        else str(_get_opt(driver_section, "schema", default=_get_opt(data, "schema", default="public")))
    )

    # Whitelist / Blacklist
    raw_whitelist = (
        whitelist
        if whitelist is not None
        else _get_opt(driver_section, "whitelist", default=_get_opt(data, "whitelist"))
    )
    resolved_whitelist = _parse_str_tuple(raw_whitelist, "whitelist")

    raw_blacklist = (
        blacklist
        if blacklist is not None
        else _get_opt(driver_section, "blacklist", default=_get_opt(data, "blacklist"))
    )
    resolved_blacklist = (
        _parse_str_tuple(raw_blacklist, "blacklist")
        if raw_blacklist is not None
        else DEFAULT_BLACKLIST
    )

    # Feature toggles
    resolved_no_hooks = (
        bool(no_hooks)
        if no_hooks is not None
        else bool(_get_opt(data, "no_hooks", default=False))
    )
    resolved_no_auto_timestamps = (
        bool(no_auto_timestamps)
        if no_auto_timestamps is not None
        else bool(_get_opt(data, "no_auto_timestamps", default=False))
    )
    resolved_add_soft_deletes = (
        bool(add_soft_deletes)
        if add_soft_deletes is not None
        else bool(_get_opt(data, "add_soft_deletes", default=True))
    )
    resolved_soft_delete_col = (
        soft_delete_col
        if soft_delete_col is not None
        else str(_get_opt(data, "soft_delete_col", default="deleted_at"))
    )

    # Timestamp format
    raw_ts_fmt = (
        timestamp_format
        if timestamp_format is not None
        else str(_get_opt(data, "timestamp_format", default="datetime"))
    )
    if raw_ts_fmt not in VALID_TIMESTAMP_FORMATS:
        raise ValueError(
            f"Invalid timestamp_format {raw_ts_fmt!r}; expected one of {VALID_TIMESTAMP_FORMATS}"
        )
    resolved_ts_fmt: TimestampFormat = raw_ts_fmt  # type: ignore[assignment]

    # Templates dir & wipe
    raw_templates_dir = (
        templates_dir
        if templates_dir is not None
        else _get_opt(data, "templates_dir", default=None)
    )
    resolved_templates_dir = (
        pathlib.Path(raw_templates_dir) if raw_templates_dir is not None else None
    )

    resolved_wipe = (
        bool(wipe) if wipe is not None else bool(_get_opt(data, "wipe", default=False))
    )

    # Aliases, type replacements, virtual relationships
    raw_aliases = data.get("aliases")
    resolved_aliases: dict[str, Any] = dict(raw_aliases) if isinstance(raw_aliases, Mapping) else {}

    raw_types = _get_opt(data, "types", "type_replacements", default=())
    resolved_types = _parse_type_replacements(raw_types)

    raw_rels = _get_opt(data, "relationships", "virtual_relationships", default=())
    resolved_rels = _parse_virtual_relationships(raw_rels)

    raw_toml_extensions = _get_opt(
        driver_section, "extensions", default=_get_opt(data, "extensions")
    )
    toml_extensions = _parse_str_tuple(raw_toml_extensions, "extensions")
    cli_extensions = (
        _parse_str_tuple(extensions, "extensions") if extensions is not None else ()
    )
    merged_extensions: list[str] = []
    seen_extensions: set[str] = set()
    for ext in (*toml_extensions, *cli_extensions):
        ext_clean = ext.strip()
        if ext_clean and ext_clean not in seen_extensions:
            seen_extensions.add(ext_clean)
            merged_extensions.append(ext_clean)
    resolved_extensions = tuple(merged_extensions)

    return BoilerConfig(
        driver=resolved_driver,
        dsn=resolved_dsn,
        output=resolved_output,
        schema=resolved_schema,
        whitelist=resolved_whitelist,
        blacklist=resolved_blacklist,
        no_hooks=resolved_no_hooks,
        no_auto_timestamps=resolved_no_auto_timestamps,
        add_soft_deletes=resolved_add_soft_deletes,
        soft_delete_col=resolved_soft_delete_col,
        timestamp_format=resolved_ts_fmt,
        templates_dir=resolved_templates_dir,
        wipe=resolved_wipe,
        aliases=resolved_aliases,
        type_replacements=resolved_types,
        virtual_relationships=resolved_rels,
        extensions=resolved_extensions,
    )
