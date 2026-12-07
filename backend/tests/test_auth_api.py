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
    for path in ["/api/meta", "/api/prices", "/api/opportunities", "/api/portfolio", "/api/status",
                 "/api/snapshot", "/api/stream"]:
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
    assert meta["strategy"]["depth_levels"] == 20 and "maintenance_margin_rate" in meta["paper"]   # Settings page
    st, exs = meta["strategy"], meta["exchanges"]
    assert st["lead_min_move_pct"] == "0.4" and st["leader_reversal_exit_pct"] == "50"
    assert (exs["bitpin"]["max_hold_minutes"], exs["bitpin"]["own_max_hold"]) == (1.0, True)
    assert (exs["nobitex"]["max_hold_minutes"], exs["tabdeal"]["max_hold_minutes"]) == (3.0, 1.0)
    assert (exs["wallex"]["max_hold_minutes"], exs["wallex"]["own_max_hold"]) == (5, False)   # strategy default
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
