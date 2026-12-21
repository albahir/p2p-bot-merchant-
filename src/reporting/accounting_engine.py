"""Motor Contable Formal de Partida Doble: Libro Diario y Libro Mayor (SPEC-017).

Implementa la generación de asientos contables cronológicos con hash encadenado SHA-256
(prev_hash -> entry_hash) garantizando inmutabilidad y la ecuación contable (Total Debe = Total Haber),
así como la consolidación mensual del Libro Mayor con saldos iniciales y finales.
"""

import calendar
import hashlib
import logging
import threading
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from sqlalchemy.orm import Session

from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    FiscalPeriodSnapshot,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.data.repositories import JournalEntryRepository, _apply_user_scope
from src.reporting.bcv_history_service import BCVHistoryService
from src.reporting.islr_calculator import (
    extract_wallet_unit_cost_ves,
    is_non_p2p_convert_deposit,
    is_wallet_movement_pending,
)
from src.reporting.tax_engine import FIFOCostMethod, TaxLot

logger = logging.getLogger("accounting_engine")

_JOURNAL_LOCKS_GUARD = threading.Lock()
_JOURNAL_USER_LOCKS: dict[int, threading.RLock] = {}


def get_user_journal_lock(user_id: int | None) -> threading.RLock:
    """Lock reentrante por usuario para serializar numeración y cadena SHA-256 del Libro Diario."""
    key = int(user_id) if user_id is not None else 0
    with _JOURNAL_LOCKS_GUARD:
        lock = _JOURNAL_USER_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _JOURNAL_USER_LOCKS[key] = lock
        return lock


@dataclass
class LedgerSummary:
    """Resumen consolidado mensual para una cuenta en el Libro Mayor."""

    account_code: str
    account_name: str
    year: int
    month: int
    initial_balance: float
    total_debit: float
    total_credit: float
    final_balance: float
    entries_count: int


@dataclass
class BankBalanceItem:
    """Desglose de saldo inicial y teórico para un banco específico."""

    bank_name: str
    initial_ves: float
    inflows_ves: float
    outflows_ves: float
    theoretical_ves: float


@dataclass
class LiveBalanceSummary:
    """Resumen de saldos dinámicos en tiempo real sin requerir saldo final manual."""

    year: int
    month: int
    initial_usdt: float
    inflow_usdt: float
    outflow_usdt: float
    theoretical_usdt: float
    total_initial_ves: float
    total_inflows_ves: float
    total_outflows_ves: float
    total_theoretical_ves: float
    bank_breakdown: list[BankBalanceItem]
    other_inflow_usdt: float = 0.0
    other_outflow_usdt: float = 0.0
    p2p_fee_usdt: float = 0.0
    crypto_balances_by_asset: dict[str, float] = field(default_factory=dict)



