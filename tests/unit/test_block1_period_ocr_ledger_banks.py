"""Tests TDD (Auditoría Bloque 1): parsing fechas/períodos VET en extractos y OCR,
fallo cerrado ante fechas inválidas, cuentas dinámicas en Libro Mayor + saldos de apertura,
rechazo de fechas inválidas en /journal y aislamiento tenant en AccountingEngine.
"""

import json
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.deps import get_current_user, get_db, require_trader
from src.api.main import create_app
from src.data.database import Base
from src.data.models import AccountingPeriodBalance, BankVoucher, Order, User
from src.integrations.receipt_ocr import (
    BankReceiptOCR,
    ReceiptExtractionResult,
    process_and_save_voucher,
)
from src.integrations.statement_importer import (
    BankStatementImporter,
    StatementCommitRow,
    _extract_period_year_month,
    _parse_vet_date,
)
from src.reporting.accounting_engine import AccountingEngine
from src.security.auth_service import AuthService
from tests.e2e.test_user_simulation_audit import _request


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def test_extract_period_year_month_and_parse_vet_date_edge_cases():
    # Año de 4 dígitos suelto no debe abortar antes de detectar 01-10-26 (mes 10)
    txt = "BANCO MERCANTIL\nPERIODO DE REFERENCIA 2026\nDEL 01-10-26 AL 31-10-26"
    yr, mo = _extract_period_year_month(txt, 2026)
    assert (yr, mo) == (2026, 10)

    # Fecha textual con hora final no debe fallar el ancla $
    parsed1 = _parse_vet_date("15 Oct 2026 22:30", 2026)
    assert parsed1 is not None
    assert parsed1[0] == "2026-10-15"
    assert parsed1[1].hour == 2  # 22:30 VET == 02:30 UTC del día siguiente
    assert parsed1[1].day == 16

    parsed2 = _parse_vet_date("15/OCT/2026 14:30:00", 2026)
    assert parsed2 is not None
    assert parsed2[0] == "2026-10-15"
    assert parsed2[1].hour == 18


def test_statement_commit_fails_closed_on_invalid_date(db):
    importer = BankStatementImporter()
    bad_row = StatementCommitRow(
        row_index=1,
        date_vet="FECHA-INVALIDA",
        reference_number="123456",
        concept="TRANSFERENCIA",
        movement_type="CREDIT",
        amount_ves=1000.0,
        payment_method="TRANSFERENCIA",
        action="P2P_UNMATCHED",
    )
    with pytest.raises(HTTPException) as exc_info:
        importer.commit_rows(
            db=db,
            user_id=1,
            bank_name="Mercantil",
            rows=[bad_row],
        )
    assert exc_info.value.status_code == 422


def test_receipt_ocr_interprets_naive_datetime_as_vet_not_utc(db):
    extracted = ReceiptExtractionResult(
        bank_name="Mercantil",
        reference_number="99887766",
        amount_ves=5000.0,
        bank_fee_ves=0.0,
        date_time="2026-10-31 21:30:00",  # 9:30 PM VET -> 2026-11-01 01:30:00 UTC
        is_valid=True,
    )
    ocr = BankReceiptOCR()
    ocr.extract_from_image = MagicMock(return_value=extracted)  # type: ignore[method-assign]
    ocr.match_receipt_with_orders = MagicMock(return_value=None)  # type: ignore[method-assign]

    voucher, _ = process_and_save_voucher(b"fake-img", db, ocr_service=ocr, user_id=1)
    assert voucher.voucher_date is not None
    dt_utc = voucher.voucher_date.replace(tzinfo=UTC) if voucher.voucher_date.tzinfo is None else voucher.voucher_date
    # Debe corresponder a 01:30 UTC del 01/11 (es decir, 21:30 VET del 31/10)
    assert (dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour) == (2026, 11, 1, 1)


