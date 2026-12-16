"""Pruebas TDD SPEC-030.1 (hotfix continuidad contable real Sep-Dic 2026).

Cubre:
1. Invariante SALDO BANCOS (VES): total_bancos == suma tarjetas == Libro Mayor 1.1.01.
2. OWNER_DRAW en mes 2 consumiendo lote heredado del mes 1 y generando asiento 3.1.02/1.1.05.
3. Backfill idempotente de WalletMovement CLASSIFIED sin asiento en journal_entries.
4. Costo de compra P2P en 1.1.05 usando exactamente Decimal(str(order.fiat_amount)).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import patch
from urllib.parse import quote

import pytest
from sqlalchemy import create_engine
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
from src.data.database import Base
from src.data.models import (
    AccountingPeriodBalance,
    BankVoucher,
    JournalEntry,
    Order,
    User,
    WalletMovement,
)
from src.reporting.accounting_engine import AccountingEngine
from tests.e2e.test_user_simulation_audit import TEST_JWT_SECRET, TEST_MASTER_KEY, _request

VET_TZ = timezone(timedelta(hours=-4))


def _make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


def _seed_user(db, username: str = "spec030_1_user") -> User:
    user = User(
        username=username,
        email=f"{username}@audit.local",
        password_hash="x",
        role="TRADER",
        is_active=True,
        tax_id="V-18999111",
        spe_qualified=False,
        preferred_banks_json='["Mercantil"]',
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_app(db, user: User):
    app = create_app(skip_lifespan=True)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: Settings(
        MASTER_ENCRYPTION_KEY=TEST_MASTER_KEY,
        JWT_SECRET_KEY=TEST_JWT_SECRET,
    )
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_authenticated] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user
    return app


def _bcv_patches():
    return (
        patch("src.reporting.bcv_service.BCVService.fetch_current_rate", return_value=1000.0),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_rate_for_date",
            return_value=1000.0,
        ),
        patch(
            "src.reporting.bcv_history_service.BCVHistoryService.get_or_fetch_current_rates",
            return_value={"usd": 1000.0, "eur": 1000.0},
        ),
    )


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


def _assert_bank_invariant(app, year: int, month: int, live_url_suffix: str = "") -> dict:
    live_res = _request(
        app,
        "GET",
        f"/api/accounting/balances/live?year={year}&month={month}{live_url_suffix}",
    )
    assert live_res.status_code == 200, live_res.text
    live = live_res.json()
    cards_sum = round(
        sum(float(b["theoretical_ves"]) for b in live["bank_breakdown"]),
        2,
    )
    assert round(float(live["total_theoretical_ves"]), 2) == pytest.approx(cards_sum, abs=0.01)

    ledger_res = _request(app, "GET", f"/api/accounting/ledger?year={year}&month={month}")
    assert ledger_res.status_code == 200, ledger_res.text
    ledger = {row["account_code"]: row for row in ledger_res.json()}
    assert cards_sum == pytest.approx(float(ledger["1.1.01"]["final_balance"]), abs=0.01)
    assert round(float(live["total_initial_ves"]), 2) == pytest.approx(
        float(ledger["1.1.01"]["initial_balance"]), abs=0.01
    )
    return {"live": live, "ledger": ledger, "cards_sum": cards_sum}


def test_three_month_continuity_owner_draw_readonly_bank_and_backfill_invariants():
    db = _make_session()
    user = _seed_user(db)
    app = _make_app(db, user)
    eng = AccountingEngine(db=db, user_id=user.id)

    # Mes 1 (Septiembre 2026): apertura manual con banco solo lectura (BDV) y compra 1.00 USDT.
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-09",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Mercantil": 10000.0, "Banco de Venezuela": 5000.0}',
            is_manual_opening=True,
            is_closed=False,
        )
    )
    o_sep = Order(
        user_id=user.id,
        order_number="ORD-SEP-BUY-1",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=1000.0,
        crypto_amount=1.0,
        unit_price=1000.0,
        fee_crypto=0.0,
        bcv_rate=1000.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 9, 10, 16, 0),
    )
    v_sep = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="REF-SEP-1",
        amount_ves=1000.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number="ORD-SEP-BUY-1",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 9, 10, 16, 0),
    )
    db.add_all([o_sep, v_sep])
    db.commit()
    db.refresh(o_sep)
    db.refresh(v_sep)
    eng.record_p2p_trade(o_sep, v_sep)

    # Mes 2 (Octubre 2026): fila de período SIN bandera manual y con saldo bancario (caso auditoría),
    # salida OWNER_DRAW de 1.00 USDT consumiendo el lote de Septiembre + extracto en BDV solo lectura.
    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-10",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Mercantil": 9000.0, "Banco de Venezuela": 5000.0}',
            is_manual_opening=False,
            carried_from_period=None,
            is_closed=False,
        )
    )
    m_draw = WalletMovement(
        user_id=user.id,
        movement_type="WITHDRAWAL",
        asset="USDT",
        amount=1.0,
        fee=0.0,
        network="BINANCE_PAY",
        txid=f"u{user.id}:PAY:WDR-OCT-1",
        note="Retiro personal",
        status="COMPLETED",
        classification_status="PENDING",
        timestamp=datetime(2026, 10, 5, 16, 0),
    )
    v_bdv_oct = BankVoucher(
        user_id=user.id,
        bank_name="Banco de Venezuela",
        reference_number="BDV-OCT-READONLY-1",
        amount_ves=250.0,
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="CREDIT",
        verification_status="UNMATCHED",
        voucher_date=datetime(2026, 10, 6, 16, 0),
    )
    db.add_all([m_draw, v_bdv_oct])
    db.commit()
    db.refresh(m_draw)
    db.refresh(v_bdv_oct)
    eng.record_unmatched_voucher(v_bdv_oct)

    p1, p2, p3 = _bcv_patches()
    with p1, p2, p3:
        # 1) Septiembre: invariante bancos (incluye BDV solo lectura)
        res_sep = _assert_bank_invariant(app, 2026, 9)
        assert res_sep["ledger"]["1.1.05"]["final_balance"] == pytest.approx(1000.0, abs=0.01)

        # 2) Octubre: clasificar OWNER_DRAW -> debe generar asiento 3.1.02 / 1.1.05
        r_classify = _request(
            app,
            "PATCH",
            f"/api/accounting/wallet-movements/{m_draw.id}/classify",
            json={"fiscal_category": "OWNER_DRAW", "igtf_applicable": False},
        )
        assert r_classify.status_code == 200, r_classify.text
        assert r_classify.json()["classification_status"] == "CLASSIFIED"

        entries = (
            db.query(JournalEntry)
            .filter(JournalEntry.user_id == user.id)
            .order_by(JournalEntry.id.asc())
            .all()
        )
        _verify_sha256_chain(entries)
        draw_entries = [
            e
            for e in entries
            if e.reference == f"u{user.id}:PAY:WDR-OCT-1"
            and e.account_code in ("3.1.02", "1.1.05")
        ]
        assert len(draw_entries) == 2, "OWNER_DRAW debe generar Debe 3.1.02 / Haber 1.1.05"
        by_code = {e.account_code: e for e in draw_entries}
        assert float(by_code["3.1.02"].debit) == pytest.approx(1000.0, abs=0.01)
        assert float(by_code["3.1.02"].credit) == pytest.approx(0.0, abs=0.01)
        assert float(by_code["1.1.05"].credit) == pytest.approx(1000.0, abs=0.01)
        assert float(by_code["1.1.05"].debit) == pytest.approx(0.0, abs=0.01)

        # El saldo inicial efectivo incluye el banco solo lectura aunque el frontend solo envíe su banco activo.
        explicit_banks = quote(json.dumps({"Mercantil": 9000.0}))
        res_oct = _assert_bank_invariant(
            app,
            2026,
            10,
            f"&initial_usdt=1&initial_ves=9000&bank_balances_json={explicit_banks}",
        )
        oct_live = res_oct["live"]
        assert oct_live["total_initial_ves"] == pytest.approx(14000.0, abs=0.01)
        assert oct_live["total_theoretical_ves"] == pytest.approx(14250.0, abs=0.01)
        breakdown_oct = {b["bank_name"]: b for b in oct_live["bank_breakdown"]}
        assert breakdown_oct["Banco de Venezuela"]["initial_ves"] == pytest.approx(5000.0, abs=0.01)
        assert breakdown_oct["Banco de Venezuela"]["theoretical_ves"] == pytest.approx(5250.0, abs=0.01)
        assert res_oct["ledger"]["1.1.05"]["final_balance"] == pytest.approx(0.0, abs=0.01)
        assert res_oct["ledger"]["1.1.01"]["final_balance"] == pytest.approx(14250.0, abs=0.01)

        # 3) Noviembre: inicial 1.1.05 = cierre Octubre (0) y apertura bancos arrastrada.
        nov_cfg = _request(app, "GET", "/api/accounting/period-config?year=2026&month=11").json()
        assert nov_cfg["source"] == "carried_over"
        assert nov_cfg["initial_usdt"] == pytest.approx(0.0, abs=0.001)
        assert nov_cfg["initial_usdt_cost_ves"] == pytest.approx(0.0, abs=0.01)
        assert nov_cfg["initial_banks"]["Mercantil"] == pytest.approx(9000.0, abs=0.01)
        assert nov_cfg["initial_banks"]["Banco de Venezuela"] == pytest.approx(5250.0, abs=0.01)

        # 4) Backfill idempotente: depósito Binance Pay histórico CLASIFICADO sin asiento (YERP +19.42).
        txid_yerp = f"u{user.id}:PAY:YERP-NOV24"
        m_yerp = WalletMovement(
            user_id=user.id,
            movement_type="DEPOSIT",
            asset="USDT",
            amount=19.42,
            fee=0.0,
            network="BINANCE_PAY",
            txid=txid_yerp,
            note="YERP Binance Pay",
            status="COMPLETED",
            classification_status="CLASSIFIED",
            fiscal_category="OWN_TRANSFER",
            igtf_applicable=False,
            unit_cost_ves=Decimal("919.8227"),
            timestamp=datetime(2026, 11, 24, 16, 0),
        )
        db.add(m_yerp)
        db.commit()

        bf1 = _request(app, "POST", "/api/accounting/wallet-movements/backfill-entries")
        assert bf1.status_code == 200, bf1.text
        assert bf1.json()["journal_entries_created"] == 2
        bf2 = _request(app, "POST", "/api/accounting/wallet-movements/backfill-entries")
        assert bf2.status_code == 200, bf2.text
        assert bf2.json()["journal_entries_created"] == 0
        yerp_entries = (
            db.query(JournalEntry)
            .filter(
                JournalEntry.user_id == user.id,
                JournalEntry.reference == txid_yerp,
            )
            .all()
        )
        assert len(yerp_entries) == 2
        yerp_by_code = {e.account_code: e for e in yerp_entries}
        expected_yerp_cost = float(
            (Decimal("19.42") * Decimal("919.8227")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        )
        assert float(yerp_by_code["1.1.05"].debit) == pytest.approx(expected_yerp_cost, abs=0.01)
        assert float(yerp_by_code["3.1.01"].credit) == pytest.approx(expected_yerp_cost, abs=0.01)
        assert yerp_entries[0].date_time.date() == datetime(2026, 11, 24).date()

        # 5) Venta en Noviembre sobre el lote del depósito Pay.
        o_nov = Order(
            user_id=user.id,
            order_number="ORD-NOV-SELL-1",
            trade_type="SELL",
            asset="USDT",
            fiat="VES",
            fiat_amount=5500.0,
            crypto_amount=5.0,
            unit_price=1100.0,
            fee_crypto=0.0,
            bcv_rate=1000.0,
            order_status="COMPLETED",
            payment_method="Banco de Venezuela",
            created_at=datetime(2026, 11, 25, 16, 0),
        )
        v_nov = BankVoucher(
            user_id=user.id,
            bank_name="Banco de Venezuela",
            reference_number="REF-NOV-SELL-1",
            amount_ves=5500.0,
            bank_fee_ves=0.0,
            payment_method="TRANSFERENCIA",
            movement_type="CREDIT",
            associated_order_number="ORD-NOV-SELL-1",
            verification_status="MATCHED",
            voucher_date=datetime(2026, 11, 25, 16, 0),
        )
        db.add_all([o_nov, v_nov])
        db.commit()
        db.refresh(o_nov)
        db.refresh(v_nov)
        eng.record_p2p_trade(o_nov, v_nov)

        res_nov = _assert_bank_invariant(app, 2026, 11)
        nov_ledger = res_nov["ledger"]
        assert res_nov["cards_sum"] == pytest.approx(14250.0 + 5500.0, abs=0.01)
        assert nov_ledger["1.1.05"]["initial_balance"] == pytest.approx(0.0, abs=0.01)
        nov_final_1105 = float(nov_ledger["1.1.05"]["final_balance"])
        assert nov_final_1105 > 0.0
        assert res_nov["live"]["total_initial_ves"] == pytest.approx(14250.0, abs=0.01)

        # 6) Diciembre: apertura 1.1.05 hereda el costo PEPS real dentro de tolerancia <= Bs. 0.05.
        dec_cfg = _request(app, "GET", "/api/accounting/period-config?year=2026&month=12").json()
        assert dec_cfg["source"] == "carried_over"
        assert dec_cfg["carried_from"] == "2026-11"
        assert dec_cfg["initial_usdt"] == pytest.approx(14.42, abs=0.001)
        dec_ledger_res = _request(app, "GET", "/api/accounting/ledger?year=2026&month=12")
        assert dec_ledger_res.status_code == 200
        dec_ledger = {row["account_code"]: row for row in dec_ledger_res.json()}
        assert abs(
            float(dec_ledger["1.1.05"]["initial_balance"]) - nov_final_1105
        ) <= 0.05, (
            f"Descuadre continuidad 1.1.05: cierre Nov={nov_final_1105} "
            f"vs apertura Dic={dec_ledger['1.1.05']['initial_balance']}"
        )
        assert dec_cfg["initial_usdt_cost_ves"] == pytest.approx(
            float(dec_ledger["1.1.05"]["initial_balance"]), abs=0.01
        )
        _assert_bank_invariant(app, 2026, 12)
        _verify_sha256_chain(
            db.query(JournalEntry).filter(JournalEntry.user_id == user.id).order_by(JournalEntry.id.asc()).all()
        )


def test_p2p_buy_journal_uses_decimal_order_fiat_amount_exact():
    """La compra P2P debita 1.1.05 por Decimal(str(order.fiat_amount)), no por voucher ni unit_price*amount."""
    db = _make_session()
    user = _seed_user(db, username="spec030_1_decimal_u")
    app = _make_app(db, user)

    db.add(
        AccountingPeriodBalance(
            user_id=user.id,
            period="2026-09",
            initial_usdt=0.0,
            initial_usdt_cost_ves=0.0,
            initial_banks_json='{"Mercantil": 5000.0}',
            is_manual_opening=True,
            is_closed=False,
        )
    )
    order = Order(
        user_id=user.id,
        order_number="ORD-DECIMAL-BUY",
        trade_type="BUY",
        asset="USDT",
        fiat="VES",
        fiat_amount=1057.90,
        crypto_amount=1.0,
        unit_price=1057.87,  # unit_price * crypto_amount = 1057.87 != fiat_amount (1057.90)
        fee_crypto=0.0,
        bcv_rate=1000.0,
        order_status="COMPLETED",
        payment_method="Mercantil",
        created_at=datetime(2026, 9, 12, 16, 0),
    )
    voucher = BankVoucher(
        user_id=user.id,
        bank_name="Mercantil",
        reference_number="REF-DECIMAL-1",
        amount_ves=1057.87,  # extracto con micro-diferencia de Bs. 0.03
        bank_fee_ves=0.0,
        payment_method="TRANSFERENCIA",
        movement_type="DEBIT",
        associated_order_number="ORD-DECIMAL-BUY",
        verification_status="MATCHED",
        voucher_date=datetime(2026, 9, 12, 16, 0),
    )
    db.add_all([order, voucher])
    db.commit()
    db.refresh(order)
    db.refresh(voucher)

    eng = AccountingEngine(db=db, user_id=user.id)
    eng.record_p2p_trade(order, voucher)
    entries = db.query(JournalEntry).filter(JournalEntry.user_id == user.id).all()
    _verify_sha256_chain(entries)
    inv_entry = next(e for e in entries if e.account_code == "1.1.05")
    assert float(inv_entry.debit) == pytest.approx(
        float(Decimal(str(order.fiat_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        abs=0.001,
    )
    assert float(inv_entry.debit) == pytest.approx(1057.90, abs=0.001)
    total_debit = sum(float(e.debit or 0.0) for e in entries)
    total_credit = sum(float(e.credit or 0.0) for e in entries)
    assert total_debit == pytest.approx(total_credit, abs=0.001)

    p1, p2, p3 = _bcv_patches()
    with p1, p2, p3:
        oct_cfg = _request(app, "GET", "/api/accounting/period-config?year=2026&month=10").json()
        assert oct_cfg["initial_usdt"] == pytest.approx(1.0, abs=0.001)
        assert oct_cfg["initial_usdt_cost_ves"] == pytest.approx(1057.90, abs=0.01)
        oct_ledger = _request(app, "GET", "/api/accounting/ledger?year=2026&month=10")
        assert oct_ledger.status_code == 200
        by_code = {row["account_code"]: row for row in oct_ledger.json()}
        sep_ledger = _request(app, "GET", "/api/accounting/ledger?year=2026&month=9")
        assert sep_ledger.status_code == 200
        sep_by_code = {row["account_code"]: row for row in sep_ledger.json()}
        assert sep_by_code["1.1.05"]["final_balance"] == pytest.approx(
            float(by_code["1.1.05"]["initial_balance"]), abs=0.05
        )
        assert float(by_code["1.1.05"]["initial_balance"]) == pytest.approx(1057.90, abs=0.01)
