"""Esquemas de datos fuertemente tipados con Pydantic para la API oficial C2C/P2P de Binance.
Garantiza validación estricta en tiempo de ejecución de todas las respuestas de la red.
"""

import math
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class OrderStatusEnum(str, Enum):
    """Estados del ciclo de vida de una orden P2P en Binance."""
    PENDING = "PENDING"
    TRADING = "TRADING"
    BUYER_PAYED = "BUYER_PAYED"
    DISTRIBUTING = "DISTRIBUTING"
    COMPLETED = "COMPLETED"
    IN_APPEAL = "IN_APPEAL"
    CANCELLED = "CANCELLED"
    CANCELLED_BY_SYSTEM = "CANCELLED_BY_SYSTEM"
    UNPAID = "UNPAID"


class TradeTypeEnum(str, Enum):
    """Sentido de la operación en el libro P2P."""
    BUY = "BUY"
    SELL = "SELL"


class AdvertisementRoleEnum(str, Enum):
    """Rol de ejecución respecto al anuncio."""
    MAKER = "MAKER"
    TAKER = "TAKER"


class BinanceOrderMatchItem(BaseModel):
    """Representación de una orden individual devuelta por GET /sapi/v1/c2c/orderMatch/listUserOrderHistory."""
    orderNumber: str = Field(..., description="Identificador único de la orden en Binance")
    advNo: str = Field(default="", description="Número del anuncio de origen")
    tradeType: TradeTypeEnum = Field(..., description="Sentido de la orden (BUY/SELL)")
    asset: str = Field(..., description="Criptoactivo (USDT, BTC, etc.)")
    fiat: str = Field(..., description="Divisa fíat (VES, USD, etc.)")
    fiatSymbol: str | None = Field(default="", description="Símbolo de la divisa fíat (Bs, $, etc.)")
    amount: str = Field(..., description="Cantidad de cripto negociada")
    totalPrice: str = Field(..., description="Monto total en moneda fíat")
    unitPrice: str = Field(..., description="Precio unitario de ejecución")
    orderStatus: OrderStatusEnum = Field(..., description="Estado de la orden")
    createTime: int = Field(..., description="Timestamp de creación en milisegundos UTC")
    advertisementRole: AdvertisementRoleEnum | None = Field(default=None, description="Rol del comerciante (MAKER/TAKER)")
    takerCommission: str | None = Field(default="0", description="Comisión cobrada al taker")
    takerAmount: str | None = Field(default=None, description="Cantidad ejecutada del taker")
    commission: str | None = Field(default="0", description="Comisión cobrada al maker")
    counterPartNickName: str | None = Field(default="", description="Apodo de la contraparte")
    payMethodName: str | None = Field(default=None, description="Método de pago o banco reportado por Binance")

    @field_validator("advNo", mode="before")
    @classmethod
    def _coerce_adv_no(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value)

    @field_validator("orderStatus", mode="before")
    @classmethod
    def _normalize_order_status(cls, value: Any) -> str:
        if isinstance(value, OrderStatusEnum):
            return value.value
        raw = str(value or "PENDING").strip().upper()
        valid = {member.value for member in OrderStatusEnum}
        if raw in valid:
            return raw
        if "COMPLET" in raw or "SUCCESS" in raw or "FINISH" in raw:
            return OrderStatusEnum.COMPLETED.value
        if "CANCELLED_BY_SYSTEM" in raw or ("CANCEL" in raw and ("SYSTEM" in raw or "SISTEM" in raw)):
            return OrderStatusEnum.CANCELLED_BY_SYSTEM.value
        if "CANCEL" in raw or "EXPIR" in raw or "FAIL" in raw or "CLOSED" in raw:
            return OrderStatusEnum.CANCELLED.value
        if "UNPAID" in raw or "SIN PAGAR" in raw or "NO PAGAD" in raw or "IMPAG" in raw:
            return OrderStatusEnum.UNPAID.value
        return OrderStatusEnum.PENDING.value

    @field_validator("advertisementRole", mode="before")
    @classmethod
    def _coerce_ad_role(cls, value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, AdvertisementRoleEnum):
            return value.value
        raw = str(value).strip().upper()
        if raw in ("MAKER", "TAKER"):
            return raw
        return None

    @property
    def amount_decimal(self) -> Decimal:
        return Decimal(self.amount)

    @property
    def total_price_decimal(self) -> Decimal:
        return Decimal(self.totalPrice)

    @property
    def unit_price_decimal(self) -> Decimal:
        return Decimal(self.unitPrice)

    @property
    def fee_decimal(self) -> Decimal:
        # Comisión propia según tu rol en la orden (evita sumar la comisión de la contraparte)
        raw_role = getattr(self.advertisementRole, "value", self.advertisementRole)
        role = str(raw_role or "").strip().upper()
        taker_fee = Decimal(self.takerCommission or "0")
        maker_fee = Decimal(self.commission or "0")
        if role == "MAKER":
            return maker_fee
        if role == "TAKER":
            return taker_fee
        return taker_fee + maker_fee


class BinanceOrderHistoryResponse(BaseModel):
    """Respuesta completa del endpoint de historial de órdenes."""
    code: str = Field(..., description="Código de respuesta ('000000' indica éxito)")
    message: str | None = Field(default="success")
    success: bool = Field(default=True)
    total: int | None = Field(default=0)
    data: list[BinanceOrderMatchItem] = Field(default_factory=list)


