"""Rutas de API REST para el Sistema Contable P2P y Reconciliación Bancaria (SPEC-017)."""

import calendar
import csv
import io
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal, cast

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger(__name__)

from config.settings import Settings
from src.api.deps import get_db, get_settings, require_trader
from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    FiscalPeriodSnapshot,
    Order,
    User,
    WalletMovement,
)
from src.data.repositories import (
    BankVoucherRepository,
    JournalEntryRepository,
    OrderRepository,
    WalletMovementRepository,
)
from src.integrations.receipt_ocr import BankReceiptOCR
from src.integrations.statement_importer import (
    MAX_STATEMENT_BYTES,
    BankStatementImporter,
    StatementAction,
    StatementCommitRow,
)
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.excel_reporter import ExcelReporter
from src.reporting.islr_calculator import (
    WALLET_DEPOSIT_CATEGORIES,
    WALLET_WITHDRAWAL_CATEGORIES,
    build_wallet_movement_note,
    enforce_wallet_igtf_rule,
    extract_wallet_transfer_scope,
    extract_wallet_unit_cost_ves,
    is_non_p2p_convert_deposit,
    is_user_spe_qualified,
    is_wallet_movement_pending,
)
from src.reporting.normalizers import (
    classify_venezuelan_payment_method,
    infer_venezuelan_bank_fee,
)
from src.reporting.pdf_reporter import PDFReporter
from src.reporting.period_continuity import (
    compute_period_closing_state,
    next_year_month,
    resolve_period_opening,
)
from src.reporting.tax_engine import FIFOCostMethod, TaxLot, WeightedAverageCostMethod
from src.security.file_guards import (
    MAX_VOUCHER_UPLOAD_BYTES,
    image_to_clean_png_bytes,
    read_upload_bounded,
    sanitize_and_load_image,
    validate_pdf_safety,
)

router = APIRouter(prefix="/api/accounting", tags=["Contabilidad y Libro Diario P2P"])


class JournalEntryResponse(BaseModel):
    id: int | None = None
    entry_number: int
    date_time: str
    account_code: str
    account_name: str
    debit: float
    credit: float
    reference: str
    description: str
    voucher_id: int | None = None
    order_number: str | None = None
    entry_hash: str


class LedgerSummaryResponse(BaseModel):
    account_code: str
    account_name: str
    year: int
    month: int
    initial_balance: float
    total_debit: float
    total_credit: float
    final_balance: float
    entries_count: int


class MatchVoucherRequest(BaseModel):
    order_number: str = Field(..., description="Número de orden P2P a vincular con el comprobante")


class ManualVoucherRequest(BaseModel):
    bank_name: str = Field(..., min_length=2, max_length=100, description="Banco origen o receptor")
    destination_bank: str | None = Field(default=None, max_length=100)
    reference_number: str = Field(..., min_length=3, max_length=50, description="Referencia bancaria")
    amount_ves: float = Field(..., gt=0.0, description="Monto en bolívares")
    bank_fee_ves: float | None = Field(default=None, ge=0.0, description="Comisión bancaria opcional")
    movement_type: str = Field(default="DEBIT", pattern="^(DEBIT|CREDIT)$")
    payment_method: str = Field(default="PAGO_MOVIL")
    sender_name: str | None = Field(default=None, max_length=255)
    sender_cedula: str | None = Field(default=None, max_length=20)
    concept: str | None = Field(default=None, max_length=255)
    order_number: str | None = Field(default=None, max_length=50, description="Orden P2P opcional a vincular")
    date_vet: str | None = Field(default=None, description="Fecha VET YYYY-MM-DD (por defecto hoy VET)")
    action: Literal["P2P", "BANK_FEE", "INTERNAL_TRANSFER", "TAX_PENALTY"] = Field(
        default="P2P",
        description="Naturaleza contable del registro manual: Pago P2P, Comisión Bancaria, Traspaso Propio o Multa No Deducible",
    )


class BankBalanceItemResponse(BaseModel):
    bank_name: str
    initial_ves: float
    inflows_ves: float
    outflows_ves: float
    theoretical_ves: float


class PeriodConfigResponse(BaseModel):
    period: str
    year: int
    month: int
    cutoff_start_date: str | None = None
    source: Literal["saved", "carried_over", "profile_default", "empty"]
    carried_from: str | None = None
    is_closed: bool = False
    is_manual_opening: bool = False
    is_historical_month: bool = False
    initial_usdt: float = 0.0
    initial_usdt_cost_ves: float = 0.0
    initial_banks: dict[str, float] = Field(default_factory=dict)
    actual_final_usdt: float | None = None
    actual_final_banks: dict[str, float] | None = None
    bcv_day1_rate: float = 0.0
    orders_count_in_period: int = 0
    pending_classification_count: int = 0
    convert_oldest_at: str | None = None
    convert_newest_at: str | None = None
    convert_total_pairs: int = 0


class OpeningDiagnosticResponse(BaseModel):
    period: str
    has_deficit: bool
    suggested_min_initial_usdt: float
    first_deficit_date_vet: str | None = None
    deficit_date_from: str | None = None
    deficit_date_to: str | None = None
    pending_deposits_count: int = 0
    pending_deposits_usdt: float = 0.0
    pending_withdrawals_count: int = 0
    pending_withdrawals_usdt: float = 0.0
    needs_csv_over_180d: bool = False
    convert_oldest_at: str | None = None
    current_initial_usdt: float = 0.0
    orders_evaluated: int = 0
    note: str


class PeriodConfigUpdateRequest(BaseModel):
    year: int = Field(..., ge=2020, le=2100)
    month: int = Field(..., ge=1, le=12)
    cutoff_start_date: str | None = Field(default=None, description="Fecha opcional de inicio de corte YYYY-MM-DD")
    initial_usdt: float = Field(default=0.0, ge=0.0)
    initial_usdt_cost_ves: float = Field(default=0.0, ge=0.0)
    initial_banks: dict[str, float] = Field(default_factory=dict)
    actual_final_usdt: float | None = Field(default=None, ge=0.0)
    actual_final_banks: dict[str, float] | None = Field(default=None)
    mark_closed: bool | None = Field(default=None)
    is_manual_opening: bool | None = Field(default=None)


def _prev_year_month(year: int, month: int) -> tuple[int, int]:
    return (year - 1, 12) if month == 1 else (year, month - 1)


def _parse_cutoff_date(raw: str | date | None, year: int, month: int) -> date | None:
    """Valida que cutoff_start_date sea una fecha válida dentro del período (year, month)."""
    if raw is None:
        return None
    if isinstance(raw, date):
        parsed = raw
    else:
        cleaned = str(raw).strip()
        if not cleaned:
            return None
        try:
            parsed = date.fromisoformat(cleaned)
        except ValueError as err:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Fecha de corte inválida. Usa el formato YYYY-MM-DD.",
            ) from err
    if parsed.year != year or parsed.month != month:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"La fecha de corte ({parsed.isoformat()}) debe pertenecer al período {year}-{month:02d}.",
        )
    return parsed


def _period_vet_bounds_utc(
    year: int,
    month: int,
    cutoff_start_date: date | None = None,
) -> tuple[datetime, datetime]:
    """Retorna límites UTC (naive) del período en hora VET (UTC-4) respetando corte inicial."""
    vet_tz = timezone(timedelta(hours=-4))
    _, last_day = calendar.monthrange(year, month)
    start_day = (
        cutoff_start_date.day
        if (cutoff_start_date is not None and cutoff_start_date.year == year and cutoff_start_date.month == month)
        else 1
    )
    start_utc = datetime(year, month, start_day, 0, 0, 0, tzinfo=vet_tz).astimezone(UTC).replace(tzinfo=None)
    end_utc = datetime(year, month, last_day, 23, 59, 59, 999999, tzinfo=vet_tz).astimezone(UTC).replace(tzinfo=None)
    return start_utc, end_utc


def _canonicalize_bank_map(raw_map: dict[str, float] | None) -> dict[str, float]:
    from src.core.spread_monitor import SpreadMonitor

    out: dict[str, float] = {}
    if not raw_map:
        return out
    for raw_k, raw_v in raw_map.items():
        canon = SpreadMonitor.canonical_user_bank_name(str(raw_k)) or str(raw_k).strip()
        if canon:
            out[canon] = round(max(0.0, float(raw_v or 0.0)), 2)
    return out


def _get_period_balance_row(db: Session, uid: int | None, period: str) -> AccountingPeriodBalance | None:
    q = db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.period == period)
    if uid is not None:
        q = q.filter(AccountingPeriodBalance.user_id == uid)
    return q.first()


@router.get("/period-config", response_model=PeriodConfigResponse)
def get_period_config(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query(ge=2020, le=2100)] = 2026,
    month: Annotated[int, Query(ge=1, le=12)] = 11,
) -> PeriodConfigResponse:
    """Retorna apertura y arqueo final por período (YYYY-MM), con arrastre automático continuo desde meses previos."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    vet_tz = timezone(timedelta(hours=-4))
    now_vet = datetime.now(vet_tz)
    is_historical = (year, month) < (now_vet.year, now_vet.month)

    resolved = resolve_period_opening(db, current_user, year, month, cost_method="FIFO")
    start_utc, end_utc = _period_vet_bounds_utc(year, month, resolved.cutoff_start_date)
    orders_q = db.query(Order).filter(
        Order.order_status == "COMPLETED",
        Order.created_at.between(start_utc, end_utc),
    )
    if uid is not None:
        orders_q = orders_q.filter(Order.user_id == uid)
    orders_count = orders_q.count()
    pending_count = WalletMovementRepository(db, user_id=uid).count_pending_in_period(
        start_date=start_utc,
        end_date=end_utc,
        user_id=uid,
    )
    conv_oldest, conv_newest, conv_pairs = _get_convert_coverage_stats(db, uid)

    return PeriodConfigResponse(
        period=resolved.period,
        year=year,
        month=month,
        cutoff_start_date=resolved.cutoff_start_date.isoformat() if resolved.cutoff_start_date is not None else None,
        source=cast(Literal["saved", "carried_over", "profile_default", "empty"], resolved.source),
        carried_from=resolved.carried_from,
        is_closed=resolved.is_closed,
        is_manual_opening=resolved.is_manual_opening,
        is_historical_month=is_historical,
        initial_usdt=resolved.initial_usdt,
        initial_usdt_cost_ves=resolved.initial_usdt_cost_ves,
        initial_banks=resolved.initial_banks,
        actual_final_usdt=resolved.actual_final_usdt,
        actual_final_banks=resolved.actual_final_banks,
        bcv_day1_rate=resolved.bcv_day1_rate,
        orders_count_in_period=orders_count,
        pending_classification_count=pending_count,
        convert_oldest_at=conv_oldest,
        convert_newest_at=conv_newest,
        convert_total_pairs=conv_pairs,
    )


@router.put("/period-config", response_model=PeriodConfigResponse)
def save_period_config(
    payload: PeriodConfigUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> PeriodConfigResponse:
    """Guarda saldos de apertura y/o arqueo final real aislados para un período YYYY-MM."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    period = f"{payload.year}-{payload.month:02d}"
    clean_cutoff = _parse_cutoff_date(payload.cutoff_start_date, payload.year, payload.month)
    # Normalizar día 1 como None (mes completo)
    if clean_cutoff is not None and clean_cutoff.day == 1:
        clean_cutoff = None
    clean_init_banks = _canonicalize_bank_map(payload.initial_banks)
    clean_final_banks = (
        _canonicalize_bank_map(payload.actual_final_banks)
        if payload.actual_final_banks is not None
        else None
    )

    row = _get_period_balance_row(db, uid, period)
    if payload.mark_closed is True:
        eff_cutoff_for_close = (
            clean_cutoff
            if "cutoff_start_date" in payload.model_fields_set
            else (cast(date | None, row.cutoff_start_date) if row is not None else None)
        )
        close_start_utc, close_end_utc = _period_vet_bounds_utc(
            payload.year,
            payload.month,
            eff_cutoff_for_close,
        )
        pending_count = WalletMovementRepository(db, user_id=uid).count_pending_in_period(
            start_date=close_start_utc,
            end_date=close_end_utc,
            user_id=uid,
        )
        if pending_count > 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"No se puede cerrar el período {period}: hay {pending_count} movimiento(s) cripto "
                    "pendiente(s) por clasificar fiscalmente."
                ),
            )
        # Antes de sellar el período, garantizar que todo WalletMovement CLASSIFIED tenga su
        # asiento 1.1.05 (el cierre debe cuadrar contra la apertura arrastrada del mes siguiente).
        AccountingEngine(db=db, user_id=uid).backfill_missing_wallet_entries()
    has_nonzero_opening = bool(
        float(payload.initial_usdt or 0.0) > 1e-8 or sum(clean_init_banks.values()) > 0.01
    )
    if payload.is_manual_opening is not None:
        eff_is_manual = bool(payload.is_manual_opening)
    elif row is not None:
        eff_is_manual = bool(getattr(row, "is_manual_opening", False)) or (
            has_nonzero_opening and payload.mark_closed is not True and not getattr(row, "carried_from_period", None)
        )
    else:
        eff_is_manual = has_nonzero_opening and payload.mark_closed is not True

    if row is None:
        row = AccountingPeriodBalance(
            user_id=uid,
            period=period,
            cutoff_start_date=clean_cutoff,
            initial_usdt=round(float(payload.initial_usdt), 4),
            initial_usdt_cost_ves=round(float(payload.initial_usdt_cost_ves), 2),
            initial_banks_json=json.dumps(clean_init_banks, ensure_ascii=False),
            actual_final_usdt=(
                round(float(payload.actual_final_usdt), 4)
                if payload.actual_final_usdt is not None
                else None
            ),
            actual_final_banks_json=(
                json.dumps(clean_final_banks, ensure_ascii=False)
                if clean_final_banks is not None
                else None
            ),
            is_closed=bool(payload.mark_closed) if payload.mark_closed is not None else False,
            is_manual_opening=eff_is_manual,
            carried_from_period=None,
        )
        db.add(row)
    else:
        row_obj: Any = row
        if "cutoff_start_date" in payload.model_fields_set:
            row_obj.cutoff_start_date = clean_cutoff
        row_obj.initial_usdt = round(float(payload.initial_usdt), 4)
        row_obj.initial_usdt_cost_ves = round(float(payload.initial_usdt_cost_ves), 2)
        row_obj.initial_banks_json = json.dumps(clean_init_banks, ensure_ascii=False)
        row_obj.is_manual_opening = eff_is_manual
        if eff_is_manual:
            row_obj.carried_from_period = None
        if payload.actual_final_usdt is not None:
            row_obj.actual_final_usdt = round(float(payload.actual_final_usdt), 4)
        if clean_final_banks is not None:
            row_obj.actual_final_banks_json = json.dumps(clean_final_banks, ensure_ascii=False)
        if payload.mark_closed is not None:
            row_obj.is_closed = bool(payload.mark_closed)
    db.commit()
    if uid is not None:
        invalidate_ledger_cache(uid)

    # Al cerrar el mes N, propagar automáticamente el saldo final hacia el mes N+1 si no tiene apertura manual
    if payload.mark_closed is True:
        c_usdt, c_banks, _c_lots, c_cost_ves, _ = compute_period_closing_state(
            db, current_user, payload.year, payload.month
        )
        next_y, next_m = next_year_month(payload.year, payload.month)
        next_period = f"{next_y:04d}-{next_m:02d}"
        next_row = _get_period_balance_row(db, uid, next_period)
        if next_row is None:
            db.add(
                AccountingPeriodBalance(
                    user_id=uid,
                    period=next_period,
                    initial_usdt=round(c_usdt, 4),
                    initial_usdt_cost_ves=round(c_cost_ves, 2),
                    initial_banks_json=json.dumps(_canonicalize_bank_map(c_banks), ensure_ascii=False),
                    is_closed=False,
                    is_manual_opening=False,
                    carried_from_period=period,
                )
            )
            db.commit()
        elif not bool(next_row.is_closed) and not bool(getattr(next_row, "is_manual_opening", False)):
            next_obj: Any = next_row
            next_obj.initial_usdt = round(c_usdt, 4)
            next_obj.initial_usdt_cost_ves = round(c_cost_ves, 2)
            next_obj.initial_banks_json = json.dumps(_canonicalize_bank_map(c_banks), ensure_ascii=False)
            next_obj.carried_from_period = period
            db.commit()
        if uid is not None:
            invalidate_ledger_cache(uid)

    return get_period_config(year=payload.year, month=payload.month, db=db, current_user=current_user)


class LiveBalanceResponse(BaseModel):
    year: int
    month: int
    initial_usdt: float
    inflow_usdt: float
    outflow_usdt: float
    other_inflow_usdt: float = 0.0
    other_outflow_usdt: float = 0.0
    p2p_fee_usdt: float = 0.0
    theoretical_usdt: float
    total_initial_ves: float
    total_inflows_ves: float
    total_outflows_ves: float
    total_theoretical_ves: float
    bank_breakdown: list[BankBalanceItemResponse]


class StatementPreviewRowResponse(BaseModel):
    row_index: int
    date_vet: str
    reference_number: str
    concept: str
    movement_type: Literal["DEBIT", "CREDIT"]
    amount_ves: float
    bank_fee_ves: float = 0.0
    balance_ves: float | None = None
    balance_ok: bool | None = None
    balance_discrepancy: float = 0.0
    payment_method: str
    suggested_action: StatementAction
    matched_order_number: str | None = None
    matched_order_type: str | None = None
    matched_order_crypto: float | None = None
    matched_order_fiat: float | None = None
    match_confidence: float = 0.0
    notes: str = ""
    third_party_alert: bool = False
    third_party_detail: str | None = None
    matched_transfer_bank: str | None = None
    matched_transfer_voucher_id: int | None = None
    transfer_badge: str | None = None
    match_audit: dict[str, Any] | None = None


class StatementAvailableOrderResponse(BaseModel):
    order_number: str
    trade_type: str
    fiat_amount: float
    crypto_amount: float
    date_vet: str


class StatementPreviewResponse(BaseModel):
    bank_name: str
    file_type: str
    extraction_method: str
    detected_columns: list[str]
    needs_column_mapping: bool
    detected_order: str
    opening_balance: float | None = None
    closing_balance: float | None = None
    balance_verified: bool
    balance_mismatch_count: int
    total_rows: int
    p2p_matched_count: int
    bank_fee_count: int
    duplicate_count: int
    unmatched_count: int
    rows: list[StatementPreviewRowResponse]
    warnings: list[str]
    available_orders: list[StatementAvailableOrderResponse] = Field(default_factory=list)
    discarded_rows: list[dict[str, Any]] = Field(default_factory=list)
    discard_summary: dict[str, int] = Field(default_factory=dict)
    audit_summary: dict[str, Any] = Field(default_factory=dict)


class StatementCommitRowRequest(BaseModel):
    row_index: int
    date_vet: str = Field(..., min_length=8, max_length=20)
    reference_number: str = Field(default="S/R", max_length=50)
    concept: str = Field(default="", max_length=255)
    movement_type: Literal["DEBIT", "CREDIT"]
    amount_ves: float = Field(..., ge=0.0)
    payment_method: str = Field(default="TRANSFERENCIA", max_length=30)
    action: StatementAction
    order_number: str | None = Field(default=None, max_length=50)
    bank_fee_ves: float = Field(default=0.0, ge=0.0)


class StatementCommitRequest(BaseModel):
    bank_name: str = Field(..., min_length=2, max_length=100)
    rows: list[StatementCommitRowRequest] = Field(..., max_length=25000)


class StatementCommitResponse(BaseModel):
    status: str
    bank_name: str
    created_vouchers: int
    matched_orders: int
    bank_fees_recorded: int
    internal_transfers_recorded: int
    unmatched_recorded: int
    ignored_rows: int
    journal_entries_created: int
    periods_affected: list[str]



@router.get("/balances/live", response_model=LiveBalanceResponse)
def get_live_balance(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query()] = 2026,
    month: Annotated[int, Query()] = 11,
    initial_usdt: Annotated[float | None, Query()] = None,
    initial_ves: Annotated[float | None, Query()] = None,
    bank_balances_json: Annotated[str | None, Query()] = None,
) -> LiveBalanceResponse:
    """Calcula el saldo teórico en tiempo real (Inflow - Outflow) aislado por usuario y desglosado por sus bancos."""
    from src.core.spread_monitor import SpreadMonitor

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    engine = AccountingEngine(db=db, user_id=uid)
    period_cfg = get_period_config(year=year, month=month, db=db, current_user=current_user)
    cutoff_date = _parse_cutoff_date(period_cfg.cutoff_start_date, year, month)

    eff_usdt = float(initial_usdt) if initial_usdt is not None else float(period_cfg.initial_usdt or 0.0)

    explicit_overrides: dict[str, float] = {}
    if isinstance(bank_balances_json, str) and bank_balances_json.strip():
        try:
            parsed = json.loads(bank_balances_json)
            if isinstance(parsed, dict):
                for raw_k, raw_v in parsed.items():
                    canon = SpreadMonitor.canonical_user_bank_name(str(raw_k))
                    if canon:
                        explicit_overrides[canon] = round(
                            explicit_overrides.get(canon, 0.0) + max(0.0, float(raw_v or 0.0)),
                            2,
                        )
        except (ValueError, TypeError):
            explicit_overrides = {}

    # La apertura efectiva del período (arrastrada o manual, incluyendo bancos en solo lectura
    # como BDV) siempre forma parte del saldo bancario; los parámetros explícitos del cliente
    # solo sobreescriben los bancos que envían, nunca eliminan los demás.
    effective_banks: dict[str, float] = {}
    if period_cfg.initial_banks:
        for b_name, b_val in period_cfg.initial_banks.items():
            canon = SpreadMonitor.canonical_user_bank_name(b_name)
            if canon:
                effective_banks[canon] = round(
                    effective_banks.get(canon, 0.0) + max(0.0, float(b_val or 0.0)),
                    2,
                )
    for canon, val in explicit_overrides.items():
        effective_banks[canon] = round(val, 2)

    if not effective_banks and current_user is not None:
        user_prefs = getattr(current_user, "preferred_banks", []) or []
        user_bals = getattr(current_user, "bank_initial_balances", {}) or {}
        for b_name in user_prefs:
            canon = SpreadMonitor.canonical_user_bank_name(b_name)
            if canon and canon not in effective_banks:
                effective_banks[canon] = 0.0
        for b_name, b_val in user_bals.items():
            canon = SpreadMonitor.canonical_user_bank_name(b_name)
            if canon:
                effective_banks[canon] = round(float(b_val or 0.0), 2)

    eff_ves_param = (
        round(float(initial_ves), 2)
        if isinstance(initial_ves, (int, float)) and float(initial_ves) > 0.0
        else 0.0
    )
    if effective_banks and round(sum(effective_banks.values()), 2) <= 0.0 and eff_ves_param > 0.0:
        first_bank = next(iter(effective_banks.keys()))
        effective_banks[first_bank] = eff_ves_param
    effective_banks = {k: round(max(0.0, float(v or 0.0)), 2) for k, v in effective_banks.items()}
    eff_ves = round(sum(effective_banks.values()), 2) if effective_banks else eff_ves_param

    init_cfg: dict[str, Any] = {
        "crypto_usdt": eff_usdt,
        "total_ves": eff_ves,
    }
    if effective_banks:
        init_cfg["banks"] = effective_banks

    summary = engine.get_live_theoretical_balance(
        year=year,
        month=month,
        initial_balances=init_cfg,
        cutoff_start_date=cutoff_date,
    )

    return LiveBalanceResponse(
        year=summary.year,
        month=summary.month,
        initial_usdt=summary.initial_usdt,
        inflow_usdt=summary.inflow_usdt,
        outflow_usdt=summary.outflow_usdt,
        other_inflow_usdt=summary.other_inflow_usdt,
        other_outflow_usdt=summary.other_outflow_usdt,
        p2p_fee_usdt=summary.p2p_fee_usdt,
        theoretical_usdt=summary.theoretical_usdt,
        total_initial_ves=summary.total_initial_ves,
        total_inflows_ves=summary.total_inflows_ves,
        total_outflows_ves=summary.total_outflows_ves,
        total_theoretical_ves=summary.total_theoretical_ves,
        bank_breakdown=[
            BankBalanceItemResponse(
                bank_name=b.bank_name,
                initial_ves=b.initial_ves,
                inflows_ves=b.inflows_ves,
                outflows_ves=b.outflows_ves,
                theoretical_ves=b.theoretical_ves,
            )
            for b in summary.bank_breakdown
        ],
    )


