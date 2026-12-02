"""Tests TDD (Auditoría Bloque 2): sync_time + retry -1021, paginación Pay/Depósitos/Retiros,
Pay salida / fundsDetail USDT y visibilidad de advertencias sin silenciamiento.
"""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.api.deps import get_current_user, get_db, require_trader
from src.api.main import create_app
from src.api.routes import accounting as accounting_route
from src.core.binance_client import BinanceAuthError, BinanceP2PClient
from src.data.database import Base
from src.data.models import User, WalletMovement
from src.security.auth_service import AuthService
from tests.e2e.test_user_simulation_audit import _request


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()


def _make_resp(status_code: int, payload, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.headers = headers or {"x-mbx-used-weight": "10"}
    resp.text = str(payload)
    return resp


def test_pay_transactions_retries_on_1021_and_paginates_over_100():
    client = BinanceP2PClient(api_key="k", private_key_pem="")
    client.sign_params = lambda p: dict(p, signature="sig")  # type: ignore[method-assign]
    client.sync_time = MagicMock(return_value=0)  # type: ignore[method-assign]

    base_ms = 1791000000000
    page1_items = [
        {
            "transactionId": f"PAY-{i}",
            "currency": "USDT",
            "amount": f"{10 + i}.00" if i % 2 == 0 else f"-{5 + i}.00",
            "transactionTime": base_ms + (i * 1000),
            "orderType": "PAY",
        }
        for i in range(100)
    ]
    page2_items = [
        {
            "transactionId": f"PAY-{100 + i}",
            "currency": "",
            "amount": "",
            "fundsDetail": [{"currency": "USDT", "amount": f"-{2 + i}.50"}],
            "transactionTime": base_ms + ((100 + i) * 1000),
            "orderType": "C2C_PAY",
        }
        for i in range(25)
    ]

    seen_start_times: list[int | None] = []
    responses = [
        _make_resp(400, {"code": "-1021", "msg": "Timestamp ahead"}),
        _make_resp(200, {"code": "000000", "data": page1_items}),
        _make_resp(200, {"code": "000000", "data": page2_items}),
    ]

    mock_http_ctx = MagicMock()
    mock_http = MagicMock()

    def _fake_get(url, params=None, headers=None):
        seen_start_times.append(params.get("startTime") if params else None)
        return responses.pop(0)

    mock_http.get.side_effect = _fake_get
    mock_http_ctx.__enter__.return_value = mock_http
    mock_http_ctx.__exit__.return_value = False

    with patch("src.core.binance_client.httpx.Client", return_value=mock_http_ctx):
        items = client.get_pay_transactions(start_timestamp=base_ms, end_timestamp=base_ms + 500_000, limit=100)

    assert client.sync_time.call_count >= 1
    assert len(items) == 125
    assert seen_start_times[-1] == base_ms + (99 * 1000) + 1


def test_deposit_and_withdraw_history_paginate_with_offset():
    client = BinanceP2PClient(api_key="k", private_key_pem="")
    client.sign_params = lambda p: dict(p, signature="sig")  # type: ignore[method-assign]
    client.sync_time = MagicMock(return_value=0)  # type: ignore[method-assign]

    dep_offsets: list[int | None] = []
    dep_responses = [
        _make_resp(200, [{"id": "D1", "amount": "10", "coin": "USDT"}, {"id": "D2", "amount": "20", "coin": "USDT"}]),
        _make_resp(200, [{"id": "D3", "amount": "30", "coin": "USDT"}]),
    ]
    wdr_offsets: list[int | None] = []
    wdr_responses = [
        _make_resp(200, [{"id": "W1", "amount": "5", "transactionFee": "1", "coin": "USDT"}, {"id": "W2", "amount": "6", "transactionFee": "1", "coin": "USDT"}]),
        _make_resp(200, [{"id": "W3", "amount": "7", "transactionFee": "1", "coin": "USDT"}]),
    ]

    mock_http_ctx = MagicMock()
    mock_http = MagicMock()

    def _fake_get(url, params=None, headers=None):
        if "deposit" in url:
            dep_offsets.append(params.get("offset") if params else None)
            return dep_responses.pop(0)
        wdr_offsets.append(params.get("offset") if params else None)
        return wdr_responses.pop(0)

    mock_http.get.side_effect = _fake_get
    mock_http_ctx.__enter__.return_value = mock_http
    mock_http_ctx.__exit__.return_value = False

    with patch("src.core.binance_client.httpx.Client", return_value=mock_http_ctx):
        deps = client.get_deposit_history(limit=2)
        wdrs = client.get_withdraw_history(limit=2)

    assert len(deps) == 3
    assert len(wdrs) == 3
    assert dep_offsets == [0, 2]
    assert wdr_offsets == [0, 2]


def test_sync_binance_pay_syncs_time_extracts_pay_out_and_surfaces_warnings(db_session):
    accounting_route._BINANCE_PAY_SYNC_COOLDOWN.clear()
    user = User(
        username="pay_tester",
        email="pay@test.local",
        password_hash=AuthService.hash_password("SecretPass123!"),
        role="TRADER",
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_trader] = lambda: user

    call_order: list[str] = []
    fake_pay_items = [
        {
            "transactionId": "TX-PAY-IN-1",
            "currency": "USDT",
            "amount": "25.00",
            "transactionTime": 1791500000000,
            "orderType": "PAY",
            "payerInfo": {"name": "ClienteA", "binanceId": "111"},
        },
        {
            "transactionId": "TX-PAY-OUT-1",
            "currency": "USDT",
            "amount": "-12.50",
            "transactionTime": 1791500100000,
            "orderType": "PAY",
            "receiverInfo": {"name": "ProveedorB", "binanceId": "222"},
        },
        {
            "transactionId": "TX-PAY-OUT-2",
            "currency": "",
            "amount": "-8.00",
            "fundsDetail": [{"currency": "USDT", "amount": "8.00"}],
            "transactionTime": 1791500200000,
            "orderType": "C2C_PAY",
            "receiverInfo": {"name": "ProveedorC", "binanceId": "333"},
        },
    ]

    fake_client = MagicMock()
    fake_client.sync_time.side_effect = lambda: call_order.append("sync_time") or 0

    def _pay_fn(**kwargs):
        call_order.append("get_pay")
        return fake_pay_items

    fake_client.get_pay_transactions.side_effect = _pay_fn
    fake_client.get_deposit_history.return_value = []
    fake_client.get_withdraw_history.side_effect = BinanceAuthError("No withdraw scope")

    fake_km = MagicMock()
    fake_km.get_secret.side_effect = lambda k: "dummy_key_or_pem"

    with (
        patch("src.security.api_key_manager.ApiKeyManager", return_value=fake_km),
        patch("src.core.binance_client.BinanceP2PClient", return_value=fake_client),
    ):
        res = _request(
            app,
            "POST",
            "/api/accounting/wallet-movements/sync-binance-pay",
            json={"year": 2026, "month": 10, "include_spot_transfers": True},
        )

    assert res.status_code == 200
    body = res.json()
    assert call_order[:2] == ["sync_time", "get_pay"]
    assert body["pay_in_count"] == 1
    assert body["pay_out_count"] == 2
    assert body["pay_count"] == 3
    assert len(body["warnings"]) >= 1
    assert "Retiros/Salidas" in body["message"]

    saved_wds = (
        db_session.query(WalletMovement)
        .filter(WalletMovement.user_id == user.id, WalletMovement.movement_type == "WITHDRAWAL")
        .all()
    )
    assert len(saved_wds) == 2
    assert sorted(float(w.amount) for w in saved_wds) == [8.0, 12.5]


def test_binance_client_full_page_stall_raises_runtime_error():
    client = BinanceP2PClient(api_key="k", private_key_pem="")
    client.sync_time = MagicMock(return_value=0)  # type: ignore[method-assign]

    stalled_batch = [
        {
            "transactionId": "SAME-TX",
            "transactionTime": 1791000000000,
            "currency": "USDT",
            "amount": "1.00",
        }
        for _ in range(100)
    ]
    client._fetch_pay_transactions_page = MagicMock(return_value=stalled_batch)  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="FAIL-CLOSED"):
        client.get_pay_transactions(limit=100)
