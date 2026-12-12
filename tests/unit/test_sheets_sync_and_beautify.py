"""Tests TDD (Auditoría Bloque 4): sincronización scoped por período en /sheets/sync
(con saldos de apertura y auto-detección de mes activo) y embellecimiento vía batch_update.
"""

import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.settings import Settings
from src.api.deps import get_current_user, get_db, get_settings, require_trader
from src.api.main import create_app
from src.data.database import Base
from src.data.models import AccountingPeriodBalance, BankVoucher, Order, User, WalletMovement
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.sheets_exporter import SheetsExporter
from src.reporting.tax_engine import FIFOCostMethod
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


def _make_real_id_worksheet(sheet_id: int, title: str):
    ws = MagicMock()
    ws.id = sheet_id
    ws.title = title
    ws.get_all_values.return_value = []
    return ws


def test_sheets_exporter_applies_single_batch_update_with_venezuelan_formatting(db):
    dt1 = datetime(2026, 10, 5, 16, 0)
    dt2 = datetime(2026, 10, 6, 16, 0)
    o_buy = Order(
        user_id=1,
        order_number="22935857909910634496",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100000.0,
        crypto_amount=100.0,
        unit_price=1000.0,
        fee_crypto=0.25,
        fee_fiat=250.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=dt1,
    )
    o_sell = Order(
        user_id=1,
        order_number="22935857909910634499",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=105000.0,
        crypto_amount=100.0,
        unit_price=1050.0,
        fee_crypto=0.25,
        fee_fiat=262.50,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=dt2,
    )
    v_buy = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="0050330914929",
        amount_ves=100000.0,
        bank_fee_ves=300.0,
        total_debited_ves=100300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=dt1,
        verification_status="MATCHED",
        associated_order_number=o_buy.order_number,
    )
    v_sell = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="0050330914999",
        amount_ves=105000.0,
        bank_fee_ves=0.0,
        total_debited_ves=105000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=dt2,
        verification_status="MATCHED",
        associated_order_number=o_sell.order_number,
    )
    m_pay = WalletMovement(
        user_id=1,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=15.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="PAY-1",
        status="SUCCESS",
        timestamp=datetime(2026, 10, 7, 16, 0),
    )
    db.add_all([o_buy, o_sell, v_buy, v_sell, m_pay])
    db.commit()

    eng = AccountingEngine(db=db, user_id=1)
    entries = eng.record_p2p_trade(o_buy, v_buy) + eng.record_p2p_trade(o_sell, v_sell)
    ledgers = eng.get_monthly_ledger_report(2026, 10, initial_balances={"1.1.01": 5000.0, "1.1.05": 0.0})
    tax_results = FIFOCostMethod(fallback_bcv_rate=900.0).process_orders([o_buy, o_sell])

    ws_map = {}

    def _get_or_create_ws(title, rows=100, cols=20):
        if title not in ws_map:
            ws_map[title] = _make_real_id_worksheet(100 + len(ws_map) + 1, title)
        return ws_map[title]

    mock_sh = MagicMock()
    mock_sh.worksheets.side_effect = lambda: list(ws_map.values())
    mock_sh.add_worksheet.side_effect = lambda title, rows=100, cols=20: _get_or_create_ws(title, rows, cols)

    mock_client = MagicMock()
    mock_client.open_by_key.return_value = mock_sh

    exporter = SheetsExporter(credentials_json={"type": "service_account"})
    exporter._get_client = MagicMock(return_value=mock_client)  # type: ignore[method-assign]

    assert exporter.export("sheet-1", tax_results) is True
    assert exporter.export_accounting("sheet-1", entries, ledgers) is True
    assert exporter.export_period_supplements(
        "sheet-1",
        period="2026-10",
        orders=[o_buy, o_sell],
        wallet_movements=[m_pay],
        vouchers=[v_buy, v_sell],
        tax_results=tax_results,
        initial_usdt=0.0,
        initial_usdt_cost_ves=0.0,
        bcv_rate=900.0,
    ) is True

    # Libro Diario tiene fórmulas =SUM(...) en SUMAS IGUALES y value_input_option="USER_ENTERED"
    diario_ws = ws_map["Libro Diario"]
    diario_rows = diario_ws.append_rows.call_args[0][0]
    assert diario_ws.append_rows.call_args[1].get("value_input_option") == "USER_ENTERED"
    assert str(diario_rows[-1][4]).startswith("=SUM(E2:E")
    assert str(diario_rows[-1][5]).startswith("=SUM(F2:F")

    # Libro Mayor incluye fila TOTALES DEL PERÍODO con =SUM(...)
    mayor_ws = ws_map["Libro Mayor"]
    mayor_rows = mayor_ws.append_rows.call_args[0][0]
    assert mayor_rows[-1][1] == "TOTALES DEL PERÍODO"
    assert str(mayor_rows[-1][3]).startswith("=SUM(D2:D")

    # Kardex USDT creado y refleja comisiones P2P exactas: 100 - 100 + 15 - 0.50 = 14.50 USDT
    kardex_ws = ws_map["Kardex USDT"]
    kardex_rows = kardex_ws.append_rows.call_args[0][0]
    k_dict = {r[0]: r[1] for r in kardex_rows[1:]}
    assert k_dict["(=) Inventario Final Teórico USDT"] == pytest.approx(14.50, abs=0.0001)

    # batch_update consolidado llamado con locale es_VE, America/Caracas, header oscuro, frozenRowCount=1, widths & formats
    assert mock_sh.batch_update.called
    all_reqs = [req for call in mock_sh.batch_update.call_args_list for req in call[0][0]["requests"]]
    assert any(
        r.get("updateSpreadsheetProperties", {}).get("properties", {}).get("locale") == "es_VE"
        and r.get("updateSpreadsheetProperties", {}).get("properties", {}).get("timeZone") == "America/Caracas"
        for r in all_reqs
    )
    assert any(
        r.get("updateSheetProperties", {}).get("properties", {}).get("gridProperties", {}).get("frozenRowCount") == 1
        for r in all_reqs
    )
    assert any(
        r.get("repeatCell", {}).get("cell", {}).get("userEnteredFormat", {}).get("numberFormat", {}).get("pattern") == "@"
        for r in all_reqs
    )
    assert any(
        r.get("updateBorders", {}).get("bottom", {}).get("style") == "DOUBLE"
        for r in all_reqs
    )