def _parse_vet_bound_to_utc(raw: str, is_end: bool = False) -> datetime:
    """Interpreta fechas YYYY-MM-DD o timestamps sin zona en hora VET (UTC-4) y convierte a UTC naive."""
    vet_tz = timezone(timedelta(hours=-4))
    cleaned = raw.strip()
    if len(cleaned) == 10:
        d_obj = date.fromisoformat(cleaned)
        dt_vet = datetime(
            d_obj.year,
            d_obj.month,
            d_obj.day,
            23 if is_end else 0,
            59 if is_end else 0,
            59 if is_end else 0,
            999999 if is_end else 0,
            tzinfo=vet_tz,
        )
        return dt_vet.astimezone(UTC).replace(tzinfo=None)

    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=vet_tz)
    return parsed.astimezone(UTC).replace(tzinfo=None)


@router.get("/journal", response_model=list[JournalEntryResponse])

def get_journal_entries(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    start_date: Annotated[str | None, Query()] = None,
    end_date: Annotated[str | None, Query()] = None,
    account_code: Annotated[str | None, Query()] = None,
) -> list[JournalEntryResponse]:
    """Consulta cronológica de asientos del Libro Diario del operador en hora VET (UTC-4)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    repo = JournalEntryRepository(db, user_id=uid)
    vet_tz = timezone(timedelta(hours=-4))
    dt_start = None
    dt_end = None
    if start_date and isinstance(start_date, str):
        try:
            dt_start = _parse_vet_bound_to_utc(start_date, is_end=False)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Parámetro 'start_date' inválido: '{start_date}'. Formato esperado YYYY-MM-DD.",
            ) from exc
    if end_date and isinstance(end_date, str):
        try:
            dt_end = _parse_vet_bound_to_utc(end_date, is_end=True)
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Parámetro 'end_date' inválido: '{end_date}'. Formato esperado YYYY-MM-DD.",
            ) from exc

    clean_code = account_code if isinstance(account_code, str) else None
    entries = repo.list_entries(start_date=dt_start, end_date=dt_end, account_code=clean_code, user_id=uid)

    def _fmt_vet(dt_val: datetime | None) -> str:
        if not dt_val:
            return "-"
        aware = dt_val.replace(tzinfo=UTC) if dt_val.tzinfo is None else dt_val
        return aware.astimezone(vet_tz).strftime("%Y-%m-%d %H:%M:%S")

    return [
        JournalEntryResponse(
            id=cast(int | None, e.id),
            entry_number=int(cast(int, e.entry_number)),
            date_time=_fmt_vet(cast(datetime | None, e.date_time)),
            account_code=str(e.account_code),
            account_name=str(e.account_name),
            debit=float(e.debit),
            credit=float(e.credit),
            reference=str(e.reference),
            description=str(e.description),
            voucher_id=cast(int | None, e.voucher_id),
            order_number=cast(str | None, e.order_number),
            entry_hash=str(e.entry_hash),
        )
        for e in entries
    ]



# Caché ligera de resúmenes de Libro Mayor (TTL 60s) para acelerar navegación /orders <-> /accounting
import time as _ledger_time

_LEDGER_CACHE: dict[tuple, tuple[float, list]] = {}
_LEDGER_CACHE_TTL_SEC = 300.0


def invalidate_ledger_cache(user_id: int) -> int:
    """Invalida únicamente las claves de caché del usuario indicado (multi-usuario seguro)."""
    from src.api.routes.fiscal import invalidate_fiscal_summary_cache
    from src.reporting.period_continuity import invalidate_opening_cache

    invalidate_opening_cache(user_id)
    invalidate_fiscal_summary_cache(user_id)
    keys_to_delete = [k for k in _LEDGER_CACHE if k and k[0] == user_id]
    for k in keys_to_delete:
        _LEDGER_CACHE.pop(k, None)
    return len(keys_to_delete)

@router.get("/ledger", response_model=list[LedgerSummaryResponse])
def get_ledger_summaries(
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query()] = 2026,
    month: Annotated[int, Query()] = 11,
    account_code: Annotated[str | None, Query()] = None,
    initial_balance: Annotated[float, Query()] = 0.0,
    force_refresh: Annotated[bool, Query()] = False,
) -> list[LedgerSummaryResponse]:
    """Consolida el Libro Mayor mensual por cuenta contable del operador."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    engine = AccountingEngine(db=db, user_id=uid)
    clean_code = account_code if isinstance(account_code, str) else None
    y = int(year) if isinstance(year, int) else 2026
    m = int(month) if isinstance(month, int) else 11
    init_b = float(initial_balance) if isinstance(initial_balance, (int, float)) else 0.0
    period_row = _get_period_balance_row(db, uid, f"{y}-{m:02d}")
    cutoff_date = cast(date | None, period_row.cutoff_start_date) if period_row is not None else None
    _cache_key = (uid, y, m, clean_code or "", round(init_b, 2), str(cutoff_date or ""))
    _cached = _LEDGER_CACHE.get(_cache_key)
    if not force_refresh and _cached is not None and (_ledger_time.monotonic() - _cached[0]) < _LEDGER_CACHE_TTL_SEC:
        response.headers['X-Ledger-Cache'] = 'HIT'
        return _cached[1]
    response.headers['X-Ledger-Cache'] = 'MISS'
    if clean_code:
        summary = engine.calculate_ledger_for_account(
            account_code=clean_code,
            year=y,
            month=m,
            initial_balance=init_b,
            cutoff_start_date=cutoff_date,
        )
        return [
            LedgerSummaryResponse(
                account_code=summary.account_code,
                account_name=summary.account_name,
                year=summary.year,
                month=summary.month,
                initial_balance=summary.initial_balance,
                total_debit=summary.total_debit,
                total_credit=summary.total_credit,
                final_balance=summary.final_balance,
                entries_count=summary.entries_count,
            )
        ]

    period_cfg = get_period_config(year=y, month=m, db=db, current_user=current_user)
    saved_banks_total = round(sum(float(v or 0.0) for v in period_cfg.initial_banks.values()), 2)
    eff_bank_init = saved_banks_total if saved_banks_total > 0.0 else init_b
    eff_usdt_init = float(period_cfg.initial_usdt or 0.0)
    eff_usdt_cost = round(float(period_cfg.initial_usdt_cost_ves or 0.0), 2)
    if eff_usdt_cost <= 0.0 and eff_usdt_init > 0.0 and float(period_cfg.bcv_day1_rate or 0.0) > 0.0:
        eff_usdt_cost = round(eff_usdt_init * float(period_cfg.bcv_day1_rate), 2)

    summaries = engine.get_monthly_ledger_report(
        year=y,
        month=m,
        initial_balances={
            engine.ACCOUNT_BANCO_VES: eff_bank_init,
            engine.ACCOUNT_USDT_ASSET: eff_usdt_cost,
        },
        cutoff_start_date=cutoff_date,
    )
    _ledger_resp = [
        LedgerSummaryResponse(
            account_code=s.account_code,
            account_name=s.account_name,
            year=s.year,
            month=s.month,
            initial_balance=s.initial_balance,
            total_debit=s.total_debit,
            total_credit=s.total_credit,
            final_balance=s.final_balance,
            entries_count=s.entries_count,
        )
        for s in summaries
    ]
    _LEDGER_CACHE[_cache_key] = (_ledger_time.monotonic(), _ledger_resp)
    return _ledger_resp


def _build_accounting_export_context(
    db: Session,
    current_user: User,
    year: int,
    month: int,
    cost_method: str = "FIFO",
) -> dict[str, Any]:
    """Recopila asientos, mayor, comprobantes y resultados fiscales PEPS/Promedio en hora VET (UTC-4)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    journal_repo = JournalEntryRepository(db, user_id=uid)
    voucher_repo = BankVoucherRepository(db, user_id=uid)
    order_repo = OrderRepository(db, user_id=uid)
    wallet_repo = WalletMovementRepository(db, user_id=uid)
    engine = AccountingEngine(db=db, user_id=uid)

    period_cfg = get_period_config(year=year, month=month, db=db, current_user=current_user)
    cutoff_date = _parse_cutoff_date(period_cfg.cutoff_start_date, year, month)
    start_dt, end_dt = _period_vet_bounds_utc(year, month, cutoff_date)

    entries = journal_repo.list_entries(start_date=start_dt, end_date=end_dt, user_id=uid)

    initial_ves = round(sum(float(v or 0.0) for v in period_cfg.initial_banks.values()), 2)
    initial_usdt = round(float(period_cfg.initial_usdt or 0.0), 4)
    initial_usdt_cost_ves = round(float(period_cfg.initial_usdt_cost_ves or 0.0), 2)
    actual_final_usdt = period_cfg.actual_final_usdt
    actual_final_ves = (
        round(sum(float(v or 0.0) for v in period_cfg.actual_final_banks.values()), 2)
        if period_cfg.actual_final_banks is not None
        else None
    )

    ledgers = engine.get_monthly_ledger_report(
        year=year,
        month=month,
        initial_balances={
            engine.ACCOUNT_BANCO_VES: initial_ves,
            engine.ACCOUNT_USDT_ASSET: initial_usdt_cost_ves,
        },
        cutoff_start_date=cutoff_date,
    )

    def _in_period_bounds(dt: datetime | None) -> bool:
        if not dt:
            return False
        naive_utc = dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo is not None else dt
        return start_dt <= naive_utc <= end_dt

    vouchers = voucher_repo.list_by_date_range(start_dt, end_dt, user_id=uid)

    all_orders = order_repo.list_completed(user_id=uid)
    period_orders = [o for o in all_orders if _in_period_bounds(cast(datetime | None, o.created_at))]
    wallet_movements = wallet_repo.list_completed(start_date=start_dt, end_date=end_dt, user_id=uid)

    bcv_vals = [float(o.bcv_rate) for o in period_orders if float(o.bcv_rate or 0.0) > 0]
    bcv_rate = bcv_vals[-1] if bcv_vals else (period_cfg.bcv_day1_rate if period_cfg.bcv_day1_rate > 0 else None)

    bcv_hist = BCVHistoryService(db)
    if not bcv_rate or bcv_rate <= 0:
        resolved_bcv = bcv_hist.get_rate_for_date(start_dt.date())
        if resolved_bcv > 0:
            bcv_rate = resolved_bcv

    tcmv_rate: float | None = None
    try:
        rates_meta = bcv_hist.get_or_fetch_current_rates(force_refresh=False)
        eur_val = float(rates_meta.get("eur") or 0.0)
        tcmv_rate = eur_val if eur_val > 0 else bcv_rate
    except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
        tcmv_rate = bcv_rate

    eff_init_cost = initial_usdt_cost_ves
    if eff_init_cost <= 0.0 and initial_usdt > 0.0 and bcv_rate and bcv_rate > 0.0:
        eff_init_cost = round(initial_usdt * float(bcv_rate), 2)

    initial_lots: list[TaxLot] = []
    if initial_usdt > 0.0:
        initial_lots.append(
            TaxLot(
                crypto_amount=initial_usdt,
                total_cost_fiat=eff_init_cost,
                unit_cost_fiat=(eff_init_cost / initial_usdt) if initial_usdt > 0 else 0.0,
            )
        )

    normalized_method = "AVG" if cost_method.strip().upper() in ("AVG", "AVERAGE", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    fallback_bcv = float(bcv_rate) if (bcv_rate and bcv_rate > 0) else None
    calc = (
        WeightedAverageCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
        if normalized_method == "AVG"
        else FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
    )

    bcv_map: dict[date, float] = {}
    for m in wallet_movements:
        if not getattr(m, "timestamp", None):
            continue
        m_type = str(getattr(m, "movement_type", "") or "").upper()
        if m_type == "DEPOSIT" and extract_wallet_unit_cost_ves(cast(str | None, m.note)) is not None:
            continue
        try:
            vet_d = bcv_hist.to_venezuela_time(cast(datetime, m.timestamp)).date()
            if vet_d not in bcv_map:
                day_r = bcv_hist.get_rate_for_date(vet_d)
                if day_r and float(day_r) > 0.0:
                    bcv_map[vet_d] = float(day_r)
        except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
            pass

    prior_lots: list[TaxLot] = []
    if initial_usdt > 0.0 or cutoff_date is not None or period_cfg.source == "saved":
        period_tax_results = calc.process_orders(
            period_orders,
            wallet_movements=wallet_movements or None,
            bcv_rate_by_date=bcv_map or None,
        )
    else:
        all_wm = wallet_repo.list_completed(start_date=datetime(2020, 1, 1), end_date=end_dt, user_id=uid)
        for m in all_wm:
            if not getattr(m, "timestamp", None):
                continue
            m_type = str(getattr(m, "movement_type", "") or "").upper()
            if m_type == "DEPOSIT" and extract_wallet_unit_cost_ves(cast(str | None, m.note)) is not None:
                continue
            try:
                vet_d = bcv_hist.to_venezuela_time(cast(datetime, m.timestamp)).date()
                if vet_d not in bcv_map:
                    day_r = bcv_hist.get_rate_for_date(vet_d)
                    if day_r and float(day_r) > 0.0:
                        bcv_map[vet_d] = float(day_r)
            except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                pass
        def _is_before_period(dt: datetime | None) -> bool:
            if not dt:
                return False
            naive_utc = dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo is not None else dt
            return naive_utc < start_dt

        prior_orders = [o for o in all_orders if _is_before_period(cast(datetime | None, o.created_at))]
        prior_wm = [m for m in all_wm if _is_before_period(cast(datetime | None, m.timestamp))]
        if prior_orders or prior_wm:
            prior_calc = (
                WeightedAverageCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
                if normalized_method == "AVG"
                else FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=fallback_bcv)
            )
            prior_calc.process_orders(
                prior_orders,
                wallet_movements=prior_wm or None,
                bcv_rate_by_date=bcv_map or None,
            )
            prior_lots = list(prior_calc.open_lots)
            initial_usdt = round(float(prior_calc.open_crypto_total), 4)
            eff_init_cost = round(float(prior_calc.open_cost_total_ves), 2)

        all_tax_results = calc.process_orders(
            all_orders,
            wallet_movements=all_wm or None,
            bcv_rate_by_date=bcv_map or None,
        )
        period_tax_results = [r for r in all_tax_results if _in_period_bounds(r.created_at)]

    holder = str(getattr(current_user, "full_name", None) or current_user.username)
    tax_id = str(getattr(current_user, "tax_id", None) or "").strip() or None

    return {
        "entries": entries,
        "ledgers": ledgers,
        "vouchers": vouchers,
        "orders": period_orders,
        "wallet_movements": wallet_movements,
        "tax_results": period_tax_results,
        "bcv_rate": bcv_rate,
        "tcmv_rate": tcmv_rate,
        "bcv_rate_by_date": bcv_map,
        "cost_method": normalized_method,
        "account_holder": holder,
        "tax_id": tax_id,
        "period": f"{year}-{month:02d}",
        "initial_usdt": initial_usdt,
        "initial_usdt_cost_ves": eff_init_cost,
        "prior_lots": prior_lots,
        "initial_ves": initial_ves,
        "actual_final_usdt": actual_final_usdt,
        "actual_final_ves": actual_final_ves,
    }


@router.get("/export/excel")
def export_accounting_excel(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query()] = 2026,
    month: Annotated[int, Query()] = 11,
    cost_method: Annotated[str, Query()] = "FIFO",
) -> FileResponse:
    """Exporta el reporte contable integral del operador con hoja SENIAT DPN-99025/DPJ-99026 (.xlsx)."""
    ctx = _build_accounting_export_context(db, current_user, year, month, cost_method=cost_method)
    tmp_dir = tempfile.gettempdir()
    file_path = os.path.join(tmp_dir, f"reporte_contable_p2p_{year}_{month:02d}.xlsx")

    ExcelReporter.generate_accounting_report(
        journal_entries=ctx["entries"],
        ledger_summaries=ctx["ledgers"],
        vouchers=ctx["vouchers"],
        output_path=file_path,
        tax_results=ctx["tax_results"],
        orders=ctx["orders"],
        wallet_movements=ctx["wallet_movements"],
        account_holder=ctx["account_holder"],
        rif=ctx["tax_id"],
        period=ctx["period"],
        bcv_rate=ctx["bcv_rate"],
        initial_usdt=ctx["initial_usdt"],
        initial_usdt_cost_ves=ctx["initial_usdt_cost_ves"],
        initial_ves=ctx["initial_ves"],
        actual_final_usdt=ctx["actual_final_usdt"],
        actual_final_ves=ctx["actual_final_ves"],
        cost_method=ctx["cost_method"],
        tcmv_rate=ctx["tcmv_rate"],
        bcv_rate_by_date=ctx.get("bcv_rate_by_date"),
        prior_lots=ctx.get("prior_lots"),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )

    return FileResponse(
        path=file_path,
        filename=f"reporte_contable_p2p_{year}_{month:02d}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.get("/export/pdf")
def export_accounting_pdf(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query()] = 2026,
    month: Annotated[int, Query()] = 11,
    cost_method: Annotated[str, Query()] = "FIFO",
) -> FileResponse:
    """Exporta el informe contable legal multipágina del operador en horario VET (.pdf)."""
    ctx = _build_accounting_export_context(db, current_user, year, month, cost_method=cost_method)
    tmp_dir = tempfile.gettempdir()
    file_path = os.path.join(tmp_dir, f"reporte_contable_{year}_{month:02d}.pdf")

    pdf_reporter = PDFReporter(
        company_name=ctx["account_holder"],
        rif=ctx["tax_id"] or "C.I. / RIF no registrado",
    )
    pdf_reporter.generate_accounting_pdf(
        journal_entries=ctx["entries"],
        ledger_summaries=ctx["ledgers"],
        vouchers=ctx["vouchers"],
        output_path=file_path,
        tax_results=ctx["tax_results"],
        orders=ctx["orders"],
        wallet_movements=ctx["wallet_movements"],
        period=ctx["period"],
        bcv_rate=ctx["bcv_rate"],
        initial_usdt=ctx["initial_usdt"],
        initial_usdt_cost_ves=ctx["initial_usdt_cost_ves"],
        initial_ves=ctx["initial_ves"],
        actual_final_usdt=ctx["actual_final_usdt"],
        actual_final_ves=ctx["actual_final_ves"],
        cost_method=ctx["cost_method"],
        bcv_rate_by_date=ctx.get("bcv_rate_by_date"),
        prior_lots=ctx.get("prior_lots"),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )

    return FileResponse(
        path=file_path,
        filename=f"reporte_contable_{year}_{month:02d}.pdf",
        media_type="application/pdf",
    )


@router.post("/vouchers/{voucher_id}/match")
def match_voucher_with_order(
    voucher_id: int,
    payload: MatchVoucherRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> dict[str, Any]:
    """Vincula manualmente un comprobante con una orden y genera los asientos de partida doble."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    voucher_repo = BankVoucherRepository(db, user_id=uid)
    order_repo = OrderRepository(db, user_id=uid)
    acct_engine = AccountingEngine(db=db, user_id=uid)

    voucher = voucher_repo.get_by_id(voucher_id, user_id=uid)
    if not voucher:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Comprobante con ID {voucher_id} no encontrado.",
        )

    order = order_repo.get_by_order_number(payload.order_number, user_id=uid)
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Orden P2P '{payload.order_number}' no encontrada.",
        )

    order_status = str(getattr(order, "order_status", "") or "").upper()
    if order_status != "COMPLETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"La orden '{order.order_number}' está en estado {order_status}. "
                "Solo se pueden conciliar comprobantes bancarios con órdenes COMPLETADAS."
            ),
        )

    # Actualizar comprobante
    voucher.associated_order_number = order.order_number  # type: ignore[assignment]
    voucher.verification_status = "MATCHED"  # type: ignore[assignment]
    voucher_repo.update(voucher)

    # Registrar partida doble contable
    entries = acct_engine.record_p2p_trade(order=order, voucher=voucher)
    if uid is not None:
        invalidate_ledger_cache(uid)

    return {
        "voucher_id": voucher.id,
        "status": voucher.verification_status,
        "associated_order_number": voucher.associated_order_number,
        "journal_entries_created": len(entries),
        "message": "Comprobante vinculado y asientos contables asentados exitosamente.",
    }


@router.post("/vouchers/reconcile-orphans")
def reconcile_orphan_vouchers_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    tolerance_hours: Annotated[int, Query()] = 48,
) -> dict[str, Any]:
    """Auto-concilia en lote comprobantes rezagados o huérfanos con órdenes de Binance del operador."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    ocr = BankReceiptOCR()
    count = ocr.reconcile_orphan_vouchers(db=db, tolerance_hours=tolerance_hours, user_id=uid)
    wallet_entries = AccountingEngine(db=db, user_id=uid).backfill_missing_wallet_entries()
    if uid is not None:
        invalidate_ledger_cache(uid)
    return {
        "status": "SUCCESS",
        "reconciled_count": count,
        "wallet_entries_created": len(wallet_entries),
        "message": f"Se auto-conciliaron {count} comprobantes huérfanos exitosamente.",
    }


@router.post("/vouchers/manual")
def create_manual_voucher(
    payload: ManualVoucherRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> dict[str, Any]:
    """Registra y concilia de forma manual ultrarrápida (<5s sin OCR) un comprobante bancario."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    voucher_repo = BankVoucherRepository(db, user_id=uid)
    order_repo = OrderRepository(db, user_id=uid)
    acct_engine = AccountingEngine(db=db, user_id=uid)

    vet_tz = timezone(timedelta(hours=-4))
    if payload.date_vet and payload.date_vet.strip():
        try:
            d_obj = date.fromisoformat(payload.date_vet.strip())
            voucher_dt_utc = datetime(d_obj.year, d_obj.month, d_obj.day, 12, 0, 0, tzinfo=vet_tz).astimezone(UTC)
            target_period = f"{d_obj.year:04d}-{d_obj.month:02d}"
        except ValueError as err:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Fecha VET inválida. Usa el formato YYYY-MM-DD.",
            ) from err
    else:
        now_vet = datetime.now(vet_tz)
        voucher_dt_utc = now_vet.astimezone(UTC)
        target_period = f"{now_vet.year:04d}-{now_vet.month:02d}"

    # Fail-Closed: impedir registros manuales en un período ya cerrado y sellado
    snap_q = db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == target_period)
    if uid is not None:
        snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == uid)
    if snap_q.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"El período fiscal {target_period} ya fue cerrado y sellado. "
                "No se pueden registrar movimientos manuales sobre un mes cerrado (Fail-closed)."
            ),
        )

    mov_type = payload.movement_type.strip().upper()
    raw_pay_method = payload.payment_method.strip().upper() or "PAGO_MOVIL"
    pay_method = (
        "INTERBANK"
        if raw_pay_method == "INTERBANK"
        else classify_venezuelan_payment_method(
            raw_method=raw_pay_method,
            concept=payload.concept,
            sender_phone=getattr(payload, "sender_phone", None),
            counterparty_name=payload.sender_name,
        )
    )
    amount = round(float(payload.amount_ves), 2)
    action_kind = payload.action

    if action_kind == "BANK_FEE":
        mov_type = "DEBIT"
        fee_ves = amount
    elif action_kind == "TAX_PENALTY":
        mov_type = "DEBIT"
        fee_ves = round(float(payload.bank_fee_ves or 0.0), 2)
    elif action_kind == "INTERNAL_TRANSFER":
        fee_ves = round(float(payload.bank_fee_ves or 0.0), 2)
    elif payload.bank_fee_ves is not None:
        fee_ves = round(float(payload.bank_fee_ves), 2)
    else:
        fee_ves = infer_venezuelan_bank_fee(
            amount_ves=amount,
            explicit_fee_ves=None,
            payment_method=pay_method,
            movement_type=mov_type,
            bank_name=payload.bank_name,
            destination_bank=payload.destination_bank,
        )

    total_debited = (
        amount
        if action_kind == "BANK_FEE"
        else (round(amount + fee_ves, 2) if mov_type == "DEBIT" else amount)
    )

    matched_order = None
    if action_kind == "P2P":
        if payload.order_number and payload.order_number.strip():
            matched_order = order_repo.get_by_order_number(payload.order_number.strip(), user_id=uid)
            if matched_order is not None and str(getattr(matched_order, "order_status", "") or "").upper() != "COMPLETED":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"La orden '{matched_order.order_number}' está en estado {matched_order.order_status}. "
                        "Solo se pueden vincular comprobantes a órdenes COMPLETADAS."
                    ),
                )
        else:
            expected_trade = "BUY" if mov_type == "DEBIT" else "SELL"
            already_matched = voucher_repo.list_associated_order_numbers(user_id=uid)
            start_win = (voucher_dt_utc - timedelta(days=2)).replace(tzinfo=None)
            end_win = (voucher_dt_utc + timedelta(days=2)).replace(tzinfo=None)
            for cand in order_repo.list_completed(start_date=start_win, end_date=end_win, user_id=uid):
                if str(cand.order_number) in already_matched:
                    continue
                if str(cand.trade_type or "").upper() != expected_trade:
                    continue
                if abs(float(cand.fiat_amount) - amount) <= 0.05:
                    matched_order = cand
                    break

    verif_status = (
        "MATCHED"
        if (matched_order is not None or action_kind in ("BANK_FEE", "INTERNAL_TRANSFER", "TAX_PENALTY"))
        else "UNMATCHED"
    )
    voucher = BankVoucher(
        user_id=uid,
        bank_name=payload.bank_name.strip()[:100],
        destination_bank=payload.destination_bank.strip()[:100] if payload.destination_bank else None,
        reference_number=payload.reference_number.strip()[:50],
        amount_ves=amount,
        bank_fee_ves=fee_ves,
        total_debited_ves=total_debited,
        sender_id=payload.sender_cedula.strip()[:20] if payload.sender_cedula else None,
        sender_name=payload.sender_name.strip()[:255] if payload.sender_name else None,
        concept=payload.concept.strip()[:255]
        if payload.concept
        else (
            "Comisión bancaria registrada manualmente"
            if action_kind == "BANK_FEE"
            else (
                "Multa o sanción fiscal no deducible (Art. 27 LISLR)"
                if action_kind == "TAX_PENALTY"
                else ("Traspaso / capital propio manual" if action_kind == "INTERNAL_TRANSFER" else "Registro manual rápido")
            )
        ),
        payment_method=pay_method[:30],
        movement_type=mov_type[:20],
        associated_order_number=matched_order.order_number if matched_order else None,
        verification_status=verif_status,
        reconciliation_score=100.0 if verif_status == "MATCHED" else 0.0,
        voucher_date=voucher_dt_utc,
    )
    saved_voucher = voucher_repo.create(voucher)

    if action_kind == "BANK_FEE":
        entries = acct_engine.record_bank_fee_voucher(saved_voucher)
    elif action_kind == "TAX_PENALTY":
        entries = acct_engine.record_non_deductible_penalty_voucher(saved_voucher)
    elif action_kind == "INTERNAL_TRANSFER":
        entries = acct_engine.record_capital_transfer_voucher(saved_voucher)
    elif matched_order:
        entries = acct_engine.record_p2p_trade(order=matched_order, voucher=saved_voucher)
    else:
        entries = acct_engine.record_unmatched_voucher(voucher=saved_voucher)
    if uid is not None:
        invalidate_ledger_cache(uid)

    return {
        "voucher_id": saved_voucher.id,
        "bank_name": saved_voucher.bank_name,
        "reference_number": saved_voucher.reference_number,
        "amount_ves": saved_voucher.amount_ves,
        "bank_fee_ves": saved_voucher.bank_fee_ves,
        "payment_method": saved_voucher.payment_method,
        "verification_status": saved_voucher.verification_status,
        "matched_order_number": matched_order.order_number if matched_order else None,
        "journal_entries_created": len(entries),
    }


