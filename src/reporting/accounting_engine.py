"""Motor Contable Formal de Partida Doble: Libro Diario y Libro Mayor (SPEC-017).

Implementa la generación de asientos contables cronológicos con hash encadenado SHA-256
(prev_hash -> entry_hash) garantizando inmutabilidad y la ecuación contable (Total Debe = Total Haber),
así como la consolidación mensual del Libro Mayor con saldos iniciales y finales.
"""

import calendar
import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, cast

from sqlalchemy.orm import Session

from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    JournalEntry,
    Order,
    WalletMovement,
)
from src.data.repositories import JournalEntryRepository, _apply_user_scope
from src.reporting.tax_engine import FIFOCostMethod, TaxLot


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



class AccountingEngine:
    """Motor contable de partida doble e inmutabilidad con SHA-256."""

    ACCOUNT_BANCO_VES = "1.1.01"
    ACCOUNT_USDT_ASSET = "1.1.05"
    ACCOUNT_REVENUE_P2P = "4.1.01"
    ACCOUNT_BANK_FEE = "5.2.01"
    ACCOUNT_BINANCE_FEE = "5.1.02"
    ACCOUNT_UNMATCHED_DEBIT = "5.2.02"
    ACCOUNT_UNMATCHED_CREDIT = "2.1.09"
    ACCOUNT_COGS_P2P = "6.1.01"

    def __init__(self, db: Session, user_id: int | None = None):
        self.db = db
        self.user_id = user_id
        self.journal_repo = JournalEntryRepository(db, user_id=user_id)

    def _resolve_sell_cost_and_fee(self, order: Order, eff_uid: int | None) -> tuple[float, float]:
        """Calcula el Costo de Ventas PEPS (6.1.01) y costo de comisión USDT (5.1.02) para una orden SELL."""
        vet_tz = timezone(timedelta(hours=-4))
        raw_dt = cast(datetime | None, order.created_at) or datetime.now(UTC)
        aware_dt = raw_dt.replace(tzinfo=UTC) if raw_dt.tzinfo is None else raw_dt
        dt_vet = aware_dt.astimezone(vet_tz)
        period_str = f"{dt_vet.year:04d}-{dt_vet.month:02d}"

        cfg_q = self.db.query(AccountingPeriodBalance).filter(AccountingPeriodBalance.period == period_str)
        if eff_uid is not None:
            cfg_q = cfg_q.filter(AccountingPeriodBalance.user_id == eff_uid)
        cfg_row = cfg_q.first()

        initial_lots: list[TaxLot] = []
        period_start_utc: datetime | None = None
        if cfg_row is not None:
            cutoff_date = cast(date | None, cfg_row.cutoff_start_date)
            period_start_utc, _ = self._period_window(dt_vet.year, dt_vet.month, cutoff_date)
            init_u = float(cfg_row.initial_usdt or 0.0)
            init_cost = float(cfg_row.initial_usdt_cost_ves or 0.0)
            cfg_bcv = float(getattr(cfg_row, "bcv_day1_rate", 0.0) or 0.0)
            order_bcv = float(getattr(order, "bcv_rate", 0.0) or 0.0)
            eff_bcv = cfg_bcv if cfg_bcv > 0.0 else order_bcv
            if init_cost <= 0.0 and init_u > 0.0 and eff_bcv > 0.0:
                init_cost = round(init_u * eff_bcv, 2)
            if init_u > 0.0:
                initial_lots.append(
                    TaxLot(
                        crypto_amount=init_u,
                        total_cost_fiat=init_cost,
                        unit_cost_fiat=(init_cost / init_u) if init_u > 0.0 else 0.0,
                    )
                )

        order_naive_utc = aware_dt.astimezone(UTC).replace(tzinfo=None)
        orders_q = self.db.query(Order).filter(
            Order.order_status == "COMPLETED",
            Order.asset == "USDT",
            cast(Any, Order.created_at) <= order_naive_utc,
        )
        if period_start_utc is not None:
            orders_q = orders_q.filter(cast(Any, Order.created_at) >= period_start_utc)
        orders_q = _apply_user_scope(self.db, orders_q, Order, eff_uid)
        orders_list = list(orders_q.order_by(Order.created_at.asc(), Order.id.asc()).all())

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

        fifo = FIFOCostMethod(initial_inventory=initial_lots)
        results = fifo.process_orders(orders_list)
        for res in results:
            if res.order_number == target_num:
                return round(float(res.acquisition_cost_fiat), 2), round(float(res.fee_fiat), 2)

        raw_fee = round(float(getattr(order, "fee_fiat", 0.0) or 0.0), 2)
        if raw_fee <= 0.0:
            fc = float(getattr(order, "fee_crypto", 0.0) or 0.0)
            up = float(getattr(order, "unit_price", 0.0) or 0.0)
            if fc > 0.0 and up > 0.0:
                raw_fee = round(fc * up, 2)
        return 0.0, raw_fee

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
                    return already_linked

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
        eff_cogs_ves = 0.0
        eff_sell_fee_ves = 0.0
        if trade_type == "SELL":
            if cost_of_sales_ves is not None and sell_fee_cost_ves is not None:
                eff_cogs_ves = round(max(0.0, float(cost_of_sales_ves)), 2)
                eff_sell_fee_ves = round(max(0.0, float(sell_fee_cost_ves)), 2)
            else:
                calc_cogs, calc_fee = self._resolve_sell_cost_and_fee(order, eff_uid)
                eff_cogs_ves = round(float(cost_of_sales_ves), 2) if cost_of_sales_ves is not None else calc_cogs
                eff_sell_fee_ves = round(float(sell_fee_cost_ves), 2) if sell_fee_cost_ves is not None else calc_fee
        dt = cast(datetime | None, voucher.voucher_date) or cast(datetime | None, order.created_at) or datetime.now(UTC)
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC).replace(tzinfo=None)

        lines: list[dict[str, Any]] = []
        has_provisional_unmatched = any(
            e.order_number is None
            and e.account_code in (self.ACCOUNT_UNMATCHED_CREDIT, self.ACCOUNT_UNMATCHED_DEBIT)
            for e in existing_voucher_entries
        )

        if has_provisional_unmatched:
            # El extracto bancario ya registró el flujo real en 1.1.01 y una cuenta transitoria (2.1.09 / 5.2.02).
            # En libro diario append-only reclasificamos la cuenta transitoria sin duplicar 1.1.01.
            already_has_bank_fee = any(e.account_code == self.ACCOUNT_BANK_FEE for e in existing_voucher_entries)
            if trade_type == "BUY":
                lines.append({
                    "account_code": self.ACCOUNT_USDT_ASSET,
                    "account_name": "Activos Criptográficos - USDT",
                    "debit": amount_ves,
                    "credit": 0.0,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Conciliación Compra P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                        f"- Ref {voucher.reference_number}"
                    ),
                })
                lines.append({
                    "account_code": self.ACCOUNT_UNMATCHED_DEBIT,
                    "account_name": "Gastos / Egresos Bancarios por Conciliar",
                    "debit": 0.0,
                    "credit": amount_ves,
                    "reference": str(voucher.reference_number or order.order_number),
                    "description": (
                        f"Reclasificación débito conciliado con Compra P2P - Orden {order.order_number}"
                    ),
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
            # Compra USDT: el costo total pagado por el banco (amount_ves) ingresa al inventario 1.1.05
            # por los USDT netos recibidos (crypto - fee_crypto). La comisión bancaria va a 5.2.01.
            lines.append({
                "account_code": self.ACCOUNT_USDT_ASSET,
                "account_name": "Activos Criptográficos - USDT",
                "debit": amount_ves,
                "credit": 0.0,
                "reference": str(voucher.reference_number or order.order_number),
                "description": (
                    f"Compra P2P {order.crypto_amount} USDT - Orden {order.order_number} "
                    f"- Ref {voucher.reference_number} - Titular: {voucher.sender_name or 'N/A'}"
                ),
            })

            if bank_fee > 0.0:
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
                "credit": round(amount_ves + bank_fee, 2),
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
            fee_crypto_note = round(float(getattr(order, "fee_crypto", 0.0) or 0.0), 4)
            lines.append({
                "account_code": self.ACCOUNT_BINANCE_FEE,
                "account_name": "Gastos Operativos - Comisiones Binance P2P",
                "debit": eff_sell_fee_ves,
                "credit": 0.0,
                "reference": str(order.order_number),
                "description": (
                    f"Comisión Binance P2P ({fee_crypto_note:.4f} USDT) - Orden {order.order_number}"
                ),
            })
            lines.append({
                "account_code": self.ACCOUNT_USDT_ASSET,
                "account_name": "Activos Criptográficos - USDT",
                "debit": 0.0,
                "credit": eff_sell_fee_ves,
                "reference": str(order.order_number),
                "description": (
                    f"Retención comisión Binance P2P ({fee_crypto_note:.4f} USDT) - Orden {order.order_number}"
                ),
            })

        created_entries: list[JournalEntry] = []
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

            eff_uid = (
                self.user_id
                if self.user_id is not None
                else (voucher.user_id if voucher.user_id is not None else order.user_id)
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

            saved = self.journal_repo.create_entry(entry, auto_commit=auto_commit)
            created_entries.append(saved)
            current_prev_hash = entry_hash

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
                "account_name": "Egresos Bancarios por Identificar / Partida no Conciliada",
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

            eff_uid = self.user_id if self.user_id is not None else voucher.user_id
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
        eff_uid = self.user_id if self.user_id is not None else voucher.user_id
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
                    "account_name": "Capital Social / Aportes del Comerciante",
                    "debit": 0.0,
                    "credit": amount_ves,
                    "description": f"Contrapartida capital propio (no gravable P2P) - Ref {safe_ref}",
                },
            ]
        else:
            lines = [
                {
                    "account_code": "3.1.01",
                    "account_name": "Capital Social / Retiros y Traspasos Propios",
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
        eff_uid = self.user_id if self.user_id is not None else voucher.user_id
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

        default_names = {
            self.ACCOUNT_BANCO_VES: "Banco Nacional VES",
            self.ACCOUNT_USDT_ASSET: "Activos Criptográficos - USDT",
            self.ACCOUNT_REVENUE_P2P: "Ingresos Brutos P2P (Ventas USDT)",
            self.ACCOUNT_BANK_FEE: "Gastos Financieros - Comisiones Bancarias",
            self.ACCOUNT_BINANCE_FEE: "Gastos Operativos - Comisiones Binance P2P",
            self.ACCOUNT_UNMATCHED_DEBIT: "Gastos / Egresos Bancarios por Conciliar",
            self.ACCOUNT_UNMATCHED_CREDIT: "Pasivos / Créditos Bancarios por Conciliar",
            self.ACCOUNT_COGS_P2P: "Costo de Ventas P2P (PEPS)",
            "3.1.01": "Capital Social / Aportes y Traspasos",
        }
        account_name: str = (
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
            (self.ACCOUNT_BANCO_VES, "Banco Nacional VES"),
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
        for o in orders:
            if str(getattr(o, "asset", "USDT") or "USDT").upper() != "USDT":
                continue
            t_type = getattr(o, "trade_type", getattr(o, "order_type", ""))
            c_amount = float(getattr(o, "crypto_amount", getattr(o, "amount_crypto", 0.0)))
            f_crypto = float(getattr(o, "fee_crypto", 0.0) or 0.0)
            p2p_crypto_fees += f_crypto
            if t_type == "BUY":
                inflow_usdt += c_amount
            elif t_type == "SELL":
                outflow_usdt += c_amount

        # 1b. Movimientos Cripto no-P2P (Binance Pay / Binance ID / Depósitos / Retiros)
        wm_q = self.db.query(WalletMovement).filter(
            WalletMovement.timestamp.between(start_date, end_date),
        )
        wm_rows = _apply_user_scope(self.db, wm_q, WalletMovement, self.user_id).all()
        other_inflow_usdt = 0.0
        other_outflow_usdt = 0.0
        for m in wm_rows:
            if str(m.asset or "").upper() != "USDT":
                continue
            if str(m.status or "").upper() not in ("COMPLETED", "SUCCESS"):
                continue
            m_type = str(m.movement_type or "").upper()
            amt = float(m.amount or 0.0)
            fee_amt = float(m.fee or 0.0)
            if m_type == "DEPOSIT":
                other_inflow_usdt += amt
            elif m_type == "WITHDRAWAL":
                other_outflow_usdt += amt + fee_amt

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
            tot_init_ves += stats["initial"]
            tot_inflows_ves += stats["inflows"]
            tot_outflows_ves += stats["outflows"]

        tot_theo_ves = round(tot_init_ves + tot_inflows_ves - tot_outflows_ves, 2)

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
        )

