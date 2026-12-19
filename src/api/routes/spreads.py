"""Rutas de consulta de Spreads P2P, Matriz de Arbitraje Interbancario y tasas BCV."""

import logging
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.api.deps import get_db, require_admin
from src.api.schemas.spreads import (
    ArbitrageMatrixResponse,
    BatchPanelsRequest,
    BatchPanelsResponse,
    BCVHistoryItemResponse,
    BCVRateResponse,
    BestArbitrageItem,
    FilteredOrderbookResponse,
    OrderbookAdItem,
    PanelDepthRankItem,
    PanelOrderbookResponse,
    RateQuoteItem,
)
from src.core.spread_monitor import SpreadMonitor
from src.data.models import User
from src.reporting.bcv_history_service import VET_TIMEZONE, BCVHistoryService
from src.reporting.bcv_service import BCVService

logger = logging.getLogger("api_spreads")

router = APIRouter(prefix="/api/spreads", tags=["Spreads & Arbitraje"])

_BCV_RATES_CACHE: dict[tuple[int, str], tuple[float, dict[str, object]]] = {}
_BCV_RATES_CACHE_TTL_SECONDS: float = 60.0


def _resolve_bcv_with_db_history(db: Session | None) -> dict[str, object]:
    """Obtiene la tasa BCV desde la tabla histórica `bcv_rate_history` en BD;
    si aún no existe para la Fecha Valor hábil actual, consulta el BCV en vivo y la guarda en BD.
    Utiliza caché en memoria de 60s aislada por motor de BD y fecha valor VET (UTC-4).
    """
    vet_today = str(datetime.now(VET_TIMEZONE).date())
    bind_id = id(db.get_bind()) if (db is not None and isinstance(db, Session)) else 0
    cache_key = (bind_id, vet_today)
    now_ts = time.monotonic()

    if bind_id != 0:
        cached = _BCV_RATES_CACHE.get(cache_key)
        if cached and (now_ts - cached[0]) < _BCV_RATES_CACHE_TTL_SECONDS:
            return cached[1]

    bcv_service = BCVService()
    if db is not None and isinstance(db, Session):
        try:
            history_svc = BCVHistoryService(db_session=db, bcv_live_service=bcv_service)
            resolved = history_svc.get_or_fetch_current_rates()
            usd_check = float(str(resolved.get("usd") or 0.0))
            if usd_check > 0:
                _BCV_RATES_CACHE[cache_key] = (now_ts, resolved)
            return resolved
        except (SQLAlchemyError, OSError, RuntimeError, ValueError) as exc:
            logger.warning("Respaldo BCV en vivo por fallo transitorio de BD: %s", exc)
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            cached_fallback = _BCV_RATES_CACHE.get(cache_key)
            if cached_fallback:
                return cached_fallback[1]

    full_rates = bcv_service.fetch_full_rates()
    usd_val = float(full_rates.get("usd") or bcv_service.get_official_rate() or 0.0)
    return {
        "usd": usd_val,
        "eur": full_rates.get("eur"),
        "cny": full_rates.get("cny"),
        "fecha_valor": full_rates.get("fecha_valor"),
        "source": "bcv_live",
    }


@router.get("/bcv", response_model=BCVRateResponse)
def get_bcv_rates(
    db: Annotated[Session | None, Depends(get_db)] = None,
) -> BCVRateResponse:
    """Retorna las tasas oficiales vigentes del BCV (cargadas desde `bcv_rate_history` o persistidas al consultar)."""
    full_rates = _resolve_bcv_with_db_history(db)
    usd_raw = full_rates.get("usd")
    usd_rate = float(str(usd_raw)) if usd_raw is not None else 0.0
    if usd_rate <= 0:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Tasa oficial del BCV no disponible temporalmente (Fail-closed). Sin valores por defecto.",
        )

    eur_raw = full_rates.get("eur")
    cny_raw = full_rates.get("cny")
    eur_rate = float(str(eur_raw)) if eur_raw is not None else None
    cny_rate = float(str(cny_raw)) if cny_raw is not None else None
    fecha_valor = str(full_rates["fecha_valor"]) if full_rates.get("fecha_valor") else None
    source_str = str(full_rates.get("source") or "bcv_db_history")

    # Referencia P2P para brecha (sin multiplicar por valores artificiales)
    spread_mon = SpreadMonitor()
    quotes = spread_mon.fetch_live_quotes()
    p2p_ref = quotes[0].sell_rate if quotes else 0.0
    brecha = spread_mon.calculate_bcv_gap(p2p_ref, usd_rate) if p2p_ref > 0 else 0.0

    return BCVRateResponse(
        usd=usd_rate,
        eur=eur_rate,
        cny=cny_rate,
        fecha_valor=fecha_valor,
        p2p_usdt_ref=p2p_ref,
        brecha_pct=brecha,
        source=source_str,
        timestamp=datetime.now(UTC),
    )