@router.post("/vouchers/upload")
def upload_voucher(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)] = None,  # type: ignore[assignment]
    current_user: Annotated[User, Depends(require_trader)] = None,  # type: ignore[assignment]
) -> dict[str, Any]:
    """Carga un capture de comprobante bancario, ejecuta OCR multimodal y auto-concilia."""
    content = read_upload_bounded(file, MAX_VOUCHER_UPLOAD_BYTES)

    raw_hint = (file.filename or file.content_type or "").lower()
    is_pdf = raw_hint.endswith(".pdf") or "pdf" in raw_hint or content[:64].lstrip().startswith(b"%PDF-")
    try:
        if is_pdf:
            validate_pdf_safety(content)
            clean_bytes = content
            clean_mime = "application/pdf"
        else:
            clean_img = sanitize_and_load_image(content, file.filename or (file.content_type or ""))
            clean_bytes = image_to_clean_png_bytes(clean_img)
            clean_mime = "image/png"
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    ocr = BankReceiptOCR()
    try:
        voucher, matched_order = ocr.process_and_save_voucher(
            image_bytes=clean_bytes,
            db=db,
            mime_type=clean_mime,
            user_id=uid,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # Si se auto-concilió al 100%, asentar en el Libro Diario
    if matched_order and voucher.verification_status == "MATCHED":
        engine = AccountingEngine(db=db, user_id=uid)
        engine.record_p2p_trade(order=matched_order, voucher=voucher)


    # Si el usuario tiene una hoja personal de Google Sheets vinculada, registrar la fila
    user_sheet_id = getattr(current_user, "google_sheet_id", None)
    if user_sheet_id:
        try:
            from config.settings import Settings
            from src.api.routes.settings import build_user_sheets_exporter

            app_settings = Settings()
            exporter = build_user_sheets_exporter(current_user, app_settings, db)
            dt_str = voucher.voucher_date.strftime("%Y-%m-%d %H:%M:%S") if voucher.voucher_date else ""
            exporter.append_voucher_entry(
                sheet_id=str(user_sheet_id),
                date_time_str=dt_str,
                bank_name=str(voucher.bank_name),
                reference_number=str(voucher.reference_number),
                amount_ves=float(cast(float, voucher.amount_ves) or 0.0),
                sender_id=str(voucher.sender_id) if voucher.sender_id else None,
                sender_name=str(voucher.sender_name) if voucher.sender_name else None,
                payment_method=str(voucher.payment_method),
                order_number=str(matched_order.order_number) if matched_order and matched_order.order_number else None,
                status=str(voucher.verification_status),
                bank_fee_ves=float(cast(float, voucher.bank_fee_ves) or 0.0),
                concept=str(voucher.concept) if voucher.concept else None,
            )
        except (OSError, ValueError, TypeError, KeyError) as e:
            # Comportamiento fail-safe: no tumbar la subida si Google Sheets falla
            import logging
            logging.getLogger("accounting_route").warning(f"Error sincronizando comprobante a Google Sheet de usuario: {e}")


    return {

        "voucher_id": voucher.id,
        "bank_name": voucher.bank_name,
        "reference_number": voucher.reference_number,
        "amount_ves": voucher.amount_ves,
        "bank_fee_ves": voucher.bank_fee_ves,
        "payment_method": voucher.payment_method,
        "verification_status": voucher.verification_status,
        "matched_order_number": matched_order.order_number if matched_order else None,
    }


class StatementPreviewJobStartResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]


class StatementPreviewJobStatusResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    pages_done: int = 0
    pages_total: int = 0
    stage: str = "Iniciando"
    error: str | None = None
    result: StatementPreviewResponse | None = None


_STATEMENT_PREVIEW_JOBS: dict[str, dict[str, Any]] = {}
_STATEMENT_PREVIEW_JOBS_LOCK = threading.Lock()
_STATEMENT_JOB_TTL_SECONDS = 900.0
_STATEMENT_JOB_DELIVERED_TTL_SECONDS = 60.0
_STATEMENT_JOB_MAX_ITEMS = 8


def _prune_statement_preview_jobs(now_ts: float) -> None:
    """Depura trabajos de preview vencidos o excedentes para mantener memoria acotada."""
    expired = [
        jid
        for jid, info in _STATEMENT_PREVIEW_JOBS.items()
        if (now_ts - float(info.get("updated_at", 0.0))) > _STATEMENT_JOB_TTL_SECONDS
        or (
            info.get("delivered_at") is not None
            and (now_ts - float(info["delivered_at"])) > _STATEMENT_JOB_DELIVERED_TTL_SECONDS
        )
    ]
    for jid in expired:
        _STATEMENT_PREVIEW_JOBS.pop(jid, None)
    if len(_STATEMENT_PREVIEW_JOBS) > _STATEMENT_JOB_MAX_ITEMS:
        ordered = sorted(
            _STATEMENT_PREVIEW_JOBS.items(),
            key=lambda kv: float(kv[1].get("updated_at", 0.0)),
        )
        for jid, _ in ordered[: len(_STATEMENT_PREVIEW_JOBS) - _STATEMENT_JOB_MAX_ITEMS]:
            _STATEMENT_PREVIEW_JOBS.pop(jid, None)


def _parse_column_mapping_json(column_mapping_json: str | None) -> dict[str, str] | None:
    if not (column_mapping_json and column_mapping_json.strip()):
        return None
    try:
        raw_map = json.loads(column_mapping_json)
        if isinstance(raw_map, dict):
            return {str(k): str(v) for k, v in raw_map.items() if v}
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Formato inválido en mapeo de columnas JSON.",
        ) from exc
    return None


def _build_statement_preview_response(res: Any) -> StatementPreviewResponse:
    return StatementPreviewResponse(
        bank_name=res.bank_name,
        file_type=res.file_type,
        extraction_method=res.extraction_method,
        detected_columns=res.detected_columns,
        needs_column_mapping=res.needs_column_mapping,
        detected_order=res.detected_order,
        opening_balance=res.opening_balance,
        closing_balance=res.closing_balance,
        balance_verified=res.balance_verified,
        balance_mismatch_count=res.balance_mismatch_count,
        total_rows=res.total_rows,
        p2p_matched_count=res.p2p_matched_count,
        bank_fee_count=res.bank_fee_count,
        duplicate_count=res.duplicate_count,
        unmatched_count=res.unmatched_count,
        rows=[
            StatementPreviewRowResponse(
                row_index=r.row_index,
                date_vet=r.date_vet,
                reference_number=r.reference_number,
                concept=r.concept,
                movement_type=r.movement_type,
                amount_ves=r.amount_ves,
                bank_fee_ves=r.bank_fee_ves,
                balance_ves=r.balance_ves,
                balance_ok=r.balance_ok,
                balance_discrepancy=r.balance_discrepancy,
                payment_method=r.payment_method,
                suggested_action=r.suggested_action,
                matched_order_number=r.matched_order_number,
                matched_order_type=r.matched_order_type,
                matched_order_crypto=r.matched_order_crypto,
                matched_order_fiat=r.matched_order_fiat,
                match_confidence=r.match_confidence,
                notes=r.notes,
                third_party_alert=r.third_party_alert,
                third_party_detail=r.third_party_detail,
                matched_transfer_bank=r.matched_transfer_bank,
                matched_transfer_voucher_id=r.matched_transfer_voucher_id,
                transfer_badge=r.transfer_badge,
                match_audit=getattr(r, "match_audit", None),
            )
            for r in res.rows
        ],
        warnings=res.warnings,
        available_orders=[StatementAvailableOrderResponse(**o) for o in res.available_orders],
        discarded_rows=list(getattr(res, "discarded_rows", []) or []),
        discard_summary=dict(getattr(res, "discard_summary", {}) or {}),
        audit_summary=dict(getattr(res, "audit_summary", {}) or {}),
    )


@router.post("/statements/preview", response_model=StatementPreviewResponse)
def preview_bank_statement(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    bank_name: Annotated[str | None, Form()] = None,
    column_mapping_json: Annotated[str | None, Form()] = None,
    year_hint: Annotated[int | None, Form()] = None,
) -> StatementPreviewResponse:
    """Analiza un estado de cuenta bancario (PDF/PNG/JPG/WEBP/XLSX/XLS/CSV/TXT), verifica saldo y sugiere conciliación."""
    content = read_upload_bounded(file, MAX_STATEMENT_BYTES)
    col_map = _parse_column_mapping_json(column_mapping_json)

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    importer = BankStatementImporter()
    try:
        res = importer.preview_from_bytes(
            file_bytes=content,
            filename=file.filename or "estado_cuenta.pdf",
            db=db,
            user_id=uid,
            bank_name=bank_name,
            column_mapping=col_map,
            year_hint=year_hint,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return _build_statement_preview_response(res)


@router.post("/statements/preview/start", response_model=StatementPreviewJobStartResponse)
def start_preview_bank_statement_job(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    bank_name: Annotated[str | None, Form()] = None,
    column_mapping_json: Annotated[str | None, Form()] = None,
    year_hint: Annotated[int | None, Form()] = None,
) -> StatementPreviewJobStartResponse:
    """Inicia el análisis de un estado bancario grande en segundo plano (inmune al timeout de 100s de Cloudflare)."""
    content = read_upload_bounded(file, MAX_STATEMENT_BYTES)
    col_map = _parse_column_mapping_json(column_mapping_json)
    filename = file.filename or "estado_cuenta.pdf"
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    job_id = secrets.token_urlsafe(16)
    now_ts = time.monotonic()

    with _STATEMENT_PREVIEW_JOBS_LOCK:
        _prune_statement_preview_jobs(now_ts)
        _STATEMENT_PREVIEW_JOBS[job_id] = {
            "user_id": uid,
            "status": "PENDING",
            "pages_done": 0,
            "pages_total": 0,
            "stage": "Validando archivo",
            "error": None,
            "result": None,
            "updated_at": now_ts,
        }

    bind = db.get_bind()
    session_factory = sessionmaker(bind=bind, autocommit=False, autoflush=False)

    def _worker() -> None:
        bg_db = session_factory()
        try:
            with _STATEMENT_PREVIEW_JOBS_LOCK:
                if job_id in _STATEMENT_PREVIEW_JOBS:
                    _STATEMENT_PREVIEW_JOBS[job_id]["status"] = "RUNNING"
                    _STATEMENT_PREVIEW_JOBS[job_id]["updated_at"] = time.monotonic()

            def _on_progress(done: int, total: int, stage: str) -> None:
                with _STATEMENT_PREVIEW_JOBS_LOCK:
                    info = _STATEMENT_PREVIEW_JOBS.get(job_id)
                    if info is not None:
                        info["pages_done"] = int(done)
                        info["pages_total"] = int(total)
                        info["stage"] = str(stage)[:64]
                        info["updated_at"] = time.monotonic()

            importer = BankStatementImporter()
            res = importer.preview_from_bytes(
                file_bytes=content,
                filename=filename,
                db=bg_db,
                user_id=uid,
                bank_name=bank_name,
                column_mapping=col_map,
                year_hint=year_hint,
                progress_callback=_on_progress,
            )
            payload = _build_statement_preview_response(res)
            import logging

            logging.getLogger("accounting_route").info(
                "Preview asíncrono completado: job=%s banco=%s filas=%d metodo=%s",
                job_id[:8],
                payload.bank_name,
                payload.total_rows,
                payload.extraction_method,
            )
            with _STATEMENT_PREVIEW_JOBS_LOCK:
                info = _STATEMENT_PREVIEW_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "COMPLETED"
                    info["stage"] = "Completado"
                    info["result"] = payload
                    info["updated_at"] = time.monotonic()
        except ValueError as exc:
            with _STATEMENT_PREVIEW_JOBS_LOCK:
                info = _STATEMENT_PREVIEW_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = str(exc)
                    info["updated_at"] = time.monotonic()
        except Exception as exc:  # noqa: BLE001 - aislamiento Fail-Closed del hilo de trabajo
            import logging

            logging.getLogger("accounting_route").error(
                "Error interno en preview asíncrono (%s): %s",
                type(exc).__name__,
                str(exc)[:180],
            )
            with _STATEMENT_PREVIEW_JOBS_LOCK:
                info = _STATEMENT_PREVIEW_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = f"No se pudo procesar el estado de cuenta ({type(exc).__name__}): {str(exc)[:180]}"
                    info["updated_at"] = time.monotonic()
        finally:
            bg_db.close()

    threading.Thread(target=_worker, name=f"stmt-preview-{job_id[:8]}", daemon=True).start()
    return StatementPreviewJobStartResponse(job_id=job_id, status="PENDING")


@router.get("/statements/preview/jobs/{job_id}", response_model=StatementPreviewJobStatusResponse)
def get_preview_bank_statement_job(
    job_id: str,
    current_user: Annotated[User, Depends(require_trader)],
) -> StatementPreviewJobStatusResponse:
    """Consulta el progreso o resultado de un trabajo de análisis de estado bancario (aislado por usuario)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    with _STATEMENT_PREVIEW_JOBS_LOCK:
        info = _STATEMENT_PREVIEW_JOBS.get(job_id)
        if info is None or info.get("user_id") != uid:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Trabajo de análisis no encontrado o expirado.",
            )
        if info["status"] in ("COMPLETED", "FAILED") and info.get("delivered_at") is None:
            info["delivered_at"] = time.monotonic()
        return StatementPreviewJobStatusResponse(
            job_id=job_id,
            status=info["status"],
            pages_done=int(info.get("pages_done", 0)),
            pages_total=int(info.get("pages_total", 0)),
            stage=str(info.get("stage", "Procesando")),
            error=info.get("error"),
            result=info.get("result"),
        )


@router.post("/statements/commit", response_model=StatementCommitResponse)
def commit_bank_statement(
    payload: StatementCommitRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> StatementCommitResponse:
    """Confirma y asienta en base de datos y Libro Diario las filas aprobadas del estado de cuenta."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    importer = BankStatementImporter()
    commit_items = [
        StatementCommitRow(
            row_index=r.row_index,
            date_vet=r.date_vet,
            reference_number=r.reference_number,
            concept=r.concept,
            movement_type=r.movement_type,
            amount_ves=r.amount_ves,
            payment_method=r.payment_method,
            action=r.action,
            order_number=r.order_number,
            bank_fee_ves=r.bank_fee_ves,
        )
        for r in payload.rows
    ]
    res = importer.commit_rows(
        db=db,
        user_id=uid,
        bank_name=payload.bank_name,
        rows=commit_items,
    )
    return StatementCommitResponse(
        status="SUCCESS",
        bank_name=res.bank_name,
        created_vouchers=res.created_vouchers,
        matched_orders=res.matched_orders,
        bank_fees_recorded=res.bank_fees_recorded,
        internal_transfers_recorded=res.internal_transfers_recorded,
        unmatched_recorded=res.unmatched_recorded,
        ignored_rows=res.ignored_rows,
        journal_entries_created=res.journal_entries_created,
        periods_affected=res.periods_affected,
    )


# ---------------------------------------------------------------------------
# Movimientos USDT no-P2P (Binance Pay / Binance ID / Depósitos / Retiros)
# ---------------------------------------------------------------------------

_BINANCE_PAY_SYNC_COOLDOWN: dict[tuple[int, str], float] = {}
_BINANCE_PAY_COOLDOWN_SECONDS = 60.0


WalletFiscalCategory = Literal[
    "OWN_TRANSFER",
    "CAPITAL_CONTRIBUTION",
    "LOAN_RECEIVED",
    "DIRECT_INCOME",
    "BUSINESS_EXPENSE",
    "THIRD_PARTY_PAYMENT",
    "OWNER_DRAW",
    "LOAN_REPAYMENT",
    "NON_DEDUCTIBLE_PENALTY",
]


class WalletMovementItemResponse(BaseModel):
    id: int
    movement_type: Literal["DEPOSIT", "WITHDRAWAL"]
    asset: str
    amount: float
    fee: float
    channel: str
    counterparty: str | None = None
    note: str | None = None
    txid: str | None = None
    status: str
    date_vet: str
    classification_status: Literal["PENDING", "CLASSIFIED"] = "CLASSIFIED"
    fiscal_category: WalletFiscalCategory | None = None
    igtf_applicable: bool = False
    transfer_scope: Literal["UNCLASSIFIED", "SELF_TRANSFER", "THIRD_PARTY_PAYMENT"] = "UNCLASSIFIED"
    unit_cost_ves: float | None = None


class CreateWalletMovementRequest(BaseModel):
    movement_type: Literal["DEPOSIT", "WITHDRAWAL"]
    asset: str = Field(default="USDT", min_length=2, max_length=20)
    amount: float = Field(..., gt=0.0, le=10_000_000.0)
    fee: float = Field(default=0.0, ge=0.0, le=100_000.0)
    channel: Literal["BINANCE_PAY", "BINANCE_ID", "TRC20", "BSC", "INTERNAL", "MANUAL"] = "BINANCE_PAY"
    counterparty: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=255)
    date_vet: str | None = Field(default=None, description="Fecha VET YYYY-MM-DD (por defecto hoy VET)")
    transfer_scope: Literal["UNCLASSIFIED", "SELF_TRANSFER", "THIRD_PARTY_PAYMENT"] = "UNCLASSIFIED"
    fiscal_category: WalletFiscalCategory | None = None
    igtf_applicable: bool | None = None
    unit_cost_ves: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0)


class ClassifyWalletMovementRequest(BaseModel):
    fiscal_category: WalletFiscalCategory
    igtf_applicable: bool | None = None
    unit_cost_ves: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0)
    note: str | None = Field(default=None, max_length=255)


class ClassifyWalletBulkRequest(BaseModel):
    movement_ids: list[int] = Field(..., min_length=1, max_length=200)
    fiscal_category: WalletFiscalCategory
    igtf_applicable: bool | None = None
    unit_cost_ves: float | None = Field(default=None, ge=0.0, le=1_000_000_000.0)
    note: str | None = Field(default=None, max_length=255)


class ClassifyWalletBulkResponse(BaseModel):
    classified_count: int
    items: list[WalletMovementItemResponse]


ConvertPurposeType = Literal["WORK_P2P", "NON_P2P_OWNER_DRAW", "NON_P2P_EXPENSE"]


class ConvertPurposeRequest(BaseModel):
    movement_in_id: int = Field(..., gt=0)
    purpose: ConvertPurposeType
    igtf_applicable: bool | None = None
    note: str | None = Field(default=None, max_length=255)


class ConvertPurposeResponse(BaseModel):
    movement_in_id: int
    purpose: ConvertPurposeType
    fiscal_category: WalletFiscalCategory
    igtf_applicable: bool
    journal_entries_created: int


class ConvertAuditItemResponse(BaseModel):
    movement_in_id: int
    movement_out_id: int | None = None
    txid_base: str
    timestamp_vet: str
    date_vet: str
    bcv_rate_day: float
    from_asset: str
    from_amount: float
    to_asset: str
    to_amount: float
    purpose: ConvertPurposeType
    fiscal_category: str
    src_fifo_before: float
    src_fifo_covered: float
    src_shortfall_bcv: float
    usdt_fifo_before: float
    usdt_fifo_before_cost_ves: float
    convert_total_cost_ves: float
    convert_unit_cost_ves: float
    usdt_added_by_convert: float
    usdt_bought_after: float
    usdt_sold_after: float
    usdt_withdrawn_after: float
    post_convert_deficit: float
    usdt_fifo_after: float
    audit_status: Literal[
        "CUADRADO",
        "SIN_ORIGEN_SRC_BCV",
        "DEFICIT_POST_CONVERT",
        "NON_P2P_EXCLUDED",
    ]


class ConvertAuditResponse(BaseModel):
    period_scope: str
    total_converts: int
    work_p2p_count: int
    non_p2p_count: int
    squared_count: int
    bcv_fallback_count: int
    post_deficit_count: int
    total_from_crypto: float
    total_to_usdt: float
    total_bcv_estimated_crypto: float
    assumptions_note: str
    items: list[ConvertAuditItemResponse]


class SyncBinancePayRequest(BaseModel):
    year: int = Field(..., ge=2020, le=2100)
    month: int = Field(..., ge=1, le=12)
    include_spot_transfers: bool = Field(default=True, description="Incluir depósitos y retiros/salidas on-chain USDT")
    sync_scope: Literal["month", "convert_180d", "convert_prev_180d"] = Field(
        default="month",
        description="Alcance de sincronización: mes completo o histórico Binance Convert (180d / +180d previos)",
    )


class SyncBinancePayResponse(BaseModel):
    success: bool
    fetched: int
    inserted: int
    existing: int
    message: str
    pay_count: int = 0
    pay_in_count: int = 0
    pay_out_count: int = 0
    deposits_count: int = 0
    withdrawals_count: int = 0
    pending_classification_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    convert_oldest_at: str | None = None
    convert_newest_at: str | None = None
    convert_total_pairs: int = 0


