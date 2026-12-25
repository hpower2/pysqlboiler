"""Jinja2-based code generator for pysqlboiler."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any

import jinja2

from .config import BoilerConfig, TypeReplace
from .drivers.types import (
    Column,
    DBInfo,
    EnumDef,
    Table,
    pluralize,
    sanitize_ident,
    singularize,
    to_pascal,
    to_snake,
)

_BUILTIN_TEMPLATES_DIR = pathlib.Path(__file__).resolve().parent / "templates"


def _matches_type_replace(table: Table, col: Column, rule: TypeReplace) -> bool:
    """Return True if *rule* matches the given *(table, col)*."""
    if (
        rule.match_db_type is None
        and rule.match_table is None
        and rule.match_column is None
    ):
        return False

    if rule.match_table is not None and rule.match_table != table.name:
        return False

    if rule.match_column is not None and rule.match_column != col.name:
        return False

    if rule.match_db_type is not None:
        target = rule.match_db_type.strip().lower()
        if target not in {col.db_type.strip().lower(), col.udt_name.strip().lower()}:
            return False

    return True


def _apply_type_replacements(
    db_info: DBInfo,
    replacements: tuple[TypeReplace, ...],
) -> tuple[DBInfo, dict[str, tuple[str, ...]]]:
    """Return a normalized, sorted DBInfo with type replacements applied, plus per-table extra imports."""
    sorted_enums: tuple[EnumDef, ...] = tuple(
        sorted(db_info.enums, key=lambda e: e.name)
    )
    sorted_tables = sorted(db_info.tables, key=lambda t: t.name)

    updated_tables: list[Table] = []
    extra_imports_by_table: dict[str, tuple[str, ...]] = {}

    for table in sorted_tables:
        table_imports: list[str] = []
        seen_imports: set[str] = set()
        new_cols: list[Column] = []

        for col in table.columns:
            replaced_col = col
            for rule in replacements:
                if _matches_type_replace(table, col, rule):
                    replaced_col = dataclasses.replace(col, py_type=rule.py_type)
                    for imp in rule.imports:
                        imp_clean = imp.strip()
                        if imp_clean and imp_clean not in seen_imports:
                            seen_imports.add(imp_clean)
                            table_imports.append(imp_clean)
                    break
            new_cols.append(replaced_col)

        updated_tables.append(dataclasses.replace(table, columns=tuple(new_cols)))
        extra_imports_by_table[table.name] = tuple(sorted(table_imports))

    effective_db_info = dataclasses.replace(
        db_info,
        tables=tuple(updated_tables),
        enums=sorted_enums,
    )
    return effective_db_info, extra_imports_by_table


def _build_jinja_env(config: BoilerConfig) -> jinja2.Environment:
    """Create a Jinja2 Environment preferring user templates over built-in templates."""
    loaders: list[jinja2.BaseLoader] = []
    if config.templates_dir is not None:
        loaders.append(jinja2.FileSystemLoader(str(config.templates_dir)))
    loaders.append(jinja2.FileSystemLoader(str(_BUILTIN_TEMPLATES_DIR)))

    env = jinja2.Environment(
        loader=jinja2.ChoiceLoader(loaders),
        trim_blocks=False,
        lstrip_blocks=False,
        keep_trailing_newline=True,
        autoescape=False,
    )
    env.filters["to_pascal"] = to_pascal
    env.filters["to_snake"] = to_snake
    env.filters["singularize"] = singularize
    env.filters["pluralize"] = pluralize
    env.filters["sanitize_ident"] = sanitize_ident
    return env


def _normalize_output(rendered: str) -> str:
    """Ensure deterministic LF line endings and a single trailing newline."""
    text = rendered.replace("\r\n", "\n").replace("\r", "\n")
    return text.rstrip("\n") + "\n"


def generate(
    db_info: DBInfo,
    config: BoilerConfig,
    *,
    check_only: bool = False,
) -> tuple[bool, list[pathlib.Path]]:
    """Render and write (or check) generated model files for *db_info*.

    Args:
        db_info: Introspected database schema IR.
        config: Resolved pysqlboiler configuration.
        check_only: When True, do not modify disk; instead compare rendered
            output against existing files and return ``(False, changed_paths)``
            if any drift is detected or ``(True, [])`` when 100% in sync.

    Returns:
        A ``(ok, paths)`` tuple. When ``check_only=False``, returns
        ``(True, written_paths)``. When ``check_only=True``, returns
        ``(in_sync, drifted_paths)``.
    """
    effective_db_info, extra_imports_by_table = _apply_type_replacements(
        db_info, config.type_replacements
    )
    env = _build_jinja_env(config)

    tables_by_name: dict[str, Table] = {t.name: t for t in effective_db_info.tables}
    enums_by_name: dict[str, EnumDef] = {e.name: e for e in effective_db_info.enums}

    out_dir = config.output
    rendered_files: dict[pathlib.Path, str] = {}

    # 1. Always render enums.py (even when empty) so __init__.py imports cleanly.
    enums_tpl = env.get_template("enums.py.j2")
    enums_ctx: dict[str, Any] = {
        "db_info": effective_db_info,
        "enums": effective_db_info.enums,
        "config": config,
        "dialect": effective_db_info.dialect,
        "schema": effective_db_info.schema,
    }
    rendered_files[out_dir / "enums.py"] = _normalize_output(
        enums_tpl.render(**enums_ctx)
    )

    # 2. Render one module per table (including join tables so users can query them directly).
    model_tpl = env.get_template("model.py.j2")
    for table in effective_db_info.tables:
        model_ctx: dict[str, Any] = {
            "table": table,
            "tables": effective_db_info.tables,
            "tables_by_name": tables_by_name,
            "db_info": effective_db_info,
            "enums": effective_db_info.enums,
            "enums_by_name": enums_by_name,
            "config": config,
            "extra_imports": extra_imports_by_table.get(table.name, ()),
            "dialect": effective_db_info.dialect,
            "schema": effective_db_info.schema,
        }
        rendered_files[out_dir / f"{table.module_name}.py"] = _normalize_output(
            model_tpl.render(**model_ctx)
        )

    # 3. Render package __init__.py re-exporting all models, enums, and runtime helpers.
    init_tpl = env.get_template("init.py.j2")
    init_ctx: dict[str, Any] = {
        "db_info": effective_db_info,
        "tables": effective_db_info.tables,
        "enums": effective_db_info.enums,
        "config": config,
        "dialect": effective_db_info.dialect,
        "schema": effective_db_info.schema,
    }
    rendered_files[out_dir / "__init__.py"] = _normalize_output(
        init_tpl.render(**init_ctx)
    )

    ordered_paths = sorted(rendered_files.keys())

    if check_only:
        changed: list[pathlib.Path] = []
        for path in ordered_paths:
            expected = rendered_files[path]
            if not path.is_file():
                changed.append(path)
                continue
            actual = path.read_text(encoding="utf-8")
            if actual != expected:
                changed.append(path)

        if config.wipe and out_dir.is_dir():
            expected_set = set(ordered_paths)
            for existing in sorted(out_dir.glob("*.py")):
                if existing not in expected_set:
                    changed.append(existing)

        return (len(changed) == 0, changed)

    out_dir.mkdir(parents=True, exist_ok=True)

    if config.wipe:
        expected_set = set(ordered_paths)
        for existing in sorted(out_dir.glob("*.py")):
            if existing not in expected_set:
                existing.unlink()

    for path in ordered_paths:
        path.write_text(rendered_files[path], encoding="utf-8")

    return (True, ordered_paths)


__all__ = ["generate"]
