"""asyncpg pool, schema bootstrap and the queries the app needs (plain SQL, no ORM)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from decimal import Decimal

import asyncpg

from .adapters.base import Quote
from .config import BACKEND_DIR
from .opportunities import Opportunity
from .paper import Position

log = logging.getLogger(__name__)

SCHEMA_PATH = BACKEND_DIR / "schema.sql"
SCHEMA_LOCK_ID = 7_400_131  # advisory lock so two workers never apply the schema at once

POSITION_COLUMNS = [
    "symbol", "long_exchange", "short_exchange", "leverage", "margin_tmn", "long_margin", "short_margin",
    "long_notional", "short_notional", "long_qty", "short_qty", "entry_long_price", "entry_short_price",
    "entry_spread_pct", "entry_net_pct", "entry_zscore", "open_fee_long", "open_fee_short",
    "long_liq_price", "short_liq_price", "status", "opened_at",
]
CLOSE_COLUMNS = [
    "exit_long_price", "exit_short_price", "exit_spread_pct", "close_fee_long", "close_fee_short",
    "pnl_long", "pnl_short", "fees_tmn", "pnl_tmn", "status", "close_reason", "closed_at",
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
            except (OSError, asyncpg.PostgresError) as exc:
                last = exc
                log.warning("Database not ready (attempt %d/%d): %s", attempt, retries, exc)
                await asyncio.sleep(delay)
        else:
            raise RuntimeError(f"Could not connect to the database: {last}")
        await self.apply_schema()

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
    async def insert_quotes(self, quotes: list[Quote]) -> None:
        if not quotes:
            return
        records = [(q.ts, q.exchange, q.symbol, q.quote_ccy, q.bid, q.ask, q.bid_qty, q.ask_qty, q.exchange_ts)
                   for q in quotes]
        async with self.pool.acquire() as con:
            await con.copy_records_to_table(
                "quotes", records=records,
                columns=["ts", "exchange", "symbol", "quote_ccy", "bid", "ask", "bid_qty", "ask_qty", "exchange_ts"],
            )

    async def insert_opportunities(self, ts: datetime, opps: list[Opportunity]) -> None:
        if not opps:
            return
        records = [(ts, o.symbol, o.buy_exchange, o.sell_exchange, o.buy_ask, o.sell_bid, o.gross_pct, o.net_pct)
                   for o in opps]
        async with self.pool.acquire() as con:
            await con.copy_records_to_table(
                "opportunities", records=records,
                columns=["ts", "symbol", "buy_exchange", "sell_exchange", "buy_ask", "sell_bid", "gross_pct", "net_pct"],
            )

    # ---- paper store (see paper.Store)
    async def insert_position(self, pos: Position) -> int:
        cols = ", ".join(POSITION_COLUMNS)
        params = ", ".join(f"${i}" for i in range(1, len(POSITION_COLUMNS) + 1))
        values = [getattr(pos, c) for c in POSITION_COLUMNS]
        async with self.pool.acquire() as con:
            return await con.fetchval(f"INSERT INTO positions ({cols}) VALUES ({params}) RETURNING id", *values)

    async def close_position(self, pos: Position) -> None:
        sets = ", ".join(f"{c} = ${i}" for i, c in enumerate(CLOSE_COLUMNS, start=1))
        values = [getattr(pos, c) for c in CLOSE_COLUMNS]
        async with self.pool.acquire() as con:
            await con.execute(f"UPDATE positions SET {sets} WHERE id = ${len(CLOSE_COLUMNS) + 1}", *values, pos.id)

    async def insert_snapshot(self, ts: datetime, equity: Decimal, realized: Decimal, unrealized: Decimal,
                              fees: Decimal, used_margin: Decimal) -> None:
        async with self.pool.acquire() as con:
            await con.execute(
                "INSERT INTO equity_snapshots (ts, equity_tmn, realized_tmn, unrealized_tmn, fees_tmn, used_margin_tmn)"
                " VALUES ($1, $2, $3, $4, $5, $6)",
                ts, equity, realized, unrealized, fees, used_margin,
            )

    async def load_open_positions(self) -> list[Position]:
        cols = ["id"] + POSITION_COLUMNS
        async with self.pool.acquire() as con:
            rows = await con.fetch(f"SELECT {', '.join(cols)} FROM positions WHERE status = 'open' ORDER BY opened_at")
        return [Position(**dict(r)) for r in rows]

    async def load_closed_summary(self) -> dict:
        async with self.pool.acquire() as con:
            row = await con.fetchrow(
                """SELECT COALESCE(SUM(pnl_tmn), 0) AS realized, COALESCE(SUM(fees_tmn), 0) AS fees,
                          COUNT(*) AS count, COUNT(*) FILTER (WHERE pnl_tmn > 0) AS wins,
                          MIN(opened_at) AS first_opened_at
                   FROM positions WHERE status = 'closed'"""
            )
            legs = await con.fetch(
                """SELECT exchange, SUM(pnl) AS pnl FROM (
                       SELECT long_exchange AS exchange, pnl_long AS pnl FROM positions WHERE status = 'closed'
                       UNION ALL
                       SELECT short_exchange, pnl_short FROM positions WHERE status = 'closed'
                   ) t GROUP BY exchange"""
            )
        out = dict(row)
        out["ex_realized"] = {r["exchange"]: r["pnl"] for r in legs}
        return out

    async def load_local_quotes_since(self, since, exchanges: list[str]) -> list:
        """Stored quotes of the given exchanges since `since`, oldest first (for z-score warm-up)."""
        async with self.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT ts, exchange, symbol, quote_ccy, bid, ask, bid_qty, ask_qty FROM quotes "
                "WHERE ts >= $1 AND exchange = ANY($2::text[]) ORDER BY ts", since, exchanges,
            )
        return [Quote(exchange=r["exchange"], symbol=r["symbol"], quote_ccy=r["quote_ccy"], bid=r["bid"],
                      ask=r["ask"], bid_qty=r["bid_qty"], ask_qty=r["ask_qty"], ts=r["ts"]) for r in rows]

    async def reset(self) -> None:
        """Delete all paper-trading data (positions + equity snapshots). Market data is kept."""
        async with self.pool.acquire() as con:
            async with con.transaction():
                await con.execute("TRUNCATE positions RESTART IDENTITY")
                await con.execute("TRUNCATE equity_snapshots")

    async def load_recent_closed(self, limit: int) -> list[dict]:
        async with self.pool.acquire() as con:
            rows = await con.fetch(
                "SELECT * FROM positions WHERE status = 'closed' ORDER BY closed_at DESC LIMIT $1", limit
            )
        return [dict(r) for r in rows]


__all__ = ["Database"]
