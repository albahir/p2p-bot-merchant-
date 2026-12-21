"""Pruebas TDD: Auditoría cronológica PEPS/FIFO + Acumulado de Comisiones en /orders y recálculo BCV de Convert."""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_db, require_trader
from src.api.routes import accounting as acc_routes
from src.api.routes import fiscal as fiscal_routes
from src.data.database import Base
from src.data.models import BankVoucher, Order, User, WalletMovement


def _make_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _seed_user(db: Session, username: str = "audit_ord_u") -> User:
    u = User(
        username=username,
        password_hash="x",
        role="TRADER",
        tax_id="V12345678",
        spe_qualified=False,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _make_client(db: Session, user: User) -> TestClient:
    app = FastAPI()
    app.include_router(fiscal_routes.router)
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    return TestClient(app)


def test_orders_audit_tracks_fifo_before_delta_after_peps_and_cumulative_commissions() -> None:
    """/api/fiscal/orders-audit detalla saldo FIFO que lleva/agrega, PEPS acumulado y comisiones acumuladas y cuadra con summary."""
    db = _make_session()
    user = _seed_user(db)
    client = _make_client(db, user)

    # 1) 2026-12-01 10:00 VET (14:00 UTC): BUY 100 USDT @ 100 Bs (10,000 Bs) fee=0.20 USDT -> neto +99.80 USDT
    # 2) 2026-12-05 10:00 VET (14:00 UTC): BUY 50 USDT @ 110 Bs (5,500 Bs) fee=0.10 USDT -> neto +49.90 USDT
    # 3) 2026-12-10 10:00 VET (14:00 UTC): SELL 80 USDT @ 120 Bs (9,600 Bs) fee=0.20 USDT + Banco voucher Bs. 28.80
    # 4) 2026-12-15 10:00 VET (14:00 UTC): SELL 100 USDT @ 130 Bs (13,000 Bs) fee=0.00 USDT -> solo quedan 69.50 USDT -> faltan 30.50 USDT!
    o1 = Order(
        user_id=user.id,
        order_number="ORD-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        crypto_amount=100.0,
        fiat_amount=10000.0,
        unit_price=100.0,
        fee_crypto=0.20,
        fee_fiat=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Prov A",
        created_at=datetime(2026, 12, 1, 14, 0, 0),
    )
    o2 = Order(
        user_id=user.id,
        order_number="ORD-BUY-2",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        crypto_amount=50.0,
        fiat_amount=5500.0,
        unit_price=110.0,
        fee_crypto=0.10,
        fee_fiat=0.0,
        bcv_rate=910.0,
        order_status="COMPLETED",
        payment_method="Pago Móvil",
        counterparty_name="Prov B",
        created_at=datetime(2026, 12, 5, 14, 0, 0),
    )
    o3 = Order(
        user_id=user.id,
        order_number="ORD-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        crypto_amount=80.0,
        fiat_amount=9600.0,
        unit_price=120.0,
        fee_crypto=0.20,
        fee_fiat=0.0,
        bcv_rate=920.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Cli A",
        created_at=datetime(2026, 12, 10, 14, 0, 0),
    )
    o4 = Order(
        user_id=user.id,
        order_number="ORD-SELL-2",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        crypto_amount=100.0,
        fiat_amount=13000.0,
        unit_price=130.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=930.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Cli B",
        created_at=datetime(2026, 12, 15, 14, 0, 0),
    )
    v3 = BankVoucher(
        user_id=user.id,
        bank_name="Banesco",
        reference_number="REF-V3",
        amount_ves=9600.0,
        bank_fee_ves=28.80,
        verification_status="MATCHED",
        associated_order_number="ORD-SELL-1",
        voucher_date=datetime(2026, 12, 10, 14, 5, 0),
    )
    db.add_all([o1, o2, o3, o4, v3])
    db.commit()

    with patch("src.reporting.bcv_service.BCVService.fetch_cached_current_rate", return_value=940.0):
        sum_resp = client.get(
            "/api/fiscal/summary",
            params={"all_time": "true", "cost_method": "FIFO"},
        )
        assert sum_resp.status_code == 200, sum_resp.text
        summary = sum_resp.json()

        audit_resp = client.get(
            "/api/fiscal/orders-audit",
            params={"all_time": "true", "cost_method": "FIFO", "sort_order": "asc"},
        )
        assert audit_resp.status_code == 200, audit_resp.text
        audit = audit_resp.json()

        csv_resp = client.get(
            "/api/fiscal/orders-audit/csv",
            params={"all_time": "true", "cost_method": "FIFO"},
        )
        assert csv_resp.status_code == 200, csv_resp.text

    items = audit["items"]
    assert len(items) == 4

    # Fila 1: BUY 1 -> llevaba 0, agrega +99.80 USDT (+10,000 Bs) -> queda 99.80 USDT
    r1 = items[0]
    assert r1["reference"] == "ORD-BUY-1"
    assert r1["fifo_qty_before"] == 0.0
    assert abs(r1["delta_qty"] - 99.8) < 1e-4
    assert abs(r1["fifo_qty_after"] - 99.8) < 1e-4
    assert abs(r1["cum_fee_binance_crypto"] - 0.20) < 1e-4

    # Fila 2: BUY 2 -> llevaba 99.80, agrega +49.90 -> queda 149.70
    r2 = items[1]
    assert abs(r2["fifo_qty_before"] - 99.8) < 1e-4
    assert abs(r2["delta_qty"] - 49.9) < 1e-4
    assert abs(r2["fifo_qty_after"] - 149.7) < 1e-4
    assert abs(r2["cum_fee_binance_crypto"] - 0.30) < 1e-4

    # Fila 3: SELL 1 -> llevaba 149.70, consume 80 + 0.20 fee = 80.20 -> queda 69.50
    r3 = items[2]
    assert r3["reference"] == "ORD-SELL-1"
    assert abs(r3["fifo_qty_before"] - 149.7) < 1e-4
    assert abs(r3["fifo_qty_after"] - 69.5) < 1e-4
    assert abs(r3["fee_bank_ves"] - 28.80) < 1e-2
    assert abs(r3["cum_fee_binance_crypto"] - 0.50) < 1e-4

    # Fila 4: SELL 2 -> llevaba 69.50, vende 100 -> falta 30.50 -> audit_status SIN_COSTO_PEPS
    r4 = items[3]
    assert r4["audit_status"] == "SIN_COSTO_PEPS"
    assert abs(r4["uncovered_crypto"] - 30.5) < 1e-4
    assert r4["fifo_qty_after"] == 0.0

    # Paridad exacta contra /api/fiscal/summary!
    assert abs(r4["cum_gross_peps_ves"] - summary["gross_peps_profit_ves"]) < 0.05
    assert abs(r4["cum_deductible_fees_ves"] - summary["deductibles_ves"]) < 0.05
    assert abs(r4["cum_net_profit_ves"] - summary["net_profit_ves"]) < 0.05
    assert abs(r4["cum_fee_binance_crypto"] - summary["total_fees"]) < 1e-4

    # Verificar filtro fecha Acotado ("Hoy" = 2026-12-15) mantiene FIFO previo = 69.50!
    with patch("src.reporting.bcv_service.BCVService.fetch_cached_current_rate", return_value=940.0):
        slice_resp = client.get(
            "/api/fiscal/orders-audit",
            params={"date_from": "2026-12-15", "date_to": "2026-12-15", "cost_method": "FIFO"},
        )
    assert slice_resp.status_code == 200
    slice_data = slice_resp.json()
    assert len(slice_data["items"]) == 1
    assert abs(slice_data["items"][0]["fifo_qty_before"] - 69.5) < 1e-4
    assert "ORD-BUY-1" in csv_resp.text
    assert "Cum_PEPS_VES" in csv_resp.text


def test_convert_recompute_updates_stale_unit_cost_using_historical_bcv_seed() -> None:
    """POST /api/accounting/convert-recompute corrige costos Convert congelados con tasa vieja usando el seed histórico BCV del día."""
    db = _make_session()
    user = _seed_user(db, "recomp_u")
    client = _make_client(db, user)

    ts_may = datetime(2026, 5, 19, 14, 12, 42)  # 10:12 VET
    m_out = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDC",
        amount=28.740954,
        fee=0.0,
        network="BINANCE_CONVERT",
        txid=f"u{user.id}:CONVERT:may19:OUT",
        status="COMPLETED",
        classification_status="CLASSIFIED",
        fiscal_category="OWN_TRANSFER",
        unit_cost_ves=Decimal("947.2056"),  # Costo inflado antiguo congelado
        timestamp=ts_may,
    )
    m_in = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=28.746936,
        fee=0.0,
        network="BINANCE_CONVERT",
        txid=f"u{user.id}:CONVERT:may19:IN",
        status="COMPLETED",
        classification_status="CLASSIFIED",
        fiscal_category="OWN_TRANSFER",
        unit_cost_ves=Decimal("947.2056"),
        timestamp=ts_may + timedelta(milliseconds=1),
    )
    db.add_all([m_out, m_in])
    db.commit()

    resp = client.post("/api/accounting/convert-recompute")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["updated_pairs"] >= 1

    db.refresh(m_in)
    # 2026-05-19 en bcv_rates_seed.json es ~517.9619 (lejos del viejo 947.20)
    assert float(m_in.unit_cost_ves) < 600.0