@router.get("/bcv/history", response_model=list[BCVHistoryItemResponse])
def get_bcv_rate_history(
    db: Annotated[Session, Depends(get_db)],
    days: int = Query(default=30, ge=1, le=365, description="Cantidad de días hacia atrás a consultar"),
) -> list[BCVHistoryItemResponse]:
    """Retorna el historial de tasas oficiales del BCV almacenadas en `bcv_rate_history`."""
    history_svc = BCVHistoryService(db_session=db)
    # Asegurar que la tasa vigente del día esté registrada en BD
    history_svc.get_or_fetch_current_rates()

    end_date = datetime.now(VET_TIMEZONE).date()
    start_date = end_date - timedelta(days=days)
    records = history_svc.repo.list_rates(start_date=start_date, end_date=end_date)
    return [
        BCVHistoryItemResponse(
            fecha_valor=str(r.fecha_valor),
            usd_rate=float(r.usd_rate),
            eur_rate=float(r.eur_rate) if r.eur_rate is not None else None,
            source=str(r.source or "bcv_official"),
        )
        for r in reversed(records)
    ]


@router.get("/matrix", response_model=ArbitrageMatrixResponse)
def get_arbitrage_matrix(
    db: Annotated[Session | None, Depends(get_db)] = None,
    amount_usdt: float = Query(
        default=100.0,
        ge=1.0,
        le=100000.0,
        description="Monto en USDT para filtrar volumen y proyectar retorno",
    ),
    merchant_only: bool = Query(
        default=False,
        description="Filtrar únicamente anuncios de comerciantes verificados en Binance P2P",
    ),
) -> ArbitrageMatrixResponse:
    """Calcula la matriz comparativa de cotizaciones bancarias y el mejor arbitraje cruzado."""
    spread_mon = SpreadMonitor()

    # Si se solicita un volumen distinto al base (100 USDT) o solo verificados,
    # convertir a monto aproximado en VES (transAmount) para filtrar límites reales en Binance
    trans_amount_ves: float | None = None
    if abs(amount_usdt - 100.0) > 0.01 or merchant_only:
        base_quotes = spread_mon.fetch_live_quotes()
        ref_rate = base_quotes[0].buy_rate if base_quotes and base_quotes[0].buy_rate > 0 else 1005.0
        trans_amount_ves = round(amount_usdt * ref_rate, 2)
        quotes = spread_mon.fetch_live_quotes(
            trans_amount_ves=trans_amount_ves,
            merchant_only=merchant_only,
        )
    else:
        quotes = spread_mon.fetch_live_quotes()

    # Cargar tasa oficial BCV desde la tabla histórica `bcv_rate_history` (0ms si ya fue guardada hoy)
    bcv_data = _resolve_bcv_with_db_history(db)
    bcv_usd_raw = bcv_data.get("usd")
    bcv_usd = float(str(bcv_usd_raw)) if bcv_usd_raw is not None else 0.0

    if not quotes:
        return ArbitrageMatrixResponse(
            quotes=[],
            best_arbitrage=None,
            bcv_official_usd=bcv_usd,
            bcv_brecha_pct=0.0,
            timestamp=datetime.now(UTC),
        )

    quote_items = [
        RateQuoteItem(
            bank_name=q.bank_name,
            buy_rate=q.buy_rate,
            sell_rate=q.sell_rate,
            spread_ves=q.spread_ves,
            spread_pct=q.spread_pct,
            total_ads=q.total_ads,
            liquidity_pct=q.liquidity_pct,
            updated_at=q.updated_at,
        )
        for q in quotes
    ]

    best_cross = spread_mon.find_best_cross_arbitrage(quotes)
    best_item: BestArbitrageItem | None = None
    if best_cross:
        scaled_profit_ves = round(float(best_cross["net_profit_ves_100u"]) * (float(amount_usdt) / 100.0), 2)
        best_item = BestArbitrageItem(
            buy_bank=best_cross["buy_bank"],
            buy_rate=best_cross["buy_rate"],
            sell_bank=best_cross["sell_bank"],
            sell_rate=best_cross["sell_rate"],
            spread_ves=best_cross["spread_ves"],
            spread_pct=best_cross["spread_pct"],
            net_profit_ves=scaled_profit_ves,
            is_viable=best_cross["is_viable"],
            warning_message="Arbitraje interbancario disponible" if best_cross["is_viable"] else "Margen ajustado",
        )

    p2p_ref = quotes[0].sell_rate if quotes else bcv_usd
    brecha = spread_mon.calculate_bcv_gap(p2p_ref, bcv_usd)

    return ArbitrageMatrixResponse(
        quotes=quote_items,
        best_arbitrage=best_item,
        bcv_official_usd=bcv_usd,
        bcv_brecha_pct=brecha,
        timestamp=datetime.now(UTC),
    )


