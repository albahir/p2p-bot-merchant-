"""Pruebas unitarias para persistencia por usuario de paneles y filtros P2P en base de datos."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from config.settings import Settings
from src.api.deps import get_db, get_settings
from src.api.main import create_app
from src.api.security import create_access_token
from src.data.database import Base
from src.security.auth_service import AuthService

TEST_SECRET = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


@pytest.fixture
def board_prefs_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = TestingSession()

    app = create_app(skip_lifespan=True)
    test_settings = Settings(
        MASTER_ENCRYPTION_KEY=TEST_SECRET,
        JWT_SECRET_KEY=TEST_SECRET,
    )
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: test_settings

    try:
        yield TestClient(app, base_url="http://127.0.0.1"), db
    finally:
        db.close()


def test_board_prefs_requires_auth(board_prefs_client) -> None:
    client, _db = board_prefs_client
    res_get = client.get("/api/users/me/board-prefs")
    assert res_get.status_code == 401
    res_put = client.put("/api/users/me/board-prefs", json={"panels": []})
    assert res_put.status_code == 401


def test_board_prefs_persists_per_user_and_isolates_accounts(board_prefs_client) -> None:
    """Al guardar filtros en BD, sobreviven a cambios de equipo/sesión y se aíslan por usuario."""
    client, db = board_prefs_client
    auth_svc = AuthService(db_session=db)
    u1 = auth_svc.user_repo.create_user(
        username="comerciante1",
        password_hash=auth_svc.hash_password("Pass123!"),
        role="TRADER",
    )
    u2 = auth_svc.user_repo.create_user(
        username="comerciante2",
        password_hash=auth_svc.hash_password("Pass123!"),
        role="INVITADO",
    )

    h1 = {"Authorization": f"Bearer {create_access_token({'sub': str(u1.id), 'username': u1.username, 'role': 'TRADER'}, TEST_SECRET)}"}
    h2 = {"Authorization": f"Bearer {create_access_token({'sub': str(u2.id), 'username': u2.username, 'role': 'INVITADO'}, TEST_SECRET)}"}

    # Estado inicial sin preferencias previas
    initial = client.get("/api/users/me/board-prefs", headers=h1)
    assert initial.status_code == 200
    assert initial.json()["has_saved_prefs"] is False
    assert initial.json()["panels"] == []

    # Guardar configuración personalizada de u1
    payload = {
        "panels": [
            {
                "id": "p1",
                "tradeType": "BUY",
                "asset": "USDC",
                "fiat": "VES",
                "bank": "Banesco",
                "amountVes": 150000,
                "merchantOnly": True,
                "hidePromoted": True,
                "maxTimeMin": 15,
                "sortBy": "PRICE",
                "rows": 10,
                "alertsEnabled": True,
            },
            {
                "id": "p2",
                "tradeType": "SELL",
                "asset": "USDT",
                "fiat": "VES",
                "bank": "Pago Móvil",
                "amountVes": None,
                "merchantOnly": False,
                "hidePromoted": False,
                "maxTimeMin": None,
                "sortBy": "ORDERS",
                "rows": 15,
                "alertsEnabled": False,
            },
        ],
        "layout_rows": 2,
        "is_clean_view": True,
        "refresh_rate_ms": 0,
        "goal_rank": 3,
        "hud_open": False,
        "sound_enabled": False,
        "followed_nicks": ["CompetidorA", "competidora", "CompetidorB"],
    }
    saved = client.put("/api/users/me/board-prefs", headers=h1, json=payload)
    assert saved.status_code == 200
    body = saved.json()
    assert body["has_saved_prefs"] is True
    assert len(body["panels"]) == 2
    assert body["panels"][0]["asset"] == "USDC"
    assert body["panels"][0]["amountVes"] == 150000
    assert body["layout_rows"] == 2
    assert body["is_clean_view"] is True
    assert body["refresh_rate_ms"] == 0
    assert body["goal_rank"] == 3
    assert body["followed_nicks"] == ["CompetidorA", "CompetidorB"]

    # Otro equipo / recarga de u1 recupera exactamente lo guardado
    reloaded = client.get("/api/users/me/board-prefs", headers=h1)
    assert reloaded.status_code == 200
    assert reloaded.json()["has_saved_prefs"] is True
    assert reloaded.json()["panels"][1]["bank"] == "Pago Móvil"
    assert reloaded.json()["panels"][1]["alertsEnabled"] is False

    # Usuario u2 permanece completamente aislado
    u2_get = client.get("/api/users/me/board-prefs", headers=h2)
    assert u2_get.status_code == 200
    assert u2_get.json()["has_saved_prefs"] is False
    assert u2_get.json()["panels"] == []


def test_board_prefs_rejects_invalid_limits_and_assets(board_prefs_client) -> None:
    client, db = board_prefs_client
    auth_svc = AuthService(db_session=db)
    u1 = auth_svc.user_repo.create_user(
        username="comerciante_val",
        password_hash=auth_svc.hash_password("Pass123!"),
        role="TRADER",
    )
    headers = {"Authorization": f"Bearer {create_access_token({'sub': str(u1.id), 'username': u1.username, 'role': 'TRADER'}, TEST_SECRET)}"}

    # >16 paneles -> 422
    too_many = [{"id": f"p{i}", "tradeType": "BUY", "asset": "USDT"} for i in range(17)]
    assert client.put("/api/users/me/board-prefs", headers=headers, json={"panels": too_many}).status_code == 422

    # Activo fuera de allowlist -> 422
    bad_asset = [{"id": "p1", "tradeType": "BUY", "asset": "BTC"}]
    assert client.put("/api/users/me/board-prefs", headers=headers, json={"panels": bad_asset}).status_code == 422