def test_monthly_ledger_includes_non_core_accounts_and_endpoint_loads_opening_balances(db):
    user = User(
        username="ledger_user",
        email="ledger@test.local",
        password_hash=AuthService.hash_password("Pass12345!"),
        role="TRADER",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-10",
            initial_usdt=10.0,
            initial_usdt_cost_ves=9000.0,
            initial_banks_json=json.dumps({"Mercantil": 5000.0}),
        )
    )
    v_unmatched_deb = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="UNM-1",
        amount_ves=400.0,
        bank_fee_ves=0.0,
        total_debited_ves=400.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 10, 16, 0),
        verification_status="UNMATCHED",
    )
    v_unmatched_cred = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="UNM-2",
        amount_ves=700.0,
        bank_fee_ves=0.0,
        total_debited_ves=700.0,
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 10, 11, 16, 0),
        verification_status="UNMATCHED",
    )
    v_cap = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="CAP-1",
        amount_ves=2000.0,
        bank_fee_ves=0.0,
        total_debited_ves=2000.0,
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 10, 12, 16, 0),
        verification_status="MATCHED",
    )
    db.add_all([v_unmatched_deb, v_unmatched_cred, v_cap])
    db.commit()

    engine = AccountingEngine(db=db, user_id=user.id)
    engine.record_unmatched_voucher(v_unmatched_deb)
    engine.record_unmatched_voucher(v_unmatched_cred)
    engine.record_capital_transfer_voucher(v_cap)

    ledger = engine.get_monthly_ledger_report(
        year=2026,
        month=10,
        initial_balances={"1.1.01": 5000.0, "1.1.05": 9000.0},
    )
    codes = {s.account_code: s for s in ledger}
    assert "5.2.02" in codes and codes["5.2.02"].total_debit == pytest.approx(400.0)
    assert "2.1.09" in codes and codes["2.1.09"].total_credit == pytest.approx(700.0)
    assert "3.1.01" in codes and codes["3.1.01"].total_credit == pytest.approx(2000.0)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    res = _request(app, "GET", "/api/accounting/ledger?year=2026&month=10")
    assert res.status_code == 200
    items = {x["account_code"]: x for x in res.json()}
    assert items["1.1.01"]["initial_balance"] == pytest.approx(5000.0)
    assert items["1.1.05"]["initial_balance"] == pytest.approx(9000.0)
    assert "5.2.02" in items and "2.1.09" in items and "3.1.01" in items

    # Fecha inválida en /journal no debe ignorarse silenciosamente
    bad_j = _request(app, "GET", "/api/accounting/journal?start_date=fecha-mala")
    assert bad_j.status_code == 422


def test_accounting_engine_record_p2p_trade_syncs_journal_repo_user_scope(db):
    # Usuario 1 ya tiene 50 asientos -> no deben mezclarse con Usuario 2 si record_p2p_trade recibe user_id=2
    ord1 = Order(
        user_id=1,
        order_number="U1-ORD",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=1000.0,
        crypto_amount=1.0,
        unit_price=1000.0,
        fee_fiat=0.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 5, 16, 0),
    )
    v1 = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="U1-REF",
        amount_ves=1000.0,
        bank_fee_ves=0.0,
        total_debited_ves=1000.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 5, 16, 5),
        verification_status="VERIFIED",
        associated_order_number="U1-ORD",
    )
    ord2 = Order(
        user_id=2,
        order_number="U2-ORD",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=2000.0,
        crypto_amount=2.0,
        unit_price=1000.0,
        fee_fiat=0.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 6, 16, 0),
    )
    v2 = BankVoucher(
        user_id=2,
        bank_name="Mercantil",
        reference_number="U2-REF",
        amount_ves=2000.0,
        bank_fee_ves=0.0,
        total_debited_ves=2000.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 6, 16, 5),
        verification_status="VERIFIED",
        associated_order_number="U2-ORD",
    )
    db.add_all([ord1, v1, ord2, v2])
    db.commit()

    AccountingEngine(db=db, user_id=1).record_p2p_trade(order=ord1, voucher=v1)
    entries_u2 = AccountingEngine(db=db).record_p2p_trade(order=ord2, voucher=v2, user_id=2)
    # Para Usuario 2 su cadena independiente debe iniciar en asiento #1 y prev_hash 0*64
    assert entries_u2[0].entry_number == 1
    assert entries_u2[0].prev_hash == "0" * 64


def test_reconcile_orphan_statement_voucher_does_not_double_count_bank_cash(db):
    importer = BankStatementImporter()
    row = StatementCommitRow(
        row_index=1,
        date_vet="2026-10-15",
        reference_number="STMT-ORPHAN-1",
        concept="PAGO MOVIL RECIBIDO P2P",
        movement_type="CREDIT",
        amount_ves=10500.0,
        payment_method="PAGO_MOVIL",
        action="P2P_UNMATCHED",
    )
    importer.commit_rows(db=db, user_id=1, bank_name="Mercantil", rows=[row])

    # Más tarde llega la orden SELL de Binance y se ejecuta Auto-conciliar
    ord_sell = Order(
        user_id=1,
        order_number="ORD-LATE-SELL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=10500.0,
        crypto_amount=10.0,
        unit_price=1050.0,
        fee_crypto=0.025,
        fee_fiat=26.25,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 10, 15, 16, 0),
    )
    db.add(ord_sell)
    db.commit()

    count = BankReceiptOCR().reconcile_orphan_vouchers(db=db, tolerance_hours=48, user_id=1)
    assert count == 1

    engine = AccountingEngine(db=db, user_id=1)
    ledger = engine.get_monthly_ledger_report(year=2026, month=10)
    by_code = {s.account_code: s for s in ledger}
    # 1.1.01 Banco Nacional NO debe duplicarse (debe permanecer en +10500.00 Bs, no 21000 Bs)
    assert by_code["1.1.01"].final_balance == pytest.approx(10500.0, abs=0.01)
    # 2.1.09 Pasivo transitorio por conciliar debe quedar neteado a 0.00 Bs tras reclasificación
    assert by_code["2.1.09"].final_balance == pytest.approx(0.0, abs=0.01)
    # 5.1.02 Comisión Binance P2P debe quedar registrada (+26.25 Bs)
    assert by_code["5.1.02"].final_balance == pytest.approx(26.25, abs=0.01)