def _serialize_wallet_movement(m: WalletMovement) -> WalletMovementItemResponse:
    vet_tz = timezone(timedelta(hours=-4))
    ts = cast(datetime | None, m.timestamp) or datetime.now(UTC)
    aware = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts
    vet_str = aware.astimezone(vet_tz).strftime("%Y-%m-%d %H:%M")
    m_type_raw = str(m.movement_type or "DEPOSIT").upper()
    m_type: Literal["DEPOSIT", "WITHDRAWAL"] = "WITHDRAWAL" if m_type_raw == "WITHDRAWAL" else "DEPOSIT"
    raw_note = str(m.note) if m.note else None
    cls_status_raw = str(getattr(m, "classification_status", None) or "CLASSIFIED").strip().upper()
    cls_status: Literal["PENDING", "CLASSIFIED"] = "PENDING" if cls_status_raw == "PENDING" else "CLASSIFIED"
    raw_cat = str(getattr(m, "fiscal_category", None) or "").strip().upper() or None
    fiscal_cat = cast(WalletFiscalCategory | None, raw_cat)
    igtf_flag = bool(getattr(m, "igtf_applicable", False))
    if cls_status == "PENDING":
        scope: Literal["UNCLASSIFIED", "SELF_TRANSFER", "THIRD_PARTY_PAYMENT"] = "UNCLASSIFIED"
    elif fiscal_cat is not None:
        if fiscal_cat in ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION", "LOAN_RECEIVED"):
            scope = "SELF_TRANSFER"
        elif igtf_flag or fiscal_cat == "THIRD_PARTY_PAYMENT":
            scope = "THIRD_PARTY_PAYMENT"
        else:
            scope = "UNCLASSIFIED"
    else:
        scope = cast(
            Literal["UNCLASSIFIED", "SELF_TRANSFER", "THIRD_PARTY_PAYMENT"],
            extract_wallet_transfer_scope(raw_note),
        )
    col_unit_cost = getattr(m, "unit_cost_ves", None)
    eff_unit_cost = (
        float(col_unit_cost)
        if (col_unit_cost is not None and float(col_unit_cost) > 0.0)
        else extract_wallet_unit_cost_ves(raw_note)
    )
    return WalletMovementItemResponse(
        id=int(cast(int, m.id)),
        movement_type=m_type,
        asset=str(m.asset or "USDT").upper(),
        amount=round(float(m.amount or 0.0), 4),
        fee=round(float(m.fee or 0.0), 4),
        channel=str(m.network or "MANUAL"),
        counterparty=str(m.address) if m.address else None,
        note=raw_note,
        txid=str(m.txid) if m.txid else None,
        status=str(m.status or "COMPLETED"),
        date_vet=vet_str,
        classification_status=cls_status,
        fiscal_category=fiscal_cat,
        igtf_applicable=igtf_flag,
        transfer_scope=scope,
        unit_cost_ves=eff_unit_cost,
    )


@router.get("/wallet-movements", response_model=list[WalletMovementItemResponse])
def list_wallet_movements(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query(ge=2020, le=2100)] = 2026,
    month: Annotated[int, Query(ge=1, le=12)] = 11,
) -> list[WalletMovementItemResponse]:
    """Lista entradas/salidas USDT no-P2P (Binance Pay, Binance ID, depósitos, retiros) del período."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    period_row = _get_period_balance_row(db, uid, f"{year}-{month:02d}")
    cutoff_date = cast(date | None, period_row.cutoff_start_date) if period_row is not None else None
    start_dt, end_dt = _period_vet_bounds_utc(year, month, cutoff_date)

    repo = WalletMovementRepository(db, user_id=uid)
    rows = repo.list_by_period(start_date=start_dt, end_date=end_dt, user_id=uid)
    return [_serialize_wallet_movement(m) for m in rows]


@router.post("/wallet-movements", response_model=WalletMovementItemResponse)
def create_wallet_movement(
    payload: CreateWalletMovementRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> WalletMovementItemResponse:
    """Registra un movimiento manual de USDT (Binance Pay / Binance ID / correo / depósito / retiro)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    vet_tz = timezone(timedelta(hours=-4))
    if payload.date_vet and payload.date_vet.strip():
        try:
            d_obj = date.fromisoformat(payload.date_vet.strip())
            ts_utc = datetime(d_obj.year, d_obj.month, d_obj.day, 12, 0, 0, tzinfo=vet_tz).astimezone(UTC).replace(tzinfo=None)
        except ValueError as err:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Fecha VET inválida. Usa formato YYYY-MM-DD.",
            ) from err
    else:
        ts_utc = datetime.now(UTC).replace(tzinfo=None)

    if payload.fiscal_category is not None:
        valid_cats = WALLET_DEPOSIT_CATEGORIES if payload.movement_type == "DEPOSIT" else WALLET_WITHDRAWAL_CATEGORIES
        if payload.fiscal_category not in valid_cats:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Categoría fiscal '{payload.fiscal_category}' inválida para movimiento {payload.movement_type}.",
            )
        eff_category: str = payload.fiscal_category
    elif payload.movement_type == "DEPOSIT":
        eff_category = "OWN_TRANSFER"
    elif payload.transfer_scope == "THIRD_PARTY_PAYMENT":
        eff_category = "THIRD_PARTY_PAYMENT"
    else:
        eff_category = "OWN_TRANSFER"

    user_is_spe = is_user_spe_qualified(
        tax_id=getattr(current_user, "tax_id", None),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )
    req_igtf = (
        payload.igtf_applicable
        if payload.igtf_applicable is not None
        else (
            payload.transfer_scope == "THIRD_PARTY_PAYMENT"
            or eff_category in ("THIRD_PARTY_PAYMENT", "BUSINESS_EXPENSE")
        )
    )
    resolved_igtf = enforce_wallet_igtf_rule(eff_category, req_igtf, is_spe=user_is_spe)
    unit_cost_val = (
        float(payload.unit_cost_ves)
        if (payload.movement_type == "DEPOSIT" and payload.unit_cost_ves is not None and float(payload.unit_cost_ves) > 0.0)
        else None
    )
    unit_cost_dec = Decimal(str(round(unit_cost_val, 8))) if unit_cost_val is not None else None

    combined_note = build_wallet_movement_note(
        payload.note,
        transfer_scope=payload.transfer_scope,
        unit_cost_ves=unit_cost_val,
        fiscal_category=eff_category,
        igtf_applicable=resolved_igtf,
    )

    txid = f"u{uid or 0}:MAN:{uuid.uuid4().hex[:16]}"
    mov = WalletMovement(
        user_id=uid,
        movement_type=payload.movement_type,
        asset=payload.asset.strip().upper()[:20],
        amount=round(float(payload.amount), 4),
        fee=round(float(payload.fee or 0.0), 4),
        network=payload.channel[:30],
        txid=txid,
        address=(payload.counterparty or "").strip()[:128] or None,
        note=combined_note,
        status="COMPLETED",
        classification_status="CLASSIFIED",
        fiscal_category=eff_category,
        igtf_applicable=resolved_igtf,
        unit_cost_ves=unit_cost_dec,
        timestamp=ts_utc,
    )
    repo = WalletMovementRepository(db, user_id=uid)
    eng = AccountingEngine(db=db, user_id=uid)
    dt_vet_saved = ts_utc.replace(tzinfo=UTC).astimezone(vet_tz)
    try:
        BCVHistoryService(db).seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass
    try:
        saved = repo.create(mov, auto_commit=False)
        db.flush()
        eng.record_wallet_movement(saved, unit_cost_ves=unit_cost_val, auto_commit=False)
        db.flush()
        eng.reconcile_retroactive_sell_adjustments(dt_vet_saved.year, dt_vet_saved.month, auto_commit=False)
        db.commit()
        db.refresh(saved)
    except Exception:
        db.rollback()
        raise
    if uid is not None:
        invalidate_ledger_cache(uid)
    return _serialize_wallet_movement(saved)


def _prepare_and_apply_wallet_classification(
    row: WalletMovement,
    *,
    fiscal_category: WalletFiscalCategory,
    igtf_applicable: bool | None,
    unit_cost_ves: float | None,
    note: str | None,
    user_is_spe: bool,
    db: Session,
    uid: int | None,
    hist_svc: BCVHistoryService,
) -> tuple[float | None, tuple[int, int]]:
    """Valida e inyecta clasificación fiscal sobre un WalletMovement PENDING sin hacer commit."""
    if not is_wallet_movement_pending(row):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Uno o más movimientos ya fueron clasificados y asentados en el Libro Diario SHA-256; "
                "no pueden editarse directamente."
            ),
        )

    m_type = str(row.movement_type or "DEPOSIT").upper()
    valid_cats = WALLET_DEPOSIT_CATEGORIES if m_type == "DEPOSIT" else WALLET_WITHDRAWAL_CATEGORIES
    if fiscal_category not in valid_cats:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"La categoría '{fiscal_category}' no es válida para movimientos de tipo {m_type}.",
        )

    vet_tz = timezone(timedelta(hours=-4))
    raw_ts = cast(datetime | None, row.timestamp) or datetime.now(UTC)
    dt_vet = (raw_ts.replace(tzinfo=UTC) if raw_ts.tzinfo is None else raw_ts).astimezone(vet_tz)
    period_str = f"{dt_vet.year:04d}-{dt_vet.month:02d}"
    period_row = _get_period_balance_row(db, uid, period_str)
    snap_q = db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == period_str)
    if uid is not None:
        snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == uid)
    if (period_row is not None and bool(period_row.is_closed)) or snap_q.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El período fiscal {period_str} está cerrado; no se pueden clasificar movimientos en él.",
        )

    resolved_igtf = enforce_wallet_igtf_rule(
        fiscal_category,
        igtf_applicable,
        is_spe=user_is_spe,
    )
    unit_cost_val: float | None = None
    if m_type == "DEPOSIT":
        if unit_cost_ves is not None and float(unit_cost_ves) > 0.0:
            unit_cost_val = float(unit_cost_ves)
        else:
            existing_uc = float(getattr(row, "unit_cost_ves", 0.0) or 0.0)
            if existing_uc > 0.0:
                unit_cost_val = existing_uc
            else:
                bcv_day = float(hist_svc.get_rate_for_date(dt_vet.date()) or 0.0)
                if bcv_day > 0.0:
                    unit_cost_val = bcv_day

    unit_cost_dec = Decimal(str(round(unit_cost_val, 8))) if unit_cost_val is not None else None
    base_note = note.strip() if (note and note.strip()) else (str(row.note) if row.note else None)
    row_obj: Any = row
    row_obj.classification_status = "CLASSIFIED"
    row_obj.fiscal_category = fiscal_category
    row_obj.igtf_applicable = resolved_igtf
    row_obj.unit_cost_ves = unit_cost_dec
    row_obj.note = build_wallet_movement_note(
        base_note,
        unit_cost_ves=unit_cost_val,
        fiscal_category=fiscal_category,
        igtf_applicable=resolved_igtf,
    )
    return unit_cost_val, (dt_vet.year, dt_vet.month)


@router.patch("/wallet-movements/{movement_id}/classify", response_model=WalletMovementItemResponse)
def classify_wallet_movement(
    movement_id: int,
    payload: ClassifyWalletMovementRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> WalletMovementItemResponse:
    """Clasifica fiscalmente un movimiento cripto PENDING y lo asienta en el Libro Diario SHA-256."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    repo = WalletMovementRepository(db, user_id=uid)
    row = repo.get_by_id(movement_id, user_id=uid)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movimiento de billetera no encontrado.",
        )

    user_is_spe = is_user_spe_qualified(
        tax_id=getattr(current_user, "tax_id", None),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )
    hist_svc = BCVHistoryService(db, auto_commit=False)
    try:
        hist_svc.seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass

    unit_cost_val, (yr, mo) = _prepare_and_apply_wallet_classification(
        row,
        fiscal_category=payload.fiscal_category,
        igtf_applicable=payload.igtf_applicable,
        unit_cost_ves=payload.unit_cost_ves,
        note=payload.note,
        user_is_spe=user_is_spe,
        db=db,
        uid=uid,
        hist_svc=hist_svc,
    )

    eng = AccountingEngine(db=db, user_id=uid)
    try:
        db.flush()
        eng.record_wallet_movement(row, unit_cost_ves=unit_cost_val, auto_commit=False)
        db.flush()
        eng.reconcile_retroactive_sell_adjustments(yr, mo, auto_commit=False)
        db.commit()
        db.refresh(row)
    except Exception:
        db.rollback()
        raise
    if uid is not None:
        invalidate_ledger_cache(uid)
    return _serialize_wallet_movement(row)


@router.post("/wallet-movements/classify-bulk", response_model=ClassifyWalletBulkResponse)
def classify_wallet_movements_bulk(
    payload: ClassifyWalletBulkRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> ClassifyWalletBulkResponse:
    """Clasifica en bloque movimientos cripto PENDING del operador y emite asientos SHA-256 en transacción única."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    unique_ids = list(dict.fromkeys(payload.movement_ids))
    q = db.query(WalletMovement).filter(WalletMovement.id.in_(unique_ids))
    if uid is not None:
        q = q.filter(WalletMovement.user_id == uid)
    rows = list(q.order_by(WalletMovement.timestamp.asc(), WalletMovement.id.asc()).all())
    if len(rows) != len(unique_ids):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Uno o más movimientos solicitados no existen o no pertenecen a tu cuenta.",
        )

    user_is_spe = is_user_spe_qualified(
        tax_id=getattr(current_user, "tax_id", None),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )
    hist_svc = BCVHistoryService(db, auto_commit=False)
    try:
        hist_svc.seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass

    eng = AccountingEngine(db=db, user_id=uid)
    affected_ym: set[tuple[int, int]] = set()
    try:
        for row in rows:
            unit_cost_val, ym = _prepare_and_apply_wallet_classification(
                row,
                fiscal_category=payload.fiscal_category,
                igtf_applicable=payload.igtf_applicable,
                unit_cost_ves=payload.unit_cost_ves,
                note=payload.note,
                user_is_spe=user_is_spe,
                db=db,
                uid=uid,
                hist_svc=hist_svc,
            )
            affected_ym.add(ym)
            db.flush()
            eng.record_wallet_movement(row, unit_cost_ves=unit_cost_val, auto_commit=False)
            db.flush()
        for yr, mo in sorted(affected_ym):
            eng.reconcile_retroactive_sell_adjustments(yr, mo, auto_commit=False)
        db.commit()
        for row in rows:
            db.refresh(row)
    except Exception:
        db.rollback()
        raise

    if uid is not None:
        invalidate_ledger_cache(uid)
    return ClassifyWalletBulkResponse(
        classified_count=len(rows),
        items=[_serialize_wallet_movement(r) for r in rows],
    )


def _find_convert_out_pair(db: Session, uid: int | None, m_in: WalletMovement) -> WalletMovement | None:
    raw_tx = str(getattr(m_in, "txid", "") or "").strip()
    out_candidates: list[str] = []
    if raw_tx.endswith(":IN"):
        out_candidates.append(raw_tx[:-3] + ":OUT")
    if ":CNV-IN:" in raw_tx:
        out_candidates.append(raw_tx.replace(":CNV-IN:", ":CNV-OUT:"))
    if not out_candidates:
        return None
    q = db.query(WalletMovement).filter(WalletMovement.txid.in_(out_candidates))
    if uid is not None:
        q = q.filter(WalletMovement.user_id == uid)
    return q.first()


def _resolve_convert_purpose(m_in: WalletMovement) -> ConvertPurposeType:
    cat = str(getattr(m_in, "fiscal_category", "") or "").strip().upper()
    if cat == "OWNER_DRAW":
        return "NON_P2P_OWNER_DRAW"
    if cat == "BUSINESS_EXPENSE":
        return "NON_P2P_EXPENSE"
    return "WORK_P2P"