@router.get("/orderbook", response_model=FilteredOrderbookResponse)
def get_filtered_orderbook(
    amount_usdt: float = Query(
        default=100.0,
        ge=1.0,
        le=100000.0,
        description="Monto en USDT para filtrar anuncios compatibles",
    ),
    amount_ves: float | None = Query(
        default=None,
        ge=0.0,
        le=500000000.0,
        description="Monto exacto en Bolívares (VES / transAmount) tal cual el filtro de Binance P2P",
    ),
    bank: str = Query(
        default="Todos",
        max_length=64,
        description="Banco o método de pago (ej. Todos, Pago Móvil, Banesco, Mercantil, Venezuela)",
    ),
    merchant_only: bool = Query(
        default=False,
        description="Filtrar solo comerciantes verificados (escudo amarillo en Binance P2P)",
    ),
    hide_promoted: bool = Query(
        default=True,
        description="Ocultar anuncios promocionados en el conteo y el libro de flujo",
    ),
    rows: int = Query(
        default=10,
        ge=1,
        le=20,
        description="Cantidad de anuncios por columna (Compra / Venta)",
    ),
) -> FilteredOrderbookResponse:
    """Retorna el Spread por Precio y el Libro de Anuncios en vivo con los filtros exactos de Binance P2P."""
    spread_mon = SpreadMonitor()
    data = spread_mon.fetch_filtered_orderbook(
        amount_usdt=amount_usdt,
        amount_ves=amount_ves,
        bank=bank,
        merchant_only=merchant_only,
        hide_promoted=hide_promoted,
        rows=rows,
    )
    return FilteredOrderbookResponse(
        amount_usdt=data["amount_usdt"],
        trans_amount_ves=data["trans_amount_ves"],
        bank_filter=data["bank_filter"],
        pay_types=data["pay_types"],
        merchant_only=data["merchant_only"],
        best_buy_price=data["best_buy_price"],
        best_sell_price=data["best_sell_price"],
        price_spread_ves=data["price_spread_ves"],
        price_spread_pct=data["price_spread_pct"],
        taker_spread_ves=data["taker_spread_ves"],
        taker_spread_pct=data["taker_spread_pct"],
        maker_spread_ves=data["maker_spread_ves"],
        maker_spread_pct=data["maker_spread_pct"],
        recommended_mode=data["recommended_mode"],
        net_profit_ves=data["net_profit_ves"],
        net_profit_usdt=data["net_profit_usdt"],
        total_buy_ads=int(data.get("total_buy_ads", len(data["buy_ads"]))),
        total_sell_ads=int(data.get("total_sell_ads", len(data["sell_ads"]))),
        buy_ads_share_pct=float(data.get("buy_ads_share_pct", 50.0)),
        sell_ads_share_pct=float(data.get("sell_ads_share_pct", 50.0)),
        buy_merchants_count=int(data.get("buy_merchants_count", 0)),
        sell_merchants_count=int(data.get("sell_merchants_count", 0)),
        buy_month_orders_sum=int(data.get("buy_month_orders_sum", 0)),
        sell_month_orders_sum=int(data.get("sell_month_orders_sum", 0)),
        market_pressure_label=str(data.get("market_pressure_label", "")),
        buy_ads=[OrderbookAdItem(**ad) for ad in data["buy_ads"]],
        sell_ads=[OrderbookAdItem(**ad) for ad in data["sell_ads"]],
        source=data["source"],
        timestamp=data["timestamp"],
    )


