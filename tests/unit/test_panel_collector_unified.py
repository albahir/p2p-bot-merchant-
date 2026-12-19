"""Pruebas unitarias para la integración unificada de PanelCollector + parches Contabo."""

from __future__ import annotations

import asyncio
import importlib
import socket
from types import SimpleNamespace

import pytest

from src.core.panel_collector import (
    PER_PROXY_MAX_CONCURRENCY,
    PanelCollector,
    PanelFilters,
    ProxyConfig,
    apply_panel_filters,
)


def test_comma_separated_banks_match_in_memory() -> None:
    """Filtros multi-banco separados por coma deben coincidir en apply_panel_filters sin escape."""
    ads = [
        {
            "adv_no": "1",
            "price": 1100.0,
            "min_ves": 1000.0,
            "max_ves": 500000.0,
            "banks": ["Banesco"],
            "is_merchant": True,
            "is_promoted": False,
            "effective_time_min": 15,
            "month_orders": 100,
            "finish_rate_pct": 99.0,
        },
        {
            "adv_no": "2",
            "price": 1101.0,
            "min_ves": 1000.0,
            "max_ves": 500000.0,
            "banks": ["Pago Móvil"],
            "is_merchant": True,
            "is_promoted": False,
            "effective_time_min": 15,
            "month_orders": 80,
            "finish_rate_pct": 98.0,
        },
        {
            "adv_no": "3",
            "price": 1102.0,
            "min_ves": 1000.0,
            "max_ves": 500000.0,
            "banks": ["Mercantil"],
            "is_merchant": True,
            "is_promoted": False,
            "effective_time_min": 15,
            "month_orders": 60,
            "finish_rate_pct": 97.0,
        },
    ]

    filtered = apply_panel_filters(
        ads,
        PanelFilters(bank="Banesco,Pago Móvil", amount_ves=50000.0),
        trade_type="BUY",
    )
    assert [ad["adv_no"] for ad in filtered] == ["1", "2"]


def test_per_proxy_concurrency_respects_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """PanelCollector mantiene default 5 y respeta P2P_BAPI_MAX_PER_IP=3 cuando se configura."""
    monkeypatch.delenv("P2P_BAPI_MAX_PER_IP", raising=False)
    default_collector = PanelCollector(proxies=[ProxyConfig("direct", None)])
    assert default_collector._per_proxy_max_concurrency == PER_PROXY_MAX_CONCURRENCY == 5

    monkeypatch.setenv("P2P_BAPI_MAX_PER_IP", "3")
    capped_collector = PanelCollector(proxies=[ProxyConfig("direct", None)])
    assert capped_collector._per_proxy_max_concurrency == 3


def test_socks_ipv4_patch_sync_and_async(monkeypatch: pytest.MonkeyPatch) -> None:
    """El parche SOCKS5 debe resolver dominios a IPv4 tanto en sync como en async."""
    sync_sp = pytest.importorskip("httpcore._sync.socks_proxy")
    async_sp = pytest.importorskip("httpcore._async.socks_proxy")

    import src.core.socks_ipv4_patch as patch_mod

    sync_calls: list[bytes] = []
    async_calls: list[bytes] = []

    def fake_sync_init(stream, *, host: bytes, port: int, auth=None) -> None:
        sync_calls.append(host)

    async def fake_async_init(stream, *, host: bytes, port: int, auth=None) -> None:
        async_calls.append(host)

    monkeypatch.setattr(sync_sp, "_init_socks5_connection", fake_sync_init)
    monkeypatch.setattr(async_sp, "_init_socks5_connection", fake_async_init)
    monkeypatch.setattr(sync_sp, "_ipv4_patch_applied", False, raising=False)
    monkeypatch.setattr(async_sp, "_ipv4_patch_applied", False, raising=False)
    monkeypatch.setattr(socket, "gethostbyname", lambda h: "108.156.10.20")

    importlib.reload(patch_mod)

    # Sync: dominio -> IPv4, IP literal -> intacta
    sync_sp._init_socks5_connection(SimpleNamespace(), host=b"p2p.binance.com", port=443)
    sync_sp._init_socks5_connection(SimpleNamespace(), host=b"1.2.3.4", port=443)
    assert sync_calls == [b"108.156.10.20", b"1.2.3.4"]

    # Async: dominio -> IPv4 via loop.getaddrinfo, IP literal -> intacta
    async def _run_async() -> None:
        loop = asyncio.get_running_loop()

        async def fake_getaddrinfo(host, port, family=0, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("108.156.10.21", 0))]

        monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
        await async_sp._init_socks5_connection(SimpleNamespace(), host=b"p2p.binance.com", port=443)
        await async_sp._init_socks5_connection(SimpleNamespace(), host=b"5.6.7.8", port=443)

    asyncio.run(_run_async())
    assert async_calls == [b"108.156.10.21", b"5.6.7.8"]
