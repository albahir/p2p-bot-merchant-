"""Motor de auditoría cronológica fila por fila para /orders (PEPS/AVG, lotes FIFO antes/después y comisiones acumuladas)."""

from __future__ import annotations

import csv
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from src.data.models import BankVoucher, Order, User, WalletMovement
from src.data.repositories import (
    OrderRepository,
    WalletMovementRepository,
    _apply_user_scope,
)
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.bcv_service import BCVService
from src.reporting.islr_calculator import is_non_p2p_convert_deposit, is_wallet_movement_pending
from src.reporting.period_continuity import resolve_period_opening
from src.reporting.tax_engine import (
    TaxLot,
    _build_sell_trade_result,
    _build_unified_timeline,
    _lookup_movement_bcv_rate,
    _lookup_movement_official_bcv_rate,
    _normalize_utc_dt,
    resolve_order_fiat_ves,
)

_VET_TZ = timezone(timedelta(hours=-4))


@dataclass
class OrdersAuditSummary:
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


def _safe_csv_cell(raw: Any) -> str:
    s = str(raw if raw is not None else "")
    if len(s) > 1 and s[0] in ("=", "+", "-", "@") and not (s[0] in ("-", "+") and s[1:2].isdigit()):
        return f"'{s}"
    return s


def _safe_csv_id(raw: Any) -> str:
    s = str(raw if raw is not None else "").strip()
    if not s:
        return "-"
    return f"'{s}" if s.isdigit() and len(s) >= 12 else _safe_csv_cell(s)


