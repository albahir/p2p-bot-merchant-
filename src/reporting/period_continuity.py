"""Motor de continuidad contable automática entre períodos mensuales (SPEC-030).

Resuelve recursivamente saldos iniciales de USDT (1.1.05) y Bancos Nacionales VES (1.1.01)
entre mes N y mes N+1 manteniendo intactos los lotes FIFO/Promedio históricos remanentes
para evitar cualquier doble conteo PEPS.
"""

from __future__ import annotations

import calendar
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.core.spread_monitor import SpreadMonitor
from src.data.models import (
    AccountingPeriodBalance,
    FiscalPeriodSnapshot,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.islr_calculator import extract_wallet_unit_cost_ves, is_wallet_movement_pending
from src.reporting.tax_engine import (
    FIFOCostMethod,
    TaxLot,
    WeightedAverageCostMethod,
)

if TYPE_CHECKING:
    from src.reporting.accounting_engine import AccountingEngine

VET_TZ = timezone(timedelta(hours=-4))


@dataclass
class ResolvedPeriodOpening:
    """Resultado completo de apertura contable y lotes FIFO/AVG heredados para un mes YYYY-MM."""

    period: str
    year: int
    month: int
    source: str  # "saved" | "carried_over" | "profile_default" | "empty"
    carried_from: str | None
    is_closed: bool
    is_manual_opening: bool
    cutoff_start_date: date | None
    initial_usdt: float
    initial_usdt_cost_ves: float
    initial_banks: dict[str, float]
    initial_lots: list[TaxLot] = field(default_factory=list)
    actual_final_usdt: float | None = None
    actual_final_banks: dict[str, float] | None = None
    bcv_day1_rate: float = 0.0
    history_chain_start_utc: datetime | None = None


_OPENING_CACHE: dict[tuple[int | None, int, int, str], tuple[float, ResolvedPeriodOpening]] = {}
_OPENING_CACHE_TTL_SEC: float = 300.0
_OPENING_LOCKS: dict[int | None, threading.RLock] = {}
_OPENING_LOCKS_GUARD = threading.Lock()


def _get_opening_lock(uid: int | None) -> threading.RLock:
    with _OPENING_LOCKS_GUARD:
        lock = _OPENING_LOCKS.get(uid)
        if lock is None:
            lock = threading.RLock()
            _OPENING_LOCKS[uid] = lock
        return lock


def invalidate_opening_cache(user_id: int | None = None) -> int:
    """Invalida la caché de aperturas continuas para el usuario dado (o todos si user_id es None)."""
    if user_id is None:
        n = len(_OPENING_CACHE)
        _OPENING_CACHE.clear()
        return n
    keys = [k for k in _OPENING_CACHE if k[0] == user_id]
    for k in keys:
        _OPENING_CACHE.pop(k, None)
    return len(keys)


def _clone_opening(op: ResolvedPeriodOpening) -> ResolvedPeriodOpening:
    return ResolvedPeriodOpening(
        period=op.period,
        year=op.year,
        month=op.month,
        source=op.source,
        carried_from=op.carried_from,
        is_closed=op.is_closed,
        is_manual_opening=op.is_manual_opening,
        cutoff_start_date=op.cutoff_start_date,
        initial_usdt=op.initial_usdt,
        initial_usdt_cost_ves=op.initial_usdt_cost_ves,
        initial_banks=dict(op.initial_banks),
        initial_lots=[
            TaxLot(
                crypto_amount=float(l.crypto_amount),
                total_cost_fiat=float(l.total_cost_fiat),
                unit_cost_fiat=float(l.unit_cost_fiat),
            )
            for l in op.initial_lots
        ],
        actual_final_usdt=op.actual_final_usdt,
        actual_final_banks=dict(op.actual_final_banks) if op.actual_final_banks is not None else None,
        bcv_day1_rate=op.bcv_day1_rate,
        history_chain_start_utc=op.history_chain_start_utc,
    )


def prev_year_month(year: int, month: int) -> tuple[int, int]:
    """Retorna (año, mes) inmediatamente anterior."""
    return (year - 1, 12) if month == 1 else (year, month - 1)


def next_year_month(year: int, month: int) -> tuple[int, int]:
    """Retorna (año, mes) inmediatamente siguiente."""
    return (year + 1, 1) if month == 12 else (year, month + 1)


def period_vet_bounds_utc(
    year: int,
    month: int,
    cutoff_start_date: date | None = None,
) -> tuple[datetime, datetime]:
    """Retorna límites (start_utc, end_utc) naive UTC para el mes VET."""
    days_in_month = calendar.monthrange(year, month)[1]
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
    start_utc = datetime(year, month, start_day, 0, 0, 0, tzinfo=VET_TZ).astimezone(UTC).replace(tzinfo=None)
    end_utc = (
        datetime(year, month, days_in_month, 23, 59, 59, 999999, tzinfo=VET_TZ)
        .astimezone(UTC)
        .replace(tzinfo=None)
    )
    return start_utc, end_utc


def _canonicalize_bank_map(raw: dict[str, Any] | None) -> dict[str, float]:
    clean: dict[str, float] = {}
    if not raw:
        return clean
    for raw_k, raw_v in raw.items():
        canon = SpreadMonitor.canonical_user_bank_name(str(raw_k or ""))
        if not canon:
            continue
        clean[canon] = round(clean.get(canon, 0.0) + max(0.0, float(raw_v or 0.0)), 2)
    return clean


def _get_period_row(db: Session, uid: int | None, period: str) -> AccountingPeriodBalance | None:
    q = db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.period == period)
    if uid is not None:
        q = q.filter(AccountingPeriodBalance.user_id == uid)
    return q.first()


