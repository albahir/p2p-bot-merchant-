"""Pruebas TDD de invariantes contables y tributarias (Auditoría CPA Venezuela y Paridad E2E).

Cubre los 5 hallazgos críticos/altos/medios y las 4 pruebas de invariantes:
1. Inventario físico USDT vs lotes FIFO/AVG y ecuación de caja sin doble deducción 5.1.02.
2. Partida doble formal en SELL (4.1.01 Ingresos P2P y 6.1.01 Costo de Ventas) sin saldo negativo en 1.1.05.
3. Homologación cambiaria BCV vs costo histórico en gastos P2P/retiros y documentación SENIAT.
4. Consistencia de KPIs /orders (avg_unit_price servidor y filtros sincronizados en /fiscal/summary).
5. SpreadMonitor sin doble comisión bancaria en venta (bank_fee_sell_ves == 0.0).
6. Brechas SPE: anticipo quincenal ISLR 1% (Q1/Q2 VET) y trazabilidad IGTF 3% en billetera.
"""

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.core.spread_monitor import SpreadMonitor
from src.data.database import Base
from src.data.models import AccountingPeriodBalance, BankVoucher, Order, User
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.excel_reporter import ExcelReporter
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.tax_engine import FIFOCostMethod, WeightedAverageCostMethod
from tests.e2e.test_user_simulation_audit import _request

VET_TZ = timezone(timedelta(hours=-4))


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def _seed_prueba_1_data(db, user_id: int):
    # Compra 1: 100.00 USDT @ 1,000 (100,000 Bs), Binance fee 0.25 USDT (250 Bs ref), Banco 300 Bs
    # Compra 2: 100.00 USDT @ 1,050 (105,000 Bs), Binance fee 0.25 USDT (262.50 Bs ref), Banco 315 Bs
    # Venta 1:  150.00 USDT @ 1,100 (165,000 Bs), Binance fee 0.375 USDT (412.50 Bs ref), Banco 0 Bs
    dt1 = datetime(2026, 11, 5, 16, 0)   # 12:00 VET
    dt2 = datetime(2026, 11, 10, 16, 0)  # 12:00 VET
    dt3 = datetime(2026, 11, 18, 16, 0)  # 12:00 VET (Q2)

    o_b1 = Order(
        user_id=user_id,
        order_number="P1-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=100_000.0,
        crypto_amount=100.0,
        unit_price=1000.0,
        fee_crypto=0.25,
        fee_fiat=250.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=dt1,
    )
    o_b2 = Order(
        user_id=user_id,
        order_number="P1-BUY-2",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=105_000.0,
        crypto_amount=100.0,
        unit_price=1050.0,
        fee_crypto=0.25,
        fee_fiat=262.50,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=dt2,
    )
    o_s1 = Order(
        user_id=user_id,
        order_number="P1-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=165_000.0,
        crypto_amount=150.0,
        unit_price=1100.0,
        fee_crypto=0.375,
        fee_fiat=412.50,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=dt3,
    )

    v_b1 = BankVoucher(
        user_id=user_id,
        bank_name="Banesco",
        reference_number="100001",
        amount_ves=100_000.0,
        bank_fee_ves=300.0,
        total_debited_ves=100_300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=dt1,
        verification_status="MATCHED",
        associated_order_number="P1-BUY-1",
    )
    v_b2 = BankVoucher(
        user_id=user_id,
        bank_name="Banesco",
        reference_number="100002",
        amount_ves=105_000.0,
        bank_fee_ves=315.0,
        total_debited_ves=105_315.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=dt2,
        verification_status="MATCHED",
        associated_order_number="P1-BUY-2",
    )
    v_s1 = BankVoucher(
        user_id=user_id,
        bank_name="Banesco",
        reference_number="100003",
        amount_ves=165_000.0,
        bank_fee_ves=0.0,
        total_debited_ves=165_000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=dt3,
        verification_status="MATCHED",
        associated_order_number="P1-SELL-1",
    )
    db.add_all([o_b1, o_b2, o_s1, v_b1, v_b2, v_s1])
    db.commit()
    return [o_b1, o_b2, o_s1], [v_b1, v_b2, v_s1]


