"""Rutas de Reconciliación Fiscal P2P de 6 Piezas y Cumplimiento Tributario SENIAT."""

import logging
import threading
import time
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.api.deps import get_db, require_trader
from src.data.models import AccountingPeriodBalance, BankVoucher, Order, User, WalletMovement
from src.data.repositories import parse_vet_date_bounds
from src.reporting.bcv_service import BCVService
from src.reporting.fiscal_reconciler import FiscalReconciler, FiscalReconciliationResult

logger = logging.getLogger("api_fiscal")

router = APIRouter(prefix="/api/fiscal", tags=["Gestión Fiscal P2P"])

_FISCAL_SUMMARY_CACHE: dict[tuple[Any, ...], tuple[float, "FiscalReconciliationResponse"]] = {}
_FISCAL_SUMMARY_CACHE_LOCK = threading.Lock()
_FISCAL_SUMMARY_CACHE_TTL_SEC = 120.0
_FISCAL_SUMMARY_CACHE_MAX_ITEMS = 64


def invalidate_fiscal_summary_cache(user_id: int | None = None) -> None:
    """Invalida la caché de /api/fiscal/summary tras sincronizaciones, cierres o ediciones."""
    with _FISCAL_SUMMARY_CACHE_LOCK:
        if user_id is None:
            _FISCAL_SUMMARY_CACHE.clear()
            return
        stale = [k for k in _FISCAL_SUMMARY_CACHE if len(k) > 1 and k[1] == user_id]
        for k in stale:
            _FISCAL_SUMMARY_CACHE.pop(k, None)


def _fiscal_db_fingerprint(db: Session, uid: int | None) -> tuple[int, int, int]:
    """Huella rápida O(1) por usuario para invalidar caché ante cambios directos en BD."""
    ord_q = db.query(func.count(Order.id))
    wm_q = db.query(func.count(WalletMovement.id))
    bv_q = db.query(func.count(BankVoucher.id))
    if uid is not None:
        ord_q = ord_q.filter(Order.user_id == uid)
        wm_q = wm_q.filter(WalletMovement.user_id == uid)
        bv_q = bv_q.filter(BankVoucher.user_id == uid)
    return (int(ord_q.scalar() or 0), int(wm_q.scalar() or 0), int(bv_q.scalar() or 0))


class FiscalReconciliationRequest(BaseModel):
    period: str = Field(..., description="Período contable en formato YYYY-MM", examples=["2026-10"])
    initial_balance: float = Field(default=0.0, ge=0.0, description="Saldo inicial real en USDT")
    actual_final_balance: float | None = Field(default=None, ge=0.0, description="Saldo final real en USDT (Snapshot)")
    asset: str = Field(default="USDT", description="Activo cripto principal")
    cost_method: str = Field(default="FIFO", description="Método de costeo: FIFO o AVG")


class FiscalReconciliationResponse(BaseModel):
    period: str
    initial_balance: float
    inflows_deposits: float = 0.0
    inflows_p2p_buys: float
    total_inflows: float
    outflows_withdrawals: float = 0.0
    outflows_p2p_sells: float
    total_outflows: float
    volume_operated: float
    volume_operated_ves: float = 0.0
    total_fees: float
    total_fees_ves: float = 0.0
    calculated_final_balance: float
    actual_final_balance: float
    discrepancy: float
    gross_revenue_ves: float
    acquisition_cost_ves: float
    net_profit_ves: float
    net_profit_usd: float
    status: str
    orders_count: int
    message: str
    bcv_rate: float
    cost_method: str = "FIFO"
    bank_fees_ves: float = 0.0
    exchange_fees_ves: float = 0.0
    unique_counterparties: int = 0
    inventory_warnings: list[str] = Field(default_factory=list)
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


