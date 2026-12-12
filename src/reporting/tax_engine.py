"""Motor de cálculo fiscal (ISLR) con métodos FIFO y Costo Promedio Ponderado.
Módulo puro sin dependencias del motor de trading de Binance.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from src.data.models import Order
from src.reporting.islr_calculator import extract_wallet_unit_cost_ves

_VET_TZ = timezone(timedelta(hours=-4))


def _normalize_utc_dt(raw_dt: Any) -> datetime:
    if raw_dt is None:
        return datetime.min.replace(tzinfo=UTC)
    if getattr(raw_dt, "tzinfo", None) is None:
        return cast(datetime, raw_dt).replace(tzinfo=UTC)
    return cast(datetime, raw_dt).astimezone(UTC)


def _lookup_movement_official_bcv_rate(
    movement: Any,
    bcv_rate_by_date: dict[date, float] | None,
    fallback_rate: float,
) -> float:
    """Devuelve únicamente tasa oficial BCV de un movimiento (nunca costo propio arrastrado)."""
    direct = float(getattr(movement, "bcv_rate", 0.0) or 0.0)
    if direct > 0.0:
        return direct
    ts = getattr(movement, "timestamp", None)
    if ts is not None and bcv_rate_by_date:
        vet_day = _normalize_utc_dt(ts).astimezone(_VET_TZ).date()
        day_rate = float(bcv_rate_by_date.get(vet_day, 0.0) or 0.0)
        if day_rate > 0.0:
            return day_rate
    return float(fallback_rate or 0.0)


def _lookup_movement_bcv_rate(
    movement: Any,
    bcv_rate_by_date: dict[date, float] | None,
    fallback_rate: float,
) -> tuple[float, bool]:
    """Devuelve (costo_unitario_ves, es_costo_propio_documentado) para depósitos en inventario."""
    explicit_cost = float(getattr(movement, "unit_cost_ves", 0.0) or 0.0)
    if explicit_cost > 0.0:
        return explicit_cost, True
    note_cost = extract_wallet_unit_cost_ves(getattr(movement, "note", None))
    if note_cost is not None and note_cost > 0.0:
        return note_cost, True
    return _lookup_movement_official_bcv_rate(movement, bcv_rate_by_date, fallback_rate), False


def _build_unified_timeline(
    orders: list[Order],
    wallet_movements: Sequence[Any] | None = None,
    *,
    asset_filter: str | None = None,
) -> list[tuple[datetime, int, int, str, Any]]:
    """Ordena cronológicamente órdenes P2P y movimientos de billetera no-P2P (depósitos/retiros)."""
    events: list[tuple[datetime, int, int, str, Any]] = []
    norm_asset = asset_filter.strip().upper() if asset_filter else None
    for idx, order in enumerate(orders):
        status_val = str(getattr(order, "order_status", "COMPLETED") or "COMPLETED").upper()
        if status_val != "COMPLETED":
            continue
        if norm_asset is not None:
            o_asset = str(getattr(order, "asset", "USDT") or "USDT").upper()
            if o_asset != norm_asset:
                continue
        t_type = str(getattr(order, "trade_type", "") or "").upper()
        prio = 0 if t_type == "BUY" else 1
        events.append((_normalize_utc_dt(getattr(order, "created_at", None)), prio, idx, "ORDER", order))

    for idx, mov in enumerate(wallet_movements or []):
        m_status = str(getattr(mov, "status", "COMPLETED") or "COMPLETED").upper()
        if m_status not in ("COMPLETED", "SUCCESS"):
            continue
        m_asset = str(getattr(mov, "asset", "USDT") or "USDT").upper()
        if m_asset != (norm_asset or "USDT"):
            continue
        m_type = str(getattr(mov, "movement_type", "") or "").upper()
        if m_type not in ("DEPOSIT", "WITHDRAWAL"):
            continue
        prio = 0 if m_type == "DEPOSIT" else 2
        events.append(
            (_normalize_utc_dt(getattr(mov, "timestamp", None)), prio, 1_000_000 + idx, "MOVEMENT", mov)
        )

    events.sort(key=lambda item: (item[0], item[1], item[2]))
    return events


@dataclass
class TaxLot:
    crypto_amount: float
    total_cost_fiat: float
    unit_cost_fiat: float


@dataclass
class TradeResult:
    order_number: str
    trade_type: str
    crypto_amount: float
    sell_price_fiat: float
    total_revenue_fiat: float
    acquisition_cost_fiat: float
    fee_fiat: float
    net_profit_fiat: float
    bcv_rate: float
    net_profit_usd: float
    created_at: datetime | None = None
    inventory_shortfall_crypto: float = 0.0
    sell_fee_from_crypto: bool = False
    fee_matched_cost_fiat: float = 0.0
    fee_uncovered_fiat: float = 0.0


class CostMethod(ABC):
    @abstractmethod
    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: list[TaxLot] | None = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        pass


class FIFOCostMethod(CostMethod):
    """Método FIFO (First-In, First-Out): Las compras más antiguas se liquidan primero."""

    def __init__(
        self,
        initial_inventory: list[TaxLot] | None = None,
        fallback_bcv_rate: float | None = None,
    ):
        self.initial_inventory: list[TaxLot] = [
            TaxLot(
                crypto_amount=lot.crypto_amount,
                total_cost_fiat=lot.total_cost_fiat,
                unit_cost_fiat=lot.unit_cost_fiat,
            )
            for lot in (initial_inventory or [])
        ]
        self.fallback_bcv_rate: float | None = (
            float(fallback_bcv_rate) if fallback_bcv_rate and float(fallback_bcv_rate) > 0 else None
        )
        self.inventory_warnings: list[str] = []
        self.bcv_warnings: list[str] = []
        self.open_lots: list[TaxLot] = []
        self.open_crypto_total: float = 0.0
        self.open_cost_total_ves: float = 0.0
        self.deposit_cost_total_ves: float = 0.0
        self.withdrawal_cost_total_ves: float = 0.0
        self.withdrawal_cost_by_item_id: dict[int, float] = {}

    @staticmethod
    def _consume_fifo_lots(inventory: list[TaxLot], amount: float) -> tuple[float, float]:
        """Consume `amount` USDT desde los lotes FIFO más antiguos y devuelve (costo_ves, faltante_usdt)."""
        remaining = max(0.0, float(amount or 0.0))
        matched_cost = 0.0
        while remaining > 1e-9 and inventory:
            lot = inventory[0]
            if lot.crypto_amount <= remaining:
                matched_cost += lot.total_cost_fiat
                remaining -= lot.crypto_amount
                inventory.pop(0)
            else:
                proportion = remaining / lot.crypto_amount
                cost_used = lot.total_cost_fiat * proportion
                matched_cost += cost_used
                lot.crypto_amount -= remaining
                lot.total_cost_fiat -= cost_used
                remaining = 0.0
        return matched_cost, max(0.0, remaining)

    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: list[TaxLot] | None = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        self.inventory_warnings = []
        self.bcv_warnings = []
        self.deposit_cost_total_ves = 0.0
        self.withdrawal_cost_total_ves = 0.0
        self.withdrawal_cost_by_item_id = {}
        norm_asset = (asset or "USDT").strip().upper() or "USDT"
        starting_lots = initial_inventory if initial_inventory is not None else self.initial_inventory
        inventory: list[TaxLot] = [
            TaxLot(
                crypto_amount=lot.crypto_amount,
                total_cost_fiat=lot.total_cost_fiat,
                unit_cost_fiat=lot.unit_cost_fiat,
            )
            for lot in starting_lots
        ]
        results: list[TradeResult] = []
        last_valid_bcv = self.fallback_bcv_rate or 0.0

        timeline = _build_unified_timeline(orders, wallet_movements, asset_filter=norm_asset)

        for _, _, _, kind, item in timeline:
            if kind == "MOVEMENT":
                m_type = str(getattr(item, "movement_type", "") or "").upper()
                amt = float(getattr(item, "amount", 0.0) or 0.0)
                fee = max(0.0, float(getattr(item, "fee", 0.0) or 0.0))
                if m_type == "DEPOSIT" and amt > 0.0:
                    eff_rate, _ = _lookup_movement_bcv_rate(item, bcv_rate_by_date, last_valid_bcv)
                    official_r = _lookup_movement_official_bcv_rate(item, bcv_rate_by_date, last_valid_bcv)
                    if official_r > 0.0:
                        last_valid_bcv = official_r
                    if eff_rate <= 0.0:
                        self.bcv_warnings.append(
                            f"Depósito {getattr(item, 'txid', '') or 'WALLET'}: sin tasa BCV (>0); costo inicial Bs. 0.00."
                        )
                    dep_cost = amt * eff_rate
                    self.deposit_cost_total_ves += dep_cost
                    inventory.append(
                        TaxLot(
                            crypto_amount=amt,
                            total_cost_fiat=dep_cost,
                            unit_cost_fiat=eff_rate,
                        )
                    )
                elif m_type == "WITHDRAWAL":
                    out_qty = max(0.0, amt + fee)
                    if out_qty > 0.0:
                        wdr_cost, missing = self._consume_fifo_lots(inventory, out_qty)
                        self.withdrawal_cost_total_ves += wdr_cost
                        self.withdrawal_cost_by_item_id[id(item)] = wdr_cost
                        if missing > 1e-6:
                            self.inventory_warnings.append(
                                f"Retiro/Pago {getattr(item, 'txid', '') or 'WALLET'}: excede inventario PEPS "
                                f"(faltante {missing:.4f} USDT)."
                            )
                continue

            order = cast(Order, item)
            status_val = str(getattr(order, "order_status", "COMPLETED") or "COMPLETED").upper()
            if status_val != "COMPLETED":
                continue
            raw_bcv = float(order.bcv_rate) if getattr(order, "bcv_rate", None) else 0.0
            if raw_bcv > 0.0:
                last_valid_bcv = raw_bcv

            fee_crypto = max(0.0, float(getattr(order, "fee_crypto", 0.0) or 0.0))
            raw_fee_fiat = max(0.0, float(getattr(order, "fee_fiat", 0.0) or 0.0))

            if order.trade_type == "BUY":
                # Cuando Binance cobra comisión en cripto (fee_crypto > 0), el efectivo real egresado
                # del banco es fiat_amount y el inventario físico recibido es (crypto_amount - fee_crypto).
                crypto_amount = float(order.crypto_amount or 0.0)
                fiat_amount = float(order.fiat_amount or 0.0)
                if fee_crypto > 0.0:
                    net_crypto = max(0.0, crypto_amount - fee_crypto)
                    total_cost = fiat_amount
                else:
                    net_crypto = crypto_amount
                    total_cost = fiat_amount + raw_fee_fiat
                unit_cost = total_cost / net_crypto if net_crypto > 0 else 0.0
                if net_crypto > 0:
                    inventory.append(TaxLot(
                        crypto_amount=net_crypto,
                        total_cost_fiat=total_cost,
                        unit_cost_fiat=unit_cost,
                    ))
            elif order.trade_type == "SELL":
                sell_amount = float(order.crypto_amount or 0.0)
                matched_cost_fiat, remaining_sell = self._consume_fifo_lots(inventory, sell_amount)
                rem_fee = 0.0
                fee_matched_cost = 0.0
                uncovered_fee_fiat = 0.0
                if fee_crypto > 0.0:
                    fee_matched_cost, rem_fee = self._consume_fifo_lots(inventory, fee_crypto)
                    uncovered_fee_fiat = raw_fee_fiat * (rem_fee / fee_crypto) if rem_fee > 1e-9 else 0.0
                    fee_cost_fiat = fee_matched_cost + uncovered_fee_fiat
                else:
                    fee_cost_fiat = raw_fee_fiat

                total_shortfall = max(0.0, remaining_sell) + max(0.0, rem_fee)
                shortfall = round(total_shortfall, 6) if total_shortfall > 1e-6 else 0.0
                if shortfall > 0.0:
                    self.inventory_warnings.append(
                        f"Orden {order.order_number}: inventario insuficiente en PEPS "
                        f"(faltante de {shortfall:.4f} {norm_asset} sin lote previo). Registra el saldo inicial."
                    )

                revenue = float(order.fiat_amount)
                net_profit = revenue - matched_cost_fiat - fee_cost_fiat
                rate = raw_bcv if raw_bcv > 0.0 else last_valid_bcv
                if rate <= 0.0:
                    rate = 0.0
                    profit_usd = 0.0
                    self.bcv_warnings.append(
                        f"Orden {order.order_number}: sin tasa oficial BCV (>0); contravalor USD omitido."
                    )
                else:
                    profit_usd = net_profit / rate

                results.append(TradeResult(
                    order_number=str(order.order_number),
                    trade_type="SELL",
                    crypto_amount=sell_amount,
                    sell_price_fiat=(
                        float(order.unit_price)
                        if order.unit_price is not None
                        else (revenue / sell_amount if sell_amount > 0 else 0.0)
                    ),
                    total_revenue_fiat=revenue,
                    acquisition_cost_fiat=matched_cost_fiat,
                    fee_fiat=fee_cost_fiat,
                    net_profit_fiat=net_profit,
                    bcv_rate=rate,
                    net_profit_usd=profit_usd,
                    created_at=cast(datetime | None, order.created_at),
                    inventory_shortfall_crypto=shortfall,
                    sell_fee_from_crypto=fee_crypto > 0.0,
                    fee_matched_cost_fiat=fee_matched_cost,
                    fee_uncovered_fiat=uncovered_fee_fiat,
                ))

        self.open_lots = [
            TaxLot(
                crypto_amount=lot.crypto_amount,
                total_cost_fiat=lot.total_cost_fiat,
                unit_cost_fiat=lot.unit_cost_fiat,
            )
            for lot in inventory
            if lot.crypto_amount > 1e-9
        ]
        self.open_crypto_total = round(sum(lot.crypto_amount for lot in self.open_lots), 8)
        self.open_cost_total_ves = round(sum(lot.total_cost_fiat for lot in self.open_lots), 2)
        self.deposit_cost_total_ves = round(self.deposit_cost_total_ves, 2)
        self.withdrawal_cost_total_ves = round(self.withdrawal_cost_total_ves, 2)
        return results


class WeightedAverageCostMethod(CostMethod):
    """Método de Costo Promedio Ponderado."""

    def __init__(
        self,
        initial_inventory: list[TaxLot] | None = None,
        fallback_bcv_rate: float | None = None,
    ):
        self._initial_lots = list(initial_inventory) if initial_inventory else []
        self.fallback_bcv_rate: float | None = (
            float(fallback_bcv_rate) if fallback_bcv_rate and float(fallback_bcv_rate) > 0 else None
        )
        self.inventory_warnings: list[str] = []
        self.bcv_warnings: list[str] = []
        self.open_lots: list[TaxLot] = []
        self.open_crypto_total: float = 0.0
        self.open_cost_total_ves: float = 0.0
        self.deposit_cost_total_ves: float = 0.0
        self.withdrawal_cost_total_ves: float = 0.0
        self.withdrawal_cost_by_item_id: dict[int, float] = {}

    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: list[TaxLot] | None = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        self.inventory_warnings = []
        self.bcv_warnings = []
        self.deposit_cost_total_ves = 0.0
        self.withdrawal_cost_total_ves = 0.0
        norm_asset = (asset or "USDT").strip().upper() or "USDT"
        starting_lots = initial_inventory if initial_inventory is not None else self._initial_lots
        total_crypto = sum(float(lot.crypto_amount) for lot in starting_lots)
        total_cost_fiat = sum(float(lot.total_cost_fiat) for lot in starting_lots)
        results: list[TradeResult] = []
        last_valid_bcv = self.fallback_bcv_rate or 0.0

        timeline = _build_unified_timeline(orders, wallet_movements, asset_filter=norm_asset)

        for _, _, _, kind, item in timeline:
            if kind == "MOVEMENT":
                m_type = str(getattr(item, "movement_type", "") or "").upper()
                amt = float(getattr(item, "amount", 0.0) or 0.0)
                fee = max(0.0, float(getattr(item, "fee", 0.0) or 0.0))
                if m_type == "DEPOSIT" and amt > 0.0:
                    eff_rate, _ = _lookup_movement_bcv_rate(item, bcv_rate_by_date, last_valid_bcv)
                    official_r = _lookup_movement_official_bcv_rate(item, bcv_rate_by_date, last_valid_bcv)
                    if official_r > 0.0:
                        last_valid_bcv = official_r
                    if eff_rate <= 0.0:
                        self.bcv_warnings.append(
                            f"Depósito {getattr(item, 'txid', '') or 'WALLET'}: sin tasa BCV (>0); costo inicial Bs. 0.00."
                        )
                    dep_cost = amt * eff_rate
                    self.deposit_cost_total_ves += dep_cost
                    total_crypto += amt
                    total_cost_fiat += dep_cost
                elif m_type == "WITHDRAWAL":
                    out_qty = max(0.0, amt + fee)
                    if out_qty > 0.0:
                        avg_unit = (total_cost_fiat / total_crypto) if total_crypto > 0.0 else 0.0
                        covered = min(out_qty, total_crypto) if total_crypto > 0.0 else 0.0
                        wdr_cost = avg_unit * covered
                        self.withdrawal_cost_total_ves += wdr_cost
                        total_crypto = max(0.0, total_crypto - covered)
                        total_cost_fiat = max(0.0, total_cost_fiat - wdr_cost)
                        if out_qty > covered + 1e-6:
                            self.inventory_warnings.append(
                                f"Retiro/Pago {getattr(item, 'txid', '') or 'WALLET'}: excede inventario Promedio "
                                f"(faltante {out_qty - covered:.4f} USDT)."
                            )
                continue

            order = cast(Order, item)
            status_val = str(getattr(order, "order_status", "COMPLETED") or "COMPLETED").upper()
            if status_val != "COMPLETED":
                continue
            crypto_amount = float(order.crypto_amount or 0.0)
            fiat_amount = float(order.fiat_amount or 0.0)
            fee_crypto = max(0.0, float(getattr(order, "fee_crypto", 0.0) or 0.0))
            raw_fee_fiat = max(0.0, float(getattr(order, "fee_fiat", 0.0) or 0.0))
            raw_bcv = float(order.bcv_rate) if getattr(order, "bcv_rate", None) else 0.0
            if raw_bcv > 0.0:
                last_valid_bcv = raw_bcv

            if order.trade_type == "BUY":
                if fee_crypto > 0.0:
                    total_crypto += max(0.0, crypto_amount - fee_crypto)
                    total_cost_fiat += fiat_amount
                else:
                    total_crypto += crypto_amount
                    total_cost_fiat += (fiat_amount + raw_fee_fiat)
            elif order.trade_type == "SELL":
                avg_unit_cost = (total_cost_fiat / total_crypto) if total_crypto > 0 else 0.0
                covered_qty = min(crypto_amount, total_crypto) if total_crypto > 0 else 0.0
                matched_cost_fiat = avg_unit_cost * covered_qty
                remaining_sell = max(0.0, crypto_amount - covered_qty)

                total_crypto = max(0.0, total_crypto - covered_qty)
                total_cost_fiat = max(0.0, total_cost_fiat - matched_cost_fiat)

                rem_fee = 0.0
                fee_matched_cost = 0.0
                uncovered_fee = 0.0
                if fee_crypto > 0.0:
                    covered_fee = min(fee_crypto, total_crypto) if total_crypto > 0 else 0.0
                    fee_matched_cost = avg_unit_cost * covered_fee
                    rem_fee = max(0.0, fee_crypto - covered_fee)
                    uncovered_fee = raw_fee_fiat * (rem_fee / fee_crypto) if rem_fee > 1e-9 else 0.0
                    fee_cost_fiat = fee_matched_cost + uncovered_fee
                    total_crypto = max(0.0, total_crypto - covered_fee)
                    total_cost_fiat = max(0.0, total_cost_fiat - fee_matched_cost)
                else:
                    fee_cost_fiat = raw_fee_fiat

                total_shortfall = max(0.0, remaining_sell) + max(0.0, rem_fee)
                shortfall = round(total_shortfall, 6) if total_shortfall > 1e-6 else 0.0
                if shortfall > 0.0:
                    self.inventory_warnings.append(
                        f"Orden {order.order_number}: inventario insuficiente en Costo Promedio "
                        f"(faltante de {shortfall:.4f} {norm_asset} sin lote previo)."
                    )

                revenue = fiat_amount
                net_profit = revenue - matched_cost_fiat - fee_cost_fiat
                rate = raw_bcv if raw_bcv > 0.0 else last_valid_bcv
                if rate <= 0.0:
                    rate = 0.0
                    profit_usd = 0.0
                    self.bcv_warnings.append(
                        f"Orden {order.order_number}: sin tasa oficial BCV (>0); contravalor USD omitido."
                    )
                else:
                    profit_usd = net_profit / rate

                results.append(TradeResult(
                    order_number=str(order.order_number),
                    trade_type="SELL",
                    crypto_amount=crypto_amount,
                    sell_price_fiat=(
                        float(order.unit_price)
                        if order.unit_price is not None
                        else (revenue / crypto_amount if crypto_amount > 0 else 0.0)
                    ),
                    total_revenue_fiat=revenue,
                    acquisition_cost_fiat=matched_cost_fiat,
                    fee_fiat=fee_cost_fiat,
                    net_profit_fiat=net_profit,
                    bcv_rate=rate,
                    net_profit_usd=profit_usd,
                    created_at=cast(datetime | None, order.created_at),
                    inventory_shortfall_crypto=shortfall,
                    sell_fee_from_crypto=fee_crypto > 0.0,
                    fee_matched_cost_fiat=fee_matched_cost,
                    fee_uncovered_fiat=uncovered_fee,
                ))

        self.open_crypto_total = round(max(0.0, total_crypto), 8)
        self.open_cost_total_ves = round(max(0.0, total_cost_fiat), 2)
        self.deposit_cost_total_ves = round(self.deposit_cost_total_ves, 2)
        self.withdrawal_cost_total_ves = round(self.withdrawal_cost_total_ves, 2)
        self.open_lots = (
            [
                TaxLot(
                    crypto_amount=self.open_crypto_total,
                    total_cost_fiat=self.open_cost_total_ves,
                    unit_cost_fiat=(total_cost_fiat / total_crypto) if total_crypto > 0 else 0.0,
                )
            ]
            if self.open_crypto_total > 1e-9
            else []
        )
        return results


def compute_kardex_wallet_and_inventory_costs(
    *,
    orders: Sequence[Order],
    wallet_movements: Sequence[Any] | None = None,
    initial_usdt: float = 0.0,
    initial_usdt_cost_ves: float = 0.0,
    bcv_rate: float = 0.0,
    cost_method: str = "FIFO",
    bcv_rate_by_date: dict[date, float] | None = None,
    prior_lots: Sequence[TaxLot] | None = None,
) -> tuple[float, float, float]:
    """Calcula (depósitos_ves, retiros_fifo_avg_ves, inventario_final_ves) para paridad 716-717=718."""
    init_u = round(float(initial_usdt or 0.0), 4)
    init_cost = round(float(initial_usdt_cost_ves or 0.0), 2)
    ref_bcv = float(bcv_rate or 0.0)
    if init_cost <= 0.0 and init_u > 0.0 and ref_bcv > 0.0:
        init_cost = round(init_u * ref_bcv, 2)
    if prior_lots:
        init_lots = [
            TaxLot(
                crypto_amount=float(lot.crypto_amount),
                total_cost_fiat=float(lot.total_cost_fiat),
                unit_cost_fiat=float(lot.unit_cost_fiat),
            )
            for lot in prior_lots
            if float(lot.crypto_amount or 0.0) > 1e-9
        ]
    else:
        init_lots = (
            [TaxLot(crypto_amount=init_u, total_cost_fiat=init_cost, unit_cost_fiat=(init_cost / init_u) if init_u > 0 else 0.0)]
            if init_u > 0.0
            else []
        )
    norm_m = str(cost_method or "FIFO").strip().upper()
    calc: FIFOCostMethod | WeightedAverageCostMethod = (
        WeightedAverageCostMethod(initial_inventory=init_lots, fallback_bcv_rate=ref_bcv or None)
        if norm_m in ("AVG", "AVERAGE", "PROMEDIO", "WEIGHTED_AVG")
        else FIFOCostMethod(initial_inventory=init_lots, fallback_bcv_rate=ref_bcv or None)
    )
    calc.process_orders(
        list(orders),
        wallet_movements=wallet_movements or None,
        bcv_rate_by_date=bcv_rate_by_date,
    )
    return (
        round(calc.deposit_cost_total_ves, 2),
        round(calc.withdrawal_cost_total_ves, 2),
        round(calc.open_cost_total_ves, 2),
    )
