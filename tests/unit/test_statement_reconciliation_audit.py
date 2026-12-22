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
        b"2026-10-27;63000000001;DE CANAL ELECTRONICO;684,00;0,00;48816,00\n"
        b"2026-10-30;00029102026;Comision Servicio SMS;54,00;0,00;48762,00\n"
        b"2026-10-30;63005313308;COM, REV. PAGO MOVIL CCE;14,00;0,00;48748,00\n"
        b"2026-10-05;62760000001;COBRO SEGURO VEHICULO POLIZA 99;450,00;0,00;48298,00\n"
        b"2026-10-05;62760000002;Banesco Pago Movil;12000,00;0,00;36298,00\n"
        b"2026-10-05;62760000003;TRANS,CTAS;500,00;0,00;35798,00\n"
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
    assert preview.rows[2].suggested_action == "IGNORE"
    assert preview.rows[3].suggested_action == "BANK_FEE"
    assert preview.rows[4].suggested_action == "BANK_FEE"
    assert preview.rows[5].suggested_action == "P2P_UNMATCHED"
    assert preview.rows[6].suggested_action == "P2P_UNMATCHED"
    assert preview.rows[7].suggested_action == "P2P_UNMATCHED"
    unknown = preview.audit_summary.get("unmatched_unknown_concepts", [])
    assert len(unknown) == 1
    assert "COBRO SEGURO VEHICULO" in unknown[0]["concept"]
    assert unknown[0]["count"] == 1
    assert unknown[0]["total_ves"] == 450.00
    db.close()


def test_daily_binance_reconciliation_with_vet_hours_and_order_drilldown() -> None:
    """Cuadre diario debe agrupar órdenes Binance por día VET, registrar primera/última hora HH:MM:SS y su estado horario."""
    from datetime import UTC, datetime, timedelta, timezone

    from src.data.models import BankVoucher, Order
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    vet = timezone(timedelta(hours=-4))

    o1 = Order(
        user_id=int(user.id),
        order_number="ORD-DAY10-0815",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=10000.00,
        crypto_amount=10.0,
        unit_price=1000.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Ana",
        created_at=datetime(2026, 10, 10, 8, 15, 30, tzinfo=vet).astimezone(UTC),
    )
    o2 = Order(
        user_id=int(user.id),
        order_number="ORD-DAY10-1445",
        trade_type="SELL",
        asset="USDT",
        fiat="VES",
        fiat_amount=25000.00,
        crypto_amount=25.0,
        unit_price=1000.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        counterparty_name="Luis",
        created_at=datetime(2026, 10, 10, 14, 45, 10, tzinfo=vet).astimezone(UTC),
    )
    o3 = Order(
        user_id=int(user.id),
        order_number="ORD-DAY10-1920",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=5000.00,
        crypto_amount=5.0,
        unit_price=1000.0,
        order_status="COMPLETED",
        payment_method="Banesco",
        counterparty_name="Pedro",
        created_at=datetime(2026, 10, 10, 19, 20, 5, tzinfo=vet).astimezone(UTC),
    )
    prev_v = BankVoucher(
        user_id=int(user.id),
        bank_name="Mercantil",
        reference_number="99887766",
        amount_ves=25000.00,
        movement_type="CREDIT",
        associated_order_number="ORD-DAY10-1445",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 10, 10, 15, 0, tzinfo=vet).astimezone(UTC),
    )
    db.add_all([o1, o2, o3, prev_v])
    db.commit()

    csv_bytes = (
        b"BANCO BANESCO\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-10-10;62700011122;MOVIL CCE;10000,00;0,00;40000,00\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="banesco_daily_hours.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banesco",
    )

    daily = preview.audit_summary.get("daily_binance_reconciliation", [])
    assert len(daily) == 1
    d = daily[0]
    assert d["date_vet"] == "2026-10-10"
    assert d["first_time_vet"] == "08:15:30"
    assert d["last_time_vet"] == "19:20:05"
    assert d["buy_count"] == 2
    assert d["buy_ves"] == 15000.00
    assert d["sell_count"] == 1
    assert d["sell_ves"] == 25000.00
    assert d["matched_now_count"] == 1
    assert d["matched_now_buy_ves"] == 10000.00
    assert d["matched_prev_count"] == 1
    assert d["matched_prev_sell_ves"] == 25000.00
    assert d["pending_count"] == 1
    assert d["pending_buy_ves"] == 5000.00
    assert [o["time_vet"] for o in d["orders"]] == ["08:15:30", "14:45:10", "19:20:05"]
    assert [o["status"] for o in d["orders"]] == ["MATCHED_NOW", "MATCHED_PREV", "PENDING"]
    assert d["orders"][0]["bank_ref"] == "62700011122"
    db.close()


