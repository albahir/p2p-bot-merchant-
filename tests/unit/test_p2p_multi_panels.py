"""Tests TDD para el Tablero Multi-Panel Binance P2P (7 paneles por defecto + filtros independientes)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from src.core.binance_schemas import (
    BinanceAdDetail,
    BinanceAdvertiserInfo,
    BinanceSearchOrderItem,
    BinanceSearchResponse,
    BinanceTradeMethod,
    TradeTypeEnum,
)
from src.core.spread_monitor import SpreadMonitor


class StubMultiPanelBinanceClient:
    """Cliente stub determinista para verificar deduplicación, filtros independientes y banderas reales."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def search_p2p_ads(
        self,
        asset: str = "USDT",
        fiat: str = "VES",
        trade_type: str = "BUY",
        page: int = 1,
        rows: int = 10,
        pay_types: list[str] | None = None,
        trans_amount: float | None = None,
        merchant_check: bool = False,
        use_public_bapi: bool = False,
    ) -> BinanceSearchResponse:
        self.calls.append(
            {
                "asset": asset,
                "fiat": fiat,
                "trade_type": trade_type,
                "rows": rows,
                "pay_types": list(pay_types or []),
                "trans_amount": trans_amount,
                "merchant_check": merchant_check,
                "use_public_bapi": use_public_bapi,
            }
        )
        bank_code = (pay_types or ["Banesco"])[0]
        base_price = 1098.00 if trade_type == "BUY" else 1095.40
        if asset == "USDC":
            base_price -= 3.00

        items = [
            # 1) Anuncio promocionado fuera de punta
            BinanceSearchOrderItem(
                adv=BinanceAdDetail(
                    advNo=f"PROMO-{asset}-{trade_type}",
                    tradeType=TradeTypeEnum(trade_type),
                    asset=asset,
                    fiatUnit=fiat,
                    price=f"{base_price + (45.0 if trade_type == 'BUY' else -45.0):.2f}",
                    surplusAmount="15204.76",
                    minSingleTransAmount="60000.00",
                    maxSingleTransAmount="5000000.00",
                    payTimeLimit=15,
                    classify="profession",
                    privilegeDesc="Promoted Ad",
                    privilegeType=1,
                    tradeMethods=[
                        BinanceTradeMethod(payType=bank_code, tradeMethodName=bank_code),
                        BinanceTradeMethod(payType="PagoMovil", tradeMethodName="Pago Móvil"),
                    ],
                ),
                advertiser=BinanceAdvertiserInfo(
                    nickName="Primeramente_Dios",
                    monthOrderCount=2731,
                    monthFinishRate=1.0,
                    userType="merchant",
                    userIdentity="PRO_MERCHANT",
                    positiveRate=0.9972,
                ),
            ),
            # 2) Anuncio competitivo con >300 órdenes pero NO verificado (userType="user")
            BinanceSearchOrderItem(
                adv=BinanceAdDetail(
                    advNo=f"UNVERIF-{asset}-{trade_type}",
                    tradeType=TradeTypeEnum(trade_type),
                    asset=asset,
                    fiatUnit=fiat,
                    price=f"{base_price:.2f}",
                    surplusAmount="712.45",
                    minSingleTransAmount="70000.00",
                    maxSingleTransAmount="500000.00",
                    payTimeLimit=15,
                    classify="mass",
                    tradeMethods=[
                        BinanceTradeMethod(payType=bank_code, tradeMethodName=bank_code),
                    ],
                ),
                advertiser=BinanceAdvertiserInfo(
                    nickName="Jat-Import",
                    monthOrderCount=842,
                    monthFinishRate=1.0,
                    userType="user",
                    positiveRate=0.985,
                ),
            ),
            # 3) Anuncio competitivo verificado real (userType="merchant")
            BinanceSearchOrderItem(
                adv=BinanceAdDetail(
                    advNo=f"VERIF-{asset}-{trade_type}",
                    tradeType=TradeTypeEnum(trade_type),
                    asset=asset,
                    fiatUnit=fiat,
                    price=f"{base_price + (0.40 if trade_type == 'BUY' else -0.40):.2f}",
                    surplusAmount="1287.55",
                    minSingleTransAmount="100000.00",
                    maxSingleTransAmount="2000000.00",
                    payTimeLimit=30,
                    classify="mass",
                    tradeMethods=[
                        BinanceTradeMethod(payType=bank_code, tradeMethodName=bank_code),
                    ],
                ),
                advertiser=BinanceAdvertiserInfo(
                    nickName="CambiosVzlaVerif",
                    monthOrderCount=1540,
                    monthFinishRate=0.994,
                    userType="merchant",
                    userIdentity="MASS_MERCHANT",
                    positiveRate=0.999,
                    avgReleaseTimeOfLatest30day=150.0,  # 2.5 min
                    avgPayTimeOfLatest30day=160.0,      # 2.7 min
                ),
            ),
            # 4) Anuncio lento de 45 min para validar filtro max_time_min
            BinanceSearchOrderItem(
                adv=BinanceAdDetail(
                    advNo=f"SLOW45-{asset}-{trade_type}",
                    tradeType=TradeTypeEnum(trade_type),
                    asset=asset,
                    fiatUnit=fiat,
                    price=f"{base_price + (0.60 if trade_type == 'BUY' else -0.60):.2f}",
                    surplusAmount="900.00",
                    minSingleTransAmount="50000.00",
                    maxSingleTransAmount="1500000.00",
                    payTimeLimit=45,
                    classify="mass",
                    tradeMethods=[
                        BinanceTradeMethod(payType=bank_code, tradeMethodName=bank_code),
                    ],
                ),
                advertiser=BinanceAdvertiserInfo(
                    nickName="TraderLento45",
                    monthOrderCount=410,
                    monthFinishRate=0.97,
                    userType="merchant",
                    positiveRate=0.98,
                ),
            ),
        ]

        if merchant_check:
            items = [it for it in items if it.advertiser.userType == "merchant"]

        return BinanceSearchResponse(
            code="000000",
            success=True,
            total=145,
            data=items[:rows],
        )


