"""Pruebas TDD: cálculo de ganancias reales en /orders para ventanas de 30d/180d,
comisiones Binance aplicadas directamente al precio y conciliación bancaria estricta.

Reglas cubiertas:
1. Sin conciliación bancaria (vouchers MATCHED == 0), NO se estiman ni inventan comisiones
   bancarias (0.00 Bs), mientras las comisiones de Binance sí se reflejan en el precio neto
   de compra (fiat/(crypto - fee_crypto)) y en el gasto histórico de venta (5.1.02).
2. Al importar/conciliar comprobantes bancarios (incluso si voucher_date es None y created_at
   cae fuera de la ventana de 30d/180d, o con alias de banco distinto al método P2P),
   FiscalReconciler deduce la comisión bancaria real (5.2.01) y actualiza la cobertura
   reconciled_orders_count / unreconciled_orders_count.
3. GET /api/orders expone effective_unit_price, bank_reconciled y bank_fee_ves por orden.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.data.database import Base
from src.data.models import BankVoucher, Order, User
from tests.e2e.test_user_simulation_audit import _request

REPO_ROOT = Path(__file__).resolve().parents[2]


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


def _seed_user(db) -> User:
    user = User(
        username="orders_30_180",
        email="orders_30_180@audit.local",
        password_hash="hash",
        role="TRADER",
        is_active=True,
        tax_id="V-18500123-4",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_30d_and_180d_orders_profit_uses_binance_price_fees_and_zero_fake_bank_fee(db) -> None:
    """Sin conciliación bancaria, 30d/180d aplica comisiones Binance en precio/costo y Bs. 0.00 de banco."""
    user = _seed_user(db)
    now_utc = datetime(2026, 12, 14, 15, 0, tzinfo=UTC).replace(tzinfo=None)

    # Compra hace 150 días (dentro de 180d, fuera de 30d):
    # 100.00 USDT @ 900.00 = 90,000 Bs, Binance Maker fee 0.25 USDT -> net 99.75 USDT (902.2556 Bs/USDT)
    buy_150d = Order(
        user_id=user.id,
        order_number="ORD-150D-BUY",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=90_000.00,
        crypto_amount=100.00,
        unit_price=900.00,
        fee_crypto=0.25,
        fee_fiat=225.00,
        bcv_rate=880.00,
        order_status="COMPLETED",
        payment_method="PagoMovil",
        counterparty_name="Prov 150D",
        created_at=now_utc - timedelta(days=150),
    )
    # Compra hace 10 días (dentro de 30d):
    # 100.00 USDT @ 1,000.00 = 100,000 Bs, Binance Maker fee 0.25 USDT -> net 99.75 USDT (1,002.5063 Bs/USDT)
    buy_10d = Order(
        user_id=user.id,
        order_number="ORD-10D-BUY",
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
        counterparty_name="Prov 10D",
        created_at=now_utc - timedelta(days=10),
    )
    # Venta hace 5 días (dentro de 30d):
    # 99.50 USDT @ 1,100.00 = 109,450 Bs, Binance Maker fee 0.25 USDT
    sell_5d = Order(
        user_id=user.id,
        order_number="ORD-5D-SELL",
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
        counterparty_name="Cli 5D",
        created_at=now_utc - timedelta(days=5),
    )
    db.add_all([buy_150d, buy_10d, sell_5d])
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    d_from_180 = (now_utc - timedelta(days=179)).date().isoformat()
    d_from_30 = (now_utc - timedelta(days=29)).date().isoformat()
    d_to = now_utc.date().isoformat()

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        # 1) Ventana 180d sin conciliación bancaria:
        # FIFO toma todo el lote buy_150d (99.75 netos = 90,000 Bs: COGS 89,774.44 + Fee SELL 225.56)
        # Ganancia = 109,450 - 90,000 = 19,450.00 Bs (0.00 Bs banco estimado)
        s180 = _request(
            app,
            "GET",
            f"/api/fiscal/summary?date_from={d_from_180}&date_to={d_to}&cost_method=FIFO",
        ).json()
        assert s180["orders_count"] == 3
        assert s180["bank_fees_ves"] == pytest.approx(0.0, abs=0.01)
        assert s180["reconciled_orders_count"] == 0
        assert s180["unreconciled_orders_count"] == 3
        assert s180["unreconciled_buy_orders_count"] == 2
        assert s180["gross_peps_profit_ves"] == pytest.approx(19_675.56, abs=0.02)
        assert s180["deductibles_ves"] == pytest.approx(225.56, abs=0.02)
        assert s180["net_profit_ves"] == pytest.approx(19_450.00, abs=0.02)
        assert s180["uncovered_usdt"] == pytest.approx(0.0, abs=1e-6)
        assert s180["has_missing_cost_basis"] is False
        assert s180["gross_operating_profit_usdt"] > 17.0
        assert s180["net_operating_profit_usdt"] == pytest.approx(
            s180["gross_operating_profit_usdt"] - 0.25, abs=1e-3
        )

        # 2) Ahora en 30d, FIFO sigue usando historial previo (buy_150d en inventario) y muestra cobertura 0/2 en 30d
        s30 = _request(
            app,
            "GET",
            f"/api/fiscal/summary?date_from={d_from_30}&date_to={d_to}&cost_method=FIFO",
        ).json()
        assert s30["orders_count"] == 2
        assert s30["reconciled_orders_count"] == 0
        assert s30["unreconciled_orders_count"] == 2
        assert s30["bank_fees_ves"] == pytest.approx(0.0, abs=0.01)
        assert s30["net_profit_ves"] == pytest.approx(19_450.00, abs=0.02)

        # 3) Verificar precio efectivo real por orden en GET /api/orders
        ord_res = _request(app, "GET", f"/api/orders?date_from={d_from_180}&date_to={d_to}").json()
        by_num = {it["order_number"]: it for it in ord_res["items"]}
        assert by_num["ORD-10D-BUY"]["effective_unit_price"] == pytest.approx(1002.5063, abs=0.01)
        assert by_num["ORD-5D-SELL"]["effective_unit_price"] == pytest.approx(1097.2362, abs=0.01)
        assert by_num["ORD-10D-BUY"]["bank_reconciled"] is False
        assert by_num["ORD-10D-BUY"]["bank_fee_ves"] == pytest.approx(0.0, abs=0.01)


def test_reconciled_voucher_with_null_date_and_bank_alias_still_deducts_in_30d_180d(db) -> None:
    """Al cargar conciliación bancaria de ese período, la comisión real se descuenta aunque voucher_date sea None o bank_name difiera."""
    user = _seed_user(db)
    order_dt = datetime(2026, 10, 5, 16, 0)
    later_upload_dt = datetime(2026, 12, 14, 15, 0)  # Subido 2 meses después sin voucher_date explícita

    o_buy = Order(
        user_id=user.id,
        order_number="ORD-LATE-RECON-BUY",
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
        payment_method="PagoMovil",
        created_at=order_dt,
    )
    o_sell = Order(
        user_id=user.id,
        order_number="ORD-LATE-RECON-SELL",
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
        created_at=order_dt + timedelta(days=2),
    )
    # Voucher conciliado con bank_name="Mercantil" (distinto de "PagoMovil" en orden) y voucher_date=None / created_at posterior
    v_buy = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="LATE-PM-300",
        amount_ves=100_000.00,
        bank_fee_ves=300.00,
        total_debited_ves=100_300.00,
        payment_method="PAGO_MOVIL",
        movement_type="DEBIT",
        associated_order_number="ORD-LATE-RECON-BUY",
        verification_status="MATCHED",
        reconciliation_score=100.0,
        voucher_date=None,
        created_at=later_upload_dt,
    )
    db.add_all([o_buy, o_sell, v_buy])
    db.commit()

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 900.0, "eur": 900.0},
        ),
    ):
        # Rango exacto de las órdenes en octubre (created_at del voucher está en diciembre -> NO debe perderse)
        res = _request(
            app,
            "GET",
            "/api/fiscal/summary?date_from=2026-10-01&date_to=2026-10-31&payment_method=PagoMovil",
        ).json()

    # Solo o_buy matchea payment_method=PagoMovil; aun con voucher_date=None en dic y bank_name="Mercantil",
    # su comisión real de Bs. 300.00 debe quedar reflejada cuando se filtra a o_buy.
    assert res["orders_count"] == 1
    assert res["bank_fees_ves"] == pytest.approx(300.00, abs=0.01)
    assert res["gross_peps_profit_ves"] == pytest.approx(0.0, abs=0.01)
    assert res["deductibles_ves"] == pytest.approx(300.00, abs=0.01)
    assert res["net_profit_ves"] == pytest.approx(-300.00, abs=0.01)
    assert res["reconciled_orders_count"] == 1
    assert res["unreconciled_orders_count"] == 0

    ord_res = _request(app, "GET", "/api/orders?date_from=2026-10-01&date_to=2026-10-31").json()
    by_num = {it["order_number"]: it for it in ord_res["items"]}
    assert by_num["ORD-LATE-RECON-BUY"]["bank_reconciled"] is True
    assert by_num["ORD-LATE-RECON-BUY"]["bank_fee_ves"] == pytest.approx(300.00, abs=0.01)
    assert by_num["ORD-LATE-RECON-SELL"]["bank_reconciled"] is False


def test_orders_page_exposes_90d_180d_presets_bank_import_modal_and_reconciliation_coverage() -> None:
    """La página /orders incluye presets 90d/180d, carga directa de estados bancarios y desglose banco vs Binance."""
    orders_src = (REPO_ROOT / "frontend" / "src" / "app" / "orders" / "page.tsx").read_text(encoding="utf-8")
    assert '"90D"' in orders_src and '"180D"' in orders_src
    assert "StatementImportModal" in orders_src
    assert "previewBankStatement" in orders_src
    assert "reconciled_orders_count" in orders_src
    assert "inventory_warnings" in orders_src
