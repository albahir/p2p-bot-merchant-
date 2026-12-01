"""Tests TDD (Auditoría Bloque 3): comisiones Binance C2C por rol, unidad VES/USDT,
asiento contable 5.1.02, Kardex uniforme y reconciliación fiscal sin duplicación.
"""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.core.binance_history_syncer import BinanceHistorySyncer
from src.core.binance_schemas import BinanceOrderMatchItem, OrderStatusEnum, TradeTypeEnum
from src.core.file_parser import BinanceFileParser
from src.core.history_ingestor import HistoryIngestor
from src.data.database import Base
from src.data.models import BankVoucher, Order, WalletMovement
from src.data.repositories import WalletMovementRepository
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.excel_reporter import ExcelReporter
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.pdf_reporter import PDFReporter
from src.reporting.tax_engine import FIFOCostMethod, TaxLot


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


def test_fee_decimal_respects_advertisement_role():
    maker_item = BinanceOrderMatchItem(
        orderNumber="ORD-MAKER-1",
        advNo="ADV1",
        tradeType=TradeTypeEnum.BUY,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="100000.0",
        unitPrice="1000.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=1792000000000,
        advertisementRole="MAKER",
        commission="0.25",
        takerCommission="0.15",
    )
    assert maker_item.fee_decimal == Decimal("0.25")

    taker_zero_item = BinanceOrderMatchItem(
        orderNumber="ORD-TAKER-0",
        advNo="ADV2",
        tradeType=TradeTypeEnum.BUY,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="100000.0",
        unitPrice="1000.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=1792000000000,
        advertisementRole="TAKER",
        commission="0.30",
        takerCommission="0.00",
    )
    assert taker_zero_item.fee_decimal == Decimal("0.00")

    taker_paid_item = BinanceOrderMatchItem(
        orderNumber="ORD-TAKER-1",
        advNo="ADV3",
        tradeType=TradeTypeEnum.SELL,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="102000.0",
        unitPrice="1020.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=1792000000000,
        advertisementRole="TAKER",
        commission="0.30",
        takerCommission="0.15",
    )
    assert taker_paid_item.fee_decimal == Decimal("0.15")

    legacy_none_role = BinanceOrderMatchItem(
        orderNumber="ORD-NONE-1",
        advNo="ADV4",
        tradeType=TradeTypeEnum.SELL,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="102000.0",
        unitPrice="1020.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=1792000000000,
        advertisementRole=None,
        commission="0.20",
        takerCommission="0.05",
    )
    assert legacy_none_role.fee_decimal == Decimal("0.25")


def test_sync_orders_backfills_corrected_fee_on_existing_order(db):
    dt = datetime(2026, 10, 15, 16, 0, 0)
    db.add(
        Order(
            user_id=1,
            order_number="ORD-BACKFILL-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=100000.0,
            crypto_amount=100.0,
            unit_price=1000.0,
            fee_crypto=0.40,
            fee_fiat=400.0,
            bcv_rate=890.0,
            order_status="COMPLETED",
            created_at=dt,
        )
    )
    db.commit()

    api_item = BinanceOrderMatchItem(
        orderNumber="ORD-BACKFILL-1",
        advNo="ADV-BF",
        tradeType=TradeTypeEnum.BUY,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="100000.0",
        unitPrice="1000.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=int(dt.replace(tzinfo=UTC).timestamp() * 1000),
        advertisementRole="MAKER",
        commission="0.25",
        takerCommission="0.15",
    )
    mock_resp = MagicMock(success=True, data=[api_item])
    mock_client = MagicMock()
    mock_client.get_order_history.return_value = mock_resp

    syncer = BinanceHistorySyncer()
    res = syncer.sync_orders(
        client=mock_client,
        db=db,
        days=7,
        user_id=1,
        year=2026,
        month=10,
        auto_reconcile=False,
    )
    assert res.success is True
    assert res.orders_updated >= 1
    refreshed = db.query(Order).filter(Order.order_number == "ORD-BACKFILL-1").first()
    assert refreshed is not None
    assert float(refreshed.fee_crypto) == pytest.approx(0.25, abs=1e-6)
    assert float(refreshed.fee_fiat) == pytest.approx(250.0, abs=0.01)


