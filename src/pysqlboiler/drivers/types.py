"""Database schema Intermediate Representation (IR) and naming helpers."""

from __future__ import annotations

import keyword
import re
from dataclasses import dataclass
from typing import Literal, Optional

RelationshipKind = Literal["to_one", "one_to_one", "to_many", "many_to_many"]

_SPLIT_RE = re.compile(r"[^0-9A-Za-z]+")
_CAMEL_1_RE = re.compile(r"(.)([A-Z][a-z]+)")
_CAMEL_2_RE = re.compile(r"([a-z0-9])([A-Z])")

_UNCOUNTABLES: frozenset[str] = frozenset(
    {
        "aircraft",
        "alias",
        "analysis",
        "atlas",
        "basis",
        "bias",
        "bonus",
        "bus",
        "campus",
        "canvas",
        "chaos",
        "cosmos",
        "crisis",
        "data",
        "deer",
        "equipment",
        "ethos",
        "fish",
        "focus",
        "gas",
        "info",
        "media",
        "metadata",
        "money",
        "news",
        "pathos",
        "rice",
        "series",
        "sheep",
        "species",
        "status",
        "thesis",
    }
)

_IRREGULAR_SINGULAR: dict[str, str] = {
    "aches": "ache",
    "aliases": "alias",
    "analyses": "analysis",
    "bases": "basis",
    "bounties": "bounty",
    "buses": "bus",
    "caches": "cache",
    "calories": "calorie",
    "calves": "calf",
    "campuses": "campus",
    "cargoes": "cargo",
    "children": "child",
    "cookies": "cookie",
    "crises": "crisis",
    "criteria": "criterion",
    "dies": "die",
    "echoes": "echo",
    "elves": "elf",
    "feet": "foot",
    "foes": "foe",
    "geese": "goose",
    "halves": "half",
    "heroes": "hero",
    "indices": "index",
    "knives": "knife",
    "leaves": "leaf",
    "lies": "lie",
    "lives": "life",
    "loaves": "loaf",
    "matrices": "matrix",
    "men": "man",
    "mice": "mouse",
    "movies": "movie",
    "niches": "niche",
    "oxen": "ox",
    "people": "person",
    "phenomena": "phenomenon",
    "pies": "pie",
    "potatoes": "potato",
    "quizzes": "quiz",
    "sheaves": "sheaf",
    "shelves": "shelf",
    "shoes": "shoe",
    "statuses": "status",
    "teeth": "tooth",
    "theses": "thesis",
    "thieves": "thief",
    "ties": "tie",
    "toes": "toe",
    "tomatoes": "tomato",
    "vertices": "vertex",
    "vetoes": "veto",
    "wives": "wife",
    "wolves": "wolf",
    "women": "woman",
    "zombies": "zombie",
}

_IRREGULAR_PLURAL: dict[str, str] = {
    "alias": "aliases",
    "analysis": "analyses",
    "basis": "bases",
    "bus": "buses",
    "calf": "calves",
    "campus": "campuses",
    "cargo": "cargoes",
    "child": "children",
    "crisis": "crises",
    "criterion": "criteria",
    "echo": "echoes",
    "elf": "elves",
    "foot": "feet",
    "goose": "geese",
    "half": "halves",
    "hero": "heroes",
    "index": "indices",
    "knife": "knives",
    "leaf": "leaves",
    "life": "lives",
    "loaf": "loaves",
    "man": "men",
    "matrix": "matrices",
    "mouse": "mice",
    "ox": "oxen",
    "person": "people",
    "phenomenon": "phenomena",
    "potato": "potatoes",
    "quiz": "quizzes",
    "sheaf": "sheaves",
    "shelf": "shelves",
    "status": "statuses",
    "thesis": "theses",
    "thief": "thieves",
    "tomato": "tomatoes",
    "tooth": "teeth",
    "vertex": "vertices",
    "veto": "vetoes",
    "wife": "wives",
    "wolf": "wolves",
    "woman": "women",
}

_VOWELS = frozenset("aeiou")