def _to_fiscal_response(res: FiscalReconciliationResult, bcv_val: float) -> FiscalReconciliationResponse:
    return FiscalReconciliationResponse(
        period=res.period,
        initial_balance=res.initial_balance,
        inflows_deposits=res.inflows_deposits,
        inflows_p2p_buys=res.inflows_p2p_buys,
        total_inflows=res.total_inflows,
        outflows_withdrawals=res.outflows_withdrawals,
        outflows_p2p_sells=res.outflows_p2p_sells,
        total_outflows=res.total_outflows,
        volume_operated=res.volume_operated,
        volume_operated_ves=res.volume_operated_ves,
        total_fees=res.total_fees,
        total_fees_ves=res.total_fees_ves,
        calculated_final_balance=res.calculated_final_balance,
        actual_final_balance=res.actual_final_balance,
        discrepancy=res.discrepancy,
        gross_revenue_ves=res.gross_revenue_ves,
        acquisition_cost_ves=res.acquisition_cost_ves,
        net_profit_ves=res.net_profit_ves,
        net_profit_usd=res.net_profit_usd,
        status=res.status,
        orders_count=res.orders_count,
        message=res.message,
        bcv_rate=bcv_val,
        cost_method=res.cost_method,
        bank_fees_ves=res.bank_fees_ves,
        exchange_fees_ves=res.exchange_fees_ves,
        unique_counterparties=res.unique_counterparties,
        inventory_warnings=res.inventory_warnings,
        taxpayer_type=res.taxpayer_type,
        form_code=res.form_code,
        estimated_islr_ves=res.estimated_islr_ves,
        tcmv_rate_ves=res.tcmv_rate_ves,
        avg_unit_price=res.avg_unit_price,
        q1_gross_revenue_ves=res.q1_gross_revenue_ves,
        q1_advance_1pct_ves=res.q1_advance_1pct_ves,
        q2_gross_revenue_ves=res.q2_gross_revenue_ves,
        q2_advance_1pct_ves=res.q2_advance_1pct_ves,
        igtf_taxable_usdt=res.igtf_taxable_usdt,
        igtf_3pct_estimated_ves=res.igtf_3pct_estimated_ves,
        fee_valuation_policy=res.fee_valuation_policy,
        ledger_cost_drift_ves=res.ledger_cost_drift_ves,
        ledger_drift_warning=res.ledger_drift_warning,
        spe_advance_applicable=res.spe_advance_applicable,
        effective_q1_advance_1pct_ves=res.effective_q1_advance_1pct_ves,
        effective_q2_advance_1pct_ves=res.effective_q2_advance_1pct_ves,
        net_margin_pct=res.net_margin_pct,
        spe_advance_exceeds_margin=res.spe_advance_exceeds_margin,
        spe_regime_warning=res.spe_regime_warning,
        deductible_fees_ves=res.deductible_fees_ves,
        informative_cost_fees_ves=res.informative_cost_fees_ves,
        igtf_unvalued_count=res.igtf_unvalued_count,
        buy_exchange_fees_ves=res.buy_exchange_fees_ves,
        sell_exchange_fees_ves=res.sell_exchange_fees_ves,
        reconciled_orders_count=res.reconciled_orders_count,
        unreconciled_orders_count=res.unreconciled_orders_count,
        reconciled_buy_orders_count=res.reconciled_buy_orders_count,
        unreconciled_buy_orders_count=res.unreconciled_buy_orders_count,
        gross_peps_profit_ves=res.gross_peps_profit_ves,
        deductibles_ves=res.deductibles_ves,
        uncovered_usdt=res.uncovered_usdt,
        has_missing_cost_basis=res.has_missing_cost_basis,
        gross_operating_profit_usdt=res.gross_operating_profit_usdt,
        net_operating_profit_usdt=res.net_operating_profit_usdt,
        binance_fees_usdt=res.binance_fees_usdt,
        pending_classification_count=res.pending_classification_count,
        direct_income_ves=res.direct_income_ves,
        operating_expenses_ves=res.operating_expenses_ves,
        non_deductible_penalties_ves=getattr(res, "non_deductible_penalties_ves", 0.0),
        uncovered_date_from=getattr(res, "uncovered_date_from", None),
        uncovered_date_to=getattr(res, "uncovered_date_to", None),
        uncovered_orders_count=getattr(res, "uncovered_orders_count", 0),
        pending_deposits_count=getattr(res, "pending_deposits_count", 0),
        pending_deposits_crypto=getattr(res, "pending_deposits_crypto", 0.0),
        pending_withdrawals_count=getattr(res, "pending_withdrawals_count", 0),
        pending_withdrawals_crypto=getattr(res, "pending_withdrawals_crypto", 0.0),
        convert_shortfall_count=getattr(res, "convert_shortfall_count", 0),
        convert_shortfall_crypto=getattr(res, "convert_shortfall_crypto", 0.0),
        needs_csv_over_180d=getattr(res, "needs_csv_over_180d", False),
        aged_peps_lots_warning=getattr(res, "aged_peps_lots_warning", False),
        max_consumed_lot_age_days=getattr(res, "max_consumed_lot_age_days", 0.0),
        avg_consumed_lot_age_days=getattr(res, "avg_consumed_lot_age_days", 0.0),
        aged_lots_pct=getattr(res, "aged_lots_pct", 0.0),
        has_period_operating_ref=getattr(res, "has_period_operating_ref", False),
        period_operating_margin_ves=getattr(res, "period_operating_margin_ves", 0.0),
        period_operating_margin_pct=getattr(res, "period_operating_margin_pct", 0.0),
        period_buy_avg_price=getattr(res, "period_buy_avg_price", 0.0),
        period_sell_avg_price=getattr(res, "period_sell_avg_price", 0.0),
    )