def _earliest_user_ym(db: Session, uid: int | None) -> tuple[int, int] | None:
    """Determina el (año, mes) VET más antiguo con actividad o configuración del usuario."""
    candidates: list[tuple[int, int]] = []

    def _to_vet_ym(dt: datetime | None) -> tuple[int, int] | None:
        if dt is None:
            return None
        aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
        vet_dt = aware.astimezone(VET_TZ)
        return (vet_dt.year, vet_dt.month)

    oq: Any = db.query(func.min(Order.created_at)).filter(Order.order_status == "COMPLETED")
    wq: Any = db.query(func.min(WalletMovement.timestamp))
    jq: Any = db.query(func.min(JournalEntry.date_time))
    pq: Any = db.query(func.min(AccountingPeriodBalance.period))
    sq: Any = db.query(func.min(FiscalPeriodSnapshot.period))
    if uid is not None:
        oq = oq.filter(Order.user_id == uid)
        wq = wq.filter(WalletMovement.user_id == uid)
        jq = jq.filter(JournalEntry.user_id == uid)
        pq = pq.filter(AccountingPeriodBalance.user_id == uid)
        sq = sq.filter(FiscalPeriodSnapshot.user_id == uid)

    for q in (oq, wq, jq):
        ym = _to_vet_ym(cast(datetime | None, q.scalar()))
        if ym is not None:
            candidates.append(ym)

    for pq_item in (pq, sq):
        per = pq_item.scalar()
        if isinstance(per, str) and "-" in per:
            try:
                y_s, m_s = per.split("-", 1)
                candidates.append((int(y_s), int(m_s)))
            except ValueError:
                pass

    return min(candidates) if candidates else None


def _is_explicit_manual_row(row: AccountingPeriodBalance) -> bool:
    """Distingue una apertura fijada manualmente frente a un registro en cero o heredado automáticamente."""
    if bool(getattr(row, "is_manual_opening", False)):
        return True
    if getattr(row, "carried_from_period", None):
        return False
    # Compatibilidad legacy: una apertura con USDT declarado se considera manual; una fila
    # con solo saldos bancarios y 0 USDT no debe bloquear la continuidad de lotes PEPS.
    return float(row.initial_usdt or 0.0) > 1e-8


