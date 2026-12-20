"""Pruebas TDD de Fase 2: Auditoría cronológica Convert <-> FIFO por fecha/hora, propósito de trabajo vs retiro 3.1.02 y clasificación en bloque."""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from src.api.deps import get_db, require_trader
from src.api.routes import accounting as acc_routes
from src.data.database import Base
from src.data.models import JournalEntry, Order, User, WalletMovement


def _make_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _make_client(db: Session, user: User) -> TestClient:
    app = FastAPI()
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    return TestClient(app)


def _seed_user(db: Session, username: str = "phase2_u", *, tax_id: str = "V12345678") -> User:
    u = User(
        username=username,
        password_hash="x",
        role="TRADER",
        tax_id=tax_id,
        spe_qualified=False,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def test_convert_audit_validates_dates_bcv_and_usdt_fifo_chain() -> None:
    """/api/accounting/convert-audit reconstruye hora VET, tasa BCV del día, FIFO USDT previo, cobertura USDC y ventas posteriores."""
    db = _make_session()
    user = _seed_user(db, "conv_audit_u")
    client = _make_client(db, user)

    # Línea de tiempo en Noviembre 2026 (hora VET = UTC-4):
    # 1) 2026-11-10 10:00 VET (14:00 UTC): Compra 200 USDT @ Bs. 900 -> FIFO USDT = 200
    # 2) 2026-11-10 11:00 VET (15:00 UTC): Compra 100 USDC @ Bs. 905 -> FIFO USDC = 100
    # 3) 2026-11-11 10:00 VET (14:00 UTC): Venta 50 USDT @ Bs. 930 -> FIFO USDT queda en 150 antes del Convert 1
    # 4) 2026-11-12 15:00 VET (19:00 UTC): Convert #1: 100 USDC -> 100 USDT (cubierto 100% por compra USDC)
    #    USDT pasa de 150 a 250; luego el 2026-11-13 vende 120 USDT -> saldo queda en 130 (CUADRADO)
    # 5) 2026-11-15 16:00 VET (20:00 UTC): Convert #2: 80 USDC -> 80 USDT SIN compras previas de USDC (BCV fallback!)
    #    Luego el 2026-11-16 vende 300 USDT (> 130 + 80 = 210 -> déficit post-convert de 90 USDT!)
    t_buy_usdt = datetime(2026, 11, 10, 14, 0, 0)
    t_buy_usdc = datetime(2026, 11, 10, 15, 0, 0)
    t_sell_1 = datetime(2026, 11, 11, 14, 0, 0)
    t_conv_1 = datetime(2026, 11, 12, 19, 0, 0)
    t_sell_2 = datetime(2026, 11, 13, 14, 0, 0)
    t_conv_2 = datetime(2026, 11, 15, 20, 0, 0)
    t_sell_3 = datetime(2026, 11, 16, 14, 0, 0)

    db.add_all([
        Order(
            user_id=user.id, order_number="C-BUY-USDT", trade_type="BUY", asset="USDT", fiat="VES",
            fiat_amount=180_000.0, crypto_amount=200.0, unit_price=900.0, fee_crypto=0.0, bcv_rate=880.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=t_buy_usdt,
        ),
        Order(
            user_id=user.id, order_number="C-BUY-USDC", trade_type="BUY", asset="USDC", fiat="VES",
            fiat_amount=90_500.0, crypto_amount=100.0, unit_price=905.0, fee_crypto=0.0, bcv_rate=880.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=t_buy_usdc,
        ),
        Order(
            user_id=user.id, order_number="C-SELL-1", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=46_500.0, crypto_amount=50.0, unit_price=930.0, fee_crypto=0.0, bcv_rate=885.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=t_sell_1,
        ),
        WalletMovement(
            user_id=user.id, movement_type="WITHDRAWAL", asset="USDC", amount=100.0, fee=0.0,
            network="BINANCE_CONVERT", txid="u1:CONVERT:C1:OUT", status="COMPLETED",
            classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
            unit_cost_ves=Decimal("905.0"), timestamp=t_conv_1,
        ),
        WalletMovement(
            user_id=user.id, movement_type="DEPOSIT", asset="USDT", amount=100.0, fee=0.0,
            network="BINANCE_CONVERT", txid="u1:CONVERT:C1:IN", status="COMPLETED",
            classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
            unit_cost_ves=Decimal("905.0"), timestamp=t_conv_1 + timedelta(milliseconds=1),
        ),
        Order(
            user_id=user.id, order_number="C-SELL-2", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=112_800.0, crypto_amount=120.0, unit_price=940.0, fee_crypto=0.0, bcv_rate=890.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=t_sell_2,
        ),
        WalletMovement(
            user_id=user.id, movement_type="WITHDRAWAL", asset="USDC", amount=80.0, fee=0.0,
            network="BINANCE_CONVERT", txid="u1:CONVERT:C2:OUT", status="COMPLETED",
            classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
            unit_cost_ves=Decimal("895.0"), timestamp=t_conv_2,
        ),
        WalletMovement(
            user_id=user.id, movement_type="DEPOSIT", asset="USDT", amount=80.0, fee=0.0,
            network="BINANCE_CONVERT", txid="u1:CONVERT:C2:IN", status="COMPLETED",
            classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
            unit_cost_ves=Decimal("895.0"), timestamp=t_conv_2 + timedelta(milliseconds=1),
        ),
        Order(
            user_id=user.id, order_number="C-SELL-3", trade_type="SELL", asset="USDT", fiat="VES",
            fiat_amount=288_000.0, crypto_amount=300.0, unit_price=960.0, fee_crypto=0.0, bcv_rate=898.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=t_sell_3,
        ),
    ])
    db.commit()

    with patch(
        "src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date",
        side_effect=lambda d: 895.0 if d.day >= 15 else 890.0,
    ):
        resp = client.get("/api/accounting/convert-audit?year=2026&month=11")

    assert resp.status_code == 200
    body = resp.json()
    assert body["total_converts"] == 2
    assert body["work_p2p_count"] == 2
    assert body["squared_count"] == 1
    assert body["post_deficit_count"] == 1

    c1, c2 = body["items"][0], body["items"][1]
    assert c1["date_vet"] == "2026-11-12"
    assert c1["timestamp_vet"].startswith("2026-11-12 15:00")
    assert c1["purpose"] == "WORK_P2P"
    assert c1["usdt_fifo_before"] == pytest.approx(150.0, abs=0.01)
    assert c1["usdt_fifo_before_cost_ves"] == pytest.approx(135_000.0, abs=0.5)
    assert c1["src_fifo_covered"] == pytest.approx(100.0, abs=0.01)
    assert c1["src_shortfall_bcv"] == pytest.approx(0.0, abs=0.01)
    assert c1["usdt_sold_after"] == pytest.approx(120.0, abs=0.01)
    assert c1["usdt_fifo_after"] == pytest.approx(130.0, abs=0.01)
    assert c1["audit_status"] == "CUADRADO"

    assert c2["date_vet"] == "2026-11-15"
    assert c2["bcv_rate_day"] == pytest.approx(895.0, abs=0.01)
    assert c2["usdt_fifo_before"] == pytest.approx(130.0, abs=0.01)
    assert c2["src_shortfall_bcv"] == pytest.approx(80.0, abs=0.01)
    assert c2["usdt_sold_after"] == pytest.approx(300.0, abs=0.01)
    assert c2["post_convert_deficit"] == pytest.approx(90.0, abs=0.01)
    assert c2["audit_status"] == "DEFICIT_POST_CONVERT"


def test_convert_purpose_defaults_to_work_and_marks_personal_owner_draw_immutably() -> None:
    """Por defecto toda Convert es WORK_P2P (1.1.05); si el comerciante la marca ahorro/retiro emite asiento compensatorio 3.1.02 <-> 1.1.05 sin mutar hashes previos."""
    db = _make_session()
    user = _seed_user(db, "conv_purpose_u")
    client = _make_client(db, user)

    t_conv = datetime(2026, 11, 14, 16, 0, 0)
    m_out = WalletMovement(
        user_id=user.id, movement_type="WITHDRAWAL", asset="USDC", amount=200.0, fee=0.0,
        network="BINANCE_CONVERT", txid="u1:CONVERT:P1:OUT", status="COMPLETED",
        classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
        unit_cost_ves=Decimal("900.0"), timestamp=t_conv,
    )
    m_in = WalletMovement(
        user_id=user.id, movement_type="DEPOSIT", asset="USDT", amount=200.0, fee=0.0,
        network="BINANCE_CONVERT", txid="u1:CONVERT:P1:IN", status="COMPLETED",
        classification_status="CLASSIFIED", fiscal_category="OWN_TRANSFER",
        unit_cost_ves=Decimal("900.0"), timestamp=t_conv + timedelta(milliseconds=1),
    )
    db.add_all([m_out, m_in])
    db.commit()
    db.refresh(m_in)

    from src.reporting.accounting_engine import AccountingEngine

    eng = AccountingEngine(db=db, user_id=int(user.id))
    orig_entries = eng.record_convert_pair(m_out, m_in, cost_ves=180_000.0)
    assert len(orig_entries) == 2
    orig_hash_0 = orig_entries[0].entry_hash

    resp = client.patch(
        "/api/accounting/wallet-movements/convert-purpose",
        json={
            "movement_in_id": int(m_in.id),
            "purpose": "NON_P2P_OWNER_DRAW",
            "note": "Ahorro personal fuera de operación P2P",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["purpose"] == "NON_P2P_OWNER_DRAW"
    assert data["fiscal_category"] == "OWNER_DRAW"

    # El asiento original conservó su hash intacto (append-only SHA-256) y se creó asiento compensatorio 3.1.02 <-> 1.1.05
    db.refresh(orig_entries[0])
    assert orig_entries[0].entry_hash == orig_hash_0
    all_entries = (
        db.query(JournalEntry)
        .filter(JournalEntry.user_id == user.id)
        .order_by(JournalEntry.id.asc())
        .all()
    )
    assert len(all_entries) == 4
    total_debe = round(sum(float(e.debit or 0.0) for e in all_entries), 2)
    total_haber = round(sum(float(e.credit or 0.0) for e in all_entries), 2)
    assert total_debe == total_haber
    assert any(e.account_code == "3.1.02" and abs(float(e.debit or 0.0) - 180_000.0) < 0.01 for e in all_entries)

    # En convert-audit ya aparece excluida de P2P (NON_P2P_EXCLUDED)
    audit = client.get("/api/accounting/convert-audit?year=2026&month=11").json()
    assert audit["non_p2p_count"] == 1
    assert audit["work_p2p_count"] == 0
    assert audit["items"][0]["audit_status"] == "NON_P2P_EXCLUDED"


def test_import_binance_convert_csv_recomputes_subsequent_converts_and_bulk_classifies_pending_pay() -> None:
    """Importar CSV de Convert más antiguo recalcula posteriores cronológicamente; classify-bulk asienta Pay PENDING en bloque con regla 0% IGTF Ordinario."""
    db = _make_session()
    user = _seed_user(db, "bulk_pay_u", tax_id="V99887766")
    client = _make_client(db, user)

    # 1) Compra 500 USDC el 2026-11-05 @ Bs. 920
    # 2) Convert CSV más reciente (2026-11-20): 200 USDC -> 200 USDT (consumirá de los 500 USDC = 920,
    #    pero al insertar luego otro Convert anterior del 2026-11-10 por 400 USDC -> el de Nov 20 quedará solo con 100 USDC @ 920 + 100 @ BCV!)
    db.add(
        Order(
            user_id=user.id, order_number="B-USDC-1", trade_type="BUY", asset="USDC", fiat="VES",
            fiat_amount=460_000.0, crypto_amount=500.0, unit_price=920.0, fee_crypto=0.0, bcv_rate=880.0,
            order_status="COMPLETED", payment_method="Banesco", created_at=datetime(2026, 11, 5, 14, 0, 0),
        )
    )
    # 3) Movimientos Binance Pay PENDING en Noviembre para clasificar en bloque como OWNER_DRAW
    p1 = WalletMovement(
        user_id=user.id, movement_type="WITHDRAWAL", asset="USDT", amount=40.0, fee=0.0,
        network="BINANCE_PAY", txid="u1:PAY:BULK1", status="COMPLETED",
        classification_status="PENDING", timestamp=datetime(2026, 11, 18, 15, 0, 0),
    )
    p2 = WalletMovement(
        user_id=user.id, movement_type="WITHDRAWAL", asset="USDT", amount=60.0, fee=0.0,
        network="BINANCE_PAY", txid="u1:PAY:BULK2", status="COMPLETED",
        classification_status="PENDING", timestamp=datetime(2026, 11, 19, 15, 0, 0),
    )
    db.add_all([p1, p2])
    db.commit()
    db.refresh(p1)
    db.refresh(p2)

    csv_newer = b"Date(UTC),Sell,Buy,Status\n2026-11-20 15:00:00,200 USDC,200 USDT,Successful\n"
    csv_older = b"Date(UTC),Sell,Buy,Status\n2026-11-10 15:00:00,400 USDC,400 USDT,Successful\n"

    with patch(
        "src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date",
        return_value=890.0,
    ):
        r_new = client.post(
            "/api/accounting/wallet-movements/import-convert",
            files={"file": ("conv_new.csv", csv_newer, "text/csv")},
        )
        assert r_new.status_code == 200
        mov_new_before = (
            db.query(WalletMovement)
            .filter(WalletMovement.user_id == user.id, WalletMovement.txid.like("%CONVERT%IN"))
            .order_by(WalletMovement.timestamp.desc())
            .first()
        )
        assert mov_new_before is not None
        assert float(mov_new_before.unit_cost_ves or 0.0) == pytest.approx(920.0, abs=0.01)

        r_old = client.post(
            "/api/accounting/wallet-movements/import-convert",
            files={"file": ("conv_old.csv", csv_older, "text/csv")},
        )
        assert r_old.status_code == 200
        db.refresh(mov_new_before)
        # Ahora Nov 10 consumió 400 USDC @ 920; para Nov 20 solo quedan 100 USDC @ 920 + 100 USDC @ 890 BCV = promedio 905 Bs/USDT
        assert float(mov_new_before.unit_cost_ves or 0.0) == pytest.approx(905.0, abs=0.05)

    # Clasificación en bloque (intentando pasar igtf_applicable=True siendo Ordinario -> debe forzar 0% IGTF!)
    bulk_res = client.post(
        "/api/accounting/wallet-movements/classify-bulk",
        json={
            "movement_ids": [int(p1.id), int(p2.id)],
            "fiscal_category": "OWNER_DRAW",
            "igtf_applicable": True,
            "note": "Gastos personales en bloque",
        },
    )
    assert bulk_res.status_code == 200
    bdata = bulk_res.json()
    assert bdata["classified_count"] == 2
    assert all(it["classification_status"] == "CLASSIFIED" for it in bdata["items"])
    assert all(it["fiscal_category"] == "OWNER_DRAW" for it in bdata["items"])
    assert all(it["igtf_applicable"] is False for it in bdata["items"])

    # Verificar Sumas Iguales y asientos 3.1.02 creados en Libro Diario
    entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).all()
    assert round(sum(float(e.debit or 0.0) for e in entries), 2) == round(
        sum(float(e.credit or 0.0) for e in entries), 2
    )
    assert len([e for e in entries if e.account_code == "3.1.02"]) == 2
