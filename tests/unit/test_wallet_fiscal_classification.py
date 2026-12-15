"""Tests TDD (Rojo -> Verde) para SPEC-029:
Bandeja de Clasificación Fiscal (PENDING -> CLASSIFIED), diferenciación Ordinario vs. SPE,
protección del Libro Diario SHA-256, impacto en FIFO/ISLR/3.1.02 y candado en Cerrar mes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config.settings import Settings
from src.api.deps import (
    get_current_user,
    get_db,
    get_settings,
    require_authenticated,
    require_trader,
)
from src.api.main import create_app
from src.api.routes import accounting as accounting_route
from src.data.database import Base
from src.data.models import AccountingPeriodBalance, JournalEntry, Order, User, WalletMovement
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.tax_engine import FIFOCostMethod
from tests.e2e.test_user_simulation_audit import TEST_JWT_SECRET, TEST_MASTER_KEY, _request


def _make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


def _make_app(db, user: User):
    app = create_app(skip_lifespan=True)
    test_settings = Settings(
        MASTER_ENCRYPTION_KEY=TEST_MASTER_KEY,
        JWT_SECRET_KEY=TEST_JWT_SECRET,
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    return app


def _seed_user(db, *, username: str, tax_id: str | None = None, spe_qualified: bool | None = None) -> User:
    u = User(
        username=username,
        email=f"{username}@local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        tax_id=tax_id,
    )
    if spe_qualified is not None:
        u.spe_qualified = spe_qualified
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _verify_sha256_chain(entries: list[JournalEntry]) -> None:
    prev = "0" * 64
    by_entry: dict[int, tuple[float, float]] = {}
    engine_stub = AccountingEngine.__new__(AccountingEngine)
    for e in sorted(entries, key=lambda x: int(x.id or 0)):
        assert e.prev_hash == prev
        expected_hash = engine_stub._compute_hash(
            prev_hash=prev,
            entry_number=int(e.entry_number),
            date_time=e.date_time,
            account_code=str(e.account_code),
            debit=float(e.debit or 0.0),
            credit=float(e.credit or 0.0),
            reference=str(e.reference),
        )
        assert e.entry_hash == expected_hash
        prev = str(e.entry_hash)
        deb, cred = by_entry.get(int(e.entry_number), (0.0, 0.0))
        by_entry[int(e.entry_number)] = (deb + float(e.debit or 0.0), cred + float(e.credit or 0.0))
    for deb, cred in by_entry.values():
        assert abs(deb - cred) < 0.01


def test_wallet_movement_migration_backfills_historical_as_classified():
    """Migración segura: filas históricas sin nuevas columnas quedan CLASSIFIED con IGTF False."""
    import src.data.database as db_mod

    legacy_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with legacy_engine.connect() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE app_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR(50) UNIQUE NOT NULL,
                    password_hash VARCHAR(255) NOT NULL,
                    role VARCHAR(20) NOT NULL DEFAULT 'TRADER',
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at TIMESTAMP NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE wallet_movements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    movement_type VARCHAR(20) NOT NULL,
                    asset VARCHAR(20) NOT NULL,
                    amount FLOAT NOT NULL,
                    fee FLOAT NOT NULL DEFAULT 0.0,
                    network VARCHAR(30),
                    txid VARCHAR(128),
                    address VARCHAR(128),
                    note VARCHAR(255),
                    status VARCHAR(30) NOT NULL,
                    timestamp TIMESTAMP NOT NULL,
                    created_at TIMESTAMP NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO wallet_movements (user_id, movement_type, asset, amount, fee, network, txid, status, timestamp, created_at)
                VALUES (1, 'DEPOSIT', 'USDT', 50.0, 0.0, 'BINANCE_PAY', 'LEG-1', 'COMPLETED', '2026-10-05 16:00:00', '2026-10-05 16:00:00')
                """
            )
        )
        conn.commit()

    LegacySession = sessionmaker(autocommit=False, autoflush=False, bind=legacy_engine)
    with (
        patch.object(db_mod, "engine", legacy_engine),
        patch.object(db_mod, "SessionLocal", LegacySession),
    ):
        db_mod.init_db()

    cols = {c["name"] for c in inspect(legacy_engine).get_columns("wallet_movements")}
    assert {"classification_status", "fiscal_category", "igtf_applicable", "unit_cost_ves"} <= cols
    user_cols = {c["name"] for c in inspect(legacy_engine).get_columns("app_users")}
    assert "spe_qualified" in user_cols

    with legacy_engine.connect() as conn:
        row = conn.execute(
            text("SELECT classification_status, fiscal_category, igtf_applicable, unit_cost_ves FROM wallet_movements WHERE txid='LEG-1'")
        ).fetchone()
    assert row is not None
    assert row[0] == "CLASSIFIED"
    assert row[1] is None
    assert bool(row[2]) is False
    assert row[3] is None