def _adjust_open_lots_to_target(
    open_lots: list[TaxLot],
    target_usdt: float,
    fallback_bcv: float,
) -> list[TaxLot]:
    """Ajusta una copia de open_lots al saldo final real de USDT si hubo merma o sobrante de cierre."""
    target = round(max(0.0, float(target_usdt)), 6)
    lots = [
        TaxLot(
            crypto_amount=float(l.crypto_amount),
            total_cost_fiat=float(l.total_cost_fiat),
            unit_cost_fiat=float(l.unit_cost_fiat),
        )
        for l in open_lots
        if float(l.crypto_amount or 0.0) > 1e-8
    ]
    current_total = round(sum(l.crypto_amount for l in lots), 6)
    diff = round(target - current_total, 6)
    if abs(diff) <= 1e-5:
        return lots
    if diff > 0:
        avg_u = (sum(l.total_cost_fiat for l in lots) / current_total) if current_total > 1e-8 else fallback_bcv
        lots.append(
            TaxLot(
                crypto_amount=diff,
                total_cost_fiat=round(diff * avg_u, 2),
                unit_cost_fiat=avg_u,
            )
        )
        return lots

    # Recortar sobrante (FIFO desde el lote más antiguo)
    to_trim = abs(diff)
    trimmed: list[TaxLot] = []
    for l in lots:
        if to_trim <= 1e-8:
            trimmed.append(l)
            continue
        if l.crypto_amount <= to_trim + 1e-8:
            to_trim = max(0.0, to_trim - l.crypto_amount)
            continue
        rem = l.crypto_amount - to_trim
        to_trim = 0.0
        trimmed.append(
            TaxLot(
                crypto_amount=rem,
                total_cost_fiat=rem * l.unit_cost_fiat,
                unit_cost_fiat=l.unit_cost_fiat,
            )
        )
    return trimmed


def _compute_period_end_open_lots(
    db: Session,
    uid: int | None,
    opening: ResolvedPeriodOpening,
    *,
    cost_method: str = "FIFO",
) -> list[TaxLot]:
    """Ejecuta FIFO/AVG únicamente en la ventana del mes N partiendo de sus open_lots de apertura."""
    start_utc, end_utc = period_vet_bounds_utc(opening.year, opening.month, opening.cutoff_start_date)

    oq = db.query(Order).filter(
        Order.order_status == "COMPLETED",
        Order.asset == "USDT",
        cast(Any, Order.created_at) >= start_utc,
        cast(Any, Order.created_at) <= end_utc,
    )
    if uid is not None:
        oq = oq.filter(Order.user_id == uid)
    orders_list = list(oq.order_by(Order.created_at.asc(), Order.id.asc()).all())

    wq = db.query(WalletMovement).filter(
        WalletMovement.asset == "USDT",
        cast(Any, WalletMovement.timestamp) >= start_utc,
        cast(Any, WalletMovement.timestamp) <= end_utc,
    )
    if uid is not None:
        wq = wq.filter(WalletMovement.user_id == uid)
    wm_list = [
        m
        for m in wq.order_by(WalletMovement.timestamp.asc(), WalletMovement.id.asc()).all()
        if str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
        and not is_wallet_movement_pending(m)
    ]

    bcv_map: dict[date, float] = {}
    hist_svc = BCVHistoryService(db, auto_commit=False)
    for m in wm_list:
        if str(getattr(m, "movement_type", "") or "").upper() != "DEPOSIT":
            continue
        col_u = getattr(m, "unit_cost_ves", None)
        if (col_u is not None and float(col_u) > 0.0) or extract_wallet_unit_cost_ves(cast(str | None, m.note)) is not None:
            continue
        ts_m = cast(datetime | None, m.timestamp)
        if ts_m is None:
            continue
        try:
            vet_d = hist_svc.to_venezuela_time(ts_m).date()
            if vet_d not in bcv_map:
                day_r = hist_svc.get_rate_for_date(vet_d)
                if day_r and float(day_r) > 0.0:
                    bcv_map[vet_d] = float(day_r)
        except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
            pass

    norm_method = "AVG" if str(cost_method or "FIFO").strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    fallback = opening.bcv_day1_rate if opening.bcv_day1_rate > 0.0 else None
    calc = (
        WeightedAverageCostMethod(initial_inventory=opening.initial_lots, fallback_bcv_rate=fallback)
        if norm_method == "AVG"
        else FIFOCostMethod(initial_inventory=opening.initial_lots, fallback_bcv_rate=fallback)
    )
    calc.process_orders(
        orders_list,
        wallet_movements=wm_list or None,
        bcv_rate_by_date=bcv_map or None,
        asset="USDT",
    )
    return [
        TaxLot(
            crypto_amount=float(l.crypto_amount),
            total_cost_fiat=float(l.total_cost_fiat),
            unit_cost_fiat=float(l.unit_cost_fiat),
        )
        for l in getattr(calc, "open_lots", [])
        if float(l.crypto_amount or 0.0) > 1e-8
    ]


