"""Colector P2P desacoplado y deduplicado por clave canónica mínima (Paso 1: modelo y filtrado en memoria)."""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from fastapi import WebSocket

# TODO iteración 2: leer del spec cuando se soporten múltiples pares
DEFAULT_ASSET = "USDT"
DEFAULT_FIAT = "VES"
DEFAULT_TRADE_TYPE = "BUY"

MIN_RESULTS_THRESHOLD: int = int(os.getenv("MIN_RESULTS_THRESHOLD", "5"))
HIGH_AMOUNT_THRESHOLD: int = int(os.getenv("ESCAPE_TRANS_AMOUNT_THRESHOLD", "500000"))


# Nota de iteración 2: si escape_rate > 30%, promover `pay_types` (traducidos vía
# `SpreadMonitor.resolve_binance_pay_types`) a `CanonicalKey`. En esta iteración, la clave
# canónica es estrictamente mínima (sin amount_ves, bank/pay_types ni merchant_only).
@dataclass(frozen=True)
class CanonicalKey:
    """Clave canónica mínima para deduplicar consultas upstream a Binance P2P."""

    asset: str
    fiat: str
    trade_type: str
    page: int = 1
    rows: int = 20


@dataclass
class PanelFilters:
    """Filtros aplicados en memoria por cada panel de usuario tras el fetch deduplicado."""

    amount_ves: float = 0.0
    bank: str | None = None
    merchant_only: bool = False
    hide_promoted: bool = False
    max_time_min: int | None = None
    sort_by: str = "price"


@dataclass
class PanelSub:
    """Suscripción individual de un panel en WebSocket asociada a su clave canónica."""

    panel_id: str
    canonical_key: CanonicalKey
    filters: PanelFilters
    websocket: WebSocket
    filters_strict: bool = False


_BANK_MATCH_ALIASES: dict[str, str] = {
    "pago movil": "pago móvil",
    "pagomovil": "pago móvil",
    "bank": "transferencia bancaria",
    "bank transfer": "transferencia bancaria",
    "banktransfer": "transferencia bancaria",
    "provincial": "bbva provincial",
    "bbvabank": "bbva provincial",
    "bancodevenezuela": "banco de venezuela",
    "bdv": "banco de venezuela",
    "bncbanconacional": "bnc banco nacional de crédito",
    "bnc": "bnc banco nacional de crédito",
    "bancodeltesoro": "banco del tesoro",
    "bancovenecredit": "banco venezolano de crédito",
    "bddt": "banco digital de los trabajadores",
    "bfc": "bfc banco fondo común",
    "bancoactivo": "banco activo",
    "bancoplaza": "banco plaza",
}


def _normalize_bank_compare(name: str) -> str:
    clean = " ".join((name or "").strip().lower().split())
    if not clean:
        return ""
    return _BANK_MATCH_ALIASES.get(clean, clean)


def _ad_matches_bank(ad_banks: Any, target_bank: str | None) -> bool:
    clean_target = (target_bank or "").strip()
    if not clean_target or clean_target.lower() == "todos":
        return True
    if not isinstance(ad_banks, list) or not ad_banks:
        return False

    norm_target = _normalize_bank_compare(clean_target)
    if not norm_target:
        return True

    for raw_b in ad_banks:
        norm_ad = _normalize_bank_compare(str(raw_b))
        if not norm_ad:
            continue
        if norm_ad == norm_target or norm_target in norm_ad or norm_ad in norm_target:
            return True
    return False


def build_panel_sub_from_spec(spec: dict[str, Any], websocket: WebSocket) -> PanelSub:
    """Construye PanelSub (CanonicalKey mínima + PanelFilters) desde una suscripción WS actual."""
    asset = str(spec.get("asset") or DEFAULT_ASSET).strip().upper() or DEFAULT_ASSET
    fiat = str(spec.get("fiat") or DEFAULT_FIAT).strip().upper() or DEFAULT_FIAT
    raw_side = str(spec.get("trade_type") or DEFAULT_TRADE_TYPE).strip().upper()
    trade_type = "SELL" if raw_side == "SELL" else DEFAULT_TRADE_TYPE

    raw_rows = int(spec.get("rows") or 10)
    safe_rows = max(1, min(raw_rows, 20))
    upstream_rows = max(20, safe_rows)

    raw_bank = spec.get("bank")
    bank_str = str(raw_bank).strip() if raw_bank is not None else ""
    norm_bank: str | None = bank_str if (bank_str and bank_str.lower() != "todos") else None

    raw_amt = spec.get("amount_ves")
    try:
        amount_ves = float(raw_amt) if (raw_amt is not None and float(raw_amt) > 0) else 0.0
    except (TypeError, ValueError):
        amount_ves = 0.0

    merchant_only = bool(spec.get("merchant_only", False))
    hide_promoted = bool(spec.get("hide_promoted", False))

    raw_time = spec.get("max_time_min")
    try:
        max_time_min = int(raw_time) if (raw_time is not None and int(raw_time) > 0) else None
    except (TypeError, ValueError):
        max_time_min = None

    sort_by = str(spec.get("sort_by") or "price").strip().lower() or "price"
    panel_id = str(spec.get("panel_id") or "").strip() or "panel-1"

    filters_strict = (norm_bank is not None) or merchant_only or (max_time_min is not None)

    return PanelSub(
        panel_id=panel_id,
        canonical_key=CanonicalKey(
            asset=asset,
            fiat=fiat,
            trade_type=trade_type,
            page=1,
            rows=upstream_rows,
        ),
        filters=PanelFilters(
            amount_ves=amount_ves,
            bank=norm_bank,
            merchant_only=merchant_only,
            hide_promoted=hide_promoted,
            max_time_min=max_time_min,
            sort_by=sort_by,
        ),
        websocket=websocket,
        filters_strict=filters_strict,
    )