@router.get("/summary", response_model=FiscalReconciliationResponse)
def get_fiscal_summary(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    period: str = Query(default=datetime.now(UTC).strftime("%Y-%m"), description="Período en formato YYYY-MM"),
    initial_balance: float | None = Query(default=None),
    actual_final_balance: float | None = Query(default=None),
    cost_method: str = Query(default="FIFO", description="Método de costeo fiscal: FIFO o AVG"),
    date_from: str | None = Query(default=None, description="Fecha inicio YYYY-MM-DD (Hora VET UTC-4)"),
    date_to: str | None = Query(default=None, description="Fecha fin YYYY-MM-DD (Hora VET UTC-4)"),
    payment_method: str | None = Query(default=None, max_length=64, description="Filtro por banco o método de pago"),
    trade_type: str | None = Query(default=None, pattern="^(BUY|SELL)$"),
    all_time: bool = Query(default=False, description="Si es True y no hay fechas, reconcilia todo el historial"),
    min_amount: float | None = Query(default=None, ge=0.0, description="Monto mínimo en USDT"),
    max_amount: float | None = Query(default=None, ge=0.0, description="Monto máximo en USDT"),
    search: str | None = Query(default=None, max_length=120, description="Búsqueda por orden, contraparte o método"),
    order_status: str | None = Query(default=None, description="Estado de orden (COMPLETED, CANCELLED)"),
    asset: str = Query(default="ALL", description="Criptoactivo a auditar (ALL, USDT, USDC, BTC)"),
) -> FiscalReconciliationResponse:
    """Calcula y retorna la ecuación contable de 6 piezas para auditoría fiscal P2P del operador."""
    try:
        start_dt, end_dt = parse_vet_date_bounds(date_from, date_to)
    except ValueError as date_err:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(date_err),
        ) from date_err

    try:
        uid = int(current_user.id) if current_user and current_user.id is not None else None
        eff_asset = (asset or "ALL").strip().upper() or "ALL"
        fp = _fiscal_db_fingerprint(db, uid)
        cache_key = (
            id(db.get_bind()),
            uid,
            period,
            round(float(initial_balance), 6) if initial_balance is not None else None,
            round(float(actual_final_balance), 6) if actual_final_balance is not None else None,
            (cost_method or "FIFO").strip().upper(),
            date_from or "",
            date_to or "",
            (payment_method or "").strip(),
            (trade_type or "").strip().upper(),
            bool(all_time),
            float(min_amount) if min_amount is not None else None,
            float(max_amount) if max_amount is not None else None,
            (search or "").strip(),
            (order_status or "").strip().upper(),
            eff_asset,
            fp,
        )
        now_mono = time.monotonic()
        with _FISCAL_SUMMARY_CACHE_LOCK:
            cached = _FISCAL_SUMMARY_CACHE.get(cache_key)
            if cached is not None and (now_mono - cached[0]) < _FISCAL_SUMMARY_CACHE_TTL_SEC:
                return cached[1]
        bcv_svc = BCVService()
        reconciler = FiscalReconciler(db_session=db, bcv_service=bcv_svc, user_id=uid)
        from decimal import ROUND_HALF_EVEN, Decimal

        from src.reporting.period_continuity import resolve_period_opening
        from src.reporting.tax_engine import TaxLot

        has_custom_slice = bool(
            all_time
            or start_dt is not None
            or end_dt is not None
            or (payment_method and payment_method.strip())
            or (trade_type and trade_type.strip())
            or min_amount is not None
            or max_amount is not None
            or (search and search.strip())
        )
        resolved_opening = None
        if not has_custom_slice and "-" in period:
            try:
                p_year_s, p_month_s = period.split("-", 1)
                resolved_opening = resolve_period_opening(
                    db,
                    current_user,
                    int(p_year_s),
                    int(p_month_s),
                    cost_method=cost_method,
                )
            except (ValueError, TypeError):
                resolved_opening = None

        cutoff_dt = resolved_opening.cutoff_start_date if resolved_opening is not None else None

        eff_init_lots: list[TaxLot] | None = None
        if isinstance(initial_balance, (int, float)) and float(initial_balance) > 0.0:
            eff_initial_balance: float | None = float(initial_balance)
            if resolved_opening is not None and abs(float(initial_balance) - float(resolved_opening.initial_usdt)) <= 1e-4:
                eff_init_lots = resolved_opening.initial_lots
        elif resolved_opening is not None and float(resolved_opening.initial_usdt or 0.0) > 0.0:
            eff_initial_balance = float(resolved_opening.initial_usdt)
            eff_init_lots = resolved_opening.initial_lots
        elif initial_balance is not None:
            eff_initial_balance = float(initial_balance)
        else:
            eff_initial_balance = 0.0

        eff_init_bcv: float | None = None
        eff_init_cost_ves: float | None = None
        raw_cost_ves = (
            float(resolved_opening.initial_usdt_cost_ves or 0.0)
            if resolved_opening is not None
            else 0.0
        )
        if raw_cost_ves > 0.0 and eff_initial_balance and eff_initial_balance > 0.0:
            cost_ves_dec = Decimal(str(raw_cost_ves)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_EVEN
            )
            if cost_ves_dec > Decimal("0.00"):
                eff_init_cost_ves = float(cost_ves_dec)
                eff_init_bcv = float(cost_ves_dec / Decimal(str(eff_initial_balance)))

        eff_asset = (asset or "ALL").strip().upper() or "ALL"
        res = reconciler.reconcile_period(
            period=period,
            initial_balance=eff_initial_balance,
            initial_bcv_rate=eff_init_bcv,
            initial_usdt_cost_ves=eff_init_cost_ves,
            actual_final_balance=actual_final_balance,
            asset=eff_asset,
            cost_method=cost_method,
            cutoff_start_date=cutoff_dt,
            date_from_dt=start_dt,
            date_to_dt=end_dt,
            payment_method_filter=payment_method,
            trade_type_filter=trade_type,
            all_time=all_time,
            min_amount=min_amount,
            max_amount=max_amount,
            search=search,
            order_status=order_status,
            initial_lots_override=eff_init_lots,
        )
        from src.reporting.bcv_history_service import BCVHistoryService

        bcv_hist_meta = BCVHistoryService(
            db,
            bcv_live_service=bcv_svc,
            auto_commit=False,
        ).get_or_fetch_current_rates(force_refresh=False)
        bcv_val = (
            float(bcv_hist_meta.get("usd") or 0.0)
            or float(getattr(res, "bcv_rate", 0.0) or 0.0)
            or float(getattr(res, "tcmv_rate_ves", 0.0) or 0.0)
            or (bcv_svc.fetch_cached_current_rate() or 0.0)
        )
        resp = _to_fiscal_response(res, bcv_val)
        with _FISCAL_SUMMARY_CACHE_LOCK:
            if len(_FISCAL_SUMMARY_CACHE) >= _FISCAL_SUMMARY_CACHE_MAX_ITEMS:
                oldest_k = min(_FISCAL_SUMMARY_CACHE.items(), key=lambda kv: kv[1][0])[0]
                _FISCAL_SUMMARY_CACHE.pop(oldest_k, None)
            _FISCAL_SUMMARY_CACHE[cache_key] = (time.monotonic(), resp)
        return resp
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )
    except (SQLAlchemyError, TypeError, KeyError, OSError) as err:
        logger.error("Fallo durante el cálculo fiscal de 6 piezas: %s", err)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error interno procesando la conciliación contable de 6 piezas.",
        )