def test_mercantil_does_not_truncate_real_transactions_after_section_phrase() -> None:
    """Si una fila intermedia de Mercantil menciona PUNTOS DE VENTA o MERCANTIL EN LINEA, NO debe descartar miles de filas reales posteriores."""
    from datetime import UTC, datetime

    from src.integrations.statement_importer import ParsedStatementRow, _dedupe_mercantil_rows

    def _mk_row(idx: int, ref: str, concept: str, amt: float) -> ParsedStatementRow:
        return ParsedStatementRow(
            row_index=idx,
            date_vet="2026-11-05",
            voucher_datetime_utc=datetime(2026, 11, 5, 16, 0, tzinfo=UTC),
            reference_number=ref,
            concept=concept,
            movement_type="DEBIT",
            amount_ves=amt,
            source_page_idx=idx,
        )

    rows = [
        _mk_row(0, "73900001", "PAGO A TERCEROS VIA INTERNET", 1000.0),
        _mk_row(1, "73900002", "CONSUMO PUNTOS DE VENTA COMERCIO", 250.0),
        _mk_row(2, "73909075", "TRANSFERENCIA DESDE LA CUENTA ***0088 A LA CU ENTA DE YOSMAIRI", 5000.0),
        _mk_row(3, "73954730", "TRANSFERENCIA DESDE LA CUENTA ***0088 A LA CU ENTA DE RICARDO", 8500.0),
        # Duplicado real de anexo con misma ref+tipo+monto debe seguir deduplicándose
        _mk_row(4, "73909075", "TRANSFERENCIA", 5000.0),
    ]
    discards: list[dict] = []
    deduped = _dedupe_mercantil_rows(rows, "MERCANTIL", discard_collector=discards)

    assert len(deduped) == 4
    assert [r.reference_number for r in deduped] == ["73900001", "73900002", "73909075", "73954730"]
    assert any(d["reason"] == "DUPLICADO_MERCANTIL" for d in discards)
    assert not any(d["reason"] == "ANEXO_MERCANTIL" for d in discards)


