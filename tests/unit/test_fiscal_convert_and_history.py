"""Pruebas TDD para correcciones PEPS, Convert USDC->USDT, historial CSV, caché Ledger e ISLR."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from pytest import approx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_current_user, get_db, require_trader
from src.api.main import create_app
from src.core.islr_calculator import calculate_islr_projection
from src.data.database import Base
from src.data.models import (
    BankVoucher,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.data.repositories import WalletMovementRepository
from src.reporting.accounting_engine import AccountingEngine
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.islr_calculator import compute_islr_estimation

VET_TZ = timezone(timedelta(hours=-4))


def _vet_utc(y: int, m: int, d: int, hh: int = 12, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=VET_TZ).astimezone(UTC).replace(tzinfo=None)


def _make_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def _seed_user(db, username: str = "tdd_p2p_u", tax_id: str = "V-18555444-1", spe: bool = False) -> User:
    u = User(
        username=username,
        email=f"{username}@test.local",
        password_hash="hash",
        role="TRADER",
        is_active=True,
        tax_id=tax_id,
        spe_qualified=spe,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _make_client(db, user: User) -> TestClient:
    app = create_app(skip_lifespan=True)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    return TestClient(app)


def test_block1_list_completed_is_case_insensitive_for_convert_status() -> None:
    """Bloque 1: movimientos Convert guardados con status='Completed' deben entrar en PEPS y list_completed()."""
    db = _make_session()
    user = _seed_user(db, "b1_u")
    m_in = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=400.0,
        fee=0.0,
        network="BINANCE_CONVERT",
        txid=f"u{user.id}:CONVERT:123:IN",
        address="CONVERT<-USDC",
        note="Convert 400 USDC -> 400 USDT",
        status="Completed",
        classification_status="CLASSIFIED",
        fiscal_category="OWN_TRANSFER",
        igtf_applicable=False,
        unit_cost_ves=1000.0,
        timestamp=_vet_utc(2026, 11, 4, 12, 0),
    )
    s_usdt = Order(
        user_id=user.id,
        order_number="ORD-B1-SELL",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=440_000.0,
        crypto_amount=400.0,
        unit_price=1100.0,
        fee_crypto=0.0,
        bcv_rate=800.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=_vet_utc(2026, 11, 5, 14, 0),
    )
    db.add_all([m_in, s_usdt])
    db.commit()

    rows = WalletMovementRepository(db, user_id=user.id).list_completed(asset="USDT")
    assert len(rows) == 1

    rec = FiscalReconciler(db, user_id=user.id).reconcile_period(
        "2026-11", initial_balance=0.0, initial_bcv_rate=800.0, asset="USDT"
    )
    assert rec.uncovered_usdt == 0.0
    assert rec.acquisition_cost_ves == approx(400_000.0, abs=0.01)
    assert rec.net_profit_ves == approx(40_000.0, abs=0.01)


def test_block2_import_wallet_history_deposits_withdrawals_and_transactions() -> None:
    """Bloque 2: /wallet-movements/import-history debe importar Depósitos, Retiros y Transacciones válidas."""
    db = _make_session()
    user = _seed_user(db, "b2_u")
    client = _make_client(db, user)

    csv_dep = (
        "Hora,Moneda,Red,Cantidad,ID de transacción (TXID),Dirección,Estado\n"
        "2026-11-08 12:00:00,USDT,TRC20,250,TX-DEP-999,TAddr123,Completed\n"
    )
    r_dep = client.post(
        "/api/accounting/wallet-movements/import-history",
        files={"file": ("deposits.csv", io.BytesIO(csv_dep.encode()), "text/csv")},
    )
    assert r_dep.status_code == 200
    assert r_dep.json()["detected_type"] == "DEPOSITS"
    assert r_dep.json()["imported_movements"] == 1
    assert r_dep.json()["skipped_invalid"] == 0

    csv_wdr = (
        "Date(UTC),Coin,Network,Amount,Transaction Fee,TXID,Address,Status\n"
        "2026-11-09 15:00:00,USDT,TRC20,100,1.0,TX-WDR-888,TOutAddr,Completed\n"
    )
    r_wdr = client.post(
        "/api/accounting/wallet-movements/import-history",
        files={"file": ("withdrawals.csv", io.BytesIO(csv_wdr.encode()), "text/csv")},
    )
    assert r_wdr.status_code == 200
    assert r_wdr.json()["detected_type"] == "WITHDRAWALS"
    assert r_wdr.json()["imported_movements"] == 1

    saved_wdr = db.query(WalletMovement).filter(WalletMovement.user_id == user.id, WalletMovement.movement_type == "WITHDRAWAL").first()
    assert saved_wdr is not None
    assert saved_wdr.fee == approx(1.0)
    assert saved_wdr.status == "COMPLETED"
    assert saved_wdr.classification_status == "PENDING"

    csv_wdr_es = (
        "Hora,Moneda,Red,Cantidad,Comisión de transacción,ID de transacción (TXID),Dirección,Estado\n"
        "2026-11-09 16:00:00,USDT,TRC20,50,0.8,TX-WDR-ES-999,TOutAddr2,Completed\n"
    )
    r_wdr_es = client.post(
        "/api/accounting/wallet-movements/import-history",
        files={"file": ("retiros.csv", io.BytesIO(csv_wdr_es.encode()), "text/csv")},
    )
    assert r_wdr_es.status_code == 200
    assert r_wdr_es.json()["detected_type"] == "WITHDRAWALS"
    assert r_wdr_es.json()["imported_movements"] == 1
    saved_wdr_es = db.query(WalletMovement).filter(WalletMovement.txid.like("%TX-WDR-ES-999%")).first()
    assert saved_wdr_es is not None and saved_wdr_es.movement_type == "WITHDRAWAL" and saved_wdr_es.fee == approx(0.8)

    # Transacciones: debe omitir filas Convert (con hint) para no romper arrastre FIFO
    csv_tx = (
        "UTC_Time,Operation,Coin,Change,Remark\n"
        "2026-11-10 10:00:00,Convert,USDT,150,Converted from USDC\n"
        "2026-11-10 11:00:00,Deposit,USDT,80,External transfer\n"
    )
    r_tx = client.post(
        "/api/accounting/wallet-movements/import-history",
        files={"file": ("transactions.csv", io.BytesIO(csv_tx.encode()), "text/csv")},
    )
    assert r_tx.status_code == 200
    assert r_tx.json()["detected_type"] == "TRANSACTIONS"
    assert r_tx.json()["imported_movements"] == 1


def test_block3_convert_fifo_ignores_exhausted_lots_and_avoids_1105_duplication(monkeypatch) -> None:
    """Bloque 3: API/CSV Convert no toma lotes USDC ya vendidos ni duplica 1.1.05 o 3.1.02."""
    db = _make_session()
    user = _seed_user(db, "b3_u")
    client = _make_client(db, user)

    # Lote viejo agotado en Septiembre (500 USDC @ Bs 600 -> vendidos todos en Septiembre)
    db.add_all([
        Order(
            user_id=user.id, order_number="USDC-BUY-OLD", trade_type="BUY", asset="USDC", fiat="VES",
            fiat_amount=300_000.0, crypto_amount=500.0, unit_price=600.0, fee_crypto=0.0, bcv_rate=550.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 9, 10),
        ),
        Order(
            user_id=user.id, order_number="USDC-SELL-OLD", trade_type="SELL", asset="USDC", fiat="VES",
            fiat_amount=320_000.0, crypto_amount=500.0, unit_price=640.0, fee_crypto=0.0, bcv_rate=550.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 9, 15),
        ),
    ])
    # Lote vivo real en Noviembre (400 USDC @ Bs 1000 = Bs 400,000)
    b_new = Order(
        user_id=user.id, order_number="USDC-BUY-NEW", trade_type="BUY", asset="USDC", fiat="VES",
        fiat_amount=400_000.0, crypto_amount=400.0, unit_price=1000.0, fee_crypto=0.0, bcv_rate=800.0,
        order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 11, 2),
    )
    vb_new = BankVoucher(
        user_id=user.id, bank_name="Banesco", reference_number="REF-USDC-NEW", amount_ves=400_000.0,
        bank_fee_ves=0.0, payment_method="TRANSFERENCIA", movement_type="DEBIT",
        associated_order_number="USDC-BUY-NEW", verification_status="MATCHED",
        voucher_date=_vet_utc(2026, 11, 2),
    )
    s_usdt = Order(
        user_id=user.id, order_number="USDT-SELL-CONV", trade_type="SELL", asset="USDT", fiat="VES",
        fiat_amount=440_000.0, crypto_amount=400.0, unit_price=1100.0, fee_crypto=0.0, bcv_rate=800.0,
        order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 11, 5, 14, 0),
    )
    db.add_all([b_new, vb_new, s_usdt])
    db.commit()

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(b_new, vb_new)

    # Sincronización API Convert simulada
    from src.api.routes import accounting as acc_routes

    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.clear()

    class FakeClient:
        def __init__(self, **_kw):
            pass

        def sync_time(self):
            return None

        def get_pay_transactions(self, **_kw):
            return []

        def get_deposit_history(self, **_kw):
            return []

        def get_withdraw_history(self, **_kw):
            return []

        def get_convert_trade_flow(self, **_kw):
            ts_ms = int(_vet_utc(2026, 11, 4, 12, 0).replace(tzinfo=UTC).timestamp() * 1000)
            return [{
                "tranId": "TR-CONV-1",
                "fromAsset": "USDC",
                "toAsset": "USDT",
                "fromAmount": "400",
                "toAmount": "400",
                "createTime": ts_ms,
                "orderStatus": "SUCCESS",
            }]

    monkeypatch.setattr("src.security.api_key_manager.ApiKeyManager.get_secret", lambda _self, _name: "fake-secret")
    monkeypatch.setattr("src.core.binance_client.BinanceP2PClient", FakeClient)
    r_sync = client.post(
        "/api/accounting/wallet-movements/sync-binance-pay",
        json={"year": 2026, "month": 11, "include_spot_transfers": True},
    )
    assert r_sync.status_code == 200

    # El costo del Convert en API debe ser Bs 400,000 (NO el lote agotado de Septiembre de Bs 240,000!)
    conv_in = db.query(WalletMovement).filter(
        WalletMovement.user_id == user.id,
        WalletMovement.network == "BINANCE_CONVERT",
        WalletMovement.movement_type == "DEPOSIT",
    ).first()
    assert conv_in is not None
    assert conv_in.status == "COMPLETED"
    assert float(conv_in.unit_cost_ves or 0.0) == approx(1000.0, abs=0.01)

    # FiscalReconciler reconoce el USDT convertido sin faltantes y con utilidad exacta Bs 40,000
    rec = FiscalReconciler(db, user_id=user.id).reconcile_period(
        "2026-11", initial_balance=0.0, initial_bcv_rate=800.0, asset="USDT"
    )
    assert rec.uncovered_usdt == 0.0
    assert rec.acquisition_cost_ves == approx(400_000.0, abs=0.01)
    assert rec.net_profit_ves == approx(40_000.0, abs=0.01)

    # Libro Mayor 1.1.05 NO debe haberse duplicado a Bs 800,000 ni 3.1.02/3.1.01 contaminado
    j_1105 = db.query(JournalEntry).filter(JournalEntry.user_id == user.id, JournalEntry.account_code == "1.1.05").all()
    net_1105 = sum(float(e.debit or 0.0) - float(e.credit or 0.0) for e in j_1105)
    assert net_1105 == approx(400_000.0, abs=0.01)

    j_cap = db.query(JournalEntry).filter(
        JournalEntry.user_id == user.id, JournalEntry.account_code.in_(["3.1.01", "3.1.02"])
    ).all()
    assert len(j_cap) == 0


def test_block4_ledger_cache_invalidates_after_classification() -> None:
    """Bloque 4: clasificar un movimiento PENDING debe invalidar la caché de /api/accounting/ledger."""
    db = _make_session()
    user = _seed_user(db, "b4_u")
    client = _make_client(db, user)

    mov = WalletMovement(
        user_id=user.id,
        movement_type="DEPOSIT",
        asset="USDT",
        amount=100.0,
        fee=0.0,
        network="TRC20",
        txid="TX-CACHE-TEST",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=_vet_utc(2026, 11, 10),
    )
    db.add(mov)
    db.commit()
    db.refresh(mov)

    r1 = client.get("/api/accounting/ledger?year=2026&month=11")
    assert r1.status_code == 200

    r_cls = client.patch(
        f"/api/accounting/wallet-movements/{mov.id}/classify",
        json={"fiscal_category": "DIRECT_INCOME", "unit_cost_ves": 820.0},
    )
    assert r_cls.status_code == 200

    r2 = client.get("/api/accounting/ledger?year=2026&month=11")
    assert r2.status_code == 200
    assert r2.headers.get("X-Ledger-Cache") == "MISS"
    by_code = {row["account_code"]: row for row in r2.json()}
    assert by_code["1.1.05"]["total_debit"] == approx(82_000.0, abs=0.01)


def test_block5_islr_projection_parity_and_annualized_reference() -> None:
    """Bloque 5: core/islr_calculator debe coincidir con reporting/islr_calculator y advertir período parcial."""
    core_res = calculate_islr_projection(
        1_500_000.0, taxpayer_type="NATURAL", ut_value_ves=43.0, dependents_count=1
    ).to_dict()
    rep_res = compute_islr_estimation(
        gross_revenue_ves=10_000_000.0,
        cost_of_sales_ves=8_400_000.0,
        deductible_expenses_ves=100_000.0,
        tax_id="V-18555444-1",
        family_loads=1,
    )
    assert core_res["estimated_tax_ves"] == approx(rep_res.determined_tax_ves, abs=0.01)

    partial = calculate_islr_projection(
        25_000.0, taxpayer_type="NATURAL", ut_value_ves=43.0, period_days=30
    ).to_dict()
    assert partial["estimated_tax_ves"] == 0.0
    assert partial["annualized_net_profit_ves"] == approx(304_166.67, abs=1.0)
    assert partial["annualized_estimated_tax_ves"] > 0.0
    assert any("parcial" in w.lower() or "anual" in w.lower() for w in partial["warnings"])


def test_block6_convert_csv_hora_vet_vs_date_utc() -> None:
    """Bloque 6: columna 'Hora' en CSV Convert se interpreta en VET (UTC-4) y queda antes de venta posterior."""
    db = _make_session()
    user = _seed_user(db, "b6_u")
    client = _make_client(db, user)

    db.add(
        Order(
            user_id=user.id,
            order_number="USDC-B6-BUY",
            trade_type="BUY",
            asset="USDC",
            fiat="VES",
            fiat_amount=200_000.0,
            crypto_amount=200.0,
            unit_price=1000.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 29, 10, 0),
        )
    )
    db.commit()

    # 30/11/2026 21:30 VET -> en UTC es 01/12/2026 01:30 UTC (sigue siendo Noviembre VET!)
    csv_vet = "Hora,Vender,Comprar,Estado\n2026-11-30 21:30:00,200 USDC,200 USDT,EXITOSO\n"
    r_conv = client.post(
        "/api/accounting/wallet-movements/import-convert",
        files={"file": ("convert_vet.csv", io.BytesIO(csv_vet.encode()), "text/csv")},
    )
    assert r_conv.status_code == 200
    assert r_conv.json()["imported_conversions"] == 1

    conv_in = db.query(WalletMovement).filter(
        WalletMovement.user_id == user.id,
        WalletMovement.network == "BINANCE_CONVERT",
        WalletMovement.movement_type == "DEPOSIT",
    ).first()
    assert conv_in is not None
    # 21:30 VET + 4h = 01:30 UTC del 01/12/2026 (que al volver a VET sigue siendo 30/11/2026!)
    ts_vet = conv_in.timestamp.replace(tzinfo=UTC).astimezone(VET_TZ)
    assert (ts_vet.year, ts_vet.month, ts_vet.day, ts_vet.hour) == (2026, 11, 30, 21)


def test_block7_convert_partial_fifo_shortfall_valued_at_bcv() -> None:
    """Faltante FIFO en Convert USDC->USDT se valora a BCV oficial y conserva el costo mixto en USDT."""
    from src.data.models import BCVRateHistory

    db = _make_session()
    user = _seed_user(db, "b7_u")
    client = _make_client(db, user)

    db.add(BCVRateHistory(fecha_valor=date(2026, 11, 10), usd_rate=800.0, eur_rate=860.0, source="BCV_OFFICIAL"))
    db.add_all([
        Order(
            user_id=user.id,
            order_number="USDC-B7-BUY",
            trade_type="BUY",
            asset="USDC",
            fiat="VES",
            fiat_amount=150_000.0,
            crypto_amount=150.0,
            unit_price=1000.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 5, 10, 0),
        ),
        Order(
            user_id=user.id,
            order_number="USDT-B7-SELL",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=275_000.0,
            crypto_amount=250.0,
            unit_price=1100.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 12, 10, 0),
        ),
    ])
    db.commit()

    # Convierte 250 USDC (150 FIFO @ Bs 1000 = 150k + 100 faltante @ BCV 800 = 80k -> 230k / 250 = Bs 920)
    csv_conv = "Hora,Vender,Comprar,Estado\n2026-11-10 14:00:00,250 USDC,250 USDT,EXITOSO\n"
    r_conv = client.post(
        "/api/accounting/wallet-movements/import-convert",
        files={"file": ("convert_partial.csv", io.BytesIO(csv_conv.encode()), "text/csv")},
    )
    assert r_conv.status_code == 200
    assert r_conv.json()["imported_conversions"] == 1

    conv_in = db.query(WalletMovement).filter(
        WalletMovement.user_id == user.id,
        WalletMovement.network == "BINANCE_CONVERT",
        WalletMovement.movement_type == "DEPOSIT",
    ).first()
    assert conv_in is not None
    assert float(conv_in.unit_cost_ves or 0.0) == approx(920.0, abs=0.01)

    rec = FiscalReconciler(db, user_id=user.id).reconcile_period(
        "2026-11", initial_balance=0.0, initial_bcv_rate=800.0, asset="USDT"
    )
    assert rec.uncovered_usdt == 0.0
    assert rec.acquisition_cost_ves == approx(230_000.0, abs=0.01)
    assert rec.net_profit_ves == approx(45_000.0, abs=0.01)


def test_block8_monthly_continuity_nov_to_dec_excludes_cancelled() -> None:
    """Continuidad mensual Nov->Dic arrastra lote abierto FIFO real y excluye órdenes CANCELLED."""
    from src.data.models import AccountingPeriodBalance, BCVRateHistory
    from src.reporting.period_continuity import resolve_period_opening

    db = _make_session()
    user = _seed_user(db, "b8_u")

    db.add_all([
        BCVRateHistory(fecha_valor=date(2026, 11, 1), usd_rate=800.0, eur_rate=860.0, source="BCV_OFFICIAL"),
        BCVRateHistory(fecha_valor=date(2026, 12, 1), usd_rate=810.0, eur_rate=870.0, source="BCV_OFFICIAL"),
        Order(
            user_id=user.id,
            order_number="USDT-NOV-BUY",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            fiat_amount=200_000.0,
            crypto_amount=200.0,
            unit_price=1000.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 5, 10, 0),
        ),
        Order(
            user_id=user.id,
            order_number="USDT-NOV-SELL",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=110_000.0,
            crypto_amount=100.0,
            unit_price=1100.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 10, 10, 0),
        ),
        Order(
            user_id=user.id,
            order_number="USDT-NOV-CANC",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=57_500.0,
            crypto_amount=50.0,
            unit_price=1150.0,
            fee_crypto=0.0,
            bcv_rate=800.0,
            order_status="CANCELLED",
            payment_method="Banesco",
            created_at=_vet_utc(2026, 11, 12, 10, 0),
        ),
        Order(
            user_id=user.id,
            order_number="USDT-DEC-SELL",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=120_000.0,
            crypto_amount=100.0,
            unit_price=1200.0,
            fee_crypto=0.0,
            bcv_rate=810.0,
            order_status="COMPLETED",
            payment_method="Mercantil",
            created_at=_vet_utc(2026, 12, 5, 10, 0),
        ),
    ])
    db.commit()

    rec_nov = FiscalReconciler(db, user_id=user.id).reconcile_period(
        "2026-11", initial_balance=0.0, initial_bcv_rate=800.0, asset="USDT"
    )
    assert rec_nov.uncovered_usdt == 0.0
    assert rec_nov.gross_revenue_ves == approx(110_000.0, abs=0.01)
    assert rec_nov.net_profit_ves == approx(10_000.0, abs=0.01)

    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-11",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            actual_final_usdt=100.0,
            is_closed=True,
        )
    )
    db.commit()

    opening_dec = resolve_period_opening(db, user, 2026, 12)
    assert opening_dec.initial_usdt == approx(100.0, abs=0.0001)
    assert sum(l.total_cost_fiat for l in opening_dec.initial_lots) == approx(100_000.0, abs=0.01)

    rec_dec = FiscalReconciler(db, user_id=user.id).reconcile_period(
        "2026-12",
        initial_balance=opening_dec.initial_usdt,
        initial_bcv_rate=opening_dec.bcv_day1_rate,
        initial_lots_override=opening_dec.initial_lots,
        asset="USDT",
    )
    assert rec_dec.uncovered_usdt == 0.0
    assert rec_dec.acquisition_cost_ves == approx(100_000.0, abs=0.01)
    assert rec_dec.net_profit_ves == approx(20_000.0, abs=0.01)