@router.post("/reconcile", response_model=FiscalReconciliationResponse)
def execute_fiscal_reconciliation(
    req: FiscalReconciliationRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> FiscalReconciliationResponse:
    """Ejecuta y persiste la reconciliación patrimonial del período especificado para el operador."""
    try:
        uid = int(current_user.id) if current_user and current_user.id is not None else None
        bcv_svc = BCVService()
        reconciler = FiscalReconciler(db_session=db, bcv_service=bcv_svc, user_id=uid)
        cfg_q = db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.period == req.period)
        if uid is not None:
            cfg_q = cfg_q.filter(AccountingPeriodBalance.user_id == uid)
        cfg_row = cfg_q.first()
        cutoff_dt = cfg_row.cutoff_start_date if cfg_row is not None else None
        res = reconciler.reconcile_period(
            period=req.period,
            initial_balance=req.initial_balance,
            actual_final_balance=req.actual_final_balance,
            asset=req.asset,
            cost_method=req.cost_method,
            cutoff_start_date=cutoff_dt,  # type: ignore[arg-type]
        )
        reconciler.save_snapshot(res)
        from src.reporting.bcv_history_service import BCVHistoryService

        bcv_hist_meta = BCVHistoryService(
            db,
            bcv_live_service=bcv_svc,
            auto_commit=False,
        ).get_or_fetch_current_rates(force_refresh=False)
        bcv_val = float(bcv_hist_meta.get("usd") or 0.0) or (bcv_svc.fetch_cached_current_rate() or 0.0)
        invalidate_fiscal_summary_cache(uid)
        return _to_fiscal_response(res, bcv_val)
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(val_err),
        )
    except (SQLAlchemyError, TypeError, KeyError, OSError) as err:
        logger.error("Error persistiendo reconciliación fiscal: %s", err)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error en la persistencia del cierre contable.",
        )


