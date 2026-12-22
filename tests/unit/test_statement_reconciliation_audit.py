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


def test_banesco_implicit_030pct_transfer_and_min_14bs_same_ref_fees() -> None:
    """En extractos Banesco, débitos contiguos misma fecha/ref por 0.30% o tarifa mínima Bs. 14,00 son BANK_FEE aunque el concepto sea TRANSFERENCIA."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    db.add(
        Order(
            user_id=user.id,
            order_number="ORD-BAN-30",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            crypto_amount=100.0,
            fiat_amount=151_971.99,
            unit_price=1519.72,
            fee_crypto=0.0,
            fee_fiat=0.0,
            bcv_rate=930.0,
            order_status="COMPLETED",
            payment_method="Banesco",
            created_at=datetime(2026, 10, 30, 16, 0, 0),
        )
    )
    db.commit()

    # Caso 1: 0.30% (455.91 = trunc(151971.99 * 0.003)) con concepto genérico sin "MOVIL"/"BANESCO"
    # Caso 2: Monto pequeño (2000.00 -> 0.30% = 6.00 < 14.00) con tarifa mínima Bs. 14.00 misma fecha/ref
    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-30;63035661116;TRF PAGO TERCEROS OTRO BCO;151971,99;0,00;500000,00\n"
        b"2026-10-30;63035661116;CARGO OPERACION BANCARIA;455,91;0,00;499544,09\n"
        b"2026-10-30;62880586964;TRF PAGO TERCEROS OTRO BCO;2000,00;0,00;497544,09\n"
        b"2026-10-30;62880586964;CARGO PAGO A TERCEROS;14,00;0,00;497530,09\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_oct_fees.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.total_rows == 4
    assert preview.rows[0].suggested_action == "P2P_MATCH"
    assert preview.rows[1].suggested_action == "BANK_FEE"
    assert preview.rows[1].bank_fee_ves == 455.91
    assert preview.rows[2].suggested_action == "P2P_UNMATCHED"
    assert preview.rows[3].suggested_action == "BANK_FEE"
    assert preview.rows[3].bank_fee_ves == 14.00
    assert preview.bank_fee_count == 2
    assert preview.unmatched_count == 1
    db.close()


def test_banesco_standalone_14bs_rejected_pago_movil_is_bank_fee() -> None:
    """Tarifario BCV vigente: cargo aislado de Bs. 14,00 sin orden P2P en Pago Móvil/Banesco corresponde a comisión mínima o rechazo (5.2.01)."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-30;63036158289;PAGO MOVIL RECHAZADO ENVIO;14,00;0,00;497516,09\n"
        b"2026-10-30;63036747576;TRF PAGO TERCEROS;12000,00;0,00;485516,09\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_pm_rechazo.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.total_rows == 2
    assert preview.rows[0].suggested_action == "BANK_FEE"
    assert preview.rows[0].bank_fee_ves == 14.00
    assert preview.rows[0].match_audit is not None
    assert preview.rows[0].match_audit["stage"] == "BANK_FEE"
    assert preview.rows[1].suggested_action == "P2P_UNMATCHED"
    assert preview.bank_fee_count == 1
    assert preview.unmatched_count == 1
    db.close()


