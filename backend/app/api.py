"""FastAPI app: REST + SSE. Every route except /api/auth/* and /api/health needs a session."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .adapters import available_local_exchanges
from .auth import (COOKIE_NAME, RateLimiter, SessionGuard, check_credentials, client_ip, is_https,
                   random_secret, sign_token, verify_token)
from .collector import Collector, Hub, dumps, to_jsonable
from .config import load_settings
from .db import Database
from .export import clamp_offset, fills_filename, fills_xlsx
from .performance import performance
from .book import HUNDRED

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
# One INFO line per HTTP request (~90 every 10 s) is noise; errors still surface as adapter warnings.
logging.getLogger("httpx").setLevel(os.getenv("HTTP_LOG_LEVEL", "WARNING"))

settings = load_settings()
if len(settings.session_secret) < 32:
    log.warning("SESSION_SECRET missing or shorter than 32 chars: using a random one (sessions reset on restart)")
    SESSION_SECRET = random_secret()
else:
    SESSION_SECRET = settings.session_secret
if settings.admin_password == "change-me":
    log.warning("ADMIN_PASSWORD is the default 'change-me'. Set a real one in .env for anything but local dev.")

hub = Hub()
state: dict = {"db": None, "collector": None}
login_limiter = RateLimiter(limit=5, window=60)          # per client IP (spec)
# The per-IP key comes from X-Forwarded-For, which a client can set itself when it talks to
# Next.js directly, so also cap attempts across all IPs to keep brute force pointless.
login_global_limiter = RateLimiter(limit=20, window=60)
require_session = SessionGuard(lambda: SESSION_SECRET)


def fee_report(s, exchanges: list[str]) -> list[dict]:
    """Per exchange: a round trip of two maker fills (buy + sell), and the captured gap a market
    needs before it is quoted (round trip + min_edge_pct)."""
    rows = []
    for ex in exchanges:
        rt = 2 * s.maker_fee(ex) * HUNDRED
        rows.append({"exchange": ex, "round_trip_fee_pct": rt, "gap_needed_pct": rt + s.mm.min_edge_pct,
                     "taker_fee_pct": s.taker_fee(ex) * HUNDRED})
    return rows


def validate_fees() -> None:
    """Startup check: quotes only go out when the captured gap pays both maker fills."""
    locals_ = available_local_exchanges(settings)
    for name in locals_:
        if settings.maker_fee(name) <= 0:
            log.warning("Fee check: %s has a maker fee of 0; verify config.yaml", name)
    if settings.mm.min_edge_pct <= 0:
        log.warning("Fee check: mm.min_edge_pct=%s: quotes would not earn anything after fees",
                    settings.mm.min_edge_pct)
    for r in fee_report(settings, locals_):
        log.info("Fee check: %s quotes a market only when the gap inside its book is >= %s%% "
                 "(2 maker fills = %s%% + edge %s%%)", r["exchange"], r["gap_needed_pct"],
                 r["round_trip_fee_pct"], settings.mm.min_edge_pct)


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_fees()
    log.info("Simulation %r (%s): every market is <coin>/%s", settings.simulation, settings.simulation_name,
             settings.quote_ccy)
    db = None
    if settings.database_url.startswith("memory"):
        log.warning("DATABASE_URL=memory: nothing is persisted (development only)")
    else:
        db = Database(settings.database_url)
        await db.connect()
    collector = Collector(settings, db, hub)
    await collector.start(run_loop=settings.collector_enabled)
    state.update(db=db, collector=collector)
    try:
        yield
    finally:
        await collector.stop()
        if db:
            await db.close()


app = FastAPI(title="depocrypt", version="2.0.0", lifespan=lifespan)


def collector() -> Collector:
    c = state.get("collector")
    if c is None:
        raise HTTPException(503, "Starting up")
    return c


def json_response(obj) -> JSONResponse:
    return JSONResponse(to_jsonable(obj))


# --------------------------------------------------------------------------- public

public = APIRouter(prefix="/api")


class LoginBody(BaseModel):
    username: str
    password: str


@public.get("/health")
async def health():
    db = state.get("db")
    c = state.get("collector")
    db_ok = await db.ping() if db else None
    return {"status": "ok" if db_ok is not False else "degraded", "db": db_ok,
            "simulation": settings.simulation,
            "last_tick_at": c.last_tick_at.isoformat() if c and c.last_tick_at else None}


@public.post("/auth/login")
async def login(body: LoginBody, request: Request, response: Response):
    if not login_limiter.hit(client_ip(request)) or not login_global_limiter.hit("all"):
        raise HTTPException(429, "Too many login attempts. Try again in a minute.")
    if not check_credentials(body.username, body.password, settings.admin_username, settings.admin_password):
        raise HTTPException(401, "Invalid username or password")
    token = sign_token(body.username, SESSION_SECRET, settings.session_hours)
    secure = settings.cookie_secure == "true" or (settings.cookie_secure == "auto" and is_https(request))
    response.set_cookie(COOKIE_NAME, token, max_age=settings.session_hours * 3600, httponly=True,
                        samesite="lax", secure=secure, path="/")
    return {"ok": True, "username": body.username}


@public.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@public.get("/auth/me")
async def me(request: Request):
    payload = verify_token(request.cookies.get(COOKIE_NAME), SESSION_SECRET)
    if payload is None:
        raise HTTPException(401, "Not authenticated")
    return {"username": payload["u"], "expires_at": payload["exp"]}


# --------------------------------------------------------------------------- private

private = APIRouter(prefix="/api", dependencies=[Depends(require_session)])


@private.get("/meta")
async def meta():
    c = collector()
    s = settings
    names = c.local_names or available_local_exchanges(s)
    return json_response({
        # This backend's simulation, and all of them (each one is a backend of its own).
        "simulation": {"id": s.simulation, "name": s.simulation_name, "quote_ccy": s.quote_ccy,
                       "currency": s.currency},
        "simulations": [{"id": k, **v} for k, v in s.simulations.items()],
        "tick_offset_seconds": s.tick_offset_seconds,
        "local_exchanges": names,
        "coins": s.coins,
        "fetch_interval_seconds": s.fetch_interval_seconds,
        "stale_threshold_seconds": s.stale_threshold_seconds,
        "symbol_fallbacks": s.symbol_fallbacks,
        "fee_report": fee_report(s, names),
        # Per local exchange, for the read-only Settings page.
        "exchanges": {ex: {
            "maker_fee": s.maker_fee(ex), "taker_fee": s.taker_fee(ex),
            "symbol_map": s.exchange(ex).symbol_map,
            "max_requests_per_minute": s.exchange(ex).max_requests_per_minute,
            "trade_requests_per_minute": s.exchange(ex).trade_requests_per_minute,
            "history_requests_per_minute": next((a.history_rpm for a in c.adapters if a.name == ex), 0),
            "max_quoted_markets": s.max_quoted(ex),
            "own_max_quoted": s.exchange(ex).max_quoted_markets is not None,
        } for ex in names},
        "paper": {"starting_capital_tmn": s.paper.starting_capital_tmn, "capital_split": s.paper.capital_split},
        "mm": {
            "order_size_tmn": s.mm.order_size_tmn, "max_inventory_tmn": s.mm.max_inventory_tmn,
            "min_buy_tmn": s.mm.min_buy_tmn, "min_sell_tmn": s.mm.min_sell_tmn, "max_exit_drop_pct": s.mm.max_exit_drop_pct,
            "min_edge_pct": s.mm.min_edge_pct, "max_spread_pct": s.mm.max_spread_pct,
            "min_trades_per_minute": s.mm.min_trades_per_minute,
            "min_buyer_share_pct": s.mm.min_buyer_share_pct,
            "activity_window_minutes": s.mm.activity_window_minutes,
            "imbalance_levels": s.mm.imbalance_levels, "imbalance_pull": s.mm.imbalance_pull,
            "max_quoted_markets": s.mm.max_quoted_markets,
            "inventory_max_hold_minutes": s.mm.inventory_max_hold_minutes,
            "inventory_hard_exit_minutes": s.mm.inventory_hard_exit_minutes,
            "stop_loss_pct": s.mm.stop_loss_pct, "hard_stop_loss_pct": s.mm.hard_stop_loss_pct,
            "stop_loss_confirm_ticks": s.mm.stop_loss_confirm_ticks,
            "depth_levels": s.mm.depth_levels,
            "reentry_cooldown_minutes": s.mm.reentry_cooldown_minutes,
            "adaptive_edge_max_pct": s.mm.adaptive_edge_max_pct,
            "adaptive_edge_half_life_hours": s.mm.adaptive_edge_half_life_hours,
            "adaptive_edge_prior_orders": s.mm.adaptive_edge_prior_orders,
            "learning_weight": s.mm.learning_weight,
            "learning_half_life_hours": s.mm.learning_half_life_hours,
            "learning_prior_trips": s.mm.learning_prior_trips,
            "proven_min_trips": s.mm.proven_min_trips, "proven_min_memory_pct": s.mm.proven_min_memory_pct,
            "min_price_move_pct": s.mm.min_price_move_pct,
            "price_move_window_minutes": s.mm.price_move_window_minutes,
            "max_bid_drop_pct": s.mm.max_bid_drop_pct, "bid_drop_block_hours": s.mm.bid_drop_block_hours,
        },
    })


@private.get("/snapshot")
async def snapshot():
    c = collector()
    return Response(c.snapshot_json or dumps(c.build_snapshot()), media_type="application/json")


@private.get("/prices")
async def prices():
    return json_response(collector().prices_view())


@private.get("/markets")
async def markets():
    return json_response(collector().markets_view())


@private.get("/portfolio")
async def portfolio():
    return json_response(collector().portfolio_view())


EQUITY_BUCKET_MINUTES = 5     # fine enough for the drawdown, small enough for months of history


@private.get("/performance")
async def performance_view():
    """Trading performance from every stored fill and the equity history (see performance.py)."""
    engine = collector().engine
    now = datetime.now(timezone.utc)
    fills = await engine.store.load_fills()
    pnl = await engine.store.load_pnl(fills[0]["ts"], EQUITY_BUCKET_MINUTES) if fills else []
    result = await asyncio.to_thread(performance, fills, pnl, engine.totals(now), now)
    return json_response(result)


@private.get("/paper/fills.xlsx")
async def fills_export(tz_offset_minutes: int = 0):
    """Every stored paper fill as an Excel file, newest first. `tz_offset_minutes`: the viewer's
    UTC offset (Tehran +210), so the times match what the page shows."""
    minutes = clamp_offset(tz_offset_minutes)
    rows = await collector().engine.store.load_fills()
    body = await asyncio.to_thread(fills_xlsx, rows, minutes, settings.quote_ccy)
    name = fills_filename(datetime.now(timezone.utc), minutes, settings.simulation)
    return Response(
        content=body,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


@private.post("/paper/reset")
async def paper_reset(request: Request):
    """Full reset of the paper simulation. Needs a JSON body {"confirm": "RESET"}
    (a plain HTML form can't send JSON, so this can't be triggered cross-site)."""
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict) or body.get("confirm") != "RESET":
        raise HTTPException(400, 'Send {"confirm": "RESET"} to reset the simulation')
    await collector().reset_paper()
    return json_response(collector().portfolio_view())


@private.get("/status")
async def status():
    return json_response(collector().health_view())


@private.get("/stream")
async def stream(request: Request, session: dict = Depends(require_session)):
    """Server-Sent Events: `clock` once (this server's time, so the page can show ages that don't
    depend on the viewer's own clock), `snapshot` every tick, `fill` on every paper fill."""
    c = collector()
    expires = int(session["exp"])
    q = hub.subscribe()

    async def events():
        try:
            yield "retry: 3000\n\n"
            yield f"event: clock\ndata: {dumps({'now': datetime.now(timezone.utc)})}\n\n"
            yield f"event: snapshot\ndata: {c.snapshot_json or dumps(c.build_snapshot())}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                if time.time() >= expires:
                    yield "event: logout\ndata: {}\n\n"
                    break
                try:
                    event, data = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"event: {event}\ndata: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            hub.unsubscribe(q)

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


app.include_router(public)
app.include_router(private)
