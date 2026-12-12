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
    assert len(panel["ads"]) == 3

    promo_ad, jat_ad, verif_ad = panel["ads"]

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

    # Anuncio 3: Verificado estándar
    assert verif_ad["nick_name"] == "CambiosVzlaVerif"
    assert verif_ad["is_merchant"] is True

    # Mejor precio orgánico ignora el anuncio promocionado fuera de mercado (1050.40 vs 1095.40)
    assert panel["best_price"] == 1095.40
    assert panel["verified_count"] == 2
    assert panel["unverified_count"] == 1
    assert panel["visible_liquidity_crypto"] == round(15204.76 + 712.45 + 1287.55, 2)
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
    assert [ad["nick_name"] for ad in panel["ads"]] == ["CambiosVzlaVerif", "Jat-Import"]
    assert panel["verified_count"] == 1
    assert panel["unverified_count"] == 1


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
        # p8 tiene exactamente la misma consulta upstream que p1 pero con hide_promoted=True en post-filtro
        {
            "panel_id": "p8",
            "asset": "USDT",
            "trade_type": "SELL",
            "bank": "Banesco",
            "amount_ves": 100000.0,
            "hide_promoted": True,
        },
    ]

    results = monitor.fetch_multi_panels(panels_req, client=client)

    assert len(results) == 8
    assert [r["panel_id"] for r in results] == ["p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8"]
    # 7 consultas únicas en vez de 8 porque p1 y p8 comparten llave upstream
    assert len(client.calls) == 7
    assert len(results[0]["ads"]) == 3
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
            PanelQueryItem(panel_id=f"tab-{i}", asset="USDT", trade_type="BUY" if i % 2 == 0 else "SELL", bank="Banesco")
            for i in range(1, 8)
        ]
    )
    resp = get_batch_orderbook_panels(req)
    assert len(resp.panels) == 7
    assert resp.panels[0].panel_id == "tab-1"
    assert len(resp.panels[0].ads) == 3