def build_orders_calculation_audit(
    db: Session,
    current_user: User,
    *,
    period: str | None = None,
    all_time: bool = False,
    cost_method: str = "FIFO",
    date_from_dt: datetime | None = None,
    date_to_dt: datetime | None = None,
    payment_method_filter: str | None = None,
    trade_type_filter: str | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    search: str | None = None,
    order_status: str | None = None,
    asset: str = "ALL",
    event_kind_filter: str = "ALL",
    audit_status_filter: str = "ALL",
    audit_query: str | None = None,
    sort_order: str = "desc",
    page: int = 1,
    page_size: int = 100,
    paginate: bool = True,
) -> tuple[OrdersAuditSummary, list[dict[str, Any]], int, int]:
    """Ejecuta la trazabilidad cronológica completa FIFO/AVG y devuelve resumen + filas filtradas/paginadas."""
    uid = int(current_user.id) if current_user and current_user.id is not None else None
    hist_svc = BCVHistoryService(db, bcv_live_service=BCVService(), auto_commit=False)
    try:
        hist_svc.seed_historical_rates_if_missing()
    except (RuntimeError, ValueError, OSError):
        pass

    eff_period = period or datetime.now(UTC).astimezone(_VET_TZ).strftime("%Y-%m")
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

    eff_start_dt: datetime | None = None
    eff_end_dt: datetime | None = None
    if all_time and date_from_dt is None and date_to_dt is None:
        eff_start_dt = None
        eff_end_dt = None
        scope_label = "Histórico completo"
    elif date_from_dt is not None or date_to_dt is not None:
        eff_start_dt = date_from_dt
        eff_end_dt = date_to_dt
        f_txt = (
            date_from_dt.replace(tzinfo=UTC).astimezone(_VET_TZ).date().isoformat()
            if date_from_dt
            else "inicio"
        )
        t_txt = (
            date_to_dt.replace(tzinfo=UTC).astimezone(_VET_TZ).date().isoformat()
            if date_to_dt
            else "hoy"
        )
        scope_label = f"{f_txt} → {t_txt}"
    else:
        p_year, p_month = [int(x) for x in eff_period.split("-", 1)]
        start_base = datetime(p_year, p_month, 1, 0, 0, 0) + timedelta(hours=4)
        next_m = datetime(p_year + (1 if p_month == 12 else 0), 1 if p_month == 12 else p_month + 1, 1, 0, 0, 0) + timedelta(hours=4)
        eff_start_dt = start_base
        eff_end_dt = next_m - timedelta(microseconds=1)
        scope_label = eff_period

    resolved_opening = None
    if not has_custom_slice and "-" in eff_period:
        try:
            p_y, p_m = [int(x) for x in eff_period.split("-", 1)]
            resolved_opening = resolve_period_opening(db, current_user, p_y, p_m, cost_method=cost_method)
            if resolved_opening.cutoff_start_date is not None:
                c_dt = datetime.combine(resolved_opening.cutoff_start_date, datetime.min.time()) + timedelta(hours=4)
                if eff_start_dt is None or c_dt > eff_start_dt:
                    eff_start_dt = c_dt
        except (ValueError, TypeError):
            resolved_opening = None

    initial_lots: list[TaxLot] = []
    initial_balance = 0.0
    if resolved_opening is not None and float(resolved_opening.initial_usdt or 0.0) > 0.0:
        initial_balance = float(resolved_opening.initial_usdt)
        initial_lots = [
            TaxLot(
                crypto_amount=float(l.crypto_amount),
                total_cost_fiat=float(l.total_cost_fiat),
                unit_cost_fiat=float(l.unit_cost_fiat),
                acquired_at=l.acquired_at,
            )
            for l in resolved_opening.initial_lots
            if float(l.crypto_amount or 0.0) > 1e-8
        ]

    history_start_dt = (
        eff_start_dt
        if (resolved_opening is not None and (initial_lots or (eff_start_dt is not None and not has_custom_slice and initial_balance > 0.0)))
        else None
    )

    asset_norm = (
        asset.strip().upper()
        if asset and asset.strip().upper() not in ("", "ALL", "TODOS", "*")
        else None
    )

    order_repo = OrderRepository(db, user_id=uid)
    wallet_repo = WalletMovementRepository(db, user_id=uid)
    history_orders = [
        o
        for o in order_repo.list_completed(start_date=history_start_dt, end_date=eff_end_dt)
        if asset_norm is None or (o.asset or "").upper() == asset_norm
    ]
    all_hist_movs = [
        m
        for m in wallet_repo.list_completed(start_date=history_start_dt, end_date=eff_end_dt)
        if (asset_norm is None or (m.asset or "").upper() == asset_norm)
        and not is_wallet_movement_pending(m)
        and not is_non_p2p_convert_deposit(m)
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

    def _mov_matches_slice(m: WalletMovement) -> bool:
        raw_dt = cast(datetime | None, m.timestamp)
        if raw_dt is not None:
            m_naive = raw_dt.astimezone(UTC).replace(tzinfo=None) if raw_dt.tzinfo is not None else raw_dt
            if eff_start_dt is not None and m_naive < eff_start_dt:
                return False
            if eff_end_dt is not None and m_naive > eff_end_dt:
                return False
        if payment_method_filter and payment_method_filter.strip():
            pm = str(getattr(m, "network", "") or "").lower()
            if payment_method_filter.strip().lower() not in pm:
                return False
        if trade_type_filter and trade_type_filter.strip().upper() in ("BUY", "SELL"):
            # Si el usuario filtró explícitamente Compras o Ventas P2P, omitimos movimientos externos del alcance visual
            return False
        m_amt = float(getattr(m, "amount", 0.0) or 0.0)
        if min_amount is not None and m_amt < float(min_amount):
            return False
        if max_amount is not None and m_amt > float(max_amount):
            return False
        if search and search.strip():
            s_low = search.strip().lower()
            hay = f"{getattr(m, 'txid', '') or ''} {getattr(m, 'network', '') or ''} {getattr(m, 'address', '') or ''} {getattr(m, 'note', '') or ''}".lower()
            if s_low not in hay:
                return False
        return True

    scoped_orders = [o for o in history_orders if _order_matches_slice(o)]
    scoped_order_numbers = {str(o.order_number) for o in scoped_orders}

    # Comprobantes bancarios MATCHED por orden y huérfanos en el rango
    matched_fee_by_order: dict[str, float] = {}
    matched_voucher_ids_counted: set[int] = set()
    if scoped_order_numbers:
        ord_list = sorted(scoped_order_numbers)
        for i in range(0, len(ord_list), 500):
            chunk = ord_list[i : i + 500]
            ov_q = db.query(BankVoucher).filter(
                BankVoucher.verification_status == "MATCHED",
                BankVoucher.associated_order_number.in_(chunk),
            )
            for v in _apply_user_scope(db, ov_q, BankVoucher, uid).all():
                ord_key = str(v.associated_order_number or "")
                if ord_key:
                    matched_fee_by_order[ord_key] = matched_fee_by_order.get(ord_key, 0.0) + float(v.bank_fee_ves or 0.0)
                if v.id is not None:
                    matched_voucher_ids_counted.add(int(v.id))

    unlinked_bank_fees_ves = 0.0
    if not has_order_level_filter:
        vouchers_q = db.query(BankVoucher).filter(BankVoucher.verification_status == "MATCHED")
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
        v_period = _apply_user_scope(db, vouchers_q, BankVoucher, uid).all()
        pm_low = payment_method_filter.strip().lower() if (payment_method_filter and payment_method_filter.strip()) else None
        for v in v_period:
            if pm_low and pm_low not in str(v.bank_name or "").lower():
                continue
            if v.id is not None and int(v.id) in matched_voucher_ids_counted:
                continue
            unlinked_bank_fees_ves += float(v.bank_fee_ves or 0.0)

    bcv_map: dict[date, float] = {}
    for m in all_hist_movs:
        if getattr(m, "timestamp", None) is None:
            continue
        d_vet = _normalize_utc_dt(m.timestamp).astimezone(_VET_TZ).date()
        if d_vet not in bcv_map:
            r = hist_svc.get_rate_for_date(d_vet)
            if r and float(r) > 0.0:
                bcv_map[d_vet] = float(r)

    norm_method = "AVG" if cost_method.strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    primary_asset = asset_norm or "USDT"
    inventories: dict[str, list[TaxLot]] = {}
    avg_qty_map: dict[str, float] = {}
    avg_cost_map: dict[str, float] = {}
    if initial_lots:
        inventories[primary_asset] = [
            TaxLot(l.crypto_amount, l.total_cost_fiat, l.unit_cost_fiat, l.acquired_at)
            for l in initial_lots
        ]
        avg_qty_map[primary_asset] = sum(l.crypto_amount for l in inventories[primary_asset])
        avg_cost_map[primary_asset] = sum(l.total_cost_fiat for l in inventories[primary_asset])

    fallback_bcv = float(hist_svc.get_or_fetch_current_rates(force_refresh=False).get("usd") or 0.0)
    last_valid_bcv = fallback_bcv
    timeline = _build_unified_timeline(history_orders, all_hist_movs, asset_filter=asset_norm or "ALL")

    def _inv_snapshot(asset_code: str | None = None) -> tuple[float, float]:
        code = (asset_code or "").strip().upper() or None
        if code is None:
            if norm_method == "AVG":
                return round(sum(avg_qty_map.values()), 8), round(sum(avg_cost_map.values()), 2)
            return (
                round(sum(l.crypto_amount for q in inventories.values() for l in q), 8),
                round(sum(l.total_cost_fiat for q in inventories.values() for l in q), 2),
            )
        if norm_method == "AVG":
            return round(avg_qty_map.get(code, 0.0), 8), round(avg_cost_map.get(code, 0.0), 2)
        inv = inventories.get(code, [])
        return (
            round(sum(l.crypto_amount for l in inv), 8),
            round(sum(l.total_cost_fiat for l in inv), 2),
        )

    def _consume_fifo(asset_code: str, qty: float, sell_dt: datetime | None) -> tuple[float, float, list[tuple[float, float]]]:
        if qty <= 1e-12:
            return 0.0, 0.0, []
        code = (asset_code or "USDT").strip().upper() or "USDT"
        if norm_method == "AVG":
            cur_q = avg_qty_map.get(code, 0.0)
            cur_c = avg_cost_map.get(code, 0.0)
            if cur_q <= 1e-12:
                return 0.0, qty, []
            u_cost = cur_c / cur_q
            if cur_q <= qty:
                matched_c = cur_c
                rem = qty - cur_q
                avg_qty_map[code] = 0.0
                avg_cost_map[code] = 0.0
                return matched_c, rem, []
            matched_c = qty * u_cost
            avg_qty_map[code] = cur_q - qty
            avg_cost_map[code] = cur_c - matched_c
            return matched_c, 0.0, []

        inv = inventories.setdefault(code, [])
        rem = qty
        cost_acc = 0.0
        ages: list[tuple[float, float]] = []
        sell_utc = _normalize_utc_dt(sell_dt) if sell_dt is not None else None
        while rem > 1e-9 and inv:
            lot = inv[0]
            age_d = 0.0
            if sell_utc is not None and lot.acquired_at is not None:
                age_d = max(0.0, (sell_utc - _normalize_utc_dt(lot.acquired_at)).total_seconds() / 86400.0)
            if lot.crypto_amount <= rem:
                cost_acc += lot.total_cost_fiat
                if sell_utc is not None and lot.acquired_at is not None:
                    ages.append((lot.crypto_amount, age_d))
                rem -= lot.crypto_amount
                inv.pop(0)
            else:
                prop = rem / lot.crypto_amount
                used_c = lot.total_cost_fiat * prop
                cost_acc += used_c
                if sell_utc is not None and lot.acquired_at is not None:
                    ages.append((rem, age_d))
                lot.crypto_amount -= rem
                lot.total_cost_fiat -= used_c
                rem = 0.0
        return cost_acc, max(0.0, rem), ages

    def _add_lot(asset_code: str, qty: float, cost_ves: float, acq_dt: datetime | None) -> None:
        if qty <= 0.0:
            return
        code = (asset_code or "USDT").strip().upper() or "USDT"
        if norm_method == "AVG":
            avg_qty_map[code] = avg_qty_map.get(code, 0.0) + qty
            avg_cost_map[code] = avg_cost_map.get(code, 0.0) + cost_ves
            return
        inventories.setdefault(code, []).append(
            TaxLot(
                crypto_amount=qty,
                total_cost_fiat=cost_ves,
                unit_cost_fiat=(cost_ves / qty) if qty > 0 else 0.0,
                acquired_at=_normalize_utc_dt(acq_dt) if acq_dt is not None else None,
            )
        )

    cum_gross_peps_ves = 0.0
    cum_fee_binance_crypto = 0.0
    cum_fee_binance_deductible_ves = 0.0
    cum_fee_bank_ves = 0.0
    cum_fee_binance_buy_info_ves = 0.0
    cum_uncovered_crypto = 0.0
    total_orders_in_scope = 0
    total_movements_in_scope = 0

    audit_rows: list[dict[str, Any]] = []
    seq = 0

    for _, _, _, kind, item in timeline:
        item_asset = str(getattr(item, "asset", "USDT") or "USDT").strip().upper() or "USDT"
        q_before, c_before = _inv_snapshot(item_asset)
        if kind == "MOVEMENT":
            mov = cast(WalletMovement, item)
            m_type = str(getattr(mov, "movement_type", "") or "").upper()
            m_asset = item_asset
            amt = float(getattr(mov, "amount", 0.0) or 0.0)
            fee_m = max(0.0, float(getattr(mov, "fee", 0.0) or 0.0))
            ts_m = cast(datetime | None, getattr(mov, "timestamp", None))
            dt_vet = _normalize_utc_dt(ts_m).astimezone(_VET_TZ) if ts_m else datetime.now(UTC).astimezone(_VET_TZ)
            day_bcv = float(bcv_map.get(dt_vet.date(), 0.0) or 0.0)
            if day_bcv > 0.0:
                last_valid_bcv = day_bcv

            delta_qty = 0.0
            delta_cost_ves = 0.0
            unit_p = 0.0
            uncovered = 0.0
            fee_info_ves = 0.0
            audit_flag = "MOV_CARGA"

            if m_type == "DEPOSIT" and amt > 0.0:
                eff_rate, _ = _lookup_movement_bcv_rate(mov, bcv_map, last_valid_bcv)
                official_r = _lookup_movement_official_bcv_rate(mov, bcv_map, last_valid_bcv)
                if official_r > 0.0:
                    last_valid_bcv = official_r
                dep_cost = amt * eff_rate
                _add_lot(m_asset, amt, dep_cost, ts_m)
                delta_qty = amt
                delta_cost_ves = dep_cost
                unit_p = eff_rate
                audit_flag = "MOV_CARGA"
            elif m_type == "WITHDRAWAL" and (amt + fee_m) > 0.0:
                out_qty = amt + fee_m
                wdr_cost, miss_w, _ = _consume_fifo(m_asset, out_qty, ts_m)
                delta_qty = -out_qty
                delta_cost_ves = -wdr_cost
                unit_p = (wdr_cost / out_qty) if out_qty > 0 else 0.0
                uncovered = miss_w
                eff_r = day_bcv if day_bcv > 0.0 else last_valid_bcv
                fee_info_ves = fee_m * eff_r
                audit_flag = "SIN_COSTO_PEPS" if miss_w > 1e-6 else "MOV_SALIDA"
            else:
                continue

            q_after, c_after = _inv_snapshot(m_asset)
            in_scope = _mov_matches_slice(mov)
            if in_scope:
                seq += 1
                total_movements_in_scope += 1
                cum_fee_binance_crypto += fee_m
                cum_fee_binance_buy_info_ves += fee_info_ves
                cum_uncovered_crypto += uncovered
                cum_ded = cum_fee_binance_deductible_ves + cum_fee_bank_ves
                cum_net = cum_gross_peps_ves - cum_ded
                net_lbl = str(getattr(mov, "network", "") or "WALLET")
                audit_rows.append(
                    {
                        "seq": seq,
                        "event_kind": m_type,
                        "reference": str(getattr(mov, "txid", "") or f"MOV-{getattr(mov, 'id', seq)}"),
                        "timestamp_vet": dt_vet.strftime("%Y-%m-%d %H:%M:%S"),
                        "date_vet": dt_vet.date().isoformat(),
                        "asset": m_asset,
                        "counterparty": str(getattr(mov, "address", "") or net_lbl),
                        "payment_method": net_lbl,
                        "bcv_rate": round(day_bcv if day_bcv > 0 else last_valid_bcv, 4),
                        "fifo_qty_before": round(q_before, 4),
                        "fifo_cost_before_ves": round(c_before, 2),
                        "delta_qty": round(delta_qty, 4),
                        "delta_cost_ves": round(delta_cost_ves, 2),
                        "unit_price_ves": round(unit_p, 4),
                        "effective_unit_price_ves": round(unit_p, 4),
                        "fifo_qty_after": round(q_after, 4),
                        "fifo_cost_after_ves": round(c_after, 2),
                        "order_revenue_ves": 0.0,
                        "order_peps_cost_ves": round(abs(delta_cost_ves), 2) if m_type == "WITHDRAWAL" else 0.0,
                        "order_gross_peps_ves": 0.0,
                        "uncovered_crypto": round(uncovered, 4),
                        "max_lot_age_days": 0.0,
                        "fee_binance_crypto": round(fee_m, 4),
                        "fee_binance_deductible_ves": 0.0,
                        "fee_binance_buy_info_ves": round(fee_info_ves, 2),
                        "fee_bank_ves": 0.0,
                        "bank_reconciled": False,
                        "cum_gross_peps_ves": round(cum_gross_peps_ves, 2),
                        "cum_fee_binance_crypto": round(cum_fee_binance_crypto, 4),
                        "cum_fee_binance_deductible_ves": round(cum_fee_binance_deductible_ves, 2),
                        "cum_fee_bank_ves": round(cum_fee_bank_ves, 2),
                        "cum_deductible_fees_ves": round(cum_ded, 2),
                        "cum_fee_binance_buy_info_ves": round(cum_fee_binance_buy_info_ves, 2),
                        "cum_net_profit_ves": round(cum_net, 2),
                        "audit_status": audit_flag,
                    }
                )
            continue

        order = cast(Order, item)
        o_num = str(getattr(order, "order_number", "") or "")
        o_asset = str(getattr(order, "asset", "USDT") or "USDT").upper()
        o_type = str(getattr(order, "trade_type", "") or "").upper()
        c_amt = float(order.crypto_amount or 0.0)
        fee_c = max(0.0, float(getattr(order, "fee_crypto", 0.0) or 0.0))
        raw_bcv = float(order.bcv_rate or 0.0)
        if raw_bcv > 0.0:
            last_valid_bcv = raw_bcv
        eff_bcv = raw_bcv if raw_bcv > 0.0 else last_valid_bcv
        _, fiat_ves, fee_fiat_ves, is_ves_reportable = resolve_order_fiat_ves(order, eff_bcv)

        ts_o = cast(datetime | None, getattr(order, "created_at", None))
        dt_vet = _normalize_utc_dt(ts_o).astimezone(_VET_TZ) if ts_o else datetime.now(UTC).astimezone(_VET_TZ)
        u_px = (fiat_ves / c_amt) if (is_ves_reportable and c_amt > 0) else 0.0
        in_scope = o_num in scoped_order_numbers

        if o_type == "BUY":
            if not is_ves_reportable:
                net_c = max(0.0, c_amt - fee_c)
                tot_c = (net_c * eff_bcv) if (net_c > 0.0 and eff_bcv > 0.0) else 0.0
                buy_flag = "DIVISA_EXTRANJERA"
            elif fee_c > 0.0:
                net_c = max(0.0, c_amt - fee_c)
                tot_c = fiat_ves
                buy_flag = "OK"
            else:
                net_c = c_amt
                tot_c = fiat_ves + fee_fiat_ves
                buy_flag = "OK"
            eff_u_px = (tot_c / net_c) if net_c > 0 else u_px
            _add_lot(o_asset, net_c, tot_c, ts_o)
            q_after, c_after = _inv_snapshot(o_asset)
            fee_info_ves = (fee_c * eff_bcv) if (fee_c > 0.0 and eff_bcv > 0.0) else fee_fiat_ves
            bank_fee = float(matched_fee_by_order.get(o_num, 0.0))
            is_bank_rec = o_num in matched_fee_by_order

            if in_scope:
                seq += 1
                total_orders_in_scope += 1
                cum_fee_binance_crypto += fee_c
                cum_fee_binance_buy_info_ves += fee_info_ves
                cum_fee_bank_ves += bank_fee
                cum_ded = cum_fee_binance_deductible_ves + cum_fee_bank_ves
                cum_net = cum_gross_peps_ves - cum_ded
                audit_rows.append(
                    {
                        "seq": seq,
                        "event_kind": "BUY",
                        "reference": o_num,
                        "timestamp_vet": dt_vet.strftime("%Y-%m-%d %H:%M:%S"),
                        "date_vet": dt_vet.date().isoformat(),
                        "asset": o_asset,
                        "counterparty": str(getattr(order, "counterparty_name", "") or "Contraparte P2P"),
                        "payment_method": str(getattr(order, "payment_method", "") or "P2P"),
                        "bcv_rate": round(eff_bcv, 4),
                        "fifo_qty_before": round(q_before, 4),
                        "fifo_cost_before_ves": round(c_before, 2),
                        "delta_qty": round(net_c, 4),
                        "delta_cost_ves": round(tot_c, 2),
                        "unit_price_ves": round(u_px, 4),
                        "effective_unit_price_ves": round(eff_u_px, 4),
                        "fifo_qty_after": round(q_after, 4),
                        "fifo_cost_after_ves": round(c_after, 2),
                        "order_revenue_ves": 0.0,
                        "order_peps_cost_ves": 0.0,
                        "order_gross_peps_ves": 0.0,
                        "uncovered_crypto": 0.0,
                        "max_lot_age_days": 0.0,
                        "fee_binance_crypto": round(fee_c, 4),
                        "fee_binance_deductible_ves": 0.0,
                        "fee_binance_buy_info_ves": round(fee_info_ves, 2),
                        "fee_bank_ves": round(bank_fee, 2),
                        "bank_reconciled": is_bank_rec,
                        "cum_gross_peps_ves": round(cum_gross_peps_ves, 2),
                        "cum_fee_binance_crypto": round(cum_fee_binance_crypto, 4),
                        "cum_fee_binance_deductible_ves": round(cum_fee_binance_deductible_ves, 2),
                        "cum_fee_bank_ves": round(cum_fee_bank_ves, 2),
                        "cum_deductible_fees_ves": round(cum_ded, 2),
                        "cum_fee_binance_buy_info_ves": round(cum_fee_binance_buy_info_ves, 2),
                        "cum_net_profit_ves": round(cum_net, 2),
                        "audit_status": buy_flag,
                    }
                )
        elif o_type == "SELL":
            matched_cost, rem_sell, sell_ages = _consume_fifo(o_asset, c_amt, ts_o)
            rem_fee = 0.0
            fee_matched_cost = 0.0
            fee_ages: list[tuple[float, float]] = []
            if fee_c > 0.0:
                fee_matched_cost, rem_fee, fee_ages = _consume_fifo(o_asset, fee_c, ts_o)
            q_after, c_after = _inv_snapshot(o_asset)

            total_out = c_amt + fee_c
            total_cost_out = matched_cost + fee_matched_cost
            bank_fee = float(matched_fee_by_order.get(o_num, 0.0))
            is_bank_rec = o_num in matched_fee_by_order

            if not is_ves_reportable:
                if in_scope:
                    seq += 1
                    total_orders_in_scope += 1
                    cum_fee_binance_crypto += fee_c
                    cum_fee_bank_ves += bank_fee
                    cum_ded = cum_fee_binance_deductible_ves + cum_fee_bank_ves
                    cum_net = cum_gross_peps_ves - cum_ded
                    audit_rows.append(
                        {
                            "seq": seq,
                            "event_kind": "SELL",
                            "reference": o_num,
                            "timestamp_vet": dt_vet.strftime("%Y-%m-%d %H:%M:%S"),
                            "date_vet": dt_vet.date().isoformat(),
                            "asset": o_asset,
                            "counterparty": str(getattr(order, "counterparty_name", "") or "Contraparte P2P"),
                            "payment_method": str(getattr(order, "payment_method", "") or "P2P"),
                            "bcv_rate": round(eff_bcv, 4),
                            "fifo_qty_before": round(q_before, 4),
                            "fifo_cost_before_ves": round(c_before, 2),
                            "delta_qty": round(-total_out, 4),
                            "delta_cost_ves": round(-total_cost_out, 2),
                            "unit_price_ves": 0.0,
                            "effective_unit_price_ves": 0.0,
                            "fifo_qty_after": round(q_after, 4),
                            "fifo_cost_after_ves": round(c_after, 2),
                            "order_revenue_ves": 0.0,
                            "order_peps_cost_ves": round(matched_cost, 2),
                            "order_gross_peps_ves": 0.0,
                            "uncovered_crypto": round(rem_sell + rem_fee, 4),
                            "max_lot_age_days": 0.0,
                            "fee_binance_crypto": round(fee_c, 4),
                            "fee_binance_deductible_ves": 0.0,
                            "fee_binance_buy_info_ves": 0.0,
                            "fee_bank_ves": round(bank_fee, 2),
                            "bank_reconciled": is_bank_rec,
                            "cum_gross_peps_ves": round(cum_gross_peps_ves, 2),
                            "cum_fee_binance_crypto": round(cum_fee_binance_crypto, 4),
                            "cum_fee_binance_deductible_ves": round(cum_fee_binance_deductible_ves, 2),
                            "cum_fee_bank_ves": round(cum_fee_bank_ves, 2),
                            "cum_deductible_fees_ves": round(cum_ded, 2),
                            "cum_fee_binance_buy_info_ves": round(cum_fee_binance_buy_info_ves, 2),
                            "cum_net_profit_ves": round(cum_net, 2),
                            "audit_status": "DIVISA_EXTRANJERA",
                        }
                    )
                continue

            tr = _build_sell_trade_result(
                order=order,
                sell_amount=c_amt,
                fee_crypto=fee_c,
                raw_fee_fiat=fee_fiat_ves,
                matched_cost_fiat=matched_cost,
                remaining_sell=rem_sell,
                fee_matched_cost=fee_matched_cost,
                rem_fee=rem_fee,
                rate=eff_bcv,
                consumed_lot_ages=[*sell_ages, *fee_ages],
            )
            eff_u_px = (fiat_ves / (c_amt + fee_c)) if (c_amt + fee_c) > 0 else u_px

            if tr.uncovered_usdt > 1e-6:
                audit_flag = "SIN_COSTO_PEPS"
            elif tr.max_lot_age_days >= 30.0:
                audit_flag = "LOTE_ENVEJECIDO"
            elif tr.gross_peps_profit_fiat < -0.01:
                audit_flag = "MARGEN_NEGATIVO"
            else:
                audit_flag = "OK"

            if in_scope:
                seq += 1
                total_orders_in_scope += 1
                cum_gross_peps_ves += float(tr.gross_peps_profit_fiat)
                cum_fee_binance_crypto += fee_c
                cum_fee_binance_deductible_ves += float(tr.fee_fiat)
                cum_fee_bank_ves += bank_fee
                cum_uncovered_crypto += float(tr.uncovered_usdt)
                cum_ded = cum_fee_binance_deductible_ves + cum_fee_bank_ves
                cum_net = cum_gross_peps_ves - cum_ded
                audit_rows.append(
                    {
                        "seq": seq,
                        "event_kind": "SELL",
                        "reference": o_num,
                        "timestamp_vet": dt_vet.strftime("%Y-%m-%d %H:%M:%S"),
                        "date_vet": dt_vet.date().isoformat(),
                        "asset": o_asset,
                        "counterparty": str(getattr(order, "counterparty_name", "") or "Contraparte P2P"),
                        "payment_method": str(getattr(order, "payment_method", "") or "P2P"),
                        "bcv_rate": round(eff_bcv, 4),
                        "fifo_qty_before": round(q_before, 4),
                        "fifo_cost_before_ves": round(c_before, 2),
                        "delta_qty": round(-total_out, 4),
                        "delta_cost_ves": round(-total_cost_out, 2),
                        "unit_price_ves": round(u_px, 4),
                        "effective_unit_price_ves": round(eff_u_px, 4),
                        "fifo_qty_after": round(q_after, 4),
                        "fifo_cost_after_ves": round(c_after, 2),
                        "order_revenue_ves": round(fiat_ves, 2),
                        "order_peps_cost_ves": round(matched_cost, 2),
                        "order_gross_peps_ves": round(tr.gross_peps_profit_fiat, 2),
                        "uncovered_crypto": round(tr.uncovered_usdt, 4),
                        "max_lot_age_days": round(tr.max_lot_age_days, 1),
                        "fee_binance_crypto": round(fee_c, 4),
                        "fee_binance_deductible_ves": round(tr.fee_fiat, 2),
                        "fee_binance_buy_info_ves": 0.0,
                        "fee_bank_ves": round(bank_fee, 2),
                        "bank_reconciled": is_bank_rec,
                        "cum_gross_peps_ves": round(cum_gross_peps_ves, 2),
                        "cum_fee_binance_crypto": round(cum_fee_binance_crypto, 4),
                        "cum_fee_binance_deductible_ves": round(cum_fee_binance_deductible_ves, 2),
                        "cum_fee_bank_ves": round(cum_fee_bank_ves, 2),
                        "cum_deductible_fees_ves": round(cum_ded, 2),
                        "cum_fee_binance_buy_info_ves": round(cum_fee_binance_buy_info_ves, 2),
                        "cum_net_profit_ves": round(cum_net, 2),
                        "audit_status": audit_flag,
                    }
                )

    closing_q, closing_c = _inv_snapshot(asset_norm)
    total_deductible_ves = cum_fee_binance_deductible_ves + cum_fee_bank_ves + unlinked_bank_fees_ves
    summary = OrdersAuditSummary(
        period_scope=scope_label,
        cost_method=norm_method,
        total_items=len(audit_rows),
        total_orders_in_scope=total_orders_in_scope,
        total_movements_in_scope=total_movements_in_scope,
        scoped_gross_peps_ves=round(cum_gross_peps_ves, 2),
        scoped_fee_binance_deductible_ves=round(cum_fee_binance_deductible_ves, 2),
        scoped_fee_bank_orders_ves=round(cum_fee_bank_ves, 2),
        scoped_unlinked_bank_fees_ves=round(unlinked_bank_fees_ves, 2),
        scoped_deductible_fees_ves=round(total_deductible_ves, 2),
        scoped_fee_binance_buy_info_ves=round(cum_fee_binance_buy_info_ves, 2),
        scoped_net_profit_ves=round(cum_gross_peps_ves - total_deductible_ves, 2),
        scoped_binance_fees_crypto=round(cum_fee_binance_crypto, 4),
        scoped_uncovered_crypto=round(cum_uncovered_crypto, 4),
        closing_fifo_qty=round(closing_q, 4),
        closing_fifo_cost_ves=round(closing_c, 2),
    )

    # Filtros secundarios dentro del modal Auditor
    filtered_rows = audit_rows
    ek_norm = (event_kind_filter or "ALL").strip().upper()
    if ek_norm and ek_norm != "ALL":
        filtered_rows = [r for r in filtered_rows if r["event_kind"] == ek_norm]
    as_norm = (audit_status_filter or "ALL").strip().upper()
    if as_norm and as_norm != "ALL":
        filtered_rows = [r for r in filtered_rows if r["audit_status"] == as_norm]
    if audit_query and audit_query.strip():
        aq_low = audit_query.strip().lower()
        filtered_rows = [
            r
            for r in filtered_rows
            if aq_low in str(r["reference"]).lower()
            or aq_low in str(r["counterparty"]).lower()
            or aq_low in str(r["payment_method"]).lower()
            or aq_low in str(r["timestamp_vet"]).lower()
            or aq_low in str(r["asset"]).lower()
        ]

    if (sort_order or "desc").strip().lower() != "asc":
        filtered_rows = list(reversed(filtered_rows))

    total_filtered = len(filtered_rows)
    if not paginate:
        return summary, filtered_rows, total_filtered, 1

    safe_size = max(1, min(500, int(page_size)))
    total_pages = max(1, (total_filtered + safe_size - 1) // safe_size)
    safe_page = max(1, min(int(page), total_pages))
    start_idx = (safe_page - 1) * safe_size
    paged = filtered_rows[start_idx : start_idx + safe_size]
    return summary, paged, total_filtered, total_pages


def format_orders_audit_csv(rows: Sequence[dict[str, Any]]) -> bytes:
    """Genera CSV UTF-8 con BOM y delimitador `;` (es_VE) para auditoría externa del Contador."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(
        [
            "Seq",
            "Fecha_Hora_VET",
            "Tipo",
            "Referencia",
            "Activo",
            "Banco_Canal",
            "Contraparte",
            "BCV_Dia_VES",
            "FIFO_Previo_Cripto",
            "FIFO_Previo_Costo_VES",
            "Delta_Cripto",
            "Delta_Costo_VES",
            "Precio_Unit_VES",
            "Precio_Efec_VES",
            "FIFO_Post_Cripto",
            "FIFO_Post_Costo_VES",
            "Ingreso_Venta_VES",
            "Costo_PEPS_Orden_VES",
            "Ganancia_PEPS_Orden_VES",
            "Faltante_Sin_Costo_Cripto",
            "Edad_Max_Lote_Dias",
            "Com_Binance_Cripto",
            "Com_Binance_Deduc_5102_VES",
            "Com_Binance_Info_Compra_VES",
            "Com_Banco_5201_VES",
            "Cum_PEPS_VES",
            "Cum_Com_Binance_Cripto",
            "Cum_Com_5102_VES",
            "Cum_Com_Banco_5201_VES",
            "Cum_Deducibles_VES",
            "Cum_Com_Info_Compra_VES",
            "Cum_Utilidad_Neta_VES",
            "Estado_Auditoria",
        ]
    )
    def _fmt_es(val: float, decs: int) -> str:
        return f"{val:.{decs}f}".replace(".", ",")

    for r in rows:
        writer.writerow(
            [
                r["seq"],
                _safe_csv_cell(r["timestamp_vet"]),
                _safe_csv_cell(r["event_kind"]),
                _safe_csv_id(r["reference"]),
                _safe_csv_cell(r["asset"]),
                _safe_csv_cell(r["payment_method"]),
                _safe_csv_cell(r["counterparty"]),
                _fmt_es(r["bcv_rate"], 4),
                _fmt_es(r["fifo_qty_before"], 4),
                _fmt_es(r["fifo_cost_before_ves"], 2),
                _fmt_es(r["delta_qty"], 4),
                _fmt_es(r["delta_cost_ves"], 2),
                _fmt_es(r["unit_price_ves"], 4),
                _fmt_es(r["effective_unit_price_ves"], 4),
                _fmt_es(r["fifo_qty_after"], 4),
                _fmt_es(r["fifo_cost_after_ves"], 2),
                _fmt_es(r["order_revenue_ves"], 2),
                _fmt_es(r["order_peps_cost_ves"], 2),
                _fmt_es(r["order_gross_peps_ves"], 2),
                _fmt_es(r["uncovered_crypto"], 4),
                _fmt_es(r["max_lot_age_days"], 1),
                _fmt_es(r["fee_binance_crypto"], 4),
                _fmt_es(r["fee_binance_deductible_ves"], 2),
                _fmt_es(r["fee_binance_buy_info_ves"], 2),
                _fmt_es(r["fee_bank_ves"], 2),
                _fmt_es(r["cum_gross_peps_ves"], 2),
                _fmt_es(r["cum_fee_binance_crypto"], 4),
                _fmt_es(r["cum_fee_binance_deductible_ves"], 2),
                _fmt_es(r["cum_fee_bank_ves"], 2),
                _fmt_es(r["cum_deductible_fees_ves"], 2),
                _fmt_es(r["cum_fee_binance_buy_info_ves"], 2),
                _fmt_es(r["cum_net_profit_ves"], 2),
                _safe_csv_cell(r["audit_status"]),
            ]
        )
    return ("\ufeff" + buf.getvalue()).encode("utf-8")
