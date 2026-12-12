"""Auditoría Fiscal y Contable Completa: Prueba de Oro, 4 Escenarios de Estrés y Verificación de 5 Riesgos + 3 Inconsistencias.

Verifica de extremo a extremo la exactitud al céntimo en:
- tax_engine.py (FIFO / Costo Promedio + depósitos/retiros no-P2P)
- fiscal_reconciler.py (6 piezas, comisiones conciliadas, filtros /orders y detección de desacople Ledger)
- accounting_engine.py (partida doble 1.1.01, 1.1.05, 4.1.01, 6.1.01, 5.1.02, 5.2.01, 3.1.01 y cadena SHA-256)
- islr_calculator.py (SENIAT LISLR, frontera horaria VET UTC-4, SPE Q1/Q2 PN vs PJ, margen < 1% e IGTF 3%)
- statement_importer.py (anti-doble-comisión OCR + PDF/CSV y traspaso propio)
- excel_reporter.py (Estado de Resultados, Kardex, Balance General VEN-NIF 12 sin parche 3.2.02 y SENIAT)
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.core.spread_monitor import SpreadMonitor
from src.data.database import Base
from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    Order,
    User,
    WalletMovement,
)
from src.data.repositories import OrderRepository
from src.integrations.statement_importer import BankStatementImporter, StatementCommitRow
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.excel_reporter import ExcelReporter
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.islr_calculator import compute_spe_biweekly_metrics
from src.reporting.tax_engine import FIFOCostMethod
from tests.e2e.test_user_simulation_audit import _request

VET_TZ = timezone(timedelta(hours=-4))
REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def _create_user(db, *, username: str = "audit_gold", tax_id: str = "J-50012345-9") -> User:
    user = User(
        username=username,
        email=f"{username}@audit.local",
        password_hash="hash",
        role="TRADER",
        is_active=True,
        tax_id=tax_id,
        full_name="Comercializadora Prueba de Oro C.A.",
        preferred_banks_json='["Mercantil"]',
        bank_balances_json='{"Mercantil": 150000.0}',
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# =============================================================================
# 1. PRUEBA DE ORO AL CÉNTIMO
# =============================================================================


def test_prueba_de_oro_exact_centavo_parity(db, tmp_path) -> None:
    """Certifica los 11 indicadores exactos de la Prueba de Oro entre Ledger, Fiscal, /orders, SPE y Excel."""
    user = _create_user(db, username="gold_merchant", tax_id="J-50012345-9")
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-10",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Mercantil": 150000.0}',
        )
    )
    db.commit()

    # Día 5 Q1 (12:00 VET = 16:00 UTC): Compra 100.00 USDT @ 1,000.00, fee Binance 0.25 USDT, Pago Móvil 300.00 Bs
    buy_dt = datetime(2026, 10, 5, 16, 0)
    # Día 10 Q1 (12:00 VET = 16:00 UTC): Venta 99.50 USDT @ 1,100.00, fee Binance 0.25 USDT, banco 0.00 Bs
    sell_dt = datetime(2026, 10, 10, 16, 0)

    o_buy = Order(
        user_id=user.id,
        order_number="GOLD-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.00,
        crypto_amount=100.00,
        unit_price=1_000.00,
        fee_crypto=0.25,
        fee_fiat=250.00,
        bcv_rate=900.00,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="Proveedor Uno",
        created_at=buy_dt,
    )
    o_sell = Order(
        user_id=user.id,
        order_number="GOLD-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=109_450.00,
        crypto_amount=99.50,
        unit_price=1_100.00,
        fee_crypto=0.25,
        fee_fiat=275.00,
        bcv_rate=900.00,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="Cliente Dos",
        created_at=sell_dt,
    )
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="GOLD-REF-BUY",
        amount_ves=100_000.00,
        bank_fee_ves=300.00,
        total_debited_ves=100_300.00,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        associated_order_number="GOLD-BUY-1",
        verification_status="MATCHED",
        reconciliation_score=100.0,
        voucher_date=buy_dt,
    )
    v_sell = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="GOLD-REF-SELL",
        amount_ves=109_450.00,
        bank_fee_ves=0.00,
        total_debited_ves=109_450.00,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        associated_order_number="GOLD-SELL-1",
        verification_status="MATCHED",
        reconciliation_score=100.0,
        voucher_date=sell_dt,
    )
    db.add_all([o_buy, o_sell, v_buy, v_sell])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(o_buy, v_buy)
    eng.record_p2p_trade(o_sell, v_sell)

    # 1) Saldo Banco (1.1.01) == 159,150.00 y Libro Mayor completo
    ledgers = {
        s.account_code: s
        for s in eng.get_monthly_ledger_report(
            year=2026,
            month=10,
            initial_balances={"1.1.01": 150_000.00, "1.1.05": 0.00},
        )
    }
    assert ledgers["1.1.01"].final_balance == pytest.approx(159_150.00, abs=0.01)
    assert ledgers["1.1.05"].final_balance == pytest.approx(0.00, abs=0.01)
    assert ledgers["4.1.01"].final_balance == pytest.approx(109_450.00, abs=0.01)
    assert ledgers["6.1.01"].final_balance == pytest.approx(99_749.37, abs=0.01)
    assert ledgers["5.1.02"].final_balance == pytest.approx(250.63, abs=0.01)
    assert ledgers["5.2.01"].final_balance == pytest.approx(300.00, abs=0.01)

    live = eng.get_live_theoretical_balance(
        year=2026,
        month=10,
        initial_balances={"crypto_usdt": 0.0, "banks": {"Mercantil": 150_000.00}},
    )
    assert live.total_theoretical_ves == pytest.approx(159_150.00, abs=0.01)
    assert live.theoretical_usdt == pytest.approx(0.00, abs=0.0001)

    # 2) Inventario Final FIFO directo y Motor FiscalReconciler (BCV fijo = 900.00)
    fifo = FIFOCostMethod(fallback_bcv_rate=900.00)
    tax_results = fifo.process_orders([o_buy, o_sell])
    assert fifo.open_crypto_total == pytest.approx(0.00, abs=0.0001)
    assert fifo.open_cost_total_ves == pytest.approx(0.00, abs=0.01)
    assert len(tax_results) == 1
    assert tax_results[0].acquisition_cost_fiat == pytest.approx(99_749.37, abs=0.01)
    assert tax_results[0].fee_fiat == pytest.approx(250.63, abs=0.01)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period(
            period="2026-10",
            initial_balance=0.0,
            initial_bcv_rate=900.0,
            actual_final_balance=0.0,
            cost_method="FIFO",
        )

    assert fres.calculated_final_balance == pytest.approx(0.00, abs=0.0001)
    assert fres.gross_revenue_ves == pytest.approx(109_450.00, abs=0.01)
    assert fres.acquisition_cost_ves == pytest.approx(99_749.37, abs=0.01)
    assert fres.exchange_fees_ves == pytest.approx(250.63, abs=0.01)
    assert fres.bank_fees_ves == pytest.approx(300.00, abs=0.01)
    # Variación real de caja: 159,150 - 150,000 = 9,150.00 (prohibido deducir Bs. 225 de compra -> 8,925)
    assert fres.net_profit_ves == pytest.approx(9_150.00, abs=0.01)
    assert abs(fres.net_profit_ves - 8_925.00) > 100.0

    # 3) Volumen / Precio Promedio (/orders + FiscalReconciler)
    repo = OrderRepository(db, user_id=user.id)
    cnt, vol_usdt, vol_ves, repo_avg = repo.get_completed_aggregates(user_id=user.id)
    assert cnt == 2
    assert vol_usdt == pytest.approx(199.50, abs=0.01)
    assert vol_ves == pytest.approx(209_450.00, abs=0.01)
    assert repo_avg == pytest.approx(1_049.87, abs=0.01)
    assert fres.volume_operated == pytest.approx(199.50, abs=0.01)
    assert fres.volume_operated_ves == pytest.approx(209_450.00, abs=0.01)
    assert fres.avg_unit_price == pytest.approx(1_049.87, abs=0.01)

    # 4) Anticipo Quincenal SPE Q1 / Q2 (solo sobre ventas 109,450 * 1% = 1,094.50)
    assert fres.q1_gross_revenue_ves == pytest.approx(109_450.00, abs=0.01)
    assert fres.q1_advance_1pct_ves == pytest.approx(1_094.50, abs=0.01)
    assert fres.q2_gross_revenue_ves == pytest.approx(0.00, abs=0.01)
    assert fres.q2_advance_1pct_ves == pytest.approx(0.00, abs=0.01)

    # 5) Excel: Estado de Resultados, Kardex y Balance General con 3.2.02 == 0.00
    xl_path = str(tmp_path / "prueba_oro.xlsx")
    ExcelReporter.generate_accounting_report(
        journal_entries=eng.journal_repo.list_entries(user_id=user.id),
        ledger_summaries=list(ledgers.values()),
        vouchers=[v_buy, v_sell],
        output_path=xl_path,
        tax_results=tax_results,
        orders=[o_buy, o_sell],
        period="2026-10",
        initial_usdt=0.0,
        initial_usdt_cost_ves=0.0,
        initial_ves=150_000.00,
        bcv_rate=900.00,
        cost_method="FIFO",
        rif=user.tax_id,
    )
    df_er = pd.read_excel(xl_path, sheet_name="Estado de Resultados")
    er_map = dict(zip(df_er["Partida Contable (VEN-NIF / LISLR)"], df_er["Monto (VES)"], strict=False))
    assert float(er_map["Ingresos Brutos por Enajenación P2P"]) == pytest.approx(109_450.00, abs=0.01)
    assert float(er_map["(-) Costo de Adquisición (PEPS (FIFO))"]) == pytest.approx(99_749.37, abs=0.01)
    assert float(er_map["(-) Comisiones Plataforma Exchange"]) == pytest.approx(250.63, abs=0.01)
    assert float(er_map["(-) Comisiones Bancarias Deducibles"]) == pytest.approx(300.00, abs=0.01)
    assert float(er_map["(=) Enriquecimiento Neto Gravable ISLR"]) == pytest.approx(9_150.00, abs=0.01)

    df_k = pd.read_excel(xl_path, sheet_name="Kardex Inventario USDT")
    k_map = dict(zip(df_k["Concepto"], df_k["Cantidad (USDT)"], strict=False))
    assert float(k_map["(=) Inventario Final USDT"]) == pytest.approx(0.00, abs=0.0001)

    df_bg = pd.read_excel(xl_path, sheet_name="Balance General (VEN-NIF 12)")
    bg_map = dict(zip(df_bg["Rubro (BA VEN-NIF N° 12)"], df_bg["Monto (VES)"], strict=False))
    assert float(bg_map["1.1.01 Efectivo en Bancos Nacionales (VES)"]) == pytest.approx(159_150.00, abs=0.01)
    assert float(bg_map["1.1.05 Criptoactivos Propios — Inventario USDT al Costo (Separado de Efectivo)"]) == pytest.approx(0.00, abs=0.01)
    assert float(bg_map["3.2.02 Ajustes de Arqueo / Tránsito Bancario"]) == pytest.approx(0.00, abs=0.01)


# =============================================================================
# 2. CUATRO PRUEBAS EXTRA DE ESTRÉS SOBRE CONCILIACIÓN BANCARIA Y TIMESTAMPS
# =============================================================================


def test_stress_1_vet_utc_boundary(db) -> None:
    """Prueba frontera horaria (VET UTC-4 vs UTC): 23:45 VET día 15 entra en Q1 y 23:45 VET día 31 cierra en el mes actual."""
    user = _create_user(db, username="vet_boundary_u", tax_id="J-50022222-1")

    # Compra soporte el 01-Oct 08:00 VET (12:00 UTC)
    buy_dt = datetime(2026, 10, 1, 12, 0)
    # Venta Q1 límite: 2026-10-15 23:45 VET == 2026-10-16 03:45 UTC (en UTC ya sería día 16 -> falso Q2!)
    sell_q1_dt = datetime(2026, 10, 16, 3, 45)
    # Venta cierre mes: 2026-10-31 23:45 VET == 2026-11-01 03:45 UTC (en UTC ya sería Noviembre!)
    sell_m_end_dt = datetime(2026, 11, 1, 3, 45)

    orders = [
        Order(
            user_id=user.id,
            order_number="VET-BUY",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=90_000.0,
            crypto_amount=100.0,
            unit_price=900.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=buy_dt,
        ),
        Order(
            user_id=user.id,
            order_number="VET-SELL-Q1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=50_000.0,
            crypto_amount=50.0,
            unit_price=1_000.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=sell_q1_dt,
        ),
        Order(
            user_id=user.id,
            order_number="VET-SELL-Q2-END",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=40_000.0,
            crypto_amount=40.0,
            unit_price=1_000.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=sell_m_end_dt,
        ),
    ]
    db.add_all(orders)
    db.commit()

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        oct_res = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-10", initial_balance=0.0, initial_bcv_rate=900.0
        )
        nov_res = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-11", initial_balance=10.0, initial_bcv_rate=900.0
        )

    assert oct_res.q1_gross_revenue_ves == pytest.approx(50_000.0, abs=0.01)
    assert oct_res.q1_advance_1pct_ves == pytest.approx(500.0, abs=0.01)
    assert oct_res.q2_gross_revenue_ves == pytest.approx(40_000.0, abs=0.01)
    assert oct_res.q2_advance_1pct_ves == pytest.approx(400.0, abs=0.01)
    assert oct_res.gross_revenue_ves == pytest.approx(90_000.0, abs=0.01)
    assert nov_res.orders_count == 0
    assert nov_res.gross_revenue_ves == pytest.approx(0.0, abs=0.01)


def test_stress_2_anti_double_bank_fee_ocr_plus_statement(db) -> None:
    """OCR Pago Móvil (0.30% implícito en 5.2.01) + posterior estado de cuenta con fila 0.30% separada no debe duplicar 5.2.01 ni 1.1.01."""
    user = _create_user(db, username="anti_dup_fee")
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-10",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Banesco": 150000.0}',
        )
    )
    buy_dt = datetime(2026, 10, 5, 16, 0)
    o_buy = Order(
        user_id=user.id,
        order_number="DUP-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=100.0,
        unit_price=1_000.0,
        fee_crypto=0.25,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=buy_dt,
    )
    ocr_voucher = BankVoucher(
        user_id=user.id,
        bank_name="Banesco",
        reference_number="99887766",
        amount_ves=100_000.0,
        bank_fee_ves=300.0,  # 0.30% ya deducido desde OCR
        total_debited_ves=100_300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        associated_order_number="DUP-BUY-1",
        verification_status="MATCHED",
        reconciliation_score=100.0,
        voucher_date=buy_dt,
    )
    db.add_all([o_buy, ocr_voucher])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(o_buy, ocr_voucher)

    # Importamos estado de cuenta Banesco CSV con el débito principal y su fila separada COMISION PAGO MOVIL 300.00
    csv_bytes = (
        b"Fecha;Referencia;Descripcion;Cargo;Abono\n"
        b"05/10/2026;99887766;PAGO MOVIL ENVIADO P2P;100000.00;\n"
        b"05/10/2026;99887766;COMISION PAGO MOVIL 0.30%;300.00;\n"
    )
    importer = BankStatementImporter()
    preview = importer.preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_oct.csv",
        db=db,
        user_id=user.id,
        bank_name="Banesco",
    )
    actions_by_amt = {round(r.amount_ves, 2): r.suggested_action for r in preview.rows}
    assert actions_by_amt[100_000.0] == "DUPLICATE_EXISTING"
    assert actions_by_amt[300.0] == "DUPLICATE_EXISTING"

    # Defensa en profundidad: incluso si un cliente enviara la fila de comisión marcada como BANK_FEE en commit_rows, no duplica 5.2.01
    res_commit = importer.commit_rows(
        db=db,
        user_id=user.id,
        bank_name="Banesco",
        rows=[
            StatementCommitRow(
                row_index=2,
                date_vet="2026-10-05",
                reference_number="99887766",
                concept="COMISION PAGO MOVIL 0.30%",
                movement_type="DEBIT",
                amount_ves=300.0,
                payment_method="PAGO_MOVIL",
                action="BANK_FEE",
                bank_fee_ves=300.0,
            )
        ],
    )
    assert res_commit.bank_fees_recorded == 0

    ledgers = {
        s.account_code: s
        for s in eng.get_monthly_ledger_report(
            year=2026, month=10, initial_balances={"1.1.01": 150_000.0}
        )
    }
    assert ledgers["5.2.01"].final_balance == pytest.approx(300.00, abs=0.01)
    assert ledgers["1.1.01"].final_balance == pytest.approx(49_700.00, abs=0.01)


def test_stress_3_internal_transfer_3101_and_third_party_igtf_3pct(db) -> None:
    """Traspaso propio (3.1.01) no infla 4.1.01 ni umbral SPE ni anticipo 1%; solo pago a tercero USDT genera IGTF 3%."""
    user = _create_user(db, username="spe_igtf_u", tax_id="J-50033333-4")
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-10",
            initial_usdt=300.0,
            initial_usdt_cost_ves=270_000.0,
            initial_banks_json='{"Mercantil": 100000.0}',
        )
    )
    db.commit()

    importer = BankStatementImporter()
    commit_res = importer.commit_rows(
        db=db,
        user_id=user.id,
        bank_name="Mercantil",
        rows=[
            StatementCommitRow(
                row_index=1,
                date_vet="2026-10-12",
                reference_number="TRF-PROPIO-1",
                concept="TRASPASO DESDE CUENTA PROPIA",
                movement_type="CREDIT",
                amount_ves=25_000.0,
                payment_method="TRANSFERENCIA",
                action="INTERNAL_TRANSFER",
                bank_fee_ves=0.0,
            )
        ],
    )
    assert commit_res.internal_transfers_recorded == 1

    # Salida USDT a tercero (gravada IGTF 3%) vs salida a wallet propia (exenta IGTF)
    db.add_all(
        [
            WalletMovement(
                user_id=user.id,
                movement_type="WITHDRAWAL",
                asset="USDT",
                amount=200.0,
                fee=1.0,
                network="BINANCE_PAY",
                txid="WDR-TERCERO",
                note="[THIRD_PARTY_PAYMENT] Pago a proveedor externo",
                status="COMPLETED",
                timestamp=datetime(2026, 10, 14, 16, 0),
            ),
            WalletMovement(
                user_id=user.id,
                movement_type="WITHDRAWAL",
                asset="USDT",
                amount=100.0,
                fee=1.0,
                network="TRC20",
                txid="WDR-PROPIO",
                note="[SELF_TRANSFER] Envío a bóveda propia",
                status="COMPLETED",
                timestamp=datetime(2026, 10, 15, 16, 0),
            ),
        ]
    )
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    ledgers = {
        s.account_code: s
        for s in eng.get_monthly_ledger_report(
            year=2026, month=10, initial_balances={"1.1.01": 100_000.0}
        )
    }
    assert ledgers["3.1.01"].final_balance == pytest.approx(25_000.0, abs=0.01)
    assert "4.1.01" not in ledgers or ledgers["4.1.01"].final_balance == pytest.approx(0.0, abs=0.01)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-10", initial_balance=300.0, initial_bcv_rate=900.0
        )

    assert fres.gross_revenue_ves == pytest.approx(0.0, abs=0.01)
    assert fres.q1_advance_1pct_ves == pytest.approx(0.0, abs=0.01)
    assert fres.igtf_taxable_usdt == pytest.approx(200.0, abs=0.01)
    assert fres.igtf_3pct_estimated_ves == pytest.approx(5_400.0, abs=0.01)


def test_stress_4_sha256_chain_integrity_and_double_entry_balance(db) -> None:
    """Recorre secuencialmente el Libro Diario recalculando SHA-256 desde '0'*64 y verificando Debe==Haber global y por asiento."""
    user = _create_user(db, username="chain_audit_u")
    eng = AccountingEngine(db=db, user_id=user.id)

    buy_dt = datetime(2026, 10, 5, 16, 0)
    sell_dt = datetime(2026, 10, 10, 16, 0)
    o_buy = Order(
        user_id=user.id,
        order_number="CH-BUY",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=100.0,
        unit_price=1_000.0,
        fee_crypto=0.25,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=buy_dt,
    )
    o_sell = Order(
        user_id=user.id,
        order_number="CH-SELL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=109_450.0,
        crypto_amount=99.5,
        unit_price=1_100.0,
        fee_crypto=0.25,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=sell_dt,
    )
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="CH-REF-1",
        amount_ves=100_000.0,
        bank_fee_ves=300.0,
        total_debited_ves=100_300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        associated_order_number="CH-BUY",
        verification_status="MATCHED",
        voucher_date=buy_dt,
    )
    v_sell = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="CH-REF-2",
        amount_ves=109_450.0,
        bank_fee_ves=0.0,
        total_debited_ves=109_450.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        associated_order_number="CH-SELL",
        verification_status="MATCHED",
        voucher_date=sell_dt,
    )
    db.add_all([o_buy, o_sell, v_buy, v_sell])
    db.commit()

    eng.record_p2p_trade(o_buy, v_buy)
    eng.record_p2p_trade(o_sell, v_sell)

    BankStatementImporter().commit_rows(
        db=db,
        user_id=user.id,
        bank_name="Mercantil",
        rows=[
            StatementCommitRow(
                row_index=1,
                date_vet="2026-10-12",
                reference_number="FEE-MANT-1",
                concept="COMISION MANTENIMIENTO",
                movement_type="DEBIT",
                amount_ves=25.0,
                payment_method="TRANSFERENCIA",
                action="BANK_FEE",
                bank_fee_ves=25.0,
            ),
            StatementCommitRow(
                row_index=2,
                date_vet="2026-10-13",
                reference_number="CAP-PROPIO-1",
                concept="APORTE PROPIO",
                movement_type="CREDIT",
                amount_ves=5_000.0,
                payment_method="TRANSFERENCIA",
                action="INTERNAL_TRANSFER",
                bank_fee_ves=0.0,
            ),
        ],
    )

    entries = eng.journal_repo.list_entries(user_id=user.id)
    assert len(entries) >= 8

    expected_prev = "0" * 64
    per_entry_totals: dict[int, list[float]] = {}
    total_debit = 0.0
    total_credit = 0.0

    for row in sorted(entries, key=lambda e: int(e.id)):
        assert row.prev_hash == expected_prev
        payload = (
            f"{expected_prev}|{int(row.entry_number)}|{row.date_time.isoformat()}|"
            f"{row.account_code!s}|{float(row.debit):.2f}|{float(row.credit):.2f}|{row.reference!s}"
        )
        recomputed = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        assert row.entry_hash == recomputed
        expected_prev = str(row.entry_hash)

        total_debit += float(row.debit)
        total_credit += float(row.credit)
        bucket = per_entry_totals.setdefault(int(row.entry_number), [0.0, 0.0])
        bucket[0] += float(row.debit)
        bucket[1] += float(row.credit)

    assert abs(total_debit - total_credit) < 0.01
    for entry_num, (d_sum, c_sum) in per_entry_totals.items():
        assert abs(d_sum - c_sum) < 0.01, f"Asiento #{entry_num} descuadrado: {d_sum} vs {c_sum}"


# =============================================================================
# 3. PRUEBAS TDD PARA LOS RIESGOS 2, 3, 4, 5 Y LAS 3 INCONSISTENCIAS
# =============================================================================


def test_risk2_wallet_movements_fifo_deposits_and_withdrawals(db) -> None:
    """Depósitos no-P2P deben respaldar ventas sin falsos shortfall y retiros deben descargar la cola FIFO."""
    user = _create_user(db, username="risk2_wallet")

    # Caso A: Depósito +19.42 USDT (BCV 900.00) seguido de venta P2P 10.00 USDT sin compras P2P previas
    dep = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=19.42,
        fee=0.0,
        network="BINANCE_PAY",
        txid="DEP-PAY-1942",
        status="COMPLETED",
        timestamp=datetime(2026, 10, 5, 14, 0),
    )
    sell_dep = Order(
        user_id=user.id,
        order_number="SELL-FROM-DEP",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=11_000.0,
        crypto_amount=10.0,
        unit_price=1_100.0,
        fee_crypto=0.05,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 6, 14, 0),
    )
    fifo_dep = FIFOCostMethod(fallback_bcv_rate=900.0)
    res_dep = fifo_dep.process_orders([sell_dep], wallet_movements=[dep])
    assert fifo_dep.inventory_warnings == []
    assert res_dep[0].inventory_shortfall_crypto == pytest.approx(0.0, abs=1e-6)
    assert res_dep[0].acquisition_cost_fiat == pytest.approx(9_000.0, abs=0.01)
    assert res_dep[0].fee_fiat == pytest.approx(45.0, abs=0.01)
    assert fifo_dep.open_crypto_total == pytest.approx(9.37, abs=0.0001)

    # También en FiscalReconciler: depósito en DB evita falso shortfall Costo=0
    db.add_all([dep, sell_dep])
    db.commit()
    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-10", initial_balance=0.0, initial_bcv_rate=900.0
        )
    assert fres.inventory_warnings == []
    assert fres.acquisition_cost_ves == pytest.approx(9_000.0, abs=0.01)

    # Caso B: Compra 100.00 -> Retiro 21.07 -> Venta 78.93 => 0 lotes fantasma en cola FIFO
    buy_100 = Order(
        user_id=user.id,
        order_number="BUY-100-WDR",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=100.0,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 1, 14, 0),
    )
    wdr_2107 = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=20.07,
        fee=1.00,
        network="TRC20",
        txid="WDR-2107",
        status="COMPLETED",
        timestamp=datetime(2026, 10, 2, 14, 0),
    )
    sell_7893 = Order(
        user_id=user.id,
        order_number="SELL-7893",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=86_823.0,
        crypto_amount=78.93,
        unit_price=1_100.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 3, 14, 0),
    )
    fifo_wdr = FIFOCostMethod(fallback_bcv_rate=900.0)
    res_wdr = fifo_wdr.process_orders([buy_100, sell_7893], wallet_movements=[wdr_2107])
    assert fifo_wdr.open_crypto_total == pytest.approx(0.0, abs=0.0001)
    assert res_wdr[0].acquisition_cost_fiat == pytest.approx(78_930.0, abs=0.01)


def test_risk3_ledger_drift_detected_on_avg_or_retroactive_buy(db) -> None:
    """Detecta desacople entre Libro Diario append-only (FIFO al momento) vs AVG o compra retroactiva sin alterar hashes."""
    user = _create_user(db, username="risk3_drift")
    b1 = Order(
        user_id=user.id,
        order_number="DRIFT-B1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=100.0,
        unit_price=1_000.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 5, 16, 0),
    )
    b2 = Order(
        user_id=user.id,
        order_number="DRIFT-B2",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=120_000.0,
        crypto_amount=100.0,
        unit_price=1_200.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 6, 16, 0),
    )
    s1 = Order(
        user_id=user.id,
        order_number="DRIFT-S1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=130_000.0,
        crypto_amount=100.0,
        unit_price=1_300.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 10, 16, 0),
    )
    v_s1 = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="DRIFT-REF-S1",
        amount_ves=130_000.0,
        bank_fee_ves=0.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        associated_order_number="DRIFT-S1",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 10, 10, 16, 0),
    )
    db.add_all([b1, b2, s1, v_s1])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(s1, v_s1)  # Asienta 6.1.01 = 100,000.00 en FIFO
    original_hashes = [e.entry_hash for e in eng.journal_repo.list_entries(user_id=user.id)]

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        # 1) Al cambiar a AVG, el resumen difiere en +10,000 Bs del Libro Diario (110,000 vs 100,000)
        avg_res = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-10", initial_balance=0.0, initial_bcv_rate=900.0, cost_method="AVG"
        )
        assert avg_res.ledger_cost_drift_ves == pytest.approx(10_000.0, abs=0.01)
        assert avg_res.ledger_drift_warning

        # 2) Al importar tardíamente una compra anterior más barata (100 @ 800 Bs el 02-Oct), incluso FIFO muestra desacople
        b_retro = Order(
            user_id=user.id,
            order_number="DRIFT-B0-RETRO",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=80_000.0,
            crypto_amount=100.0,
            unit_price=800.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 10, 2, 16, 0),
        )
        db.add(b_retro)
        db.commit()

        fifo_retro = FiscalReconciler(db, user_id=user.id).reconcile_period(
            "2026-10", initial_balance=0.0, initial_bcv_rate=900.0, cost_method="FIFO"
        )
        assert fifo_retro.ledger_cost_drift_ves == pytest.approx(-20_000.0, abs=0.01)
        assert fifo_retro.ledger_drift_warning

    # Hashes originales intactos (Libro Diario inmutable)
    assert [e.entry_hash for e in eng.journal_repo.list_entries(user_id=user.id)] == original_hashes


def test_risk4_unmatched_vouchers_excluded_and_orders_kpi_filters_sync(db) -> None:
    """Comprobantes UNMATCHED no generan ganancias negativas; /api/fiscal/summary y /orders sincronizan todos los filtros."""
    user = _create_user(db, username="risk4_filters")

    # Mes sin ventas ni asientos, pero con un voucher UNMATCHED (debe excluirse de 5.2.01 en resumen)
    v_unmatched = BankVoucher(
        user_id=user.id,
        bank_name="Banesco",
        reference_number="UNM-1",
        amount_ves=100_000.0,
        bank_fee_ves=300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 9, 10, 16, 0),
    )
    # En Octubre: dos ventas de diferente monto y banco para validar filtro min_amount / search
    o_b = Order(
        user_id=user.id,
        order_number="R4-BUY",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=200_000.0,
        crypto_amount=200.0,
        unit_price=1_000.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="Alpha",
        created_at=datetime(2026, 10, 5, 16, 0),
    )
    o_s1 = Order(
        user_id=user.id,
        order_number="R4-SELL-SMALL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=22_000.0,
        crypto_amount=20.0,
        unit_price=1_100.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="Beta",
        created_at=datetime(2026, 10, 6, 16, 0),
    )
    o_s2 = Order(
        user_id=user.id,
        order_number="R4-SELL-BIG",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=168_000.0,
        crypto_amount=140.0,
        unit_price=1_200.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Gamma",
        created_at=datetime(2026, 10, 7, 16, 0),
    )
    db.add_all([v_unmatched, o_b, o_s1, o_s2])
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        sep_res = _request(app, "GET", "/api/fiscal/summary?period=2026-09").json()
        assert sep_res["bank_fees_ves"] == pytest.approx(0.0, abs=0.01)
        assert sep_res["net_profit_ves"] == pytest.approx(0.0, abs=0.01)

        # Filtro min_amount=100 sin search -> debe incluir R4-BUY (200) y R4-SELL-BIG (140), excluyendo R4-SELL-SMALL (20)
        min_only_res = _request(
            app,
            "GET",
            "/api/fiscal/summary?period=2026-10&min_amount=100",
        ).json()
        assert min_only_res["orders_count"] == 2
        assert min_only_res["volume_operated"] == pytest.approx(340.0, abs=0.01)
        assert min_only_res["gross_revenue_ves"] == pytest.approx(168_000.0, abs=0.01)

        # Filtro min_amount=100 en /api/fiscal/summary + search -> debe aislar R4-SELL-BIG (140)
        filt_res = _request(
            app,
            "GET",
            "/api/fiscal/summary?period=2026-10&min_amount=100&search=R4-SELL-BIG",
        ).json()
        assert filt_res["orders_count"] == 1
        assert filt_res["volume_operated"] == pytest.approx(140.0, abs=0.01)
        assert filt_res["gross_revenue_ves"] == pytest.approx(168_000.0, abs=0.01)

    orders_page = (REPO_ROOT / "frontend" / "src" / "app" / "orders" / "page.tsx").read_text(encoding="utf-8")
    assert "min_amount:" in orders_page
    assert "search:" in orders_page
    assert "sharedFilters" in orders_page
    assert orders_page.count("sharedFilters") >= 3


def test_risk5_spe_advance_distinguishes_pn_vs_pj_and_low_margin_warning() -> None:
    """Distingue Persona Natural (DPN-99025) vs Persona Jurídica SPE (DPJ-99026) y alerta si margen neto < 1%."""
    dt_q1 = datetime(2026, 10, 10, 16, 0)
    orders = [
        Order(
            order_number="SPE-LOW-MARGIN",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=109_450.0,
            crypto_amount=99.5,
            unit_price=1_100.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=dt_q1,
        )
    ]

    pn_metrics = compute_spe_biweekly_metrics(
        orders=orders, year=2026, month=10, bcv_rate=900.0, tax_id="V-18500123-4", net_profit_ves=750.0
    )
    assert pn_metrics.taxpayer_type == "NATURAL"
    assert pn_metrics.spe_advance_applicable is False
    assert pn_metrics.effective_q1_advance_1pct_ves == pytest.approx(0.0, abs=0.01)
    assert "Persona Natural" in pn_metrics.spe_regime_warning

    pj_metrics = compute_spe_biweekly_metrics(
        orders=orders, year=2026, month=10, bcv_rate=900.0, tax_id="J-50012345-9", net_profit_ves=750.0
    )
    assert pj_metrics.taxpayer_type == "JURIDICA"
    assert pj_metrics.spe_advance_applicable is True
    assert pj_metrics.q1_advance_1pct_ves == pytest.approx(1_094.50, abs=0.01)
    assert pj_metrics.effective_q1_advance_1pct_ves == pytest.approx(1_094.50, abs=0.01)
    assert pj_metrics.spe_advance_exceeds_margin is True
    assert pj_metrics.net_margin_pct < 1.0
    assert "crédito fiscal" in pj_metrics.spe_regime_warning.lower() or "margen" in pj_metrics.spe_regime_warning.lower()


def test_ui_and_spread_inconsistencies_fixed() -> None:
    """Verifica las 3 inconsistencias finales: 0.25% Maker / 0% banco SELL, móvil page.tsx unificado y Streamlit sin hardcodes."""
    # 1. SpreadMonitor unificado con p2p-calculator.ts (0.25% Maker base y 0% banco al vender)
    res = SpreadMonitor.calculate_cycle_net_profit(
        crypto_amount=100.0,
        buy_price=1000.0,
        sell_price=1010.0,
        binance_maker_fee_pct=0.0025,
        bank_fee_pct=0.003,
    )
    assert res.binance_fee_ves == pytest.approx(252.50, abs=0.01)
    assert res.bank_fee_buy_ves == pytest.approx(300.0, abs=0.01)
    assert res.bank_fee_sell_ves == pytest.approx(0.0, abs=0.01)

    tg_src = (REPO_ROOT / "src" / "integrations" / "telegram_notifier.py").read_text(encoding="utf-8")
    assert "0.35%" not in tg_src

    matrix_src = (REPO_ROOT / "src" / "reporting" / "dashboard" / "components" / "arbitrage_matrix.py").read_text(encoding="utf-8")
    assert "en ambas patas" not in matrix_src
    assert "tanto al fondear como al transferir" not in matrix_src

    # 2. Vista móvil y escritorio en frontend/src/app/page.tsx unificadas vía helper usando calculateP2PCycle
    page_src = (REPO_ROOT / "frontend" / "src" / "app" / "page.tsx").read_text(encoding="utf-8")
    assert "resolveBestExitRoute" in page_src
    assert "amountUsdt * candidate.sell_rate -" not in page_src

    # 3. Dashboard legado Streamlit sin constantes falsas "+4.5%" ni 820.0
    st_src = (REPO_ROOT / "src" / "reporting" / "dashboard" / "app.py").read_text(encoding="utf-8")
    assert '"+4.5%"' not in st_src
    assert "820.0" not in st_src
