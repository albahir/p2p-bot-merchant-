"""Pruebas TDD: Convert API 180d+180d, Multas No Deducibles 5.2.05, Diagnóstico Apertura e Índices/Caché."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

from fastapi.testclient import TestClient
from pytest import approx
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_current_user, get_db, require_authenticated, require_trader
from src.api.main import create_app
from src.data.database import Base, ensure_performance_indexes
from src.data.models import (
    BCVRateHistory,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.reporting.fiscal_reconciler import FiscalReconciler
from src.reporting.period_continuity import resolve_period_opening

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
    ensure_performance_indexes(engine)
    return sessionmaker(bind=engine)()


def _seed_user(db, username: str = "tdd360_u", tax_id: str = "V-19111222-3", spe: bool = False) -> User:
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
    app.dependency_overrides[require_authenticated] = lambda: user
    return TestClient(app)


def test_convert_api_180d_plus_prev_180d_cursor_and_fifo_reconciliation(monkeypatch) -> None:
    """Sync Convert 180d recientes + 180d previos desde cursor ajusta costo FIFO cronológico aunque vengan en orden inverso."""
    from src.api.routes import accounting as acc_routes

    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.clear()
    db = _make_session()
    user = _seed_user(db, "conv360_u")
    client = _make_client(db, user)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    mar_dt = now_utc - timedelta(days=270)
    sep_dt = now_utc - timedelta(days=90)
    nov_dt = now_utc - timedelta(days=30)

    db.add_all([
        Order(
            user_id=user.id, order_number="C360-USDC-OLD", trade_type="BUY", asset="USDC", fiat="VES",
            fiat_amount=400_000.0, crypto_amount=500.0, unit_price=800.0, fee_crypto=0.0, bcv_rate=700.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=mar_dt - timedelta(days=5),
        ),
        Order(
            user_id=user.id, order_number="C360-USDC-RECENT", trade_type="BUY", asset="USDC", fiat="VES",
            fiat_amount=525_000.0, crypto_amount=500.0, unit_price=1050.0, fee_crypto=0.0, bcv_rate=880.0,
            order_status="COMPLETED", payment_method="Mercantil", created_at=sep_dt - timedelta(days=5),
        ),
        Order(
            user_id=user.id, order_number="C360-USDT-SELL", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=1_200_000.0, crypto_amount=1000.0, unit_price=1200.0, fee_crypto=0.0, bcv_rate=920.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=nov_dt,
        ),
    ])
    db.commit()

    mar_ms = int(mar_dt.replace(tzinfo=UTC).timestamp() * 1000)
    sep_ms = int(sep_dt.replace(tzinfo=UTC).timestamp() * 1000)
    all_conv = [
        {"tranId": "TR-MAR", "fromAsset": "USDC", "toAsset": "USDT", "fromAmount": "500", "toAmount": "500", "createTime": mar_ms, "orderStatus": "SUCCESS"},
        {"tranId": "TR-SEP", "fromAsset": "USDC", "toAsset": "USDT", "fromAmount": "500", "toAmount": "500", "createTime": sep_ms, "orderStatus": "SUCCESS"},
    ]
    recorded_windows: list[tuple[int, int]] = []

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

        def get_convert_trade_flow(self, start_timestamp=None, end_timestamp=None, **_kw):
            s = int(start_timestamp or 0)
            e = int(end_timestamp or 0)
            recorded_windows.append((s, e))
            return [c for c in all_conv if s <= c["createTime"] <= e]

    monkeypatch.setattr("src.security.api_key_manager.ApiKeyManager.get_secret", lambda _self, _k: "fake")
    monkeypatch.setattr("src.core.binance_client.BinanceP2PClient", FakeClient)

    # 1) Traer últimos 180 días (TR-SEP)
    r1 = client.post(
        "/api/accounting/wallet-movements/sync-binance-pay",
        json={"year": now_utc.year, "month": now_utc.month, "sync_scope": "convert_180d"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["inserted"] == 2
    assert b1["convert_total_pairs"] >= 1
    assert b1["convert_oldest_at"] is not None

    # 2) Inmediatamente traer los 180 días anteriores partiendo desde la fecha más antigua ya traída
    r2 = client.post(
        "/api/accounting/wallet-movements/sync-binance-pay",
        json={"year": now_utc.year, "month": now_utc.month, "sync_scope": "convert_prev_180d"},
    )
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["inserted"] == 2
    assert b2["convert_total_pairs"] == 2

    # Verificar que al completarse ambos bloques FIFO quedó exacto: TR-MAR = Bs 800/USDT, TR-SEP = Bs 1050/USDT!
    conv_mar = db.query(WalletMovement).filter(WalletMovement.user_id == user.id, WalletMovement.txid == f"u{user.id}:CONVERT:TR-MAR:IN").first()
    conv_sep = db.query(WalletMovement).filter(WalletMovement.user_id == user.id, WalletMovement.txid == f"u{user.id}:CONVERT:TR-SEP:IN").first()
    assert conv_mar is not None and float(conv_mar.unit_cost_ves or 0.0) == approx(800.0, abs=0.05)
    assert conv_sep is not None and float(conv_sep.unit_cost_ves or 0.0) == approx(1050.0, abs=0.05)

    rec = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", all_time=True, asset="USDT")
    assert rec.uncovered_usdt == 0.0
    assert rec.acquisition_cost_ves == approx(925_000.0, abs=1.0)
    assert rec.net_profit_ves == approx(275_000.0, abs=1.0)


def test_non_deductible_tax_penalty_5205_crypto_and_bank() -> None:
    """Multas y sanciones fiscales (5.2.05) cuadran banco/wallet sin deducir base imponible ISLR (Art. 27 LISLR)."""
    db = _make_session()
    user = _seed_user(db, "penalty_u")
    client = _make_client(db, user)

    db.add(BCVRateHistory(fecha_valor=date(2026, 11, 1), usd_rate=900.0, eur_rate=960.0, source="BCV_OFFICIAL"))
    db.add(BCVRateHistory(fecha_valor=date(2026, 11, 10), usd_rate=900.0, eur_rate=960.0, source="BCV_OFFICIAL"))
    db.add_all([
        Order(
            user_id=user.id, order_number="PEN-BUY", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=100_000.0, crypto_amount=100.0, unit_price=1000.0, fee_crypto=0.0, bcv_rate=900.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 11, 3),
        ),
        Order(
            user_id=user.id, order_number="PEN-SELL", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=115_000.0, crypto_amount=100.0, unit_price=1150.0, fee_crypto=0.0, bcv_rate=900.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 11, 6),
        ),
    ])
    db.commit()

    # 1) Pago de multa SENIAT en bolívares desde Banesco (Bs 10,000)
    r_bank_pen = client.post(
        "/api/accounting/vouchers/manual",
        json={
            "bank_name": "Banesco",
            "reference_number": "MULTA-SENIAT-01",
            "amount_ves": 10_000.0,
            "movement_type": "DEBIT",
            "payment_method": "TRANSFERENCIA",
            "concept": "Pago multa extemporaneidad SENIAT 2025",
            "date_vet": "2026-11-10",
            "action": "TAX_PENALTY",
        },
    )
    assert r_bank_pen.status_code == 200

    # 2) Pago de multa en USDT (20 USDT) -> también 5.2.05 no deducible y 0% IGTF para Ordinario
    r_wm_pen = client.post(
        "/api/accounting/wallet-movements",
        json={
            "movement_type": "WITHDRAWAL",
            "asset": "USDT",
            "amount": 20.0,
            "fee": 0.0,
            "channel": "BINANCE_PAY",
            "note": "Multa administrativa no deducible",
            "date_vet": "2026-11-12",
            "fiscal_category": "NON_DEDUCTIBLE_PENALTY",
            "igtf_applicable": True,
        },
    )
    assert r_wm_pen.status_code == 200
    assert r_wm_pen.json()["igtf_applicable"] is False

    j_5205 = db.query(JournalEntry).filter(JournalEntry.user_id == user.id, JournalEntry.account_code == "5.2.05").all()
    assert len(j_5205) >= 1
    assert sum(float(e.debit or 0.0) for e in j_5205) >= 10_000.0

    # La utilidad fiscal neta (115,000 - 100,000 = 15,000 Bs) NO debe reducirse por los Bs 10,000 de la multa!
    rec = FiscalReconciler(db, user_id=user.id).reconcile_period("2026-11", initial_balance=0.0, initial_bcv_rate=900.0, asset="USDT")
    assert rec.operating_expenses_ves == 0.0
    assert rec.net_profit_ves == approx(15_000.0, abs=0.01)
    assert rec.non_deductible_penalties_ves >= 10_000.0


def test_opening_diagnostic_prior_year_taxed_merchant() -> None:
    """Diagnóstico orientativo calcula cota mínima de déficit sin mutar asientos ni capital."""
    db = _make_session()
    user = _seed_user(db, "diag_u")
    client = _make_client(db, user)

    # Comerciante ya operaba en 2025 (ya declarado aparte); carga 2026 desde 01/01 sin poner apertura
    db.add_all([
        Order(
            user_id=user.id, order_number="D-S1", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=900_000.0, crypto_amount=1000.0, unit_price=900.0, fee_crypto=0.0, bcv_rate=700.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 1, 5),
        ),
        Order(
            user_id=user.id, order_number="D-B1", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=460_000.0, crypto_amount=500.0, unit_price=920.0, fee_crypto=0.0, bcv_rate=710.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 1, 10),
        ),
        Order(
            user_id=user.id, order_number="D-S2", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=665_000.0, crypto_amount=700.0, unit_price=950.0, fee_crypto=0.0, bcv_rate=720.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 1, 15),
        ),
    ])
    db.commit()

    r_diag = client.get("/api/accounting/opening-diagnostic?year=2026&month=1")
    assert r_diag.status_code == 200
    body = r_diag.json()
    assert body["has_deficit"] is True
    assert body["suggested_min_initial_usdt"] == approx(1200.0, abs=0.01)
    assert body["first_deficit_date_vet"].startswith("2026-01-05")
    assert db.query(JournalEntry).filter(JournalEntry.user_id == user.id).count() == 0


def test_bcv_cache_no_external_http_and_continuity_cache_and_indexes(monkeypatch) -> None:
    """BCV en BD no hace scraping en /fiscal/summary, resolve_period_opening cachea e índices existen."""
    from src.reporting import bcv_service as bcv_mod

    db = _make_session()
    user = _seed_user(db, "perf_u")
    client = _make_client(db, user)

    # Sembrar hoy y ayer VET
    today_vet = datetime.now(VET_TZ).date()
    for d_off in range(5):
        d_val = today_vet - timedelta(days=d_off)
        db.add(BCVRateHistory(fecha_valor=d_val, usd_rate=940.77, eur_rate=1005.73, source="bcv_official"))
    db.add(
        Order(
            user_id=user.id, order_number="PERF-B1", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=100_000.0, crypto_amount=100.0, unit_price=1000.0, fee_crypto=0.0, bcv_rate=940.77,
            order_status="COMPLETED", payment_method="Banesco", created_at=_vet_utc(2026, 12, 2),
        )
    )
    db.commit()

    scrape_calls = 0

    def _fail_if_scraped(self):
        nonlocal scrape_calls
        scrape_calls += 1

    monkeypatch.setattr(bcv_mod.BCVService, "_scrape_bcv_official", _fail_if_scraped)
    monkeypatch.setattr(bcv_mod.BCVService, "_fetch_from_fallback_api", _fail_if_scraped)

    r1 = client.get("/api/fiscal/summary?cost_method=FIFO&all_time=true")
    assert r1.status_code == 200
    assert r1.json()["bcv_rate"] == approx(940.77, abs=0.01)
    assert scrape_calls == 0

    # Caché de continuidad y limpieza
    op1 = resolve_period_opening(db, user, 2026, 12)
    op2 = resolve_period_opening(db, user, 2026, 12)
    assert op1.initial_usdt == op2.initial_usdt

    # Índices creados por ensure_performance_indexes
    insp = inspect(db.get_bind())
    ord_idx = {ix["name"] for ix in insp.get_indexes("orders")}
    bv_idx = {ix["name"] for ix in insp.get_indexes("bank_vouchers")}
    wm_idx = {ix["name"] for ix in insp.get_indexes("wallet_movements")}
    assert "idx_orders_user_status_created" in ord_idx
    assert "idx_bank_vouchers_user_status_order" in bv_idx
    assert "idx_bank_vouchers_user_date" in bv_idx
    assert "idx_wallet_mov_user_class_ts" in wm_idx


def test_bcv_2026_seed_coverage_full_year() -> None:
    """Verifica que el seed histórico BCV cubre todo el año 2026 (Enero a Diciembre) y se siembra en BD."""
    import json
    from datetime import date
    from pathlib import Path

    from src.reporting.bcv_history_service import BCVHistoryService

    seed_items = json.loads(Path("src/data/bcv_rates_seed.json").read_text(encoding="utf-8"))
    dates = sorted(x["fecha_valor"] for x in seed_items)
    assert len(dates) >= 230
    assert dates[0] <= "2026-01-02"
    assert dates[-1] >= "2026-12-18"

    db = _make_session()
    svc = BCVHistoryService(db)
    inserted = svc.seed_historical_rates_if_missing()
    assert inserted >= 230
    assert svc.get_rate_for_date(date(2026, 1, 2)) == approx(301.3709, abs=0.01)
    assert svc.get_rate_for_date(date(2026, 12, 18)) == approx(940.7704, abs=0.01)


def test_background_sync_jobs_orders_and_convert(monkeypatch) -> None:
    """Los endpoints /jobs de órdenes y Binance Pay/Convert responden inmediatamente y aíslan por usuario."""
    import time

    from src.api.routes import accounting as acc_route
    from src.api.routes import orders as ord_route
    from src.api.schemas.orders import SyncOrdersResponse

    db = _make_session()
    user1 = _seed_user(db, "job_u1")
    user2 = _seed_user(db, "job_u2")
    client1 = _make_client(db, user1)
    client2 = _make_client(db, user2)

    monkeypatch.setattr(ord_route, "_resolve_user_binance_keys", lambda *_a, **_kw: ("k", "p"))
    monkeypatch.setattr(
        ord_route,
        "_execute_sync_binance_orders",
        lambda *_a, **_kw: SyncOrdersResponse(
            success=True,
            total_fetched=2,
            orders_inserted=2,
            orders_existing=0,
            buy_orders=1,
            sell_orders=1,
            total_volume_usdt=100.0,
            total_volume_fiat=100_000.0,
            message="OK",
        ),
    )
    r_ord = client1.post("/api/orders/sync/jobs", json={"days": 30})
    assert r_ord.status_code == 200
    ord_job = r_ord.json()["job_id"]

    # Usuario 2 no debe poder consultar el trabajo del usuario 1
    assert client2.get(f"/api/orders/sync/jobs/{ord_job}").status_code == 404

    for _ in range(25):
        st = client1.get(f"/api/orders/sync/jobs/{ord_job}")
        assert st.status_code == 200
        if st.json()["status"] == "COMPLETED":
            assert st.json()["result"]["orders_inserted"] == 2
            break
        time.sleep(0.02)
    else:
        raise AssertionError("orders sync job did not complete")

    monkeypatch.setattr(acc_route, "_preflight_binance_pay_sync", lambda *_a, **_kw: ("k", "p"))
    monkeypatch.setattr(
        acc_route,
        "_execute_sync_binance_pay_movements",
        lambda *_a, **_kw: acc_route.SyncBinancePayResponse(success=True, fetched=4, inserted=4, existing=0, message="OK"),
    )
    r_pay = client1.post(
        "/api/accounting/wallet-movements/sync-binance-pay/jobs",
        json={"year": 2026, "month": 12, "include_spot_transfers": True, "sync_scope": "convert_prev_180d"},
    )
    assert r_pay.status_code == 200
    pay_job = r_pay.json()["job_id"]
    assert client2.get(f"/api/accounting/wallet-movements/sync-binance-pay/jobs/{pay_job}").status_code == 404

    for _ in range(25):
        st2 = client1.get(f"/api/accounting/wallet-movements/sync-binance-pay/jobs/{pay_job}")
        assert st2.status_code == 200
        if st2.json()["status"] == "COMPLETED":
            assert st2.json()["result"]["inserted"] == 4
            break
        time.sleep(0.02)
    else:
        raise AssertionError("binance pay sync job did not complete")


def test_detailed_peps_gap_date_range_and_cache(monkeypatch) -> None:
    """/api/fiscal/summary expone fechas exactas de déficit, desglose pendiente y cachea consultas idénticas."""
    from src.api.routes import fiscal as fiscal_routes
    from src.data.models import WalletMovement

    db = _make_session()
    user = _seed_user(db, "gap_cache_u")
    client = _make_client(db, user)

    now_utc = datetime.now(UTC).replace(tzinfo=None)
    old_dt = now_utc - timedelta(days=220)
    db.add_all([
        Order(
            user_id=user.id, order_number="G-SELL-1", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=400_000.0, crypto_amount=500.0, unit_price=800.0, fee_crypto=0.0, bcv_rate=700.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=old_dt,
        ),
        WalletMovement(
            user_id=user.id, txid="u1:PAY:PEND1", movement_type="DEPOSIT", asset="USDT",
            amount=100.0, fee=0.0, status="COMPLETED", classification_status="PENDING",
            timestamp=now_utc - timedelta(days=5),
        ),
    ])
    db.commit()

    calls = 0
    orig_reconcile = fiscal_routes.FiscalReconciler.reconcile_period

    def _counted_reconcile(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_reconcile(self, *args, **kwargs)

    monkeypatch.setattr(fiscal_routes.FiscalReconciler, "reconcile_period", _counted_reconcile)

    r1 = client.get("/api/fiscal/summary?cost_method=FIFO&all_time=true")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["uncovered_usdt"] == approx(500.0, abs=0.01)
    assert d1["uncovered_orders_count"] == 1
    assert d1["uncovered_date_from"] is not None
    assert d1["uncovered_date_to"] == d1["uncovered_date_from"]
    assert d1["pending_deposits_count"] == 1
    assert d1["pending_deposits_crypto"] == approx(100.0, abs=0.01)
    assert d1["needs_csv_over_180d"] is True
    assert calls == 1

    # Segunda llamada idéntica debe servirse de _FISCAL_SUMMARY_CACHE sin recalcular
    r2 = client.get("/api/fiscal/summary?cost_method=FIFO&all_time=true")
    assert r2.status_code == 200
    assert r2.json()["uncovered_usdt"] == approx(500.0, abs=0.01)
    assert calls == 1


def test_orders_sync_365d_chains_convert_and_clamps_p2p(monkeypatch) -> None:
    """Ventana inteligente 365d ejecuta sync P2P (máx. 180d) y encadena Convert 365d devolviendo cobertura."""
    from types import SimpleNamespace

    from src.api.routes import orders as ord_route
    from src.api.schemas.orders import SyncOrdersRequest

    db = _make_session()
    user = _seed_user(db, "sync365_u")
    monkeypatch.setattr(ord_route, "_resolve_user_binance_keys", lambda *_a, **_kw: ("k", "p"))

    class FakeClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr("src.core.binance_client.BinanceP2PClient", FakeClient)
    monkeypatch.setattr(
        ord_route.BinanceHistorySyncer,
        "sync_orders",
        lambda *_a, **_kw: SimpleNamespace(
            success=True,
            total_fetched=3,
            orders_inserted=3,
            orders_existing=0,
            orders_updated=0,
            cancelled_skipped=0,
            reconciled_vouchers=0,
            buy_orders=2,
            sell_orders=1,
            total_volume_usdt=300.0,
            total_volume_fiat=300_000.0,
            effective_days=180,
            days_clamped=True,
            orders=[],
            warnings=["P2P clamped a 180d."],
        ),
    )
    monkeypatch.setattr(ord_route, "_sync_convert_365d_chain", lambda *_a, **_kw: (12, "2026-01-10", None))

    res = ord_route._execute_sync_binance_orders(SyncOrdersRequest(days=365), db, user.id, ord_route.Settings())
    assert res.days_clamped is True
    assert res.effective_days == 180
    assert res.convert_pairs_synced == 12
    assert res.convert_oldest_at == "2026-01-10"
    assert res.needs_csv_over_180d is True
    assert "Convert 365d: 12 pares nuevos (desde 2026-01-10)" in res.message


def test_convert_sync_paginates_more_data_and_supports_order_id_fallback(monkeypatch) -> None:
    """Cuando Convert API devuelve moreData=True divide el rango y soporta registros con orderId sin tranId/quoteId."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.deps import get_db, require_trader
    from src.api.routes import accounting as acc_routes

    db = _make_session()
    user = _seed_user(db, "conv_moredata_u")
    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.clear()

    app = FastAPI()
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    client = TestClient(app)

    now_utc = datetime.now(UTC)
    t1_ms = int((now_utc - timedelta(days=12)).timestamp() * 1000)
    t2_ms = int((now_utc - timedelta(days=2)).timestamp() * 1000)

    c1 = {
        "tranId": "TR-MORE-1",
        "fromAsset": "USDC",
        "fromAmount": "100.0",
        "toAsset": "USDT",
        "toAmount": "100.0",
        "createTime": t1_ms,
        "orderStatus": "SUCCESS",
    }
    # Segundo registro trae solo orderId (sin tranId ni quoteId)
    c2 = {
        "orderId": "ORD-ONLY-2",
        "fromAsset": "USDC",
        "fromAmount": "50.0",
        "toAsset": "USDT",
        "toAmount": "50.0",
        "createTime": t2_ms,
        "orderStatus": "SUCCESS",
    }

    class FakeMoreDataClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def check_api_restrictions(self):
            return None

        def get_pay_transactions(self, **_kw):
            return []

        def get_deposit_history(self, **_kw):
            return []

        def get_withdraw_history(self, **_kw):
            return []

        def get_convert_trade_flow_page(self, start_timestamp=None, end_timestamp=None, **_kw):
            s = int(start_timestamp or 0)
            e = int(end_timestamp or 0)
            in_win = [c for c in (c1, c2) if s <= c["createTime"] <= e]
            # Si ambos caen en la misma sub-ventana, simula límite paginado moreData=True devolviendo solo el más reciente
            if len(in_win) > 1:
                return [c2], True
            return in_win, False

    monkeypatch.setattr("src.security.api_key_manager.ApiKeyManager.get_secret", lambda _self, _k: "fake")
    monkeypatch.setattr("src.core.binance_client.BinanceP2PClient", FakeMoreDataClient)

    resp = client.post(
        "/api/accounting/wallet-movements/sync-binance-pay",
        json={"year": now_utc.year, "month": now_utc.month, "sync_scope": "convert_180d"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["inserted"] == 4
    assert "Consultado " in body["message"]

    order_id_row = (
        db.query(WalletMovement)
        .filter(
            WalletMovement.user_id == user.id,
            WalletMovement.txid == f"u{user.id}:CONVERT:ORD-ONLY-2:OUT",
        )
        .first()
    )
    assert order_id_row is not None
    assert float(order_id_row.amount) == approx(50.0, abs=1e-4)


def test_convert_sync_surfaces_api_error_warning(monkeypatch) -> None:
    """Errores en Convert API no se ocultan en silencio; se informa al usuario en message."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.deps import get_db, require_trader
    from src.api.routes import accounting as acc_routes

    db = _make_session()
    user = _seed_user(db, "conv_err_u")
    acc_routes._BINANCE_PAY_SYNC_COOLDOWN.clear()

    app = FastAPI()
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    client = TestClient(app)

    class FakeErrClient:
        def __init__(self, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def check_api_restrictions(self):
            return None

        def get_pay_transactions(self, **_kw):
            return []

        def get_deposit_history(self, **_kw):
            return []

        def get_withdraw_history(self, **_kw):
            return []

        def get_convert_trade_flow_page(self, **_kw):
            raise RuntimeError("Binance Convert HTTP 400: startTime out of retention")

    monkeypatch.setattr("src.security.api_key_manager.ApiKeyManager.get_secret", lambda _self, _k: "fake")
    monkeypatch.setattr("src.core.binance_client.BinanceP2PClient", FakeErrClient)

    now_utc = datetime.now(UTC)
    resp = client.post(
        "/api/accounting/wallet-movements/sync-binance-pay",
        json={"year": now_utc.year, "month": now_utc.month, "sync_scope": "convert_180d"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["inserted"] == 0
    assert "Advertencia Convert" in body["message"]
    assert "Consultado " in body["message"]

