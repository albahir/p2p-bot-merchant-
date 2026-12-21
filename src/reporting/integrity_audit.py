"""Auditor Contable Integral multi-hilo para diagnóstico de tasas BCV, Diario SHA-256, activos, Convert y continuidad multi-mes."""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy.orm import Session, sessionmaker

from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    FiscalPeriodSnapshot,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.bcv_service import BCVService
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.islr_calculator import is_wallet_movement_pending
from src.reporting.orders_audit import build_orders_calculation_audit
from src.reporting.period_continuity import (
    _earliest_user_ym,
    compute_period_closing_state,
    next_year_month,
    resolve_period_opening,
)

_VET_TZ = timezone(timedelta(hours=-4))
_SEV_RANK = {"CRITICO": 0, "ALTO": 1, "MEDIO": 2, "INFO": 3}


def _safe_csv_cell(raw: Any) -> str:
    s = str(raw if raw is not None else "")
    if len(s) > 1 and s[0] in ("=", "+", "-", "@") and not (s[0] in ("-", "+") and s[1:2].isdigit()):
        return f"'{s}"
    return s


def _fmt_es_num(val: float, decimals: int = 2) -> str:
    return f"{float(val or 0.0):.{decimals}f}".replace(".", ",")


def _to_vet(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(UTC).astimezone(_VET_TZ)
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(_VET_TZ)


def _worker_rates_and_methods(session_factory: sessionmaker[Session], user_id: int) -> dict[str, Any]:
    db = session_factory()
    try:
        bcv_svc = BCVHistoryService(db, auto_commit=False)
        orders = (
            db.query(Order)
            .filter(Order.user_id == user_id, Order.order_status == "COMPLETED")
            .order_by(Order.created_at.asc(), Order.id.asc())
            .all()
        )
        rate_cache: dict[Any, float] = {}
        zero_bcv_by_ym: dict[str, int] = defaultdict(int)
        drift_bcv_by_ym: dict[str, int] = defaultdict(int)
        missing_pm_by_ym: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        non_ves_counts: Counter[str] = Counter()

        for o in orders:
            fiat_code = str(getattr(o, "fiat", "VES") or "VES").strip().upper()
            if fiat_code != "VES":
                non_ves_counts[fiat_code] += 1
            raw_dt = cast(datetime | None, o.completed_at or o.created_at)
            if raw_dt is None:
                continue
            d_vet = _to_vet(raw_dt).date()
            ym = f"{d_vet.year:04d}-{d_vet.month:02d}"
            if d_vet not in rate_cache:
                rate_cache[d_vet] = float(bcv_svc.get_rate_for_date(d_vet) or 0.0)
            cur_bcv = float(getattr(o, "bcv_rate", 0.0) or 0.0)
            target_bcv = rate_cache[d_vet]
            if cur_bcv <= 0.0:
                zero_bcv_by_ym[ym] += 1
            elif target_bcv > 0.0 and abs(cur_bcv - target_bcv) > 0.01:
                drift_bcv_by_ym[ym] += 1

            missing_pm_by_ym[ym][0] += 1
            if not str(getattr(o, "payment_method", "") or "").strip():
                missing_pm_by_ym[ym][1] += 1

        total_completed = len(orders)
        total_zero = sum(zero_bcv_by_ym.values())
        total_drift = sum(drift_bcv_by_ym.values())
        total_missing_pm = sum(pair[1] for pair in missing_pm_by_ym.values())
        missing_pm_summary = {
            ym: f"{miss}/{tot}" for ym, (tot, miss) in sorted(missing_pm_by_ym.items()) if miss > 0
        }
        return {
            "total_completed_orders": total_completed,
            "orders_zero_bcv": total_zero,
            "orders_bcv_drift": total_drift,
            "zero_bcv_by_month": dict(sorted(zero_bcv_by_ym.items())),
            "drift_bcv_by_month": dict(sorted(drift_bcv_by_ym.items())),
            "non_ves_orders": dict(non_ves_counts),
            "orders_missing_payment_method": total_missing_pm,
            "missing_pm_by_month": missing_pm_summary,
        }
    finally:
        db.close()


def _worker_journal_and_sha256(session_factory: sessionmaker[Session], user_id: int) -> dict[str, Any]:
    db = session_factory()
    try:
        jes = (
            db.query(JournalEntry)
            .filter(JournalEntry.user_id == user_id)
            .order_by(JournalEntry.entry_number.asc(), JournalEntry.id.asc())
            .all()
        )
        orders = db.query(Order).filter(Order.user_id == user_id).all()
        vouchers = db.query(BankVoucher).filter(BankVoucher.user_id == user_id).all()

        by_entry: dict[int, list[JournalEntry]] = defaultdict(list)
        total_debit = 0.0
        total_credit = 0.0
        conv_3101_net: dict[str, float] = defaultdict(float)
        suspense_balances: dict[str, float] = defaultdict(float)
        je_order_nums: set[str] = set()

        for j in jes:
            en = int(cast(int, j.entry_number or 0))
            by_entry[en].append(j)
            deb = float(j.debit or 0.0)
            cred = float(j.credit or 0.0)
            total_debit += deb
            total_credit += cred
            acc = str(j.account_code or "")
            if acc == "3.1.01" and "CONVERT:" in str(j.reference or ""):
                conv_3101_net[str(j.reference)] += cred - deb
            if acc in ("1.1.09", "2.1.09", "5.2.02"):
                suspense_balances[acc] += deb - cred
            if j.order_number:
                je_order_nums.add(str(j.order_number))

        unbalanced_entries = [
            en
            for en, rows in by_entry.items()
            if abs(sum(float(r.debit or 0.0) - float(r.credit or 0.0) for r in rows)) > 0.02
        ]
        hash_breaks: list[dict[str, Any]] = []
        for idx in range(1, len(jes)):
            cur = jes[idx]
            prev = jes[idx - 1]
            if cur.prev_hash and prev.entry_hash and cur.prev_hash != prev.entry_hash:
                hash_breaks.append(
                    {
                        "entry_number": int(cast(int, cur.entry_number or 0)),
                        "timestamp_vet": _to_vet(cast(datetime | None, cur.date_time)).strftime("%Y-%m-%d %H:%M"),
                        "reference": str(cur.reference or ""),
                        "account_code": str(cur.account_code or ""),
                    }
                )

        completed_ves_nums = {
            str(o.order_number)
            for o in orders
            if str(o.order_status or "").upper() == "COMPLETED" and str(o.fiat or "VES").upper() == "VES"
        }
        cancelled_nums = {
            str(o.order_number)
            for o in orders
            if str(o.order_status or "").upper() != "COMPLETED"
        }
        missing_order_journal_count = len(completed_ves_nums - je_order_nums)
        cancelled_in_journal_count = len(cancelled_nums & je_order_nums)
        open_3101_convs = {k: round(v, 2) for k, v in conv_3101_net.items() if abs(v) > 0.05}
        open_suspense = {k: round(v, 2) for k, v in suspense_balances.items() if abs(v) > 0.05}
        vouchers_by_status = dict(Counter(str(v.verification_status or "") for v in vouchers))

        return {
            "total_rows": len(jes),
            "total_entries": len(by_entry),
            "total_debit_ves": round(total_debit, 2),
            "total_credit_ves": round(total_credit, 2),
            "unbalanced_entries": len(unbalanced_entries),
            "hash_breaks_count": len(hash_breaks),
            "hash_break_samples": hash_breaks[:10],
            "missing_order_journal_count": missing_order_journal_count,
            "cancelled_in_journal_count": cancelled_in_journal_count,
            "convert_3101_residual_count": len(open_3101_convs),
            "convert_3101_residual_ves": round(sum(open_3101_convs.values()), 2),
            "suspense_accounts": open_suspense,
            "vouchers_by_status": vouchers_by_status,
        }
    finally:
        db.close()


def _worker_movements_and_converts(session_factory: sessionmaker[Session], user_id: int) -> dict[str, Any]:
    db = session_factory()
    try:
        movs = db.query(WalletMovement).filter(WalletMovement.user_id == user_id).all()
        pending_by_month: dict[str, int] = defaultdict(int)
        pending_detail_by_month: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        zero_cost_deposits = 0
        conv_in_keys: set[str] = set()
        conv_out_keys: set[str] = set()

        for m in movs:
            status_val = str(getattr(m, "status", "") or "").upper()
            if status_val not in ("COMPLETED", "SUCCESS"):
                continue
            m_type = str(getattr(m, "movement_type", "") or "").upper()
            m_net = str(getattr(m, "network", "") or "").upper()
            m_asset = str(getattr(m, "asset", "USDT") or "USDT").upper()
            tx = str(getattr(m, "txid", "") or "")
            if m_net == "BINANCE_CONVERT":
                if tx.endswith(":IN"):
                    conv_in_keys.add(tx[:-3])
                elif tx.endswith(":OUT"):
                    conv_out_keys.add(tx[:-4])

            if is_wallet_movement_pending(m):
                ym = _to_vet(cast(datetime | None, m.timestamp)).strftime("%Y-%m")
                pending_by_month[ym] += 1
                pending_detail_by_month[ym][f"{m_type}_{m_asset}_{m_net or 'WALLET'}"] += float(m.amount or 0.0)
            elif m_type == "DEPOSIT" and float(getattr(m, "unit_cost_ves", 0.0) or 0.0) <= 0.0:
                zero_cost_deposits += 1

        pending_breakdown = {
            ym: {
                "count": pending_by_month[ym],
                "channels": {k: round(v, 4) for k, v in sorted(pending_detail_by_month[ym].items())},
            }
            for ym in sorted(pending_by_month)
        }
        return {
            "total_movements": len(movs),
            "pending_count": sum(pending_by_month.values()),
            "pending_by_month_map": dict(sorted(pending_by_month.items())),
            "pending_breakdown": pending_breakdown,
            "classified_deposits_zero_cost": zero_cost_deposits,
            "convert_in_count": len(conv_in_keys),
            "convert_out_count": len(conv_out_keys),
            "convert_orphan_count": len(conv_in_keys ^ conv_out_keys),
        }
    finally:
        db.close()


def _worker_continuity_and_fiscal(
    session_factory: sessionmaker[Session],
    user_id: int,
    cost_method: str,
) -> dict[str, Any]:
    db = session_factory()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            return {"monthly_continuity": [], "fiscal_parity": {}, "sum_monthly_peps_ves": 0.0}

        now_vet = datetime.now(UTC).astimezone(_VET_TZ)
        cur_ym = (now_vet.year, now_vet.month)
        earliest = _earliest_user_ym(db, user_id) or cur_ym

        snaps = {
            str(s.period): s
            for s in db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.user_id == user_id).all()
        }
        cfgs = {
            str(c.period): c
            for c in db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.user_id == user_id).all()
        }
        pend_movs = [
            m
            for m in db.query(WalletMovement).filter(WalletMovement.user_id == user_id).all()
            if is_wallet_movement_pending(m)
            and str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
        ]
        pend_cnt_by_ym: Counter[str] = Counter(
            _to_vet(cast(datetime | None, m.timestamp)).strftime("%Y-%m") for m in pend_movs
        )

        reconciler = FiscalReconciler(db_session=db, bcv_service=BCVService(), user_id=user_id)
        monthly_rows: list[dict[str, Any]] = []
        y, m = earliest
        prev_close_u: float | None = None
        sum_monthly_peps = 0.0
        guard = 0

        while (y, m) <= cur_ym and guard < 60:
            guard += 1
            ym = f"{y:04d}-{m:02d}"
            op = resolve_period_opening(db, user, y, m, cost_method=cost_method)
            c_u, _, _, _, has_act = compute_period_closing_state(db, user, y, m, opening=op, cost_method=cost_method)
            f = reconciler.reconcile_period(period=ym, asset="ALL", cost_method=cost_method)
            sum_monthly_peps += float(f.gross_peps_profit_ves or 0.0)
            jump = round(op.initial_usdt - prev_close_u, 4) if prev_close_u is not None else 0.0
            cfg = cfgs.get(ym)
            snap = snaps.get(ym)

            flags: list[str] = []
            if abs(jump) > 0.01:
                flags.append("SALTO_APERTURA")
            if c_u < -0.01:
                flags.append("SALDO_NEGATIVO")
            if cfg is not None and bool(cfg.is_manual_opening):
                flags.append("MANUAL")
            if snap is not None:
                flags.append("CERRADO")
            if abs(float(f.ledger_cost_drift_ves or 0.0)) > 0.05:
                flags.append("DRIFT_DIARIO")
            if pend_cnt_by_ym.get(ym, 0) > 0:
                flags.append("PENDING")

            monthly_rows.append(
                {
                    "period": ym,
                    "source": op.source,
                    "has_activity": bool(has_act or abs(float(f.volume_operated or 0.0)) > 0.0),
                    "initial_usdt": round(float(op.initial_usdt), 4),
                    "closing_usdt": round(float(c_u), 4),
                    "continuity_jump_usdt": jump,
                    "peps_profit_ves": round(float(f.gross_peps_profit_ves or 0.0), 2),
                    "ledger_drift_ves": round(float(f.ledger_cost_drift_ves or 0.0), 2),
                    "pending_count": int(pend_cnt_by_ym.get(ym, 0)),
                    "is_closed": snap is not None,
                    "is_manual_opening": bool(cfg.is_manual_opening) if cfg is not None else False,
                    "status_flags": flags or ["OK"],
                }
            )
            prev_close_u = c_u
            y, m = next_year_month(y, m)

        cur_period_str = f"{cur_ym[0]:04d}-{cur_ym[1]:02d}"
        fiscal_all = reconciler.reconcile_period(period=cur_period_str, all_time=True, asset="ALL", cost_method=cost_method)
        audit_sum, _, _, _ = build_orders_calculation_audit(
            db,
            user,
            all_time=True,
            asset="ALL",
            cost_method=cost_method,
            paginate=False,
        )
        peps_diff = round(float(audit_sum.scoped_gross_peps_ves) - float(fiscal_all.gross_peps_profit_ves), 2)
        return {
            "monthly_continuity": monthly_rows,
            "sum_monthly_peps_ves": round(sum_monthly_peps, 2),
            "fiscal_parity": {
                "fiscal_all_time_peps_ves": round(float(fiscal_all.gross_peps_profit_ves), 2),
                "orders_audit_all_time_peps_ves": round(float(audit_sum.scoped_gross_peps_ves), 2),
                "peps_audit_diff_ves": peps_diff,
                "closing_fifo_qty": round(float(audit_sum.closing_fifo_qty), 4),
                "uncovered_crypto_qty": round(float(audit_sum.scoped_uncovered_crypto), 4),
            },
        }
    finally:
        db.close()