class BinanceAdvertiserInfo(BaseModel):
    """Métricas públicas de un comerciante en el order book."""
    nickName: str = ""
    monthOrderCount: int = 0
    monthFinishRate: float = 0.0
    userType: str | None = None
    userIdentity: str | None = None
    positiveRate: float | None = None
    userGrade: int | None = None
    vipLevel: int | None = None
    badges: list[str] | None = None
    proMerchant: dict[str, Any] | None = None
    avgReleaseTimeOfLatest30day: float | None = None
    avgPayTimeOfLatest30day: float | None = None
    activeTimeInSecond: int | None = None

    @field_validator("badges", mode="before")
    @classmethod
    def _coerce_badges(cls, value: Any) -> list[str] | None:
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            return [str(v) for v in value if v is not None]
        return None

    @field_validator("nickName", mode="before")
    @classmethod
    def _coerce_nick(cls, value: Any) -> str:
        return "" if value is None else str(value)

    @field_validator("monthOrderCount", mode="before")
    @classmethod
    def _coerce_orders(cls, value: Any) -> int:
        return 0 if value is None else int(value)

    @field_validator("monthFinishRate", mode="before")
    @classmethod
    def _coerce_finish_rate(cls, value: Any) -> float:
        return 0.0 if value is None else float(value)


class BinanceTradeMethod(BaseModel):
    """Método de pago o banco asociado a un anuncio P2P."""
    payId: str | None = None
    payMethodId: str | None = None
    payType: str | None = None
    tradeMethodName: str | None = None
    tradeMethodShortName: str | None = None
    tradeMethodBgColor: str | None = None


class BinanceAdDetail(BaseModel):
    """Detalle de un anuncio en el order book."""
    advNo: str
    tradeType: TradeTypeEnum
    asset: str
    fiatUnit: str
    price: str
    surplusAmount: str
    tradableQuantity: str | None = None
    minSingleTransAmount: str | None = "0"
    maxSingleTransAmount: str | None = "0"
    dynamicMaxSingleTransAmount: str | None = None
    payTimeLimit: int | None = None
    classify: str | None = None
    privilegeDesc: str | None = None
    privilegeType: int | str | None = None
    isTradable: bool | None = None
    tradeMethods: list[BinanceTradeMethod] = Field(default_factory=list)


def resolve_effective_ad_surplus_usdt(adv: Any) -> float:
    """Retorna la liquidez cripto realmente operable del anuncio (tradableQuantity o surplusAmount)."""
    raw_tradable = getattr(adv, "tradableQuantity", None)
    if raw_tradable not in (None, ""):
        try:
            tradable_val = float(str(raw_tradable))
            if tradable_val >= 0:
                return tradable_val
        except (TypeError, ValueError):
            pass
    try:
        return max(0.0, float(getattr(adv, "surplusAmount", 0.0) or 0.0))
    except (TypeError, ValueError):
        return 0.0


def resolve_effective_ad_max_fiat(adv: Any, price: float | None = None) -> float:
    """Retorna el límite máximo dinámico actual en fiat (dynamicMaxSingleTransAmount o tope por liquidez disponible)."""
    try:
        static_max = max(0.0, float(getattr(adv, "maxSingleTransAmount", 0.0) or 0.0))
    except (TypeError, ValueError):
        static_max = 0.0

    raw_dyn_max = getattr(adv, "dynamicMaxSingleTransAmount", None)
    if raw_dyn_max not in (None, ""):
        try:
            dyn_max = float(str(raw_dyn_max))
            if dyn_max > 0:
                return min(static_max, dyn_max) if static_max > 0 else dyn_max
        except (TypeError, ValueError):
            pass

    if price is None:
        try:
            price = float(getattr(adv, "price", 0.0) or 0.0)
        except (TypeError, ValueError):
            price = 0.0

    surplus = resolve_effective_ad_surplus_usdt(adv)
    if price > 0 and surplus > 0 and static_max > 0:
        cap_fiat = surplus * price
        bounded_cap = float(math.floor(cap_fiat)) if cap_fiat >= 10.0 else round(cap_fiat, 2)
        return min(static_max, bounded_cap)
    return static_max


class BinanceSearchOrderItem(BaseModel):
    """Elemento individual de búsqueda en POST /sapi/v1/c2c/orderMatch/search."""
    adv: BinanceAdDetail
    advertiser: BinanceAdvertiserInfo

    @property
    def bank_names(self) -> list[str]:
        """Extrae la lista de nombres legibles de bancos o métodos de pago."""
        names: list[str] = []
        for m in self.adv.tradeMethods:
            name = m.tradeMethodName or m.tradeMethodShortName or m.payType or ""
            if name and name not in names:
                names.append(name)
        return names


class BinanceSearchResponse(BaseModel):
    """Respuesta de búsqueda de anuncios en el order book."""
    code: str
    message: str | None = None
    success: bool = True
    total: int = 0
    data: list[BinanceSearchOrderItem] = Field(default_factory=list)

    @field_validator("total", mode="before")
    @classmethod
    def _coerce_total(cls, value: Any) -> int:
        return 0 if value is None else int(value)


class BinanceServerTime(BaseModel):
    """Respuesta de sincronización horaria GET /api/v3/time."""
    serverTime: int
