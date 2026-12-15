"""Pruebas unitarias Paso 3a: feature flag, lifespan, _broadcast_tick_v2, resiliencia de envío y paridad v1==v2."""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.api.routes.websockets import ConnectionManager, is_panel_collector_enabled
from src.core.binance_schemas import BinanceSearchResponse
from src.core.panel_collector import PanelCollector, ProxyConfig
from src.core.spread_monitor import SpreadMonitor

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "bapi_sample_ves.json"


class _FakeWS:
    def __init__(self, *, fail_send: bool = False) -> None:
        self.accepted = False
        self.sent_texts: list[str] = []
        self.fail_send = fail_send

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, data: str) -> None:
        if self.fail_send:
            raise OSError("Simulated broken socket")
        self.sent_texts.append(data)


def test_broadcast_tick_v2_dedups_5_panels_into_2_http_calls_and_isolates_send_errors() -> None:
    """5 paneles de 2 CanonicalKey distintas -> 2 HTTP calls; fallo en send de un socket no tumba a los demás."""
    fixture_raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    http_calls: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        http_calls.append((body["asset"], body["tradeType"]))
        return httpx.Response(200, json=fixture_raw)

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            mgr = ConnectionManager()
            ws_ok = _FakeWS()
            ws_broken = _FakeWS(fail_send=True)
            await mgr.connect(ws_ok)  # type: ignore[arg-type]
            await mgr.connect(ws_broken)  # type: ignore[arg-type]

            mgr.set_panel_subscription(
                ws_ok,  # type: ignore[arg-type]
                [
                    {"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Todos", "merchant_only": False},
                    {"panel_id": "p2", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Todos", "hide_promoted": True},
                    {"panel_id": "p3", "asset": "USDT", "fiat": "VES", "trade_type": "BUY", "bank": "Todos", "sort_by": "ORDERS"},
                ],
            )
            mgr.set_panel_subscription(
                ws_broken,  # type: ignore[arg-type]
                [
                    {"panel_id": "p4", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Todos", "sort_by": "COMPLETION"},
                    {"panel_id": "p5", "asset": "USDT", "fiat": "VES", "trade_type": "BUY", "bank": "Todos"},
                ],
            )

            await mgr._broadcast_tick_v2(collector=collector)

            assert len(http_calls) == 2
            assert set(http_calls) == {("USDT", "SELL"), ("USDT", "BUY")}
            assert len(ws_ok.sent_texts) == 1
            msg = json.loads(ws_ok.sent_texts[0])
            assert msg["type"] == "panels_update"
            assert [p["panel_id"] for p in msg["panels"]] == ["p1", "p2", "p3"]
            assert ws_broken not in mgr.active_connections
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_feature_flag_off_uses_v1_and_never_touches_panel_collector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Con P2P_USE_PANEL_COLLECTOR=0, _panel_broadcast_loop ejecuta v1 y nunca llama a PanelCollector."""
    monkeypatch.delenv("P2P_USE_PANEL_COLLECTOR", raising=False)
    assert is_panel_collector_enabled() is False

    collector_invoked = False
    v1_calls = 0

    async def spy_fetch_deduped(self, keys):
        nonlocal collector_invoked
        collector_invoked = True
        return {}

    monkeypatch.setattr(PanelCollector, "fetch_deduped", spy_fetch_deduped)

    async def _run() -> None:
        mgr = ConnectionManager()
        ws = _FakeWS()
        await mgr.connect(ws)  # type: ignore[arg-type]
        mgr.set_panel_subscription(
            ws,  # type: ignore[arg-type]
            [{"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco"}],
        )

        async def fake_v1(monitor: Any = None) -> None:
            nonlocal v1_calls
            v1_calls += 1
            mgr.panel_subscriptions.clear()

        monkeypatch.setattr(mgr, "_broadcast_tick_v1", fake_v1)
        await mgr._panel_broadcast_loop()

    asyncio.run(_run())
    assert v1_calls == 1
    assert collector_invoked is False


def test_payload_contract_parity_v1_vs_v2() -> None:
    """El payload emitido por _broadcast_tick_v2 debe tener exactamente las mismas claves y valores que v1."""
    fixture_raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    parsed = BinanceSearchResponse.model_validate(fixture_raw)

    panel_spec = {
        "panel_id": "parity-1",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "SELL",
        "bank": "Todos",
        "amount_ves": 0,
        "merchant_only": False,
        "hide_promoted": True,
        "max_time_min": 15,
        "sort_by": "PRICE",
        "rows": 10,
    }

    class _MockV1Client:
        def search_p2p_ads(self, **_kwargs: Any) -> BinanceSearchResponse:
            return parsed

    async def _v2_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=fixture_raw)

    async def _run() -> tuple[dict[str, Any], dict[str, Any]]:
        # 1) Captura salida v1
        sm = SpreadMonitor()
        v1_results = sm.fetch_multi_panels([panel_spec], client=_MockV1Client())
        mgr_v1 = ConnectionManager()
        ws_v1 = _FakeWS()
        await mgr_v1.connect(ws_v1)  # type: ignore[arg-type]
        mgr_v1.set_panel_subscription(ws_v1, [panel_spec])  # type: ignore[arg-type]

        class _PrebuiltMonitor:
            def fetch_multi_panels(self, _specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
                return v1_results

        await mgr_v1._broadcast_tick_v1(monitor=_PrebuiltMonitor())
        payload_v1 = json.loads(ws_v1.sent_texts[0])

        # 2) Captura salida v2 con el mismo fixture
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(_v2_handler),
        )
        await collector.startup()
        try:
            mgr_v2 = ConnectionManager()
            ws_v2 = _FakeWS()
            await mgr_v2.connect(ws_v2)  # type: ignore[arg-type]
            mgr_v2.set_panel_subscription(ws_v2, [panel_spec])  # type: ignore[arg-type]
            await mgr_v2._broadcast_tick_v2(collector=collector)
            payload_v2 = json.loads(ws_v2.sent_texts[0])
        finally:
            await collector.aclose()

        return payload_v1, payload_v2

    p1, p2 = asyncio.run(_run())
    assert set(p1.keys()) == set(p2.keys())
    panel1 = p1["panels"][0]
    panel2 = p2["panels"][0]
    assert set(panel1.keys()) == set(panel2.keys())

    # Comparar todos los campos excepto timestamp y total_ads (total en v1 usa raw_total global de Binance)
    for field_name in (
        "panel_id",
        "asset",
        "fiat",
        "trade_type",
        "bank_filter",
        "pay_types",
        "trans_amount_ves",
        "merchant_only",
        "hide_promoted",
        "max_time_min",
        "min_available_time_min",
        "sort_by",
        "best_price",
        "vwap_price",
        "visible_liquidity_crypto",
        "verified_count",
        "unverified_count",
        "ads",
        "depth_ranks",
        "source",
    ):
        assert panel1[field_name] == panel2[field_name], f"Mismatch en {field_name}"


def test_payload_contract_parity_v1_vs_v2_empty_and_stale() -> None:
    """Paridad de claves set(v1.keys()) == set(v2.keys()) para panel vacío y caso stale_cache."""
    empty_bapi = {"code": "000000", "data": [], "total": 0}
    parsed_empty = BinanceSearchResponse.model_validate(empty_bapi)

    fixture_path = Path("tests/fixtures/bapi_sample_ves.json")
    fixture_raw = json.loads(fixture_path.read_text(encoding="utf-8"))

    panel_spec = {
        "panel_id": "parity-empty",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "BUY",
        "bank": "Todos",
        "amount_ves": 0,
        "merchant_only": False,
        "hide_promoted": False,
        "max_time_min": None,
        "sort_by": "PRICE",
        "rows": 10,
    }

    class _MockV1EmptyClient:
        def search_p2p_ads(self, **_kwargs: Any) -> BinanceSearchResponse:
            return parsed_empty

    mode = "empty"

    async def _v2_handler(_req: httpx.Request) -> httpx.Response:
        if mode == "empty":
            return httpx.Response(200, json=empty_bapi)
        if mode == "populate_stale":
            return httpx.Response(200, json=fixture_raw)
        return httpx.Response(429, json={"code": "429"})

    async def _run() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        nonlocal mode
        sm = SpreadMonitor()
        v1_results = sm.fetch_multi_panels([panel_spec], client=_MockV1EmptyClient())
        mgr_v1 = ConnectionManager()
        ws_v1 = _FakeWS()
        await mgr_v1.connect(ws_v1)  # type: ignore[arg-type]
        mgr_v1.set_panel_subscription(ws_v1, [panel_spec])  # type: ignore[arg-type]

        class _PrebuiltMonitor:
            def fetch_multi_panels(self, _specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
                return v1_results

        await mgr_v1._broadcast_tick_v1(monitor=_PrebuiltMonitor())
        payload_v1 = json.loads(ws_v1.sent_texts[0])

        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(_v2_handler),
        )
        await collector.startup()
        try:
            mgr_v2 = ConnectionManager()
            ws_v2 = _FakeWS()
            await mgr_v2.connect(ws_v2)  # type: ignore[arg-type]
            mgr_v2.set_panel_subscription(ws_v2, [panel_spec])  # type: ignore[arg-type]
            await mgr_v2._broadcast_tick_v2(collector=collector)
            payload_v2_empty = json.loads(ws_v2.sent_texts[-1])

            # Poblar stale_cache con >=5 anuncios (sin escape) y luego forzar 429 -> stale_cache
            mode = "populate_stale"
            await mgr_v2._broadcast_tick_v2(collector=collector)
            mode = "fail"
            await mgr_v2._broadcast_tick_v2(collector=collector)
            payload_v2_stale = json.loads(ws_v2.sent_texts[-1])
        finally:
            await collector.aclose()

        return payload_v1, payload_v2_empty, payload_v2_stale

    p1, p2_empty, p2_stale = asyncio.run(_run())
    panel1 = p1["panels"][0]
    panel2_empty = p2_empty["panels"][0]
    panel2_stale = p2_stale["panels"][0]

    assert set(panel1.keys()) == set(panel2_empty.keys())
    assert set(panel1.keys()) == set(panel2_stale.keys())
    assert panel1["ads"] == [] and panel2_empty["ads"] == []
    assert panel2_stale["source"] == "stale_cache"


def test_payload_contract_parity_v1_vs_v2_mixed_promoted() -> None:
    """Paridad v1 vs v2 cuando hay anuncios is_promoted=True mezclados (hide_promoted=False)."""
    fixture_path = Path("tests/fixtures/bapi_sample_ves.json")
    fixture_raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    # Forzar 2 anuncios promocionados mezclados en el fixture (en item["adv"])
    if len(fixture_raw.get("data", [])) >= 2:
        fixture_raw["data"][0]["adv"]["privilegeDesc"] = "Promoted"
        fixture_raw["data"][0]["adv"]["privilegeType"] = 8
        fixture_raw["data"][1]["adv"]["privilegeDesc"] = None
        fixture_raw["data"][1]["adv"]["privilegeType"] = None

    parsed = BinanceSearchResponse.model_validate(fixture_raw)

    panel_spec = {
        "panel_id": "parity-promo",
        "asset": "USDT",
        "fiat": "VES",
        "trade_type": "SELL",
        "bank": "Todos",
        "amount_ves": 0,
        "merchant_only": False,
        "hide_promoted": False,
        "max_time_min": None,
        "sort_by": "PRICE",
        "rows": 10,
    }

    class _MockV1Client:
        def search_p2p_ads(self, **_kwargs: Any) -> BinanceSearchResponse:
            return parsed

    async def _v2_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=fixture_raw)

    async def _run() -> tuple[dict[str, Any], dict[str, Any]]:
        sm = SpreadMonitor()
        v1_results = sm.fetch_multi_panels([panel_spec], client=_MockV1Client())
        mgr_v1 = ConnectionManager()
        ws_v1 = _FakeWS()
        await mgr_v1.connect(ws_v1)  # type: ignore[arg-type]
        mgr_v1.set_panel_subscription(ws_v1, [panel_spec])  # type: ignore[arg-type]

        class _PrebuiltMonitor:
            def fetch_multi_panels(self, _specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
                return v1_results

        await mgr_v1._broadcast_tick_v1(monitor=_PrebuiltMonitor())
        payload_v1 = json.loads(ws_v1.sent_texts[0])

        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(_v2_handler),
        )
        await collector.startup()
        try:
            mgr_v2 = ConnectionManager()
            ws_v2 = _FakeWS()
            await mgr_v2.connect(ws_v2)  # type: ignore[arg-type]
            mgr_v2.set_panel_subscription(ws_v2, [panel_spec])  # type: ignore[arg-type]
            await mgr_v2._broadcast_tick_v2(collector=collector)
            payload_v2 = json.loads(ws_v2.sent_texts[0])
        finally:
            await collector.aclose()

        return payload_v1, payload_v2

    p1, p2 = asyncio.run(_run())
    panel1 = p1["panels"][0]
    panel2 = p2["panels"][0]
    assert set(panel1.keys()) == set(panel2.keys())
    assert any(ad.get("is_promoted") for ad in panel2["ads"])
    for field_name in ("ads", "depth_ranks", "best_price", "vwap_price", "source"):
        assert panel1[field_name] == panel2[field_name], f"Mismatch en {field_name}"