def apply_panel_filters(
    ads: list[dict[str, Any]],
    filters: PanelFilters,
    *,
    trade_type: str | None = None,
) -> list[dict[str, Any]]:
    """Filtra y ordena en memoria anuncios serializados por `_serialize_orderbook_ad`."""
    if not ads:
        return []

    filtered: list[dict[str, Any]] = []
    amount_target = float(filters.amount_ves or 0.0)
    has_amount_filter = amount_target > 0.0
    has_bank_filter = bool(filters.bank and filters.bank.strip() and filters.bank.strip().lower() != "todos")
    has_time_filter = filters.max_time_min is not None and filters.max_time_min > 0
    time_limit = float(filters.max_time_min) if has_time_filter and filters.max_time_min is not None else 0.0

    for ad in ads:
        if filters.hide_promoted and bool(ad.get("is_promoted")):
            continue
        if filters.merchant_only and not bool(ad.get("is_merchant")):
            continue
        if has_bank_filter and not _ad_matches_bank(ad.get("banks"), filters.bank):
            continue
        if has_amount_filter:
            min_ves = float(ad.get("min_ves") or 0.0)
            max_ves = float(ad.get("max_ves") or 0.0)
            if amount_target < min_ves:
                continue
            if max_ves > 0.0 and amount_target > max_ves:
                continue
        if has_time_filter:
            eff_time = ad.get("effective_time_min")
            if eff_time is None:
                eff_time = ad.get("pay_time_limit_min")
            if eff_time is None or float(eff_time) > time_limit:
                continue
        filtered.append(dict(ad))

    norm_sort = (filters.sort_by or "price").strip().upper()
    if norm_sort == "ORDERS":
        filtered.sort(
            key=lambda a: (int(a.get("month_orders") or 0), float(a.get("finish_rate_pct") or 0.0)),
            reverse=True,
        )
    elif norm_sort == "COMPLETION":
        filtered.sort(
            key=lambda a: (float(a.get("finish_rate_pct") or 0.0), int(a.get("month_orders") or 0)),
            reverse=True,
        )
    elif trade_type is not None:
        side = trade_type.strip().upper()
        promo = [a for a in filtered if a.get("is_promoted")]
        organic = [a for a in filtered if not a.get("is_promoted")]
        organic.sort(key=lambda a: float(a.get("price") or 0.0), reverse=(side == "SELL"))
        filtered = [*promo, *organic]

    return filtered


class PanelCollector:
    """Singleton asíncrono encargado de recolectar libros P2P deduplicados (Paso 1: ciclo de vida y loop binding)."""

    _instance: PanelCollector | None = None
    _instance_lock = threading.Lock()

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: dict[str, httpx.AsyncClient] = {}

    @classmethod
    def get_instance(cls) -> PanelCollector:
        """Retorna la instancia singleton del colector."""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Restablece la instancia singleton (solo para tests)."""
        with cls._instance_lock:
            cls._instance = None

    def _assert_same_loop(self) -> None:
        running_loop = asyncio.get_running_loop()
        if self._loop is None:
            raise RuntimeError("PanelCollector must be started before lazy initialization")
        if running_loop is not self._loop:
            raise RuntimeError("PanelCollector initialized on different event loop")

    async def startup(self) -> None:
        """Enlaza el colector al event loop actual de FastAPI."""
        running_loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not running_loop:
            raise RuntimeError("PanelCollector initialized on different event loop")
        self._loop = running_loop

    async def aclose(self) -> None:
        """Cierra todos los AsyncClient activos antes de reset_instance()."""
        for client in list(self._clients.values()):
            await client.aclose()
        self._clients.clear()
        self._loop = None