def compute_period_closing_state(
    db: Session,
    user: User | None,
    year: int,
    month: int,
    *,
    opening: ResolvedPeriodOpening | None = None,
    engine: AccountingEngine | None = None,
    cost_method: str = "FIFO",
) -> tuple[float, dict[str, float], list[TaxLot], float, bool]:
    """Calcula el cierre efectivo (cerrado o teórico acumulado) del mes N para heredar a N+1.

    Retorna: (closing_usdt, closing_banks, closing_open_lots, closing_usdt_cost_ves, has_activity)
    """
    from src.reporting.accounting_engine import AccountingEngine

    uid = int(user.id) if user is not None and user.id is not None else None
    eff_opening = opening or resolve_period_opening(db, user, year, month, cost_method=cost_method)
    eng = engine or AccountingEngine(db=db, user_id=uid)
    row = _get_period_row(db, uid, eff_opening.period)

    open_lots = _compute_period_end_open_lots(db, uid, eff_opening, cost_method=cost_method)
    live = eng.get_live_theoretical_balance(
        year=year,
        month=month,
        initial_balances={
            "crypto_usdt": eff_opening.initial_usdt,
            "banks": eff_opening.initial_banks,
        },
        cutoff_start_date=eff_opening.cutoff_start_date,
    )

    if row is not None and bool(row.is_closed) and (row.actual_final_usdt is not None or row.actual_final_banks):
        closing_usdt = round(float(row.actual_final_usdt if row.actual_final_usdt is not None else live.theoretical_usdt), 4)
        live_banks = {b.bank_name: round(float(b.theoretical_ves), 2) for b in live.bank_breakdown}
        closing_banks = {**eff_opening.initial_banks, **live_banks, **(row.actual_final_banks or {})}
        adjusted_lots = _adjust_open_lots_to_target(open_lots, closing_usdt, eff_opening.bcv_day1_rate)
        closing_cost_ves = round(sum(l.total_cost_fiat for l in adjusted_lots), 2)
        return closing_usdt, closing_banks, adjusted_lots, closing_cost_ves, True

    prev_snap_q = db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == eff_opening.period)
    if uid is not None:
        prev_snap_q = prev_snap_q.filter(FiscalPeriodSnapshot.user_id == uid)
    prev_snap = prev_snap_q.order_by(FiscalPeriodSnapshot.id.desc()).first()
    if prev_snap is not None:
        closing_usdt = round(float(prev_snap.actual_final_balance or 0.0), 4)
        live_banks = {b.bank_name: round(float(b.theoretical_ves), 2) for b in live.bank_breakdown}
        closing_banks = {**eff_opening.initial_banks, **live_banks}
        adjusted_lots = _adjust_open_lots_to_target(open_lots, closing_usdt, eff_opening.bcv_day1_rate)
        closing_cost_ves = round(sum(l.total_cost_fiat for l in adjusted_lots), 2)
        return closing_usdt, closing_banks, adjusted_lots, closing_cost_ves, True

    has_activity = bool(
        eff_opening.source not in ("empty", "profile_default")
        or eff_opening.initial_usdt > 1e-8
        or any(abs(v) > 0.01 for v in eff_opening.initial_banks.values())
        or live.inflow_usdt > 0.0
        or live.outflow_usdt > 0.0
        or live.other_inflow_usdt > 0.0
        or live.other_outflow_usdt > 0.0
        or live.total_inflows_ves > 0.0
        or live.total_outflows_ves > 0.0
    )
    closing_usdt = round(float(live.theoretical_usdt or 0.0), 4)
    closing_banks = dict(eff_opening.initial_banks)
    for b in live.bank_breakdown:
        if b.bank_name == "Banco Principal" and eff_opening.initial_banks and abs(b.theoretical_ves) <= 0.01:
            continue
        closing_banks[b.bank_name] = round(float(b.theoretical_ves), 2)
    adjusted_lots = _adjust_open_lots_to_target(open_lots, closing_usdt, eff_opening.bcv_day1_rate)
    closing_cost_ves = round(sum(l.total_cost_fiat for l in adjusted_lots), 2)
    return closing_usdt, closing_banks, adjusted_lots, closing_cost_ves, has_activity