def to_snake(name: str) -> str:
    """Convert an identifier (PascalCase, camelCase, kebab-case, etc.) to snake_case."""
    if not name:
        return ""
    s = _SPLIT_RE.sub("_", name.strip())
    s = _CAMEL_1_RE.sub(r"\1_\2", s)
    s = _CAMEL_2_RE.sub(r"\1_\2", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s.lower()


def to_pascal(snake: str) -> str:
    """Convert a snake_case (or delimited) identifier into PascalCase."""
    if not snake:
        return ""
    parts = [p for p in _SPLIT_RE.split(snake) if p]
    out: list[str] = []
    for part in parts:
        for sub in part.split("_"):
            if not sub:
                continue
            out.append(sub[0].upper() + sub[1:].lower())
    return "".join(out)


def sanitize_ident(name: str) -> str:
    """Ensure a name is a valid, non-keyword Python identifier."""
    ident = re.sub(r"[^0-9A-Za-z_]", "_", name)
    if not ident:
        return "_"
    if ident[0].isdigit():
        ident = f"_{ident}"
    if keyword.iskeyword(ident):
        ident = f"{ident}_"
    return ident


def _singularize_token(token: str) -> str:
    lower = token.lower()
    if not lower or lower in _UNCOUNTABLES:
        return token
    if lower in _IRREGULAR_SINGULAR:
        return _IRREGULAR_SINGULAR[lower]
    if len(lower) <= 2:
        return token
    if lower.endswith("ies") and len(lower) > 3 and lower[-4] not in _VOWELS:
        return lower[:-3] + "y"
    if lower.endswith(("xes", "ches", "shes", "sses", "zes")) and len(lower) > 3:
        return lower[:-2]
    if lower.endswith("s") and not lower.endswith(("ss", "us", "is")):
        return lower[:-1]
    return token


def _pluralize_token(token: str) -> str:
    lower = token.lower()
    if not lower:
        return token
    if lower in _IRREGULAR_PLURAL:
        return _IRREGULAR_PLURAL[lower]
    if lower in _UNCOUNTABLES:
        return token
    if lower.endswith("y") and len(lower) > 1 and lower[-2] not in _VOWELS:
        return lower[:-1] + "ies"
    if lower.endswith(("s", "x", "z", "ch", "sh")):
        return lower + "es"
    return lower + "s"


def singularize(word: str) -> str:
    """Singularize an English word or snake_case identifier (last segment)."""
    if not word:
        return ""
    if "_" in word:
        prefix, last = word.rsplit("_", 1)
        return f"{prefix}_{_singularize_token(last)}"
    return _singularize_token(word)


def pluralize(word: str) -> str:
    """Pluralize an English word or snake_case identifier (last segment)."""
    if not word:
        return ""
    if "_" in word:
        prefix, last = word.rsplit("_", 1)
        return f"{prefix}_{_pluralize_token(last)}"
    return _pluralize_token(word)


@dataclass(frozen=True)
class Column:
    """Introspected database column metadata."""

    name: str
    db_type: str
    udt_name: str
    py_type: str
    nullable: bool
    is_identity: bool = False
    has_default: bool = False
    default_expr: Optional[str] = None
    is_primary_key: bool = False
    is_unique: bool = False
    is_jsonb: bool = False
    is_vector: bool = False
    enum_name: Optional[str] = None
    comment: Optional[str] = None
    where_class: str = "WhereColumn"
    where_import: str = "pysqlboiler.queries.where"
    where_is_generic: bool = True


@dataclass(frozen=True)
class InstalledExtension:
    """Installed PostgreSQL extension introspected from pg_extension."""

    name: str
    version: str


@dataclass(frozen=True)
class ForeignKey:
    """Single-column foreign key (SQL-introspected or virtual)."""

    name: str
    table: str
    column: str
    foreign_table: str
    foreign_column: str
    unique: bool = False
    foreign_unique: bool = False


@dataclass(frozen=True)
class Relationship:
    """Resolved ORM relationship attached to a Table."""

    name: str
    const_name: str
    kind: RelationshipKind
    local_table: str
    local_column: str
    foreign_table: str
    foreign_class: str
    foreign_column: str
    join_table: Optional[str] = None
    join_local_column: Optional[str] = None
    join_foreign_column: Optional[str] = None


@dataclass(frozen=True)
class EnumDef:
    """Database ENUM type definition."""

    name: str
    class_name: str
    values: tuple[str, ...]


@dataclass(frozen=True)
class Table:
    """Introspected database table or view."""

    schema: str
    name: str
    class_name: str
    module_name: str
    is_view: bool = False
    is_join_table: bool = False
    columns: tuple[Column, ...] = ()
    primary_keys: tuple[str, ...] = ()
    unique_columns: tuple[str, ...] = ()
    fkeys: tuple[ForeignKey, ...] = ()
    relationships: tuple[Relationship, ...] = ()
    soft_delete_col: Optional[str] = None
    comment: Optional[str] = None
    is_hypertable: bool = False


@dataclass(frozen=True)
class DBInfo:
    """Complete introspected database schema IR."""

    dialect: str
    schema: str
    tables: tuple[Table, ...] = ()
    enums: tuple[EnumDef, ...] = ()
    extensions: tuple[InstalledExtension, ...] = ()
