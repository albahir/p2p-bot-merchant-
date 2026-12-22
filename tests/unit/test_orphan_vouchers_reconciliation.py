"""Tests unitarios (TDD) para la reconciliación automática de comprobantes desfasados/huérfanos (T18.4)."""

from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.data.database import Base
from src.data.models import BankVoucher, Order
from src.integrations.receipt_ocr import BankReceiptOCR


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_reconcile_orphan_vouchers_delayed_upload():
    db = setup_in_memory_db()
    ocr = BankReceiptOCR()

    # Escenario:
    # A las 10:00 AM el usuario sube un comprobante por OCR antes de que la orden aparezca en Binance.
    orphan_voucher = BankVoucher(
        bank_name="Banco de Venezuela",
        reference_number="REF-998877",
        amount_ves=3500.0,
        bank_fee_ves=0.0,
        total_debited_ves=3500.0,
        payment_method="PAGO_MOVIL",
        movement_type="CREDIT",
        associated_order_number=None,
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 11, 4, 10, 0, 0, tzinfo=UTC),
    )
    db.add(orphan_voucher)
    db.commit()

    # Más tarde a las 2:00 PM, se sincronizan las órdenes de Binance del día
    matched_order = Order(
        order_number="ORD-MATCH-3500",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        unit_price=50.0,
        crypto_amount=70.0,
        fiat_amount=3500.0,
        order_status="COMPLETED",
        counterparty_name="Comprador Tardío",
        created_at=datetime(2026, 11, 4, 10, 2, 0, tzinfo=UTC),
    )
    db.add(matched_order)
    db.commit()

    # Ejecutar reconciliación de huérfanos
    reconciled_count = ocr.reconcile_orphan_vouchers(db=db, tolerance_hours=24)

    assert reconciled_count == 1
    db.refresh(orphan_voucher)
    assert orphan_voucher.verification_status == "MATCHED"
    assert orphan_voucher.associated_order_number == "ORD-MATCH-3500"


def test_api_reconcile_orphans_endpoint():
    from src.api.routes.accounting import reconcile_orphan_vouchers_endpoint
    from src.data.models import User

    db = setup_in_memory_db()
    trader = User(username="reconcile_trader", password_hash="pass", role="TRADER")
    db.add(trader)
    db.commit()

    res = reconcile_orphan_vouchers_endpoint(
        db=db,
        current_user=trader,
        tolerance_hours=48,
    )

    assert "reconciled_count" in res
    assert res["status"] == "SUCCESS"


def test_reconcile_orphan_vouchers_supports_weekend_bridge_and_controlled_rounding():
    """Auto-conciliar (reconcile_orphan_vouchers) debe aplicar puentes +3d/+4d, redondeo < 1 Bs y bloquear otro banco."""
    db = setup_in_memory_db()
    ocr = BankReceiptOCR()

    # Compra sábado 2026-10-10 15:00 UTC, liquidada martes post-feriado 2026-10-13 con redondeo +0.64 Bs
    ord_bridge = Order(
        order_number="ORD-ORPHAN-3D-ROUND",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        unit_price=1000.0,
        crypto_amount=1400.0,
        fiat_amount=1400000.00,
        order_status="COMPLETED",
        payment_method=None,
        counterparty_name="ClientBridge",
        created_at=datetime(2026, 10, 10, 15, 0, 0, tzinfo=UTC),
    )
    # Orden de Mercantil que NO debe cruzar con voucher Banesco
    ord_other_bank = Order(
        order_number="ORD-ORPHAN-MERCANTIL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        unit_price=1000.0,
        crypto_amount=50.0,
        fiat_amount=50000.00,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="ClientMercantil",
        created_at=datetime(2026, 10, 13, 14, 0, 0, tzinfo=UTC),
    )
    v_bridge = BankVoucher(
        bank_name="Banesco",
        reference_number="REF-3D-ROUND",
        amount_ves=1400000.64,
        bank_fee_ves=0.0,
        total_debited_ves=1400000.64,
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 10, 13, 16, 0, 0, tzinfo=UTC),
    )
    v_other = BankVoucher(
        bank_name="Banesco",
        reference_number="REF-BANK-DIFF",
        amount_ves=50000.00,
        bank_fee_ves=0.0,
        total_debited_ves=50000.00,
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 10, 13, 16, 0, 0, tzinfo=UTC),
    )
    db.add_all([ord_bridge, ord_other_bank, v_bridge, v_other])
    db.commit()

    count = ocr.reconcile_orphan_vouchers(db=db, tolerance_hours=48)
    assert count == 1
    db.refresh(v_bridge)
    db.refresh(v_other)
    assert v_bridge.verification_status == "MATCHED"
    assert v_bridge.associated_order_number == "ORD-ORPHAN-3D-ROUND"
    assert v_other.verification_status == "UNMATCHED"
    assert v_other.associated_order_number is None