def test_sync_binance_pay_creates_pending_with_zero_ledger_entries_and_excludes_from_fifo():
    """Sync Pay/Retiros inserta PENDING con fiscal_category=None, 0 asientos y excluido de FIFO/Live/Reconciler."""
    db = _make_session()
    user = _seed_user(db, username="sync_pending_u", tax_id="V-18000111")
    app = _make_app(db, user)
    accounting_route._BINANCE_PAY_SYNC_COOLDOWN.clear()

    pay_items = [
        {
            "transactionId": "PEND-PAY-IN-1",
            "currency": "USDT",
            "amount": "30.00",
            "transactionTime": int(datetime(2026, 11, 5, 16, 0, tzinfo=UTC).timestamp() * 1000),
            "orderType": "PAY",
            "payerInfo": {"name": "Socio", "binanceId": "101"},
        },
        {
            "transactionId": "PEND-PAY-OUT-1",
            "currency": "USDT",
            "amount": "-10.00",
            "transactionTime": int(datetime(2026, 11, 8, 16, 0, tzinfo=UTC).timestamp() * 1000),
            "orderType": "PAY",
            "receiverInfo": {"name": "Proveedor", "binanceId": "202"},
        },
    ]
    wdr_items = [
        {
            "id": "PEND-WDR-1",
            "coin": "USDT",
            "amount": "15.00",
            "transactionFee": "1.00",
            "network": "TRC20",
            "address": "TXPend1",
            "applyTime": "2026-11-12 16:00:00",
        }
    ]
    fake_client = MagicMock()
    fake_client.sync_time.return_value = 0
    fake_client.get_pay_transactions.return_value = pay_items
    fake_client.get_deposit_history.return_value = []
    fake_client.get_withdraw_history.return_value = wdr_items
    fake_km = MagicMock()
    fake_km.get_secret.return_value = "dummy"

    with (
        patch("src.security.api_key_manager.ApiKeyManager", return_value=fake_km),
        patch("src.core.binance_client.BinanceP2PClient", return_value=fake_client),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
    ):
        res = _request(
            app,
            "POST",
            "/api/accounting/wallet-movements/sync-binance-pay",
            json={"year": 2026, "month": 11, "include_spot_transfers": True},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["inserted"] == 3
    assert body["pending_classification_count"] == 3

    saved_movs = db.query(WalletMovement).filter(WalletMovement.user_id == user.id).all()
    assert len(saved_movs) == 3
    for m in saved_movs:
        assert m.classification_status == "PENDING"
        assert m.fiscal_category is None
        assert bool(m.igtf_applicable) is False
        assert m.unit_cost_ves is None

    # 0 asientos generados durante el sync
    assert db.query(JournalEntry).filter(JournalEntry.user_id == user.id).count() == 0

    # Excluidos de Live Balance y Kardex definitivo hasta ser clasificados
    live = _request(app, "GET", "/api/accounting/balances/live?year=2026&month=11").json()
    assert live["other_inflow_usdt"] == pytest.approx(0.0, abs=1e-6)
    assert live["other_outflow_usdt"] == pytest.approx(0.0, abs=1e-6)
    assert live["theoretical_usdt"] == pytest.approx(0.0, abs=1e-6)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 900.0}),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", initial_balance=0.0, initial_bcv_rate=900.0)
    assert fres.inflows_deposits == pytest.approx(0.0, abs=1e-6)
    assert fres.outflows_withdrawals == pytest.approx(0.0, abs=1e-6)
    assert fres.pending_classification_count == 3