def test_bdv_and_mercantil_non_p2p_concepts_and_standard_prefixes() -> None:
    """USO DE CANAL ELECTRONICO, ABONO INTERESES LIQUIDACI y ABONO EN LINEA PATRIA se excluyen, y giros Mercantil/BDV no ensucian 3b."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    csv_bytes = (
        b"BANCO DE VENEZUELA\n"
        b"Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        b"2026-11-05;100001;USO DE CANAL ELECTRONICO;684,00;0,00;10000,00\n"
        b"2026-11-05;100002;ABONO INTERESES LIQUIDACI;0,00;501,61;10501,61\n"
        b"2026-11-05;100003;ABONO EN LINEA PATRIA;0,00;36600,00;47101,61\n"
        b"2026-11-05;100004;OP PAGOMOVILBDV OTROS BAN;0,00;1200,00;48301,61\n"
        b"2026-11-05;100005;OPERACION PAGOMOVIL BDV;950,00;0,00;47351,61\n"
        b"2026-11-05;100006;TRASPASO OTRAS CTAS BDV E;0,00;4000,00;51351,61\n"
        b"2026-11-05;100007;ABONO RECIBIDO OTR BCOS;0,00;6013,44;57365,05\n"
        b"2026-11-05;100008;OPERACION DE CREDITO INMEDIATO TRANSF RECI CCE;0,00;9000,00;66365,05\n"
        b"2026-11-05;100009;PAGO A TERCEROS VIA INTERNET EL 05 11 26;2500,00;0,00;63865,05\n"
        b"2026-11-05;100010;RECEPCION DE PAGO MOVIL EL 03 11 2026;0,00;500,00;64365,05\n"
    )
    preview = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_bytes,
        filename="bdv_mercantil_concepts.csv",
        db=db,
        user_id=int(user.id),
        bank_name="Banco de Venezuela",
    )

    assert preview.rows[0].suggested_action == "IGNORE"
    assert preview.rows[1].suggested_action == "IGNORE"
    assert preview.rows[2].suggested_action == "IGNORE"
    for idx in range(3, 10):
        assert preview.rows[idx].suggested_action == "P2P_UNMATCHED"
    assert preview.audit_summary.get("unmatched_unknown_concepts") == []
    db.close()


def test_mercantil_pdf_keeps_post_midmonth_rows_and_skips_end_annex_sections() -> None:
    """En PDFs Mercantil reales: conservar movimientos reales tras mención intermedia de MERCANTIL EN LINEA y omitir los anexos finales tras SALDO AL FINAL DEL PERIODO."""
    from src.integrations.statement_importer import BankStatementImporter
    from tests.unit.test_statement_importer import _build_positioned_pdf

    pages: list[list[tuple[float, float, str]]] = [
        # Pág 1: MOVIMIENTOS DE CUENTA (01/11 .. 05/11, incluye mención en descripción)
        [
            (30, 760, "BANCO MERCANTIL - ESTADO DE CUENTA CORRIENTE"),
            (30, 740, "01-11-26 al 30-11-26"),
            (30, 710, "FECHA"),
            (80, 710, "NUMERO"),
            (150, 710, "DESCRIPCION"),
            (370, 710, "CARGOS"),
            (450, 710, "ABONOS"),
            (520, 710, "SALDO"),
            (30, 690, "01/11"),
            (80, 690, "10000001"),
            (150, 690, "TRANSFERENCIA A TERCEROS"),
            (370, 690, "1.000,00"),
            (30, 672, "05/11"),
            (80, 672, "10000002"),
            (150, 672, "OPERACION EN MERCANTIL EN LINEA"),
            (370, 672, "2.500,00"),
            (30, 654, "05/11"),
            (80, 654, "73909075"),
            (150, 654, "TRANSFERENCIA DESDE LA CUENTA ***0088"),
            (370, 654, "5.000,00"),
        ],
        # Pág 2: Cierre 30/11 + SALDO AL FINAL DEL PERIODO + inicio de anexo OPERACIONES CON SU LLAVE MERCANTIL
        [
            (30, 740, "MOVIMIENTOS DE CUENTA"),
            (30, 710, "FECHA"),
            (80, 710, "NUMERO"),
            (150, 710, "DESCRIPCION"),
            (370, 710, "CARGOS"),
            (450, 710, "ABONOS"),
            (520, 710, "SALDO"),
            (30, 690, "29/11"),
            (80, 690, "98969517"),
            (150, 690, "TRANSFERENCIA DESDE LA CUENTA ***0088"),
            (370, 690, "15.000,00"),
            (30, 672, "30/11"),
            (80, 672, "77700000"),
            (150, 672, "TARIFA MANTENIMIENTO DE CUENTA"),
            (370, 672, "684,00"),
            (520, 672, "506.349,45"),
            (30, 654, "30/11"),
            (150, 654, "SALDO AL FINAL DEL PERIODO"),
            (520, 654, "506.349,45"),
        ],
        # Pág 3: Anexo final repetido OPERACIONES CON SU LLAVE MERCANTIL (no debe sumarse ni contaminar)
        [
            (30, 740, "OPERACIONES CON SU LLAVE MERCANTIL"),
            (30, 722, "MERCANTIL EN LINEA"),
            (30, 700, "FECHA TR."),
            (90, 700, "FECHA"),
            (150, 700, "OPERACION"),
            (460, 700, "MONTO"),
            (30, 680, "02/11"),
            (90, 680, "02/11"),
            (150, 680, "TRANSFERENCIA DESDE LA CUENTA ***0088"),
            (460, 680, "34.100,00"),
        ],
    ]

    pdf_bytes = _build_positioned_pdf(pages)
    prev = BankStatementImporter().parse_bytes(
        file_bytes=pdf_bytes,
        filename="mercantil_nov_real.pdf",
        bank_name="Mercantil",
    )

    refs = [r.reference_number for r in prev.rows]
    assert refs == ["10000001", "10000002", "73909075", "98969517", "77700000"]
    assert prev.rows[-1].suggested_action == "BANK_FEE"


def test_reconciler_rounding_mode_handles_float_005_and_decimal_rounding_without_false_positives() -> None:
    """Valida precisión exacta de 0.05 Bs (sin bug IEEE-754), redondeo controlado (<1 Bs) y rechazo de falsos 1 Bs."""
    import pytest

    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add_all(
        [
            # 1) Bug clásico IEEE-754: 67097.88 - 67097.83 == 0.05000000000291038
            Order(
                user_id=uid,
                order_number="ORD_IEEE_005",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=65.0,
                fiat_amount=67097.88,
                unit_price=1032.27,
                order_status="COMPLETED",
                payment_method="Banesco",
                counterparty_name="UsuarioUno",
                created_at=datetime(2026, 10, 6, 14, 0, 0),
            ),
            # 2) Redondeo real con decimales: 634551.41 vs 634552.00 (+0.59 Bs)
            Order(
                user_id=uid,
                order_number="ORD_ROUND_59",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=650.0,
                fiat_amount=634551.41,
                unit_price=976.23,
                order_status="COMPLETED",
                payment_method="Banesco",
                counterparty_name="ClienteDos",
                created_at=datetime(2026, 10, 1, 15, 0, 0),
            ),
            # 3) Debe preferirse coincidencia exacta aunque exista una redondeada del mismo día
            Order(
                user_id=uid,
                order_number="ORD_EXACT_WIN",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=140.0,
                fiat_amount=143508.22,
                unit_price=1025.05,
                order_status="COMPLETED",
                payment_method="Banesco",
                counterparty_name="ExactoGanador",
                created_at=datetime(2026, 10, 2, 16, 0, 0),
            ),
            Order(
                user_id=uid,
                order_number="ORD_ROUND_LOSE",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=140.0,
                fiat_amount=143508.32,
                unit_price=1025.06,
                order_status="COMPLETED",
                payment_method="Banesco",
                counterparty_name="RedondeoPerdedor",
                created_at=datetime(2026, 10, 2, 16, 5, 0),
            ),
            # 4) Entero vs entero con 1.00 Bs de diferencia (NO debe cruzar)
            Order(
                user_id=uid,
                order_number="ORD_INT_1BS",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=10.0,
                fiat_amount=10001.00,
                unit_price=1000.1,
                order_status="COMPLETED",
                payment_method="Banesco",
                counterparty_name="FalsoPositivo",
                created_at=datetime(2026, 10, 3, 14, 0, 0),
            ),
        ]
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "06/10/2026;62700000001;TRANS,CTAS. A TERCEROS BANESCO;67097,83;0,00;100000,00\n"
        "01/10/2026;62700000002;TRANS,CTAS. A TERCEROS BANESCO;0,00;634552,00;734552,00\n"
        "02/10/2026;62700000003;TRANS,CTAS. A TERCEROS BANESCO;143508,22;0,00;591043,78\n"
        "03/10/2026;62700000004;Banesco Pago Movil;10000,00;0,00;581043,78\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_round.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_ieee, r_round, r_exact, r_int = enriched.rows
    assert r_ieee.suggested_action == "P2P_MATCH"
    assert r_ieee.matched_order_number == "ORD_IEEE_005"
    assert r_ieee.match_audit is not None
    assert r_ieee.match_audit["score_breakdown"]["amount_pts"] == 0.0

    assert r_round.suggested_action == "P2P_MATCH"
    assert r_round.matched_order_number == "ORD_ROUND_59"
    assert r_round.match_audit is not None
    assert r_round.match_audit["score_breakdown"]["amount_pts"] < 0
    assert r_round.match_audit["score_breakdown"]["amt_diff_ves"] == pytest.approx(0.59, abs=0.01)
    assert "Redondeo" in (r_round.notes or "")
    assert "Redondeo" in (r_round.match_audit["decision_reason"] or "")

    assert r_exact.suggested_action == "P2P_MATCH"
    assert r_exact.matched_order_number == "ORD_EXACT_WIN"

    assert r_int.suggested_action == "P2P_UNMATCHED"
    assert r_int.matched_order_number is None


def test_unmatched_statement_detects_cancelled_or_unpaid_order_and_refund_pair():
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add_all(
        [
            Order(
                user_id=uid,
                order_number="22939064169249185792",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=2800.0,
                fiat_amount=2745000.00,
                unit_price=980.35,
                order_status="CANCELLED_BY_SYSTEM",
                payment_method="Banesco",
                counterparty_name="User-281a3",
                created_at=datetime(2026, 10, 1, 19, 52, 0),
            ),
            Order(
                user_id=uid,
                order_number="22939999999999999999",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=15.0,
                fiat_amount=15000.00,
                unit_price=1000.0,
                order_status="UNPAID",
                payment_method="Banesco",
                counterparty_name="UnpaidUser",
                created_at=datetime(2026, 10, 2, 14, 0, 0),
            ),
        ]
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "01/10/2026;62744082932;TRANS,CTAS. A TERCEROS BANESCO;0,00;2745000,00;3745000,00\n"
        "01/10/2026;62744197745;TRANS,CTAS. A TERCEROS BANESCO;2745000,00;0,00;1000000,00\n"
        "02/10/2026;62750000001;TRANS,CTAS. A TERCEROS BANESCO;15000,00;0,00;985000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_refund.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_in, r_out, r_unpaid = enriched.rows
    assert r_in.suggested_action == "P2P_UNMATCHED"
    assert r_out.suggested_action == "P2P_UNMATCHED"
    assert r_unpaid.suggested_action == "P2P_UNMATCHED"

    assert r_in.match_audit is not None
    c_in = r_in.match_audit.get("cancelled_order_match")
    assert c_in is not None
    assert c_in["order_number"] == "22939064169249185792"
    assert c_in["order_status"] == "CANCELLED_BY_SYSTEM"
    assert c_in["refund_pair_detected"] is True
    assert "devoluc" in (r_in.notes or "").lower()

    assert r_out.match_audit is not None
    c_out = r_out.match_audit.get("cancelled_order_match")
    assert c_out is not None
    assert c_out["order_number"] == "22939064169249185792"
    assert c_out["refund_pair_detected"] is True
    assert "devoluc" in (r_out.notes or "").lower()

    assert r_unpaid.match_audit is not None
    c_unp = r_unpaid.match_audit.get("cancelled_order_match")
    assert c_unp is not None
    assert c_unp["order_number"] == "22939999999999999999"
    assert c_unp["order_status"] == "UNPAID"
    assert c_unp["refund_pair_detected"] is False
    assert "unpaid" in (r_unpaid.notes or "").lower() or "sin pagar" in (r_unpaid.notes or "").lower()

    assert enriched.audit_summary.get("cancelled_order_alerts_count") == 3
    assert (enriched.audit_summary.get("refund_pairs_count") or 0) >= 1


def test_rounding_bridge_3d_4d_matches_completed_when_no_bank_conflict() -> None:
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add_all(
        [
            # +3d (sábado 10 -> martes 13), sin banco reportado en Binance, redondeo +0.64 Bs
            Order(
                user_id=uid,
                order_number="ORD_3D_ROUND",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=1400.0,
                fiat_amount=1400000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method=None,
                counterparty_name="BuyerBridge3D",
                created_at=datetime(2026, 10, 10, 15, 0, 0),
            ),
            # +4d (sábado 3 -> miércoles 7), sin banco reportado, redondeo +0.30 Bs
            Order(
                user_id=uid,
                order_number="ORD_4D_ROUND",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=60.0,
                fiat_amount=60000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method=None,
                counterparty_name="SellerBridge4D",
                created_at=datetime(2026, 10, 3, 15, 0, 0),
            ),
            # +3d con otro banco explícito (Mercantil en extracto Banesco): NO debe cruzar
            Order(
                user_id=uid,
                order_number="ORD_OTHER_BANK",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=500.0,
                fiat_amount=500000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method="Mercantil",
                counterparty_name="OtherBankUser",
                created_at=datetime(2026, 10, 10, 15, 0, 0),
            ),
        ]
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "13/10/2026;62864482546;TRANS,CTAS. A TERCEROS BANESCO;0,00;1400000,64;2000000,00\n"
        "07/10/2026;62805873853;TRANS,CTAS. A TERCEROS BANESCO;60000,30;0,00;1939999,70\n"
        "13/10/2026;62864999999;TRANS,CTAS. A TERCEROS BANESCO;0,00;500000,25;2440000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_bridge_round.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_3d, r_4d, r_other = enriched.rows
    assert r_3d.suggested_action == "P2P_MATCH"
    assert r_3d.matched_order_number == "ORD_3D_ROUND"
    assert r_4d.suggested_action == "P2P_MATCH"
    assert r_4d.matched_order_number == "ORD_4D_ROUND"
    assert r_other.suggested_action == "P2P_UNMATCHED"
    assert r_other.matched_order_number is None


def test_cancelled_match_does_not_multiply_on_round_amounts_and_respects_1_to_1() -> None:
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add_all(
        [
            Order(
                user_id=uid,
                order_number="ORD_CANC_100K",
                trade_type="SELL",
                asset="USDT",
                fiat="VES",
                crypto_amount=100.0,
                fiat_amount=100000.00,
                unit_price=1000.0,
                order_status="CANCELLED",
                payment_method="Banesco",
                counterparty_name="Grego100K",
                created_at=datetime(2026, 10, 9, 15, 0, 0),
            ),
            Order(
                user_id=uid,
                order_number="ORD_CANC_10K",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=10.0,
                fiat_amount=10000.00,
                unit_price=1000.0,
                order_status="CANCELLED",
                payment_method="Banesco",
                counterparty_name="Lee10K",
                created_at=datetime(2026, 10, 15, 15, 0, 0),
            ),
        ]
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "05/10/2026;10000001;TRANS,CTAS;0,00;100000,00;500000,00\n"
        "13/10/2026;10000002;TRANS,CTAS. A TERCEROS BANESCO;100000,00;0,00;400000,00\n"
        "15/10/2026;10000003;Banesco Pago Movil;10000,00;0,00;390000,00\n"
        "15/10/2026;10000004;Banesco Pago Movil;10000,00;0,00;380000,00\n"
        "15/10/2026;10000005;Banesco Pago Movil;10000,00;0,00;370000,00\n"
        "15/10/2026;10000006;TRANS,CTAS. A TERCEROS BANESCO;0,00;10000,00;380000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_1to1_canc.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_100_in, r_100_out, r_10_a, r_10_b, r_10_c, r_10_in = enriched.rows
    # Monto redondo +/-4 días fuera de ventana estricta: no debe falsamente ligarse a ORD_CANC_100K
    assert (r_100_in.match_audit or {}).get("cancelled_order_match") is None
    assert (r_100_out.match_audit or {}).get("cancelled_order_match") is None

    # Solo 1 DEBIT y 1 CREDIT deben enlazarse a ORD_CANC_10K (nunca multiplicar a las 3 filas iguales)
    debit_10k_links = [
        r for r in (r_10_a, r_10_b, r_10_c) if (r.match_audit or {}).get("cancelled_order_match") is not None
    ]
    assert len(debit_10k_links) == 1
    assert (r_10_in.match_audit or {}).get("cancelled_order_match") is not None


def test_single_bank_profile_never_auto_assumes_internal_transfer() -> None:
    from src.data.models import BankVoucher
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    user.preferred_banks_json = '["Banesco"]'
    db.add(
        BankVoucher(
            user_id=uid,
            bank_name="Banco de Venezuela",
            reference_number="999000111",
            amount_ves=50000.00,
            bank_fee_ves=0.0,
            total_debited_ves=50000.00,
            payment_method="TRANSFERENCIA",
            movement_type="CREDIT",
            verification_status="UNMATCHED",
            voucher_date=datetime(2026, 10, 5, 16, 0, 0),
        )
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "05/10/2026;62775000111;TRANS,CTAS. A TERCEROS BANESCO;50000,00;0,00;450000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_single_bank.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    assert enriched.rows[0].suggested_action == "P2P_UNMATCHED"
    assert enriched.audit_summary.get("single_bank_mode") is True


def test_bank_row_never_matches_future_order_created_next_day() -> None:
    """Un movimiento bancario de 2026-10-02 NO debe robarse una orden creada el 2026-10-03."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add(
        Order(
            user_id=uid,
            order_number="ORD_OCT03_ONLY",
            trade_type="BUY",
            asset="USDT",
            fiat="VES",
            crypto_amount=10.0,
            fiat_amount=10000.00,
            unit_price=1000.0,
            order_status="COMPLETED",
            payment_method=None,
            counterparty_name="NextDayUser",
            created_at=datetime(2026, 10, 3, 14, 25, 0),
        )
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "02/10/2026;62758285016;Banesco Pago Movil;10000,00;0,00;490000,00\n"
        "05/10/2026;62761799760;Banesco Pago Movil;10000,00;0,00;480000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_no_future.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_oct02, r_oct05 = enriched.rows
    assert r_oct02.suggested_action == "P2P_UNMATCHED"
    assert r_oct02.matched_order_number is None
    assert r_oct05.suggested_action == "P2P_MATCH"
    assert r_oct05.matched_order_number == "ORD_OCT03_ONLY"


