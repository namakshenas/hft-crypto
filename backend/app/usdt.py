"""Each local exchange's USDT/TMN rate, kept usable while its market is halted.

By regulation the USDT/TMN pair stops trading every night (about 22:00-11:00 Tehran time). The
exchanges then freeze that order book, mark the market suspended, drop it from their market list
or stop returning it. Every fair price needs the rate, so the reference is computed ALWAYS:

- live:   a fresh quote this tick, the market is listed as open, and the price changed within
          `usdt_freeze_minutes`.
- halted: the last rate we have is held and used instead (never dropped as stale), because
            * the price hasn't changed for `usdt_freeze_minutes` (frozen book), or
            * the exchange lists the market as suspended / not listed, or
            * no quote came back for longer than the stale threshold (no reply).
- none:   no rate at all, or the held one is older than `usdt_max_hold_hours` (then that
          exchange has no fair price, as before).

USDT is never traded; it only converts international prices to Toman, so a held closing rate is
the best reference while the pair isn't trading. Coin quotes still follow the normal stale rule.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .adapters.base import Quote


@dataclass
class _State:
    last: Quote | None = None            # newest quote received (fresh or not)
    changed_at: datetime | None = None   # when its bid/ask last differed from the one before
    listed: bool | None = None           # market open in the exchange's own list (None = unknown)


class UsdtRates:
    def __init__(self, freeze_minutes: float, max_hold_hours: float, stale_seconds: float):
        self.freeze = timedelta(minutes=freeze_minutes)
        self.max_hold = timedelta(hours=max_hold_hours)
        self.stale = timedelta(seconds=stale_seconds)
        self._s: dict[str, _State] = {}

    def observe(self, ex: str, q: Quote | None, listed: bool | None = None) -> None:
        """Record this tick's quote (None = nothing came back) and the market-list flag."""
        st = self._s.setdefault(ex, _State())
        st.listed = listed
        if q is None or (st.last is not None and q.ts <= st.last.ts):
            return
        if st.last is None or (q.bid, q.ask) != (st.last.bid, st.last.ask):
            st.changed_at = q.ts
        st.last = q

    def rate(self, ex: str, now: datetime) -> Quote | None:
        """The rate to price with: the newest quote, live or held, unless it is too old."""
        st = self._s.get(ex)
        if st is None or st.last is None or now - st.last.ts > self.max_hold:
            return None
        return st.last

    def rates(self, exchanges: list[str], now: datetime) -> dict[str, Quote]:
        return {ex: q for ex in exchanges if (q := self.rate(ex, now)) is not None}

    def status(self, ex: str, now: datetime) -> dict:
        """{"state": live|halted|none, "reason", "since", "rate_ts"} for the UI."""
        st = self._s.get(ex) or _State()
        q = self.rate(ex, now)
        if q is None:
            return {"state": "none", "reason": "no USDT rate", "since": None, "rate_ts": None}
        out = {"state": "halted", "since": None, "rate_ts": q.ts}
        if now - q.ts > self.stale:
            out.update(reason="no reply", since=q.ts)
        elif st.listed is False:
            out.update(reason="market suspended", since=st.changed_at)
        elif st.changed_at is not None and now - st.changed_at >= self.freeze:
            out.update(reason="price unchanged", since=st.changed_at)
        else:
            out.update(state="live", reason=None)
        return out

    def halted(self, ex: str, now: datetime) -> bool:
        return self.status(ex, now)["state"] == "halted"