def test_patch_classify_ordinary_taxpayer_forces_zero_igtf_and_valid_accounts():
    """Perfil Ordinario (no SPE): clasifica BUSINESS_EXPENSE y THIRD_PARTY_PAYMENT con SHA-256 y fuerza igtf_applicable=False."""
    db = _make_session()
    user = _seed_user(db, username="ord_user", tax_id="V-19123456", spe_qualified=False)
    app = _make_app(db, user)

    # Fondear inventario inicial (100 USDT @ 1,000 Bs = 100,000 Bs)
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=100.0,
            initial_usdt_cost_ves=100_000.0,
            initial_banks_json='{"Mercantil": 50000.0}',
        )
    )
    m_exp = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=20.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="ORD-WDR-EXP",
        address="Proveedor",
        note="Binance Pay PAY",
        status="COMPLETED",
        classification_status="PENDING",
        fiscal_category=None,
        igtf_applicable=False,
        timestamp=datetime(2026, 11, 10, 16, 0),
    )
    m_tp = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=10.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="ORD-WDR-TP",
        address="Tercero",
        note="Binance Pay PAY",
        status="COMPLETED",
        classification_status="PENDING",
        fiscal_category=None,
        igtf_applicable=False,
        timestamp=datetime(2026, 11, 11, 16, 0),
    )
    db.add_all([m_exp, m_tp])
    db.commit()
    db.refresh(m_exp)
    db.refresh(m_tp)

    # Cliente intenta enviar igtf_applicable=True pero usuario es Ordinario -> backend fuerza False (0%)
    res_exp = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_exp.id}/classify",
        json={"fiscal_category": "BUSINESS_EXPENSE", "igtf_applicable": True, "note": "Servidor VPS"},
    )
    assert res_exp.status_code == 200
    body_exp = res_exp.json()
    assert body_exp["classification_status"] == "CLASSIFIED"
    assert body_exp["fiscal_category"] == "BUSINESS_EXPENSE"
    assert body_exp["igtf_applicable"] is False

    res_tp = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_tp.id}/classify",
        json={"fiscal_category": "THIRD_PARTY_PAYMENT", "igtf_applicable": True, "note": "Pago tercero"},
    )
    assert res_tp.status_code == 200
    assert res_tp.json()["igtf_applicable"] is False

    entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).order_by(JournalEntry.id.asc()).all()
    _verify_sha256_chain(entries)
    codes = [(e.account_code, round(float(e.debit), 2), round(float(e.credit), 2)) for e in entries]
    assert ("5.2.03", 20_000.00, 0.00) in codes
    assert ("5.2.04", 10_000.00, 0.00) in codes

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 900.0}),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", initial_balance=100.0, initial_bcv_rate=1000.0)
    assert fres.igtf_taxable_usdt == pytest.approx(0.0, abs=0.01)
    assert fres.igtf_3pct_estimated_ves == pytest.approx(0.0, abs=0.01)


def test_patch_classify_spe_enables_3pct_igtf_for_third_party_and_zero_for_own_transfer():
    """Perfil SPE: activa IGTF 3% en THIRD_PARTY_PAYMENT y mantiene 0% en OWN_TRANSFER."""
    db = _make_session()
    user = _seed_user(db, username="spe_user", tax_id="J-50011223-4", spe_qualified=True)
    app = _make_app(db, user)

    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=100.0,
            initial_usdt_cost_ves=90_000.0,
            initial_banks_json="{}",
        )
    )
    m_tp = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=40.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="SPE-TP-1",
        note="Binance Pay",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 5, 16, 0),
    )
    m_own = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=20.0,
        fee=0.0,
        network="TRC20",
        txid="SPE-OWN-1",
        note="Salida Binance",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 6, 16, 0),
    )
    db.add_all([m_tp, m_own])
    db.commit()
    db.refresh(m_tp)
    db.refresh(m_own)

    r1 = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_tp.id}/classify",
        json={"fiscal_category": "THIRD_PARTY_PAYMENT", "igtf_applicable": True},
    )
    assert r1.status_code == 200
    assert r1.json()["igtf_applicable"] is True

    # Aunque cliente intente enviar True para OWN_TRANSFER, debe forzarse False (0%)
    r2 = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_own.id}/classify",
        json={"fiscal_category": "OWN_TRANSFER", "igtf_applicable": True},
    )
    assert r2.status_code == 200
    assert r2.json()["igtf_applicable"] is False

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 900.0}),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", initial_balance=100.0, initial_bcv_rate=900.0)
    assert fres.igtf_taxable_usdt == pytest.approx(40.0, abs=0.01)
    assert fres.igtf_3pct_estimated_ves == pytest.approx(40.0 * 900.0 * 0.03, abs=0.01)