def test_single_panel_strict_verification_promoted_and_liquidity_metrics() -> None:
    """is_merchant NO debe dar falso positivo por >=300 órdenes; debe detectar promocionados y liquidez."""
    client = StubMultiPanelBinanceClient()
    monitor = SpreadMonitor()

    panel = monitor.fetch_single_panel_ads(
        panel_id="p-banesco-sell",
        asset="USDT",
        fiat="VES",
        trade_type="SELL",
        bank="Banesco",
        amount_ves=120000.0,
        merchant_only=False,
        hide_promoted=False,
        sort_by="PRICE",
        rows=10,
        client=client,
    )

    assert panel["panel_id"] == "p-banesco-sell"
    assert panel["asset"] == "USDT"
    assert panel["trade_type"] == "SELL"
    assert panel["trans_amount_ves"] == 120000.0
    assert panel["total_ads"] == 145
    assert len(panel["ads"]) == 4

    promo_ad, jat_ad, verif_ad, slow_ad = panel["ads"]

    # Anuncio 1: Promocionado y Pro Merchant verificado
    assert promo_ad["nick_name"] == "Primeramente_Dios"
    assert promo_ad["is_promoted"] is True
    assert promo_ad["is_merchant"] is True
    assert promo_ad["is_pro_merchant"] is True
    assert promo_ad["positive_rate_pct"] == 99.7
    assert promo_ad["pay_time_limit_min"] == 15

    # Anuncio 2: Jat-Import tiene 842 órdenes pero userType='user' -> NO es verificado
    assert jat_ad["nick_name"] == "Jat-Import"
    assert jat_ad["month_orders"] == 842
    assert jat_ad["is_merchant"] is False
    assert jat_ad["is_pro_merchant"] is False
    assert jat_ad["is_promoted"] is False
    assert jat_ad["price"] == 1095.40
    assert jat_ad["surplus_usdt"] == 712.45

    # Anuncio 3: Verificado estándar con liberación/pago rápido (2.5m / 2.7m)
    assert verif_ad["nick_name"] == "CambiosVzlaVerif"
    assert verif_ad["is_merchant"] is True
    assert slow_ad["pay_time_limit_min"] == 45

    # Mejor precio orgánico ignora el anuncio promocionado fuera de mercado (1050.40 vs 1095.40)
    assert panel["best_price"] == 1095.40
    assert panel["verified_count"] == 3
    assert panel["unverified_count"] == 1
    assert panel["visible_liquidity_crypto"] == round(15204.76 + 712.45 + 1287.55 + 900.00, 2)
    assert client.calls[0]["trans_amount"] == 120000.0
    assert client.calls[0]["pay_types"] == ["Banesco"]


def test_single_panel_hide_promoted_and_sorting_modes() -> None:
    """hide_promoted debe excluir anuncios pagados y sort_by='ORDERS' ordenar por órdenes mensuales."""
    client = StubMultiPanelBinanceClient()
    monitor = SpreadMonitor()

    panel = monitor.fetch_single_panel_ads(
        panel_id="p-usdc",
        asset="USDC",
        fiat="VES",
        trade_type="BUY",
        bank="Mercantil",
        amount_ves=500000.0,
        merchant_only=False,
        hide_promoted=True,
        sort_by="ORDERS",
        rows=10,
        client=client,
    )

    assert panel["asset"] == "USDC"
    assert all(not ad["is_promoted"] for ad in panel["ads"])
    assert [ad["nick_name"] for ad in panel["ads"]] == ["CambiosVzlaVerif", "Jat-Import", "TraderLento45"]
    assert panel["verified_count"] == 2
    assert panel["unverified_count"] == 1


def test_single_panel_time_filter_and_fast_panel_cache_ttl() -> None:
    """max_time_min debe filtrar por 15 min o 3 min (avg_pay/release o pay_time_limit) y caché <= 2.0s (Fase 1)."""
    from src.core import spread_monitor as sm_mod

    assert 1.0 <= sm_mod.PANEL_CACHE_TTL_SECONDS <= 2.0

    client = StubMultiPanelBinanceClient()
    monitor = SpreadMonitor()

    # Con <= 15 min excluye a TraderLento45 (45 min) y conserva los de 15 min
    p15 = monitor.fetch_single_panel_ads(
        panel_id="p-15m",
        asset="USDT",
        trade_type="SELL",
        bank="Banesco",
        max_time_min=15,
        hide_promoted=True,
        rows=10,
        client=client,
    )
    assert p15["max_time_min"] == 15
    assert [a["nick_name"] for a in p15["ads"]] == ["Jat-Import", "CambiosVzlaVerif"]

    # Con <= 3 min conserva a CambiosVzlaVerif (avg_pay_min = 2.7 <= 3 min)
    p3 = monitor.fetch_single_panel_ads(
        panel_id="p-3m",
        asset="USDT",
        trade_type="SELL",
        bank="Banesco",
        max_time_min=3,
        hide_promoted=True,
        rows=10,
        client=client,
    )
    assert p3["max_time_min"] == 3
    assert [a["nick_name"] for a in p3["ads"]] == ["CambiosVzlaVerif"]
    assert p3["ads"][0]["effective_time_min"] == 2.7
    assert p3["min_available_time_min"] == 2.7