class AccountingEngine:
    """Motor contable de partida doble e inmutabilidad con SHA-256."""

    ACCOUNT_BANCO_VES = "1.1.01"
    ACCOUNT_USDT_ASSET = "1.1.05"
    ACCOUNT_REVENUE_P2P = "4.1.01"
    ACCOUNT_BANK_FEE = "5.2.01"
    ACCOUNT_BINANCE_FEE = "5.1.02"
    ACCOUNT_UNMATCHED_DEBIT = "1.1.09"
    LEGACY_ACCOUNT_UNMATCHED_DEBIT = "5.2.02"
    ACCOUNT_PENDING_CRYPTO_FEE = "2.1.08"
    ACCOUNT_UNMATCHED_CREDIT = "2.1.09"
    ACCOUNT_NON_DEDUCTIBLE_PENALTY = "5.2.05"
    ACCOUNT_COGS_P2P = "6.1.01"

    def _resolve_capital_account_name(self, eff_uid: int | None) -> str:
        """Determina nombre VEN-NIF de 3.1.01 según perfil Persona Natural vs Jurídica."""
        tax_id = ""
        if eff_uid is not None:
            usr = self.db.query(User).filter(User.id == eff_uid).first()
            if usr is not None and getattr(usr, "tax_id", None):
                tax_id = str(usr.tax_id).strip().upper()
        if tax_id.startswith(("J", "G")):
            return "Capital Social / Aportes de Accionistas"
        return "Patrimonio / Cuenta Capital del Comerciante"

    def __init__(self, db: Session, user_id: int | None = None):
        self.db = db
        self.user_id = user_id
        self.journal_repo = JournalEntryRepository(db, user_id=user_id)
        self.last_inventory_warnings: list[str] = []

    def _append_journal_lines(
        self,
        lines: list[dict[str, Any]],
        dt: datetime,
        default_ref: str,
        *,
        eff_uid: int | None,
        voucher_id: int | None = None,
        order_number: str | None = None,
        entry_number: int | None = None,
        prev_hash: str | None = None,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Persiste líneas balanceadas en el Libro Diario encadenado con SHA-256."""
        if not lines:
            return []
        with get_user_journal_lock(eff_uid):
            eff_entry_num = entry_number if entry_number is not None else self.journal_repo.get_next_entry_number()
            if prev_hash is not None:
                current_prev_hash = prev_hash
            else:
                last_entry = self.journal_repo.get_last_entry()
                current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64

            created: list[JournalEntry] = []
            for idx, line in enumerate(lines):
                safe_ref = str(line.get("reference") or default_ref)[:50]
                safe_acc_name = str(line["account_name"])[:100]
                debit_val = round(float(line["debit"]), 2)
                credit_val = round(float(line["credit"]), 2)
                entry_hash = self._compute_hash(
                    prev_hash=current_prev_hash,
                    entry_number=eff_entry_num,
                    date_time=dt,
                    account_code=str(line["account_code"]),
                    debit=debit_val,
                    credit=credit_val,
                    reference=safe_ref,
                )
                entry = JournalEntry(
                    user_id=eff_uid,
                    entry_number=eff_entry_num,
                    date_time=dt,
                    account_code=str(line["account_code"]),
                    account_name=safe_acc_name,
                    debit=debit_val,
                    credit=credit_val,
                    reference=safe_ref,
                    description=str(line["description"]),
                    voucher_id=voucher_id,
                    order_number=order_number,
                    prev_hash=current_prev_hash,
                    entry_hash=entry_hash,
                )
                saved = self.journal_repo.create_entry(
                    entry,
                    auto_commit=(auto_commit and idx == len(lines) - 1),
                )
                created.append(saved)
                current_prev_hash = entry_hash
            return created

    def _load_period_fifo_inputs(
        self,
        year: int,
        month: int,
        eff_uid: int | None,
        *,
        up_to_utc: datetime | None = None,
        fallback_bcv: float = 0.0,
    ) -> tuple[list[TaxLot], list[Order], list[WalletMovement], dict[date, float], float]:
        """Carga lotes iniciales continuos (sin doble conteo), órdenes COMPLETED, movimientos y mapa BCV."""
        from src.reporting.period_continuity import resolve_period_opening

        usr_obj: User | None = (
            self.db.query(User).filter(User.id == eff_uid).first() if eff_uid is not None else None
        )
        resolved = resolve_period_opening(self.db, usr_obj, year, month, cost_method="FIFO")
        cutoff_date = resolved.cutoff_start_date
        period_start_utc, period_end_utc = self._period_window(year, month, cutoff_date)
        eff_end_utc = up_to_utc if up_to_utc is not None else period_end_utc

        cfg_bcv = float(resolved.bcv_day1_rate or 0.0)
        eff_bcv = cfg_bcv if cfg_bcv > 0.0 else float(fallback_bcv or 0.0)

        initial_lots: list[TaxLot] = [
            TaxLot(
                crypto_amount=float(l.crypto_amount),
                total_cost_fiat=float(l.total_cost_fiat),
                unit_cost_fiat=float(l.unit_cost_fiat),
            )
            for l in resolved.initial_lots
            if float(l.crypto_amount or 0.0) > 1e-8
        ]

        orders_q = self.db.query(Order).filter(
            Order.order_status == "COMPLETED",
            Order.asset == "USDT",
            cast(Any, Order.created_at) >= period_start_utc,
            cast(Any, Order.created_at) <= eff_end_utc,
        )
        orders_q = _apply_user_scope(self.db, orders_q, Order, eff_uid)
        orders_list = list(orders_q.order_by(Order.created_at.asc(), Order.id.asc()).all())

        wm_q = self.db.query(WalletMovement).filter(
            WalletMovement.asset == "USDT",
            cast(Any, WalletMovement.timestamp) >= period_start_utc,
            cast(Any, WalletMovement.timestamp) <= eff_end_utc,
        )
        wm_q = _apply_user_scope(self.db, wm_q, WalletMovement, eff_uid)
        wm_list = [
            m
            for m in wm_q.order_by(WalletMovement.timestamp.asc(), WalletMovement.id.asc()).all()
            if str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
            and not is_wallet_movement_pending(m)
            and not is_non_p2p_convert_deposit(m)
        ]

        bcv_map: dict[date, float] = {}
        hist_svc = BCVHistoryService(self.db, auto_commit=False)
        for m in wm_list:
            if str(getattr(m, "movement_type", "") or "").upper() != "DEPOSIT":
                continue
            if extract_wallet_unit_cost_ves(cast(str | None, m.note)) is not None:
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

        return initial_lots, orders_list, wm_list, bcv_map, eff_bcv

    @staticmethod
    def _wallet_movement_ref(movement: WalletMovement) -> str:
        """Devuelve referencia única <= 50 chars sin riesgo de colisión al truncar TXIDs largos."""
        raw_txid = str(movement.txid or "").strip()
        if not raw_txid:
            return f"WM-{movement.id or 'MAN'}"[:50]
        if len(raw_txid) <= 50:
            return raw_txid
        digest = hashlib.sha256(raw_txid.encode("utf-8")).hexdigest()[:36]
        return f"WMH-{digest}"

    @classmethod
    def _wallet_movement_ref_candidates(cls, movement: WalletMovement) -> list[str]:
        refs = [cls._wallet_movement_ref(movement)]
        raw_txid = str(movement.txid or "").strip()
        if raw_txid and len(raw_txid) > 50:
            legacy_ref = raw_txid[:50]
            if legacy_ref not in refs:
                refs.append(legacy_ref)
        return refs

    def _resolve_sell_cost_and_fee_breakdown(
        self,
        order: Order,
        eff_uid: int | None,
    ) -> tuple[float, float, float]:
        """Calcula (cogs_6101_ves, fee_matched_1105_ves, fee_uncovered_ves) para una orden SELL."""
        vet_tz = timezone(timedelta(hours=-4))
        raw_dt = cast(datetime | None, order.created_at) or datetime.now(UTC)
        aware_dt = raw_dt.replace(tzinfo=UTC) if raw_dt.tzinfo is None else raw_dt
        dt_vet = aware_dt.astimezone(vet_tz)
        order_naive_utc = aware_dt.astimezone(UTC).replace(tzinfo=None)
        order_bcv = float(getattr(order, "bcv_rate", 0.0) or 0.0)

        initial_lots, orders_list, wm_list, bcv_map, eff_bcv = self._load_period_fifo_inputs(
            dt_vet.year,
            dt_vet.month,
            eff_uid,
            up_to_utc=order_naive_utc,
            fallback_bcv=order_bcv,
        )

        target_num = str(order.order_number or "")
        if not any(str(o.order_number or "") == target_num for o in orders_list):
            orders_list.append(order)
            orders_list.sort(
                key=lambda o: (
                    (
                        cast(datetime, o.created_at).replace(tzinfo=UTC)
                        if o.created_at is not None and o.created_at.tzinfo is None
                        else cast(datetime, o.created_at or aware_dt).astimezone(UTC)
                    ),
                    int(cast(int, getattr(o, "id", 0) or 0)),
                )
            )

        fifo = FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=eff_bcv or None)
        results = fifo.process_orders(
            orders_list,
            wallet_movements=wm_list or None,
            bcv_rate_by_date=bcv_map or None,
        )
        self.last_inventory_warnings = list(fifo.inventory_warnings)
        for res in results:
            if res.order_number == target_num:
                if res.inventory_shortfall_crypto > 1e-6:
                    logger.warning(
                        "Orden SELL %s sin inventario PEPS suficiente (faltante %.4f USDT); costo parcial/pendiente.",
                        target_num,
                        res.inventory_shortfall_crypto,
                    )
                cogs_ves = round(float(res.acquisition_cost_fiat), 2)
                total_fee_ves = round(float(res.fee_fiat), 2)
                if res.sell_fee_from_crypto:
                    matched_fee = min(total_fee_ves, max(0.0, round(float(res.fee_matched_cost_fiat), 2)))
                    uncovered_fee = max(0.0, round(total_fee_ves - matched_fee, 2))
                    return cogs_ves, matched_fee, uncovered_fee
                return cogs_ves, total_fee_ves, 0.0

        raw_fee = round(float(getattr(order, "fee_fiat", 0.0) or 0.0), 2)
        fc = float(getattr(order, "fee_crypto", 0.0) or 0.0)
        if raw_fee <= 0.0:
            up = float(getattr(order, "unit_price", 0.0) or 0.0)
            if fc > 0.0 and up > 0.0:
                raw_fee = round(fc * up, 2)
        if fc > 0.0:
            return 0.0, 0.0, raw_fee
        return 0.0, raw_fee, 0.0

    def _resolve_sell_cost_and_fee(self, order: Order, eff_uid: int | None) -> tuple[float, float]:
        """Calcula el Costo de Ventas PEPS (6.1.01) y costo de comisión (5.1.02) para una orden SELL."""
        cogs_ves, matched_fee, uncovered_fee = self._resolve_sell_cost_and_fee_breakdown(order, eff_uid)
        return cogs_ves, round(matched_fee + uncovered_fee, 2)

    @staticmethod
    def _resolve_wallet_journal_contra(movement: WalletMovement) -> tuple[str, str, str]:
        """Determina (account_code, account_name, descripcion_base) según sentido y categoría fiscal."""
        m_type = str(getattr(movement, "movement_type", "") or "").upper()
        cat = str(getattr(movement, "fiscal_category", "") or "").strip().upper()
        if m_type == "DEPOSIT":
            if cat == "DIRECT_INCOME":
                return (
                    AccountingEngine.ACCOUNT_REVENUE_P2P,
                    "Ingresos Directos Cripto (Gravables ISLR)",
                    "Ingreso directo USDT gravable ISLR",
                )
            if cat == "LOAN_RECEIVED":
                return (
                    "2.1.04",
                    "Préstamos y Financiamientos por Pagar",
                    "Préstamo recibido para capital de trabajo cripto",
                )
            if cat == "CAPITAL_CONTRIBUTION":
                return (
                    "3.1.01",
                    "Capital Social / Aportes Cripto Propios",
                    "Contrapartida aporte de capital cripto",
                )
            return (
                "3.1.01",
                "Capital Social / Aportes Cripto Propios",
                "Contrapartida traspaso/aporte cripto propio",
            )
        if cat == "LOAN_REPAYMENT":
            return (
                "2.1.04",
                "Préstamos y Financiamientos por Pagar",
                "Devolución / pago de préstamo de capital de trabajo",
            )
        if cat == "OWNER_DRAW":
            return (
                "3.1.02",
                "Cuenta Personal / Retiros del Dueño",
                "Retiro personal del dueño USDT",
            )
        if cat == "BUSINESS_EXPENSE":
            return (
                "5.2.03",
                "Gastos Operativos del Negocio (Cripto)",
                "Gasto operativo del negocio pagado en USDT",
            )
        if cat == "NON_DEDUCTIBLE_PENALTY":
            return (
                AccountingEngine.ACCOUNT_NON_DEDUCTIBLE_PENALTY,
                "Multas y Sanciones Fiscales No Deducibles (Art. 27)",
                "Multa o sanción no deducible pagada en USDT",
            )
        if cat == "THIRD_PARTY_PAYMENT":
            return (
                "5.2.04",
                "Pagos a Terceros en Divisas / Cripto",
                "Pago a tercero en USDT",
            )
        return (
            "3.1.01",
            "Capital Social / Retiros y Pagos Cripto",
            "Retiro / Salida USDT",
        )

    def record_convert_pair(
        self,
        mov_out: WalletMovement,
        mov_in: WalletMovement,
        *,
        cost_ves: float,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Asienta conversión interna entre criptoactivos como reclasificación dentro de 1.1.05 (sin duplicar ni tocar 3.1.01/3.1.02)."""
        eff_uid = (
            self.user_id
            if self.user_id is not None
            else cast(int | None, getattr(mov_in, "user_id", None) or getattr(mov_out, "user_id", None))
        )
        rounded_cost = round(max(0.0, float(cost_ves or 0.0)), 2)
        if rounded_cost <= 0.0:
            return []

        raw_tx_in = str(getattr(mov_in, "txid", "") or "").strip()
        base_ref = raw_tx_in[:-3] if raw_tx_in.endswith(":IN") else (raw_tx_in or f"CONVERT:{getattr(mov_in, 'id', 0)}")
        safe_ref = base_ref[:50]
        ref_candidates = list(
            dict.fromkeys([
                safe_ref,
                *self._wallet_movement_ref_candidates(mov_in),
                *self._wallet_movement_ref_candidates(mov_out),
            ])
        )
        existing_q = self.db.query(JournalEntry).filter(
            JournalEntry.reference.in_(ref_candidates),
            JournalEntry.account_code == self.ACCOUNT_USDT_ASSET,
        )
        existing_rows = list(_apply_user_scope(self.db, existing_q, JournalEntry, eff_uid).all())
        if existing_rows:
            return existing_rows

        from_asset = str(getattr(mov_out, "asset", "") or "CRYPTO").upper()
        to_asset = str(getattr(mov_in, "asset", "") or "USDT").upper()
        from_amt = float(getattr(mov_out, "amount", 0.0) or 0.0)
        to_amt = float(getattr(mov_in, "amount", 0.0) or 0.0)

        raw_ts = cast(datetime | None, mov_in.timestamp) or cast(datetime | None, mov_out.timestamp) or datetime.now(UTC)
        dt_utc = raw_ts.astimezone(UTC).replace(tzinfo=None) if raw_ts.tzinfo is not None else raw_ts

        lines = [
            {
                "account_code": self.ACCOUNT_USDT_ASSET,
                "account_name": f"Activos Criptográficos - {to_asset}",
                "debit": rounded_cost,
                "credit": 0.0,
                "reference": safe_ref,
                "description": (
                    f"Reclasificación Convert entrada ({to_amt:.4f} {to_asset} <- {from_amt:.4f} {from_asset})"
                ),
            },
            {
                "account_code": self.ACCOUNT_USDT_ASSET,
                "account_name": f"Activos Criptográficos - {from_asset}",
                "debit": 0.0,
                "credit": rounded_cost,
                "reference": safe_ref,
                "description": (
                    f"Reclasificación Convert salida ({from_amt:.4f} {from_asset} -> {to_amt:.4f} {to_asset})"
                ),
            },
        ]
        return self._append_journal_lines(
            lines,
            dt_utc,
            safe_ref,
            eff_uid=eff_uid,
            auto_commit=auto_commit,
        )

    def reclassify_convert_purpose(
        self,
        mov_out: WalletMovement,
        mov_in: WalletMovement,
        *,
        previous_category: str,
        new_category: str,
        cost_ves: float,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Emite asiento compensatorio append-only SHA-256 al cambiar propósito de Convert sin mutar asientos previos."""
        prev_cat = (previous_category or "OWN_TRANSFER").strip().upper()
        next_cat = (new_category or "OWN_TRANSFER").strip().upper()
        if prev_cat == next_cat:
            return []
        rounded_cost = round(max(0.0, float(cost_ves or 0.0)), 2)
        if rounded_cost <= 0.0:
            return []

        eff_uid = (
            self.user_id
            if self.user_id is not None
            else cast(int | None, getattr(mov_in, "user_id", None) or getattr(mov_out, "user_id", None))
        )
        to_asset = str(getattr(mov_in, "asset", "") or "USDT").upper()
        to_amt = float(getattr(mov_in, "amount", 0.0) or 0.0)
        mov_in_id = int(cast(int, getattr(mov_in, "id", 0) or 0))
        adj_q = self.db.query(JournalEntry).filter(
            JournalEntry.reference.like(f"CNV-ADJ-{mov_in_id}-%"),
        )
        if eff_uid is not None:
            adj_q = adj_q.filter(JournalEntry.user_id == eff_uid)
        existing_adj_cnt = adj_q.count()
        adj_ref = f"CNV-ADJ-{mov_in_id}-{existing_adj_cnt + 1}"[:50]

        def _acc_for_cat(cat: str) -> tuple[str, str]:
            if cat == "OWNER_DRAW":
                return ("3.1.02", "Cuenta Personal / Retiros del Dueño")
            if cat == "BUSINESS_EXPENSE":
                return ("5.2.03", "Gastos Operativos del Negocio (Cripto)")
            return (self.ACCOUNT_USDT_ASSET, f"Activos Criptográficos - {to_asset}")

        prev_code, prev_name = _acc_for_cat(prev_cat)
        next_code, next_name = _acc_for_cat(next_cat)
        if prev_code == next_code:
            return []

        raw_ts = cast(datetime | None, mov_in.timestamp) or cast(datetime | None, mov_out.timestamp) or datetime.now(UTC)
        dt_utc = raw_ts.astimezone(UTC).replace(tzinfo=None) if raw_ts.tzinfo is not None else raw_ts
        lines = [
            {
                "account_code": next_code,
                "account_name": next_name,
                "debit": rounded_cost,
                "credit": 0.0,
                "reference": adj_ref,
                "description": (
                    f"Reclasificación propósito Convert ({to_amt:.4f} {to_asset}): {prev_cat} -> {next_cat}"
                ),
            },
            {
                "account_code": prev_code,
                "account_name": prev_name,
                "debit": 0.0,
                "credit": rounded_cost,
                "reference": adj_ref,
                "description": (
                    f"Contrapartida propósito Convert ({to_amt:.4f} {to_asset}): {prev_cat} -> {next_cat}"
                ),
            },
        ]
        return self._append_journal_lines(
            lines,
            dt_utc,
            adj_ref,
            eff_uid=eff_uid,
            auto_commit=auto_commit,
        )

    def sync_open_period_convert_entries(
        self,
        convert_pairs: list[tuple[WalletMovement, WalletMovement | None, float]],
        *,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Sincroniza append-only (SHA-256) asientos previos de BINANCE_CONVERT en períodos abiertos.

        Corrige asientos legacy contabilizados en 3.1.01 o con costo BCV antiguo cuando
        recompute_all_convert_costs actualiza el FIFO/BCV de una Convert WORK_P2P, sin
        mutar ni eliminar filas históricas ni alterar períodos cerrados (FiscalPeriodSnapshot).
        """
        if not convert_pairs:
            return []

        eff_uid = self.user_id
        if eff_uid is None:
            for mov_in, mov_out, _ in convert_pairs:
                cand_uid = getattr(mov_in, "user_id", None) or (getattr(mov_out, "user_id", None) if mov_out else None)
                if cand_uid is not None:
                    eff_uid = int(cast(int, cand_uid))
                    break

        with get_user_journal_lock(eff_uid):
            return self._sync_open_period_convert_entries_locked(
                convert_pairs,
                eff_uid=eff_uid,
                auto_commit=auto_commit,
            )

    def _sync_open_period_convert_entries_locked(
        self,
        convert_pairs: list[tuple[WalletMovement, WalletMovement | None, float]],
        *,
        eff_uid: int | None,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:

        snap_q: Any = self.db.query(FiscalPeriodSnapshot.period)
        if eff_uid is not None:
            snap_q = snap_q.filter(FiscalPeriodSnapshot.user_id == eff_uid)
        closed_periods: set[str] = {str(row[0]) for row in snap_q.all() if row and row[0]}

        ap_q: Any = self.db.query(AccountingPeriodBalance.period).filter(AccountingPeriodBalance.is_closed.is_(True))
        if eff_uid is not None:
            ap_q = ap_q.filter(AccountingPeriodBalance.user_id == eff_uid)
        closed_periods.update(str(row[0]) for row in ap_q.all() if row and row[0])

        vet_tz = timezone(timedelta(hours=-4))
        pair_meta: list[tuple[WalletMovement, WalletMovement, float, str, list[str], datetime]] = []
        all_ref_candidates: list[str] = []

        for mov_in, mov_out, target_cost in convert_pairs:
            if mov_out is None:
                continue
            if is_wallet_movement_pending(mov_in) or is_non_p2p_convert_deposit(mov_in):
                continue
            f_cat = str(getattr(mov_in, "fiscal_category", "") or "OWN_TRANSFER").strip().upper()
            if f_cat not in ("OWN_TRANSFER", "CAPITAL_CONTRIBUTION"):
                continue
            rounded_target = round(max(0.0, float(target_cost or 0.0)), 2)
            if rounded_target <= 0.0:
                continue

            raw_ts = (
                cast(datetime | None, getattr(mov_in, "timestamp", None))
                or cast(datetime | None, getattr(mov_out, "timestamp", None))
                or datetime.now(UTC)
            )
            aware_ts = raw_ts.replace(tzinfo=UTC) if raw_ts.tzinfo is None else raw_ts
            period_str = aware_ts.astimezone(vet_tz).strftime("%Y-%m")
            if period_str in closed_periods:
                continue

            raw_tx_in = str(getattr(mov_in, "txid", "") or "").strip()
            base_ref = (
                raw_tx_in[:-3]
                if raw_tx_in.endswith(":IN")
                else (raw_tx_in or f"CONVERT:{getattr(mov_in, 'id', 0)}")
            )
            safe_ref = base_ref[:50]
            ref_candidates = list(
                dict.fromkeys([
                    safe_ref,
                    *self._wallet_movement_ref_candidates(mov_in),
                    *self._wallet_movement_ref_candidates(mov_out),
                ])
            )
            dt_utc = aware_ts.astimezone(UTC).replace(tzinfo=None)
            pair_meta.append((mov_in, mov_out, rounded_target, safe_ref, ref_candidates, dt_utc))
            all_ref_candidates.extend(ref_candidates)

        if not pair_meta or not all_ref_candidates:
            return []

        unique_refs = list(dict.fromkeys(all_ref_candidates))
        existing_rows: list[JournalEntry] = []
        for idx in range(0, len(unique_refs), 500):
            chunk = unique_refs[idx : idx + 500]
            je_q = self.db.query(JournalEntry).filter(JournalEntry.reference.in_(chunk))
            existing_rows.extend(_apply_user_scope(self.db, je_q, JournalEntry, eff_uid).all())

        if not existing_rows:
            return []

        rows_by_ref: dict[str, list[JournalEntry]] = {}
        for r in existing_rows:
            rows_by_ref.setdefault(str(r.reference or ""), []).append(r)

        created_all: list[JournalEntry] = []
        for mov_in, mov_out, rounded_target, safe_ref, ref_candidates, dt_utc in pair_meta:
            matched_rows: list[JournalEntry] = []
            seen_ids: set[int] = set()
            for cand in ref_candidates:
                for row in rows_by_ref.get(cand, []):
                    rid = int(cast(int, getattr(row, "id", 0) or 0))
                    if rid not in seen_ids:
                        seen_ids.add(rid)
                        matched_rows.append(row)
            if not matched_rows:
                continue

            from_asset = str(getattr(mov_out, "asset", "") or "CRYPTO").upper()
            to_asset = str(getattr(mov_in, "asset", "") or "USDT").upper()
            to_name = f"Activos Criptográficos - {to_asset}"
            from_name = f"Activos Criptográficos - {from_asset}"

            net_to_1105 = 0.0
            net_from_1105 = 0.0
            other_net_credit: dict[tuple[str, str], float] = {}

            for r in matched_rows:
                code = str(getattr(r, "account_code", "") or "")
                name = str(getattr(r, "account_name", "") or "")
                deb = float(getattr(r, "debit", 0.0) or 0.0)
                cred = float(getattr(r, "credit", 0.0) or 0.0)
                if code == self.ACCOUNT_USDT_ASSET:
                    if name == to_name or (from_asset not in name.upper() and to_asset in name.upper()):
                        net_to_1105 += deb - cred
                    else:
                        net_from_1105 += deb - cred
                else:
                    key = (code, name)
                    other_net_credit[key] = other_net_credit.get(key, 0.0) + (cred - deb)

            delta_to = round(rounded_target - net_to_1105, 2)
            delta_from = round(-rounded_target - net_from_1105, 2)
            other_deltas = {k: round(v, 2) for k, v in other_net_credit.items() if abs(round(v, 2)) > 0.05}

            if abs(delta_to) <= 0.05 and abs(delta_from) <= 0.05 and not other_deltas:
                continue

            adj_ref = str(getattr(matched_rows[0], "reference", "") or safe_ref)[:50]
            from_amt = float(getattr(mov_out, "amount", 0.0) or 0.0)
            to_amt = float(getattr(mov_in, "amount", 0.0) or 0.0)
            eff_uc = round(rounded_target / to_amt, 2) if to_amt > 0 else 0.0

            lines: list[dict[str, Any]] = []
            for (o_code, o_name), net_cred in other_deltas.items():
                if net_cred > 0.0:
                    lines.append({
                        "account_code": o_code,
                        "account_name": o_name,
                        "debit": net_cred,
                        "credit": 0.0,
                        "reference": adj_ref,
                        "description": f"Reclasificación ajuste Convert ({to_asset}<-{from_asset}) - Ref {adj_ref}",
                    })
                else:
                    lines.append({
                        "account_code": o_code,
                        "account_name": o_name,
                        "debit": 0.0,
                        "credit": abs(net_cred),
                        "reference": adj_ref,
                        "description": f"Reclasificación ajuste Convert ({to_asset}<-{from_asset}) - Ref {adj_ref}",
                    })

            if abs(delta_to) > 0.01:
                lines.append({
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": to_name,
                    "debit": max(0.0, delta_to),
                    "credit": max(0.0, -delta_to),
                    "reference": adj_ref,
                    "description": (
                        f"Actualización FIFO/BCV Convert entrada ({to_amt:.4f} {to_asset} @ Bs. {eff_uc:,.2f})"
                    ),
                })

            # Balancea exactamente contra la pata de salida en 1.1.05 evitando residuos de centavos
            total_deb = round(sum(float(ln["debit"]) for ln in lines), 2)
            total_cred = round(sum(float(ln["credit"]) for ln in lines), 2)
            needed_from_signed = round(total_cred - total_deb, 2)
            if abs(needed_from_signed) > 0.01:
                lines.append({
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": from_name,
                    "debit": max(0.0, needed_from_signed),
                    "credit": max(0.0, -needed_from_signed),
                    "reference": adj_ref,
                    "description": (
                        f"Actualización FIFO/BCV Convert salida ({from_amt:.4f} {from_asset} -> {to_amt:.4f} {to_asset})"
                    ),
                })

            if not lines:
                continue
            final_deb = round(sum(float(ln["debit"]) for ln in lines), 2)
            final_cred = round(sum(float(ln["credit"]) for ln in lines), 2)
            if abs(final_deb - final_cred) > 0.01:
                continue

            created = self._append_journal_lines(
                lines,
                dt_utc,
                adj_ref,
                eff_uid=eff_uid,
                auto_commit=False,
            )
            created_all.extend(created)
            rows_by_ref.setdefault(adj_ref, []).extend(created)

        if created_all and auto_commit:
            self.db.commit()
        return created_all

    def record_wallet_movement(
        self,
        movement: WalletMovement,
        *,
        unit_cost_ves: float | None = None,
        fifo_cost_ves: float | None = None,
        bcv_rate_by_date: dict[date, float] | None = None,
        fallback_bcv_rate: float = 0.0,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Asienta en Libro Diario (1.1.05 <-> contrapartida fiscal) los movimientos USDT ya clasificados."""
        if str(getattr(movement, "status", "") or "").upper() not in ("COMPLETED", "SUCCESS"):
            return []
        if is_wallet_movement_pending(movement):
            return []

        if str(getattr(movement, "network", "") or "").upper() == "BINANCE_CONVERT":
            if str(getattr(movement, "movement_type", "") or "").upper() == "WITHDRAWAL":
                return []
            raw_tx = str(getattr(movement, "txid", "") or "").strip()
            out_candidates = []
            if raw_tx.endswith(":IN"):
                out_candidates.append(raw_tx[:-3] + ":OUT")
            if ":CNV-IN:" in raw_tx:
                out_candidates.append(raw_tx.replace(":CNV-IN:", ":CNV-OUT:"))
            mov_out = None
            if out_candidates:
                out_q = self.db.query(WalletMovement).filter(WalletMovement.txid.in_(out_candidates))
                mov_out = _apply_user_scope(
                    self.db,
                    out_q,
                    WalletMovement,
                    self.user_id if self.user_id is not None else cast(int | None, movement.user_id),
                ).first()
            if mov_out is not None:
                eff_uc = float(unit_cost_ves or getattr(movement, "unit_cost_ves", 0.0) or 0.0)
                total_conv_cost = round(float(movement.amount or 0.0) * eff_uc, 2)
                if total_conv_cost > 0.0:
                    return self.record_convert_pair(
                        mov_out,
                        movement,
                        cost_ves=total_conv_cost,
                        auto_commit=auto_commit,
                    )
            return []

        if str(getattr(movement, "asset", "") or "").upper() != "USDT":
            return []

        eff_uid = self.user_id if self.user_id is not None else cast(int | None, movement.user_id)
        safe_ref = self._wallet_movement_ref(movement)
        ref_candidates = self._wallet_movement_ref_candidates(movement)

        existing_q = self.db.query(JournalEntry).filter(
            JournalEntry.reference.in_(ref_candidates),
            JournalEntry.account_code == self.ACCOUNT_USDT_ASSET,
        )
        existing_rows = list(_apply_user_scope(self.db, existing_q, JournalEntry, eff_uid).all())
        if existing_rows:
            return existing_rows

        vet_tz = timezone(timedelta(hours=-4))
        raw_ts = cast(datetime | None, movement.timestamp) or datetime.now(UTC)
        aware_ts = raw_ts.replace(tzinfo=UTC) if raw_ts.tzinfo is None else raw_ts
        dt_vet = aware_ts.astimezone(vet_tz)
        mov_naive_utc = aware_ts.astimezone(UTC).replace(tzinfo=None)

        m_type = str(movement.movement_type or "").upper()
        amt = float(movement.amount or 0.0)
        fee = max(0.0, float(movement.fee or 0.0))
        channel_lbl = str(movement.network or "WALLET")

        lines: list[dict[str, Any]] = []
        if m_type == "DEPOSIT" and amt > 0.0:
            eff_rate = float(unit_cost_ves or 0.0)
            if eff_rate <= 0.0:
                mv_cost_col = float(getattr(movement, "unit_cost_ves", 0.0) or 0.0)
                if mv_cost_col > 0.0:
                    eff_rate = mv_cost_col
            if eff_rate <= 0.0:
                eff_rate = float(extract_wallet_unit_cost_ves(cast(str | None, movement.note)) or 0.0)
            if eff_rate <= 0.0 and bcv_rate_by_date:
                eff_rate = float(bcv_rate_by_date.get(dt_vet.date(), 0.0) or 0.0)
            if eff_rate <= 0.0:
                try:
                    day_r = BCVHistoryService(self.db, auto_commit=auto_commit).get_rate_for_date(dt_vet.date())
                    if day_r and float(day_r) > 0.0:
                        eff_rate = float(day_r)
                except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                    pass
            if eff_rate <= 0.0:
                eff_rate = float(fallback_bcv_rate or 0.0)
            if eff_rate <= 0.0:
                _, orders_prior, wm_prior, bcv_map_prior, period_eff_bcv = self._load_period_fifo_inputs(
                    dt_vet.year,
                    dt_vet.month,
                    eff_uid,
                    up_to_utc=mov_naive_utc,
                    fallback_bcv=fallback_bcv_rate,
                )
                last_valid = float(period_eff_bcv or 0.0)
                hist_bcv = BCVHistoryService(self.db, auto_commit=False)
                dated_rates: list[tuple[datetime, float]] = []
                for prior_ord in orders_prior:
                    obcv = float(getattr(prior_ord, "bcv_rate", 0.0) or 0.0)
                    ts_o = cast(datetime | None, getattr(prior_ord, "created_at", None))
                    if obcv > 0.0 and ts_o is not None:
                        aware_o = ts_o.replace(tzinfo=UTC) if ts_o.tzinfo is None else ts_o.astimezone(UTC)
                        dated_rates.append((aware_o, obcv))
                for prior_m in wm_prior:
                    if str(getattr(prior_m, "movement_type", "") or "").upper() != "DEPOSIT":
                        continue
                    ts_m = cast(datetime | None, getattr(prior_m, "timestamp", None))
                    if ts_m is None:
                        continue
                    aware_m = ts_m.replace(tzinfo=UTC) if ts_m.tzinfo is None else ts_m.astimezone(UTC)
                    m_vet_d = hist_bcv.to_venezuela_time(aware_m).date()
                    mr = float(bcv_map_prior.get(m_vet_d, 0.0) or 0.0)
                    if mr > 0.0:
                        dated_rates.append((aware_m, mr))
                if dated_rates:
                    dated_rates.sort(key=lambda item: item[0])
                    last_valid = dated_rates[-1][1]
                eff_rate = last_valid
            cost_ves = round(amt * eff_rate, 2)
            if cost_ves <= 0.0:
                logger.warning(
                    "Depósito USDT %s sin costo unitario ni tasa BCV válida; pendiente de contabilización en 1.1.05.",
                    safe_ref,
                )
                return []
            contra_code, contra_name, contra_desc = self._resolve_wallet_journal_contra(movement)
            lines = [
                {
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": cost_ves,
                    "credit": 0.0,
                    "reference": safe_ref,
                    "description": f"Depósito / Entrada USDT ({amt:.4f} USDT @ Bs. {eff_rate:,.2f}) [{channel_lbl}]",
                },
                {
                    "account_code": contra_code,
                    "account_name": contra_name,
                    "debit": 0.0,
                    "credit": cost_ves,
                    "reference": safe_ref,
                    "description": f"{contra_desc} - Ref {safe_ref}",
                },
            ]
        elif m_type == "WITHDRAWAL" and (amt + fee) > 0.0:
            total_qty = round(amt + fee, 6)
            merged_bcv_map = dict(bcv_rate_by_date or {})
            if fifo_cost_ves is not None and float(fifo_cost_ves) >= 0.0:
                cost_ves = round(float(fifo_cost_ves), 2)
            else:
                initial_lots, orders_list, wm_list, bcv_map, eff_bcv = self._load_period_fifo_inputs(
                    dt_vet.year,
                    dt_vet.month,
                    eff_uid,
                    up_to_utc=mov_naive_utc,
                    fallback_bcv=fallback_bcv_rate,
                )
                merged_bcv_map = {**bcv_map, **merged_bcv_map}
                wm_without = [
                    m
                    for m in wm_list
                    if not (
                        (movement.id is not None and m.id == movement.id)
                        or (movement.txid and m.txid == movement.txid)
                    )
                ]
                fifo_before = FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=eff_bcv or None)
                fifo_before.process_orders(
                    orders_list,
                    wallet_movements=wm_without or None,
                    bcv_rate_by_date=merged_bcv_map or None,
                )
                fifo_after = FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=eff_bcv or None)
                fifo_after.process_orders(
                    orders_list,
                    wallet_movements=[*wm_without, movement],
                    bcv_rate_by_date=merged_bcv_map or None,
                )
                by_item = fifo_after.withdrawal_cost_by_item_id.get(id(movement))
                if by_item is not None:
                    cost_ves = round(max(0.0, float(by_item)), 2)
                else:
                    cost_ves = round(
                        max(0.0, fifo_after.withdrawal_cost_total_ves - fifo_before.withdrawal_cost_total_ves),
                        2,
                    )
            if cost_ves <= 0.0:
                # Fallback documentado: si no hay lote PEPS con costo, valorar a costo propio/BCV oficial.
                fallback_rate = float(getattr(movement, "unit_cost_ves", 0.0) or 0.0)
                if fallback_rate <= 0.0:
                    fallback_rate = float(
                        extract_wallet_unit_cost_ves(cast(str | None, movement.note)) or 0.0
                    )
                if fallback_rate <= 0.0:
                    fallback_rate = float(merged_bcv_map.get(dt_vet.date(), 0.0) or 0.0)
                if fallback_rate <= 0.0:
                    try:
                        day_r = BCVHistoryService(self.db, auto_commit=auto_commit).get_rate_for_date(dt_vet.date())
                        if day_r and float(day_r) > 0.0:
                            fallback_rate = float(day_r)
                    except (RuntimeError, ValueError, OSError, KeyError, AttributeError):
                        pass
                if fallback_rate <= 0.0:
                    fallback_rate = float(fallback_bcv_rate or 0.0)
                if total_qty > 0.0 and fallback_rate > 0.0:
                    cost_ves = round(total_qty * fallback_rate, 2)
            if cost_ves <= 0.0:
                logger.error(
                    "Salida USDT %s sin costo PEPS ni tasa BCV válida; no se asienta en Libro Diario (Fail-closed).",
                    safe_ref,
                )
                raise ValueError(
                    f"No se pudo valorar la salida USDT {safe_ref} al costo PEPS/BCV; asiento 3.1.02/1.1.05 no generado."
                )
            contra_code, contra_name, contra_desc = self._resolve_wallet_journal_contra(movement)
            lines = [
                {
                    "account_code": contra_code,
                    "account_name": contra_name,
                    "debit": cost_ves,
                    "credit": 0.0,
                    "reference": safe_ref,
                    "description": f"{contra_desc} ({total_qty:.4f} USDT incl. red) [{channel_lbl}]",
                },
                {
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": 0.0,
                    "credit": cost_ves,
                    "reference": safe_ref,
                    "description": f"Descargo inventario USDT al costo PEPS por salida - Ref {safe_ref}",
                },
            ]
        else:
            return []

        return self._append_journal_lines(
            lines,
            mov_naive_utc,
            safe_ref,
            eff_uid=eff_uid,
            auto_commit=auto_commit,
        )

    def backfill_missing_wallet_entries(
        self,
        year: int | None = None,
        month: int | None = None,
        *,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Genera asientos faltantes de WalletMovement CLASSIFIED sin registro en 1.1.05 (idempotente)."""
        eff_uid = self.user_id
        with get_user_journal_lock(eff_uid):
            return self._backfill_missing_wallet_entries_locked(
                year=year,
                month=month,
                eff_uid=eff_uid,
                auto_commit=auto_commit,
            )

    def _backfill_missing_wallet_entries_locked(
        self,
        *,
        year: int | None = None,
        month: int | None = None,
        eff_uid: int | None = None,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Implementación serializada por usuario para backfill_missing_wallet_entries."""
        from src.reporting.period_continuity import period_vet_bounds_utc
        q = self.db.query(WalletMovement).filter(WalletMovement.asset == "USDT")
        if eff_uid is not None:
            q = q.filter(WalletMovement.user_id == eff_uid)
        if year is not None and month is not None:
            row_q = self.db.query(AccountingPeriodBalance).filter(
                AccountingPeriodBalance.period == f"{year:04d}-{month:02d}"
            )
            if eff_uid is not None:
                row_q = row_q.filter(AccountingPeriodBalance.user_id == eff_uid)
            period_row = row_q.first()
            cutoff = cast(date | None, period_row.cutoff_start_date) if period_row is not None else None
            start_utc, end_utc = period_vet_bounds_utc(year, month, cutoff)
            q = q.filter(
                cast(Any, WalletMovement.timestamp) >= start_utc,
                cast(Any, WalletMovement.timestamp) <= end_utc,
            )
        rows = list(q.order_by(WalletMovement.timestamp.asc(), WalletMovement.id.asc()).all())
        classified = [
            m
            for m in rows
            if str(getattr(m, "status", "") or "").upper() in ("COMPLETED", "SUCCESS")
            and str(getattr(m, "classification_status", "") or "").strip().upper() == "CLASSIFIED"
        ]
        all_refs: list[str] = []
        for m in classified:
            all_refs.extend(self._wallet_movement_ref_candidates(m))
        existing_refs: set[str] = set()
        if all_refs:
            je_q = self.db.query(JournalEntry.reference).filter(
                JournalEntry.reference.in_(all_refs),
                JournalEntry.account_code == self.ACCOUNT_USDT_ASSET,
            )
            for (ref_val,) in _apply_user_scope(self.db, je_q, JournalEntry, eff_uid).all():
                existing_refs.add(str(ref_val))
        created_all: list[JournalEntry] = []
        convert_in_list: list[WalletMovement] = []
        for m in classified:
            if (
                str(getattr(m, "network", "") or "").upper() == "BINANCE_CONVERT"
                and str(getattr(m, "movement_type", "") or "").upper() == "DEPOSIT"
                and float(getattr(m, "unit_cost_ves", 0.0) or 0.0) > 0.0
            ):
                convert_in_list.append(m)
            candidates = self._wallet_movement_ref_candidates(m)
            if any(c in existing_refs for c in candidates):
                continue
            try:
                created = self.record_wallet_movement(m, auto_commit=False)
            except ValueError as exc:
                logger.error("Backfill omitido para movimiento %s: %s", self._wallet_movement_ref(m), exc)
                continue
            if created:
                created_all.extend(created)
                existing_refs.update(candidates)

        if convert_in_list:
            out_by_tx: dict[str, WalletMovement] = {
                str(getattr(m, "txid", "") or ""): m
                for m in classified
                if str(getattr(m, "network", "") or "").upper() == "BINANCE_CONVERT"
                and str(getattr(m, "movement_type", "") or "").upper() == "WITHDRAWAL"
                and getattr(m, "txid", None)
            }
            conv_pairs: list[tuple[WalletMovement, WalletMovement | None, float]] = []
            for m_in in convert_in_list:
                raw_tx = str(getattr(m_in, "txid", "") or "").strip()
                m_out = None
                if raw_tx.endswith(":IN"):
                    m_out = out_by_tx.get(raw_tx[:-3] + ":OUT")
                elif ":CNV-IN:" in raw_tx:
                    m_out = out_by_tx.get(raw_tx.replace(":CNV-IN:", ":CNV-OUT:"))
                if m_out is None:
                    out_cands = []
                    if raw_tx.endswith(":IN"):
                        out_cands.append(raw_tx[:-3] + ":OUT")
                    if ":CNV-IN:" in raw_tx:
                        out_cands.append(raw_tx.replace(":CNV-IN:", ":CNV-OUT:"))
                    if out_cands:
                        out_q = self.db.query(WalletMovement).filter(WalletMovement.txid.in_(out_cands))
                        m_out = _apply_user_scope(self.db, out_q, WalletMovement, eff_uid).first()
                cost_v = round(
                    float(getattr(m_in, "amount", 0.0) or 0.0)
                    * float(getattr(m_in, "unit_cost_ves", 0.0) or 0.0),
                    2,
                )
                if m_out is not None and cost_v > 0.0:
                    conv_pairs.append((m_in, m_out, cost_v))
            if conv_pairs:
                synced = self.sync_open_period_convert_entries(conv_pairs, auto_commit=False)
                created_all.extend(synced)

        if created_all and auto_commit:
            self.db.commit()
        return created_all

    def reverse_wallet_movement_entries(
        self,
        movement: WalletMovement,
        *,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Emite asiento inverso append-only cuando se elimina un movimiento USDT ya contabilizado en 1.1.05."""
        eff_uid = self.user_id if self.user_id is not None else cast(int | None, movement.user_id)
        safe_ref = self._wallet_movement_ref(movement)
        ref_candidates = self._wallet_movement_ref_candidates(movement)
        q = self.db.query(JournalEntry).filter(
            JournalEntry.reference.in_(ref_candidates),
            JournalEntry.account_code == self.ACCOUNT_USDT_ASSET,
        )
        rows = list(_apply_user_scope(self.db, q, JournalEntry, eff_uid).all())
        net_1105 = round(sum(float(r.debit or 0.0) - float(r.credit or 0.0) for r in rows), 2)
        if net_1105 == 0.0:
            return []

        all_ref_q = self.db.query(JournalEntry).filter(
            JournalEntry.reference.in_(ref_candidates),
            JournalEntry.account_code != self.ACCOUNT_USDT_ASSET,
        )
        contra_rows = list(_apply_user_scope(self.db, all_ref_q, JournalEntry, eff_uid).all())
        non_rev_contra = next(
            (r for r in contra_rows if "reverso" not in str(r.description or "").lower()),
            contra_rows[0] if contra_rows else None,
        )
        if non_rev_contra is not None:
            contra_code = str(non_rev_contra.account_code)
            contra_name = str(non_rev_contra.account_name)
        else:
            contra_code, contra_name, _ = self._resolve_wallet_journal_contra(movement)

        raw_ts = cast(datetime | None, movement.timestamp) or datetime.now(UTC)
        dt_utc = raw_ts.astimezone(UTC).replace(tzinfo=None) if raw_ts.tzinfo is not None else raw_ts
        amt_rev = round(abs(net_1105), 2)
        if net_1105 > 0.0:
            lines = [
                {
                    "account_code": contra_code,
                    "account_name": contra_name,
                    "debit": amt_rev,
                    "credit": 0.0,
                    "reference": safe_ref,
                    "description": f"Reverso depósito USDT eliminado - Ref {safe_ref}",
                },
                {
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": 0.0,
                    "credit": amt_rev,
                    "reference": safe_ref,
                    "description": f"Reverso inventario 1.1.05 depósito eliminado - Ref {safe_ref}",
                },
            ]
        else:
            lines = [
                {
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": amt_rev,
                    "credit": 0.0,
                    "reference": safe_ref,
                    "description": f"Reverso descarga inventario salida eliminada - Ref {safe_ref}",
                },
                {
                    "account_code": contra_code,
                    "account_name": contra_name,
                    "debit": 0.0,
                    "credit": amt_rev,
                    "reference": safe_ref,
                    "description": f"Reverso retiro USDT eliminado - Ref {safe_ref}",
                },
            ]
        return self._append_journal_lines(
            lines,
            dt_utc,
            safe_ref,
            eff_uid=eff_uid,
            auto_commit=auto_commit,
        )

    def reconcile_retroactive_sell_adjustments(
        self,
        year: int,
        month: int,
        *,
        fallback_bcv_rate: float = 0.0,
        auto_commit: bool = True,
    ) -> list[JournalEntry]:
        """Genera asientos append-only de ajuste (6.1.01/5.1.02/3.1.01 <-> 1.1.05) si cargas retroactivas alteran el costo PEPS."""
        from src.data.models import FiscalPeriodSnapshot

        eff_uid = self.user_id
        period_str = f"{year:04d}-{month:02d}"
        snap_q = self.db.query(FiscalPeriodSnapshot).filter(FiscalPeriodSnapshot.period == period_str)
        if _apply_user_scope(self.db, snap_q, FiscalPeriodSnapshot, eff_uid).first() is not None:
            return []

        initial_lots, orders_list, wm_list, bcv_map, eff_bcv = self._load_period_fifo_inputs(
            year,
            month,
            eff_uid,
            fallback_bcv=fallback_bcv_rate,
        )
        fifo = FIFOCostMethod(initial_inventory=initial_lots, fallback_bcv_rate=eff_bcv or None)
        results = fifo.process_orders(
            orders_list,
            wallet_movements=wm_list or None,
            bcv_rate_by_date=bcv_map or None,
        )

        created_all: list[JournalEntry] = []

        if results:
            sell_order_nums = list({str(r.order_number) for r in results if r.order_number})
            settled_q = self.db.query(JournalEntry).filter(
                JournalEntry.order_number.in_(sell_order_nums),
            )
            settled_entries = list(_apply_user_scope(self.db, settled_q, JournalEntry, eff_uid).all())
            settled_orders = {str(e.order_number) for e in settled_entries if e.order_number}
            posted_cogs_by_order: dict[str, float] = {}
            posted_fee_by_order: dict[str, float] = {}
            posted_fee_contra_by_order: dict[str, dict[str, float]] = {}
            fee_contra_accounts = (
                self.ACCOUNT_USDT_ASSET,
                self.ACCOUNT_BANCO_VES,
                self.ACCOUNT_PENDING_CRYPTO_FEE,
            )
            for e in settled_entries:
                onum = str(e.order_number or "")
                if not onum:
                    continue
                net = float(e.debit or 0.0) - float(e.credit or 0.0)
                if e.account_code == self.ACCOUNT_COGS_P2P:
                    posted_cogs_by_order[onum] = posted_cogs_by_order.get(onum, 0.0) + net
                elif e.account_code == self.ACCOUNT_BINANCE_FEE:
                    posted_fee_by_order[onum] = posted_fee_by_order.get(onum, 0.0) + net
                elif e.account_code in fee_contra_accounts:
                    desc_l = str(e.description or "").lower()
                    if (
                        "comisión binance p2p" in desc_l
                        or "comision binance p2p" in desc_l
                        or "comisión venta" in desc_l
                        or "comision venta" in desc_l
                        or "retención comisión" in desc_l
                        or "retencion comision" in desc_l
                    ):
                        contra_bucket = posted_fee_contra_by_order.setdefault(onum, {})
                        acc_k = str(e.account_code)
                        contra_bucket[acc_k] = contra_bucket.get(acc_k, 0.0) + (
                            float(e.credit or 0.0) - float(e.debit or 0.0)
                        )

            for res in results:
                if res.order_number not in settled_orders:
                    continue
                target_cogs = round(float(res.acquisition_cost_fiat), 2)
                target_fee = round(float(res.fee_fiat), 2)
                posted_cogs = round(posted_cogs_by_order.get(res.order_number, 0.0), 2)
                posted_fee = round(posted_fee_by_order.get(res.order_number, 0.0), 2)
                delta_cogs = round(target_cogs - posted_cogs, 2)
                delta_fee = round(target_fee - posted_fee, 2)

                if res.sell_fee_from_crypto:
                    target_1105 = min(target_fee, max(0.0, round(float(res.fee_matched_cost_fiat), 2)))
                    target_contra = {
                        self.ACCOUNT_USDT_ASSET: target_1105,
                        self.ACCOUNT_BANCO_VES: 0.0,
                        self.ACCOUNT_PENDING_CRYPTO_FEE: max(0.0, round(target_fee - target_1105, 2)),
                    }
                else:
                    target_contra = {
                        self.ACCOUNT_USDT_ASSET: 0.0,
                        self.ACCOUNT_BANCO_VES: target_fee,
                        self.ACCOUNT_PENDING_CRYPTO_FEE: 0.0,
                    }

                posted_contra_map = {
                    k: round(v, 2)
                    for k, v in posted_fee_contra_by_order.get(res.order_number, {}).items()
                }
                posted_contra_total = round(sum(posted_contra_map.values()), 2)
                if abs(posted_contra_total - posted_fee) > 0.01:
                    posted_contra_map = {
                        self.ACCOUNT_USDT_ASSET: posted_fee if res.sell_fee_from_crypto else 0.0,
                        self.ACCOUNT_BANCO_VES: 0.0 if res.sell_fee_from_crypto else posted_fee,
                        self.ACCOUNT_PENDING_CRYPTO_FEE: 0.0,
                    }

                contra_deltas = {
                    acc: round(target_contra[acc] - posted_contra_map.get(acc, 0.0), 2)
                    for acc in fee_contra_accounts
                }

                lines: list[dict[str, Any]] = []
                if delta_cogs != 0.0:
                    amt_c = round(abs(delta_cogs), 2)
                    if delta_cogs > 0.0:
                        lines.append({
                            "account_code": self.ACCOUNT_COGS_P2P,
                            "account_name": "Costo de Ventas P2P (PEPS)",
                            "debit": amt_c,
                            "credit": 0.0,
                            "reference": res.order_number,
                            "description": f"Ajuste retroactivo PEPS costo ventas - Orden {res.order_number}",
                        })
                        lines.append({
                            "account_code": self.ACCOUNT_USDT_ASSET,
                            "account_name": "Activos Criptográficos - USDT",
                            "debit": 0.0,
                            "credit": amt_c,
                            "reference": res.order_number,
                            "description": f"Ajuste inventario 1.1.05 por costo retroactivo - Orden {res.order_number}",
                        })
                    else:
                        lines.append({
                            "account_code": self.ACCOUNT_USDT_ASSET,
                            "account_name": "Activos Criptográficos - USDT",
                            "debit": amt_c,
                            "credit": 0.0,
                            "reference": res.order_number,
                            "description": f"Reclasificación inventario 1.1.05 por carga previa - Orden {res.order_number}",
                        })
                        lines.append({
                            "account_code": self.ACCOUNT_COGS_P2P,
                            "account_name": "Costo de Ventas P2P (PEPS)",
                            "debit": 0.0,
                            "credit": amt_c,
                            "reference": res.order_number,
                            "description": f"Ajuste retroactivo PEPS menor costo ventas - Orden {res.order_number}",
                        })

                if delta_fee != 0.0 or any(v != 0.0 for v in contra_deltas.values()):
                    if delta_fee > 0.0:
                        lines.append({
                            "account_code": self.ACCOUNT_BINANCE_FEE,
                            "account_name": "Gastos Operativos - Comisiones Binance P2P",
                            "debit": round(delta_fee, 2),
                            "credit": 0.0,
                            "reference": res.order_number,
                            "description": f"Ajuste retroactivo comisión Binance P2P - Orden {res.order_number}",
                        })
                    elif delta_fee < 0.0:
                        lines.append({
                            "account_code": self.ACCOUNT_BINANCE_FEE,
                            "account_name": "Gastos Operativos - Comisiones Binance P2P",
                            "debit": 0.0,
                            "credit": round(abs(delta_fee), 2),
                            "reference": res.order_number,
                            "description": f"Ajuste retroactivo menor gasto comisión venta - Orden {res.order_number}",
                        })

                    contra_names = {
                        self.ACCOUNT_USDT_ASSET: "Activos Criptográficos - USDT",
                        self.ACCOUNT_BANCO_VES: "Banco Nacional VES (Comisión Fiat)",
                        self.ACCOUNT_PENDING_CRYPTO_FEE: "Pasivo / Costo Comisión Pendiente por Inventario",
                    }
                    for acc_code in fee_contra_accounts:
                        d_acc = contra_deltas[acc_code]
                        if d_acc == 0.0:
                            continue
                        if d_acc > 0.0:
                            lines.append({
                                "account_code": acc_code,
                                "account_name": contra_names[acc_code],
                                "debit": 0.0,
                                "credit": round(d_acc, 2),
                                "reference": res.order_number,
                                "description": f"Ajuste contrapartida comisión venta - Orden {res.order_number}",
                            })
                        else:
                            lines.append({
                                "account_code": acc_code,
                                "account_name": contra_names[acc_code],
                                "debit": round(abs(d_acc), 2),
                                "credit": 0.0,
                                "reference": res.order_number,
                                "description": f"Reclasificación contrapartida comisión venta retroactiva - Orden {res.order_number}",
                            })

                if lines:
                    raw_dt = cast(datetime | None, res.created_at) or datetime.now(UTC)
                    dt_utc = raw_dt.astimezone(UTC).replace(tzinfo=None) if raw_dt.tzinfo is not None else raw_dt
                    created = self._append_journal_lines(
                        lines,
                        dt_utc,
                        res.order_number,
                        eff_uid=eff_uid,
                        order_number=res.order_number,
                        auto_commit=False,
                    )
                    created_all.extend(created)

        wdr_movs = [m for m in wm_list if str(m.movement_type or "").upper() == "WITHDRAWAL"]
        if wdr_movs:
            all_refs: list[str] = []
            for wm in wdr_movs:
                all_refs.extend(self._wallet_movement_ref_candidates(wm))
            wm_entries_q = self.db.query(JournalEntry).filter(
                JournalEntry.reference.in_(all_refs),
                JournalEntry.account_code == self.ACCOUNT_USDT_ASSET,
            )
            wm_entries = list(_apply_user_scope(self.db, wm_entries_q, JournalEntry, eff_uid).all())
            posted_wdr_by_ref: dict[str, float] = {}
            reversed_refs: set[str] = set()
            for je in wm_entries:
                ref_k = str(je.reference or "")
                if "reverso" in str(je.description or "").lower():
                    reversed_refs.add(ref_k)
                posted_wdr_by_ref[ref_k] = posted_wdr_by_ref.get(ref_k, 0.0) + (
                    float(je.credit or 0.0) - float(je.debit or 0.0)
                )

            for wm in wdr_movs:
                candidates = self._wallet_movement_ref_candidates(wm)
                if any(c in reversed_refs for c in candidates):
                    continue
                has_posted = any(c in posted_wdr_by_ref for c in candidates)
                safe_ref = self._wallet_movement_ref(wm)
                posted_wdr = round(sum(posted_wdr_by_ref.get(c, 0.0) for c in candidates), 2) if has_posted else 0.0
                target_wdr = round(float(fifo.withdrawal_cost_by_item_id.get(id(wm), posted_wdr)), 2)
                if not has_posted and target_wdr <= 0.0:
                    continue
                delta_wdr = round(target_wdr - posted_wdr, 2)
                if delta_wdr == 0.0:
                    continue
                amt_w = round(abs(delta_wdr), 2)
                w_contra_code, w_contra_name, _ = self._resolve_wallet_journal_contra(wm)
                w_lines = (
                    [
                        {
                            "account_code": w_contra_code,
                            "account_name": w_contra_name,
                            "debit": amt_w,
                            "credit": 0.0,
                            "reference": safe_ref,
                            "description": f"Ajuste retroactivo PEPS costo retiro USDT - Ref {safe_ref}",
                        },
                        {
                            "account_code": self.ACCOUNT_USDT_ASSET,
                            "account_name": "Activos Criptográficos - USDT",
                            "debit": 0.0,
                            "credit": amt_w,
                            "reference": safe_ref,
                            "description": f"Ajuste inventario 1.1.05 por retiro retroactivo - Ref {safe_ref}",
                        },
                    ]
                    if delta_wdr > 0.0
                    else [
                        {
                            "account_code": self.ACCOUNT_USDT_ASSET,
                            "account_name": "Activos Criptográficos - USDT",
                            "debit": amt_w,
                            "credit": 0.0,
                            "reference": safe_ref,
                            "description": f"Reclasificación 1.1.05 retiro retroactivo - Ref {safe_ref}",
                        },
                        {
                            "account_code": w_contra_code,
                            "account_name": w_contra_name,
                            "debit": 0.0,
                            "credit": amt_w,
                            "reference": safe_ref,
                            "description": f"Ajuste retroactivo menor descarga retiro - Ref {safe_ref}",
                        },
                    ]
                )
                raw_ts = cast(datetime | None, wm.timestamp) or datetime.now(UTC)
                dt_utc = raw_ts.astimezone(UTC).replace(tzinfo=None) if raw_ts.tzinfo is not None else raw_ts
                created = self._append_journal_lines(
                    w_lines,
                    dt_utc,
                    safe_ref,
                    eff_uid=eff_uid,
                    auto_commit=False,
                )
                created_all.extend(created)

        if created_all and auto_commit:
            self.db.commit()
        return created_all

    def _compute_hash(
        self,
        prev_hash: str,
        entry_number: int,
        date_time: datetime,
        account_code: str,
        debit: float,
        credit: float,
        reference: str,
    ) -> str:
        """Calcula el hash criptográfico SHA-256 encadenado del asiento contable."""
        payload = (
            f"{prev_hash}|{entry_number}|{date_time.isoformat()}|"
            f"{account_code}|{debit:.2f}|{credit:.2f}|{reference}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def record_p2p_trade(
        self,
        order: Order,
        voucher: BankVoucher,
        user_id: int | None = None,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
        cost_of_sales_ves: float | None = None,
        sell_fee_cost_ves: float | None = None,
    ) -> list[JournalEntry]:
        """Genera el asiento contable formal de partida doble para una orden P2P conciliada con su comprobante."""
        if user_id is not None and self.user_id is None:
            self.user_id = user_id
            self.journal_repo.user_id = user_id

        raw_lock_uid = (
            self.user_id
            if self.user_id is not None
            else (voucher.user_id if voucher.user_id is not None else order.user_id)
        )
        lock_uid: int | None = int(cast(int, raw_lock_uid)) if raw_lock_uid is not None else None
        with get_user_journal_lock(lock_uid):
            return self._record_p2p_trade_locked(
                order=order,
                voucher=voucher,
                auto_commit=auto_commit,
                entry_number_override=entry_number_override,
                prev_hash_override=prev_hash_override,
                cost_of_sales_ves=cost_of_sales_ves,
                sell_fee_cost_ves=sell_fee_cost_ves,
            )

    def _record_p2p_trade_locked(
        self,
        order: Order,
        voucher: BankVoucher,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
        cost_of_sales_ves: float | None = None,
        sell_fee_cost_ves: float | None = None,
    ) -> list[JournalEntry]:

        existing_voucher_entries: list[JournalEntry] = []
        if voucher.id is not None:
            existing_voucher_entries = (
                self.db.query(JournalEntry)
                .filter(JournalEntry.voucher_id == voucher.id)
                .order_by(JournalEntry.id.asc())
                .all()
            )
            if order.order_number:
                already_linked = [e for e in existing_voucher_entries if e.order_number == order.order_number]
                if already_linked:
                    deb_sum = round(sum(float(e.debit or 0.0) for e in already_linked), 2)
                    cred_sum = round(sum(float(e.credit or 0.0) for e in already_linked), 2)
                    if deb_sum == cred_sum and len(already_linked) >= 2:
                        return already_linked
                    raise ValueError(
                        f"Asiento previo incompleto o descuadrado para orden {order.order_number}; abortado Fail-closed."
                    )

        if entry_number_override is not None:
            entry_number = entry_number_override
        else:
            entry_number = self.journal_repo.get_next_entry_number()
        if prev_hash_override is not None:
            current_prev_hash = prev_hash_override
        else:
            last_entry = self.journal_repo.get_last_entry()
            current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64

        trade_type = str(order.trade_type or "BUY").upper()
        amount_ves = float(voucher.amount_ves)
        bank_fee = float(voucher.bank_fee_ves or 0.0)
        eff_uid = (
            self.user_id
            if self.user_id is not None
            else (voucher.user_id if voucher.user_id is not None else order.user_id)
        )
        existing_order_entries: list[JournalEntry] = []
        if order.order_number:
            ord_q: Any = self.db.query(JournalEntry).filter(JournalEntry.order_number == str(order.order_number))
            pre_uid = (
                self.user_id
                if self.user_id is not None
                else (voucher.user_id if voucher.user_id is not None else order.user_id)
            )
            if pre_uid is not None:
                ord_q = ord_q.filter(JournalEntry.user_id == pre_uid)
            existing_order_entries = ord_q.all()
        order_already_has_cogs = any(e.account_code == self.ACCOUNT_COGS_P2P for e in existing_order_entries)
        order_already_has_binance_fee = any(e.account_code == self.ACCOUNT_BINANCE_FEE for e in existing_order_entries)

        eff_cogs_ves = 0.0
        eff_sell_fee_ves = 0.0
        eff_fee_matched_ves = 0.0
        # La compra P2P ingresa al inventario 1.1.05 por el fiat exacto de la orden Binance,
        # sin recalcular unit_price * crypto_amount (evita micro-diferencias contra el lote FIFO).
        buy_inventory_cost = float(
            Decimal(str(getattr(order, "fiat_amount", 0.0) or 0.0)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
        if trade_type == "SELL":
            if cost_of_sales_ves is not None and sell_fee_cost_ves is not None:
                eff_cogs_ves = round(max(0.0, float(cost_of_sales_ves)), 2)
                eff_sell_fee_ves = round(max(0.0, float(sell_fee_cost_ves)), 2)
                eff_fee_matched_ves = eff_sell_fee_ves
            else:
                calc_cogs, calc_matched, calc_uncovered = self._resolve_sell_cost_and_fee_breakdown(order, eff_uid)
                eff_cogs_ves = round(float(cost_of_sales_ves), 2) if cost_of_sales_ves is not None else calc_cogs
                if sell_fee_cost_ves is not None:
                    eff_sell_fee_ves = round(float(sell_fee_cost_ves), 2)
                    eff_fee_matched_ves = eff_sell_fee_ves
                else:
                    eff_fee_matched_ves = calc_matched
                    eff_sell_fee_ves = round(calc_matched + calc_uncovered, 2)
            # N-a-1: los pagos fraccionados subsecuentes no deben duplicar 6.1.01 ni 5.1.02
            if order_already_has_cogs:
                eff_cogs_ves = 0.0
            if order_already_has_binance_fee:
                eff_sell_fee_ves = 0.0
                eff_fee_matched_ves = 0.0
        dt = cast(datetime | None, voucher.voucher_date) or cast(datetime | None, order.created_at) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        lines: list[dict[str, Any]] = []
        provisional_unmatched = next(
            (
                e
                for e in existing_voucher_entries
                if e.order_number is None
                and e.account_code
                in (self.ACCOUNT_UNMATCHED_CREDIT, self.ACCOUNT_UNMATCHED_DEBIT, self.LEGACY_ACCOUNT_UNMATCHED_DEBIT)
            ),
            None,
        )

        if provisional_unmatched is not None:
            # El extracto bancario ya registró el flujo real en 1.1.01 y una cuenta transitoria (2.1.09 / 1.1.09 / 5.2.02).
            # En libro diario append-only reclasificamos esa misma cuenta transitoria sin duplicar 1.1.01.
            already_has_bank_fee = any(e.account_code == self.ACCOUNT_BANK_FEE for e in existing_voucher_entries)
            if trade_type == "BUY":
                unmatched_debit_code = (
                    str(provisional_unmatched.account_code)
                    if str(provisional_unmatched.account_code)
                    in (self.ACCOUNT_UNMATCHED_DEBIT, self.LEGACY_ACCOUNT_UNMATCHED_DEBIT)
                    else self.ACCOUNT_UNMATCHED_DEBIT
                )
                unmatched_debit_name = (
                    "Egresos Bancarios por Conciliar"
                    if unmatched_debit_code == self.ACCOUNT_UNMATCHED_DEBIT
                    else "Gastos / Egresos Bancarios por Conciliar"
                )
                lines.append({
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": buy_inventory_cost,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Conciliación Compra P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                        f"- Ref {voucher.reference_number}"
                    ),
                })
                lines.append({
                    "account_code": unmatched_debit_code,
                    "account_name": unmatched_debit_name,
                    "debit": 0.0,
                    "credit": amount_ves,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Reclasificación débito conciliado con Compra P2P - Orden {order.order_number}"
                    ),
                })
                reclass_diff = round(buy_inventory_cost - amount_ves, 2)
                if reclass_diff > 0.0:
                    lines.append({
                        "account_code": self.ACCOUNT_BANK_FEE,
                        "account_name": "Gastos Financieros - Comisiones Bancarias",
                        "debit": 0.0,
                        "credit": reclass_diff,
                        "reference": str(voucher.reference_number or order.order_number),
                        "description": f"Ajuste por redondeo fiat compra P2P - Orden {order.order_number}",
                    })
                elif reclass_diff < 0.0:
                    lines.append({
                        "account_code": self.ACCOUNT_BANK_FEE,
                        "account_name": "Gastos Financieros - Comisiones Bancarias",
                        "debit": round(abs(reclass_diff), 2),
                        "credit": 0.0,
                        "reference": str(voucher.reference_number or order.order_number),
                        "description": f"Ajuste por redondeo fiat compra P2P - Orden {order.order_number}",
                    })
                if bank_fee > 0.0 and not already_has_bank_fee:
                    lines.append({
                        "account_code": self.ACCOUNT_BANK_FEE,
                        "account_name": "Gastos Financieros - Comisiones Bancarias",
                        "debit": bank_fee,
                        "credit": 0.0,
                        "reference": str(voucher.reference_number),
                        "description": f"Comisión bancaria débito P2P - Ref {voucher.reference_number}",
                    })
                    lines.append({
                        "account_code": self.ACCOUNT_BANCO_VES,
                        "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                        "debit": 0.0,
                        "credit": bank_fee,
                        "reference": str(voucher.reference_number or order.order_number),
                        "description": f"Ajuste comisión bancaria compra P2P - Ref {voucher.reference_number}",
                    })
            else:
                lines.append({
                    "account_code": self.ACCOUNT_UNMATCHED_CREDIT,
                    "account_name": "Pasivos / Créditos Bancarios por Conciliar",
                    "debit": amount_ves,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Reclasificación abono conciliado con Venta P2P - Orden {order.order_number}"
                    ),
                })
                lines.append({
                    "account_code": self.ACCOUNT_REVENUE_P2P,
                    "account_name": "Ingresos Brutos P2P (Ventas USDT)",
                    "debit": 0.0,
                    "credit": amount_ves,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Ingreso venta P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                        f"- Ref {voucher.reference_number}"
                    ),
                })
                if eff_cogs_ves > 0.0:
                    lines.append({
                        "account_code": self.ACCOUNT_COGS_P2P,
                        "account_name": "Costo de Ventas P2P (PEPS)",
                        "debit": eff_cogs_ves,
                        "credit": 0.0,
                        "reference": str(order.order_number),
                        "description": (
                            f"Costo de adquisición PEPS venta P2P ({order.crypto_amount} USDT) - Orden {order.order_number}"
                        ),
                    })
                    lines.append({
                        "account_code": self.ACCOUNT_USDT_ASSET,
                        "account_name": "Activos Criptográficos - USDT",
                        "debit": 0.0,
                        "credit": eff_cogs_ves,
                        "reference": str(order.order_number),
                        "description": (
                            f"Descargo inventario USDT al costo PEPS - Orden {order.order_number}"
                        ),
                    })
        elif trade_type == "BUY":
            # Compra USDT: 1.1.05 se debita por Decimal(str(order.fiat_amount)) exacto (no por
            # unit_price * amount ni por el redondeo del extracto). La contrapartida 1.1.01 registra
            # el egreso bancario real y la diferencia (comisión/redondeo) se reconoce en 5.2.01.
            bank_outflow = round(amount_ves + bank_fee, 2)
            lines.append({
                "account_code": self.ACCOUNT_USDT_ASSET,
                "account_name": "Activos Criptográficos - USDT",
                "debit": buy_inventory_cost,
                "credit": 0.0,
                "reference": str(voucher.reference_number or order.order_number),
                "description": (
                    f"Compra P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                    f"- Ref {voucher.reference_number} - Titular: {voucher.sender_name or 'N/A'}"
                ),
            })

            bank_fee_or_diff = round(bank_outflow - buy_inventory_cost, 2)
            if bank_fee_or_diff > 0.0:
                lines.append({
                    "account_code": self.ACCOUNT_BANK_FEE,
                    "account_name": "Gastos Financieros - Comisiones Bancarias",
                    "debit": bank_fee_or_diff,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number),
                    "description": (
                        f"Comisión bancaria / ajuste de redondeo débito P2P - Ref {voucher.reference_number}"
                    ),
                })
            elif bank_fee_or_diff < 0.0:
                lines.append({
                    "account_code": self.ACCOUNT_BANK_FEE,
                    "account_name": "Gastos Financieros - Comisiones Bancarias",
                    "debit": 0.0,
                    "credit": round(abs(bank_fee_or_diff), 2),
                    "reference": str(voucher.reference_number),
                    "description": (
                        f"Ajuste de redondeo a favor en compra P2P - Ref {voucher.reference_number}"
                    ),
                })

            lines.append({
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                "debit": 0.0,
                "credit": bank_outflow,
                "reference": str(voucher.reference_number or order.order_number),
                "description": (
                    f"Egreso bancario compra P2P - Ref {voucher.reference_number} "
                    f"- Banco: {voucher.bank_name or 'Desconocido'}"
                ),
            })

        else:
            # Venta USDT (BA VEN-NIF N° 12):
            # 1. DEBE 1.1.01 Bancos Nacionales VES / HABER 4.1.01 Ingresos Brutos P2P (precio venta)
            # 2. DEBE 6.1.01 Costo de Ventas P2P / HABER 1.1.05 Inventario USDT (al costo PEPS real)
            # 3. DEBE 5.2.01 / HABER 1.1.01 si existiese comisión bancaria asociada
            # 4. DEBE 5.1.02 / HABER 1.1.05 por retención de comisión Binance P2P al costo histórico
            lines.append({
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                "debit": amount_ves,
                "credit": 0.0,
                "reference": str(voucher.reference_number or order.order_number),
                "description": (
                    f"Ingreso bancario venta P2P - Orden {order.order_number} "
                    f"- Ref {voucher.reference_number} - De: {voucher.sender_name or 'N/A'}"
                ),
            })

            lines.append({
                "account_code": self.ACCOUNT_REVENUE_P2P,
                "account_name": "Ingresos Brutos P2P (Ventas USDT)",
                "debit": 0.0,
                "credit": amount_ves,
                "reference": str(voucher.reference_number or order.order_number),
                "description": (
                    f"Venta P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                    f"- Ref {voucher.reference_number}"
                ),
            })

            if eff_cogs_ves > 0.0:
                lines.append({
                    "account_code": self.ACCOUNT_COGS_P2P,
                    "account_name": "Costo de Ventas P2P (PEPS)",
                    "debit": eff_cogs_ves,
                    "credit": 0.0,
                    "reference": str(order.order_number),
                    "description": (
                        f"Costo de adquisición PEPS venta P2P ({order.crypto_amount} USDT) - Orden {order.order_number}"
                    ),
                })
                lines.append({
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": 0.0,
                    "credit": eff_cogs_ves,
                    "reference": str(order.order_number),
                    "description": (
                        f"Descargo inventario USDT al costo PEPS - Orden {order.order_number}"
                    ),
                })

            if bank_fee > 0.0:
                lines.append({
                    "account_code": self.ACCOUNT_BANK_FEE,
                    "account_name": "Gastos Financieros - Comisiones Bancarias",
                    "debit": bank_fee,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": f"Comisión bancaria en venta P2P - Ref {voucher.reference_number}",
                })
                lines.append({
                    "account_code": self.ACCOUNT_BANCO_VES,
                    "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                    "debit": 0.0,
                    "credit": bank_fee,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": f"Débito comisión bancaria venta P2P - Ref {voucher.reference_number}",
                })

        if trade_type == "SELL" and eff_sell_fee_ves > 0.0:
            raw_fee_crypto = float(getattr(order, "fee_crypto", 0.0) or 0.0)
            sell_fee_is_crypto = raw_fee_crypto > 0.0
            fee_crypto_str = f"{raw_fee_crypto:.4f}" if raw_fee_crypto >= 0.0001 else f"{raw_fee_crypto:.8f}"
            lines.append({
                "account_code": self.ACCOUNT_BINANCE_FEE,
                "account_name": "Gastos Operativos - Comisiones Binance P2P",
                "debit": eff_sell_fee_ves,
                "credit": 0.0,
                "reference": str(order.order_number),
                "description": (
                    f"Comisión Binance P2P ({fee_crypto_str} USDT) - Orden {order.order_number}"
                    if sell_fee_is_crypto
                    else f"Comisión Binance P2P fiat - Orden {order.order_number}"
                ),
            })
            if sell_fee_is_crypto:
                matched_fee_ves = min(eff_sell_fee_ves, max(0.0, round(eff_fee_matched_ves, 2)))
                uncovered_fee_ves = max(0.0, round(eff_sell_fee_ves - matched_fee_ves, 2))
                if matched_fee_ves > 0.0:
                    lines.append({
                        "account_code": self.ACCOUNT_USDT_ASSET,
                        "account_name": "Activos Criptográficos - USDT",
                        "debit": 0.0,
                        "credit": matched_fee_ves,
                        "reference": str(order.order_number),
                        "description": (
                            f"Retención comisión Binance P2P ({fee_crypto_str} USDT) - Orden {order.order_number}"
                        ),
                    })
                if uncovered_fee_ves > 0.0:
                    lines.append({
                        "account_code": self.ACCOUNT_PENDING_CRYPTO_FEE,
                        "account_name": "Pasivo / Costo Comisión Pendiente por Inventario",
                        "debit": 0.0,
                        "credit": uncovered_fee_ves,
                        "reference": str(order.order_number),
                        "description": (
                            f"Comisión Binance P2P pendiente por inventario ({fee_crypto_str} USDT) - Orden {order.order_number}"
                        ),
                    })
            else:
                lines.append({
                    "account_code": self.ACCOUNT_BANCO_VES,
                    "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                    "debit": 0.0,
                    "credit": eff_sell_fee_ves,
                    "reference": str(order.order_number),
                    "description": f"Débito comisión Binance P2P fiat - Orden {order.order_number}",
                })

        created_entries: list[JournalEntry] = []
        eff_uid = (
            self.user_id
            if self.user_id is not None
            else (voucher.user_id if voucher.user_id is not None else order.user_id)
        )
        try:
            for line in lines:
                safe_ref = str(line["reference"])[:50]
                safe_acc_name = str(line["account_name"])[:100]
                entry_hash = self._compute_hash(
                    prev_hash=current_prev_hash,
                    entry_number=entry_number,
                    date_time=dt,
                    account_code=line["account_code"],
                    debit=line["debit"],
                    credit=line["credit"],
                    reference=safe_ref,
                )

                entry = JournalEntry(
                    user_id=eff_uid,
                    entry_number=entry_number,
                    date_time=dt,
                    account_code=line["account_code"],
                    account_name=safe_acc_name,
                    debit=line["debit"],
                    credit=line["credit"],
                    reference=safe_ref,
                    description=line["description"],
                    voucher_id=voucher.id,
                    order_number=order.order_number,
                    prev_hash=current_prev_hash,
                    entry_hash=entry_hash,
                )

                saved = self.journal_repo.create_entry(entry, auto_commit=False)
                created_entries.append(saved)
                current_prev_hash = entry_hash

            if created_entries and auto_commit:
                self.db.commit()
                for saved_e in created_entries:
                    self.db.refresh(saved_e)
        except Exception:
            if auto_commit:
                self.db.rollback()
            raise

        return created_entries

    def record_unmatched_voucher(
        self,
        voucher: BankVoucher,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
    ) -> list[JournalEntry]:
        """Asienta un comprobante no conciliado como partida independiente sin forzar emparejamiento."""
        entry_number = (
            entry_number_override
            if entry_number_override is not None
            else self.journal_repo.get_next_entry_number()
        )
        if prev_hash_override is not None:
            current_prev_hash = prev_hash_override
        else:
            last_entry = self.journal_repo.get_last_entry()
            current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64

        amount_ves = float(voucher.amount_ves)
        bank_fee = float(voucher.bank_fee_ves or 0.0)
        mov_type = str(voucher.movement_type or "DEBIT").upper()
        dt = cast(datetime | None, voucher.voucher_date) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        lines: list[dict[str, Any]] = []

        if mov_type == "DEBIT":
            lines.append({
                "account_code": self.ACCOUNT_UNMATCHED_DEBIT,
                "account_name": "Egresos Bancarios por Conciliar",
                "debit": amount_ves,
                "credit": 0.0,
                "reference": str(voucher.reference_number),
                "description": f"Débito bancario no vinculado - Ref {voucher.reference_number}",
            })
            if bank_fee > 0.0:
                lines.append({
                    "account_code": self.ACCOUNT_BANK_FEE,
                    "account_name": "Gastos Financieros - Comisiones Bancarias",
                    "debit": bank_fee,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number),
                    "description": f"Comisión bancaria débito no conciliado - Ref {voucher.reference_number}",
                })
            lines.append({
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                "debit": 0.0,
                "credit": round(amount_ves + bank_fee, 2),
                "reference": str(voucher.reference_number),
                "description": f"Egreso bancario no vinculado - Ref {voucher.reference_number}",
            })
        else:
            lines.append({
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}",
                "debit": amount_ves,
                "credit": 0.0,
                "reference": str(voucher.reference_number),
                "description": f"Ingreso bancario no vinculado - Ref {voucher.reference_number}",
            })
            lines.append({
                "account_code": self.ACCOUNT_UNMATCHED_CREDIT,
                "account_name": "Pasivos / Ingresos por Identificar",
                "debit": 0.0,
                "credit": amount_ves,
                "reference": str(voucher.reference_number),
                "description": f"Depósito no conciliado P2P - Ref {voucher.reference_number}",
            })

        created: list[JournalEntry] = []
        for line in lines:
            entry_hash = self._compute_hash(
                prev_hash=current_prev_hash,
                entry_number=entry_number,
                date_time=dt,
                account_code=line["account_code"],
                debit=line["debit"],
                credit=line["credit"],
                reference=line["reference"],
            )

            eff_uid: int | None = self.user_id if self.user_id is not None else (int(voucher.user_id) if voucher.user_id is not None else None)
            entry = JournalEntry(
                user_id=eff_uid,
                entry_number=entry_number,
                date_time=dt,
                account_code=line["account_code"],
                account_name=line["account_name"],
                debit=line["debit"],
                credit=line["credit"],
                reference=line["reference"],
                description=line["description"],
                voucher_id=voucher.id,
                prev_hash=current_prev_hash,
                entry_hash=entry_hash,
            )
            saved = self.journal_repo.create_entry(entry, auto_commit=auto_commit)
            created.append(saved)
            current_prev_hash = entry_hash

        return created

    def record_bank_fee_voucher(
        self,
        voucher: BankVoucher,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
    ) -> list[JournalEntry]:
        """Asienta una comisión bancaria deducible (LISLR Art. 27): DEBE 5.2.01 / HABER 1.1.01."""
        fee_amount = round(float(voucher.bank_fee_ves or voucher.amount_ves or 0.0), 2)
        if fee_amount <= 0.0:
            return []

        if voucher.id is not None:
            existing = (
                self.db.query(JournalEntry)
                .filter(
                    JournalEntry.voucher_id == voucher.id,
                    JournalEntry.account_code == self.ACCOUNT_BANK_FEE,
                )
                .all()
            )
            if existing:
                return existing

        entry_number = (
            entry_number_override
            if entry_number_override is not None
            else self.journal_repo.get_next_entry_number()
        )
        if prev_hash_override is not None:
            current_prev_hash = prev_hash_override
        else:
            last_entry = self.journal_repo.get_last_entry()
            current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64
        dt = cast(datetime | None, voucher.voucher_date) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        safe_ref = str(voucher.reference_number or "FEE")[:50]
        concept_txt = str(voucher.concept or "Comisión bancaria")[:180]
        lines: list[dict[str, Any]] = [
            {
                "account_code": self.ACCOUNT_BANK_FEE,
                "account_name": "Gastos Financieros - Comisiones Bancarias",
                "debit": fee_amount,
                "credit": 0.0,
                "reference": safe_ref,
                "description": f"Comisión bancaria deducible ({voucher.bank_name}) - {concept_txt}",
            },
            {
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}"[:100],
                "debit": 0.0,
                "credit": fee_amount,
                "reference": safe_ref,
                "description": f"Débito bancario por comisión ({voucher.bank_name}) - Ref {safe_ref}",
            },
        ]

        created: list[JournalEntry] = []
        _v_uid = getattr(voucher, "user_id", None)
        eff_uid: int | None = self.user_id if self.user_id is not None else (int(_v_uid) if _v_uid is not None else None)
        for line in lines:
            entry_hash = self._compute_hash(
                prev_hash=current_prev_hash,
                entry_number=entry_number,
                date_time=dt,
                account_code=line["account_code"],
                debit=line["debit"],
                credit=line["credit"],
                reference=line["reference"],
            )
            entry = JournalEntry(
                user_id=eff_uid,
                entry_number=entry_number,
                date_time=dt,
                account_code=line["account_code"],
                account_name=str(line["account_name"])[:100],
                debit=line["debit"],
                credit=line["credit"],
                reference=safe_ref,
                description=line["description"],
                voucher_id=voucher.id,
                prev_hash=current_prev_hash,
                entry_hash=entry_hash,
            )
            saved = self.journal_repo.create_entry(entry, auto_commit=auto_commit)
            created.append(saved)
            current_prev_hash = entry_hash

        return created

    def record_non_deductible_penalty_voucher(
        self,
        voucher: BankVoucher,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
    ) -> list[JournalEntry]:
        """Asienta una multa o sanción no deducible (Art. 27 LISLR): DEBE 5.2.05 (+ 5.2.01 comisión) / HABER 1.1.01."""
        penalty_amt = round(float(voucher.amount_ves or 0.0), 2)
        bank_fee = round(max(0.0, float(voucher.bank_fee_ves or 0.0)), 2)
        total_out = round(penalty_amt + bank_fee, 2)
        if penalty_amt <= 0.0:
            return []

        if voucher.id is not None:
            existing = (
                self.db.query(JournalEntry)
                .filter(
                    JournalEntry.voucher_id == voucher.id,
                    JournalEntry.account_code == self.ACCOUNT_NON_DEDUCTIBLE_PENALTY,
                )
                .all()
            )
            if existing:
                return existing

        entry_number = (
            entry_number_override
            if entry_number_override is not None
            else self.journal_repo.get_next_entry_number()
        )
        if prev_hash_override is not None:
            current_prev_hash = prev_hash_override
        else:
            last_entry = self.journal_repo.get_last_entry()
            current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64
        dt = cast(datetime | None, voucher.voucher_date) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        safe_ref = str(voucher.reference_number or "MULTA")[:50]
        concept_txt = str(voucher.concept or "Multa o sanción fiscal no deducible (Art. 27 LISLR)")[:180]
        lines: list[dict[str, Any]] = [
            {
                "account_code": self.ACCOUNT_NON_DEDUCTIBLE_PENALTY,
                "account_name": "Multas y Sanciones Fiscales No Deducibles (Art. 27)",
                "debit": penalty_amt,
                "credit": 0.0,
                "reference": safe_ref,
                "description": f"Multa/sanción no deducible ({voucher.bank_name}) - {concept_txt}",
            }
        ]
        if bank_fee > 0.0:
            lines.append(
                {
                    "account_code": self.ACCOUNT_BANK_FEE,
                    "account_name": "Gastos Financieros - Comisiones Bancarias",
                    "debit": bank_fee,
                    "credit": 0.0,
                    "reference": safe_ref,
                    "description": f"Comisión bancaria por pago de multa ({voucher.bank_name}) - Ref {safe_ref}",
                }
            )
        lines.append(
            {
                "account_code": self.ACCOUNT_BANCO_VES,
                "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}"[:100],
                "debit": 0.0,
                "credit": total_out,
                "reference": safe_ref,
                "description": f"Egreso bancario por multa/sanción ({voucher.bank_name}) - Ref {safe_ref}",
            }
        )
        _v_uid = getattr(voucher, "user_id", None)
        eff_uid: int | None = self.user_id if self.user_id is not None else (int(_v_uid) if _v_uid is not None else None)
        return self._append_journal_lines(
            lines,
            dt,
            safe_ref,
            eff_uid=eff_uid,
            voucher_id=cast(int | None, voucher.id),
            entry_number=entry_number,
            prev_hash=current_prev_hash,
            auto_commit=auto_commit,
        )

    def record_capital_transfer_voucher(
        self,
        voucher: BankVoucher,
        *,
        auto_commit: bool = True,
        entry_number_override: int | None = None,
        prev_hash_override: str | None = None,
    ) -> list[JournalEntry]:
        """Asienta un traspaso o aporte de capital propio sin afectar ingresos gravables ni costo P2P."""
        amount_ves = round(float(voucher.amount_ves or 0.0), 2)
        if amount_ves <= 0.0:
            return []

        if voucher.id is not None:
            existing = (
                self.db.query(JournalEntry)
                .filter(JournalEntry.voucher_id == voucher.id)
                .all()
            )
            if existing:
                return existing

        entry_number = (
            entry_number_override
            if entry_number_override is not None
            else self.journal_repo.get_next_entry_number()
        )
        if prev_hash_override is not None:
            current_prev_hash = prev_hash_override
        else:
            last_entry = self.journal_repo.get_last_entry()
            current_prev_hash = str(last_entry.entry_hash) if last_entry else "0" * 64
        dt = cast(datetime | None, voucher.voucher_date) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        mov_type = str(voucher.movement_type or "CREDIT").upper()
        safe_ref = str(voucher.reference_number or "TRASPASO")[:50]
        _v_uid = getattr(voucher, "user_id", None)
        eff_uid: int | None = self.user_id if self.user_id is not None else (int(_v_uid) if _v_uid is not None else None)
        capital_acc_name = self._resolve_capital_account_name(eff_uid)
        lines: list[dict[str, Any]]
        if mov_type == "CREDIT":
            lines = [
                {
                    "account_code": self.ACCOUNT_BANCO_VES,
                    "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}"[:100],
                    "debit": amount_ves,
                    "credit": 0.0,
                    "description": f"Traspaso / aporte de capital propio - Ref {safe_ref}",
                },
                {
                    "account_code": "3.1.01",
                    "account_name": capital_acc_name,
                    "debit": 0.0,
                    "credit": amount_ves,
                    "description": f"Contrapartida capital propio (no gravable P2P) - Ref {safe_ref}",
                },
            ]
        else:
            lines = [
                {
                    "account_code": "3.1.01",
                    "account_name": capital_acc_name,
                    "debit": amount_ves,
                    "credit": 0.0,
                    "description": f"Retiro / traspaso entre cuentas propias - Ref {safe_ref}",
                },
                {
                    "account_code": self.ACCOUNT_BANCO_VES,
                    "account_name": f"Banco Nacional VES - {voucher.bank_name or 'Comercial'}"[:100],
                    "debit": 0.0,
                    "credit": amount_ves,
                    "description": f"Egreso bancario por traspaso propio - Ref {safe_ref}",
                },
            ]

        created: list[JournalEntry] = []
        for line in lines:
            entry_hash = self._compute_hash(
                prev_hash=current_prev_hash,
                entry_number=entry_number,
                date_time=dt,
                account_code=line["account_code"],
                debit=float(line["debit"]),
                credit=float(line["credit"]),
                reference=safe_ref,
            )
            entry = JournalEntry(
                user_id=eff_uid,
                entry_number=entry_number,
                date_time=dt,
                account_code=str(line["account_code"]),
                account_name=str(line["account_name"])[:100],
                debit=float(line["debit"]),
                credit=float(line["credit"]),
                reference=safe_ref,
                description=str(line["description"]),
                voucher_id=voucher.id,
                prev_hash=current_prev_hash,
                entry_hash=entry_hash,
            )
            saved = self.journal_repo.create_entry(entry, auto_commit=auto_commit)
            created.append(saved)
            current_prev_hash = entry_hash

        return created

    @staticmethod
    def _period_window(
        year: int,
        month: int,
        cutoff_start_date: date | None = None,
    ) -> tuple[datetime, datetime]:
        """Retorna límites (start_date, end_date) en UTC (naive) correspondientes al mes en Hora Legal de Venezuela (VET = UTC-4)."""
        days_in_month = calendar.monthrange(year, month)[1]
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
            datetime(year, month, days_in_month, 23, 59, 59, 999999, tzinfo=vet_tz)
            .astimezone(UTC)
            .replace(tzinfo=None)
        )
        return start_dt, end_dt

    def calculate_ledger_for_account(
        self,
        account_code: str,
        year: int,
        month: int,
        initial_balance: float = 0.0,
        cutoff_start_date: date | None = None,
    ) -> LedgerSummary:
        """Consolida el Libro Mayor para una cuenta contable específica en el mes solicitado."""
        start_date, end_date = self._period_window(year, month, cutoff_start_date)

        entries = self.journal_repo.list_entries(
            start_date=start_date,
            end_date=end_date,
            account_code=account_code,
        )

        total_debit = sum(float(e.debit) for e in entries)
        total_credit = sum(float(e.credit) for e in entries)

        # Regla contable: Activos (1.) y Egresos/Gastos (5., 6.) aumentan por el Debe y disminuyen por el Haber
        # Pasivos (2.), Patrimonio (3.) e Ingresos (4.) aumentan por el Haber y disminuyen por el Debe
        if account_code.startswith(("1.", "5.", "6.")):
            final_balance = initial_balance + total_debit - total_credit
        else:
            final_balance = initial_balance + total_credit - total_debit

        capital_name = self._resolve_capital_account_name(self.user_id)
        default_names = {
            self.ACCOUNT_BANCO_VES: "Bancos Nacionales (VES)",
            self.ACCOUNT_USDT_ASSET: "Activos Criptográficos - USDT",
            self.ACCOUNT_REVENUE_P2P: "Ingresos Brutos P2P (Ventas USDT)",
            self.ACCOUNT_BANK_FEE: "Gastos Financieros - Comisiones Bancarias",
            self.ACCOUNT_BINANCE_FEE: "Gastos Operativos - Comisiones Binance P2P",
            self.ACCOUNT_UNMATCHED_DEBIT: "Egresos Bancarios por Conciliar",
            self.LEGACY_ACCOUNT_UNMATCHED_DEBIT: "Gastos / Egresos Bancarios por Conciliar",
            self.ACCOUNT_UNMATCHED_CREDIT: "Pasivos / Créditos Bancarios por Conciliar",
            self.ACCOUNT_COGS_P2P: "Costo de Ventas P2P (PEPS)",
            "3.1.01": capital_name,
            "3.1.02": "Cuenta Personal / Retiros del Dueño",
            "5.2.03": "Gastos Operativos del Negocio (Cripto)",
            "5.2.04": "Pagos a Terceros en Divisas / Cripto",
            "5.2.05": "Multas y Sanciones Fiscales No Deducibles (Art. 27)",
        }
        if account_code == self.ACCOUNT_BANCO_VES:
            account_name = "Bancos Nacionales (VES)"
        elif account_code == "3.1.01":
            account_name = capital_name
        elif account_code == self.ACCOUNT_UNMATCHED_DEBIT:
            account_name = "Egresos Bancarios por Conciliar"
        else:
            account_name = (
                str(entries[0].account_name)
                if entries
                else default_names.get(account_code, f"Cuenta {account_code}")
            )

        return LedgerSummary(
            account_code=account_code,
            account_name=account_name,
            year=year,
            month=month,
            initial_balance=round(initial_balance, 2),
            total_debit=round(total_debit, 2),
            total_credit=round(total_credit, 2),
            final_balance=round(final_balance, 2),
            entries_count=len(entries),
        )

    def get_monthly_ledger_report(
        self,
        year: int,
        month: int,
        initial_balances: dict[str, float] | None = None,
        cutoff_start_date: date | None = None,
    ) -> list[LedgerSummary]:
        """Genera el reporte consolidado de Libro Mayor para cuentas base y cualquier cuenta activa del período."""
        balances = initial_balances or {}
        core_accounts = [
            (self.ACCOUNT_BANCO_VES, "Bancos Nacionales (VES)"),
            (self.ACCOUNT_USDT_ASSET, "Activos Criptográficos - USDT"),
            (self.ACCOUNT_BANK_FEE, "Gastos Financieros - Comisiones Bancarias"),
            (self.ACCOUNT_BINANCE_FEE, "Gastos Operativos - Comisiones Binance P2P"),
        ]
        core_codes = [c for c, _ in core_accounts]

        start_date, end_date = self._period_window(year, month, cutoff_start_date)
        active_q: Any = self.db.query(JournalEntry.account_code).filter(
            cast(Any, JournalEntry.date_time) >= start_date,
            cast(Any, JournalEntry.date_time) <= end_date,
        )
        active_rows = _apply_user_scope(self.db, active_q, JournalEntry, self.user_id).distinct().all()
        extra_codes = sorted(
            {
                str(row[0]).strip()
                for row in active_rows
                if row and row[0] and str(row[0]).strip() not in core_codes
            }
        )

        summaries: list[LedgerSummary] = []
        for code in [*core_codes, *extra_codes]:
            init_bal = balances.get(code, 0.0)
            summary = self.calculate_ledger_for_account(
                account_code=code,
                year=year,
                month=month,
                initial_balance=init_bal,
                cutoff_start_date=cutoff_start_date,
            )
            summaries.append(summary)

        return summaries

    def get_live_theoretical_balance(
        self,
        year: int,
        month: int,
        initial_balances: dict[str, Any] | None = None,
        cutoff_start_date: date | None = None,
    ) -> LiveBalanceSummary:
        """Calcula el saldo teórico en tiempo real (Inflow - Outflow) desglosado por banco y USDT."""
        cfg = initial_balances or {}
        init_usdt = float(cfg.get("crypto_usdt", 0.0))
        explicit_banks_cfg: dict[str, float] = dict(cfg.get("banks") or {})
        has_explicit_banks = bool(explicit_banks_cfg)
        banks_cfg: dict[str, float] = dict(explicit_banks_cfg)

        # Si el usuario solo colocó un saldo general en bolívares sin desglose
        if not banks_cfg and "total_ves" in cfg:
            banks_cfg = {"Banco Principal": float(cfg["total_ves"])}
        elif not banks_cfg and "1.1.01" in cfg:
            banks_cfg = {"Banco Principal": float(cfg["1.1.01"])}

        start_date, end_date = self._period_window(year, month, cutoff_start_date)

        # 1. Movimientos Cripto (USDT) desde órdenes completadas aisladas por usuario
        orders_q = self.db.query(Order).filter(
            Order.order_status == "COMPLETED",
            Order.created_at.between(start_date, end_date),
        )
        orders = _apply_user_scope(self.db, orders_q, Order, self.user_id).all()

        inflow_usdt = 0.0
        outflow_usdt = 0.0
        p2p_crypto_fees = 0.0
        asset_balances: dict[str, float] = {"USDT": init_usdt}
        for o in orders:
            o_asset = str(getattr(o, "asset", "USDT") or "USDT").strip().upper() or "USDT"
            t_type = getattr(o, "trade_type", getattr(o, "order_type", ""))
            c_amount = float(getattr(o, "crypto_amount", getattr(o, "amount_crypto", 0.0)))
            f_crypto = float(getattr(o, "fee_crypto", 0.0) or 0.0)
            if t_type == "BUY":
                asset_balances[o_asset] = asset_balances.get(o_asset, 0.0) + max(0.0, c_amount - f_crypto)
            elif t_type == "SELL":
                asset_balances[o_asset] = asset_balances.get(o_asset, 0.0) - c_amount - f_crypto
            if o_asset != "USDT":
                continue
            p2p_crypto_fees += f_crypto
            if t_type == "BUY":
                inflow_usdt += c_amount
            elif t_type == "SELL":
                outflow_usdt += c_amount

        # 1b. Movimientos Cripto no-P2P (Binance Pay / Binance ID / Depósitos / Retiros / Convert)
        wm_q = self.db.query(WalletMovement).filter(
            WalletMovement.timestamp.between(start_date, end_date),
        )
        wm_rows = _apply_user_scope(self.db, wm_q, WalletMovement, self.user_id).all()
        other_inflow_usdt = 0.0
        other_outflow_usdt = 0.0
        for m in wm_rows:
            if str(m.status or "").upper() not in ("COMPLETED", "SUCCESS"):
                continue
            if is_wallet_movement_pending(m) or is_non_p2p_convert_deposit(m):
                continue
            m_asset = str(m.asset or "").strip().upper() or "USDT"
            m_type = str(m.movement_type or "").upper()
            amt = float(m.amount or 0.0)
            fee_amt = float(m.fee or 0.0)
            if m_type == "DEPOSIT":
                asset_balances[m_asset] = asset_balances.get(m_asset, 0.0) + amt
            elif m_type == "WITHDRAWAL":
                asset_balances[m_asset] = asset_balances.get(m_asset, 0.0) - (amt + fee_amt)
            if m_asset != "USDT":
                continue
            if m_type == "DEPOSIT":
                other_inflow_usdt += amt
            elif m_type == "WITHDRAWAL":
                other_outflow_usdt += amt + fee_amt

        crypto_balances_clean = {
            k: round(v, 6)
            for k, v in sorted(asset_balances.items())
            if abs(v) > 1e-8 or k == "USDT"
        }

        theoretical_usdt = round(
            init_usdt + inflow_usdt + other_inflow_usdt - outflow_usdt - other_outflow_usdt - p2p_crypto_fees,
            2,
        )

        # 2. Movimientos Fiat (VES) por banco desde el Libro Diario
        bank_stats: dict[str, dict[str, float]] = {}
        for b_name, b_init in banks_cfg.items():
            bank_stats[b_name] = {
                "initial": float(b_init),
                "inflows": 0.0,
                "outflows": 0.0,
            }

        entries = self.journal_repo.list_entries(
            start_date=start_date,
            end_date=end_date,
            account_code=self.ACCOUNT_BANCO_VES,
        )

        for e in entries:
            matched_bank: str | None = None
            desc = (e.description or "").lower()
            acc_name = str(e.account_name or "")
            acc_lower = acc_name.lower()
            extracted_bank = ""
            if " - " in acc_name:
                extracted_bank = acc_name.split(" - ", 1)[1].strip()

            from src.core.spread_monitor import SpreadMonitor

            for b_name in bank_stats:
                if b_name == "Banco Principal" and not has_explicit_banks:
                    continue
                if (
                    b_name.lower() in desc
                    or b_name.lower() in acc_lower
                    or (extracted_bank and SpreadMonitor.bank_matches_user_bank(extracted_bank, b_name))
                ):
                    matched_bank = b_name
                    break

            if not matched_bank:
                if extracted_bank and extracted_bank.lower() not in (
                    "comercial",
                    "desconocido",
                    "pago móvil",
                    "pago movil",
                ):
                    matched_bank = SpreadMonitor.canonical_user_bank_name(extracted_bank) or extracted_bank
                elif has_explicit_banks and len(explicit_banks_cfg) == 1:
                    matched_bank = next(iter(explicit_banks_cfg.keys()))
                elif not has_explicit_banks and "Banco Principal" in bank_stats:
                    matched_bank = "Banco Principal"
                else:
                    matched_bank = "Otros / No Especificado"

                if matched_bank not in bank_stats:
                    bank_stats[matched_bank] = {"initial": 0.0, "inflows": 0.0, "outflows": 0.0}

            # En cuenta de Activo (1.1.01): Debe = Entrada de dinero (Venta P2P recibida)
            # Haber = Salida de dinero (Pago de Compra P2P)
            bank_stats[matched_bank]["inflows"] += float(e.debit)
            bank_stats[matched_bank]["outflows"] += float(e.credit)

        bank_items: list[BankBalanceItem] = []
        tot_init_ves = 0.0
        tot_inflows_ves = 0.0
        tot_outflows_ves = 0.0

        for b_name, stats in bank_stats.items():
            b_theo = round(stats["initial"] + stats["inflows"] - stats["outflows"], 2)
            bank_items.append(
                BankBalanceItem(
                    bank_name=b_name,
                    initial_ves=round(stats["initial"], 2),
                    inflows_ves=round(stats["inflows"], 2),
                    outflows_ves=round(stats["outflows"], 2),
                    theoretical_ves=b_theo,
                )
            )
            tot_init_ves += round(stats["initial"], 2)
            tot_inflows_ves += round(stats["inflows"], 2)
            tot_outflows_ves += round(stats["outflows"], 2)

        tot_init_ves = round(tot_init_ves, 2)
        tot_inflows_ves = round(tot_inflows_ves, 2)
        tot_outflows_ves = round(tot_outflows_ves, 2)
        tot_theo_ves = round(sum(item.theoretical_ves for item in bank_items), 2)

        return LiveBalanceSummary(
            year=year,
            month=month,
            initial_usdt=round(init_usdt, 2),
            inflow_usdt=round(inflow_usdt, 2),
            outflow_usdt=round(outflow_usdt, 2),
            theoretical_usdt=theoretical_usdt,
            total_initial_ves=round(tot_init_ves, 2),
            total_inflows_ves=round(tot_inflows_ves, 2),
            total_outflows_ves=round(tot_outflows_ves, 2),
            total_theoretical_ves=tot_theo_ves,
            bank_breakdown=bank_items,
            other_inflow_usdt=round(other_inflow_usdt, 2),
            other_outflow_usdt=round(other_outflow_usdt, 2),
            p2p_fee_usdt=round(p2p_crypto_fees, 4),
            crypto_balances_by_asset=crypto_balances_clean,
        )
