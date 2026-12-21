"""Pruebas TDD: Auditoría detallada de conciliación bancaria (descartes de parseo, campos leídos y desglose de puntajes)."""

from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.data.database import Base
from src.data.models import Order, User


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()
    u = User(
        username="stmt_audit_u",
        password_hash="x",
        role="TRADER",
        tax_id="V12345678",
        spe_qualified=False,
        is_active=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    return db, u


def test_statement_preview_exposes_discarded_rows_column_mapping_and_score_breakdown() -> None:
    """Al subir un estado de cuenta, preview debe detallar filas descartadas, columnas leídas y desglose exacto de puntajes por fila."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    dt_order = datetime(2026, 12, 10, 16, 0, 0)
    db.add_all(
        [
            Order(
                user_id=user.id,
                order_number="ORD-BAN-1",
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
                payment_method="Banesco",
                created_at=dt_order,
            ),
            Order(
                user_id=user.id,
                order_number="ORD-MERC-1",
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
                payment_method="Mercantil",
                created_at=dt_order,
            ),
        ]
    )
    db.commit()

    csv_content = (
        b"BANCO BANESCO DE VENEZUELA\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo;CanalExtra\n"
        b"2026-12-10;0000;TOTAL DEBITO;100000,00;0,00;500000,00;X\n"
        b"NO_FECHA;0001;Fila corrupta;100,00;0,00;400000,00;X\n"
        b"2026-12-10;0002;Fila en cero;0,00;0,00;400000,00;X\n"
        b"2026-12-10;112233;COMPRA BANESCO P2P;100000,00;0,00;500000,00;WEB\n"
        b"2026-12-10;445566;TRANSF BANCAMIGA P2P;50000,00;0,00;450000,00;APP\n"
    )

    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_content,
        filename="banesco_dic.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.total_rows == 2
    assert len(preview.discarded_rows) == 3
    reasons = {d["reason"] for d in preview.discarded_rows}
    assert reasons == {"TOTAL_O_RESUMEN", "FECHA_INVALIDA", "MONTO_CERO_O_VACIO"}
    assert preview.discard_summary.get("TOTAL_O_RESUMEN") == 1
    assert preview.discard_summary.get("FECHA_INVALIDA") == 1
    assert preview.discard_summary.get("MONTO_CERO_O_VACIO") == 1

    assert preview.audit_summary["column_role_map"]["date"] == "Fecha"
    assert "CanalExtra" in preview.audit_summary["unmapped_columns"]
    assert preview.audit_summary["orders_in_window"] == 2

    row_matched = preview.rows[0]
    assert row_matched.matched_order_number == "ORD-BAN-1"
    assert row_matched.match_audit is not None
    assert row_matched.match_audit["stage"] == "P2P_MATCH"
    assert row_matched.match_audit["score_breakdown"]["date_pts"] == 60.0
    assert row_matched.match_audit["score_breakdown"]["bank_pts"] == 35.0
    assert row_matched.match_audit["candidates_checked"] == 2
    top_nums = [c["order_number"] for c in row_matched.match_audit["top_candidates"]]
    assert "ORD-BAN-1" in top_nums and "ORD-MERC-1" in top_nums
    merc_cand = next(c for c in row_matched.match_audit["top_candidates"] if c["order_number"] == "ORD-MERC-1")
    assert merc_cand["bank_pts"] == -45.0

    row_unmatched = preview.rows[1]
    assert row_unmatched.suggested_action == "P2P_UNMATCHED"
    assert row_unmatched.match_audit is not None
    assert row_unmatched.match_audit["stage"] == "P2P_UNMATCHED"
    assert "0" in row_unmatched.match_audit["decision_reason"]
    db.close()


def test_statement_preview_api_returns_audit_trace() -> None:
    """POST /api/accounting/statements/preview serializa discarded_rows, audit_summary y match_audit."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api.deps import get_db, require_trader
    from src.api.routes import accounting as acc_routes

    db, user = _make_db()
    db.add(
        Order(
            user_id=user.id,
            order_number="API-BAN-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            crypto_amount=50.0,
            fiat_amount=45_000.0,
            unit_price=900.0,
            fee_crypto=0.0,
            fee_fiat=0.0,
            bcv_rate=938.4,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=datetime(2026, 12, 11, 16, 0, 0),
        )
    )
    db.commit()

    app = FastAPI()
    app.include_router(acc_routes.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_trader] = lambda: user
    client = TestClient(app)

    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-12-11;0000;TOTAL CARGO;45000,00;0,00;100000,00\n"
        b"2026-12-11;998877;COMPRA P2P BANESCO;45000,00;0,00;55000,00\n"
    )

    resp = client.post(
        "/api/accounting/statements/preview",
        files={"file": ("estado.csv", csv_bytes, "text/csv")},
        data={"bank_name": "Banesco"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["discard_summary"]["TOTAL_O_RESUMEN"] == 1
    assert len(payload["discarded_rows"]) == 1
    assert payload["audit_summary"]["column_role_map"]["date"] == "Fecha"
    assert payload["audit_summary"]["orders_in_window"] == 1
    assert len(payload["rows"]) == 1
    assert payload["rows"][0]["matched_order_number"] == "API-BAN-1"
    assert payload["rows"][0]["match_audit"]["score_breakdown"]["bank_pts"] == 35.0
    db.close()


def test_preview_enrichment_via_api_key_manager_does_not_detach_orders(monkeypatch) -> None:
    """Regresión DetachedInstanceError: enriquecimiento bajo demanda vía ApiKeyManager nunca cierra la sesión padre."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from config.settings import Settings
    from src.core.binance_client import BinanceP2PClient
    from src.integrations.statement_importer import BankStatementImporter
    from src.security.api_key_manager import ApiKeyManager

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = session_factory()
    user = User(
        username="enrich_detach_u",
        password_hash="x",
        role="TRADER",
        tax_id="V99887766",
        spe_qualified=False,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    dt_order = datetime(2026, 12, 10, 16, 0, 0)
    db.add_all(
        [
            Order(
                user_id=user.id,
                order_number="AMB-DET-1",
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
                created_at=dt_order,
            ),
            Order(
                user_id=user.id,
                order_number="AMB-DET-2",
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
                created_at=dt_order,
            ),
        ]
    )
    db.commit()

    master_hex = AESGCM.generate_key(bit_length=256).hex()
    km = ApiKeyManager(master_key=master_hex, db_session_factory=session_factory)
    km.store_secret(f"user_{user.id}:binance_api_key", "test-api-key")
    km.store_secret(f"user_{user.id}:binance_private_key", "test-priv-pem")

    monkeypatch.setenv("MASTER_ENCRYPTION_KEY", master_hex)
    monkeypatch.setattr(Settings, "MASTER_ENCRYPTION_KEY", master_hex, raising=False)
    monkeypatch.setattr(BinanceP2PClient, "sync_time", lambda self: 0)
    monkeypatch.setattr(
        BinanceP2PClient,
        "get_user_order_detail",
        lambda self, num: {
            "data": {
                "orderNumber": num,
                "payMethods": [
                    {
                        "identifier": "Mercantil" if num == "AMB-DET-1" else "Banesco",
                        "payMethodName": "Mercantil" if num == "AMB-DET-1" else "Banesco",
                    }
                ],
            }
        },
    )
    monkeypatch.setattr(BinanceP2PClient, "close", lambda self: None)

    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-12-10;554433;COMPRA BANESCO P2P;100000,00;0,00;500000,00\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_amb.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )
    assert preview.total_rows == 1
    assert preview.rows[0].matched_order_number == "AMB-DET-2"
    db.close()


def test_resolve_period_opening_caches_intermediate_months() -> None:
    """resolve_period_opening debe almacenar en caché los meses intermedios recorridos para evitar O(N^2) en Cold Start."""
    from src.reporting import period_continuity as pc

    db, user = _make_db()
    db.add(
        Order(
            user_id=user.id,
            order_number="CACHE-JAN-1",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            crypto_amount=50.0,
            fiat_amount=20_000.0,
            unit_price=400.0,
            fee_crypto=0.0,
            fee_fiat=0.0,
            bcv_rate=301.37,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=datetime(2026, 1, 15, 16, 0, 0),
        )
    )
    db.commit()

    pc.invalidate_opening_cache(int(user.id))
    res = pc.resolve_period_opening(db, user, 2026, 3, cost_method="FIFO")
    assert res.initial_usdt == 50.0
    assert (int(user.id), 2026, 3, "FIFO") in pc._OPENING_CACHE
    assert (int(user.id), 2026, 2, "FIFO") in pc._OPENING_CACHE
    assert (int(user.id), 2026, 1, "FIFO") in pc._OPENING_CACHE
    db.close()
