"""Tests unitarios (TDD) para la importación directa de archivos Excel y CSV de órdenes de Binance."""

import io

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.core.binance_history_syncer import BinanceHistorySyncer
from src.data.database import Base
from src.data.repositories import OrderRepository


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_import_orders_from_excel_file():
    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    # Simular un DataFrame con columnas estándar de Binance P2P exportado
    df = pd.DataFrame([
        {
            "Order Number": "BINANCE-EXCEL-001",
            "Order Type": "BUY",
            "Asset": "USDT",
            "Fiat": "VES",
            "Total Price": 5500.0,
            "Quantity": 100.0,
            "Unit Price": 55.0,
            "Order Status": "Completed",
            "Counterparty": "Juan Binance",
            "Created Time": "2026-11-05 10:30:00",
        },
        {
            "Order Number": "BINANCE-EXCEL-002",
            "Order Type": "SELL",
            "Asset": "USDT",
            "Fiat": "VES",
            "Total Price": 2750.0,
            "Quantity": 50.0,
            "Unit Price": 55.0,
            "Order Status": "Completed",
            "Counterparty": "Maria P2P",
            "Created Time": "2026-11-05 11:00:00",
        },
    ])

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
    excel_bytes = output.getvalue()

    result = syncer.import_orders_file(
        file_bytes=excel_bytes,
        filename="reporte_binance.xlsx",
        db=db,
    )

    assert result.success is True
    assert result.orders_inserted == 2

    repo = OrderRepository(db)
    orders = repo.list_completed()
    assert len(orders) == 2
    assert orders[0].order_number == "BINANCE-EXCEL-001"


def test_import_orders_file_preserves_fees_on_invalid_or_omitted_cells_and_taker_header():
    from datetime import UTC, datetime

    from src.data.models import Order

    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    existing_invalid = Order(
        order_number="ORD-KEEP-INV",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=100000.0,
        crypto_amount=100.0,
        unit_price=1000.0,
        fee_crypto=0.25,
        fee_fiat=250.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 5, 14, 0, tzinfo=UTC),
    )
    existing_omitted = Order(
        order_number="ORD-KEEP-OMIT",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=50000.0,
        crypto_amount=50.0,
        unit_price=1000.0,
        fee_crypto=0.33,
        fee_fiat=330.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 5, 15, 0, tzinfo=UTC),
    )
    db.add_all([existing_invalid, existing_omitted])
    db.commit()

    df = pd.DataFrame([
        {
            "Order Number": "ORD-KEEP-INV",
            "Order Type": "SELL",
            "Asset": "USDT",
            "Fiat": "VES",
            "Total Price": 100000.0,
            "Quantity": 100.0,
            "Unit Price": 1000.0,
            "Order Status": "Completed",
            "AdvertisementRole": "MAKER",
            "Maker Fee": "abc_invalido",
            "Taker Fee": "",
            "Created Time": "2026-11-05 14:00:00",
        },
        {
            "Order Number": "ORD-KEEP-OMIT",
            "Order Type": "SELL",
            "Asset": "USDT",
            "Fiat": "VES",
            "Total Price": 50000.0,
            "Quantity": 50.0,
            "Unit Price": 1000.0,
            "Order Status": "Completed",
            "AdvertisementRole": "TAKER",
            "Maker Fee": "0.00",
            "Taker Fee": "",
            "Created Time": "2026-11-05 15:00:00",
        },
        {
            "Order Number": "ORD-TAKER-HDR",
            "Order Type": "SELL",
            "Asset": "USDT",
            "Fiat": "VES",
            "Total Price": 80000.0,
            "Quantity": 80.0,
            "Unit Price": 1000.0,
            "Order Status": "Completed",
            "AdvertisementRole": "TAKER",
            "Maker Fee": 0.50,
            "Taker Fee": 0.125,
            "Created Time": "2026-11-05 16:00:00",
        },
    ])

    csv_bytes = df.to_csv(index=False).encode("utf-8")
    res = syncer.import_orders_file(file_bytes=csv_bytes, filename="orders.csv", db=db)

    assert res.success is True
    assert any("ORD-KEEP-INV" in w for w in res.warnings)

    keep_inv = db.query(Order).filter(Order.order_number == "ORD-KEEP-INV").one()
    keep_omit = db.query(Order).filter(Order.order_number == "ORD-KEEP-OMIT").one()
    new_taker = db.query(Order).filter(Order.order_number == "ORD-TAKER-HDR").one()

    assert keep_inv.fee_crypto == 0.25
    assert keep_inv.fee_fiat == 250.0
    assert keep_omit.fee_crypto == 0.33
    assert keep_omit.fee_fiat == 330.0
    assert new_taker.fee_crypto == 0.125
    assert new_taker.fee_fiat == 125.0


def test_import_orders_file_handles_over_20000_csv_rows():
    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    header = "Order Number,Order Type,Asset,Fiat,Total Price,Quantity,Unit Price,Cummulative Gas Fee,Maker Fee,Taker Fee,Counterparty,Order Status,Created Time"
    rows = [
        f"229389801728512{i:05d},Sell,USDT,VES,10000,950.0,10.52,,0.02,,TestUser,Completed,2026-10-01 10:18:42"
        for i in range(20050)
    ]
    csv_bytes = ("\n".join([header, *rows])).encode("utf-8")

    res = syncer.import_orders_file(
        file_bytes=csv_bytes,
        filename="orders_365d.csv",
        db=db,
        user_id=3,
        only_completed=True,
    )

    assert res.success is True
    assert res.orders_inserted == 20050