def test_prueba_1_physical_inventory_matches_fifo_open_lots_and_cash_equation(db):
    user = User(
        username="cpa_p1",
        email="cpa1@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        tax_id="V-18000111-2",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Banesco": 300000.0}',
        )
    )
    db.commit()

    orders, _vouchers = _seed_prueba_1_data(db, user.id)

    # 1. FIFO exacto: 99.75 + 99.75 - 150.00 - 0.375 = 49.125 USDT abiertos
    fifo = FIFOCostMethod(fallback_bcv_rate=900.0)
    results = fifo.process_orders(orders)
    assert len(results) == 1
    assert sum(lot.crypto_amount for lot in fifo.open_lots) == pytest.approx(49.125, abs=1e-6)
    assert fifo.open_crypto_total == pytest.approx(49.125, abs=1e-6)
    assert fifo.open_cost_total_ves == pytest.approx(51_710.53, abs=0.02)

    # AVG también debe conservar exactamente 49.125 USDT físicos
    avg = WeightedAverageCostMethod(fallback_bcv_rate=900.0)
    avg.process_orders(orders)
    assert avg.open_crypto_total == pytest.approx(49.125, abs=1e-6)

    # 2. FiscalReconciler y LiveBalance coinciden en 49.1250 USDT
    recon = FiscalReconciler(db, user_id=user.id).reconcile_period(
        period="2026-11",
        initial_balance=0.0,
        initial_bcv_rate=900.0,
        cost_method="FIFO",
    )
    assert recon.calculated_final_balance == pytest.approx(49.125, abs=1e-4)

    # Ecuación de caja vs utilidad: (Efectivo Final + Inv Final al Costo) - Efectivo Inicial == Net Profit
    initial_cash = 300_000.0
    final_cash = 300_000.0 - 100_300.0 - 105_315.0 + 165_000.0  # 259,385.00
    expected_cash_profit = (final_cash + fifo.open_cost_total_ves) - initial_cash  # 11,095.53
    assert recon.net_profit_ves == pytest.approx(expected_cash_profit, abs=0.02)


def test_finding_2_formal_double_entry_4101_6101_and_zero_balance_plug(db, tmp_path):
    user = User(
        username="cpa_p2",
        email="cpa2@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        tax_id="V-18000111-2",
        preferred_banks_json='["Banesco"]',
        bank_balances_json='{"Banesco": 300000.0}',
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Banesco": 300000.0}',
        )
    )
    db.commit()

    orders, vouchers = _seed_prueba_1_data(db, user.id)
    eng = AccountingEngine(db=db, user_id=user.id)
    for o, v in zip(orders, vouchers, strict=True):
        eng.record_p2p_trade(o, v)

    # No debe emitirse 5.1.02 en BUY, y SELL debe separar 4.1.01 (Ingresos) y 6.1.01 (Costo Ventas)
    sell_entries = [e for e in eng.journal_repo.list_entries(user_id=user.id) if e.order_number == "P1-SELL-1"]
    sell_codes = {e.account_code: (e.debit, e.credit) for e in sell_entries}
    assert sell_codes["1.1.01"] == pytest.approx((165_000.0, 0.0), abs=0.01)
    assert sell_codes["4.1.01"] == pytest.approx((0.0, 165_000.0), abs=0.01)
    assert sell_codes["6.1.01"] == pytest.approx((152_894.74, 0.0), abs=0.02)
    assert "5.1.02" in sell_codes and sell_codes["5.1.02"][0] == pytest.approx(394.74, abs=0.02)

    ledgers = {
        s.account_code: s
        for s in eng.get_monthly_ledger_report(
            year=2026,
            month=11,
            initial_balances={"1.1.01": 300_000.0, "1.1.05": 0.0},
        )
    }
    # 1.1.05 jamás negativo: queda al costo FIFO exacto (51,710.53 Bs)
    assert ledgers["1.1.05"].final_balance == pytest.approx(51_710.53, abs=0.05)
    assert ledgers["4.1.01"].final_balance == pytest.approx(165_000.0, abs=0.01)
    assert ledgers["6.1.01"].final_balance == pytest.approx(152_894.74, abs=0.02)
    assert ledgers["5.1.02"].final_balance == pytest.approx(394.74, abs=0.02)
    assert ledgers["5.2.01"].final_balance == pytest.approx(615.00, abs=0.01)

    # Excel + SENIAT + Balance General SIN cuenta parche 3.2.02
    results = FIFOCostMethod(fallback_bcv_rate=900.0).process_orders(orders)
    xl_path = str(tmp_path / "prueba1_4.xlsx")
    ExcelReporter.generate_accounting_report(
        journal_entries=eng.journal_repo.list_entries(user_id=user.id),
        ledger_summaries=list(ledgers.values()),
        vouchers=vouchers,
        output_path=xl_path,
        tax_results=results,
        orders=orders,
        period="2026-11",
        initial_usdt=0.0,
        initial_usdt_cost_ves=0.0,
        initial_ves=300_000.0,
        bcv_rate=900.0,
        cost_method="FIFO",
    )
    df_bg = pd.read_excel(xl_path, sheet_name="Balance General (VEN-NIF 12)")
    bg_map = dict(zip(df_bg["Rubro (BA VEN-NIF N° 12)"], df_bg["Monto (VES)"], strict=False))
    assert float(bg_map["3.2.02 Ajustes de Arqueo / Tránsito Bancario"]) == pytest.approx(0.0, abs=0.02)
    assert float(bg_map["TOTAL ACTIVO (VES)"]) == pytest.approx(float(bg_map["TOTAL PASIVO + PATRIMONIO (VES)"]), abs=0.02)

    df_sen = pd.read_excel(xl_path, sheet_name="Resumen Ejecutivo SENIAT")
    sen_map = dict(zip(df_sen["Ítem"].astype(str), df_sen["Monto / Valor"], strict=False))
    assert float(sen_map["712"]) + float(sen_map["713 / 715"]) - float(sen_map["717"]) == pytest.approx(
        float(sen_map["718 / 734"]), abs=0.02
    )


