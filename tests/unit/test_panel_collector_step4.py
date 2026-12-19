"""Pruebas unitarias Paso 4: endpoint administrativo GET /api/spreads/bapi-health."""

import time
from collections.abc import Generator
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from src.api.deps import get_current_user
from src.api.main import create_app
from src.core.panel_collector import PanelCollector, ProxyConfig


@pytest.fixture(autouse=True)
def _reset_collector() -> Generator[None, None, None]:
    PanelCollector.reset_instance()
    yield
    PanelCollector.reset_instance()


def _make_app_client(user_role: str | None = None) -> TestClient:
    app = create_app()
    if user_role is not None:
        fake_user = SimpleNamespace(
            id=1,
            username=f"test_{user_role.lower()}",
            role=user_role,
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app)


def test_bapi_health_requires_auth_401_and_admin_403(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin auth -> 401; autenticado con rol TRADER (no admin) -> 403."""
    monkeypatch.setenv("DISABLE_MARKET_COLLECTOR", "1")
    monkeypatch.setenv("P2P_USE_PANEL_COLLECTOR", "0")

    with _make_app_client(user_role=None) as anon_client:
        res_anon = anon_client.get("/api/spreads/bapi-health")
        assert res_anon.status_code == 401

    with _make_app_client(user_role="TRADER") as trader_client:
        res_trader = trader_client.get("/api/spreads/bapi-health")
        assert res_trader.status_code == 403


def test_bapi_health_flag_off_returns_200_zeroed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Admin + flag OFF -> 200 con collector_active=False, proxies={} y tick en ceros."""
    monkeypatch.setenv("DISABLE_MARKET_COLLECTOR", "1")
    monkeypatch.setenv("P2P_USE_PANEL_COLLECTOR", "0")

    with _make_app_client(user_role="ADMIN") as admin_client:
        res = admin_client.get("/api/spreads/bapi-health")
        assert res.status_code == 200
        data = res.json()
        assert data["collector_active"] is False
        assert data["feature_flag"] == "0"
        assert data["proxies"] == {}
        assert data["tick"] == {
            "active_ws_clients": 0,
            "unique_keys_per_tick": 0,
            "total_panels_per_tick": 0,
            "dedup_ratio": 0.0,
            "escape_fetches_per_tick": 0,
            "escape_rate": 0.0,
            "escape_cache_hits": 0,
            "escape_cache_misses": 0,
            "stale_cache_hits": 0,
            "error_fallback_count": 0,
            "tick_p50_ms": 0.0,
            "tick_p95_ms": 0.0,
        }
        assert isinstance(data["server_time_monotonic"], float)


def test_bapi_health_flag_on_populated_cooldown_no_secrets_and_under_50ms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Admin + flag ON: estructura completa, cooldown en warp2, sin URLs/secretos, y <50ms en 100 calls."""
    monkeypatch.setenv("DISABLE_MARKET_COLLECTOR", "1")
    monkeypatch.setenv("P2P_USE_PANEL_COLLECTOR", "1")

    collector = PanelCollector(
        proxies=[
            ProxyConfig("direct", None),
            ProxyConfig("warp2", "socks5://secretuser:secretpass@warp2:1080"),
            ProxyConfig("warp3", "socks5://warp3:1080"),
        ],
        transport_factory=lambda _p: httpx.MockTransport(lambda _r: httpx.Response(200)),
    )
    collector._metrics["requests_200"]["direct"] = 12
    collector._metrics["requests_429"]["warp2"] = 2
    collector._metrics["active_ws_clients"] = 4
    collector._metrics["unique_keys_per_tick"] = 3
    collector._metrics["total_panels_per_tick"] = 12
    collector._metrics["escape_fetches_per_tick"] = 1
    collector._metrics["escape_cache_hits"] = 5
    collector._metrics["escape_cache_misses"] = 2
    collector._metrics["stale_cache_hits"] = 1
    collector._metrics["error_fallback_count"] = 0
    collector.record_tick_duration(120.5)
    collector.record_tick_duration(240.0)
    collector._apply_cooldown("warp2", is_timeout=False)
    PanelCollector._instance = collector

    with _make_app_client(user_role="ADMIN") as admin_client:
        res = admin_client.get("/api/spreads/bapi-health")
        assert res.status_code == 200
        body_text = res.text
        # Nunca exponer proxy_url, credenciales ni esquema ://
        assert "://" not in body_text
        assert "socks5" not in body_text
        assert "warp2:1080" not in body_text
        assert "secretuser" not in body_text
        assert "secretpass" not in body_text

        data = res.json()
        assert data["collector_active"] is True
        assert data["feature_flag"] == "1"
        assert set(data["proxies"].keys()) == {"direct", "warp2", "warp3"}
        assert data["proxies"]["direct"]["requests_200"] == 12
        assert data["proxies"]["warp2"]["requests_429"] == 2
        assert data["proxies"]["warp2"]["cooldown_remaining_sec"] > 0.0
        assert data["proxies"]["warp2"]["cooldown_level"] >= 1
        assert data["tick"]["active_ws_clients"] == 4
        assert data["tick"]["unique_keys_per_tick"] == 3
        assert data["tick"]["total_panels_per_tick"] == 12
        assert data["tick"]["dedup_ratio"] == 0.25
        assert data["tick"]["escape_rate"] == round(1 / 12, 4)

        # Performance: 100 calls consecutivos deben responder en < 50ms cada uno
        max_ms = 0.0
        for _ in range(100):
            t0 = time.perf_counter()
            r_perf = admin_client.get("/api/spreads/bapi-health")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert r_perf.status_code == 200
            max_ms = max(max_ms, elapsed_ms)
        assert max_ms < 50.0, f"bapi-health tardó {max_ms:.2f}ms (>= 50ms)"