@router.get("/snapshot")
def get_fiscal_snapshot(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    period: str = Query(default=datetime.now(UTC).strftime("%Y-%m"), description="Período en formato YYYY-MM"),
) -> dict[str, Any]:
    """Consulta si un período mensual ya fue cerrado y sellado en la base de datos por el operador."""
    from src.data.repositories import FiscalSnapshotRepository

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    snap_repo = FiscalSnapshotRepository(db, user_id=uid)
    snap = snap_repo.get_by_period(period, user_id=uid)
    if not snap:
        return {"period": period, "is_closed": False, "snapshot": None}

    return {
        "period": period,
        "is_closed": True,
        "snapshot": {
            "period": snap.period,
            "initial_balance": float(snap.initial_balance),
            "calculated_final_balance": float(snap.calculated_final_balance),
            "actual_final_balance": float(snap.actual_final_balance),
            "discrepancy": float(snap.discrepancy),
            "total_fees": float(snap.total_fees),
            "net_profit_ves": float(snap.net_profit_ves),
            "net_profit_usd": float(snap.net_profit_usd),
            "status": snap.status,
            "created_at": snap.created_at.isoformat() if snap.created_at else None,
        },
    }


class OrdersAuditRowResponse(BaseModel):
    seq: int
    event_kind: str
    reference: str
    timestamp_vet: str
    date_vet: str
    asset: str
    counterparty: str
    payment_method: str
    bcv_rate: float
    fifo_qty_before: float
    fifo_cost_before_ves: float
    delta_qty: float
    delta_cost_ves: float
    unit_price_ves: float
    effective_unit_price_ves: float
    fifo_qty_after: float
    fifo_cost_after_ves: float
    order_revenue_ves: float
    order_peps_cost_ves: float
    order_gross_peps_ves: float
    uncovered_crypto: float
    max_lot_age_days: float
    fee_binance_crypto: float
    fee_binance_deductible_ves: float
    fee_binance_buy_info_ves: float
    fee_bank_ves: float
    bank_reconciled: bool
    cum_gross_peps_ves: float
    cum_fee_binance_crypto: float
    cum_fee_binance_deductible_ves: float
    cum_fee_bank_ves: float
    cum_deductible_fees_ves: float
    cum_fee_binance_buy_info_ves: float
    cum_net_profit_ves: float
    audit_status: str


class OrdersAuditSummaryResponse(BaseModel):
    period_scope: str
    cost_method: str
    total_items: int
    total_orders_in_scope: int
    total_movements_in_scope: int
    scoped_gross_peps_ves: float
    scoped_fee_binance_deductible_ves: float
    scoped_fee_bank_orders_ves: float
    scoped_unlinked_bank_fees_ves: float
    scoped_deductible_fees_ves: float
    scoped_fee_binance_buy_info_ves: float
    scoped_net_profit_ves: float
    scoped_binance_fees_crypto: float
    scoped_uncovered_crypto: float
    closing_fifo_qty: float
    closing_fifo_cost_ves: float