def test_foreign_fiat_cop_order_does_not_inflate_ves_revenue_or_fifo_profit() -> None:
    """Órdenes en divisa extranjera (COP/Nequi) descargan inventario PEPS sin inflar ingresos VES ni ISLR."""
    from src.reporting.fiscal_reconciler import FiscalReconciler

    db = _make_session()
    user = _seed_user(db, "cop_guard_u")

    o_buy = Order(
        user_id=user.id,
        order_number="VES-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        crypto_amount=100.0,
        fiat_amount=100_000.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=940.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Prov VES",
        created_at=datetime(2026, 12, 10, 14, 0, 0),
    )
    o_sell_ves = Order(
        user_id=user.id,
        order_number="VES-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        crypto_amount=90.0,
        fiat_amount=108_000.0,
        unit_price=1200.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=940.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Cli VES",
        created_at=datetime(2026, 12, 15, 14, 0, 0),
    )
    o_sell_cop = Order(
        user_id=user.id,
        order_number="COP-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="COP",
        crypto_amount=4.98,
        fiat_amount=17_200.0,
        unit_price=3450.43,
        fee_crypto=0.07,
        fee_fiat=241.53,
        bcv_rate=940.0,
        order_status="COMPLETED",
        payment_method="Nequi",
        counterparty_name="Cli COP",
        created_at=datetime(2026, 12, 19, 14, 0, 0),
    )
    db.add_all([o_buy, o_sell_ves, o_sell_cop])
    db.commit()

    with patch("src.reporting.bcv_service.BCVService.fetch_cached_current_rate", return_value=940.0):
        rec = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-12", all_time=True, asset="USDT")

    # 17,200 COP jamás debe sumarse a ingresos VES ni a ganancia PEPS ni a volumen VES
    assert rec.gross_revenue_ves == 108_000.0
    assert rec.acquisition_cost_ves == 90_000.0
    assert rec.net_profit_ves == 18_000.0
    assert rec.volume_operated_ves == 208_000.0
    # El inventario físico sí descargó 4.98 + 0.07 = 5.05 USDT (quedan 4.95 USDT de 100 - 90 - 5.05)
    assert abs(rec.calculated_final_balance - 4.95) < 1e-4
    assert any("COP" in w for w in rec.inventory_warnings)

    client = _make_client(db, user)
    with patch("src.reporting.bcv_service.BCVService.fetch_cached_current_rate", return_value=940.0):
        audit_resp = client.get("/api/fiscal/orders-audit", params={"all_time": "true", "sort_order": "asc"})
        csv_resp = client.get("/api/fiscal/orders-audit/csv", params={"all_time": "true"})

    assert audit_resp.status_code == 200
    items = audit_resp.json()["items"]
    cop_row = next(r for r in items if r["reference"] == "COP-SELL-1")
    assert cop_row["audit_status"] == "DIVISA_EXTRANJERA"
    assert cop_row["order_revenue_ves"] == 0.0
    assert abs(cop_row["cum_net_profit_ves"] - 18_000.0) < 0.05
    # CSV es_VE (sep=';') debe usar coma decimal
    assert "940,0000" in csv_resp.text


