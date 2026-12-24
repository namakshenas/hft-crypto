"""asyncpg pool, schema bootstrap and the queries the app needs (plain SQL, no ORM)."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit

import asyncpg

from .adapters.base import Quote, Trade
from .config import BACKEND_DIR
from .mm import Fill

log = logging.getLogger(__name__)

SCHEMA_PATH = BACKEND_DIR / "schema.sql"
SCHEMA_LOCK_ID = 7_400_131  # advisory lock so two workers never apply the schema at once

FILL_COLUMNS = [
    "ts", "exchange", "symbol", "side", "price", "qty", "notional_tmn", "fee_tmn", "liquidity", "reason",
    "realized_tmn", "inv_qty_after", "inv_cost_after",
]


class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool: asyncpg.Pool | None = None

    async def connect(self, retries: int = 30, delay: float = 2.0) -> None:
        last: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=10, command_timeout=30)
                break
            except asyncpg.InvalidCatalogNameError:
                # The app's database (arb_usdt) does not exist on its first start.
                await self.create_database()
            except (OSError, asyncpg.PostgresError) as exc:
                last = exc
                log.warning("Database not ready (attempt %d/%d): %s", attempt, retries, exc)
                await asyncio.sleep(delay)
        else:
            raise RuntimeError(f"Could not connect to the database: {last}")
        await self.apply_schema()

    async def create_database(self) -> None:
        """Create this DSN's database on the same server (asked from its `postgres` database).
        Nothing else is touched."""
        name = urlsplit(self.dsn).path.lstrip("/")
        if not re.fullmatch(r"[A-Za-z0-9_]+", name):
            raise RuntimeError(f"Database name {name!r} can't be created automatically")
        con = await asyncpg.connect(self.dsn, database="postgres")
        try:
            if not await con.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
                await con.execute(f'CREATE DATABASE "{name}"')
                log.info("Created database %s", name)
        except asyncpg.DuplicateDatabaseError:
            pass
        finally:
            await con.close()

    async def apply_schema(self) -> None:
        sql = SCHEMA_PATH.read_text(encoding="utf-8")
        async with self.pool.acquire() as con:
            await con.execute("SELECT pg_advisory_lock($1)", SCHEMA_LOCK_ID)
            try:
                await con.execute(sql)
            finally:
                await con.execute("SELECT pg_advisory_unlock($1)", SCHEMA_LOCK_ID)
        log.info("Schema applied from %s", SCHEMA_PATH.name)

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    async def ping(self) -> bool:
        try:
            async with self.pool.acquire() as con:
                return await con.fetchval("SELECT 1") == 1
        except Exception:
            return False

    # ---- market data
    async def insert_quotes(self, rows: list[tuple[Quote, Decimal | None]]) -> None:
        """(quote, order-book imbalance) pairs."""
        if not rows:
            return
        records = [(q.ts, q.exchange, q.symbol, q.quote_ccy, q.bid, q.ask, q.bid_qty, q.ask_qty, q.exchange_ts, imb)
                   for q, imb in rows]
        async with self.pool.acquire() as con:
            await con.copy_records_to_table(
                "quotes", records=records,
                columns=["ts", "exchange", "symbol", "quote_ccy", "bid", "ask", "bid_qty", "ask_qty", "exchange_ts",
                         "imbalance"],
            )

    async def insert_market_trades(self, trades: list[Trade], received_at: datetime) -> None:
        if not trades:
            return
        records = [(t.ts or received_at, received_at, t.exchange, t.symbol, t.price, t.qty, t.key) for t in trades]
        async with self.pool.acquire() as con:
            await con.copy_records_to_table(
                "market_trades", records=records,
                columns=["ts", "received_at", "exchange", "symbol", "price", "qty", "trade_key"],
            )

    # ---- paper store (see mm.Store)
    async def insert_fill(self, fill: Fill) -> int:
        cols = ", ".join(FILL_COLUMNS)
        params = ", ".join(f"${i}" for i in range(1, len(FILL_COLUMNS) + 1))
        async with self.pool.acquire() as con:
            return await con.fetchval(f"INSERT INTO mm_fills ({cols}) VALUES ({params}) RETURNING id",
                                      *[getattr(fill, c) for c in FILL_COLUMNS])

    async def load_fills(self) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch(f"SELECT id, {', '.join(FILL_COLUMNS)} FROM mm_fills ORDER BY id")
        return [dict(r) for r in rows]

    async def load_bids(self, hours: Decimal) -> list[tuple[datetime, str, str, Decimal]]:
        """The best bid of every stored book of the last `hours`, oldest first (the steady-bid
        check is rebuilt from them at startup)."""
        async with self.pool.acquire() as con:
            rows = await con.fetch("SELECT ts, exchange, symbol, bid FROM quotes"
                                   " WHERE ts > now() - make_interval(secs => $1) ORDER BY ts",
                                   float(hours) * 3600)
        return [(r["ts"], r["exchange"], r["symbol"], r["bid"]) for r in rows]

    async def insert_snapshot(self, ts: datetime, equity: Decimal, realized: Decimal, unrealized: Decimal,
                              fees: Decimal, inventory: Decimal) -> None:
        async with self.pool.acquire() as con:
            await con.execute(
                "INSERT INTO equity_snapshots (ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn)"
                " VALUES ($1, $2, $3, $4, $5, $6)",
                ts, equity, realized, unrealized, fees, inventory,
            )

    async def load_pnl(self, since: datetime, bucket_minutes: int) -> list[tuple[datetime, Decimal]]:
        """The last profit (realized + unrealized) of every `bucket_minutes` bucket from `since`
        on, oldest first. The profit, not the stored equity: the equity also holds the capital
        of then, which changes when an exchange is removed (see performance.py)."""
        async with self.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT time_bucket($1::interval, ts) AS bucket, last(realized_tmn + unrealized_tmn, ts) AS pnl"
                " FROM equity_snapshots WHERE ts >= $2 GROUP BY bucket ORDER BY bucket",
                timedelta(minutes=bucket_minutes), since,
            )
        return [(r["bucket"], r["pnl"]) for r in rows]

    async def load_exposure(self, since: datetime) -> tuple[Decimal, Decimal] | None:
        """(average, highest) coin held at cost over the ticks from `since` on."""
        async with self.pool.acquire() as con:
            row = await con.fetchrow(
                "SELECT avg(used_margin_tmn) AS avg_held, max(used_margin_tmn) AS max_held"
                " FROM equity_snapshots WHERE ts >= $1",
                since,
            )
        return (row["avg_held"], row["max_held"]) if row and row["avg_held"] is not None else None

    async def reset(self) -> None:
        """Delete all paper-trading data (fills + equity snapshots). Market data is kept."""
        async with self.pool.acquire() as con:
            async with con.transaction():
                await con.execute("TRUNCATE mm_fills RESTART IDENTITY")
                await con.execute("TRUNCATE equity_snapshots")


__all__ = ["Database"]
