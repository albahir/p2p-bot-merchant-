"""Pruebas unitarias Paso 3b: stale_cache (60s), escape hatch y escape_cache compartido (10s)."""

import asyncio
import json
import time
from typing import Any

import httpx

from src.api.routes.websockets import ConnectionManager
from src.core.panel_collector import PanelCollector, ProxyConfig


class _FakeWS:
    def __init__(self) -> None:
        self.accepted = False
        self.sent_texts: list[str] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_text(self, data: str) -> None:
        self.sent_texts.append(data)


def _ad_item(
    adv_no: str,
    *,
    price: str = "1090.00",
    bank: str = "PagoMovil",
    min_ves: str = "5000",
    max_ves: str = "200000",
) -> dict[str, Any]:
    return {
        "adv": {
            "advNo": adv_no,
            "tradeType": "SELL",
            "asset": "USDT",
            "fiatUnit": "VES",
            "price": price,
            "surplusAmount": "500.0",
            "minSingleTransAmount": min_ves,
            "maxSingleTransAmount": max_ves,
            "payTimeLimit": 15,
            "tradeMethods": [{"payType": bank, "tradeMethodName": bank}],
        },
        "advertiser": {
            "nickName": f"User_{adv_no}",
            "monthOrderCount": 400,
            "monthFinishRate": 0.99,
            "userType": "merchant",
        },
    }