def _build_findings(
    rates: dict[str, Any],
    journal: dict[str, Any],
    assets: dict[str, Any],
    continuity: dict[str, Any],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []

    def _add(
        severity: str,
        area: str,
        period: str,
        title: str,
        what_failed: str,
        why_it_happened: str,
        recommended_action: str,
        href: str = "/accounting",
    ) -> None:
        findings.append(
            {
                "severity": severity,
                "area": area,
                "period": period,
                "title": title,
                "what_failed": what_failed,
                "why_it_happened": why_it_happened,
                "recommended_action": recommended_action,
                "href": href,
            }
        )

    if rates["orders_zero_bcv"] > 0 or rates["orders_bcv_drift"] > 0:
        _add(
            "CRITICO",
            "TASAS_BCV",
            "MULTI",
            "Disparidad o ausencia de tasas BCV en órdenes completadas",
            f"{rates['orders_zero_bcv']} orden(es) sin BCV y {rates['orders_bcv_drift']} desfasada(s) respecto al histórico VET.",
            "Órdenes guardadas antes de sembrar el histórico BCV o en feriados bancarios previos al ajuste.",
            "Ejecutar sincronización/recálculo BCV y volver a auditar.",
            "/orders",
        )

    if rates["orders_missing_payment_method"] > 0:
        _add(
            "MEDIO",
            "CONCILIACION_BANCO",
            "MULTI",
            "Órdenes sin banco / método de pago registrado",
            f"{rates['orders_missing_payment_method']} orden(es) sin payment_method ({rates['missing_pm_by_month']}).",
            "El CSV exportado desde Binance Web omite banco y la API listUserOrderHistory suele devolver payMethodName vacío en compras BUY; reduce precisión al conciliar montos repetidos.",
            "Re-sincronizar 180d por API y usar enriquecimiento bajo demanda al conciliar estados de cuenta.",
            "/orders",
        )

    if journal["unbalanced_entries"] > 0:
        _add(
            "CRITICO",
            "PARTIDA_DOBLE",
            "DIARIO",
            "Asientos descuadrados en el Libro Diario",
            f"{journal['unbalanced_entries']} asiento(s) con Debe != Haber.",
            "Inserción incompleta o legado sin validación balanceada.",
            "Revisar el asiento afectado y emitir reclasificación append-only.",
        )

    if journal["hash_breaks_count"] > 0:
        _add(
            "ALTO",
            "CADENA_SHA256",
            "DIARIO",
            "Saltos en cadena criptográfica SHA-256",
            f"{journal['hash_breaks_count']} salto(s) en prev_hash -> entry_hash.",
            "Cargas concurrentes o inserciones en lote previas al flush inmediato y bloqueo por usuario en AccountingEngine.",
            "Los nuevos asientos ya quedan protegidos con lock por usuario; conservar respaldo del log para auditoría CPC.",
        )

    if journal["missing_order_journal_count"] > 0:
        _add(
            "ALTO",
            "ORDENES_SIN_ASIENTO",
            "DIARIO",
            "Órdenes P2P completadas aún sin asiento en Libro Diario",
            f"{journal['missing_order_journal_count']} orden(es) VES COMPLETED sin asiento en journal_entries.",
            f"record_p2p_trade asienta órdenes al conciliarlas con estado de cuenta o recibo (vouchers MATCHED={journal['vouchers_by_status'].get('MATCHED', 0)}).",
            "Subir estados de cuenta mensuales y ejecutar Auto-conciliar en Contabilidad.",
        )

    if journal["cancelled_in_journal_count"] > 0:
        _add(
            "CRITICO",
            "CANCELADAS_EN_DIARIO",
            "DIARIO",
            "Órdenes canceladas con asiento contable",
            f"{journal['cancelled_in_journal_count']} orden(es) no COMPLETED figuran en journal_entries.",
            "Asiento generado antes de que la orden cambiara a CANCELLED.",
            "Emitir reverso append-only en el período abierto correspondiente.",
        )

    if journal["convert_3101_residual_count"] > 0:
        _add(
            "MEDIO",
            "CONVERT_3101_LEGACY",
            "DIARIO",
            "Conversiones con contrapartida legacy en 3.1.01",
            f"{journal['convert_3101_residual_count']} referencia(s) Convert suman Bs. {journal['convert_3101_residual_ves']:,.2f} en 3.1.01.",
            "Asientos antiguos creados antes de reclasificar Convert dentro de 1.1.05 (o ubicados en meses ya cerrados).",
            "Presionar 'Recalcular BCV / FIFO' en Contabilidad para reclasificar los períodos abiertos.",
        )

    if journal["suspense_accounts"]:
        _add(
            "MEDIO",
            "PARTIDAS_POR_IDENTIFICAR",
            "DIARIO",
            "Partidas bancarias por identificar en cuentas puente",
            f"Saldos abiertos en cuentas puente: {journal['suspense_accounts']}.",
            "Comprobantes bancarios registrados sin orden P2P o sin clasificación definitiva.",
            "Filtrar 'Partidas por identificar (2.1.09 / 1.1.09 / 5.2.02)' en Libro Diario.",
        )

    if assets["pending_count"] > 0:
        _add(
            "ALTO",
            "WALLET_PENDING",
            "MULTI",
            "Movimientos cripto PENDING excluidos del Kardex",
            f"{assets['pending_count']} movimiento(s) en estado PENDING ({assets['pending_by_month_map']}).",
            "Entradas/salidas de Binance Pay o red on-chain sin clasificar fiscalmente; restan inventario disponible y distorsionan PEPS.",
            "Clasificar los movimientos en la pestaña 'Movimientos USDT' (individual o en bloque).",
        )

    if assets["convert_orphan_count"] > 0:
        _add(
            "ALTO",
            "CONVERT_HUERFANOS",
            "MULTI",
            "Conversiones incompletas (:IN sin :OUT o viceversa)",
            f"{assets['convert_orphan_count']} pata(s) Convert sin contraparte.",
            "Sincronización parcial o borrado manual de una pata.",
            "Re-sincronizar ventana Convert o importar el CSV de Convert completo.",
        )

    if assets["classified_deposits_zero_cost"] > 0:
        _add(
            "ALTO",
            "DEPOSITO_SIN_COSTO",
            "MULTI",
            "Depósitos clasificados sin costo unitario (unit_cost_ves=0)",
            f"{assets['classified_deposits_zero_cost']} depósito(s) clasificado(s) con costo 0.",
            "Faltó valoración al BCV del día al momento de registrar o importar.",
            "Ejecutar Recalcular BCV / FIFO o editar el movimiento.",
        )

    for row in continuity["monthly_continuity"]:
        ym = row["period"]
        if abs(float(row["continuity_jump_usdt"])) > 0.01:
            _add(
                "CRITICO",
                "CONTINUIDAD",
                ym,
                f"Salto de apertura entre cierre previo y {ym}",
                f"Diferencia de {row['continuity_jump_usdt']:+.4f} USDT respecto al cierre del mes anterior.",
                "Apertura manual o fecha de corte que interrumpe el arrastre automático FIFO.",
                "Revisar saldo inicial y fecha de corte del mes.",
            )
        if float(row["closing_usdt"]) < -0.01:
            _add(
                "ALTO",
                "INVENTARIO_NEGATIVO",
                ym,
                f"Cierre teórico USDT negativo en {ym}",
                f"Saldo al cierre: {row['closing_usdt']:,.4f} USDT (pendientes en el mes: {row['pending_count']}).",
                "Falta cargar depósitos/compras previas (>90d/180d CSV), saldo inicial de arranque o hay depósitos retenidos en PENDING.",
                "Revisar PENDING del mes o importar historial faltante / confirmar saldo inicial.",
            )
        if abs(float(row["ledger_drift_ves"])) > 0.05:
            _add(
                "MEDIO",
                "DESACOPLE_MAYOR_FISCAL",
                ym,
                f"Diferencia entre Libro Mayor (6.1.01/5.1.02) y Motor PEPS en {ym}",
                f"Desacople de Bs. {row['ledger_drift_ves']:+,.2f}.",
                "Cargas retroactivas de compras/Convert posteriores al asiento original de las ventas.",
                "Ejecutar ajuste retroactivo o revisar Libro Mayor del mes.",
            )

    parity = continuity["fiscal_parity"]
    if abs(float(parity.get("peps_audit_diff_ves", 0.0))) > 1.0:
        _add(
            "CRITICO",
            "PARIDAD_PEPS",
            "HISTORICO",
            "Diferencia entre /orders y Auditor PEPS",
            f"Desviación de Bs. {parity['peps_audit_diff_ves']:+,.2f}.",
            "Divergencia entre FiscalReconciler y orders_audit.",
            "Revisar inventario por activo en /orders.",
            "/orders",
        )

    sum_m = float(continuity.get("sum_monthly_peps_ves", 0.0) or 0.0)
    all_t = float(parity.get("fiscal_all_time_peps_ves", 0.0) or 0.0)
    if abs(sum_m - all_t) > 1.0:
        _add(
            "INFO",
            "VENTANA_MENSUAL_VS_ANUAL",
            "ANUAL",
            "Suma de meses aislados difiere del histórico continuo",
            f"Suma mensual: Bs. {sum_m:,.2f} vs Histórico Todo: Bs. {all_t:,.2f}.",
            "Meses intermedios con inventario negativo dejan ventas sin costo que luego se cubren al consolidar el año corrido, y la continuidad mensual arrastra solo USDT.",
            "Resolver los meses negativos (PENDING / CSV faltantes) para alinear suma mensual y anual.",
        )

    findings.sort(key=lambda item: _SEV_RANK.get(item["severity"], 9))
    return findings


def _compute_scorecards(findings: list[dict[str, Any]]) -> dict[str, str]:
    def _pick(areas: set[str]) -> str:
        sevs = [f["severity"] for f in findings if f["area"] in areas]
        if "CRITICO" in sevs:
            return "CRITICAL"
        if "ALTO" in sevs or "MEDIO" in sevs:
            return "WARN"
        return "OK"

    return {
        "rates_status": _pick({"TASAS_BCV", "CONCILIACION_BANCO"}),
        "journal_status": _pick({"PARTIDA_DOBLE", "CADENA_SHA256", "ORDENES_SIN_ASIENTO", "CANCELADAS_EN_DIARIO", "CONVERT_3101_LEGACY", "PARTIDAS_POR_IDENTIFICAR"}),
        "assets_status": _pick({"WALLET_PENDING", "CONVERT_HUERFANOS", "DEPOSITO_SIN_COSTO"}),
        "continuity_status": _pick({"CONTINUIDAD", "INVENTARIO_NEGATIVO", "DESACOPLE_MAYOR_FISCAL", "PARIDAD_PEPS"}),
    }


def run_integrity_audit(
    *,
    session_factory: sessionmaker[Session],
    user_id: int,
    cost_method: str = "FIFO",
    on_progress: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Ejecuta en 4 hilos paralelos la auditoría contable integral de tasas, Diario, activos y continuidad."""
    norm_method = "AVG" if str(cost_method or "FIFO").strip().upper() in ("AVG", "PROMEDIO", "WEIGHTED_AVG") else "FIFO"
    if on_progress:
        on_progress("Inicializando historial BCV VET", 5)

    prep_db = session_factory()
    try:
        try:
            BCVHistoryService(prep_db, bcv_live_service=BCVService(), auto_commit=True).seed_historical_rates_if_missing()
        except (RuntimeError, ValueError, OSError):
            pass
    finally:
        prep_db.close()

    if on_progress:
        on_progress("Auditando tasas, Libro Diario, activos y continuidad en paralelo (4 hilos)", 20)

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix=f"acct-audit-u{user_id}") as pool:
        f_rates = pool.submit(_worker_rates_and_methods, session_factory, user_id)
        f_journal = pool.submit(_worker_journal_and_sha256, session_factory, user_id)
        f_assets = pool.submit(_worker_movements_and_converts, session_factory, user_id)
        f_cont = pool.submit(_worker_continuity_and_fiscal, session_factory, user_id, norm_method)

        rates = f_rates.result()
        if on_progress:
            on_progress("Tasas BCV verificadas; consolidando Diario SHA-256", 45)
        journal = f_journal.result()
        if on_progress:
            on_progress("Libro Diario verificado; consolidando activos y Convert", 65)
        assets = f_assets.result()
        if on_progress:
            on_progress("Activos verificados; cerrando continuidad mensual y cruce fiscal", 85)
        continuity = f_cont.result()

    findings = _build_findings(rates, journal, assets, continuity)
    scorecards = _compute_scorecards(findings)
    counts = Counter(f["severity"] for f in findings)

    neg_months = [r["period"] for r in continuity["monthly_continuity"] if float(r["closing_usdt"]) < -0.01]
    conclusion_parts = [
        (
            f"Auditoría integral completada ({norm_method}): {len(findings)} hallazgo(s) "
            f"[Críticos: {counts.get('CRITICO', 0)}, Altos: {counts.get('ALTO', 0)}, Medios: {counts.get('MEDIO', 0)}, Info: {counts.get('INFO', 0)}]."
        ),
        (
            f"Paridad /orders vs Auditor PEPS: Bs. {continuity['fiscal_parity'].get('orders_audit_all_time_peps_ves', 0.0):,.2f} "
            f"(diferencia Bs. {continuity['fiscal_parity'].get('peps_audit_diff_ves', 0.0):+,.2f})."
        ),
    ]
    if neg_months:
        conclusion_parts.append(f"Meses con cierre USDT negativo: {', '.join(neg_months)}.")
    if assets["pending_count"] > 0:
        conclusion_parts.append(f"Hay {assets['pending_count']} movimiento(s) cripto PENDING fuera del Kardex.")
    if journal["convert_3101_residual_count"] > 0:
        conclusion_parts.append(f"Quedan {journal['convert_3101_residual_count']} Convert con saldo en 3.1.01.")

    if on_progress:
        on_progress("Completado", 100)

    return {
        "user_id": user_id,
        "cost_method": norm_method,
        "generated_at_vet": datetime.now(UTC).astimezone(_VET_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "scorecards": scorecards,
        "rates_summary": rates,
        "journal_summary": journal,
        "assets_summary": assets,
        "monthly_continuity": continuity["monthly_continuity"],
        "sum_monthly_peps_ves": continuity["sum_monthly_peps_ves"],
        "fiscal_parity": continuity["fiscal_parity"],
        "findings": findings,
        "conclusion_summary": " ".join(conclusion_parts),
    }


def format_integrity_audit_csv(report: dict[str, Any]) -> bytes:
    """Exporta hallazgos y tabla mensual de continuidad contable en formato CSV es_VE (UTF-8 BOM, `;`)."""
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(["REPORTE AUDITORIA CONTABLE INTEGRAL", report.get("generated_at_vet", ""), report.get("cost_method", "FIFO")])
    writer.writerow(["Conclusión", _safe_csv_cell(report.get("conclusion_summary", ""))])
    writer.writerow([])
    writer.writerow(["Severidad", "Área", "Período", "Título", "Qué falló / divergió", "Por qué ocurrió", "Acción recomendada"])
    for f in report.get("findings", []):
        writer.writerow(
            [
                _safe_csv_cell(f.get("severity")),
                _safe_csv_cell(f.get("area")),
                _safe_csv_cell(f.get("period")),
                _safe_csv_cell(f.get("title")),
                _safe_csv_cell(f.get("what_failed")),
                _safe_csv_cell(f.get("why_it_happened")),
                _safe_csv_cell(f.get("recommended_action")),
            ]
        )
    writer.writerow([])
    writer.writerow(
        [
            "Período",
            "Origen Apertura",
            "Inicial USDT",
            "Cierre USDT",
            "Salto Apertura USDT",
            "PEPS Fiscal (VES)",
            "Drift Diario (VES)",
            "Pendientes Cripto",
            "Cerrado",
            "Apertura Manual",
            "Indicadores",
        ]
    )
    for m in report.get("monthly_continuity", []):
        writer.writerow(
            [
                _safe_csv_cell(m.get("period")),
                _safe_csv_cell(m.get("source")),
                _fmt_es_num(float(m.get("initial_usdt", 0.0)), 4),
                _fmt_es_num(float(m.get("closing_usdt", 0.0)), 4),
                _fmt_es_num(float(m.get("continuity_jump_usdt", 0.0)), 4),
                _fmt_es_num(float(m.get("peps_profit_ves", 0.0)), 2),
                _fmt_es_num(float(m.get("ledger_drift_ves", 0.0)), 2),
                str(m.get("pending_count", 0)),
                "SI" if m.get("is_closed") else "NO",
                "SI" if m.get("is_manual_opening") else "NO",
                _safe_csv_cell(", ".join(m.get("status_flags", []))),
            ]
        )
    return buf.getvalue().encode("utf-8-sig")