def resolve_period_opening(
    db: Session,
    user: User | None,
    year: int,
    month: int,
    *,
    cost_method: str = "FIFO",
    _depth: int = 0,
    _max_depth: int = 36,
    _earliest_ym: tuple[int, int] | None = None,
) -> ResolvedPeriodOpening:
    """Resuelve los saldos iniciales y lotes FIFO reales de un período YYYY-MM con continuidad automática."""
    uid = int(user.id) if user is not None and user.id is not None else None
    cache_key = (uid, year, month, cost_method.strip().upper())
    with _get_opening_lock(uid):
        cached = _OPENING_CACHE.get(cache_key)
        if cached is not None and (time.monotonic() - cached[0]) < _OPENING_CACHE_TTL_SEC:
            return _clone_opening(cached[1])
        return _resolve_period_opening_locked(
            db,
            user,
            year,
            month,
            uid=uid,
            cache_key=cache_key,
            cost_method=cost_method,
            _depth=_depth,
            _max_depth=_max_depth,
            _earliest_ym=_earliest_ym,
        )


def _resolve_period_opening_locked(
    db: Session,
    user: User | None,
    year: int,
    month: int,
    *,
    uid: int | None,
    cache_key: tuple[int | None, int, int, str],
    cost_method: str = "FIFO",
    _depth: int = 0,
    _max_depth: int = 36,
    _earliest_ym: tuple[int, int] | None = None,
) -> ResolvedPeriodOpening:

    period = f"{year:04d}-{month:02d}"
    row = _get_period_row(db, uid, period)
    cutoff_date: date | None = cast(date | None, row.cutoff_start_date) if row is not None else None

    eff_bcv_date = (
        cutoff_date
        if (cutoff_date is not None and cutoff_date.year == year and cutoff_date.month == month)
        else date(year, month, 1)
    )
    hist_svc = BCVHistoryService(db, auto_commit=False)
    bcv_day1 = float(hist_svc.get_rate_for_date(eff_bcv_date) or 0.0)

    user_prefs = list(getattr(user, "preferred_banks", []) or []) if user is not None else []
    base_banks: dict[str, float] = {
        canon: 0.0
        for b in user_prefs
        if (canon := SpreadMonitor.canonical_user_bank_name(b))
    }

    if row is not None and _is_explicit_manual_row(row):
        init_u = round(float(row.initial_usdt or 0.0), 4)
        init_cost = round(float(row.initial_usdt_cost_ves or 0.0), 2)
        carried_from: str | None = None
        inherited_banks: dict[str, float] = {}
        source_name = "saved"
        init_lots: list[TaxLot] = []
        if init_u > 1e-8:
            if init_cost <= 0.0 and bcv_day1 > 0.0:
                init_cost = round(init_u * bcv_day1, 2)
            init_lots = [
                TaxLot(crypto_amount=init_u, total_cost_fiat=init_cost, unit_cost_fiat=(init_cost / init_u))
            ]
        elif _depth < _max_depth:
            # Una fila manual con 0 USDT pero con historial previo no debe hacer desaparecer el
            # inventario PEPS heredado (causa de salidas sin asiento 3.1.02/1.1.05).
            earliest_ym = _earliest_ym if _earliest_ym is not None else _earliest_user_ym(db, uid)
            prev_y, prev_m = prev_year_month(year, month)
            if earliest_ym is not None and (prev_y, prev_m) >= earliest_ym:
                prev_opening = resolve_period_opening(
                    db,
                    user,
                    prev_y,
                    prev_m,
                    cost_method=cost_method,
                    _depth=_depth + 1,
                    _max_depth=_max_depth,
                    _earliest_ym=earliest_ym,
                )
                c_usdt, c_banks, c_lots, c_cost, has_prev_activity = compute_period_closing_state(
                    db,
                    user,
                    prev_y,
                    prev_m,
                    opening=prev_opening,
                    cost_method=cost_method,
                )
                if has_prev_activity and c_usdt > 1e-8:
                    init_u = round(c_usdt, 4)
                    if c_cost <= 0.0 and bcv_day1 > 0.0:
                        c_cost = round(c_usdt * bcv_day1, 2)
                        c_lots = [
                            TaxLot(crypto_amount=c_usdt, total_cost_fiat=c_cost, unit_cost_fiat=(c_cost / c_usdt))
                        ]
                    init_cost = round(c_cost, 2)
                    init_lots = c_lots
                    inherited_banks = c_banks
                    carried_from = f"{prev_y:04d}-{prev_m:02d}"
                    source_name = "carried_over" if not bool(row.is_manual_opening) else "saved"
        if inherited_banks:
            manual_bank_overrides = {
                k: v for k, v in row.initial_banks.items() if float(v or 0.0) > 0.01
            }
            effective_banks = {
                **base_banks,
                **_canonicalize_bank_map(inherited_banks),
                **manual_bank_overrides,
            }
        else:
            effective_banks = {**base_banks, **row.initial_banks}
        start_utc, _ = period_vet_bounds_utc(year, month, cutoff_date)
        res_manual = ResolvedPeriodOpening(
            period=period,
            year=year,
            month=month,
            source=source_name,
            carried_from=carried_from,
            is_closed=bool(row.is_closed),
            is_manual_opening=True,
            cutoff_start_date=cutoff_date,
            initial_usdt=init_u,
            initial_usdt_cost_ves=init_cost,
            initial_banks=effective_banks,
            initial_lots=init_lots,
            actual_final_usdt=round(float(row.actual_final_usdt), 4) if row.actual_final_usdt is not None else None,
            actual_final_banks=row.actual_final_banks,
            bcv_day1_rate=round(bcv_day1, 4),
            history_chain_start_utc=start_utc,
        )
        _OPENING_CACHE[cache_key] = (time.monotonic(), _clone_opening(res_manual))
        return res_manual

    # Revisar si existe historial anterior para heredar en cadena sin recorrer meses vacíos inútiles
    earliest_ym = _earliest_ym if _earliest_ym is not None else _earliest_user_ym(db, uid)
    prev_y, prev_m = prev_year_month(year, month)
    if _depth < _max_depth and earliest_ym is not None and (prev_y, prev_m) >= earliest_ym:
        prev_opening = resolve_period_opening(
            db,
            user,
            prev_y,
            prev_m,
            cost_method=cost_method,
            _depth=_depth + 1,
            _max_depth=_max_depth,
            _earliest_ym=earliest_ym,
        )
        c_usdt, c_banks, c_lots, c_cost_ves, has_prev_activity = compute_period_closing_state(
            db,
            user,
            prev_y,
            prev_m,
            opening=prev_opening,
            cost_method=cost_method,
        )
        if has_prev_activity:
            if c_cost_ves <= 0.0 and c_usdt > 0.0 and bcv_day1 > 0.0:
                c_cost_ves = round(c_usdt * bcv_day1, 2)
                c_lots = [TaxLot(crypto_amount=c_usdt, total_cost_fiat=c_cost_ves, unit_cost_fiat=(c_cost_ves / c_usdt))]
            row_bank_overrides = (
                {k: v for k, v in row.initial_banks.items() if float(v or 0.0) > 0.01}
                if row is not None
                else {}
            )
            res_carried = ResolvedPeriodOpening(
                period=period,
                year=year,
                month=month,
                source="carried_over",
                carried_from=f"{prev_y:04d}-{prev_m:02d}",
                is_closed=bool(row.is_closed) if row is not None else False,
                is_manual_opening=False,
                cutoff_start_date=cutoff_date,
                initial_usdt=round(c_usdt, 4),
                initial_usdt_cost_ves=round(c_cost_ves, 2),
                initial_banks={**base_banks, **_canonicalize_bank_map(c_banks), **row_bank_overrides},
                initial_lots=c_lots,
                actual_final_usdt=(
                    round(float(row.actual_final_usdt), 4)
                    if (row is not None and row.actual_final_usdt is not None)
                    else None
                ),
                actual_final_banks=row.actual_final_banks if row is not None else None,
                bcv_day1_rate=round(bcv_day1, 4),
                history_chain_start_utc=prev_opening.history_chain_start_utc,
            )
            _OPENING_CACHE[cache_key] = (time.monotonic(), _clone_opening(res_carried))
            return res_carried

    # Fallback para el primer mes sin predecesor
    profile_banks = _canonicalize_bank_map(getattr(user, "bank_initial_balances", {}) or {}) if user is not None else {}
    merged_banks = {**base_banks, **profile_banks}
    start_utc, _ = period_vet_bounds_utc(year, month, cutoff_date)
    if row is not None:
        row_init_u = round(float(row.initial_usdt or 0.0), 4)
        row_init_cost = round(float(row.initial_usdt_cost_ves or 0.0), 2)
        if row_init_cost <= 0.0 and row_init_u > 0.0 and bcv_day1 > 0.0:
            row_init_cost = round(row_init_u * bcv_day1, 2)
        row_init_lots = (
            [
                TaxLot(
                    crypto_amount=row_init_u,
                    total_cost_fiat=row_init_cost,
                    unit_cost_fiat=(row_init_cost / row_init_u),
                )
            ]
            if row_init_u > 1e-8
            else []
        )
        res_saved = ResolvedPeriodOpening(
            period=period,
            year=year,
            month=month,
            source="saved",
            carried_from=cast(str | None, getattr(row, "carried_from_period", None)),
            is_closed=bool(row.is_closed),
            is_manual_opening=bool(getattr(row, "is_manual_opening", False)),
            cutoff_start_date=cutoff_date,
            initial_usdt=row_init_u,
            initial_usdt_cost_ves=row_init_cost,
            initial_banks={**merged_banks, **row.initial_banks},
            initial_lots=row_init_lots,
            actual_final_usdt=round(float(row.actual_final_usdt), 4) if row.actual_final_usdt is not None else None,
            actual_final_banks=row.actual_final_banks,
            bcv_day1_rate=round(bcv_day1, 4),
            history_chain_start_utc=start_utc,
        )
        _OPENING_CACHE[cache_key] = (time.monotonic(), _clone_opening(res_saved))
        return res_saved

    res_empty = ResolvedPeriodOpening(
        period=period,
        year=year,
        month=month,
        source="profile_default" if profile_banks else "empty",
        carried_from=None,
        is_closed=False,
        is_manual_opening=False,
        cutoff_start_date=None,
        initial_usdt=0.0,
        initial_usdt_cost_ves=0.0,
        initial_banks=merged_banks,
        initial_lots=[],
        actual_final_usdt=None,
        actual_final_banks=None,
        bcv_day1_rate=round(bcv_day1, 4),
        history_chain_start_utc=start_utc,
    )
    _OPENING_CACHE[cache_key] = (time.monotonic(), _clone_opening(res_empty))
    return res_empty
