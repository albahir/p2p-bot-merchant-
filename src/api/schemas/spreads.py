"""Modelos de datos Pydantic para spreads, arbitraje y tasas BCV."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RateQuoteItem(BaseModel):
    """Cotización de un banco o método de pago P2P."""
    model_config = ConfigDict(from_attributes=True)

    bank_name: str
    buy_rate: float
    sell_rate: float
    spread_ves: float
    spread_pct: float
    total_ads: int = 0
    liquidity_pct: float = 0.0
    updated_at: datetime


class BestArbitrageItem(BaseModel):
    """Mejor oportunidad de arbitraje interbancario cruzado."""
    model_config = ConfigDict(from_attributes=True)

    buy_bank: str
    buy_rate: float
    sell_bank: str
    sell_rate: float
    spread_ves: float
    spread_pct: float
    net_profit_ves: float
    is_viable: bool
    warning_message: str = ""


class ArbitrageMatrixResponse(BaseModel):
    """Matriz completa de arbitraje P2P interbancario."""
    quotes: list[RateQuoteItem]
    best_arbitrage: BestArbitrageItem | None = None
    bcv_official_usd: float
    bcv_brecha_pct: float
    timestamp: datetime


class BCVRateResponse(BaseModel):
    """Respuesta con las tasas oficiales publicadas por el BCV."""
    usd: float
    eur: float | None = None
    cny: float | None = None
    fecha_valor: str | None = None
    p2p_usdt_ref: float = 0.0
    brecha_pct: float = 0.0
    source: str = "bcv_db_history"
    timestamp: datetime


class BCVHistoryItemResponse(BaseModel):
    """Registro diario de tasa oficial del BCV almacenado en base de datos."""
    fecha_valor: str
    usd_rate: float
    eur_rate: float | None = None
    source: str = "bcv_official"



ALLOWED_PANEL_ASSETS: frozenset[str] = frozenset({"USDT", "USDC", "BTC", "FDUSD", "BNB", "ETH"})
ALLOWED_PANEL_FIATS: frozenset[str] = frozenset({"VES", "USD", "COP", "ARS", "PEN", "BRL"})


class OrderbookAdItem(BaseModel):
    """Anuncio individual del libro de órdenes en vivo de Binance P2P."""
    adv_no: str
    trade_type: str
    asset: str = "USDT"
    fiat: str = "VES"
    price: float
    surplus_usdt: float
    min_ves: float
    max_ves: float
    min_usdt: float
    max_usdt: float
    nick_name: str
    month_orders: int
    finish_rate_pct: float
    is_merchant: bool
    is_pro_merchant: bool = False
    user_grade: int | None = None
    merchant_tier: str = "NONE"
    is_promoted: bool = False
    positive_rate_pct: float | None = None
    pay_time_limit_min: int | None = None
    avg_release_min: float | None = None
    avg_pay_min: float | None = None
    effective_time_min: float | None = None
    active_seconds_ago: int | None = None
    is_tradable: bool = True
    banks: list[str]


class PanelDepthRankItem(BaseModel):
    """Entrada ligera Top 20 del libro para detectar posicionamiento propio sin elevar carga."""
    nick_name: str
    price: float
    is_promoted: bool = False
    is_merchant: bool = False
    merchant_tier: str = "NONE"
    month_orders: int = 0
    finish_rate_pct: float = 0.0
    rank_overall: int
    rank_organic: int | None = None


class PanelQueryItem(BaseModel):
    """Configuración independiente de un panel individual estilo pestaña Binance P2P."""
    panel_id: str = Field(..., min_length=1, max_length=64)
    asset: str = Field(default="USDT", min_length=2, max_length=10)
    fiat: str = Field(default="VES", min_length=3, max_length=5)
    trade_type: Literal["BUY", "SELL"] = "BUY"
    bank: str = Field(default="Todos", max_length=64)
    banks: list[str] | None = Field(default=None, max_length=10)
    amount_ves: float | None = Field(default=None, ge=0.0, le=500_000_000.0)
    amount_usdt: float | None = Field(default=None, ge=0.0, le=100_000.0)
    merchant_only: bool = False
    hide_promoted: bool = False
    max_time_min: int | None = Field(default=None, ge=1, le=180)
    sort_by: Literal["PRICE", "ORDERS", "COMPLETION"] = "PRICE"
    rows: int = Field(default=10, ge=1, le=20)

    @field_validator("asset")
    @classmethod
    def _validate_asset(cls, value: str) -> str:
        norm = (value or "").strip().upper()
        if norm not in ALLOWED_PANEL_ASSETS:
            raise ValueError(f"Activo P2P no permitido: {value}")
        return norm

    @field_validator("fiat")
    @classmethod
    def _validate_fiat(cls, value: str) -> str:
        norm = (value or "").strip().upper()
        if norm not in ALLOWED_PANEL_FIATS:
            raise ValueError(f"Moneda fíat P2P no permitida: {value}")
        return norm


class PanelOrderbookResponse(BaseModel):
    """Respuesta enriquecida de un panel individual del libro de anuncios P2P."""
    panel_id: str
    asset: str
    fiat: str
    trade_type: str
    bank_filter: str
    pay_types: list[str]
    trans_amount_ves: float
    merchant_only: bool
    hide_promoted: bool
    max_time_min: int | None = None
    min_available_time_min: float | None = None
    sort_by: str
    total_ads: int = 0
    best_price: float = 0.0
    vwap_price: float = 0.0
    visible_liquidity_crypto: float = 0.0
    verified_count: int = 0
    unverified_count: int = 0
    ads: list[OrderbookAdItem]
    depth_ranks: list[PanelDepthRankItem] = Field(default_factory=list)
    source: str
    timestamp: datetime


class BatchPanelsRequest(BaseModel):
    """Solicitud por lote para hidratar los 7+ paneles independientes en una sola petición."""
    panels: list[PanelQueryItem] = Field(..., min_length=1, max_length=16)


class BatchPanelsResponse(BaseModel):
    """Respuesta por lote para todos los paneles P2P activos del comerciante."""
    panels: list[PanelOrderbookResponse]
    timestamp: datetime


class FilteredOrderbookResponse(BaseModel):
    """Respuesta del libro de órdenes filtrado por precio, monto, banco y comerciantes (estilo Binance P2P)."""
    amount_usdt: float
    trans_amount_ves: float
    bank_filter: str
    pay_types: list[str]
    merchant_only: bool
    best_buy_price: float
    best_sell_price: float
    price_spread_ves: float
    price_spread_pct: float
    taker_spread_ves: float
    taker_spread_pct: float
    maker_spread_ves: float
    maker_spread_pct: float
    recommended_mode: str
    net_profit_ves: float
    net_profit_usdt: float
    total_buy_ads: int = 0
    total_sell_ads: int = 0
    buy_ads_share_pct: float = 50.0
    sell_ads_share_pct: float = 50.0
    buy_merchants_count: int = 0
    sell_merchants_count: int = 0
    buy_month_orders_sum: int = 0
    sell_month_orders_sum: int = 0
    market_pressure_label: str = ""
    buy_ads: list[OrderbookAdItem]
    sell_ads: list[OrderbookAdItem]
    source: str
    timestamp: datetime