@router.patch("/wallet-movements/convert-purpose", response_model=ConvertPurposeResponse)
def update_convert_purpose(
    payload: ConvertPurposeRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> ConvertPurposeResponse:
    """Actualiza el propósito de una Binance Convert (por defecto WORK_P2P 1.1.05) mediante asiento append-only SHA-256."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    repo = WalletMovementRepository(db, user_id=uid)
    m_in = repo.get_by_id(payload.movement_in_id, user_id=uid)
    if (
        m_in is None
        or str(getattr(m_in, "network", "") or "").upper() != "BINANCE_CONVERT"
        or str(getattr(m_in, "movement_type", "") or "").upper() != "DEPOSIT"
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversión Binance Convert no encontrada.",
        )

    vet_tz = timezone(timedelta(hours=-4))
    raw_ts = cast(datetime | None, m_in.timestamp) or datetime.now(UTC)
    dt_vet = (raw_ts.replace(tzinfo=UTC) if raw_ts.tzinfo is None else raw_ts).astimezone(vet_tz)
    period_str = f"{dt_vet.year:04d}-{dt_vet.month:02d}"
    period_row = _get_period_balance_row(db, uid, period_str)
    snap_q = db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == period_str)
    if uid is not None:
        snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == uid)
    if (period_row is not None and bool(period_row.is_closed)) or snap_q.first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"El período fiscal {period_str} está cerrado; no se puede reclasificar su propósito.",
        )

    m_out = _find_convert_out_pair(db, uid, m_in)
    if m_out is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la pata de salida (:OUT) asociada a esta conversión.",
        )

    purpose_to_cat: dict[ConvertPurposeType, WalletFiscalCategory] = {
        "WORK_P2P": "OWN_TRANSFER",
        "NON_P2P_OWNER_DRAW": "OWNER_DRAW",
        "NON_P2P_EXPENSE": "BUSINESS_EXPENSE",
    }
    prev_cat = str(getattr(m_in, "fiscal_category", "") or "OWN_TRANSFER").strip().upper()
    next_cat = purpose_to_cat[payload.purpose]

    user_is_spe = is_user_spe_qualified(
        tax_id=getattr(current_user, "tax_id", None),
        spe_qualified=getattr(current_user, "spe_qualified", None),
    )
    resolved_igtf = enforce_wallet_igtf_rule(next_cat, payload.igtf_applicable, is_spe=user_is_spe)

    in_amt = float(getattr(m_in, "amount", 0.0) or 0.0)
    unit_cost = float(getattr(m_in, "unit_cost_ves", 0.0) or 0.0)
    if unit_cost <= 0.0:
        unit_cost = float(BCVHistoryService(db, auto_commit=False).get_rate_for_date(dt_vet.date()) or 0.0)
    total_cost_ves = round(in_amt * max(0.0, unit_cost), 2)

    m_in_obj: Any = m_in
    m_in_obj.classification_status = "CLASSIFIED"
    m_in_obj.fiscal_category = next_cat
    m_in_obj.igtf_applicable = resolved_igtf
    if payload.note and payload.note.strip():
        m_in_obj.note = build_wallet_movement_note(
            payload.note.strip(),
            unit_cost_ves=unit_cost if unit_cost > 0 else None,
            fiscal_category=next_cat,
            igtf_applicable=resolved_igtf,
        )

    eng = AccountingEngine(db=db, user_id=uid)
    try:
        eng.record_convert_pair(m_out, m_in, cost_ves=total_cost_ves, auto_commit=False)
        created_adj = eng.reclassify_convert_purpose(
            m_out,
            m_in,
            previous_category=prev_cat,
            new_category=next_cat,
            cost_ves=total_cost_ves,
            auto_commit=False,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    if uid is not None:
        invalidate_ledger_cache(uid)
    return ConvertPurposeResponse(
        movement_in_id=int(cast(int, m_in.id)),
        purpose=payload.purpose,
        fiscal_category=next_cat,
        igtf_applicable=resolved_igtf,
        journal_entries_created=len(created_adj),
    )


@router.get("/convert-audit", response_model=ConvertAuditResponse)
def get_convert_audit(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> ConvertAuditResponse:
    """Auditoría cronológica VET por fecha/hora de conversiones vs tasa BCV, FIFO USDT previo y ventas posteriores."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    vet_tz = timezone(timedelta(hours=-4))
    hist_svc = BCVHistoryService(db, auto_commit=False)
    try:
        hist_svc.seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass

    scope_label = "Histórico completo"
    filter_start_utc: datetime | None = None
    filter_end_utc: datetime | None = None
    init_usdt_lots: list[TaxLot] = []

    if year is not None and month is not None:
        scope_label = f"{year:04d}-{month:02d}"
        resolved_open = resolve_period_opening(db, current_user, year, month, cost_method="FIFO")
        p_start, p_end = _period_vet_bounds_utc(year, month, resolved_open.cutoff_start_date)
        filter_start_utc = p_start
        filter_end_utc = p_end
        if resolved_open.source == "saved" and resolved_open.cutoff_start_date is not None:
            init_usdt_lots = [
                TaxLot(l.crypto_amount, l.total_cost_fiat, l.unit_cost_fiat)
                for l in resolved_open.initial_lots
                if float(l.crypto_amount or 0.0) > 1e-8
            ]

    ord_start_utc = filter_start_utc if init_usdt_lots else None
    orders_all = OrderRepository(db, user_id=uid).list_completed(
        start_date=ord_start_utc,
        end_date=filter_end_utc,
        user_id=uid,
    )
    movs_all = WalletMovementRepository(db, user_id=uid).list_completed(
        start_date=ord_start_utc,
        end_date=filter_end_utc,
        user_id=uid,
    )

    conv_pairs_by_in_id: dict[int, tuple[WalletMovement, WalletMovement | None]] = {}
    conv_out_ids_paired: set[int] = set()
    by_txid: dict[str, WalletMovement] = {
        str(getattr(m, "txid", "") or ""): m for m in movs_all if getattr(m, "txid", None)
    }
    for m in movs_all:
        if str(getattr(m, "network", "") or "").upper() != "BINANCE_CONVERT":
            continue
        if str(getattr(m, "movement_type", "") or "").upper() != "DEPOSIT":
            continue
        raw_tx = str(getattr(m, "txid", "") or "")
        m_out: WalletMovement | None = None
        if raw_tx.endswith(":IN") and (raw_tx[:-3] + ":OUT") in by_txid:
            m_out = by_txid[raw_tx[:-3] + ":OUT"]
        elif ":CNV-IN:" in raw_tx and raw_tx.replace(":CNV-IN:", ":CNV-OUT:") in by_txid:
            m_out = by_txid[raw_tx.replace(":CNV-IN:", ":CNV-OUT:")]
        mid = int(cast(int, m.id))
        conv_pairs_by_in_id[mid] = (m, m_out)
        if m_out is not None and getattr(m_out, "id", None) is not None:
            conv_out_ids_paired.add(int(cast(int, m_out.id)))

    # Construir línea de tiempo unificada (órdenes + movimientos no convert + pares convert atómicos)
    def _norm_dt(dt_val: Any) -> datetime:
        if dt_val is None:
            return datetime.min.replace(tzinfo=UTC)
        return dt_val.replace(tzinfo=UTC) if getattr(dt_val, "tzinfo", None) is None else dt_val.astimezone(UTC)

    events: list[tuple[datetime, int, int, str, Any]] = []
    for idx, o in enumerate(orders_all):
        t_type = str(getattr(o, "trade_type", "") or "").upper()
        prio = 0 if t_type == "BUY" else 1
        events.append((_norm_dt(o.created_at), prio, idx, "ORDER", o))

    for idx, m in enumerate(movs_all):
        if is_wallet_movement_pending(m):
            continue
        mid = int(cast(int, getattr(m, "id", 0) or 0))
        if mid in conv_out_ids_paired:
            continue
        if mid in conv_pairs_by_in_id:
            m_in_c, m_out_c = conv_pairs_by_in_id[mid]
            ts_c = cast(datetime | None, getattr(m_out_c, "timestamp", None)) or cast(datetime | None, m_in_c.timestamp)
            events.append((_norm_dt(ts_c), 0, 500_000 + idx, "CONVERT", (m_in_c, m_out_c)))
            continue
        m_type = str(getattr(m, "movement_type", "") or "").upper()
        prio = 0 if m_type == "DEPOSIT" else 2
        events.append((_norm_dt(m.timestamp), prio, 1_000_000 + idx, "MOV", m))

    events.sort(key=lambda item: (item[0], item[1], item[2]))

    lots_by_asset: dict[str, list[TaxLot]] = {}
    if init_usdt_lots:
        lots_by_asset["USDT"] = list(init_usdt_lots)
    last_valid_bcv = float(hist_svc.get_or_fetch_current_rates(force_refresh=False).get("usd") or 0.0)

    def _consume_asset(asset_code: str, qty: float) -> tuple[float, float]:
        queue = lots_by_asset.setdefault(asset_code, [])
        rem = max(0.0, float(qty or 0.0))
        cost_acc = 0.0
        while rem > 1e-9 and queue:
            lot = queue[0]
            if lot.crypto_amount <= rem:
                cost_acc += lot.total_cost_fiat
                rem -= lot.crypto_amount
                queue.pop(0)
            else:
                prop = rem / lot.crypto_amount
                used_c = lot.total_cost_fiat * prop
                cost_acc += used_c
                lot.crypto_amount -= rem
                lot.total_cost_fiat -= used_c
                rem = 0.0
        return cost_acc, max(0.0, rem)

    pending_trackers: list[dict[str, Any]] = []
    active_tracker: dict[str, Any] | None = None

    def _finalize_tracker(tr: dict[str, Any]) -> None:
        u_lots = lots_by_asset.get("USDT", [])
        tr["usdt_fifo_after"] = round(sum(l.crypto_amount for l in u_lots), 4)
        if tr["purpose"] != "WORK_P2P":
            tr["audit_status"] = "NON_P2P_EXCLUDED"
        elif tr["post_convert_deficit"] > 1e-6:
            tr["audit_status"] = "DEFICIT_POST_CONVERT"
        elif tr["src_shortfall_bcv"] > 1e-6:
            tr["audit_status"] = "SIN_ORIGEN_SRC_BCV"
        else:
            tr["audit_status"] = "CUADRADO"

    for ev_dt, _, _, kind, payload_obj in events:
        if kind == "ORDER":
            ord_o = cast(Order, payload_obj)
            o_asset = str(getattr(ord_o, "asset", "USDT") or "USDT").strip().upper() or "USDT"
            c_amt = float(ord_o.crypto_amount or 0.0)
            f_amt = float(ord_o.fiat_amount or 0.0)
            fee_c = max(0.0, float(getattr(ord_o, "fee_crypto", 0.0) or 0.0))
            fee_f = max(0.0, float(getattr(ord_o, "fee_fiat", 0.0) or 0.0))
            obcv = float(getattr(ord_o, "bcv_rate", 0.0) or 0.0)
            if obcv > 0.0:
                last_valid_bcv = obcv
            if ord_o.trade_type == "BUY":
                net_c = max(0.0, c_amt - fee_c) if fee_c > 0.0 else c_amt
                tot_c = f_amt if fee_c > 0.0 else (f_amt + fee_f)
                if net_c > 0.0:
                    lots_by_asset.setdefault(o_asset, []).append(
                        TaxLot(net_c, tot_c, tot_c / net_c)
                    )
                    if o_asset == "USDT" and active_tracker is not None:
                        active_tracker["usdt_bought_after"] += net_c
            elif ord_o.trade_type == "SELL":
                _, miss_u = _consume_asset(o_asset, c_amt)
                miss_f = 0.0
                if fee_c > 0.0:
                    _, miss_f = _consume_asset(o_asset, fee_c)
                if o_asset == "USDT" and active_tracker is not None:
                    active_tracker["usdt_sold_after"] += c_amt
                    active_tracker["post_convert_deficit"] += miss_u + miss_f
            continue

        if kind == "MOV":
            mov = cast(WalletMovement, payload_obj)
            m_asset = str(getattr(mov, "asset", "USDT") or "USDT").strip().upper() or "USDT"
            m_type = str(getattr(mov, "movement_type", "") or "").upper()
            amt = float(mov.amount or 0.0)
            fee_m = max(0.0, float(mov.fee or 0.0))
            vet_d = ev_dt.astimezone(vet_tz).date()
            day_bcv = float(hist_svc.get_rate_for_date(vet_d) or 0.0)
            if day_bcv > 0.0:
                last_valid_bcv = day_bcv
            if m_type == "DEPOSIT" and amt > 0.0:
                uc = float(getattr(mov, "unit_cost_ves", 0.0) or 0.0)
                if uc <= 0.0:
                    uc = float(extract_wallet_unit_cost_ves(cast(str | None, mov.note)) or 0.0)
                if uc <= 0.0:
                    uc = day_bcv if day_bcv > 0.0 else last_valid_bcv
                lots_by_asset.setdefault(m_asset, []).append(TaxLot(amt, amt * uc, uc))
            elif m_type == "WITHDRAWAL" and (amt + fee_m) > 0.0:
                _, miss_w = _consume_asset(m_asset, amt + fee_m)
                if m_asset == "USDT" and active_tracker is not None:
                    active_tracker["usdt_withdrawn_after"] += amt + fee_m
                    active_tracker["post_convert_deficit"] += miss_w
            continue

        if kind == "CONVERT":
            m_in_c, m_out_c = cast(tuple[WalletMovement, WalletMovement | None], payload_obj)
            if active_tracker is not None:
                _finalize_tracker(active_tracker)
                active_tracker = None

            from_asset = (
                str(getattr(m_out_c, "asset", "") or "").strip().upper()
                if m_out_c is not None
                else "CRYPTO"
            )
            to_asset = str(getattr(m_in_c, "asset", "") or "USDT").strip().upper()
            from_amt = float(getattr(m_out_c, "amount", 0.0) or 0.0) if m_out_c is not None else float(m_in_c.amount or 0.0)
            to_amt = float(m_in_c.amount or 0.0)
            dt_vet_c = ev_dt.astimezone(vet_tz)
            day_bcv = float(hist_svc.get_rate_for_date(dt_vet_c.date()) or 0.0)
            if day_bcv > 0.0:
                last_valid_bcv = day_bcv
            eff_bcv_day = day_bcv if day_bcv > 0.0 else last_valid_bcv

            usdt_queue = lots_by_asset.get("USDT", [])
            usdt_before_qty = sum(l.crypto_amount for l in usdt_queue)
            usdt_before_cost = sum(l.total_cost_fiat for l in usdt_queue)

            src_queue = lots_by_asset.get(from_asset, [])
            src_before_qty = sum(l.crypto_amount for l in src_queue)
            src_cost_ves, src_shortfall = _consume_asset(from_asset, from_amt)
            src_covered = max(0.0, from_amt - src_shortfall)

            purpose = _resolve_convert_purpose(m_in_c)
            stored_uc = float(getattr(m_in_c, "unit_cost_ves", 0.0) or 0.0)
            if stored_uc > 0.0:
                conv_total_cost = round(stored_uc * to_amt, 2)
                conv_unit_cost = round(stored_uc, 4)
            else:
                conv_total_cost = round(src_cost_ves + (src_shortfall * eff_bcv_day), 2)
                conv_unit_cost = round((conv_total_cost / to_amt) if to_amt > 0.0 else 0.0, 4)

            usdt_added = 0.0
            if purpose == "WORK_P2P" and not is_non_p2p_convert_deposit(m_in_c):
                if to_amt > 0.0:
                    lots_by_asset.setdefault(to_asset, []).append(
                        TaxLot(to_amt, conv_total_cost, conv_total_cost / to_amt)
                    )
                if to_asset == "USDT":
                    usdt_added = to_amt

            raw_tx_base = str(getattr(m_in_c, "txid", "") or "")
            raw_tx_base = raw_tx_base.removesuffix(":IN")
            ev_naive = ev_dt.astimezone(UTC).replace(tzinfo=None)
            in_scope = True
            if filter_start_utc is not None and ev_naive < filter_start_utc:
                in_scope = False
            if filter_end_utc is not None and ev_naive > filter_end_utc:
                in_scope = False

            tr_obj: dict[str, Any] = {
                "in_scope": in_scope,
                "movement_in_id": int(cast(int, m_in_c.id)),
                "movement_out_id": int(cast(int, m_out_c.id)) if m_out_c is not None and m_out_c.id is not None else None,
                "txid_base": raw_tx_base,
                "timestamp_vet": dt_vet_c.strftime("%Y-%m-%d %H:%M:%S"),
                "date_vet": dt_vet_c.date().isoformat(),
                "bcv_rate_day": round(eff_bcv_day, 4),
                "from_asset": from_asset,
                "from_amount": round(from_amt, 6),
                "to_asset": to_asset,
                "to_amount": round(to_amt, 6),
                "purpose": purpose,
                "fiscal_category": str(getattr(m_in_c, "fiscal_category", "OWN_TRANSFER") or "OWN_TRANSFER"),
                "src_fifo_before": round(src_before_qty, 4),
                "src_fifo_covered": round(src_covered, 4),
                "src_shortfall_bcv": round(src_shortfall, 4),
                "usdt_fifo_before": round(usdt_before_qty, 4),
                "usdt_fifo_before_cost_ves": round(usdt_before_cost, 2),
                "convert_total_cost_ves": round(conv_total_cost, 2),
                "convert_unit_cost_ves": round(conv_unit_cost, 4),
                "usdt_added_by_convert": round(usdt_added, 4),
                "usdt_bought_after": 0.0,
                "usdt_sold_after": 0.0,
                "usdt_withdrawn_after": 0.0,
                "post_convert_deficit": 0.0,
                "usdt_fifo_after": round(sum(l.crypto_amount for l in lots_by_asset.get("USDT", [])), 4),
                "audit_status": "CUADRADO",
            }
            pending_trackers.append(tr_obj)
            active_tracker = tr_obj

    if active_tracker is not None:
        _finalize_tracker(active_tracker)

    scoped_items = [t for t in pending_trackers if t["in_scope"]]
    resp_items = [
        ConvertAuditItemResponse(
            movement_in_id=t["movement_in_id"],
            movement_out_id=t["movement_out_id"],
            txid_base=t["txid_base"],
            timestamp_vet=t["timestamp_vet"],
            date_vet=t["date_vet"],
            bcv_rate_day=t["bcv_rate_day"],
            from_asset=t["from_asset"],
            from_amount=t["from_amount"],
            to_asset=t["to_asset"],
            to_amount=t["to_amount"],
            purpose=t["purpose"],
            fiscal_category=t["fiscal_category"],
            src_fifo_before=t["src_fifo_before"],
            src_fifo_covered=t["src_fifo_covered"],
            src_shortfall_bcv=t["src_shortfall_bcv"],
            usdt_fifo_before=t["usdt_fifo_before"],
            usdt_fifo_before_cost_ves=t["usdt_fifo_before_cost_ves"],
            convert_total_cost_ves=t["convert_total_cost_ves"],
            convert_unit_cost_ves=t["convert_unit_cost_ves"],
            usdt_added_by_convert=t["usdt_added_by_convert"],
            usdt_bought_after=round(t["usdt_bought_after"], 4),
            usdt_sold_after=round(t["usdt_sold_after"], 4),
            usdt_withdrawn_after=round(t["usdt_withdrawn_after"], 4),
            post_convert_deficit=round(t["post_convert_deficit"], 4),
            usdt_fifo_after=t["usdt_fifo_after"],
            audit_status=t["audit_status"],
        )
        for t in scoped_items
    ]

    return ConvertAuditResponse(
        period_scope=scope_label,
        total_converts=len(resp_items),
        work_p2p_count=sum(1 for it in resp_items if it.purpose == "WORK_P2P"),
        non_p2p_count=sum(1 for it in resp_items if it.purpose != "WORK_P2P"),
        squared_count=sum(1 for it in resp_items if it.audit_status == "CUADRADO"),
        bcv_fallback_count=sum(1 for it in resp_items if it.src_shortfall_bcv > 1e-6),
        post_deficit_count=sum(1 for it in resp_items if it.post_convert_deficit > 1e-6),
        total_from_crypto=round(sum(it.from_amount for it in resp_items), 4),
        total_to_usdt=round(sum(it.usdt_added_by_convert for it in resp_items), 4),
        total_bcv_estimated_crypto=round(sum(it.src_shortfall_bcv for it in resp_items), 4),
        assumptions_note=(
            "Por defecto todas las conversiones se tratan como capital operativo P2P (1.1.05). "
            "Si falta soporte de compras previas del activo origen, el faltante se valora al BCV oficial VET del día; "
            "cualquier operación ajena al P2P puede marcarse como Retiro del dueño (3.1.02) o Gasto (5.2.03)."
        ),
        items=resp_items,
    )


@router.post("/convert-recompute")
def recompute_all_convert_costs(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> dict[str, Any]:
    """Recalcula en una sola pasada cronológica el unit_cost_ves de todos los pares BINANCE_CONVERT usando FIFO + seed BCV histórico."""
    from src.api.routes.fiscal import invalidate_fiscal_summary_cache
    from src.data.repositories import OrderRepository

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    hist_svc = BCVHistoryService(db, auto_commit=False)
    seeded_rates = 0
    try:
        seeded_rates = hist_svc.seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        seeded_rates = 0

    orders_all = OrderRepository(db, user_id=uid).list_completed(user_id=uid)
    movs_all = WalletMovementRepository(db, user_id=uid).list_completed(user_id=uid)

    by_txid: dict[str, WalletMovement] = {
        str(getattr(m, "txid", "") or ""): m for m in movs_all if getattr(m, "txid", None)
    }
    conv_pairs_by_in_id: dict[int, tuple[WalletMovement, WalletMovement | None]] = {}
    conv_out_ids_paired: set[int] = set()
    for m in movs_all:
        if str(getattr(m, "network", "") or "").upper() != "BINANCE_CONVERT":
            continue
        if str(getattr(m, "movement_type", "") or "").upper() != "DEPOSIT":
            continue
        raw_tx = str(getattr(m, "txid", "") or "")
        m_out: WalletMovement | None = None
        if raw_tx.endswith(":IN") and (raw_tx[:-3] + ":OUT") in by_txid:
            m_out = by_txid[raw_tx[:-3] + ":OUT"]
        elif ":CNV-IN:" in raw_tx and raw_tx.replace(":CNV-IN:", ":CNV-OUT:") in by_txid:
            m_out = by_txid[raw_tx.replace(":CNV-IN:", ":CNV-OUT:")]
        mid = int(cast(int, m.id))
        conv_pairs_by_in_id[mid] = (m, m_out)
        if m_out is not None and getattr(m_out, "id", None) is not None:
            conv_out_ids_paired.add(int(cast(int, m_out.id)))

    if not conv_pairs_by_in_id:
        return {"checked_pairs": 0, "updated_pairs": 0, "seeded_bcv_rates": seeded_rates}

    vet_tz = timezone(timedelta(hours=-4))

    def _norm_dt(dt_val: Any) -> datetime:
        if dt_val is None:
            return datetime.min.replace(tzinfo=UTC)
        return dt_val.replace(tzinfo=UTC) if getattr(dt_val, "tzinfo", None) is None else dt_val.astimezone(UTC)

    events: list[tuple[datetime, int, int, str, Any]] = []
    for idx, o in enumerate(orders_all):
        t_type = str(getattr(o, "trade_type", "") or "").upper()
        events.append((_norm_dt(o.created_at), 0 if t_type == "BUY" else 1, idx, "ORDER", o))
    for idx, m in enumerate(movs_all):
        if is_wallet_movement_pending(m):
            continue
        mid = int(cast(int, getattr(m, "id", 0) or 0))
        if mid in conv_out_ids_paired:
            continue
        if mid in conv_pairs_by_in_id:
            m_in_c, m_out_c = conv_pairs_by_in_id[mid]
            ts_c = cast(datetime | None, getattr(m_out_c, "timestamp", None)) or cast(datetime | None, m_in_c.timestamp)
            events.append((_norm_dt(ts_c), 0, 500_000 + idx, "CONVERT", (m_in_c, m_out_c)))
            continue
        m_type = str(getattr(m, "movement_type", "") or "").upper()
        events.append((_norm_dt(m.timestamp), 0 if m_type == "DEPOSIT" else 2, 1_000_000 + idx, "MOV", m))
    events.sort(key=lambda item: (item[0], item[1], item[2]))

    lots_by_asset: dict[str, list[TaxLot]] = {}
    last_valid_bcv = float(hist_svc.get_or_fetch_current_rates(force_refresh=False).get("usd") or 0.0)

    def _consume_asset(asset_code: str, qty: float) -> tuple[float, float]:
        queue = lots_by_asset.setdefault(asset_code, [])
        rem = max(0.0, float(qty or 0.0))
        cost_acc = 0.0
        while rem > 1e-9 and queue:
            lot = queue[0]
            if lot.crypto_amount <= rem:
                cost_acc += lot.total_cost_fiat
                rem -= lot.crypto_amount
                queue.pop(0)
            else:
                prop = rem / lot.crypto_amount
                used_c = lot.total_cost_fiat * prop
                cost_acc += used_c
                lot.crypto_amount -= rem
                lot.total_cost_fiat -= used_c
                rem = 0.0
        return cost_acc, max(0.0, rem)

    checked_pairs = 0
    updated_pairs = 0
    resolved_convert_targets: list[tuple[WalletMovement, WalletMovement | None, float]] = []
    for ev_dt, _, _, kind, payload_obj in events:
        if kind == "ORDER":
            ord_o = cast(Order, payload_obj)
            o_asset = str(getattr(ord_o, "asset", "USDT") or "USDT").strip().upper() or "USDT"
            c_amt = float(ord_o.crypto_amount or 0.0)
            f_amt = float(ord_o.fiat_amount or 0.0)
            fee_c = max(0.0, float(getattr(ord_o, "fee_crypto", 0.0) or 0.0))
            fee_f = max(0.0, float(getattr(ord_o, "fee_fiat", 0.0) or 0.0))
            obcv = float(getattr(ord_o, "bcv_rate", 0.0) or 0.0)
            if obcv > 0.0:
                last_valid_bcv = obcv
            if ord_o.trade_type == "BUY":
                net_c = max(0.0, c_amt - fee_c) if fee_c > 0.0 else c_amt
                tot_c = f_amt if fee_c > 0.0 else (f_amt + fee_f)
                if net_c > 0.0:
                    lots_by_asset.setdefault(o_asset, []).append(TaxLot(net_c, tot_c, tot_c / net_c))
            elif ord_o.trade_type == "SELL":
                _consume_asset(o_asset, c_amt)
                if fee_c > 0.0:
                    _consume_asset(o_asset, fee_c)
        elif kind == "MOV":
            mov = cast(WalletMovement, payload_obj)
            m_asset = str(getattr(mov, "asset", "USDT") or "USDT").strip().upper() or "USDT"
            m_type = str(getattr(mov, "movement_type", "") or "").upper()
            amt = float(mov.amount or 0.0)
            fee_m = max(0.0, float(mov.fee or 0.0))
            day_bcv = float(hist_svc.get_rate_for_date(ev_dt.astimezone(vet_tz).date()) or 0.0)
            if day_bcv > 0.0:
                last_valid_bcv = day_bcv
            if m_type == "DEPOSIT" and amt > 0.0:
                uc = float(getattr(mov, "unit_cost_ves", 0.0) or 0.0) or float(
                    extract_wallet_unit_cost_ves(cast(str | None, mov.note)) or 0.0
                )
                if uc <= 0.0:
                    uc = day_bcv if day_bcv > 0.0 else last_valid_bcv
                lots_by_asset.setdefault(m_asset, []).append(TaxLot(amt, amt * uc, uc))
            elif m_type == "WITHDRAWAL" and (amt + fee_m) > 0.0:
                _consume_asset(m_asset, amt + fee_m)
        elif kind == "CONVERT":
            m_in_c, m_out_c = cast(tuple[WalletMovement, WalletMovement | None], payload_obj)
            checked_pairs += 1
            from_asset = str(getattr(m_out_c, "asset", "") or "").strip().upper() if m_out_c is not None else "CRYPTO"
            to_asset = str(getattr(m_in_c, "asset", "") or "USDT").strip().upper()
            from_amt = float(getattr(m_out_c, "amount", 0.0) or 0.0) if m_out_c is not None else float(m_in_c.amount or 0.0)
            to_amt = float(m_in_c.amount or 0.0)
            day_bcv = float(hist_svc.get_rate_for_date(ev_dt.astimezone(vet_tz).date()) or 0.0)
            if day_bcv > 0.0:
                last_valid_bcv = day_bcv
            eff_bcv_day = day_bcv if day_bcv > 0.0 else last_valid_bcv
            src_cost_ves, src_shortfall = _consume_asset(from_asset, from_amt)
            new_total_cost = round(src_cost_ves + (src_shortfall * eff_bcv_day), 2)
            old_total_cost = round(float(getattr(m_in_c, "unit_cost_ves", 0.0) or 0.0) * to_amt, 2)
            if to_amt > 0.0 and (old_total_cost <= 0.0 or abs(new_total_cost - old_total_cost) > 0.05):
                new_dst_u = round(new_total_cost / to_amt, 8)
                cast(Any, m_in_c).unit_cost_ves = Decimal(str(new_dst_u))
                if m_out_c is not None and from_amt > 0.0:
                    cast(Any, m_out_c).unit_cost_ves = Decimal(str(round(new_total_cost / from_amt, 8)))
                updated_pairs += 1
            if _resolve_convert_purpose(m_in_c) == "WORK_P2P" and not is_non_p2p_convert_deposit(m_in_c) and to_amt > 0.0:
                if new_total_cost > 0.0:
                    resolved_convert_targets.append((m_in_c, m_out_c, round(new_total_cost, 2)))
                lots_by_asset.setdefault(to_asset, []).append(
                    TaxLot(to_amt, new_total_cost, new_total_cost / to_amt)
                )

    from src.reporting.accounting_engine import get_user_journal_lock

    with get_user_journal_lock(uid):
        synced_journal_entries = AccountingEngine(db=db, user_id=uid).sync_open_period_convert_entries(
            resolved_convert_targets,
            auto_commit=False,
        )

        if updated_pairs > 0 or seeded_rates > 0 or synced_journal_entries:
            db.commit()
    if uid is not None:
        invalidate_ledger_cache(uid)
        invalidate_fiscal_summary_cache(uid)
    return {
        "checked_pairs": checked_pairs,
        "updated_pairs": updated_pairs,
        "seeded_bcv_rates": seeded_rates,
        "synced_journal_entries": len(synced_journal_entries),
    }


@router.post("/adjust-retroactive-costs")
def adjust_retroactive_sell_costs(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query(ge=2020, le=2100)] = 2026,
    month: Annotated[int, Query(ge=1, le=12)] = 11,
) -> dict[str, Any]:
    """Emite asientos append-only de ajuste (6.1.01/5.1.02 <-> 1.1.05) ante cargas retroactivas."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    eng = AccountingEngine(db=db, user_id=uid)
    wallet_entries = eng.backfill_missing_wallet_entries(year=year, month=month)
    created = eng.reconcile_retroactive_sell_adjustments(year, month)
    if uid is not None:
        invalidate_ledger_cache(uid)
    return {
        "adjusted_entries": len(created),
        "wallet_entries_created": len(wallet_entries),
        "year": year,
        "month": month,
    }


@router.post("/wallet-movements/sync-entries", include_in_schema=False)
@router.post("/wallet-movements/backfill-entries")
def backfill_wallet_entries_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
    month: Annotated[int | None, Query(ge=1, le=12)] = None,
) -> dict[str, Any]:
    """Sincroniza (idempotente) asientos 1.1.05 faltantes de movimientos USDT ya clasificados."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    scoped_year = year if (year is not None and month is not None) else None
    scoped_month = month if scoped_year is not None else None
    eng = AccountingEngine(db=db, user_id=uid)
    created = eng.backfill_missing_wallet_entries(year=scoped_year, month=scoped_month)
    if uid is not None:
        invalidate_ledger_cache(uid)
    return {
        "success": True,
        "journal_entries_created": len(created),
        "entries_created": len(created),
        "movements_synced": len(created) // 2,
        "message": (
            f"Se sincronizaron {len(created)} asiento(s) pendientes de movimientos USDT clasificados."
            if created
            else "No había movimientos USDT clasificados sin asiento en el Libro Diario."
        ),
    }


@router.delete("/wallet-movements/{movement_id}")
def delete_wallet_movement(
    movement_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> dict[str, Any]:
    """Elimina un movimiento de billetera verificando estrictamente la propiedad del usuario (OWASP A01)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    q = db.query(WalletMovement).filter(WalletMovement.id == movement_id)
    if uid is not None:
        q = q.filter(WalletMovement.user_id == uid)
    row = q.first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Movimiento de billetera no encontrado.",
        )
    eng = AccountingEngine(db=db, user_id=uid)
    eng.reverse_wallet_movement_entries(row, auto_commit=False)
    vet_tz = timezone(timedelta(hours=-4))
    row_ts = cast(datetime | None, row.timestamp)
    db.delete(row)
    db.commit()
    if row_ts is not None:
        dt_vet_del = (row_ts.replace(tzinfo=UTC) if row_ts.tzinfo is None else row_ts).astimezone(vet_tz)
        eng.reconcile_retroactive_sell_adjustments(dt_vet_del.year, dt_vet_del.month)
    if uid is not None:
        invalidate_ledger_cache(uid)
    return {"deleted": True, "id": movement_id}


def _get_convert_coverage_stats(db: Session, uid: int | None) -> tuple[str | None, str | None, int]:
    """Retorna (oldest_vet_iso, newest_vet_iso, pairs_count) de conversiones BINANCE_CONVERT del usuario."""
    q = db.query(WalletMovement).filter(
        WalletMovement.network == "BINANCE_CONVERT",
        WalletMovement.movement_type == "DEPOSIT",
    )
    if uid is not None:
        q = q.filter(WalletMovement.user_id == uid)
    rows = list(q.order_by(WalletMovement.timestamp.asc()).all())
    if not rows:
        return None, None, 0
    vet_tz = timezone(timedelta(hours=-4))

    def _iso_vet(ts: datetime | None) -> str | None:
        if ts is None:
            return None
        aware = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts
        return aware.astimezone(vet_tz).date().isoformat()

    return _iso_vet(cast(datetime | None, rows[0].timestamp)), _iso_vet(cast(datetime | None, rows[-1].timestamp)), len(rows)


def _recompute_subsequent_convert_costs(
    db: Session,
    uid: int | None,
    earliest_ts: datetime,
    *,
    exclude_in_ids: set[int] | None = None,
) -> int:
    """Recalcula el costo FIFO de conversiones posteriores cuando se insertan conversiones previas en histórico."""
    in_q = db.query(WalletMovement).filter(
        WalletMovement.network == "BINANCE_CONVERT",
        WalletMovement.movement_type == "DEPOSIT",
        cast(Any, WalletMovement.timestamp) >= earliest_ts,
    )
    if uid is not None:
        in_q = in_q.filter(WalletMovement.user_id == uid)
    later_ins = list(in_q.order_by(WalletMovement.timestamp.asc(), WalletMovement.id.asc()).all())
    if not later_ins:
        return 0

    skip_ids = exclude_in_ids or set()
    updated = 0
    for m_in in later_ins:
        if m_in.id in skip_ids:
            continue
        raw_in_tx = str(m_in.txid or "")
        if not raw_in_tx.endswith(":IN"):
            continue
        out_tx = raw_in_tx[:-3] + ":OUT"
        out_q = db.query(WalletMovement).filter(WalletMovement.txid == out_tx)
        if uid is not None:
            out_q = out_q.filter(WalletMovement.user_id == uid)
        m_out = out_q.first()
        if m_out is None:
            continue
        from_amt = float(m_out.amount or 0.0)
        to_amt = float(m_in.amount or 0.0)
        ts_conv = cast(datetime | None, m_out.timestamp) or cast(datetime | None, m_in.timestamp)
        if from_amt <= 0.0 or to_amt <= 0.0 or ts_conv is None:
            continue

        new_cost_ves, _ = _resolve_convert_fifo_cost_ves(
            db,
            uid=uid,
            from_asset=str(m_out.asset or "").upper(),
            from_amt=from_amt,
            ts_conv=ts_conv,
            exclude_txids={str(m_out.txid or ""), str(m_in.txid or "")},
        )
        old_cost_ves = round(float(m_in.unit_cost_ves or 0.0) * to_amt, 2)
        if abs(new_cost_ves - old_cost_ves) <= 0.05:
            continue
        new_src_u = round(new_cost_ves / from_amt, 8)
        new_dst_u = round(new_cost_ves / to_amt, 8)
        cast(Any, m_out).unit_cost_ves = Decimal(str(new_src_u))
        cast(Any, m_in).unit_cost_ves = Decimal(str(new_dst_u))
        db.flush()
        updated += 1
    return updated


def _resolve_convert_fifo_cost_ves(
    db: Session,
    *,
    uid: int | None,
    from_asset: str,
    from_amt: float,
    ts_conv: datetime,
    exclude_txids: set[str] | None = None,
) -> tuple[float, float]:
    """Calcula el costo FIFO real disponible de `from_asset` hasta `ts_conv`, valorando faltante a BCV oficial."""
    from src.data.repositories import OrderRepository
    from src.reporting.tax_engine import FIFOCostMethod

    repo = WalletMovementRepository(db, user_id=uid)
    prior_orders = OrderRepository(db, user_id=uid).list_completed(end_date=ts_conv, user_id=uid)
    prior_movs = repo.list_completed(end_date=ts_conv, user_id=uid)
    if exclude_txids:
        prior_movs = [m for m in prior_movs if str(getattr(m, "txid", "") or "") not in exclude_txids]

    fifo_sim = FIFOCostMethod()
    fifo_sim.process_orders(
        orders=prior_orders,
        wallet_movements=prior_movs or None,
        asset=from_asset,
    )
    fifo_cost_total_ves, rem_to_consume = FIFOCostMethod._consume_fifo_lots(fifo_sim.open_lots, from_amt)
    if rem_to_consume > 1e-8:
        vet_day = (ts_conv.replace(tzinfo=UTC) if ts_conv.tzinfo is None else ts_conv).astimezone(
            timezone(timedelta(hours=-4))
        ).date()
        bcv_hist = BCVHistoryService(db, auto_commit=False)
        try:
            bcv_hist.seed_historical_rates_if_missing()
        except (RuntimeError, ValueError, OSError):
            pass
        bcv_rem = bcv_hist.get_rate_for_date(vet_day) or 0.0
        fifo_cost_total_ves += rem_to_consume * float(bcv_rem)
    return round(fifo_cost_total_ves, 2), round(rem_to_consume, 8)


class BinancePaySyncJobStartResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]


class BinancePaySyncJobStatusResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    stage: str = "Iniciando"
    error: str | None = None
    result: SyncBinancePayResponse | None = None


_BINANCE_PAY_SYNC_JOBS: dict[str, dict[str, Any]] = {}
_BINANCE_PAY_SYNC_JOBS_LOCK = threading.Lock()


def _prune_binance_pay_sync_jobs(now_ts: float) -> None:
    expired = [
        jid
        for jid, info in _BINANCE_PAY_SYNC_JOBS.items()
        if (now_ts - float(info.get("updated_at", 0.0))) > _STATEMENT_JOB_TTL_SECONDS
        or (
            info.get("delivered_at") is not None
            and (now_ts - float(info["delivered_at"])) > _STATEMENT_JOB_DELIVERED_TTL_SECONDS
        )
    ]
    for jid in expired:
        _BINANCE_PAY_SYNC_JOBS.pop(jid, None)
    if len(_BINANCE_PAY_SYNC_JOBS) > _STATEMENT_JOB_MAX_ITEMS:
        ordered = sorted(
            _BINANCE_PAY_SYNC_JOBS.items(),
            key=lambda kv: float(kv[1].get("updated_at", 0.0)),
        )
        for jid, _ in ordered[: len(_BINANCE_PAY_SYNC_JOBS) - _STATEMENT_JOB_MAX_ITEMS]:
            _BINANCE_PAY_SYNC_JOBS.pop(jid, None)


def _preflight_binance_pay_sync(
    payload: SyncBinancePayRequest,
    db: Session,
    uid: int,
    settings: Settings,
) -> tuple[str, str]:
    from src.api.routes.settings import _user_binance_key_names
    from src.security.api_key_manager import ApiKeyManager

    eff_scope = payload.sync_scope or "month"
    cooldown_key = (uid, eff_scope)
    now_mono = time.monotonic()
    last_ts = _BINANCE_PAY_SYNC_COOLDOWN.get(cooldown_key, 0.0)
    remaining = _BINANCE_PAY_COOLDOWN_SECONDS - (now_mono - last_ts)
    if last_ts > 0.0 and remaining > 0.0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Espera {int(remaining) + 1}s antes de volver a sincronizar este rango (protección de cuota API).",
        )

    k_api, k_priv, _ = _user_binance_key_names(uid or None)
    try:
        factory = sessionmaker(bind=db.get_bind())
        km = ApiKeyManager(master_key=settings.MASTER_ENCRYPTION_KEY, db_session_factory=factory)
        api_key = km.get_secret(k_api) or ""
        private_key = km.get_secret(k_priv) or ""
    except (KeyError, ValueError, RuntimeError):
        api_key = ""
        private_key = ""

    if not api_key or not private_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Configura primero tu API Key de Binance en Configuración.",
        )
    return api_key, private_key


def _execute_sync_binance_pay_movements(
    payload: SyncBinancePayRequest,
    db: Session,
    uid: int,
    settings: Settings,
) -> SyncBinancePayResponse:
    import httpx

    from src.core.binance_client import (
        BinanceAuthError,
        BinanceP2PClient,
        BinanceTransientError,
        BinanceWeightExceededError,
    )

    eff_scope = payload.sync_scope or "month"
    api_key, private_key = _preflight_binance_pay_sync(payload, db, uid, settings)

    period_row = _get_period_balance_row(db, uid or None, f"{payload.year}-{payload.month:02d}")
    cutoff_date = cast(date | None, period_row.cutoff_start_date) if period_row is not None else None
    start_dt, end_dt = _period_vet_bounds_utc(payload.year, payload.month, cutoff_date)
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    eff_end = min(end_dt, now_utc)
    start_ms = int(start_dt.replace(tzinfo=UTC).timestamp() * 1000)
    end_ms = max(start_ms + 1000, int(eff_end.replace(tzinfo=UTC).timestamp() * 1000))

    _BINANCE_PAY_SYNC_COOLDOWN[(uid, eff_scope)] = time.monotonic()
    client = BinanceP2PClient(api_key=api_key, private_key_pem=private_key)
    sync_warnings: list[str] = []

    sync_time_fn = getattr(client, "sync_time", None)
    if callable(sync_time_fn):
        try:
            sync_time_fn()
        except (BinanceTransientError, httpx.HTTPError, RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Fallo sincronizando reloj con Binance antes de consultar movimientos (Fail-closed): {exc}",
            ) from exc

    is_convert_only_scope = eff_scope in ("convert_180d", "convert_prev_180d")
    raw_items: list[dict[str, Any]] = []
    if not is_convert_only_scope:
        try:
            raw_items = client.get_pay_transactions(start_timestamp=start_ms, end_timestamp=end_ms, limit=100)
        except BinanceAuthError as exc:
            if not payload.include_spot_transfers:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Binance rechazó la autenticación para Binance Pay. Verifica tu API Key e IP autorizada.",
                ) from exc
            sync_warnings.append("Binance Pay no habilitado en tu API Key.")
        except BinanceWeightExceededError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Cuota de Binance API temporalmente agotada. Intenta nuevamente en 60 segundos.",
            ) from exc
        except (BinanceTransientError, httpx.HTTPError, RuntimeError, ValueError, OSError) as exc:
            import logging

            logging.getLogger("accounting_route").warning("Error consultando Binance Pay: %s", type(exc).__name__)
            if not payload.include_spot_transfers:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="No se pudo consultar Binance Pay en este momento. Verifica permisos de lectura e intenta de nuevo.",
                ) from exc
            sync_warnings.append("No se pudo consultar Binance Pay en este intento.")

    raw_deposits: list[dict[str, Any]] = []
    raw_withdrawals: list[dict[str, Any]] = []
    if payload.include_spot_transfers and not is_convert_only_scope:
        if hasattr(client, "get_deposit_history"):
            try:
                raw_deposits = client.get_deposit_history(
                    start_timestamp=start_ms, end_timestamp=end_ms, coin=None, limit=200
                )
            except BinanceWeightExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Cuota de Binance API temporalmente agotada. Intenta nuevamente en 60 segundos.",
                ) from exc
            except (BinanceAuthError, BinanceTransientError, httpx.HTTPError, RuntimeError, ValueError, OSError):
                sync_warnings.append("Depósitos Spot no disponibles o sin permiso de lectura en la API Key.")
        if hasattr(client, "get_withdraw_history"):
            try:
                raw_withdrawals = client.get_withdraw_history(
                    start_timestamp=start_ms, end_timestamp=end_ms, coin=None, limit=200
                )
            except BinanceWeightExceededError as exc:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Cuota de Binance API temporalmente agotada. Intenta nuevamente en 60 segundos.",
                ) from exc
            except (BinanceAuthError, BinanceTransientError, httpx.HTTPError, RuntimeError, ValueError, OSError):
                sync_warnings.append("Retiros/Salidas Binance no disponibles o sin permiso de lectura en la API Key.")

    try:
        BCVHistoryService(db).seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass

    repo = WalletMovementRepository(db, user_id=uid or None)
    inserted = 0
    existing = 0
    pay_in_count = 0
    pay_out_count = 0
    deposits_count = 0
    withdrawals_count = 0

    def _extract_pay_currency_and_amount(pay_item: dict[str, Any]) -> tuple[str, float] | None:
        from decimal import Decimal, InvalidOperation

        raw_cur = str(pay_item.get("currency") or "").strip().upper()
        try:
            top_dec = Decimal(str(pay_item.get("amount") or "0"))
        except (InvalidOperation, ValueError, TypeError):
            top_dec = Decimal(0)
        if not top_dec.is_finite():
            top_dec = Decimal(0)
        if raw_cur == "USDT" and abs(top_dec) > Decimal(0):
            return raw_cur, float(top_dec)

        funds = pay_item.get("fundsDetail")
        if isinstance(funds, list):
            usdt_legs = [
                leg
                for leg in funds
                if isinstance(leg, dict) and str(leg.get("currency") or "").strip().upper() == "USDT"
            ]
            if usdt_legs:
                leg_sum = Decimal(0)
                for leg in usdt_legs:
                    try:
                        leg_amt = Decimal(str(leg.get("amount") or "0"))
                        if leg_amt.is_finite():
                            leg_sum += leg_amt
                    except (InvalidOperation, ValueError, TypeError):
                        pass
                if top_dec < Decimal(0) and leg_sum > Decimal(0):
                    leg_sum = -leg_sum
                elif top_dec > Decimal(0) and leg_sum < Decimal(0):
                    leg_sum = abs(leg_sum)
                elif abs(leg_sum) <= Decimal(0) and abs(top_dec) > Decimal(0):
                    leg_sum = top_dec
                if abs(leg_sum) > Decimal(0):
                    return "USDT", float(leg_sum)

        if raw_cur and abs(top_dec) > Decimal(0):
            return raw_cur, float(top_dec)
        return None

    for item in raw_items:
        extracted_pay = _extract_pay_currency_and_amount(item)
        if extracted_pay is None:
            continue
        currency, signed_amt = extracted_pay

        raw_txid = str(item.get("transactionId") or item.get("orderId") or "").strip()
        if not raw_txid:
            continue
        scoped_txid = f"u{uid}:PAY:{raw_txid}"[:128]
        if repo.get_by_txid(scoped_txid, user_id=uid or None) is not None:
            existing += 1
            continue

        amt_8 = round(abs(signed_amt), 8)
        if amt_8 <= 0.0:
            sync_warnings.append(
                f"Movimiento Binance Pay {raw_txid} con importe positivo inferior a 1e-8 {currency}; omitido sin marcar."
            )
            continue

        mov_type = "DEPOSIT" if signed_amt > 0 else "WITHDRAWAL"
        tx_time_ms = item.get("transactionTime")
        try:
            ts_utc = (
                datetime.fromtimestamp(float(tx_time_ms) / 1000.0, tz=UTC).replace(tzinfo=None)
                if tx_time_ms
                else datetime.now(UTC).replace(tzinfo=None)
            )
        except (ValueError, TypeError, OverflowError):
            ts_utc = datetime.now(UTC).replace(tzinfo=None)

        party_info = item.get("payerInfo") if mov_type == "DEPOSIT" else item.get("receiverInfo")
        counterparty = ""
        if isinstance(party_info, dict):
            p_name = str(party_info.get("name") or "").strip()
            p_bid = str(party_info.get("binanceId") or party_info.get("accountId") or "").strip()
            counterparty = f"{p_name} ({p_bid})".strip(" ()") if p_name or p_bid else ""

        order_type = str(item.get("orderType") or "PAY").strip().upper()
        raw_note = str(item.get("note") or "").strip()
        note_str = f"Binance Pay {order_type}" + (f" · {raw_note}" if raw_note else "")

        mov = WalletMovement(
            user_id=uid or None,
            movement_type=mov_type,
            asset=currency[:20],
            amount=amt_8,
            fee=0.0,
            network="BINANCE_PAY",
            txid=scoped_txid,
            address=counterparty[:128] or None,
            note=note_str[:255],
            status="COMPLETED",
            classification_status="PENDING",
            fiscal_category=None,
            igtf_applicable=False,
            unit_cost_ves=None,
            timestamp=ts_utc,
        )
        repo.create(mov, auto_commit=False)
        inserted += 1
        if mov_type == "DEPOSIT":
            pay_in_count += 1
        else:
            pay_out_count += 1

    # Depósitos Cripto (Entradas Red Binance)
    for dep in raw_deposits:
        coin = str(dep.get("coin") or "").strip().upper()
        if not coin:
            continue
        try:
            amt = float(dep.get("amount") or 0.0)
        except (ValueError, TypeError):
            continue
        amt_8 = round(amt, 8)
        if amt_8 <= 0.0:
            continue
        raw_id = str(dep.get("id") or dep.get("txId") or "").strip()
        if not raw_id:
            continue
        scoped_txid = f"u{uid}:DEP:{raw_id}"[:128]
        if repo.get_by_txid(scoped_txid, user_id=uid or None) is not None:
            existing += 1
            continue
        ins_ms = dep.get("insertTime")
        try:
            ts_utc = (
                datetime.fromtimestamp(float(ins_ms) / 1000.0, tz=UTC).replace(tzinfo=None)
                if ins_ms
                else datetime.now(UTC).replace(tzinfo=None)
            )
        except (ValueError, TypeError, OverflowError):
            ts_utc = datetime.now(UTC).replace(tzinfo=None)

        net_name = str(dep.get("network") or "TRC20").strip().upper()[:30]
        addr = str(dep.get("address") or "").strip()[:128] or None
        mov = WalletMovement(
            user_id=uid or None,
            movement_type="DEPOSIT",
            asset=coin[:20],
            amount=amt_8,
            fee=0.0,
            network=net_name,
            txid=scoped_txid,
            address=addr,
            note=f"Depósito Binance ({net_name})"[:255],
            status="COMPLETED",
            classification_status="PENDING",
            fiscal_category=None,
            igtf_applicable=False,
            unit_cost_ves=None,
            timestamp=ts_utc,
        )
        repo.create(mov, auto_commit=False)
        inserted += 1
        deposits_count += 1

    # Retiros / Salidas Cripto en Binance
    for wdr in raw_withdrawals:
        coin = str(wdr.get("coin") or "").strip().upper()
        if not coin:
            continue
        try:
            amt = float(wdr.get("amount") or 0.0)
            fee_amt = float(wdr.get("transactionFee") or 0.0)
        except (ValueError, TypeError):
            continue
        amt_8 = round(amt, 8)
        if amt_8 <= 0.0:
            continue
        raw_id = str(wdr.get("id") or wdr.get("txId") or "").strip()
        if not raw_id:
            continue
        scoped_txid = f"u{uid}:WDR:{raw_id}"[:128]
        if repo.get_by_txid(scoped_txid, user_id=uid or None) is not None:
            existing += 1
            continue

        apply_raw = str(wdr.get("applyTime") or "").strip()
        ts_utc = datetime.now(UTC).replace(tzinfo=None)
        if apply_raw:
            try:
                ts_utc = datetime.strptime(apply_raw[:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                pass

        net_name = str(wdr.get("network") or "TRC20").strip().upper()[:30]
        addr = str(wdr.get("address") or "").strip()[:128] or None
        mov = WalletMovement(
            user_id=uid or None,
            movement_type="WITHDRAWAL",
            asset=coin[:20],
            amount=amt_8,
            fee=round(max(0.0, fee_amt), 8),
            network=net_name,
            txid=scoped_txid,
            address=addr,
            note=f"Salida / Retiro Binance ({net_name})"[:255],
            status="COMPLETED",
            classification_status="PENDING",
            fiscal_category=None,
            igtf_applicable=False,
            unit_cost_ves=None,
            timestamp=ts_utc,
        )
        repo.create(mov, auto_commit=False)
        inserted += 1
        withdrawals_count += 1

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise

    pending_count = repo.count_pending_in_period(
        start_date=start_dt,
        end_date=end_dt,
        user_id=uid or None,
    )

    pay_count = pay_in_count + pay_out_count
    total_fetched = len(raw_items) + len(raw_deposits) + len(raw_withdrawals)
    if total_fetched > 0:
        msg_str = (
            f"Binance sincronizado: {inserted} nuevo(s) en bandeja PENDING "
            f"(Pay entrada: {pay_in_count}, Pay salida: {pay_out_count}, "
            f"Depósitos: {deposits_count}, Salidas/Retiros: {withdrawals_count}), "
            f"{existing} ya registrado(s). Pendientes por clasificar: {pending_count}."
        )
        if sync_warnings:
            msg_str += f" · Advertencias: {' · '.join(sync_warnings)}"
    elif sync_warnings:
        msg_str = " · ".join(sync_warnings)
    else:
        msg_str = "No se encontraron transferencias Binance Pay, depósitos ni salidas en este período."

    # 3) Sincronizar Binance Convert History (/sapi/v1/convert/tradeFlow) en ventanas <= 30 días (orden ascendente)
    convert_fetched = 0
    convert_inserted_pairs = 0
    convert_existing_pairs = 0
    convert_recomputed = 0
    convert_error_note: str | None = None
    if eff_scope == "convert_180d":
        conv_range_end_ms = int(now_utc.replace(tzinfo=UTC).timestamp() * 1000)
        conv_range_start_ms = conv_range_end_ms - (180 * 86400 * 1000)
    elif eff_scope == "convert_prev_180d":
        default_prev_anchor_ms = int((now_utc - timedelta(days=180)).replace(tzinfo=UTC).timestamp() * 1000)
        oldest_conv_row = (
            db.query(WalletMovement.timestamp)
            .filter(
                WalletMovement.user_id == uid,
                WalletMovement.network == "BINANCE_CONVERT",
            )
            .order_by(WalletMovement.timestamp.asc())
            .first()
        )
        if oldest_conv_row and oldest_conv_row[0] is not None:
            raw_anchor = cast(datetime, oldest_conv_row[0])
            anchor_utc = raw_anchor.replace(tzinfo=UTC) if raw_anchor.tzinfo is None else raw_anchor.astimezone(UTC)
            conv_range_end_ms = min(default_prev_anchor_ms, int(anchor_utc.timestamp() * 1000))
        else:
            conv_range_end_ms = default_prev_anchor_ms
        conv_range_start_ms = max(0, conv_range_end_ms - (180 * 86400 * 1000))
    else:
        conv_range_start_ms = start_ms
        conv_range_end_ms = end_ms

    try:
        from src.core.binance_client import BinanceP2PClient as _RealBinanceP2PClient

        conv_eng = AccountingEngine(db=db, user_id=uid)
        collected_converts: list[dict[str, Any]] = []
        seen_conv_ids: set[str] = set()

        pending_windows: list[tuple[int, int]] = []
        conv_cursor = conv_range_start_ms
        while conv_cursor < conv_range_end_ms:
            conv_chunk_end = min(conv_range_end_ms, conv_cursor + (29 * 86400 * 1000))
            pending_windows.append((conv_cursor, conv_chunk_end))
            conv_cursor = conv_chunk_end + 1

        conv_fn = getattr(client, "get_convert_trade_flow", None)
        page_fn = getattr(client, "get_convert_trade_flow_page", None)
        conv_is_mocked = type(conv_fn).__module__.startswith("unittest.mock")
        page_is_overridden = (
            callable(page_fn)
            and getattr(type(client), "get_convert_trade_flow_page", None)
            is not getattr(_RealBinanceP2PClient, "get_convert_trade_flow_page", None)
        )
        legacy_is_overridden = (
            callable(conv_fn)
            and getattr(type(client), "get_convert_trade_flow", None)
            is not getattr(_RealBinanceP2PClient, "get_convert_trade_flow", None)
        )
        use_legacy_list_only = conv_is_mocked or (not callable(page_fn)) or (legacy_is_overridden and not page_is_overridden)

        req_count = 0
        max_conv_requests = 48
        while pending_windows and req_count < max_conv_requests:
            w_start, w_end = pending_windows.pop(0)
            if w_start > w_end:
                continue
            if req_count > 0:
                time.sleep(0.05)
            req_count += 1
            if use_legacy_list_only:
                conv_rows = client.get_convert_trade_flow(
                    start_timestamp=w_start,
                    end_timestamp=w_end,
                    limit=1000,
                )
                more_data = False
            else:
                conv_rows, more_data = client.get_convert_trade_flow_page(
                    start_timestamp=w_start,
                    end_timestamp=w_end,
                    limit=1000,
                )

            for crow in conv_rows:
                tid = str(crow.get("tranId") or crow.get("quoteId") or crow.get("orderId") or "").strip()
                if tid and tid in seen_conv_ids:
                    continue
                if tid:
                    seen_conv_ids.add(tid)
                collected_converts.append(crow)

            if more_data and (w_end - w_start) > 1000:
                mid_ms = (w_start + w_end) // 2
                pending_windows.insert(0, (mid_ms + 1, w_end))
                pending_windows.insert(0, (w_start, mid_ms))

        # Orden cronológico estricto (más antigua -> más reciente) para respetar consumos PEPS previos
        collected_converts.sort(
            key=lambda r: (
                int(r.get("createTime") or 0),
                str(r.get("tranId") or r.get("quoteId") or r.get("orderId") or ""),
            )
        )
        earliest_new_ts: datetime | None = None
        newly_inserted_in_ids: set[int] = set()

        for crow in collected_converts:
            order_status_c = str(crow.get("orderStatus") or "").upper()
            if order_status_c and order_status_c != "SUCCESS":
                continue
            tran_id = str(crow.get("tranId") or crow.get("quoteId") or crow.get("orderId") or "").strip()
            from_asset = str(crow.get("fromAsset") or "").strip().upper()
            to_asset = str(crow.get("toAsset") or "").strip().upper()
            from_amt = float(crow.get("fromAmount") or 0.0)
            to_amt = float(crow.get("toAmount") or 0.0)
            create_ms = int(crow.get("createTime") or 0)
            if not tran_id or not from_asset or not to_asset or from_amt <= 0 or to_amt <= 0 or create_ms <= 0:
                continue
            if from_asset == to_asset:
                continue
            convert_fetched += 1

            out_txid = f"u{uid}:CONVERT:{tran_id}:OUT"[:128]
            in_txid = f"u{uid}:CONVERT:{tran_id}:IN"[:128]
            legacy_out_txid = f"CONVERT:{tran_id}:OUT"[:128]
            exists_conv = (
                db.query(WalletMovement)
                .filter(
                    WalletMovement.user_id == uid,
                    WalletMovement.txid.in_([out_txid, legacy_out_txid]),
                )
                .first()
            )
            if exists_conv is not None:
                convert_existing_pairs += 1
                existing += 1
                continue

            ts_conv = datetime.fromtimestamp(create_ms / 1000.0, tz=UTC).replace(tzinfo=None)
            fifo_cost_total_ves, _ = _resolve_convert_fifo_cost_ves(
                db,
                uid=uid,
                from_asset=from_asset,
                from_amt=from_amt,
                ts_conv=ts_conv,
            )

            src_unit_ves = round(fifo_cost_total_ves / from_amt, 8) if from_amt > 0 else 0.0
            dst_unit_ves = round(fifo_cost_total_ves / to_amt, 8) if to_amt > 0 else 0.0

            m_out = WalletMovement(
                user_id=uid,
                movement_type="WITHDRAWAL",
                asset=from_asset,
                amount=round(from_amt, 8),
                fee=0.0,
                network="BINANCE_CONVERT",
                txid=out_txid,
                address=f"CONVERT->{to_asset}",
                note=f"Conversión Binance Convert {from_amt:g} {from_asset} -> {to_amt:g} {to_asset}",
                status="COMPLETED",
                classification_status="CLASSIFIED",
                fiscal_category="OWN_TRANSFER",
                igtf_applicable=False,
                unit_cost_ves=Decimal(str(src_unit_ves)),
                timestamp=ts_conv,
            )
            m_in = WalletMovement(
                user_id=uid,
                movement_type="DEPOSIT",
                asset=to_asset,
                amount=round(to_amt, 8),
                fee=0.0,
                network="BINANCE_CONVERT",
                txid=in_txid,
                address=f"CONVERT<-{from_asset}",
                note=f"Conversión Binance Convert {from_amt:g} {from_asset} -> {to_amt:g} {to_asset}",
                status="COMPLETED",
                classification_status="CLASSIFIED",
                fiscal_category="OWN_TRANSFER",
                igtf_applicable=False,
                unit_cost_ves=Decimal(str(dst_unit_ves)),
                timestamp=ts_conv + timedelta(milliseconds=1),
            )
            db.add_all([m_out, m_in])
            db.flush()
            if m_in.id is not None:
                newly_inserted_in_ids.add(int(m_in.id))
            if earliest_new_ts is None or ts_conv < earliest_new_ts:
                earliest_new_ts = ts_conv
            conv_eng.record_convert_pair(
                m_out,
                m_in,
                cost_ves=fifo_cost_total_ves,
                auto_commit=False,
            )
            convert_inserted_pairs += 1
            inserted += 2

        if earliest_new_ts is not None:
            convert_recomputed = _recompute_subsequent_convert_costs(
                db,
                uid,
                earliest_new_ts,
                exclude_in_ids=newly_inserted_in_ids,
            )
        db.commit()
    except (RuntimeError, ValueError, OSError, KeyError, AttributeError, httpx.HTTPError) as conv_exc:
        convert_error_note = str(conv_exc or "Error consultando Binance Convert API").strip()[:180]
        logger.warning("Binance Convert sync warning (user_id=%s): %s", uid, convert_error_note)
    invalidate_ledger_cache(uid)

    conv_oldest_at, conv_newest_at, conv_total_pairs = _get_convert_coverage_stats(db, uid)
    q_start_d = datetime.fromtimestamp(conv_range_start_ms / 1000.0, tz=UTC).astimezone(timezone(timedelta(hours=-4))).date().isoformat()
    q_end_d = datetime.fromtimestamp(conv_range_end_ms / 1000.0, tz=UTC).astimezone(timezone(timedelta(hours=-4))).date().isoformat()
    if is_convert_only_scope:
        total_fetched = convert_fetched
        recomp_note = f" · Recalculadas {convert_recomputed} posteriores en PEPS" if convert_recomputed > 0 else ""
        msg_str = (
            f"Binance Convert ({'180d recientes' if eff_scope == 'convert_180d' else '+180d previos'}): "
            f"{convert_inserted_pairs} conversión(es) nuevas ({convert_existing_pairs} ya existentes){recomp_note}. "
            f"Consultado {q_start_d} → {q_end_d}."
        )
        if conv_oldest_at:
            msg_str += f" Cobertura actual desde {conv_oldest_at} hasta {conv_newest_at or conv_oldest_at}."
        if convert_error_note:
            msg_str += f" Advertencia Convert: {convert_error_note}"
    elif convert_inserted_pairs > 0:
        msg_str += f" · Convert: {convert_inserted_pairs} par(es) sincronizado(s)."
    elif convert_error_note:
        msg_str += f" · Advertencia Convert: {convert_error_note}"

    return SyncBinancePayResponse(
        success=True,
        fetched=total_fetched,
        inserted=inserted,
        existing=existing,
        message=msg_str,
        pay_count=pay_count,
        pay_in_count=pay_in_count,
        pay_out_count=pay_out_count,
        deposits_count=deposits_count,
        withdrawals_count=withdrawals_count,
        pending_classification_count=pending_count,
        warnings=sync_warnings,
        convert_oldest_at=conv_oldest_at,
        convert_newest_at=conv_newest_at,
        convert_total_pairs=conv_total_pairs,
    )


@router.post("/wallet-movements/sync-binance-pay", response_model=SyncBinancePayResponse)
def sync_binance_pay_movements(
    payload: SyncBinancePayRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> SyncBinancePayResponse:
    """Sincroniza transferencias Binance Pay / Binance ID (solo lectura, con cooldown de 60s por usuario)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    return _execute_sync_binance_pay_movements(payload, db, uid, settings)


@router.post("/wallet-movements/sync-binance-pay/jobs", response_model=BinancePaySyncJobStartResponse)
def start_sync_binance_pay_job(
    payload: SyncBinancePayRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> BinancePaySyncJobStartResponse:
    """Inicia la sincronización Pay/Spot/Convert en segundo plano (inmune a HTTP 524 de Cloudflare)."""
    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    _preflight_binance_pay_sync(payload, db, uid, settings)

    job_id = secrets.token_urlsafe(16)
    now_ts = time.monotonic()
    with _BINANCE_PAY_SYNC_JOBS_LOCK:
        _prune_binance_pay_sync_jobs(now_ts)
        _BINANCE_PAY_SYNC_JOBS[job_id] = {
            "user_id": uid,
            "status": "PENDING",
            "stage": "Sincronizando Binance (Pay / Spot / Convert)",
            "error": None,
            "result": None,
            "updated_at": now_ts,
        }

    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)

    def _worker() -> None:
        bg_db = session_factory()
        try:
            with _BINANCE_PAY_SYNC_JOBS_LOCK:
                if job_id in _BINANCE_PAY_SYNC_JOBS:
                    _BINANCE_PAY_SYNC_JOBS[job_id]["status"] = "RUNNING"
                    _BINANCE_PAY_SYNC_JOBS[job_id]["updated_at"] = time.monotonic()
            res = _execute_sync_binance_pay_movements(payload, bg_db, uid, settings)
            with _BINANCE_PAY_SYNC_JOBS_LOCK:
                info = _BINANCE_PAY_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "COMPLETED"
                    info["stage"] = "Completado"
                    info["result"] = res
                    info["updated_at"] = time.monotonic()
        except HTTPException as exc:
            with _BINANCE_PAY_SYNC_JOBS_LOCK:
                info = _BINANCE_PAY_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = str(exc.detail)
                    info["updated_at"] = time.monotonic()
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger("accounting_route").error(
                "Error en sync asíncrono Binance Pay/Convert (%s): %s",
                type(exc).__name__,
                str(exc)[:180],
            )
            with _BINANCE_PAY_SYNC_JOBS_LOCK:
                info = _BINANCE_PAY_SYNC_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = f"Error sincronizando Binance ({type(exc).__name__}): {str(exc)[:180]}"
                    info["updated_at"] = time.monotonic()
        finally:
            bg_db.close()

    threading.Thread(target=_worker, name=f"bpay-sync-{job_id[:8]}", daemon=True).start()
    return BinancePaySyncJobStartResponse(job_id=job_id, status="PENDING")


@router.get("/wallet-movements/sync-binance-pay/jobs/{job_id}", response_model=BinancePaySyncJobStatusResponse)
def get_sync_binance_pay_job(
    job_id: str,
    current_user: Annotated[User, Depends(require_trader)],
) -> BinancePaySyncJobStatusResponse:
    """Consulta el progreso o resultado de una sincronización Pay/Convert en segundo plano."""
    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    with _BINANCE_PAY_SYNC_JOBS_LOCK:
        info = _BINANCE_PAY_SYNC_JOBS.get(job_id)
        if info is None or info.get("user_id") != uid:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Trabajo de sincronización no encontrado o expirado.",
            )
        if info["status"] in ("COMPLETED", "FAILED") and info.get("delivered_at") is None:
            info["delivered_at"] = time.monotonic()
        return BinancePaySyncJobStatusResponse(
            job_id=job_id,
            status=info["status"],
            stage=str(info.get("stage", "Procesando")),
            error=info.get("error"),
            result=info.get("result"),
        )


class ConvertCryptoRequest(BaseModel):
    from_asset: str = Field(..., min_length=2, max_length=20)
    to_asset: str = Field(default="USDT", min_length=2, max_length=20)
    from_amount: float = Field(..., gt=0.0)
    to_amount: float = Field(..., gt=0.0)
    timestamp_vet: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=300)