def test_relative_statement_position_breaks_ties_early_to_late_without_clock_time() -> None:
    """En extractos sin hora, las primeras filas del día empatan con órdenes tempranas y las últimas con tardías."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    db.add_all(
        [
            Order(
                user_id=uid,
                order_number="ORD_EARLY_05AM",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=100.0,
                fiat_amount=100000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method=None,
                counterparty_name="EarlyUser",
                created_at=datetime(2026, 10, 5, 9, 0, 0),  # 05:00 VET
            ),
            Order(
                user_id=uid,
                order_number="ORD_NOON_12PM",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=100.0,
                fiat_amount=100000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method=None,
                counterparty_name="NoonUser",
                created_at=datetime(2026, 10, 5, 16, 0, 0),  # 12:00 VET
            ),
            Order(
                user_id=uid,
                order_number="ORD_LATE_08PM",
                trade_type="BUY",
                asset="USDT",
                fiat="VES",
                crypto_amount=100.0,
                fiat_amount=100000.00,
                unit_price=1000.0,
                order_status="COMPLETED",
                payment_method=None,
                counterparty_name="LateUser",
                created_at=datetime(2026, 10, 6, 0, 0, 0),  # 20:00 VET
            ),
        ]
    )
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "05/10/2026;62760000001;TRANS,CTAS. A TERCEROS BANESCO;100000,00;0,00;900000,00\n"
        "05/10/2026;62760000002;TRANS,CTAS. A TERCEROS BANESCO;100000,00;0,00;800000,00\n"
        "05/10/2026;62760000003;TRANS,CTAS. A TERCEROS BANESCO;100000,00;0,00;700000,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_order_seq.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    assert [r.matched_order_number for r in enriched.rows] == [
        "ORD_EARLY_05AM",
        "ORD_NOON_12PM",
        "ORD_LATE_08PM",
    ]


def test_own_tax_id_in_unmatched_concept_flags_confirmation_question_without_auto_transfer() -> None:
    """Si el concepto contiene la cédula del comerciante (user.tax_id), pregunta sin auto-marcar INTERNAL_TRANSFER."""
    from src.integrations.statement_importer import BankStatementImporter

    db, user = _make_db()
    uid = int(user.id)
    user.tax_id = "V-19.510.193"
    user.preferred_banks_json = '["Banesco"]'
    db.commit()

    csv_text = (
        "Fecha;Referencia;Concepto;Debito;Credito;Saldo\n"
        "05/10/2026;00035103607;CR INM 0105 V019510193 CTA ***0088 RAM;0,00;100000,00;600000,00\n"
        "05/10/2026;00035103608;CR INM 0104 V007965095 ISL;0,00;9156,00;609156,00\n"
    )

    enriched = BankStatementImporter().preview_from_bytes(
        file_bytes=csv_text.encode("utf-8"),
        filename="banesco_cedula.csv",
        bank_name="Banesco",
        db=db,
        user_id=uid,
    )

    r_own, r_other = enriched.rows
    assert r_own.suggested_action == "P2P_UNMATCHED"
    assert r_own.match_audit is not None
    suspect = r_own.match_audit.get("own_transfer_suspect")
    assert suspect is not None
    assert "19510193" in suspect["matched_tax_id"]
    assert "0088" in suspect["account_hints"]
    assert "cuenta" in (suspect["question"] or "").lower()
    assert enriched.audit_summary.get("own_transfer_suspects_count") == 1

    assert (r_other.match_audit or {}).get("own_transfer_suspect") is None