def test_batch_multi_panels_supports_7_plus_panels_and_deduplicates_calls() -> None:
    """fetch_multi_panels debe resolver 8 paneles (7 por defecto + 1 extra) deduplicando consultas idénticas."""
    client = StubMultiPanelBinanceClient()
    monitor = SpreadMonitor()

    panels_req = [
        {"panel_id": "p1", "asset": "USDT", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0},
        {"panel_id": "p2", "asset": "USDT", "trade_type": "BUY", "bank": "Banesco", "amount_ves": 100000.0},
        {"panel_id": "p3", "asset": "USDT", "trade_type": "SELL", "bank": "Venezuela", "amount_ves": 100000.0},
        {"panel_id": "p4", "asset": "USDT", "trade_type": "BUY", "bank": "Venezuela", "amount_ves": 100000.0},
        {"panel_id": "p5", "asset": "USDT", "trade_type": "SELL", "bank": "Mercantil", "amount_ves": 100000.0},
        {"panel_id": "p6", "asset": "USDT", "trade_type": "BUY", "bank": "Pago Móvil", "amount_ves": 50000.0},
        {"panel_id": "p7", "asset": "USDC", "trade_type": "BUY", "bank": "Todos", "amount_ves": 100000.0},
        # p8 tiene exactamente la misma consulta upstream que p1 pero con hide_promoted=True y max_time_min=15 en post-filtro
        {
            "panel_id": "p8",
            "asset": "USDT",
            "trade_type": "SELL",
            "bank": "Banesco",
            "amount_ves": 100000.0,
            "hide_promoted": True,
            "max_time_min": 15,
        },
    ]

    results = monitor.fetch_multi_panels(panels_req, client=client)

    assert len(results) == 8
    assert [r["panel_id"] for r in results] == ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"]
    # p1..p7 son 7 libros distintos y p8 comparte exactamente la misma llamada upstream que p1 (7 en lugar de 8)
    assert len(client.calls) == 7
    assert all(call["rows"] == 20 for call in client.calls)
    assert len(results[0]["ads"]) == 4
    assert len(results[7]["ads"]) == 2


def test_api_batch_panels_route_and_schema_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """POST /api/spreads/panels debe validar allowlist de activos/límite de paneles y retornar BatchPanelsResponse."""
    from src.api.routes.spreads import get_batch_orderbook_panels
    from src.api.schemas.spreads import BatchPanelsRequest, PanelQueryItem

    # Activo inválido o inyección debe fallar validación Pydantic
    with pytest.raises(ValidationError):
        PanelQueryItem(panel_id="bad", asset="USDT;DROP", trade_type="BUY")

    stub_client = StubMultiPanelBinanceClient()
    orig_fetch = SpreadMonitor.fetch_multi_panels

    monkeypatch.setattr(
        SpreadMonitor,
        "fetch_multi_panels",
        lambda self, panels, client=None: orig_fetch(self, panels, client=stub_client),
    )

    req = BatchPanelsRequest(
        panels=[
            PanelQueryItem(
                panel_id=f"tab-{i}",
                asset="USDT",
                trade_type="BUY" if i % 2 == 0 else "SELL",
                bank="Banesco",
                max_time_min=15 if i == 1 else None,
            )
            for i in range(1, 8)
        ]
    )
    resp = get_batch_orderbook_panels(req)
    assert len(resp.panels) == 7
    assert resp.panels[0].panel_id == "tab-1"
    assert resp.panels[0].max_time_min == 15
    assert len(resp.panels[0].ads) == 3