def test_history_ingestor_and_file_parser_compute_fee_crypto_and_fiat(tmp_path):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    api_item = BinanceOrderMatchItem(
        orderNumber="ORD-ING-1",
        advNo="ADV-ING",
        tradeType=TradeTypeEnum.BUY,
        asset="USDT",
        fiat="VES",
        amount="100.0",
        totalPrice="100000.0",
        unitPrice="1000.0",
        orderStatus=OrderStatusEnum.COMPLETED,
        createTime=int(datetime(2026, 10, 15, 16, 0, tzinfo=UTC).timestamp() * 1000),
        advertisementRole="MAKER",
        commission="0.25",
        takerCommission="0.10",
    )
    mock_client = MagicMock()
    mock_client.get_order_history.return_value = MagicMock(data=[api_item])
    mock_bcv = MagicMock()
    mock_bcv.fetch_current_rate.return_value = 900.0

    ingestor = HistoryIngestor(client=mock_client, db_session_factory=Session, bcv_service=mock_bcv)
    inserted = ingestor.ingest_recent_orders(trade_type="BUY", days_back=7)
    assert inserted == 1

    s = Session()
    saved = s.query(Order).filter(Order.order_number == "ORD-ING-1").first()
    s.close()
    assert saved is not None
    assert float(saved.fee_crypto) == pytest.approx(0.25, abs=1e-6)
    assert float(saved.fee_fiat) == pytest.approx(250.0, abs=0.01)

    csv_path = tmp_path / "c2c_fees.csv"
    csv_path.write_text(
        "Número de Pedido,Tipo de orden,Activo,Tipo de Fiat,Precio Total,Precio,Cantidad,"
        "Tarifa de creador,Comisión de tomador,Contraparte,Estado,Hora de creación\n"
        "ORD-CSV-1,Compra,USDT,VES,100000.00,1000.00,100.00,0.25,0.00,Vendedor,Completado,2026-10-16 14:30:00\n",
        encoding="utf-8",
    )
    parsed = BinanceFileParser().parse_c2c_file(str(csv_path))
    assert len(parsed) == 1
    assert float(parsed[0].fee_crypto) == pytest.approx(0.25, abs=1e-6)
    assert float(parsed[0].fee_fiat) == pytest.approx(250.0, abs=0.01)


def test_record_p2p_trade_posts_binance_fee_to_5102_balanced(db):
    engine = AccountingEngine(db=db, user_id=1)

    ord_buy = Order(
        user_id=1,
        order_number="ORD-JRN-BUY",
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
        created_at=datetime(2026, 10, 10, 15, 0),
    )
    v_buy = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="100200300",
        amount_ves=100000.0,
        bank_fee_ves=300.0,
        total_debited_ves=100300.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 10, 15, 5),
        verification_status="VERIFIED",
        associated_order_number="ORD-JRN-BUY",
    )
    db.add_all([ord_buy, v_buy])
    db.commit()

    buy_entries = engine.record_p2p_trade(order=ord_buy, voucher=v_buy)
    assert sum(e.debit for e in buy_entries) == pytest.approx(sum(e.credit for e in buy_entries), abs=0.01)
    assert not any(e.account_code == "5.1.02" for e in buy_entries)
    assert any(e.account_code == "1.1.01" and e.credit == pytest.approx(100300.0, abs=0.01) for e in buy_entries)

    ord_sell = Order(
        user_id=1,
        order_number="ORD-JRN-SELL",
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
        created_at=datetime(2026, 10, 11, 15, 0),
    )
    v_sell = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="400500600",
        amount_ves=105000.0,
        bank_fee_ves=0.0,
        total_debited_ves=105000.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        voucher_date=datetime(2026, 10, 11, 15, 5),
        verification_status="VERIFIED",
        associated_order_number="ORD-JRN-SELL",
    )
    db.add_all([ord_sell, v_sell])
    db.commit()

    sell_entries = engine.record_p2p_trade(order=ord_sell, voucher=v_sell)
    assert sum(e.debit for e in sell_entries) == pytest.approx(sum(e.credit for e in sell_entries), abs=0.01)
    assert any(e.account_code == "5.1.02" and e.debit == pytest.approx(262.50, abs=0.01) for e in sell_entries)


