"""Colector P2P desacoplado y deduplicado por clave canónica mínima (Paso 1: modelo y filtrado en memoria)."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import httpx

import src.core.socks_ipv4_patch  # noqa: F401

if TYPE_CHECKING:
    from fastapi import WebSocket

logger = logging.getLogger("panel_collector")

# TODO iteración 2: leer del spec cuando se soporten múltiples pares
DEFAULT_ASSET = "USDT"
DEFAULT_FIAT = "VES"
DEFAULT_TRADE_TYPE = "BUY"

MIN_RESULTS_THRESHOLD: int = int(os.getenv("MIN_RESULTS_THRESHOLD", "5"))
HIGH_AMOUNT_THRESHOLD: int = int(os.getenv("ESCAPE_TRANS_AMOUNT_THRESHOLD", "500000"))

BAPI_SEARCH_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
BAPI_HEADERS: dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Content-Type": "application/json",
}
GLOBAL_MAX_CONCURRENCY = 24
PER_PROXY_MAX_CONCURRENCY = 5
RATE_LIMIT_BACKOFF_SECONDS: tuple[float, float, float] = (10.0, 30.0, 90.0)
TIMEOUT_BACKOFF_SECONDS: tuple[float, float, float] = (5.0, 15.0, 45.0)
HEALTH_CHECK_TIMEOUT_SECONDS = 3.0
STALE_CACHE_TTL_SECONDS = 60.0
ESCAPE_CACHE_TTL_SECONDS = 10.0
EMERGENCY_ESCAPE_CACHE_TTL_SECONDS = 30.0
EMERGENCY_STALE_CACHE_TTL_SECONDS = 180.0
EMERGENCY_TICK_INTERVAL_SECONDS = 5.0
EMERGENCY_DIRECT_MAX_CONCURRENCY = 2


@dataclass(frozen=True)
class FetchResult:
    """Resultado de fetch deduplicado con soporte de respaldo stale_cache (TTL 60s)."""

    ads: list[dict[str, Any]] | None
    stale: bool = False
    error: str | None = None


@dataclass(frozen=True)
class ProxyConfig:
    """Configuración de una salida HTTP hacia Binance P2P."""

    label: str
    proxy_url: str | None


def parse_proxy_pool(raw_env: str | None = None) -> list[ProxyConfig]:
    """Parsea P2P_BAPI_PROXY_URLS (ej. 'direct,socks5://warp2:1080,socks5://warp3:1080')."""
    raw = (os.getenv("P2P_BAPI_PROXY_URLS", "") if raw_env is None else raw_env).strip()
    if not raw:
        return [ProxyConfig(label="direct", proxy_url=None)]

    entries: list[ProxyConfig] = []
    seen_labels: set[str] = set()
    for idx, chunk in enumerate(raw.split(",")):
        entry = chunk.strip()
        if not entry:
            continue
        if entry.lower() == "direct":
            label = "direct"
            proxy_url: str | None = None
        else:
            parsed = urlparse(entry)
            label = parsed.hostname or f"proxy-{idx + 1}"
            proxy_url = entry
        if label in seen_labels:
            label = f"{label}-{idx + 1}"
        seen_labels.add(label)
        entries.append(ProxyConfig(label=label, proxy_url=proxy_url))

    return entries or [ProxyConfig(label="direct", proxy_url=None)]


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
    target_rows: int = 10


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

    targets = [
        _normalize_bank_compare(part)
        for part in clean_target.split(",")
        if part.strip()
    ]
    targets = [t for t in targets if t]
    if not targets:
        return True

    for raw_b in ad_banks:
        norm_ad = _normalize_bank_compare(str(raw_b))
        if not norm_ad:
            continue
        for norm_target in targets:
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
        target_rows=safe_rows,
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


def _serialize_bapi_ads_if_needed(
    raw_items: list[dict[str, Any]],
    *,
    trade_type: str,
    asset: str,
    fiat: str,
) -> list[dict[str, Any]]:
    """Convierte ítems crudos de Binance BAPI (adv+advertiser) al esquema serializado sin alterar dicts ya serializados."""
    if not raw_items:
        return []
    first = raw_items[0]
    if not (isinstance(first, dict) and "adv" in first and "advertiser" in first):
        return raw_items

    from src.core.binance_schemas import BinanceSearchOrderItem
    from src.core.spread_monitor import SpreadMonitor

    sm = SpreadMonitor()
    out: list[dict[str, Any]] = []
    for raw_item in raw_items:
        try:
            parsed = BinanceSearchOrderItem.model_validate(raw_item)
            serialized = sm._serialize_orderbook_ad(
                item=parsed,
                trade_type=trade_type,
                asset=asset,
                fiat=fiat,
            )
            if serialized is not None:
                out.append(serialized)
        except (ValueError, TypeError, KeyError):
            continue
    return out


class PanelCollector:
    """Singleton asíncrono encargado de recolectar libros P2P deduplicados (Paso 2: fetch_deduped y pacing)."""

    _instance: PanelCollector | None = None
    _instance_lock = threading.Lock()

    def __init__(
        self,
        *,
        proxies: list[ProxyConfig] | None = None,
        transport_factory: Callable[[ProxyConfig], httpx.AsyncBaseTransport] | None = None,
    ) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._proxies: list[ProxyConfig] = list(proxies) if proxies is not None else parse_proxy_pool()
        self._per_proxy_max_concurrency: int = max(
            1,
            min(
                6,
                int(
                    os.getenv("P2P_BAPI_MAX_PER_IP", str(PER_PROXY_MAX_CONCURRENCY))
                    or str(PER_PROXY_MAX_CONCURRENCY)
                ),
            ),
        )
        self._transport_factory = transport_factory
        self._clients: dict[str, httpx.AsyncClient] = {}
        self._sems: dict[str, asyncio.Semaphore] = {}
        self._global_sem: asyncio.Semaphore | None = None
        self._emergency_direct_sem: asyncio.Semaphore | None = None
        self._last_emergency_state: bool = False
        self._in_flight: dict[str, int] = {p.label: 0 for p in self._proxies}
        self._cooldowns: dict[str, float] = {p.label: 0.0 for p in self._proxies}
        self._cooldown_level: dict[str, int] = {p.label: 0 for p in self._proxies}
        self._needs_health_check: dict[str, bool] = {p.label: False for p in self._proxies}
        self._health_check_locks: dict[str, asyncio.Lock] = {}
        self._sf_lock: asyncio.Lock | None = None
        self._sf_inflight: dict[CanonicalKey, asyncio.Task[list[dict[str, Any]] | None]] = {}
        self._escape_inflight: dict[tuple[Any, ...], asyncio.Task[list[dict[str, Any]] | None]] = {}
        self._stale_cache: dict[CanonicalKey, tuple[float, list[dict[str, Any]]]] = {}
        self._escape_cache: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
        self._metrics: dict[str, Any] = {
            "requests_200": defaultdict(int),
            "requests_429": defaultdict(int),
            "requests_403": defaultdict(int),
            "timeouts": defaultdict(int),
            "cooldown_remaining_sec": {p.label: 0.0 for p in self._proxies},
            "in_flight": {p.label: 0 for p in self._proxies},
            "health_check_success": defaultdict(int),
            "health_check_fail": defaultdict(int),
            "unique_keys_per_tick": 0,
            "total_panels_per_tick": 0,
            "active_ws_clients": 0,
            "escape_fetches_per_tick": 0,
            "escape_failures_total": 0,
            "escape_cache_hits": 0,
            "escape_cache_misses": 0,
            "tick_duration_ms": deque(maxlen=60),
            "stale_cache_hits": 0,
            "error_fallback_count": 0,
        }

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

    def _init_loop_resources(self) -> None:
        """Inicializa clientes AsyncClient, semáforos y locks vinculados al loop activo."""
        self._global_sem = asyncio.Semaphore(GLOBAL_MAX_CONCURRENCY)  # defensa: techo si se añaden más salidas
        self._emergency_direct_sem = asyncio.Semaphore(EMERGENCY_DIRECT_MAX_CONCURRENCY)
        self._sf_lock = asyncio.Lock()
        for p in self._proxies:
            if p.label not in self._sems:
                self._sems[p.label] = asyncio.Semaphore(self._per_proxy_max_concurrency)
            if p.label not in self._health_check_locks:
                self._health_check_locks[p.label] = asyncio.Lock()
            if p.label not in self._clients:
                client_kwargs: dict[str, Any] = {
                    "timeout": httpx.Timeout(connect=2.5, read=3.5, write=2.5, pool=2.5),
                    "limits": httpx.Limits(max_connections=10, max_keepalive_connections=5),
                }
                if self._transport_factory is not None:
                    client_kwargs["transport"] = self._transport_factory(p)
                elif p.proxy_url:
                    client_kwargs["proxy"] = p.proxy_url
                self._clients[p.label] = httpx.AsyncClient(**client_kwargs)

    async def startup(self) -> None:
        """Enlaza el colector al event loop actual de FastAPI e inicializa AsyncClients."""
        running_loop = asyncio.get_running_loop()
        if self._loop is not None and self._loop is not running_loop:
            raise RuntimeError("PanelCollector initialized on different event loop")
        self._loop = running_loop
        self._init_loop_resources()

    async def _ensure_ready(self) -> None:
        running_loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = running_loop
        elif self._loop is not running_loop:
            raise RuntimeError("PanelCollector initialized on different event loop")
        if not self._clients or self._sf_lock is None:
            self._init_loop_resources()

    async def aclose(self) -> None:
        """Cierra todos los AsyncClient activos antes de reset_instance()."""
        for client in list(self._clients.values()):
            await client.aclose()
        self._clients.clear()
        self._sems.clear()
        self._health_check_locks.clear()
        self._sf_inflight.clear()
        self._escape_inflight.clear()
        self._global_sem = None
        self._emergency_direct_sem = None
        self._sf_lock = None
        self._loop = None

    def is_emergency_mode(self) -> bool:
        """True si se fuerza modo emergencia o si todos los proxies externos están en cooldown."""
        if os.getenv("P2P_EMERGENCY_DIRECT_MODE", "0") == "1":
            return True
        external = [p for p in self._proxies if p.label != "direct"]
        if not external:
            return False
        now = time.monotonic()
        return all(self._cooldowns.get(p.label, 0.0) > now for p in external)

    def _check_emergency_transition(self) -> bool:
        active = self.is_emergency_mode()
        if active != self._last_emergency_state:
            self._last_emergency_state = active
            if active:
                logger.warning(
                    "Modo emergencia DIRECT activado (proxies externos en cooldown): "
                    "tick=%.1fs, escape_cache=%.0fs, stale_cache=%.0fs, direct_conc=%d",
                    EMERGENCY_TICK_INTERVAL_SECONDS,
                    EMERGENCY_ESCAPE_CACHE_TTL_SECONDS,
                    EMERGENCY_STALE_CACHE_TTL_SECONDS,
                    EMERGENCY_DIRECT_MAX_CONCURRENCY,
                )
            else:
                logger.info("Modo emergencia DIRECT desactivado: ruta(s) externa(s) saludable(s)")
        return active

    def _effective_escape_cache_ttl(self) -> float:
        return EMERGENCY_ESCAPE_CACHE_TTL_SECONDS if self._check_emergency_transition() else ESCAPE_CACHE_TTL_SECONDS

    def _effective_stale_cache_ttl(self) -> float:
        return EMERGENCY_STALE_CACHE_TTL_SECONDS if self._check_emergency_transition() else STALE_CACHE_TTL_SECONDS

    def recommended_tick_interval(self, default_interval: float) -> float:
        """Retorna intervalo recomendado entre ticks (5.0s en emergencia direct; default en operación normal)."""
        if self._check_emergency_transition():
            return max(float(default_interval), EMERGENCY_TICK_INTERVAL_SECONDS)
        return float(default_interval)

    def record_tick_duration(self, duration_ms: float) -> None:
        """Registra duración del tick en ms (deque maxlen=60)."""
        self._metrics["tick_duration_ms"].append(round(max(0.0, float(duration_ms)), 3))

    def get_metrics_snapshot(self, *, active_ws_clients: int | None = None) -> dict[str, Any]:
        """Retorna copia JSON-serializable de todas las métricas actuales del colector."""
        self._sync_dynamic_metrics()
        if active_ws_clients is not None:
            self._metrics["active_ws_clients"] = int(active_ws_clients)

        durations = sorted(float(x) for x in self._metrics["tick_duration_ms"])
        p50_ms = durations[len(durations) // 2] if durations else 0.0
        p95_idx = min(len(durations) - 1, int(len(durations) * 0.95)) if durations else 0
        p95_ms = durations[p95_idx] if durations else 0.0
        total_panels = int(self._metrics.get("total_panels_per_tick") or 0)
        unique_keys = int(self._metrics.get("unique_keys_per_tick") or 0)
        dedup_ratio = round(unique_keys / total_panels, 4) if total_panels > 0 else 0.0
        escape_tick = int(self._metrics.get("escape_fetches_per_tick") or 0)
        escape_rate = round(escape_tick / total_panels, 4) if total_panels > 0 else 0.0
        now = time.monotonic()
        healthy_routes = sum(1 for p in self._proxies if self._cooldowns.get(p.label, 0.0) <= now)

        return {
            "emergency_mode": self._check_emergency_transition(),
            "healthy_routes_count": healthy_routes,
            "requests_200": dict(self._metrics["requests_200"]),
            "requests_429": dict(self._metrics["requests_429"]),
            "requests_403": dict(self._metrics["requests_403"]),
            "timeouts": dict(self._metrics["timeouts"]),
            "cooldown_remaining_sec": dict(self._metrics["cooldown_remaining_sec"]),
            "in_flight": dict(self._metrics["in_flight"]),
            "health_check_success": dict(self._metrics["health_check_success"]),
            "health_check_fail": dict(self._metrics["health_check_fail"]),
            "active_ws_clients": int(self._metrics.get("active_ws_clients") or 0),
            "unique_keys_per_tick": unique_keys,
            "total_panels_per_tick": total_panels,
            "dedup_ratio": dedup_ratio,
            "escape_fetches_per_tick": escape_tick,
            "escape_rate": escape_rate,
            "escape_failures_total": int(self._metrics.get("escape_failures_total") or 0),
            "escape_cache_hits": int(self._metrics.get("escape_cache_hits") or 0),
            "escape_cache_misses": int(self._metrics.get("escape_cache_misses") or 0),
            "tick_duration_ms": list(self._metrics["tick_duration_ms"]),
            "tick_p50_ms": round(p50_ms, 2),
            "tick_p95_ms": round(p95_ms, 2),
            "stale_cache_hits": int(self._metrics.get("stale_cache_hits") or 0),
            "error_fallback_count": int(self._metrics.get("error_fallback_count") or 0),
        }

    def get_proxy_health(self) -> dict[str, dict[str, Any]]:
        """Retorna métricas de salud por salida (label solamente; nunca expone proxy_url ni credenciales)."""
        self._sync_dynamic_metrics()
        out: dict[str, dict[str, Any]] = {}
        for p in self._proxies:
            label = p.label
            out[label] = {
                "requests_200": int(self._metrics["requests_200"].get(label, 0)),
                "requests_429": int(self._metrics["requests_429"].get(label, 0)),
                "requests_403": int(self._metrics["requests_403"].get(label, 0)),
                "timeouts": int(self._metrics["timeouts"].get(label, 0)),
                "cooldown_remaining_sec": float(self._metrics["cooldown_remaining_sec"].get(label, 0.0)),
                "cooldown_level": int(self._cooldown_level.get(label, 0)),
                "in_flight": int(self._metrics["in_flight"].get(label, 0)),
                "health_check_success": int(self._metrics["health_check_success"].get(label, 0)),
                "health_check_fail": int(self._metrics["health_check_fail"].get(label, 0)),
            }
        return out

    def _sync_dynamic_metrics(self) -> None:
        now = time.monotonic()
        self._metrics["cooldown_remaining_sec"] = {
            p.label: max(0.0, round(self._cooldowns.get(p.label, 0.0) - now, 3))
            for p in self._proxies
        }
        self._metrics["in_flight"] = {
            p.label: int(self._in_flight.get(p.label, 0))
            for p in self._proxies
        }

    def _apply_cooldown(self, proxy_label: str, *, is_timeout: bool) -> None:
        schedule = TIMEOUT_BACKOFF_SECONDS if is_timeout else RATE_LIMIT_BACKOFF_SECONDS
        next_level = min(3, self._cooldown_level.get(proxy_label, 0) + 1)
        self._cooldown_level[proxy_label] = next_level
        duration = schedule[next_level - 1]
        self._cooldowns[proxy_label] = time.monotonic() + duration
        if proxy_label != "direct":
            self._needs_health_check[proxy_label] = True
        self._sync_dynamic_metrics()

    async def _run_health_check(self, proxy_label: str) -> bool:
        """Ejecuta 1 request trivial de re-entry antes de reintegrar warp2/warp3 tras cooldown."""
        client = self._clients[proxy_label]
        payload = {
            "asset": DEFAULT_ASSET,
            "fiat": DEFAULT_FIAT,
            "tradeType": DEFAULT_TRADE_TYPE,
            "page": 1,
            "rows": 1,
            "transAmount": 0,
            "payTypes": [],
            "countries": [],
            "publisherType": None,
        }
        try:
            resp = await client.post(
                BAPI_SEARCH_URL,
                json=payload,
                headers=BAPI_HEADERS,
                timeout=HEALTH_CHECK_TIMEOUT_SECONDS,
            )
            if resp.status_code == 200:
                self._needs_health_check[proxy_label] = False
                self._cooldown_level[proxy_label] = 0
                self._cooldowns[proxy_label] = 0.0
                self._metrics["health_check_success"][proxy_label] += 1
                self._sync_dynamic_metrics()
                return True
        except (httpx.TimeoutException, httpx.RequestError):
            pass

        level = max(1, min(3, self._cooldown_level.get(proxy_label, 1)))
        duration = RATE_LIMIT_BACKOFF_SECONDS[level - 1]
        self._cooldowns[proxy_label] = time.monotonic() + duration
        self._metrics["health_check_fail"][proxy_label] += 1
        self._sync_dynamic_metrics()
        return False

    async def _select_healthy_proxy(self) -> str | None:
        now = time.monotonic()
        candidates = [
            p.label
            for p in self._proxies
            if self._cooldowns.get(p.label, 0.0) <= now
        ]
        if not candidates:
            return None

        candidates.sort(key=lambda lbl: self._in_flight.get(lbl, 0))
        for lbl in candidates:
            if lbl != "direct" and self._needs_health_check.get(lbl, False):
                hc_lock = self._health_check_locks[lbl]
                async with hc_lock:
                    if self._cooldowns.get(lbl, 0.0) > time.monotonic():
                        continue
                    if self._needs_health_check.get(lbl, False):
                        healthy = await self._run_health_check(lbl)
                        if not healthy:
                            continue
            return lbl
        return None

    async def _post_bapi(
        self,
        payload: dict[str, Any],
        *,
        trade_type: str,
        asset: str,
        fiat: str,
    ) -> list[dict[str, Any]] | None:
        """Envía POST a Binance BAPI usando salida sana, semáforos, jitter y manejo de cooldown."""
        assert self._global_sem is not None
        proxy_label = await self._select_healthy_proxy()
        if proxy_label is None:
            self._sync_dynamic_metrics()
            return None

        client = self._clients[proxy_label]
        sem = self._sems[proxy_label]
        emergency_active = self._check_emergency_transition()
        effective_sem = (
            self._emergency_direct_sem
            if (emergency_active and proxy_label == "direct" and self._emergency_direct_sem is not None)
            else sem
        )
        resp: httpx.Response | None = None
        async with self._global_sem, effective_sem:
            self._in_flight[proxy_label] = self._in_flight.get(proxy_label, 0) + 1
            self._sync_dynamic_metrics()
            try:
                if self._in_flight[proxy_label] > 1:
                    jitter = random.uniform(0.120, 0.250) if emergency_active else random.uniform(0.030, 0.080)
                    await asyncio.sleep(jitter)
                resp = await client.post(BAPI_SEARCH_URL, json=payload, headers=BAPI_HEADERS)
            except (httpx.TimeoutException, httpx.RequestError):
                self._metrics["timeouts"][proxy_label] += 1
                self._apply_cooldown(proxy_label, is_timeout=True)
                return None
            finally:
                self._in_flight[proxy_label] = max(0, self._in_flight.get(proxy_label, 1) - 1)
                self._sync_dynamic_metrics()

        if resp.status_code == 200:
            self._metrics["requests_200"][proxy_label] += 1
            self._cooldown_level[proxy_label] = 0
            self._cooldowns[proxy_label] = 0.0
            self._sync_dynamic_metrics()
            try:
                body = resp.json()
            except ValueError:
                return None
            if isinstance(body, dict) and isinstance(body.get("data"), list):
                return _serialize_bapi_ads_if_needed(
                    body["data"],
                    trade_type=trade_type,
                    asset=asset,
                    fiat=fiat,
                )
            return None

        if resp.status_code == 429:
            self._metrics["requests_429"][proxy_label] += 1
            self._apply_cooldown(proxy_label, is_timeout=False)
            return None

        if resp.status_code == 403:
            self._metrics["requests_403"][proxy_label] += 1
            self._apply_cooldown(proxy_label, is_timeout=False)
            return None

        return None

    async def _fetch_one(self, key: CanonicalKey) -> list[dict[str, Any]] | None:
        payload = {
            "asset": key.asset,
            "fiat": key.fiat,
            "tradeType": key.trade_type,
            "page": key.page,
            "rows": key.rows,
            "transAmount": 0,
            "payTypes": [],
            "countries": [],
            "publisherType": None,
        }
        ads = await self._post_bapi(
            payload,
            trade_type=key.trade_type,
            asset=key.asset,
            fiat=key.fiat,
        )
        if ads is not None:
            self._stale_cache[key] = (time.monotonic(), ads)
        return ads

    async def _fetch_one_tracked(self, key: CanonicalKey) -> list[dict[str, Any]] | None:
        """Ejecuta _fetch_one y limpia _sf_inflight dentro del asyncio.Lock al terminar."""
        try:
            return await self._fetch_one(key)
        finally:
            if self._sf_lock is not None:
                async with self._sf_lock:
                    if self._sf_inflight.get(key) is asyncio.current_task():
                        self._sf_inflight.pop(key, None)

    async def fetch_deduped(
        self,
        keys: Iterable[CanonicalKey],
    ) -> dict[CanonicalKey, FetchResult]:
        """Obtiene páginas crudas deduplicadas por CanonicalKey con singleflight, pacing y stale_cache (60s)."""
        await self._ensure_ready()
        assert self._sf_lock is not None

        unique_keys = list(dict.fromkeys(keys))
        if not unique_keys:
            return {}

        tasks_by_key: dict[CanonicalKey, asyncio.Task[list[dict[str, Any]] | None]] = {}

        async with self._sf_lock:
            for key in unique_keys:
                existing = self._sf_inflight.get(key)
                if existing is not None and not existing.done():
                    tasks_by_key[key] = existing
                else:
                    task = asyncio.create_task(self._fetch_one_tracked(key))
                    self._sf_inflight[key] = task
                    tasks_by_key[key] = task

        task_list = [tasks_by_key[k] for k in unique_keys]
        raw_results = await asyncio.gather(*task_list, return_exceptions=True)

        now = time.monotonic()
        stale_ttl = self._effective_stale_cache_ttl()
        output: dict[CanonicalKey, FetchResult] = {}
        for key, res in zip(unique_keys, raw_results, strict=True):
            if not isinstance(res, BaseException) and res is not None:
                output[key] = FetchResult(ads=res, stale=False, error=None)
                continue
            stale_entry = self._stale_cache.get(key)
            if stale_entry is not None and (now - stale_entry[0]) < stale_ttl:
                self._metrics["stale_cache_hits"] += 1
                output[key] = FetchResult(ads=stale_entry[1], stale=True, error="stale_cache")
            else:
                self._metrics["error_fallback_count"] += 1
                output[key] = FetchResult(ads=None, stale=False, error="upstream_error")
        return output

    async def _run_escape_tracked(
        self,
        exact_key: tuple[Any, ...],
        filters: PanelFilters,
        key: CanonicalKey,
    ) -> list[dict[str, Any]] | None:
        from src.core.spread_monitor import SpreadMonitor

        pay_types = SpreadMonitor.resolve_binance_pay_types(filters.bank or "Todos")
        payload = {
            "asset": key.asset,
            "fiat": key.fiat,
            "tradeType": key.trade_type,
            "page": key.page,
            "rows": key.rows,
            "transAmount": str(filters.amount_ves) if filters.amount_ves > 0 else 0,
            "payTypes": pay_types,
            "countries": [],
            "publisherType": "merchant" if filters.merchant_only else None,
        }
        try:
            ads = await self._post_bapi(
                payload,
                trade_type=key.trade_type,
                asset=key.asset,
                fiat=key.fiat,
            )
            if ads is None:
                self._metrics["escape_failures_total"] += 1
                return None
            self._escape_cache[exact_key] = (time.monotonic(), ads)
            return ads
        finally:
            if self._sf_lock is not None:
                async with self._sf_lock:
                    if self._escape_inflight.get(exact_key) is asyncio.current_task():
                        self._escape_inflight.pop(exact_key, None)

    async def fetch_escape(
        self,
        filters: PanelFilters,
        key: CanonicalKey,
    ) -> list[dict[str, Any]] | None:
        """Fetch puntual con filtros exactos, singleflight y escape_cache 10s."""
        await self._ensure_ready()
        assert self._sf_lock is not None
        exact_key = (
            key.asset,
            key.fiat,
            key.trade_type,
            round(float(filters.amount_ves or 0.0), 2),
            filters.bank,
            bool(filters.merchant_only),
            bool(filters.hide_promoted),
            filters.max_time_min,
            (filters.sort_by or "price").strip().lower(),
        )
        now = time.monotonic()
        escape_ttl = self._effective_escape_cache_ttl()
        cached = self._escape_cache.get(exact_key)
        if cached is not None and (now - cached[0]) < escape_ttl:
            self._metrics["escape_cache_hits"] += 1
            return cached[1]

        joined_inflight = False
        async with self._sf_lock:
            now = time.monotonic()
            cached = self._escape_cache.get(exact_key)
            if cached is not None and (now - cached[0]) < escape_ttl:
                self._metrics["escape_cache_hits"] += 1
                return cached[1]
            existing = self._escape_inflight.get(exact_key)
            if existing is not None and not existing.done():
                task = existing
                joined_inflight = True
            else:
                self._metrics["escape_cache_misses"] += 1
                self._metrics["escape_fetches_per_tick"] += 1
                task = asyncio.create_task(self._run_escape_tracked(exact_key, filters, key))
                self._escape_inflight[exact_key] = task

        if joined_inflight:
            self._metrics["escape_cache_hits"] += 1
        return await asyncio.shield(task) if joined_inflight else await task
