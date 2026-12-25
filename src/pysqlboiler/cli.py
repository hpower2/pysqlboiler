"""Command-line interface for pysqlboiler."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from . import __version__
from .codegen import generate
from .config import (
    VALID_TIMESTAMP_FORMATS,
    BoilerConfig,
    VirtualRelationship,
    load_config,
)
from .drivers import ForeignKey, get_driver
from .drivers.psql import PostgreSQLDriver


def _flatten_list_arg(values: Optional[Sequence[str]]) -> Optional[list[str]]:
    """Flatten repeatable and/or comma-separated CLI list arguments."""
    if values is None:
        return None
    result: list[str] = []
    for item in values:
        for part in item.split(","):
            cleaned = part.strip()
            if cleaned:
                result.append(cleaned)
    return result


def _redact_dsn(dsn: str) -> str:
    """Redact credentials from a database DSN for debug logging."""
    if "://" not in dsn:
        return dsn
    parts = urlsplit(dsn)
    if parts.password is None:
        return dsn
    host_port = parts.hostname or ""
    if parts.port is not None:
        host_port = f"{host_port}:{parts.port}"
    netloc = f"{parts.username}:***@{host_port}" if parts.username else host_port
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def _build_virtual_fkeys(
    virtual_relationships: tuple[VirtualRelationship, ...],
) -> tuple[ForeignKey, ...]:
    """Convert config VirtualRelationship entries into driver ForeignKey objects."""
    fkeys: list[ForeignKey] = []
    for vr in virtual_relationships:
        fk_name = (
            vr.name
            if vr.name
            else f"vfk_{vr.table}_{vr.column}_{vr.foreign_table}_{vr.foreign_column}"
        )
        fkeys.append(
            ForeignKey(
                name=fk_name,
                table=vr.table,
                column=vr.column,
                foreign_table=vr.foreign_table,
                foreign_column=vr.foreign_column,
                unique=vr.unique,
            )
        )
    return tuple(fkeys)


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    """Register shared codegen CLI options on a driver subparser."""
    parser.add_argument(
        "--config",
        dest="config_path",
        metavar="PATH",
        default=None,
        help="Path to pysqlboiler.toml configuration file.",
    )
    parser.add_argument(
        "--dsn",
        metavar="STR",
        default=None,
        help="Database connection string / DSN (or SQLite file path).",
    )
    parser.add_argument(
        "--out",
        dest="output",
        metavar="DIR",
        default=None,
        help="Output directory for generated Python models.",
    )
    parser.add_argument(
        "--schema",
        metavar="NAME",
        default=None,
        help="Database schema to introspect (default: public).",
    )
    parser.add_argument(
        "--templates",
        dest="templates_dir",
        metavar="DIR",
        default=None,
        help="Directory with custom Jinja2 templates overriding built-ins.",
    )
    parser.add_argument(
        "--whitelist",
        nargs="+",
        action="extend",
        default=None,
        metavar="TABLE",
        help="Only generate models for the specified tables.",
    )
    parser.add_argument(
        "--blacklist",
        nargs="+",
        action="extend",
        default=None,
        metavar="TABLE",
        help="Exclude the specified tables from code generation.",
    )
    parser.add_argument(
        "--no-hooks",
        action="store_true",
        default=None,
        help="Disable lifecycle hooks on generated models.",
    )
    parser.add_argument(
        "--no-auto-timestamps",
        action="store_true",
        default=None,
        help="Disable automatic created_at/updated_at timestamp handling.",
    )
    parser.add_argument(
        "--no-soft-deletes",
        action="store_true",
        default=None,
        help="Disable soft-delete support on generated models.",
    )
    parser.add_argument(
        "--soft-delete-col",
        metavar="NAME",
        default=None,
        help="Column name used for soft deletes (default: deleted_at).",
    )
    parser.add_argument(
        "--timestamp-format",
        choices=VALID_TIMESTAMP_FORMATS,
        default=None,
        help="Timestamp representation format (datetime, epoch_ms, or epoch_s).",
    )
    parser.add_argument(
        "--wipe",
        action="store_true",
        default=None,
        help="Remove stale generated .py files in the output directory.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        default=False,
        help="Check whether generated files are up to date without writing; exits 1 on drift.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=False,
        help="Enable verbose debug logging and full tracebacks on errors.",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pysqlboiler",
        description="SQL-first Python ORM code generator inspired by Go's SQLBoiler.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pysqlboiler {__version__}",
    )

    subparsers = parser.add_subparsers(
        dest="driver",
        metavar="DRIVER",
        required=True,
    )

    psql_parser = subparsers.add_parser(
        "psql",
        help="Introspect a PostgreSQL database and generate models.",
    )
    _add_common_options(psql_parser)
    psql_parser.add_argument(
        "--extensions",
        nargs="*",
        default=None,
        metavar="EXT",
        help="Additional PostgreSQL extensions to enable during codegen (e.g. vector postgis).",
    )

    sqlite_parser = subparsers.add_parser(
        "sqlite",
        help="Introspect a SQLite database and generate models.",
    )
    _add_common_options(sqlite_parser)

    return parser


def _run(args: argparse.Namespace) -> int:
    whitelist = _flatten_list_arg(args.whitelist)
    blacklist = _flatten_list_arg(args.blacklist)
    extensions = _flatten_list_arg(getattr(args, "extensions", None))
    add_soft_deletes = False if args.no_soft_deletes else None

    cfg: BoilerConfig = load_config(
        args.config_path,
        driver=args.driver,
        dsn=args.dsn,
        output=args.output,
        schema=args.schema,
        whitelist=whitelist,
        blacklist=blacklist,
        no_hooks=args.no_hooks,
        no_auto_timestamps=args.no_auto_timestamps,
        add_soft_deletes=add_soft_deletes,
        soft_delete_col=args.soft_delete_col,
        timestamp_format=args.timestamp_format,
        templates_dir=args.templates_dir,
        wipe=args.wipe,
        extensions=extensions,
    )

    if args.debug:
        print(
            f"[debug] driver={cfg.driver} schema={cfg.schema} "
            f"out={cfg.output} dsn={_redact_dsn(cfg.dsn)} "
            f"wipe={cfg.wipe} check={args.check}",
            file=sys.stderr,
        )

    driver = get_driver(cfg.driver)
    virtual_fkeys = _build_virtual_fkeys(cfg.virtual_relationships)
    soft_delete_col = cfg.soft_delete_col if cfg.add_soft_deletes else ""

    if isinstance(driver, PostgreSQLDriver):
        db_info = driver.assemble(
            cfg.dsn,
            schema=cfg.schema,
            whitelist=cfg.whitelist,
            blacklist=cfg.blacklist,
            virtual_fkeys=virtual_fkeys,
            soft_delete_col=soft_delete_col,
            aliases=cfg.aliases or None,
            extra_extensions=cfg.extensions,
        )
    else:
        db_info = driver.assemble(
            cfg.dsn,
            schema=cfg.schema,
            whitelist=cfg.whitelist,
            blacklist=cfg.blacklist,
            virtual_fkeys=virtual_fkeys,
            soft_delete_col=soft_delete_col,
            aliases=cfg.aliases or None,
        )

    if args.debug:
        print(
            f"[debug] introspected {len(db_info.tables)} tables, "
            f"{len(db_info.enums)} enums, {len(virtual_fkeys)} virtual FKs, "
            f"{len(db_info.extensions)} extensions",
            file=sys.stderr,
        )

    in_sync, paths = generate(db_info, cfg, check_only=bool(args.check))

    table_count = len(db_info.tables)
    col_count = sum(len(t.columns) for t in db_info.tables)
    enum_count = len(db_info.enums)
    ext_suffix = ""
    if db_info.extensions:
        ext_summary = ", ".join(f"{ext.name} {ext.version}" for ext in db_info.extensions)
        ext_suffix = f", extensions: {ext_summary}"

    if args.check:
        if in_sync:
            print(
                f"pysqlboiler: {cfg.output} is up to date "
                f"({table_count} tables, {col_count} columns, {enum_count} enums{ext_suffix})"
            )
            return 0
        print(
            f"pysqlboiler: drift detected in {cfg.output} "
            f"({len(paths)} file(s) out of sync):",
            file=sys.stderr,
        )
        for path in paths:
            print(f"  - {path}", file=sys.stderr)
        return 1

    print(
        f"pysqlboiler: generated {cfg.output} "
        f"({table_count} tables, {col_count} columns, {enum_count} enums{ext_suffix})"
    )
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for ``pysqlboiler``."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        print(f"pysqlboiler: error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
