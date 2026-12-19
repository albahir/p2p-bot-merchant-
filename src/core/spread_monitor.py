import atexit
import logging
import os
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, ClassVar

import httpx
from sqlalchemy.exc import SQLAlchemyError
from tenacity import BaseRetrying, RetryError, stop_after_attempt

from src.core.binance_client import (
    BinanceAuthError,
    BinanceP2PClient,
    BinanceTransientError,
    BinanceWeightExceededError,
)
from src.core.binance_schemas import (
    resolve_effective_ad_max_fiat,
    resolve_effective_ad_surplus_usdt,
)

logger = logging.getLogger("spread_monitor")

ORGANIC_DECOY_GAP_TOLERANCE: float = 0.005


def _round_ad_price_3(value: Any) -> float:
    """Conserva hasta 3 decimales exactos (.005/.001) con redondeo HALF_UP sin truncamiento binario."""
    try:
        dec = Decimal(str(value or "0")).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        return float(dec)
    except (InvalidOperation, ValueError, TypeError):
        return 0.0

_UPSTREAM_RECOVERABLE_ERRORS: tuple[type[BaseException], ...] = (
    httpx.HTTPError,
    RetryError,
    BinanceWeightExceededError,
    BinanceAuthError,
    BinanceTransientError,
    RuntimeError,
    ValueError,
    KeyError,
    OSError,
    TypeError,
)
_LIVE_QUOTE_FALLBACK_ERRORS: tuple[type[BaseException], ...] = (
    *_UPSTREAM_RECOVERABLE_ERRORS,
    ImportError,
    SQLAlchemyError,
)


def _search_ads_fast(client: Any, **kwargs: Any) -> Any:
    """Usa 1 intento rápido en consultas públicas de monitoreo en vivo para evitar cuelgues de 36s."""
    search_fn = client.search_p2p_ads
    if kwargs.get("use_public_bapi") and isinstance(getattr(search_fn, "retry", None), BaseRetrying):
        retry_with = getattr(search_fn, "retry_with", None)
        if callable(retry_with):
            return retry_with(stop=stop_after_attempt(1))(client, **kwargs)
    return search_fn(**kwargs)

_ORDERBOOK_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}
_PANEL_ADS_CACHE: dict[tuple[Any, ...], tuple[float, tuple[int, list[dict[str, Any]], str]]] = {}
_PANEL_STALE_CACHE: dict[tuple[Any, ...], tuple[float, tuple[int, list[dict[str, Any]], str]]] = {}
_VOLUME_QUOTES_CACHE: dict[tuple[Any, ...], tuple[float, list["BankRateQuote"]]] = {}
_REF_RATE_CACHE: dict[str, tuple[float, float]] = {}
CACHE_TTL_SECONDS: float = 12.0
PANEL_CACHE_TTL_SECONDS: float = 2.0
PANEL_MAX_ADAPTIVE_CACHE_TTL_SECONDS: float = 2.35
PANEL_STALE_TTL_SECONDS: float = 60.0
MAX_PANEL_CACHE_ENTRIES: int = 256
BAPI_RATE_LIMIT_COOLDOWN_SECONDS: float = 30.0
PROXY_ROUTE_COOLDOWN_SECONDS: float = 30.0
GLOBAL_BAPI_CASCADE_COOLDOWN_SECONDS: float = 30.0
GLOBAL_BAPI_CASCADE_THRESHOLD: int = 3
REF_RATE_TTL_SECONDS: float = 30.0
_RAW_BAPI_CONC = int(os.getenv("P2P_BAPI_MAX_CONCURRENCY", "24") or "24")
MAX_BAPI_UPSTREAM_CONCURRENCY: int = max(4, min(32, _RAW_BAPI_CONC))
MAX_BAPI_CONCURRENCY_PER_IP: int = max(1, min(6, int(os.getenv("P2P_BAPI_MAX_PER_IP", "3") or "3")))
BAPI_QUEUE_WAIT_TIMEOUT_SECONDS: float = max(0.5, float(os.getenv("P2P_BAPI_QUEUE_TIMEOUT_SEC", "3.5") or "3.5"))
ALLOWED_P2P_ASSETS: frozenset[str] = frozenset({"USDT", "USDC", "BTC", "FDUSD", "BNB", "ETH"})
ALLOWED_P2P_FIATS: frozenset[str] = frozenset({"VES", "USD", "COP", "ARS", "PEN", "BRL"})


def quantize_panel_amount_ves(amount_ves: float) -> float:
    """Agrupa montos cercanos en buckets de caché para compartir consultas entre usuarios."""
    if amount_ves <= 0:
        return 0.0
    if amount_ves < 10_000:
        return float(round(amount_ves / 1_000.0) * 1_000)
    if amount_ves < 50_000:
        return float(round(amount_ves / 5_000.0) * 5_000)
    return float(round(amount_ves / 10_000.0) * 10_000)