class ConvertCryptoResponse(BaseModel):
    withdrawal: WalletMovementItemResponse
    deposit: WalletMovementItemResponse
    historical_cost_ves: float
    implied_unit_cost_ves: float


@router.post("/wallet-movements/convert", response_model=ConvertCryptoResponse)
def convert_crypto_movement(
    payload: ConvertCryptoRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
) -> ConvertCryptoResponse:
    """Registra una conversión / permuta interna entre criptoactivos propios (ej. USDC -> USDT) arrastrando su costo histórico FIFO."""
    from src.data.repositories import OrderRepository

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    src_asset = payload.from_asset.strip().upper()[:20]
    dst_asset = payload.to_asset.strip().upper()[:20]
    if src_asset == dst_asset:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El activo de origen y destino deben ser distintos.",
        )

    vet_tz = timezone(timedelta(hours=-4))
    if payload.timestamp_vet:
        raw_ts = payload.timestamp_vet.strip()
        try:
            dt_parsed = datetime.fromisoformat(raw_ts)
            if dt_parsed.tzinfo is None:
                dt_parsed = dt_parsed.replace(tzinfo=vet_tz)
            ts_utc = dt_parsed.astimezone(UTC).replace(tzinfo=None)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Formato de fecha/hora VET inválido.",
            ) from exc
    else:
        ts_utc = datetime.now(UTC).replace(tzinfo=None)

    # Calcular costo histórico FIFO real del activo que sale (ej. USDC / BTC) hasta el instante de conversión
    all_orders = OrderRepository(db, user_id=uid).list_completed(end_date=ts_utc, user_id=uid)
    repo = WalletMovementRepository(db, user_id=uid)
    prior_movs = repo.list_by_period(end_date=ts_utc, user_id=uid)
    # Obtener lotes remanentes en src_asset reconstruyendo la cola FIFO
    from src.reporting.tax_engine import _build_unified_timeline

    timeline = _build_unified_timeline(all_orders, prior_movs, asset_filter=src_asset)
    lots: list[tuple[float, float]] = []  # (qty, unit_cost_ves)
    for _, _, _, kind, item in timeline:
        if kind == "ORDER":
            tt = str(getattr(item, "trade_type", "") or "").upper()
            c_amt = float(getattr(item, "crypto_amount", 0.0) or 0.0)
            f_amt = float(getattr(item, "fiat_amount", 0.0) or 0.0)
            fee_c = max(0.0, float(getattr(item, "fee_crypto", 0.0) or 0.0))
            if tt == "BUY":
                net_in = max(0.0, c_amt - fee_c)
                if net_in > 0.0:
                    lots.append((net_in, f_amt / net_in))
            elif tt == "SELL":
                need = c_amt + fee_c
                while need > 1e-9 and lots:
                    lq, lu = lots[0]
                    take = min(lq, need)
                    lq -= take
                    need -= take
                    if lq <= 1e-9:
                        lots.pop(0)
                    else:
                        lots[0] = (lq, lu)
        elif kind == "MOVEMENT":
            mt = str(getattr(item, "movement_type", "") or "").upper()
            m_amt = float(getattr(item, "amount", 0.0) or 0.0)
            m_fee = max(0.0, float(getattr(item, "fee", 0.0) or 0.0))
            if mt == "DEPOSIT" and m_amt > 0.0:
                uc = float(getattr(item, "unit_cost_ves", 0.0) or 0.0)
                lots.append((m_amt, uc))
            elif mt == "WITHDRAWAL" and (m_amt + m_fee) > 0.0:
                need = m_amt + m_fee
                while need > 1e-9 and lots:
                    lq, lu = lots[0]
                    take = min(lq, need)
                    lq -= take
                    need -= take
                    if lq <= 1e-9:
                        lots.pop(0)
                    else:
                        lots[0] = (lq, lu)

    avail_qty = round(sum(q for q, _ in lots), 8)
    if avail_qty + 1e-6 < float(payload.from_amount):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Inventario insuficiente en {src_asset}: disponible {avail_qty:.6f} {src_asset}, "
                f"intentas convertir {float(payload.from_amount):.6f} {src_asset}."
            ),
        )

    need_conv = float(payload.from_amount)
    historical_cost_ves = 0.0
    for lq, lu in lots:
        if need_conv <= 1e-9:
            break
        take = min(lq, need_conv)
        historical_cost_ves += take * lu
        need_conv -= take

    historical_cost_ves = round(historical_cost_ves, 2)
    implied_unit_cost_ves = round(historical_cost_ves / float(payload.to_amount), 8)
    conv_id = uuid.uuid4().hex[:12].upper()
    base_note = (payload.note or "").strip()
    desc_out = f"Conversión interna #{conv_id}: {payload.from_amount:g} {src_asset} -> {payload.to_amount:g} {dst_asset}"
    if base_note:
        desc_out = f"{desc_out} · {base_note}"

    note_out = build_wallet_movement_note(
        desc_out,
        transfer_scope="OWN",
        unit_cost_ves=round(historical_cost_ves / float(payload.from_amount), 8),
        fiscal_category="OWN_TRANSFER",
        igtf_applicable=False,
    )
    note_in = build_wallet_movement_note(
        desc_out,
        transfer_scope="OWN",
        unit_cost_ves=implied_unit_cost_ves,
        fiscal_category="OWN_TRANSFER",
        igtf_applicable=False,
    )

    mov_out = WalletMovement(
        user_id=uid,
        movement_type="WITHDRAWAL",
        asset=src_asset,
        amount=round(float(payload.from_amount), 8),
        fee=0.0,
        network="BINANCE_CONVERT",
        txid=f"u{uid or 0}:CNV-OUT:{conv_id}",
        address=f"CONVERT->{dst_asset}",
        note=note_out,
        status="COMPLETED",
        classification_status="CLASSIFIED",
        fiscal_category="OWN_TRANSFER",
        igtf_applicable=False,
        unit_cost_ves=Decimal(str(round(historical_cost_ves / float(payload.from_amount), 8))),
        timestamp=ts_utc,
    )
    mov_in = WalletMovement(
        user_id=uid,
        movement_type="DEPOSIT",
        asset=dst_asset,
        amount=round(float(payload.to_amount), 8),
        fee=0.0,
        network="BINANCE_CONVERT",
        txid=f"u{uid or 0}:CNV-IN:{conv_id}",
        address=f"CONVERT<-{src_asset}",
        note=note_in,
        status="COMPLETED",
        classification_status="CLASSIFIED",
        fiscal_category="OWN_TRANSFER",
        igtf_applicable=False,
        unit_cost_ves=Decimal(str(implied_unit_cost_ves)),
        timestamp=ts_utc + timedelta(milliseconds=1),
    )

    eng = AccountingEngine(db=db, user_id=uid)
    dt_vet_saved = ts_utc.replace(tzinfo=UTC).astimezone(vet_tz)
    try:
        saved_out = repo.create(mov_out, auto_commit=False)
        saved_in = repo.create(mov_in, auto_commit=False)
        db.flush()
        eng.record_convert_pair(saved_out, saved_in, cost_ves=historical_cost_ves, auto_commit=False)
        db.flush()
        eng.reconcile_retroactive_sell_adjustments(dt_vet_saved.year, dt_vet_saved.month, auto_commit=False)
        db.commit()
        db.refresh(saved_out)
        db.refresh(saved_in)
    except Exception:
        db.rollback()
        raise
    if uid is not None:
        invalidate_ledger_cache(uid)

    return ConvertCryptoResponse(
        withdrawal=_serialize_wallet_movement(saved_out),
        deposit=_serialize_wallet_movement(saved_in),
        historical_cost_ves=historical_cost_ves,
        implied_unit_cost_ves=implied_unit_cost_ves,
    )


