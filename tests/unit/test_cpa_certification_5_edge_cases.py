"""Pruebas TDD de los 5 casos borde CPA y el Protocolo de Certificación en 4 pasos.

Valida:
1. Traspaso propio (DEPOSIT SELF_TRANSFER) con costo unitario real/arrastrado (sin ganancia ficticia BCV)
   y asientos formales 1.1.05 <-> 3.1.01 en Libro Diario/Mayor para DEPOSIT y WITHDRAWAL.
2. Identidad algebraica exacta SENIAT Casillas 712 + 713/715 - 717 == 718/734 == Mayor 6.1.01
   con error < Bs. 0,01 usando el costo histórico descargado FIFO para retiros.
3. Separación explícita entre comisiones deducidas (5.1.02 + 5.2.01) y comisiones incorporadas
   al costo / red (informativas) sin alterar net_profit_ves.
4. Bloqueo PEPS en UI cuando hay asientos sellados + asiento de ajuste automático ante carga
   retroactiva de compra/depósito anterior a una venta ya asentada.
5. Filtros de bank_vouchers_fees por tipo (BUY vs SELL), corte VET en MonthlyFiscalCloser y
   paridad completa de las 4 ecuaciones de certificación sobre un mes mixto completo.
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.data.database import Base
from src.data.models import BankVoucher, JournalEntry, Order, User, WalletMovement
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.monthly_closer import MonthlyFiscalCloser
from src.reporting.tax_engine import FIFOCostMethod
from tests.e2e.test_user_simulation_audit import _request

VET_TZ = timezone(timedelta(hours=-4))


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


def _inline_file_response_helper():
    import os

    async def _inline_file_response(self, scope, receive, send):
        stat_result = os.stat(self.path)
        self.set_stat_headers(stat_result)
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        await send({"type": "http.response.body", "body": Path(self.path).read_bytes(), "more_body": False})
        if self.background is not None:
            await self.background()

    return _inline_file_response


def test_certification_4_steps_full_mixed_month_and_carried_deposit_cost(db, tmp_path):
    """Protocolo de Certificación completo: Compra P2P + Depósito propio (costo real) + Retiro 3ro + Venta P2P + Traspaso propio."""
    user = User(
        username="cert_cpa",
        email="cert@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        full_name="Comercio Certificacion CA",
        tax_id="J-50732610-1",
        preferred_banks_json='["Banesco", "Mercantil"]',
        bank_balances_json='{"Banesco": 200000.0, "Mercantil": 100000.0}',
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    # Apertura 2026-11: 0 USDT y Bs. 300,000 en bancos
    cfg_res = _request(
        app,
        "PUT",
        "/api/accounting/period-config",
        json={
            "year": 2026,
            "month": 11,
            "initial_usdt": 0.0,
            "initial_usdt_cost_ves": 0.0,
            "initial_banks": {"Banesco": 200000.0, "Mercantil": 100000.0},
            "bcv_day1_rate": 900.0,
        },
    )
    assert cfg_res.status_code == 200

    # 1) Compra P2P (02/11 VET): 100 USDT @ 1,050 Bs (105,000 Bs), Binance fee 0.25 USDT (262.50 Bs inf), banco Banesco fee 315 Bs
    # Lot 1 real: 99.75 USDT a Bs. 105,000.00 (1,052.631579 Bs/USDT)
    dt_buy = datetime(2026, 11, 2, 16, 0)
    o_buy = Order(
        user_id=user.id,
        order_number="CERT-BUY-1",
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
        created_at=dt_buy,
    )
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Banesco",
        reference_number="880011",
        amount_ves=105_000.0,
        bank_fee_ves=315.0,
        total_debited_ves=105_315.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=dt_buy,
        verification_status="MATCHED",
        associated_order_number="CERT-BUY-1",
    )

    # 2) Venta P2P (18/11 VET, Q2): 120 USDT @ 1,100 Bs (132,000 Bs), Binance fee 0.30 USDT (0 banco)
    dt_sell = datetime(2026, 11, 18, 16, 0)
    o_sell = Order(
        user_id=user.id,
        order_number="CERT-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=132_000.0,
        crypto_amount=120.0,
        unit_price=1100.0,
        fee_crypto=0.30,
        fee_fiat=330.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=dt_sell,
    )
    v_sell = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="880022",
        amount_ves=132_000.0,
        bank_fee_ves=0.0,
        total_debited_ves=132_000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=dt_sell,
        verification_status="MATCHED",
        associated_order_number="CERT-SELL-1",
    )
    db.add_all([o_buy, o_sell, v_buy, v_sell])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(o_buy, v_buy)

    # 3) Depósito propio (05/11 VET): 50 USDT SELF_TRANSFER con costo real arrastrado = Bs. 1,040.00/USDT (52,000.00 Bs)
    # No debe usar BCV (900 = 45,000) ni generar ganancia cambiaria artificial de 7,000 Bs.
    dep_res = _request(
        app,
        "POST",
        "/api/accounting/wallet-movements",
        json={
            "movement_type": "DEPOSIT",
            "asset": "USDT",
            "amount": 50.0,
            "fee": 0.0,
            "channel": "BINANCE_PAY",
            "counterparty": "Spot Propia",
            "note": "Traspaso capital cripto propio",
            "date_vet": "2026-11-05",
            "transfer_scope": "SELF_TRANSFER",
            "unit_cost_ves": 1040.0,
        },
    )
    assert dep_res.status_code == 200
    assert dep_res.json()["unit_cost_ves"] == pytest.approx(1040.0, abs=0.01)

    # 4) Retiro / Pago a tercero (10/11 VET): 20.00 USDT + 1.00 USDT red = 21.00 USDT descargados del Lote 1 (1,052.631579 Bs/u = Bs. 22,105.26)
    with patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0):
        wdr_res = _request(
            app,
            "POST",
            "/api/accounting/wallet-movements",
            json={
                "movement_type": "WITHDRAWAL",
                "asset": "USDT",
                "amount": 20.0,
                "fee": 1.0,
                "channel": "TRC20",
                "counterparty": "Proveedor Hosting",
                "note": "Pago servidor",
                "date_vet": "2026-11-10",
                "transfer_scope": "THIRD_PARTY_PAYMENT",
            },
        )
    assert wdr_res.status_code == 200

    # Registrar venta P2P en Libro Diario (después del depósito y retiro)
    eng.record_p2p_trade(o_sell, v_sell)

    # 5) Traspaso bancario propio (+10,000 Bs en Mercantil -> 1.1.01 <-> 3.1.01)
    v_cap = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="CAP-1101",
        amount_ves=10_000.0,
        bank_fee_ves=0.0,
        total_debited_ves=10_000.0,
        payment_method="TRANSFER",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 11, 12, 16, 0),
        verification_status="INTERNAL_TRANSFER",
    )
    db.add(v_cap)
    db.commit()
    eng.record_capital_transfer_voucher(v_cap)

    # Cálculo esperado FIFO manual exacto:
    # Lot 1 (02/11): 99.75 @ 105,000 / 99.75 (1,052.631579)
    # Lot 2 (05/11): 50.00 @ 1,040.00 (52,000.00 Bs)
    # WDR (10/11): -21.00 del Lot 1 -> costo descargado = 21 * (105,000 / 99.75) = 22,105.263158 Bs; queda Lot 1: 78.75 USDT (82,894.736842 Bs)
    # SELL (18/11): vende 120 + 0.30 = 120.30 USDT:
    #   COGS 120 = 78.75 (82,894.736842) + 41.25 @ 1,040 (42,900.00) = 125,794.74 Bs
    #   Fee SELL 0.30 = 0.30 @ 1,040 = 312.00 Bs
    #   Queda Lot 2: 50 - 41.55 = 8.45 USDT @ 1,040 = 8,788.00 Bs
    # Inventario final esperado: 8.4500 USDT al costo exacto de Bs. 8,788.00

    movs = db.query(WalletMovement).filter(WalletMovement.user_id == user.id).all()
    fifo = FIFOCostMethod(fallback_bcv_rate=900.0)
    fifo.process_orders([o_buy, o_sell], wallet_movements=movs)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 950.0}),
    ):
        fs_res = _request(app, "GET", "/api/fiscal/summary?period=2026-11&cost_method=FIFO")
        live_res = _request(app, "GET", "/api/accounting/balances/live?year=2026&month=11")
        l_res = _request(app, "GET", "/api/accounting/ledger?year=2026&month=11")
        with patch("starlette.responses.FileResponse.__call__", new=_inline_file_response_helper()):
            xlsx_res = _request(app, "GET", "/api/accounting/export/excel?year=2026&month=11&cost_method=FIFO")

    assert fs_res.status_code == 200 and live_res.status_code == 200 and l_res.status_code == 200 and xlsx_res.status_code == 200
    fs = fs_res.json()
    live = live_res.json()
    l_map = {s["account_code"]: s for s in l_res.json()}

    # INVARIANTE 1: Unidades USDT
    assert fifo.open_crypto_total == pytest.approx(8.45, abs=1e-4)
    assert fs["calculated_final_balance"] == pytest.approx(8.45, abs=1e-4)
    assert live["theoretical_usdt"] == pytest.approx(8.45, abs=1e-4)

    # Hallazgo/Borde 1 + INVARIANTE 2: Costo real en depósito + 1.1.05 en Mayor == open_cost_total_ves == Casilla 717 Excel
    import io

    xl_io = io.BytesIO(xlsx_res.content)
    df_sen = pd.read_excel(xl_io, sheet_name="Resumen Ejecutivo SENIAT")
    sen_map = dict(zip(df_sen["Ítem"].astype(str), df_sen["Monto / Valor"], strict=False))

    assert fifo.open_cost_total_ves == pytest.approx(8788.00, abs=0.01)
    assert l_map["1.1.05"]["final_balance"] == pytest.approx(fifo.open_cost_total_ves, abs=0.02)
    assert float(sen_map["717"]) == pytest.approx(fifo.open_cost_total_ves, abs=0.01)
    assert float(sen_map["712"]) + float(sen_map["713 / 715"]) - float(sen_map["717"]) == pytest.approx(
        float(sen_map["718 / 734"]), abs=0.01
    )
    assert float(sen_map["718 / 734"]) == pytest.approx(l_map["6.1.01"]["final_balance"], abs=0.02)

    # Borde 3: Desglose de comisiones deducibles (5.1.02 + 5.2.01) vs informativas (BUY + retiro red)
    # Deducibles: 312.00 (5.1.02) + 315.00 (5.2.01) = 627.00 Bs
    # Informativas: 0.25 * 900 (225.00) + 1.00 * 900 (900.00) = 1,125.00 Bs
    assert fs["deductible_fees_ves"] == pytest.approx(627.00, abs=0.01)
    assert fs["informative_cost_fees_ves"] == pytest.approx(1125.00, abs=0.01)
    assert fs["net_profit_ves"] == pytest.approx(132_000.0 - 125_794.74 - 627.00, abs=0.02)

    # Borde 5 / SPE Q1/Q2 + IGTF 3% (20 USDT tercero @ 900 * 3% = 540 Bs)
    assert fs["q1_gross_revenue_ves"] + fs["q2_gross_revenue_ves"] == pytest.approx(l_map["4.1.01"]["final_balance"], abs=0.01)
    assert fs["igtf_taxable_usdt"] == pytest.approx(20.0, abs=0.01)
    assert fs["igtf_3pct_estimated_ves"] == pytest.approx(540.00, abs=0.01)
    assert fs["spe_advance_applicable"] is True


def test_retroactive_buy_sync_emits_append_only_adjustment_for_settled_sell(db):
    """Borde 4: Si una venta SELL ya se asentó sin lote previo y luego entra una compra BUY anterior, el ajuste actualiza 6.1.01/1.1.05."""
    user = User(username="retro_user", email="retro@local", password_hash="x", role="TRADER", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)

    o_sell = Order(
        user_id=user.id,
        order_number="RETRO-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=110_000.0,
        crypto_amount=100.0,
        unit_price=1100.0,
        fee_crypto=0.25,
        fee_fiat=275.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 10, 16, 0),
    )
    v_sell = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="R-SELL-1",
        amount_ves=110_000.0,
        bank_fee_ves=0.0,
        total_debited_ves=110_000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 11, 10, 16, 0),
        verification_status="MATCHED",
        associated_order_number="RETRO-SELL-1",
    )
    db.add_all([o_sell, v_sell])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(o_sell, v_sell)

    # Luego se sincroniza retroactivamente una compra anterior (05/11): 120 USDT @ 1,000 Bs (fee_crypto=0.25 -> 119.75 net @ 120,000 Bs = 1002.087683 Bs/USDT)
    o_buy = Order(
        user_id=user.id,
        order_number="RETRO-BUY-0",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=120_000.0,
        crypto_amount=120.0,
        unit_price=1000.0,
        fee_crypto=0.25,
        fee_fiat=250.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 5, 16, 0),
    )
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Banesco",
        reference_number="R-BUY-0",
        amount_ves=120_000.0,
        bank_fee_ves=360.0,
        total_debited_ves=120_360.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 11, 5, 16, 0),
        verification_status="MATCHED",
        associated_order_number="RETRO-BUY-0",
    )
    db.add_all([o_buy, v_buy])
    db.commit()
    eng.record_p2p_trade(o_buy, v_buy)

    adj_entries = eng.reconcile_retroactive_sell_adjustments(year=2026, month=11)
    assert len(adj_entries) > 0
    # Idempotente en segunda ejecución
    assert eng.reconcile_retroactive_sell_adjustments(year=2026, month=11) == []

    # Verificar que Mayor 1.1.05 y 6.1.01 quedan cuadrados con FIFO exacto
    ledgers = {
        s.account_code: s
        for s in eng.get_monthly_ledger_report(year=2026, month=11, initial_balances={"1.1.05": 0.0})
    }
    fifo = FIFOCostMethod()
    results = fifo.process_orders([o_buy, o_sell])
    assert ledgers["6.1.01"].final_balance == pytest.approx(results[0].acquisition_cost_fiat, abs=0.02)
    assert ledgers["5.1.02"].final_balance == pytest.approx(results[0].fee_fiat, abs=0.02)
    assert ledgers["1.1.05"].final_balance == pytest.approx(fifo.open_cost_total_ves, abs=0.02)

    # Integridad SHA-256 lineal
    all_entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).order_by(JournalEntry.id.asc()).all()
    assert sum(float(e.debit) for e in all_entries) == pytest.approx(sum(float(e.credit) for e in all_entries), abs=0.01)
    for idx in range(1, len(all_entries)):
        assert all_entries[idx].prev_hash == all_entries[idx - 1].entry_hash


def test_monthly_closer_uses_vet_timezone_bounds(db, tmp_path):
    """Borde 5: MonthlyFiscalCloser debe incluir ventas nocturnas del día 30 VET (01:30 UTC del día 1 siguiente)."""
    # 2026-11-30 21:30 VET == 2026-12-01 01:30 UTC
    o_buy = Order(
        order_number="VET-B1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=10_000.0,
        crypto_amount=10.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 20, 16, 0),
    )
    o_late_sell = Order(
        order_number="VET-S1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=11_000.0,
        crypto_amount=10.0,
        unit_price=1100.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 12, 1, 1, 30),  # 21:30 VET del 30/11
    )
    db.add_all([o_buy, o_late_sell])
    db.commit()

    closer = MonthlyFiscalCloser(session_factory=lambda: db, notifier=None, output_dir=str(tmp_path))
    file_path, metrics = closer.execute_close(year=2026, month=11, send_telegram=False)
    assert file_path is not None
    assert metrics["total_orders"] == 1
    assert metrics["gross_revenue_ves"] == pytest.approx(11_000.0, abs=0.01)


def test_orders_trade_type_sell_excludes_buy_bank_fees_from_net_profit(db):
    """Borde 5: Al filtrar /fiscal/summary por trade_type=SELL, no debe restar comisiones bancarias de compras BUY."""
    user = User(username="slice_u", email="slice@local", password_hash="x", role="TRADER", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)

    dt1 = datetime(2026, 11, 5, 16, 0)
    dt2 = datetime(2026, 11, 6, 16, 0)
    db.add_all(
        [
            Order(
                user_id=user.id,
                order_number="SL-BUY",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                fiat_amount=10_000.0,
                crypto_amount=10.0,
                unit_price=1000.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=900.0,
                order_status="COMPLETED",
                payment_method="Banesco",
                created_at=dt1,
            ),
            BankVoucher(
                user_id=user.id,
                bank_name="Banesco",
                reference_number="B-901",
                amount_ves=10_000.0,
                bank_fee_ves=30.0,
                total_debited_ves=10_030.0,
                payment_method="PAGO_MOVIL",
                movement_type="DEBIT",
                voucher_date=dt1,
                verification_status="MATCHED",
                associated_order_number="SL-BUY",
            ),
            Order(
                user_id=user.id,
                order_number="SL-SELL",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                fiat_amount=11_000.0,
                crypto_amount=10.0,
                unit_price=1100.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=900.0,
                order_status="COMPLETED",
                payment_method="Banesco",
                created_at=dt2,
            ),
        ]
    )
    db.commit()

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        recon_sell = FiscalReconciler(db, user_id=user.id).reconcile_period(
            period="2026-11",
            initial_balance=0.0,
            initial_bcv_rate=900.0,
            trade_type_filter="SELL",
            payment_method_filter="Banesco",
        )
    assert recon_sell.bank_fees_ves == 0.0
    assert recon_sell.net_profit_ves == pytest.approx(1000.0, abs=0.01)


def test_orders_sync_endpoint_triggers_retroactive_sell_adjustment_automatically(db):
    """Syncing a prior BUY order via POST /api/orders/sync must emit append-only adjustments without manual endpoint calls."""
    from unittest.mock import MagicMock

    from config.settings import Settings
    from src.api.deps import get_settings
    from src.core.binance_schemas import BinanceOrderHistoryResponse, BinanceOrderMatchItem

    user = User(username="auto_retro", email="auto_retro@local", password_hash="x", role="TRADER", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)

    # Venta ya contabilizada sin lote previo (costo 0) el 10/11/2026 12:00 VET
    o_sell = Order(
        user_id=user.id,
        order_number="AUTO-RETRO-SELL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=110_000.0,
        crypto_amount=100.0,
        unit_price=1100.0,
        fee_crypto=0.25,
        fee_fiat=275.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 10, 16, 0),
    )
    v_sell = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="AR-SELL-1",
        amount_ves=110_000.0,
        bank_fee_ves=0.0,
        total_debited_ves=110_000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 11, 10, 16, 0),
        verification_status="MATCHED",
        associated_order_number="AUTO-RETRO-SELL",
    )
    db.add_all([o_sell, v_sell])
    db.commit()
    AccountingEngine(db=db, user_id=user.id).record_p2p_trade(o_sell, v_sell)

    app = create_app()
    test_settings = Settings(
        MASTER_ENCRYPTION_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        JWT_SECRET_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[get_settings] = lambda: test_settings

    retro_item = BinanceOrderMatchItem(
        orderNumber="AUTO-RETRO-BUY",
        tradeType="BUY",
        asset="USDT",
        fiat="VES",
        amount="120.00000000",
        totalPrice="120000.00000000",
        unitPrice="1000.00",
        orderStatus="COMPLETED",
        createTime=int(datetime(2026, 11, 5, 12, 0, tzinfo=VET_TZ).timestamp() * 1000),
        advertisementRole="MAKER",
        commission="0.25000000",
        takerCommission="0.00000000",
        payMethodName="Banesco",
    )
    mock_client = MagicMock()
    mock_client.__enter__.return_value = mock_client
    mock_client.__exit__.return_value = False
    mock_client.sync_time.return_value = 0

    def _hist_side(trade_type="BUY", start_timestamp=0, end_timestamp=0, **kw):
        if trade_type == "BUY":
            return BinanceOrderHistoryResponse(code="000000", message="ok", data=[retro_item], total=1, success=True)
        return BinanceOrderHistoryResponse(code="000000", message="ok", data=[], total=0, success=True)

    mock_client.get_order_history.side_effect = _hist_side
    fake_km = MagicMock()
    fake_km.get_secret.return_value = "dummy"

    try:
        with (
            patch("src.security.api_key_manager.ApiKeyManager", return_value=fake_km),
            patch("src.core.binance_client.BinanceP2PClient", return_value=mock_client),
            patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        ):
            res = _request(app, "POST", "/api/orders/sync", json={"year": 2026, "month": 11})
        assert res.status_code == 200
    finally:
        app.dependency_overrides.clear()

    adj_rows = (
        db.query(JournalEntry)
        .filter(
            JournalEntry.user_id == user.id,
            JournalEntry.reference == "AUTO-RETRO-SELL",
            JournalEntry.account_code == "6.1.01",
            JournalEntry.description.like("Ajuste retroactivo%"),
        )
        .all()
    )
    assert len(adj_rows) == 1
    assert float(adj_rows[0].debit) > 0.0
