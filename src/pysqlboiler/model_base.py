"""Core BaseModel mixin and ModelQuery finisher for pysqlboiler."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import MISSING, fields as dc_fields, is_dataclass
from typing import Any, ClassVar, Generic, Optional, Self, TypeVar

from .boil import (
    AsyncExecutor,
    Columns,
    Executor,
    HookPoint,
    HookRegistry,
    TimestampFormat,
    aexec_execute,
    aexec_fetchall,
    aexec_fetchone,
    copy_insert_rows,
    exec_execute,
    exec_fetchall,
    exec_fetchone,
    hooks_skipped,
    infer,
    now_for_format,
    resolve_insert_columns,
    resolve_update_columns,
    timestamps_skipped,
)
from .queries import (
    Dialect,
    POSTGRES_DIALECT,
    Query,
    QueryMod,
    aexecute_eager_loads,
    execute_eager_loads,
    get_dialect,
    qm,
)

M = dict[str, Any]
"""SQLBoiler-style column-to-value mapping for bulk updates."""

ModelT = TypeVar("ModelT", bound="BaseModel")
T = TypeVar("T")


def _extract_scalar(row: Optional[Mapping[str, Any]], default: Any = 0) -> Any:
    """Extract the first column value from a single-row mapping."""
    if not row:
        return default
    return next(iter(row.values()), default)


def _bind_row(dto_cls: type[T], row: Mapping[str, Any]) -> T:
    """Hydrate a single row mapping into an arbitrary DTO / dataclass / model."""
    from_row_fn = getattr(dto_cls, "from_row", None)
    if callable(from_row_fn):
        return from_row_fn(row)  # type: ignore[return-value]
    if is_dataclass(dto_cls):
        kwargs: dict[str, Any] = {}
        for f in dc_fields(dto_cls):
            if not f.init:
                continue
            if f.name in row:
                kwargs[f.name] = row[f.name]
            elif f.default is MISSING and f.default_factory is MISSING:
                kwargs[f.name] = None
        return dto_cls(**kwargs)
    if dto_cls is dict:
        return dict(row)  # type: ignore[return-value]
    return dto_cls(**row)


class BaseModel:
    """Base mixin for all generated pysqlboiler dataclass models."""

    __table__: ClassVar[str] = ""
    __schema__: ClassVar[str] = "public"
    __dialect__: ClassVar[str] = "psql"
    __columns__: ClassVar[tuple[str, ...]] = ()
    __primary_keys__: ClassVar[tuple[str, ...]] = ()
    __identity_columns__: ClassVar[frozenset[str]] = frozenset()
    __default_columns__: ClassVar[frozenset[str]] = frozenset()
    __jsonb_columns__: ClassVar[frozenset[str]] = frozenset()
    __vector_columns__: ClassVar[frozenset[str]] = frozenset()
    __soft_delete_col__: ClassVar[Optional[str]] = None
    __auto_timestamps__: ClassVar[bool] = True
    __timestamp_format__: ClassVar[TimestampFormat] = "datetime"
    __hooks_enabled__: ClassVar[bool] = True

    hooks: ClassVar[HookRegistry] = HookRegistry()

    # ------------------------------------------------------------------
    # Hook registration & execution
    # ------------------------------------------------------------------

    @classmethod
    def add_hook(cls, point: HookPoint, fn: Callable[..., Any]) -> None:
        """Register a lifecycle hook on this model class."""
        cls.hooks.add(cls, point, fn)

    @classmethod
    def _should_run_hooks(cls) -> bool:
        return cls.__hooks_enabled__ and not hooks_skipped()

    def _run_hook(self, point: HookPoint, conn: Any) -> None:
        if self._should_run_hooks():
            self.hooks.run(type(self), point, conn, self)

    async def _arun_hook(self, point: HookPoint, conn: Any) -> None:
        if self._should_run_hooks():
            await self.hooks.arun(type(self), point, conn, self)

    # ------------------------------------------------------------------
    # Dialect & row conversion
    # ------------------------------------------------------------------

    @classmethod
    def _get_dialect(cls) -> Dialect:
        try:
            return get_dialect(cls.__dialect__)
        except ValueError:
            return POSTGRES_DIALECT

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> Self:
        """Construct a model instance from a database row mapping."""
        if is_dataclass(cls):
            kwargs: dict[str, Any] = {}
            for f in dc_fields(cls):
                if not f.init:
                    continue
                if f.name in row:
                    kwargs[f.name] = row[f.name]
                elif f.default is MISSING and f.default_factory is MISSING:
                    kwargs[f.name] = None
            instance = cls(**kwargs)
            for rel_attr in ("r", "R"):
                r_field = cls.__dataclass_fields__.get(rel_attr)
                if r_field is not None and getattr(instance, rel_attr, None) is None:
                    if r_field.default_factory is not MISSING:
                        setattr(instance, rel_attr, r_field.default_factory())
            return instance

        instance = cls()
        for col in cls.__columns__:
            if col in row:
                setattr(instance, col, row[col])
        return instance

    def _hydrate_from_row(self, row: Mapping[str, Any]) -> None:
        for col in self.__columns__:
            if col in row:
                setattr(self, col, row[col])

    def to_dict(self) -> dict[str, Any]:
        """Return a dict mapping every column in __columns__ to its current value."""
        return {col: getattr(self, col, None) for col in self.__columns__}

    # ------------------------------------------------------------------
    # Timestamps & PK predicates
    # ------------------------------------------------------------------

    def _apply_insert_timestamps(self) -> None:
        if not self.__auto_timestamps__ or timestamps_skipped():
            return
        now = now_for_format(self.__timestamp_format__)
        if "created_at" in self.__columns__ and getattr(self, "created_at", None) is None:
            setattr(self, "created_at", now)
        if "updated_at" in self.__columns__ and getattr(self, "updated_at", None) is None:
            setattr(self, "updated_at", now)

    def _apply_update_timestamps(self) -> None:
        if not self.__auto_timestamps__ or timestamps_skipped():
            return
        if "updated_at" in self.__columns__:
            setattr(self, "updated_at", now_for_format(self.__timestamp_format__))

    def _pk_where_mods(self) -> tuple[QueryMod, ...]:
        if not self.__primary_keys__:
            raise ValueError(f"{type(self).__name__} has no __primary_keys__ defined")
        dialect = self._get_dialect()
        return tuple(
            qm.where(f"{dialect.quote(pk)} = ?", getattr(self, pk))
            for pk in self.__primary_keys__
        )

    def _new_query(self, *mods: QueryMod, soft_delete_col: Optional[str] = None) -> Query:
        q = Query(
            dialect=self._get_dialect(),
            from_table=self.__table__,
            soft_delete_col=soft_delete_col,
        )
        return q.apply(*mods)

    # ------------------------------------------------------------------
    # Sync CRUD
    # ------------------------------------------------------------------

    def insert(self, conn: Any, columns: Optional[Columns] = None) -> Self:
        """Insert this model into the database and hydrate returned columns."""
        self._run_hook(HookPoint.BEFORE_INSERT, conn)
        self._apply_insert_timestamps()

        all_values = self.to_dict()
        col_spec = columns if columns is not None else infer()
        insert_cols = resolve_insert_columns(
            self.__columns__,
            self.__identity_columns__,
            self.__default_columns__,
            all_values,
            col_spec,
        )
        insert_values = {col: all_values[col] for col in insert_cols}

        dialect = self._get_dialect()
        q = self._new_query()

        if dialect.supports_returning:
            sql, params = q.build_insert(
                self.__table__,
                insert_values,
                returning=self.__columns__,
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            row = exec_fetchone(conn, sql, params)
            if row is not None:
                self._hydrate_from_row(row)
        else:
            sql, params = q.build_insert(
                self.__table__,
                insert_values,
                returning=(),
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            exec_execute(conn, sql, params)
            if len(self.__identity_columns__) == 1:
                id_col = next(iter(self.__identity_columns__))
                if getattr(self, id_col, None) is None and dialect.name == "sqlite":
                    last_row = exec_fetchone(conn, "SELECT last_insert_rowid() AS id", ())
                    last_id = _extract_scalar(last_row, None)
                    if last_id is not None:
                        setattr(self, id_col, last_id)

        self._run_hook(HookPoint.AFTER_INSERT, conn)
        return self

    def update(self, conn: Any, columns: Optional[Columns] = None) -> int:
        """Update this model by primary key and return rows affected."""
        self._run_hook(HookPoint.BEFORE_UPDATE, conn)
        self._apply_update_timestamps()

        col_spec = columns if columns is not None else infer()
        update_cols = resolve_update_columns(
            self.__columns__,
            self.__primary_keys__,
            self.__identity_columns__,
            col_spec,
        )
        if not update_cols:
            self._run_hook(HookPoint.AFTER_UPDATE, conn)
            return 0

        update_values = {col: getattr(self, col, None) for col in update_cols}
        q = self._new_query(*self._pk_where_mods())
        sql, params = q.build_update(
            update_values,
            vector_cols=self.__vector_columns__,
            jsonb_cols=self.__jsonb_columns__,
        )
        affected = exec_execute(conn, sql, params)

        self._run_hook(HookPoint.AFTER_UPDATE, conn)
        return affected

    def upsert(
        self,
        conn: Any,
        *,
        update_on_conflict: bool = True,
        conflict_columns: Optional[Sequence[str]] = None,
        update_columns: Optional[Columns] = None,
        insert_columns: Optional[Columns] = None,
    ) -> Self:
        """Insert or update this model on conflict and hydrate returned columns."""
        self._run_hook(HookPoint.BEFORE_UPSERT, conn)
        self._apply_insert_timestamps()
        self._apply_update_timestamps()

        all_values = self.to_dict()
        ins_spec = insert_columns if insert_columns is not None else infer()
        ins_cols = resolve_insert_columns(
            self.__columns__,
            self.__identity_columns__,
            self.__default_columns__,
            all_values,
            ins_spec,
        )
        insert_values = {col: all_values[col] for col in ins_cols}

        conflict_cols = tuple(conflict_columns) if conflict_columns is not None else self.__primary_keys__
        if update_on_conflict:
            upd_spec = update_columns if update_columns is not None else infer()
            upd_cols = resolve_update_columns(
                self.__columns__,
                conflict_cols,
                self.__identity_columns__,
                upd_spec,
            )
        else:
            upd_cols = []

        dialect = self._get_dialect()
        q = self._new_query()

        sql, params = q.build_upsert(
            self.__table__,
            insert_values,
            conflict_cols=conflict_cols,
            update_cols=upd_cols,
            update_on_conflict=update_on_conflict,
            returning=self.__columns__ if dialect.supports_returning else (),
            vector_cols=self.__vector_columns__,
            jsonb_cols=self.__jsonb_columns__,
        )

        if dialect.supports_returning:
            row = exec_fetchone(conn, sql, params)
            if row is not None:
                self._hydrate_from_row(row)
        else:
            exec_execute(conn, sql, params)

        self._run_hook(HookPoint.AFTER_UPSERT, conn)
        return self

    def delete(self, conn: Any, *, hard_delete: bool = False) -> int:
        """Delete (or soft-delete) this model by primary key and return rows affected."""
        self._run_hook(HookPoint.BEFORE_DELETE, conn)

        if self.__soft_delete_col__ and not hard_delete:
            now = now_for_format(self.__timestamp_format__)
            update_values: dict[str, Any] = {self.__soft_delete_col__: now}
            if (
                self.__auto_timestamps__
                and not timestamps_skipped()
                and "updated_at" in self.__columns__
            ):
                update_values["updated_at"] = now
            q = self._new_query(*self._pk_where_mods())
            sql, params = q.build_update(
                update_values,
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            affected = exec_execute(conn, sql, params)
            setattr(self, self.__soft_delete_col__, now)
            if "updated_at" in update_values:
                setattr(self, "updated_at", now)
        else:
            q = self._new_query(*self._pk_where_mods())
            sql, params = q.build_delete()
            affected = exec_execute(conn, sql, params)

        self._run_hook(HookPoint.AFTER_DELETE, conn)
        return affected

    def reload(self, conn: Any) -> Self:
        """Re-fetch this model from the database by primary key and refresh all fields."""
        mods = list(self._pk_where_mods())
        if self.__soft_delete_col__:
            mods.append(qm.with_deleted())
        q = self._new_query(*mods, soft_delete_col=self.__soft_delete_col__)
        sql, params = q.build_select()
        row = exec_fetchone(conn, sql, params)
        if row is None:
            raise LookupError(f"{type(self).__name__} row not found for reload")
        self._hydrate_from_row(row)
        return self

    # ------------------------------------------------------------------
    # Async CRUD
    # ------------------------------------------------------------------

    async def ainsert(self, conn: Any, columns: Optional[Columns] = None) -> Self:
        """Async version of insert()."""
        await self._arun_hook(HookPoint.BEFORE_INSERT, conn)
        self._apply_insert_timestamps()

        all_values = self.to_dict()
        col_spec = columns if columns is not None else infer()
        insert_cols = resolve_insert_columns(
            self.__columns__,
            self.__identity_columns__,
            self.__default_columns__,
            all_values,
            col_spec,
        )
        insert_values = {col: all_values[col] for col in insert_cols}

        dialect = self._get_dialect()
        q = self._new_query()

        if dialect.supports_returning:
            sql, params = q.build_insert(
                self.__table__,
                insert_values,
                returning=self.__columns__,
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            row = await aexec_fetchone(conn, sql, params)
            if row is not None:
                self._hydrate_from_row(row)
        else:
            sql, params = q.build_insert(
                self.__table__,
                insert_values,
                returning=(),
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            await aexec_execute(conn, sql, params)
            if len(self.__identity_columns__) == 1:
                id_col = next(iter(self.__identity_columns__))
                if getattr(self, id_col, None) is None and dialect.name == "sqlite":
                    last_row = await aexec_fetchone(conn, "SELECT last_insert_rowid() AS id", ())
                    last_id = _extract_scalar(last_row, None)
                    if last_id is not None:
                        setattr(self, id_col, last_id)

        await self._arun_hook(HookPoint.AFTER_INSERT, conn)
        return self

    async def aupdate(self, conn: Any, columns: Optional[Columns] = None) -> int:
        """Async version of update()."""
        await self._arun_hook(HookPoint.BEFORE_UPDATE, conn)
        self._apply_update_timestamps()

        col_spec = columns if columns is not None else infer()
        update_cols = resolve_update_columns(
            self.__columns__,
            self.__primary_keys__,
            self.__identity_columns__,
            col_spec,
        )
        if not update_cols:
            await self._arun_hook(HookPoint.AFTER_UPDATE, conn)
            return 0

        update_values = {col: getattr(self, col, None) for col in update_cols}
        q = self._new_query(*self._pk_where_mods())
        sql, params = q.build_update(
            update_values,
            vector_cols=self.__vector_columns__,
            jsonb_cols=self.__jsonb_columns__,
        )
        affected = await aexec_execute(conn, sql, params)

        await self._arun_hook(HookPoint.AFTER_UPDATE, conn)
        return affected

    async def aupsert(
        self,
        conn: Any,
        *,
        update_on_conflict: bool = True,
        conflict_columns: Optional[Sequence[str]] = None,
        update_columns: Optional[Columns] = None,
        insert_columns: Optional[Columns] = None,
    ) -> Self:
        """Async version of upsert()."""
        await self._arun_hook(HookPoint.BEFORE_UPSERT, conn)
        self._apply_insert_timestamps()
        self._apply_update_timestamps()

        all_values = self.to_dict()
        ins_spec = insert_columns if insert_columns is not None else infer()
        ins_cols = resolve_insert_columns(
            self.__columns__,
            self.__identity_columns__,
            self.__default_columns__,
            all_values,
            ins_spec,
        )
        insert_values = {col: all_values[col] for col in ins_cols}

        conflict_cols = tuple(conflict_columns) if conflict_columns is not None else self.__primary_keys__
        if update_on_conflict:
            upd_spec = update_columns if update_columns is not None else infer()
            upd_cols = resolve_update_columns(
                self.__columns__,
                conflict_cols,
                self.__identity_columns__,
                upd_spec,
            )
        else:
            upd_cols = []

        dialect = self._get_dialect()
        q = self._new_query()

        sql, params = q.build_upsert(
            self.__table__,
            insert_values,
            conflict_cols=conflict_cols,
            update_cols=upd_cols,
            update_on_conflict=update_on_conflict,
            returning=self.__columns__ if dialect.supports_returning else (),
            vector_cols=self.__vector_columns__,
            jsonb_cols=self.__jsonb_columns__,
        )

        if dialect.supports_returning:
            row = await aexec_fetchone(conn, sql, params)
            if row is not None:
                self._hydrate_from_row(row)
        else:
            await aexec_execute(conn, sql, params)

        await self._arun_hook(HookPoint.AFTER_UPSERT, conn)
        return self

    async def adelete(self, conn: Any, *, hard_delete: bool = False) -> int:
        """Async version of delete()."""
        await self._arun_hook(HookPoint.BEFORE_DELETE, conn)

        if self.__soft_delete_col__ and not hard_delete:
            now = now_for_format(self.__timestamp_format__)
            update_values: dict[str, Any] = {self.__soft_delete_col__: now}
            if (
                self.__auto_timestamps__
                and not timestamps_skipped()
                and "updated_at" in self.__columns__
            ):
                update_values["updated_at"] = now
            q = self._new_query(*self._pk_where_mods())
            sql, params = q.build_update(
                update_values,
                vector_cols=self.__vector_columns__,
                jsonb_cols=self.__jsonb_columns__,
            )
            affected = await aexec_execute(conn, sql, params)
            setattr(self, self.__soft_delete_col__, now)
            if "updated_at" in update_values:
                setattr(self, "updated_at", now)
        else:
            q = self._new_query(*self._pk_where_mods())
            sql, params = q.build_delete()
            affected = await aexec_execute(conn, sql, params)

        await self._arun_hook(HookPoint.AFTER_DELETE, conn)
        return affected

    async def areload(self, conn: Any) -> Self:
        """Async version of reload()."""
        mods = list(self._pk_where_mods())
        if self.__soft_delete_col__:
            mods.append(qm.with_deleted())
        q = self._new_query(*mods, soft_delete_col=self.__soft_delete_col__)
        sql, params = q.build_select()
        row = await aexec_fetchone(conn, sql, params)
        if row is None:
            raise LookupError(f"{type(self).__name__} row not found for reload")
        self._hydrate_from_row(row)
        return self

    # ------------------------------------------------------------------
    # Class-level query & find entrypoints
    # ------------------------------------------------------------------

    @classmethod
    def query(cls, *mods: QueryMod) -> ModelQuery[Self]:
        """Start a typed ModelQuery for this model class."""
        return ModelQuery(cls, mods)

    @classmethod
    def find(
        cls,
        conn: Any,
        *pk_values: Any,
        mods: Sequence[QueryMod] = (),
    ) -> Optional[Self]:
        """Find a single row by primary key value(s)."""
        if len(pk_values) != len(cls.__primary_keys__):
            raise ValueError(
                f"{cls.__name__}.find() expects {len(cls.__primary_keys__)} PK value(s), "
                f"got {len(pk_values)}"
            )
        dialect = cls._get_dialect()
        pk_mods = tuple(
            qm.where(f"{dialect.quote(pk)} = ?", val)
            for pk, val in zip(cls.__primary_keys__, pk_values)
        )
        return cls.query(*pk_mods, *mods).one(conn)

    @classmethod
    async def afind(
        cls,
        conn: Any,
        *pk_values: Any,
        mods: Sequence[QueryMod] = (),
    ) -> Optional[Self]:
        """Async version of find()."""
        if len(pk_values) != len(cls.__primary_keys__):
            raise ValueError(
                f"{cls.__name__}.afind() expects {len(cls.__primary_keys__)} PK value(s), "
                f"got {len(pk_values)}"
            )
        dialect = cls._get_dialect()
        pk_mods = tuple(
            qm.where(f"{dialect.quote(pk)} = ?", val)
            for pk, val in zip(cls.__primary_keys__, pk_values)
        )
        return await cls.query(*pk_mods, *mods).aone(conn)

    # ------------------------------------------------------------------
    # Bulk insert, COPY, and PostgreSQL MERGE
    # ------------------------------------------------------------------

    @classmethod
    def bulk_insert(
        cls,
        conn: Executor,
        objs: Sequence[Self],
        *,
        columns: Optional[Columns] = None,
        on_conflict_do_nothing: bool = False,
    ) -> list[Self]:
        """Insert multiple model instances in a single multi-row INSERT statement."""
        if not objs:
            return []

        for obj in objs:
            obj._apply_insert_timestamps()

        col_spec = columns if columns is not None else infer()
        insert_cols = resolve_insert_columns(
            cls.__columns__,
            cls.__identity_columns__,
            cls.__default_columns__,
            objs[0].to_dict(),
            col_spec,
        )
        row_tuples = [
            tuple(getattr(obj, col, None) for col in insert_cols) for obj in objs
        ]

        dialect = cls._get_dialect()
        q = Query(dialect=dialect, from_table=cls.__table__)
        sql, params = q.build_bulk_insert(
            cls.__table__,
            insert_cols,
            row_tuples,
            returning=cls.__columns__ if dialect.supports_returning else (),
            on_conflict_do_nothing=on_conflict_do_nothing,
            vector_cols=cls.__vector_columns__,
            jsonb_cols=cls.__jsonb_columns__,
        )

        if dialect.supports_returning:
            rows = exec_fetchall(conn, sql, params)
            if len(rows) == len(objs):
                for obj, row in zip(objs, rows, strict=True):
                    obj._hydrate_from_row(row)
                return list(objs)
            return [cls.from_row(row) for row in rows]

        exec_execute(conn, sql, params)
        return list(objs)

    @classmethod
    async def abulk_insert(
        cls,
        conn: AsyncExecutor,
        objs: Sequence[Self],
        *,
        columns: Optional[Columns] = None,
        on_conflict_do_nothing: bool = False,
    ) -> list[Self]:
        """Async version of bulk_insert()."""
        if not objs:
            return []

        for obj in objs:
            obj._apply_insert_timestamps()

        col_spec = columns if columns is not None else infer()
        insert_cols = resolve_insert_columns(
            cls.__columns__,
            cls.__identity_columns__,
            cls.__default_columns__,
            objs[0].to_dict(),
            col_spec,
        )
        row_tuples = [
            tuple(getattr(obj, col, None) for col in insert_cols) for obj in objs
        ]

        dialect = cls._get_dialect()
        q = Query(dialect=dialect, from_table=cls.__table__)
        sql, params = q.build_bulk_insert(
            cls.__table__,
            insert_cols,
            row_tuples,
            returning=cls.__columns__ if dialect.supports_returning else (),
            on_conflict_do_nothing=on_conflict_do_nothing,
            vector_cols=cls.__vector_columns__,
            jsonb_cols=cls.__jsonb_columns__,
        )

        if dialect.supports_returning:
            rows = await aexec_fetchall(conn, sql, params)
            if len(rows) == len(objs):
                for obj, row in zip(objs, rows, strict=True):
                    obj._hydrate_from_row(row)
                return list(objs)
            return [cls.from_row(row) for row in rows]

        await aexec_execute(conn, sql, params)
        return list(objs)

    @classmethod
    def copy_insert(
        cls,
        conn: Any,
        objs: Sequence[Self],
        *,
        columns: Optional[Columns] = None,
    ) -> int:
        """Bulk-load models via PostgreSQL ``COPY ... FROM STDIN``."""
        if not objs:
            return 0

        for obj in objs:
            obj._apply_insert_timestamps()

        col_spec = columns if columns is not None else infer()
        insert_cols = resolve_insert_columns(
            cls.__columns__,
            cls.__identity_columns__,
            cls.__default_columns__,
            objs[0].to_dict(),
            col_spec,
        )
        row_tuples = [
            tuple(getattr(obj, col, None) for col in insert_cols) for obj in objs
        ]
        return copy_insert_rows(conn, cls.__table__, insert_cols, row_tuples)

    @classmethod
    def merge(
        cls,
        conn: Executor,
        obj: Self,
        *,
        match_columns: Sequence[str],
        update_columns: Optional[Columns] = None,
        insert_columns: Optional[Columns] = None,
    ) -> int:
        """Execute a PostgreSQL 16/17 native ``MERGE INTO`` for a single model."""
        obj._apply_insert_timestamps()
        obj._apply_update_timestamps()

        all_values = obj.to_dict()
        ins_spec = insert_columns if insert_columns is not None else infer()
        ins_cols = resolve_insert_columns(
            cls.__columns__,
            cls.__identity_columns__,
            cls.__default_columns__,
            all_values,
            ins_spec,
        )
        match_cols = tuple(match_columns)
        upd_spec = update_columns if update_columns is not None else infer()
        upd_cols = resolve_update_columns(
            cls.__columns__,
            match_cols,
            cls.__identity_columns__,
            upd_spec,
        )

        if insert_columns is None:
            ins_cols = [c for c in ins_cols if all_values.get(c) is not None or c in match_cols]

        needed: list[str] = []
        seen: set[str] = set()
        for col in (*match_cols, *ins_cols, *upd_cols):
            if col not in seen:
                seen.add(col)
                needed.append(col)
        merge_values = {col: all_values.get(col) for col in needed}

        q = Query(dialect=cls._get_dialect(), from_table=cls.__table__)
        sql, params = q.build_merge(
            cls.__table__,
            merge_values,
            match_cols=match_cols,
            update_cols=upd_cols,
            insert_cols=ins_cols,
            vector_cols=cls.__vector_columns__,
            jsonb_cols=cls.__jsonb_columns__,
        )
        return exec_execute(conn, sql, params)

    @classmethod
    async def amerge(
        cls,
        conn: AsyncExecutor,
        obj: Self,
        *,
        match_columns: Sequence[str],
        update_columns: Optional[Columns] = None,
        insert_columns: Optional[Columns] = None,
    ) -> int:
        """Async version of merge()."""
        obj._apply_insert_timestamps()
        obj._apply_update_timestamps()

        all_values = obj.to_dict()
        ins_spec = insert_columns if insert_columns is not None else infer()
        ins_cols = resolve_insert_columns(
            cls.__columns__,
            cls.__identity_columns__,
            cls.__default_columns__,
            all_values,
            ins_spec,
        )
        match_cols = tuple(match_columns)
        upd_spec = update_columns if update_columns is not None else infer()
        upd_cols = resolve_update_columns(
            cls.__columns__,
            match_cols,
            cls.__identity_columns__,
            upd_spec,
        )

        if insert_columns is None:
            ins_cols = [c for c in ins_cols if all_values.get(c) is not None or c in match_cols]

        needed: list[str] = []
        seen: set[str] = set()
        for col in (*match_cols, *ins_cols, *upd_cols):
            if col not in seen:
                seen.add(col)
                needed.append(col)
        merge_values = {col: all_values.get(col) for col in needed}

        q = Query(dialect=cls._get_dialect(), from_table=cls.__table__)
        sql, params = q.build_merge(
            cls.__table__,
            merge_values,
            match_cols=match_cols,
            update_cols=upd_cols,
            insert_cols=ins_cols,
            vector_cols=cls.__vector_columns__,
            jsonb_cols=cls.__jsonb_columns__,
        )
        return await aexec_execute(conn, sql, params)


class ModelQuery(Generic[ModelT]):
    """Typed query builder & finisher bound to a BaseModel subclass."""

    def __init__(self, model_cls: type[ModelT], mods: Sequence[QueryMod] = ()) -> None:
        self.model_cls: type[ModelT] = model_cls
        self.mods: tuple[QueryMod, ...] = tuple(mods)

    def _build_query(self, *extra_mods: QueryMod) -> Query:
        q = Query(
            dialect=self.model_cls._get_dialect(),
            from_table=self.model_cls.__table__,
            soft_delete_col=self.model_cls.__soft_delete_col__,
        )
        return q.apply(*self.mods, *extra_mods)

    def _run_before_select(self, conn: Any) -> None:
        if self.model_cls._should_run_hooks():
            self.model_cls.hooks.run(self.model_cls, HookPoint.BEFORE_SELECT, conn, None)

    async def _arun_before_select(self, conn: Any) -> None:
        if self.model_cls._should_run_hooks():
            await self.model_cls.hooks.arun(self.model_cls, HookPoint.BEFORE_SELECT, conn, None)

    # ------------------------------------------------------------------
    # Sync finishers
    # ------------------------------------------------------------------

    def all(self, conn: Any) -> list[ModelT]:
        """Execute SELECT and return all matching model instances."""
        self._run_before_select(conn)
        q = self._build_query()
        sql, params = q.build_select()
        rows = exec_fetchall(conn, sql, params)
        models = [self.model_cls.from_row(row) for row in rows]
        if models and q.loads:
            execute_eager_loads(conn, self.model_cls, models, q.loads)
        return models

    def one(self, conn: Any) -> Optional[ModelT]:
        """Execute SELECT LIMIT 1 and return the first model or None."""
        self._run_before_select(conn)
        q = self._build_query(qm.limit(1))
        sql, params = q.build_select()
        row = exec_fetchone(conn, sql, params)
        if row is None:
            return None
        model = self.model_cls.from_row(row)
        if q.loads:
            execute_eager_loads(conn, self.model_cls, [model], q.loads)
        return model

    def count(self, conn: Any) -> int:
        """Return the number of matching rows."""
        q = self._build_query()
        sql, params = q.build_count()
        row = exec_fetchone(conn, sql, params)
        return int(_extract_scalar(row, 0) or 0)

    def exists(self, conn: Any) -> bool:
        """Return True if at least one matching row exists."""
        q = self._build_query()
        sql, params = q.build_exists()
        row = exec_fetchone(conn, sql, params)
        return bool(_extract_scalar(row, False))

    def update_all(self, conn: Any, values: M) -> int:
        """Bulk-update all matching rows and return rows affected."""
        if not values:
            return 0
        q = self._build_query()
        sql, params = q.build_update(
            values,
            vector_cols=self.model_cls.__vector_columns__,
            jsonb_cols=self.model_cls.__jsonb_columns__,
        )
        return exec_execute(conn, sql, params)

    def delete_all(self, conn: Any, *, hard_delete: bool = False) -> int:
        """Bulk-delete (or soft-delete) all matching rows and return rows affected."""
        if self.model_cls.__soft_delete_col__ and not hard_delete:
            now = now_for_format(self.model_cls.__timestamp_format__)
            return self.update_all(conn, {self.model_cls.__soft_delete_col__: now})
        extra = (qm.with_deleted(),) if (hard_delete and self.model_cls.__soft_delete_col__) else ()
        q = self._build_query(*extra)
        sql, params = q.build_delete()
        return exec_execute(conn, sql, params)

    def bind(self, conn: Any, dto_cls: type[T]) -> list[T]:
        """Execute SELECT and hydrate each row into an arbitrary DTO class."""
        self._run_before_select(conn)
        q = self._build_query()
        sql, params = q.build_select()
        rows = exec_fetchall(conn, sql, params)
        return [_bind_row(dto_cls, row) for row in rows]

    # ------------------------------------------------------------------
    # Async finishers
    # ------------------------------------------------------------------

    async def aall(self, conn: Any) -> list[ModelT]:
        """Async version of all()."""
        await self._arun_before_select(conn)
        q = self._build_query()
        sql, params = q.build_select()
        rows = await aexec_fetchall(conn, sql, params)
        models = [self.model_cls.from_row(row) for row in rows]
        if models and q.loads:
            await aexecute_eager_loads(conn, self.model_cls, models, q.loads)
        return models

    async def aone(self, conn: Any) -> Optional[ModelT]:
        """Async version of one()."""
        await self._arun_before_select(conn)
        q = self._build_query(qm.limit(1))
        sql, params = q.build_select()
        row = await aexec_fetchone(conn, sql, params)
        if row is None:
            return None
        model = self.model_cls.from_row(row)
        if q.loads:
            await aexecute_eager_loads(conn, self.model_cls, [model], q.loads)
        return model

    async def acount(self, conn: Any) -> int:
        """Async version of count()."""
        q = self._build_query()
        sql, params = q.build_count()
        row = await aexec_fetchone(conn, sql, params)
        return int(_extract_scalar(row, 0) or 0)

    async def aexists(self, conn: Any) -> bool:
        """Async version of exists()."""
        q = self._build_query()
        sql, params = q.build_exists()
        row = await aexec_fetchone(conn, sql, params)
        return bool(_extract_scalar(row, False))

    async def aupdate_all(self, conn: Any, values: M) -> int:
        """Async version of update_all()."""
        if not values:
            return 0
        q = self._build_query()
        sql, params = q.build_update(
            values,
            vector_cols=self.model_cls.__vector_columns__,
            jsonb_cols=self.model_cls.__jsonb_columns__,
        )
        return await aexec_execute(conn, sql, params)

    async def adelete_all(self, conn: Any, *, hard_delete: bool = False) -> int:
        """Async version of delete_all()."""
        if self.model_cls.__soft_delete_col__ and not hard_delete:
            now = now_for_format(self.model_cls.__timestamp_format__)
            return await self.aupdate_all(conn, {self.model_cls.__soft_delete_col__: now})
        extra = (qm.with_deleted(),) if (hard_delete and self.model_cls.__soft_delete_col__) else ()
        q = self._build_query(*extra)
        sql, params = q.build_delete()
        return await aexec_execute(conn, sql, params)

    async def abind(self, conn: Any, dto_cls: type[T]) -> list[T]:
        """Async version of bind()."""
        await self._arun_before_select(conn)
        q = self._build_query()
        sql, params = q.build_select()
        rows = await aexec_fetchall(conn, sql, params)
        return [_bind_row(dto_cls, row) for row in rows]
