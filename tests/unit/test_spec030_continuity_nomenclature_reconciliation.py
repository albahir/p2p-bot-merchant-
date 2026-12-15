"""Pruebas TDD (SPEC-030):
1. Continuidad contable automática entre meses (USDT + Bancos VES) en curso y tras Cerrar mes.
2. Blindaje anti-doble conteo PEPS (FIFO) heredando lotes reales remanentes del mes N en N+1.
3. Nomenclatura VEN-NIF / SENIAT:
   - 1.1.01 consolidada como 'Bancos Nacionales (VES)' en Libro Mayor (BDV + Mercantil).
   - 3.1.01 dinámica: Persona Natural ('Patrimonio / Cuenta Capital del Comerciante') vs Jurídica.
   - 1.1.09 para nuevos débitos por conciliar (reemplazando 5.2.02 con retrocompatibilidad).
4. Detección automática de traspasos entre bancos propios (BDV -> Mercantil ±24h, 0% comisión).
5. Conciliación fraccionada N-a-1 (2 transferencias contra 1 orden P2P sin duplicar 6.1.01 ni 5.1.02).
6. Filtro bank_reconciliation en GET /api/orders.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.data.database import Base
from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    JournalEntry,
    Order,
    User,
)
from src.integrations.statement_importer import BankStatementImporter, StatementCommitRow
from src.reporting.accounting_engine import AccountingEngine
from tests.e2e.test_user_simulation_audit import _request

VET_TZ = timezone(timedelta(hours=-4))


def _make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_local()


def _seed_user(db, username: str = "spec030_user", tax_id: str = "V-18500200") -> User:
    user = User(
        username=username,
        email=f"{username}@audit.local",
        password_hash="hashed",
        role="TRADER",
        is_active=True,
        tax_id=tax_id,
        spe_qualified=False,
        preferred_banks_json='["Banco de Venezuela", "Mercantil", "Banesco"]',
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_app(db, user: User):
    app = create_app(skip_lifespan=True)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    return app


def test_automatic_monthly_continuity_and_zero_double_counting_fifo():
    """Mes N con 25.74 USDT y Bs. 15.000,00 en BDV arrastra automáticamente a N+1 sin duplicar lotes FIFO."""
    db = _make_session()
    user = _seed_user(db, username="cont_fifo_u")
    app = _make_app(db, user)

    # Noviembre 2026 (Mes N): Apertura manual Bs. 40.740,00 en BDV y 0 USDT.
    # Dos compras para probar conservación exacta de lotes FIFO:
    # Compra 1: 15.74 USDT netos a Bs. 1.000/USDT = Bs. 15.740
    # Compra 2: 10.00 USDT netos a Bs. 1.000/USDT (con 0 fee) = Bs. 10.000
    # Total pagado BDV = 25.740 -> BDV cierra con 40.740 - 25.740 = Bs. 15.000,00 y 25.74 USDT.
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Banco de Venezuela": 40740.0}',
            is_manual_opening=True,
            is_closed=False,
        )
    )
    o1 = Order(
        user_id=user.id,
        order_number="ORD-NOV-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=15_740.0,
        crypto_amount=15.74,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banco de Venezuela",
        created_at=datetime(2026, 11, 5, 16, 0),
    )
    o2 = Order(
        user_id=user.id,
        order_number="ORD-NOV-2",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=10_000.0,
        crypto_amount=10.00,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banco de Venezuela",
        created_at=datetime(2026, 11, 12, 16, 0),
    )
    v1 = BankVoucher(
        user_id=user.id,
        bank_name="Banco de Venezuela",
        reference_number="REF-NOV-1",
        amount_ves=15_740.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number="ORD-NOV-1",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 11, 5, 16, 0),
    )
    v2 = BankVoucher(
        user_id=user.id,
        bank_name="Banco de Venezuela",
        reference_number="REF-NOV-2",
        amount_ves=10_000.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number="ORD-NOV-2",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 11, 12, 16, 0),
    )
    db.add_all([o1, o2, v1, v2])
    db.commit()
    db.refresh(o1)
    db.refresh(o2)
    db.refresh(v1)
    db.refresh(v2)

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(o1, v1)
    eng.record_p2p_trade(o2, v2)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 960.0},
        ),
    ):
        # Diciembre 2026 (Mes N+1 abierto): NO tiene registro manual -> debe heredar automáticamente
        cfg_res = _request(app, "GET", "/api/accounting/period-config?year=2026&month=12")
        assert cfg_res.status_code == 200
        cfg = cfg_res.json()
        assert cfg["source"] == "carried_over"
        assert cfg["carried_from"] == "2026-11"
        assert cfg["initial_usdt"] == pytest.approx(25.74, abs=0.001)
        assert cfg["initial_usdt_cost_ves"] == pytest.approx(25_740.0, abs=0.01)
        assert cfg["initial_banks"]["Banco de Venezuela"] == pytest.approx(15_000.0, abs=0.01)

        live_res = _request(app, "GET", "/api/accounting/balances/live?year=2026&month=12")
        assert live_res.status_code == 200
        live = live_res.json()
        assert live["initial_usdt"] == pytest.approx(25.74, abs=0.001)
        assert live["theoretical_usdt"] == pytest.approx(25.74, abs=0.001)
        assert live["total_initial_ves"] == pytest.approx(15_000.0, abs=0.01)

        ledger_res = _request(app, "GET", "/api/accounting/ledger?year=2026&month=12")
        assert ledger_res.status_code == 200
        by_acc = {row["account_code"]: row for row in ledger_res.json()}
        assert by_acc["1.1.01"]["initial_balance"] == pytest.approx(15_000.0, abs=0.01)
        assert by_acc["1.1.05"]["initial_balance"] == pytest.approx(25_740.0, abs=0.01)

        # Registrar VENTA en Diciembre de 20.00 USDT @ Bs. 1.200 = Bs. 24.000
        # Costo FIFO esperado = 20.00 * 1.000 = 20.000 -> Ganancia bruta = Bs. 4.000 (NUNCA duplicar 25.74+25.74)
        o_dec = Order(
            user_id=user.id,
            order_number="ORD-DEC-SELL-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=24_000.0,
            crypto_amount=20.00,
            unit_price=1_200.0,
            fee_crypto=0.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            payment_method="Banco de Venezuela",
            created_at=datetime(2026, 12, 3, 16, 0),
        )
        v_dec = BankVoucher(
            user_id=user.id,
            bank_name="Banco de Venezuela",
            reference_number="REF-DEC-1",
            amount_ves=24_000.0,
            bank_fee_ves=0.0,
            payment_method="TRANSFERENCIA",
            movement_type="CREDIT",
            associated_order_number="ORD-DEC-SELL-1",
            verification_status="MATCHED",
            voucher_date=datetime(2026, 12, 3, 16, 0),
        )
        db.add_all([o_dec, v_dec])
        db.commit()
        db.refresh(o_dec)
        db.refresh(v_dec)
        eng.record_p2p_trade(o_dec, v_dec)

        fiscal_dec = _request(app, "GET", "/api/fiscal/summary?period=2026-12&cost_method=FIFO")
        assert fiscal_dec.status_code == 200
        fbody = fiscal_dec.json()
        assert fbody["initial_balance"] == pytest.approx(25.74, abs=0.001)
        assert fbody["calculated_final_balance"] == pytest.approx(5.74, abs=0.001)
        assert fbody["gross_peps_profit_ves"] == pytest.approx(4_000.0, abs=0.01)
        assert fbody["acquisition_cost_ves"] == pytest.approx(20_000.0, abs=0.01)

        # Ahora cerrar Noviembre con valores reales -> Diciembre debe reflejarlos automáticamente
        close_res = _request(
            app,
            "PUT",
            "/api/accounting/period-config",
            json={
                "year": 2026,
                "month": 11,
                "initial_usdt": 0.0,
                "initial_usdt_cost_ves": 0.0,
                "initial_banks": {"Banco de Venezuela": 40740.0},
                "actual_final_usdt": 25.74,
                "actual_final_banks": {"Banco de Venezuela": 15000.0},
                "mark_closed": True,
                "is_manual_opening": True,
            },
        )
        assert close_res.status_code == 200
        dec_after_close = _request(app, "GET", "/api/accounting/period-config?year=2026&month=12").json()
        assert dec_after_close["initial_usdt"] == pytest.approx(25.74, abs=0.001)
        assert dec_after_close["initial_banks"]["Banco de Venezuela"] == pytest.approx(15_000.0, abs=0.01)


def test_ledger_nomenclature_1101_consolidated_3101_dynamic_and_1109_unmatched_debit():
    """Verifica 1.1.01 consolidado en Mayor, 3.1.01 PN vs PJ, y 1.1.09 en débitos no conciliados."""
    db = _make_session()
    user_pn = _seed_user(db, username="pn_user", tax_id="V-15222333")
    eng_pn = AccountingEngine(db=db, user_id=user_pn.id)

    # Crear 2 vouchers de distintos bancos (BDV primero, Mercantil después) y un débito unmatched
    v_bdv = BankVoucher(
        user_id=user_pn.id,
        bank_name="Banco de Venezuela",
        reference_number="BDV-001",
        amount_ves=5_000.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 12, 2, 16, 0),
    )
    v_mer = BankVoucher(
        user_id=user_pn.id,
        bank_name="Mercantil",
        reference_number="MER-002",
        amount_ves=8_000.0,
        bank_fee_ves=0.0,
        concept="Aporte de capital propio",
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 12, 3, 16, 0),
    )
    db.add_all([v_bdv, v_mer])
    db.commit()
    db.refresh(v_bdv)
    db.refresh(v_mer)

    unmatched_entries = eng_pn.record_unmatched_voucher(v_bdv)
    assert any(e.account_code == "1.1.09" for e in unmatched_entries)
    assert all(e.account_code != "5.2.02" for e in unmatched_entries)

    tr_entries = eng_pn.record_capital_transfer_voucher(v_mer)
    e_3101_pn = next(e for e in tr_entries if e.account_code == "3.1.01")
    assert e_3101_pn.account_name == "Patrimonio / Cuenta Capital del Comerciante"

    ledger_pn = eng_pn.get_monthly_ledger_report(year=2026, month=12)
    by_code_pn = {row.account_code: row for row in ledger_pn}
    assert by_code_pn["1.1.01"].account_name == "Bancos Nacionales (VES)"
    assert by_code_pn["3.1.01"].account_name == "Patrimonio / Cuenta Capital del Comerciante"
    assert by_code_pn["1.1.09"].account_name == "Egresos Bancarios por Conciliar"

    # Reclasificación del débito unmatched en 1.1.09 contra compra P2P debe acreditar 1.1.09
    ord_buy = Order(
        user_id=user_pn.id,
        order_number="ORD-RECLASS-1109",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=5_000.0,
        crypto_amount=5.0,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banco de Venezuela",
        created_at=datetime(2026, 12, 2, 16, 10),
    )
    db.add(ord_buy)
    db.commit()
    db.refresh(ord_buy)
    v_bdv.associated_order_number = ord_buy.order_number
    v_bdv.verification_status = "MATCHED"
    reclass_entries = eng_pn.record_p2p_trade(ord_buy, v_bdv)
    assert any(e.account_code == "1.1.09" and float(e.credit) == pytest.approx(5_000.0) for e in reclass_entries)
    assert any(e.account_code == "1.1.05" and float(e.debit) == pytest.approx(5_000.0) for e in reclass_entries)

    # Perfil Persona Jurídica (RIF J-...) debe mostrar Capital Social / Aportes de Accionistas
    user_pj = _seed_user(db, username="pj_user", tax_id="J-50112233-4")
    eng_pj = AccountingEngine(db=db, user_id=user_pj.id)
    v_pj = BankVoucher(
        user_id=user_pj.id,
        bank_name="Banesco",
        reference_number="BAN-999",
        amount_ves=10_000.0,
        bank_fee_ves=0.0,
        concept="Aporte socios",
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 12, 4, 16, 0),
    )
    db.add(v_pj)
    db.commit()
    db.refresh(v_pj)
    entries_pj = eng_pj.record_capital_transfer_voucher(v_pj)
    assert next(e for e in entries_pj if e.account_code == "3.1.01").account_name == (
        "Capital Social / Aportes de Accionistas"
    )


def test_auto_detect_interbank_transfer_bdv_mercantil_zero_fee():
    """Detecta traspaso propio BDV -> Mercantil por monto idéntico en ±24h y sugiere INTERNAL_TRANSFER con 0 comisión."""
    db = _make_session()
    user = _seed_user(db, username="traspaso_u")

    # Existente en BD: cargo (DEBIT) en BDV por Bs. 15.000,00 el 10/12 10:00 VET sin orden P2P
    v_bdv = BankVoucher(
        user_id=user.id,
        bank_name="Banco de Venezuela",
        reference_number="BDV-TRF-100",
        amount_ves=15_000.0,
        bank_fee_ves=0.0,
        concept="TRANSFERENCIA ENVIADA A OTRO BANCO",
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number=None,
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 12, 10, 14, 0),  # 10:00 VET
    )
    db.add(v_bdv)
    db.commit()
    db.refresh(v_bdv)

    importer = BankStatementImporter()
    # Extracto CSV entrante de Mercantil con abono (CREDIT) de Bs. 15.000,00 el 10/12 11:30 VET
    csv_bytes = (
        b"Fecha;Referencia;Descripcion;Monto\n"
        b"10/12/2026;MERC-7788;CREDITO POR TRANSFERENCIA RECIBIDA;15000,00\n"
    )

    preview = importer.preview_from_bytes(
        file_bytes=csv_bytes,
        filename="mercantil.csv",
        db=db,
        user_id=user.id,
        bank_name="Mercantil",
    )
    assert len(preview.rows) == 1
    row = preview.rows[0]
    assert row.suggested_action == "INTERNAL_TRANSFER"
    assert float(row.bank_fee_ves or 0.0) == pytest.approx(0.0, abs=0.01)
    assert row.matched_transfer_voucher_id == v_bdv.id
    assert "Banco de Venezuela" in (row.transfer_badge or row.notes or "")


def test_n_to_1_split_payments_match_single_order_without_duplicating_cogs_or_fee():
    """Conciliar 2 transferencias fraccionadas (40k + 60k) contra 1 orden SELL (100k) no duplica 6.1.01 ni 5.1.02."""
    db = _make_session()
    user = _seed_user(db, username="nto1_u")

    # Compra inicial: 100 USDT @ Bs. 800 = Bs. 80.000 (costo PEPS)
    ord_buy = Order(
        user_id=user.id,
        order_number="ORD-BUY-BASE",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=80_000.0,
        crypto_amount=100.0,
        unit_price=800.0,
        fee_crypto=0.0,
        bcv_rate=800.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 12, 1, 16, 0),
    )
    # Venta única: 99.75 USDT + 0.25 USDT fee_crypto = 100.00 USDT totales por Bs. 100.000
    ord_sell = Order(
        user_id=user.id,
        order_number="ORD-SELL-SPLIT",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=99.75,
        unit_price=1002.51,
        fee_crypto=0.25,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 12, 5, 16, 0),
    )
    db.add_all([ord_buy, ord_sell])
    db.commit()

    importer = BankStatementImporter()
    commit_res = importer.commit_rows(
        db=db,
        user_id=user.id,
        bank_name="Mercantil",
        rows=[
            StatementCommitRow(
                row_index=1,
                date_vet="2026-12-05",
                reference_number="PART-1",
                concept="PAGO FRACCION 1",
                movement_type="CREDIT",
                amount_ves=40_000.0,
                payment_method="TRANSFERENCIA",
                action="P2P_MATCH",
                order_number="ORD-SELL-SPLIT",
            ),
            StatementCommitRow(
                row_index=2,
                date_vet="2026-12-05",
                reference_number="PART-2",
                concept="PAGO FRACCION 2",
                movement_type="CREDIT",
                amount_ves=60_000.0,
                payment_method="TRANSFERENCIA",
                action="P2P_MATCH",
                order_number="ORD-SELL-SPLIT",
            ),
        ],
    )
    assert commit_res.matched_orders == 2

    entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).all()
    sum_4101 = sum(float(e.credit) for e in entries if e.account_code == "4.1.01")
    sum_1101_deb = sum(float(e.debit) for e in entries if e.account_code == "1.1.01")
    sum_6101 = sum(float(e.debit) for e in entries if e.account_code == "6.1.01")
    sum_5102 = sum(float(e.debit) for e in entries if e.account_code == "5.1.02")

    assert sum_1101_deb == pytest.approx(100_000.0, abs=0.01)
    assert sum_4101 == pytest.approx(100_000.0, abs=0.01)
    assert sum_6101 == pytest.approx(79_800.0, abs=0.01)
    assert sum_5102 == pytest.approx(200.0, abs=0.01)


def test_orders_api_filters_by_bank_reconciliation_status():
    """GET /api/orders soporta bank_reconciliation=RECONCILED y UNRECONCILED."""
    db = _make_session()
    user = _seed_user(db, username="orders_recon_u")
    app = _make_app(db, user)

    o_rec = Order(
        user_id=user.id,
        order_number="ORD-REC-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=10_000.0,
        crypto_amount=10.0,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 12, 5, 16, 0),
    )
    o_unrec = Order(
        user_id=user.id,
        order_number="ORD-UNREC-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=12_000.0,
        crypto_amount=12.0,
        unit_price=1_000.0,
        fee_crypto=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 12, 6, 16, 0),
    )
    v_rec = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="V-REC-1",
        amount_ves=10_000.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number="ORD-REC-1",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 12, 5, 16, 0),
    )
    db.add_all([o_rec, o_unrec, v_rec])
    db.commit()

    res_rec = _request(app, "GET", "/api/orders?bank_reconciliation=RECONCILED")
    assert res_rec.status_code == 200
    assert [i["order_number"] for i in res_rec.json()["items"]] == ["ORD-REC-1"]

    res_unrec = _request(app, "GET", "/api/orders?bank_reconciliation=UNRECONCILED")
    assert res_unrec.status_code == 200
    assert [i["order_number"] for i in res_unrec.json()["items"]] == ["ORD-UNREC-1"]
