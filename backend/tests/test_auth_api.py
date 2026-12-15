import time

import pytest
from fastapi.testclient import TestClient

from app.auth import RateLimiter, check_credentials, sign_token, verify_token

SECRET = "s" * 40


def test_token_roundtrip_and_tamper():
    tok = sign_token("admin", SECRET, 1)
    assert verify_token(tok, SECRET)["u"] == "admin"
    assert verify_token(tok, "other" * 10) is None
    body, sig = tok.split(".")
    assert verify_token(body + "x." + sig, SECRET) is None
    assert verify_token(sign_token("admin", SECRET, 1, now=time.time() - 7200), SECRET) is None
    assert verify_token(None, SECRET) is None


def test_credentials():
    assert check_credentials("admin", "pw", "admin", "pw")
    assert not check_credentials("admin", "nope", "admin", "pw")
    assert not check_credentials("root", "pw", "admin", "pw")


def test_rate_limiter():
    rl = RateLimiter(limit=5, window=60)
    assert all(rl.hit("ip", now=100 + i) for i in range(5))
    assert not rl.hit("ip", now=106)
    assert rl.hit("other", now=106)
    assert rl.hit("ip", now=170)


@pytest.fixture
def client():
    from app import api
    api.login_limiter._hits.clear()
    api.login_global_limiter._hits.clear()
    with TestClient(api.app) as c:
        yield c


def test_routes_require_session(client):
    assert client.get("/api/health").status_code == 200
    for path in ["/api/meta", "/api/prices", "/api/markets", "/api/portfolio", "/api/status",
                 "/api/snapshot", "/api/stream", "/api/paper/fills.xlsx", "/api/performance"]:
        assert client.get(path).status_code == 401, path


def test_login_flow(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401
    r = client.post("/api/auth/login", json={"username": "admin", "password": "test-password"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "secure" not in cookie
    meta = client.get("/api/meta").json()
    assert meta["local_exchanges"] == ["nobitex", "wallex", "bitpin", "tabdeal"]
    assert meta["coins"] == ["BTC", "ETH", "GRAM"]
    assert meta["simulation"] == {"id": "tmn", "name": "Toman pairs", "quote_ccy": "TMN", "currency": "Toman"}
    assert [x["id"] for x in meta["simulations"]] == ["tmn", "usdt"]
    mm, exs = meta["mm"], meta["exchanges"]     # Settings page (real config.yaml)
    assert mm["order_size_tmn"] == "5000000" and mm["depth_levels"] == 20
    assert mm["min_buy_tmn"] == "500000" and mm["learning_weight"] == "0.25"
    assert mm["max_exit_drop_pct"] == "0.5" and mm["adaptive_edge_max_pct"] == "0.3"
    assert mm["stop_loss_confirm_ticks"] == 2
    assert mm["stop_loss_pct"] == "2" and mm["hard_stop_loss_pct"] == "4"
    assert mm["proven_min_trips"] == "3" and mm["proven_min_memory_pct"] == "0"
    assert mm["min_price_move_pct"] == "0.2" and mm["price_move_window_minutes"] == 60
    assert exs["bitpin"]["max_quoted_markets"] == 2 and exs["bitpin"]["own_max_quoted"] is True
    assert {r["exchange"] for r in meta["fee_report"]} == set(meta["local_exchanges"])
    for k in ("international_exchanges", "quote_stablecoin", "strategy"):
        assert k not in meta                    # no arbitrage settings left
    assert client.get("/api/markets").status_code == 200
    assert client.get("/api/portfolio").json()["totals"]["equity"] == "400000000"   # 4 locals x 100M (config.yaml)
    client.post("/api/auth/logout")
    assert client.get("/api/meta").status_code == 401


def test_login_rate_limit(client):
    codes = [client.post("/api/auth/login", json={"username": "a", "password": "b"}).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


def test_global_login_cap(client, monkeypatch):
    from app import api
    # TestClient's peer isn't an IP, so key the per-IP limiter straight off the header here.
    monkeypatch.setattr(api, "client_ip", lambda request: request.headers.get("x-forwarded-for", "?"))
    codes = [client.post("/api/auth/login", json={"username": "a", "password": "b"},
                         headers={"x-forwarded-for": f"9.9.9.{i}"}).status_code for i in range(21)]
    assert codes == [401] * 20 + [429]


def test_secure_cookie_behind_https(client):
    r = client.post("/api/auth/login", json={"username": "admin", "password": "test-password"},
                    headers={"x-forwarded-proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_paper_reset_needs_session_and_confirm(client):
    assert client.post("/api/paper/reset", json={"confirm": "RESET"}).status_code == 401
    client.post("/api/auth/login", json={"username": "admin", "password": "test-password"})
    assert client.post("/api/paper/reset").status_code == 400
    assert client.post("/api/paper/reset", data={"confirm": "RESET"}).status_code == 400   # form post
    r = client.post("/api/paper/reset", json={"confirm": "RESET"})
    assert r.status_code == 200 and r.json()["totals"]["equity"] == "400000000"   # 4 locals x 100M (config.yaml)


def test_fills_export_downloads_an_xlsx(client):
    from io import BytesIO
    from openpyxl import load_workbook
    assert client.post("/api/auth/login", json={"username": "admin", "password": "test-password"}).status_code == 200
    r = client.get("/api/paper/fills.xlsx?tz_offset_minutes=210")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert r.headers["content-disposition"].startswith('attachment; filename="fills-')
    assert load_workbook(BytesIO(r.content))["Fills"]["B1"].value == "Time (UTC+03:30)"


def test_performance_needs_fills_before_it_gives_a_score(client):
    assert client.post("/api/auth/login", json={"username": "admin", "password": "test-password"}).status_code == 200
    r = client.get("/api/performance")
    assert r.status_code == 200
    p = r.json()
    assert p["score"] is None and p["band"] is None and p["fills"] == 0
    assert p["starting_capital"] == "400000000" and p["net_pnl"] == "0"
    assert [x["key"] for x in p["ratings"]] == ["return_per_day_pct", "profit_factor", "sharpe", "max_drawdown_pct"]