def test_rate_alert_service_does_not_overwrite_holiday_with_future_fecha_valor(monkeypatch) -> None:
    """En lunes bancario/feriado, RateAlertService no debe copiar la tasa futura (Martes) sobre la fecha de hoy."""
    from datetime import date, timezone

    from src.core.rate_alert_service import RateAlertService
    from src.data.models import BCVRateHistory

    db = _make_session()
    # Simula hoy = Lunes 2026-12-14 09:00 VET (lunes bancario) y BCV publicando Fecha Valor Martes 2026-12-15
    vet_tz = timezone(timedelta(hours=-4))
    fake_now = datetime(2026, 12, 14, 9, 0, 0, tzinfo=vet_tz)

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now if tz is not None else fake_now.replace(tzinfo=None)

    monkeypatch.setattr("src.data.database.SessionLocal", lambda: db)
    monkeypatch.setattr("datetime.datetime", FakeDateTime)

    # Evitar que db.close() cierre la sesión en memoria antes de inspeccionarla
    orig_close = db.close
    db.close = lambda: None  # type: ignore[method-assign]
    try:
        svc = RateAlertService()
        svc._persist_bcv_to_history_db(
            usd_rate=939.5581,
            eur_rate=1013.58,
            fecha_valor_str="Martes, 15 Diciembre 2026",
        )
    finally:
        db.close = orig_close  # type: ignore[method-assign]

    row_15 = db.query(BCVRateHistory).filter(BCVRateHistory.fecha_valor == date(2026, 12, 15)).first()
    row_14 = db.query(BCVRateHistory).filter(BCVRateHistory.fecha_valor == date(2026, 12, 14)).first()
    assert row_15 is not None and abs(float(row_15.usd_rate) - 939.5581) < 1e-4
    assert row_14 is None


def test_bcv_history_uses_earliest_rate_for_jan1_holiday_instead_of_latest_december() -> None:
    """Para 2026-01-01 (feriado previo al primer registro 2026-01-02), debe usar 301.3709 y no la tasa de diciembre (~947)."""
    from datetime import date

    from src.reporting.bcv_history_service import BCVHistoryService

    db = _make_session()
    svc = BCVHistoryService(db, auto_commit=True)
    rate_jan1 = svc.get_rate_for_date(date(2026, 1, 1))
    assert abs(rate_jan1 - 301.3709) < 0.01