def test_escape_hatch_and_shared_escape_cache_10s() -> None:
    """Página general sin Banesco dispara 1 escape; segundo tick y 2do panel con mismo ExactFilterKey hacen hit en caché."""
    calls: list[dict[str, Any]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        calls.append(body)
        if body["payTypes"] == ["Banesco"]:
            return httpx.Response(
                200,
                json={"code": "000000", "data": [_ad_item("BAN-1", bank="Banesco", max_ves="1000000")], "total": 1},
            )
        # Página general solo trae PagoMovil
        return httpx.Response(
            200,
            json={"code": "000000", "data": [_ad_item("PM-1", bank="PagoMovil")], "total": 1},
        )

    async def _run() -> None:
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            mgr = ConnectionManager()
            ws1 = _FakeWS()
            ws2 = _FakeWS()
            await mgr.connect(ws1)  # type: ignore[arg-type]
            await mgr.connect(ws2)  # type: ignore[arg-type]

            spec_banesco = {
                "panel_id": "p-ban",
                "asset": "USDT",
                "fiat": "VES",
                "trade_type": "SELL",
                "bank": "Banesco",
                "amount_ves": 100000,
                "merchant_only": False,
            }
            # Dos usuarios distintos con exactamente el mismo ExactFilterKey
            mgr.set_panel_subscription(ws1, [spec_banesco])  # type: ignore[arg-type]
            mgr.set_panel_subscription(ws2, [{**spec_banesco, "panel_id": "p-ban-2"}])  # type: ignore[arg-type]

            # Tick 1: 1 fetch mínimo + 1 solo escape compartido (el 2do panel hace hit en escape_cache)
            await mgr._broadcast_tick_v2(collector=collector)
            assert len(calls) == 2
            assert calls[0]["payTypes"] == []
            assert calls[1]["payTypes"] == ["Banesco"]
            assert collector._metrics["escape_cache_misses"] == 1
            assert collector._metrics["escape_cache_hits"] == 1

            msg1 = json.loads(ws1.sent_texts[0])
            msg2 = json.loads(ws2.sent_texts[0])
            assert [a["adv_no"] for a in msg1["panels"][0]["ads"]] == ["BAN-1"]
            assert [a["adv_no"] for a in msg2["panels"][0]["ads"]] == ["BAN-1"]

            # Tick 2 inmediato (< 10s): 1 fetch mínimo nuevo, 0 escapes HTTP nuevos (2 hits más en escape_cache)
            calls.clear()
            await mgr._broadcast_tick_v2(collector=collector)
            assert len(calls) == 1
            assert calls[0]["payTypes"] == []
            assert collector._metrics["escape_cache_hits"] == 3
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_stale_cache_serves_previous_ads_within_60s_and_falls_back_after_expiry() -> None:
    """Si fetch_deduped falla (<60s tras 200 previo), panel recibe source='stale_cache' con datos; sin previo -> error_fallback."""
    fail_upstream = False

    async def handler(_req: httpx.Request) -> httpx.Response:
        if fail_upstream:
            return httpx.Response(429, json={"code": "429"})
        return httpx.Response(
            200,
            json={"code": "000000", "data": [_ad_item(f"PM-{i}", bank="PagoMovil") for i in range(6)], "total": 6},
        )

    async def _run() -> None:
        nonlocal fail_upstream
        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            mgr = ConnectionManager()
            ws = _FakeWS()
            await mgr.connect(ws)  # type: ignore[arg-type]
            mgr.set_panel_subscription(
                ws,  # type: ignore[arg-type]
                [{"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Todos"}],
            )

            # 1) Tick 1 sano -> puebla _stale_cache
            await mgr._broadcast_tick_v2(collector=collector)
            m_ok = json.loads(ws.sent_texts[-1])
            assert m_ok["panels"][0]["source"] == "binance_bapi"
            assert len(m_ok["panels"][0]["ads"]) == 6

            # 2) Tick 2 falla con 429 -> sirve stale_cache (<60s)
            fail_upstream = True
            await mgr._broadcast_tick_v2(collector=collector)
            m_stale = json.loads(ws.sent_texts[-1])
            assert m_stale["panels"][0]["source"] == "stale_cache"
            assert len(m_stale["panels"][0]["ads"]) == 6
            assert collector._metrics["stale_cache_hits"] == 1

            # 3) Expira TTL de 60s -> error_fallback vacío
            for k in list(collector._stale_cache.keys()):
                _, ads = collector._stale_cache[k]
                collector._stale_cache[k] = (time.monotonic() - 120.0, ads)
            collector._cooldowns["direct"] = 0.0
            await mgr._broadcast_tick_v2(collector=collector)
            m_err = json.loads(ws.sent_texts[-1])
            assert m_err["panels"][0]["source"] == "error_fallback"
            assert m_err["panels"][0]["ads"] == []
            assert collector._metrics["error_fallback_count"] == 1
        finally:
            await collector.aclose()

    asyncio.run(_run())


def test_escape_failed_empty_returns_error_fallback_and_partial_keeps_source() -> None:
    """Ajuste B: len==0 y escape falla -> error_fallback; 0<len<5 y escape falla -> mantiene source real."""

    async def _run() -> None:
        async def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8"))
            if body.get("transAmount", 0) == 0:
                # Página general solo tiene Pago Móvil (2 anuncios) y 0 de Banesco
                return httpx.Response(
                    200,
                    json={
                        "code": "000000",
                        "data": [
                            {
                                "advNo": "pm1",
                                "price": 100.0,
                                "min_ves": 1000.0,
                                "max_ves": 200000.0,
                                "banks": ["Pago Móvil"],
                                "is_merchant": True,
                                "is_promoted": False,
                                "effective_time_min": 15,
                                "surplus_usdt": 100.0,
                                "month_orders": 50,
                                "finish_rate_pct": 99.0,
                                "nick_name": "PM1",
                            },
                            {
                                "advNo": "pm2",
                                "price": 101.0,
                                "min_ves": 1000.0,
                                "max_ves": 200000.0,
                                "banks": ["Pago Móvil"],
                                "is_merchant": True,
                                "is_promoted": False,
                                "effective_time_min": 15,
                                "surplus_usdt": 100.0,
                                "month_orders": 50,
                                "finish_rate_pct": 99.0,
                                "nick_name": "PM2",
                            },
                        ],
                        "total": 2,
                    },
                )
            return httpx.Response(429, json={"code": "429"})

        collector = PanelCollector(
            proxies=[ProxyConfig("direct", None)],
            transport_factory=lambda _p: httpx.MockTransport(handler),
        )
        await collector.startup()
        try:
            mgr = ConnectionManager()
            ws = _FakeWS()
            await mgr.connect(ws)  # type: ignore[arg-type]
            mgr.set_panel_subscription(
                ws,  # type: ignore[arg-type]
                [
                    {
                        "panel_id": "p-banesco-empty",
                        "asset": "USDT",
                        "fiat": "VES",
                        "trade_type": "SELL",
                        "bank": "Banesco",
                        "amount_ves": 100000,
                    },
                    {
                        "panel_id": "p-pm-partial",
                        "asset": "USDT",
                        "fiat": "VES",
                        "trade_type": "SELL",
                        "bank": "Pago Móvil",
                        "amount_ves": 50000,
                    },
                ],
            )
            await mgr._broadcast_tick_v2(collector=collector)
            msg = json.loads(ws.sent_texts[-1])
            by_id = {p["panel_id"]: p for p in msg["panels"]}

            # Caso 1: len == 0 y escape falla por 429/cooldown -> error_fallback
            assert by_id["p-banesco-empty"]["ads"] == []
            assert by_id["p-banesco-empty"]["source"] == "error_fallback"

            # Caso 2: 0 < len < 5 y escape falla -> conserva source="binance_bapi" y ads reales
            assert len(by_id["p-pm-partial"]["ads"]) == 2
            assert by_id["p-pm-partial"]["source"] == "binance_bapi"
        finally:
            await collector.aclose()

    asyncio.run(_run())
