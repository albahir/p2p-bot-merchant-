"""Pruebas unitarias Paso 1: CanonicalKey, PanelFilters, PanelSub, apply_panel_filters y collect_active_subscribers."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from src.api.routes.websockets import ConnectionManager
from src.core.binance_schemas import BinanceSearchResponse
from src.core.panel_collector import (
    CanonicalKey,
    PanelFilters,
    apply_panel_filters,
)
from src.core.spread_monitor import SpreadMonitor

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "bapi_sample_ves.json"


def _load_serialized_sample_ads() -> list[dict[str, Any]]:
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    parsed = BinanceSearchResponse.model_validate(raw)
    sm = SpreadMonitor()
    ads: list[dict[str, Any]] = []
    for item in parsed.data:
        serialized = sm._serialize_orderbook_ad(item, trade_type="SELL", asset="USDT", fiat="VES")
        if serialized is not None:
            ads.append(serialized)
    return ads


def test_canonical_key_hashable_and_collect_active_subscribers_deduplicates() -> None:
    """Dos PanelSub con distinto filtro pero misma CanonicalKey deben agruparse en 1 sola entrada."""

    class _FakeWS:
        async def accept(self) -> None:
            return None

    k1 = CanonicalKey(asset="USDT", fiat="VES", trade_type="SELL", page=1, rows=20)
    k2 = CanonicalKey(asset="USDT", fiat="VES", trade_type="SELL", page=1, rows=20)
    assert k1 == k2
    assert hash(k1) == hash(k2)
    assert len({k1, k2}) == 1

    mgr = ConnectionManager()
    ws1 = _FakeWS()
    ws2 = _FakeWS()

    async def _setup() -> None:
        await mgr.connect(ws1)  # type: ignore[arg-type]
        await mgr.connect(ws2)  # type: ignore[arg-type]
        mgr.set_panel_subscription(
            ws1,
            [
                {
                    "panel_id": "p-banesco",
                    "asset": "USDT",
                    "fiat": "VES",
                    "trade_type": "SELL",
                    "bank": "Banesco",
                    "amount_ves": 100000,
                    "merchant_only": True,
                }
            ],
        )  # type: ignore[arg-type]
        mgr.set_panel_subscription(
            ws2,
            [
                {
                    "panel_id": "p-mercantil",
                    "asset": "USDT",
                    "fiat": "VES",
                    "trade_type": "SELL",
                    "bank": "Mercantil",
                    "amount_ves": 250000,
                    "merchant_only": False,
                },
                {
                    "panel_id": "p-buy",
                    "asset": "USDT",
                    "fiat": "VES",
                    "trade_type": "BUY",
                    "bank": "Todos",
                    "amount_ves": 0,
                },
            ],
        )  # type: ignore[arg-type]

    asyncio.run(_setup())
    grouped = mgr.collect_active_subscribers()

    sell_key = CanonicalKey(asset="USDT", fiat="VES", trade_type="SELL", page=1, rows=20)
    buy_key = CanonicalKey(asset="USDT", fiat="VES", trade_type="BUY", page=1, rows=20)
    assert set(grouped.keys()) == {sell_key, buy_key}
    assert len(grouped[sell_key]) == 2
    assert {sub.panel_id for sub in grouped[sell_key]} == {"p-banesco", "p-mercantil"}
    assert grouped[sell_key][0].filters_strict is True
    assert len(grouped[buy_key]) == 1
    assert grouped[buy_key][0].filters_strict is False


def test_apply_panel_filters_with_real_bapi_serialized_ads() -> None:
    """apply_panel_filters debe operar exactamente sobre los campos de `_serialize_orderbook_ad`."""
    real_ads = _load_serialized_sample_ads()
    assert len(real_ads) >= 10

    # 1) Lista vacía
    assert apply_panel_filters([], PanelFilters(amount_ves=100000, bank="Banesco")) == []

    # 2) Sin filtros (amount_ves=0, bank=None) preserva todos y su orden original
    unfiltered = apply_panel_filters(real_ads, PanelFilters(amount_ves=0.0, bank=None))
    assert [a["adv_no"] for a in unfiltered] == [a["adv_no"] for a in real_ads]

    # 3) Filtro por banco (intersección parcial normalizada, ej. 'Pago Movil' <-> 'Pago Móvil')
    pm_ads = apply_panel_filters(real_ads, PanelFilters(bank="Pago Movil"))
    assert all(any("móvil" in b.lower() or "movil" in b.lower() for b in a["banks"]) for a in pm_ads)

    # 4) Filtro por monto VES (min_ves <= amount <= max_ves)
    target_amt = 500_000.0
    amt_ads = apply_panel_filters(real_ads, PanelFilters(amount_ves=target_amt))
    for ad in amt_ads:
        assert ad["min_ves"] <= target_amt
        if ad["max_ves"] > 0:
            assert target_amt <= ad["max_ves"]

    # 5) merchant_only + hide_promoted + max_time_min
    strict_ads = apply_panel_filters(
        real_ads,
        PanelFilters(
            merchant_only=True,
            hide_promoted=True,
            max_time_min=15,
        ),
    )
    for ad in strict_ads:
        assert ad["is_merchant"] is True
        assert ad["is_promoted"] is False
        assert ad["effective_time_min"] is not None
        assert ad["effective_time_min"] <= 15

    # 6) Ordenamiento por órdenes
    by_orders = apply_panel_filters(real_ads, PanelFilters(sort_by="orders"))
    orders_seq = [int(a["month_orders"]) for a in by_orders]
    assert orders_seq == sorted(orders_seq, reverse=True)


def test_panel_collector_loop_binding_and_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    """Valida constantes de umbral y que PanelCollector rechace inicialización en otro event loop."""
    monkeypatch.setenv("P2P_BAPI_PROXY_URLS", "direct")

    from src.core.panel_collector import (
        DEFAULT_ASSET,
        DEFAULT_FIAT,
        DEFAULT_TRADE_TYPE,
        HIGH_AMOUNT_THRESHOLD,
        MIN_RESULTS_THRESHOLD,
        PanelCollector,
    )

    assert DEFAULT_ASSET == "USDT"
    assert DEFAULT_FIAT == "VES"
    assert DEFAULT_TRADE_TYPE == "BUY"
    assert MIN_RESULTS_THRESHOLD == 5
    assert HIGH_AMOUNT_THRESHOLD == 500_000

    PanelCollector.reset_instance()
    collector = PanelCollector.get_instance()

    async def _start() -> None:
        await collector.startup()

    async def _wrong_loop() -> None:
        await collector.startup()

    asyncio.run(_start())
    with pytest.raises(RuntimeError, match="different event loop"):
        asyncio.run(_wrong_loop())

    collector._loop = None
    PanelCollector.reset_instance()

