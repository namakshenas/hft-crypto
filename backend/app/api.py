"""FastAPI app: REST + SSE. Every route except /api/auth/* and /api/health needs a session."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from .adapters import available_international_exchanges, available_local_exchanges
from .auth import (COOKIE_NAME, RateLimiter, SessionGuard, check_credentials, client_ip, is_https,
                   random_secret, sign_token, verify_token)
from .collector import Collector, Hub, dumps, to_jsonable
from .config import load_settings
from .db import Database
from .opportunities import fee_report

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


def validate_fees() -> None:
    """Startup check: the entry threshold is a NET result, after the 2 fills of each trade."""
    st = settings.strategy
    locals_ = available_local_exchanges(settings)
    rows = fee_report(settings, locals_)
    if not rows:
        return
    worst = max(rows, key=lambda r: r["round_trip_fee_pct"])
    for name in locals_:
        if settings.fee(name) <= 0:
            log.warning("Fee check: %s has a %s fee of 0; verify config.yaml", name, settings.paper.fee_type)
    if st.entry_min_net_pct <= 0:
        log.warning("Fee check: entry_min_net_pct=%s is not above zero: trades would not cover fees",
                    st.entry_min_net_pct)
    log.info(
        "Fee check: entry needs an expected NET result >= %s%% after 2 %s fills (open + close on one "
        "exchange, on leveraged notional). Dearest exchange %s pays %s%% round trip, so the lag it must "
        "make up (at its own bid/ask) is >= %s%%.",
        st.entry_min_net_pct, settings.paper.fee_type, worst["exchange"], worst["round_trip_fee_pct"],
        worst["gross_needed_pct"],
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    validate_fees()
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


app = FastAPI(title="Arbitrage monitor", version="1.0.0", lifespan=lifespan)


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
    st, p = s.strategy, s.paper
    return json_response({
        "local_exchanges": c.local_names or available_local_exchanges(s),
        "international_exchanges": c.intl_names or available_international_exchanges(s),
        "coins": s.coins,
        "quote_stablecoin": s.quote_stablecoin,
        "fetch_interval_seconds": s.fetch_interval_seconds,
        "stale_threshold_seconds": s.stale_threshold_seconds,
        "usdt_freeze_minutes": s.usdt_freeze_minutes, "usdt_max_hold_hours": s.usdt_max_hold_hours,
        "min_net_spread_pct": s.min_net_spread_pct,
        "fees": {ex: {"maker": s.exchange(ex).maker_fee, "taker": s.exchange(ex).taker_fee}
                 for ex in c.local_names},
        "fee_type": p.fee_type,
        "fee_report": fee_report(s, c.local_names),
        "symbol_fallbacks": s.symbol_fallbacks,
        # Per local exchange, for the read-only Settings page.
        "exchanges": {ex: {
            "margin_long": s.exchange(ex).margin_long, "margin_short": s.exchange(ex).margin_short,
            "symbol_map": s.exchange(ex).symbol_map,
            "max_requests_per_minute": s.exchange(ex).max_requests_per_minute,
            # Timeout in effect on this exchange; own_max_hold = set under exchanges.<ex> (not the default).
            "max_hold_minutes": (s.exchange(ex).max_hold_minutes
                                 if s.exchange(ex).max_hold_minutes is not None else st.max_hold_minutes),
            "own_max_hold": s.exchange(ex).max_hold_minutes is not None,
        } for ex in c.local_names},
        "paper": {
            "starting_capital_tmn": p.starting_capital_tmn, "capital_split": p.capital_split,
            "leverage": p.leverage, "margin_per_trade_tmn": p.margin_per_trade_tmn,
            "maintenance_margin_rate": p.maintenance_margin_rate,
        },
        "strategy": {
            "entry_min_net_pct": st.entry_min_net_pct, "lead_min_move_pct": st.lead_min_move_pct,
            "lead_lookback_seconds": st.lead_lookback_seconds,
            "baseline_window_minutes": st.baseline_window_minutes, "entry_confirm_ticks": st.entry_confirm_ticks,
            "max_open_positions": st.max_open_positions, "cooldown_minutes": st.cooldown_minutes,
            "stop_loss_pct_of_margin": st.stop_loss_pct_of_margin, "max_hold_minutes": st.max_hold_minutes,
            "max_book_spread_pct": st.max_book_spread_pct, "one_position_per_coin": st.one_position_per_coin,
            "baseline_min_samples": st.baseline_min_samples, "depth_levels": st.depth_levels,
            "enforce_margin_support": st.enforce_margin_support,
            "leader_reversal_exit_pct": st.leader_reversal_exit_pct,
        },
    })


@private.get("/snapshot")
async def snapshot():
    c = collector()
    return Response(c.snapshot_json or dumps(c.build_snapshot()), media_type="application/json")


@private.get("/prices")
async def prices():
    return json_response(collector().prices_view())


@private.get("/opportunities")
async def opportunities():
    return json_response(collector().opportunities_view())


@private.get("/portfolio")
async def portfolio():
    return json_response(collector().portfolio_view())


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
    """Server-Sent Events: `snapshot` every tick, `trade` when a position opens/closes."""
    c = collector()
    expires = int(session["exp"])
    q = hub.subscribe()

    async def events():
        try:
            yield "retry: 3000\n\n"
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