def test_import_orders_file_warns_when_hitting_max_rows():
    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    header = "Order Number,Order Type,Asset,Fiat,Total Price,Quantity,Unit Price,Order Status,Created Time"
    rows = [
        f"ORD-CAP-{i:03d},Buy,USDT,VES,10000,950.0,10.52,Completed,2026-10-01 10:18:42"
        for i in range(7)
    ]
    csv_bytes = ("\n".join([header, *rows])).encode("utf-8")

    res = syncer.import_orders_file(
        file_bytes=csv_bytes,
        filename="orders_cap.csv",
        db=db,
        max_rows=5,
    )

    assert res.success is True
    assert res.orders_inserted == 5
    assert any("límite" in w.lower() for w in res.warnings)


def test_normalize_order_status_unpaid_and_sin_pagar_variants():
    assert BinanceHistorySyncer._normalize_order_status("Unpaid") == "UNPAID"
    assert BinanceHistorySyncer._normalize_order_status("UNPAID") == "UNPAID"
    assert BinanceHistorySyncer._normalize_order_status("Sin pagar") == "UNPAID"
    assert BinanceHistorySyncer._normalize_order_status("No pagado") == "UNPAID"
    assert BinanceHistorySyncer._normalize_order_status("Cancelled") == "CANCELLED"
    assert BinanceHistorySyncer._normalize_order_status("System cancelled") == "CANCELLED_BY_SYSTEM"
    assert BinanceHistorySyncer._normalize_order_status("Pagado") == "PENDING"


def test_import_orders_file_only_completed_false_imports_unpaid_and_cancelled_without_fiscal_volume():
    from src.data.models import Order

    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    csv_text = (
        "Order Number,Order Type,Asset Type,Fiat Type,Total Price,Price,Quantity,Empty,Maker Fee,Taker Fee,Counterparty,Status,Created Time\n"
        "ORD-COMP-1,Sell,USDT,VES,100000,1000.0,100.0,,0.175,,ClientOk,Completed,2026-10-01 10:00:00\n"
        "ORD-CANC-1,Sell,USDT,VES,50000,1000.0,50.0,,0,,ClientCanc,Cancelled,2026-10-01 11:00:00\n"
        "ORD-SYSC-1,Sell,USDT,VES,2745000,1000.0,2745.0,,0,,User-281a3,System cancelled,2026-10-01 15:52:00\n"
        "ORD-UNPD-1,Buy,USDT,VES,15000,1000.0,15.0,,0,,ClientUnpaid,Unpaid,2026-10-02 12:00:00\n"
    )

    res = syncer.import_orders_file(
        file_bytes=csv_text.encode("utf-8"),
        filename="orders_oct.csv",
        db=db,
        user_id=7,
        only_completed=False,
    )

    assert res.success is True
    assert res.orders_inserted == 4
    assert res.buy_orders == 0
    assert res.sell_orders == 1
    assert res.total_volume_usdt == 100.0
    assert res.total_volume_fiat == 100000.0

    rows = {o.order_number: o.order_status for o in db.query(Order).filter(Order.user_id == 7).all()}
    assert rows == {
        "ORD-COMP-1": "COMPLETED",
        "ORD-CANC-1": "CANCELLED",
        "ORD-SYSC-1": "CANCELLED_BY_SYSTEM",
        "ORD-UNPD-1": "UNPAID",
    }

    repo = OrderRepository(db, user_id=7)
    assert len(repo.list_completed()) == 1
    assert repo.list_paginated(order_status="UNPAID")[0] == 1
    assert repo.list_paginated(order_status="CANCELLED")[0] == 2


def test_import_orders_file_only_completed_true_skips_unpaid_and_cancelled():
    db = setup_in_memory_db()
    syncer = BinanceHistorySyncer()

    csv_text = (
        "Order Number,Order Type,Asset Type,Fiat Type,Total Price,Price,Quantity,Empty,Maker Fee,Taker Fee,Counterparty,Status,Created Time\n"
        "ORD-COMP-1,Sell,USDT,VES,100000,1000.0,100.0,,0.175,,ClientOk,Completed,2026-10-01 10:00:00\n"
        "ORD-CANC-1,Sell,USDT,VES,50000,1000.0,50.0,,0,,ClientCanc,Cancelled,2026-10-01 11:00:00\n"
        "ORD-SYSC-1,Sell,USDT,VES,2745000,1000.0,2745.0,,0,,User-281a3,System cancelled,2026-10-01 15:52:00\n"
        "ORD-UNPD-1,Buy,USDT,VES,15000,1000.0,15.0,,0,,ClientUnpaid,Unpaid,2026-10-02 12:00:00\n"
    )

    res = syncer.import_orders_file(
        file_bytes=csv_text.encode("utf-8"),
        filename="orders_oct.csv",
        db=db,
        user_id=7,
        only_completed=True,
    )

    assert res.success is True
    assert res.orders_inserted == 1
    assert res.cancelled_skipped == 3