class OrdersAuditResponse(BaseModel):
    summary: OrdersAuditSummaryResponse
    page: int
    page_size: int
    total_filtered: int
    total_pages: int
    items: list[OrdersAuditRowResponse]


@router.get("/orders-audit", response_model=OrdersAuditResponse)
def get_orders_calculation_audit(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    period: str = Query(default=datetime.now(UTC).strftime("%Y-%m")),
    cost_method: str = Query(default="FIFO"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    payment_method: str | None = Query(default=None, max_length=64),
    trade_type: str | None = Query(default=None, pattern="^(BUY|SELL)$"),
    all_time: bool = Query(default=False),
    min_amount: float | None = Query(default=None, ge=0.0),
    max_amount: float | None = Query(default=None, ge=0.0),
    search: str | None = Query(default=None, max_length=120),
    order_status: str | None = Query(default=None),
    asset: str = Query(default="ALL"),
    event_kind: str = Query(default="ALL"),
    audit_status: str = Query(default="ALL"),
    audit_query: str | None = Query(default=None, max_length=120),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=10, le=500),
) -> OrdersAuditResponse:
    """Auditor cronológico PEPS/AVG fila por fila con saldo FIFO previo/delta/posterior y acumulado de comisiones."""
    from src.reporting.orders_audit import build_orders_calculation_audit

    try:
        start_dt, end_dt = parse_vet_date_bounds(date_from, date_to)
    except ValueError as date_err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(date_err)) from date_err

    summary, rows, total_filtered, total_pages = build_orders_calculation_audit(
        db,
        current_user,
        period=period,
        all_time=all_time,
        cost_method=cost_method,
        date_from_dt=start_dt,
        date_to_dt=end_dt,
        payment_method_filter=payment_method,
        trade_type_filter=trade_type,
        min_amount=min_amount,
        max_amount=max_amount,
        search=search,
        order_status=order_status,
        asset=asset,
        event_kind_filter=event_kind,
        audit_status_filter=audit_status,
        audit_query=audit_query,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
        paginate=True,
    )
    return OrdersAuditResponse(
        summary=OrdersAuditSummaryResponse(**summary.__dict__),
        page=page,
        page_size=page_size,
        total_filtered=total_filtered,
        total_pages=total_pages,
        items=[OrdersAuditRowResponse(**r) for r in rows],
    )


@router.get("/orders-audit/csv")
def export_orders_calculation_audit_csv(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    period: str = Query(default=datetime.now(UTC).strftime("%Y-%m")),
    cost_method: str = Query(default="FIFO"),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    payment_method: str | None = Query(default=None, max_length=64),
    trade_type: str | None = Query(default=None, pattern="^(BUY|SELL)$"),
    all_time: bool = Query(default=False),
    min_amount: float | None = Query(default=None, ge=0.0),
    max_amount: float | None = Query(default=None, ge=0.0),
    search: str | None = Query(default=None, max_length=120),
    order_status: str | None = Query(default=None),
    asset: str = Query(default="ALL"),
    event_kind: str = Query(default="ALL"),
    audit_status: str = Query(default="ALL"),
    audit_query: str | None = Query(default=None, max_length=120),
    sort_order: str = Query(default="asc", pattern="^(asc|desc)$"),
) -> Response:
    """Exporta la tabla completa del auditor PEPS/FIFO y acumulado de comisiones en CSV (VET / es_VE)."""
    from src.reporting.orders_audit import build_orders_calculation_audit, format_orders_audit_csv

    try:
        start_dt, end_dt = parse_vet_date_bounds(date_from, date_to)
    except ValueError as date_err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(date_err)) from date_err

    _, rows, _, _ = build_orders_calculation_audit(
        db,
        current_user,
        period=period,
        all_time=all_time,
        cost_method=cost_method,
        date_from_dt=start_dt,
        date_to_dt=end_dt,
        payment_method_filter=payment_method,
        trade_type_filter=trade_type,
        min_amount=min_amount,
        max_amount=max_amount,
        search=search,
        order_status=order_status,
        asset=asset,
        event_kind_filter=event_kind,
        audit_status_filter=audit_status,
        audit_query=audit_query,
        sort_order=sort_order,
        paginate=False,
    )
    csv_bytes = format_orders_audit_csv(rows)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="auditoria_peps_comisiones_ordenes.csv"',
            "Content-Type": "text/csv; charset=utf-8",
        },
    )