def test_patch_classify_respects_unit_cost_ves_in_fifo_direct_income_and_owner_draw_3102():
    """unit_cost_ves entra exacto al lote FIFO, DIRECT_INCOME va a 4.1.01 y OWNER_DRAW a 3.1.02 sin ensuciar gastos ni margen P2P."""
    db = _make_session()
    user = _seed_user(db, username="owner_draw_u", tax_id="V-17555444", spe_qualified=False)
    app = _make_app(db, user)

    m_dep = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=50.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="DEP-COST-1",
        note="Depósito wallet propia",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 2, 16, 0),
    )
    m_inc = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=10.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="DEP-INC-1",
        note="Cobro servicio",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 3, 16, 0),
    )
    m_draw = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=20.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="WDR-DRAW-1",
        note="Retiro personal",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 4, 16, 0),
    )
    db.add_all([m_dep, m_inc, m_draw])
    db.commit()
    for m in (m_dep, m_inc, m_draw):
        db.refresh(m)

    with patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0):
        # 1) OWN_TRANSFER con costo real 1,040.00 (no BCV 900)
        r_dep = _request(
            app,
            "PATCH",
            f"/api/accounting/wallet-movements/{m_dep.id}/classify",
            json={"fiscal_category": "OWN_TRANSFER", "unit_cost_ves": 1040.0},
        )
        assert r_dep.status_code == 200
        assert r_dep.json()["unit_cost_ves"] == pytest.approx(1040.0, abs=0.01)

        # 2) DIRECT_INCOME valorado a BCV (900.00) -> 4.1.01 = 9,000.00
        r_inc = _request(
            app,
            "PATCH",
            f"/api/accounting/wallet-movements/{m_inc.id}/classify",
            json={"fiscal_category": "DIRECT_INCOME"},
        )
        assert r_inc.status_code == 200

        # 3) OWNER_DRAW 20 USDT -> descarga Lote 1 (1,040.00) -> DEBE 3.1.02 / HABER 1.1.05 = 20,800.00
        r_draw = _request(
            app,
            "PATCH",
            f"/api/accounting/wallet-movements/{m_draw.id}/classify",
            json={"fiscal_category": "OWNER_DRAW", "igtf_applicable": True},
        )
        assert r_draw.status_code == 200
        assert r_draw.json()["igtf_applicable"] is False

    # Orden P2P SELL para verificar costo FIFO del remanente (30 USDT @ 1,040 = 31,200 Bs) sin contaminar margen P2P
    o_sell = Order(
        user_id=user.id,
        order_number="OD-SELL-1",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=33_000.0,
        crypto_amount=30.0,
        unit_price=1100.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=900.0,
        order_status="COMPLETED",
        created_at=datetime(2026, 11, 10, 16, 0),
    )
    db.add(o_sell)
    db.commit()

    entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).order_by(JournalEntry.id.asc()).all()
    _verify_sha256_chain(entries)
    codes_map = {(e.account_code, round(float(e.debit), 2), round(float(e.credit), 2)) for e in entries}
    assert ("1.1.05", 52_000.00, 0.00) in codes_map  # 50 * 1040
    assert ("3.1.01", 0.00, 52_000.00) in codes_map
    assert ("4.1.01", 0.00, 9_000.00) in codes_map   # DIRECT_INCOME
    assert ("3.1.02", 20_800.00, 0.00) in codes_map  # OWNER_DRAW
    assert all(not str(e.account_code).startswith("5.") for e in entries)

    fifo = FIFOCostMethod(fallback_bcv_rate=900.0)
    res_list = fifo.process_orders([o_sell], wallet_movements=[m_dep, m_inc, m_draw])
    assert len(res_list) == 1
    assert res_list[0].acquisition_cost_fiat == pytest.approx(31_200.00, abs=0.01)

    with (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0),
        patch("src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates", return_value={"usd": 900.0, "eur": 900.0}),
    ):
        fres = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", initial_balance=0.0, initial_bcv_rate=900.0)
    # Margen P2P limpio (33,000 - 31,200 = 1,800 Bs) y 0 gastos deducibles contaminados por OWNER_DRAW
    assert fres.gross_peps_profit_ves == pytest.approx(1_800.00, abs=0.01)
    assert fres.deductible_fees_ves == pytest.approx(0.00, abs=0.01)