def test_spreads_endpoints_handle_binance_http_rate_limit_and_db_errors_without_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ante 429/403/503/-1021 de Binance o fallo transitorio de BD en BCV, la Matriz no debe devolver HTTP 500."""
    import httpx
    from fastapi.testclient import TestClient
    from sqlalchemy.exc import OperationalError

    from src.api.main import create_app
    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import (
        BinanceAuthError,
        BinanceP2PClient,
        BinanceTransientError,
        BinanceWeightExceededError,
    )
    from src.core.spread_monitor import BankRateQuote

    sm_mod.reset_panel_runtime_state()

    app = create_app(skip_lifespan=True)
    client = TestClient(app, raise_server_exceptions=False)

    req = httpx.Request("POST", "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search")
    res_503 = httpx.Response(503, request=req)
    http_503 = httpx.HTTPStatusError("Upstream 503", request=req, response=res_503)

    for exc in (
        http_503,
        BinanceWeightExceededError("Rate limit 429"),
        BinanceAuthError("WAF 403"),
        BinanceTransientError("-1021 drift"),
    ):
        sm_mod.reset_panel_runtime_state()
        monkeypatch.setattr(
            BinanceP2PClient,
            "search_p2p_ads",
            lambda *a, _exc=exc, **kw: (_ for _ in ()).throw(_exc),
        )
        r_panels = client.post(
            "/api/spreads/panels",
            json={
                "panels": [
                    {
                        "panel_id": "p1",
                        "asset": "USDT",
                        "fiat": "VES",
                        "trade_type": "SELL",
                        "bank": "Banesco",
                    }
                ]
            },
        )
        assert r_panels.status_code == 200, f"HTTP 500 inesperado en /panels para {type(exc).__name__}: {r_panels.text}"
        body_panels = r_panels.json()
        assert body_panels["panels"][0]["source"] == "error_fallback"
        assert body_panels["panels"][0]["ads"] == []

        r_book = client.get("/api/spreads/orderbook?amount_usdt=100&bank=Todos")
        assert r_book.status_code == 200, f"HTTP 500 inesperado en /orderbook para {type(exc).__name__}: {r_book.text}"
        body_book = r_book.json()
        assert body_book["source"] == "error_fallback"
        assert body_book["buy_ads"] == []
        assert body_book["sell_ads"] == []

    # Resiliencia ante fallo de BD al resolver BCV en /api/spreads/matrix
    monkeypatch.setattr(
        SpreadMonitor,
        "fetch_live_quotes",
        lambda *a, **kw: [BankRateQuote("Banesco", buy_rate=1095.0, sell_rate=1102.0, total_ads=10)],
    )
    monkeypatch.setattr(
        "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
        lambda *a, **kw: (_ for _ in ()).throw(OperationalError("SELECT 1", {}, Exception("Neon timeout"))),
    )
    monkeypatch.setattr(
        "src.reporting.bcv_service.BCVService.fetch_full_rates",
        lambda self: {"usd": 939.32, "eur": 1016.66, "fecha_valor": "2026-12-12", "source": "bcv_live"},
    )
    r_matrix = client.get("/api/spreads/matrix?amount_usdt=100&merchant_only=false")
    assert r_matrix.status_code == 200, f"HTTP 500 inesperado en /matrix: {r_matrix.text}"
    assert r_matrix.json()["bcv_official_usd"] == 939.32


def test_phase1_singleflight_coalesces_concurrent_identical_panel_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10 solicitudes simultáneas por el mismo panel sin caché deben disparar solo 1 llamada upstream a Binance."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    call_lock = threading.Lock()
    call_count = 0

    def slow_search(self, **kwargs):
        nonlocal call_count
        with call_lock:
            call_count += 1
        time.sleep(0.12)
        return stub.search_p2p_ads(**kwargs)

    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", slow_search)

    panel_cfg = [{"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0}]
    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [pool.submit(lambda: SpreadMonitor().fetch_multi_panels(panel_cfg)) for _ in range(10)]
        responses = [f.result() for f in futures]

    assert call_count == 1, f"Singleflight esperaba 1 consulta upstream, pero ejecutó {call_count}"
    assert all(len(r) == 1 and len(r[0]["ads"]) > 0 and r[0]["source"] == "binance_bapi" for r in responses)


def test_phase1_circuit_breaker_opens_on_429_and_recovers_after_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ante HTTP 429/WeightExceeded, el circuit breaker corta ráfagas y se recupera al vencer cooldown."""
    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient, BinanceWeightExceededError

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    call_count = 0
    should_fail = True

    def mocked_search(self, **kwargs):
        nonlocal call_count
        call_count += 1
        if should_fail:
            raise BinanceWeightExceededError("429 Too Many Requests")
        return stub.search_p2p_ads(**kwargs)

    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", mocked_search)

    panel_cfg = [{"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0}]
    first = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert first[0]["source"] == "error_fallback"
    assert call_count == 1

    # Llamada inmediata con breaker abierto NO debe volver a golpear a Binance
    second = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert second[0]["source"] == "error_fallback"
    assert call_count == 1, "El circuit breaker abierto debe evitar golpear a Binance durante el cooldown"

    # Al vencer el cooldown y recuperarse Binance, retoma lecturas normales
    should_fail = False
    sm_mod.clear_bapi_breakers()
    third = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert third[0]["source"] == "binance_bapi"
    assert len(third[0]["ads"]) > 0
    assert call_count == 2


def test_phase1_shared_keepalive_public_client_reused_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El cliente público Keep-Alive debe reutilizarse entre peticiones sin cerrarse tras cada llamada."""
    from src.core import spread_monitor as sm_mod

    monkeypatch.delenv("P2P_BAPI_PROXY_URLS", raising=False)
    sm_mod.reset_panel_runtime_state()
    c1 = sm_mod._get_shared_public_binance_client()
    c2 = sm_mod._get_shared_public_binance_client()
    assert c1 is c2
    sm_mod.reset_panel_runtime_state()


def test_panel_ads_expose_merchant_tiers_and_preserve_005_tolerance() -> None:
    """Los anuncios deben mapear Bronce/Plata/Oro desde vipLevel (no userGrade), evitar falsos PRO por classify y preservar .005."""
    item_bronze = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="B-1",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1095.405",
            surplusAmount="5988.02",
            minSingleTransAmount="5000.00",
            maxSingleTransAmount="6556.00",
            payTimeLimit=15,
            classify="profession",
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="ElMuSa30",
            monthOrderCount=1709,
            monthFinishRate=0.989,
            positiveRate=0.9968,
            userType="merchant",
            userIdentity="MASS_MERCHANT",
            userGrade=3,
            vipLevel=1,
            badges=["Ordinary"],
        ),
    )
    item_silver = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="S-1",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1095.205",
            surplusAmount="1500.00",
            minSingleTransAmount="1000.00",
            maxSingleTransAmount="100000.00",
            payTimeLimit=15,
            classify="profession",
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="Kembatrader",
            monthOrderCount=2100,
            monthFinishRate=0.99,
            userType="merchant",
            userIdentity="MASS_MERCHANT",
            userGrade=3,
            vipLevel=2,
            badges=["Ordinary"],
        ),
    )
    item_gold_pro = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="G-1",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1095.005",
            surplusAmount="1200.00",
            minSingleTransAmount="1000.00",
            maxSingleTransAmount="100000.00",
            payTimeLimit=15,
            classify="profession",
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="LopezInvestment",
            monthOrderCount=5000,
            monthFinishRate=0.995,
            userType="merchant",
            userIdentity="MASS_MERCHANT",
            userGrade=3,
            vipLevel=3,
            badges=["Ordinary", "Pro"],
        ),
    )
    item_merchant_no_tier = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="M-0",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1094.80",
            surplusAmount="800.00",
            minSingleTransAmount="1000.00",
            maxSingleTransAmount="50000.00",
            payTimeLimit=15,
            classify="profession",
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="NuevoComerciante",
            monthOrderCount=120,
            monthFinishRate=0.98,
            userType="merchant",
            userIdentity="MASS_MERCHANT",
            userGrade=3,
            vipLevel=None,
            badges=["Ordinary"],
        ),
    )
    item_unverified_with_grade = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="U-1",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1086.002",
            surplusAmount="495.50",
            minSingleTransAmount="300.00",
            maxSingleTransAmount="4000000.00",
            payTimeLimit=15,
            tradeMethods=[BinanceTradeMethod(payType="PagoMovil", tradeMethodName="Pago Movil")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="lysarcia2106",
            monthOrderCount=82,
            monthFinishRate=0.943,
            userType="user",
            userIdentity=None,
            userGrade=2,
            vipLevel=None,
        ),
    )

    sm = SpreadMonitor()
    ser_bronze = sm._serialize_orderbook_ad(item_bronze, "BUY", "USDT", "VES")
    ser_silver = sm._serialize_orderbook_ad(item_silver, "BUY", "USDT", "VES")
    ser_gold = sm._serialize_orderbook_ad(item_gold_pro, "BUY", "USDT", "VES")
    ser_no_tier = sm._serialize_orderbook_ad(item_merchant_no_tier, "BUY", "USDT", "VES")
    ser_unverified = sm._serialize_orderbook_ad(item_unverified_with_grade, "BUY", "USDT", "VES")

    assert ser_bronze["is_merchant"] is True
    assert ser_bronze["is_pro_merchant"] is False
    assert ser_bronze["merchant_tier"] == "BRONZE"
    assert ser_bronze["price"] == 1095.405

    assert ser_silver["is_merchant"] is True
    assert ser_silver["is_pro_merchant"] is False
    assert ser_silver["merchant_tier"] == "SILVER"

    assert ser_gold["is_merchant"] is True
    assert ser_gold["is_pro_merchant"] is True
    assert ser_gold["merchant_tier"] == "GOLD"
    assert ser_gold["price"] == 1095.005

    assert ser_no_tier["is_merchant"] is True
    assert ser_no_tier["is_pro_merchant"] is False
    assert ser_no_tier["merchant_tier"] == "NONE"

    assert ser_unverified["is_merchant"] is False
    assert ser_unverified["is_pro_merchant"] is False
    assert ser_unverified["merchant_tier"] == "NONE"

    # Tolerancia 0.005 en filtro anti-señuelo: 0.45% (<0.005) NO se filtra; 0.60% (>0.005) SÍ se filtra
    ads_within_tol = [
        {"price": 100.00, "finish_rate_pct": 80.0, "is_promoted": False},
        {"price": 100.45, "finish_rate_pct": 99.0, "is_promoted": False},
        {"price": 100.50, "finish_rate_pct": 99.0, "is_promoted": False},
    ]
    assert SpreadMonitor.select_organic_orderbook_ads(ads_within_tol, is_sell_tab=False)[0]["price"] == 100.00

    ads_over_tol = [
        {"price": 100.00, "finish_rate_pct": 80.0, "is_promoted": False},
        {"price": 100.60, "finish_rate_pct": 99.0, "is_promoted": False},
        {"price": 100.70, "finish_rate_pct": 99.0, "is_promoted": False},
    ]
    assert SpreadMonitor.select_organic_orderbook_ads(ads_over_tol, is_sell_tab=False)[0]["price"] == 100.60


def test_swr_stale_cache_serves_last_valid_ads_when_breaker_trips_or_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ante 429 o Circuit Breaker abierto tras una lectura válida previa, debe servir stale_cache sin vaciar paneles."""
    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient, BinanceWeightExceededError

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    fake_now = [1000.0]
    should_fail = False
    call_count = 0

    def mocked_search(self, **kwargs):
        nonlocal call_count
        call_count += 1
        if should_fail:
            raise BinanceWeightExceededError("429 Too Many Requests")
        return stub.search_p2p_ads(**kwargs)

    monkeypatch.setattr(sm_mod.time, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", mocked_search)

    panel_cfg = [
        {"panel_id": "p1", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0}
    ]
    panel_filtered_local = [
        {
            "panel_id": "p1",
            "asset": "USDT",
            "fiat": "VES",
            "trade_type": "SELL",
            "bank": "Banesco",
            "amount_ves": 100000.0,
            "hide_promoted": True,
            "max_time_min": 15,
        }
    ]

    # 1) Primera carga exitosa alimenta caché fresca y caché stale SWR
    first = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert first[0]["source"] == "binance_bapi"
    assert len(first[0]["ads"]) == 4
    assert first[0]["best_price"] > 0
    assert call_count == 1

    # 2) Toggle local (hide_promoted + max_time_min) dentro del TTL fresco NO debe golpear a Binance
    local_hit = SpreadMonitor().fetch_multi_panels(panel_filtered_local)
    assert local_hit[0]["source"] == "binance_bapi"
    assert len(local_hit[0]["ads"]) == 2
    assert call_count == 1

    # 3) Expira caché fresca (>2s), Binance responde 429 -> devuelve stale_cache con anuncios intactos
    fake_now[0] += 3.0
    should_fail = True
    third = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert third[0]["source"] == "stale_cache"
    assert len(third[0]["ads"]) == 4
    assert third[0]["best_price"] > 0
    assert call_count == 2

    # 4) Con breaker abierto e inmediato (t+4s), sigue sirviendo stale_cache sin tocar Binance
    fake_now[0] += 1.0
    fourth = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert fourth[0]["source"] == "stale_cache"
    assert len(fourth[0]["ads"]) == 4
    assert call_count == 2

    # 5) Si supera PANEL_STALE_TTL_SECONDS y el breaker sigue abierto, degrada a error_fallback
    fake_now[0] += sm_mod.PANEL_STALE_TTL_SECONDS + 1.0
    sm_mod._BAPI_CIRCUIT_BREAKER_UNTIL = fake_now[0] + 5.0
    expired = SpreadMonitor().fetch_multi_panels(panel_cfg)
    assert expired[0]["source"] == "error_fallback"
    assert expired[0]["ads"] == []
    sm_mod.reset_panel_runtime_state()


def test_mixed_usdt_and_usdc_panels_never_collide_in_batch_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Consultar USDT y USDC en el mismo lote debe despachar ambos activos a Binance sin colisión de caché."""
    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", stub.search_p2p_ads)

    panels_req = [
        {
            "panel_id": "p-usdt-buy",
            "asset": "USDT",
            "fiat": "VES",
            "trade_type": "BUY",
            "bank": "Mercantil",
            "amount_ves": 100000.0,
            "hide_promoted": True,
        },
        {
            "panel_id": "p-usdc-buy",
            "asset": "USDC",
            "fiat": "VES",
            "trade_type": "BUY",
            "bank": "Mercantil",
            "amount_ves": 100000.0,
            "hide_promoted": True,
        },
        {
            "panel_id": "p-usdc-sell",
            "asset": "USDC",
            "fiat": "VES",
            "trade_type": "SELL",
            "bank": "Mercantil",
            "amount_ves": 100000.0,
            "hide_promoted": True,
        },
    ]

    results = SpreadMonitor().fetch_multi_panels(panels_req)
    assert len(results) == 3

    by_id = {r["panel_id"]: r for r in results}
    assert by_id["p-usdt-buy"]["asset"] == "USDT"
    assert by_id["p-usdc-buy"]["asset"] == "USDC"
    assert by_id["p-usdc-sell"]["asset"] == "USDC"

    # En StubMultiPanelBinanceClient, USDC cotiza -3.00 respecto a USDT en BUY
    assert by_id["p-usdt-buy"]["best_price"] == 1098.00
    assert by_id["p-usdc-buy"]["best_price"] == 1095.00
    assert by_id["p-usdc-sell"]["best_price"] == 1092.40
    assert all(ad["asset"] == "USDC" for ad in by_id["p-usdc-buy"]["ads"])
    assert all(ad["asset"] == "USDT" for ad in by_id["p-usdt-buy"]["ads"])

    called_pairs = {(c["asset"], c["trade_type"], tuple(c["pay_types"])) for c in stub.calls}
    assert ("USDT", "BUY", ("Mercantil",)) in called_pairs
    assert ("USDC", "BUY", ("Mercantil",)) in called_pairs
    assert ("USDC", "SELL", ("Mercantil",)) in called_pairs
    sm_mod.reset_panel_runtime_state()


def test_panel_exposes_depth_ranks_for_positioning_and_user_binance_nickname_persists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_build_panel_response expone depth_ranks (Top 20) y User guarda binance_nickname sin exponer secretos."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from src.api.schemas.auth import UserPublicResponse
    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient
    from src.data.database import Base
    from src.data.models import User

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", stub.search_p2p_ads)

    panel = SpreadMonitor().fetch_single_panel_ads(
        panel_id="p-depth",
        asset="USDC",
        fiat="VES",
        trade_type="BUY",
        bank="Mercantil",
        amount_ves=100000.0,
        rows=2,  # Solo 2 tarjetas visibles en UI, pero depth_ranks conserva todos hasta 20
    )
    assert len(panel["ads"]) == 2
    assert len(panel["depth_ranks"]) == 4
    assert panel["depth_ranks"][0]["nick_name"] == "Primeramente_Dios"
    assert panel["depth_ranks"][1]["rank_organic"] == 1
    assert panel["depth_ranks"][1]["nick_name"] == "Jat-Import"

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)()
    try:
        user = User(
            username="comerciante1",
            password_hash="pbkdf2_sha256$test",
            role="TRADER",
            binance_nickname="MiComercioP2P",
        )
        session.add(user)
        session.commit()
        session.refresh(user)
        pub = UserPublicResponse.model_validate(user)
        assert pub.binance_nickname == "MiComercioP2P"
    finally:
        session.close()
    sm_mod.reset_panel_runtime_state()


def test_contabo_shared_executor_per_book_breaker_and_adaptive_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Contabo debe usar pool compartido estable (sin explosión de hilos), breaker aislado por libro y TTL adaptativo."""
    from concurrent.futures import ThreadPoolExecutor

    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient, BinanceWeightExceededError

    sm_mod.reset_panel_runtime_state()
    stub = StubMultiPanelBinanceClient()
    fake_now = [2000.0]
    failing_books: set[tuple[str, str]] = {("USDC", "BUY")}
    calls_by_book: dict[tuple[str, str], int] = {}

    def book_aware_search(self, **kwargs):
        key = (str(kwargs.get("asset")), str(kwargs.get("trade_type")))
        calls_by_book[key] = calls_by_book.get(key, 0) + 1
        if key in failing_books:
            raise BinanceWeightExceededError("429 on single book")
        return stub.search_p2p_ads(**kwargs)

    monkeypatch.setattr(sm_mod.time, "monotonic", lambda: fake_now[0])
    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", book_aware_search)

    assert sm_mod.MAX_BAPI_UPSTREAM_CONCURRENCY >= 8
    exec_one = sm_mod._get_shared_bapi_executor()
    exec_two = sm_mod._get_shared_bapi_executor()
    assert exec_one is exec_two

    created_pools = 0
    orig_tpe = sm_mod.ThreadPoolExecutor

    class CountingExecutor(orig_tpe):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            nonlocal created_pools
            created_pools += 1
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(sm_mod, "ThreadPoolExecutor", CountingExecutor)

    with ThreadPoolExecutor(max_workers=12) as caller_pool:
        futures = [
            caller_pool.submit(
                lambda: SpreadMonitor().fetch_multi_panels([
                    {"panel_id": "p-usdt", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0},
                    {"panel_id": "p-usdc", "asset": "USDC", "fiat": "VES", "trade_type": "BUY", "bank": "Mercantil", "amount_ves": 100000.0},
                ])
            )
            for _ in range(12)
        ]
        all_batches = [f.result() for f in futures]

    # Ningún hilo adicional por petición: todo corre sobre el ejecutor compartido
    assert created_pools == 0
    first_by_id = {p["panel_id"]: p for p in all_batches[0]}
    assert first_by_id["p-usdt"]["source"] == "binance_bapi"
    assert len(first_by_id["p-usdt"]["ads"]) > 0
    assert first_by_id["p-usdc"]["source"] == "error_fallback"

    # El breaker del libro USDC/BUY quedó abierto y NO congeló USDT/SELL ni volvió a golpear Binance durante el cooldown
    usdc_calls_before = calls_by_book[("USDC", "BUY")]
    fake_now[0] += 2.2  # Expiró caché fresca de USDT (2.0s), sigue vivo el cooldown de USDC (4.0s)
    follow_up = SpreadMonitor().fetch_multi_panels([
        {"panel_id": "p-usdt", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 100000.0},
        {"panel_id": "p-usdc", "asset": "USDC", "fiat": "VES", "trade_type": "BUY", "bank": "Mercantil", "amount_ves": 100000.0},
    ])
    follow_by_id = {p["panel_id"]: p for p in follow_up}
    assert follow_by_id["p-usdt"]["source"] == "binance_bapi"
    assert follow_by_id["p-usdc"]["source"] == "error_fallback"
    assert calls_by_book[("USDC", "BUY")] == usdc_calls_before

    # Respuestas vacías válidas deben cachearse para no martillar Binance cada tick
    sm_mod.reset_panel_runtime_state()
    failing_books.clear()
    empty_calls = 0

    def empty_search(self, **kwargs):
        nonlocal empty_calls
        empty_calls += 1
        return BinanceSearchResponse(code="000000", message=None, data=[], total=0, success=True)

    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", empty_search)
    req_empty = [{"panel_id": "p-empty", "asset": "USDT", "fiat": "VES", "trade_type": "SELL", "bank": "Banesco", "amount_ves": 99999999.0}]
    SpreadMonitor().fetch_multi_panels(req_empty)
    SpreadMonitor().fetch_multi_panels(req_empty)
    assert empty_calls == 1

    # TTL adaptativo crece suavemente si hay >12 libros activos concurrentes
    assert sm_mod.compute_effective_panel_cache_ttl(8) == sm_mod.PANEL_CACHE_TTL_SECONDS
    assert sm_mod.compute_effective_panel_cache_ttl(32) > sm_mod.PANEL_CACHE_TTL_SECONDS
    assert sm_mod.quantize_panel_amount_ves(0.0) == 0.0
    assert sm_mod.quantize_panel_amount_ves(51_000.0) == 50_000.0
    assert sm_mod.quantize_panel_amount_ves(118_000.0) == 120_000.0
    monkeypatch.setenv("P2P_BAPI_PROXY_URLS", "direct, socks5://127.0.0.1:40000")
    assert sm_mod.resolve_bapi_proxy_pool() == ["direct", "socks5://127.0.0.1:40000"]
    sm_mod.reset_panel_runtime_state()


def test_proxy_pool_round_robin_and_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Round-Robin distribuye salidas equitativamente y salta cualquier salida marcada en cooldown."""
    from src.core import spread_monitor as sm_mod

    sm_mod.reset_panel_runtime_state()
    monkeypatch.setenv(
        "P2P_BAPI_PROXY_URLS",
        "direct,socks5://warp2:1080,socks5://warp3:1080",
    )

    assert sm_mod.MAX_BAPI_UPSTREAM_CONCURRENCY >= 24

    seq = [sm_mod._get_shared_public_binance_client().proxy_url for _ in range(6)]
    assert seq == [
        None,
        "socks5://warp2:1080",
        "socks5://warp3:1080",
        None,
        "socks5://warp2:1080",
        "socks5://warp3:1080",
    ]

    # Penalizamos warp2 -> las siguientes rondas deben saltarlo y usar solo direct y warp3
    sm_mod._mark_proxy_rate_limited("socks5://warp2:1080", cooldown_seconds=10.0)
    seq_healthy = [sm_mod._get_shared_public_binance_client().proxy_url for _ in range(4)]
    assert "socks5://warp2:1080" not in seq_healthy
    assert set(seq_healthy) == {None, "socks5://warp3:1080"}
    sm_mod.reset_panel_runtime_state()


def test_fetch_multi_panels_rotates_round_robin_per_book_and_handles_over_16_books(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """fetch_multi_panels debe rotar salidas Round-Robin por libro (no fijar todo el lote a 1 IP) y soportar >16 libros WS."""
    import threading

    from src.core import spread_monitor as sm_mod
    from src.core.binance_client import BinanceP2PClient

    sm_mod.reset_panel_runtime_state()
    monkeypatch.setenv(
        "P2P_BAPI_PROXY_URLS",
        "direct,socks5://warp2:1080,socks5://warp3:1080",
    )

    stub = StubMultiPanelBinanceClient()
    used_proxies: list[str | None] = []
    proxy_lock = threading.Lock()

    def tracking_search(self, **kwargs):
        with proxy_lock:
            used_proxies.append(self.proxy_url)
        return stub.search_p2p_ads(**kwargs)

    monkeypatch.setattr(BinanceP2PClient, "search_p2p_ads", tracking_search)

    # 18 libros únicos (simulando múltiples usuarios combinados vía WS global)
    many_panels = [
        {
            "panel_id": f"p{i}",
            "asset": "USDT",
            "fiat": "VES",
            "trade_type": "BUY" if i % 2 == 0 else "SELL",
            "bank": "Banesco",
            "amount_ves": float(50_000 + i),
        }
        for i in range(1, 19)
    ]

    results = SpreadMonitor().fetch_multi_panels(many_panels)
    assert len(results) == 18
    assert [r["panel_id"] for r in results] == [f"p{i}" for i in range(1, 19)]
    # Todos los libros del lote no quedaron pegados a una sola IP: rotaron entre las 3 salidas
    assert set(used_proxies) == {None, "socks5://warp2:1080", "socks5://warp3:1080"}
    sm_mod.reset_panel_runtime_state()


def test_panel_ads_use_dynamic_max_single_trans_amount_and_tradable_quantity() -> None:
    """Cuando disminuye la liquidez del anunciante, max_ves debe reflejar dynamicMaxSingleTransAmount (no maxSingleTransAmount estático)."""
    sm = SpreadMonitor()

    # Caso 1: Binance BAPI envía dynamicMaxSingleTransAmount y tradableQuantity reales
    item_with_dyn = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="DYN-1",
            tradeType=TradeTypeEnum.BUY,
            asset="USDT",
            fiatUnit="VES",
            price="1091.197",
            surplusAmount="1908.42",
            tradableQuantity="1906.03",
            minSingleTransAmount="1000000.00",
            maxSingleTransAmount="36450000.00",
            dynamicMaxSingleTransAmount="2079862",
            payTimeLimit=15,
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="crashko_p2p",
            monthOrderCount=900,
            monthFinishRate=0.995,
            userType="merchant",
            userIdentity="MASS_MERCHANT",
        ),
    )
    ser_dyn = sm._serialize_orderbook_ad(item_with_dyn, "BUY", "USDT", "VES")
    assert ser_dyn is not None
    assert ser_dyn["min_ves"] == 1000000.0
    assert ser_dyn["max_ves"] == 2079862.0
    assert ser_dyn["surplus_usdt"] == 1906.03
    assert ser_dyn["max_usdt"] == round(2079862.0 / 1091.197, 2)

    # Caso 2: Endpoint o mock sin dynamicMaxSingleTransAmount -> topado dinámicamente por saldo disponible * precio
    item_fallback_cap = BinanceSearchOrderItem(
        adv=BinanceAdDetail(
            advNo="CAP-2",
            tradeType=TradeTypeEnum.SELL,
            asset="USDT",
            fiatUnit="VES",
            price="1090.00",
            surplusAmount="100.00",
            minSingleTransAmount="50000.00",
            maxSingleTransAmount="4000000.00",
            dynamicMaxSingleTransAmount=None,
            payTimeLimit=15,
            tradeMethods=[BinanceTradeMethod(payType="Banesco", tradeMethodName="Banesco")],
        ),
        advertiser=BinanceAdvertiserInfo(
            nickName="CapFallback",
            monthOrderCount=300,
            monthFinishRate=0.98,
            userType="merchant",
        ),
    )
    ser_cap = sm._serialize_orderbook_ad(item_fallback_cap, "SELL", "USDT", "VES")
    assert ser_cap is not None
    assert ser_cap["min_ves"] == 50000.0
    assert ser_cap["max_ves"] == 109000.0
    assert ser_cap["surplus_usdt"] == 100.0



