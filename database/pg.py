"""Thin aiosqlite-style facade over psycopg3 so repositories keep their SQL.

SQLite dialect bits used by the repositories (``?`` placeholders,
``INSERT OR IGNORE``, ``CURRENT_TIMESTAMP``, ``rowid``, ``lastrowid``,
``cursor.rowcount``) are translated to PostgreSQL on the fly.
"""

from __future__ import annotations

import re
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Sequence

import psycopg
from psycopg.adapt import Loader
from psycopg.errors import IntegrityError  # noqa: F401  (re-exported)
from psycopg_pool import AsyncConnectionPool

TS_NOW_SQL = "to_char(now() AT TIME ZONE 'utc', 'YYYY-MM-DD HH24:MI:SS')"
TX_ADVISORY_LOCK_KEY = 727274

# Tables whose INSERTs must expose ``cursor.lastrowid`` through ``id``.
_RETURNING_ID_TABLES = frozenset(
    {
        "products",
        "audit_logs",
        "contests",
        "support_tickets",
        "support_ticket_messages",
    }
)

_INSERT_TABLE_RE = re.compile(r"^\s*INSERT\s+(?:OR\s+\w+\s+)?INTO\s+(\w+)", re.I)
_TODAY_RE = re.compile(
    r"DATE\(\s*created_at\s*,\s*'localtime'\s*\)\s*=\s*DATE\(\s*'now'\s*,\s*'localtime'\s*\)",
    re.I,
)
_ROWID_RE = re.compile(r"\browid\b", re.I)
_SCALAR_MAX_RE = re.compile(r"\bMAX\(\s*0\s*,", re.I)


class Row(dict):
    """dict row that also supports positional access like sqlite3.Row."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _row_factory(cursor: Any):
    names = [col.name for col in cursor.description or []]

    def make(values: Sequence[Any]) -> Row:
        return Row(zip(names, values))

    return make


class _NumericAsFloat(Loader):
    def load(self, data: Any) -> float:
        return float(bytes(data))


def _convert_placeholders(sql: str) -> str:
    out: list[str] = []
    in_quote = False
    for ch in sql:
        if ch == "'":
            in_quote = not in_quote
            out.append(ch)
        elif ch == "%":
            out.append("%%")
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


def translate_sql(sql: str, has_params: bool) -> tuple[str, bool]:
    """Return (postgres_sql, wants_returning_id)."""
    text = sql.strip().rstrip(";")
    ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO", text, re.I))
    if ignore:
        text = re.sub(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", text, flags=re.I)
        if not re.search(r"ON\s+CONFLICT", text, re.I):
            text += " ON CONFLICT DO NOTHING"
    text = _TODAY_RE.sub(
        "((created_at::timestamp AT TIME ZONE 'UTC') AT TIME ZONE 'Asia/Tashkent')::date"
        " = (now() AT TIME ZONE 'Asia/Tashkent')::date",
        text,
    )
    text = re.sub(r"\bCURRENT_TIMESTAMP\b", TS_NOW_SQL, text, flags=re.I)
    text = _ROWID_RE.sub("id", text)
    text = _SCALAR_MAX_RE.sub("GREATEST(0,", text)
    if has_params:
        text = _convert_placeholders(text)

    wants_returning = False
    match = _INSERT_TABLE_RE.match(text)
    if (
        match
        and match.group(1).lower() in _RETURNING_ID_TABLES
        and "RETURNING" not in text.upper()
    ):
        text += " RETURNING id"
        wants_returning = True
    return text, wants_returning


class PgCursor:
    def __init__(
        self, rows: list[Row], rowcount: int, lastrowid: int | None = None
    ) -> None:
        self._rows = rows
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    async def fetchone(self) -> Row | None:
        return self._rows[0] if self._rows else None

    async def fetchall(self) -> list[Row]:
        return list(self._rows)


async def _run(
    conn: psycopg.AsyncConnection, sql: str, params: Sequence[Any] | None
) -> PgCursor:
    has_params = params is not None
    text, wants_returning = translate_sql(sql, has_params)
    cur = await conn.execute(text, tuple(params) if has_params else None)
    rows: list[Row] = []
    if cur.description:
        rows = list(await cur.fetchall())
    lastrowid = None
    if wants_returning and rows:
        lastrowid = int(rows[0]["id"])
    return PgCursor(rows, cur.rowcount, lastrowid)


class PgConnection:
    """Autocommit facade: each statement borrows a pooled connection."""

    def __init__(self, pool: AsyncConnectionPool) -> None:
        self._pool = pool

    async def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        async with self._pool.connection() as conn:
            return await _run(conn, sql, params)

    async def executemany(self, sql: str, seq: Sequence[Sequence[Any]]) -> None:
        async with self._pool.connection() as conn:
            for params in seq:
                await _run(conn, sql, params)

    async def executescript(self, script: str) -> None:
        async with self._pool.connection() as conn:
            for statement in script.split(";"):
                if statement.strip():
                    await _run(conn, statement, None)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class PgTransaction:
    """Dedicated connection inside an explicit transaction.

    ``commit()`` ends the current transaction and opens a new one, so code
    written for sqlite keeps working; leaving the context rolls back anything
    still open.
    """

    def __init__(self, conn: psycopg.AsyncConnection) -> None:
        self._conn = conn

    async def begin(self) -> None:
        await self._conn.execute("BEGIN")
        await self._conn.execute(
            "SELECT pg_advisory_xact_lock(%s)", (TX_ADVISORY_LOCK_KEY,)
        )

    async def execute(self, sql: str, params: Sequence[Any] | None = None) -> PgCursor:
        return await _run(self._conn, sql, params)

    async def executemany(self, sql: str, seq: Sequence[Sequence[Any]]) -> None:
        for params in seq:
            await _run(self._conn, sql, params)

    async def commit(self) -> None:
        await self._conn.execute("COMMIT")
        await self.begin()

    async def rollback(self) -> None:
        await self._conn.execute("ROLLBACK")
        await self.begin()

    async def finish(self) -> None:
        await self._conn.execute("ROLLBACK")


async def _configure(conn: psycopg.AsyncConnection) -> None:
    conn.adapters.register_loader("numeric", _NumericAsFloat)


def create_pool(dsn: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        dsn,
        min_size=1,
        max_size=5,
        open=False,
        configure=_configure,
        check=AsyncConnectionPool.check_connection,
        kwargs={
            "autocommit": True,
            "prepare_threshold": None,
            "row_factory": _row_factory,
        },
    )


@asynccontextmanager
async def open_transaction(pool: AsyncConnectionPool) -> AsyncIterator[PgTransaction]:
    async with pool.connection() as conn:
        tx = PgTransaction(conn)
        await tx.begin()
        try:
            yield tx
        finally:
            await tx.finish()
