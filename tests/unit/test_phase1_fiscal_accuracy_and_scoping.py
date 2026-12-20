"""Pruebas TDD de Fase 1: alertas acotadas al filtro, detección de cola PEPS envejecida y margen operativo del período."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.data.database import Base
from src.data.models import Order, User
from src.reporting.fiscal_reconciler import FiscalReconciler


def _make_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_user(db: Session, username: str = "phase1_user") -> User:
    user = User(username=username, password_hash="x", role="TRADER", is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_scoped_warnings_exclude_historical_uncovered_sales_from_today_slice() -> None:
    """Al filtrar a Hoy, inventory_warnings y bcv_warnings no deben arrastrar órdenes huérfanas de meses anteriores."""
    db = _make_session()
    user = _seed_user(db, "scoped_warn_u")
    now_utc = datetime(2026, 12, 20, 18, 0, tzinfo=UTC).replace(tzinfo=None)

    # Venta huérfana de hace 90 días (debe advertirse en all_time, NO en el filtro de Hoy)
    db.add_all([
        Order(
            user_id=user.id,
            order_number="OLD-ORPHAN-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=400_000.0,
            crypto_amount=500.0,
            unit_price=800.0,
            fee_crypto=0.0,
            bcv_rate=0.0,  # También sin tasa BCV en orden vieja
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(days=90),
        ),
        Order(
            user_id=user.id,
            order_number="TODAY-BUY-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=109_888.0,
            crypto_amount=101.0,
            unit_price=1088.0,
            fee_crypto=0.0,
            bcv_rate=940.77,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(hours=2),
        ),
        Order(
            user_id=user.id,
            order_number="TODAY-SELL-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=110_400.0,
            crypto_amount=100.0,
            unit_price=1104.0,
            fee_crypto=0.25,
            bcv_rate=940.77,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(hours=1),
        ),
    ])
    db.commit()

    rec = FiscalReconciler(db_session=db, user_id=int(user.id))
    with patch(
        "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
        return_value={"usd": 940.77, "eur": 980.0},
    ):
        today_res = rec.reconcile_period(
            period="2026-12",
            date_from_dt=datetime(2026, 12, 20, 4, 0, 0),
            date_to_dt=datetime(2026, 12, 21, 3, 59, 59),
            asset="ALL",
        )
        all_res = rec.reconcile_period(
            period="2026-12",
            all_time=True,
            asset="ALL",
        )

    assert all_res.uncovered_orders_count == 1
    assert any("OLD-ORPHAN-1" in w for w in all_res.inventory_warnings)

    # En Hoy todas las ventas del día tienen lote previo; no debe aparecer OLD-ORPHAN-1
    assert today_res.uncovered_orders_count == 0
    assert not any("OLD-ORPHAN-1" in w for w in today_res.inventory_warnings)


def test_aged_peps_lots_detection_and_period_operating_margin_separation() -> None:
    """Detecta lotes PEPS envejecidos (>30d) que inflan ganancia por devaluación y calcula margen operativo referencial del rango."""
    db = _make_session()
    user = _seed_user(db, "aged_lots_u")
    now_utc = datetime(2026, 12, 20, 18, 0, tzinfo=UTC).replace(tzinfo=None)

    # Hace 45 días compró 1.000 USDT a Bs. 800 (y supongamos que salieron fuera de P2P sin registrarse)
    # Hoy (20/12) compra 100 USDT a Bs. 1.088 y vende 100 USDT a Bs. 1.104 (spread real de hoy: Bs. 1.600 = 1.45%)
    db.add_all([
        Order(
            user_id=user.id,
            order_number="OLD-BUY-45D",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=800_000.0,
            crypto_amount=1000.0,
            unit_price=800.0,
            fee_crypto=0.0,
            bcv_rate=780.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(days=45),
        ),
        Order(
            user_id=user.id,
            order_number="DAY-BUY-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=108_800.0,
            crypto_amount=100.0,
            unit_price=1088.0,
            fee_crypto=0.0,
            bcv_rate=940.77,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(hours=3),
        ),
        Order(
            user_id=user.id,
            order_number="DAY-SELL-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=110_400.0,
            crypto_amount=100.0,
            unit_price=1104.0,
            fee_crypto=0.0,
            bcv_rate=940.77,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=now_utc - timedelta(hours=1),
        ),
    ])
    db.commit()

    rec = FiscalReconciler(db_session=db, user_id=int(user.id))
    with patch(
        "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
        return_value={"usd": 940.77, "eur": 980.0},
    ):
        res = rec.reconcile_period(
            period="2026-12",
            date_from_dt=datetime(2026, 12, 20, 4, 0, 0),
            date_to_dt=datetime(2026, 12, 21, 3, 59, 59),
            asset="USDT",
        )

    # PEPS Fiscal legal (Art. 177 RLISLR) sigue consumiendo el lote viejo de Bs. 800 -> ganancia fiscal Bs. 30.400
    assert res.acquisition_cost_ves == pytest.approx(80_000.0, abs=0.01)
    assert res.gross_peps_profit_ves == pytest.approx(30_400.0, abs=0.01)
    assert res.estimated_islr_ves >= 0.0

    # Pero ahora detecta lotes envejecidos (>30 días) consumidos en Hoy
    assert res.aged_peps_lots_warning is True
    assert res.max_consumed_lot_age_days >= 44.0
    assert res.aged_lots_pct == pytest.approx(100.0, abs=0.1)
    assert any("envejecida" in w.lower() or "44" in w or "45" in w for w in res.inventory_warnings)

    # Y expone por separado el margen operativo real del rango (Bs. 110.400 - Bs. 108.800 = Bs. 1.600)
    assert res.has_period_operating_ref is True
    assert res.period_buy_avg_price == pytest.approx(1088.0, abs=0.01)
    assert res.period_sell_avg_price == pytest.approx(1104.0, abs=0.01)
    assert res.period_operating_margin_ves == pytest.approx(1600.0, abs=0.01)
    assert res.period_operating_margin_pct == pytest.approx(1.45, abs=0.05)


def test_fiscal_summary_endpoint_serializes_phase1_diagnostic_fields() -> None:
    """/api/fiscal/summary serializa campos de cola PEPS envejecida, alertas acotadas y margen referencial."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.deps import get_db, require_trader
    from src.api.routes import fiscal as fiscal_routes

    db = _make_session()
    user = _seed_user(db, "phase1_api_u")
    now_utc = datetime(2026, 12, 20, 18, 0, tzinfo=UTC).replace(tzinfo=None)
    db.add_all([
        Order(
            user_id=user.id, order_number="API-OLD-40D", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=80_000.0, crypto_amount=100.0, unit_price=800.0, fee_crypto=0.0, bcv_rate=790.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=now_utc - timedelta(days=40),
        ),
        Order(
            user_id=user.id, order_number="API-BUY-NOW", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=108_800.0, crypto_amount=100.0, unit_price=1088.0, fee_crypto=0.0, bcv_rate=940.77,
            order_status="COMPLETED", payment_method="Banesco", created_at=now_utc - timedelta(hours=2),
        ),
        Order(
            user_id=user.id, order_number="API-SELL-NOW", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=110_400.0, crypto_amount=100.0, unit_price=1104.0, fee_crypto=0.0, bcv_rate=940.77,
            order_status="COMPLETED", payment_method="Banesco", created_at=now_utc - timedelta(hours=1),
        ),
    ])
    db.commit()

    app = FastAPI()
    app.include_router(fiscal_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    client = TestClient(app)

    with patch(
        "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
        return_value={"usd": 940.77, "eur": 980.0},
    ):
        resp = client.get("/api/fiscal/summary?date_from=2026-12-20&date_to=2026-12-20&cost_method=FIFO")
    assert resp.status_code == 200
    body = resp.json()
    assert body["aged_peps_lots_warning"] is True
    assert body["max_consumed_lot_age_days"] >= 39.0
    assert body["has_period_operating_ref"] is True
    assert body["period_operating_margin_ves"] == pytest.approx(1600.0, abs=0.01)
    assert body["period_buy_avg_price"] == pytest.approx(1088.0, abs=0.01)
    assert body["period_sell_avg_price"] == pytest.approx(1104.0, abs=0.01)
