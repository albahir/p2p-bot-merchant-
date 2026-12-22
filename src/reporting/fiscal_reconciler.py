"""Motor de Reconstrucción Fiscal P2P de 6 Piezas y Snapshots Mensuales.
Aplica la ecuación contable de consistencia patrimonial:
Saldo Inicial + Entradas (Depósitos + Compras) - Salidas (Retiros + Ventas) - Comisiones = Saldo Final Teórico.
Calcula ISLR mediante FIFOCostMethod con inventario inicial valorado a tasa BCV.
"""

import calendar
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from src.data.models import BankVoucher, FiscalPeriodSnapshot, JournalEntry, Order, User
from src.data.repositories import (
    BankVoucherRepository,
    FiscalSnapshotRepository,
    OrderRepository,
    WalletMovementRepository,
    _apply_user_scope,
)
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.bcv_service import BCVService
from src.reporting.islr_calculator import (
    compute_islr_estimation,
    compute_spe_biweekly_metrics,
    extract_wallet_transfer_scope,
    extract_wallet_unit_cost_ves,
    is_wallet_movement_pending,
    resolve_wallet_igtf_taxable,
)
from src.reporting.tax_engine import (
    FIFOCostMethod,
    TaxLot,
    WeightedAverageCostMethod,
    resolve_order_fiat_ves,
)

logger = logging.getLogger("fiscal_reconciler")


@dataclass
class FiscalReconciliationResult:
    period: str
    initial_balance: float
    inflows_deposits: float
    inflows_p2p_buys: float
    total_inflows: float
    outflows_withdrawals: float
    outflows_p2p_sells: float
    total_outflows: float
    volume_operated: float
    total_fees: float
    calculated_final_balance: float
    actual_final_balance: float
    discrepancy: float
    gross_revenue_ves: float
    acquisition_cost_ves: float
    net_profit_ves: float
    net_profit_usd: float
    status: str
    orders_count: int = 0
    movements_count: int = 0
    vouchers_count: int = 0
    matched_vouchers_count: int = 0
    message: str = ""
    volume_operated_ves: float = 0.0
    total_fees_ves: float = 0.0
    cost_method: str = "FIFO"
    bank_fees_ves: float = 0.0
    exchange_fees_ves: float = 0.0
    unique_counterparties: int = 0
    inventory_warnings: list[str] = field(default_factory=list)
    taxpayer_type: str = "NATURAL"
    form_code: str = "DPN-99025"
    estimated_islr_ves: float = 0.0
    tcmv_rate_ves: float = 0.0
    avg_unit_price: float = 0.0
    q1_gross_revenue_ves: float = 0.0
    q1_advance_1pct_ves: float = 0.0
    q2_gross_revenue_ves: float = 0.0
    q2_advance_1pct_ves: float = 0.0
    igtf_taxable_usdt: float = 0.0
    igtf_3pct_estimated_ves: float = 0.0
    fee_valuation_policy: str = "P2P Venta: costo histórico FIFO/Prom. | Retiros y P2P Compra: tasa BCV oficial"
    ledger_cost_drift_ves: float = 0.0
    ledger_drift_warning: str | None = None
    spe_advance_applicable: bool = False
    effective_q1_advance_1pct_ves: float = 0.0
    effective_q2_advance_1pct_ves: float = 0.0
    net_margin_pct: float = 0.0
    spe_advance_exceeds_margin: bool = False
    spe_regime_warning: str = ""
    deductible_fees_ves: float = 0.0
    informative_cost_fees_ves: float = 0.0
    deposit_cost_ves: float = 0.0
    withdrawal_cost_ves: float = 0.0
    igtf_unvalued_count: int = 0
    buy_exchange_fees_ves: float = 0.0
    sell_exchange_fees_ves: float = 0.0
    reconciled_orders_count: int = 0
    unreconciled_orders_count: int = 0
    reconciled_buy_orders_count: int = 0
    unreconciled_buy_orders_count: int = 0
    gross_peps_profit_ves: float = 0.0
    deductibles_ves: float = 0.0
    uncovered_usdt: float = 0.0
    has_missing_cost_basis: bool = False
    gross_operating_profit_usdt: float = 0.0
    net_operating_profit_usdt: float = 0.0
    binance_fees_usdt: float = 0.0
    pending_classification_count: int = 0
    direct_income_ves: float = 0.0
    operating_expenses_ves: float = 0.0
    non_deductible_penalties_ves: float = 0.0
    uncovered_date_from: str | None = None
    uncovered_date_to: str | None = None
    uncovered_orders_count: int = 0
    pending_deposits_count: int = 0
    pending_deposits_crypto: float = 0.0
    pending_withdrawals_count: int = 0
    pending_withdrawals_crypto: float = 0.0
    convert_shortfall_count: int = 0
    convert_shortfall_crypto: float = 0.0
    needs_csv_over_180d: bool = False
    aged_peps_lots_warning: bool = False
    max_consumed_lot_age_days: float = 0.0
    avg_consumed_lot_age_days: float = 0.0
    aged_lots_pct: float = 0.0
    has_period_operating_ref: bool = False
    period_operating_margin_ves: float = 0.0
    period_operating_margin_pct: float = 0.0
    period_buy_avg_price: float = 0.0
    period_sell_avg_price: float = 0.0


