"""Modelos de datos Pydantic para órdenes, sincronización y exportación."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class OrderItemResponse(BaseModel):
    """Representación de una orden individual de Binance P2P."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    order_number: str
    trade_type: str
    asset: str
    fiat: str
    fiat_amount: float
    crypto_amount: float
    unit_price: float
    fee_fiat: float
    fee_crypto: float
    bcv_rate: float
    order_status: str
    counterparty_name: str | None = None
    payment_method: str | None = None
    created_at: datetime
    effective_unit_price: float = 0.0
    bank_reconciled: bool = False
    bank_fee_ves: float = 0.0


class OrderListResponse(BaseModel):
    """Listado paginado de órdenes."""
    total: int
    page: int
    page_size: int
    filtered_completed_count: int = 0
    filtered_volume_usdt: float = 0.0
    filtered_volume_ves: float = 0.0
    filtered_avg_unit_price: float = 0.0
    items: list[OrderItemResponse]


class SyncOrdersRequest(BaseModel):
    """Parámetros para solicitar extracción directa de Binance P2P (por últimos N días o mes calendario VET)."""
    days: int = Field(default=30, ge=1, le=365)
    trade_type: str | None = Field(default=None, pattern="^(BUY|SELL)$")
    year: int | None = Field(default=None, ge=2020, le=2100)
    month: int | None = Field(default=None, ge=1, le=12)
    start_date: str | None = Field(default=None, description="Fecha opcional de corte YYYY-MM-DD dentro del mes")
    only_completed: bool = Field(
        default=True,
        description="Si es True (recomendado), omite órdenes canceladas/expiradas para mantener limpia la conciliación",
    )


class SyncOrdersResponse(BaseModel):
    """Resultado de la sincronización de órdenes."""
    success: bool
    total_fetched: int
    orders_inserted: int
    orders_existing: int
    orders_updated: int = 0
    cancelled_skipped: int = 0
    reconciled_vouchers: int = 0
    buy_orders: int
    sell_orders: int
    total_volume_usdt: float
    total_volume_fiat: float
    effective_days: int = 0
    days_clamped: bool = False
    convert_pairs_synced: int = 0
    convert_oldest_at: str | None = None
    needs_csv_over_180d: bool = False
    warnings: list[str] = Field(default_factory=list)
    message: str