def test_live_balance_filters_usdt_and_preserves_extra_bank(db):
    engine = AccountingEngine(db=db, user_id=1)

    db.add_all(
        [
            Order(
                user_id=1,
                order_number="ORD-USDT-1",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                fiat_amount=10000.0,
                crypto_amount=10.0,
                unit_price=1000.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=900.0,
                order_status="COMPLETED",
                created_at=datetime(2026, 10, 12, 16, 0),
            ),
            Order(
                user_id=1,
                order_number="ORD-BTC-1",
                trade_type="BUY",
                asset="BTC",
                fiat="VES",
                fiat_amount=50000.0,
                crypto_amount=0.0005,
                unit_price=100000000.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=900.0,
                order_status="COMPLETED",
                created_at=datetime(2026, 10, 12, 16, 0),
            ),
        ]
    )
    v_merc = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="MERC-998877",
        amount_ves=10000.0,
        bank_fee_ves=30.0,
        total_debited_ves=10030.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=datetime(2026, 10, 12, 16, 5),
        verification_status="VERIFIED",
        associated_order_number="ORD-USDT-1",
    )
    db.add(v_merc)
    db.commit()

    ord_usdt = db.query(Order).filter(Order.order_number == "ORD-USDT-1").first()
    engine.record_p2p_trade(order=ord_usdt, voucher=v_merc)

    summary = engine.get_live_theoretical_balance(
        year=2026,
        month=10,
        initial_balances={"crypto_usdt": 0.0, "banks": {"Banco de Venezuela": 5000.0}},
    )
    assert summary.theoretical_usdt == pytest.approx(10.0, abs=0.0001)
    by_bank = {b.bank_name: b for b in summary.bank_breakdown}
    assert "Banco de Venezuela" in by_bank
    assert by_bank["Banco de Venezuela"].outflows_ves == 0.0
    assert "Mercantil" in by_bank
    assert by_bank["Mercantil"].outflows_ves == pytest.approx(10030.0, abs=0.01)