def resolve_bapi_proxy_pool() -> list[str]:
    """Lee P2P_BAPI_PROXY_URLS (ej. 'direct,socks5://127.0.0.1:40000' para WARP gratuito)."""
    raw = os.getenv("P2P_BAPI_PROXY_URLS", "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def compute_effective_panel_cache_ttl(active_unique_books: int) -> float:
    """Escala suavemente el TTL fresco (2.0s -> 4.0s) bajo carga multiusuario (>12 libros únicos)."""
    if active_unique_books <= 12:
        return PANEL_CACHE_TTL_SECONDS
    extra_ratio = min(1.0, float(active_unique_books - 12) / 24.0)
    return round(
        PANEL_CACHE_TTL_SECONDS
        + (PANEL_MAX_ADAPTIVE_CACHE_TTL_SECONDS - PANEL_CACHE_TTL_SECONDS) * extra_ratio,
        2,
    )


class _InFlightPanelCall:
    """Coordina solicitudes concurrentes idénticas (Singleflight) para evitar ráfagas repetidas."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: tuple[int, list[dict[str, Any]], str] | None = None


_PANEL_CACHE_LOCK = threading.Lock()
_PANEL_INFLIGHT: dict[tuple[Any, ...], _InFlightPanelCall] = {}
_BAPI_UPSTREAM_SEM = threading.BoundedSemaphore(MAX_BAPI_UPSTREAM_CONCURRENCY)
_BAPI_SHARED_EXECUTOR_LOCK = threading.Lock()
_BAPI_SHARED_EXECUTOR: ThreadPoolExecutor | None = None
_SHARED_CLIENT_LOCK = threading.Lock()
_SHARED_PUBLIC_CLIENT: BinanceP2PClient | None = None
_BAPI_CIRCUIT_BREAKER_UNTIL: float = 0.0
_BAPI_KEY_BREAKERS: dict[tuple[Any, ...], float] = {}
_RECENT_429_BOOKS: dict[tuple[Any, ...], float] = {}


def _get_shared_bapi_executor() -> ThreadPoolExecutor:
    """Retorna un único ThreadPoolExecutor acotado para BAPI, evitando explosión de hilos bajo carga multiusuario."""
    global _BAPI_SHARED_EXECUTOR
    with _BAPI_SHARED_EXECUTOR_LOCK:
        if _BAPI_SHARED_EXECUTOR is None:
            _BAPI_SHARED_EXECUTOR = ThreadPoolExecutor(
                max_workers=MAX_BAPI_UPSTREAM_CONCURRENCY,
                thread_name_prefix="bapi-panel",
            )
        return _BAPI_SHARED_EXECUTOR


_SHARED_PROXY_CLIENTS: dict[str, BinanceP2PClient] = {}
_PROXY_IP_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_PROXY_INFLIGHT_COUNTS: dict[str, int] = {}
_PROXY_RR_COUNTER: int = 0
_PROXY_COOLDOWN_UNTIL: dict[str, float] = {}

def _get_proxy_semaphore_locked(norm_proxy: str) -> threading.BoundedSemaphore:
    sem = _PROXY_IP_SEMAPHORES.get(norm_proxy)
    if sem is None:
        sem = threading.BoundedSemaphore(MAX_BAPI_CONCURRENCY_PER_IP)
        _PROXY_IP_SEMAPHORES[norm_proxy] = sem
    return sem


def _normalize_proxy_entry(proxy_entry: str) -> str:
    return "" if proxy_entry.strip().lower() == "direct" else proxy_entry.strip()


def _mark_proxy_rate_limited(proxy_url: str | None, cooldown_seconds: float = PROXY_ROUTE_COOLDOWN_SECONDS) -> None:
    """Pone en enfriamiento temporal una salida específica tras recibir 429 o fallo de red."""
    norm = (proxy_url or "").strip()
    now_ts = time.monotonic()
    with _SHARED_CLIENT_LOCK:
        _PROXY_COOLDOWN_UNTIL[norm] = max(_PROXY_COOLDOWN_UNTIL.get(norm, 0.0), now_ts + cooldown_seconds)


def _select_proxy_round_robin_locked(pool: list[str], now_ts: float) -> str:
    """Selecciona la salida sana con menor carga en vuelo (Least-Loaded + Round-Robin)."""
    global _PROXY_RR_COUNTER
    total = len(pool)
    start_idx = _PROXY_RR_COUNTER % total
    _PROXY_RR_COUNTER += 1

    healthy: list[tuple[int, int, str]] = []
    fb_norm = _normalize_proxy_entry(pool[start_idx])
    fb_until = _PROXY_COOLDOWN_UNTIL.get(fb_norm, 0.0)
    for offset in range(total):
        cand_norm = _normalize_proxy_entry(pool[(start_idx + offset) % total])
        cand_until = _PROXY_COOLDOWN_UNTIL.get(cand_norm, 0.0)
        if now_ts >= cand_until:
            healthy.append((_PROXY_INFLIGHT_COUNTS.get(cand_norm, 0), offset, cand_norm))
        elif cand_until < fb_until:
            fb_norm = cand_norm
            fb_until = cand_until
    if healthy:
        healthy.sort(key=lambda x: (x[0], x[1]))
        return healthy[0][2]
    return fb_norm


def _get_shared_public_binance_client(route_key: tuple[Any, ...] | None = None) -> BinanceP2PClient:
    """Retorna un cliente Keep-Alive rotando salidas por Round-Robin saludable si P2P_BAPI_PROXY_URLS está configurado."""
    global _SHARED_PUBLIC_CLIENT
    _ = route_key  # Conservado por compatibilidad de firma
    pool = resolve_bapi_proxy_pool()
    with _SHARED_CLIENT_LOCK:
        if pool:
            norm_proxy = _select_proxy_round_robin_locked(pool, time.monotonic())
            client = _SHARED_PROXY_CLIENTS.get(norm_proxy)
            if client is None:
                client = BinanceP2PClient(proxy_url=norm_proxy or None)
                _SHARED_PROXY_CLIENTS[norm_proxy] = client
            return client
        if _SHARED_PUBLIC_CLIENT is None:
            _SHARED_PUBLIC_CLIENT = BinanceP2PClient()
        return _SHARED_PUBLIC_CLIENT


def _is_rate_limit_error(exc: BaseException) -> bool:
    if isinstance(exc, BinanceWeightExceededError):
        return True
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code in (418, 429)
    return False


def clear_bapi_breakers() -> None:
    """Restablece manualmente los circuit breakers globales y por libro."""
    global _BAPI_CIRCUIT_BREAKER_UNTIL
    with _PANEL_CACHE_LOCK:
        _BAPI_CIRCUIT_BREAKER_UNTIL = 0.0
        _BAPI_KEY_BREAKERS.clear()
        _RECENT_429_BOOKS.clear()


def _is_bapi_breaker_open(breaker_key: tuple[Any, ...] | None = None) -> bool:
    now_ts = time.monotonic()
    with _PANEL_CACHE_LOCK:
        if now_ts < _BAPI_CIRCUIT_BREAKER_UNTIL:
            return True
        if breaker_key is not None:
            return now_ts < _BAPI_KEY_BREAKERS.get(breaker_key, 0.0)
        return False


def _trip_bapi_breaker(reason: BaseException, breaker_key: tuple[Any, ...] | None = None) -> None:
    """Abre cooldown aislado para un libro concreto; solo activa bloqueo global ante cascada real de >=3 libros."""
    global _BAPI_CIRCUIT_BREAKER_UNTIL
    now_ts = time.monotonic()
    tripped_global = False
    with _PANEL_CACHE_LOCK:
        if breaker_key is None:
            was_open = now_ts < _BAPI_CIRCUIT_BREAKER_UNTIL
            _BAPI_CIRCUIT_BREAKER_UNTIL = max(
                _BAPI_CIRCUIT_BREAKER_UNTIL,
                now_ts + BAPI_RATE_LIMIT_COOLDOWN_SECONDS,
            )
            tripped_global = not was_open
        else:
            prev_until = _BAPI_KEY_BREAKERS.get(breaker_key, 0.0)
            _BAPI_KEY_BREAKERS[breaker_key] = max(prev_until, now_ts + BAPI_RATE_LIMIT_COOLDOWN_SECONDS)
            # Limpiar fallos vencidos fuera de la ventana de 5s
            expired_recent = [k for k, ts_v in _RECENT_429_BOOKS.items() if (now_ts - ts_v) > 5.0]
            for k in expired_recent:
                _RECENT_429_BOOKS.pop(k, None)
            _RECENT_429_BOOKS[breaker_key] = now_ts
            # Evitar fuga de memoria en diccionario de breakers
            for k in [k for k, until_ts in _BAPI_KEY_BREAKERS.items() if now_ts >= until_ts]:
                _BAPI_KEY_BREAKERS.pop(k, None)
            if len(_RECENT_429_BOOKS) >= GLOBAL_BAPI_CASCADE_THRESHOLD:
                was_open = now_ts < _BAPI_CIRCUIT_BREAKER_UNTIL
                _BAPI_CIRCUIT_BREAKER_UNTIL = max(
                    _BAPI_CIRCUIT_BREAKER_UNTIL,
                    now_ts + GLOBAL_BAPI_CASCADE_COOLDOWN_SECONDS,
                )
                tripped_global = not was_open
    if tripped_global:
        logger.warning(
            "Circuit Breaker BAPI global abierto por %.1fs tras cascada multi-libro (%s).",
            GLOBAL_BAPI_CASCADE_COOLDOWN_SECONDS,
            reason,
        )
    elif breaker_key is not None:
        logger.warning(
            "Cooldown aislado BAPI (%ss) para libro %s (%s).",
            BAPI_RATE_LIMIT_COOLDOWN_SECONDS,
            breaker_key,
            reason,
        )


def _read_stale_panel_cache_locked(
    cache_key: tuple[Any, ...],
    now_ts: float,
) -> tuple[int, list[dict[str, Any]], str] | None:
    """Retorna el último snapshot válido dentro de PANEL_STALE_TTL_SECONDS (debe llamarse bajo _PANEL_CACHE_LOCK)."""
    entry = _PANEL_STALE_CACHE.get(cache_key)
    if entry is None:
        return None
    ts_val, (raw_total, ads, _src) = entry
    if (now_ts - ts_val) >= PANEL_STALE_TTL_SECONDS:
        _PANEL_STALE_CACHE.pop(cache_key, None)
        return None
    return (raw_total, [dict(ad) for ad in ads], "stale_cache")


def _store_panel_cache_entry_locked(
    store: dict[tuple[Any, ...], tuple[float, tuple[int, list[dict[str, Any]], str]]],
    cache_key: tuple[Any, ...],
    now_ts: float,
    payload: tuple[int, list[dict[str, Any]], str],
    ttl_seconds: float,
) -> None:
    """Almacena un snapshot en caché expirando entradas vencidas y acotando a MAX_PANEL_CACHE_ENTRIES."""
    expired_keys = [
        k for k, (ts_val, _val) in store.items() if (now_ts - ts_val) >= ttl_seconds
    ]
    for k in expired_keys:
        store.pop(k, None)
    while len(store) >= MAX_PANEL_CACHE_ENTRIES:
        oldest_key = next(iter(store))
        store.pop(oldest_key, None)
    store[cache_key] = (now_ts, payload)


def reset_panel_runtime_state() -> None:
    """Limpia cachés de paneles, estado de breakers, ejecutor compartido y clientes Keep-Alive."""
    global _BAPI_CIRCUIT_BREAKER_UNTIL, _BAPI_SHARED_EXECUTOR, _SHARED_PUBLIC_CLIENT, _PROXY_RR_COUNTER
    with _PANEL_CACHE_LOCK:
        _PANEL_ADS_CACHE.clear()
        _PANEL_STALE_CACHE.clear()
        _ORDERBOOK_CACHE.clear()
        _BAPI_CIRCUIT_BREAKER_UNTIL = 0.0
        _BAPI_KEY_BREAKERS.clear()
        _RECENT_429_BOOKS.clear()
        for pending in list(_PANEL_INFLIGHT.values()):
            pending.event.set()
        _PANEL_INFLIGHT.clear()
    with _BAPI_SHARED_EXECUTOR_LOCK:
        if _BAPI_SHARED_EXECUTOR is not None:
            _BAPI_SHARED_EXECUTOR.shutdown(wait=False, cancel_futures=True)
            _BAPI_SHARED_EXECUTOR = None
    with _SHARED_CLIENT_LOCK:
        if _SHARED_PUBLIC_CLIENT is not None:
            _SHARED_PUBLIC_CLIENT.close()
            _SHARED_PUBLIC_CLIENT = None
        for proxy_client in list(_SHARED_PROXY_CLIENTS.values()):
            proxy_client.close()
        _SHARED_PROXY_CLIENTS.clear()
        _PROXY_IP_SEMAPHORES.clear()
        _PROXY_INFLIGHT_COUNTS.clear()
        _PROXY_COOLDOWN_UNTIL.clear()
        _PROXY_RR_COUNTER = 0


atexit.register(reset_panel_runtime_state)


@dataclass
class BankRateQuote:
    """Cotización de tasas de compra y venta P2P para un banco o método de pago."""
    bank_name: str
    buy_rate: float       # Tasa a la que compras USDT (entregas Bs)
    sell_rate: float      # Tasa a la que vendes USDT (recibes Bs)
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    total_ads: int = 0
    score: float = 0.0
    liquidity_pct: float = 0.0
    binance_code: str = ""
    exchanges: list[str] = field(default_factory=lambda: ["binance"])
    source: str = "binance"


    @property
    def spread_ves(self) -> float:
        if self.buy_rate <= 0 or self.sell_rate <= 0:
            return 0.0
        return round(self.sell_rate - self.buy_rate, 4)

    @property
    def spread_pct(self) -> float:
        if self.buy_rate <= 0 or self.sell_rate <= 0:
            return 0.0
        return round((self.spread_ves / self.buy_rate) * 100, 4)


@dataclass
class NetProfitCalculation:
    """Resultado desglosado de rentabilidad neta real de un ciclo comercial P2P."""
    crypto_amount: float
    buy_price: float
    sell_price: float
    gross_buy_ves: float
    gross_sell_ves: float
    binance_fee_ves: float
    bank_fee_buy_ves: float
    bank_fee_sell_ves: float
    net_profit_ves: float
    net_profit_usdt: float
    gross_spread_pct: float
    net_spread_pct: float
    is_profitable: bool
    is_viable: bool
    warning_level: str
    warning_message: str


class SpreadMonitor:
    """Servicio de monitoreo de spread, arbitraje interbancario y alertas de rentabilidad."""

    MIN_VIABLE_SPREAD_PCT: float = 0.80  # Regla de oro para operar en Bolívares

    @classmethod
    def calculate_cycle_net_profit(
        cls,
        crypto_amount: float,
        buy_price: float,
        sell_price: float,
        binance_maker_fee_pct: float = 0.0025,  # 0.25% base oficial VES Maker
        bank_fee_pct: float = 0.003,            # 0.30% comisión interbancaria al enviar Bs (BUY)
    ) -> NetProfitCalculation:
        """Calcula la ganancia neta real descontando comisiones de Binance y comisión bancaria saliente (BUY)."""
        gross_buy = crypto_amount * buy_price
        gross_sell = crypto_amount * sell_price

        # Comisión de Binance (en VES equivalente sobre la venta o por anuncio)
        binance_fee = gross_sell * binance_maker_fee_pct

        # Banca venezolana: 0.30% solo al enviar bolívares en compra (BUY); recepción en venta (SELL) es 0%.
        bank_fee_buy = gross_buy * bank_fee_pct
        bank_fee_sell = 0.0

        total_costs_ves = gross_buy + binance_fee + bank_fee_buy
        net_profit_ves = round(gross_sell - total_costs_ves, 2)

        # Retorno equivalente en USDT (recomprando a la tasa de compra)
        net_profit_usdt = round(net_profit_ves / buy_price, 4) if buy_price > 0 else 0.0

        # Spreads porcentuales
        gross_spread_pct = round(((sell_price - buy_price) / buy_price) * 100, 2) if buy_price > 0 else 0.0
        net_spread_pct = round((net_profit_ves / gross_buy) * 100, 2) if gross_buy > 0 else 0.0

        is_profitable = net_profit_ves > 0
        is_viable = gross_spread_pct >= cls.MIN_VIABLE_SPREAD_PCT and is_profitable

        warning_level = "OK"
        warning_msg = "Margen operativo saludable."

        if not is_profitable:
            warning_level = "LOSS"
            warning_msg = "Operación a PÉRDIDA. Las comisiones bancarias y de Binance superan el spread bruto."
        elif not is_viable:
            warning_level = "CRITICAL_MARGIN"
            warning_msg = (
                f"Alerta: Spread bruto ({gross_spread_pct:.2f}%) inferior al mínimo recomendado del "
                f"{cls.MIN_VIABLE_SPREAD_PCT:.2f}%. Alto riesgo de rentabilidad nula tras costos ocultos."
            )

        return NetProfitCalculation(
            crypto_amount=crypto_amount,
            buy_price=buy_price,
            sell_price=sell_price,
            gross_buy_ves=round(gross_buy, 2),
            gross_sell_ves=round(gross_sell, 2),
            binance_fee_ves=round(binance_fee, 2),
            bank_fee_buy_ves=round(bank_fee_buy, 2),
            bank_fee_sell_ves=round(bank_fee_sell, 2),
            net_profit_ves=net_profit_ves,
            net_profit_usdt=net_profit_usdt,
            gross_spread_pct=gross_spread_pct,
            net_spread_pct=net_spread_pct,
            is_profitable=is_profitable,
            is_viable=is_viable,
            warning_level=warning_level,
            warning_message=warning_msg,
        )

    @staticmethod
    def calculate_bcv_gap(p2p_price: float, bcv_rate: float) -> float:
        """Calcula el porcentaje de brecha cambiaria entre el mercado P2P y la tasa oficial del BCV."""
        if bcv_rate <= 0:
            return 0.0
        return round(((p2p_price - bcv_rate) / bcv_rate) * 100, 2)

    def generate_arbitrage_matrix(self, quotes: list[BankRateQuote]) -> list[dict[str, Any]]:
        """Genera una matriz comparativa banco por banco con spreads y rentabilidades estimadas."""
        matrix: list[dict[str, Any]] = []
        for q in quotes:
            calc = self.calculate_cycle_net_profit(
                crypto_amount=100.0,
                buy_price=q.buy_rate,
                sell_price=q.sell_rate,
            )
            matrix.append({
                "bank": q.bank_name,
                "buy_rate": q.buy_rate,
                "sell_rate": q.sell_rate,
                "spread_ves": q.spread_ves,
                "spread_pct": q.spread_pct,
                "est_profit_ves_100u": calc.net_profit_ves,
                "is_viable": calc.is_viable,
                "warning_level": calc.warning_level,
            })
        return sorted(matrix, key=lambda x: x["spread_pct"], reverse=True)

    def find_best_cross_arbitrage(self, quotes: list[BankRateQuote]) -> dict[str, Any] | None:
        """Encuentra la mejor oportunidad de arbitraje interbancario (comprar en banco A y vender en banco B distinto)."""
        if not quotes or len(quotes) < 2:
            return None

        best_cross: dict[str, Any] | None = None
        best_spread_pct = -999.0

        for q_buy in quotes:
            for q_sell in quotes:
                # El arbitraje cruzado requiere entidades o métodos distintos
                if q_buy.bank_name == q_sell.bank_name or q_buy.buy_rate <= 0 or q_sell.sell_rate <= 0:
                    continue

                spread_ves = round(q_sell.sell_rate - q_buy.buy_rate, 4)
                spread_pct = round((spread_ves / q_buy.buy_rate) * 100, 2)

                if spread_pct > best_spread_pct:
                    calc = self.calculate_cycle_net_profit(
                        crypto_amount=100.0,
                        buy_price=q_buy.buy_rate,
                        sell_price=q_sell.sell_rate,
                    )
                    best_spread_pct = spread_pct
                    best_cross = {
                        "buy_bank": q_buy.bank_name,
                        "buy_rate": q_buy.buy_rate,
                        "sell_bank": q_sell.bank_name,
                        "sell_rate": q_sell.sell_rate,
                        "spread_ves": spread_ves,
                        "spread_pct": spread_pct,
                        "net_profit_ves_100u": calc.net_profit_ves,
                        "is_viable": calc.is_viable,
                        "buy_source": getattr(q_buy, "source", "unknown"),
                        "sell_source": getattr(q_sell, "source", "unknown"),
                    }

        return best_cross

    BANK_PAY_TYPE_MAP: ClassVar[dict[str, str]] = {
        "Banco de Venezuela": "SpecificBank",
        "Banesco": "Banesco",
        "Pago Móvil": "PagoMovil",
        "Mercantil": "Mercantil",
        "Bancamiga": "Bancamiga",
        "BBVA Banco Provincial": "BBVABancoProvincial",
        "BNC Banco Nacional de Crédito": "BancoNacionaldeCredito",
        "Banco Activo": "BancoActivo",
    }

    # Mapa de los 21 métodos de pago oficiales de Binance P2P detectados en Venezuela
    BINANCE_METHODS_MAP: ClassVar[dict[str, str]] = {
        "Pago Móvil": "PagoMovil",
        "Banesco": "Banesco",
        "Banco de Venezuela": "BancoDeVenezuela",
        "Mercantil": "Mercantil",
        "Transferencia Bancaria (BANK)": "BANK",
        "BBVA Provincial": "Provincial",
        "BNC Banco Nacional de Crédito": "BNCBancoNacional",
        "Bancamiga": "Bancamiga",
        "BBVA Bank": "BBVABank",
        "Bancaribe": "Bancaribe",
        "Banco del Tesoro": "BancoDelTesoro",
        "Banco Venezolano de Crédito": "BancoVeneCredit",
        "BDDT Banco Digital": "BDDT",
        "Banplus": "Banplus",
        "Specific Bank": "SpecificBank",
        "Banco Plaza": "BancoPlaza",
        "BFC Banco Fondo Común": "BFC",
        "Banco Activo": "BancoActivo",
        "Recarga Pines": "RecargaPines",
        "R4 Banco Microfinanciero": "R4",
        "N58 Banco Digital": "N58",
    }

    @staticmethod
    def _normalize_bank_name(raw_name: str) -> str:
        """Normaliza nombres crudos devueltos por APIs externas al nombre institucional estándar."""
        mapping = {
            "PagoMovil": "Pago Móvil",
            "BancoDeVenezuela": "Banco de Venezuela",
            "BNCBancoNacional": "BNC Banco Nacional de Crédito",
            "Provincial": "BBVA Provincial",
            "BBVABank": "BBVA Provincial",
            "BANK": "Transferencia Bancaria",
            "BancoDelTesoro": "Banco del Tesoro",
            "BancoVeneCredit": "Banco Venezolano de Crédito",
            "BDDT": "Banco Digital de los Trabajadores",
            "BFC": "BFC Banco Fondo Común",
            "BancoActivo": "Banco Activo",
            "BancoPlaza": "Banco Plaza",
            "R4": "R4 Banco Microfinanciero",
            "N58": "N58 Banco Digital",
            "SpecificBank": "Banco de Venezuela (Transferencias)",
        }
        return mapping.get(raw_name, raw_name)

    @classmethod
    def resolve_binance_pay_types(cls, bank_filter: str | None) -> list[str]:
        """Mapea un nombre o filtro de banco a la lista blanca de payTypes oficiales de Binance P2P."""
        if not bank_filter:
            return []
        clean = bank_filter.strip()
        if not clean or clean.lower() == "todos":
            return []

        whitelist_aliases: dict[str, list[str]] = {
            "pago móvil": ["PagoMovil"],
            "pagomovil": ["PagoMovil"],
            "banesco": ["Banesco"],
            "banco de venezuela": ["BancoDeVenezuela", "SpecificBank"],
            "bandodevenezuela": ["BancoDeVenezuela", "SpecificBank"],
            "venezuela": ["BancoDeVenezuela", "SpecificBank"],
            "specificbank": ["SpecificBank"],
            "mercantil": ["Mercantil"],
            "bbva": ["Provincial", "BBVABank", "BBVABancoProvincial"],
            "bbva provincial": ["Provincial", "BBVABank", "BBVABancoProvincial"],
            "bbva banco provincial": ["Provincial", "BBVABank", "BBVABancoProvincial"],
            "provincial": ["Provincial", "BBVABank", "BBVABancoProvincial"],
            "bnc": ["BNCBancoNacional", "BancoNacionaldeCredito"],
            "banco nacional de credito": ["BNCBancoNacional", "BancoNacionaldeCredito"],
            "banco nacional de crédito": ["BNCBancoNacional", "BancoNacionaldeCredito"],
            "bnc banco nacional de crédito": ["BNCBancoNacional", "BancoNacionaldeCredito"],
            "bancamiga": ["Bancamiga"],
            "transferencia bancaria": ["BANK"],
            "bank": ["BANK"],
            "bancaribe": ["Bancaribe"],
            "banco del tesoro": ["BancoDelTesoro"],
            "banplus": ["Banplus"],
            "bfc": ["BFC"],
            "bfc banco fondo común": ["BFC"],
            "banco activo": ["BancoActivo"],
            "banco plaza": ["BancoPlaza"],
        }
        lower_key = clean.lower()
        if lower_key in whitelist_aliases:
            return whitelist_aliases[lower_key]

        # Permitir coincidencia exacta contra valores de BINANCE_METHODS_MAP
        for label, code in cls.BINANCE_METHODS_MAP.items():
            if lower_key in (label.lower(), code.lower()):
                return [code]

        return []

    @classmethod
    def canonical_user_bank_name(cls, raw_name: str) -> str:
        """Normaliza nombres cortos o alias de bancos venezolanos al nombre canónico del perfil de usuario."""
        cleaned = (raw_name or "").strip()
        if not cleaned:
            return ""
        low = cleaned.lower()
        aliases: dict[str, str] = {
            "venezuela": "Banco de Venezuela",
            "bdv": "Banco de Venezuela",
            "banco de venezuela": "Banco de Venezuela",
            "bancodevenezuela": "Banco de Venezuela",
            "banco de venezuela (transferencias)": "Banco de Venezuela",
            "specificbank": "Banco de Venezuela",
            "specific bank": "Banco de Venezuela",
            "banesco": "Banesco",
            "mercantil": "Mercantil",
            "banco mercantil": "Mercantil",
            "pago móvil": "Pago Móvil",
            "pago movil": "Pago Móvil",
            "pagomovil": "Pago Móvil",
            "provincial": "BBVA Provincial",
            "bbva provincial": "BBVA Provincial",
            "bbva banco provincial": "BBVA Provincial",
            "bbva bank": "BBVA Provincial",
            "bnc": "BNC",
            "bnc banco nacional de crédito": "BNC",
            "bnc banco nacional de credito": "BNC",
            "banco nacional de crédito": "BNC",
            "bancamiga": "Bancamiga",
            "bancaribe": "Bancaribe",
            "banplus": "Banplus",
            "banco del tesoro": "Banco del Tesoro",
            "tesoro": "Banco del Tesoro",
            "bfc": "BFC",
            "bfc banco fondo común": "BFC",
            "bfc banco fondo comun": "BFC",
            "banco fondo comun": "BFC",
            "banco fondo común": "BFC",
            "banco activo": "Banco Activo",
            "banco plaza": "Banco Plaza",
            "venezolano de crédito": "Banco Venezolano de Crédito",
            "banco venezolano de crédito": "Banco Venezolano de Crédito",
        }
        if low in aliases:
            return aliases[low]
        normalized = cls._normalize_bank_name(cleaned)
        return aliases.get(normalized.lower(), normalized)

    @classmethod
    def bank_matches_user_bank(cls, candidate_bank: str, user_bank: str) -> bool:
        """Verifica si una cotización o asiento contable corresponde a uno de los bancos registrados del usuario."""
        c_norm = cls.canonical_user_bank_name(candidate_bank).lower()
        u_norm = cls.canonical_user_bank_name(user_bank).lower()
        if not c_norm or not u_norm:
            return False
        if c_norm == u_norm:
            return True
        return u_norm in c_norm or c_norm in u_norm

    def recommend_for_user_profile(
        self,
        quotes: list[BankRateQuote],
        preferred_banks: list[str] | None = None,
        bank_balances: dict[str, float] | None = None,
        amount_usdt: float = 100.0,
        mode: str = "MY_BANKS",
    ) -> dict[str, Any]:
        """Adapta y prioriza cotizaciones y rutas de arbitraje según los bancos y saldos del operador."""
        raw_pref = list(preferred_banks or [])
        raw_bals = dict(bank_balances or {})

        normalized_balances: dict[str, float] = {}
        for b_key, b_val in raw_bals.items():
            canon = self.canonical_user_bank_name(b_key)
            if canon:
                normalized_balances[canon] = round(normalized_balances.get(canon, 0.0) + float(b_val or 0.0), 2)

        canonical_prefs: list[str] = []
        seen_prefs: set[str] = set()
        for b_name in [*raw_pref, *normalized_balances.keys()]:
            canon = self.canonical_user_bank_name(b_name)
            if canon and canon not in seen_prefs:
                seen_prefs.add(canon)
                canonical_prefs.append(canon)

        effective_mode = "MY_BANKS" if (mode.upper() == "MY_BANKS" and canonical_prefs) else "ALL_BANKS"

        def _is_user_bank(bank_label: str) -> bool:
            return any(self.bank_matches_user_bank(bank_label, ub) for ub in canonical_prefs)

        def _resolve_balance(bank_label: str) -> float:
            canon = self.canonical_user_bank_name(bank_label)
            if canon in normalized_balances:
                return normalized_balances[canon]
            for ub, bal in normalized_balances.items():
                if self.bank_matches_user_bank(bank_label, ub):
                    return bal
            return 0.0

        enriched_quotes: list[dict[str, Any]] = []
        for q in quotes:
            is_mine = _is_user_bank(q.bank_name)
            if effective_mode == "MY_BANKS" and not is_mine:
                continue
            avail_ves = _resolve_balance(q.bank_name)
            req_ves = round(amount_usdt * q.buy_rate, 2) if q.buy_rate > 0 else 0.0
            has_cap = avail_ves >= req_ves > 0
            rec_score = round(
                q.spread_pct + (2.5 if is_mine else 0.0) + (1.5 if has_cap else 0.0),
                4,
            )
            enriched_quotes.append({
                "bank_name": q.bank_name,
                "canonical_bank": self.canonical_user_bank_name(q.bank_name),
                "buy_rate": q.buy_rate,
                "sell_rate": q.sell_rate,
                "spread_ves": q.spread_ves,
                "spread_pct": q.spread_pct,
                "total_ads": q.total_ads,
                "liquidity_pct": q.liquidity_pct,
                "is_user_bank": is_mine,
                "available_balance_ves": avail_ves,
                "has_sufficient_balance": has_cap,
                "recommendation_score": rec_score,
            })

        enriched_quotes.sort(
            key=lambda item: (
                1 if item["is_user_bank"] else 0,
                1 if item["has_sufficient_balance"] else 0,
                item["spread_pct"],
            ),
            reverse=True,
        )

        # Generar rutas recomendadas (Compra -> Venta)
        candidate_quotes = [
            q for q in quotes if (effective_mode == "ALL_BANKS" or _is_user_bank(q.bank_name))
        ]
        routes: list[dict[str, Any]] = []
        for buy_q in candidate_quotes:
            if buy_q.buy_rate <= 0:
                continue
            for sell_q in candidate_quotes:
                if sell_q.sell_rate <= 0:
                    continue
                same_bank = buy_q.bank_name == sell_q.bank_name
                capital_ves = round(amount_usdt * buy_q.buy_rate, 2)
                gross_out_ves = round(amount_usdt * sell_q.sell_rate, 2)
                interbank_fee_ves = 0.0 if same_bank else round(capital_ves * 0.003, 2)
                net_profit_ves = round(gross_out_ves - capital_ves - interbank_fee_ves, 2)
                net_roi_pct = round((net_profit_ves / capital_ves) * 100, 2) if capital_ves > 0 else 0.0
                net_profit_usdt = round(net_profit_ves / sell_q.sell_rate, 4) if sell_q.sell_rate > 0 else 0.0

                buy_is_mine = _is_user_bank(buy_q.bank_name)
                sell_is_mine = _is_user_bank(sell_q.bank_name)
                avail_buy_ves = _resolve_balance(buy_q.bank_name)
                has_cap = avail_buy_ves >= capital_ves > 0

                routes.append({
                    "buy_bank": buy_q.bank_name,
                    "buy_rate": buy_q.buy_rate,
                    "sell_bank": sell_q.bank_name,
                    "sell_rate": sell_q.sell_rate,
                    "is_same_bank": same_bank,
                    "bank_fee_pct": 0.0 if same_bank else 0.3,
                    "capital_required_ves": capital_ves,
                    "available_balance_ves": avail_buy_ves,
                    "has_sufficient_balance": has_cap,
                    "is_user_route": buy_is_mine and sell_is_mine,
                    "net_roi_pct": net_roi_pct,
                    "net_profit_ves": net_profit_ves,
                    "net_profit_usdt": net_profit_usdt,
                })

        routes.sort(
            key=lambda r: (
                1 if r["is_user_route"] else 0,
                1 if r["has_sufficient_balance"] else 0,
                r["net_roi_pct"],
            ),
            reverse=True,
        )

        return {
            "mode": effective_mode,
            "preferred_banks": canonical_prefs,
            "bank_balances": normalized_balances,
            "quotes": enriched_quotes,
            "recommended_routes": routes[:3],
        }

    def fetch_pitbullchain_quotes(
        self,
        exchange: str = "binance",
        timeout: float = 6.0,
    ) -> list[BankRateQuote]:
        """Obtiene el ranking y cotizaciones agregadas de bancos P2P desde la API de PitbullChain."""
        url = f"https://pitbullchain.com/api/p2p/banks?exchange={exchange}"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)",
            "Accept": "application/json",
        }
        quotes: list[BankRateQuote] = []
        now = datetime.now(UTC)

        try:
            with httpx.Client(timeout=timeout, headers=headers) as client:
                resp = client.get(url)
                if resp.status_code != 200:
                    logger.debug(f"PitbullChain API returned status {resp.status_code}")
                    return []

                payload = resp.json()
                data = payload.get("data", {})
                banks_list = data.get("banks", [])

                seen_banks: dict[str, BankRateQuote] = {}
                target_exchange = exchange.strip().lower() if exchange else ""
                for b in banks_list:
                    raw_bank = str(b.get("bank", "")).strip()
                    if not raw_bank:
                        continue

                    exchanges = [str(e) for e in b.get("exchanges", ["binance"])]
                    if target_exchange and exchanges and target_exchange not in [e.lower() for e in exchanges]:
                        continue

                    norm_bank = self._normalize_bank_name(raw_bank)
                    # En PitbullChain / Binance P2P:
                    # - avgBuyPrice = pestaña COMPRAR de Takers = tasa a la que el Comerciante Maker VENDE USDT
                    # - avgSellPrice = pestaña VENDER de Takers = tasa a la que el Comerciante Maker COMPRA USDT
                    raw_takers_buy = float(b.get("avgBuyPrice", 0.0) or 0.0)
                    raw_takers_sell = float(b.get("avgSellPrice", 0.0) or 0.0)

                    maker_buy_rate = round(raw_takers_sell, 2) if raw_takers_sell > 0 else 0.0
                    maker_sell_rate = round(raw_takers_buy, 2) if raw_takers_buy > 0 else 0.0

                    if maker_buy_rate <= 0 and maker_sell_rate <= 0:
                        continue

                    total_ads = int(b.get("totalAds", 0) or 0)
                    score = float(b.get("score", 0.0) or 0.0)
                    liquidity_pct = float(b.get("liquidityPct", 0.0) or 0.0)
                    binance_code = str(b.get("binanceId", "") or b.get("bankCode", "") or "")

                    if norm_bank in seen_banks:
                        existing = seen_banks[norm_bank]
                        existing.total_ads += total_ads
                        existing.liquidity_pct = round(existing.liquidity_pct + liquidity_pct, 2)
                        if maker_buy_rate > 0 and (existing.buy_rate <= 0 or maker_buy_rate < existing.buy_rate):
                            existing.buy_rate = maker_buy_rate
                        if maker_sell_rate > 0 and maker_sell_rate > existing.sell_rate:
                            existing.sell_rate = maker_sell_rate
                        continue

                    quote_obj = BankRateQuote(
                        bank_name=norm_bank,
                        buy_rate=maker_buy_rate,
                        sell_rate=maker_sell_rate,
                        updated_at=now,
                        total_ads=total_ads,
                        score=score,
                        liquidity_pct=liquidity_pct,
                        binance_code=binance_code,
                        exchanges=exchanges,
                        source="pitbullchain",
                    )
                    seen_banks[norm_bank] = quote_obj
                    quotes.append(quote_obj)

            return quotes
        except (httpx.HTTPError, ValueError, KeyError, OSError, RuntimeError) as e:
            logger.debug(f"No se pudo consultar PitbullChain API ({e})")
            return []

    def fetch_yadio_rate(self, fiat: str = "VES", timeout: float = 5.0) -> float | None:
        """Consulta la tasa P2P consolidada de mercado libre en Yadio API."""
        url = f"https://api.yadio.io/rate/{fiat}"
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    val = data.get("usd")
                    return float(val) if val is not None else None
        except (httpx.HTTPError, ValueError, KeyError, OSError, RuntimeError) as e:
            logger.debug(f"Error consultando Yadio API: {e}")
        return None

    def fetch_criptoya_rate(
        self,
        asset: str = "USDT",
        fiat: str = "VES",
        volume: float = 1.0,
        timeout: float = 5.0,
    ) -> dict[str, float] | None:
        """Consulta el spread consolidado Ask/Bid de Binance P2P en CriptoYa API."""
        url = f"https://criptoya.com/api/binancep2p/{asset}/{fiat}/{volume}"
        try:
            with httpx.Client(timeout=timeout) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    ask = float(data.get("ask", 0.0) or 0.0)
                    bid = float(data.get("bid", 0.0) or 0.0)
                    if ask > 0 and bid > 0:
                        return {"ask": ask, "bid": bid}
        except (httpx.HTTPError, ValueError, KeyError, OSError, RuntimeError) as e:
            logger.debug(f"Error consultando CriptoYa API: {e}")
        return None

    def fetch_live_quotes(
        self,
        client: Any | None = None,
        asset: str = "USDT",
        fiat: str = "VES",
        banks: list[str] | None = None,
        use_public_bapi: bool = False,
        exchange: str = "binance",
        trans_amount_ves: float | None = None,
        merchant_only: bool = False,
    ) -> list[BankRateQuote]:
        """Obtiene las mejores cotizaciones de compra y venta por banco con arquitectura Failover Multinivel.

        Nivel 1: PitbullChain Aggregated API + enriquecimiento en vivo por monto (transAmount) en Binance BAPI.
        Nivel 2: Binance P2P Client (SAPI / BAPI).
        Nivel 3: CriptoYa / Yadio API (Ancla macro de mercado).
        Nivel 4: Cotizaciones calibradas en memoria (Fail-closed / offline).
        """
        # Si se suministró un cliente explícito (ej. en tests automatizados), usarlo directamente
        if client is not None:
            target_banks = banks or list(self.BANK_PAY_TYPE_MAP.keys())
            quotes: list[BankRateQuote] = []
            now = datetime.now(UTC)

            try:
                from src.core.binance_client import BinanceP2PClient

                is_live_binance = isinstance(client, BinanceP2PClient) and use_public_bapi

                if is_live_binance:
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        fut_buy = pool.submit(
                            client.search_p2p_ads,
                            asset=asset,
                            fiat=fiat,
                            trade_type="BUY",
                            rows=20,
                            trans_amount=trans_amount_ves,
                            merchant_check=merchant_only,
                            use_public_bapi=use_public_bapi,
                        )
                        fut_sell = pool.submit(
                            client.search_p2p_ads,
                            asset=asset,
                            fiat=fiat,
                            trade_type="SELL",
                            rows=20,
                            trans_amount=trans_amount_ves,
                            merchant_check=merchant_only,
                            use_public_bapi=use_public_bapi,
                        )
                        buy_resp = fut_buy.result()
                        sell_resp = fut_sell.result()
                else:
                    buy_resp = client.search_p2p_ads(
                        asset=asset,
                        fiat=fiat,
                        trade_type="BUY",
                        rows=20,
                        trans_amount=trans_amount_ves,
                        merchant_check=merchant_only,
                        use_public_bapi=use_public_bapi,
                    )
                    sell_resp = client.search_p2p_ads(
                        asset=asset,
                        fiat=fiat,
                        trade_type="SELL",
                        rows=20,
                        trans_amount=trans_amount_ves,
                        merchant_check=merchant_only,
                        use_public_bapi=use_public_bapi,
                    )

                for bank in target_banks:
                    pay_code = self.BANK_PAY_TYPE_MAP.get(bank, "").lower()
                    bank_lower = bank.lower()

                    buy_tab_prices: list[float] = []
                    for item in buy_resp.data:
                        names_lower = [b.lower() for b in item.bank_names]
                        if any(bank_lower in n or (pay_code and pay_code in n) for n in names_lower):
                            buy_tab_prices.append(float(item.adv.price))

                    sell_tab_prices: list[float] = []
                    for item in sell_resp.data:
                        names_lower = [b.lower() for b in item.bank_names]
                        if any(bank_lower in n or (pay_code and pay_code in n) for n in names_lower):
                            sell_tab_prices.append(float(item.adv.price))

                    total_bank_ads = len(buy_tab_prices) + len(sell_tab_prices)
                    if total_bank_ads == 0:
                        continue

                    if is_live_binance:
                        # En Binance P2P real:
                        # - Pestaña SELL (sell_tab_prices) = usuarios vendiendo = Comerciante COMPRA (buy_rate)
                        # - Pestaña BUY (buy_tab_prices) = usuarios comprando = Comerciante VENDE (sell_rate)
                        top_sell_tab = sorted(sell_tab_prices, reverse=True)[:5]
                        top_buy_tab = sorted(buy_tab_prices)[:5]
                        # Ignorar el primer outlier extremo si hay >= 3 anuncios en la punta
                        buy_rate = (
                            round(top_sell_tab[1] if len(top_sell_tab) >= 3 else top_sell_tab[0], 2)
                            if top_sell_tab
                            else 0.0
                        )
                        sell_rate = (
                            round(top_buy_tab[1] if len(top_buy_tab) >= 3 else top_buy_tab[0], 2)
                            if top_buy_tab
                            else 0.0
                        )
                        if buy_rate > 0 or sell_rate > 0:
                            quotes.append(
                                BankRateQuote(
                                    bank_name=bank,
                                    buy_rate=buy_rate,
                                    sell_rate=sell_rate,
                                    updated_at=now,
                                    total_ads=total_bank_ads,
                                    source="binance",
                                )
                            )
                    else:
                        best_buy = min(buy_tab_prices) if buy_tab_prices else None
                        best_sell = max(sell_tab_prices) if sell_tab_prices else None
                        if best_buy is not None and best_sell is not None:
                            quotes.append(
                                BankRateQuote(
                                    bank_name=bank,
                                    buy_rate=best_buy,
                                    sell_rate=best_sell,
                                    updated_at=now,
                                    total_ads=total_bank_ads,
                                    source="binance",
                                )
                            )
                        elif best_buy is not None:
                            quotes.append(
                                BankRateQuote(
                                    bank_name=bank,
                                    buy_rate=best_buy,
                                    sell_rate=round(best_buy * 1.01, 2),
                                    updated_at=now,
                                    total_ads=total_bank_ads,
                                    source="binance",
                                )
                            )

                if quotes:
                    return quotes
                logger.warning("No se encontraron órdenes P2P para los bancos especificados.")
                return []
            except _UPSTREAM_RECOVERABLE_ERRORS as e:
                logger.warning(f"Fallo consultando cliente Binance P2P ({e}).")
                return []

        has_volume_filter = bool((trans_amount_ves and trans_amount_ves > 0) or merchant_only)
        base_cache_key = (exchange, 0.0, False)
        cache_key = (
            exchange,
            round(float(trans_amount_ves or 0.0), -2),
            bool(merchant_only),
        )
        now_ts = time.monotonic()
        cached_entry = _VOLUME_QUOTES_CACHE.get(cache_key)
        if cached_entry and (now_ts - cached_entry[0]) < CACHE_TTL_SECONDS:
            return [replace(q) for q in cached_entry[1]]

        # Nivel 1: PitbullChain Aggregated API (reutilizar caché base si sigue vigente para no duplicar HTTP)
        base_cached = _VOLUME_QUOTES_CACHE.get(base_cache_key)
        if base_cached and (now_ts - base_cached[0]) < CACHE_TTL_SECONDS:
            pitbull_quotes = [replace(q) for q in base_cached[1]]
        else:
            pitbull_quotes = self.fetch_pitbullchain_quotes(exchange=exchange)
            if pitbull_quotes:
                _VOLUME_QUOTES_CACHE[base_cache_key] = (now_ts, [replace(q) for q in pitbull_quotes])
                if pitbull_quotes[0].buy_rate > 0:
                    _REF_RATE_CACHE[fiat] = (now_ts, pitbull_quotes[0].buy_rate)

        # Si el usuario filtró por monto específico (trans_amount_ves) o solo verificados,
        # consultar el libro real de Binance P2P con ese filtro exacto para ajustar las puntas de cada banco
        if has_volume_filter and not _is_bapi_breaker_open():
            try:
                bapi_client = _get_shared_public_binance_client()
                live_filtered = self.fetch_live_quotes(
                    client=bapi_client,
                    asset=asset,
                    fiat=fiat,
                    banks=banks,
                    use_public_bapi=True,
                    trans_amount_ves=trans_amount_ves,
                    merchant_only=merchant_only,
                )
                if live_filtered and pitbull_quotes:
                    by_name = {self._normalize_bank_name(q.bank_name): q for q in live_filtered}
                    for pq in pitbull_quotes:
                        norm_pq = self._normalize_bank_name(pq.bank_name)
                        if norm_pq in by_name:
                            lq = by_name[norm_pq]
                            pq.buy_rate = lq.buy_rate
                            pq.sell_rate = lq.sell_rate
                            if lq.total_ads > 0:
                                pq.total_ads = lq.total_ads
                            pq.source = "binance_filtered"
                elif live_filtered:
                    _VOLUME_QUOTES_CACHE[cache_key] = (now_ts, [replace(q) for q in live_filtered])
                    return live_filtered
            except _LIVE_QUOTE_FALLBACK_ERRORS as e:
                if _is_rate_limit_error(e):
                    _trip_bapi_breaker(e)
                logger.debug(f"Enriquecimiento BAPI por volumen omitido: {e}")

        if pitbull_quotes:
            _VOLUME_QUOTES_CACHE[cache_key] = (now_ts, [replace(q) for q in pitbull_quotes])
            return pitbull_quotes

        # Nivel 2: Binance P2P BAPI / SAPI con credenciales si están disponibles
        b_client: BinanceP2PClient | None = None
        owns_auth_client = False
        try:
            from config.settings import Settings
            from src.security.api_key_manager import ApiKeyManager

            settings = Settings()
            api_key = ""
            private_key = ""
            try:
                km = ApiKeyManager(master_key=settings.MASTER_ENCRYPTION_KEY)
                api_key = km.get_secret("binance_api_key") or ""
                private_key = km.get_secret("binance_private_key") or ""
            except (SQLAlchemyError, ValueError, KeyError, OSError, RuntimeError, TypeError):
                api_key = ""
                private_key = ""

            if api_key or private_key:
                b_client = BinanceP2PClient(api_key=api_key, private_key_pem=private_key)
                owns_auth_client = True
            elif not _is_bapi_breaker_open():
                b_client = _get_shared_public_binance_client()

            if b_client is not None:
                binance_quotes = self.fetch_live_quotes(
                    client=b_client,
                    asset=asset,
                    fiat=fiat,
                    banks=banks,
                    use_public_bapi=True,
                    trans_amount_ves=trans_amount_ves,
                    merchant_only=merchant_only,
                )
                if binance_quotes:
                    _VOLUME_QUOTES_CACHE[cache_key] = (now_ts, [replace(q) for q in binance_quotes])
                    return binance_quotes
        except _LIVE_QUOTE_FALLBACK_ERRORS as e:
            if _is_rate_limit_error(e):
                _trip_bapi_breaker(e)
            logger.debug(f"Fallo Nivel 2 Binance Client: {e}")
        finally:
            if owns_auth_client and b_client is not None:
                b_client.close()

        # Fail-closed: Si no se obtuvieron cotizaciones de los libros reales P2P, no fabricar datos sintéticos
        logger.warning("FAIL-CLOSED: No se obtuvieron cotizaciones P2P reales ni de PitbullChain ni de Binance API.")
        return []

    @staticmethod
    def select_organic_orderbook_ads(
        ads: Sequence[dict[str, Any]],
        *,
        is_sell_tab: bool = False,
    ) -> list[dict[str, Any]]:
        """Ordena anuncios priorizando puntas orgánicas y descartando señuelos <85% en [0]."""
        valid = [dict(a) for a in ads if float(a.get("price") or 0.0) > 0]
        if not valid:
            return []
        organic = [a for a in valid if not a.get("is_promoted")]
        candidates = organic if organic else valid
        candidates.sort(key=lambda x: float(x["price"]), reverse=is_sell_tab)

        if len(candidates) >= 3 and "finish_rate_pct" in candidates[0]:
            p0 = float(candidates[0]["price"])
            p1 = float(candidates[1]["price"])
            finish0 = float(candidates[0].get("finish_rate_pct") or 0.0)
            if finish0 < 85.0 and p1 > 0:
                gap_ratio = ((p0 - p1) / p1) if is_sell_tab else ((p1 - p0) / p1)
                if gap_ratio > ORGANIC_DECOY_GAP_TOLERANCE:
                    candidates = candidates[1:]
        return candidates

    def fetch_filtered_orderbook(
        self,
        amount_usdt: float = 100.0,
        amount_ves: float | None = None,
        bank: str = "Todos",
        merchant_only: bool = False,
        hide_promoted: bool = True,
        rows: int = 10,
        client: Any | None = None,
    ) -> dict[str, Any]:
        """Consulta el libro de órdenes real de Binance P2P filtrado por banco, monto (transAmount) y verificados.

        Calcula el Spread por Precio tanto en modalidad Taker (tomar anuncios existentes) como Maker
        (publicar anuncio propio compitiendo en la punta del libro).
        """
        safe_usdt = max(1.0, min(float(amount_usdt), 100000.0))
        safe_rows = max(1, min(int(rows), 20))
        pay_types = self.resolve_binance_pay_types(bank)
        clean_bank = bank.strip() if bank and bank.strip() else "Todos"
        now_ts = time.monotonic()

        # Verificar caché rápida antes de cualquier llamada de red (Yadio / Binance)
        fast_cache_key = (
            clean_bank.lower(),
            round(safe_usdt, 1),
            round(float(amount_ves or 0.0), -1),
            bool(merchant_only),
            bool(hide_promoted),
            safe_rows,
        )
        if client is None:
            fast_cached = _ORDERBOOK_CACHE.get(fast_cache_key)
            if fast_cached and (now_ts - fast_cached[0]) < CACHE_TTL_SECONDS:
                return fast_cached[1]

        # Determinar tasa de referencia real para convertir amount_usdt -> transAmount en Bs (sin inventar tasa fija)
        ref_rate = 0.0
        base_quotes = _VOLUME_QUOTES_CACHE.get(("binance", 0.0, False))
        ref_cached = _REF_RATE_CACHE.get("VES")
        if base_quotes and base_quotes[1]:
            ref_rate = float(base_quotes[1][0].buy_rate or 0.0)
        elif ref_cached and (now_ts - ref_cached[0]) < REF_RATE_TTL_SECONDS:
            ref_rate = float(ref_cached[1] or 0.0)
        elif client is None and (amount_ves is None or amount_ves <= 0):
            yadio = self.fetch_yadio_rate()
            if yadio and yadio > 0:
                ref_rate = float(yadio)
                _REF_RATE_CACHE["VES"] = (now_ts, ref_rate)

        trans_amount_ves = (
            round(float(amount_ves), 2)
            if (amount_ves is not None and amount_ves > 0)
            else (round(safe_usdt * ref_rate, 2) if ref_rate > 0 else 0.0)
        )

        cache_key = (
            clean_bank.lower(),
            round(trans_amount_ves, -2),
            bool(merchant_only),
            bool(hide_promoted),
            safe_rows,
        )
        if client is None:
            cached = _ORDERBOOK_CACHE.get(cache_key)
            if cached and (now_ts - cached[0]) < CACHE_TTL_SECONDS:
                _ORDERBOOK_CACHE[fast_cache_key] = cached
                return cached[1]

        owns_client = client is None
        active_client: Any = _get_shared_public_binance_client() if owns_client else client

        buy_ads: list[dict[str, Any]] = []
        sell_ads: list[dict[str, Any]] = []
        raw_buy_total = 0
        raw_sell_total = 0
        source_label = "binance_bapi"

        trans_arg: float | None = trans_amount_ves if trans_amount_ves > 0 else None

        try:
            if owns_client and _is_bapi_breaker_open():
                source_label = "error_fallback"
                buy_resp: Any = None
                sell_resp: Any = None
            elif isinstance(active_client, BinanceP2PClient):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_buy = pool.submit(
                        _search_ads_fast,
                        active_client,
                        asset="USDT",
                        fiat="VES",
                        trade_type="BUY",
                        rows=safe_rows,
                        pay_types=pay_types,
                        trans_amount=trans_arg,
                        merchant_check=merchant_only,
                        use_public_bapi=True,
                    )
                    fut_sell = pool.submit(
                        _search_ads_fast,
                        active_client,
                        asset="USDT",
                        fiat="VES",
                        trade_type="SELL",
                        rows=safe_rows,
                        pay_types=pay_types,
                        trans_amount=trans_arg,
                        merchant_check=merchant_only,
                        use_public_bapi=True,
                    )
                    buy_resp = fut_buy.result()
                    sell_resp = fut_sell.result()
            else:
                buy_resp = active_client.search_p2p_ads(
                    asset="USDT",
                    fiat="VES",
                    trade_type="BUY",
                    rows=safe_rows,
                    pay_types=pay_types,
                    trans_amount=trans_arg,
                    merchant_check=merchant_only,
                    use_public_bapi=True,
                )
                sell_resp = active_client.search_p2p_ads(
                    asset="USDT",
                    fiat="VES",
                    trade_type="SELL",
                    rows=safe_rows,
                    pay_types=pay_types,
                    trans_amount=trans_arg,
                    merchant_check=merchant_only,
                    use_public_bapi=True,
                )

            if buy_resp is not None and sell_resp is not None:
                raw_buy_total = int(getattr(buy_resp, "total", 0) or 0)
                raw_sell_total = int(getattr(sell_resp, "total", 0) or 0)

                for item in buy_resp.data:
                    serialized_buy = self._serialize_orderbook_ad(
                        item=item,
                        trade_type="BUY",
                        asset="USDT",
                        fiat="VES",
                    )
                    if serialized_buy is not None:
                        buy_ads.append(serialized_buy)

                for item in sell_resp.data:
                    serialized_sell = self._serialize_orderbook_ad(
                        item=item,
                        trade_type="SELL",
                        asset="USDT",
                        fiat="VES",
                    )
                    if serialized_sell is not None:
                        sell_ads.append(serialized_sell)
        except _UPSTREAM_RECOVERABLE_ERRORS as e:
            if owns_client and _is_rate_limit_error(e):
                _trip_bapi_breaker(e)
            logger.warning(f"Fallo consultando orderbook filtrado Binance P2P ({e})")
            source_label = "error_fallback"

        # Ordenar anuncios igual que Binance P2P (conservando promocionados marcados al inicio):
        # Pestaña COMPRAR (BUY): del más barato al más caro
        # Pestaña VENDER (SELL): del más caro al más barato
        promo_buy = [a for a in buy_ads if a.get("is_promoted")]
        raw_org_buy = sorted(
            [a for a in buy_ads if not a.get("is_promoted")],
            key=lambda x: x["price"],
        )
        buy_ads = [*promo_buy, *raw_org_buy]

        promo_sell = [a for a in sell_ads if a.get("is_promoted")]
        raw_org_sell = sorted(
            [a for a in sell_ads if not a.get("is_promoted")],
            key=lambda x: x["price"],
            reverse=True,
        )
        sell_ads = [*promo_sell, *raw_org_sell]

        clean_buy = self.select_organic_orderbook_ads(buy_ads, is_sell_tab=False)
        clean_sell = self.select_organic_orderbook_ads(sell_ads, is_sell_tab=True)
        best_buy_price = float(clean_buy[0]["price"]) if clean_buy else 0.0
        best_sell_price = float(clean_sell[0]["price"]) if clean_sell else 0.0
        if trans_amount_ves <= 0 and best_buy_price > 0:
            trans_amount_ves = round(safe_usdt * best_buy_price, 2)

        # En Binance P2P:
        # - Taker Spread: Compras tomando un anuncio en BUY (best_buy_price) y vendes tomando en SELL (best_sell_price)
        # - Maker Spread (Comerciante con Anuncio): Compras publicando en la columna SELL (best_sell_price)
        #   y vendes publicando en la columna BUY (best_buy_price)
        taker_spread_ves = (
            round(best_sell_price - best_buy_price, 2)
            if (best_buy_price > 0 and best_sell_price > 0)
            else 0.0
        )
        taker_spread_pct = (
            round((taker_spread_ves / best_buy_price) * 100, 2)
            if best_buy_price > 0
            else 0.0
        )

        maker_spread_ves = (
            round(best_buy_price - best_sell_price, 2)
            if (best_buy_price > 0 and best_sell_price > 0)
            else 0.0
        )
        maker_spread_pct = (
            round((maker_spread_ves / best_sell_price) * 100, 2)
            if best_sell_price > 0
            else 0.0
        )

        # Seleccionar el modo más rentable (Maker cuando best_buy_price > best_sell_price, Taker en caso contrario)
        if best_buy_price > best_sell_price > 0:
            calc = self.calculate_cycle_net_profit(
                crypto_amount=safe_usdt,
                buy_price=best_sell_price,
                sell_price=best_buy_price,
                binance_maker_fee_pct=0.0025,
                bank_fee_pct=0.0,
            )
            effective_spread_ves = maker_spread_ves
            effective_spread_pct = maker_spread_pct
            recommended_mode = "MAKER"
        elif best_buy_price > 0 and best_sell_price > 0:
            calc = self.calculate_cycle_net_profit(
                crypto_amount=safe_usdt,
                buy_price=best_buy_price,
                sell_price=best_sell_price,
                binance_maker_fee_pct=0.0,
                bank_fee_pct=0.0,
            )
            effective_spread_ves = taker_spread_ves
            effective_spread_pct = taker_spread_pct
            recommended_mode = "TAKER"
        else:
            effective_spread_ves = 0.0
            effective_spread_pct = 0.0
            recommended_mode = "NONE"
            calc = None

        total_buy_ads = max(raw_buy_total, len(buy_ads))
        total_sell_ads = max(raw_sell_total, len(sell_ads))
        total_book_ads = total_buy_ads + total_sell_ads
        buy_ads_share_pct = round((total_buy_ads / total_book_ads) * 100.0, 1) if total_book_ads > 0 else 50.0
        sell_ads_share_pct = round(100.0 - buy_ads_share_pct, 1) if total_book_ads > 0 else 50.0
        buy_merchants_count = sum(1 for a in buy_ads if a.get("is_merchant"))
        sell_merchants_count = sum(1 for a in sell_ads if a.get("is_merchant"))
        buy_month_orders_sum = sum(int(a.get("month_orders") or 0) for a in buy_ads)
        sell_month_orders_sum = sum(int(a.get("month_orders") or 0) for a in sell_ads)

        if total_book_ads == 0:
            market_pressure_label = "Sin anuncios activos para este banco"
        elif sell_ads_share_pct >= 58.0:
            market_pressure_label = (
                f"Mayor demanda de compra ({sell_ads_share_pct:.0f}% Venta vs {buy_ads_share_pct:.0f}% Compra)"
            )
        elif buy_ads_share_pct >= 58.0:
            market_pressure_label = (
                f"Mayor oferta disponible ({buy_ads_share_pct:.0f}% Compra vs {sell_ads_share_pct:.0f}% Venta)"
            )
        else:
            market_pressure_label = (
                f"Libro equilibrado ({buy_ads_share_pct:.0f}% Compra · {sell_ads_share_pct:.0f}% Venta)"
            )

        result: dict[str, Any] = {
            "amount_usdt": safe_usdt,
            "trans_amount_ves": trans_amount_ves,
            "bank_filter": clean_bank,
            "pay_types": pay_types,
            "merchant_only": bool(merchant_only),
            "best_buy_price": best_buy_price,
            "best_sell_price": best_sell_price,
            "price_spread_ves": effective_spread_ves,
            "price_spread_pct": effective_spread_pct,
            "taker_spread_ves": taker_spread_ves,
            "taker_spread_pct": taker_spread_pct,
            "maker_spread_ves": maker_spread_ves,
            "maker_spread_pct": maker_spread_pct,
            "recommended_mode": recommended_mode,
            "net_profit_ves": calc.net_profit_ves if calc else 0.0,
            "net_profit_usdt": calc.net_profit_usdt if calc else 0.0,
            "total_buy_ads": total_buy_ads,
            "total_sell_ads": total_sell_ads,
            "buy_ads_share_pct": buy_ads_share_pct,
            "sell_ads_share_pct": sell_ads_share_pct,
            "buy_merchants_count": buy_merchants_count,
            "sell_merchants_count": sell_merchants_count,
            "buy_month_orders_sum": buy_month_orders_sum,
            "sell_month_orders_sum": sell_month_orders_sum,
            "market_pressure_label": market_pressure_label,
            "buy_ads": buy_ads,
            "sell_ads": sell_ads,
            "source": source_label,
            "timestamp": datetime.now(UTC),
        }

        if client is None and (buy_ads or sell_ads):
            _ORDERBOOK_CACHE[cache_key] = (now_ts, result)
            _ORDERBOOK_CACHE[fast_cache_key] = (now_ts, result)

        return result

    def _serialize_orderbook_ad(
        self,
        item: Any,
        trade_type: str,
        asset: str = "USDT",
        fiat: str = "VES",
    ) -> dict[str, Any] | None:
        """Convierte un BinanceSearchOrderItem validado a diccionario tipado sin falsos positivos de verificación."""
        price_f = float(item.adv.price or 0.0)
        if price_f <= 0:
            return None
        min_ves = float(item.adv.minSingleTransAmount or 0.0)
        max_ves = resolve_effective_ad_max_fiat(item.adv, price_f)
        surplus = resolve_effective_ad_surplus_usdt(item.adv)
        norm_banks = [self._normalize_bank_name(b) for b in item.bank_names]

        user_type = str(getattr(item.advertiser, "userType", "") or "").strip().lower()
        user_identity = str(getattr(item.advertiser, "userIdentity", "") or "").strip().upper()
        raw_badges = getattr(item.advertiser, "badges", None) or []
        badges_upper = {str(b).strip().upper() for b in raw_badges if b}
        has_pro_meta = bool(getattr(item.advertiser, "proMerchant", None))

        # Nota real Binance BAPI: adv.classify == "profession" aplica a todos los comerciantes ordinarios;
        # Pro/Block reales se identifican por badges ('Pro'/'Block'), proMerchant o userType/userIdentity.
        is_pro_merchant = (
            user_type in ("promerchant", "pro_merchant")
            or user_identity in ("PRO_MERCHANT", "SHIELD_MERCHANT", "BLOCK_MERCHANT")
            or "PRO" in badges_upper
            or "BLOCK" in badges_upper
            or has_pro_meta
        )
        is_verified_merchant = (
            is_pro_merchant
            or user_type == "merchant"
            or "MERCHANT" in user_identity
        )

        priv_desc = getattr(item.adv, "privilegeDesc", None)
        priv_type = getattr(item.adv, "privilegeType", None)
        is_promoted = bool((isinstance(priv_desc, str) and priv_desc.strip()) or priv_type is not None)

        raw_pos = getattr(item.advertiser, "positiveRate", None)
        pos_pct = round(float(raw_pos) * 100.0, 1) if raw_pos is not None else None

        raw_pay_limit = getattr(item.adv, "payTimeLimit", None)
        pay_limit_min = int(raw_pay_limit) if raw_pay_limit is not None else None

        raw_avg_release = getattr(item.advertiser, "avgReleaseTimeOfLatest30day", None)
        avg_release_min = (
            round(float(raw_avg_release) / 60.0, 1)
            if raw_avg_release is not None and float(raw_avg_release) > 0
            else None
        )

        raw_avg_pay = getattr(item.advertiser, "avgPayTimeOfLatest30day", None)
        avg_pay_min = (
            round(float(raw_avg_pay) / 60.0, 1)
            if raw_avg_pay is not None and float(raw_avg_pay) > 0
            else None
        )

        raw_active_sec = getattr(item.advertiser, "activeTimeInSecond", None)
        active_seconds_ago = int(raw_active_sec) if raw_active_sec is not None else None

        side_avg_min = avg_pay_min if trade_type == "SELL" else avg_release_min
        effective_time_min: float | None = (
            side_avg_min
            if side_avg_min is not None
            else (float(pay_limit_min) if pay_limit_min is not None else None)
        )

        raw_tradable = getattr(item.adv, "isTradable", None)
        is_tradable = True if raw_tradable is None else bool(raw_tradable)

        raw_grade = getattr(item.advertiser, "userGrade", None)
        try:
            parsed_grade = int(raw_grade) if raw_grade is not None else None
        except (TypeError, ValueError):
            parsed_grade = None
        user_grade = parsed_grade if parsed_grade is not None and parsed_grade > 0 else None

        # Nivel Bronce(1)/Plata(2)/Oro(3) real de comerciante en Binance proviene de vipLevel (userGrade=3 aplica a todos)
        raw_vip = getattr(item.advertiser, "vipLevel", None)
        try:
            parsed_vip = int(raw_vip) if raw_vip is not None else None
        except (TypeError, ValueError):
            parsed_vip = None
        vip_level = parsed_vip if parsed_vip is not None and parsed_vip > 0 else None

        if not is_verified_merchant:
            merchant_tier = "NONE"
        elif vip_level is not None and vip_level >= 3:
            merchant_tier = "GOLD"
        elif vip_level == 2:
            merchant_tier = "SILVER"
        elif vip_level == 1:
            merchant_tier = "BRONZE"
        else:
            merchant_tier = "NONE"

        return {
            "adv_no": str(item.adv.advNo),
            "trade_type": trade_type,
            "asset": asset,
            "fiat": fiat,
            "price": _round_ad_price_3(item.adv.price or price_f),
            "surplus_usdt": round(surplus, 2),
            "min_ves": round(min_ves, 2),
            "max_ves": round(max_ves, 2),
            "min_usdt": round(min_ves / price_f, 2) if price_f > 0 else 0.0,
            "max_usdt": round(max_ves / price_f, 2) if price_f > 0 else 0.0,
            "nick_name": str(item.advertiser.nickName),
            "month_orders": int(item.advertiser.monthOrderCount or 0),
            "finish_rate_pct": round(float(item.advertiser.monthFinishRate or 0.0) * 100, 1),
            "is_merchant": is_verified_merchant,
            "is_pro_merchant": is_pro_merchant,
            "user_grade": user_grade,
            "merchant_tier": merchant_tier,
            "is_promoted": is_promoted,
            "positive_rate_pct": pos_pct,
            "pay_time_limit_min": pay_limit_min,
            "avg_release_min": avg_release_min,
            "avg_pay_min": avg_pay_min,
            "effective_time_min": effective_time_min,
            "active_seconds_ago": active_seconds_ago,
            "is_tradable": is_tradable,
            "banks": norm_banks,
        }

    def _resolve_panel_pay_types(self, bank: str | None, banks: list[str] | None) -> tuple[str, list[str]]:
        """Resuelve filtro único o múltiple de métodos de pago a códigos oficiales Binance P2P."""
        if banks:
            resolved: list[str] = []
            labels: list[str] = []
            for raw_b in banks:
                clean_b = (raw_b or "").strip()
                if not clean_b or clean_b.lower() == "todos":
                    continue
                labels.append(clean_b)
                for code in self.resolve_binance_pay_types(clean_b):
                    if code not in resolved:
                        resolved.append(code)
            label_str = ", ".join(labels) if labels else "Todos"
            return label_str, resolved

        clean_bank = bank.strip() if bank and bank.strip() else "Todos"
        return clean_bank, self.resolve_binance_pay_types(clean_bank)

    def _fetch_raw_panel_upstream(
        self,
        *,
        asset: str,
        fiat: str,
        trade_type: str,
        pay_types: list[str],
        trans_amount_ves: float,
        merchant_only: bool,
        rows: int,
        client: Any | None = None,
        use_cache: bool = False,
        cache_ttl_seconds: float | None = None,
    ) -> tuple[int, list[dict[str, Any]], str]:
        """Ejecuta (con caché TTL adaptativo, Singleflight y Circuit Breaker aislado por libro) una consulta P2P pública."""
        cache_key = (
            asset,
            fiat,
            trade_type,
            tuple(sorted(pay_types)),
            round(trans_amount_ves, 2),
            bool(merchant_only),
            rows,
        )
        breaker_key = (asset, fiat, trade_type, tuple(sorted(pay_types)))
        eff_ttl = (
            float(cache_ttl_seconds)
            if cache_ttl_seconds is not None and cache_ttl_seconds > 0
            else PANEL_CACHE_TTL_SECONDS
        )
        should_cache = use_cache or client is None
        own_inflight: _InFlightPanelCall | None = None

        if should_cache:
            for _ in range(2):
                wait_call: _InFlightPanelCall | None = None
                with _PANEL_CACHE_LOCK:
                    now_ts = time.monotonic()
                    cached = _PANEL_ADS_CACHE.get(cache_key)
                    if cached and (now_ts - cached[0]) < eff_ttl:
                        return cached[1]
                    book_breaker_until = _BAPI_KEY_BREAKERS.get(breaker_key, 0.0)
                    if now_ts < _BAPI_CIRCUIT_BREAKER_UNTIL or now_ts < book_breaker_until:
                        stale = _read_stale_panel_cache_locked(cache_key, now_ts)
                        return stale if stale is not None else (0, [], "error_fallback")
                    existing_inflight = _PANEL_INFLIGHT.get(cache_key)
                    if existing_inflight is not None:
                        wait_call = existing_inflight
                    else:
                        own_inflight = _InFlightPanelCall()
                        _PANEL_INFLIGHT[cache_key] = own_inflight
                        break
                wait_call.event.wait(timeout=6.5)
                if wait_call.result is not None:
                    return wait_call.result
            if own_inflight is None:
                with _PANEL_CACHE_LOCK:
                    stale = _read_stale_panel_cache_locked(cache_key, time.monotonic())
                return stale if stale is not None else (0, [], "error_fallback")

        active_client: Any = (
            _get_shared_public_binance_client(route_key=cache_key)
            if client is None
            else client
        )
        ads: list[dict[str, Any]] = []
        raw_total = 0
        source_label = "binance_bapi"
        trans_arg: float | None = trans_amount_ves if trans_amount_ves > 0 else None

        norm_route = (getattr(active_client, "proxy_url", None) or "").strip()
        with _SHARED_CLIENT_LOCK:
            ip_sem = _get_proxy_semaphore_locked(norm_route)
            _PROXY_INFLIGHT_COUNTS[norm_route] = _PROXY_INFLIGHT_COUNTS.get(norm_route, 0) + 1
        acquired_ip = False
        try:
            import random
            time.sleep(random.uniform(0.02, 0.11))
            acquired_ip = ip_sem.acquire(timeout=BAPI_QUEUE_WAIT_TIMEOUT_SECONDS)
            if not acquired_ip:
                raise BinanceTransientError(f"Cola llena para {norm_route or 'direct'}")
            with _BAPI_UPSTREAM_SEM:
                resp = _search_ads_fast(
                    active_client,
                    asset=asset,
                    fiat=fiat,
                    trade_type=trade_type,
                    rows=rows,
                    pay_types=pay_types,
                    trans_amount=trans_arg,
                    merchant_check=merchant_only,
                    use_public_bapi=True,
                )
            raw_total = int(getattr(resp, "total", 0) or 0)
            for item in resp.data:
                serialized = self._serialize_orderbook_ad(
                    item=item,
                    trade_type=trade_type,
                    asset=asset,
                    fiat=fiat,
                )
                if serialized is not None:
                    ads.append(serialized)
        except _UPSTREAM_RECOVERABLE_ERRORS as e:
            if should_cache:
                if _is_rate_limit_error(e):
                    _mark_proxy_rate_limited(getattr(active_client, "proxy_url", None))
                    _trip_bapi_breaker(e, breaker_key=breaker_key)
                elif isinstance(e, httpx.RequestError):
                    _mark_proxy_rate_limited(
                        getattr(active_client, "proxy_url", None),
                        cooldown_seconds=max(PROXY_ROUTE_COOLDOWN_SECONDS, 45.0),
                    )
            logger.warning(f"Fallo consultando panel P2P ({asset}/{fiat} {trade_type}): {e}")
            source_label = "error_fallback"
        finally:
            if acquired_ip:
                ip_sem.release()
            with _SHARED_CLIENT_LOCK:
                cur_inf = _PROXY_INFLIGHT_COUNTS.get(norm_route, 0)
                if cur_inf <= 1:
                    _PROXY_INFLIGHT_COUNTS.pop(norm_route, None)
                else:
                    _PROXY_INFLIGHT_COUNTS[norm_route] = cur_inf - 1
            payload = (raw_total, ads, source_label)
            if should_cache:
                with _PANEL_CACHE_LOCK:
                    finish_ts = time.monotonic()
                    if source_label == "binance_bapi":
                        _store_panel_cache_entry_locked(
                            _PANEL_ADS_CACHE,
                            cache_key,
                            finish_ts,
                            payload,
                            eff_ttl,
                        )
                        if ads:
                            _store_panel_cache_entry_locked(
                                _PANEL_STALE_CACHE,
                                cache_key,
                                finish_ts,
                                payload,
                                PANEL_STALE_TTL_SECONDS,
                            )
                    elif source_label == "error_fallback":
                        stale = _read_stale_panel_cache_locked(cache_key, finish_ts)
                        if stale is not None:
                            payload = stale
                    if own_inflight is not None:
                        own_inflight.result = payload
                        _PANEL_INFLIGHT.pop(cache_key, None)
                        own_inflight.event.set()

        return payload

    def _build_panel_response(
        self,
        *,
        panel_id: str,
        asset: str,
        fiat: str,
        trade_type: str,
        bank_filter: str,
        pay_types: list[str],
        trans_amount_ves: float,
        merchant_only: bool,
        hide_promoted: bool,
        max_time_min: int | None,
        sort_by: str,
        target_rows: int,
        raw_total: int,
        raw_ads: list[dict[str, Any]],
        source_label: str,
    ) -> dict[str, Any]:
        """Aplica filtros locales (promocionados, tiempo max_time_min, ordenamiento) y calcula liquidez."""
        working = [dict(ad) for ad in raw_ads]
        if hide_promoted:
            working = [ad for ad in working if not ad.get("is_promoted")]

        time_candidates = [
            float(ad["effective_time_min"])
            for ad in working
            if ad.get("effective_time_min") is not None
        ]
        min_available_time = min(time_candidates) if time_candidates else None

        if max_time_min is not None and max_time_min > 0:
            limit_f = float(max_time_min)
            working = [
                ad
                for ad in working
                if ad.get("effective_time_min") is not None
                and float(ad["effective_time_min"]) <= limit_f
            ]

        norm_sort = (sort_by or "PRICE").strip().upper()
        if norm_sort == "ORDERS":
            working.sort(key=lambda a: (int(a.get("month_orders") or 0), float(a.get("finish_rate_pct") or 0.0)), reverse=True)
        elif norm_sort == "COMPLETION":
            working.sort(key=lambda a: (float(a.get("finish_rate_pct") or 0.0), int(a.get("month_orders") or 0)), reverse=True)
        else:
            norm_sort = "PRICE"
            # Preservar anuncios promocionados arriba si existen (tal cual Binance), ordenando orgánicos por punta
            promo = [a for a in working if a.get("is_promoted")]
            organic = [a for a in working if not a.get("is_promoted")]
            organic.sort(key=lambda a: float(a["price"]), reverse=(trade_type == "SELL"))
            working = [*promo, *organic]

        depth_ranks: list[dict[str, Any]] = []
        organic_seq = 0
        for overall_idx, ad_item in enumerate(working[:20], start=1):
            promoted_flag = bool(ad_item.get("is_promoted"))
            if not promoted_flag:
                organic_seq += 1
            depth_ranks.append({
                "nick_name": str(ad_item.get("nick_name") or ""),
                "price": float(ad_item.get("price") or 0.0),
                "is_promoted": promoted_flag,
                "is_merchant": bool(ad_item.get("is_merchant")),
                "merchant_tier": str(ad_item.get("merchant_tier") or "NONE"),
                "month_orders": int(ad_item.get("month_orders") or 0),
                "finish_rate_pct": float(ad_item.get("finish_rate_pct") or 0.0),
                "rank_overall": overall_idx,
                "rank_organic": None if promoted_flag else organic_seq,
            })

        working = working[:target_rows]

        organic_candidates = [a for a in working if not a.get("is_promoted")]
        if organic_candidates:
            best_price = (
                min(float(a["price"]) for a in organic_candidates)
                if trade_type == "BUY"
                else max(float(a["price"]) for a in organic_candidates)
            )
        elif working:
            best_price = float(working[0]["price"])
        else:
            best_price = 0.0

        total_liq = round(sum(float(a.get("surplus_usdt") or 0.0) for a in working), 2)
        weighted_sum = sum(float(a["price"]) * float(a.get("surplus_usdt") or 0.0) for a in working)
        vwap_price = _round_ad_price_3(weighted_sum / total_liq) if total_liq > 0 else _round_ad_price_3(best_price)
        verified_count = sum(1 for a in working if a.get("is_merchant"))
        unverified_count = len(working) - verified_count

        return {
            "panel_id": panel_id,
            "asset": asset,
            "fiat": fiat,
            "trade_type": trade_type,
            "bank_filter": bank_filter,
            "pay_types": pay_types,
            "trans_amount_ves": round(trans_amount_ves, 2),
            "merchant_only": bool(merchant_only),
            "hide_promoted": bool(hide_promoted),
            "max_time_min": max_time_min,
            "min_available_time_min": min_available_time,
            "sort_by": norm_sort,
            "total_ads": max(raw_total, len(working)),
            "best_price": _round_ad_price_3(best_price),
            "vwap_price": vwap_price,
            "visible_liquidity_crypto": total_liq,
            "verified_count": verified_count,
            "unverified_count": unverified_count,
            "ads": working,
            "depth_ranks": depth_ranks,
            "source": source_label,
            "timestamp": datetime.now(UTC),
        }

    def fetch_single_panel_ads(
        self,
        panel_id: str = "panel-1",
        asset: str = "USDT",
        fiat: str = "VES",
        trade_type: str = "BUY",
        bank: str = "Todos",
        banks: list[str] | None = None,
        amount_ves: float | None = None,
        amount_usdt: float | None = None,
        merchant_only: bool = False,
        hide_promoted: bool = False,
        max_time_min: int | None = None,
        sort_by: str = "PRICE",
        rows: int = 10,
        client: Any | None = None,
    ) -> dict[str, Any]:
        """Consulta un panel individual estilo Binance P2P con filtros independientes y métricas de liquidez."""
        norm_asset = (asset or "USDT").strip().upper()
        if norm_asset not in ALLOWED_P2P_ASSETS:
            norm_asset = "USDT"
        norm_fiat = (fiat or "VES").strip().upper()
        if norm_fiat not in ALLOWED_P2P_FIATS:
            norm_fiat = "VES"
        norm_side = "SELL" if str(trade_type or "").strip().upper() == "SELL" else "BUY"
        safe_rows = max(1, min(int(rows or 10), 20))
        safe_time = (
            max(1, min(int(max_time_min), 180))
            if max_time_min is not None and int(max_time_min) > 0
            else None
        )
        # Unificar consulta base de 20 anuncios para compartir caché entre filtros locales (Sin promo, Tiempo, Orden)
        upstream_rows = max(20, safe_rows)
        bank_label, pay_types = self._resolve_panel_pay_types(bank, banks)

        trans_ves = float(amount_ves) if (amount_ves is not None and float(amount_ves) > 0) else 0.0
        if trans_ves <= 0 and amount_usdt is not None and float(amount_usdt) > 0:
            now_ts = time.monotonic()
            base_quotes = _VOLUME_QUOTES_CACHE.get(("binance", 0.0, False))
            ref_cached = _REF_RATE_CACHE.get(norm_fiat)
            ref_rate = 0.0
            if base_quotes and base_quotes[1]:
                ref_rate = float(base_quotes[1][0].buy_rate or 0.0)
            elif ref_cached and (now_ts - ref_cached[0]) < REF_RATE_TTL_SECONDS:
                ref_rate = float(ref_cached[1] or 0.0)
            if ref_rate > 0:
                trans_ves = round(float(amount_usdt) * ref_rate, 2)

        raw_total, raw_ads, source_label = self._fetch_raw_panel_upstream(
            asset=norm_asset,
            fiat=norm_fiat,
            trade_type=norm_side,
            pay_types=pay_types,
            trans_amount_ves=trans_ves,
            merchant_only=bool(merchant_only),
            rows=upstream_rows,
            client=client,
        )
        return self._build_panel_response(
            panel_id=str(panel_id or "panel-1"),
            asset=norm_asset,
            fiat=norm_fiat,
            trade_type=norm_side,
            bank_filter=bank_label,
            pay_types=pay_types,
            trans_amount_ves=trans_ves,
            merchant_only=bool(merchant_only),
            hide_promoted=bool(hide_promoted),
            max_time_min=safe_time,
            sort_by=sort_by,
            target_rows=safe_rows,
            raw_total=raw_total,
            raw_ads=raw_ads,
            source_label=source_label,
        )

    def fetch_multi_panels(
        self,
        panels: list[dict[str, Any]],
        client: Any | None = None,
        *,
        cache_ttl_seconds: float | None = None,
        max_panels: int = 128,
    ) -> list[dict[str, Any]]:
        """Hidrata múltiples paneles independientes (7 por defecto o más) deduplicando y distribuyendo salidas Round-Robin."""
        if not panels:
            return []

        prepared: list[dict[str, Any]] = []
        unique_keys: dict[tuple[Any, ...], dict[str, Any]] = {}
        panel_cap = max(1, min(int(max_panels), 256))

        for idx, cfg in enumerate(panels[:panel_cap]):
            norm_asset = str(cfg.get("asset") or "USDT").strip().upper()
            if norm_asset not in ALLOWED_P2P_ASSETS:
                norm_asset = "USDT"
            norm_fiat = str(cfg.get("fiat") or "VES").strip().upper()
            if norm_fiat not in ALLOWED_P2P_FIATS:
                norm_fiat = "VES"
            norm_side = "SELL" if str(cfg.get("trade_type") or "BUY").strip().upper() == "SELL" else "BUY"
            safe_rows = max(1, min(int(cfg.get("rows") or 10), 20))
            raw_max_time = cfg.get("max_time_min")
            safe_time = (
                max(1, min(int(raw_max_time), 180))
                if raw_max_time is not None and int(raw_max_time) > 0
                else None
            )
            # Unificar consulta base a 20 filas para que Sin promo/Tiempo/Orden reutilicen la misma caché sin reconsultar Binance
            upstream_rows = max(20, safe_rows)
            bank_label, pay_types = self._resolve_panel_pay_types(
                cfg.get("bank"),
                cfg.get("banks"),
            )
            raw_amt_ves = cfg.get("amount_ves")
            trans_ves = float(raw_amt_ves) if (raw_amt_ves is not None and float(raw_amt_ves) > 0) else 0.0
            merch_only = bool(cfg.get("merchant_only", False))
            hide_promo = bool(cfg.get("hide_promoted", False))
            sort_by = str(cfg.get("sort_by") or "PRICE")
            panel_id = str(cfg.get("panel_id") or f"panel-{idx + 1}")

            upstream_key = (
                norm_asset,
                norm_fiat,
                norm_side,
                tuple(sorted(pay_types)),
                round(trans_ves, 2),
                merch_only,
                upstream_rows,
            )
            unique_keys.setdefault(
                upstream_key,
                {
                    "asset": norm_asset,
                    "fiat": norm_fiat,
                    "trade_type": norm_side,
                    "pay_types": pay_types,
                    "trans_amount_ves": trans_ves,
                    "merchant_only": merch_only,
                    "rows": upstream_rows,
                },
            )
            prepared.append(
                {
                    "panel_id": panel_id,
                    "asset": norm_asset,
                    "fiat": norm_fiat,
                    "trade_type": norm_side,
                    "bank_filter": bank_label,
                    "pay_types": pay_types,
                    "trans_amount_ves": trans_ves,
                    "merchant_only": merch_only,
                    "hide_promoted": hide_promo,
                    "max_time_min": safe_time,
                    "sort_by": sort_by,
                    "target_rows": safe_rows,
                    "upstream_key": upstream_key,
                }
            )

        owns_client = client is None
        upstream_results: dict[tuple[Any, ...], tuple[int, list[dict[str, Any]], str]] = {}
        adaptive_ttl = (
            max(0.25, float(cache_ttl_seconds))
            if cache_ttl_seconds is not None
            else compute_effective_panel_cache_ttl(len(unique_keys))
        )

        if owns_client and len(unique_keys) > 1:
            shared_pool = _get_shared_bapi_executor()
            fut_map = {
                u_key: shared_pool.submit(
                    self._fetch_raw_panel_upstream,
                    asset=u_params["asset"],
                    fiat=u_params["fiat"],
                    trade_type=u_params["trade_type"],
                    pay_types=u_params["pay_types"],
                    trans_amount_ves=u_params["trans_amount_ves"],
                    merchant_only=u_params["merchant_only"],
                    rows=u_params["rows"],
                    client=None,
                    use_cache=True,
                    cache_ttl_seconds=adaptive_ttl,
                )
                for u_key, u_params in unique_keys.items()
            }
            for u_key, fut in fut_map.items():
                upstream_results[u_key] = fut.result()
        else:
            for u_key, u_params in unique_keys.items():
                upstream_results[u_key] = self._fetch_raw_panel_upstream(
                    asset=u_params["asset"],
                    fiat=u_params["fiat"],
                    trade_type=u_params["trade_type"],
                    pay_types=u_params["pay_types"],
                    trans_amount_ves=u_params["trans_amount_ves"],
                    merchant_only=u_params["merchant_only"],
                    rows=u_params["rows"],
                    client=client,
                    use_cache=owns_client,
                    cache_ttl_seconds=adaptive_ttl,
                )

        output: list[dict[str, Any]] = []
        for item in prepared:
            raw_total, raw_ads, source_label = upstream_results[item["upstream_key"]]
            output.append(
                self._build_panel_response(
                    panel_id=item["panel_id"],
                    asset=item["asset"],
                    fiat=item["fiat"],
                    trade_type=item["trade_type"],
                    bank_filter=item["bank_filter"],
                    pay_types=item["pay_types"],
                    trans_amount_ves=item["trans_amount_ves"],
                    merchant_only=item["merchant_only"],
                    hide_promoted=item["hide_promoted"],
                    max_time_min=item["max_time_min"],
                    sort_by=item["sort_by"],
                    target_rows=item["target_rows"],
                    raw_total=raw_total,
                    raw_ads=raw_ads,
                    source_label=source_label,
                )
            )
        return output

    def get_market_quotes(self, client: Any | None = None, use_sandbox: bool = True) -> list[BankRateQuote]:
        """Obtiene cotizaciones de mercado en tiempo real o genera instantáneas calibradas."""
        if not use_sandbox:
            return self.fetch_live_quotes(client=client, use_public_bapi=True)

        now = datetime.now(UTC)
        return [
            BankRateQuote("Banco de Venezuela", buy_rate=1007.50, sell_rate=1012.20, updated_at=now, total_ads=15, score=82.0, liquidity_pct=18.0, binance_code="BancoDeVenezuela", source="calibrated"),
            BankRateQuote("Banesco", buy_rate=1007.20, sell_rate=1012.50, updated_at=now, total_ads=18, score=89.0, liquidity_pct=22.0, binance_code="Banesco", source="calibrated"),
            BankRateQuote("Pago Móvil", buy_rate=1007.80, sell_rate=1012.80, updated_at=now, total_ads=22, score=88.0, liquidity_pct=25.0, binance_code="PagoMovil", source="calibrated"),
            BankRateQuote("Mercantil", buy_rate=1007.60, sell_rate=1013.00, updated_at=now, total_ads=7, score=55.0, liquidity_pct=9.0, binance_code="Mercantil", source="calibrated"),
            BankRateQuote("Bancamiga", buy_rate=1008.00, sell_rate=1013.50, updated_at=now, total_ads=3, score=45.0, liquidity_pct=4.0, binance_code="Bancamiga", source="calibrated"),
            BankRateQuote("BNC Banco Nacional de Crédito", buy_rate=1007.90, sell_rate=1013.20, updated_at=now, total_ads=2, score=43.0, liquidity_pct=3.0, binance_code="BNCBancoNacional", source="calibrated"),
            BankRateQuote("Banco Activo", buy_rate=1006.50, sell_rate=1014.00, updated_at=now, total_ads=1, score=42.0, liquidity_pct=1.0, binance_code="BancoActivo", source="calibrated"),
        ]