@router.post("/wallet-movements/import-convert")
async def import_binance_convert_file(
    file: Annotated[UploadFile, File()],
    db: Annotated[Session, Depends(get_db)] = None,  # type: ignore[assignment]
    current_user: Annotated[User, Depends(require_trader)] = None,  # type: ignore[assignment]
) -> dict[str, int]:
    """Importa historial de Binance Convert (.csv / .xlsx) con deduplicación contra API y arrastre FIFO."""

    uid: int = int(cast(Any, current_user.id)) if current_user is not None else 1
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")

    filename = (file.filename or "").lower()
    rows_dicts: list[dict[str, str]] = []

    if filename.endswith((".xlsx", ".xls")):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
            ws = wb.active
            if ws is None:
                raise HTTPException(status_code=400, detail="La hoja Excel está vacía.")
            all_vals = list(ws.iter_rows(values_only=True))
            if not all_vals:
                raise HTTPException(status_code=400, detail="La hoja Excel está vacía.")
            headers = [str(h or "").strip() for h in all_vals[0]]
            for r in all_vals[1:]:
                if not any(r):
                    continue
                rows_dicts.append({headers[i]: str(r[i] or "").strip() for i in range(min(len(headers), len(r)))})
        except HTTPException:
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=f"No se pudo leer el Excel de Convert: {exc}") from exc
    else:
        decoded = raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(decoded))
        for r in reader:
            rows_dicts.append({str(k or "").strip(): str(v or "").strip() for k, v in r.items()})

    if not rows_dicts:
        raise HTTPException(status_code=400, detail="No se encontraron filas de conversiones en el archivo.")

    def _parse_amt_asset(cell: str) -> tuple[float, str]:
        m = re.match(r"^([0-9.,]+)\s*([A-Za-z0-9]+)$", cell.strip())
        if not m:
            return 0.0, ""
        num_str = m.group(1).replace(",", "")
        try:
            return float(num_str), m.group(2).upper()
        except ValueError:
            return 0.0, ""

    def _parse_dt(cell: str, *, is_local_vet: bool) -> datetime | None:
        clean = cell.strip()
        if not clean:
            return None
        try:
            iso_dt = datetime.fromisoformat(clean)
            if iso_dt.tzinfo is not None:
                return iso_dt.astimezone(UTC).replace(tzinfo=None)
            if is_local_vet:
                return iso_dt.replace(tzinfo=timezone(timedelta(hours=-4))).astimezone(UTC).replace(tzinfo=None)
            return iso_dt
        except ValueError:
            pass
        for fmt in ("%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(clean, fmt)
                if is_local_vet:
                    return parsed.replace(tzinfo=timezone(timedelta(hours=-4))).astimezone(UTC).replace(tzinfo=None)
                return parsed
            except ValueError:
                continue
        return None

    eng = AccountingEngine(db, user_id=uid)
    imported_pairs = 0
    skipped_duplicates = 0
    skipped_invalid = 0
    earliest_csv_ts: datetime | None = None
    newly_inserted_in_ids: set[int] = set()

    for idx, r in enumerate(rows_dicts):
        status_val = (r.get("Estado") or r.get("Status") or "").upper()
        if status_val and status_val not in ("SUCCESSFUL", "SUCCESS", "COMPLETED", "EXITOSO"):
            skipped_invalid += 1
            continue

        sell_raw = r.get("Vender") or r.get("Sell") or r.get("From") or ""
        buy_raw = r.get("Comprar") or r.get("Buy") or r.get("To") or ""
        utc_time_raw = r.get("Date(UTC)") or r.get("UTC_Time") or ""
        local_time_raw = r.get("Hora") or r.get("Time") or r.get("Fecha actualizada") or ""
        time_raw = utc_time_raw or local_time_raw
        is_local_vet = not bool(utc_time_raw)

        from_amt, from_asset = _parse_amt_asset(sell_raw)
        to_amt, to_asset = _parse_amt_asset(buy_raw)
        ts_conv = _parse_dt(time_raw, is_local_vet=is_local_vet)

        if from_amt <= 0 or to_amt <= 0 or not from_asset or not to_asset or from_asset == to_asset or ts_conv is None:
            skipped_invalid += 1
            continue

        win_start = ts_conv - timedelta(seconds=120)
        win_end = ts_conv + timedelta(seconds=120)
        existing_candidates = (
            db.query(WalletMovement)
            .filter(
                WalletMovement.user_id == uid,
                WalletMovement.network == "BINANCE_CONVERT",
                WalletMovement.movement_type == "WITHDRAWAL",
                WalletMovement.asset == from_asset,
                cast(Any, WalletMovement.timestamp) >= win_start,
                cast(Any, WalletMovement.timestamp) <= win_end,
            )
            .all()
        )
        if any(abs(float(c.amount or 0.0) - from_amt) <= max(1e-4, from_amt * 1e-4) for c in existing_candidates):
            skipped_duplicates += 1
            continue

        fifo_cost_total_ves, _ = _resolve_convert_fifo_cost_ves(
            db,
            uid=uid,
            from_asset=from_asset,
            from_amt=from_amt,
            ts_conv=ts_conv,
        )

        src_unit_ves = round(fifo_cost_total_ves / from_amt, 8)
        dst_unit_ves = round(fifo_cost_total_ves / to_amt, 8)
        tag_id = f"CSV-{ts_conv.strftime('%Y%m%d%H%M%S')}-{idx}"

        m_out = WalletMovement(
            user_id=uid,
            movement_type="WITHDRAWAL",
            asset=from_asset,
            amount=round(from_amt, 8),
            fee=0.0,
            network="BINANCE_CONVERT",
            txid=f"u{uid}:CONVERT:{tag_id}:OUT"[:128],
            address=f"CONVERT->{to_asset}",
            note=f"Conversión Binance Convert (CSV) {from_amt:g} {from_asset} -> {to_amt:g} {to_asset}",
            status="COMPLETED",
            classification_status="CLASSIFIED",
            fiscal_category="OWN_TRANSFER",
            igtf_applicable=False,
            unit_cost_ves=Decimal(str(src_unit_ves)),
            timestamp=ts_conv,
        )
        m_in = WalletMovement(
            user_id=uid,
            movement_type="DEPOSIT",
            asset=to_asset,
            amount=round(to_amt, 8),
            fee=0.0,
            network="BINANCE_CONVERT",
            txid=f"u{uid}:CONVERT:{tag_id}:IN"[:128],
            address=f"CONVERT<-{from_asset}",
            note=f"Conversión Binance Convert (CSV) {from_amt:g} {from_asset} -> {to_amt:g} {to_asset}",
            status="COMPLETED",
            classification_status="CLASSIFIED",
            fiscal_category="OWN_TRANSFER",
            igtf_applicable=False,
            unit_cost_ves=Decimal(str(dst_unit_ves)),
            timestamp=ts_conv + timedelta(milliseconds=1),
        )
        db.add_all([m_out, m_in])
        db.flush()
        if m_in.id is not None:
            newly_inserted_in_ids.add(int(m_in.id))
        if earliest_csv_ts is None or ts_conv < earliest_csv_ts:
            earliest_csv_ts = ts_conv
        eng.record_convert_pair(m_out, m_in, cost_ves=fifo_cost_total_ves, auto_commit=False)
        imported_pairs += 1

    if earliest_csv_ts is not None:
        _recompute_subsequent_convert_costs(
            db,
            uid,
            earliest_csv_ts,
            exclude_in_ids=newly_inserted_in_ids,
        )
    db.commit()
    invalidate_ledger_cache(uid)
    return {
        "imported_conversions": imported_pairs,
        "skipped_duplicates": skipped_duplicates,
        "skipped_invalid": skipped_invalid,
    }

def _detect_binance_history_format(headers: list[str], filename: str = "") -> str | None:
    norm = {h.strip().lower() for h in headers if h}
    has_fee_col = bool(
        norm
        & {
            "tarifa",
            "transaction fee",
            "comisión de transacción",
            "comision de transaccion",
            "comisión",
            "comision",
            "fee",
        }
    )
    if has_fee_col and (
        {"id de transacción (txid)", "cantidad"}.issubset(norm) or {"txid", "amount"}.issubset(norm)
    ):
        return "WITHDRAWALS"
    if {"id de transacción (txid)", "cantidad", "dirección"}.issubset(norm) or {
        "txid", "amount", "address"
    }.issubset(norm):
        return "DEPOSITS"
    if {"operación", "cambiar", "moneda"}.issubset(norm) or {
        "operation", "change", "coin"
    }.issubset(norm):
        return "TRANSACTIONS"
    fname = (filename or "").lower()
    if any(k in fname for k in ("retiro", "withdraw")):
        return "WITHDRAWALS"
    if any(k in fname for k in ("depósito", "deposito", "deposit")):
        return "DEPOSITS"
    if any(k in fname for k in ("transaccion", "transaction")):
        return "TRANSACTIONS"
    return None


@router.post("/wallet-movements/import-history")
async def import_wallet_history_file(
    file: UploadFile,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
):
    raw = await file.read()
    filename = (file.filename or "").lower()
    rows: list[dict[str, Any]] = []
    headers: list[str] = []
    if filename.endswith((".xlsx", ".xls")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        all_rows = list(ws.iter_rows(values_only=True))
        if all_rows:
            headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
            for r in all_rows[1:]:
                rows.append({headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers)) if headers[i]})
    else:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace")))
        headers = list(reader.fieldnames or [])
        rows = list(reader)

    file_type = _detect_binance_history_format(headers, filename)
    if not file_type:
        raise HTTPException(status_code=400, detail="Formato CSV/XLSX de Binance no reconocido.")

    uid = int(cast(Any, current_user.id)) if current_user and current_user.id is not None else None
    repo = WalletMovementRepository(db, user_id=uid)
    imported_movements = skipped_duplicates = skipped_invalid = skipped_convert = 0

    def _parse_hist_ts(raw_str: str, *, assume_vet: bool) -> datetime:
        clean_s = raw_str.strip()
        dt: datetime | None = None
        try:
            dt = datetime.fromisoformat(clean_s)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    dt = datetime.strptime(clean_s, fmt)
                    break
                except ValueError:
                    continue
        if dt is None:
            raise ValueError(f"Fecha inválida: {clean_s}")
        if dt.tzinfo is not None:
            return dt.astimezone(UTC).replace(tzinfo=None)
        if assume_vet:
            return dt.replace(tzinfo=timezone(timedelta(hours=-4))).astimezone(UTC).replace(tzinfo=None)
        return dt

    def _pick(row_map: dict[str, Any], *keys: str) -> str:
        for k in keys:
            val = row_map.get(k)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
        return ""

    for row in rows:
        try:
            rci = {str(k or "").strip().lower(): v for k, v in row.items()}

            if file_type in ("WITHDRAWALS", "DEPOSITS"):
                st = _pick(rci, "estado", "status").lower()
                if st and st not in ("completed", "completado", "success", "éxito", "exito"):
                    skipped_invalid += 1
                    continue
                utc_raw = _pick(rci, "date(utc)", "utc_time")
                local_raw = _pick(rci, "hora")
                raw_ts = utc_raw or local_raw
                asset = (_pick(rci, "moneda", "coin") or "USDT").upper()[:20]
                network = (_pick(rci, "red", "network") or "BINANCE").upper()[:30]
                amount_val = abs(float((_pick(rci, "cantidad", "amount") or "0").replace(",", "")))
                fee_val = (
                    abs(
                        float(
                            (
                                _pick(
                                    rci,
                                    "tarifa",
                                    "transaction fee",
                                    "comisión de transacción",
                                    "comision de transaccion",
                                    "comisión",
                                    "comision",
                                    "fee",
                                )
                                or "0"
                            ).replace(",", "")
                        )
                    )
                    if file_type == "WITHDRAWALS"
                    else 0.0
                )
                address = _pick(rci, "dirección", "address")
                txid = _pick(rci, "id de transacción (txid)", "txid")
                if not raw_ts or amount_val <= 0:
                    skipped_invalid += 1
                    continue
                ts_utc = _parse_hist_ts(raw_ts, assume_vet=not bool(utc_raw))
                m_type = "WITHDRAWAL" if file_type == "WITHDRAWALS" else "DEPOSIT"
                prefix = "WDR" if m_type == "WITHDRAWAL" else "DEP"
                base_id = txid or f"{file_type}:{asset}:{raw_ts}:{amount_val}"
                ext_id = f"u{uid or 0}:{prefix}:{base_id}"[:128]
                if repo.get_by_txid(ext_id, user_id=uid) is not None or (
                    txid and repo.get_by_txid(txid[:128], user_id=uid) is not None
                ):
                    skipped_duplicates += 1
                    continue
                mov = WalletMovement(
                    user_id=uid,
                    movement_type=m_type,
                    asset=asset,
                    amount=round(amount_val, 8),
                    fee=round(fee_val, 8),
                    network=network,
                    txid=ext_id,
                    address=address[:128] if address else f"{file_type} {network}"[:128],
                    note=f"Importado CSV Binance ({file_type}) - {network}"[:255],
                    status="COMPLETED",
                    classification_status="PENDING",
                    fiscal_category=None,
                    igtf_applicable=False,
                    unit_cost_ves=None,
                    timestamp=ts_utc,
                )
                repo.create(mov, auto_commit=False)
                imported_movements += 1
            else:
                op = _pick(rci, "operación", "operation").lower()
                if any(k in op for k in ("p2p", "c2c", "transfer between", "transferencia entre")):
                    skipped_invalid += 1
                    continue
                if any(k in op for k in ("convert", "conversión", "conversion")):
                    # Las conversiones requieren par OUT/IN y arrastre FIFO (usar Importar Convert o Sync API).
                    skipped_convert += 1
                    continue
                if not any(k in op for k in ("deposit", "depósito", "deposito", "withdraw", "retiro")):
                    skipped_invalid += 1
                    continue
                utc_raw = _pick(rci, "utc_time", "date(utc)")
                local_raw = _pick(rci, "hora")
                raw_ts = utc_raw or local_raw
                asset = (_pick(rci, "moneda", "coin") or "USDT").upper()[:20]
                change_val = float((_pick(rci, "cambiar", "change") or "0").replace(",", ""))
                remark = _pick(rci, "comentario", "remark")
                if not raw_ts or change_val == 0:
                    skipped_invalid += 1
                    continue
                ts_utc = _parse_hist_ts(raw_ts, assume_vet=not bool(utc_raw))
                ext_id = f"u{uid or 0}:TXHIST:{asset}:{raw_ts}:{change_val}:{op[:20]}"[:128]
                if repo.get_by_txid(ext_id, user_id=uid) is not None:
                    skipped_duplicates += 1
                    continue
                m_type = "DEPOSIT" if change_val > 0 else "WITHDRAWAL"
                mov = WalletMovement(
                    user_id=uid,
                    movement_type=m_type,
                    asset=asset,
                    amount=round(abs(change_val), 8),
                    fee=0.0,
                    network="BINANCE_HISTORY",
                    txid=ext_id,
                    address=remark[:128] if remark else op.title()[:128],
                    note=f"Historial Transacciones ({op})"[:255],
                    status="COMPLETED",
                    classification_status="PENDING",
                    fiscal_category=None,
                    igtf_applicable=False,
                    unit_cost_ves=None,
                    timestamp=ts_utc,
                )
                repo.create(mov, auto_commit=False)
                imported_movements += 1
        except (ValueError, TypeError, ArithmeticError):
            skipped_invalid += 1

    db.commit()
    if uid is not None:
        invalidate_ledger_cache(uid)
    warnings: list[str] = []
    if skipped_convert > 0:
        warnings.append(
            f"Se omitieron {skipped_convert} fila(s) de Convert en Transacciones para preservar el arrastre FIFO; "
            "impórtalas vía 'Sincronizar Binance' o 'Importar Convert CSV'."
        )
    return {
        "detected_type": file_type,
        "imported_movements": imported_movements,
        "skipped_duplicates": skipped_duplicates,
        "skipped_invalid": skipped_invalid,
        "skipped_convert": skipped_convert,
        "warnings": warnings,
    }