class FiscalReconciler:
    """Motor de cálculo y auditoría de consistencia de 6 piezas para comerciantes P2P."""

    def __init__(
        self,
        db_session: Session,
        bcv_service: BCVService | None = None,
        user_id: int | None = None,
    ):
        self.db = db_session
        self.user_id = user_id
        self.bcv_service = bcv_service or BCVService()
        self.order_repo = OrderRepository(self.db, user_id=user_id)
        self.wallet_repo = WalletMovementRepository(self.db, user_id=user_id)
        self.snapshot_repo = FiscalSnapshotRepository(self.db, user_id=user_id)
        self.voucher_repo = BankVoucherRepository(self.db, user_id=user_id)

    @staticmethod
    def _parse_period_dates(
        period: str,
        cutoff_start_date: date | None = None,
    ) -> tuple[datetime, datetime]:
        """Convierte una cadena YYYY-MM en tupla (start_datetime, end_datetime) UTC respetando corte VET opcional."""
        parts = period.split("-")
        if len(parts) != 2:
            raise ValueError(f"Formato de período inválido '{period}'. Debe ser 'YYYY-MM'.")
        year = int(parts[0])
        month = int(parts[1])
        _, last_day = calendar.monthrange(year, month)

        vet_tz = timezone(timedelta(hours=-4))
        start_day = (
            cutoff_start_date.day
            if (
                cutoff_start_date is not None
                and cutoff_start_date.year == year
                and cutoff_start_date.month == month
                and cutoff_start_date.day > 1
            )
            else 1
        )
        start_dt = (
            datetime(year, month, start_day, 0, 0, 0, tzinfo=vet_tz)
            .astimezone(UTC)
            .replace(tzinfo=None)
        )
        end_dt = (
            datetime(year, month, last_day, 23, 59, 59, 999999, tzinfo=vet_tz)
            .astimezone(UTC)
            .replace(tzinfo=None)
        )
        return start_dt, end_dt

    def reconcile_period(
        self,
        period: str,
        initial_balance: float | None = None,
        initial_bcv_rate: float | None = None,
        initial_usdt_cost_ves: float | None = None,
        actual_final_balance: float | None = None,
        asset: str = "USDT",
        cost_method: str = "FIFO",
        cutoff_start_date: date | None = None,
        date_from_dt: datetime | None = None,
        date_to_dt: datetime | None = None,
        payment_method_filter: str | None = None,
        trade_type_filter: str | None = None,
        all_time: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
        search: str | None = None,
        order_status: str | None = None,
        initial_lots_override: list[TaxLot] | None = None,
    ) -> FiscalReconciliationResult:
        """Calcula las 6 piezas fiscales para el período mensual especificado (o filtro personalizado)."""
        start_dt, end_dt = self._parse_period_dates(period, cutoff_start_date=cutoff_start_date)
        p_year_s, p_month_s = period.split("-")
        period_year, period_month = int(p_year_s), int(p_month_s)

        norm_status_filter = (order_status or "").strip().upper()
        has_order_level_filter = bool(
            (trade_type_filter and trade_type_filter.strip())
            or min_amount is not None
            or max_amount is not None
            or (search and search.strip())
            or (norm_status_filter and norm_status_filter not in ("ALL", "COMPLETED"))
        )
        has_custom_slice = bool(
            all_time
            or date_from_dt is not None
            or date_to_dt is not None
            or (payment_method_filter and payment_method_filter.strip())
            or has_order_level_filter
        )
        if all_time and date_from_dt is None and date_to_dt is None:
            eff_start_dt: datetime | None = None
            eff_end_dt: datetime | None = None
        elif date_from_dt is not None or date_to_dt is not None:
            eff_start_dt = date_from_dt
            eff_end_dt = date_to_dt
        else:
            eff_start_dt = start_dt
            eff_end_dt = end_dt

        # 1. Pieza 1: Saldo Inicial
        if initial_balance is None:
            if all_time:
                initial_balance = 0.0
            else:
                prev_month = 12 if period_month == 1 else period_month - 1
                prev_year = period_year - 1 if period_month == 1 else period_year
                prev_period = f"{prev_year:04d}-{prev_month:02d}"
                prev_snap = self.snapshot_repo.get_by_period(prev_period)
                if prev_snap is not None:
                    initial_balance = float(prev_snap.actual_final_balance)
                else:
                    initial_balance = 0.0

        if initial_bcv_rate is None or initial_bcv_rate <= 0:
            hist_svc = BCVHistoryService(self.db, bcv_live_service=self.bcv_service, auto_commit=False)
            hist_rate = hist_svc.get_rate_for_date((eff_start_dt or start_dt).date())
            if hist_rate and hist_rate > 0:
                initial_bcv_rate = float(hist_rate)
            else:
                try:
                    rate_val = (
                        self.bcv_service.fetch_cached_current_rate()
                        if type(self.bcv_service) is BCVService
                        else self.bcv_service.fetch_current_rate()
                    )
                    initial_bcv_rate = float(rate_val) if rate_val and float(rate_val) > 0 else 0.0
                except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                    initial_bcv_rate = 0.0

        tcmv_rate = 0.0
        try:
            hist_svc_eur = BCVHistoryService(self.db, bcv_live_service=self.bcv_service)
            rates_meta = hist_svc_eur.get_or_fetch_current_rates(force_refresh=False)
            eur_val = float(rates_meta.get("eur") or 0.0)
            if eur_val > 0:
                tcmv_rate = eur_val
            elif float(rates_meta.get("usd") or 0.0) > 0:
                tcmv_rate = float(rates_meta["usd"])
        except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
            tcmv_rate = 0.0
        if tcmv_rate <= 0 and initial_bcv_rate > 0:
            tcmv_rate = float(initial_bcv_rate)

        # Obtener órdenes para FIFO/AVG (cronológicas desde inicio del corte/historia hasta eff_end_dt)
        if initial_lots_override is not None:
            history_start_dt = eff_start_dt
        else:
            history_start_dt = (
                eff_start_dt
                if (eff_start_dt is not None and (not has_custom_slice or (initial_balance > 0.0 and not all_time)))
                else None
            )
        asset_norm = (
            asset.strip().upper()
            if asset and asset.strip().upper() not in ("", "ALL", "TODOS", "*")
            else None
        )
        history_orders = [
            o
            for o in self.order_repo.list_completed(start_date=history_start_dt, end_date=eff_end_dt)
            if asset_norm is None or (o.asset or "").upper() == asset_norm
        ]

        def _order_matches_slice(o: Order) -> bool:
            if norm_status_filter and norm_status_filter != "ALL":
                o_status = str(getattr(o, "order_status", "COMPLETED") or "").upper()
                if norm_status_filter == "CANCELLED":
                    if o_status not in ("CANCELLED", "CANCELLED_BY_SYSTEM"):
                        return False
                elif o_status != norm_status_filter:
                    return False
            raw_dt = cast(datetime | None, o.created_at)
            if raw_dt is not None:
                o_naive = raw_dt.astimezone(UTC).replace(tzinfo=None) if raw_dt.tzinfo is not None else raw_dt
                if eff_start_dt is not None and o_naive < eff_start_dt:
                    return False
                if eff_end_dt is not None and o_naive > eff_end_dt:
                    return False
            if payment_method_filter and payment_method_filter.strip():
                pm = str(getattr(o, "payment_method", "") or "").lower()
                if payment_method_filter.strip().lower() not in pm:
                    return False
            c_amt = float(getattr(o, "crypto_amount", 0.0) or 0.0)
            if min_amount is not None and c_amt < float(min_amount):
                return False
            if max_amount is not None and c_amt > float(max_amount):
                return False
            if search and search.strip():
                s_low = search.strip().lower()
                if (
                    s_low not in str(getattr(o, "order_number", "") or "").lower()
                    and s_low not in str(getattr(o, "counterparty_name", "") or "").lower()
                    and s_low not in str(getattr(o, "payment_method", "") or "").lower()
                ):
                    return False
            return not (
                trade_type_filter
                and trade_type_filter.strip().upper() in ("BUY", "SELL")
                and str(getattr(o, "trade_type", "") or "").upper() != trade_type_filter.strip().upper()
            )

        asset_orders: list[Order] = []
        scoped_order_numbers: set[str] = set()
        p2p_buys: list[Order] = []
        p2p_sells: list[Order] = []
        inflows_p2p_buys = 0.0
        outflows_p2p_sells = 0.0
        volume_operated = 0.0
        volume_operated_ves = 0.0
        ves_volume_crypto = 0.0
        p2p_crypto_fees = 0.0
        counterparty_set: set[str] = set()
        fallback_bcv_rate = float(initial_bcv_rate or 0.0)

        for o in history_orders:
            if not _order_matches_slice(o):
                continue
            asset_orders.append(o)
            scoped_order_numbers.add(str(o.order_number))
            c_amt = float(o.crypto_amount or 0.0)
            volume_operated += c_amt
            p2p_crypto_fees += float(o.fee_crypto or 0.0)
            if o.trade_type == "BUY":
                p2p_buys.append(o)
                inflows_p2p_buys += c_amt
            else:
                p2p_sells.append(o)
                outflows_p2p_sells += c_amt

            o_bcv = float(getattr(o, "bcv_rate", 0.0) or 0.0) or fallback_bcv_rate
            _, o_fiat_ves, _, is_ves_rep = resolve_order_fiat_ves(o, o_bcv)
            if is_ves_rep:
                volume_operated_ves += o_fiat_ves
                ves_volume_crypto += c_amt

            cp_raw = getattr(o, "counterparty_name", None)
            if cp_raw:
                cp_clean = str(cp_raw).strip()
                if cp_clean:
                    counterparty_set.add(cp_clean)

        avg_unit_price = round(volume_operated_ves / ves_volume_crypto, 2) if ves_volume_crypto > 0 else 0.0
        unique_counterparties = len(counterparty_set)

        tax_id = None
        spe_qualified: bool | None = None
        if self.user_id is not None:
            usr = self.db.query(User).filter(User.id == self.user_id).first()
            if usr is not None:
                if usr.tax_id:
                    tax_id = str(usr.tax_id)
                spe_qualified = getattr(usr, "spe_qualified", None)

        # Obtener movimientos de billetera (Depósitos y Retiros ya clasificados) y contar pendientes
        pending_start = eff_start_dt if not (all_time and date_from_dt is None and date_to_dt is None) else None
        pending_end = eff_end_dt if not (all_time and date_from_dt is None and date_to_dt is None) else None
        pending_classification_count = self.wallet_repo.count_pending_in_period(
            start_date=pending_start,
            end_date=pending_end,
            user_id=self.user_id,
        )
        all_movements = (
            self.wallet_repo.list_completed()
            if (all_time and date_from_dt is None and date_to_dt is None)
            else self.wallet_repo.list_completed(start_date=eff_start_dt, end_date=eff_end_dt)
        )
        pending_movs = (
            [
                m
                for m in self.wallet_repo.list_by_period(
                    start_date=pending_start,
                    end_date=pending_end,
                    user_id=self.user_id,
                )
                if (asset_norm is None or (m.asset or "").upper() == asset_norm)
                and is_wallet_movement_pending(m)
                and str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
            ]
            if pending_classification_count > 0
            else []
        )
        pending_deposits_count = sum(1 for m in pending_movs if str(m.movement_type or "").upper() == "DEPOSIT")
        pending_deposits_crypto = round(
            sum(float(m.amount or 0.0) for m in pending_movs if str(m.movement_type or "").upper() == "DEPOSIT"),
            4,
        )
        pending_withdrawals_count = sum(1 for m in pending_movs if str(m.movement_type or "").upper() == "WITHDRAWAL")
        pending_withdrawals_crypto = round(
            sum(float(m.amount or 0.0) for m in pending_movs if str(m.movement_type or "").upper() == "WITHDRAWAL"),
            4,
        )
        asset_movements = [
            m
            for m in all_movements
            if (asset_norm is None or (m.asset or "").upper() == asset_norm)
            and not is_wallet_movement_pending(m)
        ]

        deposits = [m for m in asset_movements if m.movement_type == "DEPOSIT"]
        withdrawals = [m for m in asset_movements if m.movement_type == "WITHDRAWAL"]

        inflows_deposits = sum(float(m.amount) for m in deposits)
        outflows_withdrawals = sum(float(m.amount) for m in withdrawals)
        withdrawal_fees = sum(float(m.fee) for m in withdrawals)
        hist_svc_wd = BCVHistoryService(self.db, bcv_live_service=self.bcv_service)
        withdrawal_fees_ves = 0.0
        for m in withdrawals:
            m_fee = float(m.fee or 0.0)
            if m_fee <= 0.0:
                continue
            wd_rate = float(initial_bcv_rate or 0.0)
            if getattr(m, "timestamp", None) is not None:
                try:
                    vet_day = hist_svc_wd.to_venezuela_time(cast(datetime, m.timestamp)).date()
                    day_rate = hist_svc_wd.get_rate_for_date(vet_day)
                    if day_rate and float(day_rate) > 0.0:
                        wd_rate = float(day_rate)
                except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                    pass
            withdrawal_fees_ves += m_fee * wd_rate

        total_inflows = inflows_deposits + inflows_p2p_buys
        total_outflows = outflows_withdrawals + outflows_p2p_sells

        # Comprobantes bancarios (filtrados por fecha real VET/UTC del movimiento o creación, aislados por usuario)
        vouchers_q = self.db.query(BankVoucher)
        if eff_start_dt is not None and eff_end_dt is not None:
            vouchers_q = vouchers_q.filter(
                or_(
                    and_(
                        cast(Any, BankVoucher.voucher_date).is_not(None),
                        cast(Any, BankVoucher.voucher_date >= eff_start_dt),
                        cast(Any, BankVoucher.voucher_date <= eff_end_dt),
                    ),
                    and_(
                        cast(Any, BankVoucher.voucher_date).is_(None),
                        cast(Any, BankVoucher.created_at >= eff_start_dt),
                        cast(Any, BankVoucher.created_at <= eff_end_dt),
                    ),
                )
            )
        elif eff_start_dt is not None:
            vouchers_q = vouchers_q.filter(
                or_(
                    cast(Any, BankVoucher.voucher_date >= eff_start_dt),
                    and_(cast(Any, BankVoucher.voucher_date).is_(None), cast(Any, BankVoucher.created_at >= eff_start_dt)),
                )
            )
        elif eff_end_dt is not None:
            vouchers_q = vouchers_q.filter(
                or_(
                    cast(Any, BankVoucher.voucher_date <= eff_end_dt),
                    and_(cast(Any, BankVoucher.voucher_date).is_(None), cast(Any, BankVoucher.created_at <= eff_end_dt)),
                )
            )
        all_vouchers = _apply_user_scope(self.db, vouchers_q, BankVoucher, self.user_id).all()
        if payment_method_filter and payment_method_filter.strip():
            pm_low = payment_method_filter.strip().lower()
            vouchers = [v for v in all_vouchers if pm_low in str(v.bank_name or "").lower()]
        else:
            vouchers = all_vouchers
        vouchers_count = len(vouchers)
        matched_vouchers_all = [
            v for v in vouchers if str(getattr(v, "verification_status", "") or "").upper() == "MATCHED"
        ]
        matched_by_order: dict[int, BankVoucher] = {}
        if scoped_order_numbers:
            # Una sola consulta SQL en lugar de N chunks IN(...) de 500 filas (clave con 76,000+ órdenes)
            ov_q = self.db.query(BankVoucher).filter(
                BankVoucher.verification_status == "MATCHED",
                cast(Any, BankVoucher.associated_order_number).is_not(None),
            )
            for v in _apply_user_scope(self.db, ov_q, BankVoucher, self.user_id).all():
                if (
                    v.id is not None
                    and v.associated_order_number
                    and str(v.associated_order_number) in scoped_order_numbers
                ):
                    matched_by_order[int(v.id)] = v

        if has_order_level_filter:
            scoped_matched_vouchers = list(matched_by_order.values())
        else:
            merged_vouchers: dict[int, BankVoucher] = dict(matched_by_order)
            for v in matched_vouchers_all:
                if v.id is not None:
                    merged_vouchers[int(v.id)] = v
            scoped_matched_vouchers = list(merged_vouchers.values())
        matched_vouchers_count = len(scoped_matched_vouchers)
        bank_vouchers_fees = sum(float(v.bank_fee_ves or 0.0) for v in scoped_matched_vouchers)
        reconciled_order_nums = {
            str(v.associated_order_number)
            for v in scoped_matched_vouchers
            if v.associated_order_number and str(v.associated_order_number) in scoped_order_numbers
        }
        reconciled_orders_count = len(reconciled_order_nums)
        unreconciled_orders_count = max(0, len(asset_orders) - reconciled_orders_count)
        reconciled_buy_orders_count = sum(
            1 for o in p2p_buys if str(o.order_number) in reconciled_order_nums
        )
        unreconciled_buy_orders_count = max(0, len(p2p_buys) - reconciled_buy_orders_count)

        # Cálculo ISLR mediante FIFO o Costo Promedio con inventario inicial (sin duplicar lotes heredados)
        initial_lots: list[TaxLot] = []
        if initial_lots_override is not None:
            initial_lots = [
                TaxLot(
                    crypto_amount=float(l.crypto_amount),
                    total_cost_fiat=float(l.total_cost_fiat),
                    unit_cost_fiat=float(l.unit_cost_fiat),
                )
                for l in initial_lots_override
                if float(l.crypto_amount or 0.0) > 1e-8
            ]
        elif initial_balance > 0:
            init_cost = (
                float(initial_usdt_cost_ves)
                if (initial_usdt_cost_ves is not None and float(initial_usdt_cost_ves) > 0.0)
                else initial_balance * initial_bcv_rate
            )
            initial_lots.append(
                TaxLot(
                    crypto_amount=initial_balance,
                    total_cost_fiat=init_cost,
                    unit_cost_fiat=(init_cost / initial_balance),
                )
            )

        all_hist_movs = [
            m
            for m in self.wallet_repo.list_completed(start_date=history_start_dt, end_date=eff_end_dt)
            if (asset_norm is None or (m.asset or "").upper() == asset_norm) and not is_wallet_movement_pending(m)
        ]
        bcv_map: dict[date, float] = {}
        for m in all_hist_movs:
            m_type = str(getattr(m, "movement_type", "") or "").upper()
            is_dep = m_type == "DEPOSIT"
            is_tp_wdr = (
                m_type == "WITHDRAWAL"
                and (
                    resolve_wallet_igtf_taxable(m, spe_advance_applicable=spe_qualified)
                    or extract_wallet_transfer_scope(cast(str | None, getattr(m, "note", None))) == "THIRD_PARTY_PAYMENT"
                )
            )
            if not (is_dep or is_tp_wdr) or not getattr(m, "timestamp", None):
                continue
            try:
                vet_d = hist_svc_wd.to_venezuela_time(cast(datetime, m.timestamp)).date()
                if vet_d not in bcv_map:
                    day_r = hist_svc_wd.get_rate_for_date(vet_d)
                    if day_r and float(day_r) > 0.0:
                        bcv_map[vet_d] = float(day_r)
            except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                pass

        normalized_method = "AVG" if cost_method.strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
        fallback_bcv = initial_bcv_rate if initial_bcv_rate > 0 else None
        calculator = (
            WeightedAverageCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
            if normalized_method == "AVG"
            else FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
        )
        all_trade_results = calculator.process_orders(
            history_orders,
            wallet_movements=all_hist_movs or None,
            bcv_rate_by_date=bcv_map or None,
            asset=asset_norm or "ALL",
        )
        trade_results = (
            [r for r in all_trade_results if r.order_number in scoped_order_numbers]
            if has_custom_slice
            else all_trade_results
        )

        gross_revenue_ves = sum(r.total_revenue_fiat for r in trade_results)
        acquisition_cost_ves = sum(r.acquisition_cost_fiat for r in trade_results)
        sell_exchange_fees_ves = sum(r.fee_fiat for r in trade_results)

        # Valuación homologada para total_fees_ves:
        # - Ventas P2P deducibles: costo histórico FIFO/Prom. (sell_exchange_fees_ves)
        # - Compras P2P informativas: fee_crypto * bcv_rate oficial (o initial_bcv_rate; fallback fee_fiat)
        # - Retiros on-chain: fee * BCV oficial del día (withdrawal_fees_ves)
        buy_p2p_bcv_fees_ves = 0.0
        for o in p2p_buys:
            fc = float(getattr(o, "fee_crypto", 0.0) or 0.0)
            obcv = float(getattr(o, "bcv_rate", 0.0) or 0.0)
            eff_r = obcv if obcv > 0.0 else float(initial_bcv_rate or 0.0)
            if fc > 0.0 and eff_r > 0.0:
                buy_p2p_bcv_fees_ves += fc * eff_r
            else:
                _, _, o_fee_ves, is_ves_fee = resolve_order_fiat_ves(o, eff_r)
                if is_ves_fee:
                    buy_p2p_bcv_fees_ves += o_fee_ves

        total_fees = withdrawal_fees + p2p_crypto_fees
        deductible_fees_ves = sell_exchange_fees_ves + bank_vouchers_fees
        informative_cost_fees_ves = buy_p2p_bcv_fees_ves + withdrawal_fees_ves
        total_fees_ves = deductible_fees_ves + informative_cost_fees_ves

        # Ecuación de consistencia: Saldo Final Teórico
        calculated_final = round(initial_balance + total_inflows - total_outflows - total_fees, 6)

        if actual_final_balance is None:
            actual_final_balance = calculated_final

        discrepancy = round(actual_final_balance - calculated_final, 6)
        status = "BALANCED" if abs(discrepancy) < 0.001 else "DISCREPANCY"

        if status == "BALANCED":
            message = "Período fiscal balanceado y consistente con los movimientos bancarios y cripto."
        else:
            diff_label = "Faltante (merma no justificada)" if discrepancy < 0 else "Sobrante no registrado"
            message = f"Discrepancia detectada: {diff_label} de {abs(discrepancy):.4f} {asset}."

        # Unificación con ExcelReporter y PDFReporter: separar Utilidad Bruta PEPS vs Utilidad Neta y Operativa Real en USDT
        valid_bcv_rates = [float(r.bcv_rate) for r in trade_results if float(r.bcv_rate or 0.0) > 0]
        eff_bcv_for_bank_fee = valid_bcv_rates[-1] if valid_bcv_rates else initial_bcv_rate
        sell_vol_u = sum(r.crypto_amount for r in trade_results if r.crypto_amount > 0.0)
        sell_vol_v = sum(r.total_revenue_fiat for r in trade_results if r.crypto_amount > 0.0)
        eff_ref_usdt = (
            (sell_vol_v / sell_vol_u)
            if (sell_vol_u > 0.0 and sell_vol_v > 0.0)
            else ((volume_operated_ves / volume_operated) if (volume_operated > 0.0 and volume_operated_ves > 0.0) else None)
        )
        peps_summary = calculator.build_summary(
            bank_fees_ves=bank_vouchers_fees,
            trade_results=trade_results,
            reference_usdt_rate=eff_ref_usdt,
            fallback_bcv_rate=eff_bcv_for_bank_fee,
        )
        net_profit_ves = peps_summary.net_profit_ves
        net_profit_usd = peps_summary.net_profit_usd

        direct_income_ves = 0.0
        for dep in deposits:
            if str(getattr(dep, "fiscal_category", "") or "").upper() != "DIRECT_INCOME":
                continue
            explicit_c = float(getattr(dep, "unit_cost_ves", 0.0) or 0.0)
            if explicit_c <= 0.0:
                explicit_c = float(extract_wallet_unit_cost_ves(cast(str | None, getattr(dep, "note", None))) or 0.0)
            if explicit_c <= 0.0 and getattr(dep, "timestamp", None) is not None:
                try:
                    d_vet = hist_svc_wd.to_venezuela_time(cast(datetime, dep.timestamp)).date()
                    explicit_c = float(bcv_map.get(d_vet, 0.0) or hist_svc_wd.get_rate_for_date(d_vet) or 0.0)
                except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                    explicit_c = 0.0
            if explicit_c <= 0.0:
                explicit_c = float(eff_bcv_for_bank_fee or initial_bcv_rate or 0.0)
            direct_income_ves += float(dep.amount or 0.0) * max(0.0, explicit_c)
        direct_income_ves = round(direct_income_ves, 2)

        operating_expenses_ves = round(
            sum(
                float(calculator.withdrawal_cost_by_item_id.get(id(wdr), 0.0))
                for wdr in withdrawals
                if str(getattr(wdr, "fiscal_category", "") or "").upper() == "BUSINESS_EXPENSE"
            ),
            2,
        )

        islr_est = compute_islr_estimation(
            gross_revenue_ves=gross_revenue_ves + direct_income_ves,
            cost_of_sales_ves=acquisition_cost_ves,
            deductible_expenses_ves=sell_exchange_fees_ves + bank_vouchers_fees + operating_expenses_ves,
            tax_id=tax_id,
        )
        eff_bcv_spe = eff_bcv_for_bank_fee if eff_bcv_for_bank_fee > 0 else float(initial_bcv_rate or 0.0)
        spe_yr: int | None = None
        spe_mo: int | None = None
        if not all_time and eff_start_dt is not None and eff_end_dt is not None:
            vet_tz_spe = timezone(timedelta(hours=-4))
            eff_s_vet = (
                eff_start_dt.replace(tzinfo=UTC) if eff_start_dt.tzinfo is None else eff_start_dt
            ).astimezone(vet_tz_spe)
            eff_e_vet = (
                eff_end_dt.replace(tzinfo=UTC) if eff_end_dt.tzinfo is None else eff_end_dt
            ).astimezone(vet_tz_spe)
            if (eff_s_vet.year, eff_s_vet.month) == (eff_e_vet.year, eff_e_vet.month):
                spe_yr, spe_mo = eff_s_vet.year, eff_s_vet.month
        biweekly = compute_spe_biweekly_metrics(
            orders=asset_orders,
            wallet_movements=asset_movements,
            year=spe_yr,
            month=spe_mo,
            bcv_rate=eff_bcv_spe,
            tax_id=tax_id,
            net_profit_ves=net_profit_ves,
            bcv_rate_by_date=bcv_map,
            spe_qualified=spe_qualified,
        )

        # Riesgo 3: Detectar desacople entre Libro Diario inmutable (asentado en FIFO al momento) vs AVG o compras retroactivas
        ledger_cost_drift_ves = 0.0
        ledger_drift_warning: str | None = None
        non_deductible_penalties_ves = 0.0
        pen_q = self.db.query(JournalEntry).filter(JournalEntry.account_code == "5.2.05")
        if eff_start_dt is not None:
            pen_q = pen_q.filter(cast(Any, JournalEntry.date_time) >= eff_start_dt)
        if eff_end_dt is not None:
            pen_q = pen_q.filter(cast(Any, JournalEntry.date_time) <= eff_end_dt)
        for p_row in _apply_user_scope(self.db, pen_q, JournalEntry, self.user_id).all():
            non_deductible_penalties_ves += float(p_row.debit or 0.0) - float(p_row.credit or 0.0)
        non_deductible_penalties_ves = round(max(0.0, non_deductible_penalties_ves), 2)
        if not has_custom_slice:
            j_q = self.db.query(JournalEntry).filter(JournalEntry.account_code.in_(["6.1.01", "5.1.02"]))
            if eff_start_dt is not None:
                j_q = j_q.filter(cast(Any, JournalEntry.date_time) >= eff_start_dt)
            if eff_end_dt is not None:
                j_q = j_q.filter(cast(Any, JournalEntry.date_time) <= eff_end_dt)
            j_rows = _apply_user_scope(self.db, j_q, JournalEntry, self.user_id).all()
            if j_rows:
                ledger_6101 = sum(
                    float(e.debit or 0.0) - float(e.credit or 0.0)
                    for e in j_rows
                    if str(e.account_code) == "6.1.01"
                )
                ledger_5102 = sum(
                    float(e.debit or 0.0) - float(e.credit or 0.0)
                    for e in j_rows
                    if str(e.account_code) == "5.1.02"
                )
                cogs_drift = round(acquisition_cost_ves - ledger_6101, 2)
                fee_drift = round(sell_exchange_fees_ves - ledger_5102, 2)
                if (abs(ledger_6101) > 0.01 or abs(ledger_5102) > 0.01) and (
                    abs(cogs_drift) > 0.05 or abs(fee_drift) > 0.05
                ):
                    ledger_cost_drift_ves = cogs_drift
                    reason = (
                        "cambio de método a Costo Promedio (AVG) respecto al Libro Diario asentado originalmente en PEPS"
                        if normalized_method == "AVG"
                        else "ingesta retroactiva de órdenes de compra (BUY) posterior al asiento original"
                    )
                    drift_parts: list[str] = []
                    if abs(cogs_drift) > 0.05:
                        drift_parts.append(f"6.1.01 Costo Ventas: Bs. {cogs_drift:+,.2f}")
                    if abs(fee_drift) > 0.05:
                        drift_parts.append(f"5.1.02 Comisiones: Bs. {fee_drift:+,.2f}")
                    ledger_drift_warning = (
                        f"Desacople Contable vs Libro Diario ({' | '.join(drift_parts)}) por {reason}. "
                        "El Libro Diario append-only SHA-256 conserva su historial intacto; registra un asiento de ajuste si deseas reclasificarlo."
                    )

        raw_inv_records = list(getattr(calculator, "inventory_warning_records", []) or [])
        raw_bcv_records = list(getattr(calculator, "bcv_warning_records", []) or [])
        scoped_movement_ids = {id(m) for m in asset_movements}
        if has_custom_slice and (raw_inv_records or raw_bcv_records):
            scoped_inv_msgs = [
                msg
                for r_kind, r_key, msg in raw_inv_records
                if (r_kind == "ORDER" and str(r_key) in scoped_order_numbers)
                or (r_kind == "MOV" and r_key in scoped_movement_ids)
            ]
            scoped_bcv_msgs = [
                msg
                for r_kind, r_key, msg in raw_bcv_records
                if (r_kind == "ORDER" and str(r_key) in scoped_order_numbers)
                or (r_kind == "MOV" and r_key in scoped_movement_ids)
            ]
            inv_warnings = scoped_inv_msgs + scoped_bcv_msgs
        elif has_custom_slice:
            inv_warnings = [
                w
                for w in (list(calculator.inventory_warnings) + list(calculator.bcv_warnings))
                if not w.startswith("Orden ") or any(f"Orden {num}:" in w for num in scoped_order_numbers)
            ]
        else:
            inv_warnings = list(calculator.inventory_warnings) + list(calculator.bcv_warnings)

        if pending_classification_count > 0:
            inv_warnings.append(
                f"{pending_classification_count} movimiento(s) cripto en estado PENDIENTE por clasificar fiscalmente (excluidos del Kardex e IGTF)."
            )

        # Detección de "Cola PEPS envejecida" (>30 días) en ventas del rango activo
        total_sell_u_aged = sum(
            float(r.crypto_amount or 0.0) for r in trade_results if float(r.crypto_amount or 0.0) > 0.0
        )
        aged_crypto_sum = sum(float(getattr(r, "aged_lots_crypto", 0.0) or 0.0) for r in trade_results)
        max_consumed_lot_age_days = round(
            max((float(getattr(r, "max_lot_age_days", 0.0) or 0.0) for r in trade_results), default=0.0),
            1,
        )
        avg_consumed_lot_age_days = (
            round(
                sum(
                    float(getattr(r, "avg_lot_age_days", 0.0) or 0.0) * float(r.crypto_amount or 0.0)
                    for r in trade_results
                    if float(r.crypto_amount or 0.0) > 0.0
                )
                / total_sell_u_aged,
                1,
            )
            if total_sell_u_aged > 1e-8
            else 0.0
        )
        aged_lots_pct = (
            round(min(100.0, (aged_crypto_sum / total_sell_u_aged) * 100.0), 1)
            if total_sell_u_aged > 1e-8
            else 0.0
        )
        aged_peps_lots_warning = bool(
            aged_crypto_sum > 1e-6 and (max_consumed_lot_age_days >= 30.0 or aged_lots_pct >= 25.0)
        )
        if aged_peps_lots_warning:
            inv_warnings.append(
                f"Cola PEPS envejecida: {aged_lots_pct:.1f}% de las ventas en este rango consumió lotes de hasta "
                f"{round(max_consumed_lot_age_days)} días. Sincroniza Pay/Retiros/Convert o fija una fecha de corte."
            )

        # Referencia gerencial del período (spread compras vs ventas del rango, sin alterar PEPS fiscal ni ISLR)
        period_buy_net_u = 0.0
        period_buy_cost_v = 0.0
        for b_ord in p2p_buys:
            b_bcv = float(getattr(b_ord, "bcv_rate", 0.0) or 0.0) or float(eff_bcv_for_bank_fee or initial_bcv_rate or 0.0)
            _, b_fiat_ves, b_fee_ves, is_ves_buy = resolve_order_fiat_ves(b_ord, b_bcv)
            if not is_ves_buy:
                continue
            b_crypto = float(getattr(b_ord, "crypto_amount", 0.0) or 0.0)
            b_fee_c = max(0.0, float(getattr(b_ord, "fee_crypto", 0.0) or 0.0))
            if b_fee_c > 0.0:
                period_buy_net_u += max(0.0, b_crypto - b_fee_c)
                period_buy_cost_v += b_fiat_ves
            else:
                period_buy_net_u += b_crypto
                period_buy_cost_v += b_fiat_ves + b_fee_ves

        ves_sells_crypto = sum(float(r.crypto_amount) for r in trade_results if float(r.crypto_amount or 0.0) > 0.0)
        has_period_operating_ref = bool(
            period_buy_net_u > 1e-8 and ves_sells_crypto > 1e-8 and gross_revenue_ves > 0.0
        )
        if has_period_operating_ref:
            raw_buy_avg = period_buy_cost_v / period_buy_net_u
            period_buy_avg_price = round(raw_buy_avg, 4)
            period_sell_avg_price = round(gross_revenue_ves / ves_sells_crypto, 4)
            period_operating_cost_ves = ves_sells_crypto * raw_buy_avg
            period_operating_margin_ves = round(
                gross_revenue_ves - period_operating_cost_ves - deductible_fees_ves, 2
            )
            period_operating_margin_pct = round(
                (period_operating_margin_ves / gross_revenue_ves) * 100.0, 2
            )
        else:
            period_buy_avg_price = 0.0
            period_sell_avg_price = 0.0
            period_operating_margin_ves = 0.0
            period_operating_margin_pct = 0.0

        # Desglose exacto de fechas y origen del déficit PEPS (para notificaciones accionables)
        order_by_num = {str(getattr(o, "order_number", "") or ""): o for o in asset_orders}
        uncovered_dates: list[date] = []
        uncovered_orders_count = 0
        for r in trade_results:
            if float(getattr(r, "uncovered_usdt", 0.0) or 0.0) > 1e-8:
                uncovered_orders_count += 1
                ord_obj = order_by_num.get(str(r.order_number or ""))
                if ord_obj is not None and getattr(ord_obj, "created_at", None) is not None:
                    try:
                        uncovered_dates.append(
                            hist_svc_wd.to_venezuela_time(cast(datetime, ord_obj.created_at)).date()
                        )
                    except (RuntimeError, ValueError, TypeError):
                        pass

        uncovered_date_from = min(uncovered_dates).isoformat() if uncovered_dates else None
        uncovered_date_to = max(uncovered_dates).isoformat() if uncovered_dates else None
        now_vet_day = datetime.now(UTC).astimezone(timezone(timedelta(hours=-4))).date()
        needs_csv_over_180d = False
        if uncovered_dates and min(uncovered_dates) < (now_vet_day - timedelta(days=180)):
            earliest_uncovered = min(uncovered_dates)
            has_older_buy_history = False
            for o in asset_orders:
                if str(getattr(o, "trade_type", "") or "").upper() != "BUY":
                    continue
                o_dt = getattr(o, "created_at", None)
                if o_dt is None:
                    continue
                try:
                    o_vet_d = hist_svc_wd.to_venezuela_time(cast(datetime, o_dt)).date()
                    if o_vet_d <= earliest_uncovered:
                        has_older_buy_history = True
                        break
                except (RuntimeError, ValueError, TypeError):
                    continue
            needs_csv_over_180d = not has_older_buy_history

        import re as _re

        convert_shortfall_count = 0
        convert_shortfall_crypto = 0.0
        for w in inv_warnings:
            if "CONVERT:" in w and "excede inventario" in w:
                convert_shortfall_count += 1
                m_amt = _re.search(r"faltante\s+([0-9]+(?:\.[0-9]+)?)", w)
                if m_amt:
                    convert_shortfall_crypto += float(m_amt.group(1))
        convert_shortfall_crypto = round(convert_shortfall_crypto, 4)

        return FiscalReconciliationResult(
            period=period,
            initial_balance=round(initial_balance, 6),
            inflows_deposits=round(inflows_deposits, 6),
            inflows_p2p_buys=round(inflows_p2p_buys, 6),
            total_inflows=round(total_inflows, 6),
            outflows_withdrawals=round(outflows_withdrawals, 6),
            outflows_p2p_sells=round(outflows_p2p_sells, 6),
            total_outflows=round(total_outflows, 6),
            volume_operated=round(volume_operated, 6),
            total_fees=round(total_fees, 6),
            calculated_final_balance=round(calculated_final, 6),
            actual_final_balance=round(actual_final_balance, 6),
            discrepancy=round(discrepancy, 6),
            gross_revenue_ves=round(gross_revenue_ves, 2),
            acquisition_cost_ves=round(acquisition_cost_ves, 2),
            net_profit_ves=round(net_profit_ves, 2),
            net_profit_usd=round(net_profit_usd, 2),
            status=status,
            orders_count=len(asset_orders),
            movements_count=len(asset_movements),
            vouchers_count=vouchers_count,
            matched_vouchers_count=matched_vouchers_count,
            message=message,
            volume_operated_ves=round(volume_operated_ves, 2),
            total_fees_ves=round(total_fees_ves, 2),
            cost_method=normalized_method,
            bank_fees_ves=round(bank_vouchers_fees, 2),
            exchange_fees_ves=round(sell_exchange_fees_ves, 2),
            unique_counterparties=unique_counterparties,
            inventory_warnings=inv_warnings,
            taxpayer_type=islr_est.taxpayer_type,
            form_code=islr_est.form_code,
            estimated_islr_ves=islr_est.determined_tax_ves,
            tcmv_rate_ves=round(tcmv_rate, 4),
            avg_unit_price=avg_unit_price,
            q1_gross_revenue_ves=biweekly.q1_gross_revenue_ves,
            q1_advance_1pct_ves=biweekly.q1_advance_1pct_ves,
            q2_gross_revenue_ves=biweekly.q2_gross_revenue_ves,
            q2_advance_1pct_ves=biweekly.q2_advance_1pct_ves,
            igtf_taxable_usdt=biweekly.igtf_taxable_usdt,
            igtf_3pct_estimated_ves=biweekly.igtf_3pct_estimated_ves,
            ledger_cost_drift_ves=ledger_cost_drift_ves,
            ledger_drift_warning=ledger_drift_warning,
            spe_advance_applicable=biweekly.spe_advance_applicable,
            effective_q1_advance_1pct_ves=biweekly.effective_q1_advance_1pct_ves,
            effective_q2_advance_1pct_ves=biweekly.effective_q2_advance_1pct_ves,
            net_margin_pct=biweekly.net_margin_pct,
            spe_advance_exceeds_margin=biweekly.spe_advance_exceeds_margin,
            spe_regime_warning=biweekly.spe_regime_warning,
            deductible_fees_ves=round(deductible_fees_ves, 2),
            informative_cost_fees_ves=round(informative_cost_fees_ves, 2),
            deposit_cost_ves=round(calculator.deposit_cost_total_ves, 2),
            withdrawal_cost_ves=round(calculator.withdrawal_cost_total_ves, 2),
            igtf_unvalued_count=biweekly.igtf_unvalued_count,
            buy_exchange_fees_ves=round(buy_p2p_bcv_fees_ves, 2),
            sell_exchange_fees_ves=round(sell_exchange_fees_ves, 2),
            reconciled_orders_count=reconciled_orders_count,
            unreconciled_orders_count=unreconciled_orders_count,
            reconciled_buy_orders_count=reconciled_buy_orders_count,
            unreconciled_buy_orders_count=unreconciled_buy_orders_count,
            gross_peps_profit_ves=peps_summary.gross_peps_profit_ves,
            deductibles_ves=peps_summary.deductibles_ves,
            uncovered_usdt=peps_summary.uncovered_usdt,
            has_missing_cost_basis=peps_summary.has_missing_cost_basis,
            gross_operating_profit_usdt=peps_summary.gross_operating_profit_usdt,
            net_operating_profit_usdt=peps_summary.net_operating_profit_usdt,
            binance_fees_usdt=peps_summary.binance_fees_usdt,
            pending_classification_count=pending_classification_count,
            direct_income_ves=direct_income_ves,
            operating_expenses_ves=operating_expenses_ves,
            non_deductible_penalties_ves=non_deductible_penalties_ves,
            uncovered_date_from=uncovered_date_from,
            uncovered_date_to=uncovered_date_to,
            uncovered_orders_count=uncovered_orders_count,
            pending_deposits_count=pending_deposits_count,
            pending_deposits_crypto=pending_deposits_crypto,
            pending_withdrawals_count=pending_withdrawals_count,
            pending_withdrawals_crypto=pending_withdrawals_crypto,
            convert_shortfall_count=convert_shortfall_count,
            convert_shortfall_crypto=convert_shortfall_crypto,
            needs_csv_over_180d=needs_csv_over_180d,
            aged_peps_lots_warning=aged_peps_lots_warning,
            max_consumed_lot_age_days=max_consumed_lot_age_days,
            avg_consumed_lot_age_days=avg_consumed_lot_age_days,
            aged_lots_pct=aged_lots_pct,
            has_period_operating_ref=has_period_operating_ref,
            period_operating_margin_ves=period_operating_margin_ves,
            period_operating_margin_pct=period_operating_margin_pct,
            period_buy_avg_price=period_buy_avg_price,
            period_sell_avg_price=period_sell_avg_price,
        )

    def save_snapshot(self, result: FiscalReconciliationResult) -> FiscalPeriodSnapshot:
        """Persiste o actualiza el snapshot mensual de reconciliación en la base de datos."""
        snapshot = FiscalPeriodSnapshot(
            user_id=self.user_id,
            period=result.period,
            initial_balance=result.initial_balance,
            inflows_deposits=result.inflows_deposits,
            inflows_p2p_buys=result.inflows_p2p_buys,
            outflows_withdrawals=result.outflows_withdrawals,
            outflows_p2p_sells=result.outflows_p2p_sells,
            volume_operated=result.volume_operated,
            total_fees=result.total_fees,
            calculated_final_balance=result.calculated_final_balance,
            actual_final_balance=result.actual_final_balance,
            discrepancy=result.discrepancy,
            gross_revenue_ves=result.gross_revenue_ves,
            acquisition_cost_ves=result.acquisition_cost_ves,
            net_profit_ves=result.net_profit_ves,
            net_profit_usd=result.net_profit_usd,
            status=result.status,
        )
        return cast(FiscalPeriodSnapshot, self.snapshot_repo.upsert_snapshot(snapshot))
