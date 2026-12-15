"""Auditoría Integral E2E con Datos de Simulación:
Simula un mes operativo completo multi-banco (Mercantil + BDV), órdenes Maker/Taker P2P
(incluyendo límite nocturno 21:30 VET), Binance Pay Entrada/Salida, Retiro TRC20 con comisión,
estado de cuenta bancario y conciliación tardía de huérfanos, verificando coincidencia al
centavo entre Saldo Live, Libro Diario, Libro Mayor, FiscalReconciler, Excel, PDF y Google Sheets.
"""

import io
import json
import os
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from config.settings import Settings
from src.api.deps import get_current_user, get_db, get_settings, require_trader
from src.api.main import create_app
from src.api.routes import accounting as accounting_route
from src.core.binance_schemas import BinanceOrderHistoryResponse, BinanceOrderMatchItem
from src.data.database import Base
from src.data.models import Order, User
from src.reporting.sheets_exporter import SheetsExporter
from src.security.auth_service import AuthService
from tests.e2e.test_user_simulation_audit import _request


@pytest.fixture
def sim_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def test_full_accounting_simulation_exact_mathematical_parity(sim_db):
    accounting_route._BINANCE_PAY_SYNC_COOLDOWN.clear()

    user = User(
        username="sim_audit_merchant",
        email="sim@audit.local",
        password_hash=AuthService.hash_password("AuditPass2026!"),
        role="TRADER",
        is_active=True,
        preferred_banks_json=json.dumps(["Banco de Venezuela", "Mercantil"]),
        bank_balances_json=json.dumps({"Banco de Venezuela": 50000.0, "Mercantil": 250000.0}),
        tax_id="V-18500123-4",
        full_name="Comercio Auditado P2P",
        google_sheet_id="1SimAuditSheet2026",
        google_auth_type="SERVICE_ACCOUNT",
    )
    sim_db.add(user)
    sim_db.commit()
    sim_db.refresh(user)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: sim_db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    # 1. Configurar apertura de Octubre 2026 (20 USDT @ 900 BCV = 18,000 Bs; 300,000 Bs en bancos)
    cfg_res = _request(
        app,
        "PUT",
        "/api/accounting/period-config",
        json={
            "year": 2026,
            "month": 10,
            "initial_usdt": 20.0,
            "initial_usdt_cost_ves": 18000.0,
            "initial_banks": {"Banco de Venezuela": 50000.0, "Mercantil": 250000.0},
            "bcv_day1_rate": 900.0,
        },
    )
    assert cfg_res.status_code == 200

    # 2. Importar primero un estado bancario Mercantil (4 filas: Compra P2P, Venta P2P, Comisión 5.2.01, Traspaso 3.1.01)
    # y registrar un abono BDV huérfano nocturno ANTES de sincronizar la orden SELL-2
    orders_initial = [
        Order(
            user_id=user.id,
            order_number="SIM-BUY-1",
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
            created_at=datetime(2026, 10, 5, 16, 0),  # 12:00 VET
        ),
        Order(
            user_id=user.id,
            order_number="SIM-BUY-2",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=51000.0,
            crypto_amount=50.0,
            unit_price=1020.0,
            fee_crypto=0.0,
            fee_fiat=0.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            payment_method="Banco de Venezuela",
            created_at=datetime(2026, 10, 10, 18, 0),  # 14:00 VET
        ),
        Order(
            user_id=user.id,
            order_number="SIM-SELL-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=132000.0,
            crypto_amount=120.0,
            unit_price=1100.0,
            fee_crypto=0.30,
            fee_fiat=330.0,
            bcv_rate=900.0,
            order_status="COMPLETED",
            payment_method="Mercantil",
            created_at=datetime(2026, 10, 15, 20, 0),  # 16:00 VET
        ),
        Order(
            user_id=user.id,
            order_number="SIM-CANCEL",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=500000.0,
            crypto_amount=500.0,
            unit_price=1000.0,
            fee_crypto=1.0,
            fee_fiat=1000.0,
            bcv_rate=900.0,
            order_status="CANCELLED",
            created_at=datetime(2026, 10, 18, 16, 0),
        ),
    ]
    sim_db.add_all(orders_initial)
    sim_db.commit()

    # Commit de estado bancario Mercantil (con período activo UI simulado en Noviembre -> devuelve periods_affected=['2026-10'])
    stmt_merc = _request(
        app,
        "POST",
        "/api/accounting/statements/commit",
        json={
            "bank_name": "Mercantil",
            "rows": [
                {
                    "row_index": 1,
                    "date_vet": "2026-10-05",
                    "reference_number": "MERC-BUY-1",
                    "concept": "PAGO MOVIL ENVIADO P2P",
                    "movement_type": "DEBIT",
                    "amount_ves": 100000.0,
                    "payment_method": "PAGO_MOVIL",
                    "action": "P2P_MATCH",
                    "order_number": "SIM-BUY-1",
                    "bank_fee_ves": 300.0,
                },
                {
                    "row_index": 2,
                    "date_vet": "2026-10-15",
                    "reference_number": "MERC-SELL-1",
                    "concept": "PAGO MOVIL RECIBIDO P2P",
                    "movement_type": "CREDIT",
                    "amount_ves": 132000.0,
                    "payment_method": "PAGO_MOVIL",
                    "action": "P2P_MATCH",
                    "order_number": "SIM-SELL-1",
                    "bank_fee_ves": 0.0,
                },
                {
                    "row_index": 3,
                    "date_vet": "2026-10-16",
                    "reference_number": "MERC-FEE-1",
                    "concept": "COMISION MANTENIMIENTO CUENTA",
                    "movement_type": "DEBIT",
                    "amount_ves": 15.0,
                    "payment_method": "TRANSFERENCIA",
                    "action": "BANK_FEE",
                    "bank_fee_ves": 15.0,
                },
                {
                    "row_index": 4,
                    "date_vet": "2026-10-17",
                    "reference_number": "MERC-CAP-1",
                    "concept": "TRASPASO CUENTA PROPIA",
                    "movement_type": "CREDIT",
                    "amount_ves": 10000.0,
                    "payment_method": "TRANSFERENCIA",
                    "action": "INTERNAL_TRANSFER",
                    "bank_fee_ves": 0.0,
                },
            ],
        },
    )
    assert stmt_merc.status_code == 200
    assert stmt_merc.json()["periods_affected"] == ["2026-10"]

    # Commit en BDV: compra conciliada + venta nocturna inicialmente NO conciliada (2026-10-31 21:35 VET)
    stmt_bdv = _request(
        app,
        "POST",
        "/api/accounting/statements/commit",
        json={
            "bank_name": "Banco de Venezuela",
            "rows": [
                {
                    "row_index": 1,
                    "date_vet": "2026-10-10",
                    "reference_number": "BDV-BUY-2",
                    "concept": "PAGO MOVIL ENVIADO P2P",
                    "movement_type": "DEBIT",
                    "amount_ves": 51000.0,
                    "payment_method": "PAGO_MOVIL",
                    "action": "P2P_MATCH",
                    "order_number": "SIM-BUY-2",
                    "bank_fee_ves": 153.0,
                },
                {
                    "row_index": 2,
                    "date_vet": "2026-10-31 21:35",
                    "reference_number": "BDV-LATE-SELL-2",
                    "concept": "PAGO MOVIL RECIBIDO CLIENTE",
                    "movement_type": "CREDIT",
                    "amount_ves": 11200.0,
                    "payment_method": "PAGO_MOVIL",
                    "action": "P2P_UNMATCHED",
                    "bank_fee_ves": 0.0,
                },
            ],
        },
    )
    assert stmt_bdv.status_code == 200

    # 3. Verificar que Binance API (MAKER vs TAKER) respeta el rol en SIM-SELL-2 (2026-10-31 21:30 VET -> 2026-11-01 01:30 UTC)
    # payload trae commission="0.05", takerCommission="0.09" pero rol=MAKER -> solo debe cobrar 0.05 USDT (56.00 Bs)
    api_late_order = BinanceOrderMatchItem(
        orderNumber="SIM-SELL-2",
        advNo="ADV-SIM-SELL2",
        tradeType="SELL",
        asset="USDT",
        fiat="VES",
        amount="10.00000000",
        totalPrice="11200.00000000",
        unitPrice="1120.00",
        orderStatus="COMPLETED",
        createTime=int(datetime(2026, 11, 1, 1, 30, tzinfo=UTC).timestamp() * 1000),
        advertisementRole="MAKER",
        commission="0.05000000",
        takerCommission="0.09000000",
        payMethodName="Banco de Venezuela",
    )
    sync_mock_client = MagicMock()
    sync_mock_client.__enter__.return_value = sync_mock_client
    sync_mock_client.__exit__.return_value = False
    sync_mock_client.sync_time.return_value = 0

    nov_order = BinanceOrderMatchItem(
        orderNumber="SIM-NOV-EXCL",
        tradeType="SELL",
        asset="USDT",
        fiat="VES",
        amount="5.00000000",
        totalPrice="5600.00000000",
        unitPrice="1120.00",
        orderStatus="COMPLETED",
        createTime=int(datetime(2026, 11, 1, 4, 0, tzinfo=UTC).timestamp() * 1000),  # 00:00 VET exacto del 01/11
        advertisementRole="MAKER",
        commission="0.02500000",
        takerCommission="0.00000000",
        payMethodName="Banco de Venezuela",
    )

    def _hist_side_effect(trade_type="BUY", start_timestamp=0, end_timestamp=0, **kw):
        if trade_type == "SELL":
            all_sells = [api_late_order, nov_order]
            in_range = [
                it
                for it in all_sells
                if (not start_timestamp or it.createTime >= start_timestamp)
                and (not end_timestamp or it.createTime <= end_timestamp)
            ]
            return BinanceOrderHistoryResponse(code="000000", message="ok", data=in_range, total=len(in_range), success=True)
        return BinanceOrderHistoryResponse(code="000000", message="ok", data=[], total=0, success=True)

    sync_mock_client.get_order_history.side_effect = _hist_side_effect
    fake_km = MagicMock()
    fake_km.get_secret.return_value = "dummy"

    with (
        patch("src.security.api_key_manager.ApiKeyManager", return_value=fake_km),
        patch("src.core.binance_client.BinanceP2PClient", return_value=sync_mock_client),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
    ):
        sync_ord_res = _request(
            app,
            "POST",
            "/api/orders/sync",
            json={"year": 2026, "month": 10},
        )
    assert sync_ord_res.status_code == 200

    # 4. Auto-conciliar el comprobante huérfano BDV-LATE-SELL-2 con SIM-SELL-2 y verificar 0 duplicación en 1.1.01
    recon_res = _request(app, "POST", "/api/accounting/vouchers/reconcile-orphans?tolerance_hours=48")
    assert recon_res.status_code == 200
    total_reconciled = int(sync_ord_res.json().get("reconciled_vouchers") or 0) + int(recon_res.json().get("reconciled_count") or 0)
    assert total_reconciled == 1

    # 5. Sincronizar Binance Pay (Entrada +30 USDT, Salida -10 USDT via fundsDetail) y Retiro TRC20 (15 + 1 fee)
    pay_items = [
        {
            "transactionId": "SIM-PAY-IN-1",
            "currency": "USDT",
            "amount": "30.00",
            "transactionTime": int(datetime(2026, 10, 12, 16, 0, tzinfo=UTC).timestamp() * 1000),
            "orderType": "PAY",
            "payerInfo": {"name": "Socio", "binanceId": "101"},
        },
        {
            "transactionId": "SIM-PAY-OUT-1",
            "currency": "",
            "amount": "-10.00",
            "fundsDetail": [{"currency": "USDT", "amount": "10.00"}],
            "transactionTime": int(datetime(2026, 10, 14, 16, 0, tzinfo=UTC).timestamp() * 1000),
            "orderType": "PAY",
            "receiverInfo": {"name": "Proveedor", "binanceId": "202"},
        },
    ]
    wdr_items = [
        {
            "id": "SIM-WDR-1",
            "coin": "USDT",
            "amount": "15.00",
            "transactionFee": "1.00",
            "network": "TRC20",
            "address": "TXSim999",
            "applyTime": "2026-10-20 16:00:00",
        }
    ]
    pay_client = MagicMock()
    pay_client.sync_time.return_value = 0
    pay_client.get_pay_transactions.return_value = pay_items
    pay_client.get_deposit_history.return_value = []
    pay_client.get_withdraw_history.return_value = wdr_items

    with (
        patch("src.security.api_key_manager.ApiKeyManager", return_value=fake_km),
        patch("src.core.binance_client.BinanceP2PClient", return_value=pay_client),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
    ):
        pay_res = _request(
            app,
            "POST",
            "/api/accounting/wallet-movements/sync-binance-pay",
            json={"year": 2026, "month": 10, "include_spot_transfers": True},
        )
        assert pay_res.status_code == 200
        assert pay_res.json()["pay_in_count"] == 1
        assert pay_res.json()["pay_out_count"] == 1
        assert pay_res.json()["withdrawals_count"] == 1
        assert pay_res.json()["pending_classification_count"] == 3

        # Clasificar los 3 movimientos sincronizados en la bandeja fiscal (PENDING -> CLASSIFIED)
        wm_list_res = _request(app, "GET", "/api/accounting/wallet-movements?year=2026&month=10")
        assert wm_list_res.status_code == 200
        wm_rows = wm_list_res.json()
        assert len(wm_rows) == 3
        assert all(w["classification_status"] == "PENDING" for w in wm_rows)
        for wm_row in sorted(wm_rows, key=lambda x: x["date_vet"]):
            cls_res = _request(
                app,
                "PATCH",
                f"/api/accounting/wallet-movements/{wm_row['id']}/classify",
                json={"fiscal_category": "OWN_TRANSFER"},
            )
            assert cls_res.status_code == 200
            assert cls_res.json()["classification_status"] == "CLASSIFIED"

    # =========================================================================
    # AUDITORÍA NUMÉRICA EXACTA CONTRA TODAS LAS VISTAS Y REPORTES
    # =========================================================================
    EXPECTED_USDT = 43.40
    EXPECTED_MERCANTIL_VES = 291685.00
    EXPECTED_BDV_VES = 10047.00
    EXPECTED_TOTAL_BANKS_VES = 301732.00
    EXPECTED_GROSS_REVENUE_VES = 143200.00
    EXPECTED_COGS_FIFO_VES = 129655.00
    EXPECTED_COGS_AVG_VES = 127559.45
    EXPECTED_SELL_EXCHANGE_FEES_VES = 357.00
    EXPECTED_ALL_5102_VES = 357.00
    EXPECTED_BANK_FEES_VES = 468.00
    EXPECTED_NET_PROFIT_FIFO_VES = 12720.00
    EXPECTED_NET_PROFIT_AVG_VES = round(143200.00 - 127559.45 - 343.43 - 468.00, 2)

    # 6A. Live Balance (/api/accounting/balances/live)
    live_res = _request(app, "GET", "/api/accounting/balances/live?year=2026&month=10")
    assert live_res.status_code == 200
    live = live_res.json()
    assert live["theoretical_usdt"] == pytest.approx(EXPECTED_USDT, abs=0.001)
    assert live["total_theoretical_ves"] == pytest.approx(EXPECTED_TOTAL_BANKS_VES, abs=0.01)
    banks_map = {b["bank_name"]: b["theoretical_ves"] for b in live["bank_breakdown"]}
    assert banks_map["Mercantil"] == pytest.approx(EXPECTED_MERCANTIL_VES, abs=0.01)
    assert banks_map["Banco de Venezuela"] == pytest.approx(EXPECTED_BDV_VES, abs=0.01)

    # 6B. Libro Diario (/api/accounting/journal)
    j_res = _request(app, "GET", "/api/accounting/journal?start_date=2026-10-01&end_date=2026-10-31")
    assert j_res.status_code == 200
    j_entries = j_res.json()
    assert len(j_entries) > 0
    assert sum(e["debit"] for e in j_entries) == pytest.approx(sum(e["credit"] for e in j_entries), abs=0.01)

    # 6C. Libro Mayor (/api/accounting/ledger)
    l_res = _request(app, "GET", "/api/accounting/ledger?year=2026&month=10")
    assert l_res.status_code == 200
    l_map = {s["account_code"]: s for s in l_res.json()}
    assert l_map["1.1.01"]["initial_balance"] == pytest.approx(300000.00, abs=0.01)
    assert l_map["1.1.01"]["final_balance"] == pytest.approx(EXPECTED_TOTAL_BANKS_VES, abs=0.01)
    assert l_map["1.1.05"]["initial_balance"] == pytest.approx(18000.00, abs=0.01)
    assert l_map["1.1.05"]["final_balance"] == pytest.approx(40668.00, abs=0.01)
    assert l_map["5.2.01"]["final_balance"] == pytest.approx(EXPECTED_BANK_FEES_VES, abs=0.01)
    assert l_map["5.1.02"]["final_balance"] == pytest.approx(EXPECTED_ALL_5102_VES, abs=0.01)
    assert l_map["3.1.01"]["final_balance"] == pytest.approx(11680.00, abs=0.01)
    assert l_map["2.1.09"]["final_balance"] == pytest.approx(0.00, abs=0.01)

    # 6D. Fiscal Summary FIFO & AVG (/api/fiscal/summary)
    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 950.0}),
    ):
        fs_fifo = _request(app, "GET", "/api/fiscal/summary?period=2026-10&cost_method=FIFO")
        fs_avg = _request(app, "GET", "/api/fiscal/summary?period=2026-10&cost_method=AVG")
    assert fs_fifo.status_code == 200 and fs_avg.status_code == 200
    f_fifo = fs_fifo.json()
    f_avg = fs_avg.json()
    assert f_fifo["calculated_final_balance"] == pytest.approx(EXPECTED_USDT, abs=0.001)
    assert f_fifo["gross_revenue_ves"] == pytest.approx(EXPECTED_GROSS_REVENUE_VES, abs=0.01)
    assert f_fifo["acquisition_cost_ves"] == pytest.approx(EXPECTED_COGS_FIFO_VES, abs=0.01)
    assert f_fifo["net_profit_ves"] == pytest.approx(EXPECTED_NET_PROFIT_FIFO_VES, abs=0.01)
    assert f_avg["acquisition_cost_ves"] == pytest.approx(EXPECTED_COGS_AVG_VES, abs=0.05)
    assert f_avg["net_profit_ves"] == pytest.approx(EXPECTED_NET_PROFIT_AVG_VES, abs=0.05)

    # 6E. Excel Export (/api/accounting/export/excel) & PDF Export
    from pathlib import Path

    async def _inline_file_response(self, scope, receive, send):
        stat_result = os.stat(self.path)
        self.set_stat_headers(stat_result)
        await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
        await send({"type": "http.response.body", "body": Path(self.path).read_bytes(), "more_body": False})
        if self.background is not None:
            await self.background()

    with (
        patch("starlette.responses.FileResponse.__call__", new=_inline_file_response),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 950.0}),
    ):
        xlsx_res = _request(app, "GET", "/api/accounting/export/excel?year=2026&month=10&cost_method=FIFO")
        pdf_res = _request(app, "GET", "/api/accounting/export/pdf?year=2026&month=10&cost_method=FIFO")
    assert xlsx_res.status_code == 200
    assert pdf_res.status_code == 200

    xl_io = io.BytesIO(xlsx_res.content)
    df_kardex = pd.read_excel(xl_io, sheet_name="Kardex Inventario USDT")
    k_map = dict(zip(df_kardex["Concepto"], df_kardex["Cantidad (USDT)"]))
    assert k_map["(=) Inventario Final USDT"] == pytest.approx(EXPECTED_USDT, abs=0.001)
    assert k_map["(-) Comisiones P2P Binance (USDT)"] == pytest.approx(0.60, abs=0.001)

    xl_io.seek(0)
    df_er = pd.read_excel(xl_io, sheet_name="Estado de Resultados")
    er_map = dict(zip(df_er["Partida Contable (VEN-NIF / LISLR)"], df_er["Monto (VES)"]))
    assert float(er_map["Ingresos Brutos por Enajenación P2P"]) == pytest.approx(EXPECTED_GROSS_REVENUE_VES, abs=0.01)
    assert float(er_map["(-) Costo de Adquisición (PEPS (FIFO))"]) == pytest.approx(EXPECTED_COGS_FIFO_VES, abs=0.01)
    assert float(er_map["(-) Comisiones Plataforma Exchange"]) == pytest.approx(EXPECTED_SELL_EXCHANGE_FEES_VES, abs=0.01)
    assert float(er_map["(-) Comisiones Bancarias Deducibles"]) == pytest.approx(EXPECTED_BANK_FEES_VES, abs=0.01)
    assert float(er_map["(=) Enriquecimiento Neto Gravable ISLR"]) == pytest.approx(EXPECTED_NET_PROFIT_FIFO_VES, abs=0.01)

    xl_io.seek(0)
    df_bg = pd.read_excel(xl_io, sheet_name="Balance General (VEN-NIF 12)")
    bg_map = dict(zip(df_bg["Rubro (BA VEN-NIF N° 12)"], df_bg["Monto (VES)"]))
    assert float(bg_map["TOTAL ACTIVO (VES)"]) == pytest.approx(float(bg_map["TOTAL PASIVO + PATRIMONIO (VES)"]), abs=0.01)

    xl_io.seek(0)
    df_seniat = pd.read_excel(xl_io, sheet_name="Resumen Ejecutivo SENIAT")
    seniat_map = dict(zip(df_seniat["Ítem"].astype(str), df_seniat["Monto / Valor"]))
    assert float(seniat_map["712"]) + float(seniat_map["713 / 715"]) - float(seniat_map["717"]) == pytest.approx(float(seniat_map["718 / 734"]), abs=0.01)
    assert float(seniat_map["718 / 734"]) == pytest.approx(EXPECTED_COGS_FIFO_VES, abs=0.01)
    assert float(seniat_map["717"]) == pytest.approx(40668.00, abs=0.01)

    # PDF debe contener el bloque legible y el inventario final 43.4000 USDT + neto 12,720.00 (extrayendo stream con pypdfium2 si está comprimido)
    assert pdf_res.content.startswith(b"%PDF")
    import pypdfium2 as pdfium  # type: ignore[import-not-found]
    pdf_doc = pdfium.PdfDocument(pdf_res.content)
    pdf_text = "\n".join(pdf_doc[i].get_textpage().get_text_bounded() for i in range(len(pdf_doc)))
    pdf_doc.close()
    assert "43.4000" in pdf_text
    assert "12,720.00" in pdf_text or "12720.00" in pdf_text or "12.720,00" in pdf_text

    # 6F. Google Sheets Sync automático (auto-detectando 2026-10 + todas las pestañas formateadas en es_VE)
    ws_map = {}

    def _get_or_create(title, rows=100, cols=20):
        if title not in ws_map:
            ws = MagicMock()
            ws.id = 200 + len(ws_map) + 1
            ws.title = title
            ws.get_all_values.return_value = []
            ws_map[title] = ws
        return ws_map[title]

    mock_sh = MagicMock()
    mock_sh.worksheets.side_effect = lambda: list(ws_map.values())
    mock_sh.add_worksheet.side_effect = lambda title, rows=100, cols=20: _get_or_create(title, rows, cols)
    mock_client = MagicMock()
    mock_client.open_by_key.return_value = mock_sh
    real_exporter = SheetsExporter(credentials_json={"type": "service_account"})
    real_exporter._get_client = MagicMock(return_value=mock_client)  # type: ignore[method-assign]

    test_sheets_settings = Settings(
        MASTER_ENCRYPTION_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        JWT_SECRET_KEY="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    )
    app.dependency_overrides[get_settings] = lambda: test_sheets_settings

    try:
        with (
            patch("src.api.routes.settings.build_user_sheets_exporter", return_value=real_exporter),
            patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
            patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 950.0}),
        ):
            sh_res = _request(app, "POST", "/api/settings/sheets/sync")
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert sh_res.status_code == 200
    assert sim_db.query(Order).filter(Order.order_number == "SIM-NOV-EXCL").first() is None
    assert sh_res.json()["period"] == "2026-10"
    assert sh_res.json()["rows_exported"] == 4  # SIM-BUY-1, SIM-BUY-2, SIM-SELL-1, SIM-SELL-2 (excluye SIM-CANCEL)
    assert set(ws_map.keys()) >= {
        "Detalle Fiscal",
        "Resumen Ejecutivo",
        "Libro Diario",
        "Libro Mayor",
        "Detalle P2P",
        "Kardex USDT",
        "Depósitos y Retiros",
        "Conciliación Bancaria",
    }
    sh_kardex_rows = ws_map["Kardex USDT"].append_rows.call_args[0][0]
    sh_kardex_map = {r[0]: r[1] for r in sh_kardex_rows[1:]}
    assert sh_kardex_map["(=) Inventario Final Teórico USDT"] == pytest.approx(EXPECTED_USDT, abs=0.001)
