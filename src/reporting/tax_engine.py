"""Motor de cálculo fiscal (ISLR) con métodos FIFO y Costo Promedio Ponderado.
Módulo puro sin dependencias del motor de trading de Binance.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from src.data.models import Order
from src.reporting.islr_calculator import (
    extract_wallet_unit_cost_ves,
    is_non_p2p_convert_deposit,
    is_wallet_movement_pending,
)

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
    raw_af = asset_filter.strip().upper() if asset_filter else ""
    norm_asset = None if raw_af in ("", "ALL", "TODOS", "*") else raw_af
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
        if is_wallet_movement_pending(mov) or is_non_p2p_convert_deposit(mov):
            continue
        m_status = str(getattr(mov, "status", "COMPLETED") or "COMPLETED").upper()
        if m_status not in ("COMPLETED", "SUCCESS"):
            continue
        if norm_asset is not None:
            m_asset = str(getattr(mov, "asset", "USDT") or "USDT").upper()
            if m_asset != norm_asset:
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
    acquired_at: datetime | None = None


@dataclass
class PEPSSummary:
    """Resumen consolidado de utilidad bruta PEPS, deducibles, faltante de costo y poder de reposición en USDT."""

    gross_peps_profit_ves: float = 0.0
    binance_fees_ves: float = 0.0
    binance_fees_usdt: float = 0.0
    bank_fees_ves: float = 0.0
    deductibles_ves: float = 0.0
    net_profit_ves: float = 0.0
    net_profit_usd: float = 0.0
    uncovered_usdt: float = 0.0
    has_missing_cost_basis: bool = False
    buy_volume_crypto: float = 0.0
    sell_volume_crypto: float = 0.0
    gross_operating_profit_usdt: float = 0.0
    net_operating_profit_usdt: float = 0.0
    open_crypto_total: float = 0.0
    open_cost_total_ves: float = 0.0


def _coerce_initial_inventory(initial_inventory: Any) -> list[TaxLot]:
    """Normaliza inventario inicial desde lista de TaxLot, dict {usdt, avg_cost_ves} o tupla (usdt, avg_cost_ves)."""
    if initial_inventory is None:
        return []
    if isinstance(initial_inventory, TaxLot):
        return (
            [
                TaxLot(
                    initial_inventory.crypto_amount,
                    initial_inventory.total_cost_fiat,
                    initial_inventory.unit_cost_fiat,
                    initial_inventory.acquired_at,
                )
            ]
            if float(initial_inventory.crypto_amount or 0.0) > 1e-9
            else []
        )
    if isinstance(initial_inventory, dict):
        usdt = float(
            initial_inventory.get("usdt")
            or initial_inventory.get("crypto_amount")
            or 0.0
        )
        avg_cost = float(
            initial_inventory.get("avg_cost_ves")
            or initial_inventory.get("unit_cost_fiat")
            or 0.0
        )
        total_cost = float(
            initial_inventory.get("total_cost_ves")
            or initial_inventory.get("total_cost_fiat")
            or (usdt * avg_cost)
        )
        if usdt <= 1e-9:
            return []
        unit_cost = (total_cost / usdt) if total_cost > 0.0 else avg_cost
        return [TaxLot(crypto_amount=usdt, total_cost_fiat=usdt * unit_cost, unit_cost_fiat=unit_cost)]
    if isinstance(initial_inventory, tuple) and len(initial_inventory) == 2 and isinstance(initial_inventory[0], (int, float)):
        usdt = float(initial_inventory[0] or 0.0)
        avg_cost = max(0.0, float(initial_inventory[1] or 0.0))
        return [TaxLot(crypto_amount=usdt, total_cost_fiat=usdt * avg_cost, unit_cost_fiat=avg_cost)] if usdt > 1e-9 else []
    if hasattr(initial_inventory, "usdt") and hasattr(initial_inventory, "avg_cost_ves"):
        usdt = float(getattr(initial_inventory, "usdt", 0.0) or 0.0)
        avg_cost = max(0.0, float(getattr(initial_inventory, "avg_cost_ves", 0.0) or 0.0))
        return [TaxLot(crypto_amount=usdt, total_cost_fiat=usdt * avg_cost, unit_cost_fiat=avg_cost)] if usdt > 1e-9 else []

    lots: list[TaxLot] = []
    for item in initial_inventory:
        lots.extend(_coerce_initial_inventory(item))
    return lots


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
    covered_revenue_fiat: float = 0.0
    gross_peps_profit_fiat: float = 0.0
    uncovered_usdt: float = 0.0
    has_missing_cost_basis: bool = False
    gross_operating_profit_usdt: float = 0.0
    sell_binance_fee_usdt: float = 0.0
    max_lot_age_days: float = 0.0
    avg_lot_age_days: float = 0.0
    aged_lots_crypto: float = 0.0


def resolve_order_fiat_ves(order: Order, eff_bcv: float) -> tuple[str, float, float, bool]:
    """Convierte el monto fiat de una orden P2P a Bolívares (VES) sin mezclar divisas extranjeras.

    Devuelve ``(norm_fiat, fiat_ves, fee_fiat_ves, is_ves_reportable)``:
    - ``VES``: usa montos nominales en Bs. (``is_ves_reportable=True``).
    - ``USD``: convierte a Bs. multiplicando por la tasa oficial BCV cuando > 0.
    - Otras divisas (ej. ``COP``, ``ARS``): devuelve ``0.0`` y ``is_ves_reportable=False``
      para descargar inventario PEPS sin inflar ingresos ni costos fiscales en VES.
    """
    norm_fiat = str(getattr(order, "fiat", "VES") or "VES").strip().upper() or "VES"
    raw_fiat = float(getattr(order, "fiat_amount", 0.0) or 0.0)
    raw_fee_fiat = max(0.0, float(getattr(order, "fee_fiat", 0.0) or 0.0))
    if norm_fiat == "VES":
        return "VES", raw_fiat, raw_fee_fiat, True
    if norm_fiat == "USD" and eff_bcv > 0.0:
        return "USD", raw_fiat * eff_bcv, raw_fee_fiat * eff_bcv, True
    return norm_fiat, 0.0, 0.0, False


def _build_sell_trade_result(
    *,
    order: Order,
    sell_amount: float,
    fee_crypto: float,
    raw_fee_fiat: float,
    matched_cost_fiat: float,
    remaining_sell: float,
    fee_matched_cost: float,
    rem_fee: float,
    rate: float,
    consumed_lot_ages: Sequence[tuple[float, float]] | None = None,
) -> TradeResult:
    """Construye un TradeResult unificado aplicando proporción cubierta PEPS y poder de reposición en USDT."""
    revenue = float(order.fiat_amount or 0.0)
    norm_fiat = str(getattr(order, "fiat", "VES") or "VES").strip().upper() or "VES"
    if norm_fiat == "USD" and rate > 0.0:
        revenue = revenue * rate
        raw_fee_fiat = raw_fee_fiat * rate
    if fee_crypto > 0.0:
        uncovered_fee_fiat = raw_fee_fiat * (rem_fee / fee_crypto) if rem_fee > 1e-9 else 0.0
        fee_cost_fiat = fee_matched_cost + uncovered_fee_fiat
    else:
        uncovered_fee_fiat = 0.0
        fee_cost_fiat = raw_fee_fiat

    total_usdt_salida = max(0.0, sell_amount) + max(0.0, fee_crypto)
    por_descontar = max(0.0, remaining_sell) + max(0.0, rem_fee)
    shortfall = round(por_descontar, 6) if por_descontar > 1e-8 else 0.0
    has_missing = por_descontar > 1e-8

    if total_usdt_salida > 1e-12:
        usdt_cubierto = max(0.0, total_usdt_salida - por_descontar)
        proporcion_cubierta = max(0.0, min(1.0, usdt_cubierto / total_usdt_salida))
    else:
        proporcion_cubierta = 0.0

    covered_revenue = revenue * proporcion_cubierta
    gross_peps_profit = covered_revenue - matched_cost_fiat
    net_profit = gross_peps_profit - fee_cost_fiat
    profit_usd = (net_profit / rate) if rate > 0.0 else 0.0

    sell_price = (
        float(order.unit_price)
        if (getattr(order, "unit_price", None) is not None and float(order.unit_price) > 0.0)
        else (revenue / sell_amount if sell_amount > 0.0 else 0.0)
    )
    gross_operating_usdt = (gross_peps_profit / sell_price) if sell_price > 0.0 else 0.0
    sell_fee_usdt = (
        fee_crypto
        if fee_crypto > 0.0
        else (fee_cost_fiat / sell_price if sell_price > 0.0 else 0.0)
    )

    age_entries = list(consumed_lot_ages or [])
    known_qty = sum(q for q, _ in age_entries if q > 0.0)
    max_lot_age = max((age for _, age in age_entries), default=0.0)
    avg_lot_age = (sum(q * age for q, age in age_entries) / known_qty) if known_qty > 1e-12 else 0.0
    aged_lots_crypto = sum(q for q, age in age_entries if age > 30.0)

    return TradeResult(
        order_number=str(order.order_number),
        trade_type="SELL",
        crypto_amount=sell_amount,
        sell_price_fiat=sell_price,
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
        covered_revenue_fiat=covered_revenue,
        gross_peps_profit_fiat=gross_peps_profit,
        uncovered_usdt=shortfall,
        has_missing_cost_basis=has_missing,
        gross_operating_profit_usdt=gross_operating_usdt,
        sell_binance_fee_usdt=sell_fee_usdt,
        max_lot_age_days=round(max_lot_age, 2),
        avg_lot_age_days=round(avg_lot_age, 2),
        aged_lots_crypto=round(aged_lots_crypto, 6),
    )


class CostMethod(ABC):
    open_crypto_total: float = 0.0
    open_cost_total_ves: float = 0.0
    last_results: list[TradeResult]
    _last_valid_bcv_seen: float = 0.0
    _last_reference_usdt_rate: float = 0.0

    @abstractmethod
    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: Any = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        pass

    def build_summary(
        self,
        *,
        bank_fees_ves: float = 0.0,
        trade_results: Sequence[TradeResult] | None = None,
        reference_usdt_rate: float | None = None,
        fallback_bcv_rate: float | None = None,
    ) -> PEPSSummary:
        """Calcula métricas consolidadas de Utilidad Bruta PEPS, Deducibles, Utilidad Neta y Operativa en USDT."""
        rows = list(trade_results) if trade_results is not None else list(getattr(self, "last_results", []))
        gross_peps_profit = sum(r.gross_peps_profit_fiat for r in rows)
        binance_fees_ves = sum(r.fee_fiat for r in rows)
        bank_fees = max(0.0, float(bank_fees_ves or 0.0))
        deductibles_ves = binance_fees_ves + bank_fees
        net_profit_ves = gross_peps_profit - deductibles_ves

        uncovered_usdt = round(sum(r.uncovered_usdt for r in rows), 8)
        has_missing_cost_basis = uncovered_usdt > 1e-8
        gross_operating_usdt = sum(r.gross_operating_profit_usdt for r in rows)
        binance_fees_usdt = sum(r.sell_binance_fee_usdt for r in rows)

        eff_ref_rate = float(reference_usdt_rate or 0.0)
        if eff_ref_rate <= 0.0:
            total_sell_usdt = sum(r.crypto_amount for r in rows if r.crypto_amount > 0.0)
            total_sell_rev = sum(r.total_revenue_fiat for r in rows if r.crypto_amount > 0.0)
            if total_sell_usdt > 0.0 and total_sell_rev > 0.0:
                eff_ref_rate = total_sell_rev / total_sell_usdt
            else:
                eff_ref_rate = float(getattr(self, "_last_reference_usdt_rate", 0.0) or 0.0)

        bank_fees_usdt = (bank_fees / eff_ref_rate) if (bank_fees > 0.0 and eff_ref_rate > 0.0) else 0.0
        net_operating_usdt = gross_operating_usdt - (binance_fees_usdt + bank_fees_usdt)

        valid_bcvs = [float(r.bcv_rate) for r in rows if float(r.bcv_rate or 0.0) > 0.0]
        eff_bcv_bank = (
            float(fallback_bcv_rate)
            if (fallback_bcv_rate is not None and float(fallback_bcv_rate) > 0.0)
            else (valid_bcvs[-1] if valid_bcvs else float(getattr(self, "_last_valid_bcv_seen", 0.0) or 0.0))
        )
        if rows:
            raw_net_usd = sum(r.net_profit_usd for r in rows)
            net_profit_usd = raw_net_usd - (bank_fees / eff_bcv_bank) if (bank_fees > 0.0 and eff_bcv_bank > 0.0) else raw_net_usd
        else:
            net_profit_usd = -(bank_fees / eff_bcv_bank) if (bank_fees > 0.0 and eff_bcv_bank > 0.0) else 0.0

        return PEPSSummary(
            gross_peps_profit_ves=round(gross_peps_profit, 2),
            binance_fees_ves=round(binance_fees_ves, 2),
            binance_fees_usdt=round(binance_fees_usdt, 6),
            bank_fees_ves=round(bank_fees, 2),
            deductibles_ves=round(deductibles_ves, 2),
            net_profit_ves=round(net_profit_ves, 2),
            net_profit_usd=round(net_profit_usd, 2),
            uncovered_usdt=uncovered_usdt,
            has_missing_cost_basis=has_missing_cost_basis,
            gross_operating_profit_usdt=round(gross_operating_usdt, 6),
            net_operating_profit_usdt=round(net_operating_usdt, 6),
            open_crypto_total=round(float(getattr(self, "open_crypto_total", 0.0) or 0.0), 8),
            open_cost_total_ves=round(float(getattr(self, "open_cost_total_ves", 0.0) or 0.0), 2),
        )


class FIFOCostMethod(CostMethod):
    """Método FIFO (First-In, First-Out): Las compras más antiguas se liquidan primero."""

    def __init__(
        self,
        initial_inventory: Any = None,
        fallback_bcv_rate: float | None = None,
    ):
        self.initial_inventory: list[TaxLot] = _coerce_initial_inventory(initial_inventory)
        self.fallback_bcv_rate: float | None = (
            float(fallback_bcv_rate) if fallback_bcv_rate and float(fallback_bcv_rate) > 0 else None
        )
        self.inventory_warnings: list[str] = []
        self.bcv_warnings: list[str] = []
        self.inventory_warning_records: list[tuple[str, str | int, str]] = []
        self.bcv_warning_records: list[tuple[str, str | int, str]] = []
        self.open_lots: list[TaxLot] = []
        self.open_crypto_total: float = 0.0
        self.open_cost_total_ves: float = 0.0
        self.deposit_cost_total_ves: float = 0.0
        self.withdrawal_cost_total_ves: float = 0.0
        self.withdrawal_cost_by_item_id: dict[int, float] = {}
        self.last_results: list[TradeResult] = []
        self._last_valid_bcv_seen: float = self.fallback_bcv_rate or 0.0
        self._last_reference_usdt_rate: float = 0.0
        self.summary: PEPSSummary = PEPSSummary()

    @staticmethod
    def _consume_fifo_lots_with_meta(
        inventory: list[TaxLot],
        amount: float,
        sell_dt: datetime | None = None,
    ) -> tuple[float, float, list[tuple[float, float]]]:
        """Consume `amount` USDT desde lotes FIFO y devuelve (costo_ves, faltante_usdt, [(qty, edad_dias)])."""
        remaining = max(0.0, float(amount or 0.0))
        matched_cost = 0.0
        consumed_ages: list[tuple[float, float]] = []
        norm_sell = _normalize_utc_dt(sell_dt) if sell_dt is not None else None
        while remaining > 1e-9 and inventory:
            lot = inventory[0]
            used = min(lot.crypto_amount, remaining)
            if norm_sell is not None and lot.acquired_at is not None and used > 1e-12:
                age_days = max(0.0, (norm_sell - _normalize_utc_dt(lot.acquired_at)).total_seconds() / 86400.0)
                consumed_ages.append((used, age_days))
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
        return matched_cost, max(0.0, remaining), consumed_ages

    @staticmethod
    def _consume_fifo_lots(inventory: list[TaxLot], amount: float) -> tuple[float, float]:
        """Consume `amount` USDT desde los lotes FIFO más antiguos y devuelve (costo_ves, faltante_usdt)."""
        matched_cost, remaining, _ = FIFOCostMethod._consume_fifo_lots_with_meta(inventory, amount)
        return matched_cost, remaining

    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: Any = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        self.inventory_warnings = []
        self.bcv_warnings = []
        self.inventory_warning_records = []
        self.bcv_warning_records = []
        self.deposit_cost_total_ves = 0.0
        self.withdrawal_cost_total_ves = 0.0
        self.withdrawal_cost_by_item_id = {}
        norm_asset = (asset or "USDT").strip().upper() or "USDT"
        if norm_asset in ("ALL", "TODOS", "*"):
            assets_present: list[str] = []
            for o in orders:
                oa = str(getattr(o, "asset", "USDT") or "USDT").strip().upper()
                if oa and oa not in assets_present:
                    assets_present.append(oa)
            for m in (wallet_movements or []):
                ma = str(getattr(m, "asset", "USDT") or "USDT").strip().upper()
                if ma and ma not in assets_present:
                    assets_present.append(ma)
            if not assets_present:
                assets_present = ["USDT"]
            combined_results: list[TradeResult] = []
            combined_inv_warn: list[str] = []
            combined_bcv_warn: list[str] = []
            combined_inv_rec: list[tuple[str, str | int, str]] = []
            combined_bcv_rec: list[tuple[str, str | int, str]] = []
            tot_dep_cost = 0.0
            tot_wd_cost = 0.0
            combined_wd_map: dict[int, float] = {}
            for single_asset in assets_present:
                sub_init = initial_inventory if single_asset == "USDT" else []
                sub_res = self.process_orders(
                    orders=orders,
                    initial_inventory=sub_init,
                    wallet_movements=wallet_movements,
                    bcv_rate_by_date=bcv_rate_by_date,
                    asset=single_asset,
                )
                combined_results.extend(sub_res)
                combined_inv_warn.extend(self.inventory_warnings)
                combined_bcv_warn.extend(self.bcv_warnings)
                combined_inv_rec.extend(self.inventory_warning_records)
                combined_bcv_rec.extend(self.bcv_warning_records)
                tot_dep_cost += self.deposit_cost_total_ves
                tot_wd_cost += self.withdrawal_cost_total_ves
                combined_wd_map.update(self.withdrawal_cost_by_item_id)
            combined_results.sort(key=lambda r: r.created_at or datetime.min)
            self.inventory_warnings = combined_inv_warn
            self.bcv_warnings = combined_bcv_warn
            self.inventory_warning_records = combined_inv_rec
            self.bcv_warning_records = combined_bcv_rec
            self.deposit_cost_total_ves = tot_dep_cost
            self.withdrawal_cost_total_ves = tot_wd_cost
            self.withdrawal_cost_by_item_id = combined_wd_map
            return combined_results

        starting_lots = (
            _coerce_initial_inventory(initial_inventory)
            if initial_inventory is not None
            else self.initial_inventory
        )
        inventory: list[TaxLot] = [
            TaxLot(
                crypto_amount=lot.crypto_amount,
                total_cost_fiat=lot.total_cost_fiat,
                unit_cost_fiat=lot.unit_cost_fiat,
                acquired_at=lot.acquired_at,
            )
            for lot in starting_lots
        ]
        results: list[TradeResult] = []
        last_valid_bcv = self.fallback_bcv_rate or 0.0
        ref_crypto_sum = 0.0
        ref_fiat_sum = 0.0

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
                        bcv_msg = f"Depósito {getattr(item, 'txid', '') or 'WALLET'}: sin tasa BCV (>0); costo inicial Bs. 0.00."
                        self.bcv_warnings.append(bcv_msg)
                        self.bcv_warning_records.append(("MOV", id(item), bcv_msg))
                    dep_cost = amt * eff_rate
                    self.deposit_cost_total_ves += dep_cost
                    dep_ts = cast(datetime | None, getattr(item, "timestamp", None))
                    inventory.append(
                        TaxLot(
                            crypto_amount=amt,
                            total_cost_fiat=dep_cost,
                            unit_cost_fiat=eff_rate,
                            acquired_at=_normalize_utc_dt(dep_ts) if dep_ts is not None else None,
                        )
                    )
                elif m_type == "WITHDRAWAL":
                    out_qty = max(0.0, amt + fee)
                    if out_qty > 0.0:
                        wdr_cost, missing = self._consume_fifo_lots(inventory, out_qty)
                        self.withdrawal_cost_total_ves += wdr_cost
                        self.withdrawal_cost_by_item_id[id(item)] = wdr_cost
                        if missing > 1e-6:
                            mov_asset = str(getattr(item, "asset", "") or asset or "USDT").upper()
                            wdr_msg = (
                                f"Retiro/Pago {getattr(item, 'txid', '') or 'WALLET'}: excede inventario PEPS "
                                f"(faltante {missing:.4f} {mov_asset})."
                            )
                            self.inventory_warnings.append(wdr_msg)
                            self.inventory_warning_records.append(("MOV", id(item), wdr_msg))
                continue

            order = cast(Order, item)
            status_val = str(getattr(order, "order_status", "COMPLETED") or "COMPLETED").upper()
            if status_val != "COMPLETED":
                continue
            raw_bcv = float(order.bcv_rate) if getattr(order, "bcv_rate", None) else 0.0
            if raw_bcv > 0.0:
                last_valid_bcv = raw_bcv

            crypto_amount = float(order.crypto_amount or 0.0)
            fiat_amount = float(order.fiat_amount or 0.0)
            eff_bcv_order = raw_bcv if raw_bcv > 0.0 else last_valid_bcv
            norm_fiat, fiat_ves, fee_fiat_ves, is_ves_reportable = resolve_order_fiat_ves(
                order, eff_bcv_order
            )
            if is_ves_reportable and crypto_amount > 0.0 and fiat_ves > 0.0:
                ref_crypto_sum += crypto_amount
                ref_fiat_sum += fiat_ves

            fee_crypto = max(0.0, float(getattr(order, "fee_crypto", 0.0) or 0.0))

            if order.trade_type == "BUY":
                if not is_ves_reportable:
                    net_crypto = max(0.0, crypto_amount - fee_crypto)
                    total_cost = (net_crypto * eff_bcv_order) if (net_crypto > 0.0 and eff_bcv_order > 0.0) else 0.0
                    fx_buy_msg = (
                        f"Orden BUY {order.order_number} en divisa extranjera ({norm_fiat} {fiat_amount:,.2f}): "
                        f"lote ingresado al equivalente BCV de referencia (Bs. {total_cost:,.2f})."
                    )
                    self.inventory_warnings.append(fx_buy_msg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), fx_buy_msg))
                elif fee_crypto > 0.0:
                    # Cuando Binance cobra comisión en cripto (fee_crypto > 0), el efectivo real egresado
                    # del banco es fiat_ves y el inventario físico recibido es (crypto_amount - fee_crypto).
                    net_crypto = max(0.0, crypto_amount - fee_crypto)
                    total_cost = fiat_ves
                else:
                    net_crypto = crypto_amount
                    total_cost = fiat_ves + fee_fiat_ves
                unit_cost = total_cost / net_crypto if net_crypto > 0 else 0.0
                if net_crypto > 0:
                    ord_ts = cast(datetime | None, getattr(order, "created_at", None))
                    inventory.append(TaxLot(
                        crypto_amount=net_crypto,
                        total_cost_fiat=total_cost,
                        unit_cost_fiat=unit_cost,
                        acquired_at=_normalize_utc_dt(ord_ts) if ord_ts is not None else None,
                    ))
            elif order.trade_type == "SELL":
                sell_amount = crypto_amount
                sell_ts = cast(datetime | None, getattr(order, "created_at", None))
                matched_cost_fiat, remaining_sell, sell_ages = self._consume_fifo_lots_with_meta(
                    inventory, sell_amount, sell_dt=sell_ts
                )
                rem_fee = 0.0
                fee_matched_cost = 0.0
                fee_ages: list[tuple[float, float]] = []
                if fee_crypto > 0.0:
                    fee_matched_cost, rem_fee, fee_ages = self._consume_fifo_lots_with_meta(
                        inventory, fee_crypto, sell_dt=sell_ts
                    )

                if not is_ves_reportable:
                    self.withdrawal_cost_total_ves += matched_cost_fiat + fee_matched_cost
                    fx_sell_msg = (
                        f"Orden SELL {order.order_number} en divisa extranjera ({norm_fiat} {fiat_amount:,.2f}): "
                        f"descargada del inventario PEPS ({sell_amount + fee_crypto:.4f} {norm_asset}) sin mezclarse en ingresos VES."
                    )
                    self.inventory_warnings.append(fx_sell_msg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), fx_sell_msg))
                    continue

                rate = eff_bcv_order
                if rate <= 0.0:
                    rate = 0.0
                    bcv_ord_msg = f"Orden {order.order_number}: sin tasa oficial BCV (>0); contravalor USD omitido."
                    self.bcv_warnings.append(bcv_ord_msg)
                    self.bcv_warning_records.append(("ORDER", str(order.order_number), bcv_ord_msg))

                trade_res = _build_sell_trade_result(
                    order=order,
                    sell_amount=sell_amount,
                    fee_crypto=fee_crypto,
                    raw_fee_fiat=fee_fiat_ves,
                    matched_cost_fiat=matched_cost_fiat,
                    remaining_sell=remaining_sell,
                    fee_matched_cost=fee_matched_cost,
                    rem_fee=rem_fee,
                    rate=rate,
                    consumed_lot_ages=[*sell_ages, *fee_ages],
                )
                if trade_res.inventory_shortfall_crypto > 0.0:
                    inv_ord_msg = (
                        f"Orden {order.order_number}: inventario insuficiente en PEPS "
                        f"(faltante de {trade_res.inventory_shortfall_crypto:.4f} {norm_asset} sin lote previo). Registra el saldo inicial."
                    )
                    self.inventory_warnings.append(inv_ord_msg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), inv_ord_msg))
                results.append(trade_res)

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
        self.last_results = results
        self._last_valid_bcv_seen = last_valid_bcv
        self._last_reference_usdt_rate = (ref_fiat_sum / ref_crypto_sum) if ref_crypto_sum > 0.0 else 0.0
        self.summary = self.build_summary()
        return results


class WeightedAverageCostMethod(CostMethod):
    """Método de Costo Promedio Ponderado."""

    def __init__(
        self,
        initial_inventory: Any = None,
        fallback_bcv_rate: float | None = None,
    ):
        self._initial_lots = _coerce_initial_inventory(initial_inventory)
        self.fallback_bcv_rate: float | None = (
            float(fallback_bcv_rate) if fallback_bcv_rate and float(fallback_bcv_rate) > 0 else None
        )
        self.inventory_warnings: list[str] = []
        self.bcv_warnings: list[str] = []
        self.inventory_warning_records: list[tuple[str, str | int, str]] = []
        self.bcv_warning_records: list[tuple[str, str | int, str]] = []
        self.open_lots: list[TaxLot] = []
        self.open_crypto_total: float = 0.0
        self.open_cost_total_ves: float = 0.0
        self.deposit_cost_total_ves: float = 0.0
        self.withdrawal_cost_total_ves: float = 0.0
        self.withdrawal_cost_by_item_id: dict[int, float] = {}
        self.last_results: list[TradeResult] = []
        self._last_valid_bcv_seen: float = self.fallback_bcv_rate or 0.0
        self._last_reference_usdt_rate: float = 0.0
        self.summary: PEPSSummary = PEPSSummary()

    def process_orders(
        self,
        orders: list[Order],
        initial_inventory: Any = None,
        wallet_movements: Sequence[Any] | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        asset: str = "USDT",
    ) -> list[TradeResult]:
        self.inventory_warnings = []
        self.bcv_warnings = []
        self.inventory_warning_records = []
        self.bcv_warning_records = []
        self.deposit_cost_total_ves = 0.0
        self.withdrawal_cost_total_ves = 0.0
        norm_asset = (asset or "USDT").strip().upper() or "USDT"
        starting_lots = (
            _coerce_initial_inventory(initial_inventory)
            if initial_inventory is not None
            else self._initial_lots
        )
        total_crypto = sum(float(lot.crypto_amount) for lot in starting_lots)
        total_cost_fiat = sum(float(lot.total_cost_fiat) for lot in starting_lots)
        results: list[TradeResult] = []
        last_valid_bcv = self.fallback_bcv_rate or 0.0
        ref_crypto_sum = 0.0
        ref_fiat_sum = 0.0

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
                        bcv_dep_avg = f"Depósito {getattr(item, 'txid', '') or 'WALLET'}: sin tasa BCV (>0); costo inicial Bs. 0.00."
                        self.bcv_warnings.append(bcv_dep_avg)
                        self.bcv_warning_records.append(("MOV", id(item), bcv_dep_avg))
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
                            wdr_avg_msg = (
                                f"Retiro/Pago {getattr(item, 'txid', '') or 'WALLET'}: excede inventario Promedio "
                                f"(faltante {out_qty - covered:.4f} USDT)."
                            )
                            self.inventory_warnings.append(wdr_avg_msg)
                            self.inventory_warning_records.append(("MOV", id(item), wdr_avg_msg))
                continue

            order = cast(Order, item)
            status_val = str(getattr(order, "order_status", "COMPLETED") or "COMPLETED").upper()
            if status_val != "COMPLETED":
                continue
            crypto_amount = float(order.crypto_amount or 0.0)
            fiat_amount = float(order.fiat_amount or 0.0)
            fee_crypto = max(0.0, float(getattr(order, "fee_crypto", 0.0) or 0.0))
            raw_bcv = float(order.bcv_rate) if getattr(order, "bcv_rate", None) else 0.0
            if raw_bcv > 0.0:
                last_valid_bcv = raw_bcv
            eff_bcv_order = raw_bcv if raw_bcv > 0.0 else last_valid_bcv
            norm_fiat, fiat_ves, fee_fiat_ves, is_ves_reportable = resolve_order_fiat_ves(
                order, eff_bcv_order
            )
            if is_ves_reportable and crypto_amount > 0.0 and fiat_ves > 0.0:
                ref_crypto_sum += crypto_amount
                ref_fiat_sum += fiat_ves

            if order.trade_type == "BUY":
                if not is_ves_reportable:
                    net_crypto = max(0.0, crypto_amount - fee_crypto)
                    total_cost_fx = (net_crypto * eff_bcv_order) if (net_crypto > 0.0 and eff_bcv_order > 0.0) else 0.0
                    total_crypto += net_crypto
                    total_cost_fiat += total_cost_fx
                    fx_buy_avg = (
                        f"Orden BUY {order.order_number} en divisa extranjera ({norm_fiat} {fiat_amount:,.2f}): "
                        f"lote ingresado al equivalente BCV de referencia (Bs. {total_cost_fx:,.2f})."
                    )
                    self.inventory_warnings.append(fx_buy_avg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), fx_buy_avg))
                elif fee_crypto > 0.0:
                    total_crypto += max(0.0, crypto_amount - fee_crypto)
                    total_cost_fiat += fiat_ves
                else:
                    total_crypto += crypto_amount
                    total_cost_fiat += (fiat_ves + fee_fiat_ves)
            elif order.trade_type == "SELL":
                avg_unit_cost = (total_cost_fiat / total_crypto) if total_crypto > 0 else 0.0
                covered_qty = min(crypto_amount, total_crypto) if total_crypto > 0 else 0.0
                matched_cost_fiat = avg_unit_cost * covered_qty
                remaining_sell = max(0.0, crypto_amount - covered_qty)

                total_crypto = max(0.0, total_crypto - covered_qty)
                total_cost_fiat = max(0.0, total_cost_fiat - matched_cost_fiat)

                rem_fee = 0.0
                fee_matched_cost = 0.0
                if fee_crypto > 0.0:
                    covered_fee = min(fee_crypto, total_crypto) if total_crypto > 0 else 0.0
                    fee_matched_cost = avg_unit_cost * covered_fee
                    rem_fee = max(0.0, fee_crypto - covered_fee)
                    total_crypto = max(0.0, total_crypto - covered_fee)
                    total_cost_fiat = max(0.0, total_cost_fiat - fee_matched_cost)

                if not is_ves_reportable:
                    self.withdrawal_cost_total_ves += matched_cost_fiat + fee_matched_cost
                    fx_sell_avg = (
                        f"Orden SELL {order.order_number} en divisa extranjera ({norm_fiat} {fiat_amount:,.2f}): "
                        f"descargada del inventario Promedio ({crypto_amount + fee_crypto:.4f} {norm_asset}) sin mezclarse en ingresos VES."
                    )
                    self.inventory_warnings.append(fx_sell_avg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), fx_sell_avg))
                    continue

                rate = eff_bcv_order
                if rate <= 0.0:
                    rate = 0.0
                    bcv_ord_avg = f"Orden {order.order_number}: sin tasa oficial BCV (>0); contravalor USD omitido."
                    self.bcv_warnings.append(bcv_ord_avg)
                    self.bcv_warning_records.append(("ORDER", str(order.order_number), bcv_ord_avg))

                trade_res = _build_sell_trade_result(
                    order=order,
                    sell_amount=crypto_amount,
                    fee_crypto=fee_crypto,
                    raw_fee_fiat=fee_fiat_ves,
                    matched_cost_fiat=matched_cost_fiat,
                    remaining_sell=remaining_sell,
                    fee_matched_cost=fee_matched_cost,
                    rem_fee=rem_fee,
                    rate=rate,
                )
                if trade_res.inventory_shortfall_crypto > 0.0:
                    inv_ord_avg = (
                        f"Orden {order.order_number}: inventario insuficiente en Costo Promedio "
                        f"(faltante de {trade_res.inventory_shortfall_crypto:.4f} {norm_asset} sin lote previo)."
                    )
                    self.inventory_warnings.append(inv_ord_avg)
                    self.inventory_warning_records.append(("ORDER", str(order.order_number), inv_ord_avg))
                results.append(trade_res)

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
        self.last_results = results
        self._last_valid_bcv_seen = last_valid_bcv
        self._last_reference_usdt_rate = (ref_fiat_sum / ref_crypto_sum) if ref_crypto_sum > 0.0 else 0.0
        self.summary = self.build_summary()
        return results


def calculate_peps_summary(
    orders: list[Order],
    *,
    initial_inventory: Any = None,
    wallet_movements: Sequence[Any] | None = None,
    bcv_rate_by_date: dict[date, float] | None = None,
    asset: str = "USDT",
    cost_method: str = "FIFO",
    bank_fees_ves: float = 0.0,
    fallback_bcv_rate: float | None = None,
    reference_usdt_rate: float | None = None,
) -> PEPSSummary:
    """Ejecuta el motor PEPS/Promedio y devuelve el resumen completo sin doble deducción."""
    norm_m = str(cost_method or "FIFO").strip().upper()
    engine: CostMethod = (
        WeightedAverageCostMethod(initial_inventory=initial_inventory, fallback_bcv_rate=fallback_bcv_rate)
        if norm_m in ("AVG", "AVERAGE", "PROMEDIO", "WEIGHTED_AVG")
        else FIFOCostMethod(initial_inventory=initial_inventory, fallback_bcv_rate=fallback_bcv_rate)
    )
    engine.process_orders(
        orders,
        wallet_movements=wallet_movements,
        bcv_rate_by_date=bcv_rate_by_date,
        asset=asset,
    )
    return engine.build_summary(
        bank_fees_ves=bank_fees_ves,
        reference_usdt_rate=reference_usdt_rate,
        fallback_bcv_rate=fallback_bcv_rate,
    )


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