def test_kardex_and_fiscal_reconciler_unity_with_p2p_fees_and_success_movements(db, tmp_path):
    dt1 = datetime(2026, 10, 5, 16, 0)
    dt2 = datetime(2026, 10, 6, 16, 0)
    o_buy = Order(
        user_id=1,
        order_number="ORD-U-BUY",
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
        created_at=dt1,
    )
    o_sell = Order(
        user_id=1,
        order_number="ORD-U-SELL",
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
        created_at=dt2,
    )
    m_pay_in = WalletMovement(
        user_id=1,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=20.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="PAY-IN-1",
        status="SUCCESS",
        timestamp=datetime(2026, 10, 7, 16, 0),
    )
    m_wd = WalletMovement(
        user_id=1,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=15.0,
        fee=1.0,
        network="TRC20",
        txid="WD-1",
        status="COMPLETED",
        timestamp=datetime(2026, 10, 8, 16, 0),
    )
    db.add_all([o_buy, o_sell, m_pay_in, m_wd])
    db.commit()

    assert len(WalletMovementRepository(db, user_id=1).list_completed()) == 2

    initial_usdt = 10.0
    initial_cost = 9000.0
    tax_results = FIFOCostMethod(
        initial_inventory=[TaxLot(crypto_amount=initial_usdt, total_cost_fiat=initial_cost, unit_cost_fiat=900.0)],
        fallback_bcv_rate=900.0,
    ).process_orders([o_buy, o_sell])

    engine = AccountingEngine(db=db, user_id=1)
    live = engine.get_live_theoretical_balance(
        year=2026,
        month=10,
        initial_balances={"crypto_usdt": initial_usdt, "banks": {"Mercantil": 0.0}},
    )
    assert live.theoretical_usdt == pytest.approx(13.50, abs=0.0001)

    recon = FiscalReconciler(db, user_id=1).reconcile_period(
        period="2026-10",
        initial_balance=initial_usdt,
        initial_bcv_rate=900.0,
        asset="USDT",
        cost_method="FIFO",
    )
    assert recon.total_inflows == pytest.approx(120.0, abs=0.0001)
    assert recon.calculated_final_balance == pytest.approx(13.50, abs=0.0001)

    v_only_buy = BankVoucher(
        user_id=1,
        bank_name="Mercantil",
        reference_number="ONLYBUY-001",
        amount_ves=100000.0,
        bank_fee_ves=0.0,
        total_debited_ves=100000.0,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        voucher_date=dt1,
        verification_status="VERIFIED",
        associated_order_number="ORD-U-BUY",
    )
    db.add(v_only_buy)
    db.commit()
    buy_journal = engine.record_p2p_trade(order=o_buy, voucher=v_only_buy)
    ledger = engine.get_monthly_ledger_report(year=2026, month=10)

    excel_path = str(tmp_path / "full.xlsx")
    ExcelReporter.generate_accounting_report(
        journal_entries=buy_journal,
        ledger_summaries=ledger,
        vouchers=[v_only_buy],
        output_path=excel_path,
        tax_results=tax_results,
        orders=[o_buy, o_sell],
        wallet_movements=[m_pay_in, m_wd],
        period="2026-10",
        initial_usdt=initial_usdt,
        initial_usdt_cost_ves=initial_cost,
        bcv_rate=900.0,
        cost_method="FIFO",
    )
    df_kardex = pd.read_excel(excel_path, sheet_name="Kardex Inventario USDT")
    k_map = dict(zip(df_kardex["Concepto"], df_kardex["Cantidad (USDT)"]))
    assert k_map["(=) Inventario Final USDT"] == pytest.approx(13.50, abs=0.0001)
    assert k_map["(-) Comisiones P2P Binance (USDT)"] == pytest.approx(0.50, abs=0.0001)

    pdf_path = str(tmp_path / "full.pdf")
    PDFReporter(company_name="Test", rif="V-12345678-9").generate_accounting_pdf(
        journal_entries=buy_journal,
        ledger_summaries=ledger,
        vouchers=[v_only_buy],
        output_path=pdf_path,
        tax_results=tax_results,
        orders=[o_buy, o_sell],
        wallet_movements=[m_pay_in, m_wd],
        period="2026-10",
        initial_usdt=initial_usdt,
        initial_usdt_cost_ves=initial_cost,
        bcv_rate=900.0,
        cost_method="FIFO",
    )
    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()
    assert b"13.5000 USDT" in pdf_bytes

    # Validar Estado de Resultados cuando sólo existen COMPRAS (no duplicar gasto 5.1.02 capitalizado)
    buy_only_path = str(tmp_path / "buy_only.xlsx")
    ExcelReporter.generate_accounting_report(
        journal_entries=buy_journal,
        ledger_summaries=ledger,
        vouchers=[v_only_buy],
        output_path=buy_only_path,
        tax_results=[],
        orders=[o_buy],
        period="2026-10",
        initial_usdt=0.0,
        initial_usdt_cost_ves=0.0,
        bcv_rate=900.0,
    )
    df_res_buy = pd.read_excel(buy_only_path, sheet_name="Estado de Resultados")
    res_map = dict(zip(df_res_buy["Partida Contable (VEN-NIF / LISLR)"], df_res_buy["Monto (VES)"]))
    assert float(res_map["(-) Comisiones Plataforma Exchange"]) == 0.0
    assert float(res_map["(=) Enriquecimiento Neto Gravable ISLR"]) == 0.0
