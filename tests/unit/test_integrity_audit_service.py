"""Pruebas TDD: Auditor Contable Integral multi-hilo con detección de fallos, causas y mini-reporte."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.data.database import Base
from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    Order,
    User,
    WalletMovement,
)


def _make_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)


def _seed_user(db: Session, username: str = "int_audit_u") -> User:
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


def test_integrity_auditor_detects_bcv_drift_sha256_breaks_pending_negative_balance_and_builds_report() -> None:
    """El Auditor Contable Integral detecta en paralelo tasas BCV desfasadas, saltos SHA-256, órdenes sin asiento, PENDING y saldo negativo."""
    from src.reporting.accounting_engine import AccountingEngine
    from src.reporting.integrity_audit import format_integrity_audit_csv, run_integrity_audit

    session_factory = _make_session_factory()
    db = session_factory()
    user = _seed_user(db, "int_audit_full_u")
    uid = int(user.id)

    # 1) Compra 100 USDT en Nov 2026 con tasa BCV desfasada (999 vs ~925) y sin payment_method
    # 2) Venta 250 USDT en Nov 2026 -> deja saldo negativo (-150 USDT) sin conciliar (sin asiento Diario)
    # 3) Movimiento PENDING en Nov 2026 (DEPOSIT BINANCE_PAY 200 USDT)
    # 4) Dos asientos en Diario con salto SHA-256 intencional + 1 línea Convert legacy 3.1.01
    db.add_all(
        [
            Order(
                user_id=user.id,
                order_number="ORD-INT-BUY-1",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=100.0,
                fiat_amount=95_000.0,
                unit_price=950.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=999.0,  # desfasada
                order_status="COMPLETED",
                payment_method=None,
                created_at=datetime(2026, 11, 10, 15, 0, 0),
            ),
            Order(
                user_id=user.id,
                order_number="ORD-INT-SELL-1",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=250.0,
                fiat_amount=260_000.0,
                unit_price=1040.0,
                fee_crypto=0.0,
                fee_fiat=0.0,
                bcv_rate=0.0,  # sin tasa BCV
                order_status="COMPLETED",
                payment_method="Banesco",
                created_at=datetime(2026, 11, 15, 15, 0, 0),
            ),
            WalletMovement(
                user_id=user.id,
                movement_type="DEPOSIT",
                asset="USDT",
                amount=200.0,
                fee=0.0,
                network="BINANCE_PAY",
                txid="u1:PAY:PEND_1",
                status="COMPLETED",
                classification_status="PENDING",
                timestamp=datetime(2026, 11, 14, 15, 0, 0),
            ),
            BankVoucher(
                user_id=user.id,
                bank_name="Banesco",
                reference_number="123456",
                amount_ves=260_000.0,
                payment_method="TRANSFERENCIA",
                movement_type="CREDIT",
                verification_status="UNMATCHED",
            ),
            AccountingPeriodBalance(
                user_id=user.id,
                period="2026-11",
                initial_usdt=0.0,
                initial_usdt_cost_ves=0.0,
                is_closed=False,
                is_manual_opening=False,
            ),
        ]
    )
    db.commit()

    eng = AccountingEngine(db=db, user_id=int(user.id))
    e1 = eng._append_journal_lines(
        [
            {
                "account_code": "1.1.05",
                "account_name": "Activos Criptográficos - USDT",
                "debit": 50_000.0,
                "credit": 0.0,
                "reference": "CONVERT:LEG1:IN",
                "description": "Convert legacy",
            },
            {
                "account_code": "3.1.01",
                "account_name": "Patrimonio / Cuenta Capital del Comerciante",
                "debit": 0.0,
                "credit": 50_000.0,
                "reference": "CONVERT:LEG1:IN",
                "description": "Convert legacy 3.1.01",
            },
        ],
        datetime(2026, 11, 12, 15, 0, 0),
        "CONVERT:LEG1:IN",
        eff_uid=int(user.id),
    )
    # Inyectamos un salto SHA-256 explícito en el segundo asiento
    eng._append_journal_lines(
        [
            {
                "account_code": "1.1.01",
                "account_name": "Banco Nacional VES",
                "debit": 10_000.0,
                "credit": 0.0,
                "reference": "JUMP-1",
                "description": "Asiento con salto hash",
            },
            {
                "account_code": "2.1.09",
                "account_name": "Pasivos / Créditos Bancarios por Conciliar",
                "debit": 0.0,
                "credit": 10_000.0,
                "reference": "JUMP-1",
                "description": "Contrapartida 2.1.09",
            },
        ],
        datetime(2026, 11, 13, 15, 0, 0),
        "JUMP-1",
        eff_uid=int(user.id),
        prev_hash="f" * 64,  # Salto intencional respecto a e1[-1].entry_hash
    )
    assert e1 is not None
    db.close()

    report = run_integrity_audit(session_factory=session_factory, user_id=uid, cost_method="FIFO")

    assert report["user_id"] == uid
    assert report["rates_summary"]["orders_zero_bcv"] >= 1
    assert report["rates_summary"]["orders_bcv_drift"] >= 1
    assert report["rates_summary"]["orders_missing_payment_method"] >= 1

    assert report["journal_summary"]["unbalanced_entries"] == 0
    assert report["journal_summary"]["hash_breaks_count"] >= 1
    assert report["journal_summary"]["missing_order_journal_count"] == 2
    assert report["journal_summary"]["convert_3101_residual_count"] >= 1

    assert report["assets_summary"]["pending_count"] == 1
    assert len(report["monthly_continuity"]) >= 1
    nov_row = next(r for r in report["monthly_continuity"] if r["period"] == "2026-11")
    assert nov_row["closing_usdt"] < 0.0
    assert abs(float(report["fiscal_parity"]["peps_audit_diff_ves"])) < 0.05

    areas = {f["area"] for f in report["findings"]}
    assert "TASAS_BCV" in areas
    assert "CADENA_SHA256" in areas
    assert "ORDENES_SIN_ASIENTO" in areas
    assert "WALLET_PENDING" in areas
    assert "INVENTARIO_NEGATIVO" in areas
    assert "CONVERT_3101_LEGACY" in areas
    assert report["conclusion_summary"]

    csv_bytes = format_integrity_audit_csv(report)
    csv_txt = csv_bytes.decode("utf-8-sig")
    assert "Severidad" in csv_txt
    assert "CADENA_SHA256" in csv_txt
    assert "2026-11" in csv_txt


def test_integrity_audit_async_job_routes_and_cache_work_end_to_end() -> None:
    """POST /integrity-audit/jobs, GET /jobs/{id} (con caché + singleflight) y GET /export responden completos."""
    import time as pytime

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.deps import get_db, require_trader
    from src.api.routes import accounting as acc_routes

    acc_routes._INTEGRITY_AUDIT_JOBS.clear()
    acc_routes._INTEGRITY_AUDIT_CACHE.clear()

    session_factory = _make_session_factory()
    db = session_factory()
    user = _seed_user(db, "int_job_u")
    db.add(
        Order(
            user_id=user.id,
            order_number="JOB-ORD-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            crypto_amount=50.0,
            fiat_amount=46_000.0,
            unit_price=920.0,
            fee_crypto=0.0,
            fee_fiat=0.0,
            bcv_rate=920.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=datetime(2026, 12, 5, 15, 0, 0),
        )
    )
    db.commit()

    app = FastAPI()
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    client = TestClient(app)

    start_resp = client.post("/api/accounting/integrity-audit/jobs?cost_method=FIFO")
    assert start_resp.status_code == 200, start_resp.text
    job_id = start_resp.json()["job_id"]

    final_data = None
    for _ in range(40):
        st = client.get(f"/api/accounting/integrity-audit/jobs/{job_id}")
        assert st.status_code == 200
        body = st.json()
        if body["status"] == "COMPLETED":
            final_data = body["result"]
            break
        pytime.sleep(0.1)

    assert final_data is not None
    assert final_data["rates_summary"]["total_completed_orders"] == 1

    # Segunda llamada sin force debe responder instantáneo desde caché
    cached_resp = client.post("/api/accounting/integrity-audit/jobs?cost_method=FIFO")
    assert cached_resp.status_code == 200
    assert cached_resp.json()["status"] == "COMPLETED"
    assert cached_resp.json()["result"] is not None

    exp_resp = client.get("/api/accounting/integrity-audit/export?cost_method=FIFO")
    assert exp_resp.status_code == 200
    assert "REPORTE AUDITORIA CONTABLE INTEGRAL" in exp_resp.text
    db.close()


def test_on_demand_order_detail_enriches_ambiguous_payment_method_for_bank_reconciliation() -> None:
    """Enriquece payment_method bajo demanda vía getUserOrderDetail para desambiguar órdenes de monto repetido en conciliación."""
    from datetime import timezone
    from unittest.mock import MagicMock

    from src.core.binance_client import BinanceP2PClient
    from src.core.binance_history_syncer import enrich_orders_payment_methods_on_demand
    from src.integrations.statement_importer import BankStatementImporter, ParsedStatementRow

    session_factory = _make_session_factory()
    db = session_factory()
    user = _seed_user(db, "enrich_pm_u")

    dt_ref = datetime(2026, 12, 10, 15, 0, 0)
    ord_merc = Order(
        user_id=user.id,
        order_number="ORD-AMB-MERC",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        crypto_amount=100.0,
        fiat_amount=100_000.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=938.4,
        order_status="COMPLETED",
        payment_method=None,
        created_at=dt_ref + timedelta(minutes=1),  # Más cercana en hora pero es de Mercantil!
    )
    ord_ban = Order(
        user_id=user.id,
        order_number="ORD-AMB-BAN",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        crypto_amount=100.0,
        fiat_amount=100_000.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        fee_fiat=0.0,
        bcv_rate=938.4,
        order_status="COMPLETED",
        payment_method=None,
        created_at=dt_ref + timedelta(minutes=5),
    )
    db.add_all([ord_merc, ord_ban])
    db.commit()

    fake_client = MagicMock(spec=BinanceP2PClient)
    fake_client.get_user_order_detail.side_effect = lambda num: (
        {"data": {"orderNumber": num, "payMethods": [{"identifier": "Mercantil", "payMethodName": "Mercantil"}]}}
        if num == "ORD-AMB-MERC"
        else {"data": {"orderNumber": num, "payMethods": [{"identifier": "Banesco", "payMethodName": "Banesco"}]}}
    )

    updated = enrich_orders_payment_methods_on_demand(
        db=db,
        user_id=int(user.id),
        order_numbers=["ORD-AMB-MERC", "ORD-AMB-BAN"],
        client=fake_client,
        max_lookups=10,
    )
    assert updated == 2
    db.refresh(ord_merc)
    db.refresh(ord_ban)
    assert ord_merc.payment_method == "Mercantil"
    assert ord_ban.payment_method == "Banesco"

    vet_tz = timezone(timedelta(hours=-4))
    stmt_row = ParsedStatementRow(
        row_index=1,
        date_vet=(dt_ref.replace(tzinfo=UTC).astimezone(vet_tz)).strftime("%Y-%m-%d"),
        tx_time_vet=(dt_ref.replace(tzinfo=UTC).astimezone(vet_tz)).strftime("%H:%M:%S"),
        voucher_datetime_utc=dt_ref.replace(tzinfo=UTC),
        reference_number="99887766",
        movement_type="DEBIT",
        payment_method="TRANSFERENCIA",
        amount_ves=100_000.0,
        bank_fee_ves=0.0,
        concept="TRANSF BANESCO COMPRA",
        counterparty_name="",
        sender_id=None,
    )
    importer = BankStatementImporter()
    best_ord, _ = importer._find_best_order_match(
        row=stmt_row,
        orders=[ord_merc, ord_ban],
        used_order_numbers=set(),
        bank_name="Banesco",
    )
    assert best_ord is not None
    assert best_ord.order_number == "ORD-AMB-BAN"
    db.close()