@router.post("/panels", response_model=BatchPanelsResponse)
def get_batch_orderbook_panels(
    payload: BatchPanelsRequest,
) -> BatchPanelsResponse:
    """Consulta en lote (con deduplicación y concurrencia controlada) múltiples paneles P2P independientes."""
    spread_mon = SpreadMonitor()
    raw_panels = [
        {
            "panel_id": item.panel_id,
            "asset": item.asset,
            "fiat": item.fiat,
            "trade_type": item.trade_type,
            "bank": item.bank,
            "banks": item.banks,
            "amount_ves": item.amount_ves,
            "amount_usdt": item.amount_usdt,
            "merchant_only": item.merchant_only,
            "hide_promoted": item.hide_promoted,
            "max_time_min": item.max_time_min,
            "sort_by": item.sort_by,
            "rows": item.rows,
        }
        for item in payload.panels
    ]
    results = spread_mon.fetch_multi_panels(raw_panels)
    return BatchPanelsResponse(
        panels=[
            PanelOrderbookResponse(
                panel_id=res["panel_id"],
                asset=res["asset"],
                fiat=res["fiat"],
                trade_type=res["trade_type"],
                bank_filter=res["bank_filter"],
                pay_types=res["pay_types"],
                trans_amount_ves=res["trans_amount_ves"],
                merchant_only=res["merchant_only"],
                hide_promoted=res["hide_promoted"],
                max_time_min=res.get("max_time_min"),
                min_available_time_min=res.get("min_available_time_min"),
                sort_by=res["sort_by"],
                total_ads=res["total_ads"],
                best_price=res["best_price"],
                vwap_price=res["vwap_price"],
                visible_liquidity_crypto=res["visible_liquidity_crypto"],
                verified_count=res["verified_count"],
                unverified_count=res["unverified_count"],
                ads=[OrderbookAdItem(**ad) for ad in res["ads"]],
                depth_ranks=[PanelDepthRankItem(**dr) for dr in res.get("depth_ranks", [])],
                source=res["source"],
                timestamp=res["timestamp"],
            )
            for res in results
        ],
        timestamp=datetime.now(UTC),
    )


@router.get("/banks", response_model=list[str])
def get_supported_banks() -> list[str]:
    """Retorna la lista de bancos y métodos de pago monitoreados en Binance P2P."""
    return list(SpreadMonitor.BINANCE_METHODS_MAP.keys())


@router.get("/bapi-health")
async def bapi_health(
    _admin: Annotated[User, Depends(require_admin)],
) -> dict[str, Any]:
    """Telemetría administrativa en memoria del colector P2P (sin llamadas externas ni URLs/secretos)."""
    from src.core.panel_collector import PanelCollector

    flag_val = "1" if os.getenv("P2P_USE_PANEL_COLLECTOR", "0") == "1" else "0"
    collector = PanelCollector._instance

    if flag_val != "1" or collector is None:
        return {
            "collector_active": False,
            "feature_flag": flag_val,
            "emergency_mode": False,
            "healthy_routes_count": 0,
            "proxies": {},
            "tick": {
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
            },
            "server_time_monotonic": time.monotonic(),
        }

    snap = collector.get_metrics_snapshot()
    return {
        "collector_active": True,
        "feature_flag": flag_val,
        "emergency_mode": snap["emergency_mode"],
        "healthy_routes_count": snap["healthy_routes_count"],
        "proxies": collector.get_proxy_health(),
        "tick": {
            "active_ws_clients": snap["active_ws_clients"],
            "unique_keys_per_tick": snap["unique_keys_per_tick"],
            "total_panels_per_tick": snap["total_panels_per_tick"],
            "dedup_ratio": snap["dedup_ratio"],
            "escape_fetches_per_tick": snap["escape_fetches_per_tick"],
            "escape_rate": snap["escape_rate"],
            "escape_cache_hits": snap["escape_cache_hits"],
            "escape_cache_misses": snap["escape_cache_misses"],
            "stale_cache_hits": snap["stale_cache_hits"],
            "error_fallback_count": snap["error_fallback_count"],
            "tick_p50_ms": snap["tick_p50_ms"],
            "tick_p95_ms": snap["tick_p95_ms"],
        },
        "server_time_monotonic": time.monotonic(),
    }