def test_finding_5_spread_monitor_no_bank_fee_on_sell():
    calc = SpreadMonitor.calculate_cycle_net_profit(
        crypto_amount=1000.0,
        buy_price=840.0,
        sell_price=855.0,
        binance_maker_fee_pct=0.0025,
        bank_fee_pct=0.003,
    )
    assert calc.bank_fee_buy_ves == pytest.approx(2520.0, abs=0.01)
    assert calc.bank_fee_sell_ves == 0.0
    expected_net = round(855_000.0 - (840_000.0 + (855_000.0 * 0.0025) + 2520.0), 2)
    assert calc.net_profit_ves == pytest.approx(expected_net, abs=0.01)


def test_finding_4_orders_and_fiscal_kpis_sync_across_filters_and_pagination(db):
    user = User(
        username="kpi_sync",
        email="kpi@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    # Orden vieja de Septiembre + dos BUY en Nov Q1 + cero ventas
    db.add_all(
        [
            Order(
                user_id=user.id,
                order_number="SEP-OLD-1",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                fiat_amount=1000.0,
                crypto_amount=1.0,
                unit_price=1000.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=900.0,
                order_status="COMPLETED",
                payment_method="Banesco",
                created_at=datetime(2026, 9, 22, 16, 0),
            ),
            Order(
                user_id=user.id,
                order_number="NOV-BUY-1",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                fiat_amount=20_000.0,
                crypto_amount=20.0,
                unit_price=1000.0,
                fee_crypto=0.05,
                fee_fiat=50.0,
                bcv_rate=920.0,
                order_status="COMPLETED",
                payment_method="Mercantil",
                created_at=datetime(2026, 11, 5, 16, 0),
            ),
            Order(
                user_id=user.id,
                order_number="NOV-BUY-2",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                fiat_amount=22_000.0,
                crypto_amount=20.0,
                unit_price=1100.0,
                fee_crypto=0.05,
                fee_fiat=55.0,
                bcv_rate=920.0,
                order_status="COMPLETED",
                payment_method="Banesco",
                created_at=datetime(2026, 11, 10, 16, 0),
            ),
        ]
    )
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    # 1. Con page_size=1, filtered_avg_unit_price debe usar TODAS las filas filtradas de Noviembre (42,000 / 40 = 1,050.00)
    ord_res = _request(app, "GET", "/api/orders?page=1&page_size=1&date_from=2026-11-01&date_to=2026-11-30")
    assert ord_res.status_code == 200
    body = ord_res.json()
    assert body["filtered_completed_count"] == 2
    assert body["filtered_volume_usdt"] == pytest.approx(40.0, abs=0.01)
    assert body["filtered_volume_ves"] == pytest.approx(42_000.0, abs=0.01)
    assert body["filtered_avg_unit_price"] == pytest.approx(1050.0, abs=0.01)

    # 2. /api/fiscal/summary filtrado por date_from/date_to debe coincidir con /orders y marcar 0.00 neto sin ventas ni gastos bancarios
    from unittest.mock import patch

    with patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=920.0):
        fs_res = _request(
            app,
            "GET",
            "/api/fiscal/summary?period=2026-11&date_from=2026-11-01&date_to=2026-11-30&cost_method=FIFO",
        )
    assert fs_res.status_code == 200
    fs = fs_res.json()
    assert fs["volume_operated"] == pytest.approx(40.0, abs=0.01)
    assert fs["volume_operated_ves"] == pytest.approx(42_000.0, abs=0.01)
    assert fs["avg_unit_price"] == pytest.approx(1050.0, abs=0.01)
    assert fs["net_profit_ves"] == pytest.approx(0.0, abs=0.01)