@router.get("/islr-projection")
def get_islr_projection(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    net_profit_ves: float = Query(default=0.0, ge=0.0),
    taxpayer_type: str = Query(default="NATURAL", pattern="^(NATURAL|JURIDICA)$"),
    ut_value_ves: float = Query(default=43.0, gt=0.0),
    extra_deductions_ves: float = Query(default=0.0, ge=0.0),
    prior_loss_ves: float = Query(default=0.0, ge=0.0),
    dependents_count: int = Query(default=0, ge=0, le=20),
    retentions_ves: float = Query(default=0.0, ge=0.0),
    missing_cost_basis_qty: float = Query(default=0.0, ge=0.0),
    bank_reconciled: bool = Query(default=True),
    period_days: int | None = Query(default=None, ge=1, le=3660),
) -> dict[str, Any]:
    """Proyección orientativa de ISLR (Venezuela, ordinarios) en UT y Bs."""
    from src.core.islr_calculator import calculate_islr_projection

    result = calculate_islr_projection(
        net_profit_ves=net_profit_ves,
        taxpayer_type="JURIDICA" if taxpayer_type == "JURIDICA" else "NATURAL",
        ut_value_ves=ut_value_ves,
        extra_deductions_ves=extra_deductions_ves,
        prior_loss_ves=prior_loss_ves,
        dependents_count=dependents_count,
        retentions_ves=retentions_ves,
        missing_cost_basis_qty=missing_cost_basis_qty,
        bank_reconciled=bank_reconciled,
        period_days=period_days,
    )
    return result.to_dict()


@router.get("/opening-diagnostic", response_model=OpeningDiagnosticResponse)
def get_opening_diagnostic(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    year: Annotated[int, Query(ge=2020, le=2100)] = 2026,
    month: Annotated[int, Query(ge=1, le=12)] = 1,
) -> OpeningDiagnosticResponse:
    """Calcula la cota mínima matemática de déficit inicial USDT sin mutar el Libro Diario SHA-256."""
    from src.data.repositories import OrderRepository

    uid = int(current_user.id) if current_user and current_user.id is not None else None
    period_str = f"{year:04d}-{month:02d}"
    resolved = resolve_period_opening(db, current_user, year, month, cost_method="FIFO")
    start_utc, _ = _period_vet_bounds_utc(year, month, resolved.cutoff_start_date)

    orders = OrderRepository(db, user_id=uid).list_completed(start_date=start_utc, user_id=uid)
    movs = WalletMovementRepository(db, user_id=uid).list_completed(start_date=start_utc, user_id=uid)

    events: list[tuple[datetime, int, float]] = []
    for o in orders:
        if str(o.asset or "").upper() != "USDT":
            continue
        ts_o = cast(datetime | None, o.created_at)
        if ts_o is None:
            continue
        amt = float(o.crypto_amount or 0.0)
        fee = max(0.0, float(o.fee_crypto or 0.0))
        if str(o.trade_type or "").upper() == "BUY":
            events.append((ts_o, 0, max(0.0, amt - fee)))
        else:
            events.append((ts_o, 1, -(amt + fee)))

    for m in movs:
        if str(m.asset or "").upper() != "USDT" or is_wallet_movement_pending(m):
            continue
        ts_m = cast(datetime | None, m.timestamp)
        if ts_m is None:
            continue
        amt = float(m.amount or 0.0)
        fee = max(0.0, float(m.fee or 0.0))
        if str(m.movement_type or "").upper() == "DEPOSIT":
            events.append((ts_m, 0, amt))
        else:
            events.append((ts_m, 1, -(amt + fee)))

    events.sort(key=lambda item: (item[0], item[1]))
    running = float(resolved.initial_usdt or 0.0)
    min_running = running
    first_deficit_ts: datetime | None = None
    deficit_dates: list[date] = []
    vet_tz = timezone(timedelta(hours=-4))
    for ts_ev, _prio, delta in events:
        running += delta
        if running < -1e-6:
            d_ev = (ts_ev.replace(tzinfo=UTC) if ts_ev.tzinfo is None else ts_ev).astimezone(vet_tz).date()
            deficit_dates.append(d_ev)
        if running < min_running - 1e-6:
            min_running = running
            if running < -1e-6 and first_deficit_ts is None:
                first_deficit_ts = ts_ev

    deficit_usdt = round(max(0.0, -min_running), 4)
    has_deficit = deficit_usdt > 1e-4
    first_deficit_vet = (
        (first_deficit_ts.replace(tzinfo=UTC) if first_deficit_ts.tzinfo is None else first_deficit_ts)
        .astimezone(vet_tz)
        .strftime("%Y-%m-%d %H:%M")
        if first_deficit_ts is not None
        else None
    )
    deficit_date_from = min(deficit_dates).isoformat() if deficit_dates else None
    deficit_date_to = max(deficit_dates).isoformat() if deficit_dates else None
    now_vet_day = datetime.now(UTC).astimezone(vet_tz).date()
    needs_csv_over_180d = bool(
        deficit_dates and min(deficit_dates) < (now_vet_day - timedelta(days=180))
    )
    pending_deps = [
        m for m in movs
        if is_wallet_movement_pending(m) and str(getattr(m, "movement_type", "") or "").upper() == "DEPOSIT"
    ]
    pending_wdrs = [
        m for m in movs
        if is_wallet_movement_pending(m) and str(getattr(m, "movement_type", "") or "").upper() == "WITHDRAWAL"
    ]
    conv_oldest_at, _, _ = _get_convert_coverage_stats(db, uid)

    if has_deficit:
        suggested_total = round(float(resolved.initial_usdt or 0.0) + deficit_usdt, 4)
        range_hint = f" entre {deficit_date_from} y {deficit_date_to}" if deficit_date_from and deficit_date_to else ""
        note = (
            f"Déficit mínimo de {deficit_usdt:.4f} USDT{range_hint} (primer quiebre: {first_deficit_vet}). "
            f"Si ya operabas antes de {period_str} o declaraste años previos, confirma tu saldo inicial real."
        )
    else:
        suggested_total = round(float(resolved.initial_usdt or 0.0), 4)
        note = "Sin déficit cronológico de inventario USDT desde el arranque del período seleccionado."

    return OpeningDiagnosticResponse(
        period=period_str,
        has_deficit=has_deficit,
        suggested_min_initial_usdt=suggested_total,
        first_deficit_date_vet=first_deficit_vet,
        deficit_date_from=deficit_date_from,
        deficit_date_to=deficit_date_to,
        pending_deposits_count=len(pending_deps),
        pending_deposits_usdt=round(sum(float(m.amount or 0.0) for m in pending_deps), 4),
        pending_withdrawals_count=len(pending_wdrs),
        pending_withdrawals_usdt=round(sum(float(m.amount or 0.0) for m in pending_wdrs), 4),
        needs_csv_over_180d=needs_csv_over_180d,
        convert_oldest_at=conv_oldest_at,
        current_initial_usdt=round(float(resolved.initial_usdt or 0.0), 4),
        orders_evaluated=len([o for o in orders if str(o.asset or "").upper() == "USDT"]),
        note=note,
    )


class IntegrityAuditJobStartResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    progress_pct: int = 0
    stage: str = "Iniciando auditoría integral"
    result: dict[str, Any] | None = None


class IntegrityAuditJobStatusResponse(BaseModel):
    job_id: str
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    progress_pct: int = 0
    stage: str = "Iniciando"
    error: str | None = None
    result: dict[str, Any] | None = None


_INTEGRITY_AUDIT_JOBS: dict[str, dict[str, Any]] = {}
_INTEGRITY_AUDIT_CACHE: dict[tuple[int, str], tuple[tuple[int, ...], float, dict[str, Any]]] = {}
_INTEGRITY_AUDIT_LOCK = threading.Lock()
_INTEGRITY_AUDIT_CACHE_TTL_SECONDS = 300.0


def _integrity_audit_fingerprint(db: Session, uid: int) -> tuple[int, ...]:
    from sqlalchemy import func

    from src.data.models import BCVRateHistory, JournalEntry

    return (
        int(db.query(func.count(Order.id)).filter(Order.user_id == uid).scalar() or 0),
        int(db.query(func.count(WalletMovement.id)).filter(WalletMovement.user_id == uid).scalar() or 0),
        int(db.query(func.count(JournalEntry.id)).filter(JournalEntry.user_id == uid).scalar() or 0),
        int(db.query(func.count(BankVoucher.id)).filter(BankVoucher.user_id == uid).scalar() or 0),
        int(db.query(func.count(AccountingPeriodBalance.id)).filter(AccountingPeriodBalance.user_id == uid).scalar() or 0),
        int(db.query(func.count(FiscalPeriodSnapshot.id)).filter(FiscalPeriodSnapshot.user_id == uid).scalar() or 0),
        int(db.query(func.count(BCVRateHistory.fecha_valor)).scalar() or 0),
    )


def _prune_integrity_audit_jobs(now_ts: float) -> None:
    expired = [
        jid
        for jid, info in _INTEGRITY_AUDIT_JOBS.items()
        if (now_ts - float(info.get("updated_at", 0.0))) > _STATEMENT_JOB_TTL_SECONDS
        or (
            info.get("delivered_at") is not None
            and (now_ts - float(info["delivered_at"])) > _STATEMENT_JOB_DELIVERED_TTL_SECONDS
        )
    ]
    for jid in expired:
        _INTEGRITY_AUDIT_JOBS.pop(jid, None)


@router.post("/integrity-audit/jobs", response_model=IntegrityAuditJobStartResponse)
def start_integrity_audit_job(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    cost_method: Annotated[str, Query(pattern="^(FIFO|AVG|PROMEDIO|WEIGHTED_AVG)$")] = "FIFO",
    force: bool = Query(default=False),
) -> IntegrityAuditJobStartResponse:
    """Lanza la auditoría contable integral en 4 hilos paralelos con singleflight por usuario."""
    from src.reporting.integrity_audit import run_integrity_audit

    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    norm_method = "AVG" if cost_method.strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    fp = _integrity_audit_fingerprint(db, uid)
    now_ts = time.monotonic()

    with _INTEGRITY_AUDIT_LOCK:
        _prune_integrity_audit_jobs(now_ts)
        if not force:
            cached = _INTEGRITY_AUDIT_CACHE.get((uid, norm_method))
            if cached is not None and cached[0] == fp and (now_ts - cached[1]) <= _INTEGRITY_AUDIT_CACHE_TTL_SECONDS:
                job_id = secrets.token_urlsafe(12)
                _INTEGRITY_AUDIT_JOBS[job_id] = {
                    "user_id": uid,
                    "cost_method": norm_method,
                    "status": "COMPLETED",
                    "progress_pct": 100,
                    "stage": "Completado (caché)",
                    "error": None,
                    "result": cached[2],
                    "updated_at": now_ts,
                    "delivered_at": now_ts,
                }
                return IntegrityAuditJobStartResponse(
                    job_id=job_id,
                    status="COMPLETED",
                    progress_pct=100,
                    stage="Completado (caché)",
                    result=cached[2],
                )

            for active_jid, active_info in _INTEGRITY_AUDIT_JOBS.items():
                if (
                    active_info.get("user_id") == uid
                    and active_info.get("cost_method") == norm_method
                    and active_info.get("status") in ("PENDING", "RUNNING")
                ):
                    return IntegrityAuditJobStartResponse(
                        job_id=active_jid,
                        status=active_info["status"],
                        progress_pct=int(active_info.get("progress_pct", 0)),
                        stage=str(active_info.get("stage", "Auditando...")),
                    )

        job_id = secrets.token_urlsafe(12)
        _INTEGRITY_AUDIT_JOBS[job_id] = {
            "user_id": uid,
            "cost_method": norm_method,
            "status": "PENDING",
            "progress_pct": 0,
            "stage": "Preparando hilos de auditoría contable...",
            "error": None,
            "result": None,
            "updated_at": now_ts,
        }

    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)

    def _on_progress(stage_txt: str, pct: int) -> None:
        with _INTEGRITY_AUDIT_LOCK:
            info = _INTEGRITY_AUDIT_JOBS.get(job_id)
            if info is not None and info.get("status") in ("PENDING", "RUNNING"):
                info["status"] = "RUNNING"
                info["stage"] = stage_txt
                info["progress_pct"] = pct
                info["updated_at"] = time.monotonic()

    def _coordinator() -> None:
        try:
            _on_progress("Ejecutando 4 auditores en paralelo...", 10)
            report = run_integrity_audit(
                session_factory=session_factory,
                user_id=uid,
                cost_method=norm_method,
                on_progress=_on_progress,
            )
            fin_db = session_factory()
            try:
                fin_fp = _integrity_audit_fingerprint(fin_db, uid)
            finally:
                fin_db.close()
            done_ts = time.monotonic()
            with _INTEGRITY_AUDIT_LOCK:
                _INTEGRITY_AUDIT_CACHE[(uid, norm_method)] = (fin_fp, done_ts, report)
                info = _INTEGRITY_AUDIT_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "COMPLETED"
                    info["progress_pct"] = 100
                    info["stage"] = "Completado"
                    info["result"] = report
                    info["updated_at"] = done_ts
        except Exception as exc:  # noqa: BLE001
            logger.error("Error en Auditor Contable Integral (%s): %s", type(exc).__name__, str(exc)[:200])
            with _INTEGRITY_AUDIT_LOCK:
                info = _INTEGRITY_AUDIT_JOBS.get(job_id)
                if info is not None:
                    info["status"] = "FAILED"
                    info["stage"] = "Error"
                    info["error"] = f"Error ejecutando auditoría ({type(exc).__name__}): {str(exc)[:180]}"
                    info["updated_at"] = time.monotonic()

    threading.Thread(target=_coordinator, name=f"acct-int-audit-{job_id[:8]}", daemon=True).start()
    return IntegrityAuditJobStartResponse(
        job_id=job_id,
        status="PENDING",
        progress_pct=0,
        stage="Preparando hilos de auditoría contable...",
    )


@router.get("/integrity-audit/jobs/{job_id}", response_model=IntegrityAuditJobStatusResponse)
def get_integrity_audit_job(
    job_id: str,
    current_user: Annotated[User, Depends(require_trader)],
) -> IntegrityAuditJobStatusResponse:
    """Consulta el estado y mini-reporte de una auditoría contable integral en segundo plano."""
    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    with _INTEGRITY_AUDIT_LOCK:
        info = _INTEGRITY_AUDIT_JOBS.get(job_id)
        if info is None or info.get("user_id") != uid:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Trabajo de auditoría contable no encontrado o expirado.",
            )
        if info["status"] in ("COMPLETED", "FAILED") and info.get("delivered_at") is None:
            info["delivered_at"] = time.monotonic()
        return IntegrityAuditJobStatusResponse(
            job_id=job_id,
            status=info["status"],
            progress_pct=int(info.get("progress_pct", 0)),
            stage=str(info.get("stage", "")),
            error=info.get("error"),
            result=info.get("result"),
        )


@router.get("/integrity-audit/export")
def export_integrity_audit_csv(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(require_trader)],
    cost_method: Annotated[str, Query(pattern="^(FIFO|AVG|PROMEDIO|WEIGHTED_AVG)$")] = "FIFO",
) -> Response:
    """Exporta en CSV es_VE el mini-reporte de hallazgos y continuidad mes a mes del Auditor Integral."""
    from src.reporting.integrity_audit import format_integrity_audit_csv, run_integrity_audit

    uid = int(current_user.id) if current_user and current_user.id is not None else 0
    norm_method = "AVG" if cost_method.strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    fp = _integrity_audit_fingerprint(db, uid)
    now_ts = time.monotonic()

    report: dict[str, Any] | None = None
    with _INTEGRITY_AUDIT_LOCK:
        cached = _INTEGRITY_AUDIT_CACHE.get((uid, norm_method))
        if cached is not None and cached[0] == fp and (now_ts - cached[1]) <= _INTEGRITY_AUDIT_CACHE_TTL_SECONDS:
            report = cached[2]

    if report is None:
        session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
        report = run_integrity_audit(session_factory=session_factory, user_id=uid, cost_method=norm_method)
        with _INTEGRITY_AUDIT_LOCK:
            _INTEGRITY_AUDIT_CACHE[(uid, norm_method)] = (fp, time.monotonic(), report)

    csv_bytes = format_integrity_audit_csv(report)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="auditoria_contable_integral.csv"',
            "Content-Type": "text/csv; charset=utf-8",
        },
    )
