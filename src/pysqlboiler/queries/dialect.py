"""SQL dialect definitions and placeholder conversion utilities."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Dialect:
    """Describes SQL dialect syntax and capabilities."""

    name: str
    lq: str
    rq: str
    placeholder: str
    supports_returning: bool
    supports_on_conflict: bool
    supports_for_update: bool
    supports_ilike: bool

    def quote(self, ident: str) -> str:
        """Quote a SQL identifier, handling dotted table.column paths cleanly."""
        if not ident or ident == "*":
            return ident
        parts = ident.split(".")
        quoted_parts: list[str] = []
        for part in parts:
            if part == "*":
                quoted_parts.append("*")
            elif (
                len(part) >= len(self.lq) + len(self.rq)
                and part.startswith(self.lq)
                and part.endswith(self.rq)
            ):
                quoted_parts.append(part)
            else:
                escaped = part.replace(self.rq, self.rq + self.rq)
                quoted_parts.append(f"{self.lq}{escaped}{self.rq}")
        return ".".join(quoted_parts)


POSTGRES_DIALECT = Dialect(
    name="postgres",
    lq='"',
    rq='"',
    placeholder="%s",
    supports_returning=True,
    supports_on_conflict=True,
    supports_for_update=True,
    supports_ilike=True,
)

SQLITE_DIALECT = Dialect(
    name="sqlite",
    lq='"',
    rq='"',
    placeholder="?",
    supports_returning=True,
    supports_on_conflict=True,
    supports_for_update=False,
    supports_ilike=False,
)

MYSQL_DIALECT = Dialect(
    name="mysql",
    lq="`",
    rq="`",
    placeholder="%s",
    supports_returning=False,
    supports_on_conflict=False,
    supports_for_update=True,
    supports_ilike=False,
)

_DIALECT_MAP: dict[str, Dialect] = {
    "postgres": POSTGRES_DIALECT,
    "postgresql": POSTGRES_DIALECT,
    "pg": POSTGRES_DIALECT,
    "psql": POSTGRES_DIALECT,
    "sqlite": SQLITE_DIALECT,
    "sqlite3": SQLITE_DIALECT,
    "mysql": MYSQL_DIALECT,
    "mariadb": MYSQL_DIALECT,
}


def get_dialect(name: str) -> Dialect:
    """Look up a Dialect by name (case-insensitive, supports common aliases)."""
    key = name.strip().lower()
    if key not in _DIALECT_MAP:
        supported = ", ".join(sorted({"postgres", "sqlite", "mysql"}))
        raise ValueError(f"Unsupported SQL dialect {name!r}; expected one of: {supported}")
    return _DIALECT_MAP[key]


def convert_placeholders(clause: str, dialect: Dialect) -> str:
    """Convert ``?`` bind placeholders to ``dialect.placeholder``.

    Skips ``?`` characters inside single-quoted string literals (handling
    ``''`` and ``\\'`` escapes) and double-quoted identifiers (handling ``""``).
    """
    if dialect.placeholder == "?" or "?" not in clause:
        return clause

    out: list[str] = []
    i = 0
    n = len(clause)
    in_single = False
    in_double = False

    while i < n:
        ch = clause[i]
        if in_single:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(clause[i + 1])
                i += 2
                continue
            if ch == "'":
                if i + 1 < n and clause[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
        elif in_double:
            out.append(ch)
            if ch == '"':
                if i + 1 < n and clause[i + 1] == '"':
                    out.append('"')
                    i += 2
                    continue
                in_double = False
            i += 1
        else:
            if ch == "'":
                in_single = True
                out.append(ch)
            elif ch == '"':
                in_double = True
                out.append(ch)
            elif ch == "?":
                out.append(dialect.placeholder)
            else:
                out.append(ch)
            i += 1

    return "".join(out)