def test_reclassify_returns_409_and_period_close_lock_blocks_pending():
    """Reclasificar movimiento CLASSIFIED da 409; Cerrar mes bloquea 409 con pendientes y permite cerrar al clasificar."""
    db = _make_session()
    user = _seed_user(db, username="lock_user", tax_id="V-20999888", spe_qualified=False)
    other = _seed_user(db, username="other_user", tax_id="V-10111222", spe_qualified=False)
    app = _make_app(db, user)

    m_pend = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=25.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="LOCK-PAY-1",
        note="Binance Pay",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 15, 16, 0),
    )
    m_other = WalletMovement(
        user_id=other.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=10.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid="OTHER-PAY-1",
        note="Binance Pay",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 11, 15, 16, 0),
    )
    db.add_all([m_pend, m_other])
    db.commit()
    db.refresh(m_pend)
    db.refresh(m_other)

    # IDOR check: trader no puede clasificar movimiento de otro usuario
    idor_res = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_other.id}/classify",
        json={"fiscal_category": "OWN_TRANSFER"},
    )
    assert idor_res.status_code == 404

    # Sentido inválido -> 422
    bad_sense = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_pend.id}/classify",
        json={"fiscal_category": "OWNER_DRAW"},
    )
    assert bad_sense.status_code == 422

    # Candado Cerrar mes mientras existe 1 PENDING -> 409 Conflict
    close_blocked = _request(
        app,
        "PUT",
        "/api/accounting/period-config",
        json={
            "year": 2026,
            "month": 11,
            "initial_usdt": 0.0,
            "initial_banks": {},
            "actual_final_usdt": 25.0,
            "actual_final_banks": {},
            "mark_closed": True,
        },
    )
    assert close_blocked.status_code == 409
    assert "1" in close_blocked.json()["detail"]

    # Clasificar correctamente
    with patch("src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date", return_value=900.0):
        ok_res = _request(
            app,
            "PATCH",
            f"/api/accounting/wallet-movements/{m_pend.id}/classify",
            json={"fiscal_category": "CAPITAL_CONTRIBUTION"},
        )
    assert ok_res.status_code == 200
    assert ok_res.json()["classification_status"] == "CLASSIFIED"

    # Reintentar reclasificar -> 409 Conflict (protección inmutabilidad SHA-256)
    reclassify_res = _request(
        app,
        "PATCH",
        f"/api/accounting/wallet-movements/{m_pend.id}/classify",
        json={"fiscal_category": "DIRECT_INCOME"},
    )
    assert reclassify_res.status_code == 409

    # Ahora Cerrar mes sí procede (200 OK)
    close_ok = _request(
        app,
        "PUT",
        "/api/accounting/period-config",
        json={
            "year": 2026,
            "month": 11,
            "initial_usdt": 0.0,
            "initial_banks": {},
            "actual_final_usdt": 25.0,
            "actual_final_banks": {},
            "mark_closed": True,
        },
    )
    assert close_ok.status_code == 200
    assert close_ok.json()["is_closed"] is True
