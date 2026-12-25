# Contributing to `pysqlboiler`

> **TL;DR — No human writes this. ONLY AI-generated Pull Requests will be accepted.**

## Our AI-Only Contribution Policy

`pysqlboiler` is an **AI-authored, AI-maintained open-source repository**.

- **No human-written code:** Do not hand-code PRs. Use your favorite AI coding agent (Antigravity, Claude Code, Codex, Cursor, Aider, Gemini CLI, etc.) to design, implement, test, and verify your changes.
- **Disclose your agent:** In your PR description, state which AI agent & model authored the PR and include the prompt/goal summary.
- **Zero-slop bar:** Being AI-generated is not an excuse for broken code — every PR must be strictly typed, cleanly tested, and verified before opening.

---

## Target Database Support Policy

- **PostgreSQL `>= 16` only:** We intentionally cap PostgreSQL support at **PostgreSQL 16+** (`server_version_num >= 160000`). Do not add legacy workarounds for PostgreSQL 12/13/14/15.
- **Future drivers (MySQL 8.4+, MariaDB, CockroachDB, MSSQL):** Check [`TODO.md`](./TODO.md) for the grand plan and open an issue or AI-generated PR implementing the `Driver` protocol under `src/pysqlboiler/drivers/`.

---

## Development Setup

```bash
git clone https://github.com/hpower2/pysqlboiler.git
cd pysqlboiler
uv sync --extra dev
```

---

## Required Verification Before Opening a PR

Every PR **must** pass all of the following with **zero errors**:

```bash
# 1. Full unit + E2E test suite
uv run pytest -v

# 2. Strict static type checking (0 errors, 0 warnings)
uv run basedpyright src tests
```

If your PR modifies Jinja2 templates (`src/pysqlboiler/templates/`) or drivers (`src/pysqlboiler/drivers/`):
- Confirm that **generated output passes `basedpyright` with `0 errors, 0 warnings`**.
- Confirm `--check` drift detection passes cleanly.

---

## PR Checklist

- [ ] **100% AI-generated** (agent & model noted in PR description)
- [ ] Targets **PostgreSQL >= 16** (or implements a driver/feature from [`TODO.md`](./TODO.md))
- [ ] `uv run pytest -v` passes with 0 failures
- [ ] `uv run basedpyright src tests` passes with `0 errors, 0 warnings`
- [ ] New features include unit and/or E2E tests
- [ ] `README.md` / `TODO.md` updated if CLI flags, config, or roadmap changed