def test_spe_biweekly_advance_1pct_and_igtf_wallet_scope(db):
    from src.reporting.islr_calculator import compute_spe_biweekly_metrics

    user = User(
        username="spe_corp",
        email="spe@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        tax_id="J-50732610-1",
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    orders, _ = _seed_prueba_1_data(db, user.id)
    # P1-SELL-1 es el 18/11 VET (Q2): 165,000 Bs -> 1% anticipo Q2 = 1,650.00 Bs (Q1 = 0.00)
    biweekly = compute_spe_biweekly_metrics(orders=orders, year=2026, month=11)
    assert biweekly.q1_gross_revenue_ves == pytest.approx(0.0, abs=0.01)
    assert biweekly.q1_advance_1pct_ves == pytest.approx(0.0, abs=0.01)
    assert biweekly.q2_gross_revenue_ves == pytest.approx(165_000.0, abs=0.01)
    assert biweekly.q2_advance_1pct_ves == pytest.approx(1650.0, abs=0.01)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    wm_res = _request(
        app,
        "POST",
        "/api/accounting/wallet-movements",
        json={
            "movement_type": "WITHDRAWAL",
            "asset": "USDT",
            "amount": 100.0,
            "fee": 1.0,
            "channel": "BINANCE_PAY",
            "counterparty": "Proveedor Caracas",
            "note": "Pago hosting",
            "date_vet": "2026-11-18",
            "transfer_scope": "THIRD_PARTY_PAYMENT",
        },
    )
    assert wm_res.status_code == 200
    assert wm_res.json()["transfer_scope"] == "THIRD_PARTY_PAYMENT"


def test_non_usdt_asset_peps_and_unvalued_igtf_counter():
    from datetime import UTC, datetime

    from src.data.models import Order, WalletMovement
    from src.reporting.islr_calculator import compute_spe_biweekly_metrics
    from src.reporting.tax_engine import FIFOCostMethod

    orders = [
        Order(
            order_number="BTC-BUY-1",
            trade_type="BUY",
            asset="BTC",
            fiat="VES",
            fiat_amount=100_000.0,
            crypto_amount=1.0,
            unit_price=100_000.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 11, 2, 15, 0, tzinfo=UTC),
        ),
        Order(
            order_number="USDT-BUY-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=1_000.0,
            crypto_amount=1.0,
            unit_price=1_000.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 11, 2, 16, 0, tzinfo=UTC),
        ),
        Order(
            order_number="BTC-SELL-1",
            trade_type="SELL",
            asset="BTC",
            fiat="VES",
            fiat_amount=60_000.0,
            crypto_amount=0.5,
            unit_price=120_000.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            created_at=datetime(2026, 11, 3, 15, 0, tzinfo=UTC),
        ),
    ]
    fifo_btc = FIFOCostMethod()
    btc_res = fifo_btc.process_orders(orders, asset="BTC")
    assert len(btc_res) == 1
    assert btc_res[0].order_number == "BTC-SELL-1"
    assert btc_res[0].acquisition_cost_fiat == pytest.approx(50_000.0, abs=0.01)

    unvalued_wd = WalletMovement(
        txid="TP-UNVAL-1",
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=25.0,
        fee=0.0,
        status="COMPLETED",
        note="[Tercero · IGTF 3%] Pago sin tasa",
        timestamp=datetime(2026, 11, 10, 15, 0, tzinfo=UTC),
    )
    nat_spe = compute_spe_biweekly_metrics(
        orders=[orders[2]],
        wallet_movements=[unvalued_wd],
        year=2026,
        month=11,
        bcv_rate=0.0,
        tax_id="V-18500123-4",
        spe_qualified=True,
        net_profit_ves=100.0,
    )
    assert nat_spe.igtf_unvalued_count == 1
    assert "Persona Natural SPE" in nat_spe.spe_regime_warning
    assert "Persona Jurídica" not in nat_spe.spe_regime_warning

    non_spe = compute_spe_biweekly_metrics(
        orders=[orders[2]],
        year=2026,
        month=11,
        bcv_rate=900.0,
        tax_id="J-50732610-1",
        spe_qualified=False,
        net_profit_ves=10.0,
    )
    assert non_spe.spe_advance_applicable is False
    assert non_spe.spe_advance_exceeds_margin is False
    assert "Alerta de flujo de caja" not in non_spe.spe_regime_warning