def test_january_2026_statement_uses_2bs_historical_bcv_tariff_and_does_not_misclassify_14bs() -> None:
    """Enero 2026 (previo a G.O. 43.427 / 7.073): mínimo/rechazo Pago Móvil era Bs. 2,00 y un débito aislado de Bs. 14,00 NO debe forzarse a BANK_FEE."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-01-15;61001122334;TRF PAGO TERCEROS;300,00;0,00;10000,00\n"
        b"2026-01-15;61001122334;CARGO PAGO A TERCEROS;2,00;0,00;9998,00\n"
        b"2026-01-15;61001122335;PAGO MOVIL RECHAZADO ENVIO;2,00;0,00;9996,00\n"
        b"2026-01-15;61009988776;PAGO MOVIL SALIENTE;14,00;0,00;9982,00\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_ene_2026.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.total_rows == 4
    assert preview.rows[0].suggested_action == "P2P_UNMATCHED"
    assert preview.rows[1].suggested_action == "BANK_FEE"
    assert preview.rows[1].bank_fee_ves == 2.00
    assert preview.rows[2].suggested_action == "BANK_FEE"
    assert preview.rows[2].bank_fee_ves == 2.00
    # Bs. 14,00 aislado en enero 2026 no correspondía al mínimo vigente de Bs. 2,00
    assert preview.rows[3].suggested_action == "P2P_UNMATCHED"
    assert preview.bank_fee_count == 2
    assert preview.unmatched_count == 2
    db.close()


def test_long_weekend_lunes_bancario_saturday_order_matches_tuesday_settlement() -> None:
    """Sábado (2026-10-10) liquidado el martes (2026-10-13) por lunes bancario (+3d) debe conciliar, sin abrir +3d entre semana."""
    from datetime import UTC, datetime, timedelta, timezone

    from src.data.models import Order
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    vet = timezone(timedelta(hours=-4))
    sat_order = Order(
        user_id=int(user.id),
        order_number="ORD-LUNES-BANCARIO-001",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=15791.57,
        crypto_amount=16.5,
        unit_price=957.06,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 10, 10, 14, 30, tzinfo=vet).astimezone(UTC),
    )
    midweek_order = Order(
        user_id=int(user.id),
        order_number="ORD-MIDWEEK-3D-002",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=19999.00,
        crypto_amount=20.0,
        unit_price=999.95,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 10, 12, 14, 30, tzinfo=vet).astimezone(UTC),
    )
    db.add_all([sat_order, midweek_order])
    db.commit()

    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-13;62745001122;MOVIL CCE;15791,57;0,00;50000,00\n"
        b"2026-10-15;62745009999;MOVIL CCE;19999,00;0,00;30001,00\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_oct_lunes_bancario.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.rows[0].suggested_action == "P2P_MATCH"
    assert preview.rows[0].matched_order_number == "ORD-LUNES-BANCARIO-001"
    # Lunes (10-12) -> Jueves (10-15) no es fin de semana/lunes bancario: sigue rechazándose
    assert preview.rows[1].suggested_action == "P2P_UNMATCHED"
    db.close()


def test_long_holiday_4d_carnaval_and_semana_santa_settlement() -> None:
    """Carnaval (Sáb→Mié +4d) y Semana Santa (Jue→Lun +4d) deben conciliar con nota explícita, sin abrir +4d entre semana."""
    from datetime import UTC, datetime, timedelta, timezone

    from src.data.models import Order
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    vet = timezone(timedelta(hours=-4))
    carnaval_order = Order(
        user_id=int(user.id),
        order_number="ORD-CARNAVAL-4D-001",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=12500.00,
        crypto_amount=15.0,
        unit_price=833.33,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 2, 14, 15, 0, tzinfo=vet).astimezone(UTC),  # Sábado
    )
    semana_santa_order = Order(
        user_id=int(user.id),
        order_number="ORD-SEMANA-SANTA-4D-002",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=25400.00,
        crypto_amount=30.0,
        unit_price=846.67,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 4, 2, 16, 0, tzinfo=vet).astimezone(UTC),  # Jueves Santo
    )
    midweek_order = Order(
        user_id=int(user.id),
        order_number="ORD-NO-BRIDGE-4D-003",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=18888.00,
        crypto_amount=20.0,
        unit_price=944.40,
        order_status="COMPLETED",
        payment_method="Banesco",
        created_at=datetime(2026, 10, 13, 12, 0, tzinfo=vet).astimezone(UTC),  # Martes
    )
    db.add_all([carnaval_order, semana_santa_order, midweek_order])
    db.commit()

    # Carnaval +4d (Sáb 14-02 -> Mié 18-02)
    csv_carnaval = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-02-18;62000111222;MOVIL CCE;12500,00;0,00;40000,00\n"
    )
    prev_carnaval = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_carnaval,
        filename="banesco_carnaval.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )
    assert prev_carnaval.rows[0].suggested_action == "P2P_MATCH"
    assert prev_carnaval.rows[0].matched_order_number == "ORD-CARNAVAL-4D-001"
    assert "puente largo" in (prev_carnaval.rows[0].match_audit or {}).get("decision_reason", "").lower()

    # Semana Santa +4d (Jue 02-04 -> Lun 06-04) y rechazo Mar 13-10 -> Sáb 17-10 (+4d sin puente)
    csv_ss = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-04-06;62000333444;TRANS,CTAS. A TERCEROS;0,00;25400,00;65400,00\n"
    )
    prev_ss = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_ss,
        filename="banesco_semana_santa.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )
    assert prev_ss.rows[0].suggested_action == "P2P_MATCH"
    assert prev_ss.rows[0].matched_order_number == "ORD-SEMANA-SANTA-4D-002"

    csv_no_bridge = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-17;62000555666;MOVIL CCE;18888,00;0,00;10000,00\n"
    )
    prev_no = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_no_bridge,
        filename="banesco_no_bridge.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )
    assert prev_no.rows[0].suggested_action == "P2P_UNMATCHED"
    db.close()


def test_non_p2p_tc_visa_ignored_and_unknown_unmatched_concepts_discovered() -> None:
    """Cargos TC VISA / PAGO TDC se excluyen, comisiones SMS / reverso CCE van a BANK_FEE y conceptos atípicos sin cruce quedan listados en audit_summary."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-05;03853468522;PAGO AUTOMATICO TC VISA;100,36;0,00;50000,00\n"
        b"2026-10-27;45452038534;PAGO TDC C/C EN CUENTA45452038;500,00;0,00;49500,00\n"
        b"2026-10-30;00029102026;Comision Servicio SMS;54,00;0,00;49446,00\n"
        b"2026-10-30;63005313308;COM, REV. PAGO MOVIL CCE;14,00;0,00;49432,00\n"
        b"2026-10-05;62760000001;COBRO SEGURO VEHICULO POLIZA 99;450,00;0,00;48982,00\n"
        b"2026-10-05;62760000002;Banesco Pago Movil;12000,00;0,00;36982,00\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_unknown_concepts.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    assert preview.rows[0].suggested_action == "IGNORE"
    assert preview.rows[1].suggested_action == "IGNORE"
    assert preview.rows[2].suggested_action == "BANK_FEE"
    assert preview.rows[3].suggested_action == "BANK_FEE"
    assert preview.rows[4].suggested_action == "P2P_UNMATCHED"
    assert preview.rows[5].suggested_action == "P2P_UNMATCHED"
    unknown = preview.audit_summary.get("unmatched_unknown_concepts", [])
    assert len(unknown) == 1
    assert "COBRO SEGURO VEHICULO" in unknown[0]["concept"]
    assert unknown[0]["count"] == 1
    assert unknown[0]["total_ves"] == 450.00
    db.close()