def test_sync_user_sheets_now_scopes_period_and_auto_detects_active_month(db):
    user = User(
        username="sheets_user",
        email="sheets@test.local",
        password_hash=AuthService.hash_password("Pass12345!"),
        role="TRADER",
        is_active=True,
        google_sheet_id="1PeriodSyncSheetXYZ",
        google_auth_type="SERVICE_ACCOUNT",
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
            initial_banks_json=json.dumps({"Mercantil": 15000.0}),
        )
    )
    o_buy = Order(
        user_id=user.id,
        order_number="SH-ORD-BUY",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100000.0,
        crypto_amount=100.0,
        unit_price=1000.0,
        fee_crypto=0.25,
        fee_fiat=250.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 5, 16, 0),
    )
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="SH-REF-1",
        amount_ves=100000.0,
        bank_fee_ves=0.0,
        total_debited_ves=100000.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 5, 16, 5),
        verification_status="MATCHED",
        associated_order_number="SH-ORD-BUY",
    )
    db.add_all([o_buy, v_buy])
    db.commit()
    AccountingEngine(db=db, user_id=user.id).record_p2p_trade(o_buy, v_buy)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    captured: dict = {}

    def _fake_export_acc(self, sheet_id, journal_entries, ledger_summaries):
        captured["journal_count"] = len(journal_entries)
        captured["ledgers"] = {s.account_code: s for s in ledger_summaries}
        return True

    def _fake_supplements(self, sheet_id, **kwargs):
        captured["supplements_period"] = kwargs.get("period")
        captured["supplements_orders"] = len(kwargs.get("orders") or [])
        return True

    fake_settings = Settings(
        MASTER_ENCRYPTION_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        JWT_SECRET_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    app.dependency_overrides[get_settings] = lambda: fake_settings

    try:
        with (
            patch("src.reporting.sheets_exporter.SheetsExporter.export", return_value=True),
            patch("src.reporting.sheets_exporter.SheetsExporter.export_accounting", autospec=True, side_effect=_fake_export_acc),
            patch("src.reporting.sheets_exporter.SheetsExporter.export_period_supplements", autospec=True, side_effect=_fake_supplements),
        ):
            res = _request(app, "POST", "/api/settings/sheets/sync")
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["period"] == "2026-10"
    assert "2026-10" in body["message"]
    assert captured["supplements_period"] == "2026-10"
    assert captured["supplements_orders"] == 1
    assert captured["journal_count"] > 0
    assert captured["ledgers"]["1.1.01"].initial_balance == pytest.approx(15000.0)
    assert captured["ledgers"]["1.1.05"].initial_balance == pytest.approx(9000.0)


def test_sheets_exporter_supplements_supports_avg_and_safe_id_text(db):
    from src.reporting.sheets_exporter import _safe_id_cell_text

    assert _safe_id_cell_text("2026-10") == "'2026-10"
    assert _safe_id_cell_text("00123456") == "'00123456"
    assert _safe_id_cell_text("22935857909910634496") == "'22935857909910634496"

    ws_map: dict[str, MagicMock] = {}

    def _get_ws(title, rows=100, cols=20):
        if title not in ws_map:
            ws_map[title] = _make_real_id_worksheet(300 + len(ws_map) + 1, title)
        return ws_map[title]

    mock_sh = MagicMock()
    mock_sh.worksheets.side_effect = lambda: list(ws_map.values())
    mock_sh.add_worksheet.side_effect = lambda title, rows=100, cols=20: _get_ws(title, rows, cols)
    mock_client = MagicMock()
    mock_client.open_by_key.return_value = mock_sh
    exporter = SheetsExporter(credentials_json={"type": "service_account"})
    exporter._get_client = MagicMock(return_value=mock_client)  # type: ignore[method-assign]

    o_buy = Order(
        order_number="22935857909910634496",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100000.0,
        crypto_amount=100.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 10, 5, 16, 0),
    )
    ok = exporter.export_period_supplements(
        sheet_id="fake-sheet-id",
        period="2026-10",
        orders=[o_buy],
        wallet_movements=[],
        vouchers=[],
        tax_results=[],
        bcv_rate=900.0,
        cost_method="AVG",
    )
    assert ok is True
    p2p_rows = ws_map["Detalle P2P"].append_rows.call_args[0][0]
    assert p2p_rows[1][1] == "'22935857909910634496"


def test_sheets_exporter_neutralizes_formula_injection_cwe1236(db):
    from src.reporting.sheets_exporter import _safe_cell_text

    assert _safe_cell_text('=IMPORTXML("http://evil.local")') == '\'=IMPORTXML("http://evil.local")'
    assert _safe_cell_text("+cmd|'/C calc'!A0") == "'+cmd|'/C calc'!A0"
    assert _safe_cell_text("-2+3+cmd") == "'-2+3+cmd"
    assert _safe_cell_text("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert _safe_cell_text("-") == "-"
    assert _safe_cell_text("-1250.50") == "-1250.50"
    assert _safe_cell_text("Pago Banesco ref 1234") == "Pago Banesco ref 1234"
